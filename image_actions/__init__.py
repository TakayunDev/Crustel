# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Discover image actions shared by the viewer and similarity results."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, partial
from importlib import import_module
import logging
from pathlib import Path
from pkgutil import iter_modules
import re

from crustel.core.image_metadata import read_image_metadata
from crustel.core.i18n_manager import t


@dataclass(frozen=True)
class ImageAction:
    label_key: str
    run: Callable[[Path, str], None]
    pattern: re.Pattern[str] | None = None
    normalize: Callable[[str], str] = str


@cache
def actions() -> tuple[ImageAction, ...]:
    result = []
    for module in sorted(iter_modules(__path__), key=lambda item: item.name):
        if module.name.startswith("_"):
            continue
        try:
            items = tuple(import_module(f"{__name__}.{module.name}").ACTIONS)
            if not all(isinstance(item, ImageAction) for item in items):
                raise TypeError("ACTIONS must contain ImageAction objects")
            result.extend(items)
        except Exception:
            logging.exception("Cannot load image action module %s", module.name)
    return tuple(result)


def links(value: str):
    """Prefer the earliest match, then module order for overlapping links."""
    matches = []
    for action in actions():
        if action.pattern is not None:
            for match in action.pattern.finditer(value):
                if match.start() < match.end():
                    matches.append((match.start(), match.end(), action, match.group()))
    end = 0
    for start, stop, action, text in sorted(matches, key=lambda item: item[0]):
        if start >= end:
            yield start, stop, action, action.normalize(text)
            end = stop


def menu_items(path: Path):
    """Read metadata at most once for all registered actions."""
    registered = actions()
    for action in registered:
        if action.pattern is None:
            yield t(action.label_key), partial(action.run, path, "")
    if not any(action.pattern is not None for action in registered):
        return
    try:
        _, _, fields = read_image_metadata(path, expanded=True)
    except Exception:
        logging.debug("Cannot read image metadata for %s", path, exc_info=True)
        return
    found = {}
    for _, value in fields:
        for _, _, action, target in links(value):
            found.setdefault(action, {})[target] = None
    for action, targets in found.items():
        for target in targets:
            label = t(action.label_key)
            if len(targets) > 1:
                label += f" ({target})"
            yield label, partial(action.run, path, target)
