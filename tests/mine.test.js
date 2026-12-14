#!/usr/bin/env node
/*
 * "My collection": the Owned / More than one copy / Absent dimension, the coverage per console and the list of absent titles.
 *
 *   python3 tests/make_synthetic.py dist/synthetic
 *   python3 build_dataset.py --db dist/synthetic/romdb.db --version-json dist/synthetic/version.json --local --out dist/synthetic/dataset.local.json.gz
 *   node tests/mine.test.js dist/synthetic [rounds]
 *
 * Runs on an invented catalogue and an invented card. The card is matched by inventory.py, and the result is loaded into the database as
 * a table my_collection(slug, copies), so every number has two independent answers to agree with: one worked out here by walking the
 * entries (the definition in words), and one from SQL where the slice has an exact query.
 *   - with no collection the engine has exactly the filters it had; with one, it has one more
 *   - a damaged answer from the server is refused
 *   - the filter's counts, the visible entries and links, and cross-tab cells, over random slices that combine it with other filters
 *   - the coverage table's entry columns against the query the view prints, and its title columns against titles regrouped here from
 *     the raw titles
 *   - the absent list against the rules the view states
 *   - the filter survives being written to an address and read back, and a link that names it is skipped when no collection is loaded
 *   - nothing the new view, the new chips or the new filter draw holds a download locator, a link or a way to open or export anything
 */
const fs = require('fs'), vm = require('vm'), zlib = require('zlib'), path = require('path'), os = require('os'), assert = require('assert'), cp = require('child_process');
const { DatabaseSync } = require('node:sqlite');

const dir = process.argv[2], rounds = +process.argv[3] || 150;
if (!dir) { console.error('usage: node tests/mine.test.js <synthetic dir> [rounds]'); process.exit(2); }
const root = path.join(__dirname, '..'), jsDir = path.join(root, 'web', 'js');
const ok = msg => console.log('ok  ', msg);

// ---- the whole local page's script, with just enough of a browser around it to load and draw into strings
const inert = () => new Proxy(function () {}, { get: (t, k) => (k === Symbol.toPrimitive ? () => '' : k === 'length' ? 0 : inert()), apply: () => inert(), construct: () => inert() });
const App0 = {};
const files = fs.readdirSync(jsDir).filter(f => f.endsWith('.js')).sort();
const ctx = vm.createContext({ window: { ROMGI: { mode: 'local', data: '' }, addEventListener() {}, matchMedia: () => ({ addEventListener() {} }) }, document: inert(), navigator: {}, location: { hash: '' },
  history: {}, localStorage: { getItem: () => null, setItem() {} }, console, performance, TextDecoder, setTimeout, clearTimeout, Intl, structuredClone, requestAnimationFrame: () => 0, cancelAnimationFrame() {},
  matchMedia: () => ({ addEventListener() {} }), MutationObserver: inert(), IntersectionObserver: inert(), innerWidth: 1400, innerHeight: 900, fetch: () => Promise.reject(new Error('no network in tests')),
  addEventListener() {}, removeEventListener() {}, Uint8Array, Uint16Array, Uint32Array, Int16Array, Int32Array, Float32Array, Float64Array, App0 });
vm.runInContext(files.map(f => fs.readFileSync(path.join(jsDir, f), 'utf8')).join('\n') + '\nObject.assign(App0, { App, prepare, Slicer, Url, Hooks, Mine, attachOwned, detachOwned, mineCoverage, mineAbsent, mineSql, entryCells, DEFAULT_UI, TABS, GROUPS });', ctx);
const api = App0, App = api.App;

const raw = JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(dir, 'dataset.local.json.gz'))).toString('utf8'));
const D = api.prepare(raw), E = D.E, L = D.L;
App.D = D;

// ---- the card, matched by inventory.py, as { slug: copies }; and the same thing as a table beside the catalogue
const matched = JSON.parse(cp.execFileSync('python3', ['-c', `
import inventory, json, sqlite3, sys
db, inv = sys.argv[1], sys.argv[2]
slugs = [r[0] for r in sqlite3.connect(db).execute("SELECT slug FROM entries ORDER BY slug")]
res = inventory.match(inventory.read(inv), inventory.Catalogue.from_db(db, slugs))
print(json.dumps({slugs[i]: c for i, c in res["own"].items()}))`, path.join(dir, 'romdb.db'), path.join(dir, 'inventory.tsv')], { cwd: root, encoding: 'utf8' }));
const slugAt = new Map(Array.from({ length: E.n }, (_, i) => [D.slugOf(i), i]));
const pairs = Object.entries(matched).map(([slug, c]) => { assert.ok(slugAt.has(slug), `inventory.py matched an entry the dataset does not have: ${slug}`); return [slugAt.get(slug), c]; });
const copiesOf = new Map(pairs);
assert.ok(pairs.length > 40 && pairs.some(p => p[1] > 1), 'the invented card should own several dozen entries, one of them twice');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'mine-')), dbCopy = path.join(tmp, 'romdb.db');
fs.copyFileSync(path.join(dir, 'romdb.db'), dbCopy);
const db = new DatabaseSync(dbCopy);
db.exec('CREATE TABLE my_collection (slug TEXT PRIMARY KEY, copies INTEGER NOT NULL)');
{ const ins = db.prepare('INSERT INTO my_collection VALUES (?, ?)'); for (const [slug, c] of Object.entries(matched)) ins.run(slug, c); }
const one = sql => Object.values(db.prepare(sql).get())[0];
process.on('exit', () => { try { db.close(); fs.rmSync(tmp, { recursive: true, force: true }); } catch { /* nothing to tidy */ } });

// ---- no collection: the engine is the one it was
const before = new api.Slicer(D);
assert.ok(!before.byId.own && before.facets.every(f => f.group !== 'mine'), 'a filter for a collection exists although none is loaded');
const idsBefore = before.facets.map(f => f.id).join(',');
assert.strictEqual(idsBefore, 'brand,plat,reg,flag,ini,avail,nl,ra,art,ser,grp,src,type,fmt,deliv,coll,pack,sz', 'the filters without a collection are not the ones the explorer had');
const baseBefore = JSON.stringify(before.facets.map(f => Array.from(before.base.entries[f.id])));
ok('with no inventory loaded the engine has exactly the 18 filters it had');

// ---- a damaged answer is refused and leaves nothing behind
for (const [bad, why] of [[[[0, 1]], 'another catalogue size'], [[[E.n, 1]], 'a position past the end'], [[[3, 1], [3, 1]], 'an entry twice'], [[[3, 0]], 'no copies'], [[[1.5, 1]], 'a fraction'], ['x', 'not a list']]) {
  assert.throws(() => api.attachOwned(D, bad, why === 'another catalogue size' ? E.n + 1 : E.n), /different catalogue/, why);
  assert.ok(!D.own, `${why}: something was attached`);
}
api.Mine.take({ loaded: true, n: E.n + 1, own: [] });
assert.ok(!D.own && !api.Mine.state.loaded && /different catalogue/.test(api.Mine.error), 'the page took a collection matched against another catalogue');
ok('an answer for another catalogue, out of range, repeated or without copies is refused');

// ---- with one: one more filter, the others untouched
api.Mine.take({ loaded: true, n: E.n, own: pairs, name: 'inventory.tsv', records: 76, platforms: {}, unknown: {}, ambiguous: [], unmatched: [] });
assert.ok(D.own && api.Mine.state.loaded && !api.Mine.error);
const S = new api.Slicer(D);
App.S = S;
assert.strictEqual(S.facets.map(f => f.id).filter(id => id !== 'own').join(','), idsBefore);
assert.strictEqual(JSON.stringify(S.facets.filter(f => f.id !== 'own').map(f => Array.from(S.base.entries[f.id]))), baseBefore, 'loading a collection changed another filter\'s counts');
const own = S.byId.own, OWNED = 0, COPIES = 1, ABSENT = 2;
const isVal = (i, v) => (v === OWNED ? copiesOf.has(i) : v === COPIES ? (copiesOf.get(i) || 0) > 1 : !copiesOf.has(i));          // the definition, from inventory.py's answer alone
{
  const c = Array.from(S.base.entries.own), nOwn = pairs.length, nDup = pairs.filter(p => p[1] > 1).length;
  assert.deepStrictEqual(c.slice(0, 3), [nOwn, nDup, E.n - nOwn]);
  assert.deepStrictEqual(c.slice(0, 3), [one('SELECT COUNT(*) FROM my_collection'), one('SELECT COUNT(*) FROM my_collection WHERE copies > 1'), one('SELECT COUNT(*) FROM entries WHERE slug NOT IN (SELECT slug FROM my_collection)')]);
  const cl = Array.from(S.base.links.own);
  assert.deepStrictEqual(cl.slice(0, 3), [0, 1, 2].map(v => { let n = 0; for (let l = 0; l < L.n; l++) if (isVal(L.eo[l], v)) n++; return n; }));
  ok(`unfiltered: ${nOwn} owned, ${nDup} of them more than once, ${E.n - nOwn} absent, by walking the entries and by SQL; link counts too`);
}

// ---- random slices
let seed = 20261213;
const rnd = () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
const pick = a => a[Math.floor(rnd() * a.length)];
const shuffle = a => { a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
const OWN_SQL = ['e.slug IN (SELECT slug FROM my_collection)', 'e.slug IN (SELECT slug FROM my_collection WHERE copies > 1)', 'e.slug NOT IN (SELECT slug FROM my_collection)'];
/** Does entry i pass the collection filter as it is set? The same reading every filter has: any of the included values, none of the excluded. */
const passOwn = (i, s) => !s || ((!s.inc.size || (s.mode === 'all' && s.inc.size > 1 ? [...s.inc].every(v => isVal(i, v)) : [...s.inc].some(v => isVal(i, v)))) && ![...s.exc].some(v => isVal(i, v)));
const ownSql = s => {
  const out = [];
  if (s && s.inc.size) out.push('(' + [...s.inc].map(v => OWN_SQL[v]).join(' OR ') + ')');
  if (s && s.exc.size) out.push('NOT (' + [...s.exc].map(v => OWN_SQL[v]).join(' OR ') + ')');
  return out;
};
let checks = 0, sqlChecks = 0, withOwn = 0;
const same = (got, want, what) => { checks++; assert.strictEqual(got, want, `${what}\n  state ${JSON.stringify(S.serialize())}`); };
for (let round = 0; round < rounds; round++) {
  const state = { grain: rnd() < 0.5 ? 'entries' : 'links', q: rnd() < 0.3 ? pick(['quest', '-beta', 'lantern', 'tin parade', '"(usa)"']) : '', f: {} };
  for (const f of shuffle(S.facets.filter(x => x.id !== 'own')).slice(0, Math.floor(rnd() * 4))) {
    const s = { inc: new Set(), exc: new Set(), mode: 'any' }, size = f.n + (f.noneExtra ? 1 : 0);
    for (let k = 0, nv = 1 + Math.floor(rnd() * 3); k < nv; k++) {
      let v = Math.floor(rnd() * size);
      if (f.skip0 && v === 0) v = 1;
      if (f.id === 'flag' && v === f.n) v = 0;                 // "No flags" has no exact SQL
      if (rnd() < 0.2 && !s.inc.has(v)) s.exc.add(v); else if (!s.exc.has(v)) s.inc.add(v);
    }
    state.f[f.id] = s;
  }
  // first without the collection filter: what the other filters leave (that part of the engine is tests/engine.test.js's business)
  S.state = state; S.changed();
  const visE = Array.from(S.visIdx('entries')), visL = Array.from(S.visIdx('links'));
  const ce = S.conds('e').out, cl = S.conds('l').out, exact = S.sql().exact, A = a => (a.length ? a.join(' AND ') : '1 = 1');
  let s = null;
  if (rnd() < 0.75) {
    s = { inc: new Set(), exc: new Set(), mode: 'any' };
    for (let k = 0, nv = 1 + Math.floor(rnd() * 2); k < nv; k++) { const v = Math.floor(rnd() * 3); if (rnd() < 0.3 && !s.inc.has(v)) s.exc.add(v); else if (!s.exc.has(v)) s.inc.add(v); }
    S.state.f.own = s; S.changed(); withOwn++;
  }
  const linkActive = cl.length > 0;
  // visible entries and links
  const wantE = visE.filter(i => passOwn(i, s)), wantL = visL.filter(l => passOwn(L.eo[l], s));
  same(S.res.nVisE, wantE.length, `round ${round}: visible entries`);
  same(S.res.nVisL, wantL.length, `round ${round}: visible links`);
  same(JSON.stringify(Array.from(S.visIdx('entries'))), JSON.stringify(wantE), `round ${round}: which entries`);
  if (exact) {
    const ex = linkActive ? [`e.slug IN (SELECT l.entry FROM links l WHERE ${A(cl)})`] : [];
    same(S.res.nVisE, one(`SELECT COUNT(*) FROM entries e WHERE ${A([...ce, ...ownSql(s), ...ex])}`), `round ${round}: visible entries against SQL`);
    same(S.res.nVisL, one(`SELECT COUNT(*) FROM links l JOIN entries e ON e.slug = l.entry WHERE ${A([...ce, ...cl, ...ownSql(s)])}`), `round ${round}: visible links against SQL`);
    sqlChecks += 2;
  }
  // the filter's own counts follow every other filter and not itself
  const counts = Array.from(S.counts('own')).slice(0, 3);
  const wantCounts = [0, 1, 2].map(v => (state.grain === 'entries' ? visE.filter(i => isVal(i, v)).length : visL.filter(l => isVal(L.eo[l], v)).length));
  same(JSON.stringify(counts), JSON.stringify(wantCounts), `round ${round}: the filter's counts (${state.grain})`);
  // as a pivot dimension, against platform and against source
  for (const [other, measure] of [['plat', 'entries'], ['plat', 'links'], ['src', 'links'], ['ra', 'entries']]) {
    const x = S.crosstab('own', other, measure), of = S.byId[other];
    for (let k = 0; k < 3; k++) {
      const v = Math.floor(rnd() * 3), b = Math.floor(rnd() * of.n);
      const want = measure === 'entries' ? wantE.filter(i => isVal(i, v) && of.col[i] === b).length
        : wantL.filter(l => isVal(L.eo[l], v) && (of.level === 'l' ? of.col[l] : of.col[L.eo[l]]) === b).length;
      same(x.cells[v * x.nc + b], want, `round ${round}: cell ${['owned', 'copies', 'absent'][v]} x ${other}[${b}] ${measure}`);
    }
    const flip = S.crosstab(other, 'own', measure), v = Math.floor(rnd() * 3), b = Math.floor(rnd() * of.n);
    same(flip.cells[b * flip.nc + v], x.cells[v * x.nc + b], `round ${round}: the same cell with the axes swapped`);
  }
  for (const m of ['entries', 'links']) {
    S.cache = {}; const quick = JSON.stringify(Array.from(S.groupBy('own', m)));
    S.cache = {}; S._noFast = true; const slow = JSON.stringify(Array.from(S.groupBy('own', m))); S._noFast = false; S.cache = {};
    same(quick, slow, `round ${round}: one-dimension fast path against the general path (${m})`);
  }
  // coverage: entry columns against the query the view prints; title columns against titles regrouped from the raw titles
  if (round % 3 === 0) {
    const cov = api.mineCoverage(S), q = api.mineSql(S);
    const ADDON = ['(dlc', '(addon', '(update', '(theme'], famKey = i => `${E.platform[i]}|${E.title[i].replace(/\s*[\(\[][^\)\]]*[\)\]]/g, '').replace(/\s+/g, ' ').trim().toLowerCase()}|${ADDON.some(t => E.title[i].toLowerCase().includes(t)) ? 1 : 0}`;
    const ownedTitles = new Set(pairs.map(p => famKey(p[0])));
    const want = D.dims.platforms.map(() => ({ titles: new Set(), owned: new Set(), entries: 0, ownedEntries: 0, copies: 0 }));
    for (const i of visE) {                                   // the slice without the collection filter
      const w = want[E.platform[i]], k = famKey(i);
      w.entries++; if (copiesOf.has(i)) { w.ownedEntries++; w.copies += copiesOf.get(i); }
      w.titles.add(k); if (ownedTitles.has(k)) w.owned.add(k);
    }
    same(JSON.stringify(cov), JSON.stringify(want.map(w => ({ titles: w.titles.size, owned: w.owned.size, entries: w.entries, ownedEntries: w.ownedEntries, copies: w.copies }))), `round ${round}: coverage per console`);
    if (q.exact) {
      const rows = Object.fromEntries(db.prepare(q.text.replace(/;\s*$/, '')).all().map(r => [r.platform, r]));
      D.dims.platforms.forEach((p, v) => {
        const r = rows[p.id] || { entries: 0, owned: 0, copies: 0 };
        same(JSON.stringify([cov[v].entries, cov[v].ownedEntries, cov[v].copies]), JSON.stringify([r.entries, r.owned, r.copies]), `round ${round}: ${p.id} against the printed query`);
        sqlChecks++;
      });
    }
    // the absent list of a random console, against the rules the view states
    const plat = Math.floor(rnd() * D.dims.platforms.length), got = api.mineAbsent(S, plat, 1e9);
    const LESSER = ['(demo', '(trial', '(beta', '(proto', '(sample', '(unl', '(aftermarket', '(pirate', '(alt', '[b]'], lesser = i => LESSER.some(t => E.title[i].toLowerCase().includes(t));
    const fams = new Map();
    for (const i of visE) {
      if (E.platform[i] !== plat) continue;
      const k = famKey(i);
      if (ownedTitles.has(k) || k.endsWith('|1')) continue;
      const x = fams.get(k) || fams.set(k, { ran: 0, nsrc: 0, proper: false, members: [] }).get(k);
      x.members.push(i); x.ran = Math.max(x.ran, E.ran[i]); x.nsrc = Math.max(x.nsrc, E.nsrc[i]); if (!lesser(i)) x.proper = true;
    }
    const wantList = [...fams.values()].filter(x => x.proper);
    same(got.total, wantList.length, `round ${round}: how many absent games on ${D.dims.platforms[plat].id}`);
    same(JSON.stringify(got.rows.map(r => [r.ran, r.nsrc]).sort()), JSON.stringify(wantList.map(x => [x.ran, x.nsrc]).sort()), `round ${round}: their achievements and sources`);
    for (let k = 1; k < got.rows.length; k++) { const a = got.rows[k - 1], b = got.rows[k]; assert.ok(a.ran > b.ran || (a.ran === b.ran && (a.nsrc > b.nsrc || (a.nsrc === b.nsrc && a.i < b.i))), `round ${round}: the absent list is out of order at ${k}`); }
    for (const r of got.rows) {
      assert.ok(!copiesOf.has(r.i) && !ownedTitles.has(famKey(r.i)), `round ${round}: an owned title is listed as absent`);
      assert.ok(visE.includes(r.i) && E.platform[r.i] === plat, `round ${round}: a title from outside the slice or the console is listed`);
    }
    checks += 2;
  }
}
ok(`${rounds} random slices (${withOwn} with the collection filter set): ${checks.toLocaleString()} comparisons with the definition, ${sqlChecks.toLocaleString()} of them also with SQL`);

// ---- the cases the invented catalogue was written for
S.state = { grain: 'entries', q: '', f: {} }; S.changed();
{
  const n64 = D.dims.platforms.findIndex(p => p.id === 'n64'), top = api.mineAbsent(S, n64, 5);
  assert.strictEqual(D.titleShown(top.rows[0].i), 'Tin Parade 64'); assert.strictEqual(top.rows[0].ran, 140);
  const gba = D.dims.platforms.findIndex(p => p.id === 'gba'), all = api.mineAbsent(S, gba, 1e9).rows.map(r => D.titleShown(r.i));
  assert.ok(!all.includes('Nettle Almanac') && !all.includes('Pebble Sonata'), 'a title the card holds is listed as absent');
  assert.ok(all.includes('Twin Kites'), 'a title whose only file was ambiguous must stay absent');
  assert.ok(all.every(t => !/\((DLC|Beta)\)/.test(t)), 'the list shows a DLC or a beta as the edition that stands for a game');
  const cov = api.mineCoverage(S);
  assert.ok(cov[gba].owned > 0 && cov[gba].owned < cov[gba].titles && cov[gba].ownedEntries <= cov[gba].copies);
  S.state.f.own = { inc: new Set([ABSENT]), exc: new Set(), mode: 'any' }; S.changed();
  assert.deepStrictEqual(api.mineCoverage(S), cov, 'filtering to Absent changed the coverage it is meant to explain');
  assert.deepStrictEqual(api.mineAbsent(S, n64, 5), top);
  ok('the most notable absent title leads its console; owned titles are never listed; an ambiguous file owns nothing; the view does not follow its own filter');
}

// ---- links
{
  App.ui = JSON.parse(JSON.stringify(api.DEFAULT_UI)); App.ui.view = 'browse'; App.sel = null; App.saveUI = () => {}; api.Url.enabled = true;
  for (const [st, text] of [[{ inc: [ABSENT], exc: [] }, 'f.own=absent'], [{ inc: [OWNED, ABSENT], exc: [] }, 'f.own=owned,absent'], [{ inc: [], exc: [COPIES] }, 'x.own=copies'], [{ inc: [OWNED], exc: [COPIES] }, 'f.own=owned&x.own=copies']]) {
    S.state = { grain: 'entries', q: '', f: { own: { inc: new Set(st.inc), exc: new Set(st.exc), mode: 'any' }, plat: { inc: new Set([0]), exc: new Set(), mode: 'any' } } }; S.changed();
    const want = JSON.stringify(S.serialize()), hash = '#' + api.Url.encode();
    assert.ok(hash.includes(text), `${hash} should say ${text}`);
    S.state = { grain: 'links', q: '', f: {} };
    assert.strictEqual(api.Url.apply(api.Url.parse(hash)), 0);
    assert.strictEqual(JSON.stringify(S.serialize()), want, `the slice changed on the way: ${hash}`);
  }
  for (let v = 0; v < 3; v++) assert.strictEqual(own.untok(own.tok(v)), v);
  assert.strictEqual(own.untok('mine'), -1);
  App.S = before; before.state = { grain: 'entries', q: '', f: {} };
  assert.strictEqual(api.Url.apply(api.Url.parse('#browse?f.own=absent&f.plat=gba')), 1, 'with no collection, a link that names the filter should count one part as not here');
  assert.deepStrictEqual(Object.keys(before.state.f), ['plat']);
  App.S = S;
  ok('the filter is written as f.own=owned, copies or absent and reads back as itself; without a collection that part of a link is skipped and counted');
}

// ---- what the new parts of the page draw
{
  const con = new DatabaseSync(path.join(dir, 'romdb.db'), { readOnly: true }), locators = new Set();
  for (const r of con.prepare('SELECT url, filename, host, source_url, torrent_infohash, torrent_file_path FROM links').all()) for (const v of Object.values(r)) if (v) locators.add(v);
  for (const r of con.prepare('SELECT infohash, magnet FROM torrents').all()) for (const v of Object.values(r)) if (v) locators.add(v);
  const linkNames = new Set(con.prepare('SELECT name FROM links').all().map(r => r.name)), titles = new Set(E.title);
  con.close();
  assert.ok(locators.size > 1000 && [...locators].every(x => x.includes('LOCATOR')), 'the invented catalogue should mark every locator');
  assert.ok(JSON.stringify(raw.dims.packs).includes('LOCATOR'), 'the local dataset should hold a magnet, or this check proves nothing');
  const drawn = [];
  const draw = () => { const el = { innerHTML: '' }; App.views.mine.render(el); drawn.push(el.innerHTML); return el.innerHTML; };
  const res = JSON.parse(cp.execFileSync('python3', ['-c', `
import inventory, json, sqlite3, sys, serve
db, inv = sys.argv[1], sys.argv[2]
serve.State.db = db
serve.State.slugs = json.loads(sys.stdin.read())
print(json.dumps(serve.load_inventory(inventory.read(inv), "inventory.tsv")))`, path.join(dir, 'romdb.db'), path.join(dir, 'inventory.tsv')], { cwd: root, encoding: 'utf8', input: JSON.stringify(Array.from({ length: E.n }, (_, i) => D.slugOf(i))) }));
  assert.deepStrictEqual(res.own.map(p => p.join(':')).sort(), pairs.map(p => p.join(':')).sort(), 'the server numbers the entries as the page does');
  api.Mine.take(res);
  App.ui = JSON.parse(JSON.stringify(api.DEFAULT_UI)); App.ui.view = 'mine';
  for (const f of [{}, { own: { inc: new Set([ABSENT]), exc: new Set(), mode: 'any' } }, { plat: { inc: new Set([1]), exc: new Set(), mode: 'any' }, src: { inc: new Set([0]), exc: new Set(), mode: 'any' } }]) {
    S.state = { grain: 'entries', q: '', f }; S.changed();
    for (const p of D.dims.platforms) { App.ui.mine.plat = p.id; App.ui.mine.scale = p.id === 'gba' ? 'abs' : 'pct'; draw(); }
  }
  const view = drawn[0];
  for (const text of ['Coverage by console', 'Absent titles to look at first', 'What this order is.', 'What it is not.', 'It is not a rating', 'my_collection', 'How the files matched', 'Tin Parade 64', 'Twin Kites.gba', 'Homebrew Thing (World).gba', 'WonderBox']) {
    assert.ok(drawn.some(h => h.includes(text)), `the view should show "${text}"`);
  }
  for (let i = 0; i < E.n; i++) drawn.push(api.entryCells(i).title);                                         // Browse's rows, chips included
  assert.ok(drawn.some(h => h.includes('own-chip')) && drawn.some(h => h.includes('own-chip other')), 'no owned chip was drawn');
  drawn.push(api.Hooks.browseBar.map(f => f()).join(''));
  api.Mine.take({ loaded: false }); drawn.push(draw()); api.Mine.take({ loaded: false, error: 'line 2: the size must be a whole number of bytes' }); drawn.push(draw());
  assert.ok(drawn[drawn.length - 1].includes('line 2: the size must be a whole number') && drawn[drawn.length - 1].includes('Load an inventory file'));
  const all = drawn.join('\n');
  for (const loc of locators) assert.ok(!all.includes(loc), `a download locator was drawn: ${loc}`);
  for (const word of ['LOCATOR', 'http:', 'https:', 'magnet:', '://', 'href=', '<a ', 'btih', '.torrent', 'data-act="open"', 'data-act="export"', 'data-act="to-sql"', 'download']) {
    assert.ok(!all.toLowerCase().includes(word.toLowerCase()), `the new parts of the page drew "${word}"`);
  }
  // a link's name may appear only where it is also the entry's title or the card's own file name echoed back; never as a list of what to fetch
  let rest = view;
  for (const [, name] of [...res.unmatched, ...res.ambiguous]) rest = rest.split(name).join('');
  const shown = [...linkNames].filter(n => !titles.has(n) && rest.includes(n));
  assert.deepStrictEqual(shown, [], 'link names were drawn');
  const acts = new Set([...all.matchAll(/data-act="([a-z0-9-]+)"/g)].map(m => m[1]));
  assert.deepStrictEqual([...acts].sort(), ['copy', 'facet2', 'minef', 'mineforget', 'minepick', 'minescale', 'twin'], 'the new parts of the page offer an action this test does not know');
  const copied = [...all.matchAll(/data-act="copy" data-text="([^"]*)"/g)].map(m => m[1]);
  assert.ok(copied.length && copied.every(t => t.startsWith('SELECT e.platform, COUNT(*) AS entries')), 'the only thing the view copies is its own query');
  ok(`${drawn.length.toLocaleString()} pieces of markup (the view in ${D.dims.platforms.length * 3} states, every Browse row, the quick filter, the empty and the refused states): no locator out of ${locators.size.toLocaleString()}, no address, no link, nothing to open or export`);
}
console.log('ALL PASS');
