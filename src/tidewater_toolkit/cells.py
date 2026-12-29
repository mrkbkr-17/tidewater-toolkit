"""Text in a CSV file that a spreadsheet must not run as a formula. One guard for every tool's lists.

Names in a list come from tags and queries, which other people can write. A spreadsheet runs a cell that begins with = + - or @, and some
also do when a space, a quote mark or an invisible mark stands before it, or when the sign is in full width. Such a cell gets a ' in front,
which a spreadsheet shows as text. For cells of text only: an amount below zero begins with - and is meant to be a number.
"""

from __future__ import annotations

import unicodedata

SIGNS = frozenset("=+-@")
PASSED_OVER = frozenset("'\"" + chr(0x200B) + chr(0xFEFF))      # quote marks, and two marks nobody sees
CUTS = ("\t", "\r", "\n")      # at the start, some programs begin a new cell behind these


def is_formula(text: str) -> bool:
    """Whether a spreadsheet may run this cell."""
    if text.startswith(CUTS):
        return True
    for c in (plain for one in text for plain in unicodedata.normalize("NFKC", one)):      # a full-width sign becomes the plain one
        if not (c.isspace() or c in PASSED_OVER or unicodedata.category(c) == "Cc"):
            return c in SIGNS
    return False


def harmless(text: str | None) -> str:
    """The cell to write: no spreadsheet runs it as a formula."""
    return f"'{text}" if text and is_formula(text) else text or ""


def as_typed(cell: str) -> str:
    """The text that harmless made this cell from, for a file that comes back."""
    return cell[1:] if cell.startswith("'") and is_formula(cell[1:]) else cell
