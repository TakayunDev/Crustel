# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Stable per-image and per-face IDs, with incremental grouping across images."""

from collections import Counter
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from typing import NamedTuple

import numpy as np

from crustel.core.library_cache import local_stat
from crustel.analysis import avatar_matching as matching
from crustel.analysis.face_query import name_key


def database(directory):
    path = directory / "face_groups.sqlite3"
    if path.is_symlink():
        raise OSError(path)
    return path


def image_keys(files, roots, *, batch_stat=False):
    roots = sorted(enumerate(Path(p).absolute() for p in roots),
                   key=lambda pair: len(pair[1].parts), reverse=True)
    directory = None
    entries = {}
    for i, path in enumerate(files):
        path = path.absolute()
        # On Windows scandir carries size, timestamps and cloud attributes.
        # Album paths are sorted, so one listing replaces thousands of opens.
        if batch_stat and os.name == "nt" and directory != path.parent:
            directory = path.parent
            try:
                with os.scandir(directory) as listing:
                    entries = {entry.name: entry for entry in listing}
            except OSError:
                entries = {}
        stat = local_stat(entries.get(path.name, path))
        if stat is None:
            continue
        for n, root in roots:
            if path.is_relative_to(root):
                yield i, (f"@{n}/{path.relative_to(root).as_posix()}", stat.st_size, stat.st_mtime_ns)
                break


NAMED_CENTER_MIN = 0.75
NAMED_EXAMPLE_MIN = 0.90
MERGE_CENTER_MIN = 0.80


def assign(vectors, previous, next_id, threshold=0.86, *, named=()):
    """Seed centroids from existing memberships, then assign only new pictures."""
    ids = list(dict.fromkeys(g for g in previous if g is not None))
    lookup = {g: i for i, g in enumerate(ids)}
    capacity = max(32, len(ids))
    sums = np.zeros((capacity, vectors.shape[1]), dtype=np.float32)
    examples = {}
    for row, (group, vector) in enumerate(zip(previous, vectors)):
        if group is not None:
            sums[lookup[group]] += vector
            if group in named:
                examples.setdefault(lookup[group], []).append(row)
    # Use only established members as examples, never predictions from this batch.
    named_indices = np.array(list(examples), dtype=np.intp)
    references = {}
    centers = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-8)
    result = list(previous)
    for i, vector in enumerate(vectors):
        if previous[i] is not None:
            continue
        scores = np.einsum("ij,j->i", centers[:len(ids)], vector)
        best = int(scores.argmax()) if ids else 0
        matched = bool(ids) and scores[best] >= threshold
        if not matched and examples:
            # Merged groups can contain several distinct looks. Require both
            # a close individual match and support from the group centroid.
            closest = -1.
            for candidate in named_indices[scores[named_indices] >= NAMED_CENTER_MIN]:
                if candidate not in references:
                    references[candidate] = vectors[examples[candidate]]
                similarity = np.einsum("ij,j->i", references[candidate], vector).max()
                if similarity >= NAMED_EXAMPLE_MIN and similarity > closest:
                    best, closest, matched = candidate, similarity, True
        if not matched:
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


class Face(NamedTuple):
    id: int
    image_id: int
    box: tuple[int, int, int, int]
    score: float
    group: int


class Albums(dict):
    def __init__(self):
        super().__init__()
        self.faces = {}
        self.covers = {}
        self.pins = {}
        self.avatar_names = {}
        self.avatar_details = {}
        self.representatives = {}
        self.added = {}
        self.stamps = {}
        self.vectors = None
        self.decisions = {}

    def remove_faces(self, group, path=None, face=None):
        self.representatives.pop(group, None)
        if face is None or self.pins.get(group) == face.id:
            self.pins.pop(group, None)
        paths = self[group][1]
        for photo in paths if face is None else [path]:
            if photo in self.faces:
                self.faces[photo] = [f for f in self.faces[photo]
                                     if f.group != group or (face is not None and f.id != face.id)]
                if not self.faces[photo]:
                    self.stamps.pop(photo, None)
        if face is not None:
            self.covers[group].remove((path, face.box))
            if not any(f.group == group for f in self.faces[path]):
                paths.remove(path)
        if face is None or not paths:
            self.avatar_names.pop(group, None)
            self.avatar_details.pop(group, None)
            del self[group]
            self.covers.pop(group, None)
        self.vectors = None

    def move_face(self, path, face, target):
        source = face.group
        self.representatives.pop(source, None)
        self.representatives.pop(target, None)
        if self.pins.get(source) == face.id:
            self.pins.pop(source, None)
        rows = self.faces[path]
        rows[rows.index(face)] = face._replace(group=target)
        if not any(f.group == source for f in rows):
            self[source][1].remove(path)
            if not self[source][1]:
                self.avatar_names.pop(source, None)
                self.avatar_details.pop(source, None)
                del self[source]
        cover = (path, face.box)
        self.covers[source].remove(cover)
        if not self.covers[source]:
            del self.covers[source]
        if path not in self[target][1]:
            self[target][1].append(path)
        self.covers.setdefault(target, []).append(cover)
        self.vectors = None

    def combine(self, groups, target):
        """Mirror a committed merge without rescanning all image files."""
        ordered = [target, *(group for group in groups if group != target)]
        for group in ordered:
            self.representatives.pop(group, None)
        paths = list(dict.fromkeys(p for group in ordered for p in self[group][1]))
        sources = set(groups) - {target}
        covers = [cover for group in ordered for cover in self.covers.get(group, ())]
        for path in paths:
            if path in self.faces:
                self.faces[path] = [face._replace(group=target) if face.group in sources else face
                                    for face in self.faces[path]]
        if self.vectors is not None:
            parts = [self.vectors.pop(g) for g in ordered if g in self.vectors]
            if parts:
                self.vectors[target] = np.sum(parts, axis=0)
        for group in sources:
            self.pins.pop(group, None)
            self.avatar_names.pop(group, None)
            self.avatar_details.pop(group, None)
            del self[group]
            self.covers.pop(group, None)
        self[target] = self[target][0], paths
        if covers:
            self.covers[target] = covers


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS face_decisions (model TEXT, source INTEGER, target INTEGER, "
               "source_face INTEGER, target_face INTEGER, decision TEXT, PRIMARY KEY(model,source,target))")
    db.execute("CREATE TABLE IF NOT EXISTS members (model TEXT, path TEXT, size INTEGER, "
               "stamp INTEGER, group_id INTEGER, PRIMARY KEY(model,path))")
    db.execute("CREATE TABLE IF NOT EXISTS names (group_id INTEGER PRIMARY KEY, name TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS avatar_names (group_id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS avatar_group_details (group_id INTEGER PRIMARY KEY, "
               "original TEXT NOT NULL, features TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS images (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "model TEXT, path TEXT, size INTEGER, stamp INTEGER, face_count INTEGER, UNIQUE(model,path))")
    db.execute("CREATE TABLE IF NOT EXISTS face_rescans (image_id INTEGER PRIMARY KEY "
               "REFERENCES images(id) ON DELETE CASCADE)")
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS face_pins (group_id INTEGER PRIMARY KEY, "
               "face_id INTEGER REFERENCES faces(id) ON DELETE CASCADE)")
    db.execute("CREATE TABLE IF NOT EXISTS faces (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "image_id INTEGER REFERENCES images(id) ON DELETE CASCADE, ordinal INTEGER, "
               "x0 INTEGER,y0 INTEGER,x1 INTEGER,y1 INTEGER,score REAL,group_id INTEGER, UNIQUE(image_id,ordinal))")
    db.execute("CREATE TABLE IF NOT EXISTS face_feedback (face_id INTEGER PRIMARY KEY "
               "REFERENCES faces(id) ON DELETE CASCADE, trust INTEGER NOT NULL)")


def _trust(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_feedback'").fetchone():
        return {}
    return dict(db.execute("SELECT face_id,trust FROM face_feedback"))


def _confirm(db, ids):
    old = _trust(db)
    changes = {fid: old.get(fid) for fid in ids if old.get(fid) != 1}
    db.executemany("INSERT OR REPLACE INTO face_feedback VALUES (?,1)", ((fid,) for fid in changes))
    return changes


def _restore_trust(db, changes):
    db.executemany("DELETE FROM face_feedback WHERE face_id=?", ((fid,) for fid in changes))
    db.executemany("INSERT INTO face_feedback VALUES (?,?)",
                   ((fid, value) for fid, value in changes.items() if value is not None))


def records(db, model):
    return {(path, size, stamp): image_id for image_id, path, size, stamp in db.execute(
        "SELECT id,path,size,stamp FROM images WHERE model=?", (model,))}


def match_prior(prior, boxes, *, strict=False):
    """Inherit groups for new boxes from one image's previous faces.

    prior is [(box, group)], boxes are the new detection boxes. Matching is
    greedy one-to-one by center distance, because a detector change can move
    a box by hundreds of pixels (the old WD estimate was ~900px wide and
    off-center), so exact-box or IoU-only matching would lose every name
    and merge. A pair is accepted when the centers are close relative to
    the larger box, the new center lies inside the old box, or they overlap.
    """
    def center(box):
        return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    def side(box):
        return max(box[2] - box[0], box[3] - box[1], 1)

    pairs = []
    for old_index, (old_box, _) in enumerate(prior):
        ox, oy = center(old_box)
        for new_index, box in enumerate(boxes):
            nx, ny = center(box)
            distance = ((nx - ox) ** 2 + (ny - oy) ** 2) ** 0.5
            reach = max(side(old_box), side(box))
            inside = old_box[0] <= nx < old_box[2] and old_box[1] <= ny < old_box[3]
            overlap = (max(0, min(box[2], old_box[2]) - max(box[0], old_box[0]))
                       * max(0, min(box[3], old_box[3]) - max(box[1], old_box[1])))
            union = ((box[2] - box[0]) * (box[3] - box[1])
                     + (old_box[2] - old_box[0]) * (old_box[3] - old_box[1]) - overlap)
            if strict and overlap < 0.4 * union:
                continue
            if distance <= 0.75 * reach or inside or overlap >= 0.1 * union:
                pairs.append((distance / reach, old_index, new_index))
    result = [None] * len(boxes)
    used = set()
    for _, old_index, new_index in sorted(pairs):
        if old_index in used or result[new_index] is not None:
            continue
        used.add(old_index)
        result[new_index] = prior[old_index][1]
    return result


def serve():
    """Process face analysis independently of the picker's persistent search index."""
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true", required=True)
    parser.add_argument("--db", type=Path, required=True)
    directory = parser.parse_args().db.parent
    for request in sys.stdin:
        classify_request(directory, json.loads(request))
        print("CRUSTEL_SEARCH_DONE", flush=True)


def classify_request(directory, args):
    import os
    from crustel.core.app_logic import scan_images_and_groups
    from crustel.core.config_manager import DEFAULT_TAG_MODEL, TAG_MODELS

    model = os.environ.get("CRUSTEL_FACE_MODEL") or os.environ.get("CRUSTEL_TAG_MODEL", DEFAULT_TAG_MODEL)
    roots = tuple(map(Path, args["faces"]))
    files, _, _ = scan_images_and_groups(roots)
    directory.mkdir(parents=True, exist_ok=True)
    classify(files, directory, model if model in TAG_MODELS else DEFAULT_TAG_MODEL, roots,
             rebuild=args.get("rebuild", False))


def _next_group_id(db):
    return db.execute("SELECT coalesce(max(group_id),0)+1 FROM "
                      "(SELECT group_id FROM members UNION ALL SELECT group_id FROM names "
                      "UNION ALL SELECT group_id FROM avatar_names "
                      "UNION ALL SELECT group_id FROM avatar_group_details "
                      "UNION ALL SELECT group_id FROM faces)").fetchone()[0]


def _assign_new(db, entries, previous, matches, start):
    """Existing groups are immutable. Only learn from the pre-scan snapshot."""
    if None not in previous:
        return previous, set()
    names = {g: name for g, name in db.execute("SELECT group_id,name FROM names WHERE trim(name) != ''")}
    aliases = dict(db.execute("SELECT group_id,name FROM avatar_names"))
    trust = _trust(db)
    waiting = {}
    examples, queries, indices, anonymous = [], [], [], []
    result = previous.copy()
    for k, ((i, n, detection), group) in enumerate(zip(entries, previous)):
        if group is None:
            indices.append(k)
            queries.append(matching.Example(0, detection.vector, detection.outfit))
        elif group not in names:
            anonymous.append(k)
        elif matching.unsorted(aliases.get(group, "")):
            waiting[name_key(names[group])] = group
        else:
            match = matches[i][n]
            weight = trust.get(match[1], 0) if match else 0
            examples.append(matching.Example(group, detection.vector, detection.outfit, weight))

    automatic = set()
    for k, (head, adjusted) in zip(indices, matching.rank(examples, queries)):
        person, group = matching.identify(names, head, adjusted)
        if not person:
            continue
        if group is None:
            if person not in waiting:
                from crustel.core.i18n_manager import t
                waiting[person] = start
                name = next(names[g] for g in head if name_key(names[g]) == person)
                db.execute("INSERT INTO names VALUES (?,?)", (start, name))
                db.execute("INSERT INTO avatar_names VALUES (?,?)", (start, t("faces.unsorted")))
                start += 1
            group = waiting[person]
        result[k] = group
        automatic.add(entries[k][:2])
    # An uncertain person must not fall back to a named centroid.
    remaining = [k for k in indices if result[k] is None]
    if remaining:
        subset = anonymous + remaining
        vectors = np.stack([entries[k][2].vector for k in subset]).astype(np.float32)
        for k, group in zip(subset, assign(vectors, [previous[k] for k in subset], start)):
            result[k] = group
    return result, automatic


def classify(files, directory, model, roots, *, rebuild=False):
    from crustel.analysis.avatar_features import cache_version, load_detections

    indexed = dict(image_keys(files, roots))
    with closing(sqlite3.connect(database(directory))) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        schema(db)
        old = records(db, model)
        # Boxes from an older detector stay until faces are re-run once.
        # The version check makes a plain analysis do that migration (with
        # group inheritance below) instead of requiring a full rebuild.
        version = cache_version(model)
        row = db.execute("SELECT value FROM meta WHERE key=?",
                         (f"detector:{model}",)).fetchone()
        stale = row is None or row[0] != version
        pending = {row[0] for row in db.execute("SELECT image_id FROM face_rescans")}
        refresh = {i for i, key in indexed.items() if old.get(key) in pending}
        if not refresh and not rebuild and not stale and all(key in old for key in indexed.values()):
            return

        # A missing row means decode failed. An empty row is a completed zero-face scan.
        rows = load_detections(files, directory, model, rebuild=rebuild, refresh=refresh)
        db.execute("BEGIN IMMEDIATE")
        old = records(db, model)
        legacy = memberships(db, model)
        prior = {}
        for image, x, y, r, b, group, fid, ordinal in db.execute(
                "SELECT image_id,x0,y0,x1,y1,group_id,faces.id,ordinal FROM faces "
                "JOIN images ON images.id=image_id WHERE model=? ORDER BY image_id,ordinal",
                (model,)):
            prior.setdefault(image, []).append(((x, y, r, b), (group, fid, ordinal)))
        start = _next_group_id(db)
        entries = [(i, n, face) for i in indexed for n, face in enumerate(rows.get(i, ()))]
        matches = {}
        for i, key in indexed.items():
            boxes = [face.box for face in rows.get(i, ())]
            matches[i] = match_prior(prior.get(old.get(key), ()), boxes, strict=i in refresh)
        previous = []
        for i, n, _ in entries:
            match = matches[i][n]
            # Legacy single-head classification predates the per-detection table.
            legacy_group = legacy.get(indexed[i]) if n == 0 and indexed[i] not in old else None
            previous.append(match[0] if match else legacy_group)
        assigned, automatic = _assign_new(db, entries, previous, matches, start)
        groups = {(i, n): group for (i, n, _), group in zip(entries, assigned)}
        for i, key in indexed.items():
            if i not in rows or (key in old and i not in refresh and not rebuild and not stale):
                continue
            if key in old:
                image_id = old[key]
            else:
                db.execute("DELETE FROM images WHERE model=? AND path=?", (model, key[0]))
                image_id = db.execute("INSERT INTO images(model,path,size,stamp,face_count) VALUES (?,?,?,?,?)",
                                      (model, *key, len(rows[i]))).lastrowid
            # A detection's ordinal is not its identity. Keep IDs even if the
            # detector returns faces in a different order on a later rebuild.
            existing = prior.get(image_id, ())
            ordinal = max((data[2] for _, data in existing), default=-1) + 1
            if existing and i not in refresh:
                kept = {match[1] for match in matches[i] if match}
                db.executemany("DELETE FROM faces WHERE id=?",
                               ((fid,) for _, (_, fid, _) in existing if fid not in kept))
            for n, face in enumerate(rows[i]):
                match = matches[i][n]
                if match:
                    db.execute("UPDATE faces SET x0=?,y0=?,x1=?,y1=?,score=? WHERE id=?",
                               (*face.box, face.score, match[1]))
                else:
                    inserted = db.execute("INSERT INTO faces(image_id,ordinal,x0,y0,x1,y1,score,group_id) "
                               "VALUES (?,?,?,?,?,?,?,?)", (image_id, ordinal, *face.box, face.score, groups[i, n]))
                    if (i, n) in automatic:
                        db.execute("INSERT INTO face_feedback VALUES (?,-1)", (inserted.lastrowid,))
                    ordinal += 1
            if key in old:
                recount(db, image_id)
            if i in refresh:
                db.execute("DELETE FROM face_rescans WHERE image_id=?", (image_id,))
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (f"detector:{model}", version))


def _face_model(settings):
    return getattr(settings, "face_model", "") or settings.tag_model


def _decisions(db, model):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_decisions'").fetchone():
        return {}
    # Group numbers can be reused. Only retain decisions while both original
    # groups still contain their identifying face.
    return {(s, t): action for s, t, action in db.execute(
        "SELECT source,target,decision FROM face_decisions d "
        "JOIN faces a ON a.id=d.source_face AND a.group_id=d.source "
        "JOIN faces b ON b.id=d.target_face AND b.group_id=d.target "
        "WHERE d.model=? ORDER BY d.rowid", (model,))}


def clear_decisions(settings, albums, pairs):
    model = _face_model(settings)
    pairs = tuple(pairs)
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.executemany("DELETE FROM face_decisions WHERE model=? AND source=? AND target=?",
                       ((model, *pair) for pair in pairs))
    for pair in pairs:
        albums.decisions.pop(pair, None)


def set_decision(settings, albums, pair, action):
    if action is None:
        return clear_decisions(settings, albums, [pair])
    if action not in ("different", "hold"):
        raise ValueError(action)
    model = _face_model(settings)
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        ids = []
        for group in pair:
            fid = next(f.id for path in albums[group][1] for f in albums.faces.get(path, ()) if f.group == group)
            if not db.execute("SELECT 1 FROM faces JOIN images ON image_id=images.id "
                              "WHERE faces.id=? AND group_id=? AND model=?", (fid, group, model)).fetchone():
                raise ValueError("Face groups changed. Reload the library and try again.")
            ids.append(fid)
        db.execute("INSERT OR REPLACE INTO face_decisions VALUES (?,?,?,?,?,?)", (model, *pair, *ids, action))
    albums.decisions.pop(pair, None)
    albums.decisions[pair] = action


def albums(settings):
    archive = Path(settings.db_path())
    path = database(archive.parent)
    result = Albums()
    if not path.is_file():
        return result
    with closing(sqlite3.connect(path)) as db:
        old = memberships(db, _face_model(settings))
        result.decisions = _decisions(db, _face_model(settings))
        names = dict(db.execute("SELECT group_id,name FROM names"))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='avatar_names'").fetchone():
            result.avatar_names = dict(db.execute("SELECT group_id,name FROM avatar_names"))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='avatar_group_details'").fetchone():
            result.avatar_details = {g: dict(original=original, features=features)
                                     for g, original, features in db.execute(
                                         "SELECT group_id,original,features FROM avatar_group_details")}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_pins'").fetchone():
            result.pins = dict(db.execute("SELECT p.group_id,face_id FROM face_pins p "
                                          "JOIN faces f ON f.id=p.face_id AND f.group_id=p.group_id"))
        images = {}
        detections = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='images'").fetchone():
            images = records(db, _face_model(settings))
            for fid, iid, x, y, r, b, score, group in db.execute(
                    "SELECT faces.id,image_id,x0,y0,x1,y1,score,group_id FROM faces "
                    "JOIN images ON images.id=image_id WHERE model=? ORDER BY image_id,ordinal",
                    (_face_model(settings),)):
                detections.setdefault(iid, []).append(Face(fid, iid, (x, y, r, b), score, group))
    # Face-only analysis can include photos that have no category archive yet.
    roots = settings.image_roots
    files = []
    for name in sorted({key[0] for key in images} | {key[0] for key in old}):
        prefix, _, relative = name.partition("/")
        if not prefix.startswith("@") or not prefix[1:].isdigit() or int(prefix[1:]) >= len(roots):
            continue
        if not relative or ":" in relative or "\\" in relative or ".." in relative.split("/") or relative.startswith("/"):
            continue
        files.append(roots[int(prefix[1:])] / relative)
    for i, key in image_keys(files, roots, batch_stat=len(files) >= 128):
        photo = files[i]
        if key in images:
            result.added[photo] = images[key]
            faces = result.faces[photo] = detections.get(images[key], [])
            if faces:
                result.stamps[photo] = (key[2], key[1])
            for face in faces:
                result.covers.setdefault(face.group, []).append((photo, face.box))
            groups = dict.fromkeys(face.group for face in faces)
        else:
            groups = [old[key]] if old.get(key) is not None else []
        for group in groups:
            result.setdefault(group, (names.get(group, ""), []))[1].append(photo)
    return result


def match_cached_faces(faces, detections):
    """Match within one photo before filtering groups. Reject ambiguous overlaps."""
    by_box = {}
    for face in faces:
        by_box.setdefault(face.box, []).append(face)
    counts = Counter(d.box for d in detections)
    for detection in detections:
        exact = by_box.get(detection.box)
        if exact:
            if len(exact) == counts[detection.box] == 1:
                yield exact[0], detection
    if counts.keys() <= by_box.keys():
        return

    # Exact matches reserve their rows. Include them as competitors so a
    # nearby detection cannot silently take the place of a missing face.
    candidates = []
    face_hits = Counter()
    box_hits = Counter()
    for face in faces:
        x, y, r, b = face.box
        for detection in detections:
            left, top, right, bottom = detection.box
            overlap = max(0, min(r, right) - max(x, left)) * max(0, min(b, bottom) - max(y, top))
            union = (r - x) * (b - y) + (right - left) * (bottom - top) - overlap
            if union <= 0 or overlap < 0.50 * union:
                continue
            face_hits[face.id] += 1
            box_hits[detection.box] += 1
            if overlap >= 0.85 * union and face.box not in counts and detection.box not in by_box:
                candidates.append((face, detection))
    for face, detection in candidates:
        if face_hits[face.id] == box_hits[detection.box] == 1:
            yield face, detection


def _cached_faces(settings, albums, *, group=None, include_outfit=False):
    """Read existing embeddings only. Match by box, never by photo alone."""
    from crustel.analysis.avatar_features import cache_version, unpack

    path = settings.cache_path() / "avatar_features.sqlite3"
    if not path.is_file() or path.is_symlink():
        return
    version = cache_version(_face_model(settings), getattr(settings, "face_detector", None))
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        for photo in albums.stamps if group is None else albums[group][1]:
            if photo not in albums.stamps:
                continue
            stamp, size = albums.stamps[photo]
            row = db.execute("SELECT vector FROM avatar_features WHERE model=? AND path=? AND stamp=? AND size=?",
                             (version, str(photo), stamp, size)).fetchone()
            if not row:
                # Until faces are re-run, old boxes still match v2 cache rows.
                row = db.execute("SELECT vector FROM avatar_features WHERE model=? AND path=? AND stamp=? AND size=?",
                                 ("v2:" + _face_model(settings), str(photo), stamp, size)).fetchone()
            if not row or not row[0]:
                continue
            for face, detection in match_cached_faces(albums.faces[photo], unpack(row[0])):
                if group is None or face.group == group:
                    vector = detection.vector.astype(np.float32)
                    yield (face, vector, detection.outfit) if include_outfit else (face, vector)


def group_vectors(settings, albums):
    totals = {}
    for face, vector in _cached_faces(settings, albums):
        if face.group not in totals:
            totals[face.group] = vector
        else:
            totals[face.group] += vector
    return totals


class MergeCandidate(NamedTuple):
    source: int
    target: int
    similarity: float
    automatic: bool


def suggest_merges(settings, albums):
    """Score intact groups against a fixed set of named groups, without inference."""
    model = _face_model(settings)
    path = database(settings.cache_path())
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        counts = Counter(g for g, in db.execute(
            "SELECT group_id FROM faces JOIN images ON image_id=images.id WHERE model=?", (model,)))
        excluded = {g for g, in db.execute("SELECT group_id FROM members WHERE model=?", (model,))}
    vectors = {}
    for face, vector in _cached_faces(settings, albums):
        norm = np.linalg.norm(vector)
        if np.isfinite(norm) and norm > 0:
            vectors.setdefault(face.group, []).append(vector / norm)
    # Partial named groups still compete, but never move an unscored source face.
    samples = {g: np.stack(v) for g, v in vectors.items() if g in albums}
    named = [g for g in samples if albums[g][0].strip() and not matching.unsorted(albums.avatar_names.get(g, ""))]
    sources = [g for g in samples if not albums[g][0].strip()
               and len(samples[g]) == counts[g] and g not in excluded]
    if not named or not sources:
        return []
    centers = np.stack([samples[g].mean(axis=0) for g in named])
    centers /= np.maximum(np.linalg.norm(centers, axis=1, keepdims=True), 1e-8)
    results = []
    for group in sources:
        scores = np.einsum("ij,kj->ik", samples[group], centers)
        winners = scores.argmax(axis=1)
        if not np.all(winners == winners[0]):
            continue
        target = named[winners[0]]
        if albums.decisions.get((group, target)) == "different":
            continue
        top = scores[:, winners[0]]
        minimum = float(top.min())
        if minimum < .78:
            continue
        margin = len(named) == 1 or np.all(top - np.partition(scores, -2, axis=1)[:, -2] >= .03)
        automatic = (group not in albums.pins and minimum >= MERGE_CENTER_MIN and margin
                     and all(np.einsum("ij,j->i", samples[target], v).max() >= .88
                             for v in samples[group]))
        results.append(MergeCandidate(group, target, minimum, bool(automatic)))
    return sorted(results, key=lambda c: (not c.automatic, -c.similarity, c.source))


def similarity_scores(vectors, anchor):
    if anchor not in vectors:
        return {}
    reference = vectors[anchor]
    reference = reference / max(np.linalg.norm(reference), 1e-8)
    return {group: float(np.clip(np.dot(vector, reference) / max(np.linalg.norm(vector), 1e-8), -1, 1))
            for group, vector in vectors.items()}


def recount(db, image_id):
    db.execute("UPDATE images SET face_count=(SELECT count(*) FROM faces WHERE image_id=?) WHERE id=?",
               (image_id, image_id))


def delete_faces(settings, group, face=None):
    """Delete one detection or a whole group, scheduling a fresh detection pass."""
    model = _face_model(settings)
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        sql = ("DELETE FROM faces WHERE group_id=? AND image_id IN "
               "(SELECT id FROM images WHERE model=?)")
        params = (group, model)
        if face is not None:
            sql += " AND id=? AND image_id=? AND x0=? AND y0=? AND x1=? AND y1=?"
            params += (face.id, face.image_id, *face.box)
        affected = {row[0] for row in db.execute(sql + " RETURNING image_id", params)}
        if face is not None and not affected:
            raise ValueError("Face changed. Reload the library and try again.")
        if face is None:
            db.execute("DELETE FROM members WHERE model=? AND group_id=?", (model, group))
        for image_id in affected:
            recount(db, image_id)
            db.execute("INSERT OR IGNORE INTO face_rescans VALUES (?)", (image_id,))
            db.execute("DELETE FROM members WHERE model=? AND path=(SELECT path FROM images WHERE id=?)",
                       (model, image_id))
        for table in ("names", "avatar_names", "avatar_group_details"):
            db.execute(f"DELETE FROM {table} WHERE group_id=? AND NOT EXISTS "
                       "(SELECT 1 FROM faces WHERE group_id=?) AND NOT EXISTS "
                       "(SELECT 1 FROM members WHERE group_id=?)", (group, group, group))


def avatar_scores(settings, albums, group, anchor, *, with_count=False):
    vectors = {face.id: vector for face, vector in _cached_faces(settings, albums, group=group)}
    scores = similarity_scores(vectors, anchor)
    return (scores, len(vectors)) if with_count else scores


def avatar_candidates(settings, albums, group, threshold=0.86, cached=None):
    """Preview clusters without writing anything. Keep unscored faces in the source."""
    if cached is None:
        rows = list(_cached_faces(settings, albums, group=group))
        if not rows:
            return None, []
        vectors = np.stack([vector for _, vector in rows])
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-8)
        cached = [face.id for face, _ in rows], vectors
    ids, vectors = cached
    if len(ids) < 2:
        return cached, []
    labels = assign(vectors, [None] * len(ids), 0, threshold)
    clusters = {}
    for fid, cluster in zip(ids, labels):
        clusters.setdefault(cluster, set()).add(fid)
    return cached, sorted(clusters.values(), key=len, reverse=True)


def avatar_destination_scores(settings, albums, source):
    """Score every eligible destination within one person, including weak matches."""
    name = name_key(albums[source][0])
    if not name:
        return {}
    with closing(sqlite3.connect(database(settings.cache_path()).absolute().as_uri() + "?mode=ro", uri=True)) as db:
        trust = _trust(db)
    examples, queries, ids = [], [], []
    for group, (person, _) in albums.items():
        if name_key(person) != name:
            continue
        if group != source and matching.unsorted(albums.avatar_names.get(group, "")):
            continue
        for face, vector, outfit in _cached_faces(settings, albums, group=group, include_outfit=True):
            sample = matching.Example(group, vector, outfit, trust.get(face.id, 0))
            if group == source:
                queries.append(sample)
                ids.append(face.id)
            else:
                examples.append(sample)
    return {fid: scores for fid, (_, scores) in zip(ids, matching.rank(examples, queries))}


def suggest_avatars(settings, albums, source):
    """Preview moves within one person. Never include the source in its own examples."""
    result = []
    for fid, scores in avatar_destination_scores(settings, albums, source).items():
        group, score, gap = matching.best(scores)
        if score >= .75:
            auto = score >= matching.MIN_SCORE and gap >= matching.MIN_GAP
            result.append(matching.Candidate(fid, group, score, gap, auto))
    return sorted(result, key=lambda c: (not c.automatic, c.target, -c.score))


class AvatarUndo(NamedTuple):
    database: Path
    model: str
    source: int
    targets: tuple
    created: bool
    moved: set
    pin: object
    signature: bytes
    feedback: dict


def _avatar_state(db, model, groups):
    db.execute("CREATE TEMP TABLE chosen (id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO chosen VALUES (?)", ((g,) for g in groups))
    names = db.execute("SELECT * FROM names WHERE group_id IN chosen ORDER BY group_id").fetchall()
    pins = db.execute("SELECT * FROM face_pins WHERE group_id IN chosen ORDER BY group_id").fetchall()
    return _merge_signature((_merge_state(db, model), names, pins))


def split_avatar(settings, albums, group, selected):
    return distribute_faces(settings, albums, group, [selected]).targets[0]


def unclassify_avatar_faces(settings, albums, group, selected):
    """Keep the person, but return selected faces to that person's unclassified avatar."""
    return distribute_faces(settings, albums, group, [selected], unclassified=True)


def distribute_faces(settings, albums, group, batches, destination=None, *, destinations=None, unclassified=False):
    """Move disjoint selections atomically; reviewed moves and unclassification may empty a group."""
    batches = [set(batch) for batch in batches]
    ids = set().union(*batches)
    if unclassified:
        person = name_key(albums[group][0])
        if (not person or matching.unsorted(albums.avatar_names.get(group, ""))
                or len(batches) != 1 or destination is not None or destinations is not None):
            raise ValueError("Select faces from a classified avatar of a named person.")
        target = next((g for g, (name, _) in albums.items()
                       if g != group and name_key(name) == person
                       and matching.unsorted(albums.avatar_names.get(g, ""))), None)
        if target is not None:
            destinations = (target,)
    expected = {f.id: (f.image_id, *f.box) for path in albums[group][1]
                for f in albums.faces.get(path, ()) if f.group == group}
    if (not ids or not all(batches) or len(ids) != sum(map(len, batches))
            or not ids <= expected.keys() or (ids == expected.keys() and destinations is None and not unclassified)):
        raise ValueError("Select some but not all faces in the group.")
    model = _face_model(settings)
    path = database(settings.cache_path())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        current = {fid: tuple(row) for fid, *row in db.execute(
            "SELECT faces.id,image_id,x0,y0,x1,y1 FROM faces JOIN images ON image_id=images.id "
            "WHERE group_id=? AND model=?", (group, model))}
        name = albums[group][0]
        saved = db.execute("SELECT name FROM names WHERE group_id=?", (group,)).fetchone()
        if (saved or ("",))[0] != name or any(current.get(fid) != box for fid, box in expected.items()):
            raise ValueError("Face group changed. Reload the library and try again.")
        if unclassified:
            alias = db.execute("SELECT name FROM avatar_names WHERE group_id=?", (group,)).fetchone()
            if (alias or ("",))[0] != albums.avatar_names.get(group, ""):
                raise ValueError("Avatar changed. Reload the library and try again.")
        create = destination is None and destinations is None
        if create:
            first = _next_group_id(db)
            targets = tuple(range(first, first + len(batches)))
            if name:
                db.executemany("INSERT INTO names VALUES (?,?)", ((g, name) for g in targets))
            if unclassified:
                from crustel.core.i18n_manager import t
                db.execute("INSERT INTO avatar_names VALUES (?,?)", (targets[0], t("faces.unsorted")))
        else:
            targets = tuple(destinations) if destinations is not None else (destination,)
            if len(targets) != len(batches) or len(set(targets)) != len(targets) or not name_key(name):
                raise ValueError("Invalid destination face groups")
            for target in targets:
                if (target == group or target not in albums or name_key(albums[target][0]) != name_key(name)
                        or not db.execute("SELECT 1 FROM faces f JOIN images i ON f.image_id=i.id "
                                          "JOIN names n ON n.group_id=f.group_id WHERE i.model=? "
                                          "AND f.group_id=? AND n.name=? LIMIT 1",
                                          (model, target, albums[target][0])).fetchone()):
                    raise ValueError("Invalid destination face group")
                if destinations is not None:
                    alias = db.execute("SELECT name FROM avatar_names WHERE group_id=?", (target,)).fetchone()
                    if (alias or ("",))[0] != albums.avatar_names.get(target, ""):
                        raise ValueError("Avatar changed. Reload the library and try again.")
        pin = db.execute("SELECT face_id FROM face_pins WHERE group_id=?", (group,)).fetchone()
        for target, batch in zip(targets, batches):
            db.executemany("UPDATE faces SET group_id=? WHERE id=?", ((target, fid) for fid in batch))
            if pin and pin[0] in batch:
                db.execute("DELETE FROM face_pins WHERE group_id=?", (group,))
                db.execute("INSERT OR IGNORE INTO face_pins VALUES (?,?)", (target, pin[0]))
        signature = _avatar_state(db, model, (group, *targets))
        return AvatarUndo(path, model, group, targets, create, ids, pin, signature, _confirm(db, ids))


class AvatarRedo(NamedTuple):
    groups: tuple
    faces: list
    members: list
    metadata: dict
    signature: bytes


def _avatar_metadata(db):
    return {table: db.execute(f"SELECT * FROM {table} WHERE group_id IN chosen ORDER BY group_id").fetchall()
            for table in ("names", "avatar_names", "avatar_group_details", "face_pins")}


def _redo_signature(db, model):
    feedback = db.execute("SELECT face_id,trust FROM face_feedback JOIN faces ON face_id=faces.id "
                          "WHERE group_id IN chosen ORDER BY face_id").fetchall()
    return _merge_signature((_merge_state(db, model), _avatar_metadata(db), feedback))


def redo_avatar_edit(settings, undo, redo):
    """Replay the exact moved IDs, even when the source or a split target disappeared."""
    path = database(settings.cache_path())
    if path != undo.database or _face_model(settings) != undo.model or not path.is_file():
        raise ValueError("Face library changed.")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TEMP TABLE chosen (id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO chosen VALUES (?)", ((g,) for g in redo.groups))
        if _redo_signature(db, undo.model) != redo.signature:
            raise ValueError("Face groups changed. Reload the library and try again.")
        db.executemany("UPDATE faces SET group_id=? WHERE id=?", redo.faces)
        db.executemany("UPDATE members SET group_id=? WHERE model=? AND path=?", redo.members)
        for table in ("names", "avatar_names", "avatar_group_details", "face_pins"):
            db.execute(f"DELETE FROM {table} WHERE group_id IN chosen")
            placeholders = "?,?,?" if table == "avatar_group_details" else "?,?"
            db.executemany(f"INSERT INTO {table} VALUES ({placeholders})", redo.metadata[table])
        _confirm(db, undo.feedback)


def undo_distribution(settings, undo, *, capture_redo=False):
    path = database(settings.cache_path())
    if path != undo.database or _face_model(settings) != undo.model or not path.is_file():
        raise ValueError("Face library changed.")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if _avatar_state(db, undo.model, (undo.source, *undo.targets)) != undo.signature:
            raise ValueError("Face groups changed. Reload the library and try again.")
        if capture_redo:
            metadata = _avatar_metadata(db)
            moved = [(g, fid) for g, fid in db.execute("SELECT group_id,id FROM faces WHERE group_id IN chosen")
                     if fid in undo.moved]
        db.executemany("UPDATE faces SET group_id=? WHERE id=?", ((undo.source, fid) for fid in undo.moved))
        _restore_trust(db, undo.feedback)
        if undo.created:
            db.executemany("DELETE FROM names WHERE group_id=?", ((g,) for g in undo.targets))
            db.executemany("DELETE FROM avatar_names WHERE group_id=?", ((g,) for g in undo.targets))
            db.executemany("DELETE FROM avatar_group_details WHERE group_id=?", ((g,) for g in undo.targets))
        if undo.pin and undo.pin[0] in undo.moved:
            db.execute("DELETE FROM face_pins WHERE face_id=?", undo.pin)
            db.execute("INSERT INTO face_pins VALUES (?,?)", (undo.source, undo.pin[0]))
        if capture_redo:
            return AvatarRedo((undo.source, *undo.targets), moved, [], metadata, _redo_signature(db, undo.model))


def move_face(settings, face, target):
    """Reassign just one detection, rejecting a stale selection or another model."""
    model = _face_model(settings)
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        exists = db.execute("SELECT 1 FROM faces JOIN images ON image_id=images.id "
                            "WHERE model=? AND group_id=? UNION ALL "
                            "SELECT 1 FROM members WHERE model=? AND group_id=? LIMIT 1",
                            (model, target, model, target)).fetchone()
        if not exists or target == face.group:
            raise ValueError("Invalid destination face group")
        schema(db)
        changed = db.execute("UPDATE faces SET group_id=? WHERE id=? AND image_id=? AND group_id=? "
                             "AND x0=? AND y0=? AND x1=? AND y1=? "
                             "AND image_id IN (SELECT id FROM images WHERE model=?)",
                             (target, face.id, face.image_id, face.group, *face.box, model))
        db.execute("DELETE FROM face_pins WHERE face_id=?", (face.id,))
        if not changed.rowcount:
            raise ValueError("Face changed. Reload the library and try again.")
        _confirm(db, [face.id])


class MergeUndo(NamedTuple):
    database: Path
    model: str
    groups: frozenset
    target: int
    members: list
    faces: list
    names: list
    avatar_names: list
    avatar_details: list
    single_destination: bool
    pins: list
    merged: bytes
    feedback: dict


def _merge_signature(state):
    # Keep the stale-edit guard without copying a growing target into every undo entry.
    return sha256(repr(state).encode("utf-8")).digest()


def _merge_state(db, model):
    members = db.execute("SELECT path,size,stamp,group_id FROM members WHERE model=? "
                         "AND group_id IN chosen ORDER BY path", (model,)).fetchall()
    faces = db.execute("SELECT f.id,image_id,x0,y0,x1,y1,group_id FROM faces f "
                       "JOIN images i ON i.id=f.image_id WHERE model=? AND group_id IN chosen "
                       "ORDER BY f.id", (model,)).fetchall()
    return members, faces


def merge(settings, groups, target):
    """Move whole groups within one model, including legacy and offline members."""
    chosen = set(groups)
    if target not in chosen or len(chosen) < 2:
        raise ValueError("Select at least two groups including the destination")
    return _merge_groups(settings, {g: target for g in chosen if g != target})


def merge_suggestions(settings, albums, candidates, *, include_review=False):
    moves = {c.source: c.target for c in candidates if c.automatic or include_review}
    if not moves or set(moves).intersection(moves.values()):
        raise ValueError("Invalid merge selection")
    return _merge_groups(settings, moves, albums)


def _merge_groups(settings, moves, albums=None):
    targets = set(moves.values())
    chosen = set(moves) | targets
    model = _face_model(settings)
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        db.execute("CREATE TEMP TABLE chosen (id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO chosen VALUES (?)", ((g,) for g in chosen))
        members, faces = _merge_state(db, model)
        if {row[-1] for rows in (members, faces) for row in rows} != chosen:
            raise ValueError("Face groups changed. Reload the library and try again.")
        if albums is not None:
            expected = sorted((f.id, f.image_id, *f.box, f.group) for detections in albums.faces.values()
                              for f in detections if f.group in moves)
            current = dict(db.execute("SELECT group_id,name FROM names WHERE group_id IN chosen"))
            if (any(row[-1] in moves for row in members) or expected != [r for r in faces if r[-1] in moves]
                    or any(current.get(g, "") != albums[g][0] for g in chosen)
                    or any(albums[g][0].strip() for g in moves)
                    or any(not albums[g][0].strip() for g in targets)):
                raise ValueError("Face groups changed. Reload the library and try again.")
        db.executemany("DELETE FROM chosen WHERE id=?", ((g,) for g in targets))
        names = db.execute("SELECT group_id,name FROM names WHERE group_id IN chosen").fetchall()
        avatar_names = db.execute("SELECT group_id,name FROM avatar_names WHERE group_id IN chosen").fetchall()
        avatar_details = db.execute("SELECT * FROM avatar_group_details WHERE group_id IN chosen").fetchall()
        pins = db.execute("SELECT group_id,face_id FROM face_pins WHERE group_id IN chosen").fetchall()
        if albums is not None and dict(pins) != {g: albums.pins[g] for g in moves if g in albums.pins}:
            raise ValueError("A source group's pinned cover changed.")
        db.execute("DELETE FROM face_pins WHERE group_id IN chosen")
        moved_members = [(g, path) for path, _, _, g in members if g in moves]
        moved_faces = [(row[-1], row[0]) for row in faces if row[-1] in moves]
        db.executemany("UPDATE members SET group_id=? WHERE model=? AND path=?",
                       ((moves[g], model, p) for g, p in moved_members))
        db.executemany("UPDATE faces SET group_id=? WHERE id=?", ((moves[g], fid) for g, fid in moved_faces))
        for table in ("names", "avatar_names", "avatar_group_details"):
            db.execute(f"DELETE FROM {table} WHERE group_id IN chosen AND group_id NOT IN "
                       "(SELECT group_id FROM faces UNION SELECT group_id FROM members WHERE group_id IS NOT NULL)")
        merged = tuple([(*row[:-1], moves.get(row[-1], row[-1])) for row in rows] for rows in (members, faces))
        return MergeUndo(database(settings.cache_path()), model, frozenset(chosen), next(iter(moves.values())),
                         moved_members, moved_faces, names, avatar_names, avatar_details, len(targets) == 1, pins, _merge_signature(merged),
                         _confirm(db, (fid for _, fid in moved_faces)))


def undo_merge(settings, undo, *, capture_redo=False):
    """Restore only rows moved by the last merge, never overwrite newer edits."""
    path = database(settings.cache_path())
    if path != undo.database or _face_model(settings) != undo.model or not path.is_file():
        raise ValueError("Face library changed.")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TEMP TABLE chosen (id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO chosen VALUES (?)", ((g,) for g in undo.groups))
        if _merge_signature(_merge_state(db, undo.model)) != undo.merged:
            raise ValueError("Face groups changed. Reload the library and try again.")
        if capture_redo:
            if not undo.single_destination:
                raise ValueError("Only single-destination avatar merges support redo.")
            metadata = _avatar_metadata(db)
        # A new pin on a moved face would point outside its group after undo.
        pins = {fid for fid, in db.execute("SELECT face_id FROM face_pins WHERE group_id IN chosen")}
        if any(fid in pins for _, fid in undo.faces):
            raise ValueError("Reset the new cover before undoing this merge.")
        db.executemany("UPDATE members SET group_id=? WHERE model=? AND path=?",
                       ((g, undo.model, name) for g, name in undo.members))
        db.executemany("UPDATE faces SET group_id=? WHERE id=?", undo.faces)
        _restore_trust(db, undo.feedback)
        db.executemany("INSERT OR IGNORE INTO names VALUES (?,?)", undo.names)
        db.executemany("INSERT OR IGNORE INTO avatar_names VALUES (?,?)", undo.avatar_names)
        db.executemany("INSERT OR IGNORE INTO avatar_group_details VALUES (?,?,?)", undo.avatar_details)
        db.executemany("INSERT INTO face_pins VALUES (?,?)", undo.pins)
        if capture_redo:
            return AvatarRedo(tuple(undo.groups), [(undo.target, fid) for _, fid in undo.faces],
                              [(undo.target, undo.model, name) for _, name in undo.members],
                              metadata, _redo_signature(db, undo.model))


def pin_face(settings, group, face_id):
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        if face_id is None:
            db.execute("DELETE FROM face_pins WHERE group_id=?", (group,))
        elif db.execute("SELECT 1 FROM faces f JOIN images i ON i.id=f.image_id "
                        "WHERE f.id=? AND f.group_id=? AND i.model=?",
                        (face_id, group, _face_model(settings))).fetchone():
            db.execute("INSERT OR REPLACE INTO face_pins VALUES (?,?)", (group, face_id))
        else:
            raise ValueError("Face group changed. Reload and try again.")


def save_avatar_group_details(settings, entries):
    """Persist group-specific details, including groups without an avatar name."""
    if not entries:
        return
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        model = _face_model(settings)
        for group, entry in entries.items():
            if not db.execute("SELECT 1 FROM faces f JOIN images i ON i.id=f.image_id "
                              "WHERE f.group_id=? AND i.model=? UNION ALL "
                              "SELECT 1 FROM members WHERE group_id=? AND model=? LIMIT 1",
                              (group, model, group, model)).fetchone():
                raise ValueError("Face group changed. Reload the library and try again.")
            db.execute("INSERT OR REPLACE INTO avatar_group_details VALUES (?,?,?)",
                       (group, entry.get("original", ""), entry.get("features", "")))


def rename_avatar(settings, group, name, *, preserve_details=None):
    """An avatar label belongs to just one group and never changes person matching."""
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        model = _face_model(settings)
        if not db.execute("SELECT 1 FROM faces f JOIN images i ON i.id=f.image_id "
                          "WHERE f.group_id=? AND i.model=? UNION ALL "
                          "SELECT 1 FROM members WHERE group_id=? AND model=? LIMIT 1",
                          (group, model, group, model)).fetchone():
            raise ValueError("Face group changed. Reload the library and try again.")
        if preserve_details is not None:
            db.execute("INSERT OR REPLACE INTO avatar_group_details VALUES (?,?,?)",
                       (group, preserve_details.get("original", ""), preserve_details.get("features", "")))
        if name.strip():
            db.execute("INSERT OR REPLACE INTO avatar_names VALUES (?,?)", (group, name.strip()))
        else:
            db.execute("DELETE FROM avatar_names WHERE group_id=?", (group,))


def rename(settings, group, name):
    rename_groups(settings, [group], name)


def rename_groups(settings, groups, name):
    with closing(sqlite3.connect(database(settings.cache_path()))) as db, db:
        db.executemany("INSERT OR REPLACE INTO names VALUES (?,?)", ((g, name.strip()) for g in groups))
