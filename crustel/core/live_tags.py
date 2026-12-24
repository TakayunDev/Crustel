# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Share completed feature batches without replacing the saved database."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import numpy as np

from crustel.core.image_tags import load_image_tags


READY = "CRUSTEL_TAG_BATCH "


class LiveTags:
    def __init__(self, settings, *, rebuild=False):
        self.settings = settings
        self.rebuild = rebuild
        self.directory = TemporaryDirectory(prefix="crustel-tags-", ignore_cleanup_errors=True)
        self.folder = Path(self.directory.name)
        self.index = {}

    def read(self, number):
        return load_image_tags(self.folder / f"{number}.npz")


def publish(folder, number, paths, rows, names):
    target = Path(folder) / f"{number}.npz"
    pending = target.with_suffix(".tmp")
    with pending.open("wb") as stream:
        np.savez_compressed(stream, files=list(map(str, paths)), X=rows, tag_names=names)
    pending.replace(target)
    print(f"{READY}{number}", flush=True)


def snapshot(cache_path, folder):
    """Read immutable batches and fill in unprocessed paths from the previous run."""
    chunks = sorted(Path(folder).glob("*.npz"), key=lambda p: int(p.stem))
    files, matrices = [], []
    for chunk in chunks:
        with np.load(chunk, allow_pickle=False) as data:
            if not files:
                names = data["tag_names"]
            files.extend(map(Path, data["files"].tolist()))
            matrices.append(data["X"])
    if files and cache_path.is_file():
        seen = set(files)
        try:
            with np.load(cache_path, allow_pickle=False) as data:
                if "tag_names" in data and np.array_equal(data["tag_names"], names):
                    old = list(map(Path, data["files"].tolist()))
                    keep = [i for i, path in enumerate(old) if path not in seen and path.is_file()]
                    if keep:
                        matrices.append(data["X"][keep])
                        files.extend(old[i] for i in keep)
        except (OSError, ValueError, KeyError, IndexError, EOFError, BadZipFile):
            pass
    return (files, np.concatenate(matrices)) if files else None
