from __future__ import annotations

import json
import os
from dataclasses import dataclass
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


BASE_DIR = Path(__file__).resolve().parent
SIMILAR_SCRIPT = BASE_DIR / "find_similar_images.py"
CLASSIFY_SCRIPT = BASE_DIR / "cluster_2tier.py"
SETTINGS_FILE = BASE_DIR / "crustel_launcher_settings.json"

PICTURES_DIR = _get_windows_pictures_dir()
DEFAULT_CACHE_DIR = _get_windows_cache_dir()

DEFAULT_IMG_DIR = PICTURES_DIR
DEFAULT_DB_PATH = DEFAULT_CACHE_DIR / "image_features.npz"
DEFAULT_PICK_OUT_DIR = DEFAULT_CACHE_DIR / "similar_picked"
DEFAULT_OUT_DIR = DEFAULT_CACHE_DIR / "clustered_2tier"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
THUMB_SIZE = 148
TILE_PAD = 10
FRAME_CHUNK_SIZE = 60
LAZY_ROW_BUFFER = 2
THUMB_WORKERS = 6

VK_XBUTTON1 = 0x05
VK_XBUTTON2 = 0x06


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
    if low in ("en", "en-us", "en-gb"):
        return "en"
    return "ja"


@dataclass
class LauncherSettings:
    img_dir: str
    cache_dir: str
    db_name: str
    pick_out_name: str
    out_name: str
    lang: str = "ja"

    @classmethod
    def defaults(cls) -> LauncherSettings:
        """Describe the purpose of this function."""
        return cls(
            img_dir=str(DEFAULT_IMG_DIR),
            cache_dir=str(DEFAULT_CACHE_DIR),
            db_name=DEFAULT_DB_PATH.name,
            pick_out_name=DEFAULT_PICK_OUT_DIR.name,
            out_name=DEFAULT_OUT_DIR.name,
            lang="ja",
        )

    def normalized(self) -> LauncherSettings:
        """Describe the purpose of this function."""
        d = self.defaults()
        return LauncherSettings(
            img_dir=self.img_dir.strip() or d.img_dir,
            cache_dir=self.cache_dir.strip() or d.cache_dir,
            db_name=normalize_entry_name(self.db_name, DEFAULT_DB_PATH.name),
            pick_out_name=normalize_entry_name(
                self.pick_out_name, DEFAULT_PICK_OUT_DIR.name
            ),
            out_name=normalize_entry_name(self.out_name, DEFAULT_OUT_DIR.name),
            lang=normalize_lang_code(self.lang),
        )

    def to_dict(self) -> dict[str, str]:
        """Describe the purpose of this function."""
        n = self.normalized()
        return {
            "img_dir": n.img_dir,
            "cache_dir": n.cache_dir,
            "db_name": n.db_name,
            "pick_out_name": n.pick_out_name,
            "out_name": n.out_name,
            "lang": n.lang,
        }

    def cache_path(self) -> Path:
        """Describe the purpose of this function."""
        raw = self.cache_dir.strip()
        return Path(raw) if raw else DEFAULT_CACHE_DIR

    def db_path(self) -> str:
        """Describe the purpose of this function."""
        name = normalize_entry_name(self.db_name, DEFAULT_DB_PATH.name)
        return str(self.cache_path() / name)

    def pick_out_path(self) -> str:
        """Describe the purpose of this function."""
        name = normalize_entry_name(self.pick_out_name, DEFAULT_PICK_OUT_DIR.name)
        return str(self.cache_path() / name)

    def out_path(self) -> str:
        """Describe the purpose of this function."""
        name = normalize_entry_name(self.out_name, DEFAULT_OUT_DIR.name)
        return str(self.cache_path() / name)


def load_settings(settings_file: Path = SETTINGS_FILE) -> LauncherSettings:
    """Describe the purpose of this function."""
    d = LauncherSettings.defaults()
    if not settings_file.exists():
        return d
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return d

        img_dir = data.get("img_dir")
        if isinstance(img_dir, str) and img_dir.strip():
            d.img_dir = img_dir.strip()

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

        pick_name = data.get("pick_out_name")
        pick_dir_raw = data.get("pick_out_dir")
        if isinstance(pick_name, str) and pick_name.strip():
            d.pick_out_name = normalize_entry_name(
                pick_name, DEFAULT_PICK_OUT_DIR.name
            )
        elif isinstance(pick_dir_raw, str) and pick_dir_raw.strip():
            d.pick_out_name = Path(pick_dir_raw.strip()).name

        out_name = data.get("out_name")
        out_dir_raw = data.get("out_dir")
        if isinstance(out_name, str) and out_name.strip():
            d.out_name = normalize_entry_name(out_name, DEFAULT_OUT_DIR.name)
        elif isinstance(out_dir_raw, str) and out_dir_raw.strip():
            d.out_name = Path(out_dir_raw.strip()).name

        lang_raw = data.get("lang")
        if isinstance(lang_raw, str) and lang_raw.strip():
            d.lang = normalize_lang_code(lang_raw)
    except Exception:
        pass
    return d.normalized()


def save_settings(
    settings: LauncherSettings, settings_file: Path = SETTINGS_FILE
) -> None:
    """Describe the purpose of this function."""
    try:
        settings_file.write_text(
            json.dumps(settings.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass