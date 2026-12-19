# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Add matching upstream source archives to the Windows release, without extracting them."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.request import urlopen


def source_urls(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Unexpected Qt version: {version}")
    series = version.rsplit(".", 1)[0]
    host = "https://download.qt.io"
    for component in ("qtbase", "qtimageformats", "qtsvg", "qttranslations"):
        name = f"{component}-everywhere-src-{version}.tar.xz"
        yield [f"{host}/{tree}/qt/{series}/{version}/submodules/{name}"
               for tree in ("official_releases", "archive")]
    name = f"pyside-setup-everywhere-src-{version}.tar.xz"
    yield [f"{host}/{tree}/QtForPython/pyside6/PySide6-{version}-src/{name}"
           for tree in ("official_releases", "archive")]


def download(url, target):
    with urlopen(url + ".sha256", timeout=30) as response:
        digest = response.read(1024).decode("ascii").split()[0]
    if not re.fullmatch("[a-fA-F0-9]{64}", digest):
        raise ValueError(f"Invalid checksum for {url}")
    if target.is_file():
        with target.open("rb") as existing:
            if hashlib.file_digest(existing, "sha256").hexdigest() == digest.lower():
                return
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        path = Path(folder) / target.name
        with urlopen(url, timeout=120) as response, path.open("wb") as out:
            shutil.copyfileobj(response, out)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest.lower():
                raise ValueError(f"Source checksum mismatch: {url}")
        path.replace(target)


def include_sources(root):
    licenses = root / "licenses"
    info = json.loads((licenses / "Qt-runtime.json").read_text("utf-8"))
    version = info["PySide6-Essentials"]
    if info["shiboken6"] != version:
        raise ValueError("PySide6 and Shiboken versions differ")
    dest = licenses / "sources"
    dest.mkdir(exist_ok=True)
    for urls in source_urls(version):
        name = urls[0].split("/")[-1]
        print(f"Checking {name}", flush=True)
        for attempt, url in enumerate(urls * 3):
            try:
                download(url, dest / name)
                break
            except OSError as exc:
                if attempt == 5:
                    raise
                print(exc, flush=True)
                time.sleep(1)


if __name__ == "__main__":
    include_sources(Path("dist/Crustel"))
