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
  - with --base: the same catalogue built by that checkout's code gives byte-identical data files (catalogue, detail, box art) and
    the same set of file names. In CI the base is main, so a pull request cannot change what the site publishes by accident.
"""
import argparse
import gzip
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import make_synthetic          # noqa: E402
from compose import compose    # noqa: E402

MARKERS = ["My collection", "Mi colección", "my_collection", "/api/mine", "inventory", "Inventario", "attachOwned", "mineCoverage", "own-chip", "mine-kpis",
           "Owned", "En la colección", "Absent titles", "Títulos ausentes", "f.own", "OWN_TOKENS"]
DATA = ("catalogue.*.bin", "detail.*.bin", "art.*.bin")


def run(cwd, *args):
    subprocess.run([sys.executable, *args], cwd=cwd, check=True, stdout=subprocess.DEVNULL)


def build_site(code: Path, syn: Path, out: Path) -> Path:
    out.mkdir(parents=True)
    run(code, "build_dataset.py", "--db", str(syn / "romdb.db"), "--version-json", str(syn / "version.json"), "--out", str(out / "dataset.json.gz"), "--art-out", str(out / "art.json.gz"))
    run(code, "bundle.py", "--dataset", str(out / "dataset.json.gz"), "--art", str(out / "art.json.gz"), "--pages", "--out-dir", str(out / "site"))
    run(code, "bundle.py", "--dataset", str(out / "dataset.json.gz"), "--out-dir", str(out / "single"))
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
        site = build_site(ROOT, tmp / "syn", tmp / "new")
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
        base = build_site(Path(a.base).resolve(), tmp / "syn", tmp / "base")
        same = 0
        for pattern in DATA:
            new, old = sorted(site.glob(pattern)), sorted(base.glob(pattern))
            assert len(new) == 1 and len(old) == 1, f"{pattern}: expected one file in each site"
            assert new[0].name == old[0].name and new[0].read_bytes() == old[0].read_bytes(), f"{pattern}: this branch publishes different data than the base for the same catalogue"
            same += 1
        names = lambda s: sorted(str(p.relative_to(s)) for p in s.rglob("*") if p.is_file())
        assert names(site) == names(base), f"the site's files differ: {sorted(set(names(site)) ^ set(names(base)))}"
        print(f"ok   the {same} data files are byte-identical to the base's for the same catalogue, and the site has the same {len(names(site))} file names")
    return 0


if __name__ == "__main__":
    sys.exit(main())
