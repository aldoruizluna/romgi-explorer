// Folder browser page: loads the index once, then folder view, search, sort and filter all run here.
// Rows are virtualised: only the rows in view (plus a margin) exist in the DOM. The hash holds the view,
// so any view (folder, search, sort, type, open file) can be bookmarked.
(function () {
  "use strict";
  var ROW = 34, PAD = 10, SVG = "http://www.w3.org/2000/svg";
  var all = [], byPath = new Map(), byParent = new Map(), folderSet = new Set(), info = null, rows = [], selected = "";
  var view = { p: "", q: "", s: "name", o: "asc", t: "", f: "" };
  var $ = function (id) { return document.getElementById(id); };
  var scroller = $("scroller"), spacer = $("spacer"), pool = new Map();
  var TYPE = { folder: "Folder", text: "Text", image: "Image", audio: "Audio", video: "Video", archive: "Archive", document: "Document", link: "Link", other: "File" };
  var TYPE_PLURAL = { "": "All types", folder: "Folders", text: "Text", image: "Images", audio: "Audio", video: "Video", archive: "Archives", document: "Documents", link: "Links", other: "Other" };
  var RASTER = /\.(png|jpe?g|gif|webp|bmp|ico|avif)$/i;
  var nf = new Intl.NumberFormat(), coll = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
  var df = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
  var dfLong = new Intl.DateTimeFormat(undefined, { dateStyle: "full", timeStyle: "medium" });

  function bytes(n) {
    if (n < 1024) return nf.format(n) + " B";
    var u = ["KB", "MB", "GB", "TB"], i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
    return (n < 10 ? n.toFixed(1) : nf.format(Math.round(n))) + " " + u[i];
  }
  function plural(n, one, many) { return nf.format(n) + " " + (n === 1 ? one : many); }
  function enc(path) { return path.split("/").map(encodeURIComponent).join("/"); }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function icon(name, cls) {
    var s = document.createElementNS(SVG, "svg"), u = document.createElementNS(SVG, "use");
    s.setAttribute("class", "ico" + (cls ? " " + cls : "")); s.setAttribute("aria-hidden", "true");
    u.setAttribute("href", "#i-" + name); s.appendChild(u); return s;
  }
  function status(msg, isErr) { var s = $("status"); s.textContent = msg; s.classList.toggle("err", !!isErr); }

  // ---- hash <-> view ------------------------------------------------------------------------------
  function readHash() {
    var h = new URLSearchParams(location.hash.slice(1));
    view = { p: h.get("p") || "", q: h.get("q") || "", s: h.get("s") || "name", o: h.get("o") === "desc" ? "desc" : "asc", t: h.get("t") || "", f: h.get("f") || "" };
    if (["name", "size", "date"].indexOf(view.s) < 0) view.s = "name";
    if (!TYPE_PLURAL.hasOwnProperty(view.t)) view.t = "";
    if (view.p && !folderSet.has(view.p)) view.p = "";
  }
  function hashFor(v) {
    var h = new URLSearchParams();
    if (v.p) h.set("p", v.p);
    if (v.q) h.set("q", v.q);
    if (v.s !== "name") h.set("s", v.s);
    if (v.o !== "asc") h.set("o", v.o);
    if (v.t) h.set("t", v.t);
    if (v.f) h.set("f", v.f);
    var s = h.toString();
    return s ? "#" + s : "";
  }
  function writeHash(replace) {
    var url = location.pathname + location.search + hashFor(view);
    if (url === location.pathname + location.search + location.hash) return;
    (replace ? history.replaceState : history.pushState).call(history, null, "", url || location.pathname);
  }

  // ---- index --------------------------------------------------------------------------------------
  function ingest(idx) {
    info = idx; all = []; byPath = new Map(); byParent = new Map(); folderSet = new Set();
    var counts = new Map();
    idx.entries.forEach(function (e) {
      var path = e[0], cut = path.lastIndexOf("/"), name = path.slice(cut + 1);
      var it = { path: path, name: name, parent: cut < 0 ? "" : path.slice(0, cut), dir: e[1], size: e[2], mtime: e[3], type: e[4], lc: name.toLowerCase(), lp: path.toLowerCase() };
      all.push(it); byPath.set(path, it);
      if (it.dir) folderSet.add(path);
      if (!byParent.has(it.parent)) byParent.set(it.parent, []);
      byParent.get(it.parent).push(it);
      counts.set(it.parent, (counts.get(it.parent) || 0) + 1);
    });
    all.forEach(function (it) { if (it.dir) it.items = counts.get(it.path) || 0; });
    $("root").textContent = idx.root;
    document.title = idx.root + " — Folder browser";
    var st = $("stats"); st.textContent = "";
    [[plural(idx.files, "file", "files")], [plural(idx.folders, "folder", "folders")], [bytes(idx.total), " in all"]].forEach(function (part, i) {
      if (i) st.appendChild(document.createTextNode(" · "));
      st.appendChild(el("b", "", part[0])); if (part[1]) st.appendChild(document.createTextNode(part[1]));
    });
    if (idx.errors) st.appendChild(document.createTextNode(" · " + plural(idx.errors, "item", "items") + " could not be read"));
    st.appendChild(document.createTextNode(" · indexed " + df.format(new Date(idx.scanned * 1000))));
    st.title = "Indexed " + dfLong.format(new Date(idx.scanned * 1000));
  }
  function load() {
    return fetch("/api/index", { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("the server answered " + r.status);
      return r.json();
    }).then(ingest);
  }

  // ---- compute the visible list -------------------------------------------------------------------
  function words() { var q = view.q.trim().toLowerCase(); return q ? q.split(/\s+/) : []; }
  function compute() {
    var list, w = words();
    if (w.length) {
      var pre = view.p ? view.p.toLowerCase() + "/" : "";
      list = all.filter(function (it) {
        if (pre && it.lp.indexOf(pre) !== 0) return false;
        for (var i = 0; i < w.length; i++) if (it.lc.indexOf(w[i]) < 0) return false;
        return true;
      });
    } else {
      list = (byParent.get(view.p) || []).slice();
    }
    var perType = {}; list.forEach(function (it) { perType[it.type] = (perType[it.type] || 0) + 1; });
    Array.prototype.forEach.call($("type").options, function (o) {
      var n = o.value ? perType[o.value] || 0 : list.length;
      o.textContent = TYPE_PLURAL[o.value] + " (" + nf.format(n) + ")";
      o.disabled = !!o.value && !n && o.value !== view.t;
    });
    if (view.t) list = list.filter(function (it) { return it.type === view.t; });
    var dir = view.o === "desc" ? -1 : 1;
    list.sort(function (a, b) {
      if (a.dir !== b.dir) return a.dir ? -1 : 1;             // folders first, in either order
      var c = view.s === "size" ? (a.dir ? a.items - b.items : a.size - b.size) : view.s === "date" ? a.mtime - b.mtime : 0;
      if (!c) c = coll.compare(a.name, b.name) || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
      return c * dir;
    });
    rows = list;
    spacer.style.height = rows.length * ROW + "px";
    $("table").setAttribute("aria-rowcount", String(rows.length + 1));
    var files = 0, size = 0;
    rows.forEach(function (it) { if (!it.dir) { files++; size += it.size; } });
    $("shown").textContent = rows.length ? plural(rows.length, "item", "items") + (files ? " · " + bytes(size) : "") : "";
    emptyState();
    pool.forEach(function (n) { n.remove(); }); pool.clear();
  }
  function emptyState() {
    var box = $("empty"), act = $("empty-action");
    box.hidden = rows.length > 0; act.hidden = true;
    if (rows.length) return;
    var where = view.p ? "“" + view.p.split("/").pop() + "”" : "this folder";
    if (view.q) {
      $("empty-title").textContent = "No names match “" + view.q.trim() + "”";
      $("empty-body").textContent = "Searched " + where + " and every folder below it" + (view.t ? ", " + TYPE_PLURAL[view.t].toLowerCase() + " only" : "") + ".";
      act.textContent = "Clear search"; act.hidden = false; act.onclick = function () { view.q = ""; writeHash(true); render(); $("q").focus(); };
    } else if (view.t) {
      $("empty-title").textContent = "No " + TYPE_PLURAL[view.t].toLowerCase() + " in " + where;
      $("empty-body").textContent = "The type filter hides everything here.";
      act.textContent = "Show all types"; act.hidden = false; act.onclick = function () { view.t = ""; writeHash(false); render(); };
    } else {
      $("empty-title").textContent = "This folder is empty";
      $("empty-body").textContent = "Nothing was in it when the folder was last indexed. Rescan picks up changes made since.";
      if (view.p) { act.textContent = "Go up one folder"; act.hidden = false; act.onclick = function () { go(parentOf(view.p)); }; }
    }
  }

  // ---- virtualised painting -----------------------------------------------------------------------
  function highlight(target, text) {
    var w = words(); if (!w.length) { target.textContent = text; return; }
    var lc = text.toLowerCase(), marks = [];
    w.forEach(function (x) { var i = lc.indexOf(x); if (i >= 0) marks.push([i, i + x.length]); });
    marks.sort(function (a, b) { return a[0] - b[0]; });
    var pos = 0;
    marks.forEach(function (m) {
      if (m[0] < pos) m[0] = pos; if (m[1] <= m[0]) return;
      if (m[0] > pos) target.appendChild(document.createTextNode(text.slice(pos, m[0])));
      target.appendChild(el("mark", "", text.slice(m[0], m[1]))); pos = m[1];
    });
    if (pos < text.length) target.appendChild(document.createTextNode(text.slice(pos)));
  }
  function rowEl(it, i) {
    var r = el("div", "row r" + (it.dir ? " dir" : ""));
    r.setAttribute("role", "row"); r.setAttribute("aria-rowindex", String(i + 2));
    if (!it.dir) r.setAttribute("aria-selected", String(it.path === selected));
    r.tabIndex = -1; r.dataset.i = i;
    r.style.transform = "translateY(" + i * ROW + "px)";
    var n = el("span", "n"); n.setAttribute("role", "cell"); n.title = it.path;
    n.appendChild(icon(it.type));
    var nm = el("span", "nm"); highlight(nm, it.name); n.appendChild(nm);
    if (view.q && it.parent !== view.p) n.appendChild(el("span", "in", it.parent ? "in " + it.parent : "at the top"));
    var t = el("span", "t", TYPE[it.type] || "File"); t.setAttribute("role", "cell");
    var z = el("span", "z", it.dir ? plural(it.items, "item", "items") : bytes(it.size)); z.setAttribute("role", "cell");
    var d = el("span", "d", df.format(new Date(it.mtime * 1000))); d.setAttribute("role", "cell");
    r.appendChild(n); r.appendChild(t); r.appendChild(z); r.appendChild(d);
    return r;
  }
  function paint() {
    var top = scroller.scrollTop, h = scroller.clientHeight || 600;
    var a = Math.max(0, Math.floor(top / ROW) - PAD), b = Math.min(rows.length, Math.ceil((top + h) / ROW) + PAD);
    pool.forEach(function (n, i) { if (i < a || i >= b) { if (n !== document.activeElement) { n.remove(); pool.delete(i); } } });
    for (var i = a; i < b; i++) if (!pool.has(i)) { var n = rowEl(rows[i], i); pool.set(i, n); spacer.appendChild(n); }
    var g = scroller.offsetWidth - scroller.clientWidth;          // keep the header aligned with a visible scrollbar
    document.documentElement.style.setProperty("--gutter", g + "px");
  }
  var raf = 0;
  scroller.addEventListener("scroll", function () { if (!raf) raf = requestAnimationFrame(function () { raf = 0; paint(); }); }, { passive: true });
  window.addEventListener("resize", paint);
  function skeleton() {
    for (var i = 0; i < 12; i++) {
      var s = el("div", "row skel"); s.setAttribute("aria-hidden", "true"); s.style.transform = "translateY(" + i * ROW + "px)";
      var n = el("span", "n"); n.appendChild(el("i")); var bar = el("i"); bar.style.width = (30 + (i * 37) % 45) + "%"; n.appendChild(bar);
      s.appendChild(n); ["38%", "55%", "70%"].forEach(function (w) { var c = el("span"); var x = el("i"); x.style.width = w; c.appendChild(x); s.appendChild(c); });
      spacer.appendChild(s);
    }
  }

  // ---- chrome -------------------------------------------------------------------------------------
  function parentOf(p) { var c = p.lastIndexOf("/"); return c < 0 ? "" : p.slice(0, c); }
  function crumbs() {
    var nav = $("crumbs"); nav.textContent = "";
    var parts = view.p ? view.p.split("/") : [], acc = "";
    var add = function (label, path, current) {
      var a = el("a", "", label); a.href = hashFor({ p: path, q: "", s: view.s, o: view.o, t: view.t, f: "" }) || "#";
      if (current) a.setAttribute("aria-current", "page");
      a.addEventListener("click", function (ev) { if (ev.metaKey || ev.ctrlKey || ev.shiftKey) return; ev.preventDefault(); go(path); });
      nav.appendChild(a);
    };
    add(info ? info.root : "Top", "", !parts.length);
    parts.forEach(function (p, i) { acc = acc ? acc + "/" + p : p; nav.appendChild(icon("chevron", "sep")); add(p, acc, i === parts.length - 1); });
  }
  function syncControls() {
    if ($("q").value !== view.q && document.activeElement !== $("q")) $("q").value = view.q;
    $("type").value = view.t;
    document.querySelectorAll(".sort").forEach(function (b) {
      b.parentNode.setAttribute("aria-sort", b.dataset.s === view.s ? (view.o === "asc" ? "ascending" : "descending") : "none");
      b.setAttribute("aria-label", b.textContent + (b.dataset.s === view.s ? ", sorted " + (view.o === "asc" ? "ascending" : "descending") : ", not sorted"));
    });
  }
  function render(keepScroll) {
    syncControls(); crumbs(); compute();
    if (!keepScroll) scroller.scrollTop = 0;
    paint();
    if (view.f) showFile(view.f); else hidePreview();
  }
  function go(path) { view.p = path; view.q = ""; view.f = ""; writeHash(false); render(); scroller.focus(); focusRow(0); }

  // ---- preview ------------------------------------------------------------------------------------
  function meta(dl, k, v) { dl.appendChild(el("dt", "", k)); dl.appendChild(el("dd", "", v)); }
  function splitDelimited(text, sep) {
    var out = [], row = [], cur = "", q = false;
    for (var i = 0; i < text.length; i++) {
      var ch = text[i];
      if (q) { if (ch === '"') { if (text[i + 1] === '"') { cur += '"'; i++; } else q = false; } else cur += ch; }
      else if (ch === '"' && cur === "" && sep === ",") q = true;
      else if (ch === sep) { row.push(cur); cur = ""; }
      else if (ch === "\n") { row.push(cur.replace(/\r$/, "")); out.push(row); row = []; cur = ""; }
      else cur += ch;
    }
    if (cur || row.length) { row.push(cur); out.push(row); }
    return out;
  }
  var LOCAL_URL = /^https?:\/\/(127\.0\.0\.1|localhost|[a-z0-9-]+(\.[a-z0-9-]+)*\.localhost)(:\d{1,5})?(\/[^\s"<>]*)?$/i;
  function tableFrom(rowsIn) {
    var t = el("table"), head = rowsIn[0] || [], thead = el("thead"), tr = el("tr");
    var numeric = head.map(function (_, c) { return rowsIn.slice(1).every(function (r) { return r[c] === undefined || r[c] === "" || /^-?[\d.,]+$/.test(r[c]); }); });
    head.forEach(function (h) { tr.appendChild(el("th", "", h)); }); thead.appendChild(tr); t.appendChild(thead);
    var tb = el("tbody");
    rowsIn.slice(1).forEach(function (r) {
      var row = el("tr");
      head.forEach(function (h, c) {
        var v = r[c] == null ? "" : r[c];
        if (!LOCAL_URL.test(v)) { row.appendChild(el("td", numeric[c] ? "num" : "", v)); return; }
        // a cell that is only an address on this machine (another local app) becomes a link to it; anything else stays text
        var td = el("td", "lnk"), a = el("a", "", h ? "Open in " + h : new URL(v).hostname);
        a.href = v; a.target = "_blank"; a.rel = "noopener noreferrer"; a.title = v;
        td.appendChild(a); row.appendChild(td);
      });
      tb.appendChild(row);
    });
    t.appendChild(tb); return t;
  }
  var pending = null;
  function showFile(path) {
    var it = byPath.get(path), box = $("preview"), body = $("pv-body");
    if (!it || it.dir) { view.f = ""; writeHash(true); hidePreview(); return; }
    selected = path; markSelected();
    $("pv-title").textContent = it.name;
    $("pv-ico").setAttribute("href", "#i-" + it.type);
    var dl = $("pv-meta"); dl.textContent = "";
    meta(dl, "Folder", it.parent ? info.root + "/" + it.parent : info.root);
    meta(dl, "Size", it.size < 1024 ? bytes(it.size) : bytes(it.size) + " (" + plural(it.size, "byte", "bytes") + ")");
    meta(dl, "Modified", dfLong.format(new Date(it.mtime * 1000)));
    meta(dl, "Type", TYPE[it.type] || "File");
    $("pv-dl").href = "/f/" + enc(it.path) + "?dl=1";
    $("pv-dl").setAttribute("download", it.name);
    body.textContent = ""; body.className = "pv-body";
    if (pending) pending.abort(); pending = null;
    var src = "/f/" + enc(it.path);
    if (it.type === "image" && RASTER.test(it.name)) {
      body.classList.add("img");
      var img = new Image(); img.alt = it.name; img.decoding = "async"; img.src = src;
      img.onerror = function () { body.textContent = ""; body.classList.remove("img"); body.appendChild(el("p", "msg", "This image could not be shown. Download it to open it in another app.")); };
      body.appendChild(img);
    } else if (it.type === "text") {
      var msg = el("p", "msg", "Loading…"); body.appendChild(msg);
      pending = new AbortController();
      fetch(src, { cache: "no-store", signal: pending.signal }).then(function (r) {
        if (!r.ok) return r.text().then(function (t) { throw new Error(t.trim() || "The server answered " + r.status + "."); });
        var cut = r.headers.get("X-Truncated");
        return r.text().then(function (t) {
          body.textContent = "";
          if (cut) body.appendChild(el("p", "note", "Showing the first 1 MB of " + bytes(+cut) + ". Download the file for the rest."));
          var ext = (it.name.split(".").pop() || "").toLowerCase();
          if ((ext === "tsv" || ext === "csv") && !cut && t.length < 400000) {
            var parsed = splitDelimited(t.replace(/\n$/, ""), ext === "tsv" ? "\t" : ",");
            if (parsed.length > 1 && parsed[0].length > 1) { body.appendChild(tableFrom(parsed)); return; }
          }
          if (!t.length) { body.appendChild(el("p", "msg", "This file is empty.")); return; }
          body.appendChild(el("pre", "", t));
        });
      }).catch(function (e) {
        if (e.name === "AbortError") return;
        body.textContent = ""; body.appendChild(el("p", "msg", "Could not read this file: " + (e.message || e)));
      });
    } else {
      body.appendChild(el("p", "msg", it.type === "link" ? "This is a link. Links that point outside the served folder cannot be opened or downloaded." :
        "There is no preview for this kind of file. Download it to open it in another app."));
    }
    var wasHidden = box.hidden; box.hidden = false;
    if (wasHidden) requestAnimationFrame(paint);
  }
  function hidePreview() {
    if (pending) { pending.abort(); pending = null; }
    if (!$("preview").hidden) { $("preview").hidden = true; requestAnimationFrame(paint); }
    if (selected) { selected = ""; markSelected(); }
  }
  function markSelected() { pool.forEach(function (n, i) { var it = rows[i]; if (it && !it.dir) n.setAttribute("aria-selected", String(it.path === selected)); }); }
  function closePreview() {
    var was = selected;
    if (view.f) { view.f = ""; writeHash(false); }
    hidePreview();
    var i = rows.findIndex(function (it) { return it.path === was; });
    if (i >= 0) focusRow(i);
  }
  $("pv-close").addEventListener("click", closePreview);

  // ---- rows: mouse and keyboard ------------------------------------------------------------------
  function openRow(n) {
    var it = rows[+n.dataset.i]; if (!it) return;
    if (it.dir) go(it.path); else { view.f = it.path; writeHash(false); showFile(it.path); }
  }
  function focusRow(i) {
    if (!rows.length) return;
    i = Math.max(0, Math.min(rows.length - 1, i));
    var y = i * ROW;
    if (y < scroller.scrollTop) scroller.scrollTop = y;
    else if (y + ROW > scroller.scrollTop + scroller.clientHeight) scroller.scrollTop = y + ROW - scroller.clientHeight;
    paint();
    var n = pool.get(i); if (n) { pool.forEach(function (x) { x.tabIndex = -1; }); n.tabIndex = 0; n.focus({ preventScroll: true }); }
  }
  spacer.addEventListener("click", function (ev) { var r = ev.target.closest(".r"); if (r) { focusRow(+r.dataset.i); openRow(r); } });
  scroller.addEventListener("keydown", function (ev) {
    var r = ev.target.closest && ev.target.closest(".r"), i = r ? +r.dataset.i : -1, page = Math.max(1, Math.floor(scroller.clientHeight / ROW) - 1);
    var k = ev.key;
    if (k === "Enter" && r) { ev.preventDefault(); openRow(r); }
    else if (k === "ArrowDown") { ev.preventDefault(); focusRow(i + 1); }
    else if (k === "ArrowUp") { ev.preventDefault(); focusRow(i < 0 ? 0 : i - 1); }
    else if (k === "PageDown") { ev.preventDefault(); focusRow(i + page); }
    else if (k === "PageUp") { ev.preventDefault(); focusRow(i - page); }
    else if (k === "Home") { ev.preventDefault(); focusRow(0); }
    else if (k === "End") { ev.preventDefault(); focusRow(rows.length - 1); }
  });
  scroller.addEventListener("focus", function (ev) { if (ev.target === scroller) focusRow(0); });
  scroller.tabIndex = 0;

  // ---- controls -----------------------------------------------------------------------------------
  var qt = 0;
  $("q").addEventListener("input", function () {
    clearTimeout(qt);
    qt = setTimeout(function () { view.q = $("q").value; view.f = ""; writeHash(true); render(); }, 70);
  });
  $("q").addEventListener("keydown", function (ev) {
    if (ev.key === "ArrowDown" || ev.key === "Enter") { ev.preventDefault(); scroller.focus(); focusRow(0); }
  });
  $("type").addEventListener("change", function () { view.t = $("type").value; writeHash(false); render(); });
  document.querySelectorAll(".sort").forEach(function (b) {
    b.addEventListener("click", function () {
      if (view.s === b.dataset.s) view.o = view.o === "asc" ? "desc" : "asc";
      else { view.s = b.dataset.s; view.o = b.dataset.s === "name" ? "asc" : "desc"; }
      writeHash(false); render(true);
    });
  });
  $("rescan").addEventListener("click", function () {
    var b = $("rescan"), lbl = b.querySelector("span"); b.disabled = true; lbl.textContent = "Rescanning…"; status("");
    fetch("/api/rescan", { method: "POST" }).then(function (r) { if (!r.ok) throw new Error("the server answered " + r.status); })
      .then(load).then(function () {
        readHash(); render(true);
        status("Rescanned at " + new Intl.DateTimeFormat(undefined, { timeStyle: "short" }).format(new Date()));
      })
      .catch(function (e) { status("Rescan failed: " + (e.message || e) + ". Is the server still running?", true); })
      .finally(function () { b.disabled = false; lbl.textContent = "Rescan"; });
  });
  document.addEventListener("keydown", function (ev) {
    var tag = (ev.target.tagName || "").toLowerCase(), typing = tag === "input" || tag === "select" || tag === "textarea";
    if (ev.key === "/" && !typing && !ev.metaKey && !ev.ctrlKey) { ev.preventDefault(); $("q").focus(); $("q").select(); }
    else if (ev.key === "Escape") {
      if (!$("preview").hidden) { ev.preventDefault(); closePreview(); }
      else if (ev.target === $("q") && $("q").value) { ev.preventDefault(); $("q").value = ""; view.q = ""; writeHash(true); render(); }
    }
    else if (ev.key === "Backspace" && !typing && view.p && !view.q) { ev.preventDefault(); go(parentOf(view.p)); }
  });
  window.addEventListener("hashchange", function () { readHash(); render(); });

  skeleton();
  load().then(function () { spacer.textContent = ""; readHash(); writeHash(true); render(); })
    .catch(function (e) {
      spacer.textContent = "";
      $("stats").textContent = "The index could not be read.";
      $("empty").hidden = false;
      $("empty-title").textContent = "Could not load the folder index";
      $("empty-body").textContent = String(e.message || e) + ". Check that the server is still running, then try again.";
      var act = $("empty-action"); act.textContent = "Try again"; act.hidden = false; act.onclick = function () { location.reload(); };
    });
})();
