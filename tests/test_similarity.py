# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import io
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image

from crustel.analysis import find_similar_images as search
from crustel.core.app_logic import SimilaritySession, run_similar_search_process


class SimilarityTests(TestCase):
    def test_named_face_fallback_requires_a_close_example_across_looks(self):
        from crustel.analysis.face_groups import assign

        # The centroid is at 0.76, but one established example matches exactly.
        x = 2 * .76**2 - 1
        vectors = np.array([[1, 0], [x, np.sqrt(1 - x*x)], [1, 0]], np.float32)
        self.assertEqual(assign(vectors, [7, 7, None], 8, named={7}), [7, 7, 7])
        # A centroid at 0.82 cannot compensate for a best example at 0.89.
        vectors = np.array([[x, np.sqrt(1 - x*x)] for x in (.89, .74, 1)], np.float32)
        self.assertEqual(assign(vectors, [7, 7, None], 8, named={7}), [7, 7, 8])

    def test_named_face_examples_only_supplement_uncertain_centroids(self):
        from crustel.analysis.face_groups import assign

        # Two distinct looks in one merged group, centroid similarity ~0.82.
        vectors = np.array([[1, 0, 0], [.36, .933, 0], [1, 0, 0]], np.float32)
        previous = [7, 7, None]
        self.assertEqual(assign(vectors, previous, 8), [7, 7, 8])
        self.assertEqual(assign(vectors, previous, 8, named={7}), [7, 7, 7])
        # A confident centroid match still wins over an individual example.
        other = np.insert(vectors, 2, [.9, 0, .436], axis=0)
        self.assertEqual(assign(other, [7, 7, 8, None], 9, named={7}), [7, 7, 8, 8])
        # An isolated outlier cannot pull a face into a dissimilar group.
        vectors[1] = [0, 1, 0]
        self.assertEqual(assign(vectors, previous, 8, named={7}), [7, 7, 8])

    def test_face_batches_reuse_negative_results_and_retry_unreadable_files(self):
        from crustel.analysis import avatar_features, face_groups
        from crustel.core.config_manager import LauncherSettings

        with TemporaryDirectory() as folder:
            root = Path(folder)
            settings = LauncherSettings(folder, folder, "tags.npz")
            files = [root / f"{i}.png" for i in range(6)]
            np.savez(settings.db_path(), files=list(map(str, files)))
            for i, path in enumerate(files):
                Image.new("RGB", (16, 16), (i, 0, 0)).save(path)
            files[1].write_bytes(b"broken")
            batches = []

            def encode(images, pool):
                ids = [image.getpixel((0, 0))[0] for image in images]
                batches.append(ids)
                return [[] if i == 2 else [avatar_features.Detection((0, 0, 12, 12), .9, np.array([1, 0]))]
                        for i in ids]

            def classify():
                face_groups.classify(files, root, settings.tag_model, settings.image_roots)

            with patch.object(avatar_features, "make_encoder", return_value=(3, encode)):
                classify()
                self.assertEqual(batches, [[0, 2], [3, 4, 5]])
                face_groups.rename(settings, 1, "A")
                Image.new("RGB", (16, 16), (1, 0, 0)).save(files[1])
                classify()
                self.assertEqual(batches[2:], [[1]])
            self.assertEqual(face_groups.albums(settings), {1: ("A", files[:2] + files[3:])})
            with patch.object(avatar_features, "load_detections") as load:
                classify()
                load.assert_not_called()

    def test_face_merge_is_atomic_and_scoped_to_one_model(self):
        import sqlite3
        from contextlib import closing
        from crustel.analysis import face_groups as fg
        from crustel.core.config_manager import LauncherSettings

        with TemporaryDirectory() as folder:
            root = Path(folder)
            settings = LauncherSettings(folder, folder, "test.npz")
            with closing(sqlite3.connect(fg.database(root))) as db:
                fg.schema(db)
                with db:
                    db.executemany("INSERT INTO members VALUES (?,?,?,?,?)",
                                   [(model, str(i), 1, 2, i) for model in (settings.tag_model, "other")
                                    for i in (1, 2, 3)])
                    db.execute("INSERT INTO names VALUES (2, 'other name')")
                with self.assertRaises(ValueError):
                    fg.merge(settings, [1, 2, 99], 1)
                self.assertEqual(set(fg.memberships(db, settings.tag_model).values()), {1, 2, 3})
                undo = fg.merge(settings, [1, 2, 3], 1)
                self.assertEqual(set(fg.memberships(db, settings.tag_model).values()), {1})
                self.assertEqual(set(fg.memberships(db, "other").values()), {1, 2, 3})
                self.assertEqual(db.execute("SELECT name FROM names WHERE group_id=2").fetchone(), ("other name",))
                fg.undo_merge(settings, undo)
                self.assertEqual(set(fg.memberships(db, settings.tag_model).values()), {1, 2, 3})
                first = fg.merge(settings, [1, 2], 1)
                last = fg.merge(settings, [1, 3], 1)
                with self.assertRaises(ValueError):
                    fg.undo_merge(settings, first)
                self.assertEqual(set(fg.memberships(db, settings.tag_model).values()), {1})
                fg.undo_merge(settings, last)
                self.assertEqual(set(fg.memberships(db, settings.tag_model).values()), {1, 3})

    def test_multiple_faces_preserve_legacy_names_and_individual_ids(self):
        import sqlite3
        from contextlib import closing
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.core.config_manager import LauncherSettings

        with TemporaryDirectory() as folder:
            root = Path(folder)
            settings = LauncherSettings(folder, folder, "tags.npz")
            files = [root / f"{i}.png" for i in range(3)]
            for path in files:
                Image.new("RGB", (100, 50)).save(path)
            np.savez(settings.db_path(), files=list(map(str, files)))
            model = settings.tag_model
            key = dict(fg.image_keys(files, [root]))[0]
            with closing(sqlite3.connect(fg.database(root))) as db, db:
                db.execute("CREATE TABLE members(model,path,size,stamp,group_id,PRIMARY KEY(model,path))")
                db.execute("CREATE TABLE names(group_id INTEGER PRIMARY KEY,name TEXT)")
                db.execute("INSERT INTO members VALUES (?,?,?,?,42)", (model, *key))
                db.execute("INSERT INTO names VALUES (42,'A')")
            self.assertEqual(fg.albums(settings), {42: ("A", files[:1])})
            a = av.Detection((0, 0, 20, 20), .9, np.array([1, 0]))
            b = av.Detection((30, 0, 50, 20), .8, np.array([0, 1]))
            c = av.Detection((60, 0, 80, 20), .7, np.array([1, 0]))
            with patch.object(av, "make_encoder", return_value=(4, lambda *_: [[a,b,c], [b], []])):
                fg.classify(files, root, model, [root])
            groups = fg.albums(settings)
            self.assertEqual(groups[42], ("A", files[:1]))
            faces = groups.faces[files[0]]
            self.assertEqual([f.group for f in faces], [42,43,42])
            self.assertEqual(len({f.id for f in faces}), 3)
            self.assertEqual(len({f.image_id for f in faces}), 1)
            self.assertEqual(groups[43][1], files[:2])
            self.assertEqual(groups.faces[files[2]], [])
            with closing(sqlite3.connect(fg.database(root))) as db:
                self.assertEqual(db.execute("SELECT face_count FROM images ORDER BY id").fetchall(),
                                 [(3,), (1,), (0,)])
            fg.classify(files[::-1], root, model, [root])
            self.assertEqual(fg.albums(settings).faces, groups.faces)
            index, valid = av.load_avatars(files, root, model)
            self.assertEqual(valid.tolist(), [True, True, False])
            self.assertAlmostEqual(index.similarities(1)[0], 1.0)

    def test_avatar_cache_and_search(self):
        from crustel.analysis import avatar_features
        from crustel.core.config_manager import DEFAULT_TAG_MODEL
        from crustel.core.library_cache import prune_library
        from crustel.core.i18n_manager import t

        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = [root / f"{i}.png" for i in range(3)]
            for path in files:
                Image.new("RGB", (16, 16)).save(path)
            db = root / "tags.npz"
            np.savez(db, files=list(map(str, files)), X=[[1, 0], [0, 1], [1, 0]],
                     tag_names=["blue_eyes", "red_hair"])
            index = search.SearchIndex(db, root / "visual.npz")
            log = io.StringIO()
            with patch.object(avatar_features, "make_encoder") as factory, redirect_stdout(log):
                factory.return_value = (4, lambda images, pool: [
                    [] if v is None else [avatar_features.Detection((0, 0, 12, 12), .9, v)] for v in vectors])
                vectors = [np.array([1, 0]), np.array([1, 0]), None]
                index.search(str(files[0]), .2, 3, "avatar")
                self.assertIn(str(files[1]), log.getvalue())
                self.assertNotIn(str(files[2]), log.getvalue())
                self.assertIsNone(index.visual)
                index.search(str(files[2]), .2, 3, "avatar")
                self.assertIn(t("worker.avatar_fallback"), log.getvalue())
                _, valid = avatar_features.load_avatars(files, root, DEFAULT_TAG_MODEL)
                self.assertEqual(valid.tolist(), [True, True, False])
                factory.assert_called_once()
                files[0].unlink()
                prune_library(db, [root], files[1:])
                import sqlite3
                from contextlib import closing
                with closing(sqlite3.connect(root / "avatar_features.sqlite3")) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM avatar_features").fetchone()[0], 2)
                vectors = [np.array([0, 1])]
                Image.new("RGB", (80, 80)).save(files[2])
                _, valid = avatar_features.load_avatars(files, root, DEFAULT_TAG_MODEL)
                self.assertEqual(valid.tolist(), [False, True, True])

    def test_visual_rebuild_keeps_online_only_features(self):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "visual.npz"
            files = [Path(folder) / name for name in ("cached.png", "new.png")]
            for path in files:
                path.touch()
            np.savez(db, files=[str(files[0])], V=np.ones((1, search.VISUAL_DIM)))
            with patch.object(search, "is_local_file", return_value=False):
                _, valid = search.load_or_build_visual_db(files, db, None, rebuild=True)
            self.assertEqual(valid.tolist(), [True, False])

    def test_preset_ranking_uses_feature_groups(self):
        files = list(map(Path, "abc"))
        features = np.zeros((3, search.VISUAL_DIM), dtype=np.float32)
        features[0, [0, 24]] = 1
        features[1, [0, 25]] = 1
        features[2, [1, 24]] = 1
        features = search.l2_normalize_np(features)
        before = features.copy()
        for preset, expected in (("color", files[1]), ("composition", files[2])):
            results = search.search_hybrid(0, features, features, np.ones(3, bool), files,
                                           alpha=0, preset=preset)
            self.assertEqual(results[0][-1], expected)
        for columns, expected in (([0, 1], files[1]), ([24, 25], files[2])):
            results = search.search_hybrid(0, features, None, None, files, tag_columns=columns)
            self.assertEqual(results[0][-1], expected)
        np.testing.assert_array_equal(features, before)

    def test_unindexed_query_skips_feature_extraction(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "tags.npz"
            (root / "new").mkdir()
            known, unknown = root / "a.png", root / "new" / "a.png"
            known.touch()
            unknown.touch()
            np.savez(db, files=[str(known)], X=np.array([[1., 0.]], dtype=np.float32))
            index = search.SearchIndex(db, root / "visual.npz")
            with patch.object(search, "load_or_build_visual_db") as visual, \
                    patch("crustel.analysis.avatar_features.load_avatars") as avatar:
                index.search(str(unknown), .5, 1)
                index.search(str(unknown), .5, 1, "avatar")
                visual.assert_not_called()
                avatar.assert_not_called()

    def test_face_worker_does_not_launch_search_index(self):
        from crustel.core import app_logic
        from crustel.core.config_manager import LauncherSettings
        with TemporaryDirectory() as folder:
            settings = LauncherSettings(folder, folder, "tags.npz")
            with patch.object(app_logic, "_get_worker_command", wraps=app_logic._get_worker_command) as command:
                self.assertTrue(app_logic.run_face_groups(settings, lambda _: None, Event()))
                command.assert_called_once()
                self.assertEqual(command.call_args.args[0], "face_groups")
                self.assertTrue((Path(folder) / "face_groups.sqlite3").is_file())

    def test_worker_reuse_reload_cancel_and_restart(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = [root / f"写真 {i}.png" for i in range(3)]
            for path in files:
                path.touch()
            db = root / "tags.npz"
            vis = root / "visual_features.npz"
            session = SimilaritySession()
            cancel = Event()
            lines = []

            def save(path, key, rows):
                tmp = root / "new.npz"
                np.savez(tmp, files=list(map(str, files)), **{key: rows})
                tmp.replace(path)

            def query(alpha="1", report=None):
                lines.clear()
                result = run_similar_search_process(
                    str(files[0]), str(db), alpha, "1", root,
                    report or (lambda line, *_: lines.append(line)), session=session, cancel_event=cancel)
                return None if result is None else result[0][0][1]

            try:
                rows = np.array([[1, 0], [1, 0], [0, 1]], dtype=np.float32)
                save(db, "X", rows)
                self.assertEqual(query(), files[1])
                proc = session.proc
                self.assertEqual(query(), files[1])
                self.assertIs(session.proc, proc)
                self.assertFalse(any(str(db) in line for line in lines))
                save(db, "X", rows[[0, 2, 1]])
                self.assertEqual(query(), files[2])
                visual = np.pad(rows, ((0, 0), (0, search.VISUAL_DIM - 2)))
                save(vis, "V", visual)
                self.assertEqual(query("0"), files[1])
                save(vis, "V", visual[[0, 2, 1]])
                self.assertEqual(query("0"), files[2])
                files[2].unlink()
                self.assertEqual(query("0"), files[1])
                self.assertIs(session.proc, proc)
                self.assertIsNone(query(report=lambda *_: cancel.set()))
                self.assertIsNotNone(proc.poll())
                cancel.clear()
                self.assertEqual(query(), files[1])
                self.assertIsNot(session.proc, proc)
            finally:
                session.close()

    def test_scores_and_missing_visual_fallback(self):
        files = list(map(Path, "abcd"))
        tags = np.array([[1, 0], [0, 1], [.8, .6], [.6, .8]], dtype=np.float32)
        visual = np.array([[1, 0], [1, 0], [0, 1], [0, 0]], dtype=np.float32)
        mask = np.array([True, True, True, False])
        results = search.search_hybrid(0, tags, visual, mask, files, alpha=.25)
        self.assertEqual([r[-1] for r in results], [files[1], files[3], files[2]])
        np.testing.assert_allclose([r[0] for r in results], [.75, .6, .2])
        mask[0] = False
        results = search.search_hybrid(0, tags, visual, mask, files, top_k=1)
        self.assertEqual(results[0][-1], files[2])

    def test_cached_search_and_tag_only_skip_torch(self):
        with TemporaryDirectory() as folder, patch.dict("os.environ", CRUSTEL_LIVE_TAGS=""):
            root = Path(folder)
            files = [str(root / name) for name in ("a.png", "b.png")]
            for name in files:
                Image.new("RGB", (64, 64), "blue").save(name)
            db, vis = root / "tags.npz", root / "visual.npz"
            np.savez(db, files=files, X=np.eye(2, dtype=np.float16))
            args = ["search", files[0], "--db", str(db), "--vis-db", str(vis)]
            with patch.dict("sys.modules", torch=None), patch("sys.argv", args + ["--alpha", "1"]), redirect_stdout(io.StringIO()):
                search.main()
                self.assertFalse(vis.exists())
            with patch("sys.argv", args), redirect_stdout(io.StringIO()):
                search.main()
            self.assertTrue(vis.exists())
            with patch.dict("sys.modules", torch=None), patch("sys.argv", args), redirect_stdout(io.StringIO()) as output:
                search.main()
            self.assertIn(files[1], output.getvalue())
            self.assertIn("[0.3500", output.getvalue())
