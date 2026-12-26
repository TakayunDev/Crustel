# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Estimate an avatar head region with the WD tagger and cache its appearance locally."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import islice
from math import isqrt
import sqlite3
from typing import NamedTuple
from io import BytesIO

import numpy as np
from PIL import Image, ImageOps
from tqdm import tqdm

from crustel.analysis import resource_limits as limits
from crustel.core.i18n_manager import t
from crustel.core.library_cache import local_stat


# The tagger has no bounding-box output. Pool its spatial features over overlapping
# windows and score each window for eye and hair evidence before a second pass.
def head_boxes(model, pixels, eyes, hair, sizes, projection):
    import torch
    from torch.nn import functional as F

    features = model.forward_features(pixels)
    if features.ndim == 3:  # ViT patch tokens
        tokens = features[:, getattr(model, "num_prefix_tokens", 0):]
        side = isqrt(tokens.shape[1])
        grid = tokens.transpose(1, 2).reshape(len(sizes), model.num_features, side, side)
    elif features.shape[-1] == model.num_features:  # Swin NHWC
        grid = features.permute(0, 3, 1, 2)
    else:  # ConvNeXt NCHW
        grid = features
    pooled = F.adaptive_avg_pool2d(grid.float(), (9, 9))
    windows = []
    boxes = []
    for size in (3, 5, 7, 9):
        region = F.avg_pool2d(pooled, size, stride=1)
        windows.append(region.flatten(2).transpose(1, 2))
        boxes.extend((x, y, size) for y in range(10-size) for x in range(10-size))
    vectors = torch.cat(windows, dim=1).flatten(0, 1)
    if features.ndim == 3:
        local = vectors[:, None, :]
    elif features.shape[-1] == model.num_features:
        local = vectors[:, None, None, :]
    else:
        local = vectors[:, :, None, None]
    if projection is None:
        scores = model.forward_head(local).float()[:, eyes + hair]
    else:
        scores = F.linear(model.forward_head(local, pre_logits=True), *projection).float()
    eye = scores[:, :len(eyes)].amax(dim=1)
    style = scores[:, len(eyes):].amax(dim=1)
    ranks = (eye + 0.35 * style).view(len(sizes), -1).cpu().numpy()
    return [candidates(boxes, row, *size) for row, size in zip(ranks, sizes)]


class Detection(NamedTuple):
    box: tuple[int, int, int, int]
    score: float
    vector: np.ndarray


def candidates(windows, scores, width, height):
    """Keep separated head candidates, rejecting nested windows of the same head."""
    selected = []
    for i in np.argsort(-scores):
        if selected and scores[i] < scores.max() - 4:
            break
        box = crop_box(windows[i], width, height)
        x, y, r, b = box
        for l, t0, u, v in selected:
            overlap = max(0, min(r, u) - max(x, l)) * max(0, min(b, v) - max(y, t0))
            # Adjacent peaks often describe the two eyes or the fringe of one head.
            distance = ((x + r - l - u)**2 + (y + b - t0 - v)**2) / 4
            if distance < (1.20 * max(r-x, u-l))**2 or overlap > .30 * min((r-x)*(b-y), (u-l)*(v-t0)):
                break
        else:
            selected.append(box)
        if len(selected) == 8:
            break
    return selected


def crop_box(window, width, height):
    x, y, size = window
    cx, cy = (x + size/2) * width/9, (y + size/2) * height/9
    edge = max(1, min(width, height, round(size * min(width, height) / 9 * 1.25)))
    left = max(0, min(width-edge, round(cx-edge/2)))
    top = max(0, min(height-edge, round(cy-edge/2)))
    return left, top, left+edge, top+edge


def make_encoder(model_id, cache):
    import torch
    from torch.nn import functional as F
    from crustel.analysis.cluster_2tier import get_device, load_wd_tagger

    device = get_device(model_id)
    model, transform, names, general = load_wd_tagger(model_id, device, cache)
    transform = getattr(transform, "cpu", transform)
    eyes = [i for i, name in enumerate(names) if general[i] and name.endswith("_eyes")]
    hair = [i for i, name in enumerate(names) if general[i] and name.endswith("_hair")]
    details = [i for i, name in enumerate(names) if general[i] and
               (name.endswith(("_ears", "_horns")) or name in
                {"horns", "glasses", "hair_ornament", "hairclip", "bangs", "twintails", "ponytail"})]

    # ViT's linear classifier needs only the eye and hair logits for the 84 windows.
    projection = None
    if type(model.head) is torch.nn.Linear:
        indices = eyes + hair
        projection = (model.head.weight[indices],
                      model.head.bias[indices] if model.head.bias is not None else None)

    def prepare(image):
        return transform(image).flip(0)

    def square(image):
        return prepare(image.resize((448, 448), Image.Resampling.BICUBIC))

    @torch.inference_mode()
    def encode(images, pool):
        pixels = torch.stack(list(pool.map(square, images)))
        with limits.gpu_budget(device), torch.amp.autocast("cuda", enabled=device.type == "cuda"):
            boxes = head_boxes(model, pixels.to(device), eyes, hair, [im.size for im in images], projection)
        regions = [(i, box) for i, group in enumerate(boxes) for box in group]
        result = [[] for _ in images]
        for start in range(0, len(regions), size):
            chunk = regions[start:start+size]
            crops = torch.stack(list(pool.map(lambda pair: prepare(images[pair[0]].crop(pair[1])), chunk)))
            with limits.gpu_budget(device), torch.amp.autocast("cuda", enabled=device.type == "cuda"):
                features = model.forward_features(crops.to(device))
                probs = model.forward_head(features).float().sigmoid()
                embedding = model.forward_head(features, pre_logits=True).float()
                scores = torch.minimum(probs[:, eyes].amax(1), probs[:, hair].amax(1))
                vectors = torch.cat((F.normalize(embedding), F.normalize(probs[:, eyes + hair + details])), dim=1)
                vectors = F.normalize(vectors).cpu().numpy()
            for (i, box), vector, score in zip(chunk, vectors, scores.tolist()):
                if score >= .20:
                    result[i].append(Detection(box, score, vector))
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
                                      ("vector", "<f2", (len(faces[0].vector),))])
    for i, face in enumerate(faces):
        data[i] = tuple(face)
    buffer = BytesIO()
    np.save(buffer, data, allow_pickle=False)
    return buffer.getvalue()


def unpack(blob):
    if blob is None:
        return []
    return [Detection(tuple(map(int, box)), float(score), vector)
            for box, score, vector in np.load(BytesIO(blob), allow_pickle=False)]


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


def cache_version(model_id):
    return "v2:" + model_id


def load_detections(files, directory, model_id, *, rebuild=False):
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
            row = None if rebuild else db.execute("SELECT vector FROM avatar_features WHERE model=? AND path=? AND stamp=? AND size=?",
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
