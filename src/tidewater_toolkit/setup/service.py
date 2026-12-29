"""The calls of the setup behind the tool's service. The service takes them in with

    class RdsService(SetupCalls, Service): ...
    RdsService(tool, secret=..., tool_id="rds", setup=Page(FACTS, settings, on_done=...), connect=Connect(FACTS, settings, ...))

and the manifest says "setup_page": True and "setup_steps": [turn_on_step(FACTS)]. They are for admins the console signed, and nobody else: not for a service that stands open on
this machine, as any program or web page on it could then ask for a setup file or connect the tool elsewhere.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from ..serve import HttpError, _json, _person_header, _read_header
from . import words as W
from .connect import CALLS as CONNECT_CALLS
from .connect import Connect
from .page import CALLS as PAGE_CALLS
from .page import Page, SetupError

ADMIN = "admin"         # the one role the console signs for its admins


class SetupCalls:
    """Put it before Service in the class line. setup None: the tool offers no setup, and the calls are not there."""

    def __init__(self, *args: Any, setup: Page | None = None, connect: Connect | None = None, **given: Any) -> None:
        super().__init__(*args, **given)
        self.setup, self.connect = setup, connect
        if connect is not None:
            with suppress(OSError):     # a mark left behind, or lost, is put right at each start
                connect.record.tell_everyone()

    def for_setup(self, path: str) -> bool:
        """Whether a path is one of these calls: they ask for an admin themselves, and word a no as the console reads it."""
        return (self.setup is not None and path in PAGE_CALLS) or (self.connect is not None and path in CONNECT_CALLS)

    def _setup_admin(self, headers: dict[str, str]) -> None:
        """The console signs who is calling, for one tool, with "roles" ["admin"] and "team" true. Anything else is refused."""
        facts = (self.setup or self.connect).facts
        if self.open:
            raise SetupError(403, W.say(facts, W.FROM_CONSOLE))
        try:
            claims = _read_header(self.secret or "", _person_header(headers), self.clock(), self.tool_id)[1]
        except HttpError as e:
            raise SetupError(e.status, e.message) from None
        if not self.tool_id or claims.get("aud") != self.tool_id or claims.get("roles") != [ADMIN] or claims.get("team") is not True:
            raise SetupError(403, W.say(facts, W.ADMINS_ONLY))

    def _route(self, method: str, target: str, headers: dict[str, str], body: bytes) -> Any:
        path = target.partition("?")[0].rstrip("/")
        if not self.for_setup(path):
            return super()._route(method, target, headers, body)
        self._setup_admin(headers)
        if path in CONNECT_CALLS:
            return self.connect.answer(method, path)
        try:
            given = _json(body) if method == "POST" else {}
        except HttpError as e:
            raise SetupError(e.status, e.message) from None
        return self.setup.answer(method, path, given)
