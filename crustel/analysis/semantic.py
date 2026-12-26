# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Local sentence-to-image retrieval, independent of the WD tag vocabulary."""
from contextlib import closing
from itertools import islice
from pathlib import Path
import sqlite3

import numpy as np
from PIL import Image, ImageOps

from crustel.analysis import resource_limits as limits
from crustel.analysis.face_groups import image_keys

MODEL = "google/siglip2-base-patch16-224"
REVISION = "75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2"
DATABASE = "semantic.sqlite3"


class Encoder:
    def __init__(self, cache):
        import torch
        from huggingface_hub import snapshot_download
        from tokenizers import Tokenizer
        from transformers.models.siglip.modeling_siglip import SiglipModel

        directory = snapshot_download(MODEL, revision=REVISION, cache_dir=cache,
                                      allow_patterns=["config.json", "tokenizer.json", "model.safetensors"])
        self.tokenizer = Tokenizer.from_file(str(Path(directory) / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=64)
        self.tokenizer.enable_padding(length=64, pad_id=0, pad_token="<pad>")
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.size = limits.batch_size(32, self.device) if self.device.type == "cuda" else 8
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
                out = self.model.get_image_features(pixels.float() / 127.5 - 1)
            return torch.nn.functional.normalize(out.pooler_output.float()).cpu().numpy()


def search(query, files, roots, directory, stopped, progress):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / DATABASE
    if path.is_symlink():
        raise OSError(path)
    if stopped():
        return []
    encoder = Encoder(directory / "models")
    if stopped():
        return []
    text = encoder.embed(query=query)[0]
    results = []
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS vectors (version TEXT, path TEXT, size INTEGER, "
                   "stamp INTEGER, vector BLOB, PRIMARY KEY(version,path))")
        keys = image_keys(files, roots)
        while batch := list(islice(keys, encoder.size)):
            pending, images = [], []
            for i, key in batch:
                if stopped():
                    return []
                row = db.execute("SELECT vector FROM vectors WHERE version=? AND path=? AND size=? AND stamp=?",
                                 (REVISION, *key)).fetchone()
                if row and len(row[0]) == text.size * 2:
                    vector = np.frombuffer(row[0], dtype="<f2")
                    results.append((float(vector @ text), files[i]))
                    continue
                try:
                    with Image.open(files[i]) as src:
                        rgb = ImageOps.exif_transpose(src).convert("RGB")
                        images.append(np.asarray(rgb.resize((224, 224), Image.Resampling.BILINEAR)))
                    pending.append((i, key))
                except (OSError, ValueError, Image.DecompressionBombError):
                    continue
            if images:
                vectors = encoder.embed(images=images).astype("<f2")
                with db:
                    for (i, key), vector in zip(pending, vectors, strict=True):
                        db.execute("INSERT OR REPLACE INTO vectors VALUES (?,?,?,?,?)",
                                   (REVISION, *key, vector.tobytes()))
                        results.append((float(vector @ text), files[i]))
            progress(batch[-1][0] + 1, len(files))
    results.sort(key=lambda pair: pair[0], reverse=True)
    return [(f"[{rank}]", path) for rank, (_, path) in enumerate(results[:200], 1)]
