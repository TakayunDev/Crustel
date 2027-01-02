# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from crustel.core.cache_cleanup import clear_cache
from crustel.core.config_manager import LauncherSettings


class CacheCleanupTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = LauncherSettings("", folder.name, "custom.npz")

    def test_usage_separates_models_and_saved_records(self):
        from crustel.core.cache_cleanup import cache_usage
        repo = self.root / "models" / "models--example--vision" / "blobs"
        repo.mkdir(parents=True)
        (repo / "weights").write_bytes(b"12345")
        (self.root / "face_groups.sqlite3").write_bytes(b"123")
        (self.root / "face_groups.sqlite3-wal").write_bytes(b"12")
        (self.root / "collection-state.json").write_bytes(b"{}")
        (self.root / "custom.npz").write_bytes(b"1234")
        (self.root / "unrelated.png").write_bytes(b"12345")
        usage = cache_usage(self.settings)
        self.assertEqual(usage["models"], {"example/vision": 5})
        self.assertEqual({key: sum(parts.values()) for key, parts in usage.items()},
                         {"models": 5, "faces": 5, "records": 2, "tags": 4})

    def test_confirmation_defaults_to_keep(self):
        from crustel.ui import launcher
        with (patch.object(launcher, "load_settings", return_value=self.settings),
              patch.object(launcher, "set_language"),
              patch.object(launcher.YesNoDialog, "ask", return_value=launcher.QMessageBox.No) as ask,
              patch("crustel.core.cache_cleanup.clear_cache") as clear):
            launcher.confirm_cache_cleanup()
            ask.assert_called_once()
            clear.assert_not_called()
            ask.return_value = launcher.QMessageBox.Yes
            launcher.confirm_cache_cleanup()
            clear.assert_called_once_with(self.settings)

    def test_separate_models_and_results(self):
        from crustel.core.cache_cleanup import cache_summary
        from crustel.core.config_manager import FACE_DETECTORS
        root = self.root
        models = root / "models"
        face = models / "models--deepghs--anime_face_detection" / "snapshots" / ("a" * 40)
        weights = [face / name for name in FACE_DETECTORS]
        weights.append(models / "models--google--siglip2-base-patch16-384" / "blobs" / ("a" * 64 + ".1234abcd.incomplete"))
        for path in weights:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"abc")
        archive = root / "visual_features.npz"
        with ZipFile(archive, "w") as data:
            data.writestr("files.npy", b"")
            data.writestr("V.npy", b"")
        saved = [root / "face_groups.sqlite3", root / "collection-state.json", root / "semantic.sqlite3",
                 face / "notes.txt", root / "custom.npz.12345678"]
        for path in saved:
            path.write_bytes(b"keep")
        self.assertEqual(cache_summary(self.settings, "models"), (len(weights), 3 * len(weights)))
        self.assertEqual(cache_summary(self.settings, "results")[0], 1)
        with patch("crustel.analysis.semantic.get_encoder.cache_clear") as release:
            self.assertTrue(clear_cache(self.settings, kind="results"))
            release.assert_not_called()
            self.assertFalse(archive.exists())
            self.assertTrue(all(path.exists() for path in weights))
            self.assertTrue(clear_cache(self.settings, kind="models"))
            release.assert_called_once()
        self.assertFalse(any(path.exists() for path in weights))
        self.assertTrue(all(path.read_bytes() == b"keep" for path in saved))

    def test_translation_model_cleanup_preserves_generated_titles(self):
        from crustel.analysis import category_names
        from crustel.core.config_manager import TRANSLATION_MODELS, ELAN_MODEL
        files = []
        for repo, (revision, _) in TRANSLATION_MODELS.items():
            folder = self.root / "models" / ("models--" + repo.replace("/", "--")) / "snapshots" / revision
            folder.mkdir(parents=True)
            extra = category_names.ELAN_FILES if repo == ELAN_MODEL else ("tokenizer.json",)
            for name in ("model.safetensors", "config.json", *extra):
                files.append(folder / name)
                files[-1].write_bytes(b"model")
        titles = self.root / category_names.DATABASE
        with closing(sqlite3.connect(titles)) as db:
            db.execute("CREATE TABLE titles(category TEXT, version TEXT, profile TEXT, title TEXT)")
        with patch.object(category_names.get_generator, "cache_clear") as release:
            self.assertTrue(clear_cache(self.settings, kind="models"))
            release.assert_called_once()
        self.assertTrue(titles.is_file())
        self.assertFalse(any(path.exists() for path in files))
        self.assertTrue(clear_cache(self.settings, kind="results"))
        self.assertFalse(titles.exists())

    def test_translation_results_deleted_separately(self):
        from crustel.analysis import category_names
        from crustel.core.cache_cleanup import cache_files, cache_summary
        titles = self.root / category_names.DATABASE
        rows = [
            ('["model", "nature"]', "ja-2:rev", "{}", "自然"),
            ('["nature", "sky"]', "ja-1:rev", "{}", "空"),
            ('["tag", "model", "sky"]', "tag-1:rev", "{}", "空"),
            ('["tag", "model", "moon"]', "tag-1:rev", "{}", "月"),
            ('["other"]', "future-1:rev", "{}", "他"),
        ]

        def seed():
            with closing(sqlite3.connect(titles)) as db:
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS titles"
                               " (category TEXT PRIMARY KEY, version TEXT, profile TEXT, title TEXT)")
                    db.executemany("INSERT OR REPLACE INTO titles VALUES (?,?,?,?)", rows)

        def versions():
            with closing(sqlite3.connect(titles)) as db:
                return sorted(v for v, in db.execute("SELECT version FROM titles"))

        keep = [self.root / "face_groups.sqlite3", self.root / "collection-state.json",
                self.root / "models" / "model.safetensors"]
        for path in keep:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"keep")
        seed()
        self.assertEqual(cache_summary(self.settings, "translation_categories")[0], 2)
        self.assertGreater(cache_summary(self.settings, "translation_categories")[1], 0)
        self.assertEqual(cache_summary(self.settings, "translation_tags")[0], 2)
        self.assertEqual(cache_summary(self.settings, "translation_all"),
                         (5, titles.stat().st_size))
        self.assertIn(titles, cache_files(self.settings, "translation_tags"))

        self.assertTrue(clear_cache(self.settings, kind="translation_categories"))
        self.assertTrue(titles.is_file())
        self.assertEqual(versions(), ["future-1:rev", "tag-1:rev", "tag-1:rev"])
        self.assertTrue(clear_cache(self.settings, kind="translation_tags"))
        self.assertEqual(versions(), ["future-1:rev"])

        seed()
        self.assertTrue(clear_cache(self.settings, kind="translation_all"))
        self.assertFalse(titles.exists())
        self.assertTrue(all(path.read_bytes() == b"keep" for path in keep))
        self.assertEqual(cache_summary(self.settings, "translation_all"), (0, 0))
        self.assertTrue(clear_cache(self.settings, kind="translation_all"))

        # An unrecognized file with the same name is never removed.
        with closing(sqlite3.connect(titles)) as db:
            with db:
                db.execute("CREATE TABLE titles (category TEXT)")
                db.execute("CREATE TABLE extra (value TEXT)")
        self.assertEqual(cache_summary(self.settings, "translation_all"), (0, 0))
        self.assertFalse(clear_cache(self.settings, kind="translation_all"))
        self.assertTrue(titles.is_file())

    def test_retranslate_after_deleting_category_names(self):
        from crustel.analysis import category_names
        root = self.root
        locations = {root / "a": ("nature", "sky", 0)}
        tags = {root / "a": {"sky": .9}}
        with patch.object(category_names, "get_generator") as model:
            engine = model.return_value
            engine.batch_size = 16
            engine.batch.side_effect = lambda requests: ["空"] * len(requests)
            updates = []
            category_names.generate(root, locations, tags, lambda: False, updates.append)
            self.assertEqual(len(updates[-1]), 2)
            engine.batch.assert_called_once()
            self.assertTrue(clear_cache(self.settings, kind="translation_categories"))
            category_names.generate(root, locations, tags, lambda: False, updates.append)
            self.assertEqual(engine.batch.call_count, 2)
            self.assertEqual(len(updates[-1]), 2)

    def test_shared_cache(self):
        root = self.root
        db = Path(self.settings.db_path())
        with ZipFile(db, "w") as archive:
            for key in ("files", "X", "tag_names"):
                archive.writestr(key + ".npy", b"")
        index = root / "collection.sqlite3"
        with closing(sqlite3.connect(index)) as conn:
            conn.execute("CREATE TABLE photos(path TEXT PRIMARY KEY, stamp TEXT, day TEXT, world TEXT, name TEXT)")
        repo = root / "models" / ("models--" + self.settings.tag_model.replace("/", "--"))
        snapshot = repo / "snapshots" / ("a" * 40)
        snapshot.mkdir(parents=True)
        model = snapshot / "model.safetensors"
        model.touch()
        keep = [root / "collection-state.json", root / "photo.jpg", root / "visual_features.npz",
                root / "similar_picked" / "copy.png", snapshot / "notes.txt"]
        for path in keep:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"keep")
        self.assertTrue(clear_cache(self.settings))
        for path in (db, index, model):
            self.assertFalse(path.exists())
        for path in keep:
            self.assertEqual(path.read_bytes(), b"keep")
