# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import make_version


class VersionTests(TestCase):
    @patch.dict("os.environ", GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v1.2.3")
    def test_release(self):
        with TemporaryDirectory() as root, patch.object(make_version, "ROOT", Path(root)):
            make_version.generate_version()
            data = json.loads((Path(root) / "build" / "app_version.json").read_text("utf-8"))
            self.assertEqual(data, {"version": "v1.2.3"})

    @patch.dict("os.environ", GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v1.2")
    def test_invalid_release(self):
        with self.assertRaises(ValueError):
            make_version.resolve_version()

    @patch.dict("os.environ", GITHUB_REF_TYPE="branch")
    def test_local(self):
        with patch("subprocess.check_output", side_effect=["v2.0.0-rc1", "v1.9.0", OSError()]):
            self.assertEqual(make_version.resolve_version(), "v1.9.0")
            self.assertEqual(make_version.resolve_version(), "v0.0.0")
