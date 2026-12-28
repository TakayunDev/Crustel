# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Reconcile cached image rows with a completed library scan."""

import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import sleep

import numpy as np


_cleanup_lock = Lock()
_rows = {"files", "X", "V", "top_labels", "sub_labels", "tier_paths"}

# WinNT.h: OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS.
# UNPINNED alone can still describe a fully downloaded file.
_REQUIRES_DOWNLOAD = stat.FILE_ATTRIBUTE_OFFLINE | 0x40000 | 0x400000


def is_local_file(path: Path) -> bool:
    """Check availability without opening the image."""
    return local_stat(path) is not None


def local_stat(path: Path):
    try:
        info = path.stat()
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & _REQUIRES_DOWNLOAD):
        return info
    return None


def confirmed_missing(path: Path, roots: tuple[Path, ...]) -> bool:
    """An unavailable root or an I/O error is not evidence of deletion."""
    owner = max((r for r in roots if path.is_relative_to(r)),
                key=lambda r: len(r.parts), default=None)
    if owner is None or not owner.is_dir():
        return False
    try:
        path.stat()
    except FileNotFoundError:
        return owner.is_dir()
    except OSError:
        pass
    return False


def prune_archive(db, roots, present, feature):
    if not db.is_file():
        return
    original = db.stat()
    with db.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
        if not {"files", feature}.issubset(data.files):
            return
        files = data["files"]
        keep = np.ones(len(files), dtype=bool)
        for i, name in enumerate(files.tolist()):
            path = Path(name).absolute()
            if path not in present and confirmed_missing(path, roots):
                keep[i] = False
        if keep.all():
            return
        arrays = {key: data[key][keep] if key in _rows else data[key] for key in data.files}

    tmp = NamedTemporaryFile(dir=db.parent, delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            np.savez_compressed(tmp, **arrays)
        # A worker may have replaced the archive while we were compressing it.
        for attempt in range(6):
            latest = db.stat()
            if (latest.st_ino, latest.st_mtime_ns, latest.st_size) != (
                original.st_ino, original.st_mtime_ns, original.st_size
            ):
                return
            try:
                temp_path.replace(db)
                break
            except PermissionError:
                # Windows may still have the archive open for tag/category loading.
                if attempt == 5:
                    raise
                sleep(0.1 * 2**attempt)
    finally:
        temp_path.unlink(missing_ok=True)


def prune_library(db, roots, files):
    roots = tuple(root.absolute() for root in roots)
    present = {path.absolute() for path in files}
    with _cleanup_lock:
        prune_archive(db, roots, present, "X")
        prune_archive(db.with_name("visual_features.npz"), roots, present, "V")
        cache = db.with_name("semantic.sqlite3")
        if cache.is_file() and not cache.is_symlink():
            with closing(sqlite3.connect(cache)) as conn:
                removed = []
                for key, in conn.execute("SELECT DISTINCT path FROM vectors"):
                    prefix, _, relative = key.partition("/")
                    if not re.fullmatch(r"@[0-9]+", prefix) or int(prefix[1:]) >= len(roots):
                        continue
                    path = roots[int(prefix[1:])] / relative
                    if path not in present and confirmed_missing(path, roots):
                        removed.append((key,))
                with conn:
                    conn.executemany("DELETE FROM vectors WHERE path=?", removed)
        cache = db.with_name("avatar_features.sqlite3")
        if cache.is_file() and not cache.is_symlink():
            with closing(sqlite3.connect(cache)) as conn:
                paths = conn.execute("SELECT DISTINCT path FROM avatar_features")
                removed = [(p,) for p, in paths if Path(p) not in present and confirmed_missing(Path(p), roots)]
                if removed:
                    with conn:
                        conn.executemany("DELETE FROM avatar_features WHERE path=?", removed)
