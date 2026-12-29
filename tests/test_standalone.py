"""The kit is open: it imports nothing from Tidewater, uses no word an open tool may not use,
and holds no private details. testing.py holds the word list itself, so it is the one file not
checked for words."""

from pathlib import Path

from tidewater_toolkit import testing
from tidewater_toolkit.testing import closed_modules, closed_words, import_problems, scrub_problems, word_problems

ROOT = Path(__file__).resolve().parents[1]
SOURCES = sorted((ROOT / "src").rglob("*.py"))


def test_sources_found():
    assert len(SOURCES) >= 7


def test_imports_only_the_standard_library_boto3_and_itself():
    assert import_problems(SOURCES, {"boto3", "botocore", "tidewater_toolkit"}, closed_modules()) == []


def test_no_word_an_open_tool_may_not_use():
    texts = [p for p in SOURCES if p.name != "testing.py"] + [ROOT / "README.md", ROOT / "pyproject.toml"]
    assert word_problems(texts, closed_words()) == []


def test_the_list_outside_adds_names_of_more_than_one_word(tmp_path, monkeypatch):
    listed = tmp_path / "list.txt"
    listed.write_text("Kite Ledger\nkite-ledger\nZzyzx\n=Zorn Two\n\n", encoding="utf-8")
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", str(listed))
    with_list = closed_words(), closed_modules()
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", "")
    without = closed_words(), closed_modules()
    assert with_list == ([*without[0], "kite_ledger"], without[1] | {"kite_ledger"})
    assert "audit" in without[0] and "privacy" in without[1]
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", str(tmp_path / "not there"))
    assert (closed_words(), closed_modules()) == without


def test_the_names_the_lists_had_before_still_work():
    import tidewater_kit.testing as old
    from tidewater_toolkit.testing import ANY_LAYER_WORDS, PRIVATE_MODULES   # any name with this ending
    assert ANY_LAYER_WORDS == old.ANY_LAYER_WORDS == closed_words() and PRIVATE_MODULES == old.PRIVATE_MODULES == closed_modules()
    assert not hasattr(testing, "ANY_OTHER_NAME")


def test_no_private_details():
    assert scrub_problems([*SOURCES, ROOT / "README.md", *sorted((ROOT / "tests").rglob("*.py"))]) == []


def test_scrub_finds_what_it_should(tmp_path):
    f = tmp_path / "leak.py"
    # Built here, so this file itself holds none of them.
    leaks = ["2109876" + "54321", "someone" + "@mail.test.org", "AKIA" + "A" * 16, "10.1" + ".2.3"]
    f.write_text("".join(f'v = "{leak}"\n' for leak in leaks) + 'ok = "111122223333 x@example.com"\n')
    found = scrub_problems([f])
    assert [p.split(" holds ")[1] for p in found] == ["an AWS account ID", "an email address",
                                                       "an AWS access key ID", "a private network address"]
