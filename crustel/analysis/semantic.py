# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Local sentence-to-image retrieval, independent of the WD tag vocabulary."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
from time import monotonic
from typing import NamedTuple
from itertools import islice
from pathlib import Path
import os
import sqlite3

import numpy as np
from PIL import Image, ImageOps

from crustel.analysis import resource_limits as limits
from crustel.analysis.face_groups import image_keys

from crustel.core.config_manager import DEFAULT_SEMANTIC_MODEL, SEMANTIC_MODELS

DATABASE = "semantic.sqlite3"


class Encoder:
    def __init__(self, cache, model):
        import torch
        from huggingface_hub import snapshot_download
        from tokenizers import Tokenizer
        from transformers.models.siglip.modeling_siglip import SiglipModel

        revision, size = SEMANTIC_MODELS[model]
        directory = snapshot_download(model, revision=revision, cache_dir=cache,
                                      allow_patterns=["config.json", "tokenizer.json", "model.safetensors"])
        self.tokenizer = Tokenizer.from_file(str(Path(directory) / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=64)
        self.tokenizer.enable_padding(length=64, pad_id=0, pad_token="<pad>")
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        gpu = self.device.type == "cuda"
        self.size = limits.batch_size(32 if size == 224 else 8, self.device) if gpu else (8 if size == 224 else 4)
        self.model = SiglipModel.from_pretrained(directory, local_files_only=True,
                                                 use_safetensors=True).eval().to(self.device)

    def embed(self, query=None, images=None):
        import torch
        with torch.inference_mode(), limits.gpu_budget(self.device):
            if query is not None:
                ids = self.tokenizer.encode(query.lower()).ids
                out = self.model.get_text_features(torch.tensor([ids], device=self.device))
            else:
                pixels = torch.from_numpy(np.stack(images)).to(self.device).permute(0, 3, 1, 2)
                with torch.amp.autocast("cuda", enabled=self.device.type == "cuda"):
                    out = self.model.get_image_features(pixels.float() / 127.5 - 1)
            return torch.nn.functional.normalize(out.pooler_output.float()).cpu().numpy()


@lru_cache(maxsize=1)
def get_encoder(cache, model):
    return Encoder(cache, model)


class Progress(NamedTuple):
    stage: str
    count: int
    total: int
    cached: int
    skipped: int
    device: str
    rate: float = 0.0


def prepare(path, size):
    try:
        with Image.open(path) as src:
            image = ImageOps.exif_transpose(src) if src.getexif().get(274, 1) != 1 else src
            rgb = image if image.mode == "RGB" else image.convert("RGB")
            return np.asarray(rgb.resize((size, size), Image.Resampling.BILINEAR))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def search(query, files, roots, directory, stopped, progress, model=DEFAULT_SEMANTIC_MODEL):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / DATABASE
    if path.is_symlink():
        raise OSError(path)
    if stopped():
        return []
    revision, resolution = SEMANTIC_MODELS[model]
    encoder = get_encoder(directory / "models", model)
    if stopped():
        return []
    device = str(encoder.device).upper()
    text = encoder.embed(query=query)[0]
    scores = np.full(len(files), -np.inf, dtype=np.float32)
    progress(Progress("worker.load", 0, len(files), 0, 0, device))
    pending = {}
    last = monotonic()
    for i, key in image_keys(files, roots):
        if stopped():
            return []
        pending[key[0]] = (i, key)
        if monotonic() - last >= .25:
            progress(Progress("worker.load", i + 1, len(files), 0, 0, device))
            last = monotonic()
    skipped = len(files) - len(pending)
    cached = 0
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS vectors (version TEXT, path TEXT, size INTEGER, "
                   "stamp INTEGER, vector BLOB, PRIMARY KEY(version,path))")
        cursor = db.execute("SELECT path,size,stamp,vector FROM vectors WHERE version=?", (revision,))
        while rows := cursor.fetchmany(1024):
            if stopped():
                return []
            indices, blobs = [], []
            for name, size, stamp, blob in rows:
                item = pending.get(name)
                if item and item[1][1:] == (size, stamp) and blob and len(blob) == text.size * 2:
                    indices.append(item[0])
                    blobs.append(blob)
                    del pending[name]
            if indices:
                matrix = np.frombuffer(b"".join(blobs), dtype="<f2").reshape(len(indices), -1)
                scores[indices] = matrix.astype(np.float32) @ text
                cached += len(indices)
        total = len(pending)
        progress(Progress("worker.cached", cached, len(files), cached, skipped, device))
        if total:
            workers = limits.worker_count(min(8, os.process_cpu_count() or 1))
            start = monotonic()
            count = 0

            def decode(item):
                i, key = item
                return i, key, None if stopped() else prepare(files[i], resolution)

            with ThreadPoolExecutor(max_workers=workers) as pool:
                decoded = pool.map(decode, pending.values(), buffersize=workers * 2)
                while batch := list(islice(decoded, encoder.size)):
                    if stopped():
                        return []
                    valid = [item for item in batch if item[2] is not None]
                    skipped += len(batch) - len(valid)
                    if valid:
                        indices, keys, images = zip(*valid)
                        vectors = encoder.embed(images=images).astype("<f2")
                        scores[list(indices)] = vectors.astype(np.float32) @ text
                        with db:
                            db.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?,?,?,?)",
                                           ((revision, *key, v.tobytes())
                                            for key, v in zip(keys, vectors, strict=True)))
                    count += len(batch)
                    now = monotonic()
                    if count == total or now - last >= .25:
                        progress(Progress("worker.features", count, total, cached, skipped, device,
                                          count / max(now - start, .001)))
                        last = now
    if stopped():
        return []
    order = np.argsort(-scores, kind="stable")[:200]
    return [(f"[{rank}]", files[i]) for rank, i in enumerate(order, 1) if np.isfinite(scores[i])]
