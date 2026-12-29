"""Private names and details stay out of a tool's packages, and out of every file a public copy of its repository would hold.

    python -m tidewater_toolkit.private_names [--count] [FILE or FOLDER or PACKAGE ...]      in the repository's folder

With nothing named it looks at every file a public copy would hold: all that git keeps, but not the notes about the work itself
(notes). Where a file was changed after git add, it looks at the version git add took too. A PACKAGE is a .whl or .deb:
Tidewater's own files in it are looked at, compiled ones by their words, packed ones (.gz) unpacked.
What is a repository's own stands in its pyproject.toml, in [tool.tidewater.private-names] (own_settings).
It prints each place and the kind of thing found there, never what it says (--count: only how many of each kind), and
exits 1 when there is one. A job remark that runs over two lines is found too, at the line where it starts.
So is a name of two or more words: over the end of a line, behind a comment's sign, in quotes, in strings that are joined, with a
"\\n" or a web tag between its words, or written as one word ("Kite Ledger" finds "KiteLedger"; a "=" name does not).
A name is found inside a longer word too: one of four letters or more anywhere ("--runkiteledger2"). A shorter one stands inside many
everyday words ("ana" in "banana"), so there it counts only where capitals set it apart ("myAnaLamp", "anaLamp"). A "=" name is an
everyday word itself, so it is looked for as a whole word only.
Not found: a word cut in two by a hyphen at the end of a line, and a name listed with an underscore when its words stand apart.
A repository runs it in its check before each save.

The kinds in KINDS need no list. The names are on a list kept outside the repository, one per line, in the file
TIDEWATER_PRIVATE_NAMES names, else ~/.config/tidewater/private-names.txt. "=Zorn" on it is matched only as written, for a name
that is also an everyday word. Where that list is, this computer's user and name and the repository's GitHub owner count
as private too. Neither the names nor checksums of them are ever written here. On a machine without the list (as on GitHub) this
says that names were not looked for, and the kinds decide alone; a PACKAGE does not pass there. Pictures are looked into for a public copy only (in_picture, scripts/fresh-start/steps.py).
"""

from __future__ import annotations

import collections
import gzip
import marshal
import os
import re
import socket
import subprocess
import sys
import tempfile
import types
import zipfile
from collections.abc import Iterable, Iterator
from functools import lru_cache
from pathlib import Path

from tidewater_toolkit.settings import toml_table
from tidewater_toolkit.staged import staged_versions

ROOT = Path.cwd()       # the repository looked through; a script that runs from elsewhere sets it
OUTSIDE = Path.home() / ".config" / "tidewater" / "private-names.txt"
# Notes about the work itself: a public copy would not hold them.
NOTES = ("docs/handoff/", "docs/plans/", "docs/review/", "docs/security/", "docs/status.md", "docs/decisions.md", "CLAUDE.md", "AGENTS.md", "GEMINI.md", ".claude/")
MADE_UP = "pat|sam|you|me|user|someone"                               # home folders in examples
EXAMPLES = r"111122223333|123456789012|444455556666|777788889999|([0-9])\1{11}"   # AWS's own example accounts, and one digit twelve times
NAME, OWNER = "a private name", "this computer or its owner"
TABLE = ("tool", "tidewater", "private-names")      # in a repository's pyproject.toml: what is its own, by the keys in OWN_KEYS
OWN_KEYS = ("notes", "not-a-name", "jobs", "addresses")
# Left on purpose, with how many lines of a file may hold it; one more, and all of them are shown.
LEFT: dict[tuple[str, str], int] = {}   # ("folder/file.py", kind): lines. None now
# Other people's licence texts, with their names and addresses: only the file's name is looked at. A test holds its checksum.
OTHERS = "tidewater_toolkit/deb/python-library-licences.txt"
# The one line that names the owner, as LICENSE has it. It may stand in files of these names, whole, and nowhere else.
OWNER_FILES = ("LICENSE", "NOTICE", "copyright")
OWNER_LINE = re.compile(r"^Copyright [0-9]{4} \S.*$", re.M)
REMARK = "a job remark"
# A remark may run over two lines: "job", after a bracket or another word, ends one, and the name starts the next, behind a comment's sign or not.
JOB_LAST = re.compile(r"(?i)(?:\(|\S\s+)job\s*$")
# From here to the end of in_picture(), word for word the same in scripts/private_names.py of tidewater-console, for the reason
# given at SHORT below. Change both together.
_PLAIN = "0000|01234567|12345678|1234abcd|0a1b2c3d|0f1e2d3c|0f9e8d7c|0f0e0d0c|11112222|98765432"   # how the made-up ones start
AWS_IDS = {
    # A server, network, disk and so on, the sign-in service and its address: AWS gives each one letters that nobody else has.
    "an id from AWS": re.compile(
        r"(?<![\w-])(?:(?:i|vpc|vpce|subnet|sg|eni|vol|snap|ami|rtb|igw|nat|eipalloc|acl|lt|fs)-(?!" + _PLAIN + r")(?:[0-9a-f]{17}|[0-9a-f]{8})"
        r"|(?:ssoins|ps)-(?!" + _PLAIN + r")[0-9a-f]{16}|d-(?!" + _PLAIN + r")[0-9a-f]{10}"
        r"|(?!1234567890-)[0-9a-f]{10}-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})(?![\w-])"),
    "an account number with dashes": re.compile(r"(?<![\w-])(?!1111-2222-3333|4444-5555-666[67]|1234-5678-9012)[0-9]{4}-[0-9]{4}-[0-9]{4}(?![\w-])"),
}
DRAWN = {"IHDR", "PLTE", "IDAT", "IEND", "tRNS", "gAMA", "cHRM", "sRGB", "sBIT", "bKGD", "pHYs"}   # the parts of a PNG that make the picture
SIGNED_NOTE = "caBX"   # a signed note of which program gave the file; its words are searched


def in_picture(data: bytes) -> tuple[bool, str]:
    """Whether a picture carries details that do not show (who made it, when, where, with what), and the words of its signed note.
    Only a PNG can be looked into: any other picture, a broken one and one with something behind its end count as carrying some."""
    parts, words, at = list[str](), list[str](), 8
    while data[:8] == b"\x89PNG\r\n\x1a\n" and at + 12 <= len(data) and parts[-1:] != ["IEND"]:
        size, name = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8].decode("latin-1")
        parts.append(name)
        if name == SIGNED_NOTE:
            words += re.findall(r"[ -~]{6,}", data[at + 8:at + 8 + size].decode("latin-1"))
        at += 12 + size
    whole = parts[-1:] == ["IEND"] and at == len(data)
    return not whole or not DRAWN.issuperset(set(parts) - {SIGNED_NOTE}), "\n".join(words)


KINDS = {
    **AWS_IDS,
    REMARK: re.compile(r"(?i)\(job [a-z0-9]+(?:-[a-z0-9]+)+|\bjob (?:tidewater|toolkit|costs|catalog|console|redshift|s3|ec2)-[a-z0-9]"),
    "the work queue": re.compile(r"(?i)(?<!rankin_)inl[e]t|\bl[l]q\b"),   # a time zone ends that way
    "a private note": re.compile(r"docs/(?:handoff|plans|security)/\w"),
    # The scripts that wipe and update a test computer. The console's releases/no_test_parts.py looks for the same in a release.
    "a script of the test build": re.compile(r"\breleases/[t]ry\b|(?<![\w-])fresh\.sh\b"),
    "a home folder": re.compile(rf"/(?:home|Users)/(?!(?:{MADE_UP})\b)\w|/srv/[p]rojects\b"),
    "a private network address": re.compile(
        r"(?<![\w.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\w|\.\d)"
        r"|\w\.ts\.net\b"),
    "an account number": re.compile(rf"(?<![\w.])(?!(?:{EXAMPLES})\b)[0-9]{{12}}(?!\w|\.\d)"),
    "an email address": re.compile(
        r"[\w.+-]+@(?!example\.(?:com|org|net)\b|tidewater\.tools\b|github\.com\b|(?<=noreply@)anthropic\.com\b)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b"),
}


def own_settings() -> dict[str, tuple[str, ...]]:
    """What the repository says of itself in pyproject.toml, for ROOT as it is now."""
    return _settings_in(ROOT)


@lru_cache(maxsize=8)
def _settings_in(root: Path) -> dict[str, tuple[str, ...]]:
    """notes: more folders and files of working notes. not-a-name: sentences that
    read like a first name; only these, whole, are passed over. jobs: more first words of its jobs' names. addresses: files that must
    hold a repository's address, as the build takes the toolkit from there: its owner is not looked for in them, all else is."""
    try:
        table: object = toml_table(root / "pyproject.toml")
    except FileNotFoundError:
        table = {}
    for key in TABLE:
        table = table.get(key, {}) if isinstance(table, dict) else {}
    if not isinstance(table, dict) or not set(table) <= set(OWN_KEYS) or not all(
            isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in table.values()):
        raise SystemExit(f"private names: [{'.'.join(TABLE)}] in pyproject.toml may hold {', '.join(OWN_KEYS)}, each a list of texts")
    return {key: tuple(table.get(key, ())) for key in OWN_KEYS}


def list_file() -> Path | None:
    """The list kept outside; None when this machine has none, or when the variable is set to nothing."""
    named = os.environ.get("TIDEWATER_PRIVATE_NAMES")
    if named is not None:
        return Path(named) if named else None
    return OUTSIDE if OUTSIDE.is_file() else None


# What may stand between two words of a name but is read as a word itself: a written line break, the letters before a quote, a web tag.
BETWEEN = re.compile(r"""\\+[nrt]|(?<![A-Za-z0-9_])(?:[bfru]|[bf]r|r[bf])(?=["'])|</?[a-z][^<>]{0,300}>|&nbsp;""", re.IGNORECASE)
WALL = "\0"   # stands between pieces of a compiled file that do not follow each other: no name goes across it


def _whole(words: list[str], as_one: bool = True) -> str:
    """A pattern for whole names: anything but a letter, a digit or a WALL between two words, or nothing (as_one), and no letter or
    digit on either side."""
    each = [rf"[^A-Za-z0-9{WALL}]{'*' if as_one else '+'}".join(re.escape(part) for part in word.split()) for word in words]
    return rf"(?<![A-Za-z0-9])(?:{'|'.join(each)})(?![A-Za-z0-9])"


# SHORT and inside_words are word for word the same in scripts/private_names.py of tidewater-console: there it runs with plain python3, without
# the toolkit, so the two can't share one copy. Change both together.
SHORT = 3   # a name of so many letters or fewer is not looked for in the middle of a word


def inside_words(names: Iterable[str]) -> re.Pattern[str] | None:
    """Finds each name inside longer words: a long one anywhere, a short one only as a word of its own or set apart by capitals."""
    ways = list[str]()
    for name in sorted(set(names), key=lambda n: (-len(n), n)):
        any_case = re.escape(name)
        if len(name) > SHORT:
            ways.append(f"(?i:{any_case})")
        elif len(name) == SHORT:
            capital, small = re.escape(name.capitalize()), re.escape(name.lower())
            ways += [f"(?i:(?<![a-z0-9]){any_case}(?![a-z0-9]))", f"(?<![A-Z0-9]){capital}(?![a-z0-9])", f"(?<![A-Za-z0-9]){small}(?=[A-Z])"]
    return re.compile("|".join(ways)) if ways else None


def own_names() -> set[str]:
    """This computer's user and name, and the owner in the repository's address."""
    origin = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, check=False, capture_output=True, text=True).stdout
    owner = re.search(r"[:/]([\w.-]+)/[\w.-]+\s*$", origin)
    own = {Path.home().name, socket.gethostname().split(".")[0], owner[1] if owner else ""} - {"root", "localhost", "user", "ubuntu", "runner"}
    return {word for word in own if len(word) > 2}


def kinds() -> dict[str, list[re.Pattern[str]]]:
    """Every kind with its patterns: KINDS, and where the list is, the names on it and this computer's own."""
    found = {kind: [pattern] for kind, pattern in KINDS.items()}
    if jobs := own_settings()["jobs"]:
        found[REMARK].append(re.compile(rf"(?i)\bjob (?:{'|'.join(map(re.escape, jobs))})-[a-z0-9]"))
    outside = list_file()
    if outside is None:
        return found
    lines = [" ".join(line.split()) for line in outside.read_text(encoding="utf-8").splitlines()]
    as_written = [line[1:].strip() for line in lines if line.startswith("=") and line[1:].strip()]
    others = [line for line in lines if line and not line.startswith("=")]
    found[NAME] = [re.compile(_whole(words, as_one=flags != 0), flags) for words, flags in ((others, re.IGNORECASE), (as_written, 0)) if words]
    longer = inside_words("".join(line.split()) for line in others)
    found[NAME] += [longer] if longer else []
    own = own_names()
    longer = inside_words(own)
    found[OWNER] = [re.compile(_whole(sorted(own)), re.IGNORECASE), *([longer] if longer else [])] if own else []
    return found


def notes() -> tuple[str, ...]:
    """The working notes: NOTES, and the repository's own."""
    return (*NOTES, *own_settings()["notes"])


def public(root: Path | None = None) -> list[Path]:
    """Every file a public copy would hold: what git keeps, and new files it would keep, without the notes."""
    root, left_out = root or ROOT, notes()
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=root, check=True, capture_output=True, text=True)
    return sorted(root / name for name in set(listed.stdout.split("\0")) if name and not name.startswith(left_out) and (root / name).is_file())


def staged_places(root: Path | None = None) -> list[tuple[str, str]]:
    """The same as places, for the versions git add took where the file on disk is another one by now, without the notes."""
    root, left_out = root or ROOT, notes()
    with tempfile.TemporaryDirectory() as tmp:
        versions = staged_versions(root, Path(tmp))
        return places([p for p in versions if not p.relative_to(tmp).as_posix().startswith(left_out)], Path(tmp))


def _words(code: types.CodeType) -> Iterator[str]:
    yield from (code.co_filename, *code.co_names)
    for value in code.co_consts:
        if isinstance(value, types.CodeType):
            yield from _words(value)
        elif isinstance(value, (str, tuple, frozenset)):
            yield from ([value] if isinstance(value, str) else (v for v in value if isinstance(v, str)))


def text_of(path: Path) -> str | None:
    """A file's text; for a compiled file the words in it; None for what is not text."""
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    if path.suffix == ".pyc":
        try:
            return f"\n{WALL}\n".join(_words(marshal.loads(data[16:])))
        except (ValueError, EOFError, TypeError):   # made by another Python: what can be read in it, piece by piece
            return re.sub(r"[^\x20-\x7e\n]+", f"\n{WALL}\n", data.decode("latin-1"))
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def without_owner_line(path: Path, text: str) -> str:
    """The text without the owner's line, where the file may have it. The same line with one word more or less stays, and is searched."""
    licence = ROOT / "LICENSE"
    owner = OWNER_LINE.search(licence.read_text(encoding="utf-8")) if path.name in OWNER_FILES and licence.is_file() else None
    return "\n".join(WALL if line.strip() == owner[0] else line for line in text.split("\n")) if owner else text


def name_lines(text: str, patterns: list[re.Pattern[str]]) -> set[int]:
    """The line where each name in a text starts. Read as it stands, and once more with spaces for BETWEEN, the line ends kept."""
    for words in own_settings()["not-a-name"]:
        text = text.replace(words, WALL * len(words))
    plain = BETWEEN.sub(lambda m: "".join(c if c.isspace() else " " for c in m[0]), text)
    return {len(one[:m.start() + 1].splitlines()) for one in {text, plain} for pattern in patterns for m in pattern.finditer(one)}


def places(files: list[Path], base: Path | None = None) -> list[tuple[str, str]]:
    """Each (kind, place) in the files, without what is LEFT; a place is file:line, or the file's name. Never what stands there."""
    base, looked_for, out = base or ROOT, kinds(), list[tuple[str, str]]()
    not_a_name, addresses = own_settings()["not-a-name"], own_settings()["addresses"]
    for path in files:
        here = list[tuple[str, str]]()
        shown = path.relative_to(base).as_posix() if path.is_relative_to(base) else str(path)
        text = "" if path.as_posix().endswith("/" + OTHERS) else without_owner_line(path, text_of(path) or "")
        lines = [shown if path.is_relative_to(base) else path.name, *text.splitlines()]
        named = name_lines(text, looked_for.get(NAME, []))   # over the whole text: a name may run over two lines
        for n, line in enumerate(lines):
            for words in not_a_name:
                line = line.replace(words, "")
            last = JOB_LAST.search(line) if 0 < n < len(lines) - 1 else None
            two = last[0].rstrip() + " " + lines[n + 1].lstrip(" \t#*/") if last else ""   # a hit counts for the line that "job" ends
            for kind, patterns in looked_for.items():
                if kind == OWNER and shown in addresses:
                    continue
                if n in named if kind == NAME and n else any(pattern.search(line) or (kind == REMARK and pattern.search(two)) for pattern in patterns):
                    where = f"{shown}: the file's name" if n == 0 else shown if path.suffix == ".pyc" else f"{shown}:{n}"
                    here.append((kind, where))
        many = collections.Counter(kind for kind, _ in here)
        out += [(kind, where) for kind, where in here if many[kind] > LEFT.get(("/".join(path.parts[-2:]), kind), 0)]
    return out


def in_folder(base: Path) -> tuple[list[tuple[str, str]], int]:
    """The same for an unpacked package, and how many files were looked at: Tidewater's own (is_ours)."""
    own = [p for p in sorted(base.rglob("*")) if p.is_file() and not p.is_symlink() and is_ours(p.relative_to(base))]
    return places(own, base), len(own)


def in_package(package: Path) -> tuple[list[tuple[str, str]], int]:
    """The same for a .whl or .deb."""
    with tempfile.TemporaryDirectory() as tmp:
        if package.suffix == ".whl":
            with zipfile.ZipFile(package) as wheel:
                wheel.extractall(tmp)
        else:
            subprocess.run(["dpkg-deb", "-R", str(package), tmp], check=True)
        found, own = in_folder(Path(tmp))
        return [(kind, f"{package.name}: {where}") for kind, where in found], own


def is_ours(path: Path) -> bool:
    """Tidewater's own file, not Python's or a library's that is packed beside it."""
    parts = path.parts
    inside = parts[parts.index("site-packages") + 1:] if "site-packages" in parts else parts
    if "site-packages" not in parts and "python" in parts:
        return False
    return parts[0] == "DEBIAN" or any("tidewater" in part or part.startswith("tw-") for part in inside)


def main(argv: list[str]) -> int:
    """Look through the files and packages given, or without any through all that a public copy would hold and what is marked
    for saving. 1 when something is found; the kind and place are printed, never the name itself."""
    count = "--count" in argv
    given = [Path(a).resolve() for a in argv if a != "--count"]
    packages = [p for p in given if p.suffix in (".whl", ".deb")]
    files = [f for p in given if p not in packages for f in ([p] if p.is_file() else sorted(p.rglob("*"))) if f.is_file()]
    files = files if given else public()
    found, looked = places(files), len(files)
    if not given:
        found += [(kind, f"{where}, in the version marked for saving (git add)")
                  for kind, where in staged_places() if (kind, where) not in found]
    for package in packages:
        more, own = in_package(package)
        found, looked = found + more, looked + own
        if not own:
            print(f"private names: {package.name} holds no file of Tidewater's own")
            return 1
    if not looked:
        print("private names: nothing to look at")
        return 1
    for line in ([f"{kind}: {n}" for kind, n in sorted(collections.Counter(kind for kind, _ in found).items())] if count
                 else [f"{kind}: {where}" for kind, where in found]):
        print(line)
    unlisted = list_file() is None
    if unlisted:
        print("private names: names were not looked for, the list kept outside the repository is not on this machine")
    if not found:
        print(f"private names: {'no other private detail' if unlisted else 'clean'} ({looked} files)")
    return 1 if found or (unlisted and packages) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
