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

    def test_confirmation_defaults_to_keep(self):
        from crustel.ui import launcher
        with (patch.object(launcher, "load_settings", return_value=self.settings),
              patch.object(launcher, "set_language"),
              patch.object(launcher.QMessageBox, "question", return_value=launcher.QMessageBox.No) as ask,
              patch("crustel.core.cache_cleanup.clear_cache") as clear):
            launcher.confirm_cache_cleanup()
            self.assertEqual(ask.call_args.args[-1], launcher.QMessageBox.No)
            clear.assert_not_called()
            ask.return_value = launcher.QMessageBox.Yes
            launcher.confirm_cache_cleanup()
            clear.assert_called_once_with(self.settings)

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
