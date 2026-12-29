"""README's Upgrading section and SECURITY.md stay true: links lead somewhere, the example's range and tag agree,
and no personal address is given as the way to report. Offline: reads files only."""

from pathlib import Path
import re
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def upgrading():
    return read("README.md").split("\n## Upgrading\n", 1)[1].split("\n## ", 1)[0]


def anchors(name):
    heads = re.findall(r"^#+ (.+)$", read(name), re.M)
    return {re.sub(r"[^\w\- ]", "", head.lower()).replace(" ", "-") for head in heads}


@pytest.mark.parametrize("body", [upgrading, lambda: read("SECURITY.md")], ids=["upgrading", "security"])
def test_links_lead_somewhere(body):
    links = re.findall(r"\]\(([^)]+)\)", body())
    assert links
    for link in links:
        name, _, anchor = link.partition("#")
        assert (ROOT / name).is_file(), link
        assert not anchor or anchor in anchors(name), link


def test_the_example_range_and_tag_name_the_same_release():
    block = re.search(r"```toml\n(.*?)```", upgrading(), re.S).group(1)
    example = tomllib.loads(block)
    low, high = re.fullmatch(r"tidewater-toolkit>=(\d+\.\d+),<(\d+\.\d+)", example["dependencies"][0]).groups()
    tag = example["tool"]["uv"]["sources"]["tidewater-toolkit"]["tag"]
    assert tag.startswith(f"v{low}.")
    assert int(high.split(".")[1]) == int(low.split(".")[1]) + 1


def test_security_says_how_to_report_and_gives_no_address():
    body = read("SECURITY.md")
    assert "Report a vulnerability" in body and "## What we promise" in body
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", body)
