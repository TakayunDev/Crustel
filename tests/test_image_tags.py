# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

from crustel.core.image_tags import DISPLAY_LIMIT, load_image_tags, matching_images


class ImageTagTests(TestCase):
    def test_and_search_ranks_by_lowest_score_and_requires_every_tag(self):
        a, b, c, d = paths = [Path(name).absolute() for name in "abcd"]
        index = {
            a: {"sky": .99, "night": .4},
            b: {"sky": .7, "night": .6, "moon": .8},
            c: {"night": .9, "moon": .9},
        }
        self.assertEqual(matching_images(index, ("sky", "night"), paths), [(b, .6), (a, .4)])
        self.assertEqual(matching_images(index, ("sky", "night", "moon"), paths), [(b, .6)])
        self.assertEqual(matching_images(index, ("sky", "snow"), paths), [])
        self.assertEqual(matching_images(index, ("sky", "-moon"), paths), [(a, .99)])
        self.assertEqual(matching_images(index, "-moon", paths), [(a, 0)])
        index[d] = {}
        self.assertEqual(matching_images(index, ("-moon", "-night"), paths), [(d, 0)])

    def test_ctrl_click_toggles_tags_and_plain_click_replaces_them(self):
        from crustel.ui.ui_panes import ViewerPane

        pane = Mock()
        pane._search_tags = ViewerPane._search_tags.__get__(pane)
        path = Path("image.png").absolute()
        pane.all_image_files = pane.image_files = [path]
        pane.current_idx = 0
        pane._tag_index = {path: {"sky": .9, "night": .6}}
        pane._visible_tags = list(pane._tag_index[path].items())
        pane._result_tags = ("sky",)
        pane._search_result_badges = {path: "[90%]"}
        ViewerPane._open_tag(pane, 1, combine=True)
        pane.show_search_results.assert_called_with([("[60%]", path)], 0, result_tags=("sky", "night"))
        pane._result_tags = ("sky", "night")
        ViewerPane._open_tag(pane, 1, combine=True)
        pane.show_search_results.assert_called_with([("[90%]", path)], 0, result_tags=("sky",))
        ViewerPane._open_tag(pane, 1)
        pane.show_search_results.assert_called_with([("[60%]", path)], 0, result_tags=("night",))
        pane._result_tags = ("night",)
        ViewerPane._open_tag(pane, 1, combine=True)
        pane._on_folder_filter_changed.assert_called_once()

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
