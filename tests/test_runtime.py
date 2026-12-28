# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from crustel.core.runtime import Runtimes


class RuntimeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            for name in ("torch/__init__.py", "torchvision/__init__.py", "torchgen/__init__.py",
                         "torch/lib/torch_cpu.dll"):
                archive.writestr(name, b"test")
        self.content = data.getvalue()
        digest = hashlib.sha256(self.content).hexdigest()
        part = dict(url="https://download.pytorch.org/torch.whl", size=len(self.content), sha256=digest)
        path = root / "manifest.json"
        path.write_text(json.dumps(dict(cpu=[part])))
        self.manager = Runtimes(path, root)
        self.partial = root / (digest + ".part")

    @patch("crustel.core.runtime.urlopen")
    def test_resume_reuse_and_remove(self, urlopen):
        self.manager.data["cpu"][0]["size"] = None
        self.partial.write_bytes(self.content[:10])
        response = io.BytesIO(self.content[10:])
        response.status = 206
        response.headers = {"Content-Range": f"bytes 10-{len(self.content)-1}/{len(self.content)}"}
        urlopen.return_value = response
        self.manager.install("cpu", lambda _: None)
        self.assertEqual(urlopen.call_args.args[0].get_header("Range"), "bytes=10-")
        self.manager.select("cpu")
        self.manager.data["cpu"][0]["url"] = "https://example.org/v2/"
        self.assertTrue(self.manager.ready(self.manager.selected()))
        self.manager.remove("cpu")
        self.assertFalse(self.manager.ready("cpu"))
        self.assertIsNone(self.manager.selected())

    def test_missing_torchgen_requires_repair(self):
        self.partial.write_bytes(self.content)
        self.manager.install("cpu", lambda _: None)
        (self.manager.folder("cpu") / "torchgen/__init__.py").unlink()
        self.assertFalse(self.manager.ready("cpu"))

    def test_bad_repair_preserves_previous_install(self):
        self.partial.write_bytes(self.content)
        self.manager.install("cpu", lambda _: None)
        self.partial.write_bytes(bytes(len(self.content)))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.manager.install("cpu", lambda _: None)
        self.assertFalse(self.partial.exists())
        self.assertTrue(self.manager.ready("cpu"))

    @patch("crustel.core.runtime.urlopen")
    def test_cancel_and_server_ignoring_range(self, urlopen):
        self.partial.write_bytes(b"old")
        response = io.BytesIO(self.content)
        response.status = 200
        response.headers = {}
        urlopen.return_value = response

        def cancel(_):
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            self.manager.install("cpu", cancel)
        self.assertEqual(self.partial.read_bytes(), self.content)
        self.assertFalse(self.manager.ready("cpu"))
        self.manager.install("cpu", lambda _: None)
        self.assertTrue(self.manager.ready("cpu"))
        urlopen.assert_called_once()

    def test_locked_windows_manifest(self):
        from scripts.runtime_manifest import build_manifest
        data = build_manifest(Path(__file__).resolve().parents[1] / "uv.lock")
        self.assertEqual(len(data["cpu"]), 2)
        for variant, backend in (("cpu", "cpu"), ("gpu", "cu132")):
            urls = [p["url"] for p in data[variant]]
            self.assertEqual(sum(f"/whl/{backend}/" in url for url in urls), 2)
            self.assertTrue(all(url.endswith(".whl") and "cp315t" not in url for url in urls))
            self.assertTrue(all(len(p["sha256"]) == 64 for p in data[variant]))
        self.assertTrue(any("nvidia_cublas-" in p["url"] for p in data["gpu"]))

    @patch("crustel.core.runtime.urlopen")
    def test_missing_size_and_unsatisfiable_range(self, urlopen):
        from urllib.error import HTTPError
        part = self.manager.data["cpu"][0]
        part["size"] = None
        self.partial.write_bytes(b"corrupt")
        response = io.BytesIO(self.content)
        response.status = 200
        response.headers = {"Content-Length": str(len(self.content))}
        urlopen.side_effect = [HTTPError(part["url"], 416, "Range", {}, None), response]
        self.manager.install("cpu", lambda _: None)
        self.assertEqual(urlopen.call_count, 2)
        self.assertIsNone(urlopen.call_args.args[0].get_header("Range"))
        self.assertTrue(self.manager.ready("cpu"))

    def test_multiple_wheels_and_data_layout(self):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("example.data/platlib/example/module.pyd", b"binary")
            archive.writestr("example.data/scripts/script", b"unused")
        digest = hashlib.sha256(data.getvalue()).hexdigest()
        self.manager.data["cpu"].append(dict(url="https://files.pythonhosted.org/a.whl",
                                             size=None, sha256=digest))
        self.partial.write_bytes(self.content)
        (self.partial.parent / (digest + ".part")).write_bytes(data.getvalue())
        self.manager.install("cpu", lambda _: None)
        target = self.manager.folder("cpu")
        self.assertEqual((target / "example/module.pyd").read_bytes(), b"binary")
        self.assertFalse((target / "example.data").exists())

    def test_setup_progress_tracks_install_and_reuse(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from crustel.ui import runtime_setup

        app = QApplication.instance() or QApplication([])
        panel = runtime_setup.SetupProgress()
        self.addCleanup(panel.close)
        self.partial.write_bytes(self.content)
        states = []

        def record(stage):
            panel.show_stage(stage)
            checked = [key for key, label in panel.steps.items()
                       if label.isVisible() and label.text().startswith("✓")]
            states.append((stage, checked, panel.bar.maximum()))

        with patch.object(runtime_setup.subprocess, "run"):
            job = runtime_setup.Installer(self.manager, "cpu", False)
            job.stage.connect(record)
            job.progress.connect(panel.bar.setValue)
            job.run()
            self.assertIsNone(job.error)
            record(None)
            self.assertEqual(panel.bar.value(), 100)
            panel.hide()
            job.run()
            self.assertIsNone(job.error)
        self.assertEqual(states, [
            ("download", [], 100),
            ("extract", ["download"], 0),
            ("check", ["download", "extract"], 0),
            (None, ["download", "extract", "check"], 100),
            ("check", [], 0),
        ])
        self.assertTrue(panel.steps["download"].isHidden())
        self.assertTrue(panel.steps["extract"].isHidden())

    def test_setup_selects_installed_runtime(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialogButtonBox
        from crustel.ui import runtime_setup
        app = QApplication.instance() or QApplication([])
        self.partial.write_bytes(self.content)
        self.manager.data["gpu"] = []
        self.manager.install("cpu", lambda _: None)

        labels = []
        footer = []

        def click():
            dialog = app.activeModalWidget()
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            cpu, gpu = dialog.findChildren(runtime_setup.RuntimeCard)
            menu = dialog.findChild(runtime_setup.QMenu)
            buttons = dialog.findChild(QDialogButtonBox)
            footer.append([a.text() for a in menu.actions() if a.isVisible()])
            labels.extend([dialog.windowIcon().isNull(), cpu.state.text(), gpu.state.text()])
            QTest.mouseClick(gpu, Qt.LeftButton, pos=gpu.rect().center())
            footer.append(menu.parentWidget().isVisible())
            labels.extend([gpu.isChecked(), dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).text()])
            cpu.click()
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            footer.append([b.text() for b in buttons.buttons() if b.isVisible()])
            footer.append(menu.parentWidget().isVisible())

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: app.activeModalWidget().reject())
        timer.start(5000)
        QTimer.singleShot(20, click)
        with (patch.object(runtime_setup, "Runtimes", return_value=self.manager),
              patch.object(runtime_setup, "recommended", return_value="cpu"),
              patch.object(runtime_setup.subprocess, "run") as probe):
            self.assertTrue(runtime_setup.configure())
            probe.assert_called_once()
        timer.stop()
        self.assertFalse(labels[0])
        self.assertEqual(footer, [
            [runtime_setup.t("runtime.repair"), runtime_setup.t("runtime.remove")],
            False, [runtime_setup.t("classifier.stop")], False,
        ])
        self.assertEqual(labels[3:], [True, runtime_setup.t("runtime.install")])
        self.assertIn(runtime_setup.t("runtime.installed"), labels[1])
        self.assertIn(runtime_setup.t("runtime.missing"), labels[2])
        self.assertEqual(self.manager.selected(), "cpu")
