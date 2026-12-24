# -*- mode: python ; coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import json
import os
from importlib.metadata import version
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules
from PyInstaller.config import CONF

project_dir = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(project_dir))
subprocess.run([sys.executable, project_dir / "scripts/make_version.py"], check=True)
try:
    build_commit = subprocess.check_output(
        ['git', 'rev-parse', '--short=7', 'HEAD'],
        cwd=project_dir,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=2,
    ).strip()
except (OSError, subprocess.SubprocessError):
    build_commit = 'unknown'
build_commit_file = Path(CONF["workpath"]) / 'build_commit.txt'
build_commit_file.parent.mkdir(parents=True, exist_ok=True)
build_commit_file.write_text(build_commit, encoding='utf-8')

datas = [
    (str(project_dir / 'locales'), 'locales'),
    (str(project_dir / 'assets'), 'assets'),
    (str(project_dir / 'LICENSE'), '.'),
    (str(project_dir / 'build/app_version.json'), '.'),
    (str(build_commit_file), '.'),
]
binaries = []
# Recent Windows CUDA wheels install the runtime outside torch/lib.
site_packages = Path(sys.prefix) / "Lib" / "site-packages"
if (site_packages / "torch/lib/torch_cuda.dll").is_file():
    for dll in (site_packages / "nvidia").rglob("*.dll"):
        binaries.append((str(dll), "."))
hiddenimports = [
    *collect_submodules('image_actions'),
    'crustel.core.config_manager',
    'crustel.core.app_logic',
    'crustel.core.i18n_manager',
    'crustel.ui.theme_manager',
    'crustel.ui.ui_panes',
]
for package in (
    'PIL',
    'numpy',
    'pandas',
    'timm',
    'huggingface_hub',
    'tqdm',
    'torch',
    'torchvision',
):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports


a = Analysis(
    [str(project_dir / 'crustel_launcher_gui.py')],
    pathex=[str(project_dir)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Keep the bindings' Python modules beside their replaceable native files.
    module_collection_mode={'PySide6': 'py', 'shiboken6': 'py'},
    excludes=['tkinter', 'PIL.ImageTk', 'PyQt5', 'PyQt6', 'PySide2'],
    noarchive=False,
    optimize=0,
)
# Dependency scanning may also place the same NVIDIA DLL in its wheel subfolder.
# Keep one copy in the bundle's DLL search directory.
runtime_dlls = {Path(src) for dest, src, _ in a.binaries if Path(dest).parent == Path(".")}
a.binaries = [
    entry for entry in a.binaries
    if not (Path(entry[0]).parts[0] == "nvidia" and Path(entry[1]) in runtime_dlls)
]
if any(name.split('.')[0] in {'PySide6', 'shiboken6'} for name, _, _ in a.pure):
    raise RuntimeError("Qt bindings must not be embedded in the PYZ archive")
from crustel.core.license_catalog import collect_licenses

sources = {Path(src) for _, src, _ in a.pure + a.binaries + a.datas if src}
catalog = Path(CONF["workpath"]) / "licenses.json"
catalog.write_text(json.dumps(collect_licenses(sources), ensure_ascii=False), encoding="utf-8")
a.datas.append((catalog.name, str(catalog), "DATA"))
# Keep dependency discovery and hooks, but load PyTorch from the selected runtime.
def shared(entry):
    name = entry[0].replace("\\", "/").split("/")[0]
    return (name.split(".")[0] not in {"torch", "torchvision", "torchgen", "functorch"}
            and not name.startswith(("torch-", "torchvision-"))
            and not any(part in {"torch", "torchvision", "torchvision.libs"}
                        for part in Path(entry[1] or "").parts))

if os.environ.get("CRUSTEL_RUNTIME_DIR"):
    runtime_dir = Path(os.environ["CRUSTEL_RUNTIME_DIR"])
    manifest = {v: json.loads((runtime_dir / f"{v}.json").read_text("utf-8")) for v in ("cpu", "gpu")}
    release = json.loads((project_dir / "build/app_version.json").read_text("utf-8"))["version"]
    repo = os.environ.get("GITHUB_REPOSITORY", "TakayunDev/Crustel")
    manifest["url"] = f"https://github.com/{repo}/releases/download/{release}/"
    (project_dir / "build/runtimes.json").write_text(json.dumps(manifest), encoding="utf-8")
    a.pure = list(filter(shared, a.pure))
    a.binaries = list(filter(shared, a.binaries))
    a.datas = list(filter(shared, a.datas))
    a.datas.append(("runtimes.json", str(project_dir / "build/runtimes.json"), "DATA"))
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Crustel',
    icon=str(project_dir / 'assets' / 'crustel.ico'),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Crustel',
)
shutil.copyfile(project_dir / "config/tag_models.json", Path(DISTPATH) / "Crustel" / "tag_models.json")
shutil.copytree(project_dir / "licenses", Path(DISTPATH) / "Crustel" / "licenses", dirs_exist_ok=True)
bundle = Path(DISTPATH) / "Crustel"
qt_files = sorted(
    file.relative_to(bundle).as_posix()
    for file in (bundle / "_internal").rglob("*")
    if file.is_file() and (
        file.relative_to(bundle / "_internal").parts[0].lower() in {"pyside6", "shiboken6"}
        or file.name.lower().startswith(("qt6", "pyside6", "shiboken6"))
    )
)
runtime = {
    "Python": platform.python_version(),
    "architecture": platform.machine(),
    "PySide6-Essentials": version("PySide6-Essentials"),
    "shiboken6": version("shiboken6"),
    "files": qt_files,
}
(bundle / "licenses" / "Qt-runtime.json").write_text(json.dumps(runtime, indent=2), encoding="utf-8")
