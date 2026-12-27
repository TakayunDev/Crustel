# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Generate setup.iss from the project version and PyInstaller output path."""

import argparse
from pathlib import Path

from make_version import generate_version
from package_windows import check_distribution


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    check_distribution(args.dist_dir / "Crustel")

    version = generate_version().removeprefix("v")

    template = (ROOT / "packaging" / "setup.iss.in").read_text(encoding="utf-8")
    script = template.replace("<version>", version).replace("<dist_dir>", str(args.dist_dir.resolve()))
    (ROOT / "build" / "setup.iss").write_text(script, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
