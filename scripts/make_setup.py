# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Generate setup.iss from the project version and PyInstaller output path."""

import argparse
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()

    metadata = json.loads((ROOT / "app_version.json").read_text(encoding="utf-8"))
    version = metadata["version"].removeprefix("v")
    if not re.fullmatch(r"[0-9][A-Za-z0-9.+_-]*", version):
        parser.error("Invalid version in app_version.json")

    template = (ROOT / "setup.iss.in").read_text(encoding="utf-8")
    script = template.replace("<version>", version).replace("<dist_dir>", str(args.dist_dir.resolve()))
    (ROOT / "setup.iss").write_text(script, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
