"""What a person can use, worked out once for every tool (docs/can-use.md).

A tool that answers GET /v1/user-self-service hands in what only it knows: its things, what can be done with them and the words of a row.
Here is what does not differ between tools:

- Kept: one reading of AWS in memory for everybody, made in the background and dropped when it is old;
- read_roles, organization_limits, Case and decide: a role's rules, and whether they allow one action on one thing: yes, no or not sure;
- match_groups, by_group, by_name, sources: which of the person's own groups an access comes from;
- nothing and ready: the answer's fixed shape, which the console reads.

Who is asking is only ever a serve.AwsPerson, which the service reads from the console's signed header. This module makes no access to AWS
and adds no permission: a tool hands in its own client, behind its own list of allowed calls.

Two reads see everybody's permissions (GetAccountAuthorizationDetails, SimulatePrincipalPolicy). So only the roles asked for are kept, no
error's text is, and no_debug_lines holds back botocore's log of what AWS sent.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import unquote

from .apply import error_code
from .costs import _REFUSALS as REFUSED

if TYPE_CHECKING:
    from .serve import AwsPerson

READY, READING, NEEDS_PERMISSION, FAILED = "ready", "reading", "needs_permission", "failed"      # an answer's states
MAX_ROWS = 2000                 # the console takes an answer of 2 MB at most
MAX_CHECKS = 100                # questions to AWS's simulator in one reading

NO, UNSURE, YES = 0, 1, 2       # in this order, so that max() is the best answer
NETWORK, SECOND_STEP, LABEL, ORGANIZATION, UNREAD, WRITTEN = "network", "second step", "label", "organization", "unread", "written"
SOMEONE = "someone"             # a rule for one person of the directory, by an ID no tool knows: never shown

# Why a row is not sure, as the page says it.
WHY = {NETWORK: "This opens only from certain networks. Tidewater can’t tell which network you’ll be on.",
       SECOND_STEP: "This opens only after a second sign-in step. Tidewater can’t tell if you use one.",
       LABEL: "This opens only if a label on you fits the rule. Tidewater can’t tell that ahead of time.",
       ORGANIZATION: "Your organization may have a limit on this. Tidewater could not check it.",
       UNREAD: "Tidewater could not read all the rules of your role.",
       WRITTEN: "The rules for this are written in a way Tidewater can’t follow yet."}
LEVELS = {"read": "Read", "read_write": "Read/write", "admin": "Admin"}      # from the least to the most

Found = tuple[int, str]                         # the answer, and why it is not sure
Verdict = tuple[int, str, tuple[str, ...]]      # the same, and the policies that give it


# ------------------------------------------------------------ the reading, one for everybody

class Reading(Protocol):
    """What a tool read, in a class of its own. Kept looks only at how it ended: READY, NEEDS_PERMISSION or FAILED."""

    @property
    def state(self) -> str:
        """READY, NEEDS_PERMISSION or FAILED."""
        ...


@dataclass(frozen=True)
class Look:
    """What Kept.ask gives. reading: what to answer from; None when there is only a state to say."""

    state: str
    reading: Any = field(default=None, repr=False)
    stale: bool = False             # AWS did not answer the last time, so this is an earlier reading
    refreshing: bool = False        # a newer reading is under way: asking again soon gives it
    too_old: bool = False           # there was a list, but AWS could not renew it for so long that it is not shown


def _ticks() -> float:
    """Seconds that only go up, and on Linux also count while the computer sleeps, as an age in hours must."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, "CLOCK_BOOTTIME") else time.monotonic()


class Kept:
    """The last good reading, in memory only. One reading runs at a time, however many people ask, so nobody can make a tool read AWS without end.

    keep: a reading older than this is made again when somebody asks. again: the same after Refresh, or after a reading that failed.
    between: the least time between the beginnings of two readings. drop: everything goes when AWS was last asked this long ago (None: never).
    show: a list that AWS could not renew is not shown from this age on (None: always). wait: how long ask() waits for a reading."""

    def __init__(self, *, wait: float = 1.5, keep: float = 300.0, again: float = 60.0, between: float = 60.0, drop: float | None = 3600.0,
                 show: float | None = 86400.0, clock: Callable[[], float] = _ticks, name: str = "tidewater-can-use") -> None:
        self.wait, self.keep, self.again, self.between, self.drop, self.show = wait, keep, again, between, drop, show
        self.clock, self.name = clock, name
        self._lock = threading.Lock()
        self._good: Any = None
        self._good_at = 0.0
        self._too_old = False
        self._state, self._ended = "", 0.0              # how the last reading ended, and when
        self._whose: Hashable = None
        self._begun: float | None = None                # stays when all is forgotten: off and on again asks AWS no more often
        self._mine: threading.Event | None = None       # the reading under way whose result is wanted
        self._last: threading.Event | None = None       # the last one begun, also a forgotten one: the next waits for its end

    def ask(self, work: Callable[[], Reading], whose: Hashable = None, *, again: bool = False, may: bool = True) -> Look:
        """What to answer from now. work: makes a reading. whose: the account or connection it is read through; with another one the
        earlier reading is dropped. again: Refresh was pressed. may: this call may lead to a question to AWS."""
        with self._lock:
            now = self.clock()
            if whose != self._whose:
                self._drop()
                self._whose = whose
            self._drop_old(now)
            life = self.again if again or self._state != READY else self.keep
            due = not self._state or now - self._ended >= life
            idle = self._mine is None and (self._last is None or self._last.is_set())
            if may and due and idle and (self._begun is None or now - self._begun >= self.between):
                self._begun = now
                self._mine = self._last = threading.Event()
                threading.Thread(target=self._run, args=(work, self._mine), daemon=True, name=self.name).start()
            under_way = self._mine
        if under_way is not None:
            under_way.wait(self.wait)
        with self._lock:
            busy = self._mine is not None
            if self._good is not None:
                return Look(READY, self._good, self._state == FAILED, busy)
            soon = busy or (may and not self._state)    # the second: forgotten, and too early to begin another
            state = READING if soon else self._state or NEEDS_PERMISSION
            return Look(state, refreshing=busy, too_old=self._too_old and state == FAILED)

    def _run(self, work: Callable[[], Reading], done: threading.Event) -> None:
        found: Any = None
        try:
            found = work()
            state = found.state
        except Exception:  # noqa: BLE001 - a reading that failed, never an error with what AWS sent
            state = FAILED
        with self._lock:
            if self._mine is done:                      # not forgotten meanwhile
                self._mine, self._state, self._ended = None, state, self.clock()
                if state != FAILED:                     # a permission that was taken away takes the earlier list with it
                    self._good = found if state == READY else None
                    self._good_at, self._too_old = self._ended, False
                    self.ended(found)
        _glob.cache_clear()                             # also what a forgotten reading left, and rules that are not kept
        done.set()

    def ended(self, reading: Any) -> None:
        """AWS answered: for a tool that keeps something of its own beside the reading. Called with the lock held, so ask nothing of this here."""

    def state(self) -> tuple[str, Any]:
        """(how the last reading ended, the last good one), without asking AWS anything."""
        with self._lock:
            return self._state, self._good

    def holds(self) -> bool:
        """Whether anything is kept: a good answer, a reading of its own, or a state to tell."""
        with self._lock:
            return self._good is not None or self._mine is not None or bool(self._state)

    def forget(self) -> None:
        """All of it, also what a reading under way will bring."""
        with self._lock:
            self._drop()

    def forget_old(self) -> None:
        """What is past its time. A service calls this before every answer, as nobody may ask for this page again."""
        with self._lock:
            self._drop_old(self.clock())

    def _drop_old(self, now: float) -> None:
        if self.drop is not None and self._state and self._mine is None and now - self._ended > self.drop:
            self._drop()
        elif self.show is not None and self._good is not None and now - self._good_at >= self.show:
            self._good, self._too_old = None, True
            _glob.cache_clear()

    def _drop(self) -> None:
        self._good, self._state, self._mine, self._too_old = None, "", None, False
        _glob.cache_clear()


@contextmanager
def no_debug_lines() -> Iterator[None]:
    """botocore writes each answer of AWS to its debug log when somebody switched that on: not these."""
    log = logging.getLogger("botocore")
    was = log.level
    log.setLevel(max(was, logging.INFO))
    try:
        yield
    finally:
        log.setLevel(was)


# ------------------------------------------------------------ the roles and their rules

@dataclass(frozen=True)
class Rule:
    """One statement of a policy, with only the actions the tool asked about."""

    allow: bool
    actions: frozenset[str]
    where: tuple[str, ...] = field(repr=False)
    elsewhere: bool = False                                                 # everywhere but there (NotResource)
    when: tuple[tuple[str, str, tuple[str, ...]], ...] = field(default=(), repr=False)     # (how, key, values), how and key in lowercase
    policy: str = field(default="", repr=False)


@dataclass(frozen=True)
class Role:
    """One IAM role with the rules that decide what it may do. Nothing of it shows in a log (repr=False)."""

    name: str = field(repr=False)
    arn: str = field(repr=False)
    id: str = field(repr=False)
    rules: tuple[Rule, ...] = field(repr=False)
    limit: tuple[Rule, ...] | None = field(default=None, repr=False)        # its permissions boundary
    unread: bool = False                                                    # not all of its rules could be read

    def all_rules(self) -> tuple[Rule, ...]:
        """Its own rules and those of its permissions boundary, for a question that must see every rule."""
        return (*self.rules, *(self.limit or ()))


def _many(value: Any) -> list[Any]:
    """AWS writes one thing as itself and several as a list."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _word(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


@lru_cache(maxsize=4096)            # holds words of the rules: Kept empties it after each reading and whenever it forgets
def _glob(pattern: str) -> re.Pattern[str]:
    return re.compile("".join({"*": ".*", "?": "."}.get(c) or re.escape(c) for c in pattern), re.DOTALL)


def like(pattern: str, text: str) -> bool:
    """Whether AWS's pattern (* and ?) fits the whole text."""
    return _glob(pattern).fullmatch(text) is not None


def covers(pattern: str, arn: str) -> bool:
    """Whether a rule's address fits this one. AWS compares part by part, and fills in the parts left out at the end."""
    if pattern and not pattern.strip("*"):
        return True
    parts = pattern.split(":", 5)
    return all(like(p, a) for p, a in zip([*parts, *["*"] * (6 - len(parts))], arn.split(":", 5), strict=True))


def _rule(statement: dict[str, Any], policy: str, actions: Collection[str]) -> Rule | None:
    """One statement; None when it is about none of the actions. A statement of another shape raises."""
    allow = {"Allow": True, "Deny": False}[statement["Effect"]]
    but = "NotAction" in statement
    named = [str(a).lower() for a in _many(statement["NotAction" if but else "Action"])]
    about = frozenset(name for name in actions if any(like(a, name.lower()) for a in named) != but)
    if not about:
        return None
    elsewhere = "NotResource" in statement
    where = tuple(str(r) for r in _many(statement["NotResource" if elsewhere else "Resource"]))
    when = tuple((str(how).lower(), str(key).lower(), tuple(_word(v) for v in _many(values)))
                 for how, tests in (statement.get("Condition") or {}).items() for key, values in tests.items())
    return Rule(allow, about, where, elsewhere, when, policy)


def read_rules(document: Any, policy: str, actions: Collection[str]) -> tuple[list[Rule], bool]:
    """(a policy's rules about these actions, by AWS's names; whether all of it could be read)."""
    try:
        doc = json.loads(unquote(document)) if isinstance(document, str) else document
        return [rule for s in _many(doc["Statement"]) if (rule := _rule(s, policy, actions)) is not None], True
    except (ValueError, KeyError, TypeError, AttributeError):
        return [], False


def read_roles(iam: Any, wanted: Collection[str], actions: Collection[str], each: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Role]:
    """The roles with these names. Users and groups are not asked for, and every other role is dropped as its page is read.
    each: sees every role as AWS sent it, for a tool that needs one thing more of it, such as its tags."""
    found: list[dict[str, Any]] = []
    policies: dict[str, tuple[str, Any]] = {}
    pages = iam.get_paginator("get_account_authorization_details").paginate(Filter=["Role", "LocalManagedPolicy", "AWSManagedPolicy"])
    for page in pages:
        for role in page.get("RoleDetailList") or []:
            if each is not None:
                each(role)
            if role.get("RoleName") in wanted:
                found.append(role)
        for p in page.get("Policies") or []:
            in_force = [v.get("Document") for v in p.get("PolicyVersionList") or [] if v.get("IsDefaultVersion")]
            policies[p["Arn"]] = (str(p.get("PolicyName") or ""), in_force[0] if in_force else None)
    return {r["RoleName"]: _role(r, policies, actions) for r in found}


def _role(detail: dict[str, Any], policies: Mapping[str, tuple[str, Any]], actions: Collection[str]) -> Role:
    missing: tuple[str, Any] = ("", None)               # a policy AWS did not send cannot be read, which is not "no rules"
    held = [(str(p.get("PolicyName") or ""), p.get("PolicyDocument")) for p in detail.get("RolePolicyList") or []]
    held += [policies.get(p.get("PolicyArn", ""), missing) for p in detail.get("AttachedManagedPolicies") or []]
    read = [read_rules(document, name, actions) for name, document in held]
    whole = all(ok for _, ok in read)
    limit = None
    if edge := (detail.get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn"):
        rules, ok = read_rules(policies.get(edge, missing)[1], "", actions)
        limit, whole = tuple(rules), whole and ok
    return Role(detail["RoleName"], detail["Arn"], str(detail.get("RoleId") or ""), tuple(x for rules, _ in read for x in rules), limit, not whole)


def organization_limits(iam: Any, roles: Iterable[Role], regions: Collection[str], actions: Collection[str]) -> dict[tuple[str, str, str], int]:
    """{(role, region, action): NO or UNSURE} where the organization's limits stop a role, which the account's own rules do not show. What
    could not be asked is not sure. A refusal is raised: then the tool lacks the permission."""
    out: dict[tuple[str, str, str], int] = {}
    asked = silent = 0
    for role in roles:
        allowed = {a for rule in role.rules if rule.allow for a in rule.actions}
        for region in regions if allowed else []:
            said: dict[str, dict[str, Any]] = {}
            if asked < MAX_CHECKS and silent < 3:       # three times no answer: the rest would only take time
                asked += 1
                try:
                    pages = iam.get_paginator("simulate_principal_policy").paginate(
                        PolicySourceArn=role.arn, ActionNames=[a for a in actions if a in allowed],
                        ContextEntries=[{"ContextKeyName": "aws:RequestedRegion", "ContextKeyValues": [region], "ContextKeyType": "string"},
                                        {"ContextKeyName": "aws:SecureTransport", "ContextKeyValues": ["true"], "ContextKeyType": "boolean"}])
                    said = {str(e.get("EvalActionName")).lower(): e for page in pages for e in page.get("EvaluationResults") or []}
                    silent = 0
                except Exception as e:  # noqa: BLE001 - only its code is looked at
                    if error_code(e) in REFUSED:
                        raise
                    silent += 1
            for action in allowed:
                result = said.get(action.lower())
                if result is None:
                    out[role.name, region, action] = UNSURE
                elif (result.get("OrganizationsDecisionDetail") or {}).get("AllowedByOrganizations") is False:
                    out[role.name, region, action] = UNSURE if result.get("MissingContextValues") else NO
    return out


# ------------------------------------------------------------ one role, one action, one thing

UNNAMED = "(not sent)"          # stands for a sign-in name AWS did not send; no name can have these characters
_NETWORK_KEYS = {"aws:sourceip", "aws:vpcsourceip", "aws:sourcevpc", "aws:sourcevpce", "aws:sourcevpcarn"}
_TESTS: dict[str, Callable[[str, str], bool]] = {
    "stringequals": lambda rule, value: rule == value, "stringequalsignorecase": lambda rule, value: rule.lower() == value.lower(),
    "stringlike": like, "arnequals": like, "arnlike": like, "bool": lambda rule, value: rule.lower() == value.lower()}


def reason(key: str) -> str:
    """Why something a rule asks about cannot be known ahead."""
    key = key.lower()
    if key in _NETWORK_KEYS:
        return NETWORK
    if key.startswith("aws:multifactorauth"):
        return SECOND_STEP
    if key.startswith("aws:principaltag/"):
        return LABEL
    return SOMEONE if key.startswith(("identitystore:", "saml:")) else WRITTEN


def blank(text: str) -> str:
    """The name in a rule's first ${name}, which AWS fills in when somebody signs in; "" when there is none."""
    return text[text.index("${") + 2:].split("}")[0].split(",")[0] if "${" in text else ""


def known_of(role: Role, username: str | None, account: str, region: str) -> dict[str, str | None]:
    """What is known ahead of a sign-in with this role, by AWS's keys in lowercase. None: AWS sends no such key. A tool adds its own."""
    return {"aws:requestedregion": region, "aws:securetransport": "true", "aws:userid": f"{role.id}:{username or UNNAMED}", "aws:principalarn": role.arn,
            "aws:principalaccount": account, "aws:principaltype": "AssumedRole", "aws:username": None, "aws:viaawsservice": "false",
            "aws:principalisawsservice": "false"}


@dataclass(frozen=True)
class Case:
    """One question: may this sign-in do this action with this thing?

    place: the tool's own answer to whether a rule's addresses (Rule.where, Rule.elsewhere) are this thing. known: known_of, and the
    tool's own keys. tags: the thing's, as (key, value); None when AWS does not look at them, or they are not known."""

    action: str
    place: Callable[[Rule], Found] = field(repr=False)
    known: Mapping[str, str | None] = field(repr=False)
    tags: Collection[tuple[str, str]] | None = field(default=None, repr=False)
    tag_keys: tuple[str, ...] = ("aws:resourcetag/",)

    def _condition(self, how: str, key: str, values: tuple[str, ...]) -> Found:
        many, _, how = how.rpartition(":")              # ForAllValues: and ForAnyValue: stand before the test
        optional, how = how.endswith("ifexists"), how.removesuffix("ifexists")
        value: str | None
        if tag := next((key[len(start):] for start in self.tag_keys if key.startswith(start)), ""):
            same = [v for k, v in self.tags or () if k.lower() == tag]
            if self.tags is None or len(same) > 1:      # two tags that differ only in capitals
                return UNSURE, WRITTEN
            value = same[0] if same else None
        elif key in self.known:
            value = self.known[key]
        else:
            return UNSURE, reason(key)
        if how == "null":
            return (YES if any((v.lower() == "true") == (value is None) for v in values) else NO), ""
        test, negated = _TESTS.get(how.replace("not", "", 1)), "not" in how
        if test is None:
            return UNSURE, WRITTEN
        if value is None:
            return (YES if optional or many == "forallvalues" or (negated and many != "foranyvalue") else NO), ""
        if any("${" not in v and test(v, value) for v in values):
            return (NO if negated else YES), ""
        if unknown := next((v for v in values if "${" in v), ""):
            return UNSURE, reason(blank(unknown))
        return (YES if negated else NO), ""

    def _holds(self, rule: Rule) -> Found:
        """Whether the rule is about this case. One no is a no, whatever else is not sure."""
        out: Found = (YES, "")
        for found in (self.place(rule), *(self._condition(*c) for c in rule.when)):
            if found[0] == NO:
                return NO, ""
            if found[0] == UNSURE and (out[0] == YES or found[1] == SOMEONE):
                out = found
        return out

    def allowed(self, rules: Iterable[Rule]) -> Verdict:
        """What these rules come to together."""
        allows: list[Verdict] = []
        doubt = ""
        for rule in rules:
            sure, why = self._holds(rule) if self.action in rule.actions else (NO, "")
            if sure == NO:
                continue
            if rule.allow:
                if why != SOMEONE:                      # for one named person, and nothing says it is this one
                    allows.append((sure, why, (rule.policy,)))
            elif sure == YES:
                return NO, "", ()
            else:
                doubt = doubt or (WRITTEN if why == SOMEONE else why)
        if not allows:
            return NO, "", ()
        best = max(sure for sure, _, _ in allows)
        policies = tuple(dict.fromkeys(p for sure, _, (p,) in allows if sure == best and p))
        if best == YES and doubt:
            return UNSURE, doubt, policies
        return best, next(why for sure, why, _ in allows if sure == best), policies


def decide(role: Role, case: Case, organization: int = YES) -> Verdict:
    """The role's rules, its permissions boundary and the organization's limit (from organization_limits) together."""
    sure, why, policies = case.allowed(role.rules)
    if sure == NO:
        return NO, "", ()
    if role.limit is not None:
        edge, edge_why, _ = case.allowed(role.limit)
        if edge == NO and not role.unread:
            return NO, "", ()
        if edge != YES and sure == YES:
            sure, why = UNSURE, edge_why or UNREAD
    if role.unread and sure == YES:                     # what could not be read may forbid it
        sure, why = UNSURE, UNREAD
    if organization == NO:
        return NO, "", ()
    if organization == UNSURE and sure == YES:
        sure, why = UNSURE, ORGANIZATION
    return sure, why, policies


# ------------------------------------------------------------ whose access it is

def _named(which: str, name: str) -> dict[str, str]:
    return {"id": which, **({"name": name} if name else {})}


def match_groups(me: AwsPerson, groups: Mapping[str, tuple[str, str]], roles: Collection[str]) -> tuple[dict[str, list[tuple[str, str]]], list[dict[str, str]]]:
    """({role: the person's groups that sign in with it, as (id, name)}, their groups without a known role, as the answer has them).
    groups: {a group's ID: (its role, its name)}, from the tool's settings. Matched by ID only: anybody can give a group a name."""
    mine: dict[str, list[tuple[str, str]]] = {}
    unmatched = []
    for which in dict.fromkeys(me.groups):
        role, name = groups.get(which, ("", ""))
        if role in roles:
            mine.setdefault(role, []).append((which, name))
        else:
            unmatched.append(_named(which, name))
    return mine, unmatched


def by_name() -> dict[str, str]:
    """A row's source: access given to this person by their sign-in name."""
    return {"how": "name"}


def by_group(which: str, name: str = "") -> dict[str, str]:
    """A row's source: access through one of the person's own groups."""
    return {"how": "group", **_named(which, name)}


def sources(found: Iterable[tuple[bool, dict[str, str]]]) -> list[dict[str, str]]:
    """Each source once. found: (whether it gives the row's level, the source); those that do come first."""
    out: list[dict[str, str]] = []
    for _, source in sorted(found, key=lambda f: not f[0]):
        if source not in out:
            out.append(source)
    return out


# ------------------------------------------------------------ the words and the answer

def join(words: list[str], last: str = "and") -> str:
    """see it, start it and stop it"""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}" if words else ""


def sentence(text: str) -> str:
    """The words as a sentence: a capital first and a full stop. Nothing stays nothing."""
    return text[:1].upper() + text[1:] + "." if text else ""


def nothing(kind: str, state: str, **more: str) -> dict[str, Any]:
    """An answer without a list. The state says why, so it is never read as "you can use nothing". more: only what is not empty is said."""
    return {"state": state, "stale": False, "complete": False, "kinds": [kind], "unmatched_groups": [], "rows": [], **{k: v for k, v in more.items() if v}}


def ready(kind: str, me: AwsPerson, rows: list[dict[str, Any]], *, as_of: str, account: str, unmatched: list[dict[str, str]], whole: bool,
          stale: bool = False, refreshing: bool = False) -> dict[str, Any]:
    """The answer with this person's rows, the not sure ones first and else in the order given. whole: the tool could read everything
    these rows rest on. complete is said only when nothing can be missing."""
    complete = bool(me.username) and me.groups_complete and not unmatched and whole and len(rows) <= MAX_ROWS
    return {**nothing(kind, READY, account=account), "as_of": as_of, "stale": stale, "complete": complete, "unmatched_groups": unmatched,
            "rows": sorted(rows, key=lambda r: r["sure"])[:MAX_ROWS], **({"refreshing": True} if refreshing else {})}
