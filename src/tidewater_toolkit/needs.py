"""What a tool says for the console's messages ("Tell me"): its kinds of things that need somebody, and the answer to GET /v1/needs
when the console asks by itself, while no page is open (serve.sign_alone).

The manifest's needs_you, only of a tool with the method needs_alone:

    {"asks_aws": false, "kinds": [{"key": "budget-likely", "name": "Likely over budget", "one": ..., "many": ...}]}

asks_aws true: the tool would call AWS to answer. every_minutes then says how often it reads anyway, and the console asks no more often.
The answer: {"items": [{id, kind?, title, why}], "asked_aws": bool, "read_at": time of the last reading in UTC, or null}."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from .fields import SHORT_KEY

KEY = SHORT_KEY
MAX_WORDS = 60                      # characters of a kind's name
EVERY = (60, 7 * 24 * 60)           # minutes: the least and the most every_minutes may say
FIELDS = ("id", "kind", "title", "why")       # of an item, for the console alone: nothing can be answered, so no choices


class NeedsError(ValueError):
    """The tool's own mistake in its kinds or its answer, in plain words."""


def _kind_problem(kind: Any) -> str:
    if not isinstance(kind, dict) or not set(kind) <= {"key", "name", "one", "many"}:
        return "a kind has key, name and, when wanted, one and many"
    if not isinstance(kind.get("key"), str) or not KEY.fullmatch(kind["key"]):
        return "a kind's key is small letters, digits and hyphens, a letter first, at most 40"
    if any(not isinstance(kind.get(k, "-"), str) or not 0 < len(kind.get(k, "-").strip()) <= MAX_WORDS for k in ("name", "one", "many")) or "name" not in kind:
        return f"the kind {kind['key']} needs a name of 1 to {MAX_WORDS} characters, and so do one and many when they are there"
    return ""


def manifest_problems(said: Any) -> list[str]:
    """What is wrong with a manifest's needs_you, in plain words."""
    if not isinstance(said, dict) or not isinstance(said.get("asks_aws"), bool) or not isinstance(said.get("kinds"), list):
        return ["needs_you must be {asks_aws: true or false, kinds: [...]}"]
    out = [f"needs_you: {p}" for p in map(_kind_problem, said["kinds"]) if p]
    keys = [k["key"] for k in said["kinds"] if not _kind_problem(k)]
    if len(set(keys)) != len(keys):
        out.append("needs_you: two kinds have the same key")
    every = said.get("every_minutes")
    if said["asks_aws"]:
        if type(every) is not int or not EVERY[0] <= every <= EVERY[1]:
            out.append(f"needs_you: a tool that asks AWS says every_minutes, a whole number from {EVERY[0]} to {EVERY[1]}")
    elif "every_minutes" in said:
        out.append("needs_you: every_minutes is only for a tool that asks AWS")
    return out


def answer(items: Iterable[Mapping[str, Any]], *, asked_aws: bool, read_at: datetime | None) -> dict[str, Any]:
    """What needs_alone returns. items: as for Needs you (pages.need). asked_aws: whether giving this answer called AWS. read_at: when
    the reading it comes from was; None when there was none."""
    if read_at is not None and read_at.tzinfo is None:
        raise NeedsError("read_at needs a time zone")
    at = None if read_at is None else read_at.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return check({"items": [dict(one) for one in items], "asked_aws": asked_aws, "read_at": at})


def check(doc: Any) -> dict[str, Any]:
    """The answer with the fields of the contract and no others, or NeedsError. No error repeats what an item says."""
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list) or not isinstance(doc.get("asked_aws"), bool):
        raise NeedsError("it has items, and asked_aws true or false")
    if doc.get("read_at") is not None and not isinstance(doc["read_at"], str):
        raise NeedsError("read_at is a time or null")
    items = []
    for one in doc["items"]:
        if not isinstance(one, dict) or any(not isinstance(one.get(k), str) or not one[k] for k in ("id", "title")) or not isinstance(one.get("why", ""), str):
            raise NeedsError("an item needs an id and a title, in text")
        if one.get("kind") is not None and not (isinstance(one["kind"], str) and KEY.fullmatch(one["kind"])):
            raise NeedsError("an item's kind is not in the form of a key")
        items.append({k: one[k] for k in FIELDS if one.get(k) is not None})
    return {"items": items, "asked_aws": doc["asked_aws"], "read_at": doc.get("read_at")}
