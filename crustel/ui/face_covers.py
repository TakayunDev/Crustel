# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Bounded representative selection for visible face cards."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import blake2b
from heapq import nlargest
from pathlib import Path
import sqlite3
from threading import Lock
import zlib

import numpy as np
from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from PySide6.QtGui import QImage

from crustel.core.library_cache import local_stat


_thumbnail_writer = Lock()


def crop_face(image, box, *, wide=False):
    x, y, r, b = box
    side = min(*image.size, max(1, round(max(r-x, b-y)*(3.2 if wide else 1.48))))
    left = max(0, min(image.width-side, round((x+r-side)/2)))
    top = max(0, min(image.height-side, round((y+b-side)/2 + side*(.1 if wide else -.06))))
    return image.crop((left, top, left+side, top+side))


def quality(crop):
    gray = np.asarray(crop.convert("L").resize((64, 64)), dtype=np.float32)
    exposure = min(1., gray.mean()/65, (255-gray.mean())/48)
    edges = 4*gray[1:-1, 1:-1] - gray[2:, 1:-1] - gray[:-2, 1:-1] - gray[1:-1, 2:] - gray[1:-1, :-2]
    return float(.5*exposure + .5*min(1., edges.std()/32))


def base_score(face):
    x, y, r, b = face.box
    return .45*face.score + .2*min(1., min(r-x, b-y)/220)


@dataclass(frozen=True)
class FaceCover:
    cache: Path
    version: str
    candidates: tuple
    centroid: bytes = b""

    def cache_key(self, size):
        if not 0 < size <= 160 or not all(stamp for _, _, stamp in self.candidates):
            return None
        # Include the pin/candidate order, boxes, source versions and centroid.
        digest = blake2b(digest_size=20)
        digest.update(repr((self.version, size, self.candidates)).encode("utf8"))
        digest.update(self.centroid)
        return digest.digest()

    def cached(self, size):
        key = self.cache_key(size)
        path = self.cache.with_name("face_thumbnails.sqlite3")
        if not key or not path.is_file() or path.is_symlink():
            return None
        try:
            with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=.1)) as db:
                row = db.execute("SELECT pixels FROM thumbnails WHERE key=? AND length(pixels)<=?",
                                 (key, size * size * 5 + 64)).fetchone()
            if row:
                for photo, _, stamp in self.candidates:
                    stat = local_stat(photo)
                    if not stat or stamp != (stat.st_mtime_ns, stat.st_size):
                        return None
                length = size * size * 4
                decoder = zlib.decompressobj()
                pixels = decoder.decompress(row[0], length + 1)
                if decoder.eof and len(pixels) == length:
                    return QImage(pixels, size, size, QImage.Format_RGBA8888).copy()
        except (OSError, sqlite3.Error, zlib.error, TypeError):
            pass
        return None

    def remember(self, size, image):
        key = self.cache_key(size)
        path = self.cache.with_name("face_thumbnails.sqlite3")
        if not key or image is None or path.is_symlink() or not self.cache.is_file():
            return image
        try:
            rgba = image.convertToFormat(QImage.Format_RGBA8888)
            pixels = zlib.compress(rgba.constBits(), 1)
            with _thumbnail_writer, closing(sqlite3.connect(path, timeout=.1)) as db, db:
                tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if tables and tables != [("thumbnails",)]:
                    return image
                db.execute("PRAGMA synchronous=NORMAL")
                db.execute("CREATE TABLE IF NOT EXISTS thumbnails (key BLOB PRIMARY KEY, pixels BLOB)")
                db.execute("INSERT OR REPLACE INTO thumbnails VALUES (?,?)", (key, pixels))
                if db.execute("SELECT count(*) FROM thumbnails").fetchone()[0] > 4096:
                    db.execute("DELETE FROM thumbnails WHERE rowid IN "
                               "(SELECT rowid FROM thumbnails ORDER BY rowid LIMIT 128)")
        except (OSError, sqlite3.Error):
            pass
        return image

    def first_image(self, size):
        cached = self.cached(size)
        if cached is not None:
            return cached
        if len(self.candidates) == 1:
            return self.remember(size, self.thumbnail(size))
        return self.preview(size)

    def finish_image(self, size, preview, stop=None):
        if stop is not None and stop.is_set():
            return None
        return self.remember(size, self.thumbnail(size, preview=preview, stop=stop))

    def similarities(self):
        if len(self.candidates) == 1 or not self.cache.is_file() or self.cache.is_symlink():
            return {}
        from crustel.analysis.avatar_features import unpack
        vectors = {}
        try:
            with closing(sqlite3.connect(self.cache.absolute().as_uri() + "?mode=ro", uri=True)) as db:
                for path, face, stamp in self.candidates:
                    if not stamp:
                        continue
                    row = db.execute("SELECT vector FROM avatar_features WHERE model=? AND path=? AND stamp=? AND size=?",
                                     (self.version, str(path), *stamp)).fetchone()
                    if row and row[0]:
                        for item in unpack(row[0]):
                            if item.box == face.box:
                                vectors[face.id] = item.vector.astype(np.float32)
                                break
            if not vectors:
                return {}
            mean = np.frombuffer(self.centroid, np.float32) if self.centroid else np.mean(list(vectors.values()), axis=0)
            return {key: float(v @ mean / max(1e-8, np.linalg.norm(v)*np.linalg.norm(mean)))
                    for key, v in vectors.items()}
        except (OSError, sqlite3.Error, ValueError):
            return {}

    @staticmethod
    def read_crop(path, face):
        try:
            with Image.open(path) as source:
                if source.getexif().get(274, 1) != 1:
                    source = ImageOps.exif_transpose(source)
                return crop_face(source, face.box).convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            return None

    @staticmethod
    def render(crop, size):
        result = crop.resize((size, size), Image.Resampling.LANCZOS)
        return ImageQt(result.convert("RGBA")).copy()

    def preview(self, size):
        path, face, _ = self.candidates[0]
        crop = self.read_crop(path, face)
        if crop is not None:
            return self.render(crop, size), base_score(face) + .2*quality(crop)

    def thumbnail(self, size, *, preview=None, stop=None):
        if len(self.candidates) == 1:
            path, face, _ = self.candidates[0]
            crop = self.read_crop(path, face)
            return self.render(crop, size) if crop is not None else None
        similarities = self.similarities()
        best, result = -1., None
        candidates = self.candidates
        if preview is not None:
            best = preview[1] + .15*similarities.get(candidates[0][1].id, 0.)
            candidates = candidates[1:]
        for path, face, _ in candidates:
            if stop is not None and stop.is_set():
                return None
            crop = self.read_crop(path, face)
            if crop is None:
                continue
            score = base_score(face) + .2*quality(crop) + .15*similarities.get(face.id, 0.)
            if score > best:
                best, result = score, crop
        if result is not None:
            return self.render(result, size)
        return preview[0] if preview is not None else None


def representative(settings, albums, group):
    if not getattr(albums, "covers", {}).get(group):
        return albums[group][1][0]
    if group in albums.representatives:
        return albums.representatives[group]
    from crustel.analysis.avatar_features import cache_version
    candidates = ((p, face, albums.stamps.get(p)) for p in albums[group][1]
                  for face in albums.faces.get(p, ()) if face.group == group)
    pin = albums.pins.get(group)
    best = nlargest(4, candidates, key=lambda item: (item[1].id == pin, base_score(item[1])))
    if not best:
        return albums.covers[group][0]
    if best[0][1].id == pin:
        best = best[:1]
    center = (albums.vectors or {}).get(group)
    cover = FaceCover(settings.cache_path() / "avatar_features.sqlite3",
                      cache_version(settings.face_encoder, settings.face_detector), tuple(best),
                      center.astype(np.float32).tobytes() if center is not None else b"")
    albums.representatives[group] = cover
    return cover
