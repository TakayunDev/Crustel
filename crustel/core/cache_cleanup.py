# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Remove regenerable data from a potentially shared cache directory."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import re
import sqlite3
from zipfile import BadZipFile, ZipFile

from crustel.core.config_manager import LEGACY_TAG_MODEL, TAG_MODELS, LauncherSettings, model_repository


def _directory(path: Path) -> bool:
    return not path.is_symlink() and not path.is_junction() and path.is_dir()


def _model_files(root: Path, model: str):
    repo = root / ("models--" + model.replace("/", "--"))
    if not _directory(root) or not _directory(repo):
        return
    blobs = repo / "blobs"
    if _directory(blobs):
        for blob in blobs.iterdir():
            if re.fullmatch(r"[a-f0-9]{40}([a-f0-9]{24})?(\.incomplete)?", blob.name):
                yield blob
    if _directory(repo / "refs"):
        yield repo / "refs" / "main"
    for folder in (repo / "snapshots", repo / ".no_exist"):
        if not _directory(folder):
            continue
        for revision in folder.iterdir():
            if _directory(revision) and re.fullmatch("[a-f0-9]{40}", revision.name):
                for name in ("config.json", "tokenizer.json", "selected_tags.csv", "model.safetensors", "pytorch_model.bin"):
                    yield revision / name


def _cache_files(settings: LauncherSettings):
    root = settings.cache_path()
    if not _directory(root):
        return
    from crustel.core.config_manager import SEMANTIC_MODELS
    for repo in SEMANTIC_MODELS:
        yield from _model_files(root / "models", repo)
    archives = {root / "visual_features.npz": {"files.npy", "V.npy"}}
    for model in set(TAG_MODELS) | {LEGACY_TAG_MODEL}:
        path = Path(replace(settings, tag_model=model).db_path())
        if path.parent == root:
            archives[path] = {"files.npy", "X.npy", "tag_names.npy"}
        if model_repository(model) == model:
            yield from _model_files(root / "models", model)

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
        ("vectors", "semantic.sqlite3", ["version", "path", "size", "stamp", "vector"]),
        ("photos", "collection.sqlite3", ["path", "stamp", "day", "world", "name"]),
        ("avatar_features", "avatar_features.sqlite3", ["model", "path", "stamp", "size", "vector"]),
    ):
        index = root / filename
        if not index.is_file() or index.is_symlink():
            continue
        uri = index.absolute().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
        if tables == [(table,)] and columns == expected:
            yield index


def clear_cache(settings: LauncherSettings) -> bool:
    from crustel.analysis.semantic import get_encoder
    get_encoder.cache_clear()
    success = True
    try:
        for path in _cache_files(settings):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                success = False
    except (OSError, sqlite3.Error):
        return False
    return success
