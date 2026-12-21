# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Exploration rewards and independent, user-curated memory pairs."""
from datetime import date

from crustel.core.i18n_manager import t


TROPHIES = ("first", "unseen", "year", "world", "surprise", "chain",
            "season", "day", "forgotten", "hundred")
HIDDEN = ("night50", "seasons", "anniversary", "fox", "clock", "atlas", "archive")
TROPHIES += HIDDEN
COMBOS = {5: 10, 10: 20, 25: 50, 50: 100}
LEVELS = (1, 5, 10, 20, 30, 50, 100)


def level(book):
    return 1 + book.get("xp", 0) // 100


def title(book):
    return t("hunt.level" + str(max(n for n in LEVELS if level(book) >= n)))


def missions(library, tags, today):
    book = library.state.get("hunt", {})
    if book.get("date") == today.isoformat():
        return book["tasks"]
    candidates = (set(tags) | set(library.info)) - library.explored
    tasks = {}
    if candidates:
        tasks["pick"] = 0
    if any(p in library.info and library.info[p][0].year == today.year-1 for p in candidates):
        tasks["past"] = 0
    if any(not {"starry_sky", "star_(sky)"}.isdisjoint(tags.get(p, {})) for p in candidates):
        tasks["stars"] = 0
    if len({library.info[p][1] for p in candidates if p in library.info and library.info[p][1]}) >= 3:
        tasks["three"] = 0
    return tasks


def snapshot(library, entry, photo, value, tags, today):
    source = entry.source if entry else None
    day, world, _ = library.info.get(photo, (None, "", ""))
    base, _, _ = library.info.get(source, (None, "", ""))
    return dict(source=str(source) if source else "", photo=str(photo), score=value,
                days=abs((base-day).days) if day and base else None,
                common=sorted(tags.get(photo, {}).keys() & tags.get(source, {}).keys()),
                taken=[d.isoformat() if d else "" for d in (base, day)],
                date=today.isoformat(), world=world, chain=len(entry.trail)-1 if entry else 0)


def save_pair(library, entry, photo, value, tags):
    book = library.state.get("hunt", {})
    pairs = book.get("pairs", [])
    if not any(p["source"] == str(entry.source) and p["photo"] == str(photo) for p in pairs):
        pair = snapshot(library, entry, photo, value, tags, date.today())
        library.state["hunt"] = dict(book, pairs=pairs+[pair])


def combo(book):
    count = len(book.get("explored", []))
    return (count-1) % 50 + 1 if count else 0


def season(day):
    return day.month % 12 // 3


def discover(library, entry, photo, value, tags, today=None):
    """Award only a new, explicitly clicked file, irrespective of the view."""
    if photo in library.explored:
        return [], 0
    today = today or date.today()
    old = library.state.get("hunt", {})
    record = snapshot(library, entry, photo, value, tags, today)
    book = dict(old, explored=old.get("explored", [])+[str(photo)])
    info = library.info
    day, world, _ = info.get(photo, (None, "", ""))
    source = entry.source if entry else None
    base, origin, _ = info.get(source, (None, "", ""))
    days = record["days"]
    latest = max((info[p][0] for p in library.worlds.get(world, [])), default=None)
    worlds = set(old.get("worlds", []))
    unseen = str(photo) not in library.seen
    xp = 5 + 10 * unseen + COMBOS.get(combo(book), 0)
    if world and world not in worlds:
        worlds.add(world)
        xp += 20
    if day and (today-day).days >= 365:
        xp += 10
    if record["chain"]:
        xp += 5
    seasons = set(old.get("seasons", []))
    if day:
        seasons.add(season(day))
    hits = tags.get(photo, {})
    night = old.get("night", 0) + int(not {"night", "night_sky"}.isdisjoint(hits))
    fox = old.get("fox", 0) + int("fox_ears" in hits)
    book.update(worlds=sorted(worlds), seasons=sorted(seasons), night=night, fox=fox)
    checks = {
        "first": True, "unseen": unseen,
        "year": days is not None and days >= 365,
        "world": world and origin and world != origin,
        "surprise": value is not None and value < 60,
        "chain": record["chain"] >= 5,
        "season": day and base and season(day) != season(base),
        "day": days == 0, "forgotten": latest and (today-latest).days >= 180,
        "hundred": len(book["explored"]) >= 100, "night50": night >= 50,
        "seasons": len(seasons) == 4,
        "anniversary": day and day.year == today.year-1 and (day.month, day.day) == (today.month, today.day),
        "fox": fox >= 100, "atlas": len(worlds) >= 100, "archive": len(book["explored"]) >= 10000,
        "clock": source and source.name.startswith("VRChat_") and photo.name.startswith("VRChat_")
                 and len(photo.name) >= 26 and source.name[11:26] == photo.name[11:26] and days,
    }
    unlocked = dict(old.get("unlocked", {}))
    new = [key for key, earned in checks.items() if earned and key not in unlocked]
    for key in new:
        unlocked[key] = record
    xp += 30 * len(new)
    tasks = dict(missions(library, tags, today))
    daily = set(old.get("today_worlds", [])) if old.get("date") == record["date"] else set()
    if world:
        daily.add(world)
    progress = {"pick": 1, "past": int(bool(day and day.year == today.year-1)),
                "stars": int(not {"starry_sky", "star_(sky)"}.isdisjoint(hits)),
                "three": min(3, len(daily))}
    for key, before in tasks.items():
        goal = 3 if key == "three" else 1
        tasks[key] = max(before, progress[key])
        if before < goal == tasks[key]:
            xp += 30
    book.update(tasks=tasks, today_worlds=sorted(daily), date=record["date"],
                unlocked=unlocked, xp=old.get("xp", 0)+xp)
    library.state["hunt"] = book
    library.explored.add(photo)
    return new, xp
