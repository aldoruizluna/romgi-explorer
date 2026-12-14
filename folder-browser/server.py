#!/usr/bin/env python3
"""
server.py - serve a read-only, browsable view of one folder on this machine.

  python3 server.py /path/to/folder [--port 8790]

Listens on 127.0.0.1 only (there is no option to change that). Walks the folder once at start, holds the
index in memory and rescans on request. Every requested path is resolved and must stay inside the folder;
anything else gets a 403. Nothing here opens a file for writing, renames or deletes anything.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

HOST = "127.0.0.1"
DEFAULT_PORT = 8790
HERE = Path(__file__).resolve().parent
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8")}
PAGE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
FILE_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"

TYPES = {
    "text": "txt md markdown rst log csv tsv json jsonl xml yaml yml toml ini cfg conf html htm css js mjs ts tsx jsx py rb go rs "
            "java c h cpp hpp cs sh zsh bash fish sql lua pl php swift kt dart r m tex srt vtt nfo diz cue gitignore env svg".split(),
    "image": "png jpg jpeg gif webp bmp ico avif svg tif tiff heic".split(),
    "audio": "mp3 wav flac ogg oga m4a aac opus aiff".split(),
    "video": "mp4 m4v mov mkv webm avi wmv".split(),
    "archive": "zip 7z rar tar gz tgz bz2 xz zst lz4 iso img dmg chd cso".split(),
    "document": "pdf doc docx xls xlsx ppt pptx odt ods odp rtf epub pages numbers key".split(),
}
EXT_TYPE = {}
for _t, _exts in TYPES.items():
    for _e in _exts:
        EXT_TYPE.setdefault(_e, _t)          # svg is text first: it previews as source, never as a live document
PREVIEW_IMAGE = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "avif"}   # raster only; an svg could carry script
TEXT_PREVIEW_LIMIT = 1024 * 1024


class Forbidden(Exception):
    pass


def kind_of(name: str, is_dir: bool, is_link: bool) -> str:
    if is_dir:
        return "folder"
    if is_link:
        return "link"
    stem, dot, ext = name.rpartition(".")
    ext = ext.lower() if dot and stem else (name[1:].lower() if name.startswith(".") else "")
    return EXT_TYPE.get(ext, "other")


def build_index(root: Path) -> dict:
    """Walk root once (symlinks are listed, never followed). Entries: [path, is_dir, size, mtime, type]."""
    entries, total, errors = [], 0, 0
    stack = [""]
    while stack:
        rel = stack.pop()
        try:
            with os.scandir(root / rel if rel else root) as it:
                items = list(it)
        except OSError:
            errors += 1
            continue
        for de in items:
            path = f"{rel}/{de.name}" if rel else de.name
            try:
                st = de.stat(follow_symlinks=False)
            except OSError:
                errors += 1
                continue
            is_link = stat.S_ISLNK(st.st_mode)
            is_dir = stat.S_ISDIR(st.st_mode)
            size = 0 if is_dir else st.st_size
            if not is_dir:
                total += size
            entries.append([path, is_dir, size, int(st.st_mtime), kind_of(de.name, is_dir, is_link)])
            if is_dir:
                stack.append(path)
    entries.sort(key=lambda e: e[0])
    return {"root": root.name or str(root), "count": len(entries), "files": sum(1 for e in entries if not e[1]),
            "folders": sum(1 for e in entries if e[1]), "total": total, "errors": errors,
            "scanned": int(time.time()), "entries": entries}


def safe_resolve(root: Path, raw: str) -> Path:
    """Map a request path (already percent-decoded once) to a real path inside root, or raise Forbidden."""
    if "\x00" in raw or "\\" in raw:
        raise Forbidden("This path is not allowed.")
    if raw.startswith("/") or (len(raw) > 1 and raw[1] == ":"):
        raise Forbidden("Absolute paths are not allowed.")
    parts = raw.split("/")
    if any(p in ("..", ".") for p in parts):
        raise Forbidden("Paths with '..' are not allowed.")
    real = Path(os.path.realpath(root / raw))
    if real != root and root not in real.parents:
        raise Forbidden("This path points outside the served folder.")
    return real


class State:
    root: Path = Path(".")
    index: dict = {}
    index_json: bytes = b""
    lock = threading.Lock()

    @classmethod
    def scan(cls):
        idx = build_index(cls.root)
        with cls.lock:
            cls.index = idx
            cls.index_json = json.dumps(idx, ensure_ascii=False, separators=(",", ":")).encode()


class Handler(BaseHTTPRequestHandler):
    server_version = "folder-browser"
    sys_version = ""

    def log_message(self, fmt, *args):
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # -- helpers ---------------------------------------------------------------------------------------
    def send_bytes(self, code, body: bytes, ctype, extra=None, head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def plain(self, code, msg, head=False):
        self.send_bytes(code, (msg + "\n").encode(), "text/plain; charset=utf-8", head=head)

    def host_ok(self) -> bool:
        # Refuse requests whose Host is not this loopback address (DNS rebinding from a web page).
        # *.localhost names always resolve to this machine (RFC 6761), so e.g. http://top50.localhost:8790 is allowed.
        host = (self.headers.get("Host") or "").lower()
        name, _, port = host.rpartition(":")
        if port != str(self.server.server_address[1]):
            return False
        return name in ("127.0.0.1", "localhost") or (name.endswith(".localhost") and all(
            lbl and lbl.replace("-", "").isalnum() and lbl.isascii() for lbl in name[:-len(".localhost")].split(".")))

    # -- routes ----------------------------------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        if not self.host_ok():
            return self.plain(403, "Forbidden: unexpected Host header.", head)
        split = urlsplit(self.path)
        path, query = split.path, split.query
        if path in STATIC:
            name, ctype = STATIC[path]
            return self.send_bytes(200, (HERE / "web" / name).read_bytes(), ctype, {"Content-Security-Policy": PAGE_CSP}, head)
        if path == "/api/index":
            with State.lock:
                body = State.index_json
            return self.send_bytes(200, body, "application/json; charset=utf-8", head=head)
        if path.startswith("/f/"):
            return self.serve_file(path[3:], "dl=1" in query.split("&"), head)
        return self.plain(404, "Not found.", head)

    def do_POST(self):
        if not self.host_ok():
            return self.plain(403, "Forbidden: unexpected Host header.")
        if urlsplit(self.path).path != "/api/rescan":
            return self.plain(404, "Not found.")
        State.scan()
        with State.lock:
            idx = State.index
        body = json.dumps({k: v for k, v in idx.items() if k != "entries"}).encode()
        self.send_bytes(200, body, "application/json; charset=utf-8")

    def serve_file(self, encoded: str, download: bool, head: bool):
        raw = unquote(encoded, errors="strict") if encoded else ""
        try:
            real = safe_resolve(State.root, raw)
        except (Forbidden, UnicodeDecodeError) as e:
            return self.plain(403, f"Forbidden: {e}" if isinstance(e, Forbidden) else "Forbidden: bad encoding.", head)
        if not real.is_file():
            return self.plain(404, "Not found (or not a file).", head)
        name = real.name
        ext = name.rpartition(".")[2].lower() if "." in name else ""
        kind = EXT_TYPE.get(ext, "other")
        size = real.stat().st_size
        if download:
            ctype = "application/octet-stream"
        elif ext in PREVIEW_IMAGE:
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        elif kind == "text":
            ctype = "text/plain; charset=utf-8"     # html, svg and scripts are shown as source, never run
        else:
            ctype = "application/octet-stream"
            download = True
        ascii_name = name.encode("ascii", "replace").decode().replace('"', "_").replace("?", "_")
        disp = "attachment" if download else "inline"
        extra = {"Content-Security-Policy": FILE_CSP,
                 "Content-Disposition": f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote_utf8(name)}"}
        limit = TEXT_PREVIEW_LIMIT if (kind == "text" and not download) else None
        send = size if limit is None else min(size, limit)
        if limit is not None and size > limit:
            extra["X-Truncated"] = str(size)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(send))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if head:
            return
        with open(real, "rb") as fh:                  # read-only: the only open() on served files
            left = send
            while left > 0:
                chunk = fh.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def quote_utf8(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def make_server(root, port=DEFAULT_PORT, quiet=False) -> ThreadingHTTPServer:
    State.root = Path(os.path.realpath(root))
    if not State.root.is_dir():
        raise SystemExit(f"not a folder: {root}")
    State.scan()
    srv = ThreadingHTTPServer((HOST, port), Handler)   # 127.0.0.1 only, by design
    srv.daemon_threads = True
    srv.quiet = quiet
    return srv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Serve a read-only, browsable view of one folder on 127.0.0.1.")
    ap.add_argument("folder")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    a = ap.parse_args(argv)
    srv = make_server(a.folder, a.port)
    idx = State.index
    print(f"serving {State.root} ({idx['files']:,} files, {idx['folders']:,} folders) "
          f"on http://{HOST}:{srv.server_address[1]}/  (Ctrl-C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
