# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Estimate an avatar head region with the WD tagger and cache its appearance locally."""

from contextlib import closing
from math import isqrt
import sqlite3

import numpy as np
from PIL import Image, ImageOps
from tqdm import tqdm

from crustel.analysis import resource_limits as limits
from crustel.core.i18n_manager import t
from crustel.core.library_cache import is_local_file


# The tagger has no bounding-box output. Pool its spatial features over overlapping
# windows and score each window for eye and hair evidence before a second pass.
def head_box(model, pixels, eyes, hair, width, height):
    import torch
    from torch.nn import functional as F

    features = model.forward_features(pixels)
    if features.ndim == 3:  # ViT patch tokens
        tokens = features[:, getattr(model, "num_prefix_tokens", 0):]
        side = isqrt(tokens.shape[1])
        grid = tokens.transpose(1, 2).reshape(1, model.num_features, side, side)
    elif features.shape[-1] == model.num_features:  # Swin NHWC
        grid = features.permute(0, 3, 1, 2)
    else:  # ConvNeXt NCHW
        grid = features
    pooled = F.adaptive_avg_pool2d(grid.float(), (9, 9))
    windows = []
    boxes = []
    for size in (3, 5, 7, 9):
        region = F.avg_pool2d(pooled, size, stride=1)
        windows.append(region.flatten(2).transpose(1, 2)[0])
        boxes.extend((x, y, size) for y in range(10-size) for x in range(10-size))
    vectors = torch.cat(windows)
    if features.ndim == 3:
        local = vectors[:, None, :]
    elif features.shape[-1] == model.num_features:
        local = vectors[:, None, None, :]
    else:
        local = vectors[:, :, None, None]
    scores = model.forward_head(local).float()
    eye = scores[:, eyes].amax(dim=1)
    style = scores[:, hair].amax(dim=1)
    best = int((eye + 0.35 * style).argmax())
    x, y, size = boxes[best]
    cx, cy = (x + size/2) * width/9, (y + size/2) * height/9
    edge = min(width, height, round(size * min(width, height) / 9 * 1.25))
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

    def prepare(image):
        return transform(image)[[2, 1, 0]].unsqueeze(0).to(device)

    @torch.inference_mode()
    def encode(image):
        # Keep the whole scene in the localization pass, including off-center heads.
        square = image.resize((448, 448), Image.Resampling.BICUBIC)
        with limits.gpu_budget(device), torch.amp.autocast("cuda", enabled=device.type == "cuda"):
            box = head_box(model, prepare(square), eyes, hair, *image.size)
        with limits.gpu_budget(device), torch.amp.autocast("cuda", enabled=device.type == "cuda"):
            features = model.forward_features(prepare(image.crop(box)))
            probs = model.forward_head(features).float().sigmoid()[0]
            embedding = model.forward_head(features, pre_logits=True).float()[0]
        if probs[eyes].max() < .20 or probs[hair].max() < .20:
            return None
        vector = torch.cat((F.normalize(embedding, dim=0),
                            F.normalize(probs[eyes + hair + details], dim=0)))
        return F.normalize(vector, dim=0).cpu().numpy()

    return encode


def load_avatars(files, directory, model_id):
    """Commit each batch so a cancelled first search can resume without redoing it."""
    cache = directory / "avatar_features.sqlite3"
    if cache.is_symlink():
        raise OSError(cache)
    version = "v1:" + model_id
    pending, rows = [], {}
    with closing(sqlite3.connect(cache, timeout=5)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS avatar_features "
                   "(model TEXT, path TEXT, stamp INTEGER, size INTEGER, vector BLOB, PRIMARY KEY(model,path))")
        for i, path in enumerate(files):
            if not is_local_file(path):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            key = (version, str(path), stat.st_mtime_ns, stat.st_size)
            row = db.execute("SELECT vector FROM avatar_features WHERE model=? AND path=? AND stamp=? AND size=?",
                             key).fetchone()
            if row is None:
                pending.append((i, path, key))
            elif row[0]:
                rows[i] = np.frombuffer(row[0], dtype=np.float16)

        if pending:
            encode = make_encoder(model_id, directory / "models")
            batch = []
            insert = "INSERT OR REPLACE INTO avatar_features VALUES (?,?,?,?,?)"
            for i, path, key in tqdm(pending, desc=t("worker.avatar"), unit=t("worker.unit")):
                try:
                    with Image.open(path) as src:
                        image = ImageOps.exif_transpose(src).convert("RGB")
                except (OSError, ValueError, Image.DecompressionBombError):
                    continue
                vector = encode(image)
                if vector is not None:
                    rows[i] = vector.astype(np.float16)
                batch.append((*key, rows[i].tobytes() if i in rows else None))
                if len(batch) >= 8:
                    with db:
                        db.executemany(insert, batch)
                    batch.clear()
            if batch:
                with db:
                    db.executemany(insert, batch)

    dim = len(next(iter(rows.values()))) if rows else 0
    matrix = np.zeros((len(files), dim), dtype=np.float32)
    valid = np.zeros(len(files), dtype=bool)
    for i, vector in rows.items():
        if len(vector) == dim:
            matrix[i] = vector
            valid[i] = True
    return matrix, valid
