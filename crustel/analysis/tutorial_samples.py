# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Read only the requested preview images, without updating library indexes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys


def analyze(kind, paths, cache):
    from crustel.analysis.cluster_2tier import extract_wd_features, get_device

    if kind == "tags":
        model = os.environ["CRUSTEL_TAG_MODEL"]
        files, rows, names = extract_wd_features(paths, get_device(model), cache, model)
        return {str(path): {str(names[i]): float(row[i]) for i in (row >= .35).nonzero()[0]}
                for path, row in zip(files, rows, strict=True)}

    if kind != "faces":
        raise ValueError(kind)
    from crustel.analysis.avatar_features import decode, make_detector

    detect = make_detector(cache, get_device(os.environ["CRUSTEL_FACE_MODEL"]))
    boxes = {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        for item in enumerate(paths):
            (_, path), image = decode(item)
            if image is not None:
                boxes[str(path)] = [list(map(int, box)) for box, _, _ in detect([image], pool)[0]]
    return boxes


def serve():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true", required=True)
    parser.add_argument("--db", type=Path, required=True)
    cache = parser.parse_args().db.parent / "models"
    cache.mkdir(parents=True, exist_ok=True)
    for line in sys.stdin:
        request = json.loads(line)
        paths = [Path(p) for p in request["paths"]]
        if not 1 <= len(paths) <= 4:
            raise ValueError("Expected one to four tutorial images")
        result = analyze(request["kind"], paths, cache)
        print("CRUSTEL_PREVIEW " + json.dumps(result), flush=True)
        print("CRUSTEL_SEARCH_DONE", flush=True)
