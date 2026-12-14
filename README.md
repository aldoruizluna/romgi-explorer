# romgi catalogue explorer

**Live: https://aldoruizluna.github.io/romgi-explorer/** · MIT · rebuilt by itself when romgi publishes

![The overview: hand-picked collections, a daily shelf of covers, and the catalogue at a glance](docs/img/overview.jpg)

A browser UI for the database behind [caprado/romgi](https://github.com/caprado/romgi) (`db/romdb.db.gz`): every entry, every link,
and the metadata around them, sliceable and pivotable, with box art and a SQL console.

| | Local explorer | Live site |
|---|---|---|
| Data | your `romdb.db`, live | the latest weekly catalogue, rebuilt within hours of romgi publishing it |
| Box art | yes | yes, loaded from GameTDB (and libretro, for catalogues up to October 2026) while you look |
| SQL console | on the real database, file names and URLs included | in your browser, on a copy with the download links emptied (about 40 MB, downloaded the first time you run a query) |
| File names, URLs, torrent paths, CSV of a whole slice | yes | no |
| My collection: what a memory card holds, against the catalogue | yes, from an inventory file that stays on your machine | no, not even the code |
| Needs | Python 3.9+ (standard library only) | a browser (a desktop one for the SQL console) |

## Run it locally

```bash
./run.sh
```

The first run downloads the published catalogue into `data/` (55 MB, 345 MB unpacked), builds a dataset from it (about 30 seconds,
cached in `dist/.cache/`) and opens http://127.0.0.1:8765. Later runs start at once. `./run.sh --refresh` fetches the latest
weekly catalogue; `ROMGI_OPEN=0 ./run.sh` skips opening a browser window.

To point it at a database you already have: `python3 serve.py --db path/to/romdb.db --version-json path/to/version.json --open`.
It listens on `127.0.0.1` only and opens the database read-only.

The local server also answers on any `*.localhost` name, for example http://romgi.localhost:8765, which browsers
and curl send to this machine without an `/etc/hosts` entry.

### A list of your own, matched to the catalogue

`python3 serve.py --db … --list my-list.json` adds a **List** tab (key `g i`) to the local explorer: a list of titles you keep (a
backlog, a top 50, what is on a card), grouped by platform, each title shown with its status in your list and the catalogue entry it
matches. Click a row to open that entry's card; J and K step through the list. A title matches **exactly** when the two names differ
only by case, accents, punctuation, small words or a variant in brackets, and **close** when a looser reading finds one game: one name
adds its maker's name ("Disney's", "David Crane's"), the catalogue gives the game several names split by "/" or puts the same parts in
another order, the names differ only in spacing or in how long Japanese vowels are romanized ("Bouken" / "Boken"), or the catalogue adds
a subtitle, holds the game under several subtitles that share one, spells the subtitle out in full, or leaves it out while other games
of the series carry it (so a hack's borrowed subtitle does not count), or a "/" bundle names its first game. Betas, hacks and bootlegs
are never a close match. A close match says which reading found it when you point at its chip, and a title with no match gets a Search
button instead. A row can carry a one-line note of your own, shown under its title. The list file stays on your machine and is matched again whenever it changes; the hosted site never shows the tab. The
format is described at the top of [lists.py](lists.py), and `python3 lists.py --db … --list …` prints the match without the page. A link
to one row, `#list?lg=<group>&lr=<rank>`, opens its card directly, which is how another local page can point into the list.

In a card, a source's name under "Offered by" and in Links opens that source's own card in the Sources tab: who it is, how it
delivers, the platforms it declares and its site. The explorer links to a source, never to one of its files.
A card's "This entry in SQL" offers ready queries for that entry (the entry with its platform, its files, regions, editions, disc
set and torrent packs), each with Copy and Open in SQL; none reads a file's address. Run locally, its Raw rows show the entry's fields
as a table with their types, its files with source, size in bytes and place in a pack, and the JSON the server sent as a tree
you can fold, with a note where a value needs one (a platform's name, a readable size, what a null means). Other editions sets each
edition against the card: its tags, serial, sources, links, achievements, box art and how its size differs, best release first.

`folder-browser/` is a separate, dependency-free tool that serves a read-only, searchable view of any folder:
`./folder-browser/run.sh /path/to/folder` (see [folder-browser/README.md](folder-browser/README.md)).

## My collection (local only)

The local explorer can answer "what do I own, what is absent, and how much of each console do I have" for a memory card of game files.
It works from an **inventory**: a tab-separated text file, one game file per line, that you make once and load.

```bash
python3 inventory.py scan /Volumes/CARD --out collection/inventory.tsv     # walks Roms/<console>/... on the card
./run.sh                                                                   # finds collection/inventory.tsv by itself
./run.sh --inventory ~/somewhere/else.tsv                                  # or name one
```

You can also load a file from the **My collection** tab. The inventory looks like this (`crc32` and `serial` are optional columns):

```
platform	file	size	crc32	serial
GBA	Some Game (USA).zip	4194304	0a1b2c3d
PS	disc-17.chd	400000000		SLUS-00000
```

- `platform` is a catalogue platform id (`gba`, `snes`, `ps1`, ...) or the name of the console folder on the card (`GBA`, `SFC`, `PS`, `MD`, ...;
  the table is `FOLDERS` in `inventory.py`). A folder that is neither is reported, and you set the id by hand.
- `file` is the file's name (a path inside the console folder is fine), `size` its bytes. The scanner skips pictures, saves and hidden files,
  writes one line for a cue sheet and its tracks, and for a zip that holds one file takes that file's size and CRC32 from the zip's directory
  without unpacking anything. The catalogue has no checksums, so the CRC32 is carried along and never compared.
- Blank lines and lines starting with `#` are skipped; anything else that does not fit is refused with the line it is on. A line ends at a
  line feed (`\r\n` works too) and nowhere else, so a name with odd characters in it stays one name. A file name that holds a tab or a line
  break cannot be written into a line: the scanner stops and names it, so you can rename it. The scanner also refuses to write the inventory
  inside this repository anywhere but `collection/`, and git ignores `collection/` and an `inventory*.tsv` at the top of the checkout.

**Matching is exact and stays on one platform.** A record with a serial the catalogue has on that platform is that entry; serials are
compared without case or punctuation (`SLUS-00594` is `slus 00594`), as `reference.py` compares them. When two entries share the serial (the
discs of one game often do), the file's exact name picks one of them if it can. Otherwise the file's name, as written or without a ROM, disc
or archive extension (`.zip`, `.chd`, `.gba`, ...; the list is `GAME_EXTENSIONS` in `inventory.py`, so "Game v1.1" keeps its ".1"), as written
or with the characters a file system dislikes turned to underscores (the folding `reference.py` uses), must equal an entry's title or the name
of one of its links. Both names are compared in Unicode normal form C: a file system may store "é" as "e" plus a combining accent, and those
are the same text, not a near match. Nothing else is folded: not the case of a name, not its tags, not another platform. A file that fits two
entries is **ambiguous** and counts for neither; the view lists those, the files that fit nothing, and the files that are a second copy of an
entry, per platform. `python3 inventory.py match collection/inventory.tsv --db data/romdb.db` prints the same
table in a terminal.

With an inventory loaded the explorer has one more filter, **My collection**: Owned and More than one copy are about the entry itself;
Title owned and Absent are about its title (a game with its regions, revisions and discs, the grouping Browse uses): Title owned when you
have any edition of it, Absent when you have none. It works like the others: on the left, as a row or column in Dice, as a chip on Browse's
rows with an All / Owned / Absent switch, and in links (`#browse?f.own=absent&f.plat=gba`; a link carries the filter, never the collection).
The **My collection** tab shows, per console, how many of the catalogue's titles you own, prints the query its entry counts follow, and
lists the absent games of a console in a stated order: number of RetroAchievements achievements, then number of sources, then name. A
coverage bar's Owned or Absent part opens Browse on exactly the titles it counts. The order means "widely known first". It is not a rating;
the catalogue has no review scores, and the page says so. The list is titles and facts. It has no file names or addresses, cannot be
exported, and its rows open nothing.

**While the My collection filter is on** (any value, included or excluded), the slice is chosen by what your card holds or lacks, so the
page does not turn it into a way to fetch files: an entry card shows no file names, hosts, packs, file numbers, raw rows or SQL for its
links, and does not ask the server for them; Browse's links table drops its pack and file-number columns; Copy and CSV are not offered.
The SQL button still prints the rest of the slice, with `1 = 1 /* ... no SQL equivalent */` where the filter stands. Clear the filter and
all of that is back as it was.

**Where your collection lives.** The inventory is read where you keep it; one loaded from the page is copied to `collection/`, which git
ignores, and "Forget this collection" removes that copy. The server matches it in memory at start and the page holds the answer in memory.
It is not part of the dataset, of anything `bundle.py` builds, or of the hosted site: the feature's code, styles and Spanish strings are in
files named `*.local.*`, which only the local page is composed from, and a test builds the site and searches it to prove it. Without an
inventory the local explorer is what it was, plus the tab that offers to load one.

## What is in it

- **Overview** starts with up to eight hand-picked collections (mirrored everywhere, achievement hunters, cartridge classics, prototypes
  and betas, and more; each sets the filters for you; one that matches nothing in the catalogue shown is left out, as the cartridge
  classics and the disc era are while the catalogue has no covers for those platforms) and a daily shelf of six covers, then the
  treemap of platforms, source mix, regions, size classes, release flags, link types, formats and coverage.
- **Dice** pivot any two dimensions (platform by source, brand by region, flags by brand, ...), as raw values, shares, or versus expected.
- **Browse** virtual table over 241k entries (grouped into 172k titles by default: a game's regions, revisions and discs are one row with a
  ×N chip, and its card lists the other editions) or 400k links, a box-art gallery (most achievements first, or A to Z, most sources, largest),
  and a catalogue-card drawer for every entry (for a game whose cover comes from libretro, also its title screen and an in-game picture when libretro has them;
  only catalogues up to October 2026 have such covers).
- **Sources** health, which combinations of sources offer each entry, torrent packs, and the catalogue size over the weekly snapshots.
- **Reference facts** in hosted entry cards: genre, release year/month, developer, publisher and players where libretro has a record
  under the exact No-Intro name of the entry's box art or of one of its links, or under its serial. Unknown facts stay absent, and so
  does a fact two of an entry's names disagree on. Each card credits the pinned source and its CC BY-SA 4.0 licence; metadata loads separately,
  so an unavailable reference file leaves the catalogue usable.
- **Links.** The address bar says what the page shows: `#browse?q=mario&f.plat=snes,gba&x.reg=jp&s=size&d=-1&c=<entry>` is a slice, a
  sort and an open card. Filter values are ids and names, so a link keeps its meaning when the catalogue is rebuilt (a name that is gone
  is skipped, and the page says so). Changing view or opening a card adds a history entry, so back closes a card. A "Link" button copies
  the address.
- **Schema** ER diagram, DDL, a profile of every column, and where the bytes go.
- **Quality** 16 checks, each backed by a query. Findings in the 2026-10-04 snapshot include 6,638 titles with scrambled
  characters, 4,673 Internet Archive sizes no real copy could have (a Mega Drive game of 20 GiB, a Saturn disc of 28 GiB), two weeks where
  the published catalogue lost about 40% of its entries, and a torrent table with no sizes or files.
- **SQL** a read-only console with examples and a schema browser. Every view that prints a query has an "Open in SQL" button.

Everything on the left narrows entries and links together. The count beside each value is what you would get by adding it.
Alt-click excludes a value. The "SQL" button above the tabs prints the query that reproduces the current slice.

Shortcuts: `/` search, `R` roll a random entry, `G` then `O D B S M Q L` to jump between views (`C` for My collection, locally), `T` theme, `?` help.

**English and Spanish.** The page opens in the first of the browser's languages it has, and the switch in the top bar (EN / ES) overrides that
and is remembered; changing it reloads the page, which comes back to the same slice and view because both are in the address. Numbers
follow the browser's own locale (Mexico writes 241,137, Spain 241.137). The headline numbers painted while the catalogue downloads are
already in the chosen language, and the Spanish dictionary is a file of its own that only people reading Spanish download.

| | |
|---|---|
| ![Gallery of covers from a collection](docs/img/gallery.jpg) | ![An entry's catalogue card](docs/img/drawer.jpg) |
| ![The pivot](docs/img/dice.jpg) | ![The SQL console](docs/img/sql.jpg) |
| ![Catalogue size over the weekly snapshots](docs/img/sources.jpg) | ![Data-quality findings](docs/img/quality.jpg) |

<p align="center"><img src="docs/img/mobile.jpg" alt="On a phone: the collections swipe sideways, covers sit in two columns" width="300"></p>

## The live site

[`pages.yml`](.github/workflows/pages.yml) runs on every push to `main` and every three hours. The scheduled run compares romgi's
`version.json` with the one the site ships and rebuilds only when romgi has published something new, so the site follows romgi within
hours and costs nothing in between. A rebuild downloads the published catalogue, adds any new snapshots to the history chart (and commits
them to `data/history.json`), builds the dataset, checks it against SQL, and deploys:

- a small `index.html` that paints at once with the headline numbers;
- the catalogue's numbers (0.9 MB gzip) as their own file that streams in with a progress bar and is parsed while it downloads. The
  counts, charts, filters and pivots all work from this file alone, so on a phone the page is usable after 0.9 MB, not the 4.8 MB it
  took when everything came in one file;
- the titles, serials, slugs and exact sizes (4.0 MB) as a second file that follows at once. Search, the Browse table and the size
  totals switch on when it lands, and until then they say so;
- the box-art paths as a third file, loaded once the titles are in, and the covers themselves only as they scroll into view;
- a separate, row-bound reference metadata file, fetched from a pinned libretro-database commit during the build and saved optionally offline;
- a link-free copy of the database (`livedb.py`) and [sql.js](https://github.com/sql-js/sql.js) (checked against a pinned hash), which
  the SQL console downloads only when someone runs a query, and then keeps in the browser;
- a web app manifest, icons and a service worker (`sw.js`), so the site can be installed and then opens with no connection.

**Installable and offline.** Once the page has its own downloads, it registers a service worker that saves the page, the fonts and the
three data files (about 6 MB) in the browser. After that the app opens from that copy with the network gone; covers, which come from
other hosts, need a connection. The worker's id is a hash of the page and the data, so when a rebuild changes either, the browser installs
the new worker in the background and the page offers "Reload" (it names the newer catalogue when there is one); nothing changes under
someone who is reading, and the slice and the open card come back from the address. A build whose files cannot all be saved is not
installed, so the app already in charge keeps working. The SQL console's database is kept by its own worker, only after first use. In
the help dialog, "Offline and install" says whether the copy is saved and offers the browser's install prompt.

A run that fails any step leaves the previous site up. The catalogue itself is never committed; it is fetched fresh each time. Fonts are
served from the site, so the only third-party requests are the cover images, and only for covers that are on screen. A dot beside the
version says whether the page matches romgi's latest catalogue.

The page carries `noindex`, so search engines are asked to skip it, but anyone with the link can open it. GitHub disables scheduled
workflows in a public repository after 60 days without repository activity. The commits the workflow makes when romgi publishes
should count as activity; if the schedule is ever disabled, re-enable it from the Actions tab. To build the same site yourself:

```bash
python3 build_dataset.py --db data/romdb.db --version-json data/version.json --out dist/dataset.snapshot.json.gz --art-out dist/art.snapshot.json.gz --names-out dist/names.snapshot.json.gz
python3 livedb.py data/romdb.db dist/livedb.sqlite.gz --gzip
python3 reference.py fetch --art dist/art.snapshot.json.gz --dataset dist/dataset.snapshot.json.gz --out data/reference
python3 reference.py build --dataset dist/dataset.snapshot.json.gz --art dist/art.snapshot.json.gz --names dist/names.snapshot.json.gz --ref data/reference --out dist/meta.snapshot.json.gz
python3 bundle.py --dataset dist/dataset.snapshot.json.gz --art dist/art.snapshot.json.gz --reference dist/meta.snapshot.json.gz --live-db dist/livedb.sqlite.gz --pages --out-dir site
python3 -m http.server --directory site 8790                                          # then open http://localhost:8790
```

## Files

```
run.sh              one-command launcher: download the catalogue, build, serve
serve.py            local server: dataset, per-entry rows, guarded SQL endpoint, and the matched inventory of "my collection"
inventory.py        the inventory of a memory card: the file format, a scanner that writes it, exact matching against the catalogue
lists.py            matches a list of titles you keep (serve.py --list) against the catalogue, for the List view
build_dataset.py    romdb.db -> compact columnar dataset (+ schema, profiles, quality checks)
drift.py            guards: stops on a catalogue format it does not read, holds back a newest catalogue that is unfinished
livedb.py           romdb.db -> the link-free copy the hosted SQL console runs on
vendor_sqljs.py     fetches sql.js for the hosted site, verified against a pinned hash
reference.py        exact name/serial joins to pinned libretro metadata (box-art or link names, the platform-to-system table); source, licence
                    and catalogue-order binding travel with the overlay
bundle.py           builds the hosted site (--pages) or the single-file versions into dist/
compose.py          assembles the page from web/ (files named *.local.* go into the local explorer's page only)
pwa.py, icons.py    the web app manifest, the service worker's build id and file lists, and the app icons (drawn without an image library)
refresh_history.py  adds the weekly snapshots published since data/history.json was written
web/                index.html, css/, js/ (util, language, data, engine, charts, views, collections, SQL in the browser, links, the offline app;
                    25-owned.local.js and 60-mine.local.js are "my collection"),
                    lang/ (the Spanish dictionary, es.local.js for the local-only parts, and the script that settles the language), sw.js (the service worker template),
                    worker/ (the SQL engine), fonts/ (self-hosted, OFL), og/ (the link-preview card)
data/history.json   weekly snapshot sizes, extracted from the romgi git history
docs/img/           the screenshots above
tests/              dataset-vs-SQL parity, a random-slice property test of the engine, the hosted files' transport, the engine
                    before and after the detail arrives, the link-free copy, the browser SQL engine, and "my collection" on an
                    invented catalogue and card
.github/workflows/  pages.yml: the build that publishes the live site
```

## Tests

Pull requests run the hosted build and its checks without deploying. Main and scheduled builds publish only after those checks pass.
Reference parser, binding and failure checks can also run without the catalogue:

```bash
python3 tests/test_reference.py
python3 tests/test_reference_overlay.py
python3 tests/test_lists.py
node tests/reference.test.js
```

"My collection" is tested on a catalogue and a card in which every game is invented (`tests/make_synthetic.py`), so these also run
without romgi's database and without anyone's files:

```bash
python3 tests/test_inventory.py
python3 tests/make_synthetic.py dist/synthetic
python3 build_dataset.py --db dist/synthetic/romdb.db --version-json dist/synthetic/version.json --local --out dist/synthetic/dataset.local.json.gz
node tests/mine.test.js dist/synthetic
python3 tests/test_hosted.py --base ../a-checkout-of-main
```

`test_inventory.py` has a case for each matching rule (a serial, a link's name, a bare title, a folded name, a name that fits two
entries, a serial two entries share, the same entry twice, the right name in the wrong console's folder, an unknown folder, an empty
card, two spellings of one accented name, a name with a dot that is not an extension, a shared serial an exact name settles), matches the
whole invented card a second way by walking every entry with the rules as written here, checks that each kind of malformed file is refused
with its reason (sizes in other scripts' digits, a lone surrogate, line separators inside a name), runs the scanner over a folder tree and
compares the CRC32 it reads from a zip's directory with one computed from the bytes, and drives the server's three calls over HTTP: what is
kept and where, what "forget" removes, that a body is measured before it is read, that two loads at once keep one whole file, that a POST
from another host, without the header, or from another origin is refused and no answer grants CORS, that the server has no call that
answers with links for the collection, and that no answer holds a URL, a file name, a torrent path, a magnet or an infohash from the
catalogue (in the invented catalogue each of those carries one marker word).
`mine.test.js` loads the matched card into the database as a table, so each number has two answers to agree with: one from walking the
entries and one from SQL. It checks that without an inventory the engine has exactly the filters it had; then, over random slices that
combine the new filter with the others, the visible entries and links, the filter's own counts, cross-tab cells and the fast paths;
the coverage table's entry columns against the query the view prints and its title columns against titles regrouped from the raw
titles; the absent list against its stated rules; the filter's round trip through a link; and that nothing the new view, chips and switch
draw contains a download locator, an address, a link, or an action that opens or exports anything. It also checks that each coverage
bar's count is the number of rows its click shows, and that with the filter set in any way, on entries or links, an entry card (opened,
stepped with J and K, or reached from a link) asks the server for nothing and draws no locator, pack, file number or raw row, while Copy,
CSV and `exportRows` give nothing; with the filter off the same card and exports are as before.
`test_hosted.py` builds the site from the invented catalogue and searches every published file (compressed ones unpacked) for any mark of
the feature, checks that no script that builds the site reads an inventory, and, given a checkout of main, that the data files, the
reference overlay (built offline from invented libretro records), the Spanish dictionary and the link-free SQL copy are byte-identical to
main's for the same catalogue. `index.html` and the service worker do change (the shared scripts carry the hook lists), so an installed copy
of the site offers one "Reload" after this change; sql.js and its worker are not built by that test.

The real-catalogue reference audit (`python3 tests/test_reference.py data/reference/<commit> dist/dataset.snapshot.json.gz
dist/art.snapshot.json.gz dist/names.snapshot.json.gz`) checks field ranges, genre vocabulary, independent name/serial agreement and
source samples, on a catalogue with libretro box-art paths or without any.
Browser checks cover English/Spanish cards and missing or stale overlays. Generated reference metadata is derived from
[libretro-database](https://github.com/libretro/libretro-database/tree/fbeefcb46c2e1b20a7e2945f34a694a41b2d6f90),
is attributed to its contributors and is shared under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
The overlay normalises genres, encodes fields and selects exact matches; this licence applies to that derived data. Raw source caches
and generated catalogues remain local/build artifacts and are never committed.

```bash
python3 build_dataset.py --db data/romdb.db --out dist/dataset.snapshot.json.gz
python3 tests/test_dataset.py data/romdb.db dist/dataset.snapshot.json.gz
node tests/engine.test.js data/romdb.db dist/dataset.snapshot.json.gz 40
python3 livedb.py data/romdb.db dist/livedb.sqlite.gz --gzip && python3 tests/test_livedb.py data/romdb.db dist/livedb.sqlite.gz
# after bundle.py --pages --live-db:
node tests/transport.test.js site/catalogue.*.bin site/detail.*.bin dist/dataset.snapshot.json.gz
node tests/early.test.js site/catalogue.*.bin site/detail.*.bin dist/dataset.snapshot.json.gz
node tests/sqlconsole.test.js dist/livedb.sqlite.gz site/vendor/sqljs dist/dataset.snapshot.json.gz
# a small catalogue with an invented fifth source, for the guards and the "new source" tests (about 10 seconds):
python3 tests/make_fixture.py data/romdb.db dist/fixture/romdb.db --extra-source
python3 build_dataset.py --db dist/fixture/romdb.db --version-json dist/fixture/version.json --out dist/fixture/dataset.json.gz
python3 tests/test_drift.py dist/fixture/romdb.db
node tests/sources.test.js dist/fixture/romdb.db dist/fixture/dataset.json.gz
# the built site in a real browser (npm install --no-save playwright-core; CHROME_PATH or /usr/bin/google-chrome):
node tests/smoke.test.js site
node tests/url.test.js dist/dataset.snapshot.json.gz
node tests/offline.test.js site dist/dataset.snapshot.json.gz dist/art.snapshot.json.gz     # builds two newer sites from the dataset; a few minutes
node tests/i18n.test.js dist/dataset.snapshot.json.gz                                       # the Spanish dictionary is complete and faithful
node tests/lang.test.js site dist/romgi-explorer.standalone.html                            # the page in Spanish, in a real browser
```

The first checks every flag, size class, region, source, pack and format count against SQL, and that the table is stored in the order
the printed SQL sorts by. The second draws random slices, filters and cross-tabs through the browser engine and compares each result with
the SQL the UI prints, compares the one-dimension fast paths with the general path, then does the same for every hand-picked collection.
The third checks that the link-free copy is the original minus only the download locators. The fourth unpacks the two hosted data
files the way the page does and checks that together they equal the dataset they were made from, that a page started from the first file
and given the second ends up identical to one built from the whole dataset, and that a missing or mismatched second file is refused
cleanly. The next one runs the engine from the first file alone, as the page does for the first few seconds, and checks it against
the whole dataset: counts, facets, collections and cross-tabs agree, the size measures answer with nothing instead of failing, and
once the detail arrives the size totals and the sort by size agree too. The last runs the browser's SQL engine: what may run, that
writes fail, CSV quoting, and every example the console offers.
`test_drift.py` breaks copies of a small catalogue (a renamed column, a dropped table, a fifth region, a link from an unknown source,
schema version 5) and checks each is refused with the reason, while a new source, table or column is only mentioned, then runs the
completeness rule over romgi's real weekly history: it must call exactly the six weeks that were about 40% short unfinished.
`url.test.js` checks that every filter value (the collection filter's included, on an invented collection) has its own text form that reads back as itself, that 300 random slices (filters,
exclusions, modes, grain, awkward queries, sorting, pivots) come back identical after being written to an address and read again, that
names a catalogue no longer has are skipped and counted, and that bad values are ignored.
`sources.test.js` checks the explorer on a catalogue with a source it has never seen: colour slots, source counts, the "Offered by"
filter and its printed SQL against the database. `smoke.test.js` opens the built site in a real browser and uses it: the overview, a
search, a filter, a card, every view, the SQL console on the downloaded copy, a phone-width page, and that only expected hosts were asked for.
`offline.test.js` checks the installable app: the manifest, the icons' real sizes and the worker's file lists against the site, then in
Chrome (with the server answering like GitHub Pages, ten-minute cache lifetime and all) that a first visit saves the app and it opens
with the network gone without one request reaching the server, that a newer build installs quietly and waits while the open page keeps
its own files, that a build missing a file is not installed and leaves nothing behind, that the reload brings the new build and drops the
old copy, that a second tab is told, and that the new build opens offline too.
`i18n.test.js` is the dictionary's spec (see Languages above). `lang.test.js` opens the built site in a browser that asks for Spanish and
checks the language, the headline painted before the script runs, the tabs, the number format of Mexico and of Spain, that no English words
remain in any view (the overview, help, dice, sources, schema, quality, SQL, browse, a card, the gallery, a filtered overview), that the
switch changes the language and returns to the same slice, that a browser set to French gets English, and that the single-file build
carries the dictionary.

## Languages

Every message is written in English where it is used and passed through `__()`, `__h()` (markup), `__n()` (singular and plural) or `N_()`
(marks a message in a table to be translated where it is drawn); a language is a dictionary from the English message to its translation in
[`web/lang/es.js`](web/lang/es.js). A message that has no translation shows in English, so a gap is never a failure, but `tests/i18n.test.js`
reads every message out of the source and the dataset (messages only a `*.local.js` file uses belong in `web/lang/es.local.js`, the others in `es.js`,
and it checks that too) and fails the build for a missing one, for a translation that loses a `{name}`, a
plural form or a tag, for one that still reads as English, and for an entry nothing uses. Text the dataset builder writes in English and the
page translates (flag, size-class and link-type names, the SQL examples) is read from the dataset; the data-quality checks' sentences live in
`web/js/46-quality.js` and the builder supplies only their numbers. To add a language: add its code to `LOCALES` in `web/js/01-i18n.js` and
`web/lang/boot.js`, write `web/lang/<code>.js`, and extend `tests/i18n.test.js` to read it.

## Roadmap

[docs/ROADMAP.md](docs/ROADMAP.md) lays out what comes next: making the build robust to romgi changing, permalinks, grouping revisions
into games, a richer entry card, enrichment from reference datasets, a local-only personal shelf, and what "more sources" can and cannot
mean. Each item says why, how big it is and how we will know it worked.

## License

The explorer's code is [MIT](LICENSE). The catalogue it reads belongs to romgi and the sources it indexes; the license covers this
repository's code only. The live site also ships [sql.js](https://github.com/sql-js/sql.js) (MIT, its license is in `vendor/sqljs/`) and
the typefaces Instrument Sans, JetBrains Mono and Pixelify Sans (SIL Open Font License, texts in `fonts/`).

## Notes

The catalogue is distributed by romgi for use in romgi; its README says forks and derivative tools are not supported. The local
explorer reads a copy you download yourself. The live site carries the catalogue's titles, platforms, sizes, source names and the
paths of box-art images, and leaves out download URLs, file names, per-file torrent paths, magnets and infohashes (torrent packs
appear by name, and the SQL copy numbers them pack-001, pack-002, ...). The links' names are read during the build only to join reference
facts, and are not published. Box art is fetched by your browser from the host the catalogue names: art.gametdb.com, and, in catalogues
up to 2026-10-25, thumbnails.libretro.com. From 2026-11-01 romgi's catalogue has no libretro paths at all (the 2026-10-04 one had 43,287,
the cartridge and disc platforms' covers), so those platforms show their placeholder; on 2026-12-13 thumbnails.libretro.com answered 404
for paths the older catalogues carried. GameTDB is sometimes slow or unreachable, in which case the card keeps its platform placeholder.

The link-preview card (`web/og/og.png`) is rendered from `web/og/card.html`: open it in a browser at 1200 x 630 and take a screenshot.
GitHub's own social preview for the repository can only be set by uploading an image in the repository's settings.
