# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Remove regenerable data from a potentially shared cache directory."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import re
import sqlite3
from zipfile import BadZipFile, ZipFile

from crustel.analysis import category_names
from crustel.core.config_manager import (
    DEFAULT_DB_PATH, ELAN_MODEL, TRANSLATION_MODELS, FACE_DETECTORS, LEGACY_TAG_MODEL, SEMANTIC_MODELS,
    TAG_MODELS, LauncherSettings, model_repository,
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
        if _recognized_sqlite(index, table, expected, immutable=True):
            yield index


def _recognized_sqlite(path, table, expected, *, immutable=False):
    """True only for a regular file holding exactly the expected single table."""
    if path.is_symlink() or not path.is_file():
        return False
    uri = path.absolute().as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
    except sqlite3.DatabaseError:
        # This directory may also contain unrelated files with the same name.
        return False
    return tables == [(table,)] and columns == expected


# Translation results share one database: category titles carry a "ja-" version
# prefix and tag translations a "tag-" prefix (see category_names.generate).
TRANSLATION_KINDS = {
    "translation_categories": "ja-",
    "translation_tags": "tag-",
    "translation_all": None,
}


def _translation_database(root):
    path = root / category_names.DATABASE
    if _recognized_sqlite(path, "titles", ["category", "version", "profile", "title"]):
        return path
    return None


def _translation_filter(kind):
    prefix = TRANSLATION_KINDS[kind]
    if prefix is None:
        return "", ()
    return " WHERE substr(version, 1, ?) = ?", (len(prefix), prefix)


def _translation_summary(root, kind):
    path = _translation_database(root)
    if path is None:
        return 0, 0
    where, params = _translation_filter(kind)
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            count, size = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(CAST(category AS BLOB))"
                " + LENGTH(CAST(COALESCE(version, '') AS BLOB))"
                " + LENGTH(CAST(COALESCE(profile, '') AS BLOB))"
                " + LENGTH(CAST(COALESCE(title, '') AS BLOB))), 0)"
                f" FROM titles{where}", params).fetchone()
    except sqlite3.DatabaseError:
        return 0, 0
    if kind == "translation_all":
        size = path.stat().st_size
    return count, size


def _clear_translations(settings, kind) -> bool:
    root = settings.cache_path()
    if not _directory(root):
        return True
    path = _translation_database(root)
    if path is None:
        # Nothing to delete, unless an unrecognized file occupies the name.
        return not (root / category_names.DATABASE).exists()
    # Serialize with category_names.generate so a naming job cannot rewrite
    # rows while they are being removed.
    with category_names.naming_lock:
        try:
            if kind == "translation_all":
                for suffix in ("", "-journal", "-wal", "-shm"):
                    Path(str(path) + suffix).unlink(missing_ok=True)
                return True
            where, params = _translation_filter(kind)
            with closing(sqlite3.connect(path)) as db:
                with db:
                    db.execute(f"DELETE FROM titles{where}", params)
                try:
                    db.execute("VACUUM")
                except sqlite3.DatabaseError:
                    pass  # Rows are gone; reclaiming space is best-effort.
            return True
        except (OSError, sqlite3.Error):
            return False


def _face_database(path):
    # Face groups contain user edits, so require an explicit request and verify
    # both legacy and current schema before allowing removal.
    if path.is_symlink() or not path.is_file():
        return False
    expected = {
        "members": "model path size stamp group_id",
        "names": "group_id name",
        "avatar_names": "group_id name",
        "images": "id model path size stamp face_count",
        "faces": "id image_id ordinal x0 y0 x1 y1 score group_id",
        "meta": "key value",
        "face_rescans": "image_id",
        "face_pins": "group_id face_id",
        "face_feedback": "face_id trust",
        "face_decisions": "model source target source_face target_face decision",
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
    if kind not in ("models", "results", "faces", "all", *TRANSLATION_KINDS):
        raise ValueError(kind)
    root = settings.cache_path()
    if not _directory(root):
        return
    if kind in TRANSLATION_KINDS:
        path = _translation_database(root)
        if path is not None:
            yield path
        return
    if kind == "faces" and _face_database(root / "face_groups.sqlite3"):
        yield root / "face_groups.sqlite3"
    if kind in ("faces", "results", "all"):
        thumbnails = root / "face_thumbnails.sqlite3"
        if _recognized_sqlite(thumbnails, "thumbnails", ["key", "pixels"]):
            yield thumbnails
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


def cache_usage(settings: LauncherSettings):
    """Logical bytes by purpose and file or model. Never follow cache links."""
    root = settings.cache_path()
    usage = defaultdict(Counter)
    if not root.exists():
        return {}
    if not _directory(root):
        raise NotADirectoryError(str(root))
    files = {
        "visual_features.npz": "visual",
        "semantic.sqlite3": "semantic",
        "avatar_features.sqlite3": "avatars",
        "face_groups.sqlite3": "faces",
        "face_thumbnails.sqlite3": "thumbnails",
        category_names.DATABASE: "translations",
        "collection.sqlite3": "collection",
        "collection-state.json": "records",
    }
    for db_name in {settings.db_name, DEFAULT_DB_PATH.name}:
        for model in set(TAG_MODELS) | {LEGACY_TAG_MODEL, settings.tag_model}:
            path = Path(replace(settings, tag_model=model, db_name=db_name).db_path())
            files.setdefault(path.name, "tags")

    def add(path, kind, label):
        try:
            if not path.is_symlink() and path.is_file():
                usage[kind][label] += path.stat().st_size
        except FileNotFoundError:
            pass  # A temporary file may disappear while scanning.

    for path in root.iterdir():
        base = re.sub(r"(?<=\.sqlite3)-(wal|shm|journal)$", "", path.name)
        if base in files:
            add(path, files[base], path.name)
        else:
            archive, _, suffix = path.name.rpartition(".")
            if files.get(archive) in ("tags", "visual") and re.fullmatch("[a-z0-9_]{8}", suffix):
                add(path, files[archive], path.name)

    models = root / "models"
    if _directory(models):
        def fail(error):
            raise error

        for directory, folders, filenames in models.walk(on_error=fail):
            folders[:] = [name for name in folders if _directory(directory / name)]
            for name in filenames:
                path = directory / name
                repo = path.relative_to(models).parts[0]
                add(path, "models", repo.removeprefix("models--").replace("--", "/"))
    return dict(usage)


def cache_summary(settings, kind):
    """(count, bytes); translation kinds count stored entries, not files."""
    if kind in TRANSLATION_KINDS:
        root = settings.cache_path()
        return _translation_summary(root, kind) if _directory(root) else (0, 0)
    sizes = [path.lstat().st_size for path in cache_files(settings, kind)]
    return len(sizes), sum(sizes)


def clear_cache(settings: LauncherSettings, *, kind="all") -> bool:
    if kind in TRANSLATION_KINDS:
        return _clear_translations(settings, kind)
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
