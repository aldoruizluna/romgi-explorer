#!/usr/bin/env python3
"""
The hosted site knows nothing of anyone's collection.

  python3 tests/test_hosted.py [--base <a checkout of main>]

Builds the site (bundle.py --pages) from an invented catalogue (tests/make_synthetic.py) and checks:
  - no file of the site holds a trace of the "my collection" feature: not its code, not its words in either language, not its
    endpoint, not the word inventory. The page is composed without the *.local.* files, and this proves it on the built files,
    the compressed ones unpacked;
  - the single-file builds are the same in that respect, and the local page does have the feature (so the check can fail);
  - none of the scripts that build what is published reads an inventory or the collection folder;
  - with --base: the same catalogue built by that checkout's code gives byte-identical data files (catalogue, detail, box art), the
    same reference overlay (built here offline from invented libretro records, so it holds facts and the comparison means something),
    the same Spanish dictionary except for added messages (new text on the page needs its Spanish; nothing the base has may change or
    go, and an added message may not carry a mark of the collection feature), the same link-free SQL copy (livedb.py's output) and the same set of file names. In CI the base
    is main, so a pull request cannot change what the site publishes by accident.
    Not compared byte for byte: index.html and the service worker (sw.js), which change whenever the page's code does (the shared scripts
    carry the hook lists the local files plug into), so an installed copy of the site offers one "Reload"; version.json (it names those
    files); the sql.js engine and the SQL worker, which this offline test does not fetch or bundle; the icons, fonts and manifest, whose
    names are compared only.
"""
import argparse
import gzip
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import make_synthetic          # noqa: E402
import reference               # noqa: E402
from compose import compose    # noqa: E402

MARKERS = ["My collection", "Mi colección", "my_collection", "/api/mine", "inventory", "Inventario", "attachOwned", "mineCoverage", "own-chip", "mine-kpis",
           "Owned", "En la colección", "Absent titles", "Títulos ausentes", "f.own", "OWN_TOKENS", "minecov", "Title owned", "File details, Copy and CSV"]
DATA = ("catalogue.*.bin", "detail.*.bin", "art.*.bin", "meta.*.bin")
LANG = "lang-es.*.js"
ENTRY = re.compile(r'^  "(?:[^"\\]|\\.)*": "(?:[^"\\]|\\.)*",$')   # one message of web/lang/es.js on its own line


def only_added_messages(new: str, old: str) -> list:
    """The Spanish dictionary may gain messages for new text on the page, and nothing else: taking out the lines it adds must give the
    base's file back byte for byte, so no message is changed or removed and nothing outside the messages moves. Returns the added lines."""
    a, b = new.split("\n"), old.split("\n")
    have, added, kept = set(b), [], []
    for line in a:
        (added if line not in have and ENTRY.match(line) else kept).append(line)
    assert "\n".join(kept) == old, "the Spanish dictionary changes or removes something the base publishes"
    return added
FACTS = {"genre": "Action", "developer": "Example Studio", "publisher": "Example Publisher", "releaseyear": "1998", "releasemonth": "3", "maxusers": "2"}


def run(cwd, *args):
    subprocess.run([sys.executable, *args], cwd=cwd, check=True, stdout=subprocess.DEVNULL)


def invented_reference(syn: Path, ref: Path) -> Path:
    """libretro-style metadata for the invented catalogue, written here so the overlay can be built offline: every system the catalogue's
    platforms stand for, every field, and one record for every tenth link name (so some entries get facts and the rest stay unknown)."""
    con = sqlite3.connect(syn / "romdb.db")
    names: dict[str, list[str]] = {}
    for plat, name in con.execute("SELECT e.platform, l.name FROM links l JOIN entries e ON e.slug = l.entry ORDER BY l.rowid"):
        names.setdefault(plat, []).append(name)
    con.close()
    pinned = ref / reference.LIBRETRO_COMMIT
    for plat, *_ in make_synthetic.PLATFORMS:
        system = reference.LIBRETRO_SYSTEM.get(plat)
        if not system:
            continue
        games = sorted(set(names.get(plat, [])[::10]))
        for field in reference.FIELDS:
            (pinned / field).mkdir(parents=True, exist_ok=True)
            (pinned / field / f"{system}.dat").write_text("".join(f'game (\n comment "{n}"\n {reference.FIELD_OF[field]} "{FACTS[field]}"\n)\n' for n in games), encoding="utf-8")
    return ref


def build_site(code: Path, syn: Path, out: Path, ref: Path) -> Path:
    out.mkdir(parents=True)
    ds, art, names, meta = (str(out / n) for n in ("dataset.json.gz", "art.json.gz", "names.json.gz", "meta.json.gz"))
    run(code, "build_dataset.py", "--db", str(syn / "romdb.db"), "--version-json", str(syn / "version.json"), "--out", ds, "--art-out", art, "--names-out", names)
    run(code, "reference.py", "build", "--dataset", ds, "--art", art, "--names", names, "--ref", str(ref), "--out", meta)
    run(code, "bundle.py", "--dataset", ds, "--art", art, "--reference", meta, "--pages", "--out-dir", str(out / "site"))
    run(code, "bundle.py", "--dataset", ds, "--out-dir", str(out / "single"))
    run(code, "livedb.py", str(syn / "romdb.db"), str(out / "livedb.sqlite.gz"), "--gzip")
    return out / "site"


def text_of(p: Path) -> str:
    b = p.read_bytes()
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return b.decode("utf-8", errors="replace")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="a checkout of the branch to compare with (main)")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        make_synthetic.build(tmp / "syn")
        ref = invented_reference(tmp / "syn", tmp / "ref")
        site = build_site(ROOT, tmp / "syn", tmp / "new", ref)
        covered = json.loads(gzip.decompress((tmp / "new" / "meta.json.gz").read_bytes()))["stats"]["covered"]
        assert covered > 0, "the invented reference records joined no entry, so comparing the overlay would prove little"
        files = sorted(p for p in site.rglob("*") if p.is_file())
        checked = 0
        for p in [*files, *sorted((tmp / "new" / "single").glob("*.html"))]:
            if p.suffix in (".png", ".woff2", ".ico"):
                continue
            text = text_of(p)
            for m in MARKERS:
                assert m not in text, f"{p.relative_to(tmp)} holds {m!r}: something of the collection feature is in a published file"
            checked += 1
        assert not [p for p in files if "invent" in p.name.lower() or "collection" in p.name.lower() or ".local." in p.name], "a collection file is in the site"
        local = compose("local", standalone=True)
        missing = [m for m in MARKERS if m not in local]
        assert not missing, f"the local page lacks {missing}: these markers would not catch a leak"
        print(f"ok   {checked} published files (the site's and the two single-file builds, compressed ones unpacked): none holds any of {len(MARKERS)} marks of the collection feature; the local page holds them all")
        for name in ("build_dataset.py", "bundle.py", "pwa.py", "livedb.py", "reference.py", "drift.py", "refresh_history.py", "icons.py", "vendor_sqljs.py"):
            src = (ROOT / name).read_text(encoding="utf-8")
            assert "inventory" not in src and "collection/" not in src and "/api/mine" not in src, f"{name} mentions the inventory: nothing that builds the site may read one"
        print("ok   none of the scripts that build what is published reads an inventory")
        if not a.base:
            print("note no --base given: the byte-for-byte comparison with main was not run")
            return 0
        base = build_site(Path(a.base).resolve(), tmp / "syn", tmp / "base", ref)
        same = 0
        for pattern in DATA:
            new, old = sorted(site.glob(pattern)), sorted(base.glob(pattern))
            assert len(new) == 1 and len(old) == 1, f"{pattern}: expected one file in each site"
            assert new[0].name == old[0].name and new[0].read_bytes() == old[0].read_bytes(), f"{pattern}: this branch publishes different data than the base for the same catalogue"
            same += 1
        new, old = sorted(site.glob(LANG)), sorted(base.glob(LANG))
        assert len(new) == 1 and len(old) == 1, f"{LANG}: expected one file in each site"
        added = only_added_messages(new[0].read_text(encoding="utf-8"), old[0].read_text(encoding="utf-8"))
        assert not [m for m in MARKERS for line in added if m in line], "an added Spanish message carries a mark of the collection feature"
        assert (tmp / "new" / "livedb.sqlite.gz").read_bytes() == (tmp / "base" / "livedb.sqlite.gz").read_bytes(), "the SQL copy differs from the base's"
        # the Spanish file is named by its hash, so when it gains messages only its name changes
        names = lambda s: sorted("lang-es.js" if p.match(LANG) else str(p.relative_to(s)) for p in s.rglob("*") if p.is_file())
        assert names(site) == names(base), f"the site's files differ: {sorted(set(names(site)) ^ set(names(base)))}"
        print(f"ok   {same} published files (catalogue, detail, box art, the reference overlay with {covered} entries' facts) and the SQL copy "
              f"are byte-identical to the base's for the same catalogue, the Spanish dictionary only adds {len(added)} message(s) for new text, "
              f"and the site has the same {len(names(site))} file names")
        print("note not compared byte for byte: index.html, sw.js and version.json (they change with the page's code), sql.js and its worker "
              "(not fetched offline), and the icons, fonts and manifest (names only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
