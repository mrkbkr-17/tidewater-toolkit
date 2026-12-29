"""Sizes, counts and durations in one format, the same in every tool's pages, plans and command output.

    1.81 TB, 9.4 GB, 540 GB    three figures at most up to 999, no zeros at the end; 1,024 of one unit is the next
    512 bytes, 1 byte          bytes are a word
    1 bucket, 1,234 buckets    commas from a thousand, the noun always agrees; 2.4 M objects from a million
    2 hours 5 minutes          the two largest units, in words; 2.5 seconds below ten seconds
    about 1.4 GB               an estimate always says so; a measured number that is only rounded does not
    under 0.1 seconds          something that is there is never shown as nothing
    not known                  no number is said in words, never shown as zero

Sizes are counted as AWS counts them on the bill and in the S3 console (1 GB = 1,024 MB). Halves round up.
Money has its own format (money.py), and so do dates (dates.py).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Union

from tidewater_toolkit.source_lines import lines_with

Number = Union[int, float, Decimal]

NOT_KNOWN = "not known"
NO_CHANGE = "no change"
KB, MB, GB, TB, PB = (1024 ** n for n in range(1, 6))   # bytes in each: size(gb * GB) for a number in GB
MILLION = 1_000_000
MOST = Decimal(10) ** 24   # anything larger is a mistake, not a measurement
MINUS = chr(0x2212)
_SIZES = ("KB", "MB", "GB", "TB", "PB")
_SPANS = (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1))
HOURS_UP_TO = 48           # 36 hours, then 2 days


class MeasureError(ValueError):
    """Something that cannot be shown as a size, count or duration, said in plain words."""


def exact_number(value: Number, name: str, most: Decimal, too_large: str, error: type[ValueError]) -> Decimal:
    """A number as an exact Decimal, or the caller's own error in plain words, for a format of its own (money.py). name: what
    the message calls it. too_large: the message for one past most either way, or for NaN."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise error(f"{name} must be a number, not {type(value).__name__}")
    # Compared before it becomes a Decimal: an int of thousands of digits is refused, not worked out.
    if value != value or not -most <= value <= most:
        raise error(too_large)
    return Decimal(str(value))


def _number(value: Number, what: str) -> Decimal:
    return exact_number(value, f"a {what}", MOST, f"a {what} must be an ordinary number", MeasureError)


def _round(value: Decimal, places: int = 0) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _text(value: Decimal) -> str:
    """With commas and no zeros at the end: 1,234, 9.4, 2."""
    whole, _, part = f"{value:,f}".partition(".")
    part = part.rstrip("0")
    return whole + (f".{part}" if part else "")


def _finish(text: str, exact: Decimal, estimate: bool, signed: bool) -> str:
    """The sign and the mark of an estimate, put before a figure worked out without its sign."""
    if signed and exact == 0:
        return NO_CHANGE
    if text.startswith("under "):
        # A tiny change has no useful figure, but its direction is still said.
        text = (f"{'down' if exact < 0 else 'up'} " if signed or exact < 0 else "") + text
        return ("estimated " if estimate else "") + text
    sign = MINUS if exact < 0 else "+" if signed else ""
    return ("about " if estimate else "") + sign + text


def plural(n: Number, one: str, many: str | None = None) -> str:
    """The noun alone, to agree with n: "bucket" for 1, else "buckets" (or many: "policies")."""
    return one if n == 1 else many or one + "s"


def counted(n: int, one: str, many: str | None = None, *, comma: bool = True) -> str:
    """A whole number with its word, every digit shown: "1 bucket", "1,234 buckets", "3 policies" (many="policies").

    For a sentence about things that were counted; count() is for a figure on a card, which it may shorten to "2.4 M".
    comma=False writes 1234, for a text that is compared or copied, or that has always been written so."""
    return f"{n:,} {plural(n, one, many)}" if comma else f"{n} {plural(n, one, many)}"


def and_words(names: Iterable[str], *, most: int | None = None, more: str = "", more_many: str | None = None,
              spare_one: bool = False, commas_only: bool = False, last: str = "and") -> str:
    """Names in a sentence: "a", "a and b", "a, b and c"; "" for none.

    most: name only this many and count the rest: "a, b and 3 more". more: the noun of that rest, "3 more regions"
    (more_many when its plural is not the noun with an s). spare_one: never say "and 1 more", as the one name left is
    as short as those words. commas_only: a list that is named whole has no "and" ("a, b, c"); a cut one keeps it.
    last: the word before the last name, "or" for a choice."""
    found = list(names)
    left = 0 if most is None else len(found) - most
    if left > (1 if spare_one else 0):
        noun = f" {plural(left, more, more_many)}" if more else ""
        return _join([*found[:most], f"{left} more{noun}"], last)
    return ", ".join(found) if commas_only else _join(found, last)


def _join(parts: list[str], last: str) -> str:
    return f" {last} ".join(filter(None, (", ".join(parts[:-1]), *parts[-1:])))


def size(value: Number | None, *, estimate: bool = False, signed: bool = False) -> str:
    """A size, from bytes: "512 bytes", "9.4 GB", "1.81 TB". signed: a change, "+1.4 GB" or "no change"."""
    if value is None:
        return NOT_KNOWN
    exact = _number(value, "size")
    left = abs(exact)
    if 0 < left < 1:
        return _finish("under 1 byte", exact, estimate, signed)
    whole = _round(left)
    if whole < 1024:
        return _finish(f"{whole:,} {plural(whole, 'byte')}", exact, estimate, signed)
    for unit in _SIZES:
        left /= 1024
        shown = _round(left, 2)
        shown = shown if shown < 10 else _round(left, 1)
        shown = shown if shown < 100 else _round(left)
        if shown < 1024 or unit == _SIZES[-1]:
            break
    return _finish(f"{_text(shown)} {unit}", exact, estimate, signed)


def count(value: Number | None, one: str | None = None, many: str | None = None, *, estimate: bool = False,
          signed: bool = False, exact: bool = False) -> str:
    """How many: "1 bucket", "1,234 buckets", "2.4 M objects"; without a noun, the number alone.

    many: the plural when it is not the noun with an s. exact: every digit at any size, for a number to compare."""
    if value is None:
        return NOT_KNOWN
    number = _number(value, "count")
    left = abs(number)
    if 0 < left < Decimal("0.5"):
        text, agree = "under 1", Decimal(1)
    else:
        agree = _round(left)
        text = f"{agree:,}" if exact or agree < MILLION else f"{_text(_round(left / MILLION, 1))} M"
    return _finish(text + (f" {plural(agree, one, many)}" if one else ""), number, estimate, signed)


def _largest(seconds: Decimal) -> int:
    """Which of _SPANS a duration starts with."""
    if seconds >= HOURS_UP_TO * 3600:
        return 0
    return 1 if seconds >= 3600 else 2 if seconds >= 60 else 3


def duration(value: Number | timedelta | None, *, estimate: bool = False, units: int = 2) -> str:
    """How long, from seconds or a timedelta: "2.5 seconds", "1 minute 30 seconds", "3 days 4 hours".

    units=1 keeps only the largest unit: "3 days". A number of days that is a setting is a count: count(7, "day")."""
    if units not in (1, 2):
        raise MeasureError("a duration is shown in 1 or 2 units")
    if value is None:
        return NOT_KNOWN
    exact = _number(value.total_seconds() if isinstance(value, timedelta) else value, "duration")
    if exact < 0:
        raise MeasureError("a duration is 0 or more")
    if 0 < exact < Decimal("0.1"):
        return _finish("under 0.1 seconds", exact, estimate, False)
    left = _round(exact, 1)
    if left < 10:
        return _finish(f"{_text(left)} {plural(left, 'second')}", exact, estimate, False)
    left, first = _round(exact), 3
    while first != _largest(left):      # rounding may reach the next unit: 59 minutes 59.6 seconds is 1 hour
        first = _largest(left)
        step = _SPANS[min(first + units - 1, 3)][1]
        left = _round(left / step) * step
    parts = []
    for name, step in _SPANS[first:first + units]:
        n, left = divmod(left, step)
        if n:
            parts.append(f"{n:,.0f} {plural(n, name)}")
    return _finish(" ".join(parts), exact, estimate, False)


# A size, plural or duration put together by hand: a value with a unit after it in an f-string, "rule(s)",
# or an s added by a condition.
_BY_HAND = re.compile(r"\{[^{}\n]+\} ?(?:[KMGTP]i?B|bytes?)\b"
                      r"|\{[^{}\n]*:[^{}\n]*[dfg]\} ?(?:s|min|h|seconds?|minutes?|hours?|days?)\b"
                      r"|\} \w+\(s\)"
                      r"|(['\"])s\1 if\b|\belse (['\"])s\2")


def by_hand(source: str) -> list[int]:
    """The lines of a Python source that format sizes, plurals or durations themselves, for a test that keeps a tool
    on this format."""
    return lines_with(_BY_HAND, source)
