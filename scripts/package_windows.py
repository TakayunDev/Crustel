"""Smoke-test a clean PyInstaller bundle and create the Windows release assets."""

import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile


def package(dist: Path, version: str):
    root = dist / "Crustel"
    exe = root / "Crustel.exe"
    internal = root / "_internal"
    if not (root / "tag_models.json").is_file():
        raise FileNotFoundError("tag_models.json")
    if json.loads((internal / "app_version.json").read_text("utf-8"))["version"] != version:
        raise ValueError("Bundle version does not match app_version.json")
    for name in ("licenses.json", "LICENSE", "build_commit.txt", "locales/ja.json", "assets/crustel.ico"):
        if not (internal / name).is_file():
            raise FileNotFoundError(name)
    for module in ("cluster_2tier", "find_similar_images"):
        result = subprocess.run(
            [exe, "--worker", module, "--help"], capture_output=True, timeout=120, check=True
        )
        if b"--db" not in result.stdout:
            raise RuntimeError(f"{module} did not print its help")

    archive = dist / f"Crustel-{version}-windows-x64-cpu.zip"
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
    package(Path("dist"), json.loads(Path("app_version.json").read_text("utf-8"))["version"])
