"""Calls that time out or drop in the middle of an apply.

A lost reply leaves the question open whether the change was made, so every case is run both ways: the call never
arrived, or it was made and only the answer was lost. Whichever it was, the results say what is known, going on ends
where a clean run ends, and the undo leaves nothing behind. The last part uses real botocore clients against a small
server on this machine that drops connections; nothing leaves the machine.
"""

from __future__ import annotations

import copy
import socket
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from botocore.exceptions import (ClientError, ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError,
                                 ReadTimeoutError)
from tidewater_toolkit import aws, cli
from tidewater_toolkit.apply import NO_REPLY, make_call, may_be_made, method_name, run_calls
from tidewater_toolkit.plan import Call, PlanError
from tidewater_toolkit.s3compat import LOCALSTACK, Engine, Recipe
from tidewater_toolkit.s3compat.standin import StandInAccess, StandInS3

URL = "https://made-up.example.com"
NAME = "made-up-bucket"
RECIPE = Recipe(tags={"Owner": "pat"})
DROPS = [ReadTimeoutError(endpoint_url=URL), ConnectionClosedError(endpoint_url=URL),
         ConnectTimeoutError(endpoint_url=URL), EndpointConnectionError(endpoint_url=URL), ConnectionResetError("reset"),
         TimeoutError("timed out")]


def named(e):
    return type(e).__name__


def answer(code, status=400, retried=0):
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status, "RetryAttempts": retried}},
                       "PutThing")


class Shelf:
    """A made-up service: things with a value. drop: {call number from 1: (error, whether it was made first)}."""

    def __init__(self, drop=None):
        self.things, self.drop, self.n = {}, dict(drop or {}), 0

    def _call(self, change):
        self.n += 1
        error, arrived = self.drop.get(self.n, (None, True))
        if arrived:
            change()
        if error:
            raise error

    def put_thing(self, Name, Value):
        self._call(lambda: self.things.__setitem__(Name, Value))

    def delete_thing(self, Name):
        self._call(lambda: self.things.pop(Name, None))


CALLS = [Call("PutThing", {"Name": n, "Value": n.upper()}, "why", "shelf") for n in "abcd"]


def undo_of(call):
    return Call("DeleteThing", {"Name": call.parameters["Name"]}, "undo", "shelf")


# ------------------------------------------------------------ the loop every tool shares

@pytest.mark.parametrize("arrived", [False, True], ids=["never-arrived", "only-the-reply-lost"])
@pytest.mark.parametrize("at", [1, 2, 4])
@pytest.mark.parametrize("error", DROPS, ids=named)
def test_a_drop_is_recorded_as_open_then_a_resume_finishes_and_an_undo_clears(error, at, arrived):
    shelf, seen = Shelf({at: (error, arrived)}), []
    run = run_calls(CALLS, lambda _c: shelf, on_call=seen.append)
    assert not run.ok and run.unknown and run.code == named(error) and len(run.entries) == at
    assert seen == run.entries
    assert run.entries[-1] == {"operation": "PutThing", "ok": False, "error": named(error), "unknown": True}
    assert all(e == {"operation": "PutThing", "ok": True} for e in run.entries[:-1])
    assert run.touched(CALLS) == CALLS[:at]                # the open one too, none after it

    undone = copy.deepcopy(shelf)
    assert run_calls([undo_of(c) for c in reversed(run.touched(CALLS))], lambda _c: undone).ok
    assert undone.things == {}

    done = [c for c, e in zip(CALLS, run.entries) if e["ok"]]
    again = run_calls(CALLS, lambda _c: shelf, skip=lambda c: c in done)
    assert again.ok and not again.unknown and shelf.things == {n: n.upper() for n in "abcd"}
    assert again.touched(CALLS) == CALLS                  # an undo after a resume covers the first run as well


def test_a_refusal_is_not_open_and_an_undo_leaves_it_out():
    run = run_calls(CALLS, lambda _c: Shelf({1: (answer("AccessDenied", 403), False)}))
    assert run.entries == [{"operation": "PutThing", "ok": False, "error": "AccessDenied"}]
    assert not run.unknown and run.touched(CALLS) == []


@pytest.mark.parametrize("error, open_", [
    (answer("InternalError", 500), True), (answer("502", 502), True), (answer("504", 504), True),
    (answer("SlowDown", 503), False), (answer("Throttling", 400, retried=4), False),
    (answer("BucketAlreadyOwnedByYou", 409), False), (answer("BucketAlreadyOwnedByYou", 409, retried=1), True),
    (answer("NoSuchBucket", 404), False), (answer("NoSuchBucket", 404, retried=1), True),
    (answer("AccessDenied", 403, retried=1), False), (ValueError("a bug"), False),
    (aws.CallRefused("s3", "DeleteBucket"), False)], ids=str)
def test_which_failures_leave_it_open(error, open_):
    assert may_be_made(error) is open_


def test_a_later_answer_does_not_settle_a_try_whose_reply_was_lost():
    shelf = Shelf({1: (DROPS[0], True), 2: (answer("Throttling"), False)})
    run = run_calls(CALLS[:1], lambda _c: shelf, sleep=lambda _s: None, retry=lambda _c, code: code in NO_REPLY)
    assert run.code == "Throttling" and run.unknown
    shelf = Shelf({1: (DROPS[0], True)})
    run = run_calls(CALLS[:1], lambda _c: shelf, sleep=lambda _s: None, retry=lambda _c, code: code in NO_REPLY)
    assert run.ok and run.entries == [{"operation": "PutThing", "ok": True}] and shelf.n == 2


def test_a_lost_reply_is_not_tried_again_unless_the_tool_says_so():
    shelf = Shelf({1: (DROPS[0], True)})
    assert make_call(shelf, CALLS[0], sleep=lambda _s: pytest.fail("waited")) == "ReadTimeoutError"
    assert shelf.n == 1


def test_results_are_kept_when_the_next_client_cannot_be_made():
    shelf, seen = Shelf(), []

    def client_for(call):
        if call is CALLS[2]:
            raise aws.RoleSwitchFailed("arn:aws:iam::111122223333:role/made-up", DROPS[3])
        return shelf

    run = run_calls(CALLS, client_for, on_call=seen.append)
    assert [e["ok"] for e in run.entries] == [True, True, False] and seen == run.entries
    assert run.code == "RoleSwitchFailed" and not run.unknown and run.touched(CALLS) == CALLS[:2]


def test_the_open_call_is_said_in_plain_words():
    class Result:
        status, message, differences = "failed", "stopped", []
        calls = run_calls(CALLS, lambda _c: Shelf({1: (DROPS[0], True)})).entries

    assert "PutThing: no clear answer (ReadTimeoutError): it may have been made" in cli.result_text(Result())
    assert "may have been made" in aws.trouble_words("ReadTimeoutError")


# ------------------------------------------------------------ buckets on S3-compatible storage

class DroppingS3(StandInS3):
    """Drops one call: drop = (method, error, whether it was made first). Once."""

    drop = None

    def __getattribute__(self, name):
        real = super().__getattribute__(name)
        drop = super().__getattribute__("drop")
        if not drop or drop[0] != name:
            return real

        def dropped(**kw):
            self.drop = None
            if drop[2]:
                real(**kw)
            raise drop[1]
        return dropped


def engine(drop=None):
    s3 = DroppingS3(LOCALSTACK)
    s3.drop = drop
    return Engine(LOCALSTACK, StandInAccess(LOCALSTACK, s3), sleep=lambda _s: None), s3


def clean():
    e, s3 = engine()
    assert e.apply(e.plan_create(NAME, RECIPE))["ok"]
    return s3.buckets


def operations():
    return [c.operation for c in engine()[0].plan_create(NAME, RECIPE).calls]


def carry_on(e, s3, plan):
    """What a person does after a create that was cut off."""
    if NAME not in s3.buckets:
        return e.apply(plan)
    if "tagging" in s3.buckets[NAME]["settings"]:
        change = e.plan_change(NAME, RECIPE)
        assert change.refused is None
        return e.apply(change, change.confirm)      # the name, when versioning was on already and the clean-up rules were not
    return e.apply(plan, resume=True)


@pytest.mark.parametrize("arrived", [False, True], ids=["never-arrived", "only-the-reply-lost"])
@pytest.mark.parametrize("operation", operations())
def test_a_create_cut_off_anywhere_can_be_finished_and_then_removed(operation, arrived):
    e, s3 = engine((method_name(operation), DROPS[0], arrived))
    plan = e.plan_create(NAME, RECIPE)
    result = e.apply(plan)
    assert not result["ok"] and result["calls"][-1]["operation"] == operation
    assert result["failed"] == {"operation": operation, "code": "ReadTimeoutError", "unknown": True}

    if "tagging" in s3.buckets.get(NAME, {}).get("settings", {}):      # marked already: it can be removed as it is
        half, half_s3 = engine()
        half_s3.buckets = copy.deepcopy(s3.buckets)
        assert half.apply(half.plan_delete(NAME, NAME), typed=NAME)["gone"] is True

    assert carry_on(e, s3, plan)["ok"]
    assert s3.buckets == clean()
    assert e.apply(e.plan_delete(NAME, NAME), typed=NAME)["gone"] is True and s3.buckets == {}


@pytest.mark.parametrize("arrived", [False, True])
def test_a_delete_whose_reply_is_lost_says_whether_the_bucket_is_gone(arrived):
    e, s3 = engine()
    e.apply(e.plan_create(NAME, RECIPE))
    plan = e.plan_delete(NAME, NAME)
    s3.drop = ("delete_bucket", DROPS[1], arrived)
    result = e.apply(plan, typed=NAME)
    assert not result["ok"] and result["failed"]["unknown"] and result["gone"] is arrived
    if not arrived:
        assert e.apply(plan, typed=NAME)["gone"] is True


def test_a_delete_keeps_its_results_when_the_list_after_it_drops():
    e, s3 = engine()
    e.apply(e.plan_create(NAME, RECIPE))
    plan = e.plan_delete(NAME, NAME)
    s3.drop = ("list_buckets", DROPS[0], False)
    result = e.apply(plan, typed=NAME)
    assert result["ok"] and result["calls"] == [{"operation": "DeleteBucket", "ok": True}]
    assert result["gone"] is None and result["unread"] == "ReadTimeoutError"


def test_a_create_whose_read_back_drops_is_still_done():
    e, s3 = engine(("get_bucket_policy", DROPS[0], False))
    result = e.apply(e.plan_create(NAME, RECIPE))
    assert result["ok"] and {c["key"]: c["state"] for c in result["check"]}["tls_only"] == "not-read"


def in_use(**more):
    return {NAME: {"region": "us-east-1", "settings": {}, "objects": 0, "uploads": 0, **more}}


@pytest.mark.parametrize("buckets, why", [
    ({}, "no bucket"), (in_use(region="eu-west-1"), "another region"), (in_use(objects=1), "in use"),
    (in_use(uploads=1), "in use"), (in_use(settings={"tagging": [{"Key": "Owner", "Value": "sam"}]}), "in use"),
    (in_use(settings={"policy": '{"Statement": [{"Sid": "theirs"}]}'}), "in use"),
    (in_use(settings={"lifecycle": [{"ID": "theirs", "Status": "Enabled"}]}), "in use"),
    (in_use(settings={"tagging": [{"Key": "ManagedBy", "Value": "tidewater-buckets"}]}), "make a change plan")])
def test_resume_leaves_every_other_bucket_alone(buckets, why):
    e, s3 = engine()
    plan = e.plan_create(NAME, RECIPE)
    s3.buckets = copy.deepcopy(buckets)
    with pytest.raises(PlanError, match=why):
        e.apply(plan, resume=True)
    assert s3.buckets == buckets


@pytest.mark.parametrize("method", ["list_buckets", "get_bucket_location", "list_object_versions",
                                    "list_multipart_uploads", "get_bucket_tagging", "get_bucket_policy",
                                    "get_bucket_lifecycle_configuration"])
def test_resume_changes_nothing_when_it_cannot_look_first(method):
    e, s3 = engine()
    plan = e.plan_create(NAME, RECIPE)
    s3.buckets = in_use()
    s3.drop = (method, DROPS[0], False)
    with pytest.raises(PlanError, match="nothing was changed"):
        e.apply(plan, resume=True)
    assert s3.buckets == in_use()


def test_only_a_create_is_resumed():
    e, _ = engine()
    e.apply(e.plan_create(NAME, RECIPE))
    with pytest.raises(PlanError, match="only a create plan"):
        e.apply(e.plan_delete(NAME, NAME), typed=NAME, resume=True)


# ------------------------------------------------------------ real clients, a server that drops connections

@contextmanager
def server(*script):
    """A bucket maker on this machine. script: what it does with each request, the last one again for any more: "made"
    (makes it and answers), "cut" (makes it, then closes with no answer), "silent" (makes it, never answers)."""
    made, requests, stop = set(), [], threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_PUT(self):
            step = script[min(len(requests), len(script) - 1)]
            requests.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            again = self.path in made
            made.add(self.path)
            if step == "silent":
                stop.wait(10)
            if step != "made":
                self.close_connection = True
                return
            body = b"<Error><Code>BucketAlreadyOwnedByYou</Code><Message>x</Message></Error>" if again else b""
            self.send_response(409 if again else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", made, requests
    finally:
        stop.set()
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def real_run(url, monkeypatch, tries):
    import boto3
    from botocore.config import Config
    monkeypatch.setattr("botocore.endpoint.time.sleep", lambda _s: None)
    client = boto3.client("s3", region_name="us-east-1", endpoint_url=url, aws_access_key_id="testing",
                          aws_secret_access_key="testing", config=Config(
                              read_timeout=0.5, connect_timeout=2, proxies={}, s3={"addressing_style": "path"},
                              retries={"total_max_attempts": tries}))
    return run_calls([Call("CreateBucket", {"Bucket": NAME}, "why", "s3")], lambda _c: client)


@pytest.mark.parametrize("step, code", [("cut", "ConnectionClosedError"), ("silent", "ReadTimeoutError")])
def test_a_real_client_that_gets_no_answer_leaves_it_open(step, code, monkeypatch):
    with server(step) as (url, made, requests):
        run = real_run(url, monkeypatch, tries=1)
    assert run.code == code and run.unknown and made and len(requests) == 1


def test_a_real_client_told_already_there_by_its_own_second_try_leaves_it_open(monkeypatch):
    with server("cut", "made") as (url, _made, requests):
        run = real_run(url, monkeypatch, tries=3)
    assert len(requests) == 2 and run.code == "BucketAlreadyOwnedByYou" and run.unknown


def test_a_real_client_with_nobody_there(monkeypatch):
    with socket.socket() as held:                         # held but not listening: refuses, and nobody else can take it
        held.bind(("127.0.0.1", 0))
        run = real_run(f"http://127.0.0.1:{held.getsockname()[1]}", monkeypatch, tries=1)
    assert run.code == "EndpointConnectionError" and run.unknown
