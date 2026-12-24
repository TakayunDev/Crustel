# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0
"""Select official Windows wheels without installing the GPU environment."""
import re
import tomllib
from urllib.parse import unquote, urlsplit

from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename


def build_manifest(lock):
    packages = tomllib.loads(lock.read_text("utf-8"))["package"]
    tags = set(sys_tags())
    manifest = {}
    for variant, index in (("cpu", "cpu"), ("gpu", "cu132")):
        wheels = {}
        for package in packages:
            name = package["name"]
            if name in {"torch", "torchvision"}:
                if package["source"].get("registry") != f"https://download.pytorch.org/whl/{index}":
                    continue
                hosts = {"download.pytorch.org", "download-r2.pytorch.org"}
            elif variant == "gpu" and name.startswith(("cuda-", "nvidia-")):
                hosts = {"files.pythonhosted.org"}
            else:
                continue
            matches = []
            for wheel in package["wheels"]:
                url = urlsplit(wheel["url"])
                filename = unquote(url.path.rsplit("/", 1)[-1])
                if not tags.intersection(parse_wheel_filename(filename)[3]):
                    continue
                if (url.scheme != "https" or url.netloc not in hosts
                        or not re.fullmatch("sha256:[a-f0-9]{64}", wheel["hash"])):
                    raise ValueError(f"Invalid official wheel for {name}")
                matches.append(dict(url=wheel["url"], sha256=wheel["hash"][7:],
                                    size=wheel.get("size")))
            if len(matches) != 1 or name in wheels:
                raise ValueError(f"Expected one compatible {variant} wheel for {name}")
            wheels[name] = matches[0]
        required = {"torch", "torchvision"}
        if variant == "gpu":
            required.update({"cuda-pathfinder", "nvidia-cuda-runtime", "nvidia-cudnn-cu13"})
        if missing := required.difference(wheels):
            raise ValueError(f"Missing {variant} packages: {sorted(missing)}")
        manifest[variant] = list(wheels.values())
    return manifest
