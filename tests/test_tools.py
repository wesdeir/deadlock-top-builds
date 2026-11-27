"""Offline tests for the feed rules, the layout injection and the VPK packer:  python -m unittest discover tests"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("feed", "mod", "scripts"):
    sys.path.insert(0, str(ROOT / sub))

import make_feed  # noqa: E402
import make_layout  # noqa: E402
import pack_vpk  # noqa: E402

NOW = int(time.time())


class Records:
    def __init__(self, records):
        self.records = records

    def record(self, i):
        return self.records.get(i)


def row(i, players=20):
    return {"hero_build_id": i, "players": players, "matches": 40, "wins": 21}


class FeedRules(unittest.TestCase):
    def test_drops_missing_stale_and_wrong_hero_builds(self):
        good = {"hero_id": 58, "last_updated_timestamp": NOW, "name": "ok", "author_account_id": 1}
        records = Records({1: good, 2: {**good, "last_updated_timestamp": 0}, 3: {**good, "hero_id": 10}})
        got = make_feed.pick(58, [row(1), row(2), row(3), row(4)], records, NOW - 86400)
        self.assertEqual([b["id"] for b in got], [1])
        self.assertEqual(got[0]["wr"], 52.5)

    def test_caps_the_list_and_skips_builds_already_chosen(self):
        good = {"hero_id": 58, "last_updated_timestamp": NOW, "name": "ok"}
        records = Records({i: good for i in range(100)})
        got = make_feed.pick(58, [row(i) for i in range(100)], records, 0, have={0})
        self.assertEqual(len(got), make_feed.MAX_PER_HERO - 1)
        self.assertNotIn(0, [b["id"] for b in got])

    def test_cleans_player_text(self):
        self.assertEqual(make_feed.clean("a\n\tb\u202e c", 20), "a b c")
        self.assertEqual(len(make_feed.clean("x" * 100, 10)), 10)
        self.assertEqual(make_feed.clean("\U0001d4daａ 中文", 20), "Ka 中文")

    def test_broken_run_keeps_old_data(self):
        files = {i: {"builds": []} for i in range(10)}
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                make_feed.write_feed({"ids": {}}, files, Path(d) / "data")
            self.assertFalse((Path(d) / "data").exists())


LAYOUT = """<root>
\t<styles>
\t\t<include src="s2r://panorama/styles/citadel_base_styles.vcss" />
\t</styles>
\t<CitadelHeroBuildsSelector>
\t\t<TextEntry id="SearchTextEntry" /><Panel id="RefreshButton" />
\t\t<Panel class="MainContainer"><Panel id="HeroBuildList" /><CitadelBuildDetails id="BuildDetails" /></Panel>
\t</CitadelHeroBuildsSelector>
</root>
"""


class Layout(unittest.TestCase):
    def test_adds_panel_script_and_style(self):
        out = make_layout.inject(LAYOUT)
        for needle in ("topbuilds.vcss", "topbuilds.vjs", 'id="TopBuilds"'):
            self.assertIn(needle, out)
        self.assertLess(out.index('id="TopBuilds"'), out.index('id="HeroBuildList"'))

    def test_refuses_a_changed_game_layout(self):
        for broken in (LAYOUT.replace("SearchTextEntry", "Other"), LAYOUT.replace("MainContainer", "Other"),
                       make_layout.inject(LAYOUT)):
            with self.assertRaises(ValueError):
                make_layout.inject(broken)


class Vpk(unittest.TestCase):
    def test_round_trip(self):
        files = {pack_vpk.OURS: b"abc", "panorama/layout/a.vxml_c": b"\0" * 100, "top.txt_c": b""}
        self.assertEqual(pack_vpk.unpack(pack_vpk.pack(files)), files)


if __name__ == "__main__":
    unittest.main()
