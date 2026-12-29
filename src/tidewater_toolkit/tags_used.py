"""The tags a tool sees on the things in AWS: its answer to GET /v1/tags, the same fields for every tool.

A tool with a tags_used method answers that address (serve.TagsTool). The console adds the answers up: how many things have
a tag, which things lack one, which values were used before. docs/tags.md holds the contract, with an example."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from . import tags
from .fields import Checks

FIELDS = ("read_at", "total", "tags", "things")
OWN_LIST = "own_list"       # the one field an answer may leave out: a tool that never kept a list has none
MAX_THINGS = 10_000
MAX_TEXT = 300              # characters of an id or a name


class TagsUsedError(ValueError):
    """An answer that does not have its fixed fields, in plain words. It names the place and never repeats a value."""


_fields = Checks(TagsUsedError).fields


def _people(found: Mapping[str, str]) -> dict[str, str]:
    """The tags people manage: without AWS's own and without the ones Tidewater adds by itself."""
    return {k: v or "" for k, v in found.items() if not k.lower().startswith("aws:") and not tags.is_own(k)}


def answer(things: Iterable[Mapping[str, Any]], read_at: str | None, *,
           own_list: Iterable[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """The answer, from what the tool has read already. things: rows of id, name and tags, the tags as AWS has them; the
    counting and the leaving out are done here, so every tool does them the same way.

    read_at: when that was read, in UTC as 2026-12-26T06:00:00Z; None when nothing was read yet.
    own_list: the tags the tool kept in settings of its own until now, for the console to copy once."""
    rows = [{"id": t["id"], "name": t["name"], "tags": _people(t["tags"])} for t in things]
    counts: dict[str, Counter[str]] = {}
    for row in rows:
        for k, v in row["tags"].items():
            counts.setdefault(k, Counter())[v] += 1
    doc: dict[str, Any] = {
        "read_at": read_at, "total": len(rows),
        "tags": [{"key": k, "values": [{"value": v, "count": n} for v, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))]}
                 for k, c in sorted(counts.items())],
        "things": rows[:MAX_THINGS]}
    if own_list is not None:
        doc[OWN_LIST] = [dict(r) for r in own_list]
    return check(doc)


def _rows(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise TagsUsedError(f"{where} must be a list")
    return value


def check(doc: Any) -> dict[str, Any]:
    """The answer when it has the contract's fields, else TagsUsedError. Used on the way out of a tool and where it arrives."""
    if isinstance(doc, Mapping) and OWN_LIST in doc:
        try:
            tags.parse_rules({"tag": doc[OWN_LIST]})
        except tags.TagRulesError:
            raise TagsUsedError("own_list must be rows as in the list's file: key, rule, values, new_values, help") from None
        rest: Any = {k: v for k, v in doc.items() if k != OWN_LIST}
    else:
        rest = doc
    _fields(rest, FIELDS, "the answer")
    if rest["read_at"] is not None:
        try:
            datetime.strptime(rest["read_at"], "%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            raise TagsUsedError("read_at must be a time in UTC as 2026-12-26T06:00:00Z, or null") from None
    things = _rows(rest["things"], "things")
    if len(things) > MAX_THINGS:
        raise TagsUsedError(f"things may have at most {MAX_THINGS} rows; total says how many there are")
    if not _whole(rest["total"], 0) or rest["total"] < len(things):
        raise TagsUsedError("total must be how many things were read, a whole number")
    for n, t in enumerate(things, 1):
        _fields(t, ("id", "name", "tags"), f"thing {n}")
        for part in ("id", "name"):
            if not isinstance(t[part], str) or not 0 < len(t[part]) <= MAX_TEXT:
                raise TagsUsedError(f"thing {n}: {part} must be a text of 1 to {MAX_TEXT} characters")
        if t["id"].lower().startswith("arn:"):
            raise TagsUsedError(f"thing {n}: id must not be an ARN, as it holds the account number")
        if not isinstance(t["tags"], Mapping) or not all(isinstance(x, str) for kv in t["tags"].items() for x in kv):
            raise TagsUsedError(f"thing {n}: tags must be texts by key")
    for n, row in enumerate(_rows(rest["tags"], "tags"), 1):
        _fields(row, ("key", "values"), f"tag {n}")
        if not isinstance(row["key"], str) or not row["key"]:
            raise TagsUsedError(f"tag {n}: key must be a text that is not empty")
        for v in _rows(row["values"], f"tag {n}: values"):
            _fields(v, ("value", "count"), f"tag {n}: a value")
            if not isinstance(v["value"], str) or not _whole(v["count"], 1):
                raise TagsUsedError(f"tag {n}: a value is a text with a count from 1")
    return dict(doc)


def _whole(value: Any, least: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= least
