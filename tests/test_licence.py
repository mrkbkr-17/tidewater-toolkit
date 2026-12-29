"""The licence of the toolkit and of each tool in tools/, and what a package's copyright file says of it."""

import hashlib
import re
import tomllib
from pathlib import Path

import pytest

from tidewater_toolkit import deb

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = [ROOT, *sorted(file.parent for file in ROOT.glob("tools/*/pyproject.toml"))]   # a public copy may have no tools
FSL = "FSL-1.1-ALv2"
# The text of https://fsl.software as fetched on 2026-12-28, with its own places for the year and the owner.
PUBLISHED = "36b6082235c0a2105174927fc57cc6ae9c41f45a08af2bdcaee18a8dace56177"
LICENSE = (ROOT / "LICENSE").read_text(encoding="utf-8")
OWNER = deb.OWNER_LINE.search(LICENSE)[0]


def tool(folder, licence):
    (folder / "pyproject.toml").write_text(f"""[project]
name = "tidewater-demo"
version = "1.2.3"
description = "Shows how a tool is packaged"
license = "{licence}"
scripts = {{tw-demo = "tidewater_demo.cli:main"}}

[tool.tidewater.deb]
summary = "Made-up tool"
maintainer = "Example Packager <packages@example.com>"
serve = ["tw-demo", "serve"]
""", encoding="utf-8")
    return deb.load(folder)


def copyright_file(folder, licence, revision="1"):
    deb.stage(tool(folder, licence), folder, folder / "root", when=1_700_000_000, revision=revision)
    return (folder / "root/usr/share/doc/tidewater-demo/copyright").read_text(encoding="utf-8")


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda f: f.name)
def test_each_has_the_published_text_and_says_so(folder):
    text = (folder / "LICENSE").read_text(encoding="utf-8")
    assert text == LICENSE and deb.NO_OWNER not in text
    template = text.replace(OWNER, "Copyright ${year} ${licensor name}")
    assert hashlib.sha256(template.encode()).hexdigest() == PUBLISHED
    project = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == FSL and project["license-files"] == ["LICENSE", "NOTICE"]
    notice = (folder / "NOTICE").read_text(encoding="utf-8")
    assert OWNER in notice.splitlines() and FSL in notice


def test_a_package_has_its_tools_own_licence_in_full(tmp_path):
    (tmp_path / "LICENSE").write_text(LICENSE, encoding="utf-8")
    said = copyright_file(tmp_path, FSL)
    assert f"\nCopyright:\n {OWNER}\nLicense: {FSL}\n" in said
    terms = said.split(f"\nLicense: {FSL}\n")[1]
    assert re.sub(r"(?m)^ \.?", "", terms) == LICENSE          # word for word, set in as the format wants it


def test_a_tool_under_apache_keeps_the_file_it_had(tmp_path):
    said = copyright_file(tmp_path, "Apache-2.0")
    assert said.endswith("\nCopyright: 2023 the tidewater-demo authors\nLicense: Apache-2.0\n") and "Functional" not in said


def test_a_licence_without_its_text_or_owner_makes_no_package(tmp_path):
    with pytest.raises(deb.DebError, match="no LICENSE file"):
        copyright_file(tmp_path, FSL)
    (tmp_path / "LICENSE").write_text("Apache License\n\n   Copyright [yyyy] [name of copyright owner]\n", encoding="utf-8")
    with pytest.raises(deb.DebError, match="must be the text of FSL"):
        copyright_file(tmp_path, FSL)
    (tmp_path / "LICENSE").write_text(LICENSE.replace(OWNER, f"Copyright 2026 {deb.NO_OWNER}"), encoding="utf-8")
    with pytest.raises(deb.DebError, match="only a try can be built"):
        copyright_file(tmp_path, FSL, "2")
    assert deb.NO_OWNER in copyright_file(tmp_path, FSL, "2+try1")
