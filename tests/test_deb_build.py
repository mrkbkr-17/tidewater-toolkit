"""The Debian kit's refusals and its build steps, offline. The programs a real build runs (uv, nfpm, lintian) are
stand-ins written here: they fetch nothing, and they note how they were called and what they were given, so the
tests can read what a package would have held. tests/test_deb.py has the layout and the install scripts."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from tidewater_toolkit import deb

PROJECT = """[project]
name = "tidewater-demo"
version = "1.2.3"
description = "Shows how a tool is packaged"
license = "Apache-2.0"

[project.scripts]
tw-demo = "tidewater_demo.cli:main"
"""
TABLE = """
[tool.tidewater.deb]
summary = "Made-up tool"
maintainer = "Example Packager <packages@example.com>"
serve = ["tw-demo", "serve"]
"""
WHEN = 1_700_000_000

# Stands in for uv: each step leaves what the real one would, plus the things the kit must take out again.
FAKE_UV = r'''
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
step = " ".join(args[:2]) if args[0] in ("python", "pip") else args[0]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps([step, *args]) + "\n")
if os.environ.get("FAKE_FAIL") == step:
    print("some output")
    print(f"the stand-in {step} failed", file=sys.stderr)
    sys.exit(3)


def put(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


if step == "python install":
    home = Path(args[args.index("--install-dir") + 1]) / args[-1]
    lib = home / "lib/python3.13"
    for name in ("bin/python3.13", "bin/pip3", "bin/idle3", "include/Python.h", "share/man/python.1",
                 "lib/python3.13/os.py", "lib/python3.13/turtle.py", "lib/python3.13/test/test_os.py",
                 "lib/python3.13/idlelib/idle.py", "lib/python3.13/site-packages/pip/__init__.py",
                 "lib/python3.13/EXTERNALLY-MANAGED", "lib/python3.13/lib-dynload/_tkinter.so",
                 "lib/python3.13/lib-dynload/_dbm.cpython-313-x86_64-linux-gnu.so", "lib/python3.13/lib-dynload/_made_up.so"):
        put(home / name)
    (home / "lib/libpython3.13.so").symlink_to("libpython3.13.so.1.0")
    (home / "bin/python3").symlink_to("python3.13")
    put(lib / "_sysconfigdata__linux_.py", f"prefix = '{home}'\n")
elif step == "export":
    print(Path("export.txt").read_text(), end="")
elif step == "build":
    put(Path(args[args.index("--out-dir") + 1]) / "tidewater_demo-1.2.3-py3-none-any.whl")
elif step == "pip install":
    site = Path(args[args.index("--target") + 1])
    if "-r" in args:
        put(site / "boto3/__init__.py")
    else:
        info = site / "tidewater_demo-1.2.3.dist-info"
        put(site / "tidewater_demo/cli.py")
        put(site / "bin/tw-demo")
        put(site / ".lock")
        put(info / "direct_url.json", "{}")
        put(info / "uv_cache.json", "{}")
        put(info / "RECORD", "tidewater_demo/cli.py,sha256=aa,0\nbin/tw-demo,,\n"
                             "tidewater_demo-1.2.3.dist-info/direct_url.json,,\n"
                             "tidewater_demo-1.2.3.dist-info/RECORD,,\n")
'''

# Stands in for nfpm: the "package" it writes is a list of what it was given, as it stood at that moment.
FAKE_NFPM = r'''
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
config = Path(args[args.index("--config") + 1]).read_text()
if os.environ.get("FAKE_FAIL") == "nfpm":
    sys.exit("the stand-in nfpm failed")


def named(key):
    return json.loads(next(line for line in config.splitlines() if line.strip().startswith(key + ": ")).split(": ", 1)[1])


root = Path(named("- src"))
held = {}
for path in [root, *sorted(root.rglob("*"))]:
    s = path.lstat()
    link = path.is_symlink()
    text = None
    if not link and path.is_file():
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            pass
    held[path.relative_to(root).as_posix()] = {"mode": oct(s.st_mode & 0o777), "time": int(s.st_mtime),
                                               "link": os.readlink(path) if link else None, "text": text,
                                               "folder": path.is_dir() and not link}
scripts = {key: Path(named(key)).read_text() for key in ("postinstall", "preremove", "postremove")}
Path(args[args.index("--target") + 1]).write_text(json.dumps(
    {"held": held, "scripts": scripts, "config": config, "when": os.environ.get("SOURCE_DATE_EPOCH"),
     "args": args}))
'''


def program(folder: Path, name: str, body: str) -> Path:
    path = folder / name
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)
    return path


class Programs(type(Path())):
    """The folder of stand-in programs, which also knows how they were called."""

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in Path(os.environ["FAKE_LOG"]).read_text().splitlines()]


@pytest.fixture
def folder(tmp_path):
    here = tmp_path / "tool"
    here.mkdir()
    (here / "pyproject.toml").write_text(PROJECT + TABLE)
    (here / "uv.lock").write_text("version = 1\n")
    (here / "export.txt").write_text(
        "# made by uv\nboto3==1.2 \\\n    --hash=sha256:aa\nkit @ git+https://example.com/kit.git@abc\n")
    return here


@pytest.fixture
def programs(tmp_path, monkeypatch):
    """A folder of stand-in programs, first on the PATH; calls() gives how uv was called, in order."""
    bin_ = Programs(tmp_path / "programs")
    bin_.mkdir()
    program(bin_, "uv", FAKE_UV)
    program(bin_, "nfpm", FAKE_NFPM)
    log = tmp_path / "calls.log"
    log.write_text("")
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("SOURCE_DATE_EPOCH", str(WHEN))
    monkeypatch.delenv("FAKE_FAIL", raising=False)
    return bin_


def built(folder: Path, tmp_path: Path, **more) -> dict:
    target = deb.build(deb.load(folder), folder, "arm64", tmp_path / "out", **more)
    return {"target": target, **json.loads(target.read_text())}


# ------------------------------------------------------------ what load refuses

NO_TABLE = "run this in a tool's folder whose pyproject.toml has a"


@pytest.mark.parametrize("text, words", [
    (None, NO_TABLE),                                                       # no pyproject.toml at all
    (PROJECT, NO_TABLE),                                                    # no [tool.tidewater.deb]
    ("[tool.tidewater.deb]\nsummary = 'x'\n", NO_TABLE),                    # no [project]
    (PROJECT + "[tool]\ntidewater = 3\n", NO_TABLE),
    (PROJECT + "[tool.tidewater]\ndeb = 3\n", NO_TABLE),
    (PROJECT + "[tool.tidewater]\ndeb = ['summary']\n", NO_TABLE),
    ("project = 3\n" + TABLE, NO_TABLE),
    ("[[project]]\nname = 'tidewater-demo'\n" + TABLE, NO_TABLE),
    (PROJECT.replace('[project.scripts]\ntw-demo = "tidewater_demo.cli:main"', "scripts = 3") + TABLE, NO_TABLE),
    (PROJECT + TABLE + "summary = \n", "pyproject.toml is not valid TOML"),
])
def test_a_folder_that_is_not_a_tools_is_refused(tmp_path, text, words):
    if text is not None:
        (tmp_path / "pyproject.toml").write_text(text)
    with pytest.raises(deb.DebError, match=words):
        deb.load(tmp_path)


def test_a_pyproject_that_cannot_be_read_is_refused(tmp_path):
    (tmp_path / "pyproject.toml").mkdir()
    with pytest.raises(deb.DebError, match="pyproject.toml is a folder"):
        deb.load(tmp_path)
    (tmp_path / "pyproject.toml").rmdir()
    (tmp_path / "pyproject.toml").write_bytes(b"[project]\nname = '\xff'\n")
    with pytest.raises(deb.DebError, match="pyproject.toml is not UTF-8 text"):
        deb.load(tmp_path)


@pytest.mark.parametrize("old, new, words", [
    ('license = "Apache-2.0"\n', "", r"\[project\] needs name, version, description and license"),
    ('version = "1.2.3"', "version = 1.2", r"\[project\] needs name, version, description and license"),
    ('description = "Shows how a tool is packaged"\n', "", r"\[project\] needs name"),
    ('name = "tidewater-demo"', 'name = ["tidewater-demo"]', r"\[project\] needs name"),
    ('name = "tidewater-demo"', 'name = "Tidewater-Demo"', "lowercase letters, digits and hyphens"),
    ('name = "tidewater-demo"', 'name = "tidewater_demo"', "lowercase letters, digits and hyphens"),
    ('name = "tidewater-demo"', 'name = "t"', "lowercase letters, digits and hyphens"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\ntool = "9lives"', "lowercase letters, digits and hyphens"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\ntool = "../x"', "lowercase letters, digits and hyphens"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\ntool = "naming"', "naming is the name of a shared folder"),
    ('version = "1.2.3"', 'version = "1.2.3-rc1"', "look like 1.2.3"),
    ('version = "1.2.3"', 'version = "v1.2.3"', "look like 1.2.3"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool."', "no full stop at the end"),
    ('summary = "Made-up tool"', 'summary = "Costs $HOME"', "one line each, without \\$"),
    ('summary = "Made-up tool"', 'summary = "Two\\nlines"', "one line each"),
    ("Shows how a tool is packaged", "Shows $(id)", "one line each, without \\$"),
    ('license = "Apache-2.0"', 'license = "Apache-2.0\\tMIT"', "one line each"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nhomepage = "https://example.com/$x"', "one line each"),
    ("Example Packager <packages@example.com>", "Example <a@b> <c@d>", "Name <address>"),
    ("Example Packager <packages@example.com>", "Example Packager <packages>", "Name <address>"),
    ("Example Packager <packages@example.com>", "<packages@example.com>", "Name <address>"),
    ('serve = ["tw-demo", "serve"]', "serve = []", "serve is needed"),
    ('serve = ["tw-demo", "serve"]', 'serve = "tw-demo serve"', "serve: expected list of text"),
    ('serve = ["tw-demo", "serve"]', 'serve = ["tw-demo", 8080]', "serve: expected list of text"),
    ('serve = ["tw-demo", "serve"]', 'serve = ["tw-other", "serve"]', "tw-other.* is not a command"),
    ('serve = ["tw-demo", "serve"]', 'serve = ["tw-demo", "$(id)"]', "serve: an argument"),
    ('serve = ["tw-demo", "serve"]', 'serve = ["tw-demo", ""]', "serve: an argument"),
    ("Example Packager <packages@example.com>", "", "maintainer is needed"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nenvironment = ["A=b"]', "environment: expected dict of text"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nenvironment = { A = 1 }', "environment: expected dict"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nenvironment = { a = "b" }', "environment .*a.*capital name"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nenvironment = { A = "$HOME" }', "environment .*A"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nenvironment = { A = "a\\nb" }', "environment .*A"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nenvironment = { A = "`id`" }', "environment .*A"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nhomepage = 3', "homepage: expected str of text"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nsettings = ["a.toml"]', "settings: expected str"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nneeds_console = 1', "needs_console: expected true or false"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\npackage = "other"', "package.*: unknown setting"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nversion = "9.9.9"', "version.*: unknown setting"),
    ('summary = "Made-up tool"', 'summary = "Made-up tool"\nsumary = "x"', "sumary.*: unknown setting"),
    ('tw-demo = "tidewater_demo.cli:main"', 'tw-demo = "tidewater_demo.cli"', "tw-demo.* is not a command"),
    ('tw-demo = "tidewater_demo.cli:main"', 'tw-demo = "os:system(1)"', "tw-demo.* is not a command"),
    ('tw-demo = "tidewater_demo.cli:main"', 'tw-demo = 3', "tw-demo.* is not a command"),
    ('tw-demo = "tidewater_demo.cli:main"', 'tw-demo = "a:b"\n"Tw Other" = "a:b"', "Tw Other.* is not a command"),
])
def test_a_wrong_table_is_refused_in_plain_words(folder, old, new, words):
    text = PROJECT + TABLE
    assert old in text
    (folder / "pyproject.toml").write_text(text.replace(old, new))
    with pytest.raises(deb.DebError, match=words):
        deb.load(folder)


@pytest.mark.parametrize("name", ["missing.toml", "/etc/hostname", "../tool/../outside.toml", ".", "x" * 5000,
                                  "a\\u0000b"])
def test_a_starter_settings_file_must_be_a_file_in_the_folder(folder, name):
    (folder.parent / "outside.toml").write_text("a = 1\n")
    (folder / "pyproject.toml").write_text(PROJECT + TABLE + f'settings = "{name}"\n')
    with pytest.raises(deb.DebError, match="settings: no file .* in this folder"):
        deb.load(folder)


def test_a_link_out_of_the_folder_is_not_a_starter_settings_file(folder):
    (folder.parent / "outside.toml").write_text("a = 1\n")
    (folder / "start.toml").symlink_to(folder.parent / "outside.toml")
    (folder / "pyproject.toml").write_text(PROJECT + TABLE + 'settings = "start.toml"\n')
    with pytest.raises(deb.DebError, match="settings: no file"):
        deb.load(folder)


def test_what_a_table_may_leave_out(folder):
    tool = deb.load(folder)
    assert (tool.tool, tool.commands, tool.settings, tool.plugin) == ("demo", ["tw-demo"], "", {})
    assert "not plugged in" in deb.plan(tool)
    assert deb.values(tool)["LEAVES"] == ""
    console = (PROJECT + TABLE).replace('"tidewater-demo"', '"tidewater-console"')
    (folder / "pyproject.toml").write_text(console)
    assert "Console    the console itself" in deb.plan(deb.load(folder))


# ------------------------------------------------------------ the files

def test_notice_and_changelog_are_shipped_only_when_the_tool_has_them(folder):
    tool = deb.load(folder)
    deb.stage(tool, folder, folder / "bare", when=0)
    doc = folder / "bare/usr/share/doc/tidewater-demo"
    assert sorted(p.name for p in doc.iterdir()) == ["changelog.Debian.gz", "copyright"]
    (folder / "NOTICE").write_text("Made-up notice\n")
    (folder / "CHANGELOG.md").write_text("# Changelog\n")
    deb.stage(tool, folder, folder / "full", when=0)
    doc = folder / "full/usr/share/doc/tidewater-demo"
    assert sorted(p.name for p in doc.iterdir()) == ["NOTICE", "changelog.Debian.gz", "changelog.gz", "copyright"]
    assert (doc / "NOTICE").read_text() == "Made-up notice\n"


def test_a_link_into_the_build_folder_is_refused(folder):
    tool = deb.load(folder)
    work = folder / "work"
    deb.stage(tool, folder, work / "root", when=0)
    deb._finish(tool, work)                     # the links to /opt in usr/bin are fine
    (work / "elsewhere").write_text("")
    (work / "root/opt/tidewater/demo/shortcut").symlink_to(work / "elsewhere")
    with pytest.raises(deb.DebError, match="opt/tidewater/demo/shortcut links to the build folder"):
        deb._finish(tool, work)


def test_a_program_that_names_the_build_folder_in_bytes_is_refused(folder):
    tool = deb.load(folder)
    work = folder / "work"
    deb.stage(tool, folder, work / "root", when=0)
    (work / "root/opt/tidewater/demo/python/lib").mkdir(parents=True)
    (work / "root/opt/tidewater/demo/python/lib/x.so").write_bytes(b"\0\xff" + str(work).encode() + b"\0")
    with pytest.raises(deb.DebError, match="python/lib/x.so names the build folder"):
        deb._finish(tool, work)


# ------------------------------------------------------------ what build refuses

def test_no_lock_file_no_package(folder, programs, tmp_path):
    (folder / "uv.lock").unlink()
    with pytest.raises(deb.DebError, match="no uv.lock"):
        deb.build(deb.load(folder), folder, "amd64", tmp_path / "out")
    assert programs.calls() == [] and not (tmp_path / "out").exists()


@pytest.mark.parametrize("gone", ["uv", "nfpm"])
def test_a_program_that_is_not_installed_is_named(folder, programs, tmp_path, monkeypatch, gone):
    (programs / gone).unlink()
    monkeypatch.setenv("PATH", str(programs))
    with pytest.raises(deb.DebError, match=f"^{gone} is not installed here"):
        deb.build(deb.load(folder), folder, "amd64", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_with_no_time_given_and_no_commit_nothing_is_built(folder, programs, tmp_path, monkeypatch):
    monkeypatch.delenv("SOURCE_DATE_EPOCH")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(folder.parent))
    with pytest.raises(deb.DebError, match="^git log failed:\n.*not a git repository"):
        deb.build(deb.load(folder), folder, "amd64", tmp_path / "out")
    assert programs.calls() == [] and not (tmp_path / "out").exists()


def test_the_build_time_is_the_last_commits(folder, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "123")
    assert deb.build_time(folder) == 123
    monkeypatch.delenv("SOURCE_DATE_EPOCH")
    env = {**os.environ, "GIT_AUTHOR_DATE": f"{WHEN} +0000", "GIT_COMMITTER_DATE": f"{WHEN + 60} +0000",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    for args in (["init", "-q"], ["add", "pyproject.toml"],
                 ["-c", "user.name=Example", "-c", "user.email=someone@example.com", "-c", "commit.gpgsign=false",
                  "commit", "-q", "-m", "first"]):
        subprocess.run(["git", *args], cwd=folder, env=env, check=True)
    assert deb.build_time(folder) == WHEN + 60


@pytest.mark.parametrize("step", ["python install", "export", "build", "pip install", "run", "nfpm"])
def test_a_step_that_fails_stops_the_build_and_says_which(folder, programs, tmp_path, monkeypatch, step):
    monkeypatch.setenv("FAKE_FAIL", step)
    name = "nfpm package" if step == "nfpm" else f"uv {step.split()[0]}"
    with pytest.raises(deb.DebError, match=f"^{name} failed:\n") as stop:
        deb.build(deb.load(folder), folder, "amd64", tmp_path / "out")
    assert f"the stand-in {step} failed" in str(stop.value)
    assert list((tmp_path / "out").iterdir()) == []         # no half-made package
    steps = [call[0] for call in programs.calls()]
    assert steps[-1] == ("run" if step == "nfpm" else step)  # and nothing was run after it


def test_what_a_failed_step_printed_is_shown_but_only_its_end(folder, programs, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "export")
    with pytest.raises(deb.DebError) as stop:
        deb._run(["uv", "export"], folder)
    assert str(stop.value) == "uv export failed:\nsome output\nthe stand-in export failed"
    program(programs, "uv", "import sys\nprint('start' + 'x' * 5000 + 'end')\nsys.exit(1)\n")
    with pytest.raises(deb.DebError) as stop:
        deb._run([programs / "uv", "export"], folder)
    words = str(stop.value)
    assert words.startswith("uv export failed:\n") and words.endswith("xend") and "start" not in words
    assert len(words) < 3100


def test_run_gives_what_the_program_printed(folder, programs):
    program(programs, "uv", "import os\nprint(os.environ['EXTRA'], os.getcwd())\n")
    assert deb._run(["uv", "x"], folder, {"EXTRA": "given"}) == f"given {folder}\n"


# ------------------------------------------------------------ the build

def test_a_build_makes_one_package_named_for_its_version_and_machine(folder, programs, tmp_path):
    made = built(folder, tmp_path, revision="3")
    assert made["target"] == (tmp_path / "out").resolve() / "tidewater-demo_1.2.3-3_arm64.deb"
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["tidewater-demo_1.2.3-3_arm64.deb"]
    assert made["when"] == str(WHEN)
    assert made["args"][:1] == ["package"] and made["args"][-4:-1] == ["--packager", "deb", "--target"]
    assert 'arch: "arm64"' in made["config"] and 'release: "3"' in made["config"]
    assert "tidewater-demo (1.2.3-3)" not in made["scripts"]["postinstall"]
    for text in made["scripts"].values():
        assert text.startswith("#!/bin/sh") and "@" not in text.split("\n")[0]
    assert not list(Path(made["config"].split('src: "')[1].split('"')[0]).parent.glob("*"))  # the work folder is gone


def test_the_steps_run_in_order_for_the_machine_asked_for(folder, programs, tmp_path):
    built(folder, tmp_path)
    calls = programs.calls()
    assert [c[0] for c in calls] == ["python install", "export", "build", "pip install", "pip install", "run"]
    assert calls[0][-1] == f"cpython-{deb.PYTHON}-linux-aarch64-gnu" and "--no-bin" in calls[0]
    assert {"--frozen", "--no-dev", "--no-emit-project", "--no-editable"} <= set(calls[1])
    locked, own = calls[3], calls[4]
    for call in (locked, own):
        assert call[call.index("--python-platform") + 1] == "aarch64-manylinux_2_28"
        assert call[call.index("--python-version") + 1] == deb.PYTHON and "--no-deps" in call
    assert {"--require-hashes", "--only-binary", ":all:", "-r"} <= set(locked)
    assert "--require-hashes" not in own and "kit @ git+https://example.com/kit.git@abc" in own
    assert own[-1].endswith("/wheels/tidewater_demo-1.2.3-py3-none-any.whl")
    assert "compileall" in calls[5] and calls[5][calls[5].index("-p") + 1] == "/"


def test_the_other_machine(folder, programs, tmp_path):
    target = deb.build(deb.load(folder), folder, "amd64", tmp_path / "out")
    assert target.name == "tidewater-demo_1.2.3-1_amd64.deb"
    calls = programs.calls()
    assert calls[0][-1] == f"cpython-{deb.PYTHON}-linux-x86_64-gnu"
    assert calls[3][calls[3].index("--python-platform") + 1] == "x86_64-manylinux_2_28"


def test_with_nothing_from_the_index_only_the_tool_is_installed(folder, programs, tmp_path):
    (folder / "export.txt").write_text("# made by uv\n")
    held = built(folder, tmp_path)["held"]
    calls = programs.calls()
    assert [c[0] for c in calls] == ["python install", "export", "build", "pip install", "run"]
    assert "-r" not in calls[3] and "--require-hashes" not in calls[3]
    site = "opt/tidewater/demo/python/lib/python3.13/site-packages"
    assert f"{site}/tidewater_demo/cli.py" in held and f"{site}/boto3" not in held


def test_the_package_holds_python_and_the_tool_and_nothing_left_over(folder, programs, tmp_path):
    held = built(folder, tmp_path)["held"]
    python = "opt/tidewater/demo/python"
    site = f"{python}/lib/python3.13/site-packages"
    for kept in (f"{python}/bin/python3.13", f"{python}/bin/python3", f"{python}/lib/python3.13/os.py",
                 f"{site}/boto3/__init__.py", f"{site}/tidewater_demo/cli.py",
                 f"{site}/tidewater_demo-1.2.3.dist-info/RECORD", "opt/tidewater/demo/bin/tw-demo", "usr/bin/tw-demo"):
        assert kept in held, kept
    for gone in (f"{python}/bin/pip3", f"{python}/bin/idle3", f"{python}/include", f"{python}/share",
                 f"{python}/lib/libpython3.13.so", f"{python}/lib/python3.13/turtle.py", f"{python}/lib/python3.13/test",
                 f"{python}/lib/python3.13/idlelib", f"{python}/lib/python3.13/EXTERNALLY-MANAGED",
                 f"{python}/lib/python3.13/lib-dynload/_tkinter.so",
                 f"{python}/lib/python3.13/lib-dynload/_dbm.cpython-313-x86_64-linux-gnu.so", f"{site}/pip", f"{site}/bin", f"{site}/.lock",
                 f"{site}/tidewater_demo-1.2.3.dist-info/direct_url.json",
                 f"{site}/tidewater_demo-1.2.3.dist-info/uv_cache.json"):
        assert gone not in held, gone
    assert f"{python}/lib/python3.13/lib-dynload/_made_up.so" in held
    # The licences of the libraries in the bundled Python go along.
    assert held[f"{python}/lib/python3.13/LICENSE-libraries.txt"]["text"] == deb.LIBRARIES.read_text(encoding="utf-8")
    # The list of installed files names only what is still there.
    assert held[f"{site}/tidewater_demo-1.2.3.dist-info/RECORD"]["text"] == (
        "tidewater_demo/cli.py,sha256=aa,0\ntidewater_demo-1.2.3.dist-info/RECORD,,\n")


def test_the_licences_name_every_library_in_the_bundled_python():
    # No search for private names reads this file (OTHERS in scripts/private_names.py): after a change look through it, then put the new sum here.
    assert hashlib.sha256(deb.LIBRARIES.read_bytes()).hexdigest() == "0156e67ca3d1c8bc5da0a7a1eaf7fc248ff39dd828593bc09197a1f88eb8a74b"
    text = deb.LIBRARIES.read_text(encoding="utf-8")
    titles = re.findall(r"^={78}\n(.+)\n={78}$", text, re.M)
    assert [t.split(" ")[0].strip(",") for t in titles] == ["bzip2", "Expat", "libedit", "libffi", "liblzma", "libuuid", "mpdecimal", "ncurses",
                                                            "OpenSSL", "SQLite", "zlib", "Other", "libiconv"]
    assert f"from Python {deb.PYTHON}" in text      # another Python: are these still its texts?


def test_nothing_in_the_package_says_where_or_when_it_was_built(folder, programs, tmp_path):
    made = built(folder, tmp_path)
    held = made["held"]
    work = made["config"].split('src: "')[1].split('/root/"')[0]
    assert Path(work).name.startswith("tw-deb-")
    assert held["opt/tidewater/demo/python/lib/python3.13/_sysconfigdata__linux_.py"]["text"] == (
        "prefix = '/opt/tidewater/demo/python'\n")
    for name, one in held.items():
        assert one["time"] == WHEN, name
        assert work not in (one["text"] or "") and work not in (one["link"] or ""), name
    assert held["usr/bin/tw-demo"]["link"] == "/opt/tidewater/demo/bin/tw-demo"
    assert held["opt/tidewater/demo/python/bin/python3"]["link"] == "python3.13"
    for name, one in held.items():
        if one["link"] is None:
            program_ = Path(name).parent.as_posix() in ("opt/tidewater/demo/bin", "opt/tidewater/demo/python/bin")
            assert one["mode"] == ("0o755" if one["folder"] or program_ else "0o644"), name
    assert held["opt/tidewater/demo/bin/tw-demo"]["mode"] == held["opt/tidewater/demo/python/bin/python3.13"]["mode"]
    assert held["opt/tidewater/demo/service.env"]["mode"] == "0o644"


def test_a_package_that_would_name_the_build_folder_is_not_made(folder, programs, tmp_path):
    body = FAKE_UV.replace('put(site / "tidewater_demo/cli.py")', 'put(site / "tidewater_demo/cli.py", str(site))')
    assert body != FAKE_UV
    program(programs, "uv", body)
    with pytest.raises(deb.DebError, match="site-packages/tidewater_demo/cli.py names the build folder"):
        deb.build(deb.load(folder), folder, "amd64", tmp_path / "out")
    assert list((tmp_path / "out").iterdir()) == []


# ------------------------------------------------------------ tw-deb

def test_tw_deb_build_prints_each_package(folder, programs, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    out = tmp_path / "made"
    assert deb.main(["build", "--arch", "amd64", "--arch", "arm64", "--out", str(out), "--revision", "2",
                     "--nfpm", str(programs / "nfpm")]) == 0
    assert capsys.readouterr().out.splitlines() == [str(out / "tidewater-demo_1.2.3-2_amd64.deb"),
                                                    str(out / "tidewater-demo_1.2.3-2_arm64.deb")]
    assert sorted(p.name for p in out.iterdir()) == ["tidewater-demo_1.2.3-2_amd64.deb",
                                                     "tidewater-demo_1.2.3-2_arm64.deb"]


@pytest.mark.parametrize("machine, made", [("x86_64", ["tidewater-demo_1.2.3-1_amd64.deb"]),
                                           ("aarch64", ["tidewater-demo_1.2.3-1_arm64.deb"])])
def test_with_no_machine_named_it_builds_for_this_one(folder, programs, monkeypatch, capsys, machine, made):
    monkeypatch.chdir(folder)
    monkeypatch.setattr(deb.platform, "machine", lambda: machine)
    assert deb.main(["build"]) == 0
    assert sorted(p.name for p in (folder / "dist/deb").iterdir()) == made
    assert capsys.readouterr().out.strip() == str(folder / "dist/deb" / made[0])


def test_on_a_machine_it_has_no_python_for_it_builds_nothing(folder, programs, monkeypatch, capsys):
    """As it stands today: no package and no word about it (in the handoff note as a question)."""
    monkeypatch.chdir(folder)
    monkeypatch.setattr(deb.platform, "machine", lambda: "riscv64")
    assert deb.main(["build"]) == 0
    assert capsys.readouterr().out == "" and programs.calls() == [] and not (folder / "dist").exists()


@pytest.mark.parametrize("args, words", [
    (["build", "--revision", "1.5"], "the revision is a whole number from 1"),
    (["build", "--revision", "01"], "the revision is a whole number from 1"),
    (["build", "--revision", "-1"], "the revision is a whole number from 1"),
    (["build", "--revision", ""], "the revision is a whole number from 1"),
    *((["build", "--revision", wrong], "the revision is a whole number from 1")
      for wrong in ("13+", "13+tools", "13+tools0", "13+1", "13+Tools1", "13+tools1+x2", "13-tools1", "13~tools1", "+tools1", "13+tools1\n")),
])
def test_tw_deb_refuses_a_wrong_revision_before_it_builds(folder, programs, monkeypatch, capsys, args, words):
    monkeypatch.chdir(folder)
    with pytest.raises(SystemExit) as stop:
        deb.main(args)
    assert stop.value.code == 1
    assert capsys.readouterr().err == f"tw-deb: {words}; for a try, with a word and a number after it: 13+tools1\n"
    assert programs.calls() == [] and not (folder / "dist").exists()


def test_tw_deb_takes_a_try_number(folder, programs, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    out = tmp_path / "made"
    assert deb.main(["build", "--arch", "amd64", "--out", str(out), "--revision", "13+tools1"]) == 0
    assert capsys.readouterr().out.strip() == str(out / "tidewater-demo_1.2.3-13+tools1_amd64.deb")
    assert [p.name for p in out.iterdir()] == ["tidewater-demo_1.2.3-13+tools1_amd64.deb"]


@pytest.mark.parametrize("args", [[], ["install"], ["build", "--arch", "riscv64"], ["check"], ["plan", "extra"]])
def test_tw_deb_refuses_what_it_does_not_know(folder, programs, monkeypatch, capsys, args):
    monkeypatch.chdir(folder)
    with pytest.raises(SystemExit) as stop:
        deb.main(args)
    assert stop.value.code == 2 and "usage: tw-deb" in capsys.readouterr().err
    assert programs.calls() == []


def test_tw_deb_outside_a_tools_folder_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for args in (["plan"], ["build"]):
        with pytest.raises(SystemExit) as stop:
            deb.main(args)
        assert stop.value.code == 1 and capsys.readouterr().err.startswith("tw-deb: run this in a tool's folder")


def test_tw_deb_says_when_the_packages_cannot_be_written(folder, programs, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    (folder / "taken").write_text("a file where the folder should go\n")
    with pytest.raises(SystemExit) as stop:
        deb.main(["build", "--arch", "amd64", "--out", "taken"])
    assert stop.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("tw-deb: ") and "taken" in err and "Traceback" not in err


# ------------------------------------------------------------ tw-deb check

LINTIAN = r'''
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(["lintian", *sys.argv[1:]]) + "\n")
if os.environ.get("FAKE_FAIL") == "lintian":
    print("E: tidewater-demo: a made-up error")
    sys.exit(2)
print(os.environ.get("LINTIAN_SAYS", ""))
'''


def test_check_runs_lintian_and_any_warning_fails(folder, programs, monkeypatch, capsys):
    program(programs, "lintian", LINTIAN)
    monkeypatch.chdir(folder)
    for name in ("a.deb", "b.deb"):
        (folder / name).write_text("")
    assert deb.main(["check", "a.deb", "b.deb"]) == 0
    assert capsys.readouterr().out == "lintian: clean\n"
    call = programs.calls()[-1]
    assert call[call.index("--fail-on") + 1] == "error,warning" and call[-2:] == ["a.deb", "b.deb"]
    monkeypatch.setenv("LINTIAN_SAYS", "I: tidewater-demo: a made-up remark")
    assert deb.main(["check", "a.deb"]) == 0
    assert capsys.readouterr().out == "I: tidewater-demo: a made-up remark\n"
    monkeypatch.setenv("FAKE_FAIL", "lintian")
    with pytest.raises(SystemExit) as stop:
        deb.main(["check", "a.deb"])
    assert stop.value.code == 1
    assert capsys.readouterr().err == "tw-deb: lintian --fail-on failed:\nE: tidewater-demo: a made-up error\n"


def test_check_refuses_a_file_that_is_not_there_before_it_runs_lintian(folder, programs, monkeypatch, capsys):
    program(programs, "lintian", LINTIAN)
    monkeypatch.chdir(folder)
    (folder / "a.deb").write_text("")
    (folder / "a-folder.deb").mkdir()
    for missing in ("gone.deb", "a-folder.deb"):
        with pytest.raises(SystemExit) as stop:
            deb.main(["check", "a.deb", missing])
        assert stop.value.code == 1 and capsys.readouterr().err == f"tw-deb: no file {missing}\n"
    assert programs.calls() == []


def test_check_without_lintian_checks_nothing_and_says_so(folder, programs, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    monkeypatch.setenv("PATH", str(programs))
    (folder / "a.deb").write_text("")
    with pytest.raises(SystemExit) as stop:
        deb.main(["check", "a.deb"])
    assert stop.value.code == 1
    assert capsys.readouterr().err == "tw-deb: lintian is not installed here: nothing was checked\n"


def test_check_needs_no_tools_folder(tmp_path, programs, monkeypatch, capsys):
    program(programs, "lintian", LINTIAN)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.deb").write_text("")
    assert deb.main(["check", "a.deb"]) == 0 and capsys.readouterr().out == "lintian: clean\n"
