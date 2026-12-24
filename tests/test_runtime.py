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
            for name in ("torch/__init__.py", "torchvision/__init__.py", "torch/lib/torch_cpu.dll"):
                archive.writestr(name, b"test")
        self.content = data.getvalue()
        digest = hashlib.sha256(self.content).hexdigest()
        part = dict(name="runtime-cpu-0.zip", size=len(self.content), sha256=digest)
        path = root / "manifest.json"
        path.write_text(json.dumps(dict(cpu=[part], url="https://example.org/")))
        self.manager = Runtimes(path, root)
        self.partial = root / (digest + ".part")

    @patch("crustel.core.runtime.urlopen")
    def test_resume_reuse_and_remove(self, urlopen):
        self.partial.write_bytes(self.content[:10])
        response = io.BytesIO(self.content[10:])
        response.status = 206
        response.headers = {"Content-Range": "bytes 10-"}
        urlopen.return_value = response
        self.manager.install("cpu", lambda _: None)
        self.assertEqual(urlopen.call_args.args[0].get_header("Range"), "bytes=10-")
        self.manager.select("cpu")
        self.manager.data["url"] = "https://example.org/v2/"
        self.assertTrue(self.manager.ready(self.manager.selected()))
        self.manager.remove("cpu")
        self.assertFalse(self.manager.ready("cpu"))
        self.assertIsNone(self.manager.selected())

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

        def click():
            dialog = app.activeModalWidget()
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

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
        self.assertEqual(self.manager.selected(), "cpu")
