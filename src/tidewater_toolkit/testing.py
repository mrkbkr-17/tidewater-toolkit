"""Test helpers for the tools: stubbed AWS, the standalone check and the scrub check.

Tests never reach AWS: every client is a real boto3 client wired to botocore's Stubber, wrapped
in the tool's allow-list exactly as in real use, so a call missing from the list fails the tests.
"""

from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from .aws import GuardedClient, allow_list

if TYPE_CHECKING:
    from .serve import AwsPerson

# The account ID from AWS's own documentation examples; not a real account.
ACCOUNT = "111122223333"
DOC_ACCOUNTS = {"111122223333", "123456789012", "444455556666", "777788889999"}


def stub_client(service: str, region: str = "us-east-1") -> Any:
    """Create a client with dummy credentials for use with a Stubber before any calls."""
    import boto3
    return boto3.client(service, region_name=region, aws_access_key_id="testing", aws_secret_access_key="testing")


class FakeAws:
    """Stands in for AwsAccess: stubbed clients per service and region, a fixed account, and the
    tool's allow-list (when given) in front of every client."""

    def __init__(self, account: str | None = ACCOUNT, allow: Mapping[str, Iterable[str]] | None = None) -> None:
        self.account = account
        self.allowed = allow_list(allow) if allow is not None else None
        self.raw: dict[tuple[str, str], Any] = {}
        self.clients: dict[tuple[str, str], Any] = {}
        self.stubbers: dict[tuple[str, str], Any] = {}

    def account_id(self) -> str:
        """Return the configured account or simulate missing credentials when unset."""
        if self.account is None:
            raise RuntimeError("no credentials")
        return self.account

    def client(self, service: str, region: str) -> Any:
        """Reuse a stubbed client for this service and region."""
        key = (service, region)
        if key not in self.clients:
            from botocore.stub import Stubber
            raw = stub_client(service, region)
            self.raw[key] = raw
            self.stubbers[key] = Stubber(raw)
            self.stubbers[key].activate()
            self.clients[key] = (raw if self.allowed is None else
                                 GuardedClient(raw, service, self.allowed.get(service, frozenset())))
        return self.clients[key]

    def stubber(self, service: str, region: str = "us-east-1") -> Any:
        """Return the active Stubber for queuing responses and checking pending calls."""
        self.client(service, region)
        return self.stubbers[(service, region)]


# ------------------------------------------------------------ a fake console

SECRET = "test-token-" + "x" * 32  # made up; long enough for read_token


def console_header(secret: str = SECRET, person: str = "pat", roles: Iterable[str] = (), audience: str = "",
                   seconds: int = 120, now: float | None = None, aws: AwsPerson | None = None) -> dict[str, str]:
    """The header a console sends, signed as a console would, for a service under test. aws: who the person is in AWS
    (serve.AwsPerson), as on GET /v1/my-access."""
    from .serve import PERSON_HEADER, Person, sign_person
    return {PERSON_HEADER: sign_person(secret, Person(person, person.title(), tuple(roles)), seconds, now, audience, aws)}


def alone_header(secret: str = SECRET, audience: str = "", seconds: int = 120, now: float | None = None) -> dict[str, str]:
    """The header a console sends while no page is open, for GET /v1/needs only. audience: the tool's id."""
    from .serve import PERSON_HEADER, sign_alone
    return {PERSON_HEADER: sign_alone(secret, audience, seconds, now)}


# ------------------------------------------------------------ the standalone check

def imports_of(path: Path) -> Iterable[str]:
    """The top-level modules a Python file imports (relative imports are its own package)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split(".")[0]


def import_problems(sources: Iterable[Path], allowed: set[str], forbidden: set[str] = frozenset()) -> list[str]:
    """Each import that is neither the standard library nor on the allowed list."""
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    out = []
    for path in sources:
        for name in imports_of(path):
            if name in forbidden:
                out.append(f"{path.name} imports {name}")
            elif name not in stdlib and name not in allowed:
                out.append(f"{path.name} imports {name}: add it on purpose")
    return out


def word_problems(paths: Iterable[Path], patterns: Iterable[str]) -> list[str]:
    """Each file that names one of the patterns (case-insensitive regular expressions)."""
    out = []
    for path in paths:
        text = path.read_text(encoding="utf-8").lower()
        for pattern in patterns:
            m = re.search(pattern, text)
            if m:
                out.append(f"{path.name} names {m.group(0)!r}")
    return out


# What no open tool (and not the kit) may name in its code or README;
# each tool's standalone test checks it. This file holds the list, so it is the one file not checked.
# register_first is botocore's own name for "call this before each request" (setup/signin.py), not a register of anything.
_CLOSED_WORDS = (
    r"approv\w*", r"policy rules?", r"approval clock", r"membership", r"regist(er(?!_first\()|ry|ers)", r"audit",
    r"govern\w*", r"privacy", r"\bapps/",
)
_CLOSED_MODULES = frozenset({"apps", "privacy"})


def _names_outside() -> list[str]:
    """Names of more than one word on the list a machine may keep outside every repository, written as a module is
    (kite_ledger). The list is the file TIDEWATER_PRIVATE_NAMES names, else ~/.config/tidewater/private-names.txt, one name
    per line; a line with = in front is for other checks. Empty on a machine without the list."""
    named = os.environ.get("TIDEWATER_PRIVATE_NAMES")
    if named == "":
        return []
    try:
        path = Path(named) if named else Path.home() / ".config" / "tidewater" / "private-names.txt"
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, RuntimeError):   # no such file, or no home folder
        return []
    parts = [re.findall(r"[a-z0-9]+", line.lower()) for line in lines if not line.lstrip().startswith("=")]
    return sorted({"_".join(p) for p in parts if len(p) > 1})


def closed_words() -> list[str]:
    """The patterns no open tool may name, for word_problems; with the module names of the list outside, where it is."""
    return [*_CLOSED_WORDS, *_names_outside()]


def closed_modules() -> set[str]:
    """The modules no open tool imports, for import_problems; with those of the list outside, where it is. Without it
    import_problems still finds them, as modules that are not on the allowed list."""
    return {*_CLOSED_MODULES, *_names_outside()}


def __getattr__(name: str) -> Any:
    """The names these two lists had before 0.9 keep working: PRIVATE_MODULES, and any name that ends in _LAYER_WORDS."""
    if name == "PRIVATE_MODULES":
        return closed_modules()
    if name.endswith("_LAYER_WORDS"):
        return closed_words()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ------------------------------------------------------------ the scrub check

SCRUB_PATTERNS = {
    "an AWS account ID": re.compile(r"(?<![0-9])[0-9]{12}(?![0-9])"),
    "an email address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "an AWS access key ID": re.compile(r"(?<![A-Z0-9])(AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    "a private network address": re.compile(
        r"(?<![0-9.])(10\.[0-9]{1,3}|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]{1,3}\.[0-9]{1,3}(?![0-9])"),
}
# git@github.com is the SSH login of every GitHub repository URL (a dependency on a private
# repo), not a person's address. packages@tidewater.tools is the public address apt shows for every package.
SCRUB_ALLOWED_EMAILS = {"noreply@anthropic.com", "git@github.com", "packages@tidewater.tools"}


def scrub_problems(paths: Iterable[Path]) -> list[str]:
    """Private details in files about to be shared: account IDs (other than AWS's documentation
    examples), email addresses, access key IDs and private network addresses."""
    out = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for what, pattern in SCRUB_PATTERNS.items():
            for m in pattern.finditer(text):
                found = m.group(0)
                if what == "an AWS account ID" and found in DOC_ACCOUNTS:
                    continue
                if what == "an email address" and (found in SCRUB_ALLOWED_EMAILS or found.endswith("@example.com")):
                    continue
                line = text.count("\n", 0, m.start()) + 1
                out.append(f"{path.name}:{line} holds {what}")
    return out


# ------------------------------------------------------------ the secret check

# Secrets that must never be saved. Built from parts so this file itself holds none of them.
SECRET_PATTERNS = {
    "a private key": re.compile("-----BEGIN [A-Z ]*" + "PRIVATE KEY-----"),
    "an AWS secret access key": re.compile(r"(?i)aws_?secret_?access_?key[\"'\s:=]+[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"),
    "an AWS session token": re.compile(r"(?i)aws_?session_?token[\"'\s:=]+[A-Za-z0-9/+=]{100,}"),
    "a GitHub token": re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})"),
    "a Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "an API key": re.compile(r"\bsk-(ant-|proj-)?[A-Za-z0-9_-]{24,}"),
    "a password or token in the text": re.compile(
        r"(?i)\b(password|passwd|secret|token|api_?key)\b[\"']?\s*[:=]\s*[\"'][^\"'\s]{16,}[\"']"),
}
# A line may say it holds a made-up value for a test: the secret check skips it.
SECRET_ALLOW_MARK = "secret-check: made up"


def secret_problems(paths: Iterable[Path]) -> list[str]:
    """Secrets in files about to be saved: private keys, AWS secret keys and session tokens,
    GitHub, Slack and API tokens, and passwords or tokens written into the text."""
    out = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for what, pattern in SECRET_PATTERNS.items():
            for m in pattern.finditer(text):
                start = text.rfind("\n", 0, m.start()) + 1
                end = text.find("\n", m.end())
                if SECRET_ALLOW_MARK in text[start:end if end != -1 else len(text)]:
                    continue
                line = text.count("\n", 0, m.start()) + 1
                out.append(f"{path.name}:{line} holds {what}")
    return out
