"""The small web service every tool runs: the console contract's fixed /v1/ endpoints.

The contract (console plug-ins, v1) is JSON over HTTP. A tool answers:

    GET  /v1/health              up or down (open, no person needed)
    GET  /v1/plugin.json         the manifest: what the tool adds to a console (open)
    GET  /v1/openapi.json        this service described in OpenAPI 3.1 (open)
    GET  /v1/status              the Now box line: tone, one plain line, up to four numbers
    GET  /v1/needs?user=         items for the Needs you feed
    POST /v1/needs/<id>/answer   the person's pick: {choice} | {own_words} | {snooze_until}
    GET  /v1/agents              agent rows: status dot, last and next run, one count
    GET  /v1/pages/<key>[/...]   a page as data (summary, list, detail, form; see pages.py)
    GET  /v1/forms/<key>         a form as data
    POST /v1/plan                a request -> the exact list of changes it would make
    POST /v1/apply               make a plan's changes; what was done and the read-back
    PUT  /v1/files/upload/part   one piece of a file as bytes, up to MAX_PIECE (only a tool with file_part)
    POST /v1/files/upload/start, /v1/files/upload/finish, /v1/files/upload/stop and /v1/files/download
                                 the other calls of a files page, as JSON (each only for a tool with its method: FILE_CALLS)
    GET  /v1/user-self-service   what the person asking can use themselves (only for a tool with my_access);
                                 /v1/my-access is its earlier address and answers the same
    GET  /v1/unused              what the tool knows nobody uses, for Costs (only a tool with unused; see unused.py)
    GET  /v1/tags                the tags on the things the tool sees (only a tool with tags_used; see tags_used.py)
    GET  /v1/catalog?after=      its tables or buckets for the Catalog, in parts (only a tool with catalog; see catalog.py)

The tool supplies the answers (an object with the methods of Tool below); this module does the
HTTP, the JSON, the person check and the plain errors, using only the standard library.

Who is calling. A console calls with the header X-Tidewater-Person: a short-lived, signed
statement of the person and their roles, signed (HMAC-SHA256) with the secret in the tool's
token file, which only the console and the tool hold. Without a valid one, every endpoint but
health, plugin.json and openapi.json answers 401. Standing alone in a lab, `open=True` skips
the check, and is refused unless the service listens only on this machine (loopback). A web page open in a browser on
this machine can reach it there too, so open mode refuses what only such a page would send (_refuse_web_pages).

On GET /v1/unused the statement may also bring a key all tools share (unused.LIST_KEY): the service then changes each same_as in
the tool's list with it. The tool is not told the key.

While no page is open the console asks as itself, for its messages ("Tell me"), with a header of another form (sign_alone): it opens
GET /v1/needs and nothing else, names no person and no role, and is taken only by a tool with needs_alone (needs.py).

On GET /v1/user-self-service alone (and its earlier address) the statement also says who the person is in AWS: their sign-in name and the ids of
their groups (read_aws_person). No other call reads those fields or hands them to the tool.

Between plan and apply the console may add its own steps; the tool only ever applies a plan
that comes back sealed exactly as it made it (the plan's checksum).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import stat
import sys
import time
import traceback
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import parse_qs, unquote, urlsplit

from . import catalog, files, needs, strict_json, tags_used, unused, windows_access
from .cli import Refused

CONTRACT = "v1"
PERSON_HEADER = "X-Tidewater-Person"
MAX_BODY = 1_000_000          # bytes; a plan is a few kilobytes
PIECE_PATH = "/v1/files/upload/part"   # the one address whose body is bytes, not JSON
# The other calls of a files page: the address and the tool's method for it (POST, a JSON body up to MAX_BODY).
FILE_CALLS = {"/v1/files/upload/start": "file_start", "/v1/files/upload/finish": "file_finish",
              "/v1/files/upload/stop": "file_stop", "/v1/files/download": "file_download"}
# The one call whose person header also says who the person is in AWS, at its two addresses with the same answer. A console
# asks the first; one from before the new name still asks the second.
SELF_SERVICE_PATH = "/v1/user-self-service"
MY_ACCESS_PATH = "/v1/my-access"
MAX_MY_ACCESS_HEADER = 16_384      # characters of the person header on that call (contract v1, section 5)
MAX_GROUP_CHARS = 256
USERNAME = re.compile(r"[A-Za-z0-9_+=,.@-]{1,128}")   # the names a console sends
UNUSED_PATH = "/v1/unused"    # what nobody uses, for Costs
TAGS_PATH = "/v1/tags"        # the tags on the things a tool sees, for Settings > Tags and for forms
NEEDS_PATH = "/v1/needs"      # the one address the console may read while no page is open
PERSON_FORM = "v1"            # the first word of a person's header; it is part of what is signed
ALONE_FORM = "v1-needs"       # the first word of the console's own, which opens NEEDS_PATH only
ALONE_NAME = "console"        # whom that header names
ALONE_FIELDS = {"sub", "aud", "iat", "exp"}   # all it may say: with a role or anything else in it, it is refused
ALONE_ONLY = "this header may only read what needs somebody: GET /v1/needs"
CATALOG_PATH = "/v1/catalog"  # a tool's tables or buckets, for the Catalog: for the console itself and its admins only
ADMIN_ROLE = "edw_admin"      # the console's usual admin role, for a console too old to send the "team" claim
MAX_PIECE = 8 * 1024 * 1024   # bytes; one piece of a file, held in memory while the tool passes it on
HOST_HEADER = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[^\s:/?#@\[\]]+)(?::[0-9]*)?")   # a name or an address, and perhaps a port
PIECE_SUM_HEADER = "X-Tidewater-Sha256"   # optional: the piece's SHA-256 in base64, compared on arrival
BODY_SECONDS = 30             # a request that stalls longer is dropped, so it cannot hold a thread for good
DRAIN_BYTES = 8_000_000       # how much of a body that is too large is read and thrown away before its 413
DRAIN_SECONDS = 1.0           # how long to wait for the rest of such a body
SHOWN_CHARS = 80              # how much of an address a log line repeats
MAX_PERSON_SECONDS = 300      # a person header lives at most five minutes
CLOCK_SKEW = 30               # seconds of clock difference allowed between console and tool
MIN_TOKEN_CHARS = 32
OPEN_PATHS = ("/v1/health", "/v1/plugin.json", "/v1/openapi.json")
# Contract v1, section 3: every plug-in gets its own menu entry, named by the manifest's top-level
# "section": {"label": ...} (the tool's name when left out); its tabs sit inside it, and a tab's own
# "section" is ignored.
MAX_SECTION_LABEL = 24
PAGE_KINDS = ("summary", "list", "detail", "form", "query")     # what a tab may open; a files page opens from a row, not a tab


def refused_message(problems: dict[str, Any]) -> str:
    """The one line of a refused answer. It says how many things need changing and not what they are: each reason is
    in problems, beside its field, so a form that shows the line and the problems says every reason once. (Before, the
    line was every problem again with its field key in front: "name: enter a name; owner: say who owns it".)"""
    count = sum(1 for v in (problems or {}).values() if str(v).strip())
    if count == 0:
        return "This cannot go ahead yet."
    if count == 1:
        return "This cannot go ahead yet: one thing needs changing first."
    return f"This cannot go ahead yet: {count} things need changing first."


class HttpError(Exception):
    """An answer other than 200: status, a plain message and, for a refused request, the problems."""

    def __init__(self, status: int, message: str, problems: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.problems = problems

    def doc(self) -> dict[str, Any]:
        """Return the error message and any field problems for the response body."""
        d: dict[str, Any] = {"status": "error", "message": self.message}
        if self.problems:
            d["problems"] = self.problems
        return d


class NotFound(HttpError):
    """Signal a missing resource with HTTP 404."""
    def __init__(self, what: str = "nothing here") -> None:
        super().__init__(404, what)


# ------------------------------------------------------------ the person

@dataclass(frozen=True)
class Person:
    """The caller identity and roles passed to tool handlers."""
    id: str
    name: str = ""
    roles: tuple[str, ...] = ()

    def has_any(self, roles: tuple[str, ...] | list[str]) -> bool:
        """True when roles is empty (anyone) or the person holds one of them."""
        return not roles or bool(set(roles) & set(self.roles))

    def to_dict(self) -> dict[str, Any]:
        """Return the identity with roles as a JSON array."""
        return {"id": self.id, "name": self.name, "roles": list(self.roles)}


LOCAL_PERSON = Person("local", "This machine", ())


@dataclass(frozen=True)
class AwsPerson:
    """Who the person is in AWS, for My access only. Compare the name and the group ids whole and exactly.

    username: their sign-in name in IAM Identity Center, None when AWS sent none (then match nothing by name).
    groups: the ids of their groups. groups_complete: False when that may not be every group.
    The values are left out of repr, so one that ends up in a log or an error names no one."""
    username: str | None = field(repr=False)
    groups: tuple[str, ...] = field(repr=False)
    groups_complete: bool


def to_base64url(data: bytes) -> str:
    """Bytes as text for a header: base64 with the letters an address may hold, without the = at the end."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def from_base64url(text: str) -> bytes:
    """The bytes behind such a text, for reading the claims of a header. It checks no signature."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_person(secret: str, person: Person, seconds: int = 120, now: float | None = None,
                audience: str = "", aws: AwsPerson | None = None) -> str:
    """The header value a console sends: v1.<payload>.<signature>. audience: the tool's id. aws: who the person is in
    AWS, which a console sends on GET /v1/my-access only."""
    now = time.time() if now is None else now
    payload = {"sub": person.id, "name": person.name, "roles": list(person.roles),
               "aud": audience, "iat": int(now), "exp": int(now) + min(seconds, MAX_PERSON_SECONDS)}
    if aws is not None:
        payload.update(username=aws.username, groups=list(aws.groups), groups_complete=aws.groups_complete)
    return sign_claims(secret, PERSON_FORM, payload)


def sign_alone(secret: str, audience: str, seconds: int = 120, now: float | None = None) -> str:
    """The header value the console sends while no page is open: v1-needs.<payload>.<signature>, with the same secret and signing
    as a person's. It opens GET /v1/needs and nothing else. audience: the tool's id."""
    now = time.time() if now is None else now
    return sign_claims(secret, ALONE_FORM, {"sub": ALONE_NAME, "aud": audience, "iat": int(now), "exp": int(now) + min(seconds, MAX_PERSON_SECONDS)})


def sign_claims(secret: str, form: str, payload: dict[str, Any]) -> str:
    """A signed header with any claims, form.<claims>.<signature>. sign_person and sign_alone write the usual ones."""
    body = to_base64url(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    sig = to_base64url(hmac.new(secret.encode(), f"{form}.{body}".encode(), hashlib.sha256).digest())
    return f"{form}.{body}.{sig}"


# The names these three had before they were public. The console and some tools still use them; they go once all have moved over.
_b64, _unb64, _sign = to_base64url, from_base64url, sign_claims


def check_alone(secret: str, value: str, now: float | None = None, audience: str = "") -> None:
    """HttpError(401) unless this is the console's own header for this very tool, saying nothing but that."""
    payload = _read_header(secret, value, now, audience, ALONE_FORM)[1]
    if set(payload) != ALONE_FIELDS or payload["sub"] != ALONE_NAME:
        raise HttpError(401, "the console's own header says more or less than it may")
    if not audience or payload["aud"] != audience:
        raise HttpError(401, "the console's own header is for another tool")


def read_person(secret: str, value: str, now: float | None = None, audience: str = "") -> Person:
    """The person a header names, or HttpError(401) with a plain reason (never the secret). The fields for My access
    are left out: only read_aws_person gives them."""
    return _read_header(secret, value, now, audience)[0]


OTHER_TOOL = "the person header is not for this tool; open it from the console again"


def claims_for(headers: dict[str, str], tool_id: str) -> dict[str, Any]:
    """All the console signed, from a header whose signature the service has checked already (Service.person). HttpError(401) when it
    does not name this very tool: the service itself lets one pass that names none."""
    claims = json.loads(from_base64url(_person_header(headers).split(".")[1]))
    if tool_id and claims.get("aud") != tool_id:
        raise HttpError(401, OTHER_TOOL)
    return claims


def read_aws_person(secret: str, value: str, now: float | None = None, audience: str = "") -> AwsPerson:
    """Who the person is in AWS, from the same signed header. It is checked as for any call first (HttpError 401); then
    a field that is missing or not in the contract's form is HttpError(403). No reason repeats a value."""
    payload = _read_header(secret, value, now, audience)[1]
    if len(value) > MAX_MY_ACCESS_HEADER:
        raise HttpError(403, "the person header is too long")
    if not {"username", "groups", "groups_complete"} <= payload.keys():
        raise HttpError(403, "the console did not say who this person is in AWS; a newer console may be needed")
    username, groups, complete = payload["username"], payload["groups"], payload["groups_complete"]
    if username is not None and not (isinstance(username, str) and USERNAME.fullmatch(username)):
        raise HttpError(403, "the person's AWS sign-in name is not in the form this tool takes")
    if not isinstance(groups, list) or not all(
            isinstance(g, str) and 0 < len(g) <= MAX_GROUP_CHARS and g.isprintable() for g in groups):
        raise HttpError(403, "the person's AWS groups are not in the form this tool takes")
    if not isinstance(complete, bool):
        raise HttpError(403, "the console did not say whether the person's AWS groups are complete")
    return AwsPerson(username, tuple(groups), complete)


def _read_header(secret: str, value: str, now: float | None, audience: str, form: str = PERSON_FORM) -> tuple[Person, dict[str, Any]]:
    """The person and the whole payload of a header of this form whose signature, times and audience are right."""
    now = time.time() if now is None else now
    parts = (value or "").split(".")
    if len(parts) != 3 or parts[0] != form:
        raise HttpError(401, "the person header is missing or not in the v1 form")
    if not value.isascii():  # compare_digest takes no other text
        raise HttpError(401, "the person header is malformed")
    expected = to_base64url(hmac.new(secret.encode(), f"{form}.{parts[1]}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, parts[2]):
        raise HttpError(401, "the person header's signature does not match")
    try:
        payload = json.loads(from_base64url(parts[1]))
        sub, iat, exp = str(payload["sub"]), int(payload["iat"]), int(payload["exp"])
        roles = tuple(str(r) for r in payload.get("roles", []))
    except (ValueError, KeyError, TypeError, OverflowError) as e:   # the last: a time without end
        raise HttpError(401, "the person header is malformed") from e
    if not sub:
        raise HttpError(401, "the person header names no one")
    if exp - iat > MAX_PERSON_SECONDS:
        raise HttpError(401, "the person header's times are not plausible")
    if iat > now + CLOCK_SKEW:
        raise HttpError(401, "the person header's times are not plausible: it is from later than this machine's clock; "
                             "check that the console's clock and this one agree")
    if now > exp + CLOCK_SKEW:
        raise HttpError(401, "the person header has expired; if this keeps happening, check that the console's clock "
                             "and this one agree")
    if audience and payload.get("aud") not in ("", audience):
        raise HttpError(401, "the person header is for another tool")
    return Person(sub, str(payload.get("name", "")), roles), payload


# ------------------------------------------------------------ the token file

WINDOWS = os.name == "nt"


def _check_owner_only(p: Path, mode: int) -> None:
    """ValueError when anyone but its owner may read the token file. Linux and macOS say so in the file's mode. On
    Windows every mode reads as open to all, so its access list is asked instead; no answer is a refusal too."""
    if not WINDOWS:
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ValueError(f"the token file {p} can be read by others; make it readable by its owner only (chmod 600)")
        return
    try:
        sddl, me = windows_access.read(p)
    except OSError as e:
        raise ValueError(f"Windows did not say who can read the token file {p} ({e}), so it is not used") from e
    if not windows_access.only_owner(sddl, me):
        raise ValueError(f"the token file {p} can be read by others; make it readable by its owner only "
                         f'(icacls "{p}" /inheritance:r /grant:r "*{me}:F")')


def read_token(path: str | os.PathLike[str]) -> str:
    """The shared secret. The file must be readable by its owner only, and long enough."""
    p = Path(path).expanduser()
    try:
        mode = p.stat().st_mode
    except FileNotFoundError as e:
        raise ValueError(f"no token file at {p}") from e
    _check_owner_only(p, mode)
    token = p.read_text(encoding="utf-8").strip()
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError(f"the token in {p} is too short (at least {MIN_TOKEN_CHARS} characters)")
    return token


def make_token_file(path: str | os.PathLike[str]) -> Path:
    """Write a new random token, readable by its owner only, whole or not at all. An existing file is
    kept as it is (running it again changes nothing), also when another setup makes it at the same moment."""
    p = Path(path).expanduser()
    if p.exists():
        return p
    files.make_folder(p.parent, 0o700, "the token file's folder")
    return files.write_whole(p, secrets.token_urlsafe(32) + "\n", mode=0o600, what="the token file", replace=False)


def is_loopback(host: str) -> bool:
    """Recognize localhost and literal loopback addresses without a DNS lookup."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ------------------------------------------------------------ the tool's side

class Tool(Protocol):
    """What a tool supplies. Each method returns a JSON-ready dict (or list for needs and agents), and may
    raise HttpError, NotFound or the kit's Refused (answered 422 with the problems). A tool with a files page
    has a few methods more (FilesTool)."""

    def manifest(self) -> dict[str, Any]:
        """Describe the plug-in and its console entry points."""
        ...

    def status(self) -> dict[str, Any]:
        """Return the current status for the Now box."""
        ...

    def needs(self, person: Person, user: str) -> list[dict[str, Any]]:
        """List items awaiting an answer for the requested user."""
        ...

    def answer(self, need_id: str, body: dict[str, Any], person: Person) -> dict[str, Any]:
        """Handle the caller’s answer to one pending item."""
        ...

    def agents(self) -> list[dict[str, Any]]:
        """List agent rows with their current state."""
        ...

    def page(self, key: str, query: dict[str, str], person: Person) -> dict[str, Any]:
        """Build the requested page for the caller and query."""
        ...

    def form(self, key: str, query: dict[str, str], person: Person) -> dict[str, Any]:
        """Build the requested form for the caller and query."""
        ...

    def plan(self, body: dict[str, Any], person: Person) -> dict[str, Any]:
        """Preview the requested operation for the caller."""
        ...

    def apply(self, body: dict[str, Any], person: Person) -> dict[str, Any]:
        """Process the caller’s apply request and return its outcome."""
        ...


class FilesTool(Tool, Protocol):
    """A tool with a files page (pages.files). Each method here is optional: without it, its address answers 404, and
    without page_with_headers the service calls page.

    headers, in every method: the request's own, names in lower case, without the person header. They can carry the
    person's sign-in: use it for this call only and never log or keep it."""

    def page_with_headers(self, key: str, query: dict[str, str], person: Person,
                          headers: dict[str, str]) -> dict[str, Any]:
        """Called instead of page, for every page. x-tidewater-draws says which kinds the console draws beyond the
        first four: send the kind files only when it names it."""
        ...

    def file_start(self, body: dict[str, Any], person: Person, headers: dict[str, str]) -> dict[str, Any]:
        """Begin an upload and say how to send its pieces, or that a file of that name is there."""
        ...

    def file_finish(self, body: dict[str, Any], person: Person, headers: dict[str, str]) -> dict[str, Any]:
        """Join the pieces into the file."""
        ...

    def file_stop(self, body: dict[str, Any], person: Person, headers: dict[str, str]) -> dict[str, Any]:
        """Drop an upload and clear the pieces already sent."""
        ...

    def file_download(self, body: dict[str, Any], person: Person, headers: dict[str, str]) -> dict[str, Any]:
        """Answer a short-lived link to one file."""
        ...

    def file_part(self, query: dict[str, str], body: bytes, person: Person, headers: dict[str, str]) -> dict[str, Any]:
        """Pass on one piece of a file: 1 to MAX_PIECE bytes; the checksum header, when sent, has been compared."""
        ...


class MyAccessTool(Tool, Protocol):
    """A tool that feeds the console's My access page. Its manifest says "my_access": True, and it has this method;
    without the method the address answers 404."""

    def my_access(self, who: AwsPerson) -> dict[str, Any]:
        """What this person can use, as the contract has it (state, rows and the rest). who is the only source of who
        is asking. Name nothing they cannot use: not in a row, a count, an error or the log. Keep no answer where
        another person's call could get it."""
        ...


class UnusedTool(Tool, Protocol):
    """A tool that knows what nobody uses. Without the method, its address answers 404."""

    def unused(self, person: Person) -> dict[str, Any]:
        """The list of unused.check, from what the tool has kept. Never ask AWS here: a tool that kept nothing yet says
        the state never. The list is for the console to pass on, so it holds everything, whoever person is; refuse with
        HttpError a person who may not have it."""
        ...


class TagsTool(Tool, Protocol):
    """A tool that knows the tags on the things it sees. Without the method, its address answers 404."""

    def tags_used(self, person: Person) -> dict[str, Any]:
        """tags_used.answer(...), from what the tool has kept or reads for its own list anyway. Only the things this person
        may see in the tool; refuse with HttpError a person who may not see any."""
        ...


class NeedsAloneTool(Tool, Protocol):
    """A tool the console may ask while no page is open. Its manifest has needs_you (needs.py). Without the method the console's own
    header is refused like any unknown one."""

    def needs_alone(self) -> dict[str, Any]:
        """needs.answer(...): what an admin of the tool has under Needs you now, and whether giving this answer called AWS. No person
        is asking, so no error may say what only an admin is told, such as a file's place."""
        ...


class CatalogTool(Tool, Protocol):
    """A tool with tables or buckets for the Catalog. Without the method, its address answers 404."""

    def catalog(self, person: Person, after: str | None) -> dict[str, Any]:
        """One part of the list, as catalog.check has it, from what the tool has kept. Never ask AWS here: a tool that
        kept nothing yet says the state never. after: None for the first part, else the next of the part before; it comes
        from outside, so check it. Raise HttpError(409) when the tool read again since that part: the console starts over.
        Only the console itself and its admins get here, so a part holds everything, whoever person is."""
        ...


def check_manifest(m: dict[str, Any]) -> list[str]:
    """What is wrong with a manifest, in plain words (empty when it follows contract v1)."""
    out: list[str] = []
    if m.get("contract") != CONTRACT:
        out.append(f"contract must be {CONTRACT!r}")
    for key in ("id", "name", "version"):
        if not isinstance(m.get(key), str) or not m.get(key):
            out.append(f"{key} is missing")
    if "menu" in m or "menu_entries" in m or "sections" in m:
        out.append("a plug-in has one menu entry, set by section; never menu, menu_entries or sections")
    if "needs_you" in m:
        out += needs.manifest_problems(m["needs_you"])
    if "my_access" in m and not isinstance(m["my_access"], bool):
        out.append("my_access must be true or false")
    if "section" in m:
        sec = m["section"]
        label = sec.get("label") if isinstance(sec, dict) else None
        if not isinstance(label, str) or not label.strip() or len(label) > MAX_SECTION_LABEL:
            out.append(f"section must be {{\"label\": ...}} with a label of 1 to {MAX_SECTION_LABEL} characters")
    for tab in m.get("tabs", []):
        page = tab.get("page") or {}
        if page.get("kind") not in PAGE_KINDS or not str(page.get("source", "")).startswith("/v1/pages/"):
            out.append(f"tab {tab.get('key')!r}: page needs a kind ({', '.join(PAGE_KINDS)}) and a /v1/pages/ source")
    for rt in m.get("request_types", []):
        if not str(rt.get("form", "")).startswith("/v1/forms/"):
            out.append(f"request type {rt.get('key')!r}: form must be a /v1/forms/ address")
    # Home's lead card: home is an object naming one of the tool's own summary
    # tabs. The console refuses the whole tool, menu entry included, for an address like "/v1/home".
    if "home" in m:
        home = m["home"]
        summaries = {t.get("key") for t in m.get("tabs", []) if isinstance(t, dict)
                     and (t.get("page") or {}).get("kind") == "summary"}
        if not isinstance(home, dict):
            out.append("home must be an object naming one of this tool's summary tabs, like {\"lead\": \"<id>-overview\"}"
                       "; an address or other value is refused by the console")
        elif "lead" in home and (not isinstance(home["lead"], str) or home["lead"] not in summaries):
            out.append("home lead must name one of this tool's summary tabs")
    return out


@dataclass
class Service:
    """The tool behind the contract. secret: the token (None only with open=True)."""

    tool: Any
    secret: str | None = None
    open: bool = False
    tool_id: str = ""
    openapi_doc: dict[str, Any] = field(default_factory=dict)
    clock: Callable[[], float] = time.time
    listens_on: str = ""        # the address it was told to listen on; make_server sets it, and so does a tool's own server

    def __post_init__(self) -> None:
        if not self.open and not self.secret:
            raise ValueError("the service needs the console's token, or open=True on this machine only")

    def person(self, headers: dict[str, str]) -> Person:
        """Return the local caller in open mode or verify the signed person header."""
        if self.open:
            return LOCAL_PERSON
        return read_person(self.secret or "", _person_header(headers), self.clock(), self.tool_id)

    def _refuse_web_pages(self, method: str, headers: dict[str, str]) -> None:
        """Open mode asks for no token, so the browser's own headers are what tells a web page from a person's program.

        Host: a page can point its own name at this machine and then read the answers (DNS rebinding); the browser still
        sends that name. Origin: a browser adds it to what a page of another site sends. Content-Type: a form or a
        script can send any other type without asking first. A request with neither Host nor Origin is no browser's."""
        low = _for_tool(headers)
        host, origin = low.get("host"), low.get("origin")
        if host is None and origin is None:
            return
        if host is not None and not self._is_own_address(host):
            raise HttpError(403, "without a token this service answers only at its own address on this computer")
        if origin is not None and (host is None or origin.lower() not in (f"http://{host.lower()}", f"https://{host.lower()}")):
            raise HttpError(403, "without a token this service takes nothing from a web page of another site")
        if method == "POST" and low.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise HttpError(415, "send the body as JSON, with Content-Type: application/json")

    def _is_own_address(self, host: str) -> bool:
        """Whether a Host header names this machine or the address the service was told to listen on. The port may be
        another one: a tunnel or a container has its own."""
        found = HOST_HEADER.fullmatch(host.strip())
        name = found[1].strip("[]").lower() if found else ""
        return bool(name) and (is_loopback(name) or name == self.listens_on.strip("[]").lower())

    def _my_access(self, method: str, headers: dict[str, str]) -> Any:
        """The one call for someone without a role too: it checks the header itself and does not ask self.person, which
        a tool may override to refuse them everywhere else."""
        if self.open:  # no console, so no one said who this is in AWS
            raise HttpError(403, "My access needs a console that says who the person is in AWS")
        who = read_aws_person(self.secret or "", _person_header(headers), self.clock(), self.tool_id)
        _only("GET", method)
        return self.tool.my_access(who)

    def _is_alone(self, headers: dict[str, str]) -> bool:
        """Whether this is the console's own header, at a tool that knows it. Else the person check refuses it, as an unknown form."""
        return (not self.open and _person_header(headers).partition(".")[0] == ALONE_FORM
                and callable(getattr(self.tool, "needs_alone", None)))

    def _needs_alone(self, method: str, target: str, headers: dict[str, str]) -> Any:
        """The one thing that header opens. The address is compared whole, so no other spelling of one gets through."""
        check_alone(self.secret or "", _person_header(headers), self.clock(), self.tool_id)
        if method != "GET" or target != NEEDS_PATH:
            raise HttpError(403, ALONE_ONLY)
        try:
            return needs.check(self.tool.needs_alone())
        except needs.NeedsError as e:  # the tool's own mistake: never passed on half right
            raise HttpError(500, f"this tool's list of what needs somebody is not right: {e}") from e

    def _admins_only(self, headers: dict[str, str]) -> None:
        """The console itself or its owner and admins, by the "team" claim it signs; this machine in open mode."""
        if self.open:
            return
        person, claims = _read_header(self.secret or "", _person_header(headers), self.clock(), self.tool_id)
        if not (claims["team"] is True if "team" in claims else ADMIN_ROLE in person.roles):
            raise HttpError(403, "only the console itself and its admins may have this list")

    def _list_key(self, headers: dict[str, str]) -> str | None:
        """The key the console brings for the lists of what is not in use; None when it brings none, and in open mode. HttpError(400)
        for a damaged one."""
        if self.open:
            return None
        claims = _read_header(self.secret or "", _person_header(headers), self.clock(), self.tool_id)[1]
        try:
            return unused.read_key(claims)
        except unused.UnusedError as e:
            raise HttpError(400, str(e)) from None

    def _catalog(self, query: dict[str, str], person: Person) -> Any:
        after = query.get("after")
        if after is not None and len(after) > catalog.MAX_NEXT:
            raise HttpError(400, "after is too long; send the next of the part before")
        try:
            part = catalog.check(self.tool.catalog(person, after))
            if after is not None and part["next"] == after:  # the console would ask for it for ever
                raise catalog.CatalogError("next is the same as in the part before")
        except catalog.CatalogError as e:  # the tool's own mistake: never passed on half right
            raise HttpError(500, f"this tool's list for the Catalog is not right: {e}") from e
        return part

    def body_limit(self, method: str, target: str) -> int:
        """The largest body, in bytes, this request may have: MAX_PIECE for a piece of a file, MAX_BODY for the rest."""
        piece = method.upper() == "PUT" and target.partition("?")[0].rstrip("/") == PIECE_PATH
        return MAX_PIECE if piece and callable(getattr(self.tool, "file_part", None)) else MAX_BODY

    def _file_part(self, query: dict[str, str], headers: dict[str, str], body: bytes, person: Person) -> Any:
        if not body:
            raise HttpError(400, "this piece of the file is empty; send its bytes with a Content-Length")
        if len(body) > MAX_PIECE:
            raise HttpError(413, "the body is too large")
        low = _for_tool(headers)
        sent = low.get(PIECE_SUM_HEADER.lower(), "").strip()
        if sent and sent != base64.b64encode(hashlib.sha256(body).digest()).decode():
            raise HttpError(400, "this piece of the file did not arrive as it was sent; send it again")
        return self.tool.file_part(query, body, person, low)

    def handle(self, method: str, target: str, headers: dict[str, str] | None = None,
               body: bytes = b"") -> tuple[int, Any]:
        """One request -> (HTTP status, JSON document). No sockets: the HTTP server and the tests
        both come through here."""
        headers = headers or {}
        try:
            if self.open:                   # here, so that a tool with an HTTP server of its own has it too
                self._refuse_web_pages(method.upper(), headers)
            if self._is_alone(headers):     # here, before a tool's own _route: no address of a tool can be reached with it
                return 200, self._needs_alone(method, target, headers)
            return 200, self._route(method.upper(), target, headers, body)
        except HttpError as e:
            return e.status, e.doc()
        except Refused as e:
            return 422, {"status": "refused", "message": refused_message(e.problems), "problems": e.problems}
        except Exception as e:  # never send a stack trace or an error's details
            from .aws import aws_trouble, for_page, sign_in_trouble
            words = for_page(sign_in_trouble(e))  # an expired or missing AWS sign-in, no network: say so plainly
            if words:
                return 500, {"status": "error", "error": "aws-sign-in", "message": words}
            words = for_page(aws_trouble(e))  # a missing permission, AWS too slow or busy: plain words, try later
            if words:
                return 503, {"status": "error", "error": "aws-trouble", "message": words}
            return 500, {"status": "error", "message": f"the tool failed ({type(e).__name__})"}

    def _route(self, method: str, target: str, headers: dict[str, str], body: bytes) -> Any:
        try:
            url = urlsplit(target)
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        except ValueError as e:  # an address that cannot be taken apart, like http://[
            raise HttpError(400, "the address could not be read") from e
        path = url.path.rstrip("/") or "/"
        if path == "/v1/health":
            return _only("GET", method) or {"status": "up", "contract": CONTRACT}
        if path == "/v1/plugin.json":
            return _only("GET", method) or self.tool.manifest()
        if path == "/v1/openapi.json":
            return _only("GET", method) or self.openapi_doc
        if not path.startswith("/v1/"):
            raise NotFound()
        if path in (SELF_SERVICE_PATH, MY_ACCESS_PATH) and callable(getattr(self.tool, "my_access", None)):
            return self._my_access(method, headers)
        person = self.person(headers)
        parts = [unquote(p) for p in path[len("/v1/"):].split("/")]
        head = parts[0]
        if head == "status" and len(parts) == 1:
            return _only("GET", method) or self.tool.status()
        if head == "needs" and len(parts) == 1:
            return _only("GET", method) or {"items": self.tool.needs(person, query.get("user", person.id))}
        if head == "needs" and len(parts) == 3 and parts[2] == "answer":
            _only("POST", method)
            return self.tool.answer(parts[1], _json(body), person)
        if head == "agents" and len(parts) == 1:
            return _only("GET", method) or {"agents": self.tool.agents()}
        if head == "pages" and len(parts) >= 2:
            _only("GET", method)
            key = "/".join(parts[1:])
            if callable(getattr(self.tool, "page_with_headers", None)):
                return self.tool.page_with_headers(key, query, person, _for_tool(headers))
            return self.tool.page(key, query, person)
        if head == "forms" and len(parts) == 2:
            return _only("GET", method) or self.tool.form(parts[1], query, person)
        if head == "plan" and len(parts) == 1:
            _only("POST", method)
            return self.tool.plan(_json(body), person)
        if head == "apply" and len(parts) == 1:
            _only("POST", method)
            return self.tool.apply(_json(body), person)
        if path == PIECE_PATH and callable(getattr(self.tool, "file_part", None)):
            _only("PUT", method)
            return self._file_part(query, headers, body, person)
        if path == UNUSED_PATH and callable(getattr(self.tool, "unused", None)):
            _only("GET", method)
            key = self._list_key(headers)
            try:
                doc = unused.check(self.tool.unused(person))
                return unused.with_key(doc, key) if key else doc
            except unused.UnusedError as e:  # the tool's own mistake: never passed on half right
                raise HttpError(500, f"this tool's list of what is not in use is not right: {e}") from e
        if path == TAGS_PATH and callable(getattr(self.tool, "tags_used", None)):
            _only("GET", method)
            try:
                return tags_used.check(self.tool.tags_used(person))
            except tags_used.TagsUsedError as e:  # the tool's own mistake: never passed on half right
                raise HttpError(500, f"this tool's list of tags is not right: {e}") from e
        if path == CATALOG_PATH and callable(getattr(self.tool, "catalog", None)):
            _only("GET", method)
            self._admins_only(headers)
            return self._catalog(query, person)
        call = getattr(self.tool, FILE_CALLS[path], None) if path in FILE_CALLS else None
        if callable(call):
            _only("POST", method)
            return call(_json(body), person, _for_tool(headers))
        raise NotFound()


def _person_header(headers: dict[str, str]) -> str:
    return next((v for k, v in headers.items() if k.lower() == PERSON_HEADER.lower()), "")


def _for_tool(headers: dict[str, str]) -> dict[str, str]:
    """The request's headers as a tool gets them: names in lower case, without the person header."""
    return {k.lower(): v for k, v in headers.items() if k.lower() != PERSON_HEADER.lower()}


def _only(allowed: str, method: str) -> None:
    if method != allowed:
        raise HttpError(405, f"use {allowed}")


def json_body(body: bytes, **how: Any) -> dict[str, Any]:
    """A request's body as a JSON object, or HttpError(400) in plain words. how: the options of strict_json.read_object, for a
    tool that reads a body itself."""
    try:
        return strict_json.read_object(body, **how)
    except strict_json.JsonRefused as e:
        raise HttpError(400, str(e)) from e


def _json(body: bytes) -> dict[str, Any]:
    """The body of the fixed addresses. Odd numbers and depth are left to the tool, as they always were: a plan is checked
    for both when it is applied (plan.check_plain)."""
    return json_body(body, numbers=False, deepest=None)


# ------------------------------------------------------------ HTTP

# What the web server says of a request that never reaches the tool. A tool can bring its own sentences (Door.words).
DOOR_WORDS = {
    "chunks": "send the body whole, with a Content-Length header, not in chunks",
    "two-lengths": "the Content-Length header is sent more than once, with different values",
    "length": "the Content-Length header is not a whole number",
    "too-large": "the body is too large",
    "short": "the body ended before its Content-Length; send it whole",
    "slow": "the request took too long to arrive; send it again",
    "stopping": "this service is stopping, so nothing was changed; try again in a minute",
    "address": "the address is too long",
    "headers": "the headers are too large or too many",
    "method": "this method is not supported",
    "version": "this version of HTTP is not supported",
    "unreadable": "the request could not be read",
    "answer": "the tool failed ({error})",        # what the tool gave cannot be sent as JSON
}
# What Python's own server refuses before a request reaches the service.
_REFUSED_EARLY = {414: "address", 431: "headers", 501: "method", 505: "version"}
CHANGING = ("POST", "PUT", "PATCH")      # the methods Door.changes counts


class Changes(Protocol):
    """Counts the changes under way, so that a service that is told to stop can let them finish first. The tool brings it."""

    def begin(self) -> bool:
        """One more is under way; False when the service is stopping and takes none."""
        ...

    def end(self) -> None:
        """One that begin() counted is over."""
        ...


def _length(text: str | None, limit: int = MAX_BODY, words: Mapping[str, str] = DOOR_WORDS) -> int:
    """The body's length from its header: digits only, 0 when there is none. One with too many digits is limit + 1."""
    text = (text or "").strip()
    if not text:
        return 0
    if not (text.isascii() and text.isdigit()):  # int() would also take a sign, 1_0 and other scripts' digits
        raise HttpError(400, words["length"])
    digits = text.lstrip("0") or "0"
    return int(digits) if len(digits) <= len(str(limit)) else limit + 1


def _one_length(values: list[str] | None, limit: int = MAX_BODY, words: Mapping[str, str] = DOOR_WORDS) -> int:
    """The body's length from every Content-Length header of a request. Sent twice with one value is one length; two
    different values are refused, as the body's end would depend on which one is believed."""
    seen = {(v or "").strip() for v in values or []}
    if len(seen) > 1:
        raise HttpError(400, words["two-lengths"])
    return _length(seen.pop() if seen else None, limit, words)


def _log_line(command: str | None, path: str, rest: Any = "") -> None:
    """One plain line for the log: the method, the address without its query, the status. At most SHOWN_CHARS of the
    address, and a ? for every character that is not printable ASCII, so a request cannot write into the log."""
    path = path.partition("?")[0]
    if len(path) > SHOWN_CHARS:
        path = path[:SHOWN_CHARS] + "..."
    words = f"{command or '-'} {path} {rest}"
    try:
        # The line end in the same write: print sends it apart, and two callers' lines could run together.
        print("".join(c if " " <= c <= "~" else "?" for c in words) + "\n", end="", flush=True)
    except OSError:  # a full disk under the log: the answer matters more than its line
        pass


@dataclass(frozen=True)
class Door:
    """How the web server treats its callers. As it stands it is what every tool has; each field is a choice of one tool.

    changes: counts each request that may change something (CHANGING) from when its body is here until its answer is sent;
        one that comes while the service is stopping is refused (503) and never reaches the tool.
    answer_slow: tell a caller whose body stalls so (408); otherwise the connection is only closed.
    waiting: how many callers the system keeps waiting while a thread is started for each. With Python's 5, the sixth of
        several pages opened at once tries again a second later.
    methods: what the service itself answers; any other method is refused before it (501).
    always_status: answer a request that names no HTTP version with a status line too; otherwise it gets the bare body.
    utf8_address: read an address that was sent as raw UTF-8 as such; otherwise as Latin-1, as Python does.
    strict_answer: an answer with NaN or Infinity, which is not JSON, is a failure of the tool (500).
    show_errors: write the trace of a broken call to the log; otherwise one line that says no more than that it failed.
    log: writes a line for the log, given the method, the address and what happened. words: own sentences for DOOR_WORDS."""

    changes: Changes | None = None
    answer_slow: bool = False
    waiting: int = ThreadingHTTPServer.request_queue_size
    methods: tuple[str, ...] = ("GET", "POST", "PUT", "DELETE", "PATCH")
    always_status: bool = False
    utf8_address: bool = False
    strict_answer: bool = False
    show_errors: bool = True
    log: Callable[[str | None, str, Any], None] = _log_line
    words: Mapping[str, str] = field(default_factory=dict)


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:
        """Python's server would print who called and the whole trace."""
        print("HTTP request failed", flush=True)


class _Server(ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:
        """What Python's server says of a call that broke off, in one write: it writes it in pieces, and another
        caller's lines could land between them."""
        rule = "-" * 40
        text = (f"{rule}\nException occurred during processing of request from {client_address}\n"
                f"{traceback.format_exc()}{rule}\n")
        try:
            print(text, end="", file=sys.stderr, flush=True)
        except OSError:  # a full disk under the log, as in _log_line
            pass


def make_server(service: Service, host: str, port: int, door: Door = Door()) -> ThreadingHTTPServer:
    """An HTTP server for the service (call serve_forever on it). Open mode only on loopback. door: a tool's own choices.

    A broken request gets the same kind of answer as any other: a status and one plain line, in JSON. That holds for
    what Python's server refuses by itself (a broken request line, an address or headers too long, another method,
    another version of HTTP), for a body sent in chunks (411: it has no length to check), for two different lengths
    (400), for a body that ends too soon (400) and for a body over its limit (413; MAX_BODY, or MAX_PIECE for a piece of a file). Such a body, and a large
    piece from someone without a valid person header (401), is read and thrown away up to DRAIN_BYTES (a little more
    than a piece on the piece's address), so that the caller is not cut off while still sending. A request that stalls
    for BODY_SECONDS is dropped (or answered 408: Door.answer_slow)."""
    if service.open and not is_loopback(host):
        raise ValueError("open mode (no token) listens on this machine only: use 127.0.0.1")
    service.listens_on = host
    words = {**DOOR_WORDS, **door.words}

    class Handler(BaseHTTPRequestHandler):
        server_version = "tidewater-toolkit"
        sys_version = ""
        timeout = BODY_SECONDS  # read when the server is made
        if door.always_status:
            default_request_version = "HTTP/1.0"

        def _run(self) -> None:
            counted = False
            try:
                body = self._body()
                if body is None:        # answered already, or no one is left to answer
                    return
                if door.changes is not None and self.command in CHANGING:
                    counted = door.changes.begin()
                    if not counted:
                        return self._refuse(503, "stopping")
                self._answer(*service.handle(self.command, self._target(), dict(self.headers.items()), body))
            finally:
                if counted:             # after the answer is sent: a stopping service ends once nothing is left
                    door.changes.end()

        def _target(self) -> str:
            if door.utf8_address:
                try:
                    return self.path.encode("latin-1").decode("utf-8")
                except UnicodeError:
                    pass
            return self.path

        def _refuse(self, status: int, why: str) -> None:
            self._answer(status, HttpError(status, words[why]).doc(), close=True)

        def _body(self) -> bytes | None:
            """The request's body; None when it could not be taken, and that is answered."""
            try:
                if self.headers.get("Transfer-Encoding"):
                    raise HttpError(411, words["chunks"])
                every = getattr(self.headers, "get_all", None)  # a request with no HTTP version has no headers
                limit = service.body_limit(self.command, self.path)
                length = _one_length(every("Content-Length") if every else None, limit, words)
                if length > limit:
                    self._throw_away(length, limit)
                    raise HttpError(413, words["too-large"])
                if length > MAX_BODY:  # a large piece is kept only for someone the console signed
                    try:
                        service.person(dict(self.headers.items()))
                    except HttpError:
                        self._throw_away(length, limit)
                        raise
            except HttpError as e:  # answered without the body; what is left of it is not a next request
                return self._answer(e.status, e.doc(), close=True)
            try:
                body = self.rfile.read(length) if length else b""
            except (TimeoutError, ConnectionError) as e:
                if door.answer_slow and isinstance(e, TimeoutError):    # stalled, and perhaps still there
                    return self._refuse(408, "slow")
                self.close_connection = True                            # the caller left: no one to answer
                return door.log(self.command, self.path, "the body did not arrive")
            if len(body) < length:  # half a request is never passed on, also when that half reads as a whole one
                return self._refuse(400, "short")
            return body

        def _throw_away(self, length: int, limit: int) -> None:
            left = min(length, max(DRAIN_BYTES, limit + MAX_BODY))  # a whole piece, and a little more, fits
            try:
                self.connection.settimeout(min(DRAIN_SECONDS, BODY_SECONDS))
                while left > 0 and (piece := self.rfile.read1(min(left, 65536))):
                    left -= len(piece)
            except (TimeoutError, ConnectionError):  # no more is coming: answer now
                pass

        def _answer(self, status: int, doc: Any, close: bool = False) -> None:
            try:
                data = json.dumps(doc, indent=2, allow_nan=not door.strict_answer).encode()
            except (TypeError, ValueError, RecursionError) as e:    # the tool gave something JSON cannot hold, such as a date
                status = 500
                data = json.dumps(HttpError(status, words["answer"].format(error=type(e).__name__)).doc(), indent=2).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if close:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                if getattr(self, "command", None) != "HEAD":
                    self.wfile.write(data)
            except (TimeoutError, ConnectionError):  # the caller stopped waiting; one plain line
                self.close_connection = True
                door.log(getattr(self, "command", None), str(getattr(self, "path", "")), "the caller left before the answer")

        def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
            """Python's server calls this for a request it refuses itself: answer in JSON, not with its HTML page."""
            if self.request_version == "HTTP/0.9":  # the request line was not read: send a status line all the same
                self.request_version = "HTTP/1.0"
            self._refuse(*(code, _REFUSED_EARLY[code]) if code in _REFUSED_EARLY else (400, "unreadable"))

        def log_message(self, format: str, *args: Any) -> None:  # one plain line, no headers
            door.log(getattr(self, "command", None), str(getattr(self, "path", "")), args[1] if len(args) > 1 else "")

    for method in door.methods:         # Python's server looks for a method of this name
        setattr(Handler, f"do_{method}", Handler._run)
    base = _Server if door.show_errors else _QuietServer
    return type("Server", (base,), {"request_queue_size": door.waiting})((host, port), Handler)


# ------------------------------------------------------------ OpenAPI

def openapi(title: str, version: str, description: str, plan_request: dict[str, Any],
            apply_request: dict[str, Any] | None = None) -> dict[str, Any]:
    """The OpenAPI 3.1 document for the fixed endpoints. plan_request: the JSON Schema of the
    tool's POST /v1/plan body (its own fields)."""
    obj = {"type": "object"}
    answer = {"type": "object", "properties": {
        "choice": {"type": "string"}, "own_words": {"type": "string"},
        "snooze_until": {"type": "string", "format": "date-time"}}}
    apply_request = apply_request or {"type": "object", "required": ["plan"], "properties": {
        "plan": {"type": "object", "description": "the plan exactly as POST /v1/plan returned it (sealed)"},
        "confirm": {"type": "string", "description": "for a removal: the resource's name typed back"}}}

    def op(summary: str, secured: bool = True, body: dict[str, Any] | None = None,
           params: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        o: dict[str, Any] = {"summary": summary, "responses": {
            "200": {"description": "OK", "content": {"application/json": {"schema": obj}}},
            "401": {"$ref": "#/components/responses/Error"}, "404": {"$ref": "#/components/responses/Error"},
            "422": {"$ref": "#/components/responses/Error"}}}
        if not secured:
            o["security"] = []
            o["responses"] = {"200": o["responses"]["200"]}
        if body is not None:
            o["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
        if params:
            o["parameters"] = params
        return o

    key = {"name": "key", "in": "path", "required": True, "schema": {"type": "string"}}
    return {
        "openapi": "3.1.0",
        "info": {"title": title, "version": version, "description": description},
        "x-contract": CONTRACT,
        "security": [{"person": []}],
        "components": {
            "securitySchemes": {"person": {"type": "apiKey", "in": "header", "name": PERSON_HEADER,
                                           "description": "v1.<payload>.<HMAC-SHA256 with the shared token>"}},
            "responses": {"Error": {"description": "A plain message; when refused, problems per field, each said there and not in the message",
                                    "content": {"application/json": {"schema": {"type": "object", "properties": {
                                        "status": {"type": "string"}, "message": {"type": "string"},
                                        "problems": {"type": "object",
                                                     "additionalProperties": {"type": "string"}}}}}}}},
        },
        "paths": {
            "/v1/health": {"get": op("Up or down", secured=False)},
            "/v1/plugin.json": {"get": op("The manifest: what this tool adds to a console", secured=False)},
            "/v1/openapi.json": {"get": op("This document", secured=False)},
            "/v1/status": {"get": op("The Now box line: tone, one line, up to four numbers")},
            "/v1/needs": {"get": op("Items for the Needs you feed", params=[
                {"name": "user", "in": "query", "required": False, "schema": {"type": "string"}}])},
            "/v1/needs/{id}/answer": {"post": op("The person's pick for one item", body=answer, params=[
                {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}])},
            "/v1/agents": {"get": op("Agent rows")},
            "/v1/pages/{key}": {"get": op("A page as data: summary, list, detail or form", params=[key])},
            "/v1/forms/{key}": {"get": op("A form as data", params=[key])},
            "/v1/plan": {"post": op("The exact changes a request would make (nothing is changed)", body=plan_request)},
            "/v1/apply": {"post": op("Make a plan's changes; what was done and the read-back", body=apply_request)},
        },
    }
