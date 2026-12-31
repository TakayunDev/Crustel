# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Resolve library-defined face names before ranking a scene with SigLIP."""
from collections import defaultdict
import re
from unicodedata import normalize


def name_key(text):
    return normalize("NFKC", text).strip().casefold()


def _latin(char):
    return char.isascii() and (char.isalnum() or char == "_")


def resolve(query, albums, files):
    """Return the scene, face labels and matching paths in library order."""
    names = defaultdict(list)
    for group, (name, _) in albums.items():
        if name.strip():
            names[name_key(name)].append(group)

    text = name_key(query)
    # Prefer longer names (e.g. a full name over its prefix). Do not treat a
    # single letter in an ordinary sentence as a name unless marked with @.
    by_initial = defaultdict(list)
    for name in sorted(names, key=len, reverse=True):
        by_initial[name[0]].append(name)
    labels, parts = [], []
    allowed = None
    i = start = 0
    while i < len(text):
        explicit = text[i] == "@"
        pos = i + int(explicit)
        number = re.match(r"#([0-9]+)", text[i:]) if text[i] == "#" else None
        if number:
            end = i + len(number[0])
            label = number[0]
            groups = [int(number[1])] if len(number[1]) <= 19 and int(number[1]) in albums else []
        else:
            for name in by_initial.get(text[pos:pos+1], ()):
                if not text.startswith(name, pos):
                    continue
                end = pos + len(name)
                if not explicit and len(name) == 1 and text != name:
                    continue
                if i and not explicit and _latin(name[0]) and _latin(text[i-1]):
                    continue
                if end < len(text) and _latin(name[-1]) and _latin(text[end]):
                    continue
                groups = names[name]
                label = albums[groups[0]][0]
                break
            else:
                if explicit:
                    return "", (text[i:],), []
                i += 1
                continue
        paths = {path for group in groups for path in albums[group][1]}
        allowed = paths if allowed is None else allowed.intersection(paths)
        labels.append(label)
        parts.append(text[start:i])
        start = i = end

    if allowed is None:
        return query, (), files
    parts.append(text[start:])
    # Remove particles joining a face to the scene, keeping the scene itself.
    parts = [re.sub(r"^[がはとのをにで]", "", part) if n else part
             for n, part in enumerate(parts)]
    scene = " ".join(p.strip(" ,、&+・") for p in parts if p.strip(" ,、&+・"))
    return scene, tuple(dict.fromkeys(labels)), [p for p in files if p in allowed]
