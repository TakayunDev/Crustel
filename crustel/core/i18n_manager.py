# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable


SUPPORTED_LANGS = ("ja", "en", "zh", "zh-hant", "ko", "de", "fr")
LOCALES_DIR = Path(__file__).resolve().parents[2] / "locales"

_current_lang: str = "ja"
_catalogs: dict[str, dict[str, str]] = {}
_listeners: list[Callable[[str], None]] = []


def normalize_lang(lang: str | None) -> str:
    """Describe the purpose of this function."""
    if not lang:
        return "ja"
    lower = lang.strip().lower()
    if lower in ("ja", "jp", "ja-jp"):
        return "ja"
    if lower in ("en", "en-us", "en-gb"):
        return "en"
    if lower in ("zh-hant", "zh-tw", "zh-hk", "zh-mo"):
        return "zh-hant"
    if lower in ("zh", "zh-cn", "zh-hans", "zh-sg"):
        return "zh"
    if lower in ("ko", "ko-kr"):
        return "ko"
    if lower in ("de", "de-de", "de-at", "de-ch"):
        return "de"
    if lower in ("fr", "fr-fr", "fr-ca", "fr-be", "fr-ch"):
        return "fr"
    return "ja"


def _load_catalog(lang: str) -> dict[str, str]:
    """Describe the purpose of this function."""
    norm = normalize_lang(lang)
    if norm in _catalogs:
        return _catalogs[norm]
    locale_file = LOCALES_DIR / f"{norm}.json"
    data: dict[str, str] = {}
    if locale_file.exists():
        try:
            raw = json.loads(locale_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = {
                    str(k): str(v)
                    for k, v in raw.items()
                    if isinstance(k, str) and isinstance(v, str)
                }
        except Exception:
            data = {}
    _catalogs[norm] = data
    return data


def set_language(lang: str) -> str:
    """Describe the purpose of this function."""
    global _current_lang
    norm = normalize_lang(lang)
    _load_catalog("ja")
    _load_catalog(norm)
    _current_lang = norm
    for cb in list(_listeners):
        try:
            cb(_current_lang)
        except Exception:
            pass
    return _current_lang


def get_language() -> str:
    """Describe the purpose of this function."""
    return _current_lang


def register_language_listener(callback: Callable[[str], None]) -> None:
    """Describe the purpose of this function."""
    if callback not in _listeners:
        _listeners.append(callback)


def unregister_language_listener(callback: Callable[[str], None]) -> None:
    """Describe the purpose of this function."""
    if callback in _listeners:
        _listeners.remove(callback)


def folder_title(name: str) -> str:
    return t("common.root_folder") if name == "." else name


def t(key: str, **kwargs: object) -> str:
    """Describe the purpose of this function."""
    active_map = _load_catalog(_current_lang)
    fallback_map = _load_catalog("ja")
    template = active_map.get(key)
    if template is None:
        template = fallback_map.get(key, key)
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except Exception:
        return template
