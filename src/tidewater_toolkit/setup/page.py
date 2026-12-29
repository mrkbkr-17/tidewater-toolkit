"""A tool's own page in the console and its setup. The console draws every screen; this gives the words and answers the calls under
/v1/setup/page:

    GET          the words, and whether the tool is on here (from this computer, never from AWS)
    POST file    the setup file, with every answer in it
    POST part    the same as a part of one setup file for all tools, for a console that joins them
    POST parse   what the value from AWS says; no call to AWS
    POST test    signs in with it and says what was tried: the only call that reaches AWS (trial.py)
    POST save    keeps the connection, right after a test of the same value that went well

and GET or POST /v1/setup/turn-on, the manifest's setup step (step()): whether the tool is on, and in which account.

The stack is made in the right AWS account when the value AWS gives back names it: test and save refuse a value from another account than
the one entered in the console, the one the tool is on in, or the one in the tool's settings, before AWS is asked and before
anything is kept. A change of level, up or down, is the same way again with "change": true; until save the tool works as before.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from typing import Any

from ..files import NotSaved
from ..serve import HttpError
from . import signin as S
from . import template as T
from . import trial
from . import words as W
from .facts import Answers, Facts, WrongAnswers
from .record import Link, Record

PAGE = "/v1/setup/page"
FILE, PART, PARSE, TEST, SAVE = (f"{PAGE}/{call}" for call in ("file", "part", "parse", "test", "save"))
STEP = "/v1/setup/turn-on"
CALLS = (PAGE, FILE, PART, PARSE, TEST, SAVE, STEP)

_ADDRESS = re.compile(r"https?://[A-Za-z0-9.:\[\]-]{1,260}(?:/[A-Za-z0-9._~/-]{0,200})?")
_RETURN_KEY = re.compile(r"[\x21-\x7e]{1,200}")


class SetupError(HttpError):
    """A refusal as the console's setup reads it: the sentence under "error"."""

    def doc(self) -> dict[str, Any]:
        """The answer as JSON. The message is under "error" too, where the setup page looks for it."""
        return {**super().doc(), "error": self.message}


def turn_on_step(facts: Facts) -> dict[str, Any]:
    """What the manifest lists in setup_steps. With it the console sends the account number that was entered to test and save."""
    return W.step(facts, STEP)


class Page:
    """settings: the tool's own, with state_dir, role_arn and account_id. on_done(link): the service goes on with the new connection and
    drops the access it held. aws: (connection) -> the access the test uses, for the sample and for tests.
    sample: made-up data; its file is one AWS refuses, and no key is made. own_sign_in(): whether the tool works with a person's own
    sign-in, or one from before this setup; told without asking AWS. The page then says "on", or the console would draw the setup in place
    of a tool that works. It is asked only while nothing was set up or turned off here."""

    def __init__(self, facts: Facts, settings: Any, on_done: Callable[[Link], None] = lambda link: None,
                 aws: Callable[[S.Connection], Any] | None = None, sample: bool = False,
                 sleep: Callable[[float], None] = time.sleep, steady: Callable[[], float] = time.monotonic,
                 own_sign_in: Callable[[], bool] = lambda: False) -> None:
        if sample and aws is None:
            raise ValueError("a sample needs a stand-in for AWS")       # or its test would ask the real one
        self.facts, self.settings, self.on_done, self.sample = facts, settings, on_done, sample
        self.record, self.key = Record(facts, settings.state_dir), S.Key(facts, settings.state_dir)
        self.aws = aws or (lambda c: S.OwnSignIn(settings.state_dir, c, trial.allowed(facts), quick=True))
        self.sleep, self.steady, self.own_sign_in = sleep, steady, own_sign_in
        self._lock = threading.Lock()
        self._tested: S.Connection | None = None

    def answer(self, method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """One of CALLS."""
        if path == STEP:        # a press moves nothing on here, as the setup is on the tool's own page: it answers the same as a look
            return self.step()
        wanted = "GET" if path == PAGE else "POST"
        if method != wanted:
            raise SetupError(405, f"use {wanted}")
        if path == PAGE:
            return self.words()
        return {FILE: self.file, PART: self.part, PARSE: self.parse, TEST: self.test, SAVE: self.save}[path](body)

    def _no(self, status: int, words: str, **more: str) -> SetupError:
        return SetupError(status, W.say(self.facts, words, **more))

    def _stands(self) -> tuple[Link | None, bool]:
        """(the connection of this setup, whether the tool is on another way: a role in the settings, or a person's own sign-in)."""
        if self.settings.role_arn:
            return None, True
        return self.record.read_or_none(), self.record.never_set_up() and bool(self.own_sign_in())

    def words(self) -> dict[str, Any]:
        """Every sentence of the setup page, for how the tool stands now."""
        return W.page(self.facts, *self._stands())

    def step(self) -> dict[str, Any]:
        """This tool's line in the console's list of setup steps: done or not, and for which account."""
        link, other_way = self._stands()
        return W.step_stands(self.facts, bool(link or other_way), link.account if link else self.settings.account_id)

    # ------------------------------------------------------------ the setup file

    def _open(self) -> None:
        if not (self.facts.ready or self.sample):
            raise self._no(403, W.SWITCHED_OFF)
        if self.settings.role_arn:
            raise self._no(409, W.BY_HAND)

    def _choices(self, given: dict[str, Any], joint: bool) -> tuple[str, str]:
        """(the level, the region) of a setup file. joint: it is for the one stack of all tools. A file for another stack than the
        connected one is refused: it would take the other tools away, or make a role that is there already."""
        self._open()
        level, region = given.get("level"), given.get("region")
        change, link = given.get("change") is True, self.record.read_or_none()
        if level not in self.facts.values:
            raise self._no(400, W.NOT_A_LEVEL)
        if change and link is None:
            raise self._no(409, W.NOT_ON)
        if link is not None and not change and not self.record.paused():        # from off for now it may be set up again
            raise self._no(409, W.ON_ALREADY)
        if not isinstance(region, str) or not S.REGION.fullmatch(region) or region.startswith(S.OTHER_PARTITIONS):
            raise self._no(400, W.NOT_A_REGION)
        if link is not None and region != link.region:
            raise self._no(409, W.STAYS_THERE)
        if link is not None and (link.connection.stack == W.JOINT) is not joint:
            raise self._no(409, W.OTHER_STACK, stack=link.connection.stack)
        return level, region

    def _answers(self, given: dict[str, Any], level: str, region: str) -> Answers:
        """What the person typed for this level, checked."""
        if not self.facts.level(level).asks:
            return {}
        typed = given.get("answers")
        if typed is None and not any(ask.required for ask in self.facts.level(level).asks):
            typed = {}                          # a console that can't ask sends none; nothing it left out is needed
        if not isinstance(typed, dict):
            raise self._no(409, W.OLD_CONSOLE)
        try:
            return self.facts.check_answers(level, typed, region)
        except WrongAnswers as e:
            raise SetupError(422, W.CANNOT_USE, e.problems) from None

    def _made(self, make: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """What make() gives, with each thing that can go wrong as one sentence."""
        try:
            return make()
        except T.TooLong:
            raise self._no(422, W.TOO_LONG) from None
        except S.SignInError as e:
            raise SetupError(500, str(e)) from None
        except OSError:
            raise self._no(500, W.NO_ROOM) from None

    def file(self, given: dict[str, Any]) -> dict[str, Any]:
        """The CloudFormation file for the person's choices, as text. Makes the key when there is none; its private half never
        leaves this computer."""
        level, region = self._choices(given, joint=False)
        address, key = given.get("address"), given.get("return_key")
        if not isinstance(address, str) or not _ADDRESS.fullmatch(address):
            raise self._no(400, W.BAD_ADDRESS)
        if not isinstance(key, str) or not _RETURN_KEY.fullmatch(key):
            raise self._no(400, W.BAD_KEY)
        answers, address = self._answers(given, level, region), address.rstrip("/")

        def make() -> dict[str, Any]:
            mark = self.key.keep_answers(level, answers, region)
            if self.sample:
                value = S.sample_connection(self.facts, level, self.settings.account_id, region, mark).value
                return T.example(self.facts, level, answers, address, key, value)
            return T.document(self.facts, level, answers, self.key.certificate(), address, key, mark)
        return {"text": T.text(self._made(make))}

    def part(self, given: dict[str, Any]) -> dict[str, Any]:
        """The link back is the console's to write, once for all tools, so neither the address nor the key is asked for."""
        level, region = self._choices(given, joint=True)
        answers = self._answers(given, level, region)

        def make() -> dict[str, Any]:
            mark = self.key.keep_answers(level, answers, region)
            certificate = T.NO_CERTIFICATE if self.sample else self.key.certificate()
            return T.part(self.facts, level, answers, certificate, mark, self.sample)
        return self._made(make)

    # ------------------------------------------------------------ back from AWS

    def _connection(self, given: dict[str, Any]) -> S.Connection:
        try:
            return S.parse(self.facts, given.get("value"))
        except S.SignInError as e:
            raise SetupError(400, str(e)) from None

    def parse(self, given: dict[str, Any]) -> dict[str, Any]:
        """Read the line a person brings back from AWS, and say which account, region, stack and level it is for."""
        c = self._connection(given)
        return {"account": c.account, "region": c.region, "stack": c.stack, "level": c.level}

    def _right_account(self, given: dict[str, Any], c: S.Connection) -> None:
        """Refuse a stack that was made in another AWS account than the one that was meant."""
        entered, link = given.get("account") or "", self.record.read_or_none()
        if entered and not (isinstance(entered, str) and re.fullmatch("[0-9]{12}", entered)):
            raise self._no(400, W.BAD_ACCOUNT)
        if entered and entered != c.account:
            raise self._no(409, W.NOT_ENTERED)
        if link and link.account != c.account:
            raise self._no(409, W.ELSEWHERE)
        if self.settings.account_id and self.settings.account_id != c.account:
            raise self._no(409, W.NOT_THE_SETTINGS)

    def _asked(self, given: dict[str, Any]) -> Link:
        """The value's connection and its answers, for a test or a save. The level is the one in the value: it is what AWS made."""
        self._open()
        c = self._connection(given)
        self._right_account(given, c)
        if not self.sample and not self.key.works():
            raise self._no(409, W.KEY_GONE)
        answers = self.key.answers_of(c)
        if answers is None:
            raise self._no(409, W.NOT_OURS)
        return Link(c, answers)

    def test(self, given: dict[str, Any]) -> dict[str, Any]:
        """Ask AWS with the new connection, and remember it when nothing was refused: save takes only a connection tested here."""
        with self._lock:
            self._tested = None     # a test that is refused leaves no older one to save by
        link = self._asked(given)
        found = trial.Trial(self.facts, self.aws(link.connection), link.connection, link.answers, self.sleep, self.steady).run()
        if trial.passed(found):
            with self._lock:
                self._tested = link.connection
        return found

    def save(self, given: dict[str, Any]) -> dict[str, Any]:
        """Keep the connection just tested, and start using it. One test is good for one save."""
        link = self._asked(given)
        with self._lock:
            tested, self._tested = self._tested, None
        if tested != link.connection:
            raise self._no(409, W.NOT_TESTED)
        try:
            self.record.save(link)
        except NotSaved:
            raise self._no(500, W.NOT_KEPT) from None
        self.on_done(link)
        return {"saved": True}
