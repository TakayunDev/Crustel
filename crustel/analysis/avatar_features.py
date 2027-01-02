# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Detect avatar faces, then compare head crops with the WD tagger.

Face positions come from the DeepGHS anime face detector (see
face_detector); the WD model only embeds each detected head crop. The
previous version estimated positions from WD spatial features, which put
boxes hundreds of pixels off on 4K screenshots.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import islice
import sqlite3
from typing import NamedTuple
from io import BytesIO

import numpy as np
from PIL import Image, ImageOps
from tqdm import tqdm

from crustel.analysis import face_detector, resource_limits as limits
from crustel.core.i18n_manager import t
from crustel.core.library_cache import local_stat


class Detection(NamedTuple):
    box: tuple[int, int, int, int]
    score: float
    vector: np.ndarray
    outfit: np.ndarray | None = None


def outfit_descriptor(image, box, others):
    """Local color and contrast across the neckline, shoulders and chest."""
    x, y, r, b = box
    w, h = r - x, b - y
    cx = (x + r) // 2
    left, top, right, bottom = cx - int(.8*w), b, cx + int(.8*w), b + int(1.25*h)
    if min(w, h) < 24 or left < 0 or right > image.width or bottom > image.height:
        return None
    if any(x1 < right and x2 > left and y1 < bottom and y2 > top for x1, y1, x2, y2 in others):
        return None
    crop = image.crop((left, top, right, bottom)).convert("RGB").resize((48, 36), Image.Resampling.BILINEAR)
    blocks = np.asarray(crop, dtype=np.float32).reshape(3, 12, 4, 12, 3) / 255
    color = blocks.mean(axis=(1, 3)) - .5
    contrast = blocks.std(axis=(1, 3))
    vector = np.concatenate([color.ravel(), contrast.ravel()])
    norm = np.linalg.norm(vector)
    return vector / norm if norm > 1e-5 else None


def make_detector(cache, device):
    import torch

    filename = face_detector.selected_detector()
    threshold = .278 if filename == "face_detect_v1.4_n/model.onnx" else face_detector.CONFIDENCE
    print(f"{t('worker.model')}: {face_detector.REPO_ID}/{filename}", flush=True)
    detector = face_detector.load_detector(cache, device)

    @torch.inference_mode()
    def detect(images, pool):
        """Face boxes per image: [(stored box, crop box, detector score)]."""
        prepared = list(pool.map(face_detector.prepare, images))
        height = max(pixels.shape[1] for pixels, _ in prepared)
        width = max(pixels.shape[2] for pixels, _ in prepared)
        batch = np.full((len(images), 3, height, width), 114 / 255, dtype=np.float32)
        for i, (pixels, _) in enumerate(prepared):
            batch[i, :, :pixels.shape[1], :pixels.shape[2]] = pixels
        with limits.gpu_budget(device), torch.amp.autocast("cuda", enabled=device.type == "cuda"):
            output = detector(torch.from_numpy(batch).to(device)).float().cpu().numpy()
        result = []
        for image, (_, scale), raw in zip(images, prepared, output):
            faces = []
            for box, score in face_detector.decode(raw, scale, *image.size, threshold=threshold):
                # The stored box hugs the face (viewer frame, click target);
                # the wider crop keeps hair, ears and accessories for WD.
                faces.append((face_detector.expand(box, *image.size, 1.35, 0.06),
                              face_detector.expand(box, *image.size, 2.0, 0.10), score))
            result.append(faces)
        return result

    return detect


def make_encoder(model_id, cache):
    import torch
    from torch.nn import functional as F
    from crustel.analysis.cluster_2tier import get_device, load_wd_tagger

    device = get_device(model_id)
    model, transform, names, general = load_wd_tagger(model_id, device, cache)
    transform = getattr(transform, "cpu", transform)
    detect = make_detector(cache, device)
    eyes = [i for i, name in enumerate(names) if general[i] and name.endswith("_eyes")]
    hair = [i for i, name in enumerate(names) if general[i] and name.endswith("_hair")]
    details = [i for i, name in enumerate(names) if general[i] and
               (name.endswith(("_ears", "_horns")) or name in
                {"horns", "glasses", "hair_ornament", "hairclip", "bangs", "twintails", "ponytail"})]

    def prepare(image):
        return transform(image).flip(0)

    @torch.inference_mode()
    def encode(images, pool):
        faces = detect(images, pool)
        regions = [(i, stored, crop, score)
                   for i, group in enumerate(faces) for stored, crop, score in group]
        result = [[] for _ in images]
        for start in range(0, len(regions), size):
            chunk = regions[start:start+size]
            crops = torch.stack(list(pool.map(
                lambda region: prepare(images[region[0]].crop(region[2])), chunk)))
            with limits.gpu_budget(device), torch.amp.autocast("cuda", enabled=device.type == "cuda"):
                features = model.forward_features(crops.to(device))
                probs = model.forward_head(features).float().sigmoid()
                embedding = model.forward_head(features, pre_logits=True).float()
                evidence = torch.minimum(probs[:, eyes].amax(1), probs[:, hair].amax(1))
                vectors = torch.cat((F.normalize(embedding), F.normalize(probs[:, eyes + hair + details])), dim=1)
                vectors = F.normalize(vectors).cpu().numpy()
            for (i, stored, _, score), vector, seen in zip(chunk, vectors, evidence.tolist()):
                # Reject detector hits with no eye/hair evidence in the crop
                # (posters, patterns) instead of grouping them as people.
                if seen >= .20:
                    outfit = outfit_descriptor(images[i], stored, (box for box, _, _ in faces[i]))
                    result[i].append(Detection(stored, score, vector, outfit))
        return result

    # Retain originals for cropping, so cap resident full-resolution frames.
    size = min(8, limits.batch_size(64, device)) if device.type == "cuda" else 4
    return size, encode


def decode(item):
    try:
        with Image.open(item[1]) as src:
            image = ImageOps.exif_transpose(src)
            return item, image if image.mode == "RGB" else image.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return item, None


def pack(faces):
    if not faces:
        return None
    data = np.empty(len(faces), dtype=[("box", "<i4", 4), ("score", "<f4"),
                                      ("vector", "<f2", (len(faces[0].vector),)), ("outfit", "<f2", 72)])
    for i, face in enumerate(faces):
        data[i] = (*face[:3], face.outfit if face.outfit is not None else 0)
    buffer = BytesIO()
    np.save(buffer, data, allow_pickle=False)
    return buffer.getvalue()


def unpack(blob):
    if blob is None:
        return []
    rows = np.load(BytesIO(blob), allow_pickle=False)
    result = []
    for row in rows:
        outfit = row["outfit"] if "outfit" in rows.dtype.names else None
        if outfit is not None and not outfit.any():
            outfit = None
        result.append(Detection(tuple(map(int, row["box"])), float(row["score"]), row["vector"], outfit))
    return result


def extract(pending, model_id, directory, db, rows):
    size, encode = make_encoder(model_id, directory / "models")
    workers = limits.worker_count(4)
    with ThreadPoolExecutor(max_workers=workers) as pool, tqdm(
            total=len(pending), desc=t("worker.avatar"), unit=t("worker.unit")) as progress:
        decoded = pool.map(decode, pending, buffersize=workers)
        while batch := list(islice(decoded, size)):
            valid = [(item, image) for item, image in batch if image is not None]
            if valid:
                detections = encode([image for _, image in valid], pool)
                records = []
                for ((i, _, key), _), faces in zip(valid, detections, strict=True):
                    rows[i] = faces
                    records.append((*key, pack(faces)))
                with db:
                    db.executemany("INSERT OR REPLACE INTO avatar_features VALUES (?,?,?,?,?)", records)
            progress.update(len(batch))
            del valid, batch


def cache_version(model_id, detector=None):
    # v3: boxes come from the face detector, not WD window estimates, so
    # v2 rows must not be reused. Naming the detector keeps a future
    # detector change from silently reusing these rows either.
    return f"v3:{detector or face_detector.selected_detector()}:{model_id}"


def load_detections(files, directory, model_id, *, rebuild=False, refresh=()):
    """Commit each batch so a cancelled first search can resume without redoing it."""
    cache = directory / "avatar_features.sqlite3"
    if cache.is_symlink():
        raise OSError(cache)
    version = cache_version(model_id)
    pending, rows = [], {}
    with closing(sqlite3.connect(cache, timeout=5)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS avatar_features "
                   "(model TEXT, path TEXT, stamp INTEGER, size INTEGER, vector BLOB, PRIMARY KEY(model,path))")
        for i, path in enumerate(files):
            stat = local_stat(path)
            if stat is None:
                continue
            key = (version, str(path), stat.st_mtime_ns, stat.st_size)
            row = None if rebuild or i in refresh else db.execute("SELECT vector FROM avatar_features WHERE model=? AND path=? AND stamp=? AND size=?",
                             key).fetchone()
            if row is None:
                pending.append((i, path, key))
            else:
                rows[i] = unpack(row[0])

        if pending:
            extract(pending, model_id, directory, db, rows)

    return rows


class AvatarIndex:
    """Score each image by its best matching pair of detected heads."""

    def __init__(self, rows, count):
        counts = np.array([len(rows.get(i, ())) for i in range(count)], dtype=np.int64)
        self.offsets = np.concatenate(([0], counts.cumsum()))
        self.owners = np.repeat(np.arange(count), counts)
        self.valid = counts > 0
        vectors = [face.vector for i in range(count) for face in rows.get(i, ())]
        self.features = np.asarray(vectors, dtype=np.float32)

    def similarities(self, query):
        first, last = self.offsets[query:query+2]
        result = np.full(len(self.valid), -1, dtype=np.float32)
        if first < last:
            scores = (self.features @ self.features[first:last].T).max(axis=1)
            np.maximum.at(result, self.owners, scores)
        return result


def load_avatars(files, directory, model_id):
    index = AvatarIndex(load_detections(files, directory, model_id), len(files))
    return index, index.valid
