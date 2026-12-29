"""Money in one format, the same in every tool's pages, plans and command output.

    $4.80 a month          cents below 20, whole units from 20 up ($35, $1,240)
    $0.40 once             a cost always says what it is for: a month, an hour, a day, a year or once
    about $35 a month      an estimate always says so
    under $0.01 a month    a cost that is there is never shown as nothing; $0 is only nothing at all
    cost not known         no figure is said in words, never shown as zero
    EUR 4.80               dollars have their sign; any other currency its three-letter code

A bill or a sum people add up themselves keeps its cents at any size (cents=True). A list price, like $0.006 per GB,
is shown in full (price), with its period when it has one ($0.0416 an hour). A currency with no cents (JPY) shows
none. Nothing is converted between currencies.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Union

from tidewater_toolkit.measure import exact_number
from tidewater_toolkit.source_lines import lines_with

Number = Union[int, float, Decimal]

NOT_KNOWN = "cost not known"
NO_PRICE = "no price set"
WHOLE_FROM = 20          # from here up the cents are left out, unless asked for
PRICE_DIGITS = 15        # a price that is a float is read to the digits a float holds: 0.1 + 0.2 is 0.3, not 0.30000000000000004
MOST = Decimal(10) ** 15  # anything larger is a mistake, not money
MINUS = chr(0x2212)
TINY = Decimal("0.005")   # a sum under half a cent reads as no cents at all
# What a cost is for, and the words for it. There is no default: a cost with no period is unclear.
PER = {"month": "a month", "once": "once", "hour": "an hour", "day": "a day", "year": "a year"}
NO_CENTS = frozenset({"CLP", "ISK", "JPY", "KRW", "PYG", "UGX", "VND", "XAF", "XOF", "XPF"})


class MoneyError(ValueError):
    """Something that cannot be shown as money, said in plain words."""


def _number(value: Number) -> Decimal:
    return exact_number(value, "money", MOST, "money must be an ordinary number, under a thousand million million", MoneyError)


def _sign(currency: str) -> tuple[str, Decimal]:
    """What goes before the number, and the currency's smallest unit."""
    code = currency.strip().upper() if isinstance(currency, str) else ""
    if not re.fullmatch(r"[A-Z]{3}", code):
        raise MoneyError("currency must be a three-letter code, like USD or EUR")
    return "$" if code == "USD" else code + " ", Decimal(1) if code in NO_CENTS else Decimal("0.01")


def dollars(value: Number, *, whole_from: int | None = None, zero: str = "$0.00", tiny: str | None = None,
            minus: str = "-") -> str:
    """A plain sum in dollars, cents always shown: "$4.80", "$1,240.00", "-$3.10". For a bill or a sentence that has its own
    words for the period; amount() and cost() are the format of a page's figures.

    whole_from: from this many dollars up the cents are left out (20: "$4.80" but "$35"; 0: never cents). It is rounded
    to the cent first, so 19.996 is $20. zero: what nothing at all reads as. tiny: words for a sum that is there but
    under half a cent, such as "less than a cent"; without them it reads $0.00. minus: the sign of a sum below zero.
    Halves round to the even cent, as Python's own formats do."""
    if value == 0:
        return zero
    if tiny is not None and abs(value) < TINY:
        return tiny
    cents = round(abs(value), 2)
    text = f"${cents:,.2f}" if whole_from is None or cents < whole_from else f"${round(cents):,}"
    return minus + text if value < 0 and cents else text


def _words(per: str) -> str:
    if per not in PER:
        raise MoneyError(f"a cost is for one of {', '.join(PER)}")
    return PER[per]


def _about(text: str, estimate: bool) -> str:
    if not estimate or text in (NOT_KNOWN, NO_PRICE):
        return text
    return ("estimated " if text.startswith("under ") else "about ") + text


def amount(value: Number | None, *, estimate: bool = False, currency: str = "USD", cents: bool = False) -> str:
    """The figure alone, for a table whose heading says the period: $0, under $0.01, $4.80, $35, $1,240.

    estimate: "about $35", "estimated under $0.01", as a cost says it.
    cents: keep the cents at any size, for a bill. Halves round up, and to the cent first, so 19.996 is $20."""
    sign, unit = _sign(currency)
    if value is None:
        return NOT_KNOWN
    exact = _number(value)
    if exact == 0:
        return _about(f"{sign}0", estimate)
    if 0 < exact < unit:
        return _about(f"under {sign}{unit}", estimate)
    size = abs(exact).quantize(unit, rounding=ROUND_HALF_UP)
    minus = MINUS if exact < 0 and size else ""
    if size >= WHOLE_FROM and not cents:
        size = size.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return _about(f"{minus}{sign}{size:,}", estimate)


def cost(value: Number | None, per: str, *, estimate: bool = False, currency: str = "USD", cents: bool = False) -> str:
    """A cost as people read it: "$4.80 a month", "about $35 a month", "$12 once", "cost not known"."""
    words, text = _words(per), amount(value, currency=currency, cents=cents)
    return text if value is None else f"{_about(text, estimate)} {words}"


def cost_change(before: Number | None, after: Number | None, per: str, *, estimate: bool = False,
                currency: str = "USD", cents: bool = False) -> str:
    """Before and after: "from $4.80 to $35 a month". Two costs that differ but would read the same get their cents;
    if they still read the same, or are the same, it says "no change"."""
    words = _words(per)
    old, new = (amount(v, currency=currency, cents=cents) for v in (before, after))
    if before is None and after is None:
        return NOT_KNOWN
    if before is None or after is None:
        old, new = ("not known" if v is None else f"{_about(text, estimate)} {words}"
                    for v, text in ((before, old), (after, new)))
        return f"from {old} to {new}"
    if old == new:
        old, new = (amount(v, currency=currency, cents=True) for v in (before, after))
    if old == new:
        return f"no change ({_about(new, estimate)} {words})"
    return f"from {_about(old, estimate)} to {_about(new, estimate)} {words}"


def price(value: Number | None, per: str | None = None, *, estimate: bool = False, currency: str = "USD") -> str:
    """A list price in full, as its unit is tiny: $0.006, $0.10, $0.0000004. None: "no price set".

    per: a price for a period says it and keeps its decimals: price(0.0416, "hour") is "$0.0416 an hour", where
    cost would say $0.04. estimate: "about $0.0416 an hour". A float is read to 15 digits, all it holds for certain, so
    one that was worked out has no stray digits (0.1 + 0.2 is $0.30); it is not rounded further: a third is
    $0.333333333333333, so the caller rounds to the decimals it wants. An int or a Decimal is shown as it is."""
    sign, unit = _sign(currency)
    words = "" if per is None else " " + _words(per)
    if value is None:
        return NO_PRICE
    exact = _number(value)
    if exact < 0:
        raise MoneyError("a price is 0 or more")
    if isinstance(value, float):
        exact = Decimal(format(value, f".{PRICE_DIGITS}g"))
    if exact == 0:
        return _about(f"{sign}0", estimate) + words
    whole, _, part = f"{exact:f}".partition(".")
    part = part.rstrip("0")
    if part or unit < 1:
        part = part.ljust(-unit.as_tuple().exponent, "0")
    return _about(f"{sign}{int(whole):,}" + (f".{part}" if part else ""), estimate) + words


# Money put together by hand in an f-string: a dollar sign, then a number with its own format or rounding.
# Not CloudFormation's own names, like ${AWS::Region}: a dollar sign, but no money.
_BY_HAND = re.compile(r"\$\{\s*(?!AWS::)(?:(?:round|int|abs)\(|[^{}\n]*:[^{}\n]*[dfgn]\})")


def by_hand(source: str) -> list[int]:
    """The lines of a Python source that format dollars themselves, for a test that keeps a tool on this format."""
    return lines_with(_BY_HAND, source)
