"""Makes our copy of the game's build selector layout by adding the Top Builds panel to the current original.

    python make_layout.py                      # original from SteamTracking/GameTracking-Deadlock (follows patches)
    python make_layout.py --original FILE      # original from a local file

Nothing of Valve's is kept in the repo: the output is generated (and git-ignored).
"""
import argparse
import hashlib
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

NAME = "citadel_ui_build_selector.xml"
URL = ("https://raw.githubusercontent.com/SteamTracking/GameTracking-Deadlock/HEAD/"
       f"game/citadel/pak01_dir/panorama/layout/{NAME}")
OUT = Path(__file__).parent / "panorama" / "layout" / NAME
ID_FILE = Path(__file__).parent / "layout_id.txt"

STYLE = '<include src="s2r://panorama/styles/topbuilds.vcss" />'
SCRIPTS = '<scripts>\n\t\t<include src="s2r://panorama/scripts/topbuilds.vjs" />\n\t</scripts>'
PANEL = """<Panel id="TopBuilds">
				<Panel class="tbHeader">
					<Label class="tbTitle" text="TOP BUILDS" />
					<Button id="TBHeroButton">
						<Label id="TBHeroName" text="Choose hero" hittest="false" />
					</Button>
					<Button id="TBReload">
						<Label class="tbReloadLabel" text="Reload" hittest="false" />
					</Button>
				</Panel>
				<Label id="TBStatus" text="Connecting..." />
				<Button id="TBWebsite" class="tbNone">
					<Label id="TBWebsiteLabel" text="Show website builds" hittest="false" />
				</Button>
				<Panel id="TBFilters" class="tbNone" />
				<Panel id="TBHeroGrid" />
				<Panel id="TBList" />
				<Label id="TBFooter" text="" />
			</Panel>"""
# ids the script relies on in the game's own part of the layout
REQUIRED_IDS = ("SearchTextEntry", "RefreshButton", "BuildDetails", "HeroBuildList")


def layout_id(text: str) -> str:
    """Short fingerprint of the game's original layout (feed/make_feed.py computes the same one)."""
    return hashlib.sha256(text.lstrip("﻿").replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()[:12]


def inject(source: str) -> str:
    """Add our style, script and panel. Raises ValueError if a game patch changed the layout underneath us."""
    if "TopBuilds" in source:
        raise ValueError("layout already contains the Top Builds panel")
    if "<scripts>" in source:
        raise ValueError("the game's layout now has its own <scripts> block: merge by hand")
    for i in REQUIRED_IDS:
        if f'id="{i}"' not in source:
            raise ValueError(f'the game layout no longer has id="{i}"')
    out, a = re.subn(r"([ \t]*)</styles>", lambda m: f"\t\t{STYLE}\n{m[1]}</styles>\n\t{SCRIPTS}", source, count=1)
    out, b = re.subn(r'(<Panel class="MainContainer">)', lambda m: f"{m[1]}\n\t\t\t{PANEL}", out, count=1)
    if not (a and b):
        raise ValueError("could not find <styles> or the MainContainer panel in the game layout")
    ET.fromstring(out)  # must still be well-formed
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--original", type=Path)
    args = ap.parse_args()
    if args.original:
        text = args.original.read_text(encoding="utf-8-sig")
    else:
        req = urllib.request.Request(URL, headers={"User-Agent": "deadlock-top-builds-build/0.1"})
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8-sig")
    try:
        result = inject(text.replace("\r\n", "\n"))
    except (ValueError, ET.ParseError) as e:
        sys.exit(f"make_layout: {e}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(result, encoding="utf-8", newline="\n")
    ID_FILE.write_text(layout_id(text), encoding="ascii")
    print("wrote", OUT)
