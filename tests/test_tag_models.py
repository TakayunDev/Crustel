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
    def test_tensor_preprocessing_matches_pillow(self):
        import torch
        from PIL import Image

        transform = classifier.create_transform(input_size=32, crop_pct=1.0,
                                                interpolation="bicubic", is_training=False)
        self.assertTrue(classifier.CudaPreprocess.supports(transform))
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        processor = classifier.CudaPreprocess(transform, device)
        rng = np.random.default_rng(27)
        with TemporaryDirectory() as folder:
            for height, width, channels in [(81, 145, 3), (145, 81, 3), (96, 96, 4)]:
                path = Path(folder) / "test.png"
                pixels = rng.integers(0, 256, (height, width, channels), dtype=np.uint8)
                Image.fromarray(pixels).save(path)
                _, expected = classifier.preprocess_image_wd(path, transform)
                _, raw = classifier.preprocess_image_wd(path, processor)
                self.assertEqual(raw.dtype, torch.uint8)
                result = processor.finish(raw)
                self.assertEqual(result.device.type, device.type)
                # Allow a single byte of interpolation rounding after normalization.
                torch.testing.assert_close(result.cpu(), expected, rtol=0, atol=1 / 255 / .22)
            with patch.object(processor, "MAX_PIXELS", 1):
                _, fallback = classifier.preprocess_image_wd(path, processor)
                torch.testing.assert_close(processor.finish(fallback).cpu(), expected)

    def test_prefetch_preserves_order_and_counts_skipped_images(self):
        from threading import Event

        ready = Event()

        def decode(path, transform):
            if path == 2:
                ready.set()
            if path in (2, 3):
                return None
            return path, classifier.torch.tensor(path)

        with (patch.object(classifier, "BATCH_SIZE", 2),
              patch.object(classifier, "GPU_DECODE_WORKERS", 2),
              patch.object(classifier, "preprocess_image_wd", decode)):
            batches = classifier.iter_batches(list(range(5)), None, prefetch=True)
            count, (paths, tensor) = next(batches)
            self.assertEqual((count, paths, tensor.tolist()), (2, [0, 1], [0, 1]))
            self.assertTrue(ready.wait(5))
            self.assertEqual(next(batches), (2, ([], None)))
            count, (paths, tensor) = next(batches)
            self.assertEqual((count, paths, tensor.tolist()), (1, [4], [4]))
            self.assertEqual(list(batches), [])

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
