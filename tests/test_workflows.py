"""GitHub skips a push only when nothing but the working notes changed."""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
NOTES = {"docs/status.md", "docs/decisions.md", "docs/handoff/**"}


def ignored(text):
    """The entries of each paths-ignore in a workflow; any other path filter, or one this cannot read, is refused."""
    text = re.sub(r"(?m)(^|[ \t])#.*$", "", text)
    lists = re.findall(r"(?m)^ +paths-ignore: \[([^\[\]\n]*)\][ \t]*$", text)
    assert len(lists) == len(re.findall(r"\bpaths\b", text)), "write path filters as paths-ignore: [a, b] on one line"
    return [[entry.strip().strip("'\"") for entry in found.split(",")] for found in lists]


def test_only_the_notes_are_skipped():
    files = sorted(p for p in WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))
    assert {"ci.yml", "release.yml"} <= {p.name for p in files}
    for path in files:
        for entries in ignored(path.read_text(encoding="utf-8")):
            assert set(entries) <= NOTES, f"{path.name} skips more than the notes: {sorted(set(entries) - NOTES)}"


def test_ci_skips_the_notes_and_never_runs_on_a_pull_request():
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    [found] = ignored(text)
    assert sorted(found) == sorted(NOTES) and "pull_request" not in text       # GitHub charges for each minute


def test_a_release_is_never_skipped():
    assert ignored((WORKFLOWS / "release.yml").read_text(encoding="utf-8")) == []


def test_github_runs_the_full_check_and_the_save_hook_the_quick_one():
    for name in ("ci.yml", "release.yml"):
        assert re.findall(r"(?m)^ +run: scripts/check\.sh.*$", (WORKFLOWS / name).read_text(encoding="utf-8")) == [
            "        run: scripts/check.sh"]
    hook = (WORKFLOWS.parents[1] / "hooks" / "pre-commit").read_text(encoding="utf-8")
    assert hook.rstrip().endswith('scripts/check.sh" --quick')


@pytest.mark.parametrize("text", [
    "on:\n  push:\n    paths: [src/**]\n",
    "on:\n  push:\n    paths-ignore:\n      - docs/**\n",
    "on:\n  push:\n    'paths-ignore': [docs/**]\n",
    "on: {push: {paths-ignore: [docs/**]}}\n",
])
def test_other_ways_to_write_a_filter_are_refused(text):
    with pytest.raises(AssertionError):
        ignored(text)
