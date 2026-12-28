# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from crustel.analysis import category_names as names
from crustel.core.cache_cleanup import cache_files
from crustel.core.config_manager import LauncherSettings
from crustel.core.tag_aliases import japanese_terms


class CategoryNameTests(TestCase):
    def test_contrast_and_cache(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            a, b = root / "a", root / "b"
            locations = {a: ("top", "first", 0), b: ("top", "second", 0)}
            tags = {a: {"common": .95, "unique": .8}, b: {"common": .95, "different": .9}}
            profiles = dict(names.profiles(locations, tags))
            self.assertEqual(next(iter(profiles["top", "first"])), "unique")
            updates = []
            with patch.object(names, "get_generator") as model:
                engine = model.return_value
                engine.batch_size = 16
                engine.batch.side_effect = lambda requests: ["写真"] * len(requests)
                names.generate(root, locations, tags, lambda: False, updates.append)
                self.assertEqual(len(updates[-1]), 3)
                engine.batch.assert_called_once()
                self.assertEqual(len(engine.batch.call_args.args[0]), 3)
                model.reset_mock()
                tags[a]["unique"] = .79
                names.generate(root, locations, tags, lambda: False, updates.append)
                model.assert_not_called()
                tags[a] = {"common": .95, "new": .9, "other": .85}
                names.generate(root, locations, tags, lambda: False, updates.append)
                self.assertEqual(len(engine.batch.call_args.args[0]), 2)
                names.generate(root, locations, tags, lambda: False, updates.append, names.QWEN_MODEL)
                self.assertEqual(len(engine.batch.call_args.args[0]), 3)
                model.reset_mock()
                names.generate(root, locations, tags, lambda: False, updates.append)
                model.assert_not_called()
            settings = LauncherSettings("", folder, "test.npz")
            self.assertIn(root / names.DATABASE, cache_files(settings, "results"))
            self.assertNotIn(root / names.DATABASE, cache_files(settings, "models"))

    def test_download_requires_explicit_consent(self):
        with TemporaryDirectory() as folder, patch("huggingface_hub.snapshot_download") as fetch:
            root = Path(folder)
            for model in names.TRANSLATION_MODELS:
                with self.assertRaises(names.DownloadRequired):
                    names.model_folder(root, model)
                fetch.assert_not_called()
            with self.assertRaises(FileNotFoundError):
                names.model_folder(root, names.ELAN_MODEL, download=True)
            fetch.assert_called_once()

    def test_retry_missing_titles_even_without_tags(self):
        with TemporaryDirectory() as folder, patch.object(names, "get_generator") as model:
            root = Path(folder)
            loc = {root: ("00_character", "cat_01_ears", 0)}
            engine = model.return_value
            engine.batch_size = 16
            engine.batch.return_value = ["人物", ""]
            names.generate(root, loc, {}, lambda: False, lambda _: None)
            engine.batch.return_value = ["猫耳"]
            updates = []
            names.generate(root, loc, {}, lambda: False, updates.append)
            engine.batch.assert_called_with([(["cat ears"], False)])
            self.assertEqual(len(updates[-1]), 2)

    def test_translator_reuse(self):
        self.addCleanup(names.get_generator.cache_clear)
        with patch.object(names, "Translator") as translator:
            root = Path("example")
            names.get_generator(root, names.ELAN_MODEL)
            names.get_generator(root, names.ELAN_MODEL)
            translator.assert_called_once_with(root)

    def test_title_output(self):
        self.assertEqual(names.clean_title("夜空の星」補足"), "夜空の星")
        self.assertEqual(names.clean_title("海の夕照"), "海の夕照")
        self.assertEqual(names.clean_title("猫耳のmaid」"), "猫耳")
        self.assertFalse(names.clean_title("tag1, tag2"))
        self.assertFalse(names.clean_title("<b>夜</b>"))

    def test_tag_cache_is_separate_from_category_names(self):
        with TemporaryDirectory() as folder, patch.object(names, "get_generator") as model:
            root = Path(folder)
            engine = model.return_value
            engine.batch_size = 8
            engine.translate_tags.return_value = ["星", "流れ星"]
            translated = {}
            for _ in range(2):
                names.generate(root, {}, {}, lambda: False, self.fail, tags=("star", "shooting_star"),
                               publish_tags=translated.update)
            self.assertEqual(translated, {"star": "星", "shooting_star": "流れ星"})
            engine.translate_tags.assert_called_once()
            engine.batch.assert_not_called()

    def test_person_suffix_compounds(self):
        self.assertEqual(japanese_terms("furry_female")[0], "ケモノ娘")
        self.assertIn("獣人女性", japanese_terms("furry_female"))
        self.assertEqual(japanese_terms("furry_male")[0], "ケモノ男性")
        self.assertIn("獣人男性", japanese_terms("furry_male"))
        self.assertEqual(japanese_terms("dog_girl")[0], "犬娘")
        self.assertEqual(japanese_terms("cat_ears_female")[0], "猫耳娘")
        # Explicit entries and older compositions keep priority.
        self.assertEqual(japanese_terms("cat_girl"), ("猫娘",))
        self.assertEqual(japanese_terms("cat_ears")[0], "猫耳")
        self.assertEqual(japanese_terms("blue_hair")[0], "青髪")
        self.assertEqual(japanese_terms("witch_female")[0], "魔女")
        self.assertEqual(japanese_terms("female")[0], "女性")
        self.assertEqual(japanese_terms("male")[0], "男性")
        self.assertFalse(japanese_terms("unknown_female"))

    def test_split_fallback_recovers_rejected_compound_tags(self):
        with TemporaryDirectory() as folder, patch.object(names, "get_generator") as model:
            root = Path(folder)
            engine = model.return_value
            engine.batch_size = 8
            # The whole tag is rejected, the split words succeed (girl is dictionary).
            engine.translate_tags.side_effect = [["dragon girl"], ["竜"]]
            translated = {}
            names.generate(root, {}, {}, lambda: False, self.fail,
                           tags=("dragon_girl",), publish_tags=translated.update)
            self.assertEqual(translated, {"dragon_girl": "竜女の子"})
            self.assertEqual(engine.translate_tags.call_args_list[1].args[0], ["dragon"])
            # Cached: a second run publishes without asking the model again.
            translated.clear()
            names.generate(root, {}, {}, lambda: False, self.fail,
                           tags=("dragon_girl",), publish_tags=translated.update)
            self.assertEqual(translated, {"dragon_girl": "竜女の子"})
            self.assertEqual(engine.translate_tags.call_count, 2)

    def test_split_fallback_failure_stays_uncached(self):
        with TemporaryDirectory() as folder, patch.object(names, "get_generator") as model:
            root = Path(folder)
            engine = model.return_value
            engine.batch_size = 8
            engine.translate_tags.side_effect = lambda tags: [tag.replace("_", " ") for tag in tags]
            translated = {}
            for _ in range(2):
                names.generate(root, {}, {}, lambda: False, self.fail,
                               tags=("zxqv_wobble",), publish_tags=translated.update)
            self.assertEqual(translated, {})
            # Retried each time because nothing was cached.
            self.assertEqual(engine.translate_tags.call_count, 4)

    def test_no_tags_or_cancelled(self):
        with TemporaryDirectory() as folder, patch.object(names, "get_generator") as model:
            root = Path(folder)
            names.generate(root, {}, {}, lambda: False, self.fail)
            names.generate(root, {root: ("a", "b", 0)}, {root: {"x": .9}}, lambda: True, self.fail)
            model.assert_not_called()
