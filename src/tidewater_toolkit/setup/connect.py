"""Leaving: turn off for now, Connect again, and Disconnect. This computer's half of the console's page AWS connection. The console
draws every screen and asks the person first; this answers the calls under /v1/setup/connect:

    where        what this computer is connected to, read here and never from AWS
    pause        off for now: one mark on this computer (record.py). The key stays, and nothing more is sent to AWS
    resume       on again with what was kept, once AWS has said who this computer is (GetCallerIdentity, which needs no permission)
    disconnect   this computer's key and the connection are deleted. Works from off for now too

Nothing here makes, changes or deletes anything in AWS: the stack is deleted by its owner, on AWS's own page (link).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from ..apply import error_code
from ..aws import RoleSwitchFailed
from ..files import NotSaved
from . import signin as S
from . import words as W
from .facts import Facts
from .page import SetupError
from .record import Link, Record

CONNECT = "/v1/setup/connect"
WHERE, PAUSE, RESUME, DISCONNECT = CALLS = tuple(f"{CONNECT}/{call}" for call in ("where", "pause", "resume", "disconnect"))

BY_HAND = ("{name} was not turned on from here: this computer's settings name its AWS role themselves (role_arn), and it is used "
           "until that is taken out.")
OWN_SIGN_IN = "{name} was not turned on from here: it uses this computer's own AWS sign-in, when there is one."
ANOTHER_WAY = ("This computer's settings name the role themselves (role_arn), so {name} was not turned on from here and nothing was "
               "changed. Take role_arn out of the settings file to stop using that role.")
NOT_ON = "{name} is not turned on from this computer. Nothing was changed."
NOT_SAVED = "This computer could not save that {tool} is off for now, so nothing has changed. Free some room on its disk, then try again."
NOT_SAVED_ON = ("This computer could not save that {tool} is connected again, so it is still off for now. Free some room on its disk, "
                "then try again.")
NOT_KEPT = "{tool} is not connected on this computer, so there is nothing to connect again. Set it up again."
NOT_READ = "This computer can no longer read what it kept about {tool}, so it can’t connect again. Disconnect, or set it up again."
NO_KEY = "This computer’s key for {tool} isn’t there any more, or it has expired. Set up {tool} again."
REFUSED = "AWS did not accept this computer. The stack {stack} may have been deleted or changed."
NO_ANSWER = "{tool} got no answer from AWS, so it is still off for now. Check this computer’s network, then try again."
WRONG_TIME = "AWS did not accept this computer’s clock, so {tool} is still off for now. Set the clock right, then try again."
MEANWHILE = "{tool} was turned off again while AWS was asked, so it stays off."
NOT_NOTED = ("This computer could not write down that {tool} is disconnected, so nothing has changed. Free some room on its disk, then "
             "try again.")
KEY_STAYS = "This computer could not delete {tool}’s sign-in key, so {tool} still works with AWS. Nothing has changed."
STILL_OFF = "This computer could not delete {tool}’s sign-in key. {tool} is still off for now."
HALF = "This computer deleted {tool}’s sign-in key, but not the rest of what it kept. {tool} is off. Try again."

# What AWS answers when the key, the role or the stack's parts are not there or not trusted any more.
GONE = {"AccessDenied", "AccessDeniedException", "InvalidClientTokenId", "UnrecognizedClientException", "ResourceNotFoundException",
        "ValidationException", "SignatureDoesNotMatch", "HTTP400", "HTTP401", "HTTP403", "HTTP404"}


class NotDone(SetupError):
    """gone: AWS refuses what was kept, so only a new setup helps. The console has its own words for that."""

    def __init__(self, status: int, message: str, gone: bool = False) -> None:
        super().__init__(status, message)
        self.gone = gone

    def doc(self) -> dict[str, Any]:
        """The answer as JSON. reason "gone": what was kept cannot be used again, so the page offers a new setup."""
        return {**super().doc(), **({"reason": "gone"} if self.gone else {})}


def stack_link(region: str, stack: str) -> str:
    """AWS's page that lists the stack, where its owner updates or deletes it."""
    return (f"https://{region}.console.aws.amazon.com/cloudformation/home?region={region}"
            f"#/stacks?filteringText={stack}&filteringStatus=active&viewNested=true")


def place(link: Link) -> dict[str, str]:
    """Where the tool is set up in AWS, with the address of its stack in the AWS console."""
    c = link.connection
    return {"account": c.account, "region": c.region, "stack": c.stack, "link": stack_link(c.region, c.stack)}


class Connect:
    """on_change(): the service goes on with what is kept now, and drops the access to AWS it holds, before a call is answered.
    delete_read(): deletes what the tool read from AWS and kept here, and says whether all of it is gone; leave it out when the tool does
    not do that at a disconnect. account(link): who AWS says this computer is; the sample hands in a stand-in. own_sign_in(): as for Page;
    without it, regions in the settings say that a person's own sign-in is used."""

    def __init__(self, facts: Facts, settings: Any, on_change: Callable[[], None] = lambda: None,
                 delete_read: Callable[[], bool] | None = None, account: Callable[[Link], str] | None = None,
                 own_sign_in: Callable[[], bool] | None = None) -> None:
        self.facts, self.settings, self.on_change, self.delete_read = facts, settings, on_change, delete_read
        self.record, self.key = Record(facts, settings.state_dir), S.Key(facts, settings.state_dir)
        self.own_sign_in = own_sign_in or (lambda: bool(getattr(settings, "regions", ())))
        self.sample = account is not None       # a sample has no key
        self._account = account or self._who
        self._lock = threading.Lock()

    def answer(self, method: str, path: str) -> dict[str, Any]:
        """One of CALLS."""
        if method != "POST":
            raise SetupError(405, "use POST")
        return {WHERE: self.where, PAUSE: self.pause, RESUME: self.resume, DISCONNECT: self.disconnect}[path]()

    def _no(self, status: int, words: str, gone: bool = False, **more: str) -> NotDone:
        return NotDone(status, W.say(self.facts, words, **more), gone)

    def where(self) -> dict[str, Any]:
        """How the tool stands now, for its page: on, paused, left or off, and which other way it reaches AWS, if any."""
        record, link, paused = self.record, self.record.read_or_none(), self.record.paused()
        if link and (paused or not self.settings.role_arn):
            reads = {"deletes_read": True} if self.delete_read else {}
            return {"connected": not paused, "state": "paused" if paused else "on", **place(link), **reads}
        doc = {"connected": False, "state": "left" if record.left() else "off"}
        if paused:      # the record can't be read: off, and nothing to show
            return {**doc, "state": "paused"}
        if self.settings.role_arn:
            return {**doc, "another_way": W.say(self.facts, BY_HAND)}
        own = record.never_set_up() and self.own_sign_in()
        return {**doc, "another_way": W.say(self.facts, OWN_SIGN_IN)} if own else doc

    # ------------------------------------------------------------ off for now, and on again

    def pause(self) -> dict[str, Any]:
        """Turn the tool off for now. The record and the key stay, so resume can go on with them; nothing changes in AWS."""
        with self._lock:
            if not self.record.paused():
                if self.settings.role_arn:
                    raise self._no(409, ANOTHER_WAY)
                if not self.record.kept():
                    raise self._no(409, NOT_ON)
            try:
                self.record.put_mark()      # also when it is off already: a Connect again under way then stops
            except NotSaved:
                if not self.record.paused():
                    raise self._no(500, NOT_SAVED) from None
            self.on_change()
        return {"state": "paused"}

    def _who(self, link: Link) -> str:
        """The account AWS says this computer is signed in to, with the key that was kept. Asked once, and not through the door."""
        return S.OwnSignIn(self.settings.state_dir, link.connection, {}, quick=True).account_id()

    def resume(self) -> dict[str, Any]:
        """Go on with what was kept, after AWS has answered with it. Refused when something else turned the tool off or on
        meanwhile, and never done with another sign-in of this computer."""
        if not self.record.kept():
            raise self._no(409, NOT_KEPT, gone=True)
        if not self.record.turned_off():
            return {"state": "on"}
        before, link = self.record.word(), self.record.read_or_none()
        if link is None:
            raise self._no(409, NOT_READ, gone=True)
        if not self.sample and not self.key.works():        # never another sign-in of this computer instead
            raise self._no(409, NO_KEY, gone=True)
        self._ask_aws(link)
        with self._lock:
            if self.record.word() != before or not self.record.kept():
                raise self._no(409, MEANWHILE)
            try:
                self.record.clear_mark()
            except NotSaved:
                raise self._no(500, NOT_SAVED_ON) from None
            self.on_change()
        return {"state": "on"}

    def _ask_aws(self, link: Link) -> None:
        """Nothing when AWS still knows this computer in that account; else a NotDone."""
        refused = self._no(409, REFUSED, gone=True, stack=link.connection.stack)
        try:
            found = self._account(link)
        except Exception as e:  # noqa: BLE001 - every kind of no is one plain sentence; AWS's own words stay out
            code = e.cause_code if isinstance(e, RoleSwitchFailed) else error_code(e)
            if code in GONE:
                raise refused from None
            if code == "NoCredentialsError":
                raise self._no(409, NO_KEY, gone=True) from None
            raise self._no(503, WRONG_TIME if code == "RequestTimeTooSkewed" else NO_ANSWER) from None
        if found != link.account:
            raise refused

    # ------------------------------------------------------------ for good

    def disconnect(self) -> dict[str, Any]:
        """Take the record and the key off this computer. The stack in AWS stays: "was" says where it is, so the page can show
        how to delete it."""
        with self._lock:
            link, kept, was_off = self.record.read_or_none(), self.record.kept(), self.record.turned_off()
            if not kept and not self.key.there():
                if self.settings.role_arn:
                    raise self._no(409, ANOTHER_WAY)
                return {"was": None, **self._read_deleted()}
            try:
                self.record.put_mark()      # first: a disk that can't take it is found before the key goes
            except NotSaved:
                raise self._no(500, NOT_NOTED) from None
            self._take_away(was_off)
            if not kept and not was_off:    # only a key of a setup that was never finished
                self._as_it_was()
            self.on_change()
            return {"was": place(link) if link else None, **self._read_deleted()}

    def _take_away(self, was_off: bool) -> None:
        try:
            self.key.remove()
        except OSError:
            if not was_off:
                self._as_it_was()
            self.on_change()
            raise self._no(500, STILL_OFF if self.record.turned_off() else KEY_STAYS) from None
        try:
            self.record.forget()
        except OSError:
            self.on_change()
            raise self._no(500, HALF) from None

    def _read_deleted(self) -> dict[str, bool]:
        return {"read_deleted": bool(self.delete_read())} if self.delete_read else {}

    def _as_it_was(self) -> None:
        try:
            self.record.clear_mark()
        except NotSaved:
            pass        # it stays off, and where() says so
