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
    for component in ("qtbase", "qtdeclarative", "qtimageformats", "qtsvg", "qttranslations"):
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
                return digest.lower()
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        path = Path(folder) / target.name
        with urlopen(url, timeout=120) as response, path.open("wb") as out:
            shutil.copyfileobj(response, out)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest.lower():
                raise ValueError(f"Source checksum mismatch: {url}")
        path.replace(target)
    return digest.lower()


def include_sources(root):
    licenses = root / "licenses"
    info = json.loads((licenses / "Qt-runtime.json").read_text("utf-8"))
    version = info["PySide6-Essentials"]
    if info["shiboken6"] != version:
        raise ValueError("PySide6 and Shiboken versions differ")
    dest = licenses / "sources"
    dest.mkdir(exist_ok=True)
    checksums = {}
    for urls in source_urls(version):
        name = urls[0].split("/")[-1]
        print(f"Checking {name}", flush=True)
        for attempt, url in enumerate(urls * 3):
            try:
                checksums[name] = download(url, dest / name)
                break
            except OSError as exc:
                if attempt == 5:
                    raise
                print(exc, flush=True)
                time.sleep(1)
    (dest / "sha256.json").write_text(json.dumps(checksums, indent=2), encoding="utf-8")


def check_sources(licenses):
    info = json.loads((licenses / "Qt-runtime.json").read_text("utf-8"))
    version = info["PySide6-Essentials"]
    if info["shiboken6"] != version:
        raise ValueError("PySide6 and Shiboken versions differ")
    dest = licenses / "sources"
    checksums = json.loads((dest / "sha256.json").read_text("utf-8"))
    for urls in source_urls(version):
        name = urls[0].rsplit("/", 1)[1]
        with (dest / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != checksums.get(name):
                raise ValueError(f"Qt source archive checksum mismatch: {name}")


if __name__ == "__main__":
    include_sources(Path("dist/Crustel"))
