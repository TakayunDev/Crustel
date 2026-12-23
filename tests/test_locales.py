# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
from string import Formatter
from unittest import TestCase

from crustel.core.i18n_manager import LOCALES_DIR, SUPPORTED_LANGS


class LocaleTests(TestCase):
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
