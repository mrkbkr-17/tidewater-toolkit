"""The code can be read by the oldest Python pyproject.toml promises (3.11), also when the tests run on a newer one."""

from __future__ import annotations

import io
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted([*(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").glob("*.py")])


def newer_f_strings(source: str) -> list[int]:
    """The lines where an f-string uses its own quotes again inside its braces, which only Python 3.12 and newer read."""
    open_quotes: list[str] = []
    lines = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        kind = tokenize.tok_name[token.type]
        if kind in ("FSTRING_START", "STRING") and open_quotes:
            quote = token.string.lstrip("rRbBuUfF")
            if any(quote.startswith(outer) for outer in open_quotes):
                lines.append(token.start[0])
        if kind == "FSTRING_START":
            open_quotes.append(token.string.lstrip("rRfF"))
        elif kind == "FSTRING_END":
            open_quotes.pop()
    return lines


@pytest.mark.skipif(sys.version_info < (3, 12), reason="this Python refuses such a line itself")
def test_the_search_finds_such_a_line():
    assert newer_f_strings('a = 1\nb = f"{len("x")}"\n') == [2]
    assert newer_f_strings("a = f\"{len('x')}\"\n") == []


def test_no_line_needs_a_newer_python():
    assert FILES
    found = {}
    for path in FILES:
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
        if lines := newer_f_strings(source):
            found[str(path.relative_to(ROOT))] = lines
    assert found == {}
