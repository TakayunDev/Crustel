# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

import numpy as np
from PIL import Image

from crustel.analysis import avatar_features as av, face_detector as fd, face_groups as fg


def varint(value):
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def field(number, payload):
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def tensor(name, dims, values, packed_floats=False):
    body = field(1, b"".join(varint(d) for d in dims))
    body += varint(2 << 3) + varint(1)
    raw = np.asarray(values, dtype="<f4").tobytes()
    body += field(4 if packed_floats else 9, raw)
    body += field(8, name.encode())
    return body


class FaceDetectorTests(TestCase):
    def test_prepare_letterboxes_without_upscaling(self):
        pixels, scale = fd.prepare(Image.new("RGB", (3840, 2160)))
        self.assertEqual(pixels.shape, (3, 576, 1024))
        self.assertAlmostEqual(scale, 1024 / 3840)
        pixels, scale = fd.prepare(Image.new("RGB", (2160, 3840)))
        self.assertEqual(pixels.shape, (3, 1024, 576))
        pixels, scale = fd.prepare(Image.new("RGB", (800, 600)))
        self.assertEqual(pixels.shape, (3, 608, 800))
        self.assertEqual(scale, 1.0)

    def test_decode_threshold_nms_limit_and_clipping(self):
        # cx, cy, w, h, score in canvas coordinates at scale 0.5.
        columns = [
            (100, 100, 40, 40, 0.9),    # kept
            (102, 101, 40, 40, 0.8),    # duplicate, suppressed
            (300, 100, 40, 40, 0.2),    # below threshold
            (470, 100, 40, 40, 0.7),    # kept, clipped at right edge below
            (900, 100, 40, 40, 0.95),   # center outside the image
            (200, 300, 4, 40, 0.95),    # exactly 8px wide in image space, kept
        ]
        output = np.array(columns, dtype=np.float32).T
        result = fd.decode(output, 0.5, 960, 800)
        self.assertEqual([round(score, 2) for _, score in result], [0.95, 0.9, 0.7])
        self.assertEqual(result[1][0], (160, 160, 240, 240))
        self.assertEqual(result[2][0], (900, 160, 960, 240))
        many = np.array([(50 + 60 * i, 50, 20, 20, 0.9) for i in range(12)],
                        dtype=np.float32).T
        self.assertEqual(len(fd.decode(many, 1.0, 1000, 200)), fd.MAX_FACES)
        self.assertEqual(fd.decode(np.empty((5, 0)), 1.0, 100, 100), [])

    def test_expand_is_square_and_clamped(self):
        self.assertEqual(fd.expand((100, 100, 200, 190), 1000, 800, 2.0), (50, 45, 250, 245))
        box = fd.expand((0, 0, 50, 50), 120, 90, 2.0, 0.1)
        self.assertEqual(box, (0, 0, 90, 90))
        box = fd.expand((370, 200, 390, 220), 400, 300, 1.35, 0.06)
        self.assertEqual(box[2] - box[0], box[3] - box[1])
        self.assertLessEqual(box[2], 400)

    def test_initializers_reads_raw_and_packed_floats(self):
        graph = b"".join([
            field(5, tensor("model.0.conv.weight", [2, 2], [1, 2, 3, 4])),
            field(5, tensor("model.0.conv.bias", [2], [5, 6], packed_floats=True)),
            field(5, tensor("onnx::Split_1", [1], [7])),
        ])
        weights = fd.initializers(field(7, graph))
        self.assertEqual(sorted(weights), ["model.0.conv.bias", "model.0.conv.weight"])
        np.testing.assert_array_equal(weights["model.0.conv.weight"],
                                      [[1, 2], [3, 4]])
        with self.assertRaises(ValueError):
            fd.initializers(field(7, field(5, tensor("model.x", [3], [1, 2]))))
        with self.assertRaises(ValueError):
            fd.initializers(b"")

    @skipUnless(__import__("importlib.util", fromlist=["util"]).find_spec("torch"),
                "torch is not installed")
    def test_net_output_shape_and_weight_names(self):
        import torch

        net = fd._net(16)
        names = set(net.state_dict())
        self.assertIn("model.0.conv.weight", names)
        self.assertIn("model.22.dfl.conv.weight", names)
        self.assertEqual(len(names), 127)
        with torch.inference_mode():
            output = net(torch.zeros(2, 3, 64, 96))
        # strides 8/16/32 over 64x96 -> 96 + 24 + 6 anchors
        self.assertEqual(output.shape, (2, 5, 126))


class InheritanceTests(TestCase):
    def test_shifted_detector_box_inherits_old_group(self):
        # The reported 4K case: old ~900px estimate vs the detected face.
        prior = [((2323, 0, 3223, 900), 7)]
        self.assertEqual(fg.match_prior(prior, [(2184, 582, 2470, 868)]), [7])

    def test_matching_is_one_to_one_and_nearest(self):
        prior = [((0, 0, 100, 100), 1), ((300, 0, 400, 100), 2)]
        boxes = [(310, 10, 390, 90), (10, 10, 90, 90), (15, 15, 85, 85)]
        self.assertEqual(fg.match_prior(prior, boxes), [2, 1, None])

    def test_far_face_does_not_inherit(self):
        prior = [((0, 0, 100, 100), 1)]
        self.assertEqual(fg.match_prior(prior, [(800, 600, 900, 700)]), [None])
        self.assertEqual(fg.match_prior([], [(0, 0, 10, 10)]), [None])


class ClassifyMigrationTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = []
        for name in ("a.png", "b.png"):
            path = self.root / name
            Image.new("RGB", (320, 240), (10, 20, 30)).save(path)
            self.files.append(path)
        self.settings = SimpleNamespace(
            tag_model="model", image_roots=(self.root,),
            cache_path=lambda: self.root,
            db_path=lambda: str(self.root / "image_features.npz"))

    def classify(self, rows, **kwargs):
        class Pool(ThreadPoolExecutor):
            # Executor.map(buffersize=...) needs Python 3.14+; Crustel
            # targets 3.15, but keep this test runnable on older Pythons.
            def map(self, fn, *iterables, timeout=None, chunksize=1, buffersize=None):
                return super().map(fn, *iterables, timeout=timeout, chunksize=chunksize)

        with patch.object(av, "make_encoder",
                          return_value=(4, lambda images, pool: rows)), \
                patch.object(av, "ThreadPoolExecutor", Pool):
            fg.classify(self.files, self.root, "model", (self.root,), **kwargs)

    def test_two_stage_assignment_holds_ambiguous_looks_and_reuses_unsorted(self):
        from crustel.analysis import avatar_matching as m
        a = av.Detection((0, 0, 60, 60), .9, np.array([1., 0.]))
        b = av.Detection((80, 0, 140, 60), .9, np.array([.62, .785]))
        near = av.Detection((160, 0, 220, 60), .9, np.array([.9, .436]))
        self.classify([[a], [b]])
        fg.rename_groups(self.settings, [1, 2], "Raf")
        for g, alias in enumerate(("Red", "Blue"), 1):
            fg.rename_avatar(self.settings, g, alias)
        for i in range(2):
            path = self.root / f"more{i}.png"
            Image.new("RGB", (320, 240)).save(path)
            self.files.append(path)
            self.classify([[a, near]])
            albums = fg.albums(self.settings)
            first, second = albums.faces[path]
            self.assertEqual(first.group, 1)
            self.assertEqual(second.group, 3)
            self.assertTrue(m.unsorted(albums.avatar_names[3]))
            self.assertEqual(albums[3][0], "Raf")
        with closing(sqlite3.connect(fg.database(self.root))) as db:
            self.assertEqual(fg._trust(db)[first.id], -1)
        fg.move_face(self.settings, second, 2)
        with closing(sqlite3.connect(fg.database(self.root))) as db:
            self.assertEqual(fg._trust(db)[second.id], 1)
        self.assertEqual(m.identify({1: "A", 2: "B"}, {1: .97, 2: .96}, {1: .97, 2: .7}), (None, None))

    def test_outfit_is_optional_and_only_breaks_ties_within_a_person(self):
        from crustel.analysis import avatar_matching as m
        from io import BytesIO
        box = (100, 30, 160, 90)
        red = av.outfit_descriptor(Image.new("RGB", (300, 240), "red"), box, [])
        blue = av.outfit_descriptor(Image.new("RGB", (300, 240), "blue"), box, [])
        self.assertIsNone(av.outfit_descriptor(Image.new("RGB", (300, 91)), box, []))
        self.assertIsNone(av.outfit_descriptor(Image.new("RGB", (300, 240)), box, [(100, 100, 160, 160)]))
        vector = np.array([1., 0.])
        face = av.Detection(box, .9, vector, red)
        np.testing.assert_allclose(av.unpack(av.pack([face]))[0].outfit, red, atol=.001)
        legacy = BytesIO()
        np.save(legacy, np.array([face[:3]], dtype=[("box","i4",4),("score","f4"),("vector","f2",2)]))
        self.assertIsNone(av.unpack(legacy.getvalue())[0].outfit)
        examples = [m.Example(1, vector, red), m.Example(2, vector, blue)]
        raw, scores = next(m.rank(examples, [m.Example(0, vector, blue)]))
        self.assertEqual(m.identify({1:"A", 2:"A"}, raw, raw), ("a", None))
        self.assertEqual(m.identify({1:"A", 2:"A"}, raw, scores), ("a", 2))
        self.assertEqual(m.identify({1:"A", 2:"B"}, raw, scores), (None, None))
        refs = [m.Example(1, vector, trust=-1), m.Example(2, vector, trust=1)]
        raw, scores = next(m.rank(refs, [m.Example(0, vector)]))
        self.assertEqual(m.identify({1:"A", 2:"A"}, raw, scores), ("a", 2))

    def test_split_avatar_preserves_name_pin_and_detection_ids(self):
        a = av.Detection((0, 0, 60, 60), .8, np.array([1., 0.]))
        b = av.Detection((80, 0, 140, 60), .9, np.array([0., 1.]))
        self.classify([[a, b], [b]])
        fg.merge(self.settings, [1, 2], 1)
        fg.rename(self.settings, 1, "Mina")
        original = fg.albums(self.settings)
        first, second = original.faces[self.files[0]]
        last = original.faces[self.files[1]][0]
        fg.pin_face(self.settings, 1, second.id)
        with self.assertRaises(ValueError):
            fg.split_avatar(self.settings, original, 1, {first.id, second.id, last.id})
        target = fg.split_avatar(self.settings, original, 1, {second.id, last.id})
        saved = fg.albums(self.settings)
        self.assertEqual(saved[1], ("Mina", self.files[:1]))
        self.assertEqual(saved[target], ("Mina", self.files))
        self.assertEqual(saved.faces[self.files[0]], [first, second._replace(group=target)])
        self.assertEqual(saved.pins, {target: second.id})
        with self.assertRaises(ValueError):
            fg.split_avatar(self.settings, original, 1, {first.id, last.id})
        self.assertEqual(fg.albums(self.settings).faces, saved.faces)

    def test_avatar_labels_survive_person_rename_merge_and_undo(self):
        a = av.Detection((0, 0, 60, 60), .8, np.array([1., 0.]))
        b = av.Detection((80, 0, 140, 60), .9, np.array([0., 1.]))
        self.classify([[a, b], [a]])
        fg.rename_avatar(self.settings, 1, " Sky ")
        fg.rename_avatar(self.settings, 2, "Snow")
        fg.rename_groups(self.settings, [1, 2], "Raf")
        albums = fg.albums(self.settings)
        self.assertEqual(albums.avatar_names, {1: "Sky", 2: "Snow"})
        undo = fg.merge(self.settings, [1, 2], 2)
        albums.combine([1, 2], 2)
        self.assertEqual(albums.avatar_names, {2: "Snow"})
        self.assertEqual(fg.albums(self.settings).avatar_names, albums.avatar_names)
        fg.undo_merge(self.settings, undo)
        restored = fg.albums(self.settings)
        self.assertEqual(restored.avatar_names, {1: "Sky", 2: "Snow"})
        split = fg.distribute_faces(self.settings, restored, 1, [{restored.faces[self.files[1]][0].id}])
        self.assertNotIn(split.targets[0], fg.albums(self.settings).avatar_names)
        fg.rename_avatar(self.settings, split.targets[0], "Sun")
        redo = fg.undo_distribution(self.settings, split, capture_redo=True)
        fg.redo_avatar_edit(self.settings, split, redo)
        self.assertEqual(fg.albums(self.settings).avatar_names[split.targets[0]], "Sun")
        redo = fg.undo_distribution(self.settings, split, capture_redo=True)
        fg.rename_avatar(self.settings, 1, "Changed")
        with self.assertRaises(ValueError):
            fg.redo_avatar_edit(self.settings, split, redo)
        self.assertEqual(fg.albums(self.settings).avatar_names[1], "Changed")
        fg.rename_avatar(self.settings, 1, "")
        self.assertEqual(fg.albums(self.settings).avatar_names, {2: "Snow"})
        fg.delete_faces(self.settings, 2)
        self.assertFalse(fg.albums(self.settings).avatar_names)

    def test_avatar_move_respects_existing_pin_and_rejects_stale_undo(self):
        a = av.Detection((0, 0, 60, 60), .8, np.array([1., 0.]))
        b = av.Detection((80, 0, 140, 60), .9, np.array([0., 1.]))
        self.classify([[a, b], [a]])
        fg.rename_groups(self.settings, [1, 2], "Raf")
        albums = fg.albums(self.settings)
        first, second = albums.faces[self.files[0]]
        fg.pin_face(self.settings, 1, first.id)
        fg.pin_face(self.settings, 2, second.id)
        undo = fg.distribute_faces(self.settings, albums, 1, [{first.id}], 2)
        moved = fg.albums(self.settings)
        self.assertEqual(moved.faces[self.files[0]], [first._replace(group=2), second])
        self.assertEqual(moved.pins, {2: second.id})
        fg.rename(self.settings, 2, "Kai")
        with self.assertRaises(ValueError):
            fg.undo_distribution(self.settings, undo)
        fg.rename(self.settings, 2, "Raf")
        fg.undo_distribution(self.settings, undo)
        restored = fg.albums(self.settings)
        self.assertEqual(restored.faces, albums.faces)
        self.assertEqual(restored.pins, {1: first.id, 2: second.id})

    def test_cached_face_overlap_requires_unique_match_in_both_directions(self):
        a = fg.Face(1, 1, (0, 0, 100, 100), .8, 1)
        b = fg.Face(2, 1, (6, 6, 106, 106), .9, 2)
        near = av.Detection((1, 1, 99, 99), .8, np.array([1., 0.]))
        exact = near._replace(box=a.box)
        far = near._replace(box=(50, 0, 150, 100))
        match = fg.match_cached_faces
        self.assertEqual(list(match([a], [near])), [(a, near)])
        self.assertEqual(list(match([a, b], [near])), [])
        self.assertEqual(list(match([a], [near, near._replace(box=(2, 2, 98, 98))])), [])
        self.assertEqual(list(match([a, b], [near, exact])), [(a, exact)])
        self.assertEqual(list(match([a], [far])), [])

    def test_rescan_updates_matched_boxes_without_changing_face_ids(self):
        a = av.Detection((0, 0, 60, 60), .8, np.array([1., 0.]))
        b = av.Detection((80, 0, 140, 60), .9, np.array([0., 1.]))
        self.classify([[a, b], [a]])
        path = self.files[0]
        removed, kept = fg.albums(self.settings).faces[path]
        fg.delete_faces(self.settings, removed.group, removed)
        shifted = b._replace(box=(81, 1, 139, 59))
        self.classify([[shifted, a]])
        albums = fg.albums(self.settings)
        self.assertEqual(albums.faces[path][0], kept._replace(box=shifted.box))
        albums.faces[path][0] = kept
        self.assertIn(kept.id, fg.avatar_scores(self.settings, albums, kept.group, kept.id))

    def test_deleted_detection_is_eligible_again_and_survivors_keep_ids(self):
        a = av.Detection((0, 0, 60, 60), .8, np.array([1., 0., 0.]))
        b = av.Detection((80, 0, 140, 60), .9, np.array([0., 1., 0.]))
        c = av.Detection((180, 0, 240, 60), .7, np.array([0., 0., 1.]))
        self.classify([[a, b], [a]])
        path = self.files[0]
        removed, kept = fg.albums(self.settings).faces[path]
        fg.rename(self.settings, kept.group, "Mina")
        fg.delete_faces(self.settings, removed.group, removed)
        self.assertEqual(fg.albums(self.settings).faces[path], [kept])
        with patch.object(av, "decode", return_value=(None, None)):
            self.classify([])
        self.assertEqual(fg.albums(self.settings).faces[path], [kept])
        # Only the modified image is re-encoded. A missed face must survive.
        self.classify([[c, a]])
        groups = fg.albums(self.settings)
        self.assertEqual(groups[kept.group][0], "Mina")
        again = groups.faces[path]
        self.assertEqual(again[0], kept)
        self.assertEqual([f.box for f in again], [b.box, c.box, a.box])
        self.assertNotEqual(again[2].id, removed.id)
        self.assertEqual(again[2].group, removed.group)
        with patch.object(av, "make_encoder", side_effect=AssertionError("duplicate scan")):
            fg.classify(self.files, self.root, "model", (self.root,))
        self.classify([[a, b, c], [a]], rebuild=True)
        self.assertEqual(fg.albums(self.settings).faces[path], again)
        fg.delete_faces(self.settings, removed.group)
        saved = fg.albums(self.settings)
        self.assertNotIn(removed.group, saved)
        self.assertEqual(saved.faces[path], again[:2])
        self.assertEqual(saved.faces[self.files[1]], [])
        with closing(sqlite3.connect(fg.database(self.root))) as db:
            self.assertEqual(db.execute("SELECT face_count FROM images ORDER BY id").fetchall(), [(2,), (0,)])
        self.classify([[b, a], [a]])
        redetected = fg.albums(self.settings)
        self.assertEqual(redetected.faces[path][0], kept)
        self.assertEqual(len(redetected.faces[self.files[1]]), 1)

    def test_suggested_merges_use_cached_faces_and_undo_as_one_batch(self):
        def detection(i, vector):
            return av.Detection((i*45, 0, i*45+40, 40), .9, np.array(vector))

        a, b = [1., 0., 0.], [0., 1., 0.]
        self.classify([[detection(0, a), detection(1, b)],
                       [detection(0, a), detection(1, b), detection(2, [.81, 0., .586]),
                        detection(3, a), detection(4, b), detection(5, a)]])
        with closing(sqlite3.connect(fg.database(self.root))) as db, db:
            for ordinal, group in enumerate([3, 4, 5, 6, 6, 7]):
                db.execute("UPDATE faces SET group_id=? WHERE image_id=2 AND ordinal=?", (group, ordinal))
        fg.rename(self.settings, 1, "A")
        fg.rename(self.settings, 2, "B")
        original = fg.albums(self.settings)
        fg.pin_face(self.settings, 1, original.faces[self.files[0]][0].id)
        fg.pin_face(self.settings, 7, original.faces[self.files[1]][5].id)
        original = fg.albums(self.settings)
        with patch.object(av, "make_encoder", side_effect=AssertionError("unexpected inference")):
            candidates = fg.suggest_merges(self.settings, original)
        self.assertEqual({(c.source, c.target) for c in candidates if c.automatic}, {(3, 1), (4, 2)})
        self.assertEqual({c.source for c in candidates if not c.automatic}, {5, 7})
        self.assertEqual(fg.albums(self.settings), original)
        fg.set_decision(self.settings, original, (3, 1), "different")
        fg.set_decision(self.settings, original, (4, 2), "hold")
        reloaded = fg.albums(self.settings)
        self.assertEqual(reloaded.decisions, {(3, 1): "different", (4, 2): "hold"})
        self.assertEqual({c.source for c in fg.suggest_merges(self.settings, reloaded)}, {4, 5, 7})
        fg.set_decision(self.settings, original, (3, 1), None)
        self.assertEqual(fg.suggest_merges(self.settings, fg.albums(self.settings)), candidates)
        # Two equally close named groups must not trigger an automatic merge.
        cached = list(fg._cached_faces(self.settings, original))
        with patch.object(fg, "_cached_faces", return_value=[
                (f, np.array(a) if f.group == 2 else v) for f, v in cached]):
            tied = fg.suggest_merges(self.settings, original)
        self.assertFalse(any(c.automatic for c in tied))
        with patch.object(fg, "_cached_faces", return_value=[
                (f, v) for f, v in cached if f.group != 3]):
            incomplete = fg.suggest_merges(self.settings, original)
        self.assertNotIn(3, [c.source for c in incomplete])
        fg.rename(self.settings, 4, "New name")
        with self.assertRaises(ValueError):
            fg.merge_suggestions(self.settings, original, candidates)
        self.assertIn(3, fg.albums(self.settings))
        fg.rename(self.settings, 4, "")
        undo = fg.merge_suggestions(self.settings, original, candidates)
        merged = fg.albums(self.settings)
        self.assertEqual(set(merged), {1, 2, 5, 6, 7})
        self.assertEqual(merged.pins, original.pins)
        self.assertEqual([f.group for f in merged.faces[self.files[1]]], [1, 2, 5, 6, 6, 7])
        fg.undo_merge(self.settings, undo)
        restored = fg.albums(self.settings)
        self.assertEqual(restored, original)
        self.assertEqual(restored.faces, original.faces)
        self.assertEqual(restored.pins, original.pins)
        pinned = [c for c in candidates if c.source == 7]
        undo = fg.merge_suggestions(self.settings, restored, pinned, include_review=True)
        self.assertNotIn(7, fg.albums(self.settings))
        self.assertEqual(fg.albums(self.settings).pins, {1: original.pins[1]})
        fg.undo_merge(self.settings, undo)
        self.assertEqual(fg.albums(self.settings).pins, original.pins)

    def test_plain_analysis_migrates_boxes_and_keeps_names(self):
        old = av.Detection((0, 0, 300, 240), 0.5, np.array([1.0, 0.0]))
        self.classify([[old], [old]])
        fg.rename(self.settings, 1, "Mina")
        # Simulate a database written by the old detector: no version row.
        with closing(sqlite3.connect(self.root / "face_groups.sqlite3")) as db, db:
            db.execute("DELETE FROM meta")
        with closing(sqlite3.connect(self.root / "avatar_features.sqlite3")) as db, db:
            db.execute("UPDATE avatar_features SET model='v2:model'")
        new = av.Detection((120, 60, 200, 140), 0.8, np.array([1.0, 0.0]))
        # No rebuild flag: the stale version alone must trigger the update.
        self.classify([[new], [new]])
        albums = fg.albums(self.settings)
        self.assertEqual(albums, {1: ("Mina", self.files)})
        self.assertEqual([face.box for face in albums.faces[self.files[0]]],
                         [(120, 60, 200, 140)])
        # A second plain run is a no-op and must not re-encode.
        with patch.object(av, "make_encoder",
                          side_effect=AssertionError("unexpected inference")):
            fg.classify(self.files, self.root, "model", (self.root,))

    def test_cache_version_names_the_detector(self):
        self.assertIn(fd.FILENAME, av.cache_version("model"))
        self.assertNotEqual(av.cache_version("model"), "v2:model")
        with patch.dict("os.environ", CRUSTEL_FACE_DETECTOR="face_detect_v1.4_n/model.onnx"):
            self.assertIn("1.4_n", av.cache_version("model"))
            self.assertNotEqual(av.cache_version("model"), av.cache_version("model", fd.FILENAME))

    def test_group_vectors_fall_back_to_v2_rows(self):
        path = self.files[0]
        stat = path.stat()
        box = (10, 10, 60, 60)
        albums = fg.Albums()
        albums.faces[path] = [fg.Face(1, 1, box, 0.9, 7)]
        albums.stamps[path] = (stat.st_mtime_ns, stat.st_size)
        blob = av.pack([av.Detection(box, 0.9, np.array([3.0, 4.0]))])
        with closing(sqlite3.connect(self.root / "avatar_features.sqlite3")) as db, db:
            db.execute("CREATE TABLE avatar_features "
                       "(model TEXT, path TEXT, stamp INTEGER, size INTEGER, vector BLOB)")
            db.execute("INSERT INTO avatar_features VALUES (?,?,?,?,?)",
                       ("v2:model", str(path), stat.st_mtime_ns, stat.st_size, blob))
        vectors = fg.group_vectors(self.settings, albums)
        np.testing.assert_allclose(vectors[7], [3.0, 4.0], rtol=1e-3)
