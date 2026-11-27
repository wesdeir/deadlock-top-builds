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
SITES = ({"bots.gg"}, {99: "bots.gg"})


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
        got = make_feed.pick(58, [row(1), row(2), row(3), row(4)], records, NOW - 86400, SITES)
        self.assertEqual([b["id"] for b in got], [1])
        self.assertEqual(got[0]["wr"], 52.5)
        self.assertIsNone(got[0]["site"])

    def test_caps_the_list_and_skips_builds_already_chosen(self):
        good = {"hero_id": 58, "last_updated_timestamp": NOW, "name": "ok"}
        records = Records({i: good for i in range(100)})
        first = make_feed.pick(58, [row(0)], records, 0, SITES)
        got = make_feed.pick(58, [row(i) for i in range(100)], records, 0, SITES, first)
        self.assertEqual(len(got), make_feed.MAX_PER_HERO - 1)
        self.assertNotIn(0, [b["id"] for b in got])

    def test_website_builds_do_not_take_player_slots(self):
        good = {"hero_id": 58, "last_updated_timestamp": NOW, "name": "ok", "author_account_id": 1}
        bot = {**good, "author_account_id": 99}
        records = Records({i: bot if i < 30 else good for i in range(100)})
        got = make_feed.pick(58, [row(i) for i in range(100)], records, 0, SITES)
        self.assertEqual(sum(not b["site"] for b in got), make_feed.MAX_PER_HERO)
        self.assertEqual(sum(b["site"] == "bots.gg" for b in got), make_feed.MAX_WEBSITE_PER_HERO)

    def test_recognises_listed_websites_but_not_players_who_mention_one(self):
        def site(**record):
            return make_feed.website_of({"author_account_id": 1, **record}, make_feed.load_sites())
        self.assertEqual(site(name="Paradox - Hybrid [53% WR] [tracklock.gg]"), "tracklock.gg")
        self.assertEqual(site(name="Beam em Down [Lockbuilds.com]"), "lockbuilds.com")
        self.assertEqual(site(name="plain", author_account_id=1559826943), "deadlocked.gg")
        self.assertIsNone(site(name="Horn Sounding", description="thanks statlocker.gg/profile/1 and tracklock.gg"))
        self.assertIsNone(site(name="Statlocker #1 Pocket statlocker.gg ttv/someone"))

    def test_spots_a_new_bulk_publisher(self):
        def build(author, name):
            return {"author_id": author, "site": None, "name_sites": sorted(make_feed.domains(name))}
        files = {h: {"builds": [build(7, f"Hero {h} [newsite.gg]"), build(8, "mine discord.gg/abc"),
                                build(9, "own page www.me.com" if h < 3 else "ok")]} for h in range(8)}
        self.assertEqual(make_feed.flag_new_websites(files), {7: "newsite.gg"})
        self.assertEqual([b["site"] for b in files[0]["builds"]], ["newsite.gg", None, None])

    def test_feed_lists_website_builds_separately(self):
        record = {"hero_id": 58, "last_updated_timestamp": NOW, "name": "ok", "author_account_id": 1}

        def fake(path, retries=4):
            if path == "/v1/assets/heroes":
                return [{"id": 58, "name": "Vyper", "player_selectable": True}]
            if "hero-build-stats" in path:
                return [{**row(i, 50 - i), "hero_id": 58} for i in range(1, 8)]
            if path.startswith("/v1/builds?"):
                i = int(path.split("build_id=")[1].split("&")[0])
                return [{"hero_build": {**record, "name": "x [tracklock.gg]" if i == 1 else f"b{i}"}}]
            return {"entries": []} if "leaderboard" in path else []

        real, make_feed.get = make_feed.get, fake
        try:
            index, files = make_feed.build_feed(NOW)
        finally:
            make_feed.get = real
        self.assertEqual([b["id"] for b in files[58]["website"]], [1])
        self.assertEqual([b["id"] for b in files[58]["builds"]], [2, 3, 4, 5, 6, 7])
        self.assertEqual(index["heroes"], [[58, "Vyper", 6]])
        self.assertIn("1", index["ids"])
        self.assertNotIn("name_sites", files[58]["builds"][0])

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
