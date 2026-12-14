/* ============================================================ list: your own list of titles, matched against the catalogue (local server only) */

/*
 * serve.py --list my-list.json matches a list kept on this machine (lists.py) and serves it at /api/list. When it is there, the page
 * gains a List tab: each title of the list with its status in the list and the catalogue entry it matched, which opens the entry's card
 * here. The hosted site never has a list, so the tab never appears there. Nothing about the list leaves the machine.
 */
const ListData = {
  state: 'off',            // off (no list), ready, error
  data: null, error: '',
  idx: null,               // slug -> entry index, for the platforms the list names; built once the titles have arrived
  building: false,
  pendingRank: 0,          // a link asked for one row (lr=): its card opens once the index is built

  async load() {
    if (window.ROMGI.mode !== 'local') return;
    try {
      const r = await Promise.race([fetch('/api/list', { cache: 'no-store' }), sleep(3000).then(() => null)]);
      if (!r || r.status === 404) return;
      const j = await r.json();
      if (r.ok) { this.data = j; this.state = 'ready'; } else { this.error = j.error || String(r.status); this.state = 'error'; }
    } catch (e) { this.error = e.message || String(e); this.state = 'error'; }
    if (this.state !== 'off') TABS.push({ id: 'list', label: N_('List'), icon: 'list', key: 'i' });
  },
  rows() { return this.data ? this.data.groups.flatMap(g => g.rows.map(r => ({ ...r, group: g }))) : []; },
  /** One pass over the entries of the list's platforms: slugs are derived from titles, so there is no table to look in. */
  async buildIndex() {
    if (this.idx || this.building || !this.data || !App.D || !App.D.detailReady) return;
    this.building = true;
    const D = App.D, want = new Set(this.data.groups.flatMap(g => g.platforms)), slugs = new Set();
    for (const g of this.data.groups) for (const r of g.rows) if (r.slug) slugs.add(r.slug);
    const plat = new Set(D.dims.platforms.map((p, k) => (want.has(p.id) ? k : -1)).filter(k => k >= 0));
    const idx = new Map();
    for (let i = 0; i < D.E.n; i++) {
      if (plat.has(D.E.platform[i])) { const s = D.slugOf(i); if (slugs.has(s)) idx.set(s, i); }
      if ((i & 0x3FFF) === 0x3FFF) await yieldToMain();
    }
    this.idx = idx; this.building = false;
    if (App.ui.view === 'list') App.renderView();
    if (this.pendingRank) { const rank = this.pendingRank; this.pendingRank = 0; App.views.list.openRank(rank); }
  },
  entryOf(r) { return r && r.slug && this.idx ? this.idx.get(r.slug) ?? null : null; },
};

const MATCH = {
  exact: { label: N_('In the catalogue'), tone: 'good', icon: 'check' },
  close: { label: N_('Close match'), tone: 'warn', icon: 'alert' },
  none: { label: N_('Not found'), tone: 'muted', icon: 'search' },
  'no-platform': { label: N_('Platform not in the catalogue'), tone: 'muted', icon: 'minus' },
};
const MATCH_ORDER = ['exact', 'close', 'none', 'no-platform'];
/** Why a close match was taken (lists.py names the reading); each ends by asking for a check. */
const WHY = {
  '': N_('Matched by a looser reading of the title: check that it is the same game.'),
  'alt-name': N_('The catalogue gives this game several names, and this is one of them. Check that it is the same game.'),
  order: N_('The same title with its parts in another order. Check that it is the same game.'),
  prefix: N_('One of the names starts with its maker’s name (“Disney’s”, “David Crane’s”) and the other does not. Check that it is the same game.'),
  spacing: N_('The names differ only in their spacing. Check that it is the same game.'),
  romanization: N_('The names differ only in how long Japanese vowels are written (ou, uu or o). Check that it is the same game.'),
  'subtitle-added': N_('The catalogue adds a subtitle to this title. Check that it is the same game.'),
  'subtitle-shared': N_('The catalogue holds this game under several subtitles that share one. Check that it is the same game.'),
  'subtitle-shorter': N_('The catalogue spells this subtitle out in full. Check that it is the same game.'),
  'subtitle-dropped': N_('The catalogue leaves this subtitle out; other games in the series carry it. Check that it is the same game.'),
  bundle: N_('The first game of this bundle. Check that it is the same game.'),
};
const TONES = ['good', 'warn', 'accent', 'serious', 'critical', 'muted'];

App.views.list = {
  /** What the filters leave of a group (or of every group, for "All"). */
  shown(groups) {
    const u = App.ui.list, out = [];
    for (const g of groups) for (const r of g.rows) {
      if (u.st && r.status !== u.st) continue;
      if (u.m && (u.m === 'found' ? !(r.match === 'exact' || r.match === 'close') : r.match !== u.m)) continue;
      out.push({ ...r, group: g });
    }
    return out;
  },
  statusOf(code) {
    const L = ListData.data, s = (L.statuses || {})[code];
    if (s == null) return code ? { label: code, tone: 'muted' } : null;
    const keys = Object.keys(L.statuses), label = typeof s === 'string' ? s : s.label;
    const tone = typeof s === 'object' && TONES.includes(s.tone) ? s.tone : ['good', 'warn', 'accent', 'critical'][keys.indexOf(code)] || 'muted';
    return { label, tone };
  },
  group() { const L = ListData.data, g = App.ui.list.g; return g ? L.groups.find(x => x.name === g) || null : null; },

  render(root) {
    if (ListData.state === 'error') {
      root.innerHTML = `<div class="card ls-err"><div class="notice">${icon('alert', 16)}<div>${__h('<b>The list could not be read.</b> {error}', { error: ListData.error })}</div></div>
        <p class="muted">${__('Fix the list file, then reload this page. The rest of the explorer works as usual.')}</p></div>`;
      return;
    }
    const L = ListData.data, u = App.ui.list, D = App.D;
    if (u.g && !L.groups.some(g => g.name === u.g)) u.g = '';
    const all = L.groups, g = this.group(), rows = this.shown(g ? [g] : all);
    const c = L.counts || {}, found = (c.exact || 0) + (c.close || 0);
    if (D.detailReady && !ListData.idx) ListData.buildIndex();

    const statusOpts = Object.keys(L.statuses || {}).map(k => `<option value="${esc(k)}"${u.st === k ? ' selected' : ''}>${esc(this.statusOf(k).label)}</option>`).join('');
    const seg = [['', __('Any')], ['found', __('Found')], ['close', __('Close match')], ['none', __('Not found')]]
      .map(([v, t]) => `<button data-act="ls-m" data-v="${v}" aria-pressed="${u.m === v}">${esc(t)}</button>`).join('');
    const summary = __h('{titles} titles · <b>{found}</b> in the catalogue ({exact} exact, {close} close) · {none} not found · {nop} on platforms the catalogue lacks', {
      titles: L.titles, found, exact: c.exact || 0, close: c.close || 0, none: c.none || 0, nop: c['no-platform'] || 0 });

    root.innerHTML = `<div class="ls">
      <header class="ls-head">
        <div class="ls-title"><h2>${esc(L.title)}</h2>${L.note ? `<p class="muted">${esc(L.note)}</p>` : ''}<p class="ls-sum num">${summary}</p></div>
        <div class="ls-filters">
          ${statusOpts ? `<label class="ls-field"><span>${__('In the list')}</span><select class="input" data-ls="st" aria-label="${esc(__('Filter by status in the list'))}"><option value="">${__('Any status')}</option>${statusOpts}</select></label>` : ''}
          <div class="ls-field"><span id="ls-m-l">${__('In the catalogue')}</span><div class="seg" role="group" aria-labelledby="ls-m-l">${seg}</div></div>
        </div>
      </header>
      <div class="ls-body">
        <nav class="card flush ls-index" aria-label="${esc(__('Groups'))}">${this.indexHTML(all)}</nav>
        <section class="card flush ls-main" aria-label="${esc(g ? g.name : __('Every group'))}">${this.mainHTML(g, rows)}</section>
      </div></div>`;
    if (ListData.pendingRank && ListData.idx) { const rank = ListData.pendingRank; ListData.pendingRank = 0; this.openRank(rank); }
  },

  indexHTML(groups) {
    const u = App.ui.list, row = (name, label, meta, rs, total, codes) => {
      const by = k => rs.filter(r => r.match === k).length, f = by('exact') + by('close');
      const bar = rs.length ? MATCH_ORDER.map(k => { const n = by(k); return n ? `<i class="m-${k}" style="flex:${n}"></i>` : ''; }).join('') : '';
      return `<button class="ls-g" data-act="ls-g" data-g="${esc(name)}" aria-current="${u.g === name ? 'true' : 'false'}">
        <span class="ls-g-n"><span class="nm">${esc(label)}</span>${codes}</span>
        <span class="ls-g-c num" data-tip="${esc(__('{found} of {shown} found in the catalogue', { found: f, shown: rs.length }))}">${rs.length ? `${fmtN(f)}<span class="muted">/${fmtN(rs.length)}</span>` : '<span class="muted">0</span>'}</span>
        <span class="ls-bar" aria-hidden="true">${bar}</span>
        ${meta ? `<span class="ls-g-m muted">${esc(meta)}</span>` : ''}</button>`;
    };
    const everything = this.shown(groups);
    let html = row('', __('All groups'), __n(groups.length, '{n} group|{n} groups'), everything, 0, '');
    for (const g of groups) {
      const codes = g.platforms.length ? g.platforms.slice(0, 2).map(p => `<span class="cp">${esc(p)}</span>`).join('') : `<span class="cp none">${esc(__('no platform'))}</span>`;
      html += row(g.name, g.name, g.meta, this.shown([g]), g.rows.length, codes);
    }
    return html;
  },

  mainHTML(g, rows) {
    const L = ListData.data, u = App.ui.list, D = App.D;
    const linking = D.detailReady && !ListData.idx;
    const head = g ? `<div class="ls-mh"><div><h3>${esc(g.name)}</h3>
        <p class="muted">${g.platformNames && g.platformNames.length ? esc(__('Matched in {platforms}', { platforms: g.platformNames.join(', ') })) : esc(__('The catalogue has no platform for this group, so nothing here can be matched.'))}${g.meta ? ' · ' + esc(g.meta) : ''}</p></div>
        ${g.source ? `<a class="btn sm ghost" href="${esc(g.source)}" target="_blank" rel="noopener" data-tip="${esc(__('Open where this list came from'))}">${icon('ext', 13)}<span>${__('Source list')}</span></a>` : ''}</div>`
      : `<div class="ls-mh"><div><h3>${__('All groups')}</h3><p class="muted">${esc(__n(rows.length, '{n} title shown|{n} titles shown'))}</p></div></div>`;
    const note = !D.detailReady ? `<div class="ls-note muted" role="status">${__('Titles are still loading; the cards open once they are in.')}</div>`
      : linking ? `<div class="ls-note muted" role="status">${__('Linking titles to catalogue entries…')}</div>` : '';
    if (!rows.length) {
      const filtered = u.st || u.m;
      return head + `<div class="vt-empty">${filtered ? __('Nothing here matches the filters.') : __('This group is empty.')}${filtered ? `<div style="margin-top:12px"><button class="btn sm" data-act="ls-clear">${icon('reset', 13)}${__('Clear filters')}</button></div>` : ''}</div>`;
    }
    const body = rows.map(r => {
      const st = this.statusOf(r.status), m = MATCH[r.match] || MATCH.none, i = ListData.entryOf(r), can = i != null;
      const flag = r.match === 'close' ? `<span class="ls-chip t-warn" data-tip="${esc(__(WHY[r.why] || WHY['']))}">${icon('alert', 11)}<span>${__('Close match')}</span></span>` : '';
      const cat = r.slug ? `<span class="ls-cat-t" title="${esc(r.catalogue)}">${esc(r.catalogue)}</span>
          <span class="ls-cat-m">${flag}<span class="cp">${esc(r.platform)}</span>${r.regions.length ? `<span class="mono">${esc(r.regions.join(' ').toUpperCase())}</span>` : ''}
          ${r.releases > 1 ? `<span>${esc(__n(r.releases, '{n} release|{n} releases'))}</span>` : ''}${r.ra ? `<span class="ra" data-tip="${esc(__('RetroAchievements'))}">${icon('trophy', 12)}${fmtN(r.ra)}</span>` : ''}</span>`
        : `<span class="ls-chip t-muted">${icon(m.icon, 11)}<span>${esc(__(m.label))}</span></span>`;
      const act = can ? `<button class="btn sm" data-act="ls-open" data-i="${i}" aria-label="${esc(__('Open the catalogue card for {title}', { title: r.title }))}">${icon('panel', 13)}<span>${__('Card')}</span></button>`
        : r.match === 'none' ? `<a class="btn sm ghost" href="${esc(this.searchHref(r))}" aria-label="${esc(__('Search the catalogue for {title}', { title: r.title }))}">${icon('search', 13)}<span>${__('Search')}</span></a>` : '';
      return `<tr class="${can ? 'can' : ''}${App.sel != null && App.sel === i ? ' sel' : ''}"${can ? ` data-act="ls-open" data-i="${i}"` : ''} data-rank="${r.rank}">
        <td class="rk num">${r.rank}</td>
        <td class="tt"><span class="ls-tt">${esc(r.title)}</span>${g ? '' : `<span class="ls-grp muted">${esc(r.group.name)}</span>`}${r.note ? `<span class="ls-rnote muted">${esc(r.note)}</span>` : ''}</td>
        <td class="st">${st ? `<span class="ls-chip t-${st.tone}">${esc(st.label)}</span>` : ''}</td>
        <td class="cat">${cat}</td>
        <td class="ac">${act}</td></tr>`;
    }).join('');
    return head + note + `<div class="ls-scroll"><table class="ls-table">
      <thead><tr><th class="rk" scope="col">#</th><th scope="col">${__('Title in the list')}</th><th scope="col">${__('In the list')}</th><th scope="col">${__('In the catalogue')}</th><th class="ac" scope="col"><span class="sr">${__('Actions')}</span></th></tr></thead>
      <tbody>${body}</tbody></table></div>`;
  },

  /** A title the matcher did not find: Browse, searching its words on the group's platforms. */
  searchHref(r) {
    const q = r.title.replace(/[:/()[\]!?,.'"]/g, ' ').replace(/\s+/g, ' ').trim();
    return '#browse?q=' + encodeURIComponent(q) + (r.group.platforms.length ? '&f.plat=' + r.group.platforms.map(encodeURIComponent).join(',') : '');
  },
  openRank(rank) {
    const g = this.group() || ListData.data.groups[0], r = g && g.rows.find(x => x.rank === rank), i = ListData.entryOf(r && { ...r });
    if (Url.enabled) Url.sync(false);                  // the lr= link is spent: closing the card goes back to the list, not to the link
    if (i != null) { Drawer.open(i); this.markSel(); } else if (r) toast(__('That title has no catalogue entry to open.'));
  },
  /** J and K step through the list's own rows while it is the view. */
  step(dir) {
    const trs = $$('#view .ls-table tr.can'); if (!trs.length) return;
    const k = trs.findIndex(t => +t.dataset.i === App.sel);
    const n = trs[clamp(k < 0 ? 0 : k + dir, 0, trs.length - 1)];
    Drawer.open(+n.dataset.i); this.markSel();
  },
  markSel() { for (const t of $$('#view .ls-table tr')) t.classList.toggle('sel', t.dataset.i != null && +t.dataset.i === App.sel); },
};

Object.assign(App.handlers, {
  'ls-g'(el) { App.ui.list.g = el.dataset.g; App.saveUI(); Url.sync(false); App.renderView(); const m = $('#view .ls-main'); if (m && innerWidth < 900) m.scrollIntoView({ block: 'start' }); },
  'ls-m'(el) { App.ui.list.m = el.dataset.v; App.saveUI(); Url.sync(false); App.renderView(); },
  'ls-clear'() { App.ui.list.st = ''; App.ui.list.m = ''; App.saveUI(); Url.sync(false); App.renderView(); },
  'ls-open'(el, ev) { if (ev.target.closest('a')) return; Drawer.open(+el.dataset.i); App.views.list.markSel(); },
});
document.addEventListener('change', e => {
  if (e.target.dataset.ls !== 'st') return;
  App.ui.list.st = e.target.value; App.saveUI(); Url.sync(false); App.renderView();
});
