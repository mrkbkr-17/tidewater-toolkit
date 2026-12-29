"""serve.Door: what one tool may choose at its web server. Without a choice every tool answers as before, which
tests/test_serve_broken.py holds. Over a real connection on this machine; the tool is made up."""

from __future__ import annotations

import contextlib
import json
import threading

import pytest
from test_serve_broken import BODY, PLAN, Client, H, N, Tool
from tidewater_toolkit import serve
from tidewater_toolkit.serve import Door, Service


@contextlib.contextmanager
def served(door=None, tool=None):
    server = serve.make_server(Service(tool or Tool(), open=True), "127.0.0.1", 0, *([door] if door else []))
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        yield Client(server.server_address[:2]), server
    finally:
        server.shutdown()
        server.server_close()


def message(answer):
    return answer[0], json.loads(answer[2])["message"]


def test_a_slow_caller_is_told_so_only_when_the_tool_asks(monkeypatch):
    monkeypatch.setattr(serve, "BODY_SECONDS", 0.2)
    stalled = PLAN + b"Content-Length: 50\r\n\r\n{"
    with served(Door(answer_slow=True, words={"slow": "own words"})) as (client, _):
        assert message(client.ask(stalled)) == (408, "own words")
    with served() as (client, _):
        assert client.raw(stalled) == b""


class Count:
    def __init__(self):
        self.running, self.most, self.stopping = 0, 0, False

    def begin(self):
        if self.stopping:
            return False
        self.running += 1
        self.most = max(self.most, self.running)
        return True

    def end(self):
        self.running -= 1


class Planner(Tool):
    def __init__(self, count):
        self.count, self.seen = count, []

    def plan(self, body, person):
        self.seen.append(self.count.running)
        if body.get("name") == "break":
            raise RuntimeError
        return {"plan": body}


def test_changes_under_way_are_counted_and_refused_while_stopping():
    count = Count()
    tool = Planner(count)
    ask = PLAN + b"Content-Length: " + N + b"\r\n\r\n" + BODY
    broken = b'{"name":"break"}'
    with served(Door(changes=count), tool) as (client, _):
        assert client.ask(ask)[0] == 200
        assert client.ask(PLAN + b"Content-Length: " + str(len(broken)).encode() + b"\r\n\r\n" + broken)[0] == 500
        assert client.ask(b"GET /v1/health" + H + b"\r\n")[0] == 200
        assert client.ask(PLAN + b"Content-Length: 2\r\nContent-Length: 3\r\n\r\n{}")[0] == 400        # never begun
        count.stopping = True
        assert message(client.ask(ask)) == (503, serve.DOOR_WORDS["stopping"])
        assert client.ask(b"GET /v1/health" + H + b"\r\n")[0] == 200     # pages still answer
    assert tool.seen == [1, 1] and count.running == 0 and count.most == 1


def test_the_smaller_choices(capfd):
    class Pages(Tool):
        def page(self, key, query, person):
            return {"key": key, "n": float("nan")} if key == "odd" else {"key": key}
    lines = []
    door = Door(waiting=128, methods=("GET", "OPTIONS"), always_status=True, utf8_address=True, strict_answer=True,
                show_errors=False, log=lambda *line: lines.append(line), words={"answer": "not JSON", "method": "no such method"})
    name = "caf" + chr(0xe9)
    raw = f"/v1/pages/{name}".encode()
    with served(door, Pages()) as (client, server):
        assert server.request_queue_size == 128
        assert json.loads(client.ask(b"GET " + raw + H + b"\r\n")[2])["key"] == name
        assert message(client.ask(b"GET /v1/pages/odd" + H + b"\r\n")) == (500, "not JSON")
        assert client.ask(b"OPTIONS /v1/health" + H + b"\r\n")[0] == 405            # the service answers it
        assert message(client.ask(b"POST /v1/plan" + H + b"\r\n")) == (501, "no such method")
        assert client.raw(b"GET /v1/health\r\n\r\n").startswith(b"HTTP/1.0 200")
        try:
            raise ValueError("private")
        except ValueError:
            server.handle_error(None, ("127.0.0.1", 1))
    said = capfd.readouterr()
    assert said.out == "HTTP request failed\n" and "private" not in said.err
    assert ("GET", "/v1/pages/odd") in [line[:2] for line in lines]
    with served(None, Pages()) as (client, server):
        assert server.request_queue_size == 5
        assert json.loads(client.ask(b"GET " + raw + H + b"\r\n")[2])["key"] != name
        assert b"NaN" in client.ask(b"GET /v1/pages/odd" + H + b"\r\n")[2]


@pytest.mark.parametrize("name", serve.DOOR_WORDS)
def test_every_sentence_is_one_plain_line(name):
    assert serve.DOOR_WORDS[name].strip() and "\n" not in serve.DOOR_WORDS[name]
