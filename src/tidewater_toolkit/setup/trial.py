"""The small test before a connection is kept: does AWS let this computer in, does the role see what it should, and is it refused
what it may not do. It changes nothing in AWS and never tries to delete: that could hit something real."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from typing import Any

from ..apply import error_code
from ..aws import RoleSwitchFailed, aws_trouble, for_page, sign_in_trouble
from . import words as W
from .facts import Answers, Facts
from .signin import Connection

# The console waits 30 seconds. A role made a moment ago is refused at first, so it is tried again for a short while.
AGAIN_UNTIL, AGAIN_EVERY, ENOUGH = 10, 5, 20
MOST_PAGES = 20
# Not costs._REFUSALS: what counts as "AWS refused, as it should" in the test of a new role.
REFUSED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}
JUST_MADE = REFUSED | {"HTTP403", "InvalidClientTokenId", "UnrecognizedClientException"}


def check(ok: bool | None, title: str, sentence: str, exact: str = "") -> dict[str, Any]:
    """One line of the test, as the console draws it. ok None: it could not be tried, and is not in the way. exact: folded away."""
    return {"ok": ok, "title": title, "sentence": sentence, **({"exact": exact} if exact else {})}


def _code(e: BaseException) -> str:
    """AWS's own code; for a sign-in that failed, the code of what went wrong with it."""
    return str(getattr(e, "cause_code", "") or error_code(e))


def trouble(e: BaseException) -> str:
    """Why a call failed, in plain words."""
    return for_page(sign_in_trouble(e) or aws_trouble(e)) or "AWS did not answer as expected."


def exact(e: BaseException) -> str:
    """AWS's own code for an error, for support. Only the code: AWS's text can hold an account number."""
    code = _code(e)
    return f"Code: {code}" if re.fullmatch("[A-Za-z][A-Za-z0-9._]{0,59}", code) else ""


# ------------------------------------------------------------ helpers for a tool's look

def count(ask: Callable[..., Mapping[str, Any]], rows: str, out_of_time: Callable[[], bool], sent: str = "NextToken", got: str = "NextToken",
          counts: Callable[[Any], bool] = lambda row: True, **given: Any) -> tuple[int, bool]:
    """(how many, whether there are more than were counted), over the pages of a list call. Nothing of a row is kept or logged.
    Not aws.every_page: this one stops quietly when its time or its pages are used up, as a look needs no whole list.
    sent and got: what AWS calls the way to the next page, in the question and in the answer. counts: whether a row is one."""
    n, more = 0, {}
    for page in range(MOST_PAGES):
        if page and out_of_time():
            return n, True
        answer = ask(**given, **more)
        n += sum(bool(counts(row)) for row in answer.get(rows) or [])
        if not answer.get(got):
            return n, False
        more = {sent: answer[got]}
    return n, True


def how_many(n: int, more: bool, one: str, several: str, region: str) -> str:
    """"3 databases in us-east-1." for a look's sentence."""
    if more:
        return f"More than {n:,} {several} in {region}."
    return f"None yet in {region}." if n == 0 else f"{n:,} {one if n == 1 else several} in {region}."


# ------------------------------------------------------------ the test

def allowed(facts: Facts) -> dict[str, tuple[str, ...]]:
    """All the test may send: the tool's own calls, and the one that must be refused."""
    out = {service: tuple(calls) for service, calls in facts.test_calls.items()}
    out[facts.refused.service] = (*out.get(facts.refused.service, ()), facts.refused.operation)
    return out


class Trial:
    """One test of one connection. aws: the access as the new role, that may send allowed() only."""

    def __init__(self, facts: Facts, aws: Any, connection: Connection, answers: Answers, sleep: Callable[[float], None] = time.sleep,
                 steady: Callable[[], float] = time.monotonic) -> None:
        self.facts, self.aws, self.connection, self.answers = facts, aws, connection, answers
        self.sleep, self.steady, self.began = sleep, steady, steady()

    def _took(self) -> float:
        return self.steady() - self.began

    def out_of_time(self) -> bool:
        """Whether the test has taken as long as a person can be asked to wait."""
        return self._took() >= ENOUGH

    def run(self) -> dict[str, Any]:
        """{"checks", "try"?}, as the console reads it."""
        try:
            seen = check(True, self.facts.sees, self._look())
        except Exception as e:  # noqa: BLE001 - every kind of no is one check, with AWS's code folded away
            if isinstance(e, RoleSwitchFailed) or _code(e) not in REFUSED:
                return self._not_in(e)
            seen = check(False, self.facts.not_seen, trouble(e), exact(e))
        more = list(self.facts.also(self.aws, self.connection, self.answers)) if seen["ok"] else []
        return {"checks": [check(True, *W.SIGNS_IN), seen, *more, self._is_refused()]}

    def _look(self) -> str:
        while True:
            try:
                return self.facts.look(self.aws, self.connection, self.out_of_time)
            except Exception as e:
                if _code(e) not in JUST_MADE or self._took() >= AGAIN_UNTIL:
                    raise
            self.sleep(AGAIN_EVERY)

    def _not_in(self, e: BaseException) -> dict[str, Any]:
        soon = _code(e) in JUST_MADE        # a new role: waiting is all it takes, and the console says so itself
        no = check(False, W.NOT_IN, W.NOT_IN_YET if soon else trouble(e), exact(e))
        return {"checks": [no], **({} if soon else {"try": [{"title": W.TRY_OTHER[0], "text": W.TRY_OTHER[1]}]})}

    def _is_refused(self) -> dict[str, Any]:
        """Whether AWS refuses the role what it may not do. What a yes holds is not looked at."""
        from botocore import xform_name
        asked = self.facts.refused

        def said(ok: bool | None, words: tuple[str, str]) -> dict[str, Any]:
            return check(ok, words[0], words[1].format(thing=asked.thing))
        if self.out_of_time():
            return said(None, W.NOT_TRIED)
        try:
            getattr(self.aws.client(asked.service, self.connection.region), xform_name(asked.operation))(**asked.given)
        except Exception as e:  # noqa: BLE001 - no answer is no proof either way
            return said(True, W.IS_REFUSED) if error_code(e) in REFUSED else said(None, W.NOT_TRIED)
        return said(False, W.NOT_REFUSED)


def passed(result: Mapping[str, Any]) -> bool:
    """Whether nothing was refused. A check that could not tell (None) does not stop the setup."""
    return all(line["ok"] is not False for line in result["checks"])
