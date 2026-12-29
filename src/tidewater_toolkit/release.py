"""Preview and cut a Python release, or check a candidate set offline."""

import argparse
from datetime import date
import json
import operator
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib

CHECK = Path("scripts/check.sh")


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", value):
        raise ValueError("expected a version like 1.2.3")
    return tuple(map(int, value.split(".")))


def _notes(log, current):
    headings = list(re.finditer(r"^##[ \t]+(.+)$", log, re.M))
    if not headings or headings[0][1].strip() not in ("Unreleased", "[Unreleased]"):
        raise ValueError("start the changelog with ## Unreleased")
    if any(h[1].strip(" []") == "Unreleased" for h in headings[1:]):
        raise ValueError("duplicate Unreleased section")
    start = headings[0].end()
    end = headings[1].start() if len(headings) > 1 else len(log)
    notes = log[start:end].strip()
    kinds = set()
    has_entry = False
    for line in notes.splitlines():
        if not line.strip():
            continue
        if line.startswith("### "):
            section = line[4:].strip()
            if section not in ("Breaking", "Added", "Fixed"):
                raise ValueError("use ### Breaking, Added or Fixed")
            if kinds and not has_entry:
                raise ValueError("empty change section")
            kinds.add(section)
            has_entry = False
            continue
        if kinds and re.match(r"^[-*] +\S", line):
            has_entry = True
        elif not has_entry or not line.startswith("  "):
            raise ValueError("use a heading and a bullet for each change")
        if re.search(r"\b(?:\w\wlet job|\d+ (?:tests?|passed)|tests?:? \d+)\b", line, re.I):
            raise ValueError("leave job and test details out of the changelog")
    if not has_entry:
        raise ValueError("add a user-facing bullet under each heading")
    major, minor, patch = _version(current)
    if "Breaking" in kinds and major:
        new = f"{major + 1}.0.0"
    elif kinds & {"Breaking", "Added"}:
        new = f"{major}.{minor + 1}.0"
    else:
        new = f"{major}.{minor}.{patch + 1}"
    if re.search(rf"^## \[?{re.escape(new)}(?:\]|\s|$)", log, re.M):
        raise ValueError("version already in changelog")
    updated = f"{log[:start]}\n\n## {new} ({date.today()})\n\n{notes}\n"
    return new, notes, updated + ("\n" + log[end:] if end < len(log) else "")


def _replace(text, prefix, old, new):
    pattern = rf"""(?m)^({prefix}[ \t]*=[ \t]*["']){re.escape(old)}(["'])"""
    updated, count = re.subn(pattern, rf"\g<1>{new}\2", text)
    if count != 1:
        raise ValueError("expected one matching version assignment")
    return updated


def _inits(name):
    """The package files that hold a version: under src/, or beside pyproject.toml (the console's layout)."""
    package = name.replace("-", "_")
    found = []
    for init in (Path("src", package, "__init__.py"), Path(package, "__init__.py")):
        if init.exists() and re.search(r"(?m)^__version__\s*=\s*['\"]", init.read_text()):
            found.append(init)
    return found


def _tag_notes(tag):
    """The notes of a release already cut, after checking that every file holding the version says the tag's."""
    meta = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    name, version = meta["name"], meta["version"]
    if tag != "v" + version:
        raise ValueError(f"tag {tag} does not match version {version} in pyproject.toml")
    for init in _inits(name):
        if not re.search(rf"""(?m)^__version__\s*=\s*["']{re.escape(version)}["']""", init.read_text()):
            raise ValueError(f"{init} does not say version {version}")
    log = Path("CHANGELOG.md").read_text()
    headings = list(re.finditer(r"^##[ \t]+(.+)$", log, re.M))
    for i, heading in enumerate(headings):
        if re.fullmatch(rf"\[?{re.escape(version)}\]?(?:\s.*)?", heading[1].strip()):
            end = headings[i + 1].start() if i + 1 < len(headings) else len(log)
            notes = log[heading.end():end].strip()
            if notes:
                return notes
            break
    raise ValueError(f"no notes for {version} in CHANGELOG.md")


def _changes():
    project = Path("pyproject.toml")
    log = Path("CHANGELOG.md")
    text = project.read_text()
    meta = tomllib.loads(text)["project"]
    name, old = meta["name"], meta["version"]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name):
        raise ValueError("invalid project name")
    new, notes, updated = _notes(log.read_text(), old)
    parts = re.split(r"(?m)^(?=\[)", text)
    for i, part in enumerate(parts):
        if part.startswith("[project]"):
            parts[i] = _replace(part, "version", old, new)
    result = "".join(parts)
    if tomllib.loads(result)["project"]["version"] != new:
        raise ValueError("cannot locate project version")
    edits = {project: result, log: updated}
    for init in _inits(name):
        edits[init] = _replace(init.read_text(), "__version__", old, new)
    lock = Path("uv.lock")
    if lock.exists():
        prefix = rf"""name = "{re.escape(name)}"\nversion"""
        edits[lock] = _replace(lock.read_text(), prefix, old, new)
    return name, old, new, notes, edits


def _git(*args):
    run = subprocess.run(["git", *args], text=True, capture_output=True)
    if run.returncode:
        raise ValueError(f"git {args[0]} failed. Check local state before retrying.")
    return run.stdout.strip()


def _check_env():
    """The check's environment: nothing that skips a part of it, and not this tool's own Python (uvx puts it first)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("TIDEWATER_CHECK_") and k != "VIRTUAL_ENV"}
    if sys.prefix != sys.base_prefix:
        own = str(Path(sys.prefix, "bin"))
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if p != own)
    return env


def _behind(branch):
    """Whether origin's branch holds commits this one does not, so the push would be refused."""
    tip = _git("ls-remote", "origin", branch).split()
    if not tip:
        return False
    return subprocess.run(["git", "merge-base", "--is-ancestor", tip[0], "HEAD"], capture_output=True).returncode != 0


def _write(edits):
    """Write the release files. Python could take its saved copy of an old one for the new (same size, same second)."""
    for path, content in edits.items():
        path.write_text(content)
        for saved in path.parent.glob(f"__pycache__/{path.stem}.*.pyc"):
            saved.unlink()


def _checked(branch, commit):
    """Run the full check on the release commit; refuse unless it passed and the commit is still what is here."""
    print(f"Running {CHECK} on the release commit {commit[:7]}", flush=True)
    run = subprocess.run([str(CHECK.absolute())], stdin=subprocess.DEVNULL, env=_check_env())
    if run.returncode:
        raise ValueError(f"{CHECK} failed on the release commit")
    if _git("symbolic-ref", "HEAD") != branch or _git("rev-parse", "HEAD") != commit:
        raise ValueError("the branch moved while the check ran")
    if _git("status", "--porcelain"):
        raise ValueError("files changed while the check ran, so it did not check the release commit")
    if _behind(branch):
        raise ValueError("origin moved on while the check ran. Pull, then cut again")


def _take_back(branch, before, commit, edits):
    """Undo a release commit that was not pushed. Touches only the release files, and nothing if the branch moved. A release
    file that was edited since is left as it is: its edits are nowhere else."""
    if _git("symbolic-ref", "HEAD") != branch or _git("rev-parse", "HEAD") not in (before, commit):
        return "The branch moved, so the release commit was left for you to look at."
    # Before the commit there was no check to wait for; a file may be half written then, and that is not an edit.
    edited = [path for path, content in edits.items() if commit != before and _edited(path, content)]
    ours = [path for path in edits if path not in edited]
    _git("reset", "-q", "--soft", before)
    if ours:
        _git("checkout", "-q", before, "--", *map(str, ours))
        _write({path: path.read_text() for path in ours})
    if not edited:
        return "The release commit was taken back."
    _git("reset", "-q", before, "--", *map(str, edited))
    return (f"The release commit was taken back. Edited meanwhile, so left as they are, with the new version in them: "
            f"{', '.join(map(str, edited))}.")


def _edited(path, content):
    """Whether a release file holds something else than the release wrote. One that is gone has no edits to lose."""
    try:
        return path.read_text() != content
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError):
        return True


def _release(apply):
    name, old, new, notes, edits = _changes()
    tag, release = "v" + new, "release/" + new
    print(f"{name} {old} -> {new}\n\n{notes}\n")
    print("Commit", ", ".join(map(str, edits)))
    print(f"Run {CHECK} on the release commit. Only if it passes,")
    print(f"push that commit to {release} and to this branch on origin, together, without a tag.")
    print(f"The tag {tag} goes on that commit later, once GitHub's run on {release} is green on every system.")
    if not apply:
        print("Dry run. No changes.")
        return
    if _git("rev-parse", "--show-prefix") or _git("status", "--porcelain"):
        raise ValueError("run from a clean repository root")
    branch = _git("symbolic-ref", "HEAD")
    if _git("tag", "--list", tag):
        raise ValueError(f"{tag} already exists")
    _git("remote", "get-url", "origin")
    for path in edits:
        if path.resolve() != path.absolute():
            raise ValueError("release files cannot be links")
        _git("ls-files", "--error-unmatch", "--", str(path))
    if not CHECK.is_file() or not os.access(CHECK, os.X_OK):
        raise ValueError(f"no {CHECK} to run, so nothing can be released")
    _git("ls-files", "--error-unmatch", "--", str(CHECK))
    if _git("ls-remote", "origin", f"refs/tags/{tag}"):
        raise ValueError(f"{tag} already exists on origin")
    if _git("ls-remote", "origin", f"refs/heads/{release}"):
        raise ValueError(f"{release} already exists on origin")
    if _behind(branch):
        raise ValueError("origin has commits that are not here. Pull, then cut again")
    before = commit = _git("rev-parse", "HEAD")
    try:
        _write(edits)
        _git("commit", "-m", f"Release {tag}", "--", *map(str, edits))
        commit = _git("rev-parse", "HEAD")
        _checked(branch, commit)
    except (OSError, ValueError, KeyboardInterrupt) as error:
        left = _take_back(branch, before, commit, edits)
        raise ValueError(f"{str(error) or 'stopped'}. Nothing was tagged or pushed. {left}") from error
    # Pushed by its id: exactly the commit that was checked, whatever the branch does meanwhile.
    refs = [f"{commit}:{branch}", f"{commit}:refs/heads/{release}"]
    try:
        _git("push", "--atomic", "origin", *refs)
    except ValueError as error:
        raise ValueError(f"the push failed. The checked release commit {commit[:7]} is still here, with no tag. "
                         f"To try again: git push --atomic origin {' '.join(refs)}") from error
    print(f"Pushed release commit {commit} to {release} and {branch.removeprefix('refs/heads/')}. No tag was made.")
    print(f"Wait until GitHub's run on {release} is green on every system. Then tag that commit:")
    print(f"  git tag {tag} {commit}")
    print(f"  git push origin refs/tags/{tag}")


_OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
        ">=": operator.ge, "==": operator.eq, "!=": operator.ne}


def _check_range(name, spec, version):
    for clause in spec.split(","):
        match = re.fullmatch(r"\s*(<=|>=|==|!=|<|>)\s*([0-9.]+)\s*", clause)
        if not match:
            raise ValueError(f"{name}: invalid toolkit range")
        op, bound = match.groups()
        limit = _version(bound + ".0" * (2 - bound.count(".")))
        if not _OPS[op](version, limit):
            raise ValueError(f"{name} needs toolkit {spec}")


def check_set(candidate):
    """Check the selected versions against local compatibility declarations."""
    parts = candidate["parts"]
    requires = candidate["requires"]
    console, kit = "tidewater-console", "tidewater-toolkit"
    for value in parts.values():
        _version(value)
    version = _version(parts[kit])
    contract = candidate["contract"]
    contracts = requires[console]["contracts"]
    if not re.fullmatch(r"v[1-9][0-9]*", contract) or not isinstance(contracts, list) or contract not in contracts:
        raise ValueError("console does not support the selected contract")
    if console not in parts:
        raise ValueError("missing console")
    for name in parts:
        if name == kit:
            continue
        needs = requires[name]
        if name != console and needs["contract"] != contract:
            raise ValueError(f"{name}: incompatible contract")
        if name != console or "toolkit" in needs:
            _check_range(name, needs["toolkit"], version)


def main(argv=None):
    """Run the release CLI. Only cut --apply writes files or contacts origin."""
    parser = argparse.ArgumentParser(prog="tw-release")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="preview notes, version and tag")
    cut = commands.add_parser("cut", help="preview or apply a release")
    cut.add_argument("--apply", action="store_true", help="commit, check and push to release/X.Y.Z and this branch, without a tag")
    commands.add_parser("check-set", help="check compatibility offline").add_argument("file", type=Path)
    commands.add_parser("notes", help="print a cut release's notes; refuse a tag that does not match the version"
                        ).add_argument("tag")
    args = parser.parse_args(argv)
    try:
        if args.command == "check-set":
            check_set(json.loads(args.file.read_text()))
            print("Compatible release set")
        elif args.command == "notes":
            print(_tag_notes(args.tag))
        else:
            _release(args.command == "cut" and args.apply)
    except (KeyError, TypeError, AttributeError) as error:
        parser.error(f"missing or malformed release metadata ({error})")
    except (OSError, ValueError) as error:
        parser.error(str(error))
