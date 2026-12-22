# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, PngImagePlugin

import image_actions
from image_actions.vrchat import WORLD_ID
from crustel.core.i18n_manager import t


WORLD = "wrld_4432ea9b-729c-46e3-8eaf-846aa0a37fdd"


class ImageActionTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "image.png"
        self.image = Image.new("RGB", (8, 8))

    def test_world_ids_in_metadata(self):
        self.assertEqual(WORLD_ID.findall(f"{WORLD}:12345 / {WORLD}"), [WORLD, WORLD])
        for invalid in (WORLD[:-1], WORLD + "a", "x" + WORLD, WORLD.replace("wrld_", "usr_")):
            self.assertIsNone(WORLD_ID.search(invalid))

    def test_file_action_without_metadata(self):
        for missing in (True, False):
            if not missing:
                self.image.save(self.path)
            labels = dict(image_actions.menu_items(self.path))
            self.assertIn(t("common.open_location"), labels)
            self.assertNotIn(t("common.open_world"), labels)

    @patch("webbrowser.open")
    def test_distinct_worlds_open_their_own_page(self, launch):
        other = WORLD[:-1] + "a"
        info = PngImagePlugin.PngInfo()
        info.add_itxt("XML:com.adobe.xmp", f'<root><WorldID>{WORLD}</WorldID></root>')
        info.add_text("Comment", f"{WORLD.upper()}:12345 {other}")
        self.image.save(self.path, pnginfo=info)
        label = t("common.open_world")
        commands = [(key, run) for key, run in image_actions.menu_items(self.path)
                    if key.startswith(label)]
        self.assertEqual(len(commands), 2)
        for expected, (key, run) in zip((WORLD, other), commands):
            self.assertIn(expected, key)
            run()
            launch.assert_called_with(f"https://vrchat.com/home/world/{expected}")

    def test_new_module_is_discovered_for_menus_and_links(self):
        module = self.path.parent / "example_action.py"
        module.write_text(
            "import re\n"
            "from . import ImageAction\n"
            "ACTIONS = (ImageAction('example', lambda path, value: (path, value), "
            "re.compile('demo-[0-9]+')), )\n",
            encoding="utf-8",
        )
        self.addCleanup(sys.modules.pop, "image_actions.example_action", None)
        self.addCleanup(image_actions.actions.cache_clear)
        with patch.object(image_actions, "__path__", [*image_actions.__path__, str(module.parent)]):
            image_actions.actions.cache_clear()
            with patch("image_actions.read_image_metadata") as read:
                read.return_value = ("", "", [("Comment", f"{WORLD} demo-42")])
                commands = dict(image_actions.menu_items(self.path))
                read.assert_called_once()
            self.assertEqual(commands["example"](), (self.path, "demo-42"))
            start, end, action, value = next(image_actions.links("a demo-42!"))
            self.assertEqual((start, end, action.label_key, value), (2, 9, "example", "demo-42"))
