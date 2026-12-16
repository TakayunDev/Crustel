"""Build compact viewer labels without retaining the full feature matrix."""

from pathlib import Path

import numpy as np


def load_image_tags(db_path: Path) -> dict[Path, str]:
    result = {}
    with np.load(db_path, allow_pickle=False) as data:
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
                    best = hits[np.argsort(-row[hits], kind="stable")[:8]]
                    result[Path(path).absolute()] = "   ·   ".join(
                        f"{names[i]} {float(row[i]):.0%}" for i in best
                    )
    return result
