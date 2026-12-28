# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from crustel.core.viewer_limits import PROFILES, ViewerLimits
from pathlib import Path


def _get_windows_pictures_dir() -> Path:
    """Describe the purpose of this function."""
    user_profile = os.environ.get("USERPROFILE")
    base_home = Path(user_profile).expanduser() if user_profile else Path.home()
    return base_home / "Pictures"


def _get_windows_cache_dir() -> Path:
    """Describe the purpose of this function."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    base_local = (
        Path(local_app_data).expanduser()
        if local_app_data
        else Path.home() / "AppData" / "Local"
    )
    return base_local / "Crustel" / "Cache"


BASE_DIR = Path(__file__).resolve().parents[2]
FROZEN = getattr(sys, "frozen", False)
CONFIG_DIR = BASE_DIR if FROZEN else BASE_DIR / "config"
SETTINGS_FILE = CONFIG_DIR / "crustel_launcher_settings.json"
# Databases written before model selection always used this repository.
LEGACY_TAG_MODEL = "SmilingWolf/wd-vit-tagger-v3"
CPU_LITE_MODEL = "wd-vit-v3-cpu-int8"


def model_repository(model: str) -> str:
    return LEGACY_TAG_MODEL if model == CPU_LITE_MODEL else model


MODEL_CONFIG_DIR = Path(sys.executable).parent if FROZEN else CONFIG_DIR


def load_tag_models(path: Path) -> tuple[str, ...]:
    """Read ordered Hugging Face repository IDs shared by the GUI and worker."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        entries = []
    models = []
    if isinstance(entries, list):
        for repo in entries:
            if not isinstance(repo, str) or repo.count("/") != 1:
                continue
            if ".." in repo or "--" in repo or repo in models:
                continue
            if all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}", part) for part in repo.split("/")):
                models.append(repo)
    return tuple(models) or (LEGACY_TAG_MODEL,)


TAG_MODELS = load_tag_models(MODEL_CONFIG_DIR / "tag_models.json")
if LEGACY_TAG_MODEL in TAG_MODELS:
    TAG_MODELS += (CPU_LITE_MODEL,)
DEFAULT_TAG_MODEL = TAG_MODELS[0]
FACE_DETECTORS = {
    "face_detect_v1.4_s/model.onnx": "DeepGHS v1.4 S",
    "face_detect_v1.4_n/model.onnx": "DeepGHS v1.4 N",
}
DEFAULT_DETECTOR = next(iter(FACE_DETECTORS))
SEMANTIC_MODELS = {
    "google/siglip2-base-patch16-224": ("75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2", 224),
    "google/siglip2-base-patch16-384": ("f775b65a79762255128c981547af89addcfe0f88", 384),
}
DEFAULT_SEMANTIC_MODEL = next(iter(SEMANTIC_MODELS))
ELAN_MODEL = "Mitsua/elan-mt-tiny-en-ja"
QWEN_MODEL = "Qwen/Qwen3-0.6B"
TRANSLATION_MODELS = {
    ELAN_MODEL: ("b6d2a119e8742c20a0007420a0d9209b6a9bb753", "ElanMT Tiny · 34 MB"),
    QWEN_MODEL: ("c1899de289a04d12100db370d81485cdf75e47ca", "Qwen3-0.6B · 1.5 GB"),
}

PICTURES_DIR = _get_windows_pictures_dir()
DEFAULT_CACHE_DIR = _get_windows_cache_dir()

DEFAULT_IMG_DIR = PICTURES_DIR
DEFAULT_DB_PATH = DEFAULT_CACHE_DIR / "image_features.npz"
DEFAULT_PICK_OUT_DIR = DEFAULT_CACHE_DIR / "similar_picked"

THEMES = ("system", "pink", "arctic", "bond", "nine", "snow", "cosmic")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def normalize_entry_name(raw: str, fallback: str) -> str:
    """Describe the purpose of this function."""
    s = (raw or "").strip().strip("/\\")
    if not s:
        return fallback
    return Path(s).name or fallback


def normalize_lang_code(raw: str | None) -> str:
    """Describe the purpose of this function."""
    if not raw:
        return "ja"
    low = raw.strip().lower()
    if low in ("ja", "jp", "ja-jp"):
        return "ja"
    if low in ("en", "en-us", "en-gb"):
        return "en"
    if low in ("zh-hant", "zh-tw", "zh-hk", "zh-mo"):
        return "zh-hant"
    if low in ("zh", "zh-cn", "zh-hans", "zh-sg"):
        return "zh"
    if low in ("ko", "ko-kr"):
        return "ko"
    if low in ("de", "de-de", "de-at", "de-ch"):
        return "de"
    if low in ("fr", "fr-fr", "fr-ca", "fr-be", "fr-ch"):
        return "fr"
    return "ja"


def cpu_capacity():
    return os.process_cpu_count() or os.cpu_count() or 1


def cpu_slots(percent: int) -> int:
    return max(1, cpu_capacity() * percent // 100)


@dataclass
class LauncherSettings:
    img_dir: str
    cache_dir: str
    db_name: str
    lang: str = "ja"
    tag_model: str = DEFAULT_TAG_MODEL
    theme: str = "system"
    light_theme: str = "system"
    dark_theme: str = "system"
    auto_analyze: bool = False
    cpu_percent: int = 50
    gpu_limit: int = 50
    extra_img_dirs: tuple[str, ...] = ()
    viewer_profile: str = "standard"
    viewer_custom: ViewerLimits = ViewerLimits()
    face_detector: str = DEFAULT_DETECTOR
    face_model: str = ""
    semantic_model: str = DEFAULT_SEMANTIC_MODEL
    translation_model: str = ELAN_MODEL

    @property
    def face_encoder(self):
        return self.face_model or self.tag_model

    @property
    def image_roots(self) -> tuple[Path, ...]:
        return tuple(dict.fromkeys(Path(s.strip()) for s in (self.img_dir, *self.extra_img_dirs)
                                   if s.strip()))

    @classmethod
    def defaults(cls) -> LauncherSettings:
        """Describe the purpose of this function."""
        return cls(
            img_dir=str(DEFAULT_IMG_DIR),
            cache_dir=str(DEFAULT_CACHE_DIR),
            db_name=DEFAULT_DB_PATH.name,
            lang="ja",
        )

    def normalized(self) -> LauncherSettings:
        """Describe the purpose of this function."""
        d = self.defaults()
        roots = self.image_roots
        return LauncherSettings(
            img_dir=str(roots[0]) if roots else "",
            extra_img_dirs=tuple(map(str, roots[1:])),
            cache_dir=self.cache_dir.strip() or d.cache_dir,
            db_name=normalize_entry_name(self.db_name, DEFAULT_DB_PATH.name),
            lang=normalize_lang_code(self.lang),
            theme=self.theme if self.theme in THEMES else "system",
            light_theme=self.light_theme if self.light_theme in THEMES else "system",
            dark_theme=self.dark_theme if self.dark_theme in THEMES else "system",
            tag_model=self.tag_model if self.tag_model in TAG_MODELS else DEFAULT_TAG_MODEL,
            face_detector=self.face_detector if self.face_detector in tuple(FACE_DETECTORS) else DEFAULT_DETECTOR,
            face_model=self.face_model if self.face_model in TAG_MODELS else "",
            semantic_model=self.semantic_model if self.semantic_model in tuple(SEMANTIC_MODELS) else DEFAULT_SEMANTIC_MODEL,
            translation_model=self.translation_model if self.translation_model in tuple(TRANSLATION_MODELS) else ELAN_MODEL,
            auto_analyze=self.auto_analyze,
            viewer_profile=self.viewer_profile if self.viewer_profile in PROFILES else "standard",
            viewer_custom=ViewerLimits.from_dict(asdict(self.viewer_custom)),
            cpu_percent=min(100, max(1, self.cpu_percent)) if type(self.cpu_percent) is int else 50,
            gpu_limit=min(100, max(0, self.gpu_limit)) if type(self.gpu_limit) is int else 50,
        )

    def to_dict(self) -> dict[str, str | bool | int | list[str] | dict[str, int]]:
        """Describe the purpose of this function."""
        n = self.normalized()
        return {
            "img_dir": n.img_dir,
            "extra_img_dirs": list(n.extra_img_dirs),
            "cache_dir": n.cache_dir,
            "db_name": n.db_name,
            "lang": n.lang,
            "theme": n.theme,
            "light_theme": n.light_theme,
            "dark_theme": n.dark_theme,
            "tag_model": n.tag_model,
            "face_detector": n.face_detector,
            "face_model": n.face_model,
            "semantic_model": n.semantic_model,
            "translation_model": n.translation_model,
            "auto_analyze": n.auto_analyze,
            "cpu_percent": n.cpu_percent,
            "gpu_limit": n.gpu_limit,
            "viewer_profile": n.viewer_profile,
            "viewer_custom": asdict(n.viewer_custom),
        }

    def cache_path(self) -> Path:
        """Describe the purpose of this function."""
        raw = self.cache_dir.strip()
        return Path(raw) if raw else DEFAULT_CACHE_DIR

    def db_path(self) -> str:
        """Describe the purpose of this function."""
        name = normalize_entry_name(self.db_name, DEFAULT_DB_PATH.name)
        if self.tag_model in TAG_MODELS and self.tag_model != LEGACY_TAG_MODEL:
            path = Path(name)
            model_key = self.tag_model.replace("/", "--")
            name = f"{path.stem}.{model_key}{path.suffix}"
        return str(self.cache_path() / name)

    def pick_out_path(self) -> str:
        """Return the fixed folder used for copied similarity results."""
        return str(self.cache_path() / DEFAULT_PICK_OUT_DIR.name)

def load_settings(settings_file: Path | None = None) -> LauncherSettings:
    """Prefer the new settings path and keep older source installations usable."""
    if settings_file is None:
        settings_file = SETTINGS_FILE
        legacy = BASE_DIR / settings_file.name
        if not FROZEN and not settings_file.exists() and legacy.is_file():
            settings_file = legacy
    d = LauncherSettings.defaults()
    if not settings_file.exists():
        return d
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return d

        img_dir = data.get("img_dir")
        if isinstance(img_dir, str):
            d.img_dir = img_dir.strip()

        extra = data.get("extra_img_dirs")
        if isinstance(extra, list):
            d.extra_img_dirs = tuple(s for s in extra if isinstance(s, str))

        cache_dir = data.get("cache_dir")
        common_parent = data.get("common_parent_dir")
        db_path_raw = data.get("db_path")
        if isinstance(cache_dir, str) and cache_dir.strip():
            d.cache_dir = cache_dir.strip()
        elif isinstance(common_parent, str) and common_parent.strip():
            d.cache_dir = common_parent.strip()
        elif isinstance(db_path_raw, str) and db_path_raw.strip():
            d.cache_dir = str(Path(db_path_raw.strip()).parent)

        db_name = data.get("db_name")
        if isinstance(db_name, str) and db_name.strip():
            d.db_name = normalize_entry_name(db_name, DEFAULT_DB_PATH.name)
        elif isinstance(db_path_raw, str) and db_path_raw.strip():
            d.db_name = Path(db_path_raw.strip()).name

        d.tag_model = data.get("tag_model", DEFAULT_TAG_MODEL)
        d.face_detector = data.get("face_detector", DEFAULT_DETECTOR)
        d.face_model = data.get("face_model", "")
        d.semantic_model = data.get("semantic_model", DEFAULT_SEMANTIC_MODEL)
        d.translation_model = data.get("translation_model", ELAN_MODEL)
        d.auto_analyze = data.get("auto_analyze") is True
        if "cpu_percent" in data:
            d.cpu_percent = data["cpu_percent"]
        elif type(count := data.get("cpu_limit")) is int and count >= 0:
            # Legacy settings stored a processor count, with zero meaning unlimited.
            capacity = cpu_capacity()
            d.cpu_percent = (100 * count + capacity - 1) // capacity if count else 100
        d.gpu_limit = data.get("gpu_limit", d.gpu_limit)
        d.viewer_profile = data.get("viewer_profile", "standard")
        d.viewer_custom = ViewerLimits.from_dict(data.get("viewer_custom"))
        d.theme = data.get("theme", "system")
        d.light_theme = data.get("light_theme", "system")
        d.dark_theme = data.get("dark_theme", "system")
        lang_raw = data.get("lang")
        if isinstance(lang_raw, str) and lang_raw.strip():
            d.lang = normalize_lang_code(lang_raw)
    except Exception:
        pass
    return d.normalized()


def save_settings(
    settings: LauncherSettings, settings_file: Path | None = None
) -> None:
    """Save to the current location, including settings loaded from the old path."""
    if settings_file is None:
        settings_file = SETTINGS_FILE
    try:
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(
            json.dumps(settings.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass
