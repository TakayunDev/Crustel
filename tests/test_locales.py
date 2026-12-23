# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
import re
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory
from unittest import TestCase

from crustel.core.config_manager import load_settings
from crustel.core.i18n_manager import LOCALES_DIR, SUPPORTED_LANGS


class LocaleTests(TestCase):
    def test_installer_languages_match_app_settings(self):
        template = LOCALES_DIR.parent / "packaging" / "setup.iss.in"
        script = template.read_text(encoding="utf-8")
        languages = re.findall(r'^Name: "(\w+)"; MessagesFile:', script, re.MULTILINE)
        codes = dict(re.findall(r"^(\w+)\.AppLanguage=([\w-]+)$", script, re.MULTILINE))
        self.assertCountEqual(languages, codes.keys())
        self.assertCountEqual(codes.values(), SUPPORTED_LANGS)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "crustel_launcher_settings.json"
            for name, code in codes.items():
                with self.subTest(language=name):
                    path.write_text(json.dumps({"lang": code}), encoding="utf-8")
                    self.assertEqual(load_settings(path).lang, code)

    def test_translation_keys_and_placeholders_match(self):
        def catalog(lang):
            path = LOCALES_DIR / f"{lang}.json"
            return json.loads(path.read_text(encoding="utf-8"))

        def fields(text):
            return {field for _, field, _, _ in Formatter().parse(text) if field is not None}

        original = catalog("ja")
        for lang in SUPPORTED_LANGS:
            with self.subTest(lang=lang):
                translated = catalog(lang)
                self.assertEqual(original.keys(), translated.keys())
                for key, text in original.items():
                    self.assertTrue(translated[key].strip(), key)
                    self.assertEqual(fields(text), fields(translated[key]), key)
