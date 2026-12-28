# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from crustel.core import i18n_manager as i18n
from crustel.ui import tutorial
from crustel.ui import tutorial_preview


class TutorialTests(TestCase):
    def test_preview_tag_worker_filters_scores_without_scanning(self):
        import numpy as np
        from crustel.analysis.tutorial_samples import analyze
        files = [Path("one.png")]
        rows = np.array([[.9, .1]])
        with patch.dict("os.environ", CRUSTEL_TAG_MODEL="test"), \
                patch("crustel.analysis.cluster_2tier.get_device", return_value="cpu"), \
                patch("crustel.analysis.cluster_2tier.extract_wd_features",
                      return_value=(files, rows, ["sky", "sun"])) as extract:
            self.assertEqual(analyze("tags", files, Path("models")), {"one.png": {"sky": .9}})
            extract.assert_called_once_with(files, "cpu", Path("models"), "test")

    def test_samples_skip_unreadable_files_and_limit_decoding(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            bad = base / "bad.png"
            bad.write_bytes(b"invalid")
            photo = base / "photo.png"
            Image.new("RGB", (1200, 600), "red").save(photo)
            samples = tutorial_preview.load_samples([bad, base / "missing.png"] + [photo] * 6)
            self.assertEqual(len(samples), 4)
            self.assertEqual(samples[0].original_size, (1200, 600))
            self.assertEqual(samples[0].image.width(), 640)
            self.assertEqual(samples[0].image.pixelColor(0, 0).name(), "#ff0000")

    def test_step_images_prefer_localized_then_shared_then_diagram(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "ja").mkdir()
            with patch.object(tutorial_preview, "IMAGE_DIR", base):
                self.assertIsNone(tutorial_preview.load_preview("folder", "ja"))
                Image.new("RGB", (300, 150)).save(base / "folder.png")
                localized = base / "ja" / "folder.jpg"
                Image.new("RGB", (100, 80)).save(localized)
                self.assertEqual(tutorial_preview.load_preview("folder", "ja").size, (100, 80))
                self.assertEqual(tutorial_preview.load_preview("folder", "en").size, (300, 150))
                localized.write_bytes(b"invalid image")
                self.assertEqual(tutorial_preview.load_preview("folder", "ja").size, (300, 150))
                self.assertIsNone(tutorial_preview.load_preview("tags", "ja"))

    def test_first_launch_only(self):
        with TemporaryDirectory() as folder:
            marker = Path(folder) / "Crustel" / "tutorial-seen"
            with patch.object(tutorial, "SEEN_FILE", marker):
                first, second = Mock(), Mock()
                tutorial.Tutorial.show_first_run(first)
                tutorial.Tutorial.show_first_run(second)
                first.show.assert_called_once()
                second.show.assert_not_called()

    def test_all_steps_are_translated_and_formatted(self):
        self.addCleanup(i18n.set_language, i18n.get_language())
        for language in i18n.SUPPORTED_LANGS:
            with self.subTest(language=language):
                i18n.set_language(language)
                catalog = json.loads((i18n.LOCALES_DIR / f"{language}.json").read_text("utf-8"))
                for step in tutorial.STEPS:
                    self.assertTrue(catalog[f"tutorial.{step}.title"])
                    self.assertTrue(catalog[f"tutorial.{step}.body"])
                    self.assertNotIn("{", tutorial.step_text(step))
                self.assertIn(i18n.t("classifier.run"), tutorial.step_text("analysis"))
                self.assertIn(i18n.t("common.open_world"), tutorial.step_text("world"))
