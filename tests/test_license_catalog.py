# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from crustel.core.license_catalog import _direct_dependencies, collect_licenses


class LicenseCatalogTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.module = self.root / "demo_import" / "__init__.py"
        self.module.parent.mkdir()
        self.module.touch()
        self.info = self.root / "demo_lib-1.2.dist-info"
        self.info.mkdir()
        (self.info / "METADATA").write_text("Name: demo-lib\nVersion: 1.2\n")
        (self.info / "RECORD").write_text("demo_import/__init__.py,,\n")
        self.dist = metadata.Distribution.at(self.info)
        distributions = patch("crustel.core.license_catalog.metadata.distributions", return_value=[self.dist])
        distributions.start()
        self.addCleanup(distributions.stop)

    def test_bundle_tracks_addition_and_removal(self):
        for rel in ("demo_lib-1.2.dist-info/licenses/LICENSE", "demo_import/COPYING.txt"):
            with self.subTest(path=rel):
                path = self.root / rel
                path.parent.mkdir(exist_ok=True)
                path.write_text("Demo terms")
                (self.info / "RECORD").write_text(f"demo_import/__init__.py,,\n{rel},,\n")
                self.assertIn("Demo terms", collect_licenses({self.module})["demo-lib 1.2"])
                self.assertNotIn("demo-lib 1.2", collect_licenses(set()))

    def test_missing_license_is_visible(self):
        with self.assertWarnsRegex(UserWarning, "demo-lib"):
            self.assertIn("demo-lib 1.2", collect_licenses({self.module}))

    def test_source_reads_requirements(self):
        requirements = self.root / "requirements.txt"
        requirements.write_text("# dependencies\ndemo-lib[extra]>=1.0\n")
        with patch("crustel.core.license_catalog.metadata.distribution", return_value=self.dist) as lookup:
            self.assertEqual(list(_direct_dependencies(requirements)), [self.dist])
            lookup.assert_called_once_with("demo-lib")
