"""Dates, times and periods in one format (dates.py), and in a plan's before and after.

Made-up times from a seeded generator, so a failure repeats. Offline.
"""

from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from tidewater_toolkit import dates as D
from tidewater_toolkit import plan_changes

SRC = Path(__file__).resolve().parents[1] / "src"
UTC = timezone.utc
NY, PARIS, KOLKATA, SHANGHAI = map(ZoneInfo, ("America/New_York", "Europe/Paris", "Asia/Kolkata", "Asia/Shanghai"))
NOW = datetime(2026, 12, 17, 14, 0, tzinfo=NY)


def ny(*parts):
    return datetime(*parts, tzinfo=NY)


@pytest.mark.parametrize("at, text", [
    ("2026-12-17", "Dec 17"), (date(2026, 12, 1), "Dec 1"), ("2026-06-20", "Jun 20"), ("2026-06-19", "Jun 19 2026"),
    ("2025-12-17", "Dec 17 2025"), ("2027-01-05", "Jan 5"), ("2027-12-17", "Dec 17 2027"), (None, "not known"),
    ("2026-12-17T03:00:00Z", "Dec 16"),        # still the evening before in New York
])
def test_a_day(at, text):
    assert D.day(at, now=NOW, tz=NY) == text


def test_a_plain_date_is_the_same_day_in_every_zone():
    for tz in (NY, PARIS, KOLKATA, ZoneInfo("Pacific/Kiritimati"), ZoneInfo("Pacific/Pago_Pago")):
        assert D.day("2026-12-17", now=NOW, tz=tz) == D.when("2026-12-17", now=NOW, tz=tz) == "Dec 17"


@pytest.mark.parametrize("at, tz, text", [
    ("2026-12-17T14:05:59Z", NY, "Dec 17 09:05 ET"), ("2026-12-17T14:05", NY, "Dec 17 09:05 ET"),
    ("2026-12-17 14:05:00+0000", UTC, "Dec 17 14:05 UTC"), (datetime(2026, 12, 17, 14, 5), PARIS, "Dec 17 15:05 CET"),
    ("2026-12-17T14:05:00.123456Z", KOLKATA, "Dec 17 19:35 IST"), ("2025-07-04T16:00:00Z", NY, "Jul 4 2025 12:00 ET"),
    (None, NY, "not known"),
])
def test_a_moment(at, tz, text):
    assert D.when(at, now=NOW, tz=tz) == text


@pytest.mark.parametrize("tz, name", [
    (UTC, "UTC"), (NY, "ET"), (ZoneInfo("America/Chicago"), "CT"), (ZoneInfo("America/Denver"), "MT"),
    (ZoneInfo("America/Los_Angeles"), "PT"), (PARIS, "CET"), (SHANGHAI, "UTC+8"),
    (timezone(timedelta(hours=5, minutes=30)), "UTC+5:30"), (timezone(timedelta(hours=-3)), "UTC-3"),
    (timezone(timedelta(0)), "UTC"), (ZoneInfo("America/Sao_Paulo"), "UTC-3"),
    (timezone(timedelta(hours=-5), "Eastern Standard Time"), "UTC-5"),
])
def test_zones(tz, name):
    assert D.zone(NOW.astimezone(tz)) == name


def test_this_machines_own_zone_is_the_default():
    assert D.when(NOW, now=NOW) == D.when(NOW, now=NOW, tz=NOW.astimezone().tzinfo)
    assert D.day(datetime.now(UTC)) == D.day(datetime.now().astimezone())


@pytest.mark.parametrize("at, text", [
    (ny(2026, 12, 17, 2, 30), "last night 02:30 ET"), (ny(2026, 12, 16, 22, 0), "last night 22:00 ET"),
    (ny(2026, 12, 16, 20, 0), "last night 20:00 ET"), (ny(2026, 12, 16, 19, 59), "yesterday 19:59 ET"),
    (ny(2026, 12, 16, 2, 30), "yesterday 02:30 ET"), (ny(2026, 12, 17, 5, 0), "this morning 05:00 ET"),
    (ny(2026, 12, 17, 11, 59), "this morning 11:59 ET"), (ny(2026, 12, 17, 12, 0), "today 12:00 ET"),
    (ny(2026, 12, 17, 22, 0), "today 22:00 ET"), (ny(2026, 12, 18, 2, 30), "tomorrow 02:30 ET"),
    (ny(2026, 12, 15, 23, 0), "Dec 15 23:00 ET"), (ny(2026, 12, 19, 1, 0), "Dec 19 01:00 ET"),
    ("2026-12-17", "today"), ("2026-12-16", "yesterday"), ("2026-12-18", "tomorrow"), ("2026-12-15", "Dec 15"),
    (None, "not known"),
])
def test_near_now_in_words(at, text):
    assert D.recent(at, now=NOW, tz=NY) == text


def test_last_night_is_said_only_once_the_night_is_over():
    at = ny(2026, 12, 16, 23, 0)
    assert D.recent(at, now=ny(2026, 12, 16, 23, 30), tz=NY) == "today 23:00 ET"
    assert D.recent(at, now=ny(2026, 12, 17, 1, 0), tz=NY) == "yesterday 23:00 ET"
    assert D.recent(at, now=ny(2026, 12, 17, 5, 0), tz=NY) == "last night 23:00 ET"
    assert D.recent(ny(2026, 12, 17, 4, 0), now=ny(2026, 12, 17, 1, 0), tz=NY) == "today 04:00 ET"    # still to come


@pytest.mark.parametrize("back, text", [
    (timedelta(0), "just now"), (timedelta(seconds=59.9), "just now"), (timedelta(seconds=60), "1 minute ago"),
    (timedelta(minutes=12, seconds=59), "12 minutes ago"), (timedelta(minutes=59, seconds=59), "59 minutes ago"),
    (timedelta(hours=1), "1 hour ago"), (timedelta(hours=3, minutes=59), "3 hours ago"),
    (timedelta(hours=47, minutes=59), "47 hours ago"), (timedelta(hours=48), "2 days ago"),
    (timedelta(days=94, hours=23), "94 days ago"), (timedelta(days=1200), "1,200 days ago"),
    (timedelta(seconds=-59), "just now"), (timedelta(minutes=-1), "in 1 minute"), (timedelta(hours=-3), "in 3 hours"),
    (timedelta(days=-2), "in 2 days"),
])
def test_how_long_ago(back, text):
    at = NOW.astimezone(UTC) - back
    assert D.ago(at, now=NOW) == D.ago(at.astimezone(NY), now=NOW, tz=NY) == text
    assert D.ago(at.isoformat(), now=NOW.isoformat(), tz=KOLKATA) == text      # the zone changes nothing


@pytest.mark.parametrize("at, text", [
    ("2026-12-17", "today"), ("2026-12-16", "yesterday"), ("2026-12-15", "2 days ago"), ("2026-09-14", "94 days ago"),
    (date(2023, 9, 5), "1,199 days ago"), ("2026-12-18", "tomorrow"), ("2026-12-20", "in 3 days"), (None, "not known"),
])
def test_how_long_ago_a_plain_date_was(at, text):
    assert D.ago(at, now=NOW, tz=NY) == text


def test_how_long_ago_counts_time_passed_and_a_plain_date_by_the_zones_day():
    for tz in (None, NY, PARIS):
        assert D.ago(ny(2026, 11, 1, 0, 30), now=ny(2026, 11, 1, 3, 30), tz=tz) == "4 hours ago"     # clocks back
        assert D.ago(ny(2026, 3, 8, 0, 30), now=ny(2026, 3, 8, 3, 30), tz=tz) == "2 hours ago"       # and forward
    late = "2026-12-18T03:00:00Z"                   # Dec 17 22:00 in New York, Dec 18 in Paris
    assert D.ago("2026-12-17", now=late, tz=NY) == "today"
    assert D.ago("2026-12-17", now=late, tz=PARIS) == "yesterday"
    assert D.ago(datetime(2026, 12, 17, 16, 0), now=NOW) == "3 hours ago"       # no zone named is UTC
    assert D.ago(datetime.now(UTC) - timedelta(hours=5, seconds=30)) == "5 hours ago"
    with pytest.raises(D.DateError, match="a date must be like"):
        D.ago("3 hours ago", now=NOW)
    with pytest.raises(D.DateError, match="now must be a moment"):
        D.ago(NOW, now="2026-12-17")


@pytest.mark.parametrize("value, text, short", [
    ("2026-12", "December", "Dec"), ("2026-07", "July", "Jul"), ("2026-06", "June 2026", "Jun 2026"),
    ("2025-12", "December 2025", "Dec 2025"), (date(2027, 1, 9), "January", "Jan"),
    ("2027-01-01T02:00:00Z", "December", "Dec"), (None, "not known", "not known"),
])
def test_a_month(value, text, short):
    assert D.month(value, now=NOW, tz=NY) == text
    assert D.month(value, now=NOW, tz=NY, short=True) == short


def test_a_range_of_months():
    def said(a, b, **kw):
        return D.months(a, b, now=NOW, tz=NY, **kw)
    assert said("2026-10", "2026-12") == "October to December"
    assert said("2025-12", "2026-11") == "December 2025 to November 2026"
    assert said("2026-01", "2026-12", short=True) == "Jan to Dec 2026"
    assert said("2026-12", "2026-12") == "December"
    assert said(None, "2026-12") == "not known"
    with pytest.raises(D.DateError, match="end after it starts"):
        said("2026-12", "2026-11")


@pytest.mark.parametrize("start, end, text", [
    ("2026-12-01", "2026-12-15", "Dec 1 to 15"), ("2026-12-15", "2026-12-15", "Dec 15"),
    ("2026-11-28", "2026-12-04", "Nov 28 to Dec 4"), ("2026-12-28", "2027-01-03", "Dec 28 2026 to Jan 3 2027"),
    ("2025-12-01", "2025-12-15", "Dec 1 to 15 2025"), ("2025-10-28", "2025-11-04", "Oct 28 to Nov 4 2025"),
    (ny(2026, 12, 17, 9, 5), ny(2026, 12, 17, 11, 30), "Dec 17 09:05 to 11:30 ET"),
    (ny(2026, 12, 16, 22, 0), ny(2026, 12, 17, 2, 30), "Dec 16 22:00 to Dec 17 02:30 ET"),
    (ny(2026, 12, 17, 9, 5), ny(2026, 12, 17, 9, 5, 30), "Dec 17 09:05 ET"),
    (ny(2025, 12, 31, 22, 0), ny(2026, 1, 1, 2, 0), "Dec 31 2025 22:00 to Jan 1 2026 02:00 ET"),
    ("2026-12-01", None, "not known"), (None, "2026-12-01", "not known"),
])
def test_a_range(start, end, text):
    assert D.span(start, end, now=NOW, tz=NY) == text


def test_a_range_over_the_day_the_clocks_change():
    assert D.span("2026-10-24T10:00:00Z", "2026-10-26T10:00:00Z", now=NOW, tz=PARIS) == \
        "Oct 24 12:00 CEST to Oct 26 11:00 CET"
    assert D.span("2026-10-31T10:00:00Z", "2026-11-02T10:00:00Z", now=NOW, tz=NY) == "Oct 31 06:00 to Nov 2 05:00 ET"
    # 01:30 comes twice that night: the range is an hour long, and is not shown as one moment.
    assert D.span("2026-10-25T00:30:00Z", "2026-10-25T01:30:00Z", now=NOW, tz=PARIS) == "Oct 25 02:30 CEST to 02:30 CET"


def test_a_range_that_is_not_one():
    for start, end, why in [("2026-12-15", "2026-12-01", "end after"), ("2026-12-15", NOW, "one of each"),
                            (NOW, NOW - timedelta(hours=1), "end after")]:
        with pytest.raises(D.DateError, match=why):
            D.span(start, end, now=NOW, tz=NY)


def test_exact_is_never_shortened():
    assert D.exact("2026-12-17T09:05:07-05:00") == "Dec 17 2026 14:05:07 UTC"
    assert D.exact("2026-12-17T09:05:07.250Z") == "Dec 17 2026 09:05:07.25 UTC"
    assert D.exact("2026-12-17") == "Dec 17 2026" and D.exact(None) == "not known"
    assert D.exact_text("2026-12-17T09:05:07Z") == "Dec 17 2026 09:05:07 UTC"
    for text in ("2026-12-17", "2026-12-17T09:05:07", "2026-13-17T09:05:07Z", "made 2026-12-17T09:05:07Z", "2026", ""):
        assert D.exact_text(text) == text


@pytest.mark.parametrize("bad", ["", "yesterday", "17:46", "2026-13-01", "2026-02-30", "2026-12-17T25:00:00Z",
                                 "20261217", "2026-W51-4", "12/17/2026", "2026-12-17T09:05:00Zjunk", 1797500000, 1.5, True, []])
def test_what_is_no_date_is_refused_in_plain_words(bad):
    for show in (D.day, D.when, D.recent, D.month):
        with pytest.raises(D.DateError, match="^a (date|month) must be "):
            show(bad, now=NOW, tz=NY)


def test_the_ends_of_the_calendar_and_a_wrong_now():
    with pytest.raises(D.DateError, match="ordinary"):
        D.when(datetime.min.replace(tzinfo=UTC), now=NOW, tz=NY)
    with pytest.raises(D.DateError, match="whole day"):
        D.day("2026-12-17", now="2026-12-17", tz=NY)
    with pytest.raises(D.DateError, match="like 2026-12"):
        D.month("2026-13", now=NOW, tz=NY)


@pytest.mark.parametrize("seed", range(20))
def test_any_moment_reads_in_the_one_format_and_back(seed):
    rng = random.Random(seed)
    mon = "|".join(m[:3] for m in D.MONTHS)
    for _ in range(100):
        tz = rng.choice((UTC, NY, PARIS, KOLKATA, SHANGHAI))
        now = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=rng.randrange(525600))
        at = now + timedelta(minutes=rng.randrange(-600000, 600000))
        here, today = at.astimezone(tz), now.astimezone(tz)
        found = re.fullmatch(rf"({mon}) (\d\d?)( \d{{4}})? (\d\d:\d\d) ([A-Z]{{2,5}}|UTC\+8)", D.when(at, now=now, tz=tz))
        assert found, (at, now)
        assert (found[1], int(found[2]), found[4]) == (D.MONTHS[here.month - 1][:3], here.day, f"{here:%H:%M}")
        # Without a year, the nearest day of that name is the right one.
        assert bool(found[3]) == (abs((here.date() - today.date()).days) > 180)
        near = now + timedelta(minutes=rng.randrange(-4320, 4320))
        text, gap = D.recent(near, now=now, tz=tz), (near.astimezone(tz).date() - today.date()).days
        words = {-1: "yesterday|last night", 0: "today|this morning|last night", 1: "tomorrow"}.get(gap, mon)
        assert re.match(rf"({words}) ", text), (near, now, text)
        if near > now:
            assert not text.startswith(("last night", "this morning", "yesterday")), (near, now, text)
        a, b = sorted((at.date(), near.date()))
        assert D.span(a, b, now=now, tz=tz).count(" to ") == (a != b)


def test_a_plans_before_and_after_uses_the_format():
    a = datetime(2026, 1, 2, tzinfo=UTC)
    [c] = plan_changes.changes({"ends": a}, {"ends": "2026-01-02T00:00:01Z"})
    assert c.line == "Ends: from Jan 2 2026 00:00:00 UTC to Jan 2 2026 00:00:01 UTC"
    assert c.after == '"2026-01-02T00:00:01Z"'         # whole values stay as they are
    assert plan_changes.changes({"ends": a}, {"ends": a.isoformat()}) == []
    [c] = plan_changes.changes({"version": "2012-10-17"}, {"version": "2008-10-17"})
    assert c.line == "Version: from 2012-10-17 to 2008-10-17"     # a policy's version is not a day


def test_dates_put_together_by_hand_are_found():
    bad = ['t.strftime("%b %d")', 'f"{t:%B %Y}"', 'f"{t:%Y-%m-%d}"', "calendar.month_name[3]", "time.ctime(t)",
           '("Jan", "Feb", "Mar")', 'f"last night {hm}"', 't.strftime("%I:%M %p")', 'f"yesterday at {hm}"',
           'f"{n:,} days ago"', 'f"{secs / 60:.0f} min ago"', 'f"failed {age(s)} ago: {why}"']
    assert D.by_hand("\n".join(bad)) == list(range(1, len(bad) + 1))
    good = ['t.strftime("%Y-%m-%dT%H:%M:%SZ")', 't.strftime("%Y-%m")', 'f"{hour:02d}:{minute:02d}"', "at.isoformat()",
            '"last night"', 'f"{n:,} days"', '"30 days ago"', 'f"{D.ago(t)}, long ago"',
            'f"{a} and {b}, a moment ago"', 'f"{t:%Y-%m-%d %H:%M:%S}"', 'time.strftime("%Y", t)']
    assert D.by_hand("\n".join(good)) == []


def test_the_toolkit_writes_dates_in_one_place_only():
    found = {p.name: D.by_hand(p.read_text(encoding="utf-8")) for p in sorted(SRC.rglob("*.py")) if p.name != "dates.py"}
    assert {k: v for k, v in found.items() if v} == {}
