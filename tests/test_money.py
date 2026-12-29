"""Money in one format (money.py), on cards and provider pages too.

Made-up numbers from a seeded generator, so a failure repeats. Offline.
"""

from __future__ import annotations

import random
import re
from decimal import Decimal
from pathlib import Path

import pytest
from tidewater_toolkit import money as M
from tidewater_toolkit import pages as P
from tidewater_toolkit.s3compat import LOCALSTACK
from tidewater_toolkit.s3compat.pages import provider_page

SRC = Path(__file__).resolve().parents[1] / "src"
MINUS = M.MINUS


@pytest.mark.parametrize("value, text", [
    (None, "cost not known"), (0, "$0"), (0.0, "$0"), (-0.0, "$0"), (0.0001, "under $0.01"), (0.0099, "under $0.01"),
    (0.01, "$0.01"), (1.005, "$1.01"), (4.8, "$4.80"), (19.99, "$19.99"), (19.994, "$19.99"), (19.996, "$20"),
    (20, "$20"), (34.5, "$35"), (1240.2, "$1,240"), (Decimal("1234567.5"), "$1,234,568"),
    (-4.8, MINUS + "$4.80"), (-1240, MINUS + "$1,240"), (-0.001, "$0.00"),
])
def test_cents_below_20_and_whole_dollars_from_there(value, text):
    assert M.amount(value) == text


def test_a_bill_keeps_its_cents():
    assert M.amount(1234.5, cents=True) == "$1,234.50" and M.amount(0, cents=True) == "$0"


@pytest.mark.parametrize("value, currency, text", [
    (4.8, "EUR", "EUR 4.80"), (1240, "eur", "EUR 1,240"), (0.001, "GBP", "under GBP 0.01"), (-5, "EUR", MINUS + "EUR 5.00"),
    (4.8, "JPY", "JPY 5"), (0.4, "JPY", "under JPY 1"), (1240, "JPY", "JPY 1,240"), (0, "CAD", "CAD 0"),
])
def test_other_currencies_show_their_code(value, currency, text):
    assert M.amount(value, currency=currency) == text


@pytest.mark.parametrize("args, estimate, text", [
    ((4.8, "month"), False, "$4.80 a month"), ((35, "month"), True, "about $35 a month"), ((12, "once"), False, "$12.00 once"),
    ((0.25, "hour"), False, "$0.25 an hour"), ((3, "day"), True, "about $3.00 a day"), ((420, "year"), False, "$420 a year"),
    ((0.001, "month"), True, "estimated under $0.01 a month"), ((0, "month"), True, "about $0 a month"),
    ((None, "month"), True, "cost not known"), ((None, "once"), False, "cost not known"),
])
def test_a_cost_says_its_period_and_whether_it_is_an_estimate(args, estimate, text):
    assert M.cost(*args, estimate=estimate) == text


@pytest.mark.parametrize("before, after, estimate, text", [
    (4.8, 35, False, "from $4.80 to $35 a month"), (4.8, 35, True, "from about $4.80 to about $35 a month"),
    (120.1, 120.4, False, "from $120.10 to $120.40 a month"), (5, 5, True, "no change (about $5.00 a month)"),
    (0, 0.001, False, "from $0 to under $0.01 a month"), (None, 5, True, "from not known to about $5.00 a month"),
    (5, None, False, "from $5.00 a month to not known"), (None, None, True, "cost not known"),
])
def test_before_and_after(before, after, estimate, text):
    assert M.cost_change(before, after, "month", estimate=estimate) == text


@pytest.mark.parametrize("value, text", [
    (None, "no price set"), (0, "$0"), (0.006, "$0.006"), (0.1, "$0.10"), (0.023, "$0.023"), (0.0000004, "$0.0000004"),
    (5, "$5.00"), (1234.5, "$1,234.50"), (0.12345678, "$0.12345678"), (Decimal("1E+2"), "$100.00"),
])
def test_a_list_price_is_shown_in_full(value, text):
    assert M.price(value) == text


@pytest.mark.parametrize("value, text", [
    (0.1 + 0.2, "$0.30"), (3 * 0.023, "$0.069"), (0.0416 * 3, "$0.1248"), (1.1 * 1.1, "$1.21"), (0.07 * 100, "$7.00"),
    (4.35 * 100, "$435.00"), (1e-7 * 3, "$0.0000003"), (1 / 3, "$0.333333333333333"), (123456.789 * 1.0, "$123,456.789"),
    (0.1 + 0.7, "$0.80"), (2221500.5790558, "$2,221,500.5790558"), (1e15, "$1,000,000,000,000,000.00"),
    (Decimal("0.30000000000000004"), "$0.30000000000000004"), (Decimal("0.3333333333333333"), "$0.3333333333333333"),
])
def test_a_worked_out_price_has_no_stray_digits(value, text):
    assert M.price(value) == text


@pytest.mark.parametrize("seed", range(20))
def test_a_price_made_by_adding_or_multiplying_list_prices_reads_as_the_exact_sum(seed):
    rng = random.Random(seed)
    for _ in range(200):
        parts = [Decimal(rng.randrange(1, 10 ** 6)) / 10 ** rng.randrange(2, 7) for _ in range(rng.randrange(1, 5))]
        times = rng.randrange(1, 745)
        worked, exact = sum(float(p) for p in parts) * times, sum(parts) * times
        assert M.price(worked) == M.price(exact), (parts, times)
        assert M.price(float(parts[0])) == M.price(parts[0])


@pytest.mark.parametrize("args, kw, text", [
    ((0.0416, "hour"), {}, "$0.0416 an hour"), ((0.0416, "hour"), {"estimate": True}, "about $0.0416 an hour"),
    ((0.023, "month"), {}, "$0.023 a month"), ((0.1, "day"), {}, "$0.10 a day"), ((5, "year"), {}, "$5.00 a year"),
    ((0.05, "once"), {}, "$0.05 once"), ((0, "hour"), {}, "$0 an hour"), ((0, "hour"), {"estimate": True}, "about $0 an hour"),
    ((0.0104 * 4, "hour"), {}, "$0.0416 an hour"), ((0.0416, "hour"), {"currency": "EUR"}, "EUR 0.0416 an hour"),
    ((0.0416,), {"estimate": True}, "about $0.0416"), ((0.0416, None), {}, "$0.0416"),
    ((None, "hour"), {"estimate": True}, "no price set"), ((None,), {"estimate": True}, "no price set"),
])
def test_a_price_for_a_period_keeps_its_decimals(args, kw, text):
    assert M.price(*args, **kw) == text
    assert M.cost(0.0416, "hour") == "$0.04 an hour"  # a cost is still to the cent


@pytest.mark.parametrize("value, kw, text", [
    (35, {}, "about $35"), (4.8, {}, "about $4.80"), (0.001, {}, "estimated under $0.01"), (0, {}, "about $0"),
    (None, {}, "cost not known"), (-4.8, {}, "about " + MINUS + "$4.80"), (1234.5, {"cents": True}, "about $1,234.50"),
    (4.8, {"currency": "EUR"}, "about EUR 4.80"), (0.4, {"currency": "JPY"}, "estimated under JPY 1"),
])
def test_an_amount_can_say_about(value, kw, text):
    assert M.amount(value, estimate=True, **kw) == text
    assert M.amount(value, estimate=False, **kw) == M.amount(value, **kw) == text.removeprefix("about ").removeprefix("estimated ")
    if value is not None and not kw:  # the same words as a cost, less its period
        assert M.cost(value, "month", estimate=True) == text + " a month"


def test_about_is_written_once_in_a_cost_a_change_and_a_card():
    assert M.cost(35, "month", estimate=True) == "about $35 a month"
    assert M.cost_change(4.8, 35, "month", estimate=True) == "from about $4.80 to about $35 a month"
    assert P.money_card("Spend", 0.001, "month", estimate=True)["value"] == "estimated under $0.01"


def test_a_list_price_in_a_currency_without_cents():
    assert (M.price(5, currency="JPY"), M.price(0.5, currency="JPY")) == ("JPY 5", "JPY 0.5")


@pytest.mark.parametrize("bad", [True, "4.80", [1], float("nan"), float("inf"), float("-inf"), Decimal("NaN"), 1e300,
                                 10 ** 5000], ids=lambda v: type(v).__name__)
def test_what_is_not_money_is_refused_in_one_plain_line(bad):
    for show in (M.amount, M.price, lambda v: M.cost(v, "month")):
        with pytest.raises(M.MoneyError, match="^money must be") as e:
            show(bad)
        assert "\n" not in str(e.value) and len(str(e.value)) < 100


def test_wrong_period_currency_and_negative_price_are_refused():
    for call in (lambda: M.cost(None, "fortnight"), lambda: M.cost_change(None, None, "")):
        with pytest.raises(M.MoneyError, match="month, once"):
            call()
    for code in ("$", "", "EURO", None, 5):
        with pytest.raises(M.MoneyError, match="three-letter"):
            M.amount(None, currency=code)
    with pytest.raises(M.MoneyError, match="0 or more"):
        M.price(-1)
    for value in (0.0416, None):  # a wrong period is refused even when there is no price
        with pytest.raises(M.MoneyError, match="month, once"):
            M.price(value, "fortnight")
    with pytest.raises(M.MoneyError, match="0 or more"):
        M.price(-1e-20, "hour")
    with pytest.raises(TypeError):
        M.amount(35, True)  # about is asked for by name
    with pytest.raises(TypeError):
        M.cost(5)  # the period has no default


@pytest.mark.parametrize("seed", range(40))
def test_any_amount_reads_in_the_one_format(seed):
    rng = random.Random(seed)
    shape = re.compile(rf"under \$0\.01|{MINUS}?\$(0|\d\.\d\d|1\d\.\d\d|[2-9]\d|[1-9]\d\d|[1-9]\d{{0,2}}(,\d{{3}})+)|\$0\.00")
    for _ in range(200):
        value = rng.choice((1, -1)) * rng.choice((rng.random() / 50, rng.uniform(0, 30), 10 ** rng.uniform(0, 14)))
        text = M.amount(value)
        assert shape.fullmatch(text), (value, text)
        if value > 0:
            assert text not in ("$0", "$0.00")
        if not text.startswith("under"):
            back = Decimal(text.replace("$", "").replace(",", "").replace(MINUS, "-"))
            assert abs(back - Decimal(str(value))) <= (Decimal("0.005") if abs(back) < 20 else Decimal("0.51")), value
        for per, words in M.PER.items():
            assert M.cost(value, per).endswith(" " + words)
            assert M.cost(value, per, estimate=True).startswith(("about ", "estimated "))


def test_a_money_card():
    assert P.money_card("Month forecast", 34.5, "month", estimate=True, context="cap $50") == \
        {"label": "Month forecast", "value": "about $35", "unit": "a month", "context": "cap $50"}
    assert P.money_card("Copy", 0.4, "once", tone="ok") == {"label": "Copy", "value": "$0.40", "unit": "once", "tone": "ok"}
    assert P.money_card("Spend", None, "month", estimate=True) == {"label": "Spend", "value": "not known"}


def test_provider_prices_use_the_format():
    by = {f["label"]: f["value"] for f in provider_page(LOCALSTACK, {"egress_gb": 0.1, "class_a_per_1000": 0.00000045})["facts"]}
    assert (by["Data out, per GB"], by["Reads, per 1,000"]) == ("$0.10", "$0")
    assert by["Writes and lists, per 1,000"] == "$0.00000045"


def test_money_put_together_by_hand_is_found():
    d = "$"
    bad = [f'f"{d}{{x:,.2f}}"', f'f"{d}{{price:g}}"', f'f"{d}{{round(x):,}}"', f'f"{d}{{int(x)}}"']
    assert M.by_hand("\n".join(bad)) == [1, 2, 3, 4]
    assert M.by_hand(f'f"{{x:,.2f}} GB" + "{d}{{HOME}}" + "{d}{{region}}" + "{d}{{AWS::Region}}"') == []


def test_the_toolkit_formats_money_in_one_place_only():
    found = {p.name: M.by_hand(p.read_text(encoding="utf-8")) for p in sorted(SRC.rglob("*.py")) if p.name != "money.py"}
    assert {k: v for k, v in found.items() if v} == {}
