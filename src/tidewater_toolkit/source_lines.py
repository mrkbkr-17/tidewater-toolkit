"""Where a pattern is found in a Python source: for the tests that keep a tool on one format (money, measure and dates .by_hand)."""

from __future__ import annotations

import re


def lines_with(pattern: re.Pattern[str], source: str) -> list[int]:
    """The line numbers, from 1, where the pattern starts."""
    return [source.count("\n", 0, m.start()) + 1 for m in pattern.finditer(source)]
