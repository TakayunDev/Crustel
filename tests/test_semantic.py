# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image

from crustel.analysis import semantic
from crustel.core.library_cache import prune_library


class SentenceSearch(TestCase):
    def test_face_query(self):
        from crustel.analysis.face_query import resolve
        files = [Path(f"{i}.png") for i in range(5)]
        groups = {1: ("ミナ", files[:2]), 2: ("ミナト", files[2:3]), 3: ("ミナ", files[3:4]),
                  4: ("Ren", files[1:3]), 5: ("空", files[4:]), 6: ("", files[:1])}
        self.assertEqual(resolve("ミナ", groups, files)[2], [files[0], files[1], files[3]])
        self.assertEqual(resolve("ミナト", groups, files), ("", ("ミナト",), files[2:3]))
        self.assertEqual(resolve("ミナとＲＥＮ", groups, files), ("", ("ミナ", "Ren"), files[1:2]))
        self.assertEqual(resolve("ミナとRenが海にいる", groups, files)[0], "海にいる")
        self.assertEqual(resolve("ミナ はなび", groups, files)[0], "はなび")
        self.assertEqual(resolve("#6", groups, files)[2], files[:1])
        self.assertEqual(resolve("#1 #2", groups, files)[2], [])
        self.assertEqual(resolve("@空 海", groups, files), ("海", ("空",), files[4:]))
        for query in ("夕焼け空", "children", "rental car", "雨の街"):
            self.assertEqual(resolve(query, groups, files), (query, (), files))

    def test_cancel_resume_update_and_prune(self):
        with TemporaryDirectory() as folder, patch.object(semantic, "Encoder") as factory:
            root = Path(folder)
            files = [root / "a.png", root / "b.png"]
            for path, color in zip(files, ["blue", "red"]):
                Image.new("RGB", (10, 10), color).save(path)

            encoded = []

            def embed(query=None, images=None):
                if query:
                    return np.array([[1, 0]], dtype=np.float32)
                encoded.extend(images)
                return np.array([[pixels[0, 0, 0] / 255, 0] for pixels in images])

            factory.return_value.size = 1
            factory.return_value.embed.side_effect = embed
            args = ("赤い空", files, (root,), root)
            self.addCleanup(semantic.get_encoder.cache_clear)
            events = []
            progress = events.append
            self.assertEqual(semantic.search(*args, lambda: bool(encoded), progress), [])
            self.assertEqual(semantic.search(*args, lambda: False, progress)[0][1], files[1])
            self.assertEqual(len(encoded), 2)
            self.assertEqual(events[-1].cached, 1)
            self.assertEqual(events[-1].count, 1)
            semantic.search(*args, lambda: False, progress)
            self.assertEqual(events[-1].cached, 2)
            self.assertEqual(len(encoded), 2)
            factory.assert_called_once()
            other = list(semantic.SEMANTIC_MODELS)[1]
            semantic.search(*args, lambda: False, progress, model=other)
            self.assertEqual(events[-1].cached, 0)
            self.assertEqual(encoded[-1].shape, (384, 384, 3))
            semantic.search(*args, lambda: False, progress)
            self.assertEqual(events[-1].cached, 2)
            encoded.clear()
            Image.new("RGB", (50, 50), "white").save(files[1])
            semantic.search(*args, lambda: False, progress)
            self.assertEqual(len(encoded), 1)
            files[0].unlink()
            prune_library(root / "test.npz", (root,), files[1:])
            with closing(sqlite3.connect(root / semantic.DATABASE)) as db:
                self.assertEqual(db.execute("SELECT DISTINCT path FROM vectors").fetchall(), [("@0/b.png",)])
