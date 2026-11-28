"""Builds the Top Builds data feed: the most used recent builds for every hero, from api.deadlock-api.com.

    python make_feed.py                 # writes ../site/data/
    python make_feed.py --out DIR       # somewhere else

Python 3 standard library only. If a run looks broken (API down, mostly empty results) nothing is overwritten.
"""
import argparse
import datetime as dt
import hashlib
import json
import math
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.deadlock-api.com"
USER_AGENT = "deadlock-top-builds-feed/0.1"
HERE = Path(__file__).parent

DAYS = 21                # usage window
HIGH_BADGE = 90          # Phantom and above (badge = tier * 10 + subtier)
WIDE_BADGE = 70          # Emissary and above, only for heroes with too few high-rank builds
MIN_PLAYERS = 10         # different players needed before a build counts as popular
WIDE_BELOW = 5           # widen the rank range when a hero has fewer builds than this
MAX_PER_HERO = 20
MAX_WEBSITE_PER_HERO = 10
SITE_HERO_SPREAD = 5     # one account naming the same website on this many heroes is a bulk publisher
DOMAIN = re.compile(r"(?<![\w.-])((?:[a-z0-9-]+\.)+(?:gg|com|net|io|app|org))(?![\w-])", re.I)
SOCIAL_SITES = {"youtube.com", "discord.gg", "discord.com", "twitter.com", "x.com", "twitch.com", "tiktok.com",
                "kick.com", "instagram.com", "patreon.com", "steamcommunity.com", "github.com"}
MIN_MATCHES_FOR_WR = 100 # below this a build's win rate says too little to show a verdict
TAG_WEAPON, TAG_SPIRIT = 47026193, 36498494  # the game's own build tags (/v1/assets/build-tags)
WR_CLAIM = re.compile(r"\d{2,3}\s?%\s?(wr\b|win)|\b(wr|win ?rate)\W{0,3}\d{2,3}\s?%", re.I)
LAYOUT_URL = ("https://raw.githubusercontent.com/SteamTracking/GameTracking-Deadlock/HEAD/"
              "game/citadel/pak01_dir/panorama/layout/citadel_ui_build_selector.xml")
MAX_AGE_DAYS = 45        # builds not updated for longer than this are probably behind the current patch
REGIONS = ("NAmerica", "Europe", "Asia", "SAmerica", "Oceania")
MIN_HERO_COVERAGE = 0.7  # share of heroes that must have builds, otherwise the run is treated as broken
PAUSE_S = 0.25


def get(path, retries=4):
    """GET an API path as JSON, waiting and retrying on rate limits and server errors."""
    for attempt in range(retries):
        time.sleep(PAUSE_S)
        req = urllib.request.Request(API + path, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            if attempt == retries - 1:
                raise
            try:
                wait = float(e.headers.get("Retry-After") or 0)
            except ValueError:
                wait = 0
            time.sleep(min(max(wait, 5 * (attempt + 1)), 120))
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def clean(text, limit):
    """Player-written text, made safe to show: no control or formatting characters, one line, bounded length."""
    # NFKC turns "fancy font" letters (𝓚, Ｋ) into ordinary ones, which the game's font can draw
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in text)
    text = "".join(c for c in text if not 0x1F000 <= ord(c) < 0x20000)  # emoji: the game's font leaves them blank
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def usage(badge, since):
    """Build usage at or above a rank: (hero id -> popular build rows, most players first;
    hero id -> (wins, matches) over every build, the baseline win rates are judged against)."""
    rows = get(f"/v1/analytics/hero-build-stats?min_unix_timestamp={since}&min_average_badge={badge}&min_matches=1")
    by_hero, totals = {}, {}
    for r in rows:
        wins, matches = totals.get(r["hero_id"], (0, 0))
        totals[r["hero_id"]] = (wins + r["wins"], matches + r["matches"])
        if r["players"] >= MIN_PLAYERS:
            by_hero.setdefault(r["hero_id"], []).append(r)
    for rs in by_hero.values():
        rs.sort(key=lambda r: (-r["players"], -r["matches"], r["hero_build_id"]))
    return by_hero, totals


class Builds:
    """Build records looked up one at a time, remembered for the run."""
    def __init__(self):
        self.seen = {}

    def record(self, build_id):
        if build_id not in self.seen:
            res = get(f"/v1/builds?build_id={build_id}&only_latest=true&limit=1")
            self.seen[build_id] = res[0]["hero_build"] if res else None
        return self.seen[build_id]


def domains(text):
    """Websites named in a piece of text, ignoring streaming and social links."""
    found = {d.lower() for d in DOMAIN.findall(str(text or ""))}
    return {d[4:] if d.startswith("www.") else d for d in found} - SOCIAL_SITES


def load_sites(path=None):
    """The listed build websites: (domains, {account id: domain})."""
    data = json.loads((path or HERE / "website_builds.json").read_text(encoding="utf-8"))
    return set(data.get("domains", [])), {int(k): v for k, v in data.get("accounts", {}).items()}


def website_of(record, sites):
    """The listed website that published a build, or None. A mention in the description alone does not count:
    players often credit a stats site they used."""
    listed, accounts = sites
    if record.get("author_account_id") in accounts:
        return accounts[record["author_account_id"]]
    return next(iter(sorted(domains(record.get("name")) & listed)), None)


def pick(hero_id, rows, builds, oldest, sites, chosen=()):
    """The usable builds among usage rows (real, for this hero, recently updated) that are not already chosen.
    Website builds have their own limit, so they never take a player-made build's place."""
    out = []
    have = {b["id"] for b in chosen}
    room = {False: MAX_PER_HERO, True: MAX_WEBSITE_PER_HERO}
    for b in chosen:
        room[bool(b["site"])] -= 1
    for r in rows:
        if room[False] <= 0:
            break
        bid = r["hero_build_id"]
        if bid in have:
            continue
        b = builds.record(bid)
        if not b or b.get("hero_id") != hero_id or b.get("last_updated_timestamp", 0) < oldest:
            continue
        site = website_of(b, sites)
        if room[bool(site)] <= 0:
            continue
        room[bool(site)] -= 1
        categories = (b.get("details") or {}).get("mod_categories") or []
        out.append({
            "id": bid,
            "name": clean(b.get("name"), 60) or f"Build {bid}",
            "author_id": b.get("author_account_id"),
            "players": r["players"],
            "matches": r["matches"],
            "wr": round(100 * r["wins"] / r["matches"], 1) if r["matches"] else None,
            "updated": dt.datetime.fromtimestamp(b["last_updated_timestamp"], dt.timezone.utc).date().isoformat(),
            "site": site,
            # working values, removed before the feed is written
            "name_sites": sorted(domains(b.get("name"))),
            "wins": r["wins"],
            "updated_ts": b["last_updated_timestamp"],
            "item_ids": sorted({m.get("ability_id") for c in categories for m in c.get("mods") or []} - {None}),
            "core_ids": sorted({m.get("ability_id") for c in categories if not c.get("optional")
                                for m in c.get("mods") or []} - {None}),
            "tags": list(b.get("tags") or []),
            "origin_id": b.get("origin_build_id"),
        })
    return out


def interval(wins, matches, z=1.96):
    """95% Wilson score interval for a win rate."""
    p = wins / matches
    centre = p + z * z / (2 * matches)
    spread = z * math.sqrt(p * (1 - p) / matches + z * z / (4 * matches * matches))
    return (centre - spread) / (1 + z * z / matches), (centre + spread) / (1 + z * z / matches)


def judge(wins, matches, hero_wins, hero_matches):
    """Compare a build with the hero's other builds: (verdict, their win rate in %).
    "above" or "below" only when the whole interval is on one side, otherwise "close";
    (None, None) when there are too few matches to say anything."""
    others = hero_matches - matches
    if matches < MIN_MATCHES_FOR_WR or others < MIN_MATCHES_FOR_WR:
        return None, None
    average = (hero_wins - wins) / others
    low, high = interval(wins, matches)
    verdict = "above" if low > average else "below" if high < average else "close"
    return verdict, round(100 * average, 1)


def latest_patch():
    """When the newest game patch was published (unix time), or None if that can't be found out."""
    try:
        stamps = [dt.datetime.fromisoformat(p["pub_date"].replace("Z", "+00:00")).timestamp()
                  for p in get("/v2/patches") if p.get("source") == "steam" and p.get("pub_date")]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as e:
        print("patch list unavailable:", e)
        return None
    return max(stamps, default=None)


def item_table():
    """id -> item or ability from the game files; empty if it can't be fetched."""
    try:
        return {i["id"]: i for i in get("/v1/assets/items")}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as e:
        print("item list unavailable:", e)
        return {}


def is_removed(item):
    """A shop item that is still in the game files but can no longer be bought."""
    return bool(item) and item.get("type") == "upgrade" and bool(item.get("disabled") or not item.get("shopable"))


def playstyle(core_ids, tags, items):
    """'gun', 'spirit' or 'hybrid' (None if unknown). The author's own single Weapon or Spirit tag wins; otherwise
    it is how the souls spent on non-optional gun and spirit items are split. That rule agreed with 95% of
    authors' single tags on 165 listed builds (27 Nov 2026)."""
    if (TAG_WEAPON in tags) != (TAG_SPIRIT in tags):
        return "gun" if TAG_WEAPON in tags else "spirit"
    spent = {"weapon": 0, "spirit": 0}
    for i in core_ids:
        item = items.get(i) or {}
        if item.get("type") == "upgrade" and item.get("item_slot_type") in spent:
            spent[item["item_slot_type"]] += item.get("cost") or 0
    total = spent["weapon"] + spent["spirit"]
    if not total:
        return None
    share = spent["spirit"] / total
    return "spirit" if share > 0.6 else "gun" if share < 0.4 else "hybrid"


def built_around(tags, items, limit=2):
    """Names of the items or abilities an author put in the build's tag slots."""
    names = [clean(items[t].get("name"), 28) for t in tags
             if t in items and items[t].get("type") in ("upgrade", "ability") and not is_removed(items[t])]
    return list(dict.fromkeys(n for n in names if n))[:limit]


def author_ranks(account_ids):
    """account id -> rank name such as 'Eternus 3', from each player's latest ranked match."""
    ranks, ids = {}, sorted(account_ids)
    try:
        tiers = {r["tier"]: r["name"] for r in get("/v1/assets/ranks")}
        for i in range(0, len(ids), 100):
            for r in get("/v1/players/rank?account_ids=" + ",".join(map(str, ids[i:i + 100]))):
                if r.get("badge") and r.get("rank") in tiers:
                    ranks[r["account_id"]] = f"{tiers[r['rank']]} {r['subrank']}"
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as e:
        print("  author ranks unavailable:", e)
    return ranks


def parent_name(builds, build):
    """Name of the build this one was copied from, when somebody else wrote that one."""
    if not build["origin_id"] or build["origin_id"] == build["id"]:
        return None
    try:
        parent = builds.record(build["origin_id"])
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as e:
        print("  parent build unavailable:", e)
        return None
    if not parent or parent.get("author_account_id") == build["author_id"]:
        return None
    return clean(parent.get("name"), 40) or None


def layout_id(text):
    """Short fingerprint of the game's build selector layout (mod/make_layout.py computes the same one)."""
    return hashlib.sha256(text.lstrip("﻿").replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()[:12]


def current_layout_id():
    """Fingerprint of the game's layout today, so the mod can tell when a patch has changed it."""
    try:
        req = urllib.request.Request(LAYOUT_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:
            return layout_id(r.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        print("game layout unavailable:", e)
        return None


def flag_new_websites(files):
    """Catch unlisted bulk publishers: one account putting the same website in build names for many heroes."""
    spread = {}
    for hid, f in files.items():
        for b in f["builds"]:
            for d in b["name_sites"]:
                spread.setdefault((b["author_id"], d), set()).add(hid)
    publishers = {a: d for (a, d), heroes in spread.items() if len(heroes) >= SITE_HERO_SPREAD}
    for f in files.values():
        for b in f["builds"]:
            b["site"] = b["site"] or publishers.get(b["author_id"])
    return publishers


def leaderboard_authors(hero_id):
    """account id -> best 'Region #rank' for a hero. Only entries whose name matches exactly one account count."""
    best = {}
    for region in REGIONS:
        try:
            entries = get(f"/v1/leaderboard/{region}/{hero_id}").get("entries", [])
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            print(f"  leaderboard {region} unavailable for hero {hero_id}: {e}")
            continue
        for e in entries:
            ids = e.get("possible_account_ids") or []
            if len(ids) == 1 and e.get("rank") and (ids[0] not in best or e["rank"] < best[ids[0]][0]):
                best[ids[0]] = (e["rank"], region)
    return {a: f"{region} #{rank}" for a, (rank, region) in best.items()}


def author_names(account_ids):
    """account id -> Steam display name, in batches. Missing names are simply left out."""
    names, ids = {}, sorted(account_ids)
    for i in range(0, len(ids), 50):
        try:
            rows = get("/v1/players/steam?account_ids=" + ",".join(map(str, ids[i:i + 50])))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            print("  author names unavailable:", e)
            continue
        for p in rows:
            names[p["account_id"]] = clean(p.get("personaname"), 32)
    return names


def build_feed(now=None):
    """Fetch everything and return (index, {hero id: hero file}) without touching the disk."""
    now = int(now or time.time())
    hour = now - now % 3600  # whole hours are answered from the API's cache
    since, oldest = hour - DAYS * 86400, hour - MAX_AGE_DAYS * 86400
    heroes = [h for h in get("/v1/assets/heroes") if h.get("player_selectable") and not h.get("disabled")]
    heroes.sort(key=lambda h: h["name"])
    trusted_path = HERE / "trusted_authors.json"
    trusted = {int(k) for k in json.loads(trusted_path.read_text(encoding="utf-8")).get("authors", {})}

    (high, high_totals), builds = usage(HIGH_BADGE, since), Builds()
    wide = wide_totals = None
    sites = load_sites()
    patch, items = latest_patch(), item_table()
    files = {}
    for n, hero in enumerate(heroes, 1):
        hid = hero["id"]
        chosen = pick(hid, high.get(hid, []), builds, oldest, sites)
        for b in chosen:
            b["tier"] = "high"
        if sum(not b["site"] for b in chosen) < WIDE_BELOW:
            if wide is None:
                wide, wide_totals = usage(WIDE_BADGE, since)
            extra = pick(hid, wide.get(hid, []), builds, oldest, sites, chosen)
            for b in extra:
                b["tier"] = "wide"
            chosen += extra
        lb = leaderboard_authors(hid) if chosen else {}
        for b in chosen:
            b["leaderboard"] = lb.get(b["author_id"])
            b["trusted"] = b["author_id"] in trusted
            totals = high_totals if b["tier"] == "high" else wide_totals
            b["verdict"], b["average"] = judge(b.pop("wins"), b["matches"], *totals.get(hid, (0, 0)))
            b["pre_patch"] = bool(patch) and b.pop("updated_ts") < patch
            b.pop("updated_ts", None)
            b["removed"] = sum(is_removed(items.get(i)) for i in b.pop("item_ids"))
            tags = b.pop("tags")
            b["style"] = playstyle(b.pop("core_ids"), tags, items)
            b["around"] = built_around(tags, items)
            b["claims_wr"] = bool(WR_CLAIM.search(b["name"]))
            b["copy_of"] = parent_name(builds, b)
            del b["origin_id"]
        files[hid] = {"v": 1, "hero": hid, "name": hero["name"], "builds": chosen}
        print(f"[{n}/{len(heroes)}] {hero['name']}: {sum(not b['site'] for b in chosen)} builds, "
              f"{sum(bool(b['site']) for b in chosen)} from websites")

    for account, domain in flag_new_websites(files).items():
        if account not in sites[1]:
            print(f"publisher: account {account} treated as website builds ({domain})")
    authors = {b["author_id"] for f in files.values() for b in f["builds"] if b["author_id"]}
    names, ranks = author_names(authors), author_ranks(authors)
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    for f in files.values():
        f["updated"] = stamp
        for b in f["builds"]:
            author = b.pop("author_id")
            # a name made only of symbols the game can't draw is still an author
            b["author"] = names.get(author) or ("unnamed player" if author in names else "")
            b["author_rank"] = ranks.get(author)
            del b["name_sites"]
        # a separate list: older versions of the mod only read "builds", so they leave these out
        f["website"] = [b for b in f["builds"] if b["site"]]
        f["builds"] = [b for b in f["builds"] if not b["site"]]
    index = {
        "v": 1, "updated": stamp, "days": DAYS,
        "patch": dt.datetime.fromtimestamp(patch, dt.timezone.utc).date().isoformat() if patch else None,
        "layout": current_layout_id(),
        "heroes": [[h["id"], h["name"], len(files[h["id"]]["builds"])] for h in heroes],
        # build id -> hero id, so the mod can tell which hero the game's build browser is showing
        "ids": {str(b["id"]): hid for hid, f in files.items() for b in f["builds"] + f["website"]},
    }
    return index, files


def write_feed(index, files, out: Path):
    """Write the feed, refusing results that look like a broken run."""
    covered = sum(1 for f in files.values() if f["builds"])
    if not files or covered < MIN_HERO_COVERAGE * len(files):
        raise SystemExit(f"only {covered}/{len(files)} heroes have builds: keeping the previous feed")
    out.mkdir(parents=True, exist_ok=True)

    def dump(path, data):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(path)

    for hid, f in files.items():
        dump(out / f"{hid}.json", f)
    dump(out / "index.json", index)
    print(f"wrote {len(files)} hero files, {len(index['ids'])} builds, to {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=HERE.parent / "site" / "data")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    write_feed(*build_feed(), args.out)
