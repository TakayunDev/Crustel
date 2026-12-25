# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import os
from time import monotonic
import tempfile
import zipfile
import zlib
from pathlib import Path
from huggingface_hub import hf_hub_download
import numpy as np
import pandas as pd
from PIL import Image
import timm
from timm.data import create_transform, resolve_data_config
import torch
from torchvision import transforms
from torchvision import io as vision_io
from tqdm import tqdm

from crustel.core.library_cache import confirmed_missing, is_local_file, prune_library
from crustel.core.config_manager import CPU_LITE_MODEL, DEFAULT_TAG_MODEL, LEGACY_TAG_MODEL, TAG_MODELS, model_repository
from crustel.analysis import resource_limits as limits
from crustel.core.live_tags import publish
from crustel.core.i18n_manager import t

# ==========================================
# 設定（--input / --output / --db は実行時に必ず指定）
# ==========================================
BATCH_SIZE = 64
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_WORKERS = min(16, (os.cpu_count() or 4) * 2)
GPU_DECODE_WORKERS = min(24, os.process_cpu_count() or 4)

# 季節イベント判定ルール（AND条件 + 複合/主軸タグの組み合わせ・誤爆抑制済み）
SEASONAL_EVENT_RULES = [
    # --- クリスマス系 ---
    {
        "name": "event_xmas_tree_and_gifts",
        "and_tags": ["christmas_tree", "presents"],
        "and_thresh": 0.22,
        "primary": [],
        "secondary": ["christmas", "ornament"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.18,
        "min_active_secondary": 1,
    },
    {
        "name": "event_xmas_santa_and_snow",
        "and_tags": ["santa_hat", "snow"],
        "and_thresh": 0.22,
        "primary": [],
        "secondary": ["christmas", "santa_costume"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.18,
        "min_active_secondary": 1,
    },
    {
        "name": "event_christmas_tree_decor",
        "primary": ["christmas_tree", "ornament", "presents"],
        "secondary": ["christmas"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.45,
        "sec_thresh": 0.18,
        "min_active_secondary": 1,
    },
    {
        "name": "event_christmas_santa",
        "primary": ["santa_costume", "santa_hat"],
        "secondary": ["christmas", "fur_trim"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.45,
        "sec_thresh": 0.18,
        "min_active_secondary": 1,
    },
    # --- ハロウィン系 ---
    {
        "name": "event_halloween_pumpkin_and_spooky",
        "and_tags": ["jack-o'-lantern", "spooky"],
        "and_thresh": 0.20,
        "primary": [],
        "secondary": ["halloween", "cobweb", "bat_wings"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_halloween_witch_and_spooky",
        "and_tags": ["witch_hat", "spooky"],
        "and_thresh": 0.20,
        "primary": [],
        "secondary": ["halloween", "witch", "bat_wings", "cobweb"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_halloween_decor",
        "primary": ["halloween", "jack-o'-lantern", "cobweb"],
        "secondary": ["spooky", "bat_wings"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.45,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_halloween_costume",
        "primary": ["witch_hat", "vampire", "ghost"],
        "secondary": ["halloween", "bat_wings", "spooky"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.45,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    # --- 正月・初詣系 ---
    {
        "name": "event_new_year_shrine_and_festive",
        "and_tags": ["shrine", "torii"],
        "and_thresh": 0.22,
        "primary": [],
        "secondary": ["new_year", "lantern", "japanese_clothes", "hakama"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_new_year_shrine",
        "primary": ["new_year", "shrine", "torii"],
        "secondary": ["lantern", "hakama", "furisode"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.46,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    # --- 夏・海・花火系 ---
    {
        "name": "event_summer_beach_and_ocean",
        "and_tags": ["beach", "ocean"],
        "and_thresh": 0.22,
        "primary": [],
        "secondary": ["summer", "sun", "sandals"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_summer_beach_pool",
        "primary": ["beach", "ocean", "pool"],
        "secondary": ["summer", "sun", "sandals"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.46,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_summer_fireworks",
        "primary": ["fireworks"],
        "secondary": ["summer", "festival", "lantern"],
        "primary_thresh": 0.28,
        "combo_thresh": 0.42,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    # --- 春・桜系 ---
    {
        "name": "event_spring_sakura_and_petals",
        "and_tags": ["sakura", "petal"],
        "and_thresh": 0.20,
        "primary": [],
        "secondary": ["cherry_blossoms", "spring"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_spring_cherry_blossom",
        "primary": ["cherry_blossoms", "sakura"],
        "secondary": ["spring", "petal"],
        "primary_thresh": 0.28,
        "combo_thresh": 0.44,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    # --- 秋・紅葉系 ---
    {
        "name": "event_autumn_leaves_and_maple",
        "and_tags": ["autumn_leaves", "maple_leaf"],
        "and_thresh": 0.20,
        "primary": [],
        "secondary": ["fall"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_autumn_leaves",
        "primary": ["autumn_leaves", "maple_leaf", "fall"],
        "secondary": ["maple_leaf", "autumn_leaves"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.46,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    # --- 冬・雪系 ---
    {
        "name": "event_winter_snow_and_cold",
        "and_tags": ["snow", "cold"],
        "and_thresh": 0.20,
        "primary": [],
        "secondary": ["snowing", "winter_clothes", "mittens"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    {
        "name": "event_winter_snow",
        "primary": ["snow", "snowing"],
        "secondary": ["mittens", "cold"],
        "primary_thresh": 0.30,
        "combo_thresh": 0.46,
        "sec_thresh": 0.16,
        "min_active_secondary": 1,
    },
    # --- ダンス・ライブイベント系 ---
    {
        "name": "event_live_stage_and_lights",
        "and_tags": ["stage", "spotlight"],
        "and_thresh": 0.18,
        "primary": [],
        "secondary": ["concert", "microphone", "glowing", "music"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.15,
        "min_active_secondary": 1,
    },
    {
        "name": "event_live_concert_stage",
        "primary": ["concert", "stage", "microphone"],
        "secondary": ["spotlight", "singing", "music", "glowing", "crowd"],
        "primary_thresh": 0.24,
        "combo_thresh": 0.40,
        "sec_thresh": 0.15,
        "min_active_secondary": 1,
    },
    {
        "name": "event_dance_and_music",
        "and_tags": ["dancing", "music"],
        "and_thresh": 0.26,
        "primary": [],
        "secondary": ["stage", "spotlight", "dance", "performance"],
        "primary_thresh": 1.0,
        "combo_thresh": 1.0,
        "sec_thresh": 0.20,
        "min_active_secondary": 1,
    },
    {
        "name": "event_dance_performance",
        "primary": ["dancing", "dance"],
        "secondary": ["music", "stage", "spotlight", "glowing", "performance"],
        "primary_thresh": 0.32,
        "combo_thresh": 0.52,
        "sec_thresh": 0.20,
        "min_active_secondary": 1,
    },
    {
        "name": "event_dj_club_party",
        "primary": ["dj", "club"],
        "secondary": ["headphones", "glowing", "neon_lights", "music", "night"],
        "primary_thresh": 0.32,
        "combo_thresh": 0.52,
        "sec_thresh": 0.20,
        "min_active_secondary": 1,
    },
]

# 衣装カテゴリの複合条件ルール（単発で広すぎるタグは単独採用しない）
COMPOSITE_CLOTHING_RULES = [
    # ==========================================================
    # 基本衣装・スタイル系（複合条件ルール）
    # ==========================================================
    {
        "name": "bunny_girl",
        "primary": ["playboy_bunny", "bunny_ears"],
        "secondary": [
            "leotard",
            "bodysuit",
            "fishnets",
            "high_heels",
            "pantylines",
            "collar",
            "choker",
        ],
        "primary_thresh": 0.14,
        "combo_thresh": 0.24,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "kimono_wafuku",
        "primary": ["kimono", "yukata", "furisode"],
        "secondary": [
            "obi",
            "japanese_clothes",
            "geta",
            "zori",
            "hakama",
            "hair_ornament",
        ],
        "primary_thresh": 0.14,
        "combo_thresh": 0.24,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "maid",
        "primary": ["maid", "maid_headdress"],
        "secondary": [
            "apron",
            "frills",
            "headband",
            "pantyhose",
            "thighhighs",
            "maid_apron",
        ],
        "primary_thresh": 0.14,
        "combo_thresh": 0.25,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "swimsuit",
        "primary": ["school_swimsuit", "bikini", "one-piece_swimsuit"],
        "secondary": [
            "swimsuit",
            "midriff",
            "navel",
            "bare_shoulders",
            "bikini_top",
            "bikini_bottom",
        ],
        "primary_thresh": 0.14,
        "combo_thresh": 0.25,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "school_uniform",
        "primary": ["school_uniform", "sailor_uniform", "serafuku"],
        "secondary": [
            "blazer",
            "necktie",
            "pleated_skirt",
            "loafers",
            "ribbon",
            "school_skirt",
        ],
        "primary_thresh": 0.14,
        "combo_thresh": 0.25,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "dress_lolita",
        "primary": ["gothic_lolita", "wedding_dress", "china_dress"],
        "secondary": [
            "dress",
            "frills",
            "lace",
            "corset",
            "ribbon",
            "puffy_sleeves",
        ],
        "primary_thresh": 0.14,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "cyber_techwear",
        "primary": ["futuristic", "cyber", "visor", "powered_suit"],
        "secondary": [
            "harness",
            "straps",
            "mechanical_parts",
            "glowing",
            "headphones",
            "mask",
            "goggles",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "gothic_punk",
        "primary": ["gothic", "punk", "bandages"],
        "secondary": [
            "choker",
            "collar",
            "harness",
            "chains",
            "spikes",
            "fishnets",
            "boots",
            "black_gloves",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "street_hoodie",
        "primary": [
            "hoodie",
            "oversized_hoodie",
            "crop_top",
            "tank_top",
            "jacket",
        ],
        "secondary": [
            "shorts",
            "sneakers",
            "backpack",
            "t-shirt",
            "baseball_cap",
            "beanie",
            "track_jacket",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "lounge_pajamas",
        "primary": ["pajamas", "nightgown", "oversized_shirt"],
        "secondary": [
            "socks",
            "thighhighs",
            "t-shirt",
            "shorts",
            "bed",
            "pillow",
            "blanket",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "fantasy_armor_robe",
        "primary": ["armor", "cape", "cloak", "robe"],
        "secondary": [
            "hood",
            "pauldrons",
            "gauntlets",
            "sword",
            "staff",
            "belt",
            "boots",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "china_miko_nurse",
        "primary": ["china_dress", "miko", "nurse", "nurse_cap"],
        "secondary": [
            "hair_bun",
            "apron",
            "high_collar",
            "slit",
            "red_hakama",
            "white_dress",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    {
        "name": "suit_formal",
        "primary": ["suit", "formal", "tuxedo", "coat", "cardigan", "sweater"],
        "secondary": [
            "necktie",
            "blazer",
            "vest",
            "collared_shirt",
            "bowtie",
            "long_sleeves",
        ],
        "primary_thresh": 0.15,
        "combo_thresh": 0.26,
        "sec_thresh": 0.10,
        "min_active_secondary": 1,
    },
    # ==========================================================
    # 1. イヌ・オオカミ・キツネ統合系（10分類）
    # ==========================================================
    {
        "name": "canine_fox_01_ears_basic",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "fox_girl"],
        "secondary": ["animal_ears", "tail", "fur"],
        "primary_thresh": 0.16,
        "combo_thresh": 0.28,
        "sec_thresh": 0.12,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_02_tail_fluffy",
        "primary": ["dog_tail", "wolf_tail", "fox_tail"],
        "secondary": ["tail", "fur", "animal_ears"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.28,
        "sec_thresh": 0.12,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_03_kyubi_multi_tail",
        "primary": ["multiple_tails", "fox_tail", "wolf_tail"],
        "secondary": ["fox_ears", "wolf_ears", "tail", "fur"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_04_pawpose_playful",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "dog_tail", "fox_tail"],
        "secondary": ["pawpose", "paw_print", "open_mouth", "animal_hands"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_05_expression_mood",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "wolf_tail", "fox_tail"],
        "secondary": ["smile", "happy", "serious", "smirk", ":3"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_06_anthro_furry",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "dog_tail", "wolf_tail", "fox_tail"],
        "secondary": ["furry", "anthro", "kemono", "snout", "claws"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.28,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_07_fur_eyes",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "wolf_tail", "fox_tail"],
        "secondary": ["fur", "white_fur", "yellow_eyes", "orange_hair", "grey_hair", "white_hair"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_08_wafuku_shrine",
        "primary": ["fox_ears", "fox_tail", "dog_ears", "wolf_ears"],
        "secondary": ["kimono", "yukata", "obi", "shrine", "torii", "hair_ornament"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_09_outfit_style",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "dog_tail", "wolf_tail", "fox_tail"],
        "secondary": ["collar", "hoodie", "jacket", "dark", "armor", "cyber"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "canine_fox_10_scene_nature_night",
        "primary": ["dog_ears", "wolf_ears", "fox_ears", "wolf_tail", "fox_tail"],
        "secondary": ["outdoors", "forest", "night", "moon", "autumn_leaves", "snow"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    # ==========================================================
    # 2. 猫系（10分類）
    # ==========================================================
    {
        "name": "cat_01_ears_basic",
        "primary": ["cat_ears", "cat_girl"],
        "secondary": ["animal_ears", "tail", "fur"],
        "primary_thresh": 0.16,
        "combo_thresh": 0.28,
        "sec_thresh": 0.12,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_02_tail_basic",
        "primary": ["cat_tail"],
        "secondary": ["tail", "animal_ears", "fur"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.28,
        "sec_thresh": 0.12,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_03_paw_nikukyu",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["pawpose", "paw_print", "animal_hands"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_04_expression_nyan",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": [":3", "cat_smile", "wink", "tongue"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_05_whiskers_face",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["whiskers", "blush", "headband", "bell"],
        "primary_thresh": 0.15,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_06_anthro_furry",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["furry", "anthro", "kemono", "fur", "claws"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.28,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_07_maid_frill",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["maid", "apron", "frills", "ribbon", "thighhighs"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_08_lounge_pajamas",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["pajamas", "nightgown", "oversized_shirt", "socks"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_09_bed_indoors",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["bed", "pillow", "blanket", "indoors", "sitting"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
    {
        "name": "cat_10_black_white_cat",
        "primary": ["cat_ears", "cat_tail"],
        "secondary": ["black_hair", "white_hair", "calico", "black_cat"],
        "primary_thresh": 0.14,
        "combo_thresh": 0.27,
        "sec_thresh": 0.11,
        "min_active_secondary": 1,
    },
]


def parse_args() -> argparse.Namespace:
    """Describe the purpose of this function."""
    parser = argparse.ArgumentParser(
        description="画像をWDタグ特徴量で2階層クラスタリングし、結果をDBに保存します。"
    )
    parser.add_argument("--extra-input", action="append", type=Path, default=[])
    parser.add_argument(
        "--input",
        dest="image_dir",
        type=Path,
        required=True,
        help="[必須] 入力画像ディレクトリのパス",
    )
    parser.add_argument(
        "--output",
        dest="out_dir",
        type=Path,
        required=False,
        default=None,
        help="[任意] 参照・互換用の出力パス（実ファイル作成は行いません）",
    )
    parser.add_argument(
        "--db",
        dest="cache_file",
        type=Path,
        required=True,
        help="[必須] 特徴量・階層分類DB(.npz)ファイルのパス",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="DB更新を行わずにシミュレーション実行する",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="キャッシュを使用せず毎回全件推論する",
    )
    parser.add_argument("--tag-model", choices=TAG_MODELS, default=DEFAULT_TAG_MODEL)
    return parser.parse_args()


def require_path(value: Path | str | None, name: str) -> Path:
    """Describe the purpose of this function."""
    if value is None or str(value).strip() == "":
        raise ValueError(f"{name} は必ず指定してください。")
    return Path(value)


def get_device(tag_model=DEFAULT_TAG_MODEL) -> torch.device:
    """Describe the purpose of this function."""
    if tag_model != CPU_LITE_MODEL and torch.cuda.is_available():
        # Parallelize across images, not again inside every preprocessing thread.
        torch.set_num_threads(1)
        dev = torch.device("cuda")
        print(f"{t('worker.device')}: GPU ({torch.cuda.get_device_name(0)})", flush=True)
    else:
        dev = torch.device("cpu")
        print(f"{t('worker.device')}: CPU", flush=True)
    return dev


def load_wd_tagger(repo_id: str, device: torch.device, model_cache: Path):
    """Describe the purpose of this function."""
    print(f"{t('worker.model')}: {repo_id}", flush=True)
    lite = repo_id == CPU_LITE_MODEL
    repo_id = model_repository(repo_id)
    model = timm.create_model(f"hf-hub:{repo_id}", pretrained=True, cache_dir=model_cache)
    model.eval().to(device)

    config = resolve_data_config({}, model=model)
    transform = create_transform(**config, is_training=False)
    if lite:
        from torch.ao.quantization import per_channel_dynamic_qconfig, quantize_dynamic

        # Keep attention and normalization in floating point, quantize dense weights in RAM.
        model = quantize_dynamic(model, {torch.nn.Linear: per_channel_dynamic_qconfig}, inplace=True)
    if device.type == "cuda" and CudaPreprocess.supports(transform):
        transform = CudaPreprocess(transform, device)
        print(f"{t('worker.resize')}: GPU", flush=True)

    csv_path = hf_hub_download(repo_id=repo_id, filename="selected_tags.csv", cache_dir=model_cache)
    tags_df = pd.read_csv(csv_path)
    tag_names = tags_df["name"].tolist()
    general_mask = (tags_df["category"] == 0).to_numpy()

    return model, transform, tag_names, general_mask


class CudaPreprocess:
    """Run the tagger's standard resize, center crop and normalization on CUDA."""

    MAX_PIXELS = 4096 * 4096

    @staticmethod
    def supports(transform):
        steps = getattr(transform, "transforms", ())
        return (len(steps) == 4 and isinstance(steps[0], transforms.Resize)
                and isinstance(steps[0].size, int) and steps[0].max_size is None
                and steps[0].interpolation in (transforms.InterpolationMode.BICUBIC,
                                               transforms.InterpolationMode.BILINEAR)
                and isinstance(steps[1], transforms.CenterCrop)
                and isinstance(steps[2], transforms.ToTensor)
                and isinstance(steps[3], transforms.Normalize))

    def __init__(self, transform, device):
        self.cpu = transform
        self.device = device
        self.resize, self.crop, _, norm = transform.transforms
        self.mean = torch.as_tensor(norm.mean, device=device).view(3, 1, 1)
        self.std = torch.as_tensor(norm.std, device=device).view(3, 1, 1)

    def resize_image(self, image):
        # Match Pillow's intermediate byte rounding between horizontal and vertical passes.
        _, h, w = image.shape
        size = self.resize.size
        width = size * w // min(h, w)
        height = size * h // min(h, w)
        resize = transforms.functional.resize
        image = resize(image, [h, width], self.resize.interpolation, antialias=True)
        return resize(image, [height, width], self.resize.interpolation, antialias=True)

    def finish(self, pixels):
        if pixels.dtype != torch.uint8:
            return pixels.to(self.device)
        image = pixels.to(self.device, non_blocking=True)
        image = self.crop(self.resize_image(image)).float().div_(255)
        return image.sub_(self.mean).div_(self.std).flip(0)


def preprocess_image_wd(path: Path, transform) -> tuple[Path, torch.Tensor] | None:
    """Describe the purpose of this function."""
    try:
        with Image.open(path) as img:
            if img.mode == "RGB" and "transparency" not in img.info:
                if (isinstance(transform, CudaPreprocess) and img.format == "PNG"
                        and img.width * img.height <= transform.MAX_PIXELS):
                    try:
                        pixels = vision_io.decode_png(vision_io.read_file(str(path)))
                        if pixels.dtype == torch.uint8 and pixels.shape[0] == 3:
                            return path, pixels
                    except (AttributeError, RuntimeError, OSError):
                        pass  # Use Pillow if torchvision's PNG decoder is unavailable.
                rgb = img
            else:
                rgba = img.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                rgb = Image.alpha_composite(bg, rgba).convert("RGB")
            if isinstance(transform, CudaPreprocess):
                if img.width * img.height <= transform.MAX_PIXELS:
                    return path, transforms.functional.pil_to_tensor(rgb)
                # Limit VRAM use for unusually large images.
                transform = transform.cpu
            tensor = transform(rgb)
            tensor = tensor[[2, 1, 0], :, :]  # RGB -> BGR
            return path, tensor
    except Exception as e:
        tqdm.write(f"{t('worker.skip')}: {path} ({e})")
        return None


def load_batch(decoded, transform, count) -> tuple[list[Path], torch.Tensor | None]:
    """Consume one batch in input order, including unreadable files in the count."""
    valid_paths = []
    tensors = []
    for res in islice(decoded, count):
        if res is not None:
            valid_paths.append(res[0])
            if isinstance(transform, CudaPreprocess):
                with limits.gpu_budget(transform.device):
                    tensors.append(transform.finish(res[1]))
            else:
                tensors.append(res[1])
    if not tensors:
        return [], None
    return valid_paths, torch.stack(tensors)


def iter_batches(files, transform, *, prefetch, size=None):
    """Prepare at most one extra batch while CUDA runs inference."""
    size = size or BATCH_SIZE
    workers = limits.worker_count(GPU_DECODE_WORKERS if prefetch else MAX_WORKERS)
    counts = (min(size, len(files) - i) for i in range(0, len(files), size))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Keep decoding across batch boundaries without buffering the whole library.
        decoded = pool.map(lambda p: preprocess_image_wd(p, transform), files, buffersize=workers)
        if not prefetch or len(files) <= size:
            for count in counts:
                yield count, load_batch(decoded, transform, count)
            return

        with ThreadPoolExecutor(max_workers=1) as loader:
            count = next(counts)
            pending = loader.submit(load_batch, decoded, transform, count)
            for following in counts:
                batch = pending.result()
                pending = loader.submit(load_batch, decoded, transform, following)
                yield count, batch
                count = following
            yield count, pending.result()


@torch.no_grad()
def extract_wd_features(files: list[Path], device: torch.device, model_cache: Path, repo_id: str):
    """Describe the purpose of this function."""
    if not files:
        return [], np.empty((0, 0), dtype=np.float16), []

    model, transform, tag_names, general_mask = load_wd_tagger(repo_id, device, model_cache)
    general_indices = np.where(general_mask)[0]
    general_tag_names = [tag_names[i] for i in general_indices]

    all_valid_files: list[Path] = []
    all_probs: list[np.ndarray] = []

    use_amp = device.type == "cuda"
    live = os.environ.get("CRUSTEL_LIVE_TAGS")
    published = 0
    last_publish = monotonic()
    pending = []

    with tqdm(total=len(files), desc=f"{repo_id} {t('worker.extract')}", unit=t("worker.unit")) as pbar:
        batches = iter_batches(files, transform, prefetch=use_amp and not limits.limited_gpu(device),
                               size=4 if repo_id == CPU_LITE_MODEL else limits.batch_size(BATCH_SIZE, device))
        for count, (valid_paths, batch_tensor) in batches:
            if batch_tensor is None:
                pbar.update(count)
                continue

            with limits.gpu_budget(device):
                batch_tensor = batch_tensor.to(device, non_blocking=True)
                with torch.amp.autocast("cuda", enabled=use_amp):
                    logits = model(batch_tensor)
                    probs = torch.sigmoid(logits)
                gen_probs = probs[:, general_indices].float().cpu().numpy()
            all_valid_files.extend(valid_paths)
            all_probs.append(gen_probs.astype(np.float16))
            if live:
                pending.append(all_probs[-1])
                if (len(all_valid_files) - published >= (64 if published else 2)
                        or monotonic() - last_publish >= 1.0):
                    try:
                        publish(live, published, all_valid_files[published:],
                                np.concatenate(pending), general_tag_names)
                    except OSError as error:
                        tqdm.write(str(error))
                        live = None
                    published = len(all_valid_files)
                    last_publish = monotonic()
                    pending.clear()
            pbar.update(count)

    if not all_valid_files:
        return [], np.empty((0, 0), dtype=np.float16), []

    probs_matrix = np.concatenate(all_probs, axis=0)
    if live and pending:
        try:
            publish(live, published, all_valid_files[published:], probs_matrix[published:], general_tag_names)
        except OSError as error:
            tqdm.write(str(error))
    return all_valid_files, probs_matrix, general_tag_names


def classify_subject(probs_row: np.ndarray, tag_to_idx: dict[str, int]) -> str:
    """Describe the purpose of this function."""
    def score(name: str) -> float:
        """Describe the purpose of this function."""
        idx = tag_to_idx.get(name)
        return float(probs_row[idx]) if idx is not None else 0.0

    character_score = max(
        score("1girl"),
        score("1boy"),
        score("solo"),
        score("multiple_girls"),
        score("multiple_boys"),
        score("2girls"),
        score("3girls"),
        score("6+girls"),
    )
    no_human_score = max(score("no_humans"), score("scenery"))

    if character_score < 0.25 and no_human_score >= 0.35:
        return "01_scenery_or_other"
    if character_score < 0.20:
        return "01_scenery_or_other"
    return "00_character"


def sanitize_name(name: str) -> str:
    """Describe the purpose of this function."""
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name)


def evaluate_rule_list(
    probs_row: np.ndarray,
    tag_to_idx: dict[str, int],
    rules: list[dict],
) -> str | None:
    """Describe the purpose of this function."""
    def val(t: str) -> float:
        """Describe the purpose of this function."""
        idx = tag_to_idx.get(t)
        return float(probs_row[idx]) if idx is not None else 0.0

    best_name = None
    best_margin = 0.0

    for rule in rules:
        and_tags = rule.get("and_tags", [])
        and_thresh = rule.get("and_thresh", 0.15)
        and_scores = [val(t) for t in and_tags]
        and_hit = bool(and_tags) and all(s >= and_thresh for s in and_scores)

        p_scores = [val(t) for t in rule.get("primary", [])]
        s_scores = [val(t) for t in rule.get("secondary", [])]
        sec_thresh = rule.get("sec_thresh", 0.12)

        max_p = max(p_scores) if p_scores else 0.0
        sum_s = sum(s_scores)
        active_s = sum(1 for s in s_scores if s >= sec_thresh)
        min_active = rule.get("min_active_secondary", 1)

        primary_hit = bool(p_scores) and (max_p >= rule.get("primary_thresh", 1.0))
        combo_hit = (
            bool(s_scores)
            and (sum_s >= rule.get("combo_thresh", 1.0))
            and (active_s >= min_active)
        )

        if and_hit or primary_hit or combo_hit:
            ratio_and = (
                (min(and_scores) / and_thresh)
                if (and_hit and and_thresh > 0)
                else 0.0
            )
            ratio_p = (
                (max_p / rule["primary_thresh"])
                if (primary_hit and rule.get("primary_thresh", 0) > 0)
                else 0.0
            )
            ratio_c = (
                (sum_s / rule["combo_thresh"])
                if (combo_hit and rule.get("combo_thresh", 0) > 0)
                else 0.0
            )
            and_bonus = 0.25 if and_hit else 0.0
            margin = max(ratio_and, ratio_p, ratio_c) + and_bonus
            if margin > best_margin:
                best_margin = margin
                best_name = rule["name"]

    return sanitize_name(best_name) if best_name is not None else None


def classify_event_or_clothing(
    probs_row: np.ndarray, tag_to_idx: dict[str, int]
) -> str:
    """Describe the purpose of this function."""
    event_label = evaluate_rule_list(probs_row, tag_to_idx, SEASONAL_EVENT_RULES)
    if event_label is not None:
        return event_label

    clothing_label = evaluate_rule_list(
        probs_row, tag_to_idx, COMPOSITE_CLOTHING_RULES
    )
    return clothing_label if clothing_label is not None else "other_outfit"


def scan_image_files(folder: Path) -> tuple[list[Path], bool]:
    """Return local images and whether a rebuild must preserve unavailable rows."""
    if not folder.exists():
        raise FileNotFoundError(t("common.folder_not_found", path=folder))
    files = []
    skipped = False
    for path in folder.rglob("*"):
        if path.suffix.lower() in EXTENSIONS:
            if is_local_file(path):
                files.append(path)
            elif not path.is_dir():
                skipped = True
    return files, skipped


def save_cache(
    cache_path: Path,
    files: list[Path],
    probs_fp16: np.ndarray,
    tag_names: list[str],
    top_labels: list[str],
    sub_labels: list[str],
    tier_paths: list[str],
    tag_model: str = DEFAULT_TAG_MODEL,
) -> None:
    """Only replace the DB after the entire archive has been written and closed."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(
        dir=cache_path.parent, prefix=cache_path.name + ".", delete=False
    )
    tmp_path = Path(stream.name)
    try:
        with stream:
            np.savez_compressed(
                stream,
                files=np.array([str(p) for p in files]),
                X=probs_fp16,
                tag_names=np.array(tag_names),
                tag_model=np.array(tag_model),
                top_labels=np.array(top_labels),
                sub_labels=np.array(sub_labels),
                tier_paths=np.array(tier_paths),
            )
        tmp_path.replace(cache_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _load_features(cache_file: Path, tag_model: str = DEFAULT_TAG_MODEL):
    """Close the archive before replacing it on Windows."""
    with cache_file.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
        stored = data["tag_model"].item() if "tag_model" in data else LEGACY_TAG_MODEL
        if stored != tag_model:
            raise ValueError(f"Tag model mismatch: {stored} != {tag_model}")
        files = [Path(s) for s in data["files"].tolist()]
        probs = data["X"].astype(np.float16, copy=False)
        tags = data["tag_names"].tolist() if "tag_names" in data else None
        if probs.ndim != 2 or probs.shape[0] != len(files):
            raise ValueError("Invalid feature matrix")
        return files, probs, tags


def main(
    image_dir: Path | str,
    cache_file: Path | str,
    out_dir: Path | str | None = None,
    use_cache: bool = True,
    dry_run: bool = False,
    tag_model: str = DEFAULT_TAG_MODEL,
    extra_input: tuple[Path, ...] = (),
):
    """Describe the purpose of this function."""
    image_dir = require_path(image_dir, "--input (画像ディレクトリ)")
    cache_file = require_path(cache_file, "--db (DB/キャッシュファイル)")
    model_cache = cache_file.parent / "models"

    if dry_run:
        print("[DRY-RUN] DBの保存・更新は行いません。", flush=True)

    roots = (image_dir, *extra_input)
    available = []
    for root in roots:
        if root.is_dir():
            available.append(root)
        else:
            print(t("common.folder_not_found", path=root), flush=True)
    if not available:
        return
    offline = len(available) != len(roots)
    local_files = set()
    for root in available:
        images, skipped = scan_image_files(root)
        local_files.update(images)
        offline |= skipped
    current_files = sorted(local_files)
    if not current_files:
        if not dry_run:
            prune_library(cache_file, roots, current_files)
        print(t("worker.empty"), flush=True)
        return

    device = get_device(tag_model)
    recomputed_features = False
    cached = None
    if (use_cache or offline) and cache_file.exists():
        print(f"{t('worker.load')}: {cache_file}", flush=True)
        try:
            cached = _load_features(cache_file, tag_model)
        except (zipfile.BadZipFile, EOFError, ValueError, KeyError, zlib.error) as exc:
            if offline:
                raise
            print(f"{t('worker.retry')}: {exc}", flush=True)

    if cached is not None:
        cached_files, cached_probs_fp16, tag_names = cached
        if tag_names is None:
            csv_path = hf_hub_download(
                repo_id=model_repository(tag_model), filename="selected_tags.csv", cache_dir=model_cache
            )
            tags_df = pd.read_csv(csv_path)
            tag_names = tags_df.loc[tags_df["category"] == 0, "name"].tolist()

        current_set = set(current_files)
        cached_set = set(cached_files)

        # During a rebuild only retain rows which cannot be read right now.
        keep_indices = []
        for i, path in enumerate(cached_files):
            if path in current_set:
                if use_cache:
                    keep_indices.append(i)
            elif any(path.is_relative_to(root) for root in roots) and not confirmed_missing(path, roots):
                keep_indices.append(i)
        removed_count = len(cached_files) - len(keep_indices)
        new_files = [p for p in current_files if not use_cache or p not in cached_set]

        if removed_count == 0 and len(new_files) == 0:
            print(f"{t('worker.cached')}: {len(cached_files)}", flush=True)
            files = cached_files
            probs_fp16 = cached_probs_fp16
        else:
            print(
                f"{t('worker.changes')}: +{len(new_files)} / -{removed_count}",
                flush=True,
            )
            kept_files = [cached_files[i] for i in keep_indices]
            kept_probs = (
                cached_probs_fp16[keep_indices]
                if keep_indices
                else np.empty((0, len(tag_names)), dtype=np.float16)
            )

            if new_files:
                valid_new_files, new_probs_fp16, extracted_tags = extract_wd_features(
                    new_files, device, model_cache, tag_model
                )
                recomputed_features = True
                if not tag_names and extracted_tags:
                    tag_names = extracted_tags
                elif valid_new_files and tag_names != extracted_tags:
                    raise ValueError("Tag list changed. Rebuild the database with --no-cache.")
                if valid_new_files:
                    files = kept_files + valid_new_files
                    probs_fp16 = (
                        np.vstack([kept_probs, new_probs_fp16])
                        if len(kept_files) > 0
                        else new_probs_fp16
                    )
                else:
                    files = kept_files
                    probs_fp16 = kept_probs
            else:
                files = kept_files
                probs_fp16 = kept_probs

            if len(files) == 0:
                print(t("worker.empty"), flush=True)
                return

            order = sorted(range(len(files)), key=lambda i: str(files[i]))
            files = [files[i] for i in order]
            probs_fp16 = probs_fp16[order]
    else:
        valid_files, probs_fp16, tag_names = extract_wd_features(current_files, device, model_cache, tag_model)
        recomputed_features = True
        if not valid_files:
            print(t("worker.empty"), flush=True)
            return
        order = sorted(range(len(valid_files)), key=lambda i: str(valid_files[i]))
        files = [valid_files[i] for i in order]
        probs_fp16 = probs_fp16[order]

    tag_to_idx = {name: i for i, name in enumerate(tag_names)}
    probs_f32 = probs_fp16.astype(np.float32)

    top_labels: list[str] = []
    sub_labels: list[str] = []
    tier_paths: list[str] = []

    print(f"{t('worker.classify')}: {len(files)}", flush=True)
    with tqdm(total=len(files), desc=t("worker.classify"), unit=t("worker.unit")) as pbar:
        for idx, src_path in enumerate(files):
            row = probs_f32[idx]
            top_label = classify_subject(row, tag_to_idx)
            sub_label = classify_event_or_clothing(row, tag_to_idx)
            tier_path = f"{top_label}/{sub_label}/{src_path.name}"

            top_labels.append(top_label)
            sub_labels.append(sub_label)
            tier_paths.append(tier_path)
            pbar.update(1)

    if not dry_run and (use_cache or recomputed_features or not cache_file.exists()):
        print(t("worker.save"), flush=True)
        save_cache(
            cache_file,
            files,
            probs_fp16,
            tag_names,
            top_labels,
            sub_labels,
            tier_paths,
            tag_model=tag_model,
        )
        print(f"{t('worker.saved')}: {cache_file}", flush=True)

    print(t("common.done"), flush=True)


def cli():
    args = parse_args()
    main(
        image_dir=args.image_dir,
        extra_input=tuple(args.extra_input),
        out_dir=args.out_dir,
        cache_file=args.cache_file,
        tag_model=args.tag_model,
        use_cache=not args.no_cache,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    cli()
