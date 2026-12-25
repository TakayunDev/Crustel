# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Incremental grouping of the dominant avatar in each indexed image."""

from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np

from crustel.core.library_cache import is_local_file


def database(directory):
    path = directory / "face_groups.sqlite3"
    if path.is_symlink():
        raise OSError(path)
    return path


def image_keys(files, roots):
    roots = sorted(enumerate(Path(p).absolute() for p in roots),
                   key=lambda pair: len(pair[1].parts), reverse=True)
    for i, path in enumerate(files):
        path = path.absolute()
        if not is_local_file(path):
            continue
        for n, root in roots:
            if path.is_relative_to(root):
                try:
                    stat = path.stat()
                except OSError:
                    break
                yield i, (f"@{n}/{path.relative_to(root).as_posix()}", stat.st_size, stat.st_mtime_ns)
                break


def assign(vectors, previous, next_id, threshold=0.86):
    """Seed centroids from existing memberships, then assign only new pictures."""
    ids = list(dict.fromkeys(g for g in previous if g is not None))
    lookup = {g: i for i, g in enumerate(ids)}
    capacity = max(32, len(ids))
    sums = np.zeros((capacity, vectors.shape[1]), dtype=np.float32)
    for group, vector in zip(previous, vectors):
        if group is not None:
            sums[lookup[group]] += vector
    centers = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-8)
    result = list(previous)
    for i, vector in enumerate(vectors):
        if previous[i] is not None:
            continue
        scores = np.einsum("ij,j->i", centers[:len(ids)], vector)
        best = int(scores.argmax()) if ids else 0
        if not ids or scores[best] < threshold:
            best = len(ids)
            if best == len(sums):
                sums = np.vstack((sums, np.zeros_like(sums)))
                centers = np.vstack((centers, np.zeros_like(centers)))
            ids.append(next_id)
            next_id += 1
        result[i] = ids[best]
        sums[best] += vector
        centers[best] = sums[best] / max(np.linalg.norm(sums[best]), 1e-8)
    return result


def memberships(db, model):
    return {(p, size, stamp): group for p, size, stamp, group in db.execute(
        "SELECT path,size,stamp,group_id FROM members WHERE model=?", (model,))}


def classify(files, directory, model, roots):
    from crustel.analysis.avatar_features import load_avatars

    vectors, mask = load_avatars(files, directory, model)
    keys = {i: key for i, key in image_keys(files, roots) if mask[i]}
    with closing(sqlite3.connect(database(directory))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS members (model TEXT, path TEXT, size INTEGER, "
                   "stamp INTEGER, group_id INTEGER, PRIMARY KEY(model,path))")
        db.execute("CREATE TABLE IF NOT EXISTS names (group_id INTEGER PRIMARY KEY, name TEXT)")
        old = memberships(db, model)
        start = db.execute("SELECT coalesce(max(group_id),0)+1 FROM "
                           "(SELECT group_id FROM members UNION ALL SELECT group_id FROM names)").fetchone()[0]
        groups = assign(vectors[list(keys)], [old.get(k) for k in keys.values()], start)
        db.executemany("INSERT OR REPLACE INTO members VALUES (?,?,?,?,?)",
                       ((model, *key, group) for key, group in zip(keys.values(), groups)))


def albums(settings):
    archive = Path(settings.db_path())
    path = database(archive.parent)
    if not path.is_file() or not archive.is_file():
        return {}
    with np.load(archive, allow_pickle=False) as data:
        files = list(map(Path, data["files"].tolist()))
    with closing(sqlite3.connect(path)) as db:
        old = memberships(db, settings.tag_model)
        names = dict(db.execute("SELECT group_id,name FROM names"))
    result = {}
    for i, key in image_keys(files, settings.image_roots):
        group = old.get(key)
        if group is not None:
            result.setdefault(group, (names.get(group, ""), []))[1].append(files[i])
    return result


def rename(settings, group, name):
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("INSERT OR REPLACE INTO names VALUES (?,?)", (group, name.strip()))
