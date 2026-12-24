# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke-test a clean PyInstaller bundle and create the Windows release assets."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


def check_qt(root: Path):
    """Check replaceable packages and initialize Qt without opening a window."""
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt", "Qt-LGPL.txt", "Qt-runtime.json"):
        if not (root / "licenses" / name).is_file():
            raise FileNotFoundError(name)
    manifest = json.loads((root / "licenses" / "Qt-runtime.json").read_text("utf-8"))
    names = {Path(file).name.lower() for file in manifest["files"]}
    for name in ("qt6core.dll", "qt6gui.dll", "qt6widgets.dll", "qwindows.dll", "shiboken.pyd"):
        if name not in names:
            raise FileNotFoundError(name)
    result = subprocess.run(
        [root / "Crustel.exe", "--check-qt"], capture_output=True, timeout=60, check=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    loaded = json.loads(result.stdout)
    for module in ("PySide6", "shiboken6"):
        expected = root / "_internal" / module / "__init__.py"
        if not expected.is_file() or Path(loaded[module]).resolve() != expected.resolve():
            raise RuntimeError(f"{module} was not loaded from its external directory")


def package(dist: Path, version: str):
    root = dist / "Crustel"
    exe = root / "Crustel.exe"
    internal = root / "_internal"
    if not (root / "tag_models.json").is_file():
        raise FileNotFoundError("tag_models.json")
    check_qt(root)
    if json.loads((internal / "app_version.json").read_text("utf-8"))["version"] != version:
        raise ValueError("Bundle version does not match app_version.json")
    for name in ("licenses.json", "LICENSE", "build_commit.txt", "locales/ja.json", "assets/crustel.ico"):
        if not (internal / name).is_file():
            raise FileNotFoundError(name)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from crustel.core.runtime import Runtimes
    manifest = internal / "runtimes.json"
    if (internal / "torch").exists() or (internal / "torchvision").exists():
        raise ValueError("Bundled PyTorch in online installer")
    if (root / "runtimes").exists():
        raise ValueError("Build in a clean directory without installed runtimes")
    manager = Runtimes(manifest, root / "runtimes")
    manager.root.mkdir()
    try:
        for variant in ("cpu", "gpu"):
            for part in manager.data[variant]:
                source = dist / part["name"]
                if source.stat().st_size >= 2**31:
                    raise ValueError("Runtime asset too large")
                shutil.copyfile(source, manager.root / (part["sha256"] + ".part"))
                source.with_suffix(".zip.sha256").write_text(
                    f"{part['sha256']}  {source.name}\n", encoding="ascii", newline="\n"
                )
            manager.install(variant, lambda _: None)
            manager.select(variant)
            for module in ("cluster_2tier", "find_similar_images"):
                result = subprocess.run(
                    [exe, "--worker", module, "--help"], capture_output=True, timeout=120
                )
                if result.returncode or b"--db" not in result.stdout:
                    raise RuntimeError(f"{variant} {module}: {result.stderr!r}")
            manager.remove(variant)
    finally:
        shutil.rmtree(manager.root)

    archive = dist / f"Crustel-{version}-windows-x64.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=5) as output:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                if path.name.startswith("crustel_launcher_") and path.suffix == ".json":
                    raise ValueError("Build in a clean directory without personal settings")
                output.write(path, path.relative_to(dist))
    if archive.stat().st_size >= 2**31:
        raise ValueError("Release asset is too large")
    with ZipFile(archive) as output:
        if output.testzip() is not None:
            raise ValueError("Corrupt ZIP")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="ascii", newline="\n"
    )


if __name__ == "__main__":
    package(Path("dist"), json.loads(Path("build/app_version.json").read_text("utf-8"))["version"])
