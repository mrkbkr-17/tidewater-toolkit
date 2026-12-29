"""What a tool hands in for its setup: facts only, no code of the setup itself.

Permissions are written as AWS's own policy statements, with REGION and ACCOUNT where the region and the account number go; the
setup file lets AWS fill those in. A level holds only what it adds to the levels before it, so nothing is written twice.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

VIEW, OPERATE, MANAGE = "View", "Operate", "Manage"     # what a person reads, the same in every tool

Lines = tuple[tuple[str, str], ...]     # (a bold name, one line about it, which may be empty)
Statement = dict[str, Any]
Answers = dict[str, Any]

_ID = re.compile(r"[a-z][a-z0-9]{0,29}")
_LEVEL = re.compile(r"[a-z][a-z0-9-]{0,39}")        # the console's own rule for a level
_REFUSED_BY_CONSOLE = 400                           # characters of one text


class WrongAnswers(ValueError):
    """What a person typed can't be used. problems: a sentence for each Ask.key."""

    def __init__(self, problems: Mapping[str, str]) -> None:
        super().__init__("an answer can't be used")
        self.problems = dict(problems)


@dataclass(frozen=True)
class Ask:
    """A question a level needs answered before its setup file can be made, such as which folders may be read."""

    key: str
    kind: str                   # "list" or "toggle", as the console draws them
    label: str
    line: str
    required: bool = False
    most: int = 0               # how many lines a list may have; 0 when that says nothing
    placeholder: str = ""

    def doc(self) -> dict[str, Any]:
        """As the console reads it."""
        extra = {"required": self.required, "max": self.most, "placeholder": self.placeholder}
        return {"key": self.key, "kind": self.kind, "label": self.label, "line": self.line, **{k: v for k, v in extra.items() if v}}


@dataclass(frozen=True)
class Level:
    """One thing a person can choose. Hand them in from the least to the most."""

    value: str                          # what is stored and sent, such as "look"; a word that is in use never changes
    title: str                          # VIEW, OPERATE or MANAGE
    text: str                           # one sentence; from the second level on it starts with: Everything in “View”, and
    allows: str                         # what AWS itself lets the role do, said without softening; always shown (words.py, _level)
    statements: tuple[Statement, ...]   # only what this level adds
    can: Lines = ()                     # what it adds, as a list
    end: str = ""                       # a sentence under that list
    cost: str = ""                      # what AWS charges at this level, one line
    asks: tuple[Ask, ...] = ()          # all it asks, also what a level before it asks
    loses: str = ""                     # what goes when somebody comes back to this level from a higher one


@dataclass(frozen=True)
class Made:
    """A thing the stack makes beside the role and the sign-in, or a line about what AWS charges."""

    what: str
    cost: str = "Free"
    name: str = ""
    levels: tuple[str, ...] = ()        # only at these levels; empty for all


@dataclass(frozen=True)
class Refused:
    """A call no level allows. AWS's no to it proves that the role is a narrow one."""

    service: str = "iam"
    operation: str = "ListUsers"
    given: Mapping[str, Any] = field(default_factory=lambda: {"MaxItems": 1})
    thing: str = "your list of users"


def _as_it_is(statement: Statement, answers: Answers) -> list[Statement]:
    return [statement]


def _none_asked(level: str, typed: Answers, region: str) -> Answers:
    return {}


def _nothing_more(*_: Any) -> Any:
    return ()


@dataclass(frozen=True)
class Facts:
    """All that the setup has to know about one tool."""

    # ---- names
    id: str                     # "rds": the stack is tidewater-rds, the role tidewater-rds-tool
    name: str                   # "Amazon RDS": the page's title
    short: str                  # "RDS": inside a sentence
    things: str                 # "databases": what comes after "your"

    # ---- words
    shows: str                  # what the tool's pages show once it is on
    can: Lines
    cannot: Lines
    monthly: str                # what AWS charges a month, in a few words
    stays: str                  # what happens to the person's own things when the stack is deleted
    region_question: str
    region_lead: str

    # ---- what a person chooses, and what the role may do
    levels: tuple[Level, ...]
    suggested: str              # the value of the level that is picked at first

    # ---- the test: test_calls is all it may ask, {"rds": ("DescribeDBInstances",)}
    test_calls: Mapping[str, tuple[str, ...]]
    look: Callable[..., str]    # (aws, connection, out_of_time) -> one sentence about what it saw; raises what AWS raises
    sees: str                   # the title over that sentence: "Sees your databases"
    not_seen: str               # the title when AWS said no: "Could not read your databases"

    # ---- off until the owner of the tool said yes to its permissions: no setup file is made and nothing is connected before
    ready: bool = False

    # ---- only when a tool has them
    denies: tuple[Statement, ...] = ()      # what AWS must refuse at every level, whatever is added to the role later: Effect Deny
    never: Lines = ()           # "What Tidewater never does"
    aws: tuple[str, ...] = ()   # "What does AWS itself allow?", a paragraph each
    made: tuple[Made, ...] = ()
    refused: Refused = Refused()
    also: Callable[..., Any] = _nothing_more        # (aws, connection, answers) -> more checks (trial.check) after the look
    check_answers: Callable[[str, Answers, str], Answers] = _none_asked     # (level, typed, region) -> as they go in; WrongAnswers
    fill: Callable[[Statement, Answers], list[Statement]] = _as_it_is       # a statement with the answers in it: one, none or several
    # More CloudFormation resources, by name. One that says "Tags", also an empty list, gets the setup's own tags with them: not every kind
    # of resource takes tags, and only the tool knows which of its do.
    resources: Callable[[str, Answers], dict[str, Any]] = lambda level, answers: {}
    role_name: str = ""         # only for a role that has another name already

    def __post_init__(self) -> None:
        problems = [*self._names_wrong(), *self._levels_wrong(), *self._texts_wrong()]
        if problems:
            raise ValueError(f"the setup facts of {self.id or 'a tool'}: {'; '.join(problems)}")
        if not self.role_name:
            object.__setattr__(self, "role_name", f"{self.stack}-tool")

    # ------------------------------------------------------------ names that follow from the id

    @property
    def stack(self) -> str:
        """The CloudFormation stack's name, which is also how its file starts."""
        return f"tidewater-{self.id}"

    @property
    def file(self) -> str:
        """The name of the file a person downloads and gives to CloudFormation."""
        return f"{self.stack}-setup.json"

    @property
    def label(self) -> str:
        """In front of the tool's names in one setup file for all tools."""
        return self.id.capitalize()

    @property
    def value_start(self) -> str:
        """How the value AWS gives back starts. The number is that of its form."""
        return f"{self.stack}:1"

    # ------------------------------------------------------------ the levels

    @property
    def values(self) -> tuple[str, ...]:
        """The levels a person can pick, as they are saved."""
        return tuple(level.value for level in self.levels)

    @property
    def asks_anything(self) -> bool:
        """Whether some level has a question of its own, so the page needs room for one."""
        return any(level.asks for level in self.levels)

    def level(self, value: str) -> Level:
        """The level with this value. ValueError when there is none."""
        return self.levels[self.rank(value)]

    def rank(self, value: str) -> int:
        """0 for the least."""
        return self.values.index(value)

    def up_to(self, value: str) -> tuple[Level, ...]:
        """This level and those before it: together they are what its role may do."""
        return self.levels[:self.rank(value) + 1]

    # ------------------------------------------------------------ a mistake shows when the tool starts, not on somebody's page

    def _names_wrong(self) -> list[str]:
        return [] if _ID.fullmatch(self.id) else ["id has small letters and digits only"]

    def _levels_wrong(self) -> list[str]:
        out = []
        if not 1 <= len(self.levels) <= 6 or len(set(self.values)) != len(self.values):
            out.append("levels are 1 to 6, each with a value of its own")
        out += [f"the level {v!r} is not a value the console takes" for v in self.values if not _LEVEL.fullmatch(v)]
        if self.suggested not in self.values:
            out.append("suggested is the value of one of the levels")
        sids = [s.get("Sid") for s in (*(s for level in self.levels for s in level.statements), *self.denies)]
        if None in sids or len(set(sids)) != len(sids):
            out.append("each permission statement has a Sid of its own")
        if any(s.get("Effect") != "Allow" or not s.get("Action") or not s.get("Resource") for level in self.levels for s in level.statements):
            out.append("each permission statement has Effect Allow, Action and Resource")
        if any(s.get("Effect") != "Deny" or not (s.get("Action") or s.get("NotAction")) or not (s.get("Resource") or s.get("NotResource"))
               for s in self.denies):
            out.append("each statement in denies has Effect Deny, an Action and a Resource")
        return out

    def _texts_wrong(self) -> list[str]:
        lines = [*self.can, *self.cannot, *self.never, *(line for level in self.levels for line in level.can)]
        texts = [self.shows, self.region_lead, *self.aws, *(text for _, text in lines),
                 *(t for level in self.levels for t in (level.text, level.allows, level.end, level.cost))]
        if self.aws:        # the console then leaves out allows, so words.py puts it under the level's own text
            texts += [" ".join((level.end if level.can else level.text, level.allows, level.loses)) for level in self.levels]
        out = [f"longer than {_REFUSED_BY_CONSOLE} characters: {t[:40]}..." for t in texts if len(t) > _REFUSED_BY_CONSOLE]
        return out + [f"longer than 120 characters: {name[:40]}..." for name, _ in lines if len(name) > 120]
