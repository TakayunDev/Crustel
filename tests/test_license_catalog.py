# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from importlib import metadata
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from crustel.core.license_catalog import _direct_dependencies, _license_label, collect_licenses
from scripts.package_windows import check_distribution
from scripts.qt_sources import check_sources, source_urls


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

    def test_windows_record_paths_and_notice_only(self):
        (self.info / "NOTICE").write_text("Attribution")
        record = self.info / "RECORD"
        record.write_text("demo_import/__init__.py,,\ndemo_lib-1.2.dist-info/NOTICE,,\n")
        with self.assertRaisesRegex(ValueError, "demo-lib"):
            collect_licenses({self.module}, strict=True)
        self.assertEqual(_license_label(metadata.PackagePath(r"demo_lib-1.2.dist-info\LICENSE")), "LICENSE")

    def test_reviewed_fallback_is_version_specific(self):
        (self.info / "METADATA").write_text("Name: tokenizers\nVersion: 0.23.3\n")
        text = collect_licenses({self.module}, strict=True)["tokenizers 0.23.3"]
        self.assertIn("END OF TERMS AND CONDITIONS", text)
        (self.info / "METADATA").write_text("Name: tokenizers\nVersion: 1.0.0\n")
        with self.assertRaisesRegex(ValueError, "tokenizers"):
            collect_licenses({self.module}, strict=True)

    def test_source_reads_requirements(self):
        requirements = self.root / "requirements.txt"
        requirements.write_text("# dependencies\ndemo-lib[extra]>=1.0\n")
        with patch("crustel.core.license_catalog.metadata.distribution", return_value=self.dist) as lookup:
            self.assertEqual(list(_direct_dependencies(requirements)), [self.dist])
            lookup.assert_called_once_with("demo-lib")


class ReleaseLicenseTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.internal = self.root / "_internal"
        self.internal.mkdir()

    def test_reject_nvidia_dlls_even_outside_vendor_directory(self):
        for rel in ("nvidia/other.dll", "CUDNN64_9.DLL", "nested/cublasLt64_13.dll"):
            with self.subTest(rel=rel):
                path = self.internal / rel
                path.parent.mkdir(exist_ok=True)
                path.touch()
                with self.assertRaisesRegex(ValueError, "NVIDIA"):
                    check_distribution(self.root)
                path.unlink()

    def test_reject_incomplete_catalog(self):
        catalog = self.internal / "licenses.json"
        catalog.write_text('{"torchvision 1": "BSD"}')
        with self.assertRaisesRegex(ValueError, "Missing license text"):
            check_distribution(self.root)
        catalog.write_text('{}')
        with self.assertRaisesRegex(ValueError, "Missing license entry"):
            check_distribution(self.root)

    def test_qt_sources_match_versions_and_hashes(self):
        version = "6.12.1"
        (self.root / "Qt-runtime.json").write_text(json.dumps(
            {"PySide6-Essentials": version, "shiboken6": version}))
        dest = self.root / "sources"
        dest.mkdir()
        checksums = {}
        for urls in source_urls(version):
            archive = dest / urls[0].rsplit("/", 1)[1]
            archive.write_bytes(b"source")
            checksums[archive.name] = hashlib.sha256(b"source").hexdigest()
        (dest / "sha256.json").write_text(json.dumps(checksums))
        check_sources(self.root)
        archive.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "checksum"):
            check_sources(self.root)
        archive.unlink()
        with self.assertRaises(FileNotFoundError):
            check_sources(self.root)

    def test_builtin_models_have_notices(self):
        from crustel.core.config_manager import SEMANTIC_MODELS, TRANSLATION_MODELS
        root = Path(__file__).resolve().parents[1]
        repos = set(json.loads((root / "config/tag_models.json").read_text("utf8")))
        repos.update(SEMANTIC_MODELS, TRANSLATION_MODELS, {"deepghs/anime_face_detection"})
        for file in ("licenses/AI-models.txt", "docs/licenses.md", "docs/licenses.en.md"):
            notice = (root / file).read_text("utf8")
            for model in repos:
                self.assertIn("https://huggingface.co/" + model, notice)
