"""One list of tags for every Tidewater tool: which tag keys are required or suggested (the screen says
Optional), and for a key the values people pick from. One settings file holds it for every tool on the machine,
so the command line, the /v1/ API and the console all refuse the same things, with or without a console.

The file (TOML, edited by hand or on the console's Settings > Tags page)::

    # Tag rules for every Tidewater tool.
    version = 1
    other_tags = true          # people may also type tags that are not on the list; left out: they may not

    [[tag]]
    key = "team"
    rule = "suggested"         # required | suggested
    values = ["data", "web"]   # the values to pick from; empty: any value
    new_values = true          # people may also type a new value; left out: only these values
    help = "The team that uses it"

A toolkit before 0.9.3 refuses a file with other_tags or new_values in it, so they are written only when they are on.

check_tags is the one call that says what is wrong with a set of tags, for something new and for a change to something that
exists. What exists keeps working: a tag or value it already has stays allowed, and a missing required tag is offered, never
forced. check_list does the same for a change to the list itself. bring_in_once copies the lists tools kept of their own.

Where it is: `TIDEWATER_TAGS_FILE`, else `~/.config/tidewater/tags/tags.toml`. With no file, a tool's own
`required_tags` (and its suggestions) are the rules: they are the fallback. A file that cannot be
read is refused in plain words, never skipped, so a broken file never lets an untagged resource by.

Tags arrive in any shape (rows of key and value, a mapping, key=value text one per line or with
commas, a list of such strings). A bare word, like `test`, is a key with an empty value.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import files, measure
from .settings import TomlProblem, near, shared_file, shown, shown_path, toml_table, toml_text

RULES_ENV = "TIDEWATER_TAGS_FILE"
DEFAULT_PATH = "~/.config/tidewater/tags/tags.toml"
REQUIRED = "required"
SUGGESTED = "suggested"
RULE_KINDS = (REQUIRED, SUGGESTED)
FORMAT_VERSION = 1

MAX_KEY = 128
MAX_VALUE = 256
MAX_RULES = 50          # AWS's own limit on tags per resource
MAX_VALUES = 100
MAX_HELP = 200
KEY_RE = re.compile(r"[\w .:/=+@-]+")
VALUE_RE = re.compile(r"[\w .:/=+@-]*")
CHARS = "letters, digits, spaces and + - = . _ : / @"
# The three tags every form has. They can't be taken off the list; a list from before they were on it still works.
OWNER, PROJECT, ENVIRONMENT = "Owner", "Project", "Environment"
BUILT_IN = (OWNER, PROJECT, ENVIRONMENT)
# What a first install starts with.
SEED = ({"key": OWNER, "rule": REQUIRED, "values": [], "help": "Who is responsible for it"},
        {"key": PROJECT, "rule": REQUIRED, "values": [], "help": "What it is for"},
        {"key": ENVIRONMENT, "rule": REQUIRED, "values": ["dev", "qa", "prod"], "help": "Where it is used"})


class TagRulesError(ValueError):
    """The rules file (or rules sent to be saved) is not valid. The words name the rule and field."""


class TagProblem(ValueError):
    """Tags that break the rules. problems: {field: plain words}, like the tools' Refused."""

    def __init__(self, problems: dict[str, str]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems.values()))


def key_problem(key: str) -> str | None:
    """Plain words for a tag key AWS would refuse, else None."""
    if not key:
        return "a tag needs a key"
    if len(key) > MAX_KEY:
        return f"{shown(key[:20])}...: a key is at most {MAX_KEY} characters"
    if key.lower().startswith("aws:"):
        return f"{shown(key)}: keys starting with aws: are kept by AWS; pick another key"
    if not KEY_RE.fullmatch(key):
        return f"{shown(key)}: a key may use {CHARS}"
    return None


def value_problem(key: str, value: str) -> str | None:
    """Plain words for a tag value AWS would refuse, else None."""
    if len(value) > MAX_VALUE:
        return f"{key}: a value is at most {MAX_VALUE} characters"
    if not VALUE_RE.fullmatch(value):
        return f"{key}: a value may use {CHARS}"
    return None


@dataclass(frozen=True)
class TagRule:
    """One key: required (every new resource carries it with a value) or suggested (offered first)."""

    key: str
    rule: str = REQUIRED
    values: tuple[str, ...] = ()
    help: str = ""
    new_values: bool = False      # with values: people may also type one that is not there

    @property
    def required(self) -> bool:
        """Whether something new must have this tag."""
        return self.rule == REQUIRED

    def allows(self, value: str) -> bool:
        """True when any value is allowed or this one is on the list."""
        return self.any_value or value in self.values

    @property
    def any_value(self) -> bool:
        """True when people may type a value of their own."""
        return not self.values or self.new_values

    def to_dict(self) -> dict[str, Any]:
        """The rule as JSON (the console's form of it)."""
        return {"key": self.key, "rule": self.rule, "values": list(self.values), "new_values": self.new_values,
                "help": self.help}


@dataclass(frozen=True)
class TagRules:
    """The rules in force and where they came from: "file" (the shared file), or "tool" (the tool's
    own settings, used when there is no file)."""

    rules: tuple[TagRule, ...] = ()
    source: str = "tool"
    path: str = ""
    other_tags: bool = False      # people may also type tags that are not on the list

    def get(self, key: str) -> TagRule | None:
        """The rule for one key, or None."""
        return next((r for r in self.rules if r.key == key), None)

    @property
    def required(self) -> list[str]:
        """Required keys, in file order."""
        return [r.key for r in self.rules if r.required]

    @property
    def suggested(self) -> list[str]:
        """Suggested keys, in file order."""
        return [r.key for r in self.rules if not r.required]

    def missing(self, tags: Mapping[str, str], *, skip: Iterable[str] = ()) -> list[str]:
        """Required keys with no value in tags (keys in skip are filled by the tool itself)."""
        left_out = set(skip)
        return [k for k in self.required if k not in left_out and not str(tags.get(k) or "").strip()]

    def not_allowed(self, tags: Mapping[str, str]) -> list[tuple[TagRule, str]]:
        """(rule, value) for each tag whose value is not on its key's list. An empty value is left to
        missing() for a required key, and allowed for a suggested one."""
        out = []
        for rule in self.rules:
            value = str(tags.get(rule.key) or "")
            if value and not rule.allows(value):
                out.append((rule, value))
        return out

    def problems(self, tags: Mapping[str, str], *, skip: Iterable[str] = (), field: str = "tags",
                 setting: str = "") -> dict[str, str]:
        """{field: plain words} for missing required tags and values not allowed; {} when fine.
        setting: what the person changes to alter the rules (said after the words)."""
        words = []
        missing = self.missing(tags, skip=skip)
        if missing:
            words.append(missing_words(missing))
        for rule, value in self.not_allowed(tags):
            words.append(f"{rule.key} may be {choices_words(rule.values)}, not {value}")
        if not words:
            return {}
        where = setting or self.where()
        return {field: "; ".join(words) + (f" (tag rules: {where})" if where else "")}

    def check(self, tags: Mapping[str, str], *, skip: Iterable[str] = (), field: str = "tags",
              setting: str = "") -> None:
        """Raise TagProblem({field: words}) when the tags break the rules."""
        found = self.problems(tags, skip=skip, field=field, setting=setting)
        if found:
            raise TagProblem(found)

    def where(self) -> str:
        """Where the rules come from, in words."""
        return "Settings > Tags in the console, or the shared tags file" if self.source == "file" else ""

    def to_dict(self) -> dict[str, Any]:
        """The rules as JSON, with where they came from."""
        return {"source": self.source, "path": self.path, "other_tags": self.other_tags,
                "rules": [r.to_dict() for r in self.rules]}


def missing_words(missing: list[str]) -> str:
    """'Please fill in Owner: it is a required tag' (one or several)."""
    one = len(missing) == 1
    return (f"Please fill in {' and '.join(missing)}: {'it is a' if one else 'they are'} "
            f"required {measure.plural(len(missing), 'tag')}")


def choices_words(values: Iterable[str]) -> str:
    """'dev, test or prod'."""
    return measure.and_words((v or "(empty)" for v in values), last="or")


# ------------------------------------------------------------ the rules file

def rules_path(path: str | os.PathLike[str] | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """The shared file: the path given, else TIDEWATER_TAGS_FILE, else ~/.config/tidewater/tags/tags.toml."""
    return shared_file(path, environ, RULES_ENV, DEFAULT_PATH, "the tag rules file", TagRulesError)


def parse_rules(data: Mapping[str, Any], *, source: str = "file", path: str = "") -> TagRules:
    """Rules from the file's data (or the console's JSON: {"rules": [...]} or {"tag": [...]}).
    Raises TagRulesError naming the rule and field."""
    if not isinstance(data, Mapping):
        raise TagRulesError("the tag rules must be a table with a list of tags")
    version = data.get("version", FORMAT_VERSION)
    if version != FORMAT_VERSION:
        raise TagRulesError(f"version: this toolkit reads version {FORMAT_VERSION} tag rules, not {shown(version)}")
    unknown = set(data) - {"version", "tag", "rules", "other_tags"}
    if unknown:
        name = sorted(unknown)[0]
        raise TagRulesError(f"{shown(name)}: not a tag rules setting (use [[tag]] entries)"
                            + near(name, ("version", "tag", "other_tags")))
    other_tags = data.get("other_tags", False)
    if not isinstance(other_tags, bool):
        raise TagRulesError(f"other_tags must be true or false, not {shown(other_tags)}")
    items = data.get("tag", data.get("rules", []))
    if not isinstance(items, list):
        raise TagRulesError("tag: give a list of [[tag]] entries")
    if len(items) > MAX_RULES:
        raise TagRulesError(f"at most {MAX_RULES} tag rules (AWS allows {MAX_RULES} tags on a resource)")
    rules: list[TagRule] = []
    seen: set[str] = set()
    for n, item in enumerate(items, 1):
        rules.append(_rule(n, item, seen))
    return TagRules(tuple(rules), source, path, other_tags)


def _rule(n: int, item: Any, seen: set[str]) -> TagRule:
    where = f"tag {n}"
    if not isinstance(item, Mapping):
        raise TagRulesError(f"{where}: give key, rule, values and help")
    unknown = set(item) - {"key", "rule", "values", "new_values", "help"}
    if unknown:
        name = sorted(unknown)[0]
        raise TagRulesError(f"{where}: {shown(name)} is not a field of a tag rule (key, rule, values, new_values, help)"
                            + near(name, ("key", "rule", "values", "new_values", "help")))
    key = item.get("key")
    if not isinstance(key, str) or not key.strip():
        raise TagRulesError(f"{where}: key is missing")
    key = key.strip()
    words = key_problem(key)
    if words:
        raise TagRulesError(f"{where}: {words}")
    if key in seen:
        raise TagRulesError(f"{where}: {key} is there twice; keep one")
    seen.add(key)
    rule = item.get("rule", REQUIRED)
    if rule not in RULE_KINDS:
        raise TagRulesError(f"{key}: rule must be required or suggested, not {shown(rule)}")
    values = item.get("values", [])
    if isinstance(values, str):
        values = [v for v in re.split(r"[\n,]", values)]
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise TagRulesError(f"{key}: values must be a list of words")
    clean: list[str] = []
    for v in (v.strip() for v in values):
        if not v or v in clean:
            continue
        words = value_problem(key, v)
        if words:
            raise TagRulesError(words)
        clean.append(v)
    if len(clean) > MAX_VALUES:
        raise TagRulesError(f"{key}: at most {MAX_VALUES} allowed values")
    new_values = item.get("new_values", False)
    if not isinstance(new_values, bool):
        raise TagRulesError(f"{key}: new_values must be true or false, not {shown(new_values)}")
    help_text = item.get("help", "")
    if not isinstance(help_text, str) or len(help_text) > MAX_HELP or "\n" in help_text:
        raise TagRulesError(f"{key}: help is one line of at most {MAX_HELP} characters")
    return TagRule(key, rule, tuple(clean), help_text.strip(), new_values and bool(clean))


def fallback_rules(required: Iterable[str] = (), suggested: Iterable[str] = ()) -> TagRules:
    """A tool's own settings as rules (used when there is no shared file). There is no list then, so any other tag may be typed."""
    req = list(dict.fromkeys(required))
    sug = [k for k in dict.fromkeys(suggested) if k not in req]
    return TagRules(tuple([TagRule(k, REQUIRED) for k in req] + [TagRule(k, SUGGESTED) for k in sug]), "tool", "",
                    other_tags=True)


def load_rules(path: str | os.PathLike[str] | None = None, *, fallback_required: Iterable[str] = (),
               fallback_suggested: Iterable[str] = (), environ: Mapping[str, str] | None = None) -> TagRules:
    """The rules in force: the shared file when there is one, else the tool's own (fallback_*).
    A file that cannot be read or is not valid raises TagRulesError (never skipped)."""
    p = rules_path(path, environ)
    try:
        data = toml_table(p)
    except FileNotFoundError:
        return fallback_rules(fallback_required, fallback_suggested)
    except TomlProblem as e:
        raise TagRulesError(f"the tag rules file {shown_path(p)} {e}") from None
    try:
        return parse_rules(data, source="file", path=str(p))
    except TagRulesError as e:
        raise TagRulesError(f"tag rules file {shown_path(p)}: {e}") from None


def rules_text(rules: TagRules | Iterable[TagRule]) -> str:
    """The rules as the file's TOML text (what save_rules writes)."""
    items = rules.rules if isinstance(rules, TagRules) else tuple(rules)
    out = ["# Tag rules for every Tidewater tool on this machine (the console's Settings > Tags page",
           "# edits this file). rule: required or suggested; values: the values to pick from, empty for any;",
           "# new_values = true: people may also type a new value; other_tags = true: people may also type their own tags.",
           f"version = {FORMAT_VERSION}"]
    if isinstance(rules, TagRules) and rules.other_tags:
        out.append("other_tags = true")
    out.append("")
    for r in items:
        out += ["[[tag]]", f"key = {toml_text(r.key)}", f"rule = {toml_text(r.rule)}",
                "values = [" + ", ".join(toml_text(v) for v in r.values) + "]",
                *(["new_values = true"] if r.values and r.new_values else []),      # a toolkit before 0.9.3 refuses the field
                f"help = {toml_text(r.help)}", ""]
    return "\n".join(out)


def save_rules(rules: TagRules | Iterable[TagRule], path: str | os.PathLike[str] | None = None,
               environ: Mapping[str, str] | None = None) -> Path:
    """Write the rules file: checked first (read back from the text), aside then renamed, readable
    by the tools (no secrets in it). Returns its path."""
    p = rules_path(path, environ)
    text = rules_text(rules)
    parse_rules(tomllib.loads(text))   # never write a file the tools would refuse
    files.make_folder(p.parent, what="the tag rules' folder")
    return files.write_whole(p, text, mode=0o644, what="the tag rules file")


def seed_rules(path: str | os.PathLike[str] | None = None, *, apply: bool = False,
               environ: Mapping[str, str] | None = None) -> tuple[Path, bool]:
    """The installer's step: when there is no rules file yet, start one with Owner, Project
    and Environment (SEED).
    Returns (path, made). Dry run unless apply; an existing file is never changed."""
    p = rules_path(path, environ)
    if p.exists():
        return p, False
    if apply:
        save_rules(parse_rules({"tag": list(SEED)}), p)
    return p, True


# ------------------------------------------------------------ tags as people type them

def parse_tags(value: Any, field: str = "tags") -> list[tuple[str, str]]:
    """Every shape a tag list arrives in, as (key, value) pairs in order. Empty rows are dropped;
    a bare word is a key with an empty value. Raises TagProblem for a shape it cannot read."""
    if value is None or value == "":
        return []
    if isinstance(value, Mapping):
        if "key" in value and set(value) <= {"key", "value", "locked", "from"}:   # a single row
            value = [value]
        else:
            return [(str(k).strip(), "" if v is None else str(v).strip()) for k, v in value.items()
                    if str(k).strip() or str(v or "").strip()]
    if isinstance(value, str):
        value = re.split(r"[\n,]", value)   # commas never appear in a tag, so they part tags as lines do
    if not isinstance(value, (list, tuple)):
        raise TagProblem({field: "send tags as rows of key and value, or one key=value per line"})
    out: list[tuple[str, str]] = []
    for item in value:
        if isinstance(item, Mapping):
            k = str(item.get("key") or "").strip()
            v = "" if item.get("value") is None else str(item.get("value")).strip()
        elif isinstance(item, str):
            k, _, v = item.partition("=")
            k, v = k.strip(), v.strip()
        else:
            raise TagProblem({field: "each tag is a key and a value, or text like env=dev"})
        if not k and not v:
            continue
        out.append((k, v))
    return out


def tags_dict(pairs: Iterable[tuple[str, str]], field: str = "tags") -> dict[str, str]:
    """Pairs as a mapping, each key and value checked as AWS would; TagProblem({field: words})."""
    out: dict[str, str] = {}
    for n, (k, v) in enumerate(pairs, 1):
        if not k:
            raise TagProblem({field: f"Tag {n} has a value but no key: give it a key, like env"})
        words = key_problem(k) or value_problem(k, v)
        if words:
            raise TagProblem({field: words})
        if k in out:
            raise TagProblem({field: f"{k} is there twice; keep one"})
        out[k] = v
    return out


def rule_rows(rules: TagRules, current: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Rows a form starts with: each required key (locked, its allowed values as choices unless people may type
    a new one), filled from current when it has a value."""
    rows = []
    for r in rules.rules:
        if not r.required:
            continue
        row: dict[str, Any] = {"key": r.key, "value": str((current or {}).get(r.key) or ""), "locked": True}
        if not r.any_value:
            row["choices"] = list(r.values)
        if r.help:
            row["help"] = r.help
        rows.append(row)
    return rows


# ------------------------------------------------------------ names that are taken, or spelled another way

MARK = "ManagedBy"
# Tidewater adds these by itself: people don't fill them in, and they can't be on the list. The names that start with Tw
# hold what a tool keeps on the thing itself.
OWN_NAMES = (MARK, "DataSensitivity", "created-by", "tidewater-bedrock")
_TOOL_NAME = re.compile(r"Tw[A-Z]")


def plain(key: str) -> str:
    """A key without what people mix up: capitals, spaces and signs such as - and _ do not count."""
    return re.sub(r"[\W_]+", "", key).lower() or key


def is_own(key: str) -> bool:
    """True for a tag Tidewater adds by itself, in any spelling."""
    return _TOOL_NAME.match(key) is not None or plain(key) in {plain(k) for k in OWN_NAMES}


def same_name(key: str, names: Iterable[str]) -> str | None:
    """The name on the list this key is another spelling of (cost_center for cost-center, env for Environment), else None.
    A key that is on the list itself gives None."""
    all_names = list(names)
    if key in all_names:
        return None
    p = plain(key)
    found = next((n for n in all_names if plain(n) == p), None)
    return found or (ENVIRONMENT if p == "env" and ENVIRONMENT in all_names else None)


def looks_like(key: str, names: Iterable[str]) -> str | None:
    """As same_name, and also a name that only starts the same (cost, projects): for the hint "Looks like cost-center" beside a tag
    found in AWS. A guess, so never a reason to refuse."""
    all_names = list(names)
    if key in all_names:
        return None
    p = plain(key)

    def near_to(n: str) -> bool:
        q = plain(n)
        return (len(p) > 2 and q.startswith(p)) or (len(q) > 3 and p.startswith(q) and len(p) - len(q) < 3)
    return same_name(key, all_names) or next((n for n in all_names if near_to(n)), None)


def name_problem(key: str, rules: TagRules) -> str | None:
    """Why this name can't be added to the list, in one sentence, else None."""
    if not key:
        return "Enter a name for the tag, like cost-center."
    if bad := _name_words(key):
        return bad
    if is_own(key):
        return f"Tidewater adds {key} by itself. Use another name."
    names = [r.key for r in rules.rules]
    if key in names:
        return f"{key} is already on the list."
    if other := same_name(key, names):
        return f'{other} is already on the list. AWS would see "{key}" as another tag.'
    return None


def _name_words(key: str) -> str | None:
    if key.lower().startswith("aws:"):
        return "AWS keeps names that start with aws: for itself. Use another name."
    if not KEY_RE.fullmatch(key):
        return "Use letters, digits, spaces and + - = . _ : / @ for the name."
    return f"Use at most {MAX_KEY} characters for the name." if len(key) > MAX_KEY else None


def check_list(new: TagRules, was: TagRules | None = None) -> dict[str, str]:
    """{key: sentence} for a change to the list that can't be saved, {} when it can. Call it before save_rules.

    was: the list as it is now. What is on it already stays allowed, also a name that could not be added today, so an older list
    can always be saved again."""
    old = {r.key: r for r in was.rules} if was else {}
    out: dict[str, str] = {}
    kept = [r for r in new.rules if r.key in old]
    for rule in new.rules:
        if rule.key not in old:
            if words := name_problem(rule.key, TagRules(tuple(kept))):
                out[rule.key] = words
            kept.append(rule)
        had = old.get(rule.key)
        if rule.key == ENVIRONMENT and not rule.values and (had is None or had.values):
            out[rule.key] = "Keep at least one value for Environment."
        elif rule.key in BUILT_IN and not rule.required and (had is None or had.required):
            out[rule.key] = f"{rule.key} is always required."
    for key in BUILT_IN:
        if key in old and new.get(key) is None:
            out[key] = f"{key} can't be removed from the list. Every form has it."
    return out


# ------------------------------------------------------------ what is wrong with a set of tags

@dataclass(frozen=True)
class TagCheck:
    """What check_tags found. problems: {tag: sentence}, each a reason to refuse ("" for a value with no tag). notes: {tag: sentence}
    to say beside a tag that is there already, never a reason to refuse. offer: required tags something that exists
    doesn't have, with offer_words to say so; never a reason to refuse either."""

    problems: dict[str, str] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    offer: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """True when nothing has to be refused."""
        return not self.problems

    @property
    def offer_words(self) -> str:
        """One line about the tags in offer, "" when there are none."""
        if not self.offer:
            return ""
        it = "it" if len(self.offer) == 1 else "them"
        return (f"Your settings now ask for {' and '.join(self.offer)}. This one doesn't have {it} yet. "
                f"You can add {it} here.")

    def refuse(self, field: str = "tags") -> None:
        """Raise TagProblem({field: sentences}) when something has to be refused."""
        if self.problems:
            raise TagProblem({field: " ".join(self.problems.values())})

    def to_dict(self) -> dict[str, Any]:
        """The answer as JSON."""
        return {"ok": self.ok, "problems": dict(self.problems), "notes": dict(self.notes), "offer": list(self.offer),
                "offer_words": self.offer_words}


def check_tags(rules: TagRules, tags: Any, was: Mapping[str, str] | None = None, *, skip: Iterable[str] = (),
               personal: str = "") -> TagCheck:
    """What is wrong with these tags: the one call for every tool, form and command.

    tags: the tags the thing would have afterwards, in any shape parse_tags reads.
    was: None for something new. For a change, the tags the thing has now, all of them ({} for none): a tag or value it
        already has stays allowed whatever the list says, and a missing required tag is only offered.
    skip: keys the tool fills itself (Owner from its own field, ManagedBy); they are not looked at.
    personal: the value Project gets for something personal; always allowed.

    With no shared file (rules.source is "tool") there is no list to pick from, so only required tags and what AWS takes are checked."""
    left_out = {k.strip() for k in skip}
    now = {str(k).strip(): str(v or "").strip() for k, v in (was or {}).items()}
    listed = rules.source == "file"
    names = [r.key for r in rules.rules] + [k for k in BUILT_IN if listed and rules.get(k) is None]
    pairs = [(str(k).strip(), str(v or "").strip()) for k, v in tags.items()] if isinstance(tags, Mapping) else parse_tags(tags)
    problems: dict[str, str] = {}
    notes: dict[str, str] = {}
    given: dict[str, str] = {}
    for key, value in pairs:
        if key in left_out or not (key or value):
            continue
        if key in given:
            problems[key] = f"{key} is there twice. Keep one."
            continue
        if not key:
            problems[key] = f'The value "{value}" needs a tag.'
            continue
        given[key] = value
        rule = rules.get(key)
        if now.get(key) == value:       # it has this already: say what is odd, refuse nothing
            if listed and key not in names and not is_own(key) and not key.lower().startswith("aws:"):
                notes[key] = "Not on your list. It stays until you remove it."
            elif rule and value and not rule.allows(value) and not (key == PROJECT and value == personal):
                notes[key] = f"{value} is no longer on the list. It stays until you pick another."
            continue
        words = None
        if key not in names:
            if is_own(key):
                words = f"Tidewater adds {key} by itself. Pick another tag."
            elif key not in now:
                words = _name_words(key)
                if words is None and listed:
                    if other := same_name(key, names):
                        words = f"Use {other}, so it's spelled the same everywhere."
                    elif not rules.other_tags:
                        words = f'"{key}" is not on the list. Pick a tag from the list.'
        words = words or _value_words(key, value, rule, listed and key in names, personal)
        if words:
            problems[key] = words
    lacking = [k for k in rules.required if k not in left_out and not given.get(k)]
    if was is None:
        for key in lacking:
            pick = "Enter" if (rules.get(key) or TagRule(key)).values == () else "Pick"
            problems[key] = f"{pick} {'an' if key[0] in 'aeiouAEIOU' else 'a'} {key}."
        return TagCheck(problems, notes)
    return TagCheck(problems, notes, tuple(k for k in lacking if k not in BUILT_IN and k not in problems))


def _value_words(key: str, value: str, rule: TagRule | None, needs_value: bool, personal: str) -> str | None:
    if not value:
        return f"{'Pick' if rule and rule.values else 'Enter'} a value for {key}, or remove it." if needs_value else None
    if not VALUE_RE.fullmatch(value):
        return f"Use letters, digits, spaces and + - = . _ : / @ for {key}."
    if len(value) > MAX_VALUE:
        return f"Use at most {MAX_VALUE} characters for {key}."
    if rule and not rule.allows(value) and not (key == PROJECT and value == personal):
        return f'"{value}" is not a value for {key}. Pick one from the list.'
    return None


# ------------------------------------------------------------ the lists tools kept of their own, copied once

@dataclass(frozen=True)
class BroughtIn:
    """What bring_in did. added: rows of tool, key and values that came onto the list (tool "" for a tag every list has now).
    left_out: rows of tool, key and like, the name on the list it is another spelling of ("" when there is no such name:
    Tidewater adds that tag by itself, or the list is full)."""

    rules: TagRules
    added: tuple[dict[str, Any], ...] = ()
    left_out: tuple[dict[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """What was done, as JSON, without the list itself."""
        return {"added": [dict(a) for a in self.added], "left_out": [dict(x) for x in self.left_out]}


def bring_in(rules: TagRules, lists: Mapping[str, Iterable[Mapping[str, Any]]]) -> BroughtIn:
    """The shared list with each tool's own list added to it; nothing is written.

    lists: {tool: rows}, each row as a [[tag]] entry of the file (key, rule, values, new_values, help); S3's environments are a row
    Environment. Only ever adds: a tag on the list keeps its rule, a fixed set of values only grows, and one with any value stays so.
    Owner, Project and Environment are put on a list that doesn't have them."""
    had = list(rules.rules) if rules.source == "file" else []
    out = {r.key: r for r in had}
    added: list[dict[str, Any]] = []
    left_out: list[dict[str, str]] = []
    wanted = [(tool, r) for tool, rows in lists.items() for r in parse_rules({"tag": [dict(x) for x in rows]}).rules]
    for tool, r in wanted:
        cur = out.get(r.key)
        if cur is None:
            other = same_name(r.key, [*out, *BUILT_IN])
            if other or is_own(r.key) or len(out) + sum(k not in out for k in BUILT_IN if k != r.key) >= MAX_RULES:
                left_out.append({"tool": tool, "key": r.key, "like": other or ""})
                continue
            out[r.key] = r
            added.append({"tool": tool, "key": r.key, "values": list(r.values)})
        elif cur.values and r.values:
            more = [v for v in r.values if v not in cur.values][:MAX_VALUES - len(cur.values)]
            if more:
                out[r.key] = replace(cur, values=(*cur.values, *more))
                added.append({"tool": tool, "key": r.key, "values": more})
    for seed in parse_rules({"tag": list(SEED)}).rules:
        cur = out.get(seed.key)
        if cur is None and len(out) < MAX_RULES:
            out[seed.key] = seed
            added.append({"tool": "", "key": seed.key, "values": list(seed.values)})
        elif cur is not None and all(r.key != seed.key for r in had):     # from a tool just now: a tag of every form
            out[seed.key] = replace(cur, rule=REQUIRED, help=cur.help or seed.help, values=cur.values or seed.values)
    return BroughtIn(TagRules(tuple(out.values()), "file", rules.path, rules.other_tags if had or rules.source == "file" else False),
                     tuple(added), tuple(left_out))


def brought_path(path: str | os.PathLike[str] | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """The small file beside the list that says which tools' lists were copied. It is a file of its own, as an older toolkit would
    refuse a list with one more field in it."""
    p = rules_path(path, environ)
    return p.with_name(p.stem + ".brought-in.json")


def brought_in(path: str | os.PathLike[str] | None = None, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """{tool: when its list was copied, in UTC}; {} when none was. A file that can't be read raises TagRulesError."""
    p = brought_path(path, environ)
    try:
        done = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        done = None
    if not isinstance(done, dict) or not all(isinstance(v, str) for v in done.values()):
        raise TagRulesError(f"the file {shown_path(p)} can't be read; it says which tools' tags were copied to the list")
    return done


def bring_in_once(lists: Mapping[str, Iterable[Mapping[str, Any]]], path: str | os.PathLike[str] | None = None, *,
                  apply: bool = False, environ: Mapping[str, str] | None = None,
                  now: datetime | None = None) -> BroughtIn:
    """bring_in for the shared file, each tool's list only the first time: what an admin takes off the list later stays off.
    Dry run unless apply. The list is saved before the note of it, so a save that stops halfway is only done again."""
    p = rules_path(path, environ)
    done = brought_in(p)
    todo = {tool: rows for tool, rows in lists.items() if tool not in done}
    rules = load_rules(p)
    found = bring_in(rules, todo)
    if apply:
        if found.rules.rules != rules.rules or rules.source != "file":
            save_rules(found.rules, p)
        if todo:
            when = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            files.write_whole(brought_path(p), json.dumps({**done, **dict.fromkeys(todo, when)}, indent=2) + "\n", mode=0o644,
                              what="the note of the copied tags")
    return found


# ------------------------------------------------------------ the mark: which tool made it

@dataclass(frozen=True)
class OldMark:
    """A mark a tool wrote before there was one way, or still writes. setup: it is on what the tool's setup made (its role), not on the things
    people make with the tool."""

    key: str
    value: str
    setup: bool = False


# The marks tools wrote before mark() and still write: each tool's AWS permissions name its mark, so a new one needs new
# permissions first.
OLD_MARKS: dict[str, tuple[OldMark, ...]] = {
    "s3": (OldMark(MARK, "tidewater-buckets"),),
    "redshift": (OldMark("created-by", "tidewater-redshift"), OldMark("created-by", "tidewater-redshift/turn-on", setup=True)),
    "bedrock": (OldMark("tidewater-bedrock", "created"),),
    "ec2": (OldMark(MARK, "tidewater-ec2/setup", setup=True),),
    "glue": (OldMark(MARK, "tidewater-glue/setup", setup=True),),
    "athena": (OldMark("created-by", "tidewater-athena/turn-on", setup=True),),
    "rds": (OldMark("created-by", "tidewater-rds/turn-on", setup=True),),
    "lambda": (OldMark("created-by", "tidewater-lambda/turn-on", setup=True),),
}


def mark(tool: str) -> tuple[str, str]:
    """The one mark of what a tool makes: ("ManagedBy", "tidewater-s3") for s3."""
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", tool):
        raise ValueError("a tool's short name is lowercase letters, digits and hyphens, like s3")
    return MARK, f"tidewater-{tool}"


def made_by(tags: Mapping[str, str], tool: str) -> bool:
    """True when the tags have the tool's mark, as it is now or as it was. Only for showing and finding: what a tool may change
    is decided by its AWS permissions, and nothing is ever tagged again by itself."""
    return any(tags.get(k) == v for k, v in (mark(tool), *((m.key, m.value) for m in OLD_MARKS.get(tool, ()) if not m.setup)))
