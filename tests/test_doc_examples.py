"""Every example in the README, SECURITY.md and docs pages is run or read by the code it describes, so none drifts.

A new code block fails test_every_code_block_is_tested until a test here claims it with @example. Offline: the uv
commands run on a made-up toolkit in a temp folder, with no package index and every web request sent to a closed port.
Dated records (status, decisions, handoffs, changelog) are left as they were written.
"""

from __future__ import annotations

import dataclasses
import functools
import importlib
import inspect
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from tidewater_toolkit import dates, deb, measure, money, naming, pages, private_names, release, tags, tags_used

ROOT = Path(__file__).resolve().parents[1]
README, DEB, TAGS = "README.md", "docs/deb-packages.md", "docs/tags.md"
PLANNED_SET = ('2.2 The release set ("Tidewater 2026.12.2")', 0)     # in a plan, where there are plans: a public copy has none
RECORDS = {"docs/status.md", "docs/decisions.md"}
PAGES = [README, "SECURITY.md", *sorted(p.relative_to(ROOT).as_posix() for p in
                                        [*ROOT.glob("docs/*.md"), *ROOT.glob("docs/plans/*.md")])]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def code_blocks(text):
    """{(heading, n): code} for the fenced and the indented blocks, n counting from 0 under each heading."""
    found, heading, fence, block, before = {}, "", None, None, ""

    def close():
        n = sum(1 for h, _ in found if h == heading)
        found[heading, n] = inspect.cleandoc("\n".join(block)) + "\n"

    for line in [*text.splitlines(), "end"]:
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if fence:
            if mark and mark[1].startswith(fence):
                close()
                fence = block = None
            else:
                block.append(line)
        elif block is not None and (not line.strip() or line.startswith("    ")):
            block.append(line)
        else:
            if block is not None:
                close()
                block = None
            if mark:
                fence, block = mark[1], []
            elif line.startswith("    ") and not before.strip():
                block = [line]
            elif found_heading := re.match(r"#+ (.+)", line):
                heading = found_heading[1]
        before = line
    return found


CLAIMED = set()


def example(page, heading, n=0):
    """Gives the test that block's text as code, and counts the block as tested."""
    CLAIMED.add((page, heading, n))

    def wrap(test):
        @functools.wraps(test)
        def run(*args, **kwargs):
            return test(*args, code=code_blocks(read(page))[heading, n], **kwargs)
        sig = inspect.signature(test)
        run.__signature__ = sig.replace(parameters=[p for p in sig.parameters.values() if p.name != "code"])
        return run
    return wrap


def test_every_code_block_is_tested():
    there = {(page, *key) for page in PAGES if page not in RECORDS for key in code_blocks(read(page))}
    assert there - CLAIMED == set(), "a code block no test here runs: add one with @example"
    assert CLAIMED - there == set(), "a test here is for a code block that is gone"


def test_code_blocks_are_found():
    text = "# A\n\n```toml\nx = 1\n```\n\n1. Do:\n\n       run this\n       and this\n\ntext\n    goes on\n\n# B\n\n    last"
    assert code_blocks(text) == {("A", 0): "x = 1\n", ("A", 1): "run this\nand this\n", ("B", 0): "last\n"}


# ------------------------------------------------------------ the format tables: what it reads, and the call

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 17, 14, 0, tzinfo=NY)
KB, MB, GB, TB = (1024 ** n for n in range(1, 5))


def ny(*parts):
    return datetime(*parts, tzinfo=NY)


# heading: one list per row, with the call that gives each text under Reads
FORMATS = {
    "Money in one format": (money, [
        ["amount(4.8)", "amount(35)", "amount(1240)"],
        ['cost(4.8, "month")', 'cost(0.4, "once")'],
        ['cost(34.5, "month", estimate=True)'],
        ['cost(0.002, "month")', 'cost(None, "month")'],
        ['cost_change(4.8, 35, "month")'],
        ["price(0.006)"],
        ['price(0.0416, "hour")'],
        ["price(0.1 + 0.2)"],
        ["amount(34.5, estimate=True)", "amount(0.002, estimate=True)"],
        ['amount(4.8, currency="EUR")'],
    ]),
    "Sizes, counts and durations in one format": (measure, [
        ["size(1.81 * TB)", "size(9.4 * GB)", "size(540 * GB)", "size(512)"],
        ['count(1, "bucket")', 'count(1234, "bucket")', 'count(2_400_000, "object")'],
        ["duration(2.5)", "duration(7500)", "duration(3 * 86400)"],
        ["size(1.4 * GB, estimate=True)"],
        ["duration(0.02)", "size(None)"],
        ["size(1.4 * GB, signed=True)", "size(0, signed=True)"],
    ]),
    "Dates and periods in one format": (dates, [
        ['day("2026-12-17")', 'day("2025-12-17")'],
        ['month("2026-12")', 'month("2025-12")', 'month("2026-12", short=True)'],
        ["when(ny(2026, 12, 17, 9, 5))"],
        ["recent(ny(2026, 12, 17, 2, 30))", "recent(ny(2026, 12, 16, 18, 12))"],
        ["ago(ny(2026, 12, 17, 14, 0))", "ago(ny(2026, 12, 17, 11, 0))", "ago(ny(2026, 9, 14, 14, 0))"],
        ['span("2026-12-01", "2026-12-15")', 'span("2026-11-28", "2026-12-04")',
         "span(ny(2026, 12, 17, 9, 5), ny(2026, 12, 17, 11, 30))"],
        ['months("2026-10", "2026-12")'],
        ['exact("2026-12-17T09:05:07Z")'],
        ["day(None)"],
    ]),
}


def rows(section):
    """The cells of the first table in a section of the README."""
    body = read(README).split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in body.splitlines() if line.startswith("|")][2:]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]


def names_for(module):
    """The module's functions as an example writes them; for dates, on a fixed day in New York."""
    known = {name: value for name, value in vars(module).items() if not name.startswith("_")}
    if module is dates:
        for name in ("day", "month", "when", "recent", "ago", "span", "months"):
            known[name] = functools.partial(known[name], now=NOW, tz=NY)
    return {"KB": KB, "MB": MB, "GB": GB, "TB": TB, **known, "ny": ny, "n": 3 * GB, "gb": 540, "seconds": 7500,
            "at": NOW, "start": ny(2026, 12, 1), "end": NOW}


@pytest.mark.parametrize("section", FORMATS)
def test_a_format_table_reads_as_the_code_writes(section):
    module, calls = FORMATS[section]
    known, table = names_for(module), rows(section)
    assert len(table) == len(calls), "a row was added or removed: give its calls in FORMATS"
    for (rule, reads, call), made in zip(table, calls):
        said = [eval(c, dict(known)) for c in made]
        assert ", ".join(said) == reads, rule
        written = re.findall(r"`([^`]+)`", call)
        assert written, rule
        for one in written:             # the call as it is printed runs, and one with its own values gives a text shown
            text = eval(one, dict(known))
            if not {"n", "gb", "seconds", "at", "start", "end"} & set(re.findall(r"\w+", one)):
                assert text in said, one


def test_the_options_named_in_the_format_tables():
    assert money.amount(1240.5, cents=True) == "$1,240.50"
    assert measure.count(2_400_000, "object", exact=True) == "2,400,000 objects"
    assert measure.duration(7500, units=1) == "2 hours"
    assert callable(pages.money_card) and callable(pages.size_card)
    assert money.by_hand('f"${x:.2f}"') == [1]


# ------------------------------------------------------------ the settings files

@example(README, "Shared tag rules")
def test_the_tag_rules_file(tmp_path, code):
    path = tmp_path / "tags.toml"
    path.write_text(code, encoding="utf-8")
    rules = tags.load_rules(path)
    [owner] = rules.rules
    assert (owner.key, owner.rule, tuple(owner.values), owner.help) == ("Owner", tags.REQUIRED, (), "Who is responsible for it")
    made, _ = tags.seed_rules(tmp_path / "seed.toml", apply=True)       # "with Owner, Project and Environment required"
    assert [(r.key, r.rule) for r in tags.load_rules(made).rules] == [(k, tags.REQUIRED) for k in tags.BUILT_IN]


@example(DEB, "Looking for private names")
def test_what_a_tool_says_for_the_search_of_names(tmp_path, monkeypatch, code):
    (tmp_path / "pyproject.toml").write_text(code, encoding="utf-8")
    monkeypatch.setattr(private_names, "ROOT", tmp_path)
    assert private_names.own_settings() == {"notes": ("docs/wording/",), "not-a-name": ("Mark saved.",), "jobs": ("athena",),
                                            "addresses": ("pyproject.toml",)}


@example(TAGS, "The file")
def test_the_one_list_file(code):
    rules = tags.parse_rules(tomllib.loads(code))
    assert not rules.other_tags and rules.get("team").new_values and rules.get("Environment").required


@example(TAGS, "What is wrong with a set of tags")
def test_the_one_call_for_tags(tmp_path, monkeypatch, code):
    path = tmp_path / "tags.toml"
    path.write_text(code_blocks(read(TAGS))["The file", 0], encoding="utf-8")
    monkeypatch.setenv(tags.RULES_ENV, str(path))
    known = {"tags": tags}
    exec(code, known)
    assert known["new"].problems == {"env": "Use Environment, so it's spelled the same everywhere."}
    assert known["change"].ok and known["change"].notes == {"env": "Not on your list. It stays until you remove it."}


@example(TAGS, "GET /v1/tags")
def test_the_tags_answer(code):
    doc = json.loads(code)
    assert tags_used.check(doc) == doc == tags_used.answer(doc["things"], doc["read_at"], own_list=doc["own_list"])


def test_the_shapes_tags_may_be_sent_in():
    pairs = [("env", "dev"), ("test", "")]
    for shape in ([{"key": "env", "value": "dev"}, {"key": "test"}], {"env": "dev", "test": ""}, "env=dev\ntest",
                  "env=dev, test"):
        assert tags.parse_tags(shape) == pairs


@example(README, "Shared naming rule")
def test_the_naming_file_holds_the_defaults(code):
    assert naming.parse_naming(tomllib.loads(code)) == {s: a.default_pattern for s, a in naming.ADAPTERS.items()}


def test_the_naming_table():
    table = {service.strip("`"): (pattern.strip("`"), names.split(", "))
             for service, pattern, names, _ in rows("Shared naming rule")}
    assert set(table) == set(naming.ADAPTERS)
    people = {"crm": "crm", "ana": "Ana Ruiz"}
    for service, (pattern, names) in table.items():
        adapter = naming.ADAPTERS[service]
        assert pattern == adapter.default_pattern
        for name in names:
            parts = {"scope": people[name[:3]], "environment": "dev", "region_short": naming.region_short("us-east-1"),
                     "code": "a7f3"}
            assert adapter.render(pattern, parts) == name
            assert adapter.problem(name) is None


# ------------------------------------------------------------ taking the toolkit into a tool, with uv

BACKEND = '''import pathlib, zipfile
NAME, VERSION = "tidewater_toolkit", "@VERSION@"
def build_wheel(folder, config_settings=None, metadata_directory=None):
    info, file = f"{NAME}-{VERSION}.dist-info", f"{NAME}-{VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(pathlib.Path(folder, file), "w") as z:
        z.writestr(f"{NAME}/__init__.py", f'__version__ = "{VERSION}"\\n')
        z.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\\nName: tidewater-toolkit\\nVersion: {VERSION}\\n")
        z.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\\nGenerator: made-up\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
        z.writestr(f"{info}/RECORD", "")
    return file
build_editable = build_wheel
'''


def made_up_toolkit(folder, version):
    """A stand-in with the toolkit's name that builds with nothing fetched."""
    folder.mkdir(exist_ok=True)
    (folder / "backend.py").write_text(BACKEND.replace("@VERSION@", version))
    (folder / "pyproject.toml").write_text(
        f'[project]\nname = "tidewater-toolkit"\nversion = "{version}"\nrequires-python = ">=3.11"\n'
        '[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n')


@pytest.fixture
def run(tmp_path):
    """Runs one command line in a folder, unable to reach the network or this repository's own environment."""
    if not shutil.which("uv"):
        pytest.skip("uv is not installed here")
    closed = "http://127.0.0.1:9"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "GIT_", "VIRTUAL_ENV", "PYTHON"))}
    env |= {"UV_CACHE_DIR": str(tmp_path / "cache"), "UV_PYTHON": sys.executable, "UV_PYTHON_DOWNLOADS": "never",
            "UV_NO_INDEX": "1", "UV_NO_CONFIG": "1", "UV_HTTP_RETRIES": "0", "NO_PROXY": "", "no_proxy": "",
            **{k: closed for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")},
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "file",
            "GIT_AUTHOR_NAME": "Example", "GIT_AUTHOR_EMAIL": "example", "GIT_COMMITTER_NAME": "Example",
            "GIT_COMMITTER_EMAIL": "example", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.file://{tmp_path}/kit.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/OWNER/tidewater-toolkit.git"}

    def go(line, folder):
        done = subprocess.run(shlex.split(line), cwd=folder, env=env, text=True, capture_output=True, timeout=120)
        assert done.returncode == 0, f"{line}\n{done.stderr}"
        return done.stdout
    return go


TOOL = '[project]\nname = "example-tool"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n'


@example(README, "Use")
def test_a_sibling_checkout(tmp_path, run, code):
    made_up_toolkit(tmp_path / "tidewater-toolkit", "0.6.0")
    tool = tmp_path / "tool"
    tool.mkdir()
    (tool / "pyproject.toml").write_text(TOOL + 'dependencies = ["tidewater-toolkit"]\n' + code)
    run("uv lock", tool)
    assert 'source = { editable = "../tidewater-toolkit" }' in (tool / "uv.lock").read_text()


CLAIMED |= {(README, "Upgrading", n) for n in (1, 2)}


@example(README, "Upgrading")
def test_the_upgrade_steps_and_the_way_back(tmp_path, run, code):
    steps = code_blocks(read(README))
    new = tomllib.loads(code)["tool"]["uv"]["sources"]["tidewater-toolkit"]["tag"].removeprefix("v")
    kit, tool = tmp_path / "kit", tmp_path / "tool"
    for version in ("0.6.0", new):
        made_up_toolkit(kit, version)
        for line in ("git init -q", "git add .", f"git commit -qm {version}", f"git tag v{version}"):
            run(line, kit)
    tool.mkdir()
    project, lock = tool / "pyproject.toml", tool / "uv.lock"
    project.write_text(TOOL + code.replace(new, "0.6.0").replace(">=0.7,<0.8", ">=0.6,<0.7"))
    run("uv sync", tool)
    before = project.read_text(), lock.read_text()
    [see] = steps["Upgrading", 2].splitlines()
    assert run(see, tool).strip() == "0.6.0"

    project.write_text(TOOL + code)
    for line in steps["Upgrading", 1].splitlines():
        run(line, tool)
    assert run(see, tool).strip() == new

    project.write_text(before[0])
    lock.write_text(before[1])
    run("uv sync", tool)
    assert run(see, tool).strip() == "0.6.0"


# ------------------------------------------------------------ commands

@example(README, "Tests")
def test_the_test_commands_are_the_ones_the_check_runs(code):
    ran = [line.strip() for line in read("scripts/check.sh").splitlines() if "pytest" in line and not line.startswith("#")]
    assert ran == [f'step "the offline tests" {code.strip()}',                                              # each whole, once, as a step
                   f'step "the offline tests of $tool" {code.strip().replace("uv run", 'uv run --directory "$tool"')}']


@example(README, "Checking a candidate offline")
def test_the_candidate_set(tmp_path, monkeypatch, capsys, code):
    monkeypatch.chdir(tmp_path)
    Path("candidate.json").write_text(code)
    [command] = re.findall(r"`tw-release (check-set [^`]+)`", read(README))
    release.main(command.split())
    assert capsys.readouterr().out == "Compatible release set\n"
    Path("candidate.json").write_text(code.replace('"tidewater-toolkit": "0.6.1"', '"tidewater-toolkit": "0.7.0"'))
    with pytest.raises(SystemExit) as stop:
        release.main(command.split())
    assert stop.value.code == 2


PLANS = [page for page in PAGES if page not in RECORDS and PLANNED_SET in code_blocks(read(page))]
CLAIMED |= {(page, *PLANNED_SET) for page in PLANS}


@pytest.mark.skipif(not PLANS, reason="no plan with a release set here, as in a public copy")
def test_the_planned_set_agrees_with_the_readme():
    [page] = PLANS
    planned = json.loads(code_blocks(read(page))[PLANNED_SET])
    candidate = json.loads(code_blocks(read(README))["Checking a candidate offline", 0])
    assert planned["contract"] == candidate["contract"]
    parts = {name: planned["parts"][name] for name in candidate["parts"]}
    release.check_set({**planned, "parts": parts, "requires": candidate["requires"]})


def test_the_changelog_headings_make_the_version_the_readme_says():
    after = {"Major, or minor before 1.0": ("2.0.0", "0.7.0"), "Minor": ("1.3.0", "0.7.0"), "Patch": ("1.2.4", "0.6.2")}
    table = rows("Preparing a Python release")
    assert len(table) == 3
    for heading, change in table:
        log = f"## Unreleased\n\n{heading.strip('`')}\n\n- A change\n"
        assert tuple(release._notes(log, old)[0] for old in ("1.2.3", "0.6.1")) == after[change], heading


DEB_PROJECT = """[project]
name = "tidewater-s3"
version = "1.2.3"
description = "Made-up tool"
license = "Apache-2.0"

[project.scripts]
tw-s3 = "example.cli:main"

"""


@pytest.fixture
def packaged(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(DEB_PROJECT + code_blocks(read(DEB))["In a tool's repository", 0])
    monkeypatch.chdir(tmp_path)
    return tmp_path


@example(DEB, "In a tool's repository")
def test_the_package_table(packaged, code):
    tool = deb.load(packaged)
    env = deb.service_env(tool)
    for line in ('TW_S3_SETTINGS="/etc/tidewater/s3/settings.toml"', 'TW_S3_STATE_DIR="/var/lib/tidewater/s3/state"',
                 'TW_S3_TOKEN_FILE="/var/lib/tidewater/s3/console.token"'):
        assert line in env.splitlines()
    also = read(DEB).split("\nAlso: ", 1)[1].split(" The repository needs", 1)[0]
    blocks = code_blocks(read(DEB))                                     # memory and on_demand have blocks of their own
    texts = (code, *(blocks["In a tool's repository", n] for n in (1, 2)))
    named = {key for text in texts for key in tomllib.loads(text)["tool"]["tidewater"]["deb"]}
    named |= set(re.findall(r"`([a-z_]+)`", also))
    assert named == {f.name for f in dataclasses.fields(deb.Tool)} - deb.NOT_IN_TABLE


@example(DEB, "In a tool's repository", 1)
def test_the_memory_table(packaged, code):
    project = packaged / "pyproject.toml"
    before = project.read_text()
    project.write_text(before + "\n" + code)
    left_out = deb.load(packaged)
    assert left_out.memory == {"max": "4G"}
    project.write_text(before + "\n" + code.replace("# high", "high"))         # the line that may be left out says the same
    given = deb.load(packaged)
    assert set(given.memory) == set(deb.MEMORY_LEAST)
    assert given.memory_limit == left_out.memory_limit == {"high": "4072M", "max": "4G"}


CLAIMED |= {(DEB, "Memory limit", n) for n in (1, 2)}


@example(DEB, "Memory limit")
def test_the_steps_for_another_memory_limit(packaged, code):
    """Read, not run: they change this computer's own systemd."""
    steps, tool = code_blocks(read(DEB)), deb.load(packaged)
    assert code == f"sudo systemctl edit {tool.package}\n"
    assert steps["Memory limit", 2] == f"sudo systemctl restart {tool.package}\n"
    head, *lines = steps["Memory limit", 1].splitlines()
    shipped = deb.render("service", deb.values(tool)).splitlines()
    own = dict(line.split("=") for line in lines)
    assert head == "[Service]" and list(own) == [line.split("=")[0] for line in shipped if line.startswith("Memory")]
    with (packaged / "pyproject.toml").open("a") as f:                         # numbers the package itself would take and make
        f.write(f'\n[tool.tidewater.deb.memory]\nmax = "{own["MemoryMax"]}"\n')
    assert deb.load(packaged).memory_limit == {"high": own["MemoryHigh"], "max": own["MemoryMax"]}


@example(DEB, "In a tool's repository", 2)
def test_the_second_service_table(packaged, code):
    files = tomllib.loads(code)["tool"]["tidewater"]["deb"]["on_demand"]
    units = {"service": "[Service]\nExecStart=/opt/tidewater/s3/bin/tw-s3 serve\nDynamicUser=yes\n",
             "socket": "[Socket]\nListenStream=21190\n\n[Install]\nWantedBy=sockets.target\n"}
    for kind, text in units.items():
        path = packaged / files[kind]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    with (packaged / "pyproject.toml").open("a") as f:
        f.write("\n" + code)
    assert deb.load(packaged).on_demand == files


@example(DEB, "In a tool's repository", 3)
def test_the_package_commands(packaged, monkeypatch, capsys, code):
    built, checked = [], []

    def build(tool, folder, arch, out, revision, nfpm):
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{tool.package}_{tool.version}-{revision}_{arch}.deb"
        path.touch()
        built.append(path.as_posix())
        return path

    monkeypatch.setattr(deb, "build", build)
    monkeypatch.setattr(deb, "check", checked.extend)
    for line in code.splitlines():
        words = shlex.split(line, comments=True)
        assert words[:3] == ["uv", "run", "tw-deb"]
        args = [a for w in words[3:] for a in (sorted(map(str, Path().glob(w))) if "*" in w else [w])]
        assert deb.main(args) == 0
    assert built == [f"dist/deb/tidewater-s3_1.2.3-1_{arch}.deb" for arch in ("amd64", "arm64")]
    assert [p.as_posix() for p in checked] == built
    assert "/opt/tidewater/s3" in capsys.readouterr().out


# ------------------------------------------------------------ the names the README gives

def members(module):
    """Every name a reader can use from a module: its own, its classes' fields and methods, its functions' options."""
    names = set(vars(module))
    for value in list(vars(module).values()):
        if getattr(value, "__module__", "").startswith("tidewater_toolkit"):
            if inspect.isclass(value):
                names |= set(dir(value)) | set(getattr(value, "__annotations__", {}))
                names |= set(re.findall(r"self\.(\w+)", inspect.getsource(value)))
            elif inspect.isfunction(value):
                names |= set(inspect.signature(value).parameters)
    return names


def test_the_module_table_names_every_module():
    there = {p.name.removesuffix(".py") for p in (ROOT / "src/tidewater_toolkit").iterdir()
             if not p.name.startswith("_")}
    table = re.findall(r"^\| `tidewater_toolkit\.(\w+)`", read(README), re.M)
    assert sorted(table) == sorted(there)


NOT_NAMES = {"plan_changes": {"summary"}}        # a field of the console's answer, not a name in the module


def helpers():
    body = read(README).split("\n## Public helpers\n", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^- \*\*(\w+)\*\* — (.*?)(?=^- |^#|\Z)", body, re.S | re.M)


@pytest.mark.parametrize("module, text", helpers(), ids=[m for m, _ in helpers()])
def test_public_helpers_are_there(module, text):
    home = importlib.import_module(f"tidewater_toolkit.{module}")
    known, gone = members(home) | NOT_NAMES.get(module, set()), []
    for quoted in re.findall(r"`([^`]+)`", text):
        path = re.match(r"[\w.]+", quoted)[0].split(".")
        try:                                                # a module of its own, like plan_words.plan_lines
            other = importlib.import_module(f"tidewater_toolkit.{path[0]}")
        except ModuleNotFoundError:
            other = None
        if other is not None and len(path) > 1:
            ok = all(part in members(other) for part in path[1:])
        else:
            ok = other is not None or all(part in known for part in path)
        if not ok:
            gone.append(quoted)
    assert gone == []


def test_the_environment_variables_are_read_by_the_code():
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src/tidewater_toolkit").rglob("*.py"))
    for page in (README, DEB):
        for name in set(re.findall(r"`(TIDEWATER_\w+)`", read(page))):
            assert f'"{name}"' in source, name


# ------------------------------------------------------------ the shared setup

SETUP = "docs/shared-setup.md"


@example(SETUP, "What a tool puts in its service")
def test_the_setup_example_answers_the_console(tmp_path, code):
    from types import SimpleNamespace

    from tidewater_toolkit.setup import Facts, Link, Record, sample_connection
    from tidewater_toolkit.testing import ACCOUNT
    names = {}
    exec(example_facts(), names)
    facts = names["FACTS"]
    assert isinstance(facts, Facts) and facts.ready is False
    Record(facts, tmp_path).save(Link(sample_connection(facts, "run", ACCOUNT)))
    settings = SimpleNamespace(state_dir=str(tmp_path), role_arn="", account_id="", regions=())
    tool = SimpleNamespace(use=lambda link: None, reload=lambda: None)
    names |= {"settings": settings, "tool": tool, "secret": "x" * 40}
    exec(code, names)
    assert names["aws"].role_arn.endswith(":role/tidewater-glue-tool")
    assert names["service"].setup.words()["level"] == "run" and names["service"].connect.where()["stack"] == "tidewater-glue"


@example(SETUP, "What a tool writes")
def example_facts(code):
    return code


# ------------------------------------------------------------ what a person can use

@example("docs/can-use.md", "What a tool writes")
def test_the_can_use_example_gives_one_person_their_own_rows(code):
    from types import SimpleNamespace

    from tidewater_toolkit import can_use
    from tidewater_toolkit.serve import AwsPerson
    from tidewater_toolkit.testing import ACCOUNT
    names = {}
    exec(code, names)
    rules, whole = can_use.read_rules({"Statement": [{"Effect": "Allow", "Action": "sqs:*", "Resource": "arn:aws:sqs:*:*:orders"}]}, "Queues", names["ACTIONS"].values())
    role = can_use.Role("Data", f"arn:aws:iam::{ACCOUNT}:role/Data", "ID", tuple(rules))
    reading = SimpleNamespace(roles={"Data": role}, queues=["orders", "payroll"], account=ACCOUNT, region="us-east-1", limits={}, read_at="2026-12-27T22:00:00Z")
    groups = {"g-1": ("Data", "Data team")}
    doc = names["answer"](AwsPerson("ana", ("g-1",), True), reading, groups)
    assert whole and [r["key"] for r in doc["rows"]] == ["orders"] and doc["complete"] is True
    assert doc["rows"][0]["comes_from"] == [{"how": "group", "id": "g-1", "name": "Data team"}]
    assert names["answer"](AwsPerson("ben", (), True), reading, groups)["rows"] == []
