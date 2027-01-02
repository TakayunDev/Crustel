# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke-test a clean PyInstaller bundle and create the Windows release assets."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

if __package__:
    from .qt_sources import check_sources
else:
    from qt_sources import check_sources


NVIDIA_DLL = re.compile(
    r"(?:cuda|cublas|cudnn|cufft|cupti|curand|cusolver|cusparse|cufile|nvrtc|nvjitlink|"
    r"nvtools|nvfatbin|nvjpeg|npp\w*64|nvml|nvtx|nvptxcompiler|c10_cuda|torch_cuda)", re.I)


def check_distribution(root):
    """Fail closed before packaging either the ZIP or the installer."""
    internal = root / "_internal"
    for path in root.rglob("*"):
        if path.suffix.lower() == ".dll" and (
            "nvidia" in (part.lower() for part in path.relative_to(root).parts)
            or NVIDIA_DLL.match(path.name)
        ):
            raise ValueError(f"NVIDIA DLL in distribution: {path}. Build with the CPU environment.")
    catalog = json.loads((internal / "licenses.json").read_text("utf-8"))
    for name, body in catalog.items():
        if name != "LicenseRef-FSF-Verbatim" and (len(body.strip()) < 200 or "No license information found" in body):
            raise ValueError(f"Missing license text: {name}")
    entries = {key.split()[0].lower().replace("-", "_") for key in catalog}
    for package in ("python", "torch", "torchvision", "kernels", "tokenizers", "sentencepiece",
                    "pyside6_essentials", "shiboken6", "tqdm", "timm", "numpy", "pandas", "pillow",
                    "transformers", "huggingface_hub"):
        if package not in entries:
            raise ValueError(f"Missing license entry: {package}")
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt", "Qt-LGPL.txt", "AI-models.txt", "DeepGHS-anime-face-detection.txt"):
        notice = root / "licenses" / name
        text = notice.read_text("utf-8-sig").strip()
        if not text or catalog.get(notice.stem) != text:
            raise ValueError(f"Bundled license differs from catalog: {name}")
    check_sources(root / "licenses")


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
    if loaded["Qt"] != manifest["PySide6-Essentials"]:
        raise ValueError("Qt runtime and source versions differ")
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
    check_distribution(root)
    check_qt(root)
    if json.loads((internal / "app_version.json").read_text("utf-8"))["version"] != version:
        raise ValueError("Bundle version does not match app_version.json")
    for name in ("licenses.json", "LICENSE", "build_commit.txt", "locales/ja.json", "assets/crustel.ico",
                 "kernels/_internals/python_depends.json"):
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
        # Exercise the direct download without fetching GPU libraries on CPU runners.
        variants = ("cpu", "gpu") if os.environ.get("CRUSTEL_TEST_GPU") == "1" else ("cpu",)
        for variant in variants:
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

    write_portable_zip(dist, version)


def write_portable_zip(dist, version):
    # Only the ZIP substitutes the launcher and its Qt icon. Inno reads the original bundle.
    root = dist / "Crustel"
    variants = {root / "Crustel.exe": dist.parent / "build/portable.exe",
                root / "_internal/assets/crustel.ico": dist.parent / "build/portable.ico"}
    archive = dist / f"Crustel-{version}-windows-x64.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=5) as output:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                if path.name.startswith("crustel_launcher_") and path.suffix == ".json":
                    raise ValueError("Build in a clean directory without personal settings")
                output.write(variants.get(path, path), path.relative_to(dist))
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
