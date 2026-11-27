# Deadlock Top Builds

A UI mod that adds a **Top Builds** panel to the in-game build browser: for every hero, the builds that the most
high-rank players actually used recently. Click one and the game searches for it by BuildID.

**Status:** works in game (client 6880, 2026-11-27), checked with Vyper and Paradox. The panel follows the hero you
are playing. The game only lists builds for that hero, so other heroes' builds can be browsed but not opened.

## How it works
1. `feed/make_feed.py` ranks builds from the community [Deadlock API](https://deadlock-api.com) and writes
   `site/data/`.
2. GitHub Actions runs it every 6 hours and publishes `site/` to GitHub Pages.
3. The mod loads `site/index.html` in a hidden browser panel and reads the data through the page title.

Players only install the mod. A new upload is needed only when the mod itself changes or a game patch breaks it.

## Which builds are listed
- Usage by **Phantom and above** over the last 21 days, ordered by number of different players.
- At least 10 players, updated within 45 days, at most 20 per hero.
- If a hero has fewer than 5, Emissary-and-above usage fills in (marked in the panel).
- Tags: **Leaderboard** (the author's Steam name matches exactly one account on that hero's leaderboard) and
  **Trusted author** (listed in `feed/trusted_authors.json`).
- Win rate is shown but not used for ordering: small samples swing a lot.
- **Website builds** (published in bulk by a stats or build site) are hidden unless the player presses **Show website
  builds**, and never take a player-made build's place. A build counts if its author account is listed in
  `feed/website_builds.json` or its name contains a listed site. An unlisted account naming the same website on five or
  more heroes is caught too. Mentioning a site in a description does not count. To list a new publisher or fix a
  mistake, edit that file; it takes effect on the next data run, with no new mod upload. The game's own public list is
  not changed.

## Publishing the data (once)
1. Push this folder to a new public GitHub repository, `deadlock-top-builds`.
2. Settings -> Pages -> Source: **GitHub Actions**.
3. Actions -> **Update build feed** -> Run workflow. A run takes about 10 minutes. (A run started by the first push,
   before step 2, fails at the deploy step; that is expected.)
4. Check that https://wesdeir.github.io/deadlock-top-builds/data/index.json shows data.

GitHub can pause schedules in public repositories with no activity for 60 days; re-enable it under Actions.

## Building
Needs the community **Reduced CSDK 13** compiler
([instructions](https://deadlockmodding.pages.dev/modding-tools/csdk-13)), unpacked to `C:\Reduced_CSDK_13`
(not inside Desktop, Documents or OneDrive). It is a third-party download: get it yourself and decide if you trust it.

```powershell
.\scripts\build.ps1 -SiteUrl https://wesdeir.github.io/deadlock-top-builds/ -Install
```
Omit `-Install` to only create `dist\top_builds_dir.vpk` (that file is what you upload to GameBanana).

If Windows says running scripts is disabled, allow it for that one run:
`powershell -ExecutionPolicy Bypass -File .\scripts\build.ps1 -SiteUrl ...`

## After a game update
Updates reset `gameinfo.gi`, so mods stop loading until Deadlock Mod Manager's **Re-apply mods** is pressed. If the
patch changed the build browser, rebuild and upload a new version.

## In-game check
Open the shop, then Build Browser, and check in this order:
1. The panel appears on the left and the window still fits your screen.
2. It stops saying "Connecting..." and shows the hero list or builds (loading the data page works).
3. Picking Vyper or Paradox lists builds.
4. Clicking a build makes the game's list show it (search box and refresh work).
5. The panel switches to the right hero by itself (hero detection).

If something fails, start the game with `-condebug` and look for `[TopBuilds]` and errors in
`game\citadel\console.log`.

## Tests
```powershell
python feed/make_feed.py
python mod/make_layout.py
python -m unittest discover tests
node tests/test_mod.mjs
```

## For the mod page
- The mod loads a web page from GitHub Pages while the build browser is open, so GitHub sees your IP address.
- Build data: Deadlock API. Unofficial fan mod, not affiliated with Valve. Another mod that replaces
  `citadel_ui_build_selector` will conflict with it.

## License
[MIT](LICENSE). Deadlock and related names are Valve's.
