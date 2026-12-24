# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Portable collection records, independent of the feature databases."""
import json
from functools import lru_cache
from math import isfinite
from pathlib import Path

from PySide6.QtCore import QSaveFile


def write_json(path, data):
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    out = QSaveFile(str(path))
    if not out.open(QSaveFile.WriteOnly) or out.write(payload) != len(payload) or not out.commit():
        raise OSError(out.errorString())


def export_collection(path, library, roots):
    if path.resolve() == library.file.resolve():
        raise ValueError("collection-state.json")
    state = dict(library.state, favorites=sorted(library.favorites), viewed=sorted(library.seen))
    packed = pack_state(state, roots)
    names = [Path(root).name for root in packed.pop("path_roots")]
    write_json(path, {"format": "crustel.collection", "version": 1, "configured": len(roots),
                      "roots": names, "state": packed})


def require(valid):
    if not valid:
        raise ValueError("Invalid Crustel collection")


def strings(values):
    require(isinstance(values, list) and all(isinstance(v, str) and "\x00" not in v for v in values))


def read_collection(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(data, dict) and data.get("format") == "crustel.collection" and data.get("version") == 1)
    strings(data.get("roots"))
    roots = data["roots"]
    require(all(Path(name).name == name and name != ".." for name in roots))
    state = data.get("state")
    require(isinstance(state, dict))
    strings(state.get("favorites"))
    strings(state.get("viewed"))
    strings(state.get("unlocked", []))
    for key, kind in (("covers", str), ("counts", int)):
        values = state.get(key, {})
        require(isinstance(values, dict) and all(isinstance(v, kind) for v in values.values()))
    book = state.get("hunt", {})
    require(isinstance(book, dict))
    for key in ("explored", "worlds", "today_worlds"):
        strings(book.get(key, []))
    for key in ("xp", "night", "fox"):
        require(type(book.get(key, 0)) is int and book.get(key, 0) >= 0)
    seasons = book.get("seasons", [])
    require(isinstance(seasons, list) and all(type(v) is int and 0 <= v <= 3 for v in seasons))
    tasks = book.get("tasks", {})
    require(isinstance(tasks, dict) and tasks.keys() <= {"pick", "past", "stars", "three"})
    require(all(type(v) is int for v in tasks.values()) and ("date" not in book or "tasks" in book))
    pairs, unlocked = book.get("pairs", []), book.get("unlocked", {})
    require(isinstance(pairs, list) and isinstance(unlocked, dict))
    for record in pairs + list(unlocked.values()):
        require(isinstance(record, dict))
        strings([record.get(k) for k in ("photo", "source", "date")])
        strings(record.get("common", []))
        strings(record.get("taken", []))
        require("days" in record and (record["days"] is None or type(record["days"]) is int))
        if record["source"]:
            require("common" in record and type(record.get("score")) in (int, float) and isfinite(record["score"]))
    require(all(pair["source"] for pair in pairs))
    configured = data.get("configured")
    require(type(configured) is int and 0 <= configured <= len(roots))
    return roots, state, configured


def _map_paths(state, convert):
    """Copy path-bearing fields only. World IDs and achievement keys are not paths."""
    def key(value):
        return convert(value, True) if value.startswith("@") or Path(value).anchor else value

    result = dict(state)
    result["favorites"] = ["photo:" + convert(v[6:]) if v.startswith("photo:") else key(v)
                           for v in state.get("favorites", [])]
    result["viewed"] = list(map(convert, state.get("viewed", [])))
    result["covers"] = {convert(k, True): convert(v) for k, v in state.get("covers", {}).items()}
    result["counts"] = {key(k): v for k, v in state.get("counts", {}).items()}
    if "hunt" in state:
        book = result["hunt"] = dict(state["hunt"])
        book["explored"] = list(map(convert, book.get("explored", [])))

        def record(item):
            return dict(item, source=convert(item["source"]) if item["source"] else "",
                        photo=convert(item["photo"]))

        book["pairs"] = [record(item) for item in book.get("pairs", [])]
        book["unlocked"] = {k: record(v) for k, v in book.get("unlocked", {}).items()}
    return result


def pack_state(state, roots):
    """Store a root index and POSIX relative path, including for nested roots."""
    folders = list(dict.fromkeys(p.absolute() for p in roots))
    order = sorted(range(len(folders)), key=lambda i: len(folders[i].parts), reverse=True)

    @lru_cache(maxsize=4096)
    def encode(value, folder=False):
        path = Path(value).absolute()
        for i in order:
            if path.is_relative_to(folders[i]):
                return f"@{i}/{path.relative_to(folders[i]).as_posix()}"
        # Preserve references to previously configured folders.
        i = len(folders)
        folders.append(path if folder else path.parent)
        order.append(i)
        return f"@{i}/." if folder else f"@{i}/{path.name}"

    packed = _map_paths(state, encode)
    packed["path_roots"] = list(map(str, folders))
    return packed


def unpack_state(state, roots):
    def decode(value, folder=False):
        require(value.startswith("@"))
        number, sep, relative = value[1:].partition("/")
        require(sep and number.isdecimal() and int(number) < len(roots))
        require(relative and "\\" not in relative and ":" not in relative and "\x00" not in relative)
        require(not relative.startswith("/") and ".." not in relative.split("/"))
        require(folder or relative != ".")
        return str(roots[int(number)] / relative)

    result = _map_paths(state, decode)
    result.pop("path_roots", None)
    return result
