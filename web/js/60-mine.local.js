/* ============================================================ my collection: the view, the Browse chips, the local server (local explorer only) */

/*
 * What a person owns stays in this page's memory and in the server's collection/ folder, which git ignores (see 25-owned.local.js for
 * what "owned" is). This view lists titles and facts about them. It has no file names, addresses or torrent paths of the catalogue's
 * links, offers no export of what is absent, and its rows open nothing. While the collection filter is on, the rest of the page holds back
 * file details and exports too (Hooks.withhold, in 25-owned.local.js).
 */
/** The largest inventory the page reads, the same as inventory.MAX_BYTES (tests/test_inventory.py checks they agree): a bigger file is
 *  refused here before a byte of it is read, and the server would refuse it unread anyway. */
const MINE_MAX_BYTES = 64 << 20;

/* ------------------------------------------------------------ talking to the local server */
const Mine = {
  state: { loaded: false }, error: '', busy: false,

  /** Before the engine is built: ask the server whether it has matched an inventory, so the filter exists from the first count. */
  async start() {
    try { const r = await fetch('/api/mine'); if (r.ok) Mine.take(await r.json()); } catch { /* an older server: no collection */ }
  },
  take(payload) {
    const D = App.D;
    this.error = payload && payload.error ? payload.error : '';
    if (payload && payload.loaded) {
      try { attachOwned(D, payload.own, payload.n); this.state = payload; return; }
      catch (e) { this.error = e.message; }
    }
    detachOwned(D); this.state = { loaded: false };
  },
  /** The collection came or went while the page was up: the filter list changes, so the engine is built again and the slice put back. */
  rebuild() {
    const D = App.D, st = App.S.serialize();
    if (!D.own) delete st.f.own;
    const S = new Slicer(D);
    S.restore(st);
    S.onChange = () => App.schedule();
    App.S = S;
    if (D.own && !App.ui.open.includes('own')) App.ui.open = ['own', ...App.ui.open];
    App.saveUI(); App.buildRail(); App.refresh();
  },
  async post(path, body) {
    this.busy = true; App.renderView();
    try {
      const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Romgi': '1' }, body: JSON.stringify(body) });
      const j = await r.json();
      if (r.ok) this.take(j); else this.error = j.error || __('The local server answered {status}', { status: r.status });
      return r.ok;
    } catch (e) { this.error = e.message; return false; }
    finally { this.busy = false; }
  },
  /** Read a file chosen in the page and send it. A file that is too large, or that the browser cannot read, is reported in the view
   *  like a file the server refused; nothing is sent, and the collection shown stays as it was. */
  async load(file) {
    if (file.size > MINE_MAX_BYTES) {
      this.error = __('{name} is larger than {mb} MB; an inventory is a few megabytes at most.', { name: file.name, mb: MINE_MAX_BYTES >> 20 });
      App.renderView();
      return false;
    }
    let text;
    try { text = await file.text(); }
    catch (e) { this.error = __('The file could not be read: {reason}', { reason: (e && e.message) || String(e) }); App.renderView(); return false; }
    const ok = await this.post('/api/mine', { text });
    this.rebuild();
    if (ok && this.state.loaded) toast(__('Inventory loaded'));
    return ok;
  },
  async forget() { await this.post('/api/mine/forget', {}); this.rebuild(); },
};
Hooks.start.push(Mine.start);

/* ------------------------------------------------------------ Browse: a chip on each row, and a quick filter */
Hooks.chips.push(i => {
  const D = App.D;
  if (!D.own) return '';
  if (D.own[i] & 1) return `<span class="own-chip" data-tip="${esc(__n(D.copies[i], 'In your collection: {n} file on the card is this entry.|In your collection: {n} files on the card are this entry.'))}">${esc(D.copies[i] > 1 ? __('owned ×{n}', { n: D.copies[i] }) : __('owned'))}</span>`;
  if (App.ui.browse.group !== false && D.famOwned[D.E.fam[i]]) return `<span class="own-chip other" data-tip="${esc(__('You own another edition of this title, not this one.'))}">${esc(__('other edition owned'))}</span>`;
  return '';
});
Hooks.browseBar.push(() => {
  if (!App.D.own) return '';
  const s = App.S.state.f.own, one = v => !!s && s.inc.size === 1 && s.inc.has(v) && !s.exc.size;
  const cur = !s || !(s.inc.size || s.exc.size) ? 'all' : one(OWN_OWNED) ? 'owned' : one(OWN_ABSENT) ? 'absent' : '';
  return `<div class="seg" role="group" aria-label="${esc(__('My collection'))}">${[['all', __('All')], ['owned', __('Owned')], ['absent', __('Absent')]].map(([m, l]) => `<button data-act="minef" data-m="${m}" aria-pressed="${cur === m}">${esc(l)}</button>`).join('')}</div>`;
});

/* ------------------------------------------------------------ the view */
GROUPS.unshift({ id: 'mine', label: N_('My collection') });
TABS.push({ id: 'mine', label: N_('My collection'), icon: 'box', key: 'c' });
DEFAULT_UI.mine = { scale: 'pct', plat: '' };
App.ui.mine = { ...DEFAULT_UI.mine };

const mineLoadHTML = label => `<input type="file" id="mine-file" accept=".tsv,.txt,text/plain,text/tab-separated-values" hidden>
  <button class="btn primary" data-act="minepick"${Mine.busy ? ' disabled' : ''}>${icon('box', 14)}${esc(Mine.busy ? __('Matching…') : label)}</button>`;
const mineErrorHTML = () => (Mine.error ? `<div class="notice" role="alert" style="margin-top:12px">${icon('alert', 16)}<div><b>${__('That file was not loaded.')}</b> ${esc(Mine.error)}</div></div>` : '');
const minePrivacy = () => __('The inventory is read by the explorer running on this computer and kept in its collection folder, which git ignores. It is not part of the catalogue, of any file this explorer builds, or of the hosted site, and it is sent nowhere.');

function mineEmptyHTML() {
  return `<div class="card mine-empty"><div class="card-h"><div><h3>${__('My collection')}</h3><p>${__('Load the inventory of a memory card to see what you own, what is absent, and how much of each console you have.')}</p></div></div>
    <p>${__h('An inventory is a tab-separated text file with one game file per line and the header {header}. The platform is a catalogue id such as {id} or the name of the console folder on the card. {script} writes one for a card.',
    { header: raw('<span class="mono">platform, file, size, crc32, serial</span>'), id: raw('<span class="mono">gba</span>'), script: raw('<span class="mono">python3 inventory.py scan</span>') })}</p>
    <p>${__('Matching is exact: the same serial, or a file name equal to an entry’s title or to the name of one of its links, on the same platform. A file that fits two entries is reported as ambiguous and counts for neither.')}</p>
    <div style="margin-top:14px">${mineLoadHTML(__('Load an inventory file'))}</div>${mineErrorHTML()}
    <p class="muted" style="margin-top:14px;font-size:12px">${esc(minePrivacy())}</p></div>`;
}

App.views.mine = {
  render(root) {
    const { S, D } = App, st = Mine.state, ui = App.ui.mine;
    if (!st.loaded || !D.own) { root.innerHTML = mineEmptyHTML(); return; }
    const dims = D.dims, cov = mineCoverage(S), tot = cov.reduce((a, r) => ({ titles: a.titles + r.titles, owned: a.owned + r.owned, entries: a.entries + r.entries, ownedEntries: a.ownedEntries + r.ownedEntries, copies: a.copies + r.copies }), { titles: 0, owned: 0, entries: 0, ownedEntries: 0, copies: 0 });
    const rep = Object.values(st.platforms).reduce((a, p) => ({ matched: a.matched + p.matched, ambiguous: a.ambiguous + p.ambiguous, unmatched: a.unmatched + p.unmatched, duplicates: a.duplicates + p.duplicates }), { matched: 0, ambiguous: 0, unmatched: 0, duplicates: 0 });
    const unknown = Object.values(st.unknown).reduce((a, n) => a + n, 0);
    const tile = (l, v, s, ic) => `<div class="card kpi"><div class="l">${icon(ic, 14)}${esc(l)}</div><div class="v">${v}</div><div class="s">${esc(s)}</div></div>`;
    const head = `<section class="card s12"><div class="card-h"><div><h3>${__('My collection')}</h3><p>${esc(__('{records} files in {name}: {matched} matched, {ambiguous} ambiguous, {unmatched} unmatched.', { records: st.records, name: st.name, matched: rep.matched, ambiguous: rep.ambiguous, unmatched: rep.unmatched + unknown }))}</p></div>
        <div class="acts">${mineLoadHTML(__('Load another file'))}<button class="btn" data-act="mineforget"${Mine.busy ? ' disabled' : ''}>${icon('x', 14)}${__('Forget this collection')}</button></div></div>${mineErrorHTML()}
      <p class="muted" style="margin:0;font-size:12px">${esc(minePrivacy())}</p></section>
      <div class="s12 kpis mine-kpis">
        ${tile(__('Titles owned'), fmtN(tot.owned), __('of {total} in this slice · {pct}', { total: tot.titles, pct: pct(tot.owned, tot.titles) }), 'check-c')}
        ${tile(__('Entries owned'), fmtN(tot.ownedEntries), __('of {total} in this slice', { total: tot.entries }), 'tag')}
        ${tile(__('Extra copies'), fmtN(tot.copies - tot.ownedEntries), __('files beyond the first for an entry'), 'copy')}
        ${tile(__('Files not matched'), fmtN(rep.ambiguous + rep.unmatched + unknown), __('ambiguous, unmatched or in an unknown folder'), 'help')}</div>`;

    // coverage: consoles you own something on, most titles owned first
    const order = dims.platforms.map((p, v) => ({ v, p, ...cov[v] })).filter(r => r.titles > 0).sort((a, b) => b.owned - a.owned || b.titles - a.titles || a.v - b.v);
    const mineRows = order.filter(r => r.owned > 0);
    // a segment counts titles, so it is named and its click filters as titles: Title owned (an edition of it is owned) or Absent (none is);
    // plain Owned is the entry itself (the filter's first value, Browse's switch), a narrower set than this bar counts
    const series = [{ label: __('Title owned'), color: 'var(--ord-3)', facet: 'own', v: OWN_TITLE }, { label: __('Absent'), color: 'var(--ink-4)', facet: 'own', v: OWN_ABSENT }];
    const bars = mineRows.map(r => ({ v: r.v, label: r.p.code, name: r.p.name, parts: [r.owned, r.titles - r.owned] }));
    const covCard = chartCard({
      id: 'mine-cov', cls: 's12', title: __('Coverage by console'),
      sub: __('Titles you own of the titles in this slice, for each console you own something on. A title is a game with its regions, revisions and discs: Title owned when you have any of them, Absent when you have none. Clicking a part of a bar filters to that console and to exactly those titles (the Title owned or the Absent filter) and stays on this view; Browse then shows them, one row per title with Group editions on.'),
      acts: `<div class="seg" role="group" aria-label="${esc(__('Scale'))}"><button data-act="minescale" data-m="pct" aria-pressed="${ui.scale !== 'abs'}">${__('Share')}</button><button data-act="minescale" data-m="abs" aria-pressed="${ui.scale === 'abs'}">${__('Count')}</button></div>`,
      // minecov, not the shared facet2: it also clears an exclusion on the collection filter, so the rows are exactly the ones counted
      body: legendHTML(series) + (bars.length ? stackedHTML(bars, series, { facet: 'plat', mode: ui.scale === 'abs' ? 'abs' : 'pct',
        tipFor: (r, s, p, t) => tipBox(r.name, [[series[s].label, fmtN(p)], [__('Share of its titles'), pct(p, t)]], __('Click to filter to both.')) }).replace(/data-act="facet2"/g, 'data-act="minecov"')
        : `<div class="vt-empty">${__('Nothing you own is in this slice.')}</div>`),
      twin: twinHTML([{ label: __('Platform') }, { label: __('Titles'), right: true }, { label: __('Titles owned'), right: true }, { label: __('Absent'), right: true }, { label: __('Coverage'), right: true },
        { label: __('Entries'), right: true }, { label: __('Entries owned'), right: true }, { label: __('Copies'), right: true }],
      order.map(r => [r.p.name, fmtN(r.titles), fmtN(r.owned), fmtN(r.titles - r.owned), pct(r.owned, r.titles), fmtN(r.entries), fmtN(r.ownedEntries), fmtN(r.copies)])),
    });

    // the definition, printed like every other view prints its query
    const q = mineSql(S);
    const defCard = `<section class="card s12"><div class="card-h"><div><h3>${__('What these numbers are')}</h3>
      <p>${__('The entry columns of the table are this query, where my_collection (slug, copies) stands for your inventory after matching. It is not a table of romdb.db, so the query cannot run in the SQL tab.')}</p></div>
      <div class="acts"><button class="btn sm" data-act="copy" data-text="${esc(q.text)}">${icon('copy', 13)}${__('Copy')}</button></div></div>
      <div class="codebox"><pre>${hiSQL(q.text)}</pre></div>
      <p class="muted" style="margin:10px 0 0;font-size:12px">${__('Titles group the entries of one platform whose titles are equal once every (…) and […] tag is removed, with add-on content apart, the same grouping Browse uses. The slice on the left applies, except the My collection filter itself.')}${q.exact ? '' : ' ' + __('One filter has no exact SQL form, so this query is an approximation.')}</p></section>`;

    // the absent titles the catalogue's own numbers point to
    const withTitles = order.filter(r => r.titles > r.owned);
    let pick = withTitles.find(r => r.p.id === ui.plat) || withTitles[0];
    let bestCard = '';
    if (pick) {
      const top = mineAbsent(S, pick.v, 25);
      const srcNames = i => D.comboSources(D.E.smask[i]).map(s => D.srcAbbr(s)).join(' + ');
      bestCard = `<section class="card s12" data-card="mine-best"><div class="card-h"><div><h3>${__('Absent titles to look at first')}</h3>
        <p>${esc(__('{console}: {n} absent games in this slice. Add-on content and titles that only exist as a beta, a demo or an unlicensed copy are left out.', { console: pick.p.name, n: top.total }))}</p></div>
        <div class="acts"><div class="field"><select id="mine-plat" aria-label="${esc(__('Console'))}">${withTitles.map(r => `<option value="${esc(r.p.id)}"${r === pick ? ' selected' : ''}>${esc(r.p.name)}</option>`).join('')}</select></div></div></div>
        <div class="notice info" style="margin-bottom:12px">${icon('info', 16)}<div>${__h('<b>What this order is.</b> Titles are ordered by the number of RetroAchievements achievements the catalogue records for them, then by how many sources offer them, then by name. <b>What it is not.</b> It is not a rating: the catalogue holds no review scores, and a game with no achievement set, or on a console RetroAchievements does not cover, is not a worse game. Read it as "widely known first".')}</div></div>
        ${top.rows.length ? twinHTML([{ label: '#', right: true }, { label: __('Title') }, { label: __('Achievements'), right: true }, { label: __('Offered by') }, { label: __('Editions'), right: true }],
    top.rows.map((r, k) => [fmtN(k + 1), D.titleShown(r.i).replace(/\s*[\(\[][^\)\]]*[\)\]]/g, '').trim() || D.titleShown(r.i), r.ran ? fmtN(r.ran) : '·', srcNames(r.i), fmtN(r.eds)]))
    : `<div class="vt-empty">${__('Nothing absent here.')}</div>`}</section>`;
    }

    // how the matching went
    const repRows = Object.entries(st.platforms).map(([id, p]) => [(dims.platforms.find(x => x.id === id) || { name: id }).name, fmtN(p.records), fmtN(p.matched), fmtN(p.ambiguous), fmtN(p.unmatched), fmtN(p.duplicates), fmtN(p.entries)]);
    const code = id => (dims.platforms.find(x => x.id === id) || { code: id }).code;
    const listHTML = (items, line) => `<div class="mine-list">${items.slice(0, 500).map(line).join('')}${items.length > 500 ? `<div class="muted">${esc(__('and {n} more', { n: items.length - 500 }))}</div>` : ''}</div>`;
    const edName = i => `${D.titleShown(i)}${D.regIds(i).length ? ' · ' + D.regIds(i).map(r => REG_CODE[r] || r).join(' ') : ''}`;
    const repCard = `<section class="card s12"><div class="card-h"><div><h3>${__('How the files matched')}</h3>
      <p>${__('Exact serial or exact name on the same platform. Ambiguous files fit more than one entry and count for none; extra copies are files beyond the first for an entry.')}</p></div></div>
      ${twinHTML([{ label: __('Platform') }, { label: __('Files'), right: true }, { label: __('Matched'), right: true }, { label: __('Ambiguous'), right: true }, { label: __('Unmatched'), right: true }, { label: __('Extra copies'), right: true }, { label: __('Entries owned'), right: true }], repRows)}
      ${unknown ? `<details class="mine-d"><summary>${esc(__n(unknown, '{n} file in a folder that is no platform of this catalogue|{n} files in folders that are no platform of this catalogue'))}</summary>
        <p class="muted">${__('Set the platform column of those lines to a catalogue platform id and load the file again.')}</p>${listHTML(Object.entries(st.unknown), ([folder, n]) => `<div><span class="cp">${esc(folder)}</span> <span class="num">${fmtN(n)}</span></div>`)}</details>` : ''}
      ${st.ambiguous.length ? `<details class="mine-d"><summary>${esc(__n(st.ambiguous.length, '{n} ambiguous file|{n} ambiguous files'))}</summary>${listHTML(st.ambiguous, ([p, name, ids]) => `<div><span class="cp">${esc(code(p))}</span> <span class="mono">${esc(name)}</span><div class="muted">${esc(__('fits: {entries}', { entries: ids.slice(0, 6).map(edName).join(' | ') }))}</div></div>`)}</details>` : ''}
      ${st.unmatched.length ? `<details class="mine-d"><summary>${esc(__n(st.unmatched.length, '{n} unmatched file|{n} unmatched files'))}</summary>${listHTML(st.unmatched, ([p, name]) => `<div><span class="cp">${esc(code(p))}</span> <span class="mono">${esc(name)}</span></div>`)}</details>` : ''}
    </section>`;
    root.innerHTML = `<div class="grid">${head}${covCard}${bestCard}${defCard}${repCard}</div>`;
  },
  after(root) {
    fitLabels(root);
    $('#mine-file', root)?.addEventListener('change', e => { const f = e.target.files[0]; if (f) Mine.load(f); });
    $('#mine-plat', root)?.addEventListener('change', e => { App.ui.mine.plat = e.target.value; App.saveUI(); App.renderView(); });
  },
};
Object.assign(App.handlers, {
  minepick() { $('#mine-file')?.click(); },
  mineforget() { Mine.forget(); },
  minescale(el) { App.ui.mine.scale = el.dataset.m; App.saveUI(); App.renderView(); },
  /** A coverage segment: that console, and the collection filter set to exactly the segment's value (an exclusion would change the rows). */
  minecov(el) {
    const S = App.S, d = el.dataset, o = S.fs('own');
    S.fs('plat').inc = new Set([+d.v]);
    o.inc = new Set([+d.v2]); o.exc = new Set(); o.mode = 'any';
    S.changed();
  },
  minef(el) { const S = App.S, m = el.dataset.m; if (m === 'all') S.clear('own'); else S.only('own', m === 'owned' ? OWN_OWNED : OWN_ABSENT); },
});
