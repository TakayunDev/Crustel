# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
import stat
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from crustel.analysis import cluster_2tier as classifier
from crustel.core.config_manager import DEFAULT_TAG_MODEL, LEGACY_TAG_MODEL, TAG_MODELS, load_settings, load_tag_models, save_settings


class TagModelTests(TestCase):
    def test_category_evidence(self):
        def classify(**scores):
            tags = {name: i for i, name in enumerate(scores)}
            row = np.array(list(scores.values()), dtype=np.float32)
            subject = classifier.classify_subject(row, tags)
            return subject, classifier.classify_event_or_clothing(row, tags, subject)

        self.assertEqual(classify(no_humans=.9, solo=.3, forest=.9, night=.8),
                         ("01_scenery_or_other", "scenery_nature"))
        self.assertEqual(classify(**{"4boys": .8, "indoors": .8, "smile": .9}),
                         ("00_character", "other_outfit"))
        self.assertEqual(classify(solo=.9, beach=.4, kimono=.94)[1], "kimono_wafuku")
        self.assertEqual(classify(solo=.9, christmas_tree=.93, hoodie=.55)[1],
                         "event_christmas_tree_decor")
        self.assertEqual(classify(solo=.9, cat_ears=.92, bed=.9, indoors=.95)[1][:4], "cat_")

    def test_category_views(self):
        from crustel.core.category_views import category_pair
        for scores, expected in [
            ({"1girl": .9, "1boy": .9}, "pair"),
            ({"3boys": .8, "2boys": .5}, "many"),
            ({"1girl": .8, "multiple_boys": .85}, "multiple"),
            ({"no_humans": .9, "solo": .45}, "none"),
            ({"solo": .34}, "unknown"),
        ]:
            self.assertEqual(category_pair("people", scores)[0], expected)
        self.assertEqual(category_pair("place", {"outdoors": .9, "beach": .75, "sunset": .8}),
                         ("water", "sunset"))
        self.assertEqual(category_pair("outfit", {"shirt": .9, "maid": .8}), ("costume", "maid"))

    def test_cloud_file_attributes(self):
        from crustel.core.library_cache import is_local_file
        path = Path("photo.png")
        for flags in (0, 0x100000, stat.FILE_ATTRIBUTE_OFFLINE, 0x40000, 0x400000):
            info = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=flags)
            with self.subTest(flags=flags), patch.object(Path, "stat", return_value=info):
                self.assertEqual(is_local_file(path), flags in (0, 0x100000))

    @patch.object(classifier, "get_device", return_value="cpu")
    @patch.object(classifier, "extract_wd_features")
    def test_online_only_images_survive_rebuild(self, extract, _device):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "photos.npz"
            local, remote, unseen = (root / name for name in ("a.png", "b.png", "c.png"))
            for path in (local, remote, unseen):
                path.touch()
            classifier.save_cache(db, [remote], np.array([[.8]], dtype=np.float16),
                                  ["sky"], ["a"], ["b"], ["c"])
            extract.return_value = ([local], np.array([[.5]], dtype=np.float16), ["sky"])
            with patch.object(classifier, "is_local_file", side_effect=lambda p: p == local):
                classifier.main(root, db, use_cache=False)
                self.assertEqual(extract.call_args.args[0], [local])
                self.assertEqual(classifier._load_features(db)[0], [local, remote])
                local.unlink()
                classifier.main(root, db, use_cache=False)
                extract.assert_called_once()
                paths, matrix, _ = classifier._load_features(db)
                self.assertEqual(paths, [remote])
                self.assertAlmostEqual(float(matrix[0, 0]), .8, places=3)

    def test_cpu_lite_reuses_vit_weights_and_quantizes_linear_layers(self):
        from crustel.core.config_manager import CPU_LITE_MODEL
        from crustel.core.app_logic import redownload_tag_model
        from unittest.mock import Mock
        import torch

        self.assertIn(CPU_LITE_MODEL, TAG_MODELS)
        with patch.object(torch.cuda, "is_available", return_value=True):
            device = classifier.get_device(CPU_LITE_MODEL)
            self.assertEqual(device.type, "cpu")
        with TemporaryDirectory() as folder:
            cache = Path(folder)
            csv = cache / "selected_tags.csv"
            csv.write_text("name,category\nsky,0\n", encoding="utf8")
            net = torch.nn.Sequential(torch.nn.Linear(4, 1))
            with (patch.object(classifier.timm, "create_model", return_value=net) as create,
                  patch.object(classifier, "resolve_data_config", return_value={}),
                  patch.object(classifier, "create_transform", return_value=Mock()),
                  patch.object(classifier, "hf_hub_download", return_value=csv) as download):
                model, _, names, _ = classifier.load_wd_tagger(CPU_LITE_MODEL, device, cache)
            create.assert_called_once_with(f"hf-hub:{LEGACY_TAG_MODEL}", pretrained=True, cache_dir=cache)
            self.assertEqual(download.call_args.kwargs["repo_id"], LEGACY_TAG_MODEL)
            self.assertEqual(names, ["sky"])
            self.assertEqual(model[0].weight().dtype, torch.qint8)
            self.assertEqual(model(torch.ones(1, 4)).shape, (1, 1))
            with patch("huggingface_hub.hf_hub_download") as refresh:
                redownload_tag_model(CPU_LITE_MODEL, cache)
                self.assertEqual(refresh.call_args.kwargs["repo_id"], LEGACY_TAG_MODEL)

    def test_live_search_merges_completed_batches_without_overwriting_cache(self):
        from crustel.core.live_tags import LiveTags, publish, snapshot

        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "tags.npz"
            files = [root / f"{n}.png" for n in range(3)]
            for path in files:
                path.touch()
            np.savez(db, files=list(map(str, files[:2])), X=[[.2], [.7]], tag_names=["sky"])
            original = db.read_bytes()
            live = LiveTags(None)
            try:
                publish(live.folder, 0, files[1:], np.array([[.8], [.9]]), ["sky"])
                (live.folder / "2.tmp").write_bytes(b"incomplete")
                self.assertEqual(live.read(0)[files[1]], {"sky": .8})
                paths, rows = snapshot(db, live.folder)
                self.assertEqual(paths, [files[1], files[2], files[0]])
                np.testing.assert_allclose(rows, [[.8], [.9], [.2]])
                self.assertEqual(db.read_bytes(), original)
            finally:
                live.directory.cleanup()

    def test_cpu_percentage_migration_and_scaling(self):
        from crustel.core.app_logic import _build_child_env
        with TemporaryDirectory() as folder:
            path = Path(folder) / "limits.json"
            with patch("os.process_cpu_count", return_value=24):
                for count, percent in [(0, 100), (4, 17), (12, 50)]:
                    path.write_text(json.dumps({"cpu_limit": count}))
                    settings = load_settings(path)
                    self.assertEqual(settings.cpu_percent, percent)
                    self.assertEqual(_build_child_env(settings)["CRUSTEL_CPU_LIMIT"], str(count))
                save_settings(settings, path)
            for capacity, expected in [(1, 1), (8, 4), (16, 8), (24, 12)]:
                with patch("os.process_cpu_count", return_value=capacity):
                    self.assertEqual(_build_child_env(load_settings(path))["CRUSTEL_CPU_LIMIT"], str(expected))

    def test_resource_limits_shorten_gpu_bursts_and_leave_cpu_unpaced(self):
        from crustel.analysis import resource_limits as limits
        gpu = classifier.torch.device("cuda")
        cpu = classifier.torch.device("cpu")
        with patch.multiple(limits, CPU_LIMIT=3, GPU_LIMIT=50):
            self.assertEqual(limits.worker_count(24), 3)
            self.assertEqual(limits.worker_count(2), 2)
            self.assertEqual(limits.batch_size(64, gpu), 1)
            self.assertEqual(limits.batch_size(64, cpu), 64)
            with (patch.object(classifier.torch.cuda, "synchronize") as sync,
                  patch.object(limits.time, "perf_counter", side_effect=[1.0, 1.125]),
                  patch.object(limits.time, "sleep") as sleep):
                with limits.gpu_budget(cpu):
                    pass
                sleep.assert_not_called()
                with limits.gpu_budget(gpu):
                    pass
                sync.assert_called_once_with(gpu)
                sleep.assert_called_once_with(.125)
        with patch.multiple(limits, CPU_LIMIT=0, GPU_LIMIT=100):
            self.assertEqual(limits.batch_size(64, gpu), 64)
            self.assertEqual(limits.worker_count(24), 24)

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
    def test_offline_root_survives_incremental_analysis_and_empty_scan(self, extract, _device):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "photos.npz"
            online, offline = root / "local", root / "drive"
            online.mkdir()
            old, new, remote = online / "old.png", online / "new.png", offline / "old.png"
            new.touch()
            classifier.save_cache(db, [old, remote], np.array([[.2], [.8]], dtype=np.float16),
                                  ["sky"], ["a", "b"], ["c", "d"], ["x", "y"])
            extract.return_value = ([new], np.array([[.5]], dtype=np.float16), ["sky"])
            classifier.main(offline, db, extra_input=(online,))
            self.assertEqual(extract.call_args.args[0], [new])
            self.assertEqual(set(classifier._load_features(db)[0]), {new, remote})
            new.unlink()
            classifier.main(offline, db, extra_input=(online,))
            paths, matrix, tags = classifier._load_features(db)
            self.assertEqual(paths, [remote])
            self.assertAlmostEqual(float(matrix[0, 0]), .8, places=3)
            offline.mkdir()
            remote.touch()
            classifier.main(offline, db, extra_input=(online,))
            extract.assert_called_once()
            remote.unlink()
            classifier.main(offline, db, extra_input=(online,))
            self.assertEqual(classifier._load_features(db)[1].shape, (0, 1))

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
