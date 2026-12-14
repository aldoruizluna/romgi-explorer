#!/usr/bin/env python3
"""
The List view's matcher and endpoint (lists.py, serve.py --list).

  python3 tests/test_lists.py

Builds its own small catalogue with made-up titles, so it needs no data. A list title must match its catalogue title exactly when the two
differ only by case, accents, punctuation, small words or a variant in brackets; match "close" only by a reading that names one game
("Disney's" on one side, spacing, romanized long vowels, a subtitle the catalogue adds, shares, spells out or leaves out when its series carries it, a "/" bundle's first game), never
a beta, hack or bootleg, and say which reading it was; open the best release first; and refuse a list that
is malformed or links anywhere but this machine. /api/list answers 404 with no list and re-matches when the list file changes.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lists  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f": {detail}" if detail and not cond else ""))
    if not cond:
        fails.append(name)


ENTRIES = [  # slug, title, platform, ra, regions
    ("star-pilot-us", "Star Pilot (USA)", "snes", 12, "us"),
    ("star-pilot-jp", "Star Pilot (Japan)", "snes", 0, "jp"),
    ("star-pilot-beta", "Star Pilot (Beta)", "snes", 0, "us"),
    ("star-pilot-ws", "Star Pilot (USA)", "ws", 0, "us"),
    ("cafe-racer", "Café Racer & Friends", "snes", 0, "eu"),
    ("moon-quest", "Moon Quest - The Lost Tower", "snes", 0, "us"),
    ("moon-quest-hack", "Moon Quest - Shadow Edition (Hack)", "snes", 0, "us"),
    ("river-run", "River Run - Part One", "snes", 0, "us"),
    ("river-run-2", "River Run - Part Two", "snes", 0, "us"),
    ("iron-fist-hack", "Iron Fist - Turbo (Hack)", "snes", 0, "us"),
    ("puzzle-pack", "Block Drop", "snes", 0, "us"),
    ("side-ship", "SideShip", "snes", 0, "us"),
    ("dawn-saga-us", "Dawn Saga - Eternal Night", "snes", 0, "us"),
    ("dawn-saga-jp", "Dawn Saga - Black Edition / Dawn Saga - Eternal Night", "snes", 0, "jp"),
    ("sky-hero-2", "Sky Hero 2 - Grand Saga", "snes", 0, "us"),
    ("star-pilot-2", "Star Pilot II - Ace Wing", "snes", 0, "us"),
    ("sky-party", "Disney's Sky Party", "snes", 0, "us"),
    ("kaze-bouken", "Kaze no Bouken - Shoujo Hen", "snes", 0, "jp"),
    ("hoshi-justice", "Hoshi no Seigi / Star Justice (USA)", "snes", 0, "us"),
    ("ace-wing", "Space Duel - Ace Wing", "snes", 0, "us"),
    ("crane-cave", "Dana Crane's Cave Run", "snes", 0, "us"),
]


def make_db(path):
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE platforms (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE entries (slug TEXT PRIMARY KEY, title TEXT, platform TEXT, ra_num_achievements INTEGER);
        CREATE TABLE regions_entries (entry TEXT, region TEXT);""")
    con.executemany("INSERT INTO platforms VALUES (?, ?)", [("snes", "Super Nintendo"), ("ws", "WonderStation")])
    for slug, title, plat, ra, reg in ENTRIES:
        con.execute("INSERT INTO entries VALUES (?, ?, ?, ?)", (slug, title, plat, ra))
        con.execute("INSERT INTO regions_entries VALUES (?, ?)", (slug, reg))
    con.commit()
    con.close()


def write(path, data):
    Path(path).write_text(json.dumps(data), encoding="utf-8")


def main():
    tmp = tempfile.mkdtemp(prefix="romgi-lists-")
    db = os.path.join(tmp, "romdb.db")
    make_db(db)

    # ---- normalising
    check("norm drops case, accents, punctuation and small words", lists.norm("The Café: Racer & Friends!") == "cafe racer friends")
    check("norm drops bracketed variants", lists.norm("Star Pilot (USA) [!]") == "star pilot")
    check("prefixes cut at subtitle separators", lists.prefixes("Moon Quest - The Lost Tower: Redux") == ["moon quest", "moon quest lost tower"])
    check("LESSER spots betas, hacks and bootlegs", all(lists.LESSER.search(t) for t in ("X (Beta)", "X (Hack)", "X (USA) (Proto 2)", "X (bootleg)")))
    check("LESSER leaves ordinary variants", not lists.LESSER.search("X (USA, Europe) (Rev 1)"))

    # ---- matching
    lst_path = os.path.join(tmp, "list.json")
    write(lst_path, {
        "title": "Test list", "statuses": {"have": "Have", "want": {"label": "Want", "tone": "warn"}},
        "groups": [
            {"name": "SNES", "platforms": ["snes"], "source": "http://top50.localhost:8790/#p=snes", "rows": [
                {"title": "Star Pilot", "status": "have", "source": "https://example.com/x", "note": "  on the card:\n star_pilot.sfc " + "x" * 300},
                "Cafe Racer and Friends",
                "Moon Quest",
                "River Run",
                "Iron Fist",
                "Block Drop / Tile Fall",
                "Nothing Like It",
                "Side Ship",
                "Dawn Saga",
                "Sky Hero 2: Saga",
                "Star Pilot: Ace Wing",
                "Star Pilot: The Lost Tower",
                "Disney's Star Pilot",
                "Disney's Moon Quest",
                "Sky Party",
                "Kaze no Boken: Shojo Hen",
                "Star Justice",
                "Ace Wing: Space Duel",
                "David Crane's Moon Quest",
            ]},
            {"name": "Nowhere", "platforms": ["vectron"], "source": "https://example.com/", "rows": [{"title": "Star Pilot", "note": 7}]},
        ]})
    lst = lists.load_list(lst_path)
    check("a group's loopback source is kept", lst["groups"][0]["source"] == "http://top50.localhost:8790/#p=snes")
    check("a group's outside source is dropped", lst["groups"][1]["source"] is None)
    check("a row's outside source is dropped", lst["groups"][0]["rows"][0]["source"] is None)
    note = lst["groups"][0]["rows"][0]["note"]
    check("a row's note keeps one line, capped", note.startswith("on the card: star_pilot.sfc x") and len(note) == lists.NOTE_MAX, note)
    check("a note that is not text is dropped", lst["groups"][1]["rows"][0]["note"] == "" and lst["groups"][0]["rows"][1]["note"] == "")
    res = lists.match_list(db, lst)
    rows = {r["title"]: r for r in res["groups"][0]["rows"]}
    sp = rows["Star Pilot"]
    check("exact: variants in brackets set aside", sp["match"] == "exact")
    check("exact: only the group's platforms", sp["platform"] == "snes" and sp["releases"] == 3, sp)
    check("best release: not the beta, USA first", sp["slug"] == "star-pilot-us", sp["slug"])
    check("RetroAchievements: the most any release has", sp["ra"] == 12)
    check("exact: & and 'and' read alike", rows["Cafe Racer and Friends"]["match"] == "exact")
    mq = rows["Moon Quest"]
    check("close: the catalogue adds a subtitle", mq["match"] == "close" and mq["slug"] == "moon-quest", mq)
    check("close: the hack is not counted as a release", mq["releases"] == 1, mq["releases"])
    check("none: two different subtitles are not guessed between", rows["River Run"]["match"] == "none")
    check("none: a hack alone is never a close match", rows["Iron Fist"]["match"] == "none")
    check("close: a bundle matches its first game", rows["Block Drop / Tile Fall"]["match"] == "close")
    check("none: an unknown title", rows["Nothing Like It"]["match"] == "none" and rows["Nothing Like It"]["slug"] is None)
    why = lambda t: (rows[t]["match"], rows[t]["why"])
    check("close: names that differ only in spacing", why("Side Ship") == ("close", "spacing"), why("Side Ship"))
    check("close: several subtitles that share one are one game", why("Dawn Saga") == ("close", "subtitle-shared") and rows["Dawn Saga"]["releases"] == 2,
          why("Dawn Saga"))
    check("close: the catalogue spells the subtitle out", why("Sky Hero 2: Saga") == ("close", "subtitle-shorter"), why("Sky Hero 2: Saga"))
    check("close: a series subtitle the catalogue leaves out", why("Star Pilot: Ace Wing") == ("close", "subtitle-dropped")
          and rows["Star Pilot: Ace Wing"]["slug"] == "star-pilot-us", why("Star Pilot: Ace Wing"))
    check("none: a subtitle borrowed from another series (a hack's) is not dropped", why("Star Pilot: The Lost Tower") == ("none", ""))
    check("close: the list adds Disney's", why("Disney's Star Pilot") == ("close", "prefix") and rows["Disney's Star Pilot"]["slug"] == "star-pilot-us")
    check("close: Disney's, then another reading", why("Disney's Moon Quest") == ("close", "prefix") and rows["Disney's Moon Quest"]["slug"] == "moon-quest")
    check("close: the catalogue adds Disney's", why("Sky Party") == ("close", "prefix") and rows["Sky Party"]["slug"] == "sky-party")
    check("close: long vowels romanized another way", why("Kaze no Boken: Shojo Hen") == ("close", "romanization"), why("Kaze no Boken: Shojo Hen"))
    check("romaji folds ou, oo, uu and oh", lists.romaji("ryuu ga gotoku") == lists.romaji("ryu ga gotoku")
          and lists.romaji("kaze no bouken") == "kazenoboken" and lists.romaji("ohsama") == "osama")
    check("close: one of the catalogue's names for the game", why("Star Justice") == ("close", "alt-name"), why("Star Justice"))
    check("close: the same parts in another order", why("Ace Wing: Space Duel") == ("close", "order"), why("Ace Wing: Space Duel"))
    check("close: another maker's name in front", why("David Crane's Moon Quest") == ("close", "prefix")
          and rows["David Crane's Moon Quest"]["slug"] == "moon-quest", why("David Crane's Moon Quest"))
    check("a possessive that is not a maker stays part of the title", lists.BRAND.match("Dana Crane's Cave Run") is None)
    check("exact matches carry no reason", why("Star Pilot") == ("exact", ""))
    check("close: the subtitle reading says so", why("Moon Quest") == ("close", "subtitle-added"))
    check("close: the bundle reading says so", why("Block Drop / Tile Fall") == ("close", "bundle"))
    check("ranks follow the list's order", [r["rank"] for r in res["groups"][0]["rows"]] == list(range(1, 20)))
    g2 = res["groups"][1]
    check("no-platform: an unknown platform matches nothing", g2["rows"][0]["match"] == "no-platform" and g2["unknown"] == ["vectron"])
    check("platform names come from the catalogue", res["groups"][0]["platformNames"] == ["Super Nintendo"])
    check("counts add up", sum(res["counts"].values()) == res["titles"] == 20, res["counts"])

    # ---- refusing a malformed list
    def refused(data):
        p = os.path.join(tmp, "bad.json")
        Path(p).write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        try:
            lists.load_list(p)
        except lists.ListError:
            return True
        return False
    check("refuse: not JSON", refused("{nope"))
    check("refuse: no groups", refused({"title": "x"}))
    check("refuse: a group without rows", refused({"groups": [{"name": "x"}]}))
    check("refuse: an empty title", refused({"groups": [{"name": "x", "rows": [" "]}]}))
    check("refuse: platforms that are not strings", refused({"groups": [{"name": "x", "platforms": [1], "rows": []}]}))
    check("refuse: an unknown tone", refused({"statuses": {"a": {"label": "A", "tone": "neon"}}, "groups": []}))
    check("refuse: too many titles", refused({"groups": [{"name": "x", "rows": ["t"] * (lists.MAX_ROWS + 1)}]}))
    check("loopback only", [lists.url_or_none(u) is not None for u in (
        "http://127.0.0.1:1/", "http://localhost/", "http://a.b.localhost:8790/#x", "http://localhost.evil.test/",
        "https://example.com/", "javascript:alert(1)", "http://127.0.0.1.evil.test/")] == [True, True, True, False, False, False, False])

    # ---- the endpoint
    import serve
    serve.State.db = db
    srv = serve.Server(("127.0.0.1", 0), serve.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def get(path):
        try:
            with urllib.request.urlopen(base + path, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")
    code, body = get("/api/list")
    check("/api/list: 404 without --list", code == 404 and "error" in body, code)
    serve.State.list_path = lst_path
    code, body = get("/api/list")
    check("/api/list: the matched list", code == 200 and body["titles"] == 20, code)
    time.sleep(0.05)
    write(lst_path, {"title": "Changed", "groups": [{"name": "SNES", "platforms": ["snes"], "rows": ["Star Pilot"]}]})
    os.utime(lst_path, (time.time() + 5, time.time() + 5))
    code, body = get("/api/list")
    check("/api/list: matched again when the file changes", code == 200 and body["title"] == "Changed" and body["titles"] == 1, body.get("title"))
    Path(lst_path).write_text("{broken", encoding="utf-8")
    os.utime(lst_path, (time.time() + 10, time.time() + 10))
    code, body = get("/api/list")
    check("/api/list: 500 with the reason when the file breaks", code == 500 and "error" in body, code)
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{len(fails)} failure(s)" if fails else "\nall list checks pass")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
