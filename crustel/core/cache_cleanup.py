# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Remove regenerable data from a potentially shared cache directory."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import re
import sqlite3
from zipfile import BadZipFile, ZipFile

from crustel.analysis import category_names
from crustel.core.config_manager import (
    ELAN_MODEL, TRANSLATION_MODELS, FACE_DETECTORS, LEGACY_TAG_MODEL, SEMANTIC_MODELS, TAG_MODELS, LauncherSettings, model_repository,
)


def _directory(path: Path) -> bool:
    return not path.is_symlink() and not path.is_junction() and path.is_dir()


def _model_files(root: Path, model: str):
    repo = root / ("models--" + model.replace("/", "--"))
    if not _directory(root) or not _directory(repo):
        return
    blobs = repo / "blobs"
    if _directory(blobs):
        for blob in blobs.iterdir():
            if re.fullmatch(r"[a-f0-9]{40}([a-f0-9]{24})?((\.[a-f0-9]{8})?\.incomplete)?", blob.name):
                yield blob
    trees = repo / "trees"
    if _directory(trees):
        for tree in trees.iterdir():
            if re.fullmatch(r"[a-f0-9]{40}\.json", tree.name):
                yield tree
    if _directory(repo / "refs"):
        yield repo / "refs" / "main"
    for folder in (repo / "snapshots", repo / ".no_exist"):
        if not _directory(folder):
            continue
        for revision in folder.iterdir():
            if _directory(revision) and re.fullmatch("[a-f0-9]{40}", revision.name):
                for name in ("config.json", "tokenizer.json", "selected_tags.csv", "model.safetensors", "pytorch_model.bin"):
                    yield revision / name
                if model == ELAN_MODEL:
                    for filename in category_names.ELAN_FILES:
                        yield revision / filename
                if model == "deepghs/anime_face_detection":
                    for filename in FACE_DETECTORS:
                        path = revision / filename
                        if _directory(path.parent):
                            yield path


def _analysis_files(settings, root):
    archives = {root / "visual_features.npz": {"files.npy", "V.npy"}}
    for model in set(TAG_MODELS) | {LEGACY_TAG_MODEL}:
        path = Path(replace(settings, tag_model=model).db_path())
        if path.parent == root:
            archives[path] = {"files.npy", "X.npy", "tag_names.npy"}

    # Interrupted tag saves can leave a complete archive with a temporary suffix.
    for candidate in root.iterdir():
        base, _, suffix = candidate.name.rpartition(".")
        if re.fullmatch("[a-z0-9_]{8}", suffix) and root / base in archives:
            archives[candidate] = archives[root / base] | {"tag_model.npy", "tier_paths.npy"}

    # The database filename is configurable. Never delete by name alone.
    for path, keys in archives.items():
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with ZipFile(path) as archive:
                matches = keys.issubset(archive.namelist())
        except BadZipFile:
            continue
        if matches:
            yield path

    for table, filename, expected in (
        ("titles", category_names.DATABASE, ["category", "version", "profile", "title"]),
        ("vectors", "semantic.sqlite3", ["version", "path", "size", "stamp", "vector"]),
        ("photos", "collection.sqlite3", ["path", "stamp", "day", "world", "name"]),
        ("avatar_features", "avatar_features.sqlite3", ["model", "path", "stamp", "size", "vector"]),
    ):
        index = root / filename
        if not index.is_file() or index.is_symlink():
            continue
        uri = index.absolute().as_uri() + "?mode=ro&immutable=1"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as db:
                tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
        except sqlite3.DatabaseError:
            # This directory may also contain unrelated files with the same name.
            continue
        if tables == [(table,)] and columns == expected:
            yield index


def _face_database(path):
    # Face groups contain user edits, so require an explicit request and verify
    # both legacy and current schema before allowing removal.
    if path.is_symlink() or not path.is_file():
        return False
    expected = {
        "members": "model path size stamp group_id",
        "names": "group_id name",
        "images": "id model path size stamp face_count",
        "faces": "id image_id ordinal x0 y0 x1 y1 score group_id",
        "meta": "key value",
        "face_rescans": "image_id",
        "face_pins": "group_id face_id",
    }
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            tables.discard("sqlite_sequence")
            return {"members", "names"} <= tables <= expected.keys() and all(
                [row[1] for row in db.execute(f"PRAGMA table_info({table})")] == expected[table].split()
                for table in tables)
    except sqlite3.DatabaseError:
        return False


def cache_files(settings: LauncherSettings, kind: str):
    """Enumerate only recognized cache files, including all supported model variants."""
    if kind not in ("models", "results", "faces", "all"):
        raise ValueError(kind)
    root = settings.cache_path()
    if not _directory(root):
        return
    if kind == "faces" and _face_database(root / "face_groups.sqlite3"):
        yield root / "face_groups.sqlite3"
    if kind in ("models", "all"):
        repos = {model_repository(model) for model in TAG_MODELS}
        repos.update(SEMANTIC_MODELS)
        repos.update(TRANSLATION_MODELS)
        repos.update((LEGACY_TAG_MODEL, "deepghs/anime_face_detection"))
        for repo in repos:
            for path in _model_files(root / "models", repo):
                if path.is_symlink() or path.is_file():
                    yield path
    if kind in ("results", "all"):
        yield from _analysis_files(settings, root)


def cache_summary(settings, kind):
    sizes = [path.lstat().st_size for path in cache_files(settings, kind)]
    return len(sizes), sum(sizes)


def clear_cache(settings: LauncherSettings, *, kind="all") -> bool:
    if kind in ("models", "all"):
        from crustel.analysis.semantic import get_encoder
        get_encoder.cache_clear()
        category_names.get_generator.cache_clear()
    success = True
    try:
        for path in cache_files(settings, kind):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                success = False
    except (OSError, sqlite3.Error):
        return False
    return success
