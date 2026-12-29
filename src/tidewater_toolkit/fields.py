"""The checks shared by the lists a tool hands to the console (catalog, unused, tags_used): the same fields, texts and times.

Each list has its own error, so a Checks is made with it. No message repeats a value: it can be private."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

OK, NEVER, FAILED = "ok", "never", "failed"        # a list's state
SHORT_KEY = re.compile(r"[a-z][a-z0-9-]{0,39}")    # a tool's short key, or a kind's
_ARN = re.compile(r"\barn:aws", re.I)


class Checks:
    """The shared checks, each refusing with the list's own error.

    hides: whether a text holds a character that cannot be shown. The lists differ there on purpose: a table's name from the Catalog
    may not turn the text around it."""

    def __init__(self, error: type[ValueError], hides: Callable[[str], bool] = lambda _text: False) -> None:
        self.error, self.hides = error, hides

    def fields(self, doc: Any, wanted: tuple[str, ...], where: str) -> None:
        """Exactly these fields, none missing and none more."""
        if not isinstance(doc, Mapping):
            raise self.error(f"{where} must be an object")
        missing = [f for f in wanted if f not in doc]
        if missing:
            raise self.error(f"{where} has no {', '.join(missing)}; send null for what is not known")
        if len(doc) > len(wanted):
            raise self.error(f"{where} has a field too many; the fields are {', '.join(wanted)}")

    def text(self, value: Any, where: str, longest: int) -> str:
        """A text with something in it, that can be shown and holds no ARN."""
        if not isinstance(value, str) or not value.strip():
            raise self.error(f"{where} must be a text that is not empty")
        if len(value) > longest:
            raise self.error(f"{where} is longer than {longest} characters")
        if self.hides(value):
            raise self.error(f"{where} holds a character that cannot be shown, or a line break")
        if _ARN.search(value):
            raise self.error(f"{where} holds an ARN, which can hold an account number")
        return value

    def time(self, value: Any, where: str) -> str:
        """A time that says its zone."""
        try:
            aware = datetime.fromisoformat(value).tzinfo is not None
        except (TypeError, ValueError):
            aware = False
        if not aware:
            raise self.error(f"{where} must be a time with its time zone, like 2026-12-24T06:00:00+00:00")
        return value

    def sender(self, value: Any) -> str:
        """A list's from: the tool's short key."""
        if not isinstance(value, str) or not SHORT_KEY.fullmatch(value):
            raise self.error("from must be the tool's short key: small letters, digits and dashes")
        return value

    def state(self, value: Any) -> str:
        """A list's state."""
        if value not in (OK, NEVER, FAILED):
            raise self.error("state must be ok, never or failed")
        return value

    def fits(self, state: str, read_at: Any, things: Any) -> None:
        """That the state, the time of the reading and the things belong together."""
        if (state == NEVER and (things or read_at is not None)) or (read_at is None and (state == OK or things)):
            raise self.error("read_at and things do not fit the state: never has neither, and things need the time they were read")
