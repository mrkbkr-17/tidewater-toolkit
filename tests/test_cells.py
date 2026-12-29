"""The one guard against formulas in a CSV file: what a spreadsheet may run gets a ' in front, and comes back as it was."""

import pytest

from tidewater_toolkit.cells import as_typed, harmless

NOBODY_SEES = (chr(0x200B), chr(0xFEFF))


@pytest.mark.parametrize("sign", "=+-@" + "".join(chr(ord(c) + 0xFEE0) for c in "=+-@"))
@pytest.mark.parametrize("before", ["", " ", "\t", "\n", "'", '"', " '\" ", chr(0xA0), *NOBODY_SEES])
def test_a_formula_becomes_text_and_comes_back(sign, before):
    text = f"{before}{sign}1+1"
    assert harmless(text) == f"'{text}" and as_typed(harmless(text)) == text


@pytest.mark.parametrize("text", ["", "orders", "a=b", "'quoted'", '"quoted"', "12", "(-5)", chr(0x200B) + "x", "Größe"])
def test_other_text_stays_as_it_is(text):
    assert harmless(text) == text == as_typed(text)


def test_nothing_is_an_empty_cell():
    assert harmless(None) == ""
