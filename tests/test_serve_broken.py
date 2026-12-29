"""Broken requests to a tool's service, over a real connection: whatever arrives, the answer is a status and one plain
line in JSON, never an HTML page, a closed connection with no answer or a Python error's name, and the service goes on
answering. The tool is made up; nothing leaves this machine."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any

import pytest
from tidewater_toolkit import serve
from tidewater_toolkit.serve import Service


class Tool:
    def manifest(self) -> dict[str, Any]:
        return {"contract": "v1", "id": "demo", "name": "Demo", "version": "0.1.0"}

    def page(self, key: str, query: dict[str, str], person: Any) -> dict[str, Any]:
        raise serve.NotFound()

    def plan(self, body: dict[str, Any], person: Any) -> dict[str, Any]:
        return {"plan": body}


class Client:
    def __init__(self, address: tuple[str, int]) -> None:
        self.address = address

    def raw(self, data: bytes, wait: float = 5) -> bytes:
        with socket.create_connection(self.address, timeout=wait) as c:
            c.sendall(data)
            out = b""
            while chunk := c.recv(65536):
                out += chunk
        return out

    def ask(self, data: bytes) -> tuple[int, str, bytes]:
        out = self.raw(data)
        head, _, body = out.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/"), out[:200]
        return int(head.split()[1]), head.decode("latin-1"), body


@pytest.fixture(scope="module")
def client():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(serve, "BODY_SECONDS", 1)
        patch.setattr(serve, "DRAIN_SECONDS", 0.3)
        server = serve.make_server(Service(Tool(), open=True), "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        yield Client(server.server_address[:2])
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def no_thread_died(capfd):
    """A handler that fails prints its trace and closes the connection: none may, in any test here."""
    yield
    assert "Traceback" not in capfd.readouterr().err


def plain(doc: Any) -> None:
    assert set(doc) == {"status", "message"} and doc["status"] == "error", doc
    line = doc["message"]
    assert line.strip() and len(line) < 120 and "\n" not in line
    assert not any(word in line for word in ("Traceback", "Exception", "Error", "the tool failed")), line


H = b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
PLAN = b"POST /v1/plan" + H + b"Content-Type: application/json\r\n"
BODY = b'{"name":"a thing"}'
N = str(len(BODY)).encode()
RAW = {
    "two lengths": (PLAN + b"Content-Length: " + N + b"\r\nContent-Length: 2\r\n\r\n" + BODY, 400),
    "two lengths, the other way round": (PLAN + b"Content-Length: 2\r\nContent-Length: " + N + b"\r\n\r\n" + BODY, 400),
    "the same length twice": (PLAN + b"Content-Length: " + N + b"\r\nContent-Length: " + N + b"\r\n\r\n" + BODY, 200),
    "a zero before the length": (PLAN + b"Content-Length: 0" + N + b"\r\n\r\n" + BODY, 200),
    "a length of 5,000 digits": (PLAN + b"Content-Length: " + b"9" * 5000 + b"\r\n\r\n{}", 413),
    "a length in another script": (PLAN + b"Content-Length: \xb2\r\n\r\n{}", 400),
    "a body in chunks": (PLAN + b"Transfer-Encoding: chunked\r\n\r\n12\r\n" + BODY + b"\r\n0\r\n\r\n", 411),
    "chunks and a length": (PLAN + b"Transfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n{}", 411),
    "half an address": (b"GET http://[" + H + b"\r\n", 400),
    "half an address, to plan": (b"POST http://[" + H + b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}", 400),
    "two slashes": (b"GET //[" + H + b"\r\n", 404),
    "bytes that are not text": (b"GET /v1/pages/\xff\xfe\x1b[31m" + H + b"\r\n", 404),
    "an address over 64 KB": (b"GET /" + b"a" * 70_000 + H + b"\r\n", 414),
    "300 headers": (b"GET /v1/health" + H + b"A: b\r\n" * 300 + b"\r\n", 431),
    "a header over 64 KB": (b"GET /v1/health" + H + b"A: " + b"b" * 70_000 + b"\r\n\r\n", 431),
    "an unknown method": (b"FOO<b> /" + H + b"\r\n", 501),
    "OPTIONS": (b"OPTIONS *" + H + b"\r\n", 501),
    "HTTPS on this port": (b"\x16\x03\x01\x02\x00\x01\x00\r\n\r\n", 400),
    "one word": (b"GET\r\n\r\n", 400),
    "a version that is no number": (b"GET / HTTP/9.x\r\n\r\n", 400),
    "HTTP 2": (b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n", 505),
}


@pytest.mark.parametrize("what", RAW)
def test_a_broken_request_is_answered_in_json(client, what):
    data, expected = RAW[what]
    code, head, body = client.ask(data)
    doc = json.loads(body)
    assert code == expected, doc
    assert "Content-Type: application/json" in head and "X-Content-Type-Options: nosniff" in head
    assert "text/html" not in head and b"<" not in body
    if code == 200:
        assert doc == {"plan": {"name": "a thing"}}
    else:
        plain(doc)
    assert client.ask(b"GET /v1/health" + H + b"\r\n")[0] == 200


def test_the_service_itself_refuses_an_address_it_cannot_read():
    """No sockets: a tool or a test that calls handle gets the same 400, not the 500 of a failed tool."""
    service = Service(Tool(), open=True)
    for target in ("http://[", "//[", "//[::1/v1/health"):
        code, doc = service.handle("GET", target)
        assert code == 400 and doc == {"status": "error", "message": "the address could not be read"}, target


def test_head_gets_no_body(client):
    code, head, body = client.ask(b"HEAD /v1/health" + H + b"\r\n")
    assert code == 501 and body == b"" and "application/json" in head


def test_a_request_with_no_version_is_answered_as_before(client):
    assert json.loads(client.raw(b"GET /v1/health\r\n\r\n"))["status"] == "up"


@pytest.mark.parametrize("length,code", [(serve.MAX_BODY, 200), (serve.MAX_BODY + 1, 413), (5 * serve.MAX_BODY, 413)])
def test_the_caller_of_a_large_body_gets_its_answer(client, length, code):
    """The whole body is sent before the answer is read: a 413 written while the caller still sends can be lost."""
    body = b'{"name":"' + b"x" * (length - 11) + b'"}'
    got, _, text = client.ask(PLAN + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    assert (len(body), got) == (length, code)
    if got != 200:
        plain(json.loads(text))


def test_a_large_body_that_never_comes_is_still_answered(client):
    start = time.monotonic()
    code, _, text = client.ask(PLAN + b"Content-Length: " + str(serve.MAX_BODY + 1).encode() + b"\r\n\r\n")
    assert code == 413 and time.monotonic() - start < 3
    plain(json.loads(text))


def test_a_body_that_stalls_is_dropped(client, capfd):
    """Not held for good: after BODY_SECONDS (1 here) the connection is closed, with one line in the log."""
    start = time.monotonic()
    out = client.raw(PLAN + b"Content-Length: 500\r\n\r\n{", wait=10)
    assert out == b"" and time.monotonic() - start < 5
    assert "POST /v1/plan the body did not arrive" in capfd.readouterr().out
    assert client.ask(b"GET /v1/health" + H + b"\r\n")[0] == 200


@pytest.mark.parametrize("sent", [b"", b"{}", b'{"name"'])
def test_a_body_that_was_cut_off_never_reaches_the_tool(client, sent):
    """The caller says 500 bytes, sends a few and closes its side; {} alone would read as a whole request."""
    with socket.create_connection(client.address, timeout=5) as c:
        c.sendall(PLAN + b"Content-Length: 500\r\n\r\n" + sent)
        c.shutdown(socket.SHUT_WR)
        out = b""
        while chunk := c.recv(65536):
            out += chunk
    head, _, body = out.partition(b"\r\n\r\n")
    assert head.split()[1] == b"400" and "ended before" in json.loads(body)["message"]
    plain(json.loads(body))


@pytest.mark.parametrize("body", [b'{"name":"a","name":"b"}', b'{"plan":{"things":[{"id":1,"id":2}]}}'])
def test_a_body_that_says_one_thing_twice_is_refused(client, body):
    code, _, text = client.ask(PLAN + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    assert code == 400 and "twice" in json.loads(text)["message"]
    plain(json.loads(text))


def test_a_request_line_that_stalls_is_dropped(client):
    start = time.monotonic()
    assert client.raw(b"GET /v1/hea", wait=10) == b"" and time.monotonic() - start < 5


def test_callers_who_leave_early_do_not_stop_the_service(client):
    for data in (b"", b"GET", PLAN, PLAN + b"Content-Length: 500\r\n\r\n{", b"GET /v1/pages/overview" + H + b"\r\n"):
        with socket.create_connection(client.address, timeout=5) as c:
            c.sendall(data)
    time.sleep(0.05)
    assert client.ask(b"GET /v1/health" + H + b"\r\n")[0] == 200


def test_the_log_has_no_control_characters_and_stays_short(client, capfd):
    capfd.readouterr()
    client.ask(b"GET /v1/pages/\x1b[31m" + b"a" * 5000 + b"\xff?secret=1" + H + b"\r\n")
    out = ""
    for _ in range(100):  # the line is printed just before the answer, by the server's own thread
        if out := capfd.readouterr().out:
            break
        time.sleep(0.01)
    assert out.count("\n") == 1 and out.strip().isprintable() and out.isascii()
    assert len(out) < 150 and "secret" not in out and out.startswith("GET /v1/pages/?[31maaa")


def test_a_refused_request_is_in_the_log_too(client, capfd):
    capfd.readouterr()
    client.ask(b"\x16\x03\x01\x02\x00\x01\x00\r\n\r\n")
    client.ask(b"GET http://[" + H + b"\r\n")
    time.sleep(0.05)
    out = capfd.readouterr().out
    assert out.splitlines() == ["-  400", "GET http://[ 400"]


def test_an_answer_json_cannot_hold_is_still_an_answer():
    """A tool that leaves a date or a set in its page: the caller gets a plain 500, not a closed connection."""
    class Odd(Tool):
        def page(self, key: str, query: dict[str, str], person: Any) -> dict[str, Any]:
            return {"kind": "summary", "at": {1, 2}}

    server = serve.make_server(Service(Odd(), open=True), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        status, _, body = Client(server.server_address[:2]).ask(b"GET /v1/pages/things" + H + b"Connection: close\r\n\r\n")
    finally:
        server.shutdown()
        server.server_close()
    assert status == 500 and json.loads(body) == {"status": "error", "message": "the tool failed (TypeError)"}
