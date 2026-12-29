"""What a tool's package is freed of before it is packed, and the search of the finished one.

    tw-deb build --tidy ...      the clean-up, then the package
    tw-deb search FILE.deb ...   unpacks each into a temporary folder and searches it; installs nothing

The clean-up works in the package folder only. It takes out the toolkit's helpers for tests, releases and saves, says "the product
owner" where the toolkit's words name a person, and gives Tidewater's own package details a short text instead of a README.

The search says the kind and the place, never what stands there. In Tidewater's own files it looks for all that private_names
knows and for repository addresses; in other people's libraries only for names that are not everyday words and for the home
folder of who built it. In Amazon's descriptions of its services (AMAZON) it looks for that folder alone: they are public, and
among so many words two next to each other can spell a name. No helper may be left, and every module of ours must load.
Without the list of private names no package is called clean.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import re
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

KITS = ("tidewater_toolkit", "tidewater_kit")       # the toolkit, and its aliases under an older name
HELPERS = ("testing", "release", "precheck", "private_names")
SHARED_ABOUT = "The shared toolkit under the Tidewater tools."
INSTALLED = "This copy is part of an installed package.\n"
AMAZON = "botocore/data/"
PERSON = re.compile(r"\((?!the\b)[A-Z][a-z]+, (?=20\d\d-\d\d-\d\d)")      # "(Firstname, 2026-12-15", whoever it is
REPOSITORY = re.compile(r"github\.com[/:][\w.-]+/[\w.-]+", re.I)
LOAD = "import importlib, sys; sys.path.insert(0, sys.argv[1]); [importlib.import_module(m) for m in sys.argv[2:]]"


class TidyError(ValueError):
    """The package is not made, or not called clean. The message says why."""


def site_of(root: Path) -> Path:
    """Where the package keeps its Python modules."""
    found = list(root.glob("opt/tidewater/*/python/lib/python3.*/site-packages"))
    if len(found) != 1:
        raise TidyError("this is not the package of one Tidewater tool")
    return found[0]


def helpers(site: Path) -> list[Path]:
    """The toolkit's helper files, compiled ones too."""
    return [p for kit in KITS for folder in (site / kit, site / kit / "__pycache__") for p in folder.glob("*.py*")
            if p.name.split(".")[0] in HELPERS]


def _python(site: Path, *args: str) -> None:
    """Runs the Python version the package has."""
    version = site.parent.name.removeprefix("python")
    done = subprocess.run(["uv", "run", "--quiet", "--no-project", "--python", version, "python", *args],
                          capture_output=True, text=True, cwd=site)
    if done.returncode:
        raise TidyError(done.stderr.strip()[-600:])


def _code_of(text: str) -> str:
    """What a module does, without its descriptions."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node) is not None:
            node.body = node.body[1:]
    return ast.dump(tree)


def _name_no_person(path: Path) -> None:
    old = path.read_text(encoding="utf-8")
    new = PERSON.sub("(the product owner, ", old)
    if new == old:
        return
    if _code_of(new) != _code_of(old):
        raise TidyError(f"the clean-up would change code in {path.name}")
    path.write_text(new, encoding="utf-8")


def _record_line(site: Path, line: str) -> str:
    """One line of a RECORD for the file as it is now; "" for a file that is gone."""
    path, digest, _size = line.rsplit(",", 2)
    if not (site / path).is_file():
        return ""
    if not digest:
        return line + "\n"
    data = (site / path).read_bytes()
    return f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()},{len(data)}\n"


def _short_details(site: Path, info: Path, about: str) -> None:
    """The package details of one of ours: a short text, no repository address, and a list of the files as they are now."""
    fields = (info / "METADATA").read_text(encoding="utf-8").split("\n\n", 1)[0].splitlines()
    (info / "METADATA").write_text("\n".join(f for f in fields if not REPOSITORY.search(f)) + f"\n\n{about}", encoding="utf-8")
    commands = info / "entry_points.txt"
    if commands.is_file():
        gone = re.compile(rf"\.({'|'.join(HELPERS)}):")
        kept = [x for x in commands.read_text(encoding="utf-8").splitlines(keepends=True) if not gone.search(x)]
        commands.write_text("".join(kept), encoding="utf-8")
    lines = (info / "RECORD").read_text(encoding="utf-8").splitlines()
    (info / "RECORD").write_text("".join(_record_line(site, line) for line in lines), encoding="utf-8")


def clean(root: Path, summary: str) -> None:
    """The clean-up. summary: what the tool is for in one line, from its [tool.tidewater.deb] table."""
    site = site_of(root)
    if any(p.stat().st_nlink > 1 for p in site.rglob("*") if p.is_file()):
        raise TidyError("these files are shared with uv's cache; build with UV_LINK_MODE=copy")
    for path in helpers(site):
        path.unlink()
    for path in [p for kit in KITS for p in (site / kit).rglob("*.py")]:
        _name_no_person(path)
    for kit in KITS:
        if (site / kit).is_dir():
            _python(site, "-m", "compileall", "-q", "-f", "--invalidation-mode", "unchecked-hash", "-s", str(root), "-p", "/", str(site / kit))
    for info in site.glob("tidewater_*.dist-info"):
        about = SHARED_ABOUT if info.name.startswith(KITS) else summary.rstrip(".") + "."
        _short_details(site, info, f"{about} {INSTALLED}")


def _in_libraries(root: Path, site: Path, everyday_out: list[re.Pattern[str]]) -> list[str]:
    """The same for other people's files."""
    from .. import private_names      # here, as in problems: a cleaned package has no such module, and must load all the same

    home, out = re.compile(re.escape(str(Path.home())) + r"\b"), []
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink() and not private_names.is_ours(p.relative_to(root))):
        text, place = path.read_bytes().decode("latin-1"), path.relative_to(root)
        amazon = path.is_relative_to(site) and path.relative_to(site).as_posix().startswith(AMAZON)
        if not amazon and any(p.search(f"{place}\n{text}") for p in everyday_out):
            out.append(f"{private_names.NAME}: {place}")
        if home.search(text):
            out.append(f"a home folder: {place}")
    return out


def problems(root: Path) -> list[str]:
    """What must not be in the unpacked package, as "kind: place"."""
    from .. import private_names

    site, looked_for = site_of(root), private_names.kinds()
    if not looked_for.get(private_names.NAME):
        raise TidyError("no list of private names on this computer, so no package can be called clean")
    out = [f"a helper file: {p.relative_to(root)}" for p in helpers(site)]
    out += [f"{kind}: {place}" for kind, place in private_names.in_folder(root)[0]]
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink() and private_names.is_ours(p.relative_to(root))):
        others = path.as_posix().endswith("/" + private_names.OTHERS)     # other people's licence texts name their own repositories
        if not others and REPOSITORY.search(private_names.text_of(path) or ""):
            out.append(f"a repository address: {path.relative_to(root)}")
    out += _in_libraries(root, site, [p for p in looked_for[private_names.NAME] if p.flags & re.IGNORECASE])     # a "=" name keeps its capitals
    modules = [".".join(p.relative_to(site).with_suffix("").parts).removesuffix(".__init__") for p in sorted(site.glob("tidewater_*/**/*.py"))
               if p.name != "__main__.py"]
    try:
        _python(site, "-I", "-S", "-B", "-c", LOAD, str(site), *modules)
    except TidyError as e:
        out.append(f"a module that does not load: {e}")
    return out


def search(files: Sequence[Path]) -> int:
    """Search finished packages and say each result; 0 when all are clean."""
    bad = False
    for file in files:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "root"
            if subprocess.run(["dpkg-deb", "--raw-extract", str(file), str(root)], check=False).returncode:
                raise TidyError(f"{file.name} could not be unpacked")
            found = problems(root)
        print(f"{file.name}: " + ("clean" if not found else "\n  ".join(["not clean", *found])))
        bad = bad or bool(found)
    return int(bad)
