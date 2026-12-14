#!/usr/bin/env python3
"""
inventory.py - what is on a memory card, as a plain file, and which catalogue entries those files are.

  python3 inventory.py scan /Volumes/CARD --out collection/inventory.tsv      # walk Roms/<console>/... and write the inventory
  python3 inventory.py match collection/inventory.tsv --db data/romdb.db      # print what matches, per console

The inventory is a tab-separated text file (UTF-8), one game file per line, with this header:

  platform <TAB> file <TAB> size [<TAB> crc32] [<TAB> serial]

platform   a catalogue platform id (gba, snes, ps1, ...) or the console folder's name on the card (GBA, SFC, PS, ...; the table below)
file       the file's name; a path inside the console folder is fine, only its last part is compared
size       bytes, a whole number
crc32      optional, eight hex digits. The catalogue holds no checksums, so it is carried along and never compared.
serial     optional, the game's serial (SLUS-00594, ...), compared where the catalogue has serials for that platform

Blank lines and lines that start with # are skipped. Anything else that does not fit is refused with the line it is on: a file that
is half-read would look like a card with games missing.

Matching is exact and stays on one platform. A record with a serial the catalogue has on that platform is that entry; when two entries
share the serial, the file's name (compared as below) settles which one, and if it does not, the record is ambiguous. Without a
serial, the file's name (as written and without a known ROM, disc or archive extension, as written and with the characters a file
system dislikes turned to underscores, the same folding reference.py uses) must equal an entry's title or the name of one of its links.
Both sides are put in Unicode normal form C first, because a file system may store "é" as "e" plus a combining accent: those two
spellings are the same text, not a near match. Serials are compared without case and punctuation (SLUS-00594 = slus 00594), as
reference.py compares them. Nothing else is folded: not case, not tags, not other platforms. A record that fits two entries is
reported as ambiguous and counts for neither, and one that fits none is unmatched.

The inventory describes one person's card. It is read from wherever it is kept and never becomes part of the catalogue's files; the
folder collection/ in this repository is ignored by git for that purpose. This module reads the catalogue's link names to compare
them, and gives back positions of entries and counts only: no link name, file name, URL or torrent path leaves it.
"""
from __future__ import annotations

import argparse
import collections
import os
import re
import sqlite3
import sys
import unicodedata
import zipfile
from pathlib import Path

from reference import norm_serial, sanitize

HEADER = ("platform", "file", "size", "crc32", "serial")
REQUIRED = HEADER[:3]
MAX_BYTES = 64 << 20          # an inventory of a hundred thousand files is a few megabytes; more than this is some other file
MAX_RECORDS = 500_000

# The names handhelds give their console folders, lower case, and the catalogue platform each one holds. A folder named like a
# platform id needs no line here. A folder that is in neither is reported, not guessed: edit the platform column instead.
FOLDERS = {
    "fc": "nes", "famicom": "nes", "sfc": "snes", "superfamicom": "snes", "supernintendo": "snes", "md": "smd", "megadrive": "smd",
    "genesis": "smd", "gen": "smd", "ms": "sms", "mastersystem": "sms", "gamegear": "gg", "pce": "tg16", "pcengine": "tg16",
    "turbografx16": "tg16", "pcecd": "tgcd", "pcenginecd": "tgcd", "ps": "ps1", "psx": "ps1", "playstation": "ps1", "dreamcast": "dc",
    "saturn": "sat", "segacd": "scd", "megacd": "scd", "sega32x": "32x", "atari2600": "a26", "atari5200": "a52", "atari7800": "a78",
    "atarilynx": "lynx", "jaguar": "jag", "virtualboy": "vb", "colecovision": "cv", "coleco": "cv", "intellivision": "intv",
    "neogeocd": "ngcd", "neocd": "ngcd", "pokemini": "min", "pokemonmini": "min", "arcade": "mame", "fba": "fbneo", "gamecube": "gc",
    "ngc": "gc", "n64dd": "ndd", "gameboy": "gb", "gameboycolor": "gbc", "gameboyadvance": "gba", "nintendods": "nds",
}
# What sits beside the games on a card and is not one: pictures, saves, emulator files, lists. Only the scanner uses these.
NOT_GAMES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".txt", ".xml", ".json", ".db", ".cfg", ".ini", ".dat", ".log", ".srm", ".sav",
             ".state", ".rtc", ".m3u", ".pdf", ".nfo", ".md", ".sh", ".py", ".ips", ".bps", ".ups", ".cht", ".mp3", ".mp4", ".ttf"}
SKIP_DIRS = {"imgs", "images", "media", "saves", "save", "states", "manuals", "bios", "cheats", "textures", "shaders"}
# The extensions a game file on a card ends in: ROM images, disc images and archives, lower case. Matching drops one of these and
# nothing else, so "Game v1.1" stays "Game v1.1" (a ".1" is part of the name, not a file type).
GAME_EXTENSIONS = {
    "zip", "7z", "rar", "gz", "chd", "cue", "bin", "iso", "img", "ccd", "mds", "mdf", "cso", "pbp", "m3u", "gdi", "cdi", "rvz", "gcm",
    "gcz", "wbfs", "wad", "nsp", "xci", "3ds", "cia", "nds", "gba", "gb", "gbc", "sgb", "nes", "fds", "unf", "sfc", "smc", "fig", "swc",
    "n64", "z64", "v64", "ndd", "md", "smd", "gen", "sms", "gg", "sg", "32x", "pce", "sgx", "a26", "a52", "a78", "lnx", "lynx", "jag",
    "j64", "vb", "vboy", "col", "int", "ngp", "ngc", "ws", "wsc", "min", "pkg", "elf", "dol", "rom",
}


class InventoryError(ValueError):
    """The file is not an inventory this explorer reads; the message says where and why."""


Record = collections.namedtuple("Record", "platform file size crc32 serial")


# ------------------------------------------------------------------------------------------------------------------------ reading
def parse(text: str) -> list[Record]:
    """Every record of an inventory, or InventoryError naming the first line that is wrong."""
    if "\x00" in text:
        raise InventoryError("this is not a text file (it holds a zero byte)")
    cols = None
    out: list[Record] = []
    # Lines end at "\n" (or "\r\n") and nowhere else: str.splitlines() would also cut at U+0085, U+2028 and the like, which turn up in
    # garbled file names, and the half-lines would make a good file look malformed.
    for n, line in enumerate(text.lstrip("\ufeff").split("\n"), 1):
        line = line[:-1] if line.endswith("\r") else line
        if not line.strip() or line.startswith("#"):
            continue
        try:
            line.encode("utf-8")
        except UnicodeEncodeError as e:              # a lone surrogate, which only a JSON body can carry: it is no character at all
            raise InventoryError(f"line {n}: not valid Unicode text ({e.reason} at character {e.start + 1})") from None
        try:
            cols = _line(n, line, cols, out)
        except InventoryError:
            raise
        except (ValueError, UnicodeError) as e:      # anything this reader did not foresee is still this file's fault, with its line
            raise InventoryError(f"line {n}: {e}") from None
        if len(out) > MAX_RECORDS:
            raise InventoryError(f"more than {MAX_RECORDS:,} records")
    if cols is None:
        raise InventoryError("the file is empty: it needs at least the header line")
    return out


def _line(n: int, line: str, cols: list[str] | None, out: list[Record]) -> list[str]:
    """Read one line that is not blank or a comment: the header when there is none yet, else a record appended to out."""
    cells = line.split("\t")
    if cols is None:
        cols = [c.strip().lower() for c in cells]
        if cols[:3] != list(REQUIRED) or len(set(cols)) != len(cols) or any(c not in HEADER for c in cols):
            raise InventoryError(f"line {n}: the first line must be the header platform, file, size (then crc32 and serial if you have them), "
                                 f"separated by tabs; found {', '.join(cols)[:120] or 'nothing'}")
        return cols
    if len(cells) < 3 or len(cells) > len(cols):
        raise InventoryError(f"line {n}: {len(cells)} tab-separated values, the header names {len(cols)}")
    row = dict(zip(cols, (c.strip() for c in cells)))
    if not row["platform"] or not row["file"]:
        raise InventoryError(f"line {n}: the platform and the file name cannot be empty")
    # ASCII digits only: str.isdigit() also says yes to "²" or "٣", which int() then refuses
    if not re.fullmatch(r"[0-9]+", row["size"]):
        raise InventoryError(f"line {n}: the size must be a whole number of bytes, found {row['size'][:40]!r}")
    crc = row.get("crc32", "").lower()
    if crc and not re.fullmatch(r"[0-9a-f]{8}", crc):
        raise InventoryError(f"line {n}: a CRC32 is eight hex digits, found {crc[:40]!r}")
    out.append(Record(row["platform"], row["file"], int(row["size"]), crc, row.get("serial", "")))
    return cols


def read(path: str | os.PathLike) -> list[Record]:
    p = Path(path)
    if not p.is_file():
        raise InventoryError(f"no such file: {p.name}")
    if p.stat().st_size > MAX_BYTES:
        raise InventoryError(f"{p.name} is larger than {MAX_BYTES >> 20} MB; an inventory is a few megabytes at most")
    try:
        return parse(p.read_bytes().decode("utf-8"))
    except UnicodeDecodeError:
        raise InventoryError(f"{p.name} is not UTF-8 text") from None


def unwritable(name: str) -> bool:
    """A name a line of the inventory cannot hold as it is: a tab would start another column, a line break another line."""
    return any(c in name for c in "\t\r\n")


def dump(records: list[Record]) -> str:
    """The inventory file for these records. A field with a tab or a line break is refused, not rewritten: a changed name would no
    longer be the file's name, and would match (or fail to match) as some other file."""
    for r in records:
        for field in (r.platform, r.file, r.serial):
            if unwritable(field):
                raise InventoryError(f"{field[:80]!r} holds a tab or a line break, which an inventory line cannot hold; rename that file")
    return "\t".join(HEADER) + "\n" + "".join(f"{r.platform}\t{r.file}\t{r.size}\t{r.crc32}\t{r.serial}\n" for r in records)


# ------------------------------------------------------------------------------------------------------------------------ scanning
def zip_member(path: Path) -> tuple[int, str] | None:
    """(size, crc32) of the one file inside a zip, read from its central directory: nothing is unpacked. None when the zip holds
    several files or cannot be read; the zip then stands for itself."""
    try:
        with zipfile.ZipFile(path) as z:
            files = [i for i in z.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, OSError):
        return None
    return (files[0].file_size, f"{files[0].CRC:08x}") if len(files) == 1 else None


def cue_tracks(path: Path) -> list[Path]:
    """The track files a cue sheet names that sit beside it. They are the disc's contents, so the sheet stands for all of them."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [t for name in re.findall(r'^\s*FILE\s+"([^"]+)"', text, re.M | re.I) if (t := path.parent / name).is_file()]


def scan(root: str | os.PathLike) -> list[Record]:
    """One record per game file under <root>/Roms/<console>/ (or <root>/<console>/ when there is no Roms folder). Hidden files,
    pictures, saves and the like are left out; a cue sheet is one record for its disc and its track files are not records."""
    base = Path(root)
    for name in ("Roms", "roms", "ROMS"):
        if (base / name).is_dir():
            base = base / name
            break
    out: list[Record] = []
    bad: list[str] = []
    for console in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
        tracks: set[Path] = set()
        files: list[Path] = []
        for folder, dirs, names in os.walk(console):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS)
            for name in sorted(names):
                p = Path(folder) / name
                if name.startswith(".") or p.suffix.lower() in NOT_GAMES:
                    continue
                files.append(p)
                if p.suffix.lower() == ".cue":
                    tracks.update(cue_tracks(p))
        for p in files:
            if p in tracks:
                continue
            size, crc = p.stat().st_size, ""
            if p.suffix.lower() == ".zip":
                size, crc = zip_member(p) or (size, "")
            elif p.suffix.lower() == ".cue":
                size += sum(t.stat().st_size for t in cue_tracks(p))
            rel = p.relative_to(console).as_posix()
            if unwritable(console.name) or unwritable(rel):
                bad.append(f"{console.name}/{rel}")
                continue
            out.append(Record(console.name, rel, size, crc, ""))
    if bad:
        raise InventoryError(f"{len(bad)} file name(s) hold a tab or a line break, which an inventory line cannot hold; rename them and scan again: "
                             + "; ".join(repr(b[:120]) for b in bad[:5]) + (" ..." if len(bad) > 5 else ""))
    return out


def out_of_place(out: str | os.PathLike, repo: Path = Path(__file__).resolve().parent) -> str:
    """Why an inventory must not be written at `out`, or "". Inside this repository only collection/ is ignored by git: a card's
    inventory written anywhere else in it could be committed and published with the code."""
    p = Path(out).expanduser().resolve()
    if p.is_relative_to(repo) and not p.is_relative_to(repo / "collection"):
        return (f"{out} is inside the repository, where git would offer to commit it; write it to collection/ (which git ignores) "
                "or outside the repository")
    return ""


# ------------------------------------------------------------------------------------------------------------------------ matching
class Catalogue:
    """What matching needs from the catalogue, in the order the explorer numbers its entries: each entry's platform, title and serial,
    and the names of its links. `entries` is [(platform id, title, serial)], `names` one list of link names per entry."""

    def __init__(self, entries: list[tuple[str, str, str]], names: list[list[str]]):
        if len(entries) != len(names):
            raise ValueError("one list of link names per entry")
        self.n = len(entries)
        self.plat = [e[0] for e in entries]
        self.platforms = sorted(set(self.plat))
        self.by_serial: dict[str, dict[str, set[int]]] = collections.defaultdict(lambda: collections.defaultdict(set))
        self.by_name: dict[str, dict[str, set[int]]] = collections.defaultdict(lambda: collections.defaultdict(set))
        for i, (plat, title, serial) in enumerate(entries):
            s = norm_serial(serial or "")
            if s:
                self.by_serial[plat][s].add(i)
            for name in {nfc(n) for n in (title, *names[i]) if n}:
                self.by_name[plat][name].add(i)
                self.by_name[plat][sanitize(name)].add(i)

    @classmethod
    def from_db(cls, db_path: str, slugs: list[str] | None = None) -> "Catalogue":
        """Read from romdb.db. `slugs` is the explorer's entry order (serve.py has it); without it, entries come in slug order."""
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = {r[0]: (r[1], r[2] or "", r[3] or "") for r in con.execute("SELECT slug, platform, title, rom_id FROM entries")}
        order = slugs if slugs is not None else sorted(rows)
        at = {s: i for i, s in enumerate(order)}
        names: list[list[str]] = [[] for _ in order]
        # the only column of links read here is the name each link gives its file's game; where the file is, is not this module's business
        for entry, name in con.execute("SELECT entry, name FROM links WHERE name IS NOT NULL AND name <> ''"):
            if entry in at:
                names[at[entry]].append(name)
        con.close()
        return cls([rows[s] for s in order], names)


def platform_of(folder: str, known: set[str]) -> str | None:
    """The catalogue platform a record's first column stands for: an id as it is, else a console folder's name from the table."""
    key = re.sub(r"[^a-z0-9]", "", folder.lower())
    return key if key in known else FOLDERS.get(key) if FOLDERS.get(key) in known else None


def stem(name: str) -> str:
    """The name without its extension when that is a known ROM, disc or archive extension (GAME_EXTENSIONS); any other name is left
    whole, so "Game v1.1" and "Vol. 2" keep their dots."""
    head, dot, ext = name.rpartition(".")
    return head if dot and head and ext.lower() in GAME_EXTENSIONS else name


def nfc(s: str) -> str:
    """Unicode normal form C: "é" as one character. A file system may hand back "e" and a combining accent; it is the same text."""
    return unicodedata.normalize("NFC", s)


def match(records: list[Record], cat: Catalogue) -> dict:
    """Which entry each record is, exactly or not at all.

    own        {entry position: copies}, the entries that at least one record is; copies above 1 are duplicates on the card
    platforms  per platform: records, matched, ambiguous, unmatched, duplicates (records beyond the first for an entry), entries
    unknown    {folder name: records} for folders that stand for no catalogue platform
    ambiguous  [(platform, the record's file name, [entry positions])]: it fits several entries and counts for none
    unmatched  [(platform, the record's file name)]
    The file names in the last two are the inventory's own, echoed back; nothing in the result comes from a link."""
    known = set(cat.platforms)
    own: collections.Counter = collections.Counter()
    per: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    unknown: collections.Counter = collections.Counter()
    ambiguous: list[tuple[str, str, list[int]]] = []
    unmatched: list[tuple[str, str]] = []
    for r in records:
        plat = platform_of(r.platform, known)
        if plat is None:
            unknown[r.platform] += 1
            continue
        c = per[plat]
        c["records"] += 1
        name = r.file.replace("\\", "/").rsplit("/", 1)[-1]
        by_name: set[int] = set()
        for form in {nfc(name), nfc(stem(name))}:
            by_name |= cat.by_name[plat].get(form, set()) | cat.by_name[plat].get(sanitize(form), set())
        by_serial = set(cat.by_serial[plat].get(norm_serial(r.serial), ())) if r.serial else set()
        # a serial decides; when two entries share it (the discs of one game often do), the file's exact name may pick one of them
        hits = (by_serial & by_name if len(by_serial & by_name) == 1 else by_serial) if by_serial else by_name
        if len(hits) == 1:
            c["matched"] += 1
            own[next(iter(hits))] += 1
        elif hits:
            c["ambiguous"] += 1
            ambiguous.append((plat, name, sorted(hits)))
        else:
            c["unmatched"] += 1
            unmatched.append((plat, name))
    for i, copies in own.items():
        c = per[cat.plat[i]]
        c["entries"] += 1
        c["duplicates"] += copies - 1
    keys = ("records", "matched", "ambiguous", "unmatched", "duplicates", "entries")
    return {"records": len(records), "own": dict(sorted(own.items())), "platforms": {p: {k: per[p][k] for k in keys} for p in sorted(per)},
            "unknown": dict(sorted(unknown.items())), "ambiguous": ambiguous, "unmatched": unmatched}


# ------------------------------------------------------------------------------------------------------------------------ command line
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="write the inventory of a card or a folder of console folders")
    s.add_argument("root", help="the card, or the folder that holds one folder per console")
    s.add_argument("--out", required=True, help="where to write it; keep it outside the repository or in collection/, which git ignores")
    m = sub.add_parser("match", help="print what an inventory matches in a catalogue")
    m.add_argument("inventory")
    m.add_argument("--db", required=True, help="romgi's romdb.db")
    a = ap.parse_args()
    if a.cmd == "scan":
        if not Path(a.root).is_dir():
            sys.exit(f"not a folder: {a.root}")
        why = out_of_place(a.out)
        if why:
            sys.exit(f"not written: {why}")
        try:
            records = scan(a.root)
        except InventoryError as e:
            sys.exit(f"not written: {e}")
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(dump(records), encoding="utf-8")
        by = collections.Counter(r.platform for r in records)
        print(f"wrote {a.out}: {len(records):,} files in {len(by)} console folders ({sum(1 for r in records if r.crc32):,} with a CRC32 read from a zip)")
        return 0
    try:
        records = read(a.inventory)
    except InventoryError as e:
        sys.exit(f"not an inventory: {e}")
    res = match(records, Catalogue.from_db(a.db))
    print(f"{'platform':<10}{'records':>9}{'matched':>9}{'ambiguous':>11}{'unmatched':>11}{'duplicates':>12}{'entries':>9}")
    for p, c in res["platforms"].items():
        print(f"{p:<10}{c['records']:>9,}{c['matched']:>9,}{c['ambiguous']:>11,}{c['unmatched']:>11,}{c['duplicates']:>12,}{c['entries']:>9,}")
    for folder, n in res["unknown"].items():
        print(f"folder {folder!r}: {n:,} records, not a platform this catalogue has (set the platform column to its id)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
