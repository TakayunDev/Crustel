# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from crustel.analysis import cluster_2tier as classifier
from crustel.core.config_manager import DEFAULT_TAG_MODEL, LEGACY_TAG_MODEL, TAG_MODELS, load_settings, load_tag_models, save_settings


class TagModelTests(TestCase):
    def test_legacy_source_settings_migrate_on_save(self):
        from crustel.core import config_manager

        with TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = root / "crustel_launcher_settings.json"
            current = root / "config" / legacy.name
            legacy.write_text('{"theme":"pink"}', encoding="utf-8")
            with patch.multiple(config_manager, BASE_DIR=root, SETTINGS_FILE=current, FROZEN=False):
                settings = load_settings()
                self.assertEqual(settings.theme, "pink")
                settings.theme = "arctic"
                save_settings(settings)
                self.assertTrue(current.is_file())
                self.assertEqual(load_settings().theme, "arctic")
                self.assertEqual(load_settings(legacy).theme, "pink")

    def test_custom_catalog_preserves_order_and_filters_invalid_entries(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "models.json"
            self.assertEqual(load_tag_models(path), (LEGACY_TAG_MODEL,))
            path.write_text('["org/custom", "../bad", 1, "org/custom", "org/other"]')
            self.assertEqual(load_tag_models(path), ("org/custom", "org/other"))
            path.write_text("{")
            self.assertEqual(load_tag_models(path), (LEGACY_TAG_MODEL,))

    def test_settings_keep_legacy_path_and_separate_models(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text(json.dumps({"cache_dir": folder, "db_name": "photos.npz"}))
            settings = load_settings(path)
            self.assertEqual(settings.tag_model, DEFAULT_TAG_MODEL)
            original = Path(settings.db_path())
            paths = set()
            for model in TAG_MODELS:
                settings.tag_model = model
                save_settings(settings, path)
                saved = load_settings(path)
                self.assertEqual(saved.tag_model, model)
                if model == LEGACY_TAG_MODEL:
                    self.assertEqual(Path(saved.db_path()), Path(folder) / "photos.npz")
                paths.add(saved.db_path())
            self.assertEqual(len(paths), len(TAG_MODELS))
            settings.tag_model = "unknown"
            self.assertEqual(Path(settings.normalized().db_path()), original)

    def test_legacy_cache_only_matches_default(self):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "photos.npz"
            np.savez(db, files=["a.png"], X=[[.5]], tag_names=["sky"])
            self.assertEqual(classifier._load_features(db, LEGACY_TAG_MODEL)[2], ["sky"])
            with self.assertRaises(ValueError):
                classifier._load_features(db, "org/other")

    @patch("crustel.analysis.cluster_2tier.get_device", return_value="cpu")
    @patch("crustel.analysis.cluster_2tier.extract_wd_features")
    def test_model_for_new_incremental_and_cached_analysis(self, extract, _device):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "photos.npz"
            model = "org/custom"
            for name in ("a.png", "b.png"):
                image = root / name
                image.touch()
                extract.return_value = ([image], np.array([[.5]], dtype=np.float16), ["sky"])
                classifier.main(root, db, tag_model=model)
                extract.assert_called_once_with([image], "cpu", root / "models", model)
                extract.reset_mock()
            classifier.main(root, db, tag_model=model)
            extract.assert_not_called()
            self.assertEqual(len(classifier._load_features(db, model)[0]), 2)
            with self.assertRaises(ValueError):
                classifier._load_features(db, LEGACY_TAG_MODEL)
