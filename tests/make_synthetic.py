#!/usr/bin/env python3
"""
make_synthetic.py - a small catalogue in romgi's format in which every game is invented, and an inventory of an invented card.

  python3 tests/make_synthetic.py dist/synthetic            # writes romdb.db, version.json and inventory.tsv there

The tests of the "my collection" feature run on it, so they need neither romgi's catalogue nor anyone's card. Titles come from two word
lists; serials use a prefix no publisher has (ZZ); every download locator in it (URL, file name, host, torrent path, magnet, infohash)
carries the word LOCATOR, which is how the tests prove that none of them comes out of the new endpoints or the new view.

A few entries exist for one case each (CASES below): a serial, a link name, a bare title, a name with characters a file system
dislikes, two entries one name fits, two entries with one serial. Everything is deterministic: the same files every time.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import unicodedata
import re
from pathlib import Path

SCHEMA = """
CREATE TABLE platforms (id TEXT PRIMARY KEY, brand TEXT, name TEXT);
CREATE TABLE entries (slug TEXT PRIMARY KEY, rom_id TEXT, search_key TEXT, title TEXT, platform TEXT, boxart_url TEXT, ra_game_id INTEGER,
                      ra_num_achievements INTEGER, FOREIGN KEY (platform) REFERENCES platforms (id));
CREATE VIRTUAL TABLE entries_fts USING fts4(search_key, content='entries', tokenize=unicode61);
CREATE TABLE regions (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE regions_entries (entry TEXT, region TEXT, FOREIGN KEY (entry) REFERENCES entries (slug), FOREIGN KEY (region) REFERENCES regions (id));
CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT NOT NULL, homepage TEXT, kind TEXT NOT NULL, auth_required INTEGER NOT NULL DEFAULT 0,
                      priority INTEGER NOT NULL DEFAULT 0, manifest_json TEXT NOT NULL);
CREATE TABLE source_health (source_id TEXT PRIMARY KEY REFERENCES sources(id), status TEXT NOT NULL, last_checked INTEGER NOT NULL, reason TEXT,
                            entry_count INTEGER, link_count INTEGER);
CREATE TABLE user_sources (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, config_json TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE torrents (infohash TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), name TEXT, magnet TEXT, torrent_blob BLOB,
                       total_size INTEGER, piece_length INTEGER, file_count INTEGER, trackers_json TEXT, added_at INTEGER NOT NULL);
CREATE TABLE links (entry TEXT, name TEXT, type TEXT, format TEXT, url TEXT, filename TEXT, host TEXT, size INTEGER, size_str TEXT, source_url TEXT,
                    source_id TEXT REFERENCES sources(id), requires_auth INTEGER NOT NULL DEFAULT 0, torrent_infohash TEXT REFERENCES torrents(infohash),
                    torrent_file_index INTEGER, torrent_file_path TEXT, FOREIGN KEY (entry) REFERENCES entries (slug));
CREATE TABLE entry_groups (id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT, platform TEXT, member_count INTEGER NOT NULL, metadata_json TEXT);
CREATE TABLE entry_group_members (group_id TEXT NOT NULL REFERENCES entry_groups (id), entry TEXT NOT NULL REFERENCES entries (slug),
                                  member_index INTEGER, member_label TEXT, PRIMARY KEY (group_id, entry));
CREATE INDEX idx_entries_platform ON entries (platform);
CREATE INDEX idx_links_entry ON links (entry);
"""
PLATFORMS = [("gba", "Nintendo", "Game Boy Advance"), ("snes", "Nintendo", "Super Nintendo"), ("gb", "Nintendo", "Game Boy"),
             ("ps1", "Sony", "PlayStation"), ("smd", "Sega", "Mega Drive"), ("n64", "Nintendo", "Nintendo 64")]
SOURCES = ["minerva", "internet_archive", "nopaystation", "mariocube"]
REGIONS = [("us", "USA"), ("eu", "Europe"), ("jp", "Japan"), ("other", "Other")]
REGION_TAG = {"us": "USA", "eu": "Europe", "jp": "Japan"}
FIRST = ["Lantern", "Copper", "Moss", "Paper", "Velvet", "Harbor", "Ember", "Quiet", "Saffron", "Tin", "Willow", "Salt", "Marble", "Thistle", "Amber", "Fog"]
SECOND = ["Quest", "Circuit", "Orchard", "Parade", "Tides", "Garden", "Voyage", "Rally", "Keep", "Station", "Fable", "Derby"]

# One entry or pair for each matching case; the tests name them. (platform, title, serial, regions, link names)
CASES = [
    ("ps1", "Granite Lullaby (USA)", "ZZUS-90001", ["us"], ["Granite Lullaby (USA)"]),                  # found by its serial
    ("gba", "Nettle Almanac", "", ["us"], ["Nettle Almanac (USA) (Rev 2)"]),                            # found by a link's name
    ("gba", "Pebble Sonata", "", ["eu"], []),                                                           # found by its bare title (its links have no such name)
    ("snes", "Moss & Ember: Dusk", "", ["us"], ["Moss & Ember: Dusk (USA)"]),                           # found once the name is folded for a file system
    ("gba", "Twin Kites", "", ["us"], []), ("gba", "Twin Kites", "", ["jp"], []),                       # one title, two entries: ambiguous
    ("ps1", "Hollow Compass (USA) (Disc 1)", "ZZUS-90002", ["us"], ["Hollow Compass (USA) (Disc 1)"]),
    ("ps1", "Hollow Compass (USA) (Disc 2)", "ZZUS-90002", ["us"], ["Hollow Compass (USA) (Disc 2)"]),  # one serial, two entries: ambiguous by serial
    ("n64", "Tin Parade 64", "", ["us"], ["Tin Parade 64 (USA)"]),                                      # absent from the card, with the most achievements on its console
]
# The invented card: (folder, file, size, crc32, serial). Folders are the names a handheld gives them, not platform ids.
CARD = [
    ("PS", "disc-17.chd", 400_000_000, "", "ZZUS-90001"),                     # serial only: the file's name says nothing
    ("GBA", "Nettle Almanac (USA) (Rev 2).zip", 4_194_304, "0a1b2c3d", ""),   # a link's name
    ("GBA", "backup/Nettle Almanac (USA) (Rev 2).gba", 4_194_304, "", ""),    # the same entry again: a duplicate
    ("GBA", "Pebble Sonata.gba", 8_388_608, "", ""),                          # the bare title
    ("SFC", "Moss _ Ember_ Dusk (USA).sfc", 1_048_576, "", ""),               # the folded name
    ("GBA", "Twin Kites.gba", 2_097_152, "", ""),                             # fits two entries
    ("PS", "anything.chd", 300_000_000, "", "zzus 90002"),                    # a serial two entries share
    ("PS", "Hollow Compass (USA) (Disc 1).chd", 500_000_000, "", "ZZUS-90002"),  # the same shared serial, settled by the file's exact name
    ("SFC", "Nettle Almanac (USA) (Rev 2).sfc", 1, "", ""),                   # a Game Boy Advance name in the Super Nintendo folder: never matches
    ("GBA", "Homebrew Thing (World).gba", 65_536, "", ""),                    # nothing in the catalogue
    ("WonderBox", "Mystery.bin", 10, "", ""),                                 # a folder that is no platform
]


def slugify(t: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t.lower().replace("&", " and ").replace("+", " plus ")).strip("-")


def generated():
    """About 480 entries: on each platform 40 games, each in one to three regions, some with a revision, a beta or a DLC. Cartridge
    titles carry no region (the links' names do, like romgi's); PlayStation ones carry it and have a serial."""
    k = 0
    for pi, (plat, _brand, _name) in enumerate(PLATFORMS):
        for g in range(40):
            base = f"{FIRST[(g * 5 + pi * 3) % len(FIRST)]} {SECOND[(g * 7 + pi) % len(SECOND)]}" + (f" {g // 12 + 1}" if g >= 12 else "")
            regions = [["us"], ["us", "eu"], ["jp"], ["us", "eu", "jp"], ["eu"]][g % 5]
            for r in regions:
                tags = [""] + ([" (Rev 1)"] if g % 6 == 0 and r == "us" else []) + ([" (Beta)"] if g % 9 == 0 and r == regions[0] else []) + ([" (DLC)"] if g % 11 == 0 and r == regions[0] else [])
                for tag in tags:
                    k += 1
                    disc = plat == "ps1"
                    title = f"{base} ({REGION_TAG[r]}){tag}" if disc else f"{base}{tag}"
                    serial = f"ZZ{r.upper()[:2]}-{10000 + k}" if disc else ""
                    ra = (g * 13 + pi * 7) % 90 if g % 3 == 0 and tag in ("", " (Rev 1)") else 0
                    yield plat, title, serial, [r], [f"{base} ({REGION_TAG[r]}){tag}"], ra, k


def build(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    db = out / "romdb.db"
    db.unlink(missing_ok=True)
    w = sqlite3.connect(db)
    w.executescript(SCHEMA)
    w.executemany("INSERT INTO platforms VALUES (?, ?, ?)", PLATFORMS)
    w.executemany("INSERT INTO regions VALUES (?, ?)", REGIONS)
    for i, sid in enumerate(SOURCES):
        w.execute("INSERT INTO sources VALUES (?, ?, ?, 'catalog', 0, ?, '{}')", (sid, sid.title(), f"https://{sid}.example.test", i))
        w.execute("INSERT INTO source_health VALUES (?, 'ok', 1700000000, NULL, 0, 0)", (sid,))
    w.execute("INSERT INTO torrents VALUES ('LOCATORinfohash0001', 'minerva', 'Minerva_Myrient_v1.0/Minerva_Myrient - Synthetic - Pack One.torrent', "
              "'magnet:?xt=urn:btih:LOCATORinfohash0001', NULL, NULL, NULL, NULL, '[]', 1700000000)")
    rows = [(p, t, s, r, n, 0, 9000 + i) for i, (p, t, s, r, n) in enumerate(CASES)] + list(generated())
    seen: set[str] = set()
    for plat, title, serial, regions, names, ra, k in rows:
        if (plat, title) == ("n64", "Tin Parade 64"):
            ra = 140
        slug = slugify(title) + "-" + plat + "".join("-" + r for r in regions)
        if slug in seen:
            continue
        seen.add(slug)
        w.execute("INSERT INTO entries VALUES (?, ?, ?, ?, ?, NULL, ?, ?)", (slug, serial or None, slugify(title).replace("-", ""), title, plat, 500000 + k if ra else None, ra or None))
        w.executemany("INSERT INTO regions_entries VALUES (?, ?)", [(slug, r) for r in regions])
        # every entry has one link; every third a second from another source, every fifth one inside the torrent pack
        for j in range(1 + (k % 3 == 0) + (k % 5 == 0)):
            name = names[0] if names else f"{title} [dump {k}]"
            src = SOURCES[(k + j) % (2 if j == 0 else len(SOURCES))]
            pack = "LOCATORinfohash0001" if j == 2 or (j == 1 and k % 3) else None
            w.execute("INSERT INTO links VALUES (?, ?, 'Game', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
                      (slug, name, "zip" if plat != "ps1" else "bin/cue", None if pack else f"https://dl.example.test/LOCATOR/get/{k}-{j}", f"LOCATOR-file-{k}-{j}.zip",
                       None if pack else "LOCATOR.example.test", 1_000_000 + 4096 * k, f"{1 + k % 9} MB", f"https://dl.example.test/LOCATOR/page/{k}", src,
                       pack, k if pack else None, f"LOCATOR-pack/dir-{k}/{k}-{j}.zip" if pack else None))
    for sid in SOURCES:
        ne, nl = w.execute("SELECT COUNT(DISTINCT entry), COUNT(*) FROM links WHERE source_id = ?", (sid,)).fetchone()
        w.execute("UPDATE source_health SET entry_count = ?, link_count = ? WHERE source_id = ?", (ne, nl, sid))
    w.execute("INSERT INTO entries_fts(entries_fts) VALUES('rebuild')")
    w.commit()
    w.execute("VACUUM")
    ne, nl = (w.execute(q).fetchone()[0] for q in ("SELECT COUNT(*) FROM entries", "SELECT COUNT(*) FROM links"))
    ra = w.execute("SELECT COUNT(*) FROM entries WHERE ra_game_id IS NOT NULL").fetchone()[0]
    w.close()
    (out / "version.json").write_text(json.dumps({"version": "20990101", "generated_at": "2099-01-01T00:00:00Z", "schema_version": 4, "min_app_version": "1.2.0",
                                                  "size": db.stat().st_size, "uncompressed_size": db.stat().st_size, "entries": ne, "links": nl,
                                                  "platforms": len(PLATFORMS), "sources": len(SOURCES), "retroachievements": ra}, indent=2) + "\n")
    # the card: the cases above, and a plain copy of every seventh generated game under the name of its link
    card = list(CARD)
    folder = {"gba": "GBA", "snes": "SFC", "gb": "GB", "ps1": "PS", "smd": "MD", "n64": "n64"}
    for plat, _title, _serial, _regions, names, _ra, k in generated():
        if k % 7 == 0:
            card.append((folder[plat], names[0] + ".zip", 1_000_000 + k, f"{k * 2654435761 % (1 << 32):08x}", ""))
    (out / "inventory.tsv").write_text("# an invented card for the tests\nplatform\tfile\tsize\tcrc32\tserial\n" + "".join("\t".join(map(str, r)) + "\n" for r in card), encoding="utf-8")
    print(f"synthetic catalogue {db}: {ne} entries, {nl} links; inventory of {len(card)} files")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build(Path(sys.argv[1]))
