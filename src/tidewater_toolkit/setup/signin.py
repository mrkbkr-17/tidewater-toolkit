"""This computer's own AWS sign-in, through IAM Roles Anywhere: no password and no access key.

Key.certificate() makes, once, a key and a certificate for this computer; the setup file carries the public certificate. The stack
answers with one value (parse): where the role is, its level, and the mark of the answers in the file. It is no secret: without
this computer's key it signs nobody in.

In the state folder's sign-in folder (0700, each file 0600): computer.key, computer.pem, ca.pem, and files.json with the answers of
the last setup files made here, so that the value can say which ones AWS has. The key that signed the certificate is thrown away at
once. The role's keys stay in memory. The openssl command does the cryptography. Nothing here prints or logs a key. One call is made
to AWS here, CreateSession, and only when a client is asked for.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..aws import AwsAccess, RoleSwitchFailed
from ..files import make_folder, write_whole
from . import words as W
from .facts import Answers, Facts

if TYPE_CHECKING:
    from .record import Link

FOLDER, KEY, CERT, CA, FILES = "sign-in", "computer.key", "computer.pem", "ca.pem", "files.json"
DAYS = 1825             # five years
SECONDS = 3600
FILES_KEPT = 10
CLOCK_SECONDS = 300     # AWS refuses a signature whose time is further off than this
MOST = 1 << 20          # bytes of an answer that are read
REGION = re.compile(r"[a-z]{2}(?:-[a-z]+)+-[0-9]{1,2}")
# These partitions have a console and account numbers of their own.
OTHER_PARTITIONS = ("cn-", "us-gov-", "us-iso", "eu-isoe-", "eusc-")

_UUID = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_MARK = "[0-9a-f]{32}"
_ACCESS_KEY = re.compile(r"(?:^|[^A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{12,}")
_CONFIG = """\
[req]
distinguished_name = dn
prompt = no
[dn]
[ca]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
[computer]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = clientAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
"""


class SignInError(ValueError):
    """One plain sentence for the person. It never repeats what was given."""


class _RefusedByAws(Exception):
    """A sign-in that did not work, under the code the toolkit has plain words for (aws.sign_in_trouble)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": code}}


# ------------------------------------------------------------ the value from AWS

@dataclass(frozen=True)
class Connection:
    """What the value from AWS says."""

    facts: Facts = field(repr=False, compare=False)
    account: str
    region: str
    anchor: str
    profile: str
    stack: str
    level: str
    mark: str = ""

    @property
    def value(self) -> str:
        """The one line that holds the connection, as the stack shows it and a person brings it back. Nothing in it is
        secret."""
        parts = [self.facts.value_start, self.account, self.region, self.anchor, self.profile, self.stack, self.level]
        return ":".join([*parts, *([self.mark] if self.mark else [])])

    @property
    def role_arn(self) -> str:
        """The role the stack made for the tool. Its name is fixed, so the line need not carry it."""
        return f"arn:aws:iam::{self.account}:role/{self.facts.role_name}"

    def arn(self, kind: str, name: str) -> str:
        """The ARN of a part of IAM Roles Anywhere: kind is trust-anchor or profile."""
        return f"arn:aws:rolesanywhere:{self.region}:{self.account}:{kind}/{name}"


def parse(facts: Facts, value: object) -> Connection:
    """The Connection a value names. SignInError for anything else, which is never said back: it may be a key pasted by mistake."""
    given = value.strip() if isinstance(value, str) else ""
    if not given:
        raise SignInError(W.NO_VALUE)
    if _ACCESS_KEY.search(given):
        raise SignInError(W.ACCESS_KEY)
    mark = f":({_MARK})" if facts.asks_anything else ""
    found = re.fullmatch(rf"{facts.value_start}:([0-9]{{12}}):({REGION.pattern}):({_UUID}):({_UUID}):([A-Za-z][A-Za-z0-9-]{{0,127}})"
                         rf":({'|'.join(facts.values)}){mark}", given)
    if not found:
        raise SignInError(W.say(facts, W.NOT_THE_VALUE))
    return Connection(facts, *found.groups())


def sample_connection(facts: Facts, level: str, account: str, region: str = "us-east-1", mark: str = "") -> Connection:
    """A made-up connection, for the tool's sample."""
    nobody = "-".join("0" * n for n in (8, 4, 4, 4, 12))
    return Connection(facts, account, region, nobody, nobody, facts.stack, level, mark or ("0" * 32 if facts.asks_anything else ""))


# ------------------------------------------------------------ the key, the certificate, and the answers of the files made here

def _openssl(*args: str, data: bytes | None = None) -> bytes:
    program = next((p for p in ("/usr/bin/openssl", "/bin/openssl") if os.access(p, os.X_OK)), None)
    if not program:
        raise SignInError(W.NOT_MADE)
    try:
        done = subprocess.run([program, *args], input=data, capture_output=True, check=False, timeout=30,
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        raise SignInError(W.NOT_MADE) from None
    if done.returncode != 0:        # openssl's own words stay out: they may name what it was given
        raise SignInError(W.NOT_MADE)
    return done.stdout


@contextmanager
def _locked(folder: Path) -> Iterator[None]:
    """One process at a time: two that made a key at once would leave one that fits no setup file."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


class Key:
    """This computer's key for one tool, in that tool's state folder."""

    def __init__(self, facts: Facts, state: str | os.PathLike[str]) -> None:
        self.facts, self.state = facts, Path(state).expanduser()
        self.folder = self.state / FOLDER

    def there(self) -> bool:
        """Whether the key and both certificates are here. works says whether they can be used."""
        return all((self.folder / part).is_file() for part in (KEY, CERT, CA))

    def works(self) -> bool:
        """The key is there and its certificates have not run out: AWS refuses one that has, so it is never handed out again."""
        if not self.there():
            return False
        try:
            for part in (CERT, CA):
                _openssl("x509", "-checkend", "0", "-noout", "-in", str(self.folder / part))
        except SignInError:         # run out, or not to be read
            return False
        return True

    def _made_folder(self) -> Path:
        make_folder(self.state, 0o700, "the folder for what was read")
        make_folder(self.folder, 0o700, "the folder for this computer's sign-in")
        os.chmod(self.folder, 0o700)
        return self.folder

    def certificate(self) -> str:
        """The public certificate AWS is to trust. Makes this computer's key at the first call, and a new one when it has run out."""
        with _locked(self._made_folder()):
            if not self.works():
                self._make()
            return (self.folder / CA).read_text(encoding="ascii")

    def _make(self) -> None:
        name = self.facts.stack
        with tempfile.TemporaryDirectory(prefix=".making-", dir=self.folder) as made:     # 0700, and gone with the key of the CA
            work = Path(made)
            config, ca_key = str(work / "config"), str(work / "ca.key")
            Path(config).write_text(_CONFIG, encoding="ascii")
            for key in (ca_key, str(work / KEY)):
                _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", key)
            _openssl("req", "-x509", "-new", "-key", ca_key, "-sha256", "-days", str(DAYS), "-subj", f"/CN={name} CA",
                     "-config", config, "-extensions", "ca", "-out", str(work / CA))
            request = _openssl("req", "-new", "-key", str(work / KEY), "-subj", f"/CN={name}", "-config", config)
            _openssl("x509", "-req", "-CA", str(work / CA), "-CAkey", ca_key, "-set_serial", hex(secrets.randbits(126) | 1 << 126),
                     "-days", str(DAYS), "-sha256", "-extfile", config, "-extensions", "computer", "-out", str(work / CERT), data=request)
            for part in (CA, CERT, KEY):
                os.chmod(work / part, 0o600)
                os.replace(work / part, self.folder / part)

    def _files(self) -> dict[str, Any]:
        try:
            doc = json.loads((self.folder / FILES).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return doc if isinstance(doc, dict) else {}

    def keep_answers(self, level: str, answers: Answers, region: str) -> str:
        """The mark of these answers, which goes into the setup file; "" for a tool that asks nothing. They are kept here under it, as
        AWS gives back the mark only."""
        if not self.facts.asks_anything:
            return ""
        kept = {"level": level, "region": region, "answers": answers}
        mark = hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:32]
        folder = self._made_folder()
        with _locked(folder):
            others = {k: v for k, v in self._files().items() if k != mark}
            write_whole(folder / FILES, json.dumps(dict([*others.items(), (mark, kept)][-FILES_KEPT:])), 0o600, "what the setup file holds")
        return mark

    def answers_of(self, connection: Connection) -> Answers | None:
        """The answers in the setup file a value came from; None when this computer did not make that file, or not lately."""
        if not self.facts.asks_anything:
            return {}
        kept = self._files().get(connection.mark)
        return kept["answers"] if isinstance(kept, dict) and kept.get("level") == connection.level else None

    def remove(self) -> None:
        """Take this computer's sign-in away. The key goes first: while it can't be deleted nothing else is touched and the sign-in
        works as before (OSError). What is left without it signs nobody in."""
        try:
            (self.folder / KEY).unlink(missing_ok=True)
        except NotADirectoryError:
            return
        shutil.rmtree(self.folder, ignore_errors=True)


# ------------------------------------------------------------ signing in

def _post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes, str]:
    import urllib.error
    import urllib.request

    class Stay(urllib.request.HTTPRedirectHandler):     # what is signed is for AWS only
        def redirect_request(self, *_: Any, **__: Any) -> None:
            return None

    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(Stay).open(request, timeout=8) as answer:
            return answer.status, answer.read(MOST), answer.headers.get("Date", "")
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read(MOST), e.headers.get("Date", "")


def signed_request(folder: Path, c: Connection, now: datetime) -> tuple[str, dict[str, str], bytes]:
    """CreateSession, signed as AWS describes for Roles Anywhere (SigV4 with an X.509 certificate): (url, headers, body)."""
    stamp, host = now.strftime("%Y%m%dT%H%M%SZ"), f"rolesanywhere.{c.region}.amazonaws.com"
    body = json.dumps({"durationSeconds": SECONDS, "profileArn": c.arn("profile", c.profile), "roleArn": c.role_arn,
                       "trustAnchorArn": c.arn("trust-anchor", c.anchor)}).encode()
    cert = str(folder / CERT)
    headers = {"content-type": "application/json", "host": host, "x-amz-date": stamp,
               "x-amz-x509": base64.b64encode(_openssl("x509", "-outform", "DER", "-in", cert)).decode()}
    names = ";".join(sorted(headers))
    canonical = "\n".join(["POST", "/sessions", "", *(f"{k}:{headers[k]}" for k in sorted(headers)), "", names,
                           hashlib.sha256(body).hexdigest()])
    scope, method = f"{stamp[:8]}/{c.region}/rolesanywhere/aws4_request", "AWS4-X509-ECDSA-SHA256"
    to_sign = "\n".join([method, stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    signature = _openssl("dgst", "-sha256", "-sign", str(folder / KEY), data=to_sign.encode()).hex()
    serial = int(_openssl("x509", "-noout", "-serial", "-in", cert).decode().strip().partition("=")[2], 16)
    headers["authorization"] = f"{method} Credential={serial}/{scope}, SignedHeaders={names}, Signature={signature}"
    return f"https://{host}/sessions", headers, body


def _why(status: int, raw: bytes, date: str, now: datetime) -> str:
    """Why AWS said no, as a code: a wrong clock first, as AWS names it no better than a refusal."""
    try:
        if abs((now - parsedate_to_datetime(date)).total_seconds()) > CLOCK_SECONDS:
            return "RequestTimeTooSkewed"
    except (TypeError, ValueError):     # no date, or one without a zone
        pass
    try:
        kind = str(json.loads(raw).get("__type") or "").rsplit("#", 1)[-1]
    except (ValueError, AttributeError):
        kind = ""
    return kind if re.fullmatch("[A-Za-z]{1,80}", kind) else f"HTTP{status}"


def _session_keys(folder: Path, c: Connection, post: Callable[..., tuple[int, bytes, str]], now: datetime) -> dict[str, str]:
    try:
        asked = signed_request(folder, c, now)
    except ValueError:
        raise _RefusedByAws("NoCredentialsError") from None     # the key or certificate is gone: there is no sign-in
    try:
        status, raw, date = post(*asked)
    except (OSError, http.client.HTTPException):    # the second: something in between, such as a proxy, gave no proper answer
        raise _RefusedByAws("EndpointConnectionError") from None
    if status not in (200, 201):
        raise _RefusedByAws(_why(status, raw, date, now))
    try:
        given = json.loads(raw)["credentialSet"][0]["credentials"]
        out = {"access_key": given["accessKeyId"], "secret_key": given["secretAccessKey"], "token": given["sessionToken"],
               "expiry_time": given["expiration"]}
    except (ValueError, KeyError, IndexError, TypeError):
        raise _RefusedByAws("AnswerNotUnderstood") from None
    try:
        out["issued_at"] = parsedate_to_datetime(date).isoformat()
    except (TypeError, ValueError):
        out["issued_at"] = now.isoformat()
    return out


def _guarded(session: Any, door: Callable[[], None], name: str) -> None:
    """Every client this session makes asks the door before each call, and before each try of it: the role's keys stay good for up to an
    hour, so forgetting them is not enough to be off. A stand-in without botocore's events is left as it is."""
    inner = getattr(session, "_session", None)
    if hasattr(inner, "get_component"):
        events = inner.get_component("event_emitter")
        for event in ("before-call", "before-send"):
            events.register_first(event, lambda **_: door(), unique_id=f"{name}-door-{event}")


class OwnSignIn(AwsAccess):
    """AWS as the tool's role, with this computer's key. It never looks at a person's own AWS sign-in.

    quick: a page is waiting, so ask once and give up soon. door: raises when nothing may be sent (Record.door)."""

    def __init__(self, state: str | os.PathLike[str], connection: Connection, allow: Mapping[str, Any], quick: bool = False,
                 door: Callable[[], None] | None = None, post: Callable[..., tuple[int, bytes, str]] | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), **given: Any) -> None:
        super().__init__(role_arn=connection.role_arn, allow=allow, session_name=connection.facts.stack, **given)
        self._folder, self._connection, self._quick = Key(connection.facts, state).folder, connection, quick
        self._door, self._post, self._now = door, post, now

    def own_session(self) -> None:
        """None: this sign-in starts from its own key, never from an AWS profile of the person's."""
        return None

    def role_keys(self, own: Any) -> Callable[[], dict[str, str]]:
        """A function that asks AWS for new short-lived keys with the certificate. The session calls it again before they run
        out."""
        def fetch() -> dict[str, str]:
            try:
                return _session_keys(self._folder, self._connection, self._post or _post, self._now())
            except _RefusedByAws as e:
                raise RoleSwitchFailed(str(self.role_arn), e) from e
        return fetch

    def session(self) -> Any:
        """The session with the role's keys. The door, when there is one, is asked each time and again before each call, so a
        tool turned off meanwhile makes no more calls."""
        if self._door:
            self._door()
        with self._making:      # no other thread gets the session before the door is on it
            new = self._session is None
            session = super().session()
            if new and self._door:
                _guarded(session, self._door, self._connection.facts.stack)
            inner = getattr(session, "_session", None)
            if new and self._quick and inner is not None:
                from botocore.config import Config
                inner.set_default_client_config(Config(connect_timeout=3, read_timeout=4, retries={"total_max_attempts": 1}))
            return session

    def account_id(self) -> str:
        """Asked each time, as keys renew. In the connection's own region, as its role may be held to that one."""
        with self._making:
            sts = self.session().client("sts", region_name=self._connection.region)
        return str(sts.get_caller_identity()["Account"])


def access(facts: Facts, settings: Any, link: Link, allow: Mapping[str, Any], level: str = "") -> OwnSignIn:
    """AWS as the role of link (record.in_use). allow: the calls the tool may send. level: the one those calls belong to, "" for the
    least; ValueError when it is more than the tool was turned on with."""
    if level and facts.rank(level) > facts.rank(link.level):
        raise ValueError("the role does not have that level")
    from .record import Record
    return OwnSignIn(settings.state_dir, link.connection, allow, door=Record(facts, settings.state_dir).door(linked=True))
