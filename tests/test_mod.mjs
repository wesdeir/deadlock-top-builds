// Runs the real mod script against the real data page script, with a stand-in for the game's UI engine.
// Needs a generated feed in site/data (python feed/make_feed.py) and the layout (python mod/make_layout.py).
//   node tests/test_mod.mjs
// This proves the logic and the data protocol. It cannot prove the game's engine behaves like the stand-in.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8');
const SITE = 'https://example.test/top-builds/';
const modSource = read('mod/panorama/scripts/topbuilds.js').replace('__SITE_URL__', SITE)
  .replace('__LAYOUT_ID__', 'aaaaaaaaaaaa');
const pageSource = read('site/index.html').match(/<script>([\s\S]*?)<\/script>/)[1];
const layout = read('mod/panorama/layout/citadel_ui_build_selector.xml');

class Panel {
  constructor(type, id = '') { Object.assign(this, { type, id, classes: new Set(), children: [], parent: null, text: '', events: {}, attrs: {} }); }
  add(child) { child.parent = this; this.children.push(child); return child; }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  FindChildTraverse(id) { return this.all().find((p) => p.id === id) || null; }
  FindChildrenWithClassTraverse(c) { return this.all().filter((p) => p.classes.has(c)); }
  GetParent() { return this.parent; }
  AddClass(c) { this.classes.add(c); }
  BHasClass(c) { return this.classes.has(c); }
  SetHasClass(c, on) { on ? this.classes.add(c) : this.classes.delete(c); }
  SetPanelEvent(name, fn) { this.events[name] = fn; }
  RemoveAndDeleteChildren() { this.children = []; }
  SetAttributeInt(k, v) { this.attrs[k] = v; }
  GetAttributeInt(k, d) { return this.attrs[k] ?? d; }
}

// the panels the script looks up, built from the generated layout so a missing id or class fails the test
function panelsFromLayout() {
  const top = new Panel('Root');
  const context = top.add(new Panel('CitadelHeroBuildsSelector'));
  const stack = [context];
  const body = layout.slice(layout.indexOf('<CitadelHeroBuildsSelector>') + '<CitadelHeroBuildsSelector>'.length,
    layout.lastIndexOf('</CitadelHeroBuildsSelector>'));
  for (const m of body.matchAll(/<(\/?)([A-Za-z]+)((?:\s+[\w-]+="[^"]*")*)\s*(\/?)>/g)) {
    const [, closing, type, attrs, selfClosing] = m;
    if (closing) { stack.pop(); continue; }
    const attr = Object.fromEntries([...attrs.matchAll(/([\w-]+)="([^"]*)"/g)].map((a) => [a[1], a[2]]));
    const p = stack.at(-1).add(new Panel(type, attr.id || ''));
    (attr.class || '').split(/\s+/).filter(Boolean).forEach((c) => p.AddClass(c));
    p.text = attr.text || '';
    if (!selfClosing) stack.push(p);
  }
  // the detail pane comes from another layout file
  const idLabel = context.FindChildTraverse('BuildDetails').add(new Panel('Label'));
  idLabel.AddClass('BuildID');
  return { top, context, idLabel };
}

function game({ offline = false, data = (name) => read(`site/data/${name}.json`) } = {}) {
  let { top, context, idLabel } = panelsFromLayout();
  const timers = [];
  const activated = [];
  const logs = [];
  let now = 0;
  let titleHandler = null;
  let bridge = null;
  let page = null;
  let requests = 0;
  const stored = new Map();            // the data page's browser storage

  // the browser panel: loads the data page, and a new fragment on the same address fires hashchange
  function browse(url) {
    const [address, hash = ''] = url.split('#');
    assert.ok(address.startsWith(SITE + 'index.html?s='), 'unexpected address ' + address);
    if (offline) return;
    requests++;
    if (!page || page.address !== address) {
      const listeners = {};
      const location = { hash: '#' + hash };
      let title = '';
      page = { address, location, listeners };
      const sandbox = {
        location,
        window: { addEventListener: (n, fn) => { listeners[n] = fn; } },
        localStorage: { setItem: (k, v) => stored.set(k, v), getItem: (k) => stored.get(k) ?? null },
        document: {
          get title() { return title; },
          set title(v) {
            assert.ok(v.length <= 4096, 'title too long for the browser');
            assert.equal(v, v.trim().replace(/\s+/g, ' '), 'title would be changed by the browser');
            if (v !== title) { title = v; queueMicrotask(() => titleHandler(bridge, v)); }
          },
        },
        fetch: async (u) => {
          const name = u.match(/^data\/(\w+)\.json\?t=\d+$/)[1];
          try { const body = data(name); return { ok: true, text: async () => body }; }
          catch { return { ok: false, status: 404 }; }
        },
        JSON, Math, Number, Object, String, Date, Error, encodeURIComponent, decodeURIComponent,
      };
      vm.runInNewContext(pageSource, sandbox);
    } else {
      page.location.hash = '#' + hash;
      page.listeners.hashchange();
    }
  }

  const $ = {
    GetContextPanel: () => context,
    Msg: (s) => logs.push(s),
    Schedule: (s, fn) => timers.push({ at: now + s, fn }),
    CreatePanel: (type, parent, id) => {
      const p = parent.add(new Panel(type, id));
      if (type === 'CitadelHTMLPanel') { bridge = p; p.SetURL = (u) => queueMicrotask(() => browse(u)); }
      return p;
    },
    RegisterEventHandler: (name, panel, fn) => { assert.equal(name, 'HTMLTitle'); titleHandler = fn; },
    DispatchEvent: (name, panel) => activated.push(panel.id || [...panel.classes].join(' ')),
  };
  const run = () => vm.runInNewContext(modSource, { $, Date, JSON, Math, Number, String, Array, encodeURIComponent, decodeURIComponent });
  async function advance(seconds) {
    const end = now + seconds;
    for (;;) {
      for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r));
      timers.sort((a, b) => a.at - b.at);
      if (!timers.length || timers[0].at > end) break;
      const t = timers.shift();
      now = t.at;
      t.fn();
    }
    now = end;
  }
  const el = (id) => context.FindChildTraverse(id);
  const rows = () => el('TBList').children;
  const rowText = (r) => r.children.map((c) => c.text).join(' / ');
  const press = (p) => p.events.onactivate();
  // what the game's own build list is showing
  const listed = (...names) => {
    el('HeroBuildList').RemoveAndDeleteChildren();
    for (const name of names) {
      const label = el('HeroBuildList').add(new Panel('Label'));
      label.AddClass('BuildName');
      label.text = name;
    }
  };
  const setData = (fn) => { data = fn; };
  // close and open the build browser again: a new script run, with the game's panels still there
  const reopen = async () => {
    el('TopBuilds').children = el('TopBuilds').children.filter((c) => c.id !== 'TBBridge');
    run(); await advance(5);
  };
  return { setData, reopen, stored, run, advance, el, rows, rowText, press, listed, idLabel, activated, logs, context, top, requests: () => requests };
}

const feedIndex = JSON.parse(read('site/data/index.json'));
const heroFile = (id) => JSON.parse(read(`site/data/${id}.json`));
const idOf = (name) => feedIndex.heroes.find((h) => h[1] === name)[0];
const pick = (g, name) => g.press(g.el('TBHeroGrid').children.find((b) => b.children[0].text === name));
let passed = 0;
async function test(name, fn) { await fn(); passed++; console.log('ok -', name); }

await test('first open loads the index and offers every hero', async () => {
  const g = game(); g.run(); await g.advance(5);
  assert.equal(g.el('TBHeroGrid').children.length, feedIndex.heroes.length);
  assert.ok(g.el('TopBuilds').BHasClass('tbPicking'));
  assert.match(g.el('TBFooter').text, /Updated \d{4}-\d\d-\d\d/);
});

await test('every hero loads and lists exactly its builds', async () => {
  const g = game(); g.run(); await g.advance(5);
  for (const [id, name, count] of feedIndex.heroes) {
    pick(g, name); await g.advance(2);
    assert.equal(g.el('TBHeroName').text, name);
    assert.equal(g.rows().length, count, name);
    assert.equal(g.rows().length, heroFile(id).builds.length);
  }
});

await test('clicking a build searches for its BuildID in the game browser', async () => {
  const g = game(); g.run(); await g.advance(5);
  pick(g, 'Vyper'); await g.advance(2);
  g.press(g.rows()[0]);
  assert.equal(g.el('SearchTextEntry').text, String(heroFile(idOf('Vyper')).builds[0].id));
  assert.equal(g.activated.length, 2);
  assert.match(g.activated[0], /PublicBuilds/);
  assert.equal(g.activated[1], 'RefreshButton');
});

await test('the hero follows the build shown in the game, and a manual pick is not overridden', async () => {
  const g = game(); g.run(); await g.advance(5);
  g.idLabel.text = 'BuildID: ' + heroFile(idOf('Paradox')).builds[0].id;
  await g.advance(3);
  assert.equal(g.el('TBHeroName').text, 'Paradox');
  pick(g, 'Vyper'); await g.advance(3);
  assert.equal(g.el('TBHeroName').text, 'Vyper');
});

await test('the default build in the game list names the hero, before it is even picked', async () => {
  const g = game(); g.listed('some build', 'Default Vyper<br>Build'); g.run(); await g.advance(5);
  assert.equal(g.el('TBHeroName').text, 'Vyper');
  assert.ok(g.rows().length > 0);
  g.listed('Default Mo & Krill Build'); await g.advance(3);
  assert.equal(g.el('TBHeroName').text, 'Mo & Krill');
});

await test('a hero named by clearly more listed builds is detected, a tie is not', async () => {
  const g = game(); g.run(); await g.advance(5);
  g.listed('Vyper tempo', 'Paradox counter'); await g.advance(2);
  assert.equal(g.el('TBHeroName').text, 'Choose hero');
  g.listed('FaxFox Vyper', 'hybrid VYPER', 'vyper brick', 'anti Haze', 'Sevenfold'); await g.advance(2);
  assert.equal(g.el('TBHeroName').text, 'Vyper');
});

await test("another hero's builds can be browsed but are not searched for", async () => {
  const g = game(); g.listed('Default Vyper Build'); g.run(); await g.advance(5);
  pick(g, 'Paradox'); await g.advance(3);
  assert.match(g.el('TBStatus').text, /You are playing Vyper. Switch to Paradox/);
  g.press(g.rows()[0]);
  assert.equal(g.activated.length, 0);
  assert.equal(g.el('SearchTextEntry').text, '');
  assert.equal(g.el('TBHeroName').text, 'Paradox');
  pick(g, 'Vyper'); await g.advance(3);
  g.press(g.rows()[0]);
  assert.equal(g.activated.at(-1), 'RefreshButton');
});

await test('website builds are hidden until asked for, and the choice is kept', async () => {
  const id = idOf('Vyper');
  const entry = (n, players, extra = {}) => ({ id: n, name: 'build ' + n, author: 'a', players, matches: players, wr: 50, updated: '2026-01-01', ...extra });
  const file = JSON.stringify({ builds: [entry(1, 30), entry(2, 10)], website: [entry(3, 20, { site: 'bots.gg' })] });
  const g = game({ data: (n) => n === String(id) ? file : read(`site/data/${n}.json`) });
  g.run(); await g.advance(5); pick(g, 'Vyper'); await g.advance(3);
  const names = () => g.rows().map((r) => r.children[0].text);
  const hidden = () => g.el('TBWebsite').BHasClass('tbNone');
  assert.deepEqual(names(), ['1. build 1', '2. build 2']);
  assert.ok(!hidden());
  assert.equal(g.el('TBWebsiteLabel').text, 'Show website builds (1)');
  g.press(g.el('TBWebsite'));
  assert.deepEqual(names(), ['1. build 1', '2. build 3', '3. build 2']);
  assert.match(g.rowText(g.rows()[1]), /Website build: bots\.gg/);
  assert.equal(g.el('TBWebsiteLabel').text, 'Hide website builds (1)');
  g.el('TopBuilds').children = g.el('TopBuilds').children.filter((c) => c.id !== 'TBBridge');
  g.run(); await g.advance(5);
  assert.equal(g.rows().length, 3);
  g.press(g.el('TBWebsite'));
  assert.equal(g.rows().length, 2);
});

await test('the website button is not shown when there is nothing to show, including with older data', async () => {
  const id = idOf('Vyper');
  const g = game({ data: (n) => n === String(id) ? JSON.stringify({ builds: [] }) : read(`site/data/${n}.json`) });
  g.run(); await g.advance(5); pick(g, 'Vyper'); await g.advance(3);
  assert.ok(g.el('TBWebsite').BHasClass('tbNone'));
  assert.match(g.el('TBStatus').text, /No popular recent builds/);
});

await test('player-written text cannot become tokens or markup', async () => {
  const id = idOf('Vyper');
  const evil = { id: 5, name: '#Citadel_x {s:y} <b>hi</b> 100% | “ü” 中文', author: '{d:z}', players: 1, matches: 1, wr: 0, updated: '2026-01-01' };
  const g = game({ data: (n) => n === String(id) ? JSON.stringify({ builds: [evil, { ...evil, id: 'x' }] }) : read(`site/data/${n}.json`) });
  g.run(); await g.advance(5); pick(g, 'Vyper'); await g.advance(3);
  assert.equal(g.rows().length, 1);
  const text = g.rowText(g.rows()[0]);
  assert.doesNotMatch(text, /[{}<>]|#Citadel/);
  assert.match(text, /100% \| “ü” 中文/);
});

await test('a missing hero file says so', async () => {
  const g = game({ data: (n) => { if (n === 'index') return read('site/data/index.json'); throw new Error('gone'); } });
  g.run(); await g.advance(5); pick(g, 'Vyper'); await g.advance(3);
  assert.match(g.el('TBStatus').text, /Could not load builds \(data page error: HTTP 404\)/);
});

await test('offline gives up with a message instead of looping', async () => {
  const g = game({ offline: true }); g.run(); await g.advance(120);
  assert.match(g.el('TBStatus').text, /Could not load build data/);
});

await test('reopening the browser returns to the last hero', async () => {
  const g = game(); g.run(); await g.advance(5); pick(g, 'Paradox'); await g.advance(3);
  g.el('TBList').RemoveAndDeleteChildren(); g.el('TBHeroName').text = '';
  g.el('TopBuilds').children = g.el('TopBuilds').children.filter((c) => c.id !== 'TBBridge');
  g.run(); await g.advance(5);
  assert.equal(g.el('TBHeroName').text, 'Paradox');
  assert.ok(g.rows().length > 0);
});

const file = (id, builds, website) => (n) =>
  n === String(id) ? JSON.stringify(website ? { builds, website } : { builds }) : read(`site/data/${n}.json`);
const sample = (id, extra = {}) => ({ id, name: 'build ' + id, author: 'a', players: 100 - id, matches: 200, wr: 56.3,
  updated: '2026-01-01', ...extra });
const withIndex = (changes, rest = (n) => read(`site/data/${n}.json`)) => (n) =>
  n === 'index' ? JSON.stringify({ ...JSON.parse(read('site/data/index.json')), ...changes }) : rest(n);

await test('win rate shows as a verdict, with warnings, creator rank and where it was copied from', async () => {
  const builds = [
    sample(1, { verdict: 'above', average: 50.1, author_rank: 'Eternus 3', style: 'spirit', around: ['Split Shot'] }),
    sample(2, { verdict: 'below', average: 60, pre_patch: true, removed: 2, claims_wr: true, copy_of: 'Original <b>' }),
    sample(3, { verdict: 'close', average: 56 }),
    sample(4, { verdict: null, average: null, matches: 12, removed: 0, pre_patch: false }),
  ];
  const g = game({ data: withIndex({ patch: '2026-11-26' }, file(idOf('Vyper'), builds)) });
  g.run(); await g.advance(8); pick(g, 'Vyper'); await g.advance(3);
  const [a, b, c, d] = g.rows().map(g.rowText);
  assert.match(a, /by a {2}\| {2}Eternus 3 \/ Spirit {2}\| {2}Built around Split Shot \/ Win rate above average: 56\.3% \(other builds 50\.1%\)/);
  assert.match(b, /Win rate below average/);
  assert.match(b, /Not updated since the 11-26 patch {2}\| {2}Uses 2 removed items {2}\| {2}Title claims a win rate/);
  assert.match(b, /Copied from Original b/);
  assert.match(c, /too close to tell/);
  assert.doesNotMatch(c, /56\.3%/);
  assert.match(d, /too few matches to judge/);
  assert.doesNotMatch(d, /patch|removed|% win/);
  assert.match(g.el('TBFooter').text, /Latest game patch: 2026-11-26/);
});

await test('data from before this version still reads the old way', async () => {
  const g = game({ data: file(idOf('Vyper'), [sample(1)]) }); g.run(); await g.advance(5); pick(g, 'Vyper'); await g.advance(3);
  assert.match(g.rowText(g.rows()[0]), /56\.3% win/);
  assert.doesNotMatch(g.rowText(g.rows()[0]), /Win rate|patch/);
  assert.ok(g.el('TBFilters').BHasClass('tbNone'));
});

await test('playstyle filters narrow the list, include website builds when shown, and are remembered', async () => {
  const builds = [sample(1, { style: 'gun' }), sample(2, { style: 'spirit' }), sample(3, { style: null })];
  const g = game({ data: file(idOf('Vyper'), builds, [sample(4, { style: 'spirit', site: 'bots.gg' })]) });
  g.run(); await g.advance(5); pick(g, 'Vyper'); await g.advance(3);
  const buttons = () => g.el('TBFilters').children;
  const names = () => g.rows().map((r) => r.children[0].text);
  assert.deepEqual(buttons().map((x) => x.children[0].text), ['All 3', 'Gun 1', 'Spirit 1', 'Hybrid 0']);
  g.press(buttons()[2]);
  assert.deepEqual(names(), ['1. build 2']);
  assert.ok(buttons()[2].BHasClass('tbChosen'));
  g.press(g.el('TBWebsite'));
  assert.deepEqual(names(), ['1. build 2', '2. build 4']);
  g.press(buttons()[3]);
  assert.equal(g.rows().length, 0);
  assert.match(g.el('TBStatus').text, /No popular hybrid builds/);
  await g.reopen();
  assert.ok(buttons()[3].BHasClass('tbChosen'));
});

await test('a changed game layout is announced', async () => {
  for (const [layout, warned] of [['aaaaaaaaaaaa', false], ['bbbbbbbbbbbb', true], [null, false]]) {
    const g = game({ data: withIndex({ layout }) }); g.run(); await g.advance(8);
    assert.equal(/Look for a newer Top Builds/.test(g.el('TBFooter').text), warned, String(layout));
  }
});

await test('the last good copy is used when a later download fails', async () => {
  const g = game(); g.run(); await g.advance(8); pick(g, 'Vyper'); await g.advance(3);
  const before = g.rows().length;
  g.setData(() => { throw new Error('down'); });
  g.press(g.el('TBReload')); await g.advance(20);
  assert.equal(g.rows().length, before);
  assert.match(g.el('TBFooter').text, /Updated \d{4}/);
});

console.log(`${passed} tests passed`);

