"""The small shared functions several tools had a copy of. Each case is what one of those copies answered, so a tool that moves
to the shared one keeps its sentences. Offline, made-up data."""

from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from test_my_access import HANA, AccessTool, hdr, service
from tidewater_toolkit import serve, strict_json
from tidewater_toolkit.aws import RepeatedPage, causes, every_page
from tidewater_toolkit.dates import day_words, read_kept
from tidewater_toolkit.files import NotSaved, write_private
from tidewater_toolkit.measure import and_words, counted
from tidewater_toolkit.money import dollars
from tidewater_toolkit.plan_words import storage_words


def test_a_number_with_its_word():
    assert [counted(n, "bucket") for n in (0, 1, 2, 1234)] == ["0 buckets", "1 bucket", "2 buckets", "1,234 buckets"]
    assert counted(1234, "bucket", comma=False) == "1234 buckets"
    assert counted(3, "policy", "policies") == "3 policies" and counted(2_400_000, "file") == "2,400,000 files"
    assert [day_words(n) for n in (1, 30, 1200)] == ["1 day", "30 days", "1200 days"] and day_words(1200, comma=True) == "1,200 days"


def test_names_in_a_sentence():
    assert [and_words("abc"[:n]) for n in range(4)] == ["", "a", "a and b", "a, b and c"]
    assert and_words("abcde", most=3) == "a, b, c and 2 more" and and_words("abc", most=3) == "a, b and c"
    assert and_words("abcd", most=3) == "a, b, c and 1 more"
    assert and_words("abcd", most=3, spare_one=True) == "a, b, c and d"
    assert and_words("abcde", most=3, spare_one=True) == "a, b, c and 2 more"
    assert and_words("abcd", most=3, more="region") == "a, b, c and 1 more region"
    assert and_words("abcde", most=3, more="policy", more_many="policies") == "a, b, c and 2 more policies"
    assert and_words("abc", commas_only=True) == "a, b, c" and and_words("abcde", most=3, commas_only=True) == "a, b, c and 2 more"
    assert and_words(n for n in ("x", "y")) == "x and y"


def test_dollars():
    assert [dollars(v) for v in (0, 4.8, 1240, Decimal("35.5"), -3.1)] == ["$0.00", "$4.80", "$1,240.00", "$35.50", "-$3.10"]
    page = {"whole_from": 20, "zero": "$0", "minus": chr(0x2212)}
    assert [dollars(v, **page) for v in (0, 0.001, 4.8, 19.996, 1240.4)] == ["$0", "$0.00", "$4.80", "$20", "$1,240"]
    assert dollars(-35, **page) == chr(0x2212) + "$35" and dollars(-0.001, **page) == "$0.00"
    assert [dollars(v, tiny="less than a cent") for v in (0, 0.004, 0.005)] == ["$0.00", "less than a cent", "$0.01"]
    assert dollars(Decimal("70.00"), whole_from=0) == "$70"


def test_a_kept_time_read_back():
    at = datetime(2026, 12, 15, 2, 30, tzinfo=timezone.utc)
    assert read_kept("2026-12-15T02:30:00Z") == read_kept("2026-12-15T04:30:00+02:00") == read_kept("2026-12-15T02:30:00") == at
    assert read_kept("2026-12-15T04:30:00+02:00").utcoffset() == timedelta(hours=2)
    assert read_kept("2026-12-15T02:30:00", needs_zone=True) is None and read_kept("2026-12-15T02:30:00Z", needs_zone=True) == at
    assert [read_kept(v) for v in (None, "", "soon", 5, {}, "2026-13-01T00:00:00Z")] == [None] * 6


def test_an_error_and_its_causes():
    first, second, third = KeyError("a"), ValueError("b"), RuntimeError("c")
    third.__cause__, second.__context__ = second, first
    assert list(causes(third)) == [third, second, first] and list(causes(None)) == []
    first.__cause__ = third         # a circle ends
    assert list(causes(third)) == [third, second, first]


def lister(*pages):
    left, asked = list(pages), []

    def ask(**given):
        asked.append(given)
        return left.pop(0)
    return ask, asked


def test_every_page_of_a_listing():
    ask, asked = lister({"Contents": [1], "NextContinuationToken": "t"}, {"Contents": [2]})
    pages = every_page(ask, sent="ContinuationToken", got="NextContinuationToken", first={"StartAfter": "k"}, Bucket="demo")
    assert [p["Contents"] for p in pages] == [[1], [2]]
    assert asked == [{"Bucket": "demo", "StartAfter": "k"}, {"Bucket": "demo", "ContinuationToken": "t"}]
    ask, asked = lister({"NextToken": "t"}, {})
    next(every_page(ask))
    assert len(asked) == 1          # a page nobody wants is not asked for


def test_a_listing_that_does_not_end_is_an_error():
    with pytest.raises(RepeatedPage):
        list(every_page(lister({"NextToken": "t"}, {"NextToken": "t"})[0]))
    with pytest.raises(KeyError):
        list(every_page(lister({"NextToken": "t"}, {"NextToken": "t"})[0], repeated=KeyError("own")))
    marked = {"sent": "Marker", "more": "IsTruncated"}
    with pytest.raises(RepeatedPage):       # it says there is more, and not where
        list(every_page(lister({"IsTruncated": True})[0], **marked))
    assert len(list(every_page(lister({"IsTruncated": False, "Marker": "t"})[0], **marked))) == 1
    ask, asked = lister({"NextToken": "a"}, {"NextToken": "b"}, {})
    with pytest.raises(OverflowError):
        list(every_page(ask, most=2, too_many=OverflowError()))
    assert len(asked) == 2
    assert len(list(every_page(lister({"NextToken": "a"}, {})[0], most=2))) == 2


def test_a_private_file_is_whole_owner_only_and_at_its_own_name(tmp_path, monkeypatch):
    path, other = tmp_path / "key", tmp_path / "other"
    assert write_private(path, "one\r\n") and path.read_bytes() == b"one\r\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.chmod(0o400)
    assert write_private(path, b"two", mode=0o644) and path.read_bytes() == b"two" and stat.S_IMODE(path.stat().st_mode) == 0o644
    assert write_private(path, b"three", replace=False) is False and path.read_bytes() == b"two"
    other.write_text("theirs")
    path.unlink()
    path.symlink_to(other)
    assert write_private(path, "mine") and not path.is_symlink() and other.read_text() == "theirs"
    synced = []
    monkeypatch.setattr(os, "fsync", synced.append)
    write_private(path, "quick", wait=False)
    assert not synced and sorted(os.listdir(tmp_path)) == ["key", "other"]


def test_a_private_file_that_cannot_be_saved(tmp_path, monkeypatch):
    class Own(Exception):
        pass
    gone = tmp_path / "none" / "key"
    with pytest.raises(NotSaved, match="the connection could not be saved"):
        write_private(gone, "x", what="the connection")
    with pytest.raises(Own) as said:
        write_private(gone, "x", error=lambda e: Own(e.errno))
    assert isinstance(said.value.__cause__, FileNotFoundError)
    with pytest.raises(FileNotFoundError) as raw:
        write_private(gone, "x", error=lambda e: e)
    assert raw.value.__cause__ is None
    names = []

    def full(aside, real):
        names.append(os.path.basename(aside))
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(NotSaved):
        write_private(tmp_path / "key", "x", prefix=".key.")
    assert names[0].startswith(".key.") and os.listdir(tmp_path) == []


@pytest.mark.parametrize("body, kind", [
    (b"\xff", "not-text"), (b"{", "not-json"), (b'{"a": NaN}', "not-json"), (b'{"a": 1e999}', "not-json"),
    (b'{"a": ' + b"9" * 5000 + b"}", "not-json"), (b'{"a": ' + b"[" * 100 + b"]" * 100 + b"}", "too-deep"),
    (b'{"a": 1, "a": 2}', "twice"), (b"[]", "not-object")])
def test_a_body_that_is_not_strict_json(body, kind):
    with pytest.raises(strict_json.JsonRefused) as said:
        strict_json.read_object(body, words={kind: "own words"})
    assert said.value.kind == kind and str(said.value) == "own words"
    with pytest.raises(serve.HttpError) as answer:
        serve.json_body(body)
    assert answer.value.status == 400 and answer.value.message == strict_json.WORDS[kind]


def test_what_strict_json_takes():
    read = strict_json.read_object
    assert read(b"") == {} and read(b'{"a": "[[[", "b": 1.5}', deepest=1) == {"a": "[[[", "b": 1.5}
    assert read(b'{"a": 1, "a": 2}', twice=True) == {"a": 2}
    assert read(b'{"a": Infinity}', numbers=False) == {"a": float("inf")}
    assert serve._json(b'{"a": ' + b"[" * 200 + b"]" * 200 + b"}")["a"]       # the fixed addresses take what they always took


def test_storage_classes_in_words():
    assert storage_words("GLACIER_IR") == "Glacier Instant" and storage_words("NEW_ONE") == "NEW_ONE"


def test_end_user_services_answers_at_both_addresses():
    s = service()
    new, old = (s.handle("GET", path, hdr()) for path in (serve.SELF_SERVICE_PATH, serve.MY_ACCESS_PATH))
    assert new == old and new[0] == 200 and s.tool.given == [("my_access", (HANA,))] * 2
    assert s.handle("GET", serve.SELF_SERVICE_PATH, {})[0] == 401 and s.handle("POST", serve.SELF_SERVICE_PATH, hdr(), b"{}")[0] == 405
    assert service(type("Without", (AccessTool,), {"my_access": None})()).handle("GET", serve.SELF_SERVICE_PATH, hdr())[0] == 404
