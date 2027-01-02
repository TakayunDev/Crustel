# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from PIL import Image

from scripts.package_windows import write_portable_zip
from scripts.portable_icon import DEVELOPMENT_PALETTE, build_icon


class PortableIconTests(TestCase):
    def test_development_icon_is_green(self):
        asset = Path(__file__).resolve().parents[1] / "assets/crustel-dev.ico"
        with TemporaryDirectory() as tmp:
            generated = Path(tmp) / "dev.ico"
            build_icon(generated, DEVELOPMENT_PALETTE)
            with Image.open(asset) as icon, Image.open(generated) as expected:
                self.assertEqual(icon.ico.sizes(), expected.ico.sizes())
                for size in expected.ico.sizes():
                    image = icon.ico.getimage(size)
                    self.assertEqual(image.tobytes(), expected.ico.getimage(size).tobytes())
                    red, green, blue, _ = image.getpixel((size[0] // 2, size[1] // 2))
                    self.assertGreater(green, max(red, blue))

    def test_zip_only_changes_portable_launcher_and_qt_icon(self):
        with TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            build = Path(tmp) / "build"
            build.mkdir()
            root = dist / "Crustel"
            icon = root / "_internal/assets/crustel.ico"
            icon.parent.mkdir(parents=True)
            original = (Path(__file__).resolve().parents[1] / "assets/crustel.ico").read_bytes()
            icon.write_bytes(original)
            (root / "Crustel.exe").write_bytes(b"installed")
            (root / "shared.txt").write_bytes(b"unchanged")
            (build / "portable.exe").write_bytes(b"portable")
            amber = build / "portable.ico"
            build_icon(amber)
            with Image.open(amber) as colored, Image.open(icon) as blue:
                self.assertEqual(colored.ico.sizes(), blue.ico.sizes())
                self.assertGreater(colored.getpixel((128, 128))[0], blue.getpixel((128, 128))[0])
            write_portable_zip(dist, "test")
            with ZipFile(dist / "Crustel-test-windows-x64.zip") as archive:
                self.assertEqual(archive.read("Crustel/Crustel.exe"), b"portable")
                self.assertEqual(archive.read("Crustel/_internal/assets/crustel.ico"), amber.read_bytes())
                self.assertEqual(archive.read("Crustel/shared.txt"), b"unchanged")
            self.assertEqual(icon.read_bytes(), original)
            self.assertEqual((root / "Crustel.exe").read_bytes(), b"installed")
