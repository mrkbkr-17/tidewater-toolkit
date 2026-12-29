"""Dates, times and periods in one format, the same in every tool's sentences, plans and command output.

    Dec 17                        a day; its year too once it is over 180 days away: Dec 17 2025
    December, December 2025       a month, with its year by the same rule
    Dec 17 09:05 ET               a moment: 24-hour clock, always with its zone
    last night 02:30 ET           near now, in words: this morning, today, yesterday, tomorrow
    3 hours ago                   how long ago: just now, 12 minutes ago, 94 days ago
    Dec 1 to 15, Nov 28 to Dec 4  a range, both ends included; what they share is said once
    Dec 17 2026 09:05:07 UTC      exact, for a plan: never shortened
    not known                     no date is said in words

It is the console's own format for times. Where a page's data has a field for a time (at, last_run, a chart's points),
send ISO and not these words: the console shows it in the viewer's own zone. These are for text a tool writes itself.

A moment is a datetime or an ISO text; one that names no zone is UTC. A plain date is that day in every zone.
tz is the zone to show, else this machine's own. How long something took is a duration (measure.py).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Union

from tidewater_toolkit.measure import HOURS_UP_TO, NOT_KNOWN, counted, plural
from tidewater_toolkit.source_lines import lines_with

When = Union[datetime, date, str]

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
NEAR_DAYS = 180       # nearer than this, "Dec 17" can only be one day
NEAR_MONTHS = 6
NIGHT_FROM, NIGHT_TO, NOON = 20, 5, 12      # last night is from 20:00 to 05:00
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_MONTH = re.compile(r"(\d{4})-(\d{2})", re.ASCII)
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:?\d{2})?", re.ASCII)
# The US zones by the name people use all year. With the offset, as CST is China's too.
_ZONES = {("EST", -5): "ET", ("EDT", -4): "ET", ("CST", -6): "CT", ("CDT", -5): "CT",
          ("MST", -7): "MT", ("MDT", -6): "MT", ("PST", -8): "PT", ("PDT", -7): "PT"}


class DateError(ValueError):
    """Something that cannot be shown as a date, time or period, said in plain words."""


def _read(value: When) -> date:
    """A plain date, or a datetime with its zone."""
    found: date | None = None
    if isinstance(value, date):
        found = value
    elif isinstance(value, str):
        text = value.strip()
        try:
            if _DAY.fullmatch(text):
                found = date.fromisoformat(text)
            elif _MOMENT.fullmatch(text):
                found = datetime.fromisoformat(text)
        except ValueError:      # the right shape, but no such day or hour
            pass
        if found is None:
            raise DateError("a date must be like 2026-12-17 or 2026-12-17T09:05:00Z")
    else:
        raise DateError(f"a date must be a date, a time or ISO text, not {type(value).__name__}")
    if isinstance(found, datetime) and found.utcoffset() is None:
        found = found.replace(tzinfo=timezone.utc)
    return found


def _local(value: datetime, tz: tzinfo | None) -> datetime:
    try:
        return value.astimezone(tz)
    except (OverflowError, ValueError, OSError):
        raise DateError("a date must be an ordinary one, not at the very start or end of the calendar") from None


def _now(now: datetime | str | None, tz: tzinfo | None) -> datetime:
    read = datetime.now(timezone.utc) if now is None else _read(now)
    if not isinstance(read, datetime):
        raise DateError("now must be a moment, not a whole day")
    return _local(read, tz)


def _on(value: date, tz: tzinfo | None) -> date:
    """The calendar day a value falls on in the zone shown."""
    return _local(value, tz).date() if isinstance(value, datetime) else value


def _short(d: date, year: bool = False) -> str:
    return f"{MONTHS[d.month - 1][:3]} {d.day}" + (f" {d.year}" if year else "")


def _far(d: date, today: date) -> bool:
    return abs((today - d).days) > NEAR_DAYS


def zone(at: datetime) -> str:
    """The zone of a moment: ET, CT, MT or PT in the US, else its short name (UTC, CET) or its offset (UTC+5:30)."""
    off = at.utcoffset()
    if off is None:
        return "UTC"
    name, hours = at.tzname() or "", off / timedelta(hours=1)
    if (name, hours) in _ZONES:
        return _ZONES[name, hours]
    if re.fullmatch(r"[A-Z]{3,5}", name) and name not in {n for n, _ in _ZONES}:
        return name
    minutes = round(abs(off) / timedelta(minutes=1))
    if not minutes:
        return "UTC"
    return f"UTC{'-' if hours < 0 else '+'}{minutes // 60}" + (f":{minutes % 60:02d}" if minutes % 60 else "")


def _clock(at: datetime) -> str:
    return f"{at.hour:02d}:{at.minute:02d}"


def day(at: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None) -> str:
    """A day: "Dec 17", or "Dec 17 2025" when it is over 180 days away."""
    if at is None:
        return NOT_KNOWN
    d = _on(_read(at), tz)
    return _short(d, _far(d, _now(now, tz).date()))


def when(at: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None) -> str:
    """A moment: "Dec 17 09:05 ET". A plain date is its day."""
    if at is None:
        return NOT_KNOWN
    read = _read(at)
    if not isinstance(read, datetime):
        return day(read, now=now, tz=tz)
    a = _local(read, tz)
    return f"{day(a, now=now, tz=tz)} {_clock(a)} {zone(a)}"


def recent(at: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None) -> str:
    """A moment near now in words: "last night 02:30 ET", "this morning 06:10 ET", "yesterday 18:12 ET"; further away
    it is when(). A plain date is "today", "yesterday", "tomorrow" or its day."""
    if at is None:
        return NOT_KNOWN
    read, b = _read(at), _now(now, tz)
    ahead = (_on(read, tz) - b.date()).days
    word = {-1: "yesterday", 0: "today", 1: "tomorrow"}.get(ahead)
    if word is None:
        return when(read, now=now, tz=tz)
    if not isinstance(read, datetime):
        return word
    a = _local(read, tz)
    if a <= b and b.hour >= NIGHT_TO:       # before 05:00 it is still the same night, not last night
        if ahead == -1 and a.hour >= NIGHT_FROM or ahead == 0 and a.hour < NIGHT_TO:
            word = "last night"
        elif ahead == 0 and a.hour < NOON:
            word = "this morning"
    return f"{word} {_clock(a)} {zone(a)}"


def ago(at: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None) -> str:
    """How long ago a moment was, in one whole unit, never rounded up: "just now" (under a minute), "12 minutes ago",
    "3 hours ago" (up to 48 hours), "94 days ago"; days are never made months or years. One that is ahead reads
    "in 3 hours"; under a minute ahead is "just now" too, as two clocks seldom agree. A plain date is counted in days:
    "today", "yesterday", "94 days ago", "tomorrow", "in 3 days"."""
    if at is None:
        return NOT_KNOWN
    read, b = _read(at), _now(now, tz)
    if isinstance(read, datetime):
        # Both in UTC: two times of one zone are otherwise taken apart by their clocks, wrong when the clocks changed.
        seconds = (b.astimezone(timezone.utc) - read.astimezone(timezone.utc)) / timedelta(seconds=1)
        back, seconds = seconds >= 0, int(abs(seconds))
        if seconds < 60:
            return "just now"
        n, unit = ((seconds // 60, "minute") if seconds < 3600 else (seconds // 3600, "hour")
                   if seconds < HOURS_UP_TO * 3600 else (seconds // 86400, "day"))
    else:
        days = (b.date() - read).days
        if -1 <= days <= 1:
            return ("tomorrow", "today", "yesterday")[days + 1]
        back, n, unit = days > 0, abs(days), "day"
    text = f"{n:,} {plural(n, unit)}"
    return f"{text} ago" if back else f"in {text}"


def _month(value: When, tz: tzinfo | None) -> date:
    """The first day of a month, from "2026-12" or any day in it."""
    found = _MONTH.fullmatch(value.strip()) if isinstance(value, str) else None
    if found is None:
        return _on(_read(value), tz).replace(day=1)
    try:
        return date(int(found[1]), int(found[2]), 1)
    except ValueError:
        raise DateError("a month must be like 2026-12") from None


def month(value: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None,
          short: bool = False) -> str:
    """A month, from "2026-12" or any day in it: "December", or "December 2025" when it is 6 months away or more.
    short: "Dec", for a chart's axis or a narrow column."""
    if value is None:
        return NOT_KNOWN
    m = _month(value, tz)
    return _month_name(m, short) + (f" {m.year}" if _far_month(m, _now(now, tz)) else "")


def _month_name(m: date, short: bool = False) -> str:
    return MONTHS[m.month - 1][:3] if short else MONTHS[m.month - 1]


def _far_month(m: date, now: datetime) -> bool:
    return abs((now.year - m.year) * 12 + now.month - m.month) >= NEAR_MONTHS


def months(first: When | None, last: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None,
           short: bool = False) -> str:
    """A range of whole months, both included: "October to December", "December 2025 to November 2026"."""
    if first is None or last is None:
        return NOT_KNOWN
    a, b, today = _month(first, tz), _month(last, tz), _now(now, tz)
    if b < a:
        raise DateError("a range must end after it starts")
    if a == b:
        return month(a, now=now, tz=tz, short=short)
    years = a.year != b.year
    year = years or _far_month(a, today) or _far_month(b, today)
    return (_month_name(a, short) + (f" {a.year}" if years else "") + " to " + _month_name(b, short)
            + (f" {b.year}" if year else ""))


def span(start: When | None, end: When | None, *, now: datetime | str | None = None, tz: tzinfo | None = None) -> str:
    """A range, both ends included: "Dec 1 to 15", "Nov 28 to Dec 4", "Dec 28 2025 to Jan 3 2026"; of moments
    "Dec 17 09:05 to 11:30 ET", "Dec 16 22:00 to Dec 17 02:30 ET". An end that is the day after (as AWS cost reports
    give it) is not included: take a day off first."""
    if start is None or end is None:
        return NOT_KNOWN
    a, b = _read(start), _read(end)
    if isinstance(a, datetime) != isinstance(b, datetime):
        raise DateError("a range is of two days or of two moments, not one of each")
    if b < a:
        raise DateError("a range must end after it starts")
    today = _now(now, tz).date()
    first, last = _on(a, tz), _on(b, tz)
    years = first.year != last.year
    year = years or _far(first, today) or _far(last, today)
    if not isinstance(a, datetime) or not isinstance(b, datetime):
        if first == last:
            return _short(first, year)
        if (first.year, first.month) == (last.year, last.month):
            return f"{_short(first)} to {last.day}" + (f" {last.year}" if year else "")
        return f"{_short(first, years)} to {_short(last, year)}"
    a, b = _local(a, tz), _local(b, tz)
    # The zone is said once, unless the clocks changed in between and its name with them (CET, CEST) or an hour repeats.
    from_zone = "" if zone(a) == zone(b) and (first != last or a.utcoffset() == b.utcoffset()) else f" {zone(a)}"
    head = f"{_short(first, year)} {_clock(a)}{from_zone}"
    if first == last:
        if _clock(a) == _clock(b) and not from_zone:
            return f"{head} {zone(b)}"
        return f"{head} to {_clock(b)} {zone(b)}"
    return f"{head} to {_short(last, year)} {_clock(b)} {zone(b)}"


def exact(at: When | None) -> str:
    """A moment whole, in UTC, for a plan or Details: "Dec 17 2026 09:05:07 UTC". A plain date has its year."""
    if at is None:
        return NOT_KNOWN
    read = _read(at)
    if not isinstance(read, datetime):
        return _short(read, True)
    a = _local(read, timezone.utc)
    part = f".{a.microsecond:06d}".rstrip("0") if a.microsecond else ""
    return f"{_short(a, True)} {_clock(a)}:{a.second:02d}{part} UTC"


def day_words(n: int, *, comma: bool = False) -> str:
    """A number of days that is a setting or an age: "1 day", "30 days". comma: "1,200 days"."""
    return counted(n, "day", comma=comma)


def read_kept(value: object, *, needs_zone: bool = False) -> datetime | None:
    """A time a tool kept in a file, read back as a moment with its zone; None for one that is missing or damaged, so a
    bad line in a kept file is an unknown time and never a failed page.

    One that names no zone is UTC; needs_zone=True takes it as damaged instead."""
    if not isinstance(value, str) or not value:
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        return None if needs_zone else at.replace(tzinfo=timezone.utc)
    return at


def exact_text(text: str) -> str:
    """A text that is a whole ISO moment with its zone, as exact() says it; any other text as it is."""
    if _MOMENT.fullmatch(text) and (text[-1] == "Z" or text[-6] in "+-" or text[-5] in "+-"):
        try:
            return exact(text)
        except DateError:
            pass
    return text


# A date put together by hand: strftime or an f-string with a month's name, a 12-hour clock or a bare ISO day, a list of
# month names, "last night" before a value, or "ago" after one. A stamp for a machine (one with seconds) is left alone.
_BY_HAND = re.compile(r"(?:strftime\([^)\n]*?|\{[^{}\n]*:)%(?:[^'\"}\n]*%)?-?[aAbBcpxXI]"
                      r"|\{[^{}\n]*:%Y-%m-%d(?: %H:%M)?\}"
                      r"|\bcalendar\.month_(?:name|abbr)\b|\bctime\("
                      r"|['\"]Jan(?:uary)?['\"],\s*['\"]Feb"
                      r"|\b(?:[Ll]ast night|[Tt]his morning|[Yy]esterday|[Tt]omorrow|[Tt]oday) (?:at )?\{"
                      r"|\} ?(?:[A-Za-z]+ )?ago\b")


def by_hand(source: str) -> list[int]:
    """The lines of a Python source that write dates themselves, for a test that keeps a tool on this format."""
    return lines_with(_BY_HAND, source)
