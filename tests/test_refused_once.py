"""A refused answer says each problem once: in problems, beside its field, and not again in the message."""

import json
import threading
import urllib.error
import urllib.request

import pytest
from tidewater_toolkit import serve
from tidewater_toolkit.cli import Refused
from tidewater_toolkit.serve import HttpError, Service, refused_message
from tidewater_toolkit.testing import SECRET, console_header

NOW = 1_800_000_000.0
ONE = {"name": "enter a name"}
THREE = {"name": "enter a name", "owner": "say who owns it", "size_gb": "give a whole number"}


class Tool:
    def manifest(self):
        return {"contract": "v1", "id": "demo", "name": "Demo", "version": "0.1.0"}

    def plan(self, body, person):
        if body.get("own"):
            raise HttpError(422, "the tool's own words", {"name": "enter a name"})
        raise Refused(body.get("problems", {}))

    def apply(self, body, person):
        raise Refused(THREE)

    def answer(self, need_id, body, person):
        raise Refused(ONE)


def svc(**kw):
    return Service(Tool(), SECRET, tool_id="demo", openapi_doc={}, clock=lambda: NOW, **kw)


def post(path, body=None):
    return svc().handle("POST", path, console_header(now=NOW, audience="demo"), json.dumps(body or {}).encode())


def said(doc, words):
    """How many times the words are said in the whole answer."""
    return json.dumps(doc).count(words)


def test_the_message_counts_the_problems_and_names_none():
    assert refused_message(ONE) == "This cannot go ahead yet: one thing needs changing first."
    assert refused_message(THREE) == "This cannot go ahead yet: 3 things need changing first."
    assert refused_message({"a": "x", "b": "y"}) == "This cannot go ahead yet: 2 things need changing first."


def test_a_blank_problem_is_not_counted_and_none_still_reads():
    assert refused_message({"name": "enter a name", "owner": "  "}).endswith("one thing needs changing first.")
    assert refused_message({}) == "This cannot go ahead yet."
    assert refused_message({"name": ""}) == "This cannot go ahead yet."
    assert refused_message(None) == "This cannot go ahead yet."


@pytest.mark.parametrize("problems", [ONE, THREE])
def test_a_refused_plan_says_each_problem_once(problems):
    code, doc = post("/v1/plan", {"problems": problems})
    assert code == 422 and doc["status"] == "refused"
    assert doc["problems"] == problems  # every reason is still there, under its field
    assert doc["message"] == refused_message(problems)
    for key, words in problems.items():
        assert said(doc, words) == 1
        assert words not in doc["message"]
        assert f"{key}:" not in doc["message"]  # no field key in front
    assert ";" not in doc["message"]


def test_apply_and_an_answer_to_a_need_say_it_once_too():
    code, doc = post("/v1/apply")
    assert code == 422 and doc["message"] == "This cannot go ahead yet: 3 things need changing first."
    assert all(said(doc, words) == 1 for words in THREE.values())
    code, doc = post("/v1/needs/n1/answer")
    assert code == 422 and doc == {"status": "refused", "problems": ONE,
                                   "message": "This cannot go ahead yet: one thing needs changing first."}


def test_a_refusal_with_no_problems_has_a_message():
    code, doc = post("/v1/plan", {"problems": {}})
    assert code == 422 and doc["message"] == "This cannot go ahead yet."


def test_a_tool_that_writes_its_own_422_keeps_its_words():
    code, doc = post("/v1/plan", {"own": True})
    assert code == 422 and doc == {"status": "error", "message": "the tool's own words", "problems": ONE}


def test_the_exception_and_the_command_line_are_as_before():
    # logs and tests read str(Refused); the command line prints its own list from problems
    assert str(Refused(THREE)) == "name: enter a name; owner: say who owns it; size_gb: give a whole number"


def test_said_once_over_a_real_connection():
    server = serve.make_server(svc(), "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/plan", method="POST",
                                     data=json.dumps({"problems": THREE}).encode(),
                                     headers={**console_header(now=NOW, audience="demo"),
                                              "Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        assert e.value.code == 422
        text = e.value.read().decode()
        doc = json.loads(text)
        assert doc["problems"] == THREE
        assert all(text.count(words) == 1 for words in THREE.values())
    finally:
        server.shutdown()
        server.server_close()
