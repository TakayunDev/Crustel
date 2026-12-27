# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Localized standard category names and alternative albums from existing tag scores."""
from crustel.core.i18n_manager import t
from crustel.core.tag_aliases import japanese_terms

MODES = ("standard", "people", "place", "outfit")
FRAMING = ("portrait", "close-up", "upper_body", "cowboy_shot", "full_body", "from_behind",
           "from_side", "from_above", "from_below", "wide_shot", "scenery")
PLACES = {
    "water": ("beach", "ocean", "sea", "pool", "lake", "river", "underwater", "waterfall"),
    "city": ("cityscape", "city", "night_cityscape", "street", "skyscraper", "rooftop"),
    "nature": ("forest", "mountain", "field", "flower_field", "garden", "park", "desert"),
    "inside": ("bedroom", "classroom", "kitchen", "bathroom", "cafe", "restaurant", "living_room"),
}
TIMES = ("night", "night_sky", "night_cityscape", "sunset", "dusk", "dawn", "sunrise", "day")
OUTFITS = {
    "japanese": ("kimono", "yukata", "furisode", "hakama", "miko", "japanese_clothes"),
    "uniform": ("school_uniform", "serafuku", "sailor_uniform", "military_uniform", "nurse"),
    "costume": ("maid", "maid_headdress", "playboy_bunny", "santa_costume", "armor", "robe"),
    "swim": ("bikini", "school_swimsuit", "one-piece_swimsuit", "swimsuit"),
    "dress": ("wedding_dress", "china_dress", "gothic_lolita", "dress", "suit", "tuxedo"),
    "casual": ("hoodie", "jacket", "coat", "sweater", "cardigan", "pajamas", "t-shirt",
               "tank_top", "crop_top", "shirt"),
}
COUNTS = {f"{num}{kind}" + ("" if i == 1 else "s"): (kind, i)
          for kind in ("girl", "boy", "other")
          for i, num in enumerate(("1", "2", "3", "4", "5", "6+"), 1)}


class StandardCategory(str):
    """Keep the stored ID for filtering and the full path for generated labels."""

    def __new__(cls, value, parent=()):
        item = super().__new__(cls, value)
        item.path = (*parent, value)
        return item


def people(scores):
    counts = {}
    for tag, value in scores.items():
        if tag in COUNTS and value >= .35:
            family, count = COUNTS[tag]
            counts[family] = max(counts.get(family, (0, 0)), (value, count))
    total = sum(n for _, n in counts.values())
    multiple = max(scores.get(name, 0) for name in
                   ("multiple_girls", "multiple_boys", "multiple_others", "crowd"))
    strongest = max((v for v, _ in counts.values()), default=0)
    solo = scores.get("solo", 0)
    if scores.get("no_humans", 0) >= .35 and scores["no_humans"] > max(strongest, solo, multiple):
        return "none"
    if total >= 3:
        return "many"
    if total == 2:
        return "pair"
    if multiple >= .35 and multiple > solo:
        return "multiple"
    return "one" if total or solo >= .35 else "unknown"


def strongest(scores, tags):
    return max((name for name in tags if scores.get(name, 0) >= .35),
               key=scores.get, default=None)


def category_pair(mode, scores):
    if mode == "people":
        return people(scores), strongest(scores, FRAMING)
    if mode == "place":
        place = max(PLACES, key=lambda k: max(scores.get(tag, 0) for tag in PLACES[k]))
        if not strongest(scores, PLACES[place]):
            place = {"indoors": "inside", "outdoors": "outside"}.get(
                strongest(scores, ("indoors", "outdoors")), "unknown")
        return place, strongest(scores, TIMES)
    if mode == "outfit":
        if people(scores) == "none":
            return "none", None
        # Prefer a specific garment over generic clothing layers.
        for keys in (("japanese", "uniform", "costume", "swim"), ("dress",), ("casual",)):
            tag = strongest(scores, (tag for key in keys for tag in OUTFITS[key]))
            if tag:
                return next(key for key in keys if tag in OUTFITS[key]), tag
        return "unknown", None
    raise ValueError(mode)


def build_categories(mode, paths, index, language):
    groups, locations = {}, {}
    labels = {}
    for path in paths:
        top, tag = category_pair(mode, index.get(path.absolute(), {}))
        if top not in labels:
            labels[top] = t("category." + top)
        title = labels[top]
        if not tag:
            detail = t("category.unknown")
        else:
            terms = japanese_terms(tag) if language == "ja" else ()
            detail = terms[0] if terms else tag.replace("_", " ")
        album = groups.setdefault(title, {}).setdefault(detail, [])
        locations[path] = (title, detail, len(album))
        album.append(path)
    return groups, locations
