"""Apply: make a plan's calls in order, record each result, and stop at the first failure.

The runner makes only the calls it is given and retries only the error codes the tool names as
safe to wait out (for example a resource made a moment ago that is not visible yet). What to check
before and what to read back after are the tool's own; the kit holds the loop every tool shares.

A call whose reply is lost (timed out, connection dropped) may have been made all the same. Its entry says so
("unknown"), so nobody reads it as "nothing happened": an undo covers it, and a resume makes it again.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .files import NotSaved, reason
from .plan import Call

RETRIES = 5
WAIT_SECONDS = 1.5
# Some services refuse a request signed at the wrong time with the code for a wrong secret key; only the message's
# first words tell them apart ("Signature expired: ...", "Signature not yet current: ...").
_SIGNATURE_CODES = ("SignatureDoesNotMatch", "InvalidSignatureException")
_WRONG_TIME = re.compile(r"\s*Signature (expired|not yet current)\b")
WRONG_CLOCK = "RequestTimeTooSkewed"       # AWS's own code for it, where a service has one (S3)
# No answer came back (botocore's and Python's exception names). The two that mean "never connected" are here too:
# botocore tries a call several times by itself and raises only the last error, so an earlier try may have arrived.
NO_REPLY = frozenset({"ReadTimeoutError", "ConnectTimeoutError", "EndpointConnectionError", "ConnectionClosedError",
                      "HTTPClientError", "ResponseStreamingError", "IncompleteReadError", "ProxyConnectionError",
                      "SSLError", "ConnectionError", "TimeoutError"})
_SERVER_BROKE = (500, 502, 504)            # an answer, but not one that says whether the change was made
# Capitals that boto3 keeps together: a plural (ListWebACLs -> list_web_acls) and three names AWS writes its own way.
_ONE_WORD = re.compile(r"[A-Z]{2,}s(?![a-z])|OTel|WhatsApp|iSCSI")
_NEW_WORD = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# After botocore's own second try, these can be the first try's doing: made already, or gone already.
_OWN_DOING = re.compile(r"Already|Exists|Duplicate|InUse|Conflict|NotFound|NoSuch")


def method_name(operation: str) -> str:
    """The boto3 method for an AWS operation name: PutBucketPolicy -> put_bucket_policy, ModifyDBInstance ->
    modify_db_instance."""
    one_word = _ONE_WORD.sub(lambda m: m[0].capitalize(), operation)
    return _NEW_WORD.sub("_", one_word).lower()


def error_code(e: BaseException) -> str:
    """AWS's error code for a failed call (or the error's type), short enough to show and log. A signature refused
    for its time is WRONG_CLOCK in every service, so nobody is told that their secret key is wrong."""
    response = getattr(e, "response", None)
    if isinstance(response, dict):
        error = response.get("Error", {})
        code = str(error.get("Code") or type(e).__name__)[:60]
        return WRONG_CLOCK if code in _SIGNATURE_CODES and _WRONG_TIME.match(str(error.get("Message"))) else code
    return type(e).__name__


def may_be_made(e: BaseException) -> bool:
    """Whether a failed call may have been made all the same: its reply was lost, the server broke while answering, or
    botocore tried again by itself and was told that the thing is there (or gone) already."""
    response = getattr(e, "response", None)
    if isinstance(response, dict):
        meta = response.get("ResponseMetadata") or {}
        if meta.get("HTTPStatusCode") in _SERVER_BROKE:
            return True
        return bool(meta.get("RetryAttempts") and _OWN_DOING.search(error_code(e)))
    return any(kind.__name__ in NO_REPLY for kind in type(e).__mro__)


def make_call(client: Any, call: Call, sleep: Callable[[float], None] = time.sleep,
              retry: Callable[[Call, str], bool] | None = None, retries: int = RETRIES,
              wait: float = WAIT_SECONDS) -> str | None:
    """Make one call. Returns None, or the error code it stopped on. retry(call, code) says
    whether a failure may be waited out and tried again. Name a code in NO_REPLY there only for a call that
    does no harm when it is made twice."""
    return _make_call(client, call, sleep, retry, retries, wait)[0]


def _make_call(client: Any, call: Call, sleep: Callable[[float], None], retry: Callable[[Call, str], bool] | None,
               retries: int = RETRIES, wait: float = WAIT_SECONDS) -> tuple[str | None, bool]:
    """make_call, and whether the failed call may have been made. Once one try may have been, only a success settles it."""
    unknown = False
    for attempt in range(retries):
        try:
            getattr(client, method_name(call.operation))(**call.parameters)
            return None, False
        except Exception as e:  # botocore's ClientError, connection errors, a refused call
            code = error_code(e)
            unknown = unknown or may_be_made(e)
            if retry is not None and retry(call, code) and attempt < retries - 1:
                sleep(wait)
                continue
            return code, unknown
    return "retries-exhausted", unknown  # pragma: no cover


@dataclass
class CallRun:
    """What happened to each call: {"operation", "ok", "error"?, "skipped"?, "unknown"?}, in order. unknown is there (True)
    only on a failed call that may have been made all the same."""

    entries: list[dict[str, Any]] = field(default_factory=list)
    failed: str | None = None      # the operation it stopped on
    code: str | None = None        # and its error code
    unsaved: str | None = None     # why on_call could not keep an entry (a full disk), the first time

    @property
    def ok(self) -> bool:
        """Report whether the run ended without a failed call."""
        return self.failed is None

    @property
    def unknown(self) -> bool:
        """Whether the call it stopped on may have been made all the same: look before trying again."""
        return bool(self.entries and self.entries[-1].get("unknown"))

    def touched(self, calls: Iterable[Call]) -> list[Call]:
        """Of the calls given to run_calls, those an undo must cover: made, made in an earlier run (skipped), or
        perhaps made (unknown). In the order they were made; undo them from the last to the first."""
        return [c for c, entry in zip(calls, self.entries) if entry["ok"] or entry.get("unknown")]


def run_calls(calls: Iterable[Call], client_for: Callable[[Call], Any], *,
              skip: Callable[[Call], bool] | None = None, sleep: Callable[[float], None] = time.sleep,
              retry: Callable[[Call, str], bool] | None = None,
              on_call: Callable[[dict[str, Any]], None] | None = None) -> CallRun:
    """Make the calls in order. skip(call) marks a call already done (for example on a resume).
    on_call gets each entry as it is recorded, for live progress. When it cannot write it down (an OSError: the disk is
    full or read-only), the run goes on, since stopping would leave the plan half made; every entry is still in the run
    returned, and unsaved says why. A tool that must keep a file calls files.check_save before this.
    A client that cannot be made (the role switch fails, no network) is a failed call like any other, so what was done
    before it is kept."""
    run = CallRun()
    for call in calls:
        if skip is not None and skip(call):
            entry: dict[str, Any] = {"operation": call.operation, "ok": True, "skipped": True}
        else:
            try:
                client = client_for(call)
            except Exception as e:  # nothing of this call was sent
                code, unknown = error_code(e), False
            else:
                code, unknown = _make_call(client, call, sleep, retry)
            entry = {"operation": call.operation, "ok": code is None}
            if code:
                entry["error"] = code
            if unknown:
                entry["unknown"] = True
        run.entries.append(entry)
        if on_call:
            try:
                on_call(entry)
            except OSError as e:
                run.unsaved = run.unsaved or (str(e) if isinstance(e, NotSaved) else reason(e))
        if not entry["ok"]:
            run.failed, run.code = call.operation, entry["error"]
            break
    return run
