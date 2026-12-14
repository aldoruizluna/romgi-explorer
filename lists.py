#!/usr/bin/env python3
"""
lists.py - match a list of titles you keep (a backlog, a top 50, a shelf) against the catalogue.

  python3 lists.py --db data/romdb.db --list my-list.json [--out matched.json]

A list is a JSON file you keep outside this repository; nothing in it is ever published. serve.py --list loads one and the local
explorer shows it as the List view. The format:

  {
    "title": "My list",                       shown as the view's heading
    "note": "Checked on 13 Dec 2026",         optional, one line under it
    "statuses": {"have": "On the shelf", "want": {"label": "Wanted", "tone": "warn"}},
                                              optional: status code -> label (or label and tone), in the order to show them
    "groups": [
      {
        "name": "Super Nintendo",             one group per platform (or any grouping you like)
        "platforms": ["snes"],                catalogue platform ids to match in; empty means "the catalogue has no such platform"
        "meta": "2,691 files on the card",    optional, shown beside the name
        "source": "http://top50.localhost:8790/#p=…",   optional link back to where the list came from (loopback URLs only)
        "rows": [ {"title": "Star Pilot", "status": "have", "source": "http://…", "note": "…"}, … ]   ranked: the order is the rank
                                              a row's optional note (one line, up to 200 characters) shows under its title
      }
    ]
  }

Matching works on titles only, inside the group's platforms. A title is "exact" when its normalised form (accents, case, punctuation,
small words and bracketed variants set aside) equals a catalogue title's; "close" when one of the readings in match_row finds one game
that is not a beta, hack or bootleg (another of the game's names, its parts in another order, a maker's name in front, spacing, how long vowels are romanized, or a subtitle the catalogue adds, shares, spells out or leaves out), with the reading
named in "why" and the matched title always shown so it can be judged; "none" when no reading finds one; "no-platform" when the group
names no catalogue platform. Opened read-only.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

REGION_ORDER = {"us": 0, "eu": 1, "jp": 2, "other": 3}
LOOPBACK_URL = re.compile(r"^https?://(127\.0\.0\.1|localhost|[a-z0-9-]+(\.[a-z0-9-]+)*\.localhost)(:\d+)?(/|$)", re.I)
MAX_ROWS = 20000
NOTE_MAX = 200   # characters of a row's note that are kept
TONES = ("good", "warn", "accent", "serious", "critical", "muted")   # how the page colours a status


class ListError(ValueError):
    pass


def norm(title: str) -> str:
    """The key two titles share when they name the same game."""
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    t = re.sub(r"[&+/]", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    words = [w for w in t.split() if w not in ("the", "and", "a", "an", "of")]
    return " ".join(words)


SEP = re.compile(r"\s*[:~–—]\s+|\s+-\s+|\s+/\s+")


def parts(title: str) -> list:
    """The title split at its subtitle separators, bracketed variants set aside."""
    return [p for p in SEP.split(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title).strip()) if p.strip()]


def prefixes(title: str) -> list:
    """The title cut at each subtitle separator: 'Moon Quest - The Lost Tower: Redux' -> ['moon quest', 'moon quest lost tower']."""
    ps = parts(title)
    return [norm(" ".join(ps[:i])) for i in range(1, len(ps))]


def subtitles(title: str) -> set:
    """Every subtitle the title carries, normalised: 'Moon Quest - The Lost Tower / Tower Edition' -> {'lost tower', 'tower edition'}."""
    return {n for n in (norm(p) for p in parts(title)[1:]) if n}


# A maker's name in front of the title ("Disney's Aladdin", "David Crane's Pitfall II"): one side often files the game without it.
# A named list, not any possessive, so "Yoshi's Island" keeps its first word.
MAKERS = ("Disney", "Walt Disney", "David Crane", "Tom Clancy", "Sid Meier", "Bram Stoker", "Mary Shelley", "Clive Barker", "Jim Henson")
BRAND = re.compile(r"^\s*(?:%s)(?:'|’)?s\s+" % "|".join(re.escape(m) for m in MAKERS), re.I)


def romaji(key: str) -> str:
    """A normalised key with spaces and Japanese long vowels folded, so romanizations meet: 'bouken' and 'boken', 'shoujo' and
    'shojo' ('ō' is already 'o' after norm)."""
    k = key.replace(" ", "")
    return re.sub(r"uu", "u", re.sub(r"ou|oo|oh(?![aeiou])", "o", k))


def has_words(hay: str, needle: str) -> bool:
    """needle's words appear in hay, whole and in order (not necessarily next to each other)."""
    it = iter(hay.split())
    return bool(needle) and all(w in it for w in needle.split())


LESSER = re.compile(r"\((?:[^)]*\b)?(beta|proto|prototype|demo|sample|hack|aftermarket|unl|pirate|bootleg|homebrew|cracked)\b", re.I)


def load_list(path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ListError(f"cannot read the list {path}: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise ListError("a list needs a 'groups' array")
    statuses = data.get("statuses") or {}
    ok = lambda v: isinstance(v, str) or (isinstance(v, dict) and isinstance(v.get("label"), str) and v.get("tone", "good") in TONES)
    if not isinstance(statuses, dict) or not all(isinstance(k, str) and ok(v) for k, v in statuses.items()):
        raise ListError(f"'statuses' maps a code to a label, or to {{\"label\": …, \"tone\": one of {', '.join(TONES)}}}")
    groups, total = [], 0
    for g in data["groups"]:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str) or not isinstance(g.get("rows"), list):
            raise ListError("each group needs a 'name' and a 'rows' array")
        plats = g.get("platforms") or []
        if not isinstance(plats, list) or not all(isinstance(p, str) for p in plats):
            raise ListError(f"group {g['name']!r}: 'platforms' is a list of platform ids")
        rows = []
        for r in g["rows"]:
            if isinstance(r, str):
                r = {"title": r}
            if not isinstance(r, dict) or not isinstance(r.get("title"), str) or not r["title"].strip():
                raise ListError(f"group {g['name']!r}: each row needs a 'title'")
            note = r.get("note")   # a line of the list's own about the row (where it is, what was matched), shown under the title
            rows.append({"title": r["title"].strip(), "status": str(r.get("status") or ""), "source": url_or_none(r.get("source")),
                         "note": " ".join(note.split())[:NOTE_MAX] if isinstance(note, str) else ""})
        total += len(rows)
        groups.append({"name": g["name"], "platforms": plats, "meta": str(g.get("meta") or ""),
                       "source": url_or_none(g.get("source")), "rows": rows})
    if total > MAX_ROWS:
        raise ListError(f"a list holds at most {MAX_ROWS} titles")
    return {"title": str(data.get("title") or Path(path).stem), "note": str(data.get("note") or ""),
            "statuses": statuses, "groups": groups}


def url_or_none(u):
    """Links back to the list's own pages: loopback addresses only, so a list cannot point the page anywhere else."""
    return u if isinstance(u, str) and LOOPBACK_URL.match(u) else None


def index_titles(cands) -> dict:
    """Candidates ({slug, title, platform, ra, regions}) keyed the ways match_row reads them."""
    idx = {"key": defaultdict(list), "head": defaultdict(list), "squash": defaultdict(list), "bare": defaultdict(list), "roma": defaultdict(list),
           "alt": defaultdict(list), "order": defaultdict(list), "names": set()}
    for c in cands:
        title = c["title"]
        k = norm(title)
        if not k:
            continue
        idx["key"][k].append(c)
        idx["squash"][k.replace(" ", "")].append(c)
        idx["roma"][romaji(k)].append(c)
        if BRAND.match(title):
            idx["bare"][norm(BRAND.sub("", title))].append(c)
        for p in set(prefixes(title)):
            idx["head"][p].append(c)
        if re.search(r"\s/\s", title):                  # 'Moero Justice Gakuen / Project Justice': each name of the game
            for alt in re.split(r"\s+/\s+", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title)):
                if norm(alt):
                    idx["alt"][norm(alt)].append(c)
        ps = [norm(p) for p in parts(title)]
        if len(ps) > 1:
            idx["order"][frozenset(ps)].append(c)     # 'SNK vs. Capcom - SVC Chaos' and 'SVC Chaos: SNK vs. Capcom'
        if not LESSER.search(title):
            idx["names"].add(k)                          # the catalogue's own names, for telling a real subtitle from a hack's
    return idx


def catalogue_index(con, platforms):
    """The catalogue titles on the given platforms, keyed the ways match_row reads them."""
    q = ",".join("?" * len(platforms))
    rows = con.execute(f"""SELECT e.slug, e.title, e.platform, COALESCE(e.ra_num_achievements, 0), GROUP_CONCAT(re.region)
                           FROM entries e LEFT JOIN regions_entries re ON re.entry = e.slug
                           WHERE e.platform IN ({q}) GROUP BY e.slug""", platforms).fetchall()
    return index_titles({"slug": slug, "title": title, "platform": plat, "ra": ra,
                         "regions": sorted((regs or "").split(",")) if regs else []} for slug, title, plat, ra, regs in rows)


def best(cands, platforms):
    """The release to open first: not a demo, beta or hack, then a plain title (no variant in brackets), the list's first platform,
    then USA, Europe, Japan."""
    def rank(c):
        return (bool(LESSER.search(c["title"])), "(" in c["title"], platforms.index(c["platform"]) if c["platform"] in platforms else 99,
                min((REGION_ORDER.get(r, 9) for r in c["regions"]), default=9), -c["ra"], c["slug"])
    return sorted(cands, key=rank)


WHY = ("alt-name", "order", "prefix", "spacing", "romanization", "subtitle-added", "subtitle-shared", "subtitle-shorter", "subtitle-dropped", "bundle")


def match_row(title, idx):
    """Returns (kind, candidates, why). exact: the same normalised title. close: one of the readings below finds one game that is not a
    beta, hack or bootleg, and why names the reading:
      alt-name          the catalogue gives the game several names split by " / ", and one is this title
      order             the same parts in another order ('Ace Wing: Star Pilot' / 'Star Pilot - Ace Wing')
      prefix            one side adds a maker's name, "Disney's" or another in MAKERS ('Disney's Star Pilot' / 'Star Pilot', or the
                        reverse); the rest may match by any reading
      spacing           the names differ only in spaces ('Skyrider' / 'Sky Rider')
      romanization      the names differ only in how long Japanese vowels are written ('Boken' / 'Bouken', 'Shoujo' / 'Shojo')
      subtitle-added    the catalogue adds a subtitle ('Moon Quest' / 'Moon Quest - The Lost Tower'); when the catalogue holds the game
                        under several subtitles, they must share one (regional names of one game), else it is several games
      subtitle-shorter  the same title, and the list's subtitle is the catalogue's with words left out ('X 2: Saga' / 'X 2 - Grand Saga')
      subtitle-dropped  the catalogue lacks the list's subtitle, and another title of the same series on these platforms carries it, so
                        it names the series and not a hack ('Star Pilot: Ace Wing' / 'Star Pilot', with 'Star Pilot II - Ace Wing')
      bundle            a "/" bundle names its first game"""
    k = norm(title)
    if k and k in idx["key"]:
        return "exact", idx["key"][k], ""
    good = lambda cands: [c for c in cands if not LESSER.search(c["title"])]
    one = lambda cands: len({norm(c["title"]) for c in cands}) == 1

    def found(cands, why):
        g = good(cands)
        return ("close", g, why) if g and one(g) else None

    hit = found(idx["alt"].get(k, []), "alt-name")
    if hit:
        return hit
    ps = [norm(p) for p in parts(title)]
    if len(ps) > 1:
        hit = found(idx["order"].get(frozenset(ps), []), "order")
        if hit:
            return hit
    if BRAND.match(title) and BRAND.sub("", title).strip():
        kind, cands, _ = match_row(BRAND.sub("", title), idx)
        hit = found(cands, "prefix") if kind != "none" else None
        if hit:
            return hit
    hit = found(idx["bare"].get(k, []), "prefix")
    if hit:
        return hit
    hit = found(idx["squash"].get(k.replace(" ", ""), []), "spacing")
    if hit:
        return hit
    hit = found(idx["roma"].get(romaji(k), []), "romanization")
    if hit:
        return hit
    added = good(idx["head"].get(k, []))
    if added:
        if one(added):
            return "close", added, "subtitle-added"
        shared = set.intersection(*(subtitles(t) for t in {c["title"] for c in added}))
        if shared:
            return "close", added, "subtitle-shared"
    ps = parts(title)
    if len(ps) > 1:
        head, sub = norm(ps[0]), norm(" ".join(ps[1:]))
        shorter = [c for c in good(idx["head"].get(head, [])) if has_words(norm(c["title"])[len(head):], sub)]
        hit = found(shorter, "subtitle-shorter")
        if hit:
            return hit
        first = norm(re.split(r"/", " ".join(ps[1:]))[0])    # 'Super Vehicle - 001/II' -> 'super vehicle 001'
        series = re.sub(r" (\d+|[ivx]+)$", "", head)            # 'metal slug 2' -> 'metal slug': its siblings carry the subtitle too
        if head in idx["key"] and first and any(f" {first} " in f" {n} " for n in idx["names"]
                                                if n != head and (n + " ").startswith(series + " ")):
            hit = found(idx["key"][head], "subtitle-dropped")
            if hit:
                return hit
    if "/" in title:
        hit = found(idx["key"].get(norm(title.split("/")[0]), []), "bundle")
        if hit:
            return hit
    return "none", [], ""


def match_list(db_path, lst) -> dict:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.execute("PRAGMA query_only = ON")
    known = {r[0]: r[1] for r in con.execute("SELECT id, name FROM platforms")}
    out_groups, counts = [], defaultdict(int)
    for g in lst["groups"]:
        plats = [p for p in g["platforms"] if p in known]
        idx = catalogue_index(con, plats) if plats else None
        rows = []
        for rank, r in enumerate(g["rows"], 1):
            if not plats:
                kind, cands, why = "no-platform", [], ""
            else:
                kind, cands, why = match_row(r["title"], idx)
            ordered = best(cands, plats)
            top = ordered[0] if ordered else None
            rows.append({"rank": rank, **r, "match": kind, "why": why,
                         "slug": top["slug"] if top else None, "catalogue": top["title"] if top else None,
                         "platform": top["platform"] if top else None, "regions": top["regions"] if top else [],
                         "releases": len(ordered), "ra": max((c["ra"] for c in ordered), default=0)})
            counts[kind] += 1
        out_groups.append({**{k: v for k, v in g.items() if k != "rows"}, "platforms": plats,
                           "unknown": [p for p in g["platforms"] if p not in known],
                           "platformNames": [known[p] for p in plats], "rows": rows})
    con.close()
    return {"title": lst["title"], "note": lst["note"], "statuses": lst["statuses"], "groups": out_groups,
            "counts": dict(counts), "titles": sum(len(g["rows"]) for g in out_groups)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Match a list of titles against the catalogue.")
    ap.add_argument("--db", required=True)
    ap.add_argument("--list", required=True)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        res = match_list(a.db, load_list(a.list))
    except ListError as e:
        sys.exit(str(e))
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    c = res["counts"]
    print(f"{res['titles']} titles: {c.get('exact', 0)} exact, {c.get('close', 0)} close, {c.get('none', 0)} not found, "
          f"{c.get('no-platform', 0)} on platforms the catalogue lacks", file=sys.stderr)
    if not a.out:
        print(text)


if __name__ == "__main__":
    main()
