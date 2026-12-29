"""Sizes, counts and durations in one format (measure.py), on pages, plans and messages too.

Made-up numbers from a seeded generator, so a failure repeats. Offline.
"""

from __future__ import annotations

import random
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from tidewater_toolkit import measure as N
from tidewater_toolkit import pages as P
from tidewater_toolkit import plan_changes
from tidewater_toolkit.naming import S3
from tidewater_toolkit.s3compat import LOCALSTACK
from tidewater_toolkit.s3compat.pages import bucket_list, overview
from tidewater_toolkit.tags import missing_words

SRC = Path(__file__).resolve().parents[1] / "src"
MINUS = N.MINUS
KB, MB, GB, TB, PB = N.KB, N.MB, N.GB, N.TB, N.PB


@pytest.mark.parametrize("value, text", [
    (None, "not known"), (0, "0 bytes"), (-0.0, "0 bytes"), (0.2, "under 1 byte"), (1, "1 byte"), (512, "512 bytes"),
    (1023, "1,023 bytes"), (1023.6, "1 KB"), (KB, "1 KB"), (1536, "1.5 KB"), (1.005 * MB, "1.01 MB"),
    (9.4 * GB, "9.4 GB"), (9.996 * GB, "10 GB"), (10.04 * GB, "10 GB"), (45.25 * GB, "45.3 GB"), (99.96 * GB, "100 GB"),
    (540 * GB, "540 GB"), (1000 * GB, "1,000 GB"), (1023.4 * GB, "1,023 GB"), (1023.6 * GB, "1 TB"), (1.81 * TB, "1.81 TB"),
    (2 * TB, "2 TB"), (1024 * TB, "1 PB"), (5000 * PB, "5,000 PB"), (-1.4 * GB, MINUS + "1.4 GB"),
])
def test_a_size_has_three_figures_and_the_unit_aws_bills_in(value, text):
    assert N.size(value) == text


@pytest.mark.parametrize("value, text", [
    (1.4 * GB, "+1.4 GB"), (-1.4 * GB, MINUS + "1.4 GB"), (0, "no change"), (0.3, "up under 1 byte"),
    (-0.3, "down under 1 byte"), (None, "not known"),
])
def test_a_change_in_size_has_its_sign(value, text):
    assert N.size(value, signed=True) == text


@pytest.mark.parametrize("args, kw, text", [
    ((0, "bucket"), {}, "0 buckets"), ((1, "bucket"), {}, "1 bucket"), ((2, "bucket"), {}, "2 buckets"),
    ((1234, "bucket"), {}, "1,234 buckets"), ((2, "policy", "policies"), {}, "2 policies"), ((1, "policy", "policies"), {}, "1 policy"),
    ((7, "day"), {}, "7 days"), ((1234,), {}, "1,234"), ((None, "bucket"), {}, "not known"),
    ((999_999, "object"), {}, "999,999 objects"), ((1_000_000, "object"), {}, "1 M objects"),
    ((2_350_000, "object"), {}, "2.4 M objects"), ((1_234_000_000, "object"), {}, "1,234 M objects"),
    ((2_350_001, "object"), {"exact": True}, "2,350,001 objects"), ((0.2, "query", "queries"), {}, "under 1 query"),
    ((1.4, "query", "queries"), {}, "1 query"), ((12, "object"), {"signed": True}, "+12 objects"),
    ((-1, "object"), {"signed": True}, MINUS + "1 object"), ((0, "object"), {"signed": True}, "no change"),
])
def test_a_count_agrees_with_its_noun(args, kw, text):
    assert N.count(*args, **kw) == text


@pytest.mark.parametrize("value, units, text", [
    (None, 2, "not known"), (0, 2, "0 seconds"), (0.04, 2, "under 0.1 seconds"), (0.4, 2, "0.4 seconds"), (1, 2, "1 second"),
    (2.45, 2, "2.5 seconds"), (9.96, 2, "10 seconds"), (12.3, 2, "12 seconds"), (59.6, 2, "1 minute"),
    (90, 2, "1 minute 30 seconds"), (300, 2, "5 minutes"), (3599.6, 2, "1 hour"), (3599, 1, "1 hour"),
    (7500, 2, "2 hours 5 minutes"), (7500, 1, "2 hours"), (86400, 2, "24 hours"), (47 * 3600 + 3599, 2, "2 days"),
    (3 * 86400 + 4 * 3600, 2, "3 days 4 hours"), (3 * 86400 + 4 * 3600, 1, "3 days"), (3 * 86400 + 60, 2, "3 days"),
    (1500 * 86400, 2, "1,500 days"), (timedelta(minutes=15), 2, "15 minutes"),
])
def test_a_duration_has_its_two_largest_units_in_words(value, units, text):
    assert N.duration(value, units=units) == text


def test_only_an_estimate_says_about():
    assert N.size(1.4 * GB, estimate=True) == "about 1.4 GB" and N.size(1.4049 * GB) == "1.4 GB"
    assert N.size(GB, estimate=True, signed=True) == "about +1 GB"
    assert N.count(1234, "object", estimate=True) == "about 1,234 objects"
    assert N.duration(300, estimate=True) == "about 5 minutes"
    assert N.size(0.5, estimate=True) == "estimated under 1 byte"
    assert N.duration(0.01, estimate=True) == "estimated under 0.1 seconds"
    for show in (N.size, N.count, N.duration):
        assert show(None, estimate=True) == "not known"


@pytest.mark.parametrize("bad", [True, "4", [1], float("nan"), float("inf"), float("-inf"), Decimal("NaN"), 1e300,
                                 10 ** 5000], ids=lambda v: type(v).__name__)
def test_what_is_not_a_number_is_refused_in_one_plain_line(bad):
    for show in (N.size, N.count, N.duration):
        with pytest.raises(N.MeasureError, match="^a (size|count|duration) must be") as e:
            show(bad)
        assert "\n" not in str(e.value) and len(str(e.value)) < 100


def test_a_negative_duration_and_other_units_are_refused():
    with pytest.raises(N.MeasureError, match="0 or more"):
        N.duration(-1)
    with pytest.raises(N.MeasureError, match="1 or 2"):
        N.duration(None, units=3)


@pytest.mark.parametrize("seed", range(40))
def test_any_number_reads_in_the_one_format_and_close_to_itself(seed):
    rng = random.Random(seed)
    figure = r"(\d\.\d{1,2}|\d\d\.\d|\d{1,3}|\d{1,3}(,\d{3})+)"
    units = {"byte": 1, "bytes": 1, "KB": KB, "MB": MB, "GB": GB, "TB": TB, "PB": PB}
    spans = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
    for _ in range(200):
        value = 10 ** rng.uniform(0, 17)
        text = N.size(value)
        assert re.fullmatch(rf"{figure} (KB|MB|GB|TB|PB)|[\d,]+ bytes|1 byte", text), (value, text)
        number, unit = text.split()
        assert abs(float(number.replace(",", "")) * units[unit] - value) <= max(0.5, value * 0.0051), (value, text)
        n = round(10 ** rng.uniform(0, 12))
        assert re.fullmatch(r"1 thing|[\d,]+ things|[\d,]+(\.\d)? M things", N.count(n, "thing")), n
        assert int(N.count(n, exact=True).replace(",", "")) == n
        seconds = 10 ** rng.uniform(0, 9)
        text = N.duration(seconds)
        parts = re.findall(r"([\d,.]+) (second|minute|hour|day)(s?)", text)
        assert " ".join(f"{a} {b}{c}" for a, b, c in parts) == text and 1 <= len(parts) <= 2, (seconds, text)
        assert all((a == "1") == (c == "") for a, _, c in parts), text
        back = sum(float(a.replace(",", "")) * spans[b] for a, b, _ in parts)
        assert abs(back / seconds - 1) < 0.06, (seconds, text)


def test_a_size_card():
    assert P.size_card("Data stored", 1.81 * TB, context="+1.4 GB this week") == \
        {"label": "Data stored", "value": "1.81", "unit": "TB", "context": "+1.4 GB this week"}
    assert P.size_card("Data stored", 3 * GB, estimate=True) == {"label": "Data stored", "value": "about 3", "unit": "GB"}
    assert P.size_card("Data stored", None) == {"label": "Data stored", "value": "not known"}


def test_pages_plans_and_messages_use_the_format():
    rows = [{"name": f"b-{i:04d}", "checks": []} for i in range(1234)]
    assert overview(LOCALSTACK, rows)["line"].startswith("1,234 buckets on ")
    assert bucket_list(LOCALSTACK, rows[:1])["line"] == "1 bucket"
    [change] = plan_changes.changes({"code": b"x"}, {"code": b"x" * 2048})
    assert "1 byte (" in str(change) and "2 KB (" in str(change)
    assert missing_words(["Owner"]).endswith("required tag") and missing_words(["Owner", "Team"]).endswith("required tags")
    assert "is 1 character over the" in S3.problem("a" * (S3.max_len + 1))


def test_numbers_put_together_by_hand_are_found():
    bad = ['f"{x / 1024:.1f} GB"', 'f"{n} bytes"', 'f"{s:.0f} min"', 'f"{n} rule(s)"', "f\"{n} day{'s' if n != 1 else ''}\"",
           "'' if n == 1 else 's'"]
    assert N.by_hand("\n".join(bad)) == [1, 2, 3, 4, 5, 6]
    assert N.by_hand('f"{n} buckets" + f"every {when} minutes" + f"{hour:02d}:{minute:02d}" + _days(s)') == []


def test_the_toolkit_formats_sizes_counts_and_durations_in_one_place_only():
    # tool_page.py stands alone: the console has the same file, word for word, and runs without the toolkit.
    files = [p for p in sorted(SRC.rglob("*.py")) if p.name not in ("measure.py", "tool_page.py")]
    found = {p.name: N.by_hand(p.read_text(encoding="utf-8")) for p in files}
    assert {k: v for k, v in found.items() if v} == {}
