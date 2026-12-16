from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from image_tags import DISPLAY_LIMIT, load_image_tags, matching_images


class ImageTagTests(TestCase):
    def test_scores_are_filtered_sorted_and_searchable_beyond_display_limit(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "images.npz"
            files = [str(db.parent / str(i) / "photo.png") for i in range(129)]
            scores = np.zeros((len(files), 10), dtype=np.float16)
            scores[0, :3] = [0.35, 0.34, 0.9]
            scores[-1] = np.arange(10) * 0.05 + 0.45
            np.savez_compressed(db, files=files, tag_names=list("abcdefghij"), X=scores)
            labels = load_image_tags(db)
            paths = list(map(Path, files))
            self.assertEqual(list(labels[paths[0]]), ["c", "a"])
            self.assertEqual(labels[paths[1]], {})
            self.assertEqual(list(labels[paths[-1]])[:DISPLAY_LIMIT], list("jihgfedc"))
            matches = matching_images(labels, "a", paths)
            self.assertEqual([p for p, _ in matches], [paths[-1], paths[0]])
            self.assertEqual(matching_images(labels, "b", paths[:2]), [])
            self.assertEqual(matching_images(labels, "ab", paths), [])

    def test_rejects_mismatched_columns(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "images.npz"
            np.savez_compressed(db, files=["photo.png"], tag_names=["a"], X=np.zeros((1, 2)))
            with self.assertRaises(ValueError):
                load_image_tags(db)
