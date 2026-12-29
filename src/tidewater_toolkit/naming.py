"""Shared naming rule for every Tidewater tool: one way to name what the tools make, carried from S3
buckets to Redshift schemas.

The rule: a name says who it is for (the scope: a project's name, or for something personal the
person's short name), the environment, and where the service needs it, the short region (use1) and a
random code that keeps names apart. Each service has its own pattern of those parts, a setting, and an
adapter that knows the service's own limits:

- s3: lowercase letters, digits and single hyphens, 3 to 63 characters; default
  {scope}-{environment}-{region_short}-{code}, like crm-dev-use1-a7f3.
- redshift_schema: lowercase letters, digits and underscores, starting with a letter, at most 127
  characters, never a Redshift reserved word or a name Redshift keeps (pg_ at the start,
  information_schema, public); default {scope}_{environment}, like crm_dev, or ana_ruiz_dev for a
  personal schema.
- ec2_server: lowercase letters, digits and single hyphens, starting with a letter, 3 to 63 characters,
  so the name also fits as a host name; the same default as s3, like crm-dev-use1-a7f3.

One file holds the patterns for every tool on the machine (TOML, edited by hand or on the console's
Settings > Naming page)::

    # Naming patterns for every Tidewater tool.
    version = 1

    [s3]
    pattern = "{scope}-{environment}-{region_short}-{code}"

    [redshift_schema]
    pattern = "{scope}_{environment}"

    [ec2_server]
    pattern = "{scope}-{environment}-{region_short}-{code}"

Where it is: TIDEWATER_NAMING_FILE, else ~/.config/tidewater/naming/naming.toml. A service the file
does not name uses the tool's own setting (the fallback, like S3's name_pattern), else the adapter's
default. A file that cannot be read is refused in plain words, never skipped. A table for a service this
toolkit does not know (another tool's, on a newer toolkit) is ignored, and kept as it is when the file is
saved. Things already made keep their names: the rule is for suggestions and checks of new ones.
"""

from __future__ import annotations

import datetime
import itertools
import os
import re
import secrets
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import files, measure
from .settings import TomlProblem, near, shared_file, shown, shown_path, toml_table, toml_text, type_words

NAMING_ENV = "TIDEWATER_NAMING_FILE"
DEFAULT_PATH = "~/.config/tidewater/naming/naming.toml"
FORMAT_VERSION = 1
PROJECT, PERSONAL = "project", "personal"
SCOPES = (PROJECT, PERSONAL)
MAX_PATTERN = 120
CODE_LEN = 4
CODE_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
CODE_RE = re.compile(r"[a-z0-9]{4}")
FIELD_RE = re.compile(r"{([a-z_]+)}")
# Region words as the short region code puts them: us-east-1 -> use1, ap-southeast-2 -> apse2.
REGION_WORDS = {"north": "n", "south": "s", "east": "e", "west": "w", "central": "c", "northeast": "ne",
                "northwest": "nw", "southeast": "se", "southwest": "sw"}
# Parts that are words people type (made name-safe by the adapter); the rest are used as they are.
TEXT_FIELDS = frozenset({"scope", "project", "owner", "environment", "purpose"})
WHO_FIELDS = frozenset({"scope", "project", "owner"})
FIELD_WORDS = {"scope": "the project, or your short name for Personal", "project": "the project",
               "owner": "the owner", "environment": "the environment", "region": "the region",
               "region_short": "the region", "code": "a random code", "account": "the account",
               "purpose": "a purpose word"}

# Redshift's reserved words (AWS Redshift documentation, "Reserved words"): a schema is never named one.
REDSHIFT_RESERVED = frozenset("""
aes128 aes256 all allowoverwrite analyse analyze and any array as asc authorization az64 backup between binary
blanksasnull both bytedict bzip2 case cast check collate column constraint create credentials cross current_date
current_time current_timestamp current_user current_user_id datetime default deferrable deflate defrag delta
delta32k desc disable distinct do else emptyasnull enable encode encrypt encryption end except explicit false for
foreign freeze from full globaldict256 globaldict64k grant group gzip having identity ignore ilike in initially
inner intersect interval into is isnull join language leading left like limit localtime localtimestamp lun luns
lzo lzop minus mostly16 mostly32 mostly8 natural new not notnull null nulls off offline offset oid old on only
open or order outer overlaps parallel partition percent permissions pivot placing primary raw readratio recover
references rejectlog resort respect restore right select session_user similar snapshot some sysdate system table
tag tdes text255 text32k then timestamp to top trailing true truncatecolumns union unique unnest unpivot user
using verbose wallet when where with without
""".split())


class NamingError(ValueError):
    """A name, a pattern or the naming file that cannot be used. problems: {field: plain words}."""

    def __init__(self, problems: dict[str, str] | str) -> None:
        self.problems = problems if isinstance(problems, dict) else {"name": problems}
        super().__init__("; ".join(self.problems.values()))


def region_short(region: str) -> str:
    """us-east-1 -> use1, eu-west-1 -> euw1, ap-southeast-2 -> apse2, il-central-1 -> ilc1."""
    parts = region.split("-")
    if len(parts) < 3:
        return re.sub(r"[^a-z0-9]", "", region)
    return parts[0] + "".join(REGION_WORDS.get(p, p[:1]) for p in parts[1:-1]) + parts[-1]


def new_code() -> str:
    """4 random letters and digits (the {code} part, which keeps names apart)."""
    return "".join(secrets.choice(CODE_CHARS) for _ in range(CODE_LEN))


def short_name(person: str) -> str:
    """A person's short name from a sign-in or user name: the part before any @ (the adapter makes it
    name-safe)."""
    return str(person or "").split("@", 1)[0].strip()


@dataclass(frozen=True)
class Adapter:
    """One service's way of writing a name from the shared parts, and its own limits."""

    service: str                       # the file's table name, like s3
    label: str                         # plain words, like S3 bucket
    sep: str                           # what joins words: - or _
    min_len: int
    max_len: int
    default_pattern: str
    fields: frozenset[str]             # the {fields} a pattern may use
    needs: tuple[frozenset[str], ...]  # a pattern holds at least one field of each set
    allowed: re.Pattern[str]           # a whole name
    chars: str                         # the allowed characters, in words
    literal: re.Pattern[str]           # text between the fields
    reserved: frozenset[str] = frozenset()
    reserved_prefixes: tuple[str, ...] = ()
    reserved_suffixes: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()     # made-up names under the default pattern
    help: str = ""
    article: str = "a"                 # before the label in a sentence

    @property
    def keeper(self) -> str:
        """Who keeps reserved names: S3, Redshift."""
        return self.label.split()[0]

    def part(self, value: str) -> str:
        """Words as a name part: lowercase, each run of other characters becomes one separator, none at
        either end (Ana Ruiz -> ana-ruiz for S3, ana_ruiz for Redshift). A name-safe part is unchanged."""
        return re.sub(r"[^a-z0-9]+", self.sep, str(value or "").lower()).strip(self.sep)

    def pattern_problem(self, pattern: Any) -> str | None:
        """Plain words for a pattern this service cannot use, else None."""
        if not isinstance(pattern, str) or not pattern.strip():
            return f"give the {self.label} pattern, like {self.default_pattern}"
        if len(pattern) > MAX_PATTERN:
            return f"a pattern is at most {MAX_PATTERN} characters"
        names = set(FIELD_RE.findall(pattern))
        unknown = sorted(names - self.fields)
        if unknown:
            return (f"{self.article} {self.label} pattern may use only "
                    + ", ".join("{" + f + "}" for f in sorted(self.fields)) + f"; not {{{unknown[0]}}}")
        literal = FIELD_RE.sub("", pattern)
        if "{" in literal or "}" in literal:
            return "write each part as {name}, like {scope}"
        for need in self.needs:
            if not names & need:
                return "a pattern needs " + " or ".join("{" + f + "}" for f in sorted(need)) + (
                    ", so it says who it is for" if need & WHO_FIELDS else ", so names stay apart")
        if not self.literal.fullmatch(literal):
            return f"between the parts {self.article} {self.label} pattern may hold only {self.chars}"
        return None

    def render(self, pattern: str, values: Mapping[str, str]) -> str:
        """The name from a pattern and its parts (words made name-safe). NamingError({field: words}) for a
        part the pattern uses and values lack."""
        missing: dict[str, str] = {}
        out: dict[str, str] = {}
        for key in FIELD_RE.findall(pattern):
            raw = str(values.get(key) or "")
            value = self.part(raw) if key in TEXT_FIELDS else raw
            if not value:
                missing[key] = f"the {self.label} name uses {{{key}}}: give {FIELD_WORDS.get(key, key)}"
            out[key] = value
        if missing:
            raise NamingError(missing)
        return FIELD_RE.sub(lambda m: out[m.group(1)], pattern)

    def problem(self, name: str) -> str | None:
        """Why the service would refuse this name (or keeps it for itself), in plain words; else None."""
        size = len(str(name).encode("utf-8"))
        if size > self.max_len:
            over = size - self.max_len
            return (f"the {self.label} name is {measure.count(over, 'character')} over the "
                    f"{self.max_len}-character limit; use a shorter project or short name")
        if size < self.min_len:
            return f"{self.article} {self.label} name is {self.min_len} to {self.max_len} characters"
        if not self.allowed.fullmatch(name):
            return f"{self.article} {self.label} name uses {self.chars}"
        if name in self.reserved:
            return f"{name} is a name {self.keeper} keeps for itself; pick another"
        if name.startswith(self.reserved_prefixes) or name.endswith(self.reserved_suffixes):
            return f"the {self.label} name starts or ends with text {self.keeper} keeps for itself"
        return None

    def check(self, name: str, field: str = "name") -> str:
        """The name, or NamingError({field: words})."""
        words = self.problem(name)
        if words:
            raise NamingError({field: words})
        return name

    def suggest(self, pattern: str | None = None, *, scope: str = PROJECT, project: str = "", person: str = "",
                environment: str = "", region: str = "", code: str = "", **more: str) -> str:
        """A checked name for a new resource: {scope} is the project for Project, the person's short name for
        Personal. A {code} the pattern uses is made up when not given."""
        pattern = pattern or self.default_pattern
        if scope not in SCOPES:
            raise NamingError({"scope": "pick Project or Personal"})
        who = project if scope == PROJECT else short_name(person)
        if not self.part(who):
            raise NamingError({"project": "name the project"} if scope == PROJECT
                              else {"person": "give your short name"})
        values = {"scope": who, "project": project if scope == PROJECT else "", "owner": short_name(person),
                  "environment": environment, "region": region,
                  "region_short": region_short(region) if region else "", "code": code or new_code(), **more}
        return self.check(self.render(pattern, values))

    def describe(self, pattern: str | None = None) -> dict[str, Any]:
        """The adapter as JSON (what the console's Naming page shows)."""
        return {"service": self.service, "label": self.label, "pattern": pattern or self.default_pattern,
                "default": self.default_pattern, "fields": sorted(self.fields), "min": self.min_len,
                "max": self.max_len, "chars": self.chars, "examples": list(self.examples), "help": self.help}


S3 = Adapter(
    service="s3", label="S3 bucket", article="an", sep="-", min_len=3, max_len=63,
    default_pattern="{scope}-{environment}-{region_short}-{code}",
    fields=frozenset({"scope", "project", "owner", "environment", "region", "region_short", "code", "account",
                      "purpose"}),
    needs=(WHO_FIELDS, frozenset({"code", "account"})),
    allowed=re.compile(r"[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]"),
    chars="lowercase letters, digits and single hyphens, starting and ending with a letter or digit",
    literal=re.compile(r"[a-z0-9-]*"),
    reserved_prefixes=("xn--", "sthree-", "amzn-s3-demo-"),
    reserved_suffixes=("-s3alias", "--ol-s3", "--x-s3", ".mrap"),
    examples=("crm-dev-use1-a7f3", "ana-ruiz-dev-use1-k2p9"),
    help="Bucket names are worldwide, so the pattern needs {code} (or {account}) to keep them apart.",
)

REDSHIFT_SCHEMA = Adapter(
    service="redshift_schema", label="Redshift schema", sep="_", min_len=1, max_len=127,
    default_pattern="{scope}_{environment}",
    fields=frozenset({"scope", "project", "owner", "environment", "region_short", "code"}),
    needs=(WHO_FIELDS,),
    allowed=re.compile(r"[a-z][a-z0-9_]*"),
    chars="lowercase letters, digits and underscores, starting with a letter",
    literal=re.compile(r"[a-z0-9_]*"),
    reserved=REDSHIFT_RESERVED | {"information_schema", "public", "catalog_history"},
    reserved_prefixes=("pg_",),
    examples=("crm_dev", "ana_ruiz_dev"),
    help="Schemas sit in one database, so project and environment are enough: no region, no code.",
)

EC2_SERVER = Adapter(
    service="ec2_server", label="EC2 server", article="an", sep="-", min_len=3, max_len=63,
    default_pattern=S3.default_pattern,
    fields=S3.fields,
    needs=(WHO_FIELDS, frozenset({"code"})),
    allowed=re.compile(r"[a-z](?:[a-z0-9]|-(?!-))*[a-z0-9]"),
    chars="lowercase letters, digits and single hyphens, starting with a letter and ending with a letter or digit",
    literal=re.compile(r"[a-z0-9-]*"),
    examples=("crm-dev-use1-a7f3", "ana-ruiz-dev-use1-k2p9"),
    help="AWS lets two servers have the same name, so the pattern needs {code} to keep them apart. "
         "The name also fits as a host name.",
)

ADAPTERS: dict[str, Adapter] = {a.service: a for a in (S3, REDSHIFT_SCHEMA, EC2_SERVER)}


def adapter(service: str) -> Adapter:
    """The adapter for a service, or NamingError naming the ones there are."""
    try:
        return ADAPTERS[service]
    except KeyError:
        raise NamingError({"service": f"no naming adapter for {service}; there are {', '.join(ADAPTERS)}"}) from None


# ------------------------------------------------------------ the shared file

@dataclass(frozen=True)
class NamingRules:
    """The pattern in force for each service and where it came from: "file" (the shared file), "tool"
    (the tool's own setting) or "default" (the adapter's)."""

    patterns: Mapping[str, str] = field(default_factory=dict)
    sources: Mapping[str, str] = field(default_factory=dict)
    path: str = ""

    def pattern(self, service: str) -> str:
        """The pattern for one service."""
        return self.patterns.get(service) or adapter(service).default_pattern

    def source(self, service: str) -> str:
        """Where one service's pattern came from: file, tool or default."""
        return self.sources.get(service, "default")

    def suggest(self, service: str, **parts: str) -> str:
        """A checked name for a new resource of this service (see Adapter.suggest)."""
        return adapter(service).suggest(self.pattern(service), **parts)

    def to_dict(self) -> dict[str, Any]:
        """The rules as JSON: one entry per adapter, with its pattern, where it came from and its limits."""
        return {"path": self.path, "services": [{**a.describe(self.pattern(s)), "source": self.source(s)}
                                                for s, a in ADAPTERS.items()]}


def naming_path(path: str | os.PathLike[str] | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """The naming file: path, else TIDEWATER_NAMING_FILE, else ~/.config/tidewater/naming/naming.toml."""
    return shared_file(path, environ, NAMING_ENV, DEFAULT_PATH, "the naming file", lambda words: NamingError({"naming": words}))


def parse_naming(data: Mapping[str, Any]) -> dict[str, str]:
    """{service: pattern} from the file's tables, each checked by its adapter; NamingError naming the field
    (like redshift_schema.pattern). A table for a service there is no adapter for is another tool's: ignored."""
    version = data.get("version", FORMAT_VERSION)
    if version != FORMAT_VERSION:
        raise NamingError({"version": f"this toolkit reads version {FORMAT_VERSION} naming files, not {shown(version)}"})
    problems: dict[str, str] = {}
    out: dict[str, str] = {}
    for key, table in data.items():
        if key == "version":
            continue
        if key not in ADAPTERS:
            if isinstance(table, Mapping):
                continue
            problems[key] = (f"{shown(key)} is not a service with a naming adapter ({', '.join(ADAPTERS)})"
                             + near(key, ADAPTERS))
            continue
        if not isinstance(table, Mapping):
            problems[key] = f"[{key}] holds one setting, pattern; it is {type_words(table)}, not a table"
            continue
        if extra := sorted(set(table) - {"pattern"}):
            problems[key] = f"[{key}] holds one setting, pattern; {shown(extra[0])} is not one" + near(extra[0], ["pattern"])
            continue
        if "pattern" not in table:
            continue
        words = ADAPTERS[key].pattern_problem(table["pattern"])
        if words:
            problems[f"{key}.pattern"] = words
        else:
            out[key] = table["pattern"].strip()
    if problems:
        raise NamingError(problems)
    return out


def load_naming(path: str | os.PathLike[str] | None = None, *, fallback: Mapping[str, str] | None = None,
                environ: Mapping[str, str] | None = None) -> NamingRules:
    """The rules in force: the shared file's pattern for each service it names, else fallback[service] (the
    tool's own setting), else the adapter's default. A broken file raises NamingError in plain words."""
    p = naming_path(path, environ)
    data: dict[str, Any] | None
    try:
        data = toml_table(p)
    except FileNotFoundError:
        data = None
    except TomlProblem as e:
        raise NamingError({"naming": f"the naming file {shown_path(p)} {e}"}) from None
    from_file: dict[str, str] = {}
    if data is not None:
        try:
            from_file = parse_naming(data)
        except NamingError as e:
            words = "; ".join(f"{k} {v}" if k.endswith(".pattern") else v for k, v in e.problems.items())
            raise NamingError({"naming": f"the naming file {shown_path(p)} needs a fix: {words}"}) from e
    patterns: dict[str, str] = {}
    sources: dict[str, str] = {}
    for service in ADAPTERS:
        if service in from_file:
            patterns[service], sources[service] = from_file[service], "file"
        elif fallback and fallback.get(service):
            patterns[service], sources[service] = fallback[service], "tool"
        else:
            patterns[service], sources[service] = ADAPTERS[service].default_pattern, "default"
    return NamingRules(patterns, sources, str(p) if data is not None else "")


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else _toml_value(key)


def _toml_value(value: Any) -> str:
    """Any value tomllib reads, as TOML on one line."""
    if isinstance(value, str):
        return toml_text(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml_value, value)) + "]"
    if isinstance(value, (datetime.date, datetime.time)):   # a datetime is a date too
        return value.isoformat()
    return repr(value)   # a whole number or a float, inf and nan included


def _keep_unreadable(path: Path) -> None:
    """Before a save goes over a naming file that cannot be read as TOML: the file as it is, kept beside it as
    naming.toml.unreadable (then .unreadable-2 and so on). It may hold patterns of other tools that a person can still
    save by hand. NotSaved, and so no save at all, when it cannot be kept."""
    try:
        toml_table(path)
        return
    except FileNotFoundError:
        return
    except TomlProblem:
        pass
    try:
        held, mode = path.read_bytes(), stat.S_IMODE(path.stat().st_mode)
        for n in itertools.count(1):
            beside = path.with_name(f"{path.name}.unreadable" + (f"-{n}" if n > 1 else ""))
            if not beside.exists():
                files.write_whole(beside, held, mode, "the copy of the unreadable naming file", replace=False)
            # Read back: another program may have taken the name at that moment. The same file is kept only once.
            if beside.is_file() and beside.read_bytes() == held:
                return
    except files.NotSaved:
        raise
    except OSError as e:
        raise files.not_saved(e, path, "the naming file") from e


def _other_tables(path: Path) -> dict[str, Any]:
    """The tables in the file there now for services this toolkit does not know; none when it is not there or
    cannot be read as TOML."""
    try:
        data = toml_table(path)
    except (FileNotFoundError, TomlProblem):
        return {}
    return {k: v for k, v in data.items() if k not in ADAPTERS and isinstance(v, Mapping)}


def naming_text(patterns: Mapping[str, str], others: Mapping[str, Mapping[str, Any]] | None = None) -> str:
    """The file's text for {service: pattern} (services in adapter order), then others: the tables of services
    this toolkit does not know, value for value."""
    out = ["# Naming patterns for every Tidewater tool on this machine (the console's Settings > Naming page",
           "# edits this file). Parts: {scope} (project, or a person's short name), {environment},",
           "# {region_short}, {code}; each service's adapter checks its own limits.",
           f"version = {FORMAT_VERSION}", ""]
    for service in ADAPTERS:
        if patterns.get(service):
            out += [f"[{service}]", f"pattern = {toml_text(patterns[service])}", ""]
    for name, table in (others or {}).items():
        out += [f"[{_toml_key(name)}]", *(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in table.items()), ""]
    return "\n".join(out)


def save_naming(patterns: Mapping[str, str] | NamingRules, path: str | os.PathLike[str] | None = None,
                environ: Mapping[str, str] | None = None) -> Path:
    """Write the naming file: checked first (read back from the text), aside then renamed, readable by the
    tools (nothing secret in it). A table in the file for a service this toolkit does not know stays, value for
    value. A file there that cannot be read as TOML is first kept beside it. Returns its path."""
    items = dict(patterns.patterns) if isinstance(patterns, NamingRules) else dict(patterns)
    p = naming_path(path, environ)
    text = naming_text(items, _other_tables(p))
    parse_naming(tomllib.loads(text))   # never write a file the tools would refuse
    files.make_folder(p.parent, what="the naming file's folder")
    _keep_unreadable(p)
    return files.write_whole(p, text, mode=0o644, what="the naming file")


def problems(service: str, names: Iterable[str]) -> dict[str, str]:
    """{name: words} for each name this service would refuse (a quick check of many)."""
    a = adapter(service)
    return {n: w for n in names if (w := a.problem(n))}
