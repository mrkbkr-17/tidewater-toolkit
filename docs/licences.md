# Licences

The toolkit and every tool built in `tools/` are under the Functional Source License, FSL-1.1-ALv2 (`LICENSE` and `NOTICE`, here and
in each tool's folder). This page lists what the Debian packages are made with.

## Used only to build and check (nothing of theirs ships)

| Tool | Licence | What for | Where from |
|---|---|---|---|
| nfpm (tried with 2.49.2) | MIT | Writes the `.deb` | github.com/goreleaser/nfpm, releases, with checksums |
| aptly | MIT | Will make the signed apt repository (release job r11) | github.com/aptly-dev/aptly |
| lintian | GPL-2.0 or later | Checks the `.deb` | Debian and Ubuntu, `lintian` |
| uv | Apache-2.0 or MIT | Fetches Python and the locked packages | github.com/astral-sh/uv |

## Ships inside every tool's package

| Part | Licence | Where its text is |
|---|---|---|
| Python, as built by python-build-standalone | PSF-2.0 | `python/lib/python3.13/LICENSE.txt` in the tool's folder |
| The libraries built into that Python: OpenSSL (Apache-2.0), SQLite (public domain), Expat, libffi, ncurses (MIT), bzip2, libedit, libuuid, mpdecimal (BSD), liblzma (0BSD), zlib (Zlib) | As listed | `LICENSE-libraries.txt` beside it, from `src/tidewater_toolkit/deb/python-library-licences.txt`. A new Python: look whether the texts changed |
| libiconv, built into lxml, only in a tool that has lxml | LGPL-2.1: shipped unchanged, as it comes in lxml's package | as above |
| Berkeley DB (Sleepycat licence) | Not shipped: `tw-deb` takes Python's module `_dbm`, the only part with it, out | |
| The tool's locked Python packages | Their own | Each one's `dist-info` folder |

Each tool's own `docs/licences.md` needs the second table, with its packages named.
