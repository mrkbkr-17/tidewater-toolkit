"""What a tool hands over for the Catalog: its tables, buckets or databases, in parts, the same fields for every tool.

A tool with a catalog method answers GET /v1/catalog with the first part and GET /v1/catalog?after=NEXT with each one after
it, until next is null (serve.CatalogTool). The console reads the parts and passes them on; no tool calls another. check
holds the fields, on the way out of a tool and again where a part arrives. It cannot see everything: a tool itself leaves
out account numbers and the text of queries, and cleans names and comments before it hands them over."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from . import measure
from .fields import FAILED, NEVER, OK, Checks  # noqa: F401 (a tool reads the states from here)
from .plan import shows_plainly

KINDS = ("table", "view", "bucket", "database")
PART_FIELDS = ("from", "state", "words", "read_at", "next", "things")
THING_FIELDS = ("id", "kind", "name", "place", "description", "owner", "rows", "bytes", "facts", "columns", "use", "url")
USE_FIELDS = ("last", "days", "together")
DAY_FIELDS = ("day", "queries", "programs", "people")
MAX_THINGS = 200
MAX_BYTES = 1_000_000         # a whole part, by size()
MAX_FACTS = 8
MAX_COLUMNS = 1600
MAX_DAYS = 31
MAX_PEOPLE = 1000             # in one day of one table
MAX_TOGETHER = 5
MAX_NEXT = 500                # characters of next, which comes back in the address as after
MAX_NUMBER = 2 ** 53 - 1      # the largest whole number a browser reads exactly
MAX_ID, MAX_NAME, MAX_DESCRIPTION, MAX_COMMENT = 500, 300, 2000, 500
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class CatalogError(ValueError):
    """A part that does not have its fixed fields, in plain words. It names the place and never repeats a value."""


def _hides(text: str) -> bool:
    return not shows_plainly(text) or any(0xD800 <= ord(c) <= 0xDFFF for c in text)       # the last: half a letter


_CHECKS = Checks(CatalogError, _hides)
_text, _fields, _time = _CHECKS.text, _CHECKS.fields, _CHECKS.time


def size(part: Any) -> int:
    """A part's bytes as the service sends it. A tool that fills a part stops before MAX_BYTES."""
    return len(json.dumps(part, indent=2).encode())


def _or_null(value: Any, where: str, longest: int) -> str | None:
    return None if value is None else _text(value, where, longest)


def _count(value: Any, where: str, least: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= MAX_NUMBER:
        raise CatalogError(f"{where} must be a whole number, {least} or more")
    return value


def _list(value: Any, where: str, most: int) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        raise CatalogError(f"{where} must be a list")
    if len(value) > most:
        raise CatalogError(f"{where} has more than {most} entries")
    return list(value)


def _rows(value: Any, where: str, most: int, form: tuple[str, ...]) -> list[tuple[str, list[Any]]]:
    """The rows of a list of small lists, each with its place in words."""
    out = []
    for n, row in enumerate(_list(value, where, most), 1):
        if not isinstance(row, (list, tuple)) or len(row) != len(form):
            raise CatalogError(f"{where} {n} must be [{', '.join(form)}]")
        out.append((f"{where} {n}", list(row)))
    return out


def _once(values: list[Any], where: str, what: str) -> None:
    if len(set(values)) < len(values):
        raise CatalogError(f"{where} has the same {what} twice")


def _day(doc: Any, where: str) -> dict[str, Any]:
    _fields(doc, DAY_FIELDS, where)
    day = doc["day"]
    try:
        right = isinstance(day, str) and _DAY.fullmatch(day) is not None and bool(date.fromisoformat(day))
    except ValueError:
        right = False
    if not right:
        raise CatalogError(f"{where}, day must be a day in UTC, like 2026-12-23")
    queries, programs = (_count(doc[k], f"{where}, {k}") for k in ("queries", "programs"))
    people = [[_text(name, f"{at}, name", MAX_NAME), _count(count, f"{at}, queries", 1)]
              for at, (name, count) in _rows(doc["people"], f"{where}, people", MAX_PEOPLE, ("name", "queries"))]
    _once([name for name, _ in people], f"{where}, people", "name")
    if programs + sum(count for _, count in people) > queries:
        raise CatalogError(f"{where}, queries must hold everything: it is less than programs and people together")
    return {"day": day, "queries": queries, "programs": programs, "people": people}


def _use(doc: Any, sender: str, own: str, where: str) -> dict[str, Any] | None:
    if doc is None:
        return None
    _fields(doc, USE_FIELDS, where)
    days = [_day(one, f"{where}, day {n}") for n, one in enumerate(_list(doc["days"], f"{where}, days", MAX_DAYS), 1)]
    _once([d["day"] for d in days], f"{where}, days", "day")
    together = [[_id(other, sender, f"{at}, id"), _count(count, f"{at}, queries", 1)]
                for at, (other, count) in _rows(doc["together"], f"{where}, together", MAX_TOGETHER, ("id", "queries"))]
    _once([own, *(other for other, _ in together)], f"{where}, together", "id")
    return {"last": None if doc["last"] is None else _time(doc["last"], f"{where}, last"), "days": days, "together": together}


def _id(value: Any, sender: str, where: str) -> str:
    if not _text(value, where, MAX_ID).startswith(f"{sender}:"):
        raise CatalogError(f"{where} must start with the part's own from and a colon")
    return value


def _thing(doc: Any, sender: str, where: str) -> dict[str, Any]:
    _fields(doc, THING_FIELDS, where)
    own = _id(doc["id"], sender, f"{where}, id")
    if doc["kind"] not in KINDS:
        raise CatalogError(f"{where}, kind must be one of {', '.join(KINDS)}")
    url = _text(doc["url"], f"{where}, url", 1000)
    if not url.startswith("/") or url.startswith("//") or "\\" in url:
        raise CatalogError(f"{where}, url must be a page of the console, starting with one /")
    return {
        "id": own, "kind": doc["kind"], "name": _text(doc["name"], f"{where}, name", MAX_NAME),
        "place": _text(doc["place"], f"{where}, place", MAX_NAME),
        "description": _or_null(doc["description"], f"{where}, description", MAX_DESCRIPTION),
        "owner": _or_null(doc["owner"], f"{where}, owner", MAX_NAME),
        **{k: None if doc[k] is None else _count(doc[k], f"{where}, {k}") for k in ("rows", "bytes")},
        "facts": [[_text(label, f"{at}, label", 60), _text(value, f"{at}, value", MAX_NAME)]
                  for at, (label, value) in _rows(doc["facts"], f"{where}, facts", MAX_FACTS, ("label", "value"))],
        "columns": [[_text(name, f"{at}, name", MAX_NAME), _text(kind, f"{at}, type", 100),
                     _or_null(comment, f"{at}, comment", MAX_COMMENT)]
                    for at, (name, kind, comment) in _rows(doc["columns"], f"{where}, columns", MAX_COLUMNS,
                                                           ("name", "type", "comment or null"))],
        "use": _use(doc["use"], sender, own, f"{where}, use"), "url": url}


def check(part: Any) -> dict[str, Any]:
    """The part with exactly its fields, or CatalogError. Null is "not known", never 0 or a guess.

    from: the tool's own short key, such as redshift. state: ok; never (nothing was read yet, so no things); failed (the
    last look did not work: things and read_at are of the one before). words: why, for people; with ok it may be empty, or
    say what the list leaves out. read_at: when the tool read, with its time zone, the same in every part of one round.
    next: what to ask for after this part, or null when it is the last. use: null when it is not counted; its days are
    whole days in UTC that the tool read in full, and in a day queries holds everything, programs the part run by programs."""
    _fields(part, PART_FIELDS, "the part")
    sender, state, words, read_at, after, things = (part[f] for f in PART_FIELDS)
    _CHECKS.sender(sender)
    _CHECKS.state(state)
    if state != OK or words != "":
        _text(words, "words", 300)
    if read_at is not None:
        _time(read_at, "read_at")
    things = _list(things, "things", MAX_THINGS)
    _CHECKS.fits(state, read_at, things)
    _or_null(after, "next", MAX_NEXT)
    if after is not None and not things:
        raise CatalogError("next must be null in a part without things")
    rows = [_thing(one, sender, f"thing {n}") for n, one in enumerate(things, 1)]
    _once([r["id"] for r in rows], "things", "id")
    out = {"from": sender, "state": state, "words": words, "read_at": read_at, "next": after, "things": rows}
    if size(out) > MAX_BYTES:
        raise CatalogError(f"the part is larger than {measure.count(MAX_BYTES, 'byte', exact=True)}; send fewer things in it")
    return out
