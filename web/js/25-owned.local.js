/* ============================================================ owned: a matched inventory as a dimension of the engine (local explorer only) */

/*
 * The local server matches an inventory of a memory card against the catalogue (inventory.py: exact serial or exact name, one platform,
 * nothing guessed) and tells the page which entries are owned and how many copies of each. This file puts that on the dataset, adds the
 * "My collection" filter (Owned, More than one copy, Title owned, Absent) that then works like every other one, and holds the arithmetic
 * of the My collection view (60-mine.local.js): coverage per console and the absent titles the catalogue's own numbers point to.
 *
 * Owned and More than one copy are about the entry itself. Title owned and Absent are about its title (a game with its regions, revisions
 * and discs, the grouping Browse uses): Title owned when any edition of it is owned, Absent when none is. That is the meaning of "absent"
 * everywhere (the filter, Browse's switch, the coverage bars and the list of absent titles), so a count and the rows behind it agree.
 *
 * While the filter is set, in either direction, the slice is chosen by the collection, and what lies outside it is what is missing: the
 * page then shows no file details in the entry card and offers no Copy or CSV (Hooks.withhold), so "what I lack" never turns into a list
 * of where to get it.
 *
 * Files named *.local.js are given to the local explorer alone: compose.py puts the hosted site and the single-file builds together
 * without them, so those carry no trace of anyone's collection, not even the code that would show one.
 */
const OWN_TOKENS = ['owned', 'copies', 'title', 'absent'];  // the filter's values in a link: f.own=absent
const OWN_OWNED = 0, OWN_COPIES = 1, OWN_TITLE = 2, OWN_ABSENT = 3;

/** Put a matched inventory on the dataset: own[i] has bit 0 when entry i is owned, bit 1 when the card holds it more than once, and bit 2
 *  when any edition of its title is owned (it, or another); no bit at all is Absent. copies[i] is how many records are that entry;
 *  famOwned[f] says whether any edition of title f is owned. `pairs` is [[entry, copies]]. */
function attachOwned(D, pairs, n) {
  const E = D.E;
  if (n !== E.n || !Array.isArray(pairs)) throw new Error(__('The collection was matched against a different catalogue. Restart the explorer.'));
  const own = new Uint8Array(E.n), copies = new Uint16Array(E.n), famOwned = new Uint8Array(D.nFam);
  for (const [i, c] of pairs) {
    if (!Number.isInteger(i) || i < 0 || i >= E.n || !Number.isInteger(c) || c < 1 || own[i]) throw new Error(__('The collection was matched against a different catalogue. Restart the explorer.'));
    own[i] = c > 1 ? 3 : 1; copies[i] = Math.min(c, 65535); famOwned[E.fam[i]] = 1;
  }
  for (let i = 0; i < E.n; i++) if (famOwned[E.fam[i]]) own[i] |= 4;
  D.own = own; D.copies = copies; D.famOwned = famOwned;
  if (D._lv) delete D._lv.own;
}
function detachOwned(D) { delete D.own; delete D.copies; delete D.famOwned; if (D._lv) delete D._lv.own; }

Hooks.facets.push(D => (D.own ? {
  id: 'own', label: __('My collection'), group: 'mine', level: 'e', kind: 'mask', n: 3, mask: D.own, natural: true, noneExtra: __('Absent'),
  name: v => [__('Owned'), __('More than one copy'), __('Title owned'), __('Absent')][v],
  pred: () => null,                                                        // the database knows nothing of a card, so the slice's SQL says so
  tok: v => OWN_TOKENS[v], untok: t => OWN_TOKENS.indexOf(t),
  multiNote: __('An owned entry also counts under Title owned, and one with more than one copy also under More than one copy, so totals can be smaller than the sum of the cells.'),
} : null));

/** The collection filter set in any way, including or excluding: the slice is then chosen by what the card holds or lacks. */
const ownFilterOn = S => { const s = S && S.state && S.state.f.own; return !!s && (s.inc.size > 0 || s.exc.size > 0); };
Hooks.withhold.push(S => (ownFilterOn(S) ? __('File details, Copy and CSV are off while the My collection filter is on.') : ''));

/** Whether the slice shows entry i when the collection filter itself is set aside: like a filter's own counts, this view never follows it,
 *  or filtering to Absent would empty the coverage it is meant to explain. */
function mineVisible(S) {
  const r = S.res, f = S.byId.own, bit = f ? 1 << f.bit : 0;
  return i => { const fe = r.failE[i]; return !(fe > 1 || (fe === 1 && r.maskE[i] !== bit)) && (!r.linkActive || !!r.anyPass[i]); };
}

/** Per platform (in the catalogue's platform order): titles in the slice and how many of them are owned, entries and how many are owned,
 *  and the copies on the card. A title is the catalogue's grouping of a game's regions, revisions and discs; it is owned when any of its
 *  editions is, whether or not the slice shows that edition. */
function mineCoverage(S) {
  const D = S.D, E = D.E, vis = mineVisible(S), seen = new Uint8Array(D.nFam);
  const rows = D.dims.platforms.map(() => ({ titles: 0, owned: 0, entries: 0, ownedEntries: 0, copies: 0 }));
  for (let i = 0; i < E.n; i++) {
    if (!vis(i)) continue;
    const r = rows[E.platform[i]], f = E.fam[i];
    r.entries++;
    if (D.own[i] & 1) { r.ownedEntries++; r.copies += D.copies[i]; }               // bit 0: this entry itself, not just its title
    if (!seen[f]) { seen[f] = 1; r.titles++; if (D.famOwned[f]) r.owned++; }
  }
  return rows;
}

/** The absent titles of one platform, most notable first. Only games count (add-on content does not), only titles with a proper release
 *  in the slice (not just a beta, a demo or an unlicensed copy), and only titles of which no edition is owned. The order is the number of
 *  RetroAchievements achievements, then the number of sources that offer the title, then the title. Returns { total, rows: [{ i, ran, nsrc, eds }] }
 *  where i is the edition that stands for the title. */
function mineAbsent(S, plat, limit = 25) {
  const D = S.D, E = D.E, vis = mineVisible(S), fams = new Map();
  for (let i = 0; i < E.n; i++) {
    if (E.platform[i] !== plat || !vis(i) || D.famOwned[E.fam[i]] || (E.flags[i] & D.addonMask)) continue;
    const f = E.fam[i], proper = !(E.flags[i] & D.lesserMask), score = D.editionScore(i);
    let x = fams.get(f);
    if (!x) fams.set(f, x = { i, score, ran: 0, nsrc: 0, proper: false });
    if (score > x.score) { x.i = i; x.score = score; }
    if (E.ran[i] > x.ran) x.ran = E.ran[i];
    if (E.nsrc[i] > x.nsrc) x.nsrc = E.nsrc[i];
    if (proper) x.proper = true;
  }
  const list = [...fams.values()].filter(x => x.proper).sort((a, b) => b.ran - a.ran || b.nsrc - a.nsrc || a.i - b.i);
  return { total: list.length, rows: list.slice(0, limit).map(x => ({ i: x.i, ran: x.ran, nsrc: x.nsrc, eds: D.famSize(x.i) })) };
}

/** The query the entry columns of the coverage table follow. my_collection is the matched inventory, which the database does not hold. */
function mineSql(S) {
  const keep = S.state.f.own;
  delete S.state.f.own;
  const ce = S.conds('e'), cl = S.conds('l');
  if (keep) S.state.f.own = keep;
  const where = [...ce.out];
  if (cl.out.length) where.push(`e.slug IN (SELECT l.entry FROM links l\n    WHERE ${cl.out.join('\n      AND ')})`);
  return { exact: ce.exact && cl.exact,
    text: `SELECT e.platform, COUNT(*) AS entries, COUNT(m.slug) AS owned, COALESCE(SUM(m.copies), 0) AS copies\nFROM entries e LEFT JOIN my_collection m ON m.slug = e.slug${where.length ? '\nWHERE ' + where.join('\n  AND ') : ''}\nGROUP BY e.platform\nORDER BY owned DESC, e.platform;` };
}
