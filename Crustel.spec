# -*- mode: python ; coding: utf-8 -*-
import subprocess
import tempfile
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

project_dir = Path(SPECPATH)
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
build_commit_file = Path(tempfile.gettempdir()) / 'crustel_build_commit.txt'
build_commit_file.write_text(build_commit, encoding='utf-8')

datas = [('locales', 'locales'), ('assets', 'assets'), ('LICENSE', '.'), ('app_version.json', '.'), (str(build_commit_file), '.')]
binaries = []
hiddenimports = [
    'config_manager',
    'app_logic',
    'i18n_manager',
    'theme_manager',
    'ui_panes',
    'crustel_worker',
    'cluster_2tier',
    'find_similar_images',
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
    ['crustel_launcher_gui.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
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
