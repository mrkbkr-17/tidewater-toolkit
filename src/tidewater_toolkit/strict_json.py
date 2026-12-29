"""JSON from outside, read strictly: what json.loads lets through but another reader sees differently, or that makes it
fail, is refused in one plain line.

json.loads takes NaN and Infinity, which are not JSON; turns 1e999 into infinity; keeps the last of two values given
under one name, so whoever checked the first sees another document; and gives up on deep nesting at a depth that depends
on the Python version. Depth is therefore counted in the text, before it is read.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

MAX_DEPTH = 100         # far deeper than a plan sent back to apply, the deepest thing a tool is given
NOT_TEXT, NOT_JSON, TOO_DEEP, TWICE, NOT_OBJECT = "not-text", "not-json", "too-deep", "twice", "not-object"
WORDS = {
    NOT_TEXT: "the body is not JSON",
    NOT_JSON: "the body is not JSON",
    TOO_DEEP: "the body is not JSON",
    TWICE: "the body gives the same name twice in one place; send each once",
    NOT_OBJECT: "the body must be a JSON object",
}
_MARKS = re.compile(r'"(?:[^"\\]|\\.)*+"?|[\[\]{}]', re.DOTALL)     # a whole text (its brackets are no depth), or one bracket


class JsonRefused(ValueError):
    """JSON that is not taken. str() is one plain line; kind is the key in WORDS."""

    def __init__(self, kind: str, words: str) -> None:
        super().__init__(words)
        self.kind = kind


class Twice(Exception):
    """A name given twice. Not a ValueError, so it is told from text that is no JSON."""


def too_deep(text: str, limit: int = MAX_DEPTH) -> bool:
    """Whether lists and objects sit more than limit deep in JSON text, also in text that is cut short."""
    depth = 0
    for found in _MARKS.finditer(text):
        mark = found.group()
        if mark in ("[", "{"):
            depth += 1
            if depth > limit:
                return True
        elif mark in ("]", "}"):
            depth -= 1
    return False


def once_each(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """json.loads's object_pairs_hook that refuses a name given twice in one place (Twice): a reader would see one
    value and the tool take the other."""
    doc = dict(pairs)
    if len(doc) != len(pairs):
        raise Twice
    return doc


def _no_constant(text: str) -> Any:
    raise ValueError(f"{text} is not a JSON number")


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("a number too large for JSON")
    return value


def read_object(body: bytes, *, numbers: bool = True, deepest: int | None = MAX_DEPTH, twice: bool = False,
                words: Mapping[str, str] | None = None) -> dict[str, Any]:
    """A request's body as a JSON object, or JsonRefused. An empty body is an empty object.

    numbers: refuse NaN, Infinity and a number too large to read back. deepest: how deep it may be nested; None for as
    deep as this Python reads. twice=True takes a name given twice (the last value counts). words: a tool's own sentences
    in place of some of WORDS."""
    say = {**WORDS, **(words or {})}
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as e:
        raise JsonRefused(NOT_TEXT, say[NOT_TEXT]) from e
    if deepest is not None and too_deep(text, deepest):
        raise JsonRefused(TOO_DEEP, say[TOO_DEEP])
    how: dict[str, Any] = {"parse_constant": _no_constant, "parse_float": _finite} if numbers else {}
    if not twice:
        how["object_pairs_hook"] = once_each
    try:
        doc = json.loads(text or "{}", **how)
    except Twice as e:
        raise JsonRefused(TWICE, say[TWICE]) from e
    except RecursionError as e:
        raise JsonRefused(TOO_DEEP, say[TOO_DEEP]) from e
    except ValueError as e:     # no JSON, or a number too long or too large
        raise JsonRefused(NOT_JSON, say[NOT_JSON]) from e
    if not isinstance(doc, dict):
        raise JsonRefused(NOT_OBJECT, say[NOT_OBJECT])
    return doc
