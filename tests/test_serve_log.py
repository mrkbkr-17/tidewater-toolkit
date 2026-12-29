"""The log of a tool's service when several callers write at the same moment: every line goes out whole, in one write.
The tool is made up; nothing leaves this machine."""

from __future__ import annotations

import socket
import struct
import sys
import threading
import time
from typing import Any

import pytest
from tidewater_toolkit import serve
from tidewater_toolkit.serve import Service


class Log:
    """A log that keeps each write apart and lets the other callers go first after every one, as a busy machine may."""

    def __init__(self) -> None:
        self.writes: list[str] = []

    def write(self, text: str) -> int:
        if text:  # print also sends its empty end
            self.writes.append(text)
            time.sleep(0.002)
        return len(text)

    def flush(self) -> None:
        pass


class Tool:
    def manifest(self) -> dict[str, Any]:
        return {"contract": "v1", "id": "demo", "name": "Demo", "version": "0.1.0"}


def test_callers_at_the_same_moment_each_get_a_line_of_their_own(monkeypatch):
    log = Log()
    monkeypatch.setattr(sys, "stdout", log)
    start = threading.Barrier(8)

    def call(n: int) -> None:
        start.wait()
        for _ in range(5):
            serve._log_line("GET", f"/v1/pages/{n}?q=1", "the caller left before the answer")

    callers = [threading.Thread(target=call, args=(n,)) for n in range(8)]
    for c in callers:
        c.start()
    for c in callers:
        c.join()
    lines = "".join(log.writes).splitlines()
    assert sorted(lines) == sorted(f"GET /v1/pages/{n} the caller left before the answer" for n in range(8) for _ in range(5))


@pytest.fixture
def server():
    server = serve.make_server(Service(Tool(), open=True), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def until(log: Log) -> None:
    end = time.monotonic() + 5
    while not log.writes and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.05)  # anything written in pieces has its next piece by now


def test_an_answered_call_is_one_write(server, monkeypatch):
    log = Log()
    monkeypatch.setattr(sys, "stdout", log)
    with socket.create_connection(server.server_address[:2], timeout=5) as c:
        c.sendall(b"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        while c.recv(65536):
            pass
    until(log)
    assert log.writes == ["GET /v1/health 200\n"]


def test_a_call_that_broke_off_is_one_write(server, monkeypatch):
    """A caller who cuts the connection in the middle of the request line: Python's server says so in several lines."""
    log = Log()
    monkeypatch.setattr(sys, "stderr", log)
    c = socket.create_connection(server.server_address[:2], timeout=5)
    c.sendall(b"GET /v1/hea")
    time.sleep(0.05)
    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close with a reset
    c.close()
    until(log)
    assert len(log.writes) == 1, log.writes
    text = log.writes[0]
    assert "Exception occurred during processing of request from" in text and "ConnectionResetError" in text
    assert text.startswith("-" * 40 + "\n") and text.endswith("-" * 40 + "\n")
