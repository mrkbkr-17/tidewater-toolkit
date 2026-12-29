"""Offline release checks with a disposable local origin."""

import json
from pathlib import Path
import re
import subprocess
import tomllib

import pytest

from tidewater_toolkit.release import main, _notes


@pytest.mark.parametrize("old,kinds,new", [
    ("0.6.1", ["Fixed"], "0.6.2"),
    ("0.6.1", ["Breaking"], "0.7.0"),
    ("1.2.9", ["Added", "Fixed"], "1.3.0"),
    ("1.2.9", ["Fixed", "Breaking", "Added"], "2.0.0"),
])
def test_bump(old, kinds, new):
    notes = "\n".join(f"### {kind}\n- Example change" for kind in kinds)
    history = "## 0.1.0\n\n### Breaking\n- Earlier change\n"
    result, body, updated = _notes(f"## Unreleased\n{notes}\n{history}", old)
    assert (result, body) == (new, notes)
    assert updated.startswith(f"## Unreleased\n\n## {new} (")
    assert updated.endswith(history)


@pytest.mark.parametrize("body", ["", "### Added", "### Unknown\n- Item", "- Item",
                                  "### Fixed\n- 23 tests", "### Added\n- In" + "let job complete",
                                  "## Unreleased", "### Fixed\n### Added\n- Item"])
def test_bad_notes(body):
    with pytest.raises(ValueError):
        _notes("## Unreleased\n" + body, "1.0.0")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def set_check(body):
    check = Path("scripts/check.sh")
    check.parent.mkdir(exist_ok=True)
    check.write_text(f"#!/usr/bin/env bash\nset -eu\n{body}\n")
    check.chmod(0o755)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    git("init", "--bare", "-q", origin)
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Example Project")
    git("config", "user.email", "example-project" + "@users.noreply.github.com")
    git("remote", "add", "origin", origin)
    Path("pyproject.toml").write_text('[project]\nname = "example-project"\nversion = "0.1.0"\n')
    Path("CHANGELOG.md").write_text("## Unreleased\n### Fixed\n- Lists empty folders.\n")
    Path("uv.lock").write_text('[[package]]\nname = "example-project"\nversion = "0.1.0"\n')
    package = Path("src/example_project")
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('__version__ = "0.1.0"\n')
    set_check("exit 0")
    git("add", ".")
    git("commit", "-qm", "Initial")
    return origin


def test_preview_and_cut(repo, capsys):
    for command in ("plan", "cut"):
        main([command])
        output = capsys.readouterr().out
        assert "v0.1.1" in output and "Lists empty folders" in output
        assert not git("status", "--porcelain") and not git("tag") and not git("ls-remote", "origin")
    main(["cut", "--apply"])
    assert not git("status", "--porcelain")
    assert git("-C", repo, "rev-parse", "refs/heads/main") == git("rev-parse", "HEAD")
    assert git("-C", repo, "rev-parse", "refs/heads/release/0.1.1") == git("rev-parse", "HEAD")
    assert not git("tag") and not git("ls-remote", "--tags", "origin")
    assert tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"] == "0.1.1"
    assert "0.1.1" in Path("uv.lock").read_text()
    assert "0.1.1" in Path("src/example_project/__init__.py").read_text()
    assert "## Unreleased\n\n## 0.1.1 (" in Path("CHANGELOG.md").read_text()
    with pytest.raises(SystemExit):
        main(["cut", "--apply"])


def test_says_how_to_tag_that_commit(repo, capsys):
    """The commands it prints tag the release commit, also after other saves to main."""
    main(["cut", "--apply"])
    commit = git("rev-parse", "HEAD")
    output = capsys.readouterr().out
    assert "No tag was made" in output and "run on release/0.1.1 is green on every system" in output
    git("commit", "-q", "--allow-empty", "-m", "Later")
    commands = re.findall(r"^  (git .+)$", output, re.M)
    assert len(commands) == 2
    for command in commands:
        subprocess.run(command.split(), check=True)
    assert git("-C", repo, "rev-parse", "v0.1.1^{}") == commit != git("rev-parse", "HEAD")


@pytest.mark.parametrize("ref", ["refs/heads/release/0.1.1", "refs/tags/v0.1.1"])
def test_version_already_on_origin(repo, ref, capsys):
    git("push", "-q", "origin", f"HEAD:{ref}")
    before = git("rev-parse", "HEAD")
    with pytest.raises(SystemExit):
        main(["cut", "--apply"])
    assert "already exists on origin" in capsys.readouterr().err
    assert git("rev-parse", "HEAD") == before and not git("status", "--porcelain")


def test_push_that_fails(repo, capsys):
    """Neither branch moves when one is refused; the commit stays, and the printed push works later."""
    hook = repo / "hooks/update"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text('#!/bin/sh\ncase "$1" in refs/heads/release/*) exit 1;; esac\n')
    hook.chmod(0o755)
    message = " ".join(refused(capsys).split())
    assert "the push failed" in message and not git("ls-remote", "origin")
    assert git("log", "-1", "--format=%s") == "Release v0.1.1"
    hook.unlink()
    subprocess.run(message.split("To try again: ")[1].split(), check=True)
    heads = git("ls-remote", "--heads", "origin").splitlines()
    assert [h.split() for h in heads] == [[git("rev-parse", "HEAD"), f"refs/heads/{b}"] for b in ("main", "release/0.1.1")]


@pytest.mark.parametrize("reason", ["dirty", "tag", "detached"])
def test_refuse_before_edit(repo, reason):
    if reason == "dirty":
        Path("extra").touch()
    elif reason == "tag":
        git("tag", "v0.1.1")
    else:
        git("checkout", "-q", "--detach")
    with pytest.raises(SystemExit):
        main(["cut", "--apply"])
    assert not git("diff", "HEAD") and not git("ls-remote", "origin")


def save_check(body):
    set_check(body)
    git("commit", "-qam", "Check")
    return git("rev-parse", "HEAD")


def refused(capsys):
    capsys.readouterr()
    with pytest.raises(SystemExit) as error:
        main(["cut", "--apply"])
    assert error.value.code == 2
    assert not git("tag") and not git("ls-remote", "--tags", "origin")
    return capsys.readouterr().err


def test_check_runs_on_the_release_commit(repo, tmp_path, monkeypatch):
    """The full check sees the bumped version, committed, with nothing tagged yet and no part of it skipped."""
    monkeypatch.setenv("TIDEWATER_CHECK_E2E", "off")
    seen = tmp_path / "seen"
    save_check(f'git rev-parse HEAD > "{seen}"\ngit show HEAD:pyproject.toml >> "{seen}"\n'
               f'echo "tags=[$(git tag)] skip=[${{TIDEWATER_CHECK_E2E:-}}]" >> "{seen}"')
    main(["cut", "--apply"])
    text = seen.read_text()
    assert text.splitlines()[0] == git("-C", repo, "rev-parse", "refs/heads/release/0.1.1") == git("-C", repo, "rev-parse", "refs/heads/main")
    assert 'version = "0.1.1"' in text and "tags=[] skip=[]" in text


def test_check_that_only_the_bump_breaks(repo, capsys):
    """Console v0.2.0: the check passed before the bump, and a test that named the old version failed after it."""
    before = save_check("grep -q 0.1.0 pyproject.toml")
    subprocess.run(["scripts/check.sh"], check=True)
    message = refused(capsys)
    assert "failed on the release commit" in message and "taken back" in message
    assert git("rev-parse", "HEAD") == before and not git("status", "--porcelain")
    save_check("exit 0")
    main(["cut", "--apply"])
    assert git("ls-remote", "origin", "refs/heads/release/0.1.1")


def test_check_does_not_read_an_old_saved_copy(repo):
    """Python's saved copy of the old version file is gone before the check: it could pass for the new one."""
    saved = Path("src/example_project/__pycache__/__init__.cpython-313.pyc")
    Path(".gitignore").write_text("__pycache__/\n")
    git("add", ".gitignore")
    save_check(f"test ! -e {saved}")
    saved.parent.mkdir()
    saved.write_bytes(b"old")
    main(["cut", "--apply"])
    assert git("ls-remote", "origin", "refs/heads/release/0.1.1")


@pytest.mark.parametrize("problem", ["missing", "not executable", "not saved"])
def test_no_check_no_release(repo, problem, capsys):
    if problem == "missing":
        git("rm", "-q", "scripts/check.sh")
    elif problem == "not executable":
        Path("scripts/check.sh").chmod(0o644)
    else:
        git("rm", "-q", "--cached", "scripts/check.sh")
        Path(".gitignore").write_text("scripts/\n")
        git("add", ".gitignore")
    git("commit", "-qam", "No check")
    before = git("rev-parse", "HEAD")
    refused(capsys)
    assert git("rev-parse", "HEAD") == before and not git("status", "--porcelain")


def test_check_that_changes_files(repo, capsys):
    before = save_check("touch left-over")
    assert "files changed" in refused(capsys)
    assert git("rev-parse", "HEAD") == before and git("status", "--porcelain") == "?? left-over"


@pytest.mark.parametrize("end", ["exit 0", "exit 1"])
def test_edits_to_a_release_file_during_the_check_are_kept(repo, end, capsys):
    before = save_check(f"echo '- My edit.' >> CHANGELOG.md\nrm uv.lock\n{end}")
    message = " ".join(refused(capsys).split())
    assert "taken back" in message and "left as they are, with the new version in them: CHANGELOG.md." in message
    assert git("rev-parse", "HEAD") == before and git("status", "--porcelain") == "M CHANGELOG.md"      # git() strips the first space
    assert Path("CHANGELOG.md").read_text().endswith("- My edit.\n")
    assert not git("diff", "--cached") and "0.1.0" in Path("uv.lock").read_text() and "0.1.0" in Path("pyproject.toml").read_text()


def test_branch_that_moves_during_the_check(repo, capsys):
    save_check("git commit -q --allow-empty -m Other")
    message = refused(capsys)
    assert "branch moved" in message and "left for you" in message
    assert git("log", "-2", "--format=%s").splitlines() == ["Other", "Release v0.1.1"]


@pytest.mark.parametrize("when", ["before", "during"])
def test_origin_that_moved_on(repo, tmp_path, when, capsys):
    before = git("rev-parse", "HEAD")
    git("push", "-q", "origin", "main")
    other = tmp_path / "other"
    git("clone", "-q", "-b", "main", repo, other)
    save = f'git -C "{other}" -c user.name=E -c user.email=e@localhost commit -q --allow-empty -m Other; git -C "{other}" push -q'
    if when == "before":
        subprocess.run(save, shell=True, check=True)
    else:
        before = save_check(save)
    assert ("origin has commits" if when == "before" else "origin moved on") in refused(capsys)
    assert git("rev-parse", "HEAD") == before and not git("status", "--porcelain")


def test_commit_hook_that_refuses(repo, capsys):
    hook = Path(".git/hooks/pre-commit")
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    before = git("rev-parse", "HEAD")
    assert "git commit failed" in refused(capsys)
    assert git("rev-parse", "HEAD") == before and not git("status", "--porcelain")


def test_check_stopped_by_hand(repo, monkeypatch, capsys):
    before = git("rev-parse", "HEAD")

    def stop(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr("tidewater_toolkit.release._checked", stop)
    assert "stopped. Nothing was tagged" in refused(capsys)
    assert git("rev-parse", "HEAD") == before and not git("status", "--porcelain")


@pytest.fixture
def flat(repo):
    """The console's layout: the package beside pyproject.toml, not under src/."""
    package = Path("example_project")
    Path("src/example_project/__init__.py").rename(Path("src/example_project/other.py"))
    package.mkdir()
    (package / "__init__.py").write_text('"""Example."""\n\n__version__ = "0.1.0"\n')
    git("add", "-A")
    git("commit", "-qm", "Flat layout")
    return repo


def test_cut_sets_version_outside_src(flat, capsys):
    main(["cut"])
    assert "example_project/__init__.py" in capsys.readouterr().out
    assert '"0.1.0"' in Path("example_project/__init__.py").read_text()
    main(["cut", "--apply"])
    assert Path("example_project/__init__.py").read_text() == '"""Example."""\n\n__version__ = "0.1.1"\n'
    assert not git("status", "--porcelain")
    assert "example_project/__init__.py" in git("show", "--name-only", "--format=", "HEAD")
    main(["notes", "v0.1.1"])
    assert capsys.readouterr().out.strip().endswith("- Lists empty folders.")


def test_package_without_version_is_left(flat):
    Path("example_project/__init__.py").write_text('"""No version here."""\n')
    git("commit", "-qam", "No version")
    main(["cut", "--apply"])
    assert Path("example_project/__init__.py").read_text() == '"""No version here."""\n'


def test_notes_after_cut(repo, capsys):
    main(["cut", "--apply"])
    capsys.readouterr()
    main(["notes", "v0.1.1"])
    assert capsys.readouterr().out == "### Fixed\n- Lists empty folders.\n"


@pytest.mark.parametrize("problem", ["tag", "package", "missing", "empty"])
def test_notes_refused(repo, problem, capsys):
    main(["cut", "--apply"])
    tag = "v0.1.1"
    log = Path("CHANGELOG.md")
    if problem == "tag":
        tag = "v0.1.0"
    elif problem == "package":
        Path("src/example_project/__init__.py").write_text('__version__ = "0.1.0"\n')
    elif problem == "missing":
        log.write_text(log.read_text().replace("## 0.1.1", "## 0.1.2"))
    else:
        log.write_text(re.sub(r"(## 0\.1\.1 \(.*\))[\s\S]*", r"\1\n", log.read_text()))
    capsys.readouterr()
    with pytest.raises(SystemExit) as error:
        main(["notes", tag])
    assert error.value.code == 2 and not capsys.readouterr().out


def test_ci_runs_on_release_branches():
    """A release commit gets its own full run, which no later save cancels; its tag waits for it."""
    text = (Path(__file__).parent.parent / ".github/workflows/ci.yml").read_text()
    assert "    branches: ['release/**']\n" in text and "    - cron: " in text and "  workflow_dispatch:\n" in text
    assert "  group: ci-${{ github.ref }}\n" in text
    assert ("  cancel-in-progress: ${{ github.ref != 'refs/heads/main' && "
            "!startsWith(github.ref, 'refs/heads/release/') }}\n") in text


def test_release_workflow():
    """The workflow that attaches the wheel: run on a version tag, checked first, the wheel and its sha256 attached."""
    text = (Path(__file__).parent.parent / ".github/workflows/release.yml").read_text()
    assert 'tags: ["v*"]' in text and "contents: write" in text and "persist-credentials: false" in text
    steps = [text.index(s) for s in ("tw-release notes \"$GITHUB_REF_NAME\" > notes.md", "scripts/check.sh",
                                     "uv build --wheel", "sha256sum *.whl", "gh release create")]
    assert steps == sorted(steps)
    assert "dist/*.whl dist/*.whl.sha256 --verify-tag" in text and "--notes-file notes.md" in text
    assert "upload \"$GITHUB_REF_NAME\" dist/*.whl dist/*.whl.sha256 --clobber" in text
    for line in text.splitlines():
        if "uses:" in line:
            assert re.search(r"@[0-9a-f]{40} # v", line), line


@pytest.fixture
def candidate():
    return {
        "contract": "v1",
        "parts": {"tidewater-console": "1.0.0", "tidewater-toolkit": "0.6.0", "example": "0.2.1"},
        "requires": {"tidewater-console": {"contracts": ["v1", "v2"]},
                     "example": {"contract": "v1", "toolkit": ">=0.6,<0.7"}},
    }


@pytest.mark.parametrize("problem", [None, "upper", "lower", "plugin", "console", "missing", "range", "version"])
def test_check_set(tmp_path, candidate, problem):
    needs = candidate["requires"]
    if problem in ("upper", "lower", "version"):
        candidate["parts"]["tidewater-toolkit"] = dict(upper="0.7.0", lower="0.5.9", version="0.6")[problem]
    elif problem == "plugin":
        needs["example"]["contract"] = "v2"
    elif problem == "console":
        needs["tidewater-console"]["contracts"] = ["v2"]
    elif problem == "missing":
        del needs["example"]
    elif problem == "range":
        needs["example"]["toolkit"] = ">=0.6,unknown"
    path = tmp_path / "set.json"
    path.write_text(json.dumps(candidate))
    args = ["check-set", str(path)]
    if problem:
        with pytest.raises(SystemExit) as error:
            main(args)
        assert error.value.code == 2
    else:
        main(args)
