#!/usr/bin/env python3
"""
The inventory of a card: what is read, what is refused, what matches, and what the local server says about it.

  python3 tests/test_inventory.py

Runs on an invented catalogue and an invented card (tests/make_synthetic.py), so it needs neither romgi's database nor anyone's files.
Each matching rule has a case that is compared with what must come out: a serial, a link's name, a bare title, a name folded for a file
system, a name that fits two entries, a serial two entries share, the same entry twice, the right name in the wrong console's folder, a
file the catalogue does not have, a folder that is no platform, and an empty card. A malformed file is refused with the line it is on.
The scanner is run over a folder tree made here, and the CRC32 it reports is compared with one computed from the bytes. The server's
answers are searched for every download locator the catalogue holds (they all carry one word in the invented catalogue): none may appear.
"""
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import inventory as I          # noqa: E402
import make_synthetic          # noqa: E402
import serve                   # noqa: E402

HEAD = "platform\tfile\tsize\tcrc32\tserial\n"


class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.temp.name)
        make_synthetic.build(cls.dir)
        cls.db = str(cls.dir / "romdb.db")
        con = sqlite3.connect(cls.db)
        cls.slugs = [r[0] for r in con.execute("SELECT slug FROM entries ORDER BY slug")]
        cls.rows = {r[0]: r for r in con.execute("SELECT slug, platform, title, COALESCE(rom_id, '') FROM entries")}
        cls.locators = {v for r in con.execute("SELECT url, filename, host, source_url, torrent_infohash, torrent_file_path FROM links") for v in r if v}
        cls.locators |= {v for r in con.execute("SELECT infohash, magnet FROM torrents") for v in r if v}
        con.close()
        cls.cat = I.Catalogue.from_db(cls.db, cls.slugs)
        cls.records = I.read(cls.dir / "inventory.tsv")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def at(self, platform, title, region=None):
        hits = [i for i, s in enumerate(self.slugs) if self.rows[s][1] == platform and self.rows[s][2] == title and (region is None or s.endswith("-" + region))]
        self.assertEqual(len(hits), 1, f"{platform} {title} {region}")
        return hits[0]

    def one(self, platform, file, serial=""):
        return I.match([I.Record(platform, file, 1, "", serial)], self.cat)


class Matching(Synthetic):
    def test_exact_serial(self):
        res = self.one("PS", "disc-17.chd", "ZZUS-90001")
        self.assertEqual(res["own"], {self.at("ps1", "Granite Lullaby (USA)"): 1})
        self.assertEqual(self.one("ps1", "x.chd", "zzus 90001")["own"], res["own"], "a serial is compared without its punctuation and case")

    def test_exact_link_name_with_and_without_extension(self):
        want = {self.at("gba", "Nettle Almanac"): 1}
        for file in ("Nettle Almanac (USA) (Rev 2).zip", "Nettle Almanac (USA) (Rev 2)", "deep/folder/Nettle Almanac (USA) (Rev 2).gba"):
            self.assertEqual(self.one("GBA", file)["own"], want, file)

    def test_exact_title(self):
        self.assertEqual(self.one("gba", "Pebble Sonata.gba")["own"], {self.at("gba", "Pebble Sonata"): 1})

    def test_sanitised_name(self):
        want = {self.at("snes", "Moss & Ember: Dusk"): 1}
        self.assertEqual(self.one("SFC", "Moss _ Ember_ Dusk (USA).sfc")["own"], want)       # as a file system stores the link's name
        self.assertEqual(self.one("SFC", "Moss _ Ember_ Dusk.sfc")["own"], want)             # and the title

    def test_nothing_fuzzy(self):
        for file in ("nettle almanac (usa) (rev 2).zip", "Nettle Almanac (USA).zip", "Nettle Almanac (USA) (Rev 2) [!].zip", "Nettle  Almanac.gba", "Pebble Sonata 2.gba"):
            res = self.one("GBA", file)
            self.assertEqual((res["own"], res["platforms"]["gba"]["unmatched"]), ({}, 1), file)

    def test_ambiguous_name_is_reported_not_guessed(self):
        res = self.one("GBA", "Twin Kites.gba")
        self.assertEqual(res["own"], {})
        self.assertEqual(res["ambiguous"], [("gba", "Twin Kites.gba", sorted([self.at("gba", "Twin Kites", "us"), self.at("gba", "Twin Kites", "jp")]))])
        self.assertEqual(res["platforms"]["gba"], {"records": 1, "matched": 0, "ambiguous": 1, "unmatched": 0, "duplicates": 0, "entries": 0})

    def test_ambiguous_serial(self):
        res = self.one("PS", "anything.chd", "ZZUS-90002")
        self.assertEqual(res["own"], {})
        self.assertEqual(len(res["ambiguous"][0][2]), 2)
        # ... while the disc's own name settles it
        self.assertEqual(self.one("PS", "Hollow Compass (USA) (Disc 2).chd")["own"], {self.at("ps1", "Hollow Compass (USA) (Disc 2)"): 1})

    def test_duplicates(self):
        recs = [I.Record("GBA", f, 1, "", "") for f in ("Nettle Almanac (USA) (Rev 2).zip", "copy/Nettle Almanac (USA) (Rev 2).gba", "Nettle Almanac.gba")]
        res = I.match(recs, self.cat)
        self.assertEqual(res["own"], {self.at("gba", "Nettle Almanac"): 3})
        self.assertEqual(res["platforms"]["gba"], {"records": 3, "matched": 3, "ambiguous": 0, "unmatched": 0, "duplicates": 2, "entries": 1})

    def test_wrong_platform_never_matches(self):
        for platform, file, serial in (("SFC", "Nettle Almanac (USA) (Rev 2).sfc", ""), ("gb", "Pebble Sonata.gb", ""), ("GBA", "x.gba", "ZZUS-90001"), ("smd", "Granite Lullaby (USA).md", "")):
            res = self.one(platform, file, serial)
            self.assertEqual(res["own"], {}, (platform, file))
            self.assertEqual(sum(p["unmatched"] for p in res["platforms"].values()), 1)

    def test_unknown_folder_and_folder_names(self):
        res = self.one("WonderBox", "Pebble Sonata.gba")
        self.assertEqual((res["own"], res["platforms"], res["unknown"]), ({}, {}, {"WonderBox": 1}))
        known = set(self.cat.platforms)
        for folder, plat in (("GBA", "gba"), ("gba", "gba"), ("SFC", "snes"), ("PS", "ps1"), ("MD", "smd"), ("Game Boy Advance", "gba"), ("N64", "n64")):
            self.assertEqual(I.platform_of(folder, known), plat, folder)
        self.assertIsNone(I.platform_of("FC", known), "a folder for a platform this catalogue lacks is unknown, not sent somewhere else")

    def test_empty_inventory(self):
        res = I.match(I.parse(HEAD), self.cat)
        self.assertEqual(res, {"records": 0, "own": {}, "platforms": {}, "unknown": {}, "ambiguous": [], "unmatched": []})

    def test_the_invented_card_against_a_brute_force_reading_of_the_rules(self):
        """The whole card, matched a second way: walk every entry for every record and apply the rules as the README states them."""
        res = I.match(self.records, self.cat)
        con = sqlite3.connect(self.db)
        names = {}
        for entry, name in con.execute("SELECT entry, name FROM links"):
            names.setdefault(entry, set()).add(name)
        con.close()
        fold = lambda s: "".join("_" if c in "&*/:`<>?\\|" else c for c in s)
        own, amb, un, unknown = {}, 0, 0, 0
        for r in self.records:
            plat = I.platform_of(r.platform, set(self.cat.platforms))
            if plat is None:
                unknown += 1
                continue
            last = r.file.split("/")[-1]
            forms = {last, last.rsplit(".", 1)[0]}
            serial = "".join(c for c in r.serial.upper() if c.isalnum())
            hits = [i for i, s in enumerate(self.slugs) if self.rows[s][1] == plat and serial and "".join(c for c in self.rows[s][3].upper() if c.isalnum()) == serial]
            if not hits:
                hits = [i for i, s in enumerate(self.slugs) if self.rows[s][1] == plat and any(f in ({n, fold(n)}) for n in {self.rows[s][2], *names.get(s, ())} for f in forms | {fold(x) for x in forms})]
            if len(hits) == 1:
                own[hits[0]] = own.get(hits[0], 0) + 1
            elif hits:
                amb += 1
            else:
                un += 1
        self.assertEqual(res["own"], dict(sorted(own.items())))
        self.assertEqual((len(res["ambiguous"]), len(res["unmatched"]), sum(res["unknown"].values())), (amb, un, unknown))
        self.assertEqual(sum(p["records"] for p in res["platforms"].values()) + unknown, len(self.records))
        for p in res["platforms"].values():
            self.assertEqual(p["records"], p["matched"] + p["ambiguous"] + p["unmatched"])
            self.assertEqual(p["matched"], p["entries"] + p["duplicates"])
        self.assertGreater(len(own), 40)
        self.assertEqual((amb, un, unknown), (2, 2, 1))


class Format(unittest.TestCase):
    def refused(self, text, why):
        with self.assertRaisesRegex(I.InventoryError, why):
            I.parse(text)

    def test_reads_what_dump_writes(self):
        recs = [I.Record("GBA", "a b (USA).zip", 12, "00ff00ff", ""), I.Record("ps1", "sub/c.chd", 0, "", "ZZUS-1")]
        self.assertEqual(I.parse(I.dump(recs)), recs)
        self.assertEqual(I.parse("\ufeff# note\n\nplatform\tfile\tsize\nGBA\tx.gba\t7\n"), [I.Record("GBA", "x.gba", 7, "", "")])

    def test_malformed_files_are_refused_with_the_reason(self):
        self.refused("", "empty")
        self.refused("GBA\tx.gba\t7\n", "line 1: the first line must be the header")
        self.refused("platform,file,size\nGBA,x.gba,7\n", "line 1: the first line must be the header")
        self.refused("platform\tfile\tsize\turl\nGBA\tx\t1\thttp://x\n", "line 1: the first line must be the header")
        self.refused(HEAD + "GBA\tx.gba\n", "line 2: 2 tab-separated values")
        self.refused(HEAD + "GBA\tx.gba\t1\t\t\textra\n", "line 2: 6 tab-separated values")
        self.refused(HEAD + "GBA\tx.gba\tbig\n", "line 2: the size must be a whole number")
        self.refused(HEAD + "GBA\tok.gba\t1\n\tx.gba\t1\n", "line 3: the platform and the file name cannot be empty")
        self.refused(HEAD + "GBA\tx.gba\t1\txyz\n", "line 2: a CRC32 is eight hex digits")
        self.refused(HEAD + "GBA\tx\x00.gba\t1\n", "not a text file")

    def test_a_file_that_is_not_text_or_not_there(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "card.tsv"
            p.write_bytes(b"platform\tfile\tsize\n\xff\xfe\tx\t1\n")
            with self.assertRaisesRegex(I.InventoryError, "not UTF-8"):
                I.read(p)
            with self.assertRaisesRegex(I.InventoryError, "no such file"):
                I.read(Path(d) / "missing.tsv")


class Scan(unittest.TestCase):
    def test_walks_a_card_and_reads_crcs_from_zip_directories(self):
        with tempfile.TemporaryDirectory() as d:
            roms = Path(d) / "Roms"
            payload = b"an invented cartridge image " * 400
            (roms / "GBA" / "Imgs").mkdir(parents=True)
            (roms / "PS").mkdir()
            (roms / ".hidden").mkdir()
            with zipfile.ZipFile(roms / "GBA" / "Nettle Almanac (USA) (Rev 2).zip", "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("Nettle Almanac (USA) (Rev 2).gba", payload)
            with zipfile.ZipFile(roms / "GBA" / "Two Files.zip", "w") as z:
                z.writestr("a.gba", b"a")
                z.writestr("b.gba", b"b")
            (roms / "GBA" / "Pebble Sonata.gba").write_bytes(b"x" * 100)
            (roms / "GBA" / "Pebble Sonata.sav").write_bytes(b"save")
            (roms / "GBA" / "Imgs" / "Pebble Sonata.png").write_bytes(b"png")
            (roms / "GBA" / ".DS_Store").write_bytes(b"junk")
            (roms / "PS" / "Granite Lullaby (USA).cue").write_text('FILE "Granite Lullaby (USA).bin" BINARY\n  TRACK 01 MODE2/2352\n')
            (roms / "PS" / "Granite Lullaby (USA).bin").write_bytes(b"d" * 5000)
            (roms / ".hidden" / "x.gba").write_bytes(b"x")
            cue = (roms / "PS" / "Granite Lullaby (USA).cue").stat().st_size
            two = (roms / "GBA" / "Two Files.zip").stat().st_size
            got = I.scan(d)
            self.assertEqual(got, [
                I.Record("GBA", "Nettle Almanac (USA) (Rev 2).zip", len(payload), f"{zlib.crc32(payload):08x}", ""),     # the size and CRC of the game inside
                I.Record("GBA", "Pebble Sonata.gba", 100, "", ""),
                I.Record("GBA", "Two Files.zip", two, "", ""),                                                           # several files: the zip stands for itself
                I.Record("PS", "Granite Lullaby (USA).cue", cue + 5000, "", ""),                                         # the sheet stands for its disc
            ])
            self.assertEqual(I.scan(roms), got, "the folder of console folders can be named directly")
            self.assertEqual(I.parse(I.dump(got)), got)


class Server(Synthetic):
    """The local server's three calls, over HTTP, with its kept copy sent to a temporary folder."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        serve.State.db, serve.State.slugs, serve.State.catalogue, serve.State.mine = cls.db, cls.slugs, None, {"loaded": False}
        cls.kept = serve.KEPT
        serve.KEPT = cls.dir / "kept" / "inventory.tsv"
        cls.srv = serve.Server(("127.0.0.1", 0), serve.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        serve.KEPT = cls.kept
        super().tearDownClass()

    def call(self, method, path, body=None, headers=None):
        con = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=20)
        con.request(method, path, json.dumps(body) if body is not None else None, {"Host": "127.0.0.1", **(headers or {})})
        r = con.getresponse()
        raw = r.read().decode("utf-8")
        con.close()
        return r.status, raw

    def test_load_report_forget(self):
        text = (self.dir / "inventory.tsv").read_text(encoding="utf-8")
        self.assertEqual(json.loads(self.call("GET", "/api/mine")[1]), {"loaded": False})
        self.assertEqual(self.call("POST", "/api/mine", {"text": text})[0], 403, "a page that is not the explorer's cannot post")
        code, raw = self.call("POST", "/api/mine", {"text": "not an inventory"}, {"X-Romgi": "1"})
        self.assertEqual(code, 400)
        self.assertIn("line 1: the first line must be the header", json.loads(raw)["error"])
        self.assertFalse(serve.KEPT.exists(), "a refused file was kept")
        code, raw = self.call("POST", "/api/mine", {"text": text}, {"X-Romgi": "1"})
        self.assertEqual(code, 200)
        got, want = json.loads(raw), I.match(self.records, self.cat)
        self.assertEqual({i: c for i, c in got["own"]}, want["own"])
        self.assertEqual((got["n"], got["records"], got["platforms"], got["unknown"]), (len(self.slugs), len(self.records), want["platforms"], want["unknown"]))
        self.assertEqual(serve.KEPT.read_text(encoding="utf-8"), text, "the kept copy is the file that was loaded")
        self.assertEqual(json.loads(self.call("GET", "/api/mine")[1]), got)
        # what comes back: positions, counts, and the card's own file names for what did not match. Nothing that says where a file is.
        matched_files = {r.file.split("/")[-1] for r in self.records} - {n for _, n in want["unmatched"]} - {n for _, n, _ in want["ambiguous"]}
        for answer in (raw, self.call("GET", "/api/mine")[1]):
            for loc in self.locators:
                self.assertNotIn(loc, answer)
            for word in ("LOCATOR", "http", "magnet:", "torrent", "://", ".example.test"):
                self.assertNotIn(word, answer)
            for name in matched_files:
                self.assertNotIn(name, answer, "a matched file's name (which is a link's name) was sent back")
        self.assertEqual(set(got), {"loaded", "name", "records", "n", "own", "platforms", "unknown", "ambiguous", "unmatched"})
        # a start with the kept copy shows the same collection
        serve.State.mine = {"loaded": False}
        serve.start_inventory(None, log=lambda *_: None)
        self.assertEqual(serve.State.mine, got)
        self.assertEqual(json.loads(self.call("POST", "/api/mine/forget", {}, {"X-Romgi": "1"})[1]), {"loaded": False})
        self.assertFalse(serve.KEPT.exists(), "forgetting left the kept copy behind")
        # an inventory named on the command line is read where it is and left there
        serve.start_inventory(str(self.dir / "inventory.tsv"), log=lambda *_: None)
        self.assertTrue(serve.State.mine["loaded"])
        serve.forget_inventory()
        self.assertTrue((self.dir / "inventory.tsv").exists())
        bad = self.dir / "bad.tsv"
        bad.write_text("platform\tfile\tsize\nGBA\tx.gba\tmany\n")
        serve.start_inventory(str(bad), log=lambda *_: None)
        self.assertEqual(serve.State.mine, {"loaded": False, "error": "line 2: the size must be a whole number of bytes, found 'many'"})

    def test_the_repository_ignores_the_kept_copy(self):
        self.assertEqual(self.kept, ROOT / "collection" / "inventory.tsv")
        self.assertIn("collection/", (ROOT / ".gitignore").read_text().split())


if __name__ == "__main__":
    unittest.main(verbosity=1)
