# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Collect license texts from the distributions used by Crustel."""

from importlib import metadata
from pathlib import Path, PurePosixPath
import platform
import re
import sys
import warnings

PROJECT = Path(__file__).resolve().parents[2]
# Reviewed wheels without license files. Recheck the upstream terms on upgrades.
APACHE_WHEELS = {
    ("kernels", "0.19.3"): "https://github.com/huggingface/kernels",
    ("tokenizers", "0.23.3"): "https://github.com/huggingface/tokenizers",
    ("sentencepiece", "0.2.3"): "https://github.com/google/sentencepiece",
}


def _read(path):
    return path.read_text(encoding="utf-8-sig", errors="replace").strip()


def _direct_dependencies(requirements):
    for line in requirements.read_text(encoding="utf-8-sig").splitlines():
        match = re.match(r"\s*([a-zA-Z0-9][\w.-]*)", line)
        if match:
            try:
                yield metadata.distribution(match[1])
            except metadata.PackageNotFoundError:
                continue


def _license_label(file):
    # Some Windows wheels use backslashes in RECORD even though PackagePath
    # interprets its input as POSIX paths.
    file = PurePosixPath(str(file).replace("\\", "/"))
    if file.parts[0].endswith((".dist-info", ".egg-info")):
        if "licenses" in file.parts or file.name.lower().startswith(
            ("license", "licence", "copying", "notice", "authors", "copyright")
        ):
            return "/".join(file.parts[1:])
    elif re.fullmatch(r"(license|licence|copying|notice|copyright)(\.(txt|md|rst))?", file.name, re.I):
        return str(file)
    return None


def collect_licenses(sources=None, *, strict=False):
    """Match bundled files to their owning distributions using wheel records."""
    root = Path(sys.base_prefix)
    entries = {}
    for name, path in [
        (f"Python {platform.python_version()}", root / "LICENSE.txt"),
        *((p.stem, p) for p in (Path(__file__).resolve().parents[2] / "licenses").glob("*.txt")),
    ]:
        if path.is_file():
            entries[name] = _read(path)

    if sources is None:
        # Source launches have no PyInstaller analysis. Show direct dependencies.
        packages = _direct_dependencies((Path(__file__).resolve().parents[2] / "packaging" / "requirements-build.txt"))
    else:
        packages = metadata.distributions()

    for dist in packages:
        files = dist.files or ()
        if sources is not None and not any(Path(f.locate()) in sources for f in files):
            continue
        info = dist.metadata
        if info["Name"].lower().replace("_", "-") in {"pyside6-essentials", "shiboken6"}:
            entries[f"{info['Name']} {dist.version}"] = entries["Qt-LGPL"]
            continue
        texts = []
        has_terms = False
        for f in files:
            label = _license_label(f)
            if not label:
                continue
            path = Path(f.locate())
            if path.is_file() and (text := _read(path)):
                texts.append(f"{label}\n\n{text}")
                if re.match(r"(licen[cs]e|copying|eula|terms)", Path(label).name, re.I):
                    has_terms = True
        name = f"{info['Name']} {dist.version}"
        key = info["Name"].lower().replace("_", "-")
        if not has_terms and (url := APACHE_WHEELS.get((key, dist.version))):
            apache = _read(PROJECT / "LICENSE").split("\nApache License\n", 1)[1]
            texts.append(f"{url}\n\nApache License\n{apache}")
            has_terms = True
        if not has_terms and strict:
            raise ValueError(f"No license text for {name}. Review the wheel and upstream license.")
        if key == "tqdm":
            texts.append(f"Source: https://pypi.org/project/tqdm/{dist.version}/#files")
        body = "\n\n".join(texts) or info.get("License-Expression") or info.get("License")
        if not body or body.strip().upper() == "UNKNOWN":
            body = "\n".join(c for c in info.get_all("Classifier", []) if c.startswith("License ::"))
        if not body:
            warnings.warn(f"No license information found for {name}")
            body = "No license information found in the installed package."
        entries[name] = body
    return dict(sorted(entries.items(), key=lambda item: item[0].casefold()))
