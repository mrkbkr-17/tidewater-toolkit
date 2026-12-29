"""What AWS says was spent, by day, by service, by tool and by tag, from Cost Explorer's own answers.

    look = costs.kept(folder=state_dir, account=account_id)          # what a page calls: no request, ever
    look = costs.ask(aws.client("ce", costs.REGION), folder=state_dir, account=account_id)      # a button or a timer
    look.state, look.words                # "ok", or why there is nothing newer, in plain words
    spent = costs.group(look.reading)     # no call: only sums, in Decimal; look.reading is None when there is none
    spent.by_tool.rows, spent.by_tag["Project"].rows, spent.total.credits

An account sees only its own costs; the main account of an AWS organization sees those of all its accounts.

AWS charges $0.01 for each request, and each page of an answer is a request. This month takes five (see questions), once a
day (UTC); the twelve months before it take one more, the first time and then until AWS has closed the last of them. So
the first reading is six requests, $0.06, when every answer fits one page. The requests of a calendar month are counted in
the file that keeps the answers, each before it is sent, and at the monthly limit ($3 unless set) nothing is asked: the
last answer stays. A file whose count cannot be read stops the asking too.

AWS's figures are a day or two behind and may change until the bill is final: such days and months are `not_final`.

Charges, credits, refunds and tax are told apart. The rows of a group are charges only, and add up to the charges; what
AWS said differently in two answers is in `unmatched`, never lost. A day AWS said nothing about is None, never 0. What
has no tag is a row of its own, always there.

Idle things (IdleThing) are handed over by the tools; idle_sum adds them up and orders them.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

from . import files, money
from .apply import error_code
from .aws import every_page

try:
    import fcntl
except ImportError:                           # Windows: only the threads of one program wait for each other
    fcntl = None  # type: ignore[assignment]

REGION = "us-east-1"                          # Cost Explorer answers here, for every region
ALLOW = {"ce": ("GetCostAndUsage",)}          # the only call: ce:GetCostAndUsage
ALLOW_FORECAST = {"ce": ("GetCostAndUsage", "GetCostForecast")}      # for ask(forecast=True): ce:GetCostForecast as well
REQUEST_COST = Decimal("0.01")                # dollars, for each page of an answer
MONTH_LIMIT = Decimal(3)                      # dollars a calendar month, unless the caller sets another
MAX_PAGES = 20                                # of one answer; each is charged
RECENT = 2                                    # the last days of a reading, never final whatever AWS marks
TAGS = ("Project", "Environment", "Owner")
FILE_NAME = "cost-explorer.json"
FILE_VERSION = 2

# What a look at the costs can say (Kept.state).
OK = "ok"
NEVER = "never asked"
LIMIT = "limit reached"
STOPPED = "stopped"                           # at the most this one asking might cost (ask(at_most=...))
NOT_OPEN = "not opened"
REFUSED = "refused"
DAMAGED = "damaged"
NOT_FINAL = "not final"                       # the mark beside a figure that is not_final

NO_TAG = "No tag"
OTHER = "Other AWS services"
METRIC = "UnblendedCost"
# AWS's record types that are not a charge for something used. Every other type, discounts too, counts as a charge.
APART = {"Credit": "credits", "Refund": "refunds", "Tax": "tax"}

EC2_OTHER = "EC2 - Other"
VPC = "Amazon Virtual Private Cloud"
# AWS's service name: the tool, and the part of its cost.
SERVICES = {
    "Amazon Simple Storage Service": ("S3", "Buckets"),
    "Amazon Elastic Compute Cloud - Compute": ("EC2", "Servers"),
    "Amazon Redshift": ("Redshift", "Warehouses"),
}
# These two hold several things, told apart by their usage types.
SPLIT = (EC2_OTHER, VPC)


_NEVER_WORDS = "AWS has not been asked for costs yet."
_NOT_OPEN_WORDS = ("Cost Explorer is not opened in this account yet, or its figures are not ready. Open it once in the AWS "
                   "Billing console: this month's figures take about a day, older months a few days more.")
# Who refuses, as far as AWS's own error says (Kept.refused_by); None: it does not say.
PERMISSION = "permission"
ORGANIZATION = "organization"
_REFUSED_WORDS = {
    PERMISSION: "AWS refuses these costs: the permission {permission} is missing.",
    ORGANIZATION: ("AWS refuses these costs: the AWS organization keeps them closed to this account. Only someone who can sign "
                   "in to its main account can change that."),
    None: ("AWS refuses these costs and does not say why: the permission {permission} is missing, or the AWS organization "
           "keeps them closed to this account."),
}
_LIMIT_WORDS = ("The monthly limit for paid cost questions is reached: {used} of your {limit} is used, and this needs "
                "{needs} more. The last figures stay until next month, or until the limit is raised.")
_STOPPED_WORDS = ("The reading stopped at the most it may cost, {most}, because AWS's answers are longer than expected. The last "
                  "figures stay.")
# How the two end, and how they end while there are no figures yet.
_NO_FIGURES = ((" The last figures stay until next month, or until the limit is raised.",
                " There are no figures until next month, or until the limit is raised."),
               (" The last figures stay.", " There are no figures yet."))
_DAMAGED_WORDS = ("The costs file is damaged, so the paid requests of this month are not known and AWS is not asked. "
                  "Delete {name} to start again; its count then starts at zero.")
# Not trial.REFUSED: these are Cost Explorer's own ways to say no, and a wrong one here would hide a paid question's error.
_REFUSALS = ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "UnauthorizedAccess", "AuthorizationError")
_NO_DATA = "DataUnavailableException"
# AWS sends this with an access code too; the words are not in its documents.
_NOT_ENABLED = re.compile(r"not enabled for cost explorer|cost explorer\b.*\bnot (been )?enabled", re.IGNORECASE)

# Who refuses. An organization's own rule is named in the same sentence as a missing permission, so it is looked for first.
_BY_ORGANIZATION = re.compile(r"service control policy|\blinked account\b", re.IGNORECASE)
_BY_PERMISSION = re.compile(r"not authorized to perform", re.IGNORECASE)


class CostsError(ValueError):
    """An answer or a request that cannot be used, said in plain words."""


class _LimitReached(Exception):
    """The next request would go over the monthly limit. Nothing was sent."""


class _Stopped(Exception):
    """The next request would go over the most this asking may cost. Nothing was sent."""


# ------------------------------------------------------------ the questions, and reading them

def this_month(now: datetime | None = None) -> tuple[date, date]:
    """The month so far, today included, as AWS dates it (UTC): its first day, and the day after the last one asked for."""
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    return today.replace(day=1), today + timedelta(days=1)


def _only(account: str) -> dict[str, Any]:
    return {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account]}}


def questions(start: date, end: date, tags: Iterable[str] = TAGS, *, usage: bool = True, pair: tuple[str, str] | None = None,
              only_account: str | None = None) -> dict[str, dict[str, Any]]:
    """The requests a reading makes, by name: "service", "usage" and "tag:Project" and so on. end is the day after the last.

    AWS groups one answer by two things at most, so each tag is a question of its own. usage=False leaves out the parts of
    the two mixed services. pair: two tags against each other, in the answer "pair". only_account: this account's costs
    alone, which matters in the main account of an organization: it sees everyone's."""
    if not start < end:
        raise CostsError("the first day must be before the end day")
    charges = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": list(APART)}}}
    split = {"Dimensions": {"Key": "SERVICE", "Values": list(SPLIT)}}

    def ask(*by: tuple[str, str], only: dict[str, Any] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()}, "Granularity": "DAILY",
                               "Metrics": [METRIC], "GroupBy": [{"Type": kind, "Key": key} for kind, key in by]}
        if only_account is not None:
            parts = [] if only is None else only.get("And", [only])
            only = {"And": [*parts, _only(only_account)]} if parts else _only(only_account)
        return out if only is None else {**out, "Filter": only}

    service = ("DIMENSION", "SERVICE")
    out = {"service": ask(service, ("DIMENSION", "RECORD_TYPE"))}
    if usage:
        out["usage"] = ask(service, ("DIMENSION", "USAGE_TYPE"), only={"And": [split, charges]})
    for tag in tags:
        out[f"tag:{tag}"] = ask(("TAG", tag), service, only=charges)
    if pair:
        out["pair"] = ask(("TAG", pair[0]), ("TAG", pair[1]), only=charges)
    return out


def _months_before(start: date, tag: str | None = None, only_account: str | None = None) -> dict[str, dict[str, Any]]:
    """The requests for the twelve months before this one, by month: "before", and "before:Project" for a tag."""
    asked = questions(start.replace(year=start.year - 1), start, (tag,) if tag else (), usage=False, only_account=only_account)
    return {name.replace("service", "before").replace("tag:", "before:", 1): {**question, "Granularity": "MONTHLY"}
            for name, question in asked.items()}


@dataclass(frozen=True)
class Forecast:
    """What AWS expects from the day start until the day before end, credits and tax included. amount None: AWS has too
    little history to say."""

    start: date
    end: date
    amount: Decimal | None
    currency: str | None = None


@dataclass(frozen=True)
class Reading:
    """AWS's answers as they came: the pages of each question. before: the months before, None when never asked for."""

    start: date
    end: date
    tags: tuple[str, ...]
    answers: Mapping[str, list[dict[str, Any]]]
    read_at: datetime             # of the oldest answer of this month in it
    before: list[dict[str, Any]] | None = None
    forecast: Forecast | None = None
    before_by: Mapping[str, list[dict[str, Any]]] = field(default_factory=dict)      # by tag, for ask(before_tag=...)


@dataclass(frozen=True)
class Kept:
    """What is known now. Without a newer answer the last one stays in `reading`, and state and words say why."""

    state: str                    # OK, NEVER, LIMIT, STOPPED, NOT_OPEN, REFUSED or DAMAGED
    words: str                    # for people; empty when OK
    reading: Reading | None       # its read_at says how old it is
    month_requests: int | None    # made this calendar month (UTC), for every account in this folder; None: not known
    requests: int = 0             # made by this very call
    refused_by: str | None = None    # when REFUSED: PERMISSION, ORGANIZATION, or None when AWS does not say which

    @property
    def cost(self) -> Decimal:
        """What this call cost, in dollars."""
        return self.requests * REQUEST_COST


def _pages(send: Callable[[Mapping[str, Any]], Mapping[str, Any]], question: Mapping[str, Any]) -> list[dict[str, Any]]:
    answers = every_page(
        lambda **asked: send(asked), sent="NextPageToken", most=MAX_PAGES, **question,
        repeated=CostsError("AWS gave the same page of costs twice, so the answer cannot be used"),
        too_many=CostsError(f"the answer is longer than {MAX_PAGES} pages, and AWS charges for each; ask for fewer days"))
    return [{"ResultsByTime": answer.get("ResultsByTime", [])} for answer in answers]


# The file: {"version", "requests": {"2026-12": 6}, "accounts": {fingerprint: {"last", "next", "before", "forecast",
# "state"}}}. last, next (a reading not complete yet) and before are {"start", "end", "answers": {name: {"at", "pages"}}}.

def _record(one: Any, *names: str) -> bool:
    """Whether kept answers can be used, and hold these."""
    try:
        date.fromisoformat(one["start"]), date.fromisoformat(one["end"])
        return all(name in one["answers"] for name in names) and all(
            datetime.fromisoformat(a["at"]).tzinfo and all(isinstance(page, dict) for page in a["pages"])
            for a in one["answers"].values())
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _forecast(one: Any) -> Forecast | None:
    try:
        amount = None if one["amount"] is None else Decimal(one["amount"])
        datetime.fromisoformat(one["at"])
        return Forecast(date.fromisoformat(one["start"]), date.fromisoformat(one["end"]), amount, one["currency"])
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None


def _load(path: Path) -> tuple[dict[str, int] | None, dict[str, Any]]:
    """The requests by month, None when they cannot be known, and what is kept by account. Only no file at all is a start."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, {}
    except (OSError, ValueError):
        return None, {}
    if not isinstance(doc, dict) or doc.get("version") != FILE_VERSION:
        return None, {}
    accounts = doc.get("accounts")
    accounts = {key: one for key, one in accounts.items() if isinstance(one, dict)} if isinstance(accounts, dict) else {}
    counts = doc.get("requests")
    # A file is first written with a count in it, so one without any has lost it.
    if not isinstance(counts, dict) or not counts or not all(
            re.fullmatch(r"\d{4}-\d{2}", month) and type(n) is int and n >= 0 for month, n in counts.items()):
        return None, accounts
    return counts, accounts


def _usable(mine: Mapping[str, Any]) -> dict[str, Any]:
    """What is kept for one account, without the parts that are damaged: those are asked for again."""
    needs = {"last": ("service",), "next": (), "before": ("before",)}
    out = {key: mine[key] for key, names in needs.items() if _record(mine.get(key), *names)}
    if _forecast(mine.get("forecast")):
        out["forecast"] = mine["forecast"]
    state = mine.get("state")
    if isinstance(state, dict) and all(isinstance(state.get(key), str) for key in ("state", "words", "month")):
        out["state"] = state
    return out


def fingerprint(account: str) -> str:
    """What is saved in place of an account's number."""
    return hashlib.sha256(account.encode()).hexdigest()


def fingerprints(folder: str | Path) -> set[str]:
    """Of every account whose costs were asked for in this folder."""
    return set(_load(Path(folder) / FILE_NAME)[1])


def _utc(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc)


def _look(path: Path, mark: str, now: datetime, requests: int = 0, most: int | None = None) -> Kept:
    counts, accounts = _load(path)
    mine = _usable(accounts.get(mark, {}))
    reading, ahead = None, _forecast(mine.get("forecast"))
    if last := mine.get("last"):
        answers = {name: one["pages"] for name, one in last["answers"].items()}
        reading = Reading(date.fromisoformat(last["start"]), date.fromisoformat(last["end"]),
                          tuple(name[4:] for name in answers if name.startswith("tag:")), answers,
                          min(datetime.fromisoformat(one["at"]) for one in last["answers"].values()),
                          mine["before"]["answers"]["before"]["pages"] if "before" in mine else None,
                          # not an earlier month's
                          ahead if ahead and ahead.end > date.fromisoformat(last["end"]) - timedelta(days=1) else None,
                          {name[7:]: one["pages"] for name, one in mine["before"]["answers"].items()
                           if name.startswith("before:")} if "before" in mine else {})
    if counts is None:
        return Kept(DAMAGED, _DAMAGED_WORDS.format(name=FILE_NAME), reading, None, requests)
    month = now.date().isoformat()[:7]
    state = mine.get("state")
    used, words = counts.get(month, 0), state["words"] if state else ""
    if state and state["state"] == LIMIT:
        needs = state.get("needs")
        needs = needs if type(needs) is int and needs > 0 else 1
        if state["month"] != month or (most is not None and used + needs <= most):    # a new month, or a raised limit
            state = None
        elif most is not None:
            words = _limit_words(used, most, needs)
    if state is None:
        state, words = ({"state": OK}, "") if reading else ({"state": NEVER}, _NEVER_WORDS)
    if reading is None:           # said here, not when saved: a file from before has the old words
        for figures, none in _NO_FIGURES:
            words = words.replace(figures, none)
    by = state.get("refused_by") if state["state"] == REFUSED else None
    return Kept(state["state"], words, reading, used, requests, by if by in (PERMISSION, ORGANIZATION) else None)


def _paid(requests: int) -> str:
    """What so many requests cost, to the cent at any size: a limit of $25.50 is never shown as $26."""
    return money.amount(requests * REQUEST_COST, cents=True)


def _limit_words(used: int, most: int, needs: int) -> str:
    return _LIMIT_WORDS.format(used=_paid(used), limit=_paid(most), needs=_paid(needs))


def kept(*, folder: str | Path, account: str = "", now: datetime | None = None, limit: Decimal | int | str | None = None,
         mark: str | None = None) -> Kept:
    """The last answer, however old, and how things stand. Never asks AWS: this is the call for a page that opens.
    limit: the monthly limit as it is now, so that LIMIT goes away when it was raised; None: as it was at the last asking.
    mark: the account's fingerprint, for a caller that does not keep its number."""
    return _look(Path(folder) / FILE_NAME, fingerprint(account) if mark is None else mark, _utc(now), most=None if limit is None else _most(limit))


_THREADS = threading.Lock()


@contextmanager
def _alone(folder: Path) -> Iterator[None]:
    """One asker at a time, so no request goes uncounted and nothing is paid for twice."""
    with _THREADS:
        if fcntl is None:
            yield
            return
        with open(folder / (FILE_NAME + ".lock"), "a") as held:       # closing it, or a crash, lets it go
            fcntl.flock(held, fcntl.LOCK_EX)
            yield


def _refusal(e: Exception, permission: str) -> dict[str, Any] | None:
    """The state, its words and who refuses, for an answer that is a state of its own; None for any other trouble."""
    code = error_code(e)
    response = getattr(e, "response", None)
    message = str(response.get("Error", {}).get("Message")) if isinstance(response, dict) else ""
    if code == _NO_DATA or _NOT_ENABLED.search(message):
        return {"state": NOT_OPEN, "words": _NOT_OPEN_WORDS}
    if code not in _REFUSALS:
        return None
    by = ORGANIZATION if _BY_ORGANIZATION.search(message) else PERMISSION if _BY_PERMISSION.search(message) else None
    return {"state": REFUSED, "words": _REFUSED_WORDS[by].format(permission=permission), "refused_by": by}


def _most(limit: Decimal | int | str) -> int:
    """The requests a month that the limit pays for."""
    try:
        dollars = Decimal(str(limit))
        if dollars.is_finite() and dollars >= 0:
            return int(dollars / REQUEST_COST)
    except InvalidOperation:
        pass
    raise CostsError("the monthly limit for cost questions is an amount in dollars, 0 or more")


def ask(client: Any, *, folder: str | Path, account: str, tags: Iterable[str] = TAGS, before: bool = True,
        forecast: bool = False, limit: Decimal | int | str = MONTH_LIMIT, now: datetime | None = None, again: bool = False,
        last_month: bool = False, usage: bool = True, pair: tuple[str, str] | None = None, before_tag: str | None = None,
        only_account: bool = False, at_most: int | None = None) -> Kept:
    """Ask AWS for this month, at most once a day (UTC); what was answered today is not asked again. Costs money: call it
    from a button or a timer, never because a page opens. The client is Cost Explorer's ("ce", in REGION).

    account: whose costs these are; answers of one account are never shown for another (only a fingerprint is saved).
    before: the twelve months before too. forecast: to the end of the month too, one request more; its client needs
    ALLOW_FORECAST. limit: dollars a calendar month, for all accounts in this folder; 0 asks nothing.
    again: this month's questions once more though they were answered today (a person pressed the button and pays).
    last_month: the days of last month too, in the same questions. usage, pair: as in questions. before_tag: the twelve
    months before by this tag too, one request more. only_account: nothing of the organization's other accounts.
    at_most: the requests this call may make, whatever the limit still allows; there it stops, with the state STOPPED.

    Each request is counted in the file before it is sent, and each answer saved as it comes. Not started when the limit
    does not cover it. When Cost Explorer is not opened, or AWS refuses, that is the state; any other error of AWS
    (sign-in, network, busy) comes through as it is, and the last answer stays. A folder that cannot be saved to is
    refused before the first request."""
    now, mark = _utc(now), fingerprint(account)
    today, month, most = now.date(), now.date().isoformat()[:7], _most(limit)
    folder = files.make_folder(folder, 0o700, "the folder for costs")
    path = folder / FILE_NAME
    files.check_save(path, what="the costs file")
    made = 0
    with _alone(folder):
        counts, accounts = _load(path)
        if counts is None:
            return _look(path, mark, now)
        mine = accounts[mark] = _usable(accounts.get(mark, {}))

        def save() -> None:
            files.write_whole(path, json.dumps({"version": FILE_VERSION, "requests": counts, "accounts": accounts}), 0o600,
                              "the costs file")

        def send(asked: Mapping[str, Any], operation: str = "get_cost_and_usage") -> Mapping[str, Any]:
            nonlocal made
            if counts.get(month, 0) >= most:
                raise _LimitReached
            if at_most is not None and made >= at_most:
                raise _Stopped
            counts[month] = counts.get(month, 0) + 1
            save()
            made += 1
            return getattr(client, operation)(**asked)

        def answered_today(at: str) -> bool:
            return datetime.fromisoformat(at).astimezone(timezone.utc).date() == today

        month_start, end = this_month(now)
        start = (month_start - timedelta(days=1)).replace(day=1) if last_month else month_start
        only = account if only_account else None
        days = {"start": start.isoformat(), "end": end.isoformat()}
        have = {name: one for key in (("next",) if again else ("last", "next")) if (r := mine.get(key)) and {**r, **days} == r
                for name, one in r["answers"].items() if answered_today(one["at"])}
        missing = {name: question for name, question in questions(
            start, end, tags, usage=usage, pair=pair, only_account=only).items() if name not in have}
        old = mine.get("before")
        kept_months = {name: one for name, one in old["answers"].items()
                       if answered_today(one["at"]) or not _open_month(one["pages"], month_start)
                       } if old and old["end"] == month_start.isoformat() else {}
        ask_before = {name: question for name, question in _months_before(month_start, before_tag, only).items()
                      if name not in kept_months} if before else {}
        ask_forecast = forecast and (again or not ("forecast" in mine and answered_today(mine["forecast"]["at"])))
        needed = len(missing) + len(ask_before) + ask_forecast
        permission = "ce:GetCostAndUsage"
        state: dict[str, Any] = {"state": OK, "words": ""}
        try:
            if needed and counts.get(month, 0) + needed > most:
                raise _LimitReached
            if at_most is not None and needed > at_most:
                raise _Stopped
            for name, question in missing.items():
                have[name] = {"at": now.isoformat(), "pages": _pages(send, question)}
                mine["next"] = {**days, "answers": have}
                save()
            # Also when nothing was missing: a run that stopped right after its last answer left them all, paid for, in "next".
            waiting = mine.get("next")
            if missing or (waiting and {**waiting, **days} == waiting):
                mine["last"] = {**days, "answers": have}
                del mine["next"]
            for name, question in ask_before.items():
                kept_months[name] = {"at": now.isoformat(), "pages": _pages(send, question)}
                mine["before"] = {"start": question["TimePeriod"]["Start"], "end": question["TimePeriod"]["End"],
                                  "answers": kept_months}
                save()
            if ask_forecast:
                permission = "ce:GetCostForecast"
                mine["forecast"] = {"at": now.isoformat(), **_ask_forecast(send, today, only)}
        except _LimitReached:
            needs = max(needed - made, 1)
            state = {"state": LIMIT, "words": _limit_words(counts.get(month, 0), most, needs), "needs": needs}
        except _Stopped:
            state = {"state": STOPPED, "words": _STOPPED_WORDS.format(most=_paid(at_most or 0))}
        except Exception as e:
            refused = _refusal(e, permission)
            if refused is None:
                raise
            state = refused
        counts.setdefault(month, 0)
        mine["state"] = {**state, "month": month}
        save()
    return _look(path, mark, now, made, most)


@dataclass(frozen=True)
class Asked:
    """What came of one question more. pages None: there is no whole answer, and state and words say why."""

    state: str                    # OK, LIMIT, STOPPED, NOT_OPEN, REFUSED or DAMAGED
    words: str                    # for people; empty when OK
    pages: list[dict[str, Any]] | None
    requests: int                 # made and paid for, also when there is no answer
    refused_by: str | None = None

    @property
    def cost(self) -> Decimal:
        """What it cost, in dollars."""
        return self.requests * REQUEST_COST


def ask_one(client: Any, question: Mapping[str, Any], *, folder: str | Path, at_most: int, limit: Decimal | int | str = MONTH_LIMIT,
            now: datetime | None = None) -> Asked:
    """One question of the caller's own to get_cost_and_usage, counted in the same file and stopped at the same monthly limit as ask. Costs
    money for each page of the answer, at_most pages; an answer that is longer is not used. Each request is counted before it is sent.
    The kept figures and their state stay as they are; the answer is the caller's to keep. Other errors of AWS come through, counted."""
    now, most, month, made = _utc(now), _most(limit), _utc(now).date().isoformat()[:7], 0
    folder = files.make_folder(folder, 0o700, "the folder for costs")
    path = folder / FILE_NAME
    files.check_save(path, what="the costs file")
    with _alone(folder):
        counts, accounts = _load(path)
        if counts is None:
            return Asked(DAMAGED, _DAMAGED_WORDS.format(name=FILE_NAME), None, 0)

        def send(asked: Mapping[str, Any]) -> Mapping[str, Any]:
            nonlocal made
            if counts.get(month, 0) >= most:
                raise _LimitReached
            if made >= at_most:
                raise _Stopped
            counts[month] = counts.get(month, 0) + 1
            files.write_whole(path, json.dumps({"version": FILE_VERSION, "requests": counts, "accounts": accounts}), 0o600, "the costs file")
            made += 1
            return client.get_cost_and_usage(**asked)

        try:
            return Asked(OK, "", _pages(send, question), made)
        except _LimitReached:
            return Asked(LIMIT, _limit_words(counts.get(month, 0), most, 1), None, made)
        except _Stopped:
            return Asked(STOPPED, _STOPPED_WORDS.format(most=_paid(at_most)), None, made)
        except Exception as e:
            refused = _refusal(e, "ce:GetCostAndUsage")
            if refused is None:
                raise
            return Asked(refused["state"], refused["words"], None, made, refused.get("refused_by"))


def _open_month(pages: list[dict[str, Any]], end: date) -> bool:
    """Whether AWS may still change the last month before end."""
    last = (end - timedelta(days=1)).replace(day=1).isoformat()
    months = {one["TimePeriod"]["Start"]: one.get("Estimated") for page in pages for one in page.get("ResultsByTime", [])}
    return bool(months.get(last, True))


def _ask_forecast(send: Callable[..., Mapping[str, Any]], today: date, only_account: str | None = None) -> dict[str, Any]:
    end = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    days = {"start": today.isoformat(), "end": end.isoformat()}
    try:
        answer = send({"TimePeriod": {"Start": days["start"], "End": days["end"]}, "Metric": "UNBLENDED_COST",
                       "Granularity": "MONTHLY", **({"Filter": _only(only_account)} if only_account else {})}, "get_cost_forecast")
    except Exception as e:
        if error_code(e) != _NO_DATA:
            raise
        return {**days, "amount": None, "currency": None}
    amount, currency = _money(answer.get("Total"))
    return {**days, "amount": str(amount), "currency": currency}


# ------------------------------------------------------------ the sums

@dataclass(frozen=True)
class Spent:
    """Money of one period, its kinds told apart. Credits and refunds are below zero, as AWS gives them."""

    charges: Decimal = Decimal(0)
    credits: Decimal = Decimal(0)
    refunds: Decimal = Decimal(0)
    tax: Decimal = Decimal(0)

    @property
    def total(self) -> Decimal:
        """What is left to pay: the four together."""
        return self.charges + self.credits + self.refunds + self.tax


@dataclass(frozen=True)
class Period:
    """A day or a month. spent None: not known. estimated: AWS marks it so. not_known: days with no figure.
    not_final: it may still change, as AWS marks it or because it is one of the last two days; show NOT_FINAL beside it."""

    name: str                     # 2026-12-24 or 2026-12
    spent: Spent | None
    estimated: bool
    not_known: int = 0
    not_final: bool = False


@dataclass(frozen=True)
class Row:
    """One line of a group, charges only. value: the tag's own value; None for what has no tag and for other groups."""

    name: str
    amount: Decimal | None
    parts: tuple["Row", ...] = ()
    value: str | None = None


@dataclass(frozen=True)
class Group:
    """The charges split one way. The rows and unmatched add up to the charges, always."""

    rows: tuple[Row, ...]
    unmatched: Decimal | None = Decimal(0)

    @property
    def only_untagged(self) -> bool:
        """For a tag: nothing carries it. Either nothing is tagged, or the tag is not switched on for costs in AWS Billing."""
        return all(r.value is None for r in self.rows)


@dataclass(frozen=True)
class Costs:
    """One reading, added up. total None: AWS gave no figure for any day. before: the months before this one, oldest first;
    they are not in the sums."""

    currency: str | None
    total: Spent | None
    estimated: bool
    not_known: int                # days with no figure; the sums are without them
    days: tuple[Period, ...]
    months: tuple[Period, ...]
    by_service: Group
    by_tool: Group
    by_tag: Mapping[str, Group]
    not_final: bool = True
    before: tuple[Period, ...] = ()


def _money(cost: Any) -> tuple[Decimal, str]:
    try:
        value, unit = Decimal(cost["Amount"]), cost["Unit"]
    except (KeyError, TypeError, InvalidOperation) as e:
        raise CostsError("AWS's answer has a cost with no figure or no currency") from e
    if not value.is_finite() or not unit:
        raise CostsError("AWS's answer has a cost with no figure or no currency")
    return value, unit


class _Answer:
    """The pages of one answer as one: day, then the two keys, then the sum."""

    def __init__(self, pages: Iterable[Mapping[str, Any]]) -> None:
        self.days: dict[str, dict[tuple[str, str], Decimal]] = {}
        self.estimated: set[str] = set()
        self.units: set[str] = set()
        for page in pages:
            for result in page.get("ResultsByTime", []):
                day = result["TimePeriod"]["Start"]
                sums = self.days.setdefault(day, {})
                if result.get("Estimated"):
                    self.estimated.add(day)
                for group in result.get("Groups", []):
                    first, second = group["Keys"]
                    value, unit = _money(group.get("Metrics", {}).get(METRIC))
                    self.units.add(unit)
                    sums[first, second] = sums.get((first, second), Decimal(0)) + value

    def known(self, day: str) -> bool:
        """A settled day with no lines cost nothing; one still estimated, or not in the answer, is not known."""
        return bool(self.days.get(day)) or (day in self.days and day not in self.estimated)

    def sums(self) -> dict[tuple[str, str], Decimal]:
        out: dict[tuple[str, str], Decimal] = {}
        for lines in self.days.values():
            for keys, value in lines.items():
                out[keys] = out.get(keys, Decimal(0)) + value
        return out


def _add(into: dict[str, Decimal], key: str, value: Decimal) -> None:
    into[key] = into.get(key, Decimal(0)) + value


def _kind(record_type: str) -> str:
    return next((kind for name, kind in APART.items() if name.lower() == record_type.lower()), "charges")


def _spent(lines: Mapping[tuple[str, str], Decimal]) -> Spent:
    kinds: dict[str, Decimal] = {}
    for (_service, record_type), value in lines.items():
        _add(kinds, _kind(record_type), value)
    return Spent(**kinds)


def _plus(spents: Iterable[Spent]) -> Spent:
    spents = list(spents)
    return Spent(*(sum((getattr(s, kind) for s in spents), Decimal(0)) for kind in ("charges", "credits", "refunds", "tax")))


def _rows(sums: Mapping[str, Decimal]) -> tuple[Row, ...]:
    """The largest first."""
    return tuple(Row(name, value) for name, value in sorted(sums.items(), key=lambda one: (-one[1], one[0])))


def _period(name: str, days: list[Period]) -> Period:
    known = [d.spent for d in days if d.spent is not None]
    return Period(name, _plus(known) if known else None, any(d.estimated for d in days), len(days) - len(known),
                  any(d.not_final for d in days))


def part_of(service: str, usage_type: str = "") -> tuple[str, str]:
    """The tool a cost belongs to and the part of it: ("EC2", "Disks"). What no tool manages is OTHER, by AWS's name."""
    usage = usage_type.lower()
    if service in SPLIT and ("publicipv4" in usage or "elasticip" in usage):
        return "EC2", "Addresses"
    if service == EC2_OTHER:
        if "ebs:" in usage:
            return "EC2", "Backups" if "snapshot" in usage else "Disks"
        return "EC2", "Network and other"
    return SERVICES.get(service, (OTHER, service))


def _by_tool(services: Mapping[str, Decimal], usage: Mapping[tuple[str, str], Decimal]) -> Group:
    tools: dict[str, dict[str, Decimal]] = {}

    def put(value: Decimal, service: str, usage_type: str = "") -> None:
        tool, part = part_of(service, usage_type)
        _add(tools.setdefault(tool, {}), part, value)

    left = dict(services)
    for (service, usage_type), value in usage.items():
        if service in SPLIT and service in left:
            put(value, service, usage_type)
            left[service] -= value
    for service, value in left.items():      # for the two split ones, what their usage types did not explain
        if value or service not in SPLIT:
            put(value, service)
    rows = [Row(tool, sum(parts.values(), Decimal(0)), _rows(parts)) for tool, parts in tools.items()]
    return Group(tuple(sorted(rows, key=lambda r: (r.name == OTHER, -(r.amount or 0), r.name))))


def _by_tag(tag: str, lines: Mapping[tuple[str, str], Decimal], charges: Decimal) -> Group:
    values: dict[str, dict[str, Decimal]] = {"": {}}
    for (key, service), value in lines.items():
        name, dollar, own = key.partition("$")
        if not dollar or name != tag:
            raise CostsError(f"AWS's answer for the tag {tag} has a group that is not of that tag")
        _add(values.setdefault(own, {}), service, value)
    rows = [Row(own or NO_TAG, sum(parts.values(), Decimal(0)), _rows(parts), own or None) for own, parts in values.items()]
    rows.sort(key=lambda r: (r.value is None, -(r.amount or 0), r.name))
    return Group(tuple(rows), charges - sum((r.amount or Decimal(0) for r in rows), Decimal(0)))


def group(reading: Reading) -> Costs:
    """Add up a reading. Makes no call."""
    answers = {name: _Answer(pages) for name, pages in reading.answers.items()}
    units = set().union(*(a.units for a in answers.values()))
    if len(units) > 1:
        raise CostsError(f"AWS's answer is in more than one currency ({', '.join(sorted(units))}); they cannot be added up")
    main = answers["service"]
    months_before = _Answer(reading.before or ())
    if months_before.units - units and units:
        raise CostsError("the months before are in another currency than this month; they cannot be shown together")
    before = tuple(Period(m[:7], _spent(months_before.days[m]) if (known := months_before.known(m)) else None,
                          m in months_before.estimated, int(not known), not known or m in months_before.estimated)
                   for m in sorted(months_before.days))
    days = []
    for n in range((reading.end - reading.start).days):
        day = (reading.start + timedelta(days=n)).isoformat()
        recent = n >= (reading.end - reading.start).days - RECENT
        known = main.known(day) and bool(main.days[day] or not recent)       # a recent day with no lines: AWS is behind
        # A day with no figure yet is not settled either.
        estimated = not known or day in main.estimated
        days.append(Period(day, _spent(main.days[day]) if known else None, estimated, int(not known), estimated or recent))
    months = tuple(_period(m, [d for d in days if d.name[:7] == m]) for m in sorted({d.name[:7] for d in days}))
    whole = _period("", days)
    if whole.spent is None:
        nothing = Group((), None)
        by_tag = {tag: Group((Row(NO_TAG, None),), None) for tag in reading.tags}
        return Costs(None, None, True, whole.not_known, tuple(days), months, nothing, nothing, by_tag, True, before)
    services: dict[str, Decimal] = {}
    for (service, record_type), value in main.sums().items():
        if _kind(record_type) == "charges":
            _add(services, service, value)
    return Costs(next(iter(units), None), whole.spent, whole.estimated, whole.not_known, tuple(days), months,
                 Group(_rows(services)), _by_tool(services, answers["usage"].sums() if "usage" in answers else {}),
                 {tag: _by_tag(tag, answers[f"tag:{tag}"].sums(), whole.spent.charges) for tag in reading.tags},
                 whole.not_final, before)


# ------------------------------------------------------------ idle things

@dataclass(frozen=True)
class IdleThing:
    """Something that costs money and looks unused, as a tool hands it over. None is "not known" (owner, project: no tag)."""

    tool: str                          # EC2
    what: str                          # disk example-data
    where: str                         # us-east-1
    why: str                           # not attached to a server
    month_cost: Decimal | None = None
    since: date | None = None
    owner: str | None = None
    project: str | None = None
    currency: str = "USD"

    def __post_init__(self) -> None:
        for name in ("tool", "what", "where", "why"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise CostsError(f"an idle thing needs its {name}")
        cost = self.month_cost
        if cost is not None and (not isinstance(cost, Decimal) or not cost.is_finite() or cost < 0):
            raise CostsError("an idle thing's cost a month is a Decimal, 0 or more, or None when it is not known")

    def to_dict(self) -> dict[str, Any]:
        """As JSON: the cost as text, so no digit is lost, and the day as 2026-12-24."""
        return {**asdict(self), "month_cost": None if self.month_cost is None else str(self.month_cost),
                "since": None if self.since is None else self.since.isoformat()}

    @classmethod
    def from_dict(cls, doc: Mapping[str, Any]) -> IdleThing:
        """Back from to_dict's form."""
        try:
            cost, since = doc.get("month_cost"), doc.get("since")
            return cls(**{**doc, "month_cost": None if cost is None else Decimal(str(cost)),
                          "since": None if since is None else date.fromisoformat(since)})
        except CostsError:
            raise
        except (TypeError, ValueError, AttributeError, InvalidOperation) as e:
            raise CostsError("this is not an idle thing: a field is missing, unknown or not readable") from e


@dataclass(frozen=True)
class IdleSum:
    """The dearest first, then those with no known cost; of the same cost, the longest idle first.

    month_cost: of the ones whose cost is known; None when there are things and no cost is known. not_known: how many
    have no known cost, so with any the sum is "at least"."""

    things: tuple[IdleThing, ...]
    month_cost: Decimal | None
    not_known: int
    currency: str | None


def idle_sum(things: Iterable[IdleThing]) -> IdleSum:
    """Add up and order what the tools handed over."""
    ordered = tuple(sorted(things, key=lambda t: (t.month_cost is None, -(t.month_cost or 0), t.since or date.max, t.tool, t.what)))
    units = {t.currency for t in ordered}
    if len(units) > 1:
        raise CostsError(f"idle things in more than one currency ({', '.join(sorted(units))}) cannot be added up")
    known = [t.month_cost for t in ordered if t.month_cost is not None]
    return IdleSum(ordered, sum(known, Decimal(0)) if known or not ordered else None, len(ordered) - len(known),
                   next(iter(units), None))
