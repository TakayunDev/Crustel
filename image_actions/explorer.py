# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Reveal the selected image in Windows Explorer."""

import os
from pathlib import Path
import subprocess

from . import ImageAction


def reveal_file(path, _value):
    target = Path(path).absolute()
    target.stat()
    explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
    # Explorer expects the quoted path immediately after the comma.
    subprocess.Popen(f'"{explorer}" /select,"{target}"', executable=str(explorer))


ACTIONS = (ImageAction("common.open_location", reveal_file),)
