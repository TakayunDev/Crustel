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
