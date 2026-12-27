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
from urllib.error import HTTPError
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


def verified(path, part):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == part["sha256"]


def fetch(path, part, progress):
    expected = part.get("size")
    offset = path.stat().st_size if path.exists() else 0
    # PyTorch's index may omit sizes. A previously completed wheel is reusable.
    if offset and (expected is None or offset >= expected):
        if verified(path, part):
            return
        if expected is not None:
            path.unlink()
            raise ValueError("SHA-256 mismatch")
    request = Request(part["url"], headers={"Range": f"bytes={offset}-"} if offset else {})
    try:
        response = urlopen(request, timeout=30)
    except HTTPError as exc:
        if not offset or exc.code != 416:
            raise
        # A corrupt complete file with no advertised size cannot be resumed.
        exc.close()
        path.unlink()
        return fetch(path, part, progress)
    with response:
        if response.status == 206:
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
            if (not match or int(match[1]) != offset or int(match[2]) >= int(match[3])
                    or (expected and int(match[3]) != expected)):
                raise ValueError("Invalid download range")
            expected = expected or int(match[3])
        else:
            offset = 0
            if not expected and response.headers.get("Content-Length"):
                expected = int(response.headers["Content-Length"])
        with path.open("ab" if offset else "wb") as stream:
            while data := response.read(512 * 1024):
                offset += len(data)
                if expected and offset > expected:
                    raise ValueError("Invalid download size")
                stream.write(data)
                progress(offset / expected if expected else 0)
    if expected and offset != expected:
        raise OSError("Incomplete download")
    if not verified(path, part):
        path.unlink()
        raise ValueError("SHA-256 mismatch")


def extract_wheel(path, stage, checkpoint):
    with ZipFile(path) as archive:
        for member in archive.infolist():
            checkpoint()
            # Wheel installers relocate .data/{purelib,platlib} into site-packages.
            root, _, rest = member.filename.partition("/")
            if root.endswith(".data"):
                kind, _, relative = rest.partition("/")
                if kind not in {"purelib", "platlib"} or not relative:
                    continue
                member.filename = relative
            archive.extract(member, stage)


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
            ".complete", "torch/__init__.py", "torchvision/__init__.py", "torchgen/__init__.py",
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

    def install(self, variant, progress, *, on_extract=None):
        target = self.folder(variant)
        parts = self.data[variant]
        self.root.mkdir(parents=True, exist_ok=True)
        downloads = []
        for index, part in enumerate(parts):
            path = self.root / (part["sha256"] + ".part")
            fetch(path, part, lambda fraction: progress((index + fraction) / len(parts)))
            downloads.append(path)
            progress((index + 1) / len(parts))
        if on_extract is not None:
            on_extract()
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            stage = Path(temp) / "new"
            stage.mkdir()
            for path in downloads:
                extract_wheel(path, stage, lambda: progress(1))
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

    def _installed_folders(self, variant):
        for folder in self.root.glob(variant + "-*"):
            if (re.fullmatch(r"(cpu|gpu)-[0-9a-f]{20}", folder.name)
                    and folder.is_dir() and not folder.is_symlink() and not folder.is_junction()):
                yield folder

    def has_files(self, variant):
        return any(self._installed_folders(variant)) or any(
            (self.root / (part["sha256"] + ".part")).is_file() for part in self.data[variant]
        )

    def remove(self, variant):
        for folder in self._installed_folders(variant):
            shutil.rmtree(folder)
        for part in self.data[variant]:
            (self.root / (part["sha256"] + ".part")).unlink(missing_ok=True)
        if self.selected() == variant:
            self.selection.unlink()
