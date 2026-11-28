// Top Builds: a panel in the build browser listing the most used recent builds for a hero.
// Data comes from a web page loaded in a hidden browser panel (see site/index.html for the protocol).
// Clicking a build puts its BuildID in the game's own search box, so the real build shows up in the list.
'use strict';

(function () {
  var SITE = '__SITE_URL__';            // set by scripts/build.ps1
  var LAYOUT_ID = '__LAYOUT_ID__';      // fingerprint of the game layout this version was built on
  var STYLES = [['', 'All'], ['gun', 'Gun'], ['spirit', 'Spirit'], ['hybrid', 'Hybrid']];
  var TIMEOUT_S = 8;
  var MAX_ATTEMPTS = 4;
  var WATCH_S = 0.7;
  var STALE_HOURS = 48;

  var root = $.GetContextPanel();
  var session = Date.now();             // new page URL each time, so an old cached page is not reused
  var bridge = null;
  var queue = [];
  var active = null;
  var requestNo = 0;
  var index = null;
  var heroes = {};                      // hero id -> loaded hero file
  var currentHero = null;             // the hero whose builds the panel is showing
  var gameHero = null;                // the hero the game's browser is showing, once we can tell
  var loggedNames = '';
  var showWebsite = false;            // the player's choice, kept between openings
  var styleChoice = 0;                // index into STYLES, kept between openings

  function log(text) { $.Msg('[TopBuilds] ' + text); }
  function find(id) { return root.FindChildTraverse(id); }
  function alive(panel) { return !!panel && (!panel.IsValid || panel.IsValid()); }

  // Player-written text must not be read as a localization token, dialog variable or markup.
  function safe(text) { return String(text == null ? '' : text).replace(/[{}<>]/g, '').replace(/^[#\s]+/, ''); }

  function status(text) {
    var label = find('TBStatus');
    label.text = text;
    label.SetHasClass('tbEmpty', !text);
  }

  // ---- talking to the data page ----

  function createBridge() {
    var panel = $.CreatePanel('CitadelHTMLPanel', find('TopBuilds'), 'TBBridge');
    panel.AddClass('tbBridge');
    panel.hittest = false;
    panel.acceptsfocus = false;
    $.RegisterEventHandler('HTMLTitle', panel, onTitle);
    return panel;
  }

  function request(file, done) {
    queue.push({ file: file, done: done });
    pump();
  }

  function pump() {
    if (active || !queue.length || !alive(root)) return;
    active = queue.shift();
    active.q = ++requestNo;
    active.part = 0;
    active.chunks = [];
    active.attempt = 0;
    send();
  }

  function send() {
    var current = active;
    var token = current.token = {};
    var message = { q: current.q, f: current.file, p: current.part, a: current.attempt };
    bridge.SetURL(SITE + 'index.html?s=' + session + '#' + encodeURIComponent(JSON.stringify(message)));
    $.Schedule(TIMEOUT_S, function () {
      if (active !== current || current.token !== token || !alive(root)) return;
      if (++current.attempt < MAX_ATTEMPTS) send();
      else finish('no answer from the data page');
    });
  }

  function finish(error, data) {
    var done = active.done;
    active = null;
    if (error) log(error);
    done(error, data);
    pump();
  }

  function onTitle(panel, title) {
    if (!active || typeof title !== 'string') return;
    var f = title.split('|');
    if (f[0] !== 'TB' || Number(f[1]) !== active.q) return;
    if (f[2] !== '1') return finish('data page error: ' + safe(decodeURIComponent(f[5] || '')));
    if (Number(f[3]) !== active.part) return;
    active.chunks.push(f[5] || '');
    if (++active.part < Number(f[4])) {
      active.attempt = 0;
      return send();
    }
    var data;
    try { data = JSON.parse(decodeURIComponent(active.chunks.join(''))); }
    catch (e) { return finish('data could not be read'); }
    finish(null, data);
  }

  // ---- what is shown ----

  function label(parent, cls, text) {
    var l = $.CreatePanel('Label', parent, '');
    l.AddClass(cls);
    l.hittest = false;
    l.text = text;
    return l;
  }

  function button(parent, cls, onActivate) {
    var b = $.CreatePanel('Button', parent, '');
    b.AddClass(cls);
    b.SetPanelEvent('onactivate', onActivate);
    return b;
  }

  function footer() {
    var made = Date.parse(String(index.updated).replace(' UTC', ':00Z').replace(' ', 'T'));
    var old = made && (Date.now() - made) / 3600000 > STALE_HOURS;
    var changed = !!index.layout && /^[0-9a-f]{12}$/.test(LAYOUT_ID) && index.layout !== LAYOUT_ID;
    var l = find('TBFooter');
    l.text = (changed ? 'A game update changed the build browser. Look for a newer Top Builds.\n' : '') +
      (old ? 'OUT OF DATE. ' : '') + 'Updated ' + safe(index.updated) +
      '\nPhantom+ matches, last ' + Number(index.days) + ' days' +
      (index.patch ? '\nLatest game patch: ' + safe(index.patch) : '') + '\nData: deadlock-api.com';
    l.SetHasClass('tbStale', !!old || changed);
  }

  function heroName(id) {
    for (var i = 0; i < index.heroes.length; i++) if (index.heroes[i][0] === id) return safe(index.heroes[i][1]);
    return 'Choose hero';
  }

  function picking(on) { find('TopBuilds').SetHasClass('tbPicking', on); }

  function drawHeroGrid() {
    var grid = find('TBHeroGrid');
    grid.RemoveAndDeleteChildren();
    index.heroes.forEach(function (h) {
      var b = button(grid, 'tbHeroChoice', function () { showHero(h[0]); });
      label(b, 'tbHeroChoiceName', safe(h[1]));
    });
  }

  // Builds published in bulk by websites are listed separately in the data and hidden unless asked for.
  function websiteButton(count) {
    find('TBWebsite').SetHasClass('tbNone', !count);
    find('TBWebsiteLabel').text = (showWebsite ? 'Hide' : 'Show') + ' website builds (' + count + ')';
  }

  function toggleWebsite() {
    showWebsite = !showWebsite;
    topPanel().SetAttributeInt('topbuilds_website', showWebsite ? 1 : 0);
    if (heroes[currentHero]) drawBuilds(heroes[currentHero]);
  }

  // Playstyle filter buttons, with how many of the listed builds each would show. Hidden if the data has no styles.
  function drawFilters(builds) {
    var bar = find('TBFilters');
    bar.RemoveAndDeleteChildren();
    var styled = builds.some(function (b) { return !!b.style; });
    bar.SetHasClass('tbNone', !styled);
    if (!styled) return;
    STYLES.forEach(function (style, i) {
      var n = builds.filter(function (b) { return !style[0] || b.style === style[0]; }).length;
      var b = button(bar, 'tbFilter', function () {
        styleChoice = i;
        topPanel().SetAttributeInt('topbuilds_style', i);
        if (heroes[currentHero]) drawBuilds(heroes[currentHero]);
      });
      b.SetHasClass('tbChosen', i === styleChoice);
      label(b, 'tbFilterName', style[1] + ' ' + n);
    });
  }

  // How a build's win rate compares with the hero's other builds, without reading noise as quality.
  function winRate(row, b) {
    if (b.verdict === 'above' || b.verdict === 'below') {
      label(row, b.verdict === 'above' ? 'tbGood' : 'tbBad', 'Win rate ' + b.verdict + ' average: ' +
        Number(b.wr).toFixed(1) + '% (other builds ' + Number(b.average).toFixed(1) + '%)');
    } else if (b.verdict === 'close') label(row, 'tbStats', 'Win rate: too close to tell');
    else if (b.verdict === null) label(row, 'tbStats', 'Win rate: too few matches to judge');
  }

  function drawRow(list, b, number) {
    var id = Number(b.id);
    if (!(id > 0) || Math.floor(id) !== id) return;
    var row = button(list, 'tbRow', function () { useBuild(id); });
    label(row, 'tbName', number + '. ' + safe(b.name));
    if (b.author) label(row, 'tbAuthor', 'by ' + safe(b.author) + (b.author_rank ? '  |  ' + safe(b.author_rank) : ''));
    var tags = [];
    if (b.site) tags.push('Website build: ' + safe(b.site));
    if (b.trusted) tags.push('Trusted author');
    if (b.leaderboard) tags.push('Leaderboard ' + safe(b.leaderboard));
    if (b.tier === 'wide') tags.push('Emissary+ data');
    if (tags.length) label(row, 'tbTags', tags.join('  |  '));
    var about = [];
    STYLES.forEach(function (style) { if (style[0] && style[0] === b.style) about.push(style[1]); });
    if (Array.isArray(b.around) && b.around.length) about.push('Built around ' + b.around.map(safe).join(', '));
    if (about.length) label(row, 'tbAbout', about.join('  |  '));
    winRate(row, b);
    var warnings = [];
    var patch = /^\d{4}-(\d\d)-(\d\d)$/.exec(String(index.patch));
    if (b.pre_patch && patch) warnings.push('Not updated since the ' + patch[1] + '-' + patch[2] + ' patch');
    if (b.removed > 0) warnings.push('Uses ' + Number(b.removed) + ' removed item' + (b.removed > 1 ? 's' : ''));
    if (b.claims_wr) warnings.push('Title claims a win rate');
    if (warnings.length) label(row, 'tbWarn', warnings.join('  |  '));
    if (b.copy_of) label(row, 'tbStats', 'Copied from ' + safe(b.copy_of));
    // data published before verdicts existed only has the plain percentage
    var plain = b.verdict === undefined && b.wr != null ? Number(b.wr).toFixed(1) + '% win  |  ' : '';
    label(row, 'tbStats', Number(b.players) + ' players  |  ' + Number(b.matches) + ' matches  |  ' + plain +
      safe(b.updated));
  }

  function drawBuilds(file) {
    var list = find('TBList');
    list.RemoveAndDeleteChildren();
    var own = Array.isArray(file.builds) ? file.builds : [];
    var website = Array.isArray(file.website) ? file.website : [];
    websiteButton(website.length);
    var listed = !showWebsite ? own : own.concat(website).sort(function (a, b) {
      return b.players - a.players || b.matches - a.matches;
    });
    drawFilters(listed);
    var style = find('TBFilters').BHasClass('tbNone') ? STYLES[0] : STYLES[styleChoice];
    var builds = listed.filter(function (b) { return !style[0] || b.style === style[0]; });
    if (!listed.length) {
      status(website.length ? 'No popular player-made builds for this hero yet.'
        : 'No popular recent builds for this hero yet.');
    } else if (otherHero()) status(otherHeroNote());
    else if (!builds.length) status('No popular ' + style[1].toLowerCase() + ' builds for this hero right now.');
    else status('');
    builds.forEach(function (b, i) { drawRow(list, b, i + 1); });
  }

  function showHero(id) {
    currentHero = id;
    remember(id);
    picking(false);
    find('TBHeroName').text = heroName(id);
    if (heroes[id]) return drawBuilds(heroes[id]);
    find('TBList').RemoveAndDeleteChildren();
    websiteButton(0);
    drawFilters([]);
    status('Loading builds...');
    request(String(id), function (error, file) {
      if (!error) heroes[id] = file;
      if (currentHero !== id) return;
      if (error) return status('Could not load builds (' + error + '). Press Reload.');
      drawBuilds(file);
    });
  }

  // ---- working with the game's build browser ----

  function activate(panel) { if (alive(panel)) $.DispatchEvent('Activated', panel, 'mouse'); }

  // The game only lists builds for the hero being played, so searching for another hero's build finds nothing.
  function otherHero() { return !!gameHero && !!currentHero && gameHero !== currentHero; }
  function otherHeroNote() {
    return 'You are playing ' + heroName(gameHero) + '. Switch to ' + heroName(currentHero) +
      ' in game to open these builds.';
  }

  function useBuild(id) {
    if (otherHero()) return status(otherHeroNote());
    var search = find('SearchTextEntry');
    if (!alive(search)) return status('Search box not found. BuildID: ' + id);
    var tabs = root.FindChildrenWithClassTraverse('PublicBuilds');
    if (tabs.length) activate(tabs[0]);
    search.text = String(id);
    activate(find('RefreshButton'));
    status('Found by BuildID ' + id + '. Click it in the list, then press Use Build.' +
      (gameHero ? '' : ' If nothing appears, check you are playing ' + heroName(currentHero) + '.'));
  }

  // The browser's detail pane shows the BuildID of the highlighted build; if it is one we know, that names the hero.
  function shownBuildId() {
    var details = find('BuildDetails');
    if (!alive(details)) return null;
    var labels = details.FindChildrenWithClassTraverse('BuildID');
    var match = labels.length ? String(labels[0].text).match(/\d{3,}/) : null;
    return match ? match[0] : null;
  }

  // names of the builds in the game's own list
  function listNames() {
    var list = find('HeroBuildList');
    if (!alive(list)) return [];
    return list.FindChildrenWithClassTraverse('BuildName').map(function (l) {
      return String(l.text).replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
    });
  }

  // Which hero is the game's browser showing? Best clue first:
  //  1. its own "Default <hero> Build" entry
  //  2. the BuildID in the detail pane, when it is one of ours
  //  3. one hero being named by clearly more of the listed builds than any other
  function detectHero() {
    var names = listNames();
    var key = names.slice(0, 6).join(' / ');
    if (key !== loggedNames) { loggedNames = key; log('listed builds: ' + key); }
    var i, j, match;
    for (i = 0; i < names.length; i++) {
      match = names[i].match(/^Default (.+) Build$/i);
      for (j = 0; match && j < index.heroes.length; j++) {
        if (index.heroes[j][1].toLowerCase() === match[1].toLowerCase()) return index.heroes[j][0];
      }
    }
    var id = shownBuildId();
    if (id && index.ids[id]) return index.ids[id];
    var counts = index.heroes.map(function (h) {
      var word = new RegExp('(^|[^a-z])' + h[1].toLowerCase().replace(/[^a-z ]/g, '.') + '([^a-z]|$)');
      return { id: h[0], n: names.filter(function (n) { return word.test(n.toLowerCase()); }).length };
    }).sort(function (a, b) { return b.n - a.n; });
    return counts.length && counts[0].n >= 2 && counts[0].n > 2 * (counts[1] ? counts[1].n : 0) ? counts[0].id : null;
  }

  // Follow the game when its hero changes; between changes, a hero picked by hand stays.
  function follow() {
    var hero = detectHero();
    if (!hero || hero === gameHero) return false;
    gameHero = hero;
    log('game hero: ' + heroName(hero));
    showHero(hero);
    return true;
  }

  function watch() {
    if (!alive(root)) return;
    if (index) follow();
    $.Schedule(WATCH_S, watch);
  }

  // The popup is rebuilt every time it opens, so the last hero is kept on the top-most panel.
  function topPanel() {
    var p = root;
    while (p.GetParent && p.GetParent()) p = p.GetParent();
    return p;
  }
  function remember(id) { topPanel().SetAttributeInt('topbuilds_hero', id); }
  function remembered() { return topPanel().GetAttributeInt('topbuilds_hero', 0); }

  function reload() {
    heroes = {};
    index = null;
    queue = [];
    active = null;
    session = Date.now();
    status('Connecting...');
    request('index', function (error, data) {
      if (error || !data || !Array.isArray(data.heroes) || !data.ids) {
        return status('Could not load build data from GitHub Pages. Check your connection and press Reload.');
      }
      index = data;
      drawHeroGrid();
      footer();
      if (follow()) return;
      var hero = currentHero || remembered();
      if (hero) return showHero(hero);
      status('Choose your hero.');
      picking(true);
    });
  }

  function start() {
    if (!alive(find('TopBuilds'))) return log('panel missing from the layout');
    bridge = createBridge();
    find('TBHeroButton').SetPanelEvent('onactivate', function () {
      if (index) picking(!find('TopBuilds').BHasClass('tbPicking'));
    });
    find('TBReload').SetPanelEvent('onactivate', reload);
    find('TBWebsite').SetPanelEvent('onactivate', toggleWebsite);
    showWebsite = topPanel().GetAttributeInt('topbuilds_website', 0) === 1;
    styleChoice = topPanel().GetAttributeInt('topbuilds_style', 0);
    if (!STYLES[styleChoice]) styleChoice = 0;
    websiteButton(0);
    drawFilters([]);
    reload();
    watch();
  }

  $.Schedule(0.0, start);
})();
