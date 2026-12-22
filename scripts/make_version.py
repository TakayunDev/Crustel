# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Generate app_version.json from the release tag or the nearest local tag."""

import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def resolve_version():
    if os.environ.get("GITHUB_REF_TYPE") == "tag":
        tag = os.environ.get("GITHUB_REF_NAME", "")
        if not TAG.fullmatch(tag):
            raise ValueError(f"Invalid release tag {tag!r}, expected vMAJOR.MINOR.PATCH")
        return tag

    command = ["git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*"]
    while True:
        try:
            tag = subprocess.check_output(
                command, cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            return "v0.0.0"
        if TAG.fullmatch(tag):
            return tag
        command.extend(["--exclude", tag])


def generate_version():
    version = resolve_version()
    data = json.dumps({"version": version}, indent=2) + "\n"
    output = ROOT / "build" / "app_version.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(data, encoding="utf-8")
    return version


if __name__ == "__main__":
    print(generate_version())
