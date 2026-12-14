#!/usr/bin/env python3
"""
reference.py - say more about the games already in the catalogue, from a dataset made for that.

Genre, release year and month, developer, publisher and the number of players come from libretro-database's metadat folder
(https://github.com/libretro/libretro-database, CC BY-SA 4.0, pinned to one commit below). Each of its files lists a system's games by
the No-Intro name. Until October 2026 that was also the name in the libretro box-art path the catalogue stored for many entries; since
the 2026-11-01 catalogue romgi publishes no libretro paths at all (only GameTDB ones), so an entry also joins by the names of its own
links, which are the same No-Intro names (build_dataset.py --names-out writes them, bound to the catalogue's order), and by an exact
serial. The platform's libretro system comes from the table below. Unknown entries stay unknown; no title guessing is used, and where
two of an entry's names find records that disagree on a fact, that fact stays unknown.

  python3 reference.py fetch --art dist/art.snapshot.json.gz --dataset dist/dataset.snapshot.json.gz --out data/reference
  python3 reference.py build --dataset dist/dataset.snapshot.json.gz --art dist/art.snapshot.json.gz --names dist/names.snapshot.json.gz --ref data/reference --out dist/meta.snapshot.json.gz

The result is its own file, loaded after the catalogue, so it can be dropped without touching anything else. It carries its source and
the commit it was made from. The files are fetched from raw.githubusercontent.com; a file a system does not have (404) is remembered as
empty, and any failed fetch stops the run instead of publishing partial reference data.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import gzip
import hashlib
import json
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LIBRETRO_COMMIT = "fbeefcb46c2e1b20a7e2945f34a694a41b2d6f90"          # 2026-10-05; move it deliberately, after looking at what changed
RAW = "https://raw.githubusercontent.com/libretro/libretro-database/%s/metadat/%s/%s.dat"
SOURCE = {"name": "libretro-database", "url": "https://github.com/libretro/libretro-database", "license": "CC BY-SA 4.0",
          "license_url": "https://creativecommons.org/licenses/by-sa/4.0/", "commit": LIBRETRO_COMMIT}
FIELDS = ("genre", "developer", "publisher", "releaseyear", "releasemonth", "maxusers")      # the metadat folders used
BOXART = "/Named_Boxarts/"

# The libretro system each catalogue platform stands for, as libretro names it (its metadat files are named the same). Read off the
# 2026-10-04 catalogue, the last one this explorer built that still carried libretro box-art paths: each of these platforms' paths
# (43,287 in all) used this one system name, without exception, and it is the name romgi's own catalogue generator gave the platform
# when that generator was still public. Platforms that never had a libretro path are not guessed at and stay out.
LIBRETRO_SYSTEM = {
    "32x": "Sega - 32X", "3do": "The 3DO Company - 3DO", "3ds": "Nintendo - Nintendo 3DS", "a26": "Atari - 2600", "a52": "Atari - 5200",
    "a78": "Atari - 7800", "cdi": "Philips - CD-i", "cv": "Coleco - ColecoVision", "dc": "Sega - Dreamcast", "fbneo": "FBNeo - Arcade Games",
    "fds": "Nintendo - Family Computer Disk System", "gb": "Nintendo - Game Boy", "gba": "Nintendo - Game Boy Advance",
    "gbc": "Nintendo - Game Boy Color", "gc": "Nintendo - GameCube", "gg": "Sega - Game Gear", "intv": "Mattel - Intellivision",
    "jag": "Atari - Jaguar", "lynx": "Atari - Lynx", "mame": "MAME", "min": "Nintendo - Pokemon Mini", "n64": "Nintendo - Nintendo 64",
    "ndd": "Nintendo - Nintendo 64DD", "nds": "Nintendo - Nintendo DS", "nes": "Nintendo - Nintendo Entertainment System",
    "ngcd": "SNK - Neo Geo CD", "pc98": "NEC - PC-98", "pcfx": "NEC - PC-FX", "ps1": "Sony - PlayStation", "ps2": "Sony - PlayStation 2",
    "psp": "Sony - PlayStation Portable", "psv": "Sony - PlayStation Vita", "sat": "Sega - Saturn", "scd": "Sega - Mega-CD - Sega CD",
    "smd": "Sega - Mega Drive - Genesis", "sms": "Sega - Master System - Mark III", "snes": "Nintendo - Super Nintendo Entertainment System",
    "tg16": "NEC - PC Engine - TurboGrafx 16", "tgcd": "NEC - PC Engine CD - TurboGrafx-CD", "vb": "Nintendo - Virtual Boy",
    "wii": "Nintendo - Wii", "wiiu": "Nintendo - Wii U", "x360": "Microsoft - Xbox 360", "xbox": "Microsoft - Xbox",
}


def unq(s: str) -> str:
    return urllib.parse.unquote(s)


def sanitize(name: str) -> str:
    """The name as libretro writes it into a thumbnail's file name: the characters a file system dislikes become underscores."""
    return re.sub(r"[&*/:`<>?\\|]", "_", name)


def safe_system(name: str) -> bool:
    return bool(name) and name not in {".", ".."} and not any(c in "/\\" or ord(c) < 32 or ord(c) == 127 for c in name)


def systems_of(art: list[str]) -> list[str]:
    """The libretro systems whose box art the catalogue links to, as libretro names them (and as its metadat files are named)."""
    return sorted({name for p in art if p and BOXART in unq(p) if safe_system(name := unq(p).split(BOXART, 1)[0])})


def systems_for(art: list[str], platforms: list[str]) -> list[str]:
    """Every system the build reads: those the catalogue's libretro paths name, and those of the platforms it has entries on. A catalogue
    with no libretro paths (every one since 2026-11-01) still has its platforms; one with neither has no systems, and gets no facts."""
    return sorted(set(systems_of(art)) | {LIBRETRO_SYSTEM[p] for p in set(platforms) if p in LIBRETRO_SYSTEM})


def entry_names(art: list[str]) -> list[tuple[str, str] | None]:
    """For each entry, (system, name) from its libretro box-art path, or None. The name is what the file is called without its extension."""
    out = []
    for p in art:
        u = unq(p) if p else ""
        if BOXART not in u:
            out.append(None)
            continue
        system, rest = u.split(BOXART, 1)
        out.append((system, re.sub(r"\.png$", "", rest)) if safe_system(system) else None)
    return out


# ------------------------------------------------------------------------------------------------------------------------ fetching
def get(url: str, tries: int = 4) -> bytes | None:
    """The body, or None for a 404 (this system has no such file). Anything else that goes wrong is retried, then raised."""
    req = urllib.request.Request(url, headers={"User-Agent": "romgi-explorer (reference data build)"})
    for k in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err: Exception = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            err = e
        time.sleep(1.5 * (k + 1))
    raise err


def fetch(systems: list[str], out: Path, workers: int = 2, log=print) -> dict:
    """Download every field's file for every system into out/<field>/<system>.dat (an empty file when the system has none). Returns counts."""
    jobs = [(f, s) for f in FIELDS for s in systems if not (out / f / f"{s}.dat").exists()]
    stats = collections.Counter(have=len(FIELDS) * len(systems) - len(jobs))
    failed = []

    def one(job):
        f, s = job
        body = get(RAW % (LIBRETRO_COMMIT, f, urllib.parse.quote(s)))
        path = out / f / f"{s}.dat"
        path.parent.mkdir(parents=True, exist_ok=True)
        # An interrupted fetch must not become a reusable truncated cache file.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary.write(body or b"")
            temporary_name = Path(temporary.name)
        temporary_name.replace(path)
        return f, s, body is not None

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for fut in [pool.submit(one, j) for j in jobs]:
            try:
                stats["fetched" if fut.result()[2] else "absent"] += 1
            except Exception as e:                                                                                   # noqa: BLE001
                failed.append(str(e))
    if failed:
        stats["failed"] = len(failed)
        raise RuntimeError(f"reference data: {len(failed)} of {len(jobs)} files could not be fetched; no partial reference release ({failed[0]})")
    return dict(stats)


# ------------------------------------------------------------------------------------------------------------------------ parsing
_GAME = re.compile(r"^game \(\n(.*?)^\)", re.S | re.M)
_NAME = re.compile(r'^\s*(?:comment|name) "((?:[^"\\]|\\.)*)"', re.M)
_FIELD = re.compile(r'^\s*(genre|developer|publisher|releaseyear|releasemonth|users|serial)\s+("(?:[^"\\]|\\.)*"|\S+)', re.M)


def parse_dat(text: str) -> list[tuple[str, dict[str, str]]]:
    """[(game name, {field: value})] from a clrmamepro-style DAT, the form libretro's metadata files take. A game is named by its comment
    (the cartridge systems' files, which hold one field each) or its name (the PlayStation files, which hold the serial and every field,
    and a synopsis that is left where it is: it is the compiler's text, not a fact)."""
    out = []
    for block in _GAME.findall(text):
        n = _NAME.search(block)
        if not n:
            continue
        fields = {}
        for k, v in _FIELD.findall(block):
            fields.setdefault(k, v[1:-1].replace('\\"', '"') if v.startswith('"') else v)
        if fields:
            out.append((n.group(1).replace('\\"', '"'), fields))
    return out


FIELD_OF = {"genre": "genre", "developer": "developer", "publisher": "publisher", "releaseyear": "releaseyear", "releasemonth": "releasemonth", "maxusers": "users"}


def norm_serial(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def load_system(ref: Path, system: str) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Everything libretro knows about one system: by the name as it appears in a thumbnail's file name, and by serial where the files have one."""
    by_name: dict[str, dict[str, str]] = {}
    by_serial: dict[str, dict[str, str]] = {}
    for f in FIELDS:
        path = ref / f / f"{system}.dat"
        if not path.exists() or not path.stat().st_size:
            continue
        for name, fields in parse_dat(path.read_text(encoding="utf-8", errors="replace")):
            take = {FIELD_OF[f]: fields[FIELD_OF[f]]} if FIELD_OF[f] in fields else {}
            if "serial" in fields:                                                  # a PlayStation-style record carries every field at once
                take = {k: v for k, v in fields.items() if k != "serial"}
                by_serial.setdefault(norm_serial(fields["serial"]), {}).update(take)
            by_name.setdefault(sanitize(name), {}).update(take)
    return by_name, by_serial


# ------------------------------------------------------------------------------------------------------------------------ building
# libretro's genre text ("Fighting / Beat'em Up", "Role-playing (RPG)") folded into a short fixed list; an entry has one bit per genre it names
GENRES = ["Action", "Adventure", "Platform", "Role-playing", "Strategy", "Simulation", "Racing", "Sports", "Fighting", "Beat 'em up", "Shooter",
          "Shoot 'em up", "Puzzle", "Board and card", "Gambling", "Quiz", "Music and rhythm", "Party and mini games", "Educational", "Pinball",
          "Hunting and fishing", "Survival horror", "Interactive fiction", "Compilation", "Other"]
_G = {
    "Action": ["action", "breakout", "arcade"], "Adventure": ["adventure"], "Platform": ["platform"],
    "Role-playing": ["role-playing (rpg)", "role-playing", "rpg"], "Strategy": ["strategy"], "Simulation": ["simulation", "flight simulator"],
    "Racing": ["racing"], "Sports": ["sports", "basketball", "football", "tennis", "boxing", "wrestling", "sports with animals"],
    "Fighting": ["fighting"], "Beat 'em up": ["beat'em up"], "Shooter": ["shooter", "gun", "lightgun shooter"], "Shoot 'em up": ["shoot'em up"],
    "Puzzle": ["puzzle", "tetris"], "Board and card": ["board", "card", "chess", "shogi", "go", "mahjong", "tarot"], "Gambling": ["gambling"],
    "Quiz": ["quiz", "thinking"], "Music and rhythm": ["music", "dancing", "sing", "rhythm"],
    "Party and mini games": ["mini games", "party", "casual game"], "Educational": ["educational"], "Pinball": ["pinball"],
    "Hunting and fishing": ["hunting and fishing"], "Survival horror": ["survival horror"],
    "Interactive fiction": ["interactive comic", "interactive movie", "visual novel", "sound novel", "dating"], "Compilation": ["compilation"],
    "Other": ["miscellaneous", "various", "demo", "n-a", "adult", "data", "pictures", "picture", "videos", "video", "utility", "browser", "email", "pda",
              "constructing", "building", "breeding", "colouring book", "colouring game", "cooking"],
}
GENRE_OF = {raw: name for name, raws in _G.items() for raw in raws}


def genre_bits(text: str, unmapped: collections.Counter | None = None) -> int:
    """One bit per genre a libretro genre text names (bit i for GENRES[i]). Words it does not know are counted in `unmapped`, not guessed."""
    bits = 0
    for token in re.split(r"\s*[/&]\s*", re.sub(r"(?i)\bn/a\b", "n-a", text.strip())):
        t = re.sub(r"\s+", " ", token.strip()).lower()
        if not t:
            continue
        name = GENRE_OF.get(t)
        if name is None:
            if unmapped is not None:
                unmapped[token.strip()] += 1
            continue
        bits |= 1 << GENRES.index(name)
    other = 1 << GENRES.index("Other")
    return bits & ~other if bits & ~other else bits


def year_ok(v: str) -> int:
    return int(v) if v.isdigit() and 1950 <= int(v) <= 2100 else 0


def agreed(records: list[dict[str, str]]) -> dict[str, str]:
    """The facts every record that has them states alike. A fact one record lacks is no contradiction; two different values are, and the
    fact stays unknown rather than picking one."""
    out: dict[str, str] = {}
    for k in sorted({k for r in records for k in r}):
        values = {r[k] for r in records if k in r}
        if len(values) == 1:
            out[k] = values.pop()
    return out


def build(art: list[str], platforms: list[str], roms: list[str], ref: Path, links: list[list[str]] | None = None) -> dict:
    """The overlay: for each entry (same order as the catalogue), genre, year, month, developer, publisher and players, 0 where unknown.
    The strings live once in dims; the columns hold positions in them (1 and up; 0 is unknown). An entry joins by the name in its libretro
    box-art path, or else by the names of its links (`links`, one list per entry, when given), and, where the system's files carry serials
    (the PlayStation ones do), by its serial. Where a serial and a name both find a record, the serial's leads (it names the very disc: a
    budget re-release has the serial and the year of the re-release) and the name's fills in what it lacks. An entry's links are its dumps
    ("(Japan)" and "(Japan) (En)" are two links of one entry); when several of their names find records, only the facts they agree on are
    kept. Nothing else is tried."""
    n = len(art)
    if len(platforms) != n or len(roms) != n or (links is not None and len(links) != n):
        raise ValueError("reference input columns must have the same catalogue order and length")
    names = entry_names(art)
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for key, plat in zip(names, platforms):
        if key:
            votes[plat][key[0]] += 1
    # the libretro system that stands for a platform: the one its own box-art paths name, where it still has any, else the table's
    system_of = {p: LIBRETRO_SYSTEM[p] for p in set(platforms) if p in LIBRETRO_SYSTEM}
    system_of.update({p: c.most_common(1)[0][0] for p, c in votes.items()})
    data = {s: load_system(ref, s) for s in sorted(set(system_of.values()) | {k[0] for k in names if k})}
    cols = {k: [0] * n for k in ("genre", "year", "month", "dev", "pub", "players")}
    dims: dict[str, list[str]] = {"genre": list(GENRES), "dev": [], "pub": []}
    pos: dict[str, dict[str, int]] = {k: {} for k in ("dev", "pub")}
    unmapped: collections.Counter = collections.Counter()

    def index(kind: str, value: str) -> int:
        value = value.strip()
        if not value:
            return 0
        d = pos[kind]
        if value not in d:
            dims[kind].append(value)
            d[value] = len(dims[kind])
        return d[value]

    seen: collections.Counter = collections.Counter()
    by: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for i in range(n):
        key = names[i]
        system = key[0] if key else system_of.get(platforms[i])
        if not system:
            continue
        seen[system] += 1
        by_name, by_serial = data[system]
        rec: dict[str, str] = {}
        if roms[i]:                                      # the serial names this very disc: where it has a record, that record leads
            other = by_serial.get(norm_serial(roms[i]))
            if other:
                rec.update(other)
                by[system]["serial"] += 1
        named: dict[str, str] = {}
        if key and key[1] in by_name:                    # the cover's own name: the very dump the catalogue showed
            named = by_name[key[1]]
        elif links is not None:                          # else the names of the entry's links, the same No-Intro names
            hits = [by_name[x] for x in sorted({sanitize(x) for x in links[i] if x}) if x in by_name]
            named = agreed(hits)
            if named and not rec:
                by[system]["link"] += 1
        if named:                                        # the name fills in what the serial's record leaves out
            if not rec:
                by[system]["name"] += 1
            for k, v in named.items():
                rec.setdefault(k, v)
        if not rec:
            continue
        cols["genre"][i] = genre_bits(rec.get("genre", ""), unmapped)
        cols["year"][i] = year_ok(rec.get("releaseyear", ""))
        m = rec.get("releasemonth", "")
        cols["month"][i] = int(m) if cols["year"][i] and m.isdigit() and 1 <= int(m) <= 12 else 0
        cols["dev"][i] = index("dev", rec.get("developer", ""))
        cols["pub"][i] = index("pub", rec.get("publisher", ""))
        u = rec.get("users", "")
        cols["players"][i] = int(u) if u.isdigit() and 1 <= int(u) <= 16 else 0
    covered = sum(1 for i in range(n) if any(cols[k][i] for k in cols))
    return {"v": 1, "n": n, "source": SOURCE, "catalogue_key": catalogue_key(art, platforms, roms), "dims": dims, "cols": cols,
            "stats": {"entries": n, "considered": sum(seen.values()), "covered": covered, "unmapped_genres": dict(unmapped),
                      "by_link_name": sum(by[s]["link"] for s in seen),
                      "by_system": {s: [seen[s], by[s]["name"], by[s]["serial"]] for s in sorted(seen)}}}


# ------------------------------------------------------------------------------------------------------------------------ the file
CHUNK = 40_000


def catalogue_key(art: list[str], platforms: list[str], roms: list[str]) -> str:
    """Bind row-aligned facts to the exact matching inputs, not just an entry count."""
    return hashlib.sha256(json.dumps([art, platforms, roms], ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def validate_overlay(meta: dict, dataset: dict, art: list[str]) -> str:
    """Reject stale/reordered overlays before a site is written. No fuzzy join or backfill."""
    entries = dataset["entries"]
    platforms = [dataset["dims"]["platforms"][p]["id"] for p in entries["platform"]]
    expected = catalogue_key(art, platforms, entries["rom"])
    if meta.get("v") != 1 or meta.get("n") != entries["n"] or len(art) != entries["n"] or meta.get("catalogue_key") != expected:
        raise ValueError("reference overlay is not bound to this catalogue and artwork order")
    if meta.get("source") != SOURCE:
        raise ValueError("reference overlay source does not match the pinned metadata version")
    cols, dims = meta["cols"], meta["dims"]
    if set(cols) != {"genre", "year", "month", "dev", "pub", "players"} or dims["genre"] != GENRES:
        raise ValueError("unsupported reference columns or genre vocabulary")
    limits = {"genre": (1 << len(GENRES)) - 1, "year": 2100, "month": 12, "dev": len(dims["dev"]), "pub": len(dims["pub"]), "players": 16}
    for field, limit in limits.items():
        if len(cols[field]) != entries["n"] or any(type(value) is not int or not 0 <= value <= limit for value in cols[field]):
            raise ValueError(f"invalid reference column: {field}")
    if any(year != 0 and year < 1950 for year in cols["year"]) or any(month and not year for month, year in zip(cols["month"], cols["year"])):
        raise ValueError("invalid reference release date")
    return expected


def ndjson(meta: dict) -> bytes:
    """One JSON document per line, like the catalogue's files: the page parses each in its own short task."""
    dump = lambda v: json.dumps(v, separators=(",", ":"), ensure_ascii=False)
    lines = [dump([key, None, meta[key]]) for key in ("v", "n", "catalogue_key", "source", "dims", "stats")]
    for k, col in meta["cols"].items():
        if len(col) > CHUNK:
            lines += [dump(["cols", k, col[o:o + CHUNK], o]) for o in range(0, len(col), CHUNK)]
        else:
            lines.append(dump(["cols", k, col]))
    return ("\n".join(lines) + "\n").encode("utf-8")


def write(meta: dict, out_dir: Path) -> tuple[str, bytes]:
    """The gzip'd file, named by its content like the catalogue's, written into out_dir. Returns (name, bytes)."""
    gz = gzip.compress(ndjson(meta), 9, mtime=0)
    name = "meta." + hashlib.sha256(gz).hexdigest()[:8] + ".bin"
    for old in out_dir.glob("meta.*.bin"):
        old.unlink()
    (out_dir / name).write_bytes(gz)
    return name, gz


def read_art(path: str) -> list[str]:
    return json.loads(gzip.decompress(Path(path).read_bytes()))


def names_file(names: list[list[str]], art: list[str], platforms: list[str], roms: list[str]) -> dict:
    """The links' names, one list per entry, bound to the catalogue they were read from like the overlay is. build_dataset.py writes it;
    the names never reach the site (it carries no file names), only the facts they join to."""
    return {"v": 1, "catalogue_key": catalogue_key(art, platforms, roms), "names": names}


def read_names(path: str, art: list[str], platforms: list[str], roms: list[str]) -> list[list[str]]:
    doc = json.loads(gzip.decompress(Path(path).read_bytes()))
    if doc.get("v") != 1 or doc.get("catalogue_key") != catalogue_key(art, platforms, roms) or len(doc.get("names", ())) != len(art):
        raise ValueError("the link names file is not bound to this catalogue and artwork order")
    return doc["names"]


def dataset_platforms(path: str) -> tuple[dict, list[str]]:
    ds = json.loads(gzip.decompress(Path(path).read_bytes()))
    return ds, [ds["dims"]["platforms"][p]["id"] for p in ds["entries"]["platform"]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--art", required=True)
    f.add_argument("--dataset", help="the dataset from build_dataset.py, for the platforms it has entries on (without it, only the systems "
                                     "the libretro box-art paths name are fetched)")
    f.add_argument("--out", required=True)
    b = sub.add_parser("build")
    b.add_argument("--dataset", required=True, help="the dataset from build_dataset.py: platforms and serials, in the catalogue's order")
    b.add_argument("--art", required=True)
    b.add_argument("--names", help="the link names from build_dataset.py --names-out (without it, entries join only by box-art name and serial)")
    b.add_argument("--ref", required=True)
    b.add_argument("--out", required=True, help="the overlay as gzip'd JSON (the form the build and the tests read)")
    a = ap.parse_args()
    art = read_art(a.art)
    if a.cmd == "fetch":
        systems = systems_for(art, dataset_platforms(a.dataset)[1] if a.dataset else [])
        print(f"{len(systems)} systems x {len(FIELDS)} fields from libretro-database {LIBRETRO_COMMIT[:8]}")
        # A different pin never silently reuses unversioned or older cached files. The pinned folder is made even when there is nothing
        # to fetch, so a catalogue with no libretro system builds an overlay that simply knows nothing, instead of stopping the build.
        (Path(a.out) / LIBRETRO_COMMIT).mkdir(parents=True, exist_ok=True)
        print(fetch(systems, Path(a.out) / LIBRETRO_COMMIT))
        return 0
    ds, plat = dataset_platforms(a.dataset)
    pinned = Path(a.ref) / LIBRETRO_COMMIT
    if not pinned.is_dir():
        ap.error("the pinned reference cache is missing; run the fetch command first")
    if any(not (pinned / field / f"{system}.dat").is_file() for system in systems_for(art, plat) for field in FIELDS):
        ap.error("the pinned reference cache is incomplete; run the fetch command first")
    links = read_names(a.names, art, plat, ds["entries"]["rom"]) if a.names else None
    meta = build(art, plat, ds["entries"]["rom"], pinned, links)
    validate_overlay(meta, ds, art)
    Path(a.out).write_bytes(gzip.compress(json.dumps(meta, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 9, mtime=0))
    s = meta["stats"]
    print(f"{s['covered']:,} of {s['entries']:,} entries have reference data ({s['considered']:,} are on a platform libretro has files for, "
          f"{s['by_link_name']:,} joined by a link's name); "
          f"{len(meta['dims']['dev']):,} developers, {len(meta['dims']['pub']):,} publishers" + (f"; genre words not in the table: {s['unmapped_genres']}" if s["unmapped_genres"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
