from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from image_tags import load_image_tags


class ImageTagTests(TestCase):
    def test_scores_are_filtered_sorted_and_limited_per_path(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "images.npz"
            files = [str(db.parent / str(i) / "photo.png") for i in range(129)]
            scores = np.zeros((len(files), 10), dtype=np.float16)
            scores[0, :3] = [0.35, 0.34, 0.9]
            scores[-1] = np.arange(10) * 0.05 + 0.45
            np.savez_compressed(db, files=files, tag_names=list("abcdefghij"), X=scores)
            labels = load_image_tags(db)
            self.assertEqual(labels[Path(files[0])], "c 90%   ·   a 35%")
            self.assertEqual(labels[Path(files[1])], "")
            self.assertEqual(labels[Path(files[-1])].split()[::3], list("jihgfedc"))

    def test_rejects_mismatched_columns(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "images.npz"
            np.savez_compressed(db, files=["photo.png"], tag_names=["a"], X=np.zeros((1, 2)))
            with self.assertRaises(ValueError):
                load_image_tags(db)
