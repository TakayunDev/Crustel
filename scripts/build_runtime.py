# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0
"""Build deterministic release assets from the locked Windows environment."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def build(site, output, variant, limit=1_800_000_000):
    groups = [[]]
    size = 0
    for folder in sorted(site.iterdir()):
        if not (folder.name in {"torch", "torchvision", "torchgen", "functorch",
                                "torchvision.libs", "nvidia", "cuda"}
                or (folder.name.endswith(".dist-info") and
                    folder.name.startswith(("torch-", "torchvision-", "nvidia_", "cuda_")))):
            continue
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            length = path.stat().st_size
            if size and size + length > limit:
                groups.append([])
                size = 0
            groups[-1].append(path)
            size += length
    output.mkdir(parents=True, exist_ok=True)
    parts = []
    for index, files in enumerate(groups):
        target = output / f"runtime-{variant}-{index}.zip"
        with ZipFile(target, "w") as archive:
            for path in files:
                info = ZipInfo(path.relative_to(site).as_posix())
                info.compress_type = ZIP_DEFLATED
                info.compress_level = 1
                with path.open("rb") as src, archive.open(info, "w") as dest:
                    shutil.copyfileobj(src, dest, 1024**2)
        with target.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        parts.append(dict(name=target.name, size=target.stat().st_size, sha256=digest))
    (output / f"{variant}.json").write_text(json.dumps(parts), encoding="utf-8")


if __name__ == "__main__":
    site = Path(sys.prefix) / "Lib/site-packages"
    variant = "gpu" if (site / "torch/lib/torch_cuda.dll").exists() else "cpu"
    if not (site / "torch/lib/torch_cpu.dll").is_file():
        raise RuntimeError("Missing PyTorch")
    if not (site / "torchvision/__init__.py").is_file():
        raise RuntimeError("Missing torchvision")
    build(site, Path(sys.argv[1]), variant)
