#!/usr/bin/env python3
"""
serve.py - run the romgi catalogue explorer against a local romdb.db.

  python3 serve.py --db path/to/romdb.db [--version-json path/to/version.json] [--port 8765] [--open] [--list my-list.json] [--inventory path/to/inventory.tsv]

Binds to 127.0.0.1 only. The database is opened read-only; the SQL console runs one SELECT at a time
under an authoriser, a row cap and a time limit. The first start builds the dataset (about half a minute)
and caches it next to this file; later starts load the cache.

--inventory names the inventory of a card (inventory.py writes one); without it, collection/inventory.tsv is read when it exists.
The server matches it against the catalogue and tells the page which entries are owned. That is all it does with it: the inventory
stays on this machine, in a folder git ignores, and is no part of the dataset or of anything bundle.py builds.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import build_dataset as bd
import inventory
import lists
from compose import compose

HERE = Path(__file__).resolve().parent
SAFE_PRAGMAS = {"table_info", "table_xinfo", "index_list", "index_info", "foreign_key_list", "page_count", "page_size",
                "quick_check", "database_list", "table_list", "user_version", "schema_version", "encoding"}
MAX_ROWS = 20000
KEPT = HERE / "collection" / "inventory.tsv"          # where an inventory loaded from the page is kept between starts; git ignores the folder
LIST_CAP = 20000                                      # file names sent to the page per list; a card holds fewer
# The largest request body read at all. An inventory travels as JSON text, where a tab or a line break takes two bytes, so twice the
# inventory's own limit (and a little for the wrapping) covers any inventory that could be accepted; a bigger body is refused unread.
MAX_BODY = 2 * inventory.MAX_BYTES + 4096


class State:
    db: str = ""
    list_path: str = ""              # --list: a list of titles kept outside the repository, matched against the catalogue
    list_cache: tuple = (None, None)  # (the list file's mtime, the matched list)
    dataset_gz: bytes = b""
    dims: dict = {}
    slugs: list = []
    catalogue = None           # inventory.Catalogue, built the first time an inventory is matched
    mine: dict = {"loaded": False}
    lock = threading.Lock()


def ro():
    con = sqlite3.connect(f"file:{State.db}?mode=ro", uri=True, check_same_thread=False)
    con.execute("PRAGMA query_only = ON")
    return con


def load_dataset(db, version_json, log=print):
    st = Path(db).stat()
    cache = HERE / "dist" / ".cache" / f"dataset.local.v{bd.BUILD_VERSION}.{st.st_size}-{int(st.st_mtime)}.json.gz"
    slugs_cache = cache.with_suffix(".slugs.json")
    if cache.exists() and slugs_cache.exists():
        log(f"using cached dataset {cache.name}")
        State.dataset_gz = cache.read_bytes()
        State.slugs = json.loads(slugs_cache.read_text())
    else:
        log("building the dataset from your database (first run only)...")
        ds = bd.build(db, local=True, version_json=version_json, keep_slugs=True, log=log)
        State.slugs = ds.pop("_slugs")
        State.dataset_gz = gzip.compress(bd.to_json_bytes(ds), 6)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(State.dataset_gz)
        slugs_cache.write_text(json.dumps(State.slugs))
        for old in cache.parent.glob("dataset.local.*"):       # keep only the cache for this database
            if not old.name.startswith(cache.stem.removesuffix(".json")):
                old.unlink()
    State.dims = json.loads(gzip.decompress(State.dataset_gz))["dims"]


def load_inventory(records, label):
    """Match an inventory and keep the answer for the page: positions of owned entries with their copies, and the per-platform report.
    Positions are in the dataset's order. The file names in the report are the inventory's own; nothing here is read from a link."""
    with State.lock:
        if State.catalogue is None:
            State.catalogue = inventory.Catalogue.from_db(State.db, State.slugs)
        res = inventory.match(records, State.catalogue)
        State.mine = {
            "loaded": True, "name": label, "records": res["records"], "n": len(State.slugs), "own": [[i, c] for i, c in res["own"].items()],
            "platforms": res["platforms"], "unknown": res["unknown"],
            "ambiguous": [[p, name, ids] for p, name, ids in res["ambiguous"][:LIST_CAP]], "unmatched": [[p, name] for p, name in res["unmatched"][:LIST_CAP]],
        }
    return State.mine


def start_inventory(path, log=print):
    """At start: the inventory named on the command line, else the one kept from an earlier visit. A file that cannot be read is
    reported and the explorer starts without it."""
    p = Path(path) if path else KEPT
    if not path and not p.exists():
        return
    try:
        mine = load_inventory(inventory.read(p), p.name)
    except inventory.InventoryError as e:
        State.mine = {"loaded": False, "error": str(e)}
        log(f"inventory not loaded: {e}")
        return
    log(f"inventory {p.name}: {mine['records']:,} records, {len(mine['own']):,} catalogue entries owned")


def post_inventory(body):
    """An inventory chosen in the page. It is checked and matched first, and only a good one replaces the kept copy."""
    text = body.get("text") if isinstance(body, dict) else None
    # measured with lone surrogates let through, so that parse() is the one to refuse them, naming the line
    if not isinstance(text, str) or len(text.encode("utf-8", "surrogatepass")) > inventory.MAX_BYTES:
        return {"error": "Send the inventory as text, at most %d MB." % (inventory.MAX_BYTES >> 20)}, 400
    try:
        records = inventory.parse(text)
    except inventory.InventoryError as e:
        return {"error": str(e)}, 400
    data = text.encode("utf-8")
    KEPT.parent.mkdir(exist_ok=True)
    # a temporary file of its own beside the kept copy, then one rename: two loads at once never write into the same file, and the
    # kept copy is always one whole inventory
    fd, tmp = tempfile.mkstemp(prefix=".inventory-", suffix=".tmp", dir=KEPT.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, KEPT)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return load_inventory(records, KEPT.name), 200


def forget_inventory():
    """Stop showing a collection and remove the copy this server kept. A file named with --inventory is the user's and is left alone."""
    with State.lock:
        State.mine = {"loaded": False}
        KEPT.unlink(missing_ok=True)
    return State.mine


def entry_detail(slug):
    con = ro()
    cur = con.execute("SELECT * FROM entries WHERE slug = ?", (slug,))
    row = cur.fetchone()
    if not row:
        return None
    entry = dict(zip([c[0] for c in cur.description], row))
    regions = [r[0] for r in con.execute("SELECT region FROM regions_entries WHERE entry = ? ORDER BY rowid", (slug,))]
    cur = con.execute("SELECT name, type, format, url, filename, host, size, size_str, source_url, source_id, requires_auth, "
                      "torrent_infohash, torrent_file_index, torrent_file_path FROM links WHERE entry = ?", (slug,))
    cols = [c[0] for c in cur.description]
    links = [dict(zip(cols, r)) for r in cur.fetchall()]
    types = {t: i for i, t in enumerate(State.dims["types"])}
    fmts = {f: i for i, f in enumerate(State.dims["formats"])}
    srcs = {s["id"]: i for i, s in enumerate(State.dims["sources"])}
    links.sort(key=lambda r: (srcs[r["source_id"]], types[bd.norm_type(r["type"])], fmts[r["format"] or ""], r["size"] or 0,
                              r["torrent_file_index"] if r["torrent_file_index"] is not None else -1, r["filename"] or ""))
    con.close()
    return {"entry": entry, "regions": regions, "links": links}


def run_sql(sql, limit):
    con = ro()
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

    def authorizer(action, a1, a2, db, trigger):
        if action in allowed:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA and (a1 or "").lower() in SAFE_PRAGMAS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    con.set_authorizer(authorizer)
    deadline = time.time() + 20
    con.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 20000)
    t0 = time.time()
    try:
        cur = con.execute(sql)
        cols = [c[0] for c in cur.description] if cur.description else []
        rows = cur.fetchmany(limit + 1)
    except sqlite3.Error as e:
        msg = str(e)
        if "interrupted" in msg:
            msg = "The query ran for more than 20 seconds and was stopped."
        elif "not authorized" in msg:
            msg = "Only read-only SELECT statements are allowed here."
        return {"error": msg}
    finally:
        con.close()
    truncated = len(rows) > limit
    rows = rows[:limit]

    def cell(v):
        return f"<blob {len(v)} bytes>" if isinstance(v, (bytes, bytearray)) else v
    return {"cols": cols, "rows": [[cell(v) for v in r] for r in rows], "truncated": truncated, "ms": round((time.time() - t0) * 1000)}


def sql_csv(sql):
    out = run_sql(sql, 500000)
    if "error" in out:
        return None, out["error"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(out["cols"])
    w.writerows(out["rows"])
    return buf.getvalue(), None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "romgi-explorer"

    def log_message(self, fmt, *args):
        # send_error() logs an HTTPStatus before any request line exists, so compare as text and only log API calls
        if "/api/" in (str(args[0]) if args else ""):
            sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    def _host_ok(self):
        # loopback names only; *.localhost always resolves to this machine (RFC 6761), e.g. http://romgi.localhost:8765
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost") or host.endswith(".localhost")

    def _origin_ok(self):
        # A browser names the page that sends a POST. Only this server's own page may: another site (or a sandboxed "null" origin) is
        # refused even if it managed to send the header below. No Origin at all is a tool such as curl, which the header check covers.
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        u = urlparse(origin)
        return u.scheme == "http" and u.netloc.lower() == (self.headers.get("Host") or "").lower()

    def _refuse(self, code, text):
        # the body was not read, so this connection cannot carry another request
        self.close_connection = True
        self._send(code, text, "text/plain", {"Connection": "close"})

    def _send(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "Forbidden host", "text/plain")
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._send(200, compose("local", standalone=True), "text/html; charset=utf-8")
        if u.path == "/api/dataset":
            return self._send(200, State.dataset_gz, "application/json; charset=utf-8", {"Content-Encoding": "gzip"})
        if u.path == "/api/entry":
            slug = parse_qs(u.query).get("slug", [""])[0]
            d = entry_detail(slug)
            return self._json(d) if d else self._json({"error": "unknown slug"}, 404)
        if u.path == "/api/slugs":
            return self._json(State.slugs)
        if u.path == "/api/mine":
            return self._json(State.mine)
        if u.path == "/api/list":
            if not State.list_path:
                return self._json({"error": "no list: start the server with --list path/to/list.json"}, 404)
            try:
                return self._json(matched_list())
            except (OSError, lists.ListError) as e:
                return self._json({"error": str(e)}, 500)
        if u.path == "/api/health":
            return self._json({"ok": True, "db": State.db})
        if u.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        return self._send(404, "Not found", "text/plain")

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Romgi") != "1" or not self._origin_ok():
            return self._refuse(403, "Forbidden")
        # the size is settled before a byte of the body is read: a missing or false length, or one past MAX_BODY, is refused unread
        length = self.headers.get("Content-Length")
        if length is None or not re.fullmatch(r"[0-9]+", length.strip()):
            return self._refuse(411, "Send a Content-Length")
        n = int(length)
        if n > MAX_BODY:
            return self._refuse(413, "The body is larger than %d MB" % (MAX_BODY >> 20))
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._json({"error": "bad json"}, 400)
        if not isinstance(body, dict):
            return self._json({"error": "bad json"}, 400)
        if self.path == "/api/mine":
            out, code = post_inventory(body)
            return self._json(out, code)
        if self.path == "/api/mine/forget":
            return self._json(forget_inventory())
        sql = (body.get("sql") or "").strip().rstrip(";")
        if not sql:
            return self._json({"error": "Type a query first."})
        if self.path == "/api/sql":
            return self._json(run_sql(sql, max(1, min(int(body.get("limit") or 1000), MAX_ROWS))))
        if self.path == "/api/sqlcsv":
            text, err = sql_csv(sql)
            return self._json({"error": err}, 400) if err else self._send(200, text, "text/csv; charset=utf-8")
        return self._send(404, "Not found", "text/plain")


_list_lock = threading.Lock()


def matched_list():
    """The list matched against the catalogue; matched again whenever the list file changes."""
    with _list_lock:
        mtime = Path(State.list_path).stat().st_mtime
        if State.list_cache[0] != mtime:
            State.list_cache = (mtime, lists.match_list(State.db, lists.load_list(State.list_path)))
        return State.list_cache[1]


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # a browser cancelling a request, or a port check that connects and hangs up, is not worth a traceback
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--version-json")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="open your default browser")
    ap.add_argument("--inventory", help="the inventory of a card to show as your collection (default: collection/inventory.tsv when it exists)")
    ap.add_argument("--list", help="a list of titles (JSON, see lists.py) to show as the List view; it stays on this machine")
    a = ap.parse_args()
    if not Path(a.db).exists():
        sys.exit(f"database not found: {a.db}")
    State.db = str(Path(a.db).resolve())
    load_dataset(State.db, a.version_json)
    start_inventory(a.inventory)
    if a.list:
        State.list_path = str(Path(a.list).resolve())
        try:
            res = matched_list()
        except (OSError, lists.ListError) as e:
            sys.exit(f"list: {e}")
        c = res["counts"]
        print(f"list {res['title']!r}: {res['titles']} titles, {c.get('exact', 0) + c.get('close', 0)} found in the catalogue", flush=True)
    srv = Server(("127.0.0.1", a.port), Handler)
    url = f"http://127.0.0.1:{a.port}/"
    print(f"romgi explorer ready: {url}  (database {State.db})", flush=True)
    if a.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
