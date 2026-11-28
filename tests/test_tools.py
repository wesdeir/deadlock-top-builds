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
        real_layout, make_feed.current_layout_id = make_feed.current_layout_id, lambda: "abc"
        try:
            index, files = make_feed.build_feed(NOW)
        finally:
            make_feed.get, make_feed.current_layout_id = real, real_layout
        first = files[58]["builds"][0]
        self.assertEqual((index["layout"], index["patch"], first["verdict"], first["pre_patch"]), ("abc", None, None, False))
        self.assertEqual((first["style"], first["around"], first["removed"], first["copy_of"], first["author_rank"]),
                         (None, [], 0, None, None))
        for working in ("wins", "updated_ts", "item_ids", "core_ids", "tags", "origin_id", "author_id"):
            self.assertNotIn(working, first)
        self.assertEqual([b["id"] for b in files[58]["website"]], [1])
        self.assertEqual([b["id"] for b in files[58]["builds"]], [2, 3, 4, 5, 6, 7])
        self.assertEqual(index["heroes"], [[58, "Vyper", 6]])
        self.assertIn("1", index["ids"])
        self.assertNotIn("name_sites", files[58]["builds"][0])

    def test_judges_win_rates_only_when_the_difference_is_clear(self):
        self.assertEqual(make_feed.judge(700, 1000, 5700, 11000), ("above", 50.0))
        self.assertEqual(make_feed.judge(400, 1000, 5400, 11000)[0], "below")
        self.assertEqual(make_feed.judge(57, 100, 5057, 10100), ("close", 50.0))
        self.assertEqual(make_feed.judge(90, 99, 5000, 10000), (None, None))
        self.assertEqual(make_feed.judge(500, 1000, 500, 1000), (None, None))

    def test_playstyle_prefers_the_authors_tag_then_item_spending(self):
        def item(slot, cost):
            return {"type": "upgrade", "item_slot_type": slot, "cost": cost}
        items = {1: item("weapon", 3000), 2: item("spirit", 3000), 3: item("spirit", 6400), 4: item("vitality", 9000)}
        self.assertEqual(make_feed.playstyle([1, 4], [], items), "gun")
        self.assertEqual(make_feed.playstyle([1, 3], [], items), "spirit")
        self.assertEqual(make_feed.playstyle([1, 2], [], items), "hybrid")
        self.assertEqual(make_feed.playstyle([3], [make_feed.TAG_WEAPON], items), "gun")
        self.assertEqual(make_feed.playstyle([1], [make_feed.TAG_WEAPON, make_feed.TAG_SPIRIT], items), "gun")
        self.assertIsNone(make_feed.playstyle([4], [], items))

    def test_names_key_pieces_and_removed_items(self):
        items = {1: {"type": "upgrade", "name": "Split Shot", "shopable": True},
                 2: {"type": "upgrade", "name": "Gone", "disabled": True},
                 3: {"type": "ability", "name": "Kinetic Carbine"}}
        self.assertEqual(make_feed.built_around([999, 2, 1, 1, 3], items), ["Split Shot", "Kinetic Carbine"])
        self.assertTrue(make_feed.is_removed(items[2]))
        self.assertFalse(make_feed.is_removed(items[1]) or make_feed.is_removed(items[3]) or make_feed.is_removed(None))

    def test_spots_win_rate_claims_in_titles(self):
        for title in ("XERA 99% WINRATE", "[ETERNUS 60% WR]", "WR: 65%", "70% wr carry", "1000 matches 65% WIN"):
            self.assertTrue(make_feed.WR_CLAIM.search(title), title)
        for title in ("100% fun", "Rank 1 Vyper", "wrvth 3 skill", "11 / 20"):
            self.assertFalse(make_feed.WR_CLAIM.search(title), title)

    def test_both_sides_fingerprint_the_layout_the_same_way(self):
        text = "\ufeff<root>\r\n\t<a />\r\n</root>\r\n"
        self.assertEqual(make_feed.layout_id(text), make_layout.layout_id("<root>\n\t<a />\n</root>"))

    def test_cleans_player_text(self):
        self.assertEqual(make_feed.clean("a\n\tb\u202e c", 20), "a b c")
        self.assertEqual(len(make_feed.clean("x" * 100, 10)), 10)
        self.assertEqual(make_feed.clean("\U0001d4daａ 中文", 20), "Ka 中文")
        self.assertEqual(make_feed.clean("\U0001f608 Jaw \U0001f525", 20), "Jaw")
        self.assertEqual(make_feed.clean("\U0001f608", 20), "")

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
