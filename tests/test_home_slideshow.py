# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json

from crustel.ui.home_slideshow import DEFAULTS, make_playlist, read_media_file


class SlideshowTests(TestCase):
    def test_themes_and_unique_mix(self):
        a,b,c,d = map(Path, ("a.png", "b.png", "c.png", "d.png"))
        today = date(2027, 1, 2)
        dates = {p: (day, "", "") for p, day in zip((a,b,c,d), (date(2026,1,2), date(2025,1,2), today, date(2026,12,1)))}
        recent = [c,d,a,b]
        fav = {"photo:"+str(a), "photo:"+str(d)}
        def picks(mode, **kw):
            return make_playlist(recent, dates, fav, today, {**DEFAULTS, "mode":mode, "shuffle":False}, **kw)
        self.assertEqual(picks("year"), [(a,"year")])
        self.assertEqual(picks("past_today"), [(a,"past_today"),(b,"past_today")])
        self.assertEqual(picks("recent"), [(c,"recent")])
        self.assertEqual(picks("favorites"), [(d,"favorites"),(a,"favorites")])
        self.assertEqual(picks("person",person={c}), [(c,"person")])
        self.assertEqual(picks("world",world={d}), [(d,"world")])
        self.assertEqual(picks("tags",tags={b}), [(b,"tags")])
        self.assertEqual(picks("person"), [])
        mixed = picks("mix")
        self.assertEqual({p for p,_ in mixed}, set(recent))
        self.assertEqual(len(mixed), len(recent))
        self.assertEqual(mixed[0], (a,"year"))

    def test_song_title_mood_matches(self):
        from crustel.analysis.title_mood import rank_photos
        a,b,c = map(Path, ("night.png", "beach.png", "snow.png"))
        photos = [a,b,c]
        index = {a.absolute(): {"moon": .9, "night_sky": .8}, b.absolute(): {"ocean": .9}, c.absolute(): {"snow": .9}}
        aliases = lambda tag: {"moon": ("月",), "ocean": ("海",)}.get(tag, ())
        self.assertEqual(rank_photos("月明かりの夢", photos, index, aliases, {}), [a])
        self.assertEqual(rank_photos("Summer in the Sea", photos, index, aliases, {}), [b])
        self.assertEqual(rank_photos("Winter", photos, index, aliases, {}), [c])
        candidates, estimated = rank_photos("Unmatched title", photos, index, aliases, {}, with_quality=True)
        self.assertTrue(estimated)
        self.assertTrue(candidates)
        self.assertEqual(rank_photos("Unknown", photos, {}, aliases, {}), photos)
        self.assertEqual(make_playlist(photos, {}, set(), date.today(), {**DEFAULTS, "mode":"song", "shuffle":False}, song=[b,a]), [(b,"song"),(a,"song")])

    def test_external_media_files(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)/"now.json"
            p.write_text(json.dumps({"title":"Song", "artist":"Artist", "playing":True}), encoding="utf-8")
            self.assertEqual(read_media_file(p)["title"], "Song")
            p.write_text(json.dumps({"title":"Song", "playing":False}), encoding="utf-8")
            self.assertEqual(read_media_file(p), {})
            p.write_text("Track\nArtist\nAlbum", encoding="utf-8")
            self.assertEqual(read_media_file(p)["album"], "Album")
