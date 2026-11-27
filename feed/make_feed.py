"""Builds the Top Builds data feed: the most used recent builds for every hero, from api.deadlock-api.com.

    python make_feed.py                 # writes ../site/data/
    python make_feed.py --out DIR       # somewhere else

Python 3 standard library only. If a run looks broken (API down, mostly empty results) nothing is overwritten.
"""
import argparse
import datetime as dt
import json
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
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def usage(badge, since):
    """hero id -> build usage rows (most players first) at or above a rank."""
    rows = get(f"/v1/analytics/hero-build-stats?min_unix_timestamp={since}&min_average_badge={badge}"
               f"&min_matches={MIN_PLAYERS}")
    by_hero = {}
    for r in rows:
        if r["players"] >= MIN_PLAYERS:
            by_hero.setdefault(r["hero_id"], []).append(r)
    for rs in by_hero.values():
        rs.sort(key=lambda r: (-r["players"], -r["matches"], r["hero_build_id"]))
    return by_hero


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
        out.append({
            "id": bid,
            "name": clean(b.get("name"), 60) or f"Build {bid}",
            "author_id": b.get("author_account_id"),
            "players": r["players"],
            "matches": r["matches"],
            "wr": round(100 * r["wins"] / r["matches"], 1) if r["matches"] else None,
            "updated": dt.datetime.fromtimestamp(b["last_updated_timestamp"], dt.timezone.utc).date().isoformat(),
            "site": site,
            "name_sites": sorted(domains(b.get("name"))),
        })
    return out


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

    high, wide, builds = usage(HIGH_BADGE, since), None, Builds()
    sites = load_sites()
    files = {}
    for n, hero in enumerate(heroes, 1):
        hid = hero["id"]
        chosen = pick(hid, high.get(hid, []), builds, oldest, sites)
        for b in chosen:
            b["tier"] = "high"
        if sum(not b["site"] for b in chosen) < WIDE_BELOW:
            if wide is None:
                wide = usage(WIDE_BADGE, since)
            extra = pick(hid, wide.get(hid, []), builds, oldest, sites, chosen)
            for b in extra:
                b["tier"] = "wide"
            chosen += extra
        lb = leaderboard_authors(hid) if chosen else {}
        for b in chosen:
            b["leaderboard"] = lb.get(b["author_id"])
            b["trusted"] = b["author_id"] in trusted
        files[hid] = {"v": 1, "hero": hid, "name": hero["name"], "builds": chosen}
        print(f"[{n}/{len(heroes)}] {hero['name']}: {sum(not b['site'] for b in chosen)} builds, "
              f"{sum(bool(b['site']) for b in chosen)} from websites")

    for account, domain in flag_new_websites(files).items():
        if account not in sites[1]:
            print(f"publisher: account {account} treated as website builds ({domain})")
    names = author_names({b["author_id"] for f in files.values() for b in f["builds"] if b["author_id"]})
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    for f in files.values():
        f["updated"] = stamp
        for b in f["builds"]:
            b["author"] = names.get(b.pop("author_id"), "")
            del b["name_sites"]
        # a separate list: older versions of the mod only read "builds", so they leave these out
        f["website"] = [b for b in f["builds"] if b["site"]]
        f["builds"] = [b for b in f["builds"] if not b["site"]]
    index = {
        "v": 1, "updated": stamp, "days": DAYS,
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
