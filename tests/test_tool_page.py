"""A tool's own page: the check that the build and a console share, and the field and pictures a build makes. Offline."""

import copy
import json
import shutil
import struct
import subprocess
import zlib

import pytest

from test_deb_build import built, folder, programs  # noqa: F401 (fixtures)
from tidewater_toolkit import deb, tool_page

PACKAGE, VERSION = "tidewater-demo", "1.2.3-1"
SOURCE = {
    "v": 1, "name": "Tidewater Demo", "title": "Made-up title", "lead": "It’s about $27 a month, $HOME included.", "color": "#12305e",
    "shots": [{"name": "servers", "label": "Your servers", "alt": "A list of servers"}],
    "groups": [{"title": "Stay safe", "features": [{"title": "Look", "text": "See it all.", "level": "View"},
                                                   {"title": "Close", "text": "With a button.", "level": "Manage", "off": True}]}],
    "levels": [{"title": "View", "text": "It only looks."}, {"title": "Manage", "text": "It also changes things."}],
    "which": "Only what has the tag."}


def png(width=4, height=3) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = zlib.compress((b"\0" + b"\x12\x30\x5e" * width) * height)
    return tool_page.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", rows) + chunk(b"IEND", b"")


@pytest.fixture
def tool(folder):  # noqa: F811
    (folder / "page/shots").mkdir(parents=True)
    (folder / "page/shots/servers.png").write_bytes(png())
    (folder / "page/page.json").write_text(json.dumps(SOURCE, ensure_ascii=False), encoding="utf-8")
    return folder


def changed(page, path, value):
    """A copy of page with one value set; path is like "groups.0.title"."""
    page = copy.deepcopy(page)
    *way, last = [int(step) if step.isdigit() else step for step in path.split(".")]
    at = page
    for step in way:
        at = at[step]
    at[last] = value
    return page


def test_what_the_build_writes_is_what_the_console_reads(tool):
    line, pictures = tool_page.from_folder(tool, PACKAGE, VERSION)
    assert line.isascii() and "\n" not in line and "$" not in line
    page = tool_page.read(line, PACKAGE, VERSION)
    assert page["lead"] == SOURCE["lead"] and page["groups"] == SOURCE["groups"]
    [shot] = page["shots"]
    assert shot["path"] == "pages/tidewater-demo/1.2.3-1/servers.png" and (shot["width"], shot["height"]) == (4, 3)
    assert "name" not in shot
    assert tool_page.picture_matches(pictures[shot["path"]], shot)
    assert not tool_page.picture_matches(png(5), shot) and not tool_page.picture_matches(b"<html>", shot)
    assert tool_page.read(line, PACKAGE, "1.2.3-2") is None  # another version's pictures


def test_a_tick_in_the_setup_and_the_tools_own_intro_and_how(tool):
    page = json.loads(tool_page.from_folder(tool, PACKAGE, VERSION)[0])
    ticked = {"title": "Make one", "text": "If you have none.", "tick": True}   # no level is needed
    page["groups"][0]["features"] += [ticked, {**ticked, "level": "Manage"}]
    page |= {"intro": "The label shows which part you need.", "how": {"title": "It has two parts", "text": "You choose one or both."}}
    assert tool_page.read(json.dumps(page), PACKAGE, VERSION) == page


def test_with_one_level_a_feature_needs_none(tool):
    page = json.loads(tool_page.from_folder(tool, PACKAGE, VERSION)[0])
    page["groups"][0]["features"] = [{"title": "Look", "text": "See it all."}]
    assert tool_page.read(json.dumps(page), PACKAGE, VERSION) is None  # two levels: which one it needs must be said
    page["levels"] = page["levels"][:1]
    assert tool_page.read(json.dumps(page), PACKAGE, VERSION) == page
    page["groups"][0]["features"][0]["level"] = "Manage"  # a level that is given must still be the page's own
    assert tool_page.read(json.dumps(page), PACKAGE, VERSION) is None


def test_a_features_own_label(tool):
    page = json.loads(tool_page.from_folder(tool, PACKAGE, VERSION)[0])
    page["groups"][0]["features"][0]["label"] = "Large ones only"
    assert tool_page.read(json.dumps(page), PACKAGE, VERSION) == page


def test_an_unknown_key_is_left_out(tool):
    page = json.loads(tool_page.from_folder(tool, PACKAGE, VERSION)[0])
    assert tool_page.check({**page, "later": [1]}, PACKAGE, VERSION) == page


@pytest.mark.parametrize("path, value", [
    ("v", 2), ("v", True), ("name", ""), ("title", 3), ("lead", "x" * 301), ("lead", "a <b>word</b>"), ("which", "see https://example.com"),
    ("which", "two\nlines"), ("color", "#fff"), ("color", "#8899aa"), ("groups", []), ("groups", SOURCE["groups"] * 9),
    ("groups.0.features", SOURCE["groups"][0]["features"] * 7), ("groups.0.features.0.level", "Admin"), ("groups.0.features.0.off", 1),
    ("groups.0.features.0.tick", "yes"), ("groups.0.features.1.tick", True), ("groups.0.features.0", {"title": "Look", "text": "See it all."}),
    ("groups.0.features.0.label", ""), ("groups.0.features.0.label", "x" * 31), ("groups.0.features.0.label", True),
    ("intro", ""), ("intro", "a <b>word</b>"), ("how", "It has two parts"), ("how", {"title": "It has two parts"}),
    ("levels", None), ("shots.0.path", "pages/tidewater-demo/1.2.3-1/../x.png"), ("shots.0.path", "https://example.com/x.png"),
    ("shots.0.sha256", "ab"), ("shots.0.width", 0), ("shots.0.alt", None), ("shots", {}),
])
def test_one_wrong_value_and_the_page_is_not_used(tool, path, value):
    page = json.loads(tool_page.from_folder(tool, PACKAGE, VERSION)[0])
    assert tool_page.read(json.dumps(page), PACKAGE, VERSION) == page
    assert tool_page.read(json.dumps(changed(page, path, value)), PACKAGE, VERSION) is None


@pytest.mark.parametrize("field", ["", "{", "[]", "null", "[" * 20_000, " " * 40_000 + "{}"])
def test_a_broken_field_is_not_used(field):
    assert tool_page.read(field, PACKAGE, VERSION) is None


@pytest.mark.parametrize("path, value, words", [
    ("shots.0.name", "gone", "no picture page/shots/gone.png"), ("shots.0.name", "../x", "shots 1, name"),
    ("shots", SOURCE["shots"] * 4, "shots: expected a list of 0 to 3"), ("groups.0.features.1.text", "", "groups 1, features 2, text"),
    ("levels", [{"title": "View", "text": "é" * 300}] * 40 + SOURCE["levels"], "larger than 32 KB"),
])
def test_a_wrong_page_stops_the_build(tool, programs, tmp_path, path, value, words):  # noqa: F811
    (tool / "page/page.json").write_text(json.dumps(changed(SOURCE, path, value)))
    with pytest.raises(deb.DebError, match=words):
        built(tool, tmp_path)
    assert programs.calls() == []


@pytest.mark.parametrize("data, words", [(b"GIF89a", "not a PNG"), (png() + b"\0" * tool_page.MAX_PICTURE, "larger than 400 KB")])
def test_a_wrong_picture_stops_the_build(tool, data, words):
    (tool / "page/shots/servers.png").write_bytes(data)
    with pytest.raises(tool_page.PageError, match=words):
        tool_page.from_folder(tool, PACKAGE, VERSION)


def test_the_build_puts_the_field_in_and_the_pictures_beside(tool, programs, tmp_path):  # noqa: F811
    made = built(tool, tmp_path, revision="2")
    line = next(line for line in made["config"].splitlines() if line.startswith("  fields: "))
    field = json.loads(line.removeprefix("  fields: "))[tool_page.FIELD]
    [shot] = tool_page.read(field, PACKAGE, "1.2.3-2")["shots"]
    assert (made["target"].parent / shot["path"]).read_bytes() == png()


def test_a_tool_without_a_page_builds_as_before(folder, programs, tmp_path):  # noqa: F811
    assert "  fields: {}" in built(folder, tmp_path)["config"].splitlines()
    assert [path.name for path in (tmp_path / "out").iterdir()] == ["tidewater-demo_1.2.3-1_arm64.deb"]


@pytest.mark.skipif(not (shutil.which("nfpm") and shutil.which("dpkg-deb")), reason="needs the real nfpm and dpkg-deb")
def test_the_real_nfpm_keeps_the_field_as_it_is(tool, tmp_path):
    root, scripts = tmp_path / "root", tmp_path / "scripts"
    for path in (root / "usr", scripts):
        path.mkdir(parents=True)
    (root / "usr/file").write_text("x")
    for name in deb.SCRIPTS:
        (scripts / name).write_text("#!/bin/sh\n")
    line, _ = tool_page.from_folder(tool, PACKAGE, VERSION)
    (tmp_path / "nfpm.yaml").write_text(deb.nfpm_config(deb.load(tool), "amd64", root, scripts, "1", line))
    target = tmp_path / "demo.deb"
    subprocess.run(["nfpm", "package", "--config", tmp_path / "nfpm.yaml", "--packager", "deb", "--target", target], check=True,
                   capture_output=True)
    given = subprocess.run(["dpkg-deb", "--field", target, tool_page.FIELD], check=True, capture_output=True, text=True).stdout
    assert given.strip() == line
