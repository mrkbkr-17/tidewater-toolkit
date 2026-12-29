"""AWS access: one session, clients per service and region, and an allow-list.

Credentials come from the usual AWS places (a profile, SSO, environment, instance role); the kit
never stores or prints them. With role_arn, the person's own sign-in is used only to switch to
the tool's narrow role (made by the tool's setup), and every client then uses that role. The role's
keys last an hour; they are fetched again on their own a quarter of an hour before they run out, so a
service that runs for days keeps working (botocore's refreshable credentials, the same machinery a
profile with role_arn uses). Each renewal reads the person's own sign-in again, so one that is itself
renewed on disk (short-lived keys in AWS's credentials file) is picked up without a restart. How long
the keys have left is counted from AWS's own time when it gave them, so a clock on this machine that is
wrong or is set forward or back does not keep keys that have run out.

When AWS cannot be reached or the sign-in has run out, `sign_in_trouble` says so in plain words
(which sign-in, what to do), never with the error's details or an account number.

Each tool names the AWS operations it may call (its allow-list). A client from AwsAccess refuses
any other operation before anything is sent, so a mistake in a plan cannot reach AWS. The kit's
own calls (who am I, switch role) go through STS and are not part of a tool's list.

boto3 is imported only here and only when used, so building and showing a plan needs no AWS.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterable, Iterator, Mapping

from .apply import error_code as _code
from .apply import method_name

# Client attributes that make no AWS call themselves.
PASS_THROUGH = frozenset({"meta", "exceptions", "can_paginate", "close", "waiter_names"})
ROLE_ARN_RE = re.compile(r"^arn:aws:iam::[0-9]{12}:role/[A-Za-z0-9+=,.@_/-]{1,512}$")


class RoleSwitchFailed(Exception):
    """The switch to the tool's role failed (on first use or when its keys were renewed)."""

    def __init__(self, role_arn: str, cause: BaseException) -> None:
        self.role_name = role_arn.rsplit("/", 1)[-1]
        self.cause_code = _code(cause)
        words = sign_in_trouble(cause) or f"AWS said {self.cause_code}"
        super().__init__(f"Could not switch to the tool's role {self.role_name}: {words}")
        # Read like an AWS error by error_code(), so plans stop on it in the usual way.
        self.response = {"Error": {"Code": "RoleSwitchFailed", "Message": str(self)}}


# What went wrong with AWS, in one sentence each. for_page has the same for someone in a browser.
_SIGN_IN_AGAIN = "ign in again (for an SSO profile: aws sso login --profile NAME), then try once more."
SIGNED_OUT = "The AWS sign-in has run out. S" + _SIGN_IN_AGAIN
_NAME_A_PROFILE = "Sign in (aws sso login --profile NAME) or name a profile with --profile."
WRONG_CLOCK = ("AWS refused the request because this machine's clock is wrong. Set the clock (best: automatic time), "
               "then try again.")
# EC2 says this for keys that have run out too.
TOO_OLD = ("AWS refused the request as too old: check this machine's clock. If the clock is right, the AWS sign-in has "
           "run out: sign in again.")
# A plan's results keep only the code, not the cause: the likeliest one, said as such.
NO_ROLE_SWITCH = ("The AWS sign-in on this machine could not switch to the tool's role. Most often the sign-in has run "
                  "out: s" + _SIGN_IN_AGAIN)
NO_PERMISSION = ("AWS refused this: the tool's role is missing a permission for it. "
                 "Run the tool's setup again, or ask whoever manages the AWS account.")
TOO_SLOW = ("AWS did not answer in time. Nothing more was sent; try again in a minute. If this was a change, "
            "look first: it may have been made.")
BUSY = "AWS was busy and turned this down. Try again in a minute."
NO_NETWORK = "Could not reach AWS from this machine: check the network and the region's name, then try again."

_RUN_OUT = ("TokenRetrievalError", "UnauthorizedSSOTokenError", "SSOTokenLoadError", "SSOError", "ExpiredToken",
            "ExpiredTokenException", "RefreshWithMFAUnsupportedError", "CredentialRetrievalError", "InvalidGrantException")
_CLOCK = ("RequestTimeTooSkewed", "RequestInTheFuture")
_NOT_REACHED = ("EndpointConnectionError", "ConnectionClosedError")
_NO_ANSWER = ("ReadTimeoutError", "ConnectTimeoutError")

# Error codes (AWS's, or botocore's exception names) -> the sentence. Each sentence is written once, above.
TROUBLE = {
    **dict.fromkeys((*_RUN_OUT, "NoCredentialsError", "PartialCredentialsError", "InvalidClientTokenId"), SIGNED_OUT),
    "RoleSwitchFailed": NO_ROLE_SWITCH,
    "RequestExpired": TOO_OLD,
    **dict.fromkeys(_CLOCK, WRONG_CLOCK),
    **dict.fromkeys(("AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "UnauthorizedAccess",
                     "AuthorizationError", "CallRefused"), NO_PERMISSION),
    **dict.fromkeys((*_NO_ANSWER, "RequestTimeout", "RequestTimeoutException", "TimeoutError"), TOO_SLOW),
    **dict.fromkeys(("Throttling", "ThrottlingException", "RequestLimitExceeded", "TooManyRequestsException",
                     "SlowDown", "ServiceUnavailable", "InternalError"), BUSY),
    **dict.fromkeys((*_NOT_REACHED, "ConnectionError"), NO_NETWORK),
}
# What is wrong with a sign-in that has not simply run out. Only sign_in_trouble says these: a tool that asks trouble_words whether a
# kept code is about the sign-in compares with SIGNED_OUT.
_BAD_SIGN_IN = {
    "NoCredentialsError": "No AWS sign-in was found. " + _NAME_A_PROFILE,
    "PartialCredentialsError": "The AWS sign-in is incomplete (a key without its secret). Check the profile.",
    "ProfileNotFound": "That AWS profile is not in the AWS config on this machine.",
    "InvalidClientTokenId": "AWS does not know the sign-in's key (removed, or for another partition). Sign in again.",
    "SignatureDoesNotMatch": "AWS did not accept the sign-in's secret key. Sign in again.",
}
# The codes that stop every call, whatever it asks for: the sign-in, the clock, the network.
_SIGN_IN = {**{code: TROUBLE[code] for code in (*_RUN_OUT, "RequestExpired", *_CLOCK, *_NOT_REACHED, *_NO_ANSWER)}, **_BAD_SIGN_IN}


def sign_in_trouble(e: BaseException) -> str | None:
    """Plain words for a missing, expired or refused sign-in, a role that cannot be used, or no
    network; None for anything else (a call AWS refused on its merits, a bug)."""
    if isinstance(e, RoleSwitchFailed):
        return str(e)
    for kind in type(e).__mro__:
        if kind.__name__ in _SIGN_IN:
            return _SIGN_IN[kind.__name__]
    return _SIGN_IN.get(_code(e))


def trouble_words(code: str) -> str | None:
    """Plain words for one error code (as kept in a plan's results), or None."""
    return TROUBLE.get(code)


def causes(error: BaseException | None) -> Iterator[BaseException]:
    """An error, then what caused it, one by one down to the first. Each comes once, also when they name each other in a
    circle. Libraries wrap AWS's error in their own, so a code is often on a cause and not on the error itself."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


class RepeatedPage(ValueError):
    """A listing that does not end: AWS gave the same way to the next page twice, or none where it said there is one."""


def every_page(ask: Callable[..., Mapping[str, Any]], *, sent: str = "NextToken", got: str | None = None,
               first: Mapping[str, Any] | None = None, more: str | None = None, most: int | None = None,
               repeated: Exception | None = None, too_many: Exception | None = None, **given: Any) -> Iterator[Mapping[str, Any]]:
    """Each page of a list call, asked only when the caller wants it. A token that comes back a second time ends it with an
    error: the pages would repeat without end, and what was read is not the whole list.

    ask is the client's method and given its arguments, sent with every page. sent and got: what AWS calls the way to the
    next page in the question and in the answer (got: the same name when left out). first: arguments of the first question
    only, like StartAfter. more: the answer's own field that says there is more, like IsTruncated; without it a token says
    so. most: the pages to read at most. repeated and too_many: the errors to raise, RepeatedPage when left out."""
    got = got or sent
    seen: set[Any] = set()
    extra = dict(first or {})
    while True:
        page = ask(**given, **extra)
        yield page
        token = page.get(got)
        if not (page.get(more) if more else token):
            return
        if not token or token in seen:
            raise repeated or RepeatedPage("AWS gave the same page of a list twice, so the list is not whole")
        seen.add(token)
        if most is not None and len(seen) >= most:
            raise too_many or RepeatedPage(f"the list is longer than {most} pages")
        extra = {sent: token}


def aws_trouble(e: BaseException) -> str | None:
    """Plain words for a run-out sign-in, a missing permission, AWS too slow or busy, or no network;
    None for anything else. Looks through the error's causes (a role switch that failed, say)."""
    for cur in causes(e):
        if isinstance(cur, RoleSwitchFailed):
            return str(cur)
        words = TROUBLE.get(_code(cur))
        if words is None:
            words = next((TROUBLE[k.__name__] for k in type(cur).__mro__ if k.__name__ in TROUBLE), None)
        if words:
            return words
    return None


# The parts above that name a command, and what someone in a browser reads instead: they cannot type one.
_ADMIN_SIGNS_IN = "n admin has to sign in to AWS again on the computer this runs on; then try once more."
_FOR_A_PAGE = (
    ("S" + _SIGN_IN_AGAIN, "A" + _ADMIN_SIGNS_IN),
    ("s" + _SIGN_IN_AGAIN, "a" + _ADMIN_SIGNS_IN),
    (_NAME_A_PROFILE, "An admin has to sign in to AWS on the computer this runs on."),
)


def for_page(words: str | None) -> str | None:
    """Trouble words as a page shows them: who has to sign in and where, without the command."""
    for command, instead in _FOR_A_PAGE:
        words = words.replace(command, instead) if words else words
    return words


class CallRefused(PermissionError):
    """A call outside the tool's allow-list. Nothing was sent to AWS."""

    def __init__(self, service: str, operation: str) -> None:
        self.service, self.operation = service, operation
        super().__init__(f"{service} {operation} is not on this tool's list of allowed calls; nothing was sent")
        # Read like an AWS error by error_code(), so plans stop on it in the usual way.
        self.response = {"Error": {"Code": "CallRefused", "Message": str(self)}}


def allow_list(operations: Mapping[str, Iterable[str]]) -> dict[str, frozenset[str]]:
    """{service: [OperationName, ...]} as {service: frozenset of boto3 method names}."""
    return {service: frozenset(method_name(op) for op in ops) for service, ops in operations.items()}


class GuardedClient:
    """A boto3 client that makes only the allowed operations; everything else passes through."""

    def __init__(self, client: Any, service: str, allowed: frozenset[str]) -> None:
        self._client, self._service, self._allowed = client, service, allowed

    def __getattr__(self, name: str) -> Any:
        if name in PASS_THROUGH or name.startswith("_"):
            return getattr(self._client, name)
        if name in ("get_paginator", "get_waiter"):
            get = getattr(self._client, name)

            def guarded(op_name: str) -> Any:
                self._check(op_name)
                return get(op_name)
            return guarded
        self._check(name)  # anything else is an AWS call: refused unless on the list
        return getattr(self._client, name)

    def _check(self, method: str) -> None:
        if method not in self._allowed:
            raise CallRefused(self._service, method)


class AwsAccess:
    """allow: {service: [OperationName, ...]}. None allows everything (only for trusted callers).

    A service answers several pages at once, and boto3 does not promise that two threads can make clients from one session at the
    same moment, so one is made at a time. A tool with its own session or client method does that under _making too. The calls
    themselves run side by side."""

    _making = threading.RLock()     # for a tool whose access never runs __init__; every other one gets a lock of its own there

    def __init__(self, profile: str | None = None, role_arn: str | None = None,
                 allow: Mapping[str, Iterable[str]] | None = None, session_name: str = "tidewater-tool",
                 session_factory: Callable[..., Any] | None = None) -> None:
        if role_arn and not ROLE_ARN_RE.fullmatch(role_arn):
            raise ValueError("role_arn must be an IAM role ARN, like arn:aws:iam::ACCOUNT:role/NAME")
        self.profile = profile
        self.role_arn = role_arn
        self.session_name = session_name
        self._allowed = allow_list(allow) if allow is not None else None
        self._factory = session_factory
        self._session: Any = None
        self._clients: dict[tuple[str, str], Any] = {}
        self._account: str | None = None
        self._making = threading.RLock()

    def _new_session(self, **kwargs: Any) -> Any:
        if self._factory is not None:
            return self._factory(**kwargs)
        import boto3
        return boto3.Session(**kwargs)

    def own_session(self) -> Any:
        """A new session from the person's own sign-in: AWS's config and credentials files are read again."""
        return self._new_session(**({"profile_name": self.profile} if self.profile else {}))

    def session(self) -> Any:
        """Return the cached session, switching to the configured role on first use. The role's
        keys renew themselves before they run out; clients made from the session keep working."""
        with self._making:
            if self._session is None:
                own = self.own_session()
                if self.role_arn:
                    own = self._role_session(own)
                self._session = own
            return self._session

    def role_keys(self, own: Any) -> Callable[[], dict[str, str]]:
        """A function that switches to the role with the person's own sign-in and returns the
        keys in botocore's refresh form (access_key, secret_key, token, expiry_time), with AWS's
        time when it gave them (issued_at).

        The first switch uses the session given. Every later one makes a new session: botocore reads
        keys from a file once per session, so the first session would go on signing with keys that have
        run out. Only a profile that asks for an MFA code keeps its session, as a new one would stop
        a running service to ask for a code."""
        role_arn = str(self.role_arn)
        switched = False

        def fetch() -> dict[str, str]:
            nonlocal switched
            try:
                sts = (own if not switched or _asks_for_a_code(own) else self.own_session()).client("sts")
                switched = True
                reply = sts.assume_role(RoleArn=role_arn, RoleSessionName=self.session_name)
                creds = reply["Credentials"]
            except Exception as e:  # own sign-in expired or gone, role missing or not trusted, no network
                raise RoleSwitchFailed(role_arn, e) from e
            # STS always sends Expiration; a stand-in in a tool's tests may not (then: under an hour).
            issued = _answered_at(reply)
            expiry = creds.get("Expiration") or issued + timedelta(minutes=50)
            return {"access_key": creds["AccessKeyId"], "secret_key": creds["SecretAccessKey"],
                    "token": creds["SessionToken"], "issued_at": issued.isoformat(),
                    "expiry_time": expiry.isoformat() if isinstance(expiry, datetime) else str(expiry)}
        return fetch

    def _role_session(self, own: Any) -> Any:
        fetch = self.role_keys(own)
        if self._factory is not None:  # tests and stand-ins: the first keys, as plain arguments
            keys = fetch()
            return self._factory(aws_access_key_id=keys["access_key"], aws_secret_access_key=keys["secret_key"],
                                 aws_session_token=keys["token"])
        import boto3
        return boto3.Session(botocore_session=refreshing_botocore_session(fetch))

    def account_id(self) -> str:
        """Look up the session account once and cache it."""
        account = self._account
        if account is None:
            with self._making:
                sts = self.session().client("sts")
            account = self._account = str(sts.get_caller_identity()["Account"])
        return account

    def client(self, service: str, region: str) -> Any:
        """Reuse a client per service and region, enforcing the configured allow-list."""
        key = (service, region)
        with self._making:
            if key not in self._clients:
                raw = self.session().client(service, region_name=region)
                if self._allowed is None:
                    self._clients[key] = raw
                else:
                    self._clients[key] = GuardedClient(raw, service, self._allowed.get(service, frozenset()))
            return self._clients[key]


def _asks_for_a_code(own: Any) -> bool:
    """Whether the session's profile needs an MFA code typed to sign in (False for a stand-in)."""
    inner = getattr(own, "_session", None)  # boto3 has no public way to its profile's settings
    read = getattr(inner, "get_scoped_config", None)
    return bool(read and read().get("mfa_serial"))


def _wall() -> float:
    """This machine's clock, which can be wrong and can be set forward or back."""
    return time.time()


def _steady() -> float:
    """Seconds that only ever go forward, whatever the clock is set to; with the time asleep, where the system counts it."""
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()  # pragma: no cover (not Linux)


def _answered_at(reply: Mapping[str, Any]) -> datetime:
    """AWS's time when it answered; this machine's when the answer has none (a stand-in)."""
    try:
        at = parsedate_to_datetime(reply["ResponseMetadata"]["HTTPHeaders"]["date"])
    except (KeyError, TypeError, ValueError):
        return datetime.fromtimestamp(_wall(), timezone.utc)
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


class _KeyClock:
    """The time by which a role's keys run out: AWS's time when it gave them, plus the time since.

    The time since is the longer of two: the steady count, so a clock set back does not make old keys look new; and this
    machine's clock, as the steady count stands still while a virtual machine is paused. A clock set forward costs one
    renewal, which starts the count again."""

    def __init__(self) -> None:
        self.start(None)

    def start(self, issued_at: str | None) -> None:
        wall = _wall()
        at = datetime.fromisoformat(issued_at) if issued_at else datetime.fromtimestamp(wall, timezone.utc)
        self._mark = (at, _steady(), wall)    # in one step: other threads read it meanwhile

    def __call__(self) -> datetime:
        at, steady, wall = self._mark
        return at + timedelta(seconds=max(_steady() - steady, _wall() - wall))


def refreshing_botocore_session(fetch: Callable[[], dict[str, str]]) -> Any:
    """A botocore session whose credentials come from fetch() and are fetched again before they
    run out (botocore asks a quarter of an hour early and insists ten minutes early). The keys may
    carry issued_at, the time AWS gave them (ISO, with its zone); without it this machine's clock is used."""
    from botocore.credentials import CredentialProvider, RefreshableCredentials
    from botocore.session import Session

    clock = _KeyClock()

    def timed() -> dict[str, str]:
        keys = fetch()
        clock.start(keys.get("issued_at"))
        return keys

    class RoleKeys(RefreshableCredentials):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **{**kwargs, "time_fetcher": clock})

    class RoleProvider(CredentialProvider):
        METHOD = "tidewater-assume-role"

        def load(self) -> Any:
            return RoleKeys.create_from_metadata(metadata=timed(), refresh_using=timed, method=self.METHOD)

    botocore_session = Session()
    chain = botocore_session.get_component("credential_provider")
    chain.insert_before(chain.providers[0].METHOD, RoleProvider())  # first in line: always the role
    return botocore_session
