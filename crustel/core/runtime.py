# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0
"""Install verified PyTorch distributions beside the per-user Windows app."""
import ctypes
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import site
import sys
import tempfile
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(sys.executable).parent / "runtimes"
MANIFEST = Path(getattr(sys, "_MEIPASS", ".")) / "runtimes.json"
DLL_HANDLES = []


def recommended():
    try:
        driver = ctypes.WinDLL("nvcuda.dll", winmode=0x800)
        version = ctypes.c_int()
        if (driver.cuInit(0) == 0 and driver.cuDriverGetVersion(ctypes.byref(version)) == 0
                and version.value >= 13020):
            return "gpu"
    except (AttributeError, OSError):
        pass
    return "cpu"


def fetch(url, path, part, progress):
    offset = path.stat().st_size if path.exists() else 0
    if offset > part["size"]:
        path.unlink()
        offset = 0
    if offset < part["size"]:
        request = Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
        with urlopen(request, timeout=30) as response:
            if response.status != 206:
                offset = 0
            elif not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise ValueError("Invalid download range")
            with path.open("ab" if offset else "wb") as stream:
                while data := response.read(512 * 1024):
                    offset += len(data)
                    if offset > part["size"]:
                        raise ValueError("Invalid download size")
                    stream.write(data)
                    progress(offset)
    if offset != part["size"]:
        raise OSError("Incomplete download")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != part["sha256"]:
        path.unlink()
        raise ValueError("SHA-256 mismatch")


class Runtimes:
    def __init__(self, manifest=MANIFEST, root=ROOT):
        self.data = json.loads(manifest.read_text("utf-8"))
        self.root = root
        self.selection = root / "active"

    def selected(self):
        if self.selection.exists():
            variant = self.selection.read_text("utf-8")
            if variant in ("cpu", "gpu"):
                return variant

    def folder(self, variant):
        hashes = "".join(p["sha256"] for p in self.data[variant])
        key = hashlib.sha256(hashes.encode()).hexdigest()[:20]
        return self.root / f"{variant}-{key}"

    def ready(self, variant):
        folder = self.folder(variant)
        return all((folder / name).is_file() for name in (
            ".complete", "torch/__init__.py", "torchvision/__init__.py",
            "torch/lib/torch_cuda.dll" if variant == "gpu" else "torch/lib/torch_cpu.dll",
        ))

    def activate(self, variant):
        if not self.ready(variant):
            raise RuntimeError("PyTorch runtime missing")
        path = self.folder(variant)
        sys.path.insert(0, str(path))
        if os.name == "nt":
            # CUDA Pathfinder searches site.getsitepackages() before probing system CUDA.
            site.PREFIXES.insert(0, str(path))
            directories = {path / "torch/lib", *(p.parent for p in (path / "nvidia").rglob("*.dll"))}
            for directory in sorted(directories):
                DLL_HANDLES.append(os.add_dll_directory(str(directory)))

    def select(self, variant):
        if not self.ready(variant):
            raise RuntimeError("Incomplete runtime")
        temp = self.root / "active.tmp"
        temp.write_text(variant, encoding="utf-8")
        temp.replace(self.selection)

    def install(self, variant, progress):
        target = self.folder(variant)
        parts = self.data[variant]
        self.root.mkdir(parents=True, exist_ok=True)
        done = 0
        downloads = []
        for part in parts:
            path = self.root / (part["sha256"] + ".part")
            fetch(self.data["url"] + part["name"], path, part, lambda n: progress(done + n))
            downloads.append(path)
            done += part["size"]
        progress(done)
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            stage = Path(temp) / "new"
            stage.mkdir()
            for path in downloads:
                # Only extract archives authenticated by the bundled manifest.
                with ZipFile(path) as archive:
                    for member in archive.infolist():
                        archive.extract(member, stage)
                        progress(done)
            (stage / ".complete").touch()
            old = Path(temp) / "old"
            if target.exists():
                target.rename(old)
            try:
                stage.rename(target)
            except OSError:
                if old.exists():
                    old.rename(target)
                raise
        for path in downloads:
            path.unlink(missing_ok=True)

    def remove(self, variant):
        for folder in self.root.glob(variant + "-*"):
            if (re.fullmatch(r"(cpu|gpu)-[0-9a-f]{20}", folder.name)
                    and folder.is_dir() and not folder.is_symlink() and not folder.is_junction()):
                shutil.rmtree(folder)
        for part in self.data[variant]:
            (self.root / (part["sha256"] + ".part")).unlink(missing_ok=True)
        if self.selected() == variant:
            self.selection.unlink()
