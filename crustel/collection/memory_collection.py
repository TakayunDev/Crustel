# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Local collections based on photo dates, embedded world IDs and existing tags."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
import json
from pathlib import Path
from random import Random
import re
import sqlite3

from PIL import Image
from PySide6.QtCore import QIODevice, QSaveFile

from crustel.core.i18n_manager import folder_title, t
from crustel.collection.discoveries import HIDDEN, TROPHIES
from crustel.collection.transfer import pack_state, unpack_state
from image_actions.vrchat import WORLD_ID
from crustel.core.image_metadata import _xmp_fields, _exif_fields


RANKS = (("Common", 0, 0), ("Rare", 100, 0), ("Epic", 500, 0),
         ("Legendary", 1000, 0), ("Mythic", 2000, 50))

# Fraction of analyzed photos required for each theme. Rare seasonal tags
# should still be able to outrank common scene and group tags.
THEMES = {
    "festival": ({"fireworks", "festival", "matsuri"}, .02),
    "sakura": ({"cherry_blossoms"}, .025),
    "sea": ({"beach", "ocean"}, .04),
    "night": ({"night", "night_sky", "starry_sky"}, .16),
    "friends": ({"multiple_girls", "multiple_boys", "2girls", "2boys", "group"}, .60),
}


def folder_theme(counts, analyzed, worlds, total):
    if analyzed and counts:
        theme = max(counts, key=lambda key: counts[key] / THEMES[key][1])
        if counts[theme] >= max(1, analyzed * THEMES[theme][1]):
            return t("memory." + theme), f"{counts[theme]:,} / {analyzed:,}  ({counts[theme]/analyzed:.1%})"
    if worlds >= 50:
        return t("memory.explorer"), t("memory.world_count", n=worlds)
    if total >= 1000:
        return t("memory.shutter"), t("viewer.folder_count", count=total)
    return "", ""


@dataclass
class Card:
    key: str
    title: str
    paths: list
    subtitle: str = ""
    value: int = 0
    goal: int = 0
    world: str = ""
    new: bool = False
    favorite: bool = False
    world_count: int = 0
    folder: bool = False
    theme: str = ""
    evidence: str = ""

    @property
    def rank(self):
        return next(name for name, photos, worlds in reversed(RANKS)
                    if len(self.paths) >= photos and self.world_count >= worlds)

    def folder_tip(self):
        lines = [self.key]
        for name, photos, worlds in RANKS:
            if name == self.rank:
                rule = t("viewer.folder_count", count=photos) + "+" if photos else "0+"
                if worlds:
                    rule += "  ·  " + t("memory.world_count", n=worlds) + "+"
                lines.append(f"{name}   {rule}")
        if self.theme:
            lines.append(f"{self.theme}   {self.evidence}")
        if self.subtitle:
            lines.append(self.subtitle)
        return "\n".join(lines)

    @property
    def show_progress(self):
        return self.goal > 0 and (not self.folder or self.value < self.goal)

    @property
    def complete(self):
        return self.key.startswith("award:") and self.value >= self.goal


def photo_info(path, modified):
    match = re.match(r"VRChat_(\d{4}-\d{2}-\d{2})_", path.name, re.I)
    try:
        day = date.fromisoformat(match[1]) if match else None
    except ValueError:
        day = None
    if not day:
        day = datetime.fromtimestamp(modified).date()
    world = name = ""
    try:
        # Read headers only. Avoid decoding all the pixels in a large library.
        with Image.open(path) as image:
            info = image.info
            fields = list(_xmp_fields([info["xmp"]])) if info.get("xmp") else []
            fields.extend((k, v) for k, v in info.items() if isinstance(v, str))
            if not fields or image.format != "PNG":
                fields.extend(_exif_fields(image))
            for key, value in fields:
                if not isinstance(value, str):
                    continue
                if key.lower().endswith("worlddisplayname"):
                    name = value.strip()[:120]
                if not world and (found := WORLD_ID.search(value)):
                    world = found[0].lower()
    except (OSError, ValueError, TypeError, SyntaxError, Image.DecompressionBombError):
        pass
    return day, world, name


def scan_library(files, cache, stopped, progress, workers=4, *, sort_data=None):
    """Reuse unchanged headers. Commit in batches so closing the UI cancels promptly."""
    db = None
    result = {}
    try:
        try:
            cache.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(cache / "collection.sqlite3", timeout=1)
            db.execute("CREATE TABLE IF NOT EXISTS photos (path TEXT PRIMARY KEY, stamp TEXT, day TEXT, world TEXT, name TEXT)")
        except (sqlite3.Error, OSError):
            if db:
                db.close()
            db = None
        def read_header(item):
            path, stamp, modified = item
            if not stopped():
                return path, stamp, photo_info(path, modified)

        # Keep SQLite on the scanning thread. Only cache misses need parallel I/O.
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="headers") as pool:
            for start in range(0, len(files), 100):
                if stopped():
                    break
                chunk = files[start:start+100]
                cached = {}
                if db:
                    marks = ",".join("?" for _ in chunk)
                    cached = {path: (stamp, day, world, name) for path, stamp, day, world, name in
                              db.execute(f"SELECT path,stamp,day,world,name FROM photos WHERE path IN ({marks})",
                                         tuple(map(str, chunk)))}
                pending = []
                found = {}
                for i, path in enumerate(chunk, start):
                    if stopped():
                        break
                    if i % 250 == 0:
                        progress(i)
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    if sort_data is not None:
                        taken = stat.st_mtime
                        if path.name.lower().startswith("vrchat_"):
                            try:
                                stamp = datetime.strptime(path.name[7:26], "%Y-%m-%d_%H-%M-%S")
                                fraction = re.match(r"\.(\d{1,6})(?=[_.]|$)", path.name[26:])
                                if fraction:
                                    stamp = stamp.replace(microsecond=int(fraction[1].ljust(6, "0")))
                                taken = stamp.timestamp()
                            except (ValueError, OSError, OverflowError):
                                pass
                        sort_data[path] = (taken, stat.st_mtime_ns, stat.st_size)
                    stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
                    row = cached.get(str(path))
                    if row and row[0] == stamp:
                        found[path] = (date.fromisoformat(row[1]), row[2], row[3])
                    else:
                        pending.append((path, stamp, stat.st_mtime))
                updates = []
                for item in pool.map(read_header, pending):
                    if item is None:
                        continue
                    path, stamp, info = item
                    day, world, name = found[path] = info
                    updates.append((str(path), stamp, day.isoformat(), world, name))
                if db and updates:
                    with db:
                        db.executemany("INSERT OR REPLACE INTO photos VALUES (?,?,?,?,?)", updates)
                result.update((p, found[p]) for p in chunk if p in found)
    finally:
        if db:
            db.close()
    return result


class Collection:
    def __init__(self, cache, roots=()):
        self.roots = roots
        self.file = Path(cache) / "collection-state.json"
        self.info = {}
        self.ready = False
        self.worlds = defaultdict(list)
        try:
            self.state = json.loads(self.file.read_text(encoding="utf8"))
            if not isinstance(self.state, dict):
                self.state = {}
            elif "path_roots" in self.state:
                self.state = unpack_state(self.state, tuple(map(Path, self.state["path_roots"])))
        except (ValueError, OSError):
            self.state = {}
        self.favorites = set(self.state.get("favorites", []))
        self.previous = self.state.get("counts", {})
        self.seen = set(self.state.get("viewed", []))
        book = self.state.get("hunt", {})
        # Older versions linked each trophy to an index in the favorite pair list.
        for key, record in book.get("unlocked", {}).items():
            if isinstance(record, int):
                book["unlocked"][key] = book["pairs"][record]
        self.explored = {Path(p) for p in book.get("explored", [])}

    def save(self):
        self.state.update(favorites=sorted(self.favorites), viewed=sorted(self.seen))
        out = QSaveFile(str(self.file))
        data = json.dumps(pack_state(self.state, self.roots), ensure_ascii=False).encode()
        return (out.open(QIODevice.WriteOnly) and out.write(data) == len(data) and out.commit())

    def ensure_info(self, *paths):
        """Look up just the clicked images while the initial background scan is running."""
        if self.ready:
            return
        for path in paths:
            if path not in self.info:
                try:
                    self.info[path] = photo_info(path, path.stat().st_mtime)
                except OSError:
                    continue

    def populate(self, info, groups):
        self.info = info
        self.ready = True
        for path, (_, world, _) in info.items():
            if world:
                self.worlds[world].append(path)
        counts = {str(paths[0].parent): len(paths) for paths in groups.values()}
        counts.update({world: len(paths) for world, paths in self.worlds.items()})
        self.state["counts"] = counts
        return self.save()

    def decorate(self, cards):
        for card in cards:
            card.favorite = card.key in self.favorites
            card.new = bool(self.previous and len(card.paths) > self.previous.get(card.key, 0))
        return cards

    def folders(self, groups, index):
        cards = []
        for name, paths in groups.items():
            tags = Counter()
            themes = Counter()
            analyzed = 0
            worlds = set()
            for path in paths:
                scores = index.get(path)
                if scores is not None:
                    analyzed += 1
                    tags.update(list(scores)[:6])
                    for key, (matches, _) in THEMES.items():
                        if not matches.isdisjoint(scores):
                            themes[key] += 1
                if path in self.info and self.info[path][1]:
                    worlds.add(self.info[path][1])
            detail = " · ".join(k.replace("_", " ") for k, _ in tags.most_common(2))
            theme, evidence = folder_theme(themes, analyzed, len(worlds), len(paths))
            cover = self.state.get("covers", {}).get(str(paths[0].parent))
            if cover and Path(cover) in paths:
                chosen = Path(cover)
                paths = [chosen] + [path for path in paths if path != chosen]
            cards.append(Card(str(paths[0].parent), folder_title(name), paths, detail, analyzed, len(paths),
                              world_count=len(worlds), folder=True, theme=theme, evidence=evidence))
        return self.decorate(cards)

    def world_name(self, world):
        return next((self.info[p][2] for p in self.worlds[world] if self.info[p][2]), world[:13])

    def atlas(self):
        cards = []
        for world, paths in self.worlds.items():
            days = {self.info[p][0] for p in paths}
            name = self.world_name(world)
            detail = t("memory.days", n=len(days)) + "  ·  " + max(days).isoformat()
            cards.append(Card(world, name, paths, detail, world=world))
        self.decorate(cards)
        return sorted(cards, key=lambda c: (not c.favorite, c.title.casefold()))

    def memories(self, files):
        today = date.today()
        rng = Random(today.isoformat())
        dated = [(p, value[0]) for p, value in self.info.items()]
        anniversary = [p for p, d in dated if (today-d).days in (365, 366)
                       and (d.month, d.day) == (today.month, today.day)]
        season = [p for p, d in dated if d.year == today.year-1 and d.month == today.month]
        unseen = [p for p in files if str(p) not in self.seen]
        first = [min(paths, key=lambda p: self.info[p][0]) for paths in self.worlds.values()]
        result = []
        for key, paths in (("daily", files), ("anniversary", anniversary), ("season", season),
                           ("first", first), ("unseen", unseen)):
            if paths:
                picks = rng.sample(paths, min(5, len(paths))) if key in ("daily", "unseen") else paths
                days = [self.info[p][0] for p in picks if p in self.info]
                detail = ""
                if days:
                    detail = min(days).strftime("%Y/%m/%d")
                    if min(days).strftime("%Y/%m") != max(days).strftime("%Y/%m"):
                        detail = f"{min(days):%Y/%m} – {max(days):%Y/%m}"
                    elif min(days) != max(days):
                        detail = f"{min(days):%Y/%m/%d} – {max(days):%m/%d}"
                result.append(Card(key, t("memory."+key), picks, detail))
        return result

    def awards(self, files, index):
        analyzed = [p for p in files if p in index]
        world_files = [p for paths in self.worlds.values() for p in paths]
        result = []
        def add(key, paths, goal, value=None):
            value = len(paths) if value is None else value
            progress = f"{min(value, goal):,} / {goal:,}"
            if key in ("traveler", "explorer"):
                progress = t("memory.world_count", n=progress)
            result.append(Card("award:"+key, t("memory."+key), paths, progress, value, goal))
        add("start", analyzed, 1)
        add("collector", files, 10000)
        add("traveler", world_files, 100, len(self.worlds))
        add("explorer", world_files, 500, len(self.worlds))
        for key, tags, goal in (
            ("night", {"night", "night_sky"}, 100), ("sakura", {"cherry_blossoms"}, 50),
            ("summer", {"fireworks"}, 10), ("sea", {"beach", "ocean"}, 100),
            ("stars", {"starry_sky", "star_(sky)"}, 100)):
            add(key, [p for p in analyzed if not tags.isdisjoint(index[p])], goal)
        book = self.state.get("hunt", {})
        available = set(files)
        for key in TROPHIES:
            record = book.get("unlocked", {}).get(key)
            paths = []
            if record:
                paths = [p for p in (Path(record["source"]), Path(record["photo"])) if p in available]
            name = "???" if key in HIDDEN and not record else t("hunt."+key)
            result.append(Card("award:hunt:"+key, name, paths,
                               record["date"] if record else t("hunt.rule_"+key), int(bool(record)), 1))
        return result
