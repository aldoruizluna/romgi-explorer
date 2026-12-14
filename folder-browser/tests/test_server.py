"""Tests for folder-browser/server.py (standard library only).

  python3 -m unittest discover -s folder-browser/tests -v
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import server  # noqa: E402

UNUSUAL = ["with space.txt", "ünïcödé — ñ.md", "emoji 🎮.txt", "hash#and%percent.txt", "question?mark.txt",
           ".hidden", "..double-dot-prefix.txt", "quote'\"s.txt", "semi;colon&amp.txt", "trailing dot.", "UPPER.PNG",
           "plus+equals=.log", "tab\tname.txt", "a" * 200 + ".txt"]


def make_fixture(base: Path) -> tuple[Path, Path]:
    root, outside = base / "root", base / "outside"
    (outside / "secret-dir").mkdir(parents=True)
    (outside / "secret.txt").write_text("outside secret\n")
    (outside / "secret-dir" / "inner.txt").write_text("outside inner\n")
    root.mkdir()
    (root / "empty").mkdir()
    (root / "nested" / "deeper" / "deepest").mkdir(parents=True)
    (root / "nested" / "deeper" / "empty-too").mkdir()
    (root / "nested" / "notes.md").write_text("# notes\nhello\n")
    (root / "nested" / "deeper" / "data.json").write_text('{"a": 1}\n')
    (root / "nested" / "deeper" / "deepest" / "page.html").write_text("<script>alert(1)</script>\n")
    (root / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    (root / "blob.bin").write_bytes(os.urandom(5000))
    (root / "zero-bytes.txt").write_bytes(b"")
    (root / "weird").mkdir()
    for n in UNUSUAL:
        (root / "weird" / n).write_text(f"content of {n}\n")
    (root / "weird" / "sub dir with spaces").mkdir()
    (root / "weird" / "sub dir with spaces" / "x.txt").write_text("x\n")
    os.symlink(outside / "secret.txt", root / "link-out-file.txt")
    os.symlink(outside / "secret-dir", root / "link-out-dir")
    os.symlink(root / "nested" / "notes.md", root / "link-in.md")
    os.symlink("../../outside/secret.txt", root / "nested" / "relative-link-out.txt")
    return root, outside


def brute_listing(root: Path) -> set:
    """Independent listing: os.listdir recursion with lstat, no scandir, symlinks never followed."""
    out = set()

    def walk(rel: str):
        d = root / rel if rel else root
        for name in os.listdir(d):
            path = f"{rel}/{name}" if rel else name
            st = os.lstat(root / path)
            is_dir = stat.S_ISDIR(st.st_mode)
            out.add((path, is_dir, 0 if is_dir else st.st_size, int(st.st_mtime)))
            if is_dir:
                walk(path)
    walk("")
    return out


def hashed_tree(root: Path) -> dict:
    """Every entry under root (and root itself): type, size, mtime_ns, mode, link target, sha256 of content."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in [""] + dirnames + filenames:
            p = Path(dirpath) / name if name else Path(dirpath)
            st = os.lstat(p)
            rec = [stat.S_IFMT(st.st_mode), st.st_mode, st.st_size, st.st_mtime_ns]
            if stat.S_ISLNK(st.st_mode):
                rec.append(os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                rec.append(hashlib.sha256(p.read_bytes()).hexdigest())
            elif stat.S_ISDIR(st.st_mode):
                rec.append(sorted(os.listdir(p)))
            out[str(p.relative_to(root))] = rec
    return out


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fb-test-"))
        cls.root, cls.outside = make_fixture(cls.tmp)
        cls.before = hashed_tree(cls.root)
        cls.before_outside = hashed_tree(cls.outside)
        cls.srv = server.make_server(cls.root, port=0, quiet=True)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.tmp)

    def raw(self, method, path, host=None, body=None):
        """Send the path exactly as given (no client-side normalisation)."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        c.putheader("Host", host or f"127.0.0.1:{self.port}")
        if body is not None:
            c.putheader("Content-Length", str(len(body)))
        c.endheaders(body)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def fpath(self, rel):
        return "/f/" + "/".join(quote(p, safe="") for p in rel.split("/"))


class TestTraversal(ServerCase):
    REFUSED = [
        "/f/../outside/secret.txt",
        "/f/../../../../etc/passwd",
        "/f/nested/../../outside/secret.txt",
        "/f/%2e%2e/outside/secret.txt",
        "/f/%2E%2E/%2E%2E/etc/passwd",
        "/f/nested/%2e%2e/%2e%2e/outside/secret.txt",
        "/f/%2e%2e%2foutside%2fsecret.txt",
        "/f/..%2f..%2fetc%2fpasswd",
        "/f/.%2e/outside/secret.txt",
        "/f//etc/passwd",
        "/f/%2fetc%2fpasswd",
        "/f/%2Fetc/passwd",
        "/f/C:/Windows/win.ini",
        "/f/nested%5c..%5c..%5coutside%5csecret.txt",
        "/f/./pic.png",
        "/f/nested%00.txt",
        "/f/link-out-file.txt",
        "/f/link-out-dir/inner.txt",
        "/f/nested/relative-link-out.txt",
    ]

    def test_refused_with_403_and_plain_message(self):
        for p in self.REFUSED:
            with self.subTest(path=p):
                code, headers, body = self.raw("GET", p)
                self.assertEqual(code, 403, body)
                self.assertTrue(headers["Content-Type"].startswith("text/plain"))
                self.assertTrue(body.startswith(b"Forbidden"))
                self.assertNotIn(b"outside", body.replace(b"outside the served folder", b""))
                self.assertNotIn(b"root:", body)

    def test_absolute_path_of_a_real_file_inside_is_still_refused(self):
        code, _, _ = self.raw("GET", "/f/" + quote(str(self.root / "pic.png"), safe=""))
        self.assertEqual(code, 403)

    def test_inside_paths_still_work(self):
        for rel in ["nested/notes.md", "link-in.md", "weird/hash#and%percent.txt", "weird/question?mark.txt",
                    "weird/..double-dot-prefix.txt", "weird/sub dir with spaces/x.txt", "weird/emoji 🎮.txt"]:
            with self.subTest(rel=rel):
                code, _, body = self.raw("GET", self.fpath(rel))
                self.assertEqual(code, 200, body)
        self.assertEqual(self.raw("GET", self.fpath("link-in.md"))[2], b"# notes\nhello\n")

    def test_foreign_host_header_refused(self):
        self.assertEqual(self.raw("GET", "/api/index", host="evil.example:80")[0], 403)
        self.assertEqual(self.raw("GET", "/", host=f"attacker.test:{self.port}")[0], 403)
        self.assertEqual(self.raw("GET", "/", host=f"localhost:{self.port}")[0], 200)
        self.assertEqual(self.raw("GET", "/", host=f"top50.localhost:{self.port}")[0], 200)
        self.assertEqual(self.raw("GET", "/", host=f"a.b-c.localhost:{self.port}")[0], 200)
        self.assertEqual(self.raw("GET", "/", host=f"localhost.evil.test:{self.port}")[0], 403)
        self.assertEqual(self.raw("GET", "/", host=f"evil.test.localhost.:{self.port}")[0], 403)
        self.assertEqual(self.raw("GET", "/", host=f"top50.localhost:{self.port + 1}")[0], 403)

    def test_html_and_svg_are_never_served_as_documents(self):
        code, h, _ = self.raw("GET", self.fpath("nested/deeper/deepest/page.html"))
        self.assertEqual(code, 200)
        self.assertTrue(h["Content-Type"].startswith("text/plain"))
        self.assertIn("sandbox", h["Content-Security-Policy"])
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")

    def test_unknown_kinds_are_downloads(self):
        code, h, body = self.raw("GET", self.fpath("blob.bin"))
        self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"], "application/octet-stream")
        self.assertTrue(h["Content-Disposition"].startswith("attachment"))
        self.assertEqual(body, (self.root / "blob.bin").read_bytes())


class TestBinding(ServerCase):
    def test_server_address_is_loopback(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        self.assertEqual(server.HOST, "127.0.0.1")

    def test_no_option_to_change_the_host(self):
        with self.assertRaises(SystemExit):
            with open(os.devnull, "w") as dn:
                old, sys.stderr = sys.stderr, dn
                try:
                    server.main([str(self.root), "--host", "0.0.0.0"])
                finally:
                    sys.stderr = old

    def test_not_reachable_on_other_interfaces(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.0.2.1", 9))              # TEST-NET-1: no packet is sent for a UDP connect
            lan = s.getsockname()[0]
            s.close()
        except OSError:
            self.skipTest("no non-loopback IPv4 address")
        if lan.startswith("127."):
            self.skipTest("no non-loopback IPv4 address")
        with self.assertRaises(OSError):
            socket.create_connection((lan, self.port), timeout=2).close()

    def test_run_sh_listens_on_loopback_only(self):
        if not shutil.which("lsof"):
            self.skipTest("lsof not available")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        proc = subprocess.Popen([str(HERE.parent / "run.sh"), str(self.root), "--port", str(port)],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            line = proc.stdout.readline()
            self.assertIn(f"http://127.0.0.1:{port}/", line)
            out = ""
            for _ in range(30):
                out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-a", "-p", str(proc.pid)],
                                     capture_output=True, text=True).stdout
                if "LISTEN" in out:
                    break
                time.sleep(0.1)
            listen = [l for l in out.splitlines() if "LISTEN" in l]
            self.assertTrue(listen, out)
            for l in listen:
                self.assertIn(f"127.0.0.1:{port}", l)
                self.assertNotIn("*:", l)
        finally:
            proc.terminate()
            proc.wait(5)
            proc.stdout.close()


class TestIndex(ServerCase):
    def test_index_matches_brute_force_listing(self):
        code, _, body = self.raw("GET", "/api/index")
        self.assertEqual(code, 200)
        idx = json.loads(body)
        got = {(e[0], e[1], e[2], e[3]) for e in idx["entries"]}
        self.assertEqual(got, brute_listing(self.root))
        self.assertEqual(idx["count"], len(got))
        self.assertEqual(idx["total"], sum(e[2] for e in got if not e[1]))
        paths = {e[0] for e in idx["entries"]}
        for p in ["empty", "nested/deeper/empty-too", "weird/tab\tname.txt", "weird/emoji 🎮.txt", "link-out-dir"]:
            self.assertIn(p, paths)
        self.assertNotIn("link-out-dir/inner.txt", paths)    # symlinked folders are listed, never walked into
        types = {e[0]: e[4] for e in idx["entries"]}
        self.assertEqual(types["empty"], "folder")
        self.assertEqual(types["pic.png"], "image")
        self.assertEqual(types["weird/UPPER.PNG"], "image")
        self.assertEqual(types["nested/notes.md"], "text")
        self.assertEqual(types["link-out-file.txt"], "link")
        self.assertEqual(types["blob.bin"], "other")

    def test_rescan_picks_up_changes_made_outside_the_app(self):
        extra = self.root / "added-later.txt"
        extra.write_text("new\n")
        try:
            code, _, body = self.raw("POST", "/api/rescan", body=b"")
            self.assertEqual(code, 200)
            idx = json.loads(self.raw("GET", "/api/index")[2])
            self.assertIn("added-later.txt", {e[0] for e in idx["entries"]})
        finally:
            extra.unlink()
            self.raw("POST", "/api/rescan", body=b"")


class TestReadOnly(ServerCase):
    def test_full_browse_changes_nothing(self):
        idx = json.loads(self.raw("GET", "/api/index")[2])
        for p in ["/", "/app.js", "/app.css", "/api/index"]:
            self.assertEqual(self.raw("GET", p)[0], 200)
        for e in idx["entries"]:
            for suffix in ("", "?dl=1"):
                code, _, _ = self.raw("GET", self.fpath(e[0]) + suffix)
                self.assertIn(code, (200, 403, 404))
                self.raw("HEAD", self.fpath(e[0]) + suffix)
        for p in TestTraversal.REFUSED:
            self.raw("GET", p)
        self.raw("POST", "/api/rescan", body=b"")
        for method in ("PUT", "DELETE", "PATCH"):
            self.assertIn(self.raw(method, self.fpath("pic.png"), body=b"x")[0], (403, 404, 405, 501))
        self.assertEqual(hashed_tree(self.root), self.before)
        self.assertEqual(hashed_tree(self.outside), self.before_outside)


if __name__ == "__main__":
    unittest.main(verbosity=2)
