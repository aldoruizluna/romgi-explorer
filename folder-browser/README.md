# Folder browser

A small local web app that shows one folder on this machine as a searchable, sortable page.

```bash
./folder-browser/run.sh /path/to/folder            # http://127.0.0.1:8790/
./folder-browser/run.sh /path/to/folder --port 8800
```

Then open http://127.0.0.1:8790/. Any `*.localhost` name also works, for example http://top50.localhost:8790/:
browsers and curl send every `.localhost` name to this machine (RFC 6761), so no `/etc/hosts` entry is needed.

Python 3 standard library for the server, plain HTML, CSS and JS for the page. No dependencies, no build step,
and the page makes no requests to any other host (its Content-Security-Policy allows only this server).

## Safety properties

- **Local only, no authentication.** The server listens on `127.0.0.1` and has no option to listen anywhere
  else. Nothing on your network can reach it, which is why it has no login. It also refuses requests whose
  `Host` header is not `127.0.0.1`, `localhost` or a `*.localhost` name on its own port, so a web page cannot
  reach it through DNS rebinding.
- **Read-only.** The app never writes, renames or deletes anything in the served folder. Files are opened only
  for reading; the only POST endpoint (`/api/rescan`) re-reads the folder. PUT, DELETE and other methods are
  not handled.
- **Path safety.** Every requested path is decoded once, then refused with a 403 and a plain message if it has
  a `..` or `.` segment (including `%2e%2e`), is absolute, contains a backslash or NUL, or resolves (through
  symlinks) to anything outside the served folder. Symlinks are listed in the index but never followed while
  walking.
- **Nothing runs from the folder.** HTML, SVG and scripts preview as source text (`text/plain`, `nosniff`,
  a sandboxing CSP). Only raster images preview as images. Everything else is offered as a download.

## What it does

- Walks the folder once at start (names, sizes, modified times, type by extension) and holds the index in
  memory. **Rescan** walks it again. The header shows the file and folder counts and the total size.
- A table with search-as-you-type (this folder and everything below it), sort by name, size or date, a type
  filter with counts, and breadcrumbs. Rows are virtualised, so 50,000 files scroll smoothly.
- Opening a file shows text and images in a side panel (TSV and CSV as a table); anything else is a download. A table cell that holds
  only an address on this machine (`127.0.0.1`, `localhost` or a `*.localhost` name) becomes a link, labelled "Open in <column>", so
  a table can point into another local app.
- The address bar holds the folder, search, sort, type and open file (`#p=…&q=…&s=size&o=desc&t=text&f=…`),
  so any view can be bookmarked.
- Keyboard: `/` search, `↑ ↓ PgUp PgDn Home End` move through rows, `Enter` opens, `Esc` closes the preview
  or clears the search, `Backspace` goes up one folder.

## Tests

```bash
python3 -m unittest discover -s folder-browser/tests -v
```

They cover path traversal (`..`, `%2e%2e`, encoded slashes, absolute paths, backslashes, NUL, symlinks that
point outside), the loopback-only bind (the server object, `run.sh` checked with `lsof`, and a connection
attempt on the machine's LAN address), foreign `Host` headers, the index against a brute-force listing of a
fixture with empty folders and unusual names, and a before/after hash of every entry around a full browse.
