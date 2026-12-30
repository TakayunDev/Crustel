# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Keep searchable tag scores without retaining the full feature matrix."""

from pathlib import Path

import numpy as np


DISPLAY_LIMIT = 8
TagIndex = dict[Path, dict[str, float]]


def matching_images(index: TagIndex, tag: str | tuple[str, ...], files: list[Path]) -> list[tuple[Path, float]]:
    """Require positive tags and reject any minus-prefixed tag on indexed images."""
    tags = (tag,) if isinstance(tag, str) else tag
    if not tags:
        return []
    required = [name for name in tags if not name.startswith("-")]
    excluded = {name[1:] for name in tags if name.startswith("-")}
    matches = []
    for path in files:
        scores = index.get(path.absolute())
        if scores is not None and excluded.isdisjoint(scores) and all(name in scores for name in required):
            matches.append((path, min((scores[name] for name in required), default=0.0)))
    if not required:
        return matches
    return sorted(matches, key=lambda match: match[1], reverse=True)


def load_image_tags(db_path: Path) -> TagIndex:
    result = {}
    with db_path.open("rb") as stream_file, np.load(stream_file, allow_pickle=False) as data:
        files = data["files"].tolist()
        names = data["tag_names"].tolist()
        # Crustel writes a C-order NPY array inside the compressed NPZ.
        with data.zip.open("X.npy") as stream:
            version = np.lib.format.read_magic(stream)
            if version == (1, 0):
                header = np.lib.format.read_array_header_1_0(stream)
            elif version == (2, 0):
                header = np.lib.format.read_array_header_2_0(stream)
            else:
                raise ValueError("Unsupported feature matrix format")
            shape, fortran, dtype = header
            if fortran or shape != (len(files), len(names)) or dtype.kind != "f":
                raise ValueError("Invalid feature matrix")
            row_bytes = len(names) * dtype.itemsize
            for start in range(0, len(files), 128):
                paths = files[start:start + 128]
                raw = stream.read(len(paths) * row_bytes)
                rows = np.frombuffer(raw, dtype=dtype).reshape(len(paths), len(names))
                for path, row in zip(paths, rows):
                    hits = np.flatnonzero(row >= 0.35)
                    ranked = hits[np.argsort(-row[hits], kind="stable")]
                    result[Path(path).absolute()] = {names[i]: float(row[i]) for i in ranked}
    return result
