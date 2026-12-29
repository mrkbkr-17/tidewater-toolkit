"""The check before each save: private details and secrets in a tool's files.

    python -m tidewater_toolkit.precheck [FOLDER ...]

Looks at every file git would save in each folder (tracked, or new and not ignored), and at the
version git add took where the file was changed since. Skips binary files, says which text files are
too large to search (a problem too), and reports account IDs, email addresses, access key IDs and private network
addresses (the scrub check), and keys, tokens and passwords (the secret check). Lock files are
made by the package manager from public indexes, so only the secret check reads them.
Exit 0 when clean, 1 when something was found. It prints where, never the value found.
"""

from __future__ import annotations

import codecs
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable, Sequence

from . import measure
from .staged import staged_versions
from .testing import scrub_problems, secret_problems

# The last one holds other people's licence texts, with their names and addresses.
SKIP_SCRUB = {"uv.lock", "LICENSE", "NOTICE", "python-library-licences.txt"}
MAX_BYTES = 2_000_000


def files_in(folder: Path) -> list[Path]:
    """Text files git would save in folder; every one under it when it is not in a git working copy. Not those over
    MAX_BYTES: too_large names them."""
    return [p for p in _listed(folder) if _is_text(p)]


def _listed(folder: Path) -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z", "--", "."], cwd=folder,
                             capture_output=True, check=True, timeout=60).stdout.decode()
        names = [n for n in out.split("\0") if n]
        found = [folder / n for n in names]
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        found = [p for p in folder.rglob("*") if p.is_file()
                 and not any(part in (".venv", ".git", "__pycache__", ".pytest_cache") for part in p.parts)]
    return sorted(p for p in found if p.is_file())


def _is_text(p: Path) -> bool:
    try:
        if p.stat().st_size > MAX_BYTES:
            return False
        data = p.read_bytes()
        data.decode("utf-8")
        return b"\0" not in data
    except (OSError, UnicodeDecodeError):
        return False


def too_large(files: Iterable[Path]) -> list[str]:
    """A line for each text file over MAX_BYTES: it is not searched, so it must not pass as clean."""
    most = measure.count(MAX_BYTES, "byte", exact=True)
    return [f"{p.name} is too large to search (over {most})" for p in files if _is_large_text(p)]


def _is_large_text(p: Path) -> bool:
    try:
        if p.stat().st_size <= MAX_BYTES:
            return False
        with p.open("rb") as f:
            start = f.read(MAX_BYTES)
        codecs.getincrementaldecoder("utf-8")().decode(start)   # a letter cut in two at the end is no fault
        return b"\0" not in start
    except (OSError, UnicodeDecodeError):
        return False


def _staged_problems(folder: Path) -> list[str]:
    """Findings in the versions git add took, where the file on disk is another one by now."""
    with tempfile.TemporaryDirectory() as tmp:
        versions = staged_versions(folder, Path(tmp))
        return problems(p for p in versions if _is_text(p)) + too_large(versions)


def problems(files: Iterable[Path]) -> list[str]:
    """Collect private detail and secret findings for the supplied files."""
    files = list(files)
    return scrub_problems([f for f in files if f.name not in SKIP_SCRUB]) + secret_problems(files)


def main(argv: Sequence[str] | None = None) -> int:
    """Scan the named folders or current directory and return 1 for findings, else 0."""
    folders = [Path(a) for a in (sys.argv[1:] if argv is None else argv)] or [Path(".")]
    found: list[str] = []
    count = 0
    for folder in folders:
        listed = _listed(folder.resolve())
        files = [p for p in listed if _is_text(p)]
        count += len(files)
        here = problems(files) + too_large(listed)
        found += here
        found += [f"{line}, in the version marked for saving (git add)"
                  for line in _staged_problems(folder.resolve()) if line not in here]
    for line in found:
        print(f"  {line}")
    print(f"Checked {measure.count(count, 'file')}: " + ("nothing private, no secrets." if not found
                                       else f"{measure.count(len(found), 'problem')} to fix before saving."))
    return 0 if not found else 1


if __name__ == "__main__":
    raise SystemExit(main())
