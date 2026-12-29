"""What is kept once a tool is on: turn-on.json in its state folder, for this user only. No secret is in it.

A record that is there and cannot be read stops the tool (Damaged). It must not read as "not on": the tool would then go on with the
sign-in of whoever runs it, which may do far more than the role.

Beside it is the mark for "off": a file named turned-off. Nothing is sent to AWS while it is there; what it says does not matter, so one
that cannot be read keeps the tool off too. With the record beside it the tool is off for now (paused); without it the tool was
disconnected (left). Each press writes a new word into it, so that Connect again can tell a press that came meanwhile.

The installed service's folder is closed to everybody else, so a command that a person runs with a folder of their own could not see that
mark. While the tool is off for now, the service therefore keeps a second one in its public folder (OFF_FOR_ALL), and the door of
everybody else asks for that one too. It holds one fixed sentence and nothing private.
"""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..files import NotSaved, make_folder, write_whole
from ..settings import SettingsError
from . import words as W
from .facts import Answers, Facts
from .signin import Connection, parse

FILE, FORMAT, OFF = "turn-on.json", 1, "turned-off"
INSTALLED = Path("/var/lib/tidewater")      # each installed tool's folder is in it, under the tool's id
OFF_FOR_ALL = "public/off-for-now"          # in that folder; everyone on this computer may read it, only the service writes it


class Damaged(SettingsError):
    """The record is there and can't be read."""


class TurnedOff(ValueError):
    """The tool is off for now, or was disconnected. Nothing was sent to AWS."""


@dataclass(frozen=True)
class Link:
    """A tool that is on. answers: what the person typed for its level; {} for a tool that asks nothing."""

    connection: Connection
    answers: Answers = field(default_factory=dict)

    @property
    def level(self) -> str:
        """The level picked, from the connection itself."""
        return self.connection.level

    @property
    def region(self) -> str:
        """The connection's region, where the stack is."""
        return self.connection.region

    @property
    def account(self) -> str:
        """The AWS account the connection leads to."""
        return self.connection.account


def _there(path: Path) -> bool:
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:         # it can't be looked at: never read as "not there"
        return True
    return True


class Record:
    """What one tool kept, in its state folder."""

    def __init__(self, facts: Facts, state: str | os.PathLike[str]) -> None:
        self.facts, self.state = facts, Path(state).expanduser()
        self.path, self._mark = self.state / FILE, self.state / OFF
        installed = INSTALLED / facts.id
        self._mark_for_all, self._of_service = installed / OFF_FOR_ALL, self.state.is_relative_to(installed)

    # ------------------------------------------------------------ the connection

    def read(self) -> Link | None:
        """The Link, also while the tool is off for now; None when it was never turned on here, or was disconnected. Raises Damaged."""
        damaged = Damaged(W.say(self.facts, W.DAMAGED))
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise damaged from None
        try:
            if doc["format"] != FORMAT or not isinstance(doc.get("answers", {}), dict):
                raise ValueError
            return Link(parse(self.facts, doc["value"]), doc.get("answers", {}))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise damaged from None

    def read_or_none(self) -> Link | None:
        """For the setup itself: a record that can't be read may be replaced there, so it counts as none."""
        try:
            return self.read()
        except Damaged:
            return None

    def save(self, link: Link) -> None:
        """NotSaved when it could not be written; the tool then stands as before."""
        make_folder(self.state, 0o700, "the folder for what was read")
        doc = {"format": FORMAT, "value": link.connection.value, **({"answers": link.answers} if link.answers else {})}
        write_whole(self.path, json.dumps(doc, indent=1) + "\n", 0o600, "the connection")
        self.clear_mark()       # set up again, from off for now or after a disconnect

    def forget(self) -> None:
        """OSError: it could not be deleted."""
        self.path.unlink(missing_ok=True)
        with suppress(OSError):     # disconnected, no longer off for now; if it stays, others stay off until the service starts again
            self.tell_everyone()

    def kept(self) -> bool:
        """Whether a record is there, also one that can't be read."""
        return _there(self.path)

    # ------------------------------------------------------------ off

    def turned_off(self) -> bool:
        """Whether somebody turned the tool off here, for now or for good. paused and left tell which."""
        return _there(self._mark)

    def paused(self) -> bool:
        """Off for now: Connect again goes on with what was kept."""
        return self.turned_off() and self.kept()

    def left(self) -> bool:
        """Disconnected here, and not turned on since."""
        return self.turned_off() and not self.kept()

    def never_set_up(self) -> bool:
        """Nothing is kept here and nobody turned it off: only then may the tool go by a person's own sign-in."""
        return not self.kept() and not self.turned_off()

    def word(self) -> str | None:
        """What the mark says now; None when there is none or it can't be read."""
        try:
            return self._mark.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def put_mark(self) -> None:
        """NotSaved: it could not be written, and the tool stands as before."""
        make_folder(self.state, 0o700, "the folder for what was read")
        was_off = self.turned_off()
        write_whole(self._mark, secrets.token_hex(16) + "\n", 0o600, "that the tool is off")
        try:
            self.tell_everyone()
        except OSError:
            if not was_off:         # off for the service alone would be half an answer
                with suppress(OSError):
                    self._mark.unlink(missing_ok=True)
            raise NotSaved("that the tool is off could not be saved for everyone on this computer") from None

    def clear_mark(self) -> None:
        """Say the tool is on again. NotSaved: it could not be, and the tool may still count as off."""
        try:
            if self._of_service:
                self._mark_for_all.unlink(missing_ok=True)      # first: while it can't go, the tool is still off for the service too
            self._mark.unlink(missing_ok=True)
        except OSError:
            with suppress(OSError):
                self.tell_everyone()
            raise NotSaved("that the tool is on again could not be saved") from None

    def tell_everyone(self) -> None:
        """The mark for everybody else on this computer, as the record has it: there while the tool is off for now, else gone. Only the
        installed service writes it. OSError when it can't."""
        if not self._of_service:
            return
        if not self.paused():
            self._mark_for_all.unlink(missing_ok=True)
        elif not _there(self._mark_for_all):
            make_folder(self._mark_for_all.parent, 0o755, "the folder everyone may read")      # the package makes it
            write_whole(self._mark_for_all, W.say(self.facts, W.OFF_FOR_NOW) + "\n", 0o644, "that the tool is off")

    def off_for_all(self) -> bool:
        """The installed service is off for now, asked by anything that is not that service."""
        return not self._of_service and _there(self._mark_for_all)

    def door(self, linked: bool = False) -> Callable[[], None]:
        """What an access asks before each call: it raises TurnedOff when nothing may be sent. linked: the access works as the role of
        the record, so it ends with the record. Without it: for a person's own sign-in, which off for now stops too, also when it was pressed for the installed service."""
        def ask() -> None:
            if self.paused() or self.off_for_all():
                raise TurnedOff(W.say(self.facts, W.OFF_FOR_NOW))
            if linked and not self.kept():
                raise TurnedOff(W.say(self.facts, W.OFF_GONE))
        return ask


def in_use(facts: Facts, settings: Any) -> Link | None:
    """The connection the tool works with; None when a role named in the settings, or a person's own sign-in, is used. Raises Damaged."""
    return None if settings.role_arn else Record(facts, settings.state_dir).read()
