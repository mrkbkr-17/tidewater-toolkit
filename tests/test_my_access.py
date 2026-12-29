"""GET /v1/my-access: the tool learns who the person is in AWS from the signed header, on that call only. The people,
groups and tool are made up; nothing leaves this machine."""

import json
import threading
import urllib.error
import urllib.request

import pytest
from test_serve import NOW, Tool
from tidewater_toolkit import serve
from tidewater_toolkit.serve import AwsPerson, HttpError, Person, Service, check_manifest, read_aws_person, read_person
from tidewater_toolkit.testing import SECRET, console_header

HANA = AwsPerson("hana.sato", ("g-0example1", "g-0example2"), True)
PATH = "/v1/my-access"


class Recorder(Tool):
    """The made-up tool; it keeps what every method was given."""

    def __init__(self):
        self.given = []

    def __getattribute__(self, name):
        value = object.__getattribute__(self, name)
        if name.startswith("_") or not callable(value):
            return value

        def kept(*args):
            self.given.append((name, args))
            return value(*args)
        return kept


class AccessTool(Recorder):
    def my_access(self, who):
        return {"state": "ready", "as_of": "2027-01-15T08:00:00Z", "complete": who.groups_complete,
                "rows": [{"key": g} for g in who.groups] + ([{"key": who.username}] if who.username else [])}


def service(tool=None, **kw):
    return Service(tool or AccessTool(), SECRET, tool_id="demo", openapi_doc={}, clock=lambda: NOW, **kw)


def hdr(aws=HANA, **kw):
    return console_header(now=NOW, audience="demo", aws=aws, **kw)


def test_the_tool_gets_the_name_and_groups_and_nothing_else():
    s = service()
    status, doc = s.handle("GET", PATH, hdr())
    assert status == 200 and [r["key"] for r in doc["rows"]] == ["g-0example1", "g-0example2", "hana.sato"]
    assert s.tool.given == [("my_access", (HANA,))]
    # a query, a body and another header name no one else
    asked = s.handle("GET", PATH + "?username=luis.ortega&user=luis.ortega", {**hdr(), "X-Username": "luis.ortega"},
                     b'{"username": "luis.ortega"}')
    assert asked == (status, doc)
    assert s.handle("GET", PATH, hdr(AwsPerson(None, (), False)))[1]["rows"] == []


def test_a_header_that_is_not_right_is_refused_first():
    s = service()
    head, payload, sig = hdr()[serve.PERSON_HEADER].split(".")
    other = hdr(AwsPerson("luis.ortega", ("g-9",), True))[serve.PERSON_HEADER].split(".")[1]
    late = console_header(now=NOW - 1000, audience="demo", aws=HANA)
    for bad in ({}, {serve.PERSON_HEADER: f"{head}.{other}.{sig}"}, late, console_header("x" * 40, now=NOW, aws=HANA),
                console_header(now=NOW, audience="other", aws=HANA)):
        assert s.handle("GET", PATH, bad)[0] == 401
    assert s.handle("POST", PATH, hdr(), b"{}")[0] == 405
    assert s.tool.given == []


@pytest.mark.parametrize("aws", [
    None,                                                  # an older console: none of the fields
    AwsPerson("", (), True), AwsPerson(7, (), True), AwsPerson("two words", (), True), AwsPerson("hana.sato\n", (), True),
    AwsPerson("a" * 129, (), True),
    AwsPerson("hana.sato", ("g-1", 7), True), AwsPerson("hana.sato", ("",), True), AwsPerson("hana.sato", ("g\n1",), True),
    AwsPerson("hana.sato", ("g" * 257,), True),
    AwsPerson("hana.sato", (), None), AwsPerson("hana.sato", (), 1), AwsPerson("hana.sato", (), "true"),
    AwsPerson("hana.sato", tuple(f"g-{n:060}" for n in range(250)), True),   # signed, but over 16,384 characters
])
def test_fields_not_in_the_contracts_form_are_refused(aws):
    s = service()
    status, doc = s.handle("GET", PATH, hdr(aws))
    assert status == 403 and s.tool.given == []
    assert "hana" not in json.dumps(doc) and "g-" not in json.dumps(doc)


@pytest.mark.parametrize("change", [{"groups": "g-1"}, {"groups": None}, {"groups": {"g-1": 1}}])
def test_groups_must_be_a_list(change, monkeypatch):
    real = json.dumps
    monkeypatch.setattr(serve.json, "dumps", lambda d, **kw: real({**d, **change} if "sub" in d else d, **kw))
    value = hdr()
    monkeypatch.undo()
    with pytest.raises(HttpError, match="groups") as e:
        read_aws_person(SECRET, value[serve.PERSON_HEADER], NOW, "demo")
    assert e.value.status == 403


def test_a_tool_without_it_answers_as_before():
    s = service(Recorder())
    assert s.handle("GET", PATH, hdr()) == s.handle("GET", "/v1/nothing", hdr()) == (404, {"status": "error", "message": "nothing here"})
    assert s.handle("GET", PATH)[0] == 401


def test_open_mode_knows_no_one_in_aws():
    s = Service(AccessTool(), open=True)
    assert s.handle("GET", PATH, hdr())[0] == 403 and s.tool.given == []


OTHER_CALLS = [("GET", "/v1/health", b""), ("GET", "/v1/plugin.json", b""), ("GET", "/v1/openapi.json", b""),
               ("GET", "/v1/status", b""), ("GET", "/v1/needs", b""), ("GET", "/v1/needs?user=sam", b""),
               ("POST", "/v1/needs/n1/answer", b'{"choice": "a"}'), ("GET", "/v1/agents", b""),
               ("GET", "/v1/pages/things", b""), ("GET", "/v1/forms/thing", b""), ("POST", "/v1/plan", b'{"name": "x"}'),
               ("POST", "/v1/apply", b"{}"), ("GET", "/v1/my-access/more", b""), ("GET", "/v1/settings", b""),
               ("POST", "/v1/files/upload/start", b"{}"), ("PUT", "/v1/files/upload/part", b"x")]


def test_every_other_call_gives_a_person_without_a_role_no_more_than_before():
    before, now = service(Recorder()), service()      # a tool without My access; one with it, and the fields sent
    for method, path, body in OTHER_CALLS:
        assert now.handle(method, path, hdr(), body) == before.handle(method, path, hdr(None), body), path
    assert now.handle("POST", "/v1/apply", hdr(), b"{}")[0] == 403
    assert now.tool.given[:len(before.tool.given)] == before.tool.given and "hana" not in repr(now.tool.given)
    assert read_person(SECRET, hdr()[serve.PERSON_HEADER], NOW, "demo") == Person("pat", "Pat")


def test_a_service_that_refuses_people_without_a_role_still_answers_this_call():
    class Strict(Service):
        def person(self, headers):
            person = super().person(headers)
            if not person.roles:
                raise HttpError(403, "no role")
            return person

    s = Strict(AccessTool(), SECRET, tool_id="demo", openapi_doc={}, clock=lambda: NOW)
    assert s.handle("GET", PATH, hdr())[0] == 200
    assert s.handle("GET", PATH)[0] == 401
    for method, path, body in OTHER_CALLS:
        if path not in serve.OPEN_PATHS:
            assert s.handle(method, path, hdr(), body)[0] == 403, path


def test_over_a_real_connection_with_a_long_header_and_nothing_in_the_log(capfd):
    many = AwsPerson("hana.sato", tuple(f"g-0example{n:029}" for n in range(200)), False)
    server = serve.make_server(service(), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_address[1]}{PATH}"
    try:
        sent = hdr(many)
        assert 8_000 < len(sent[serve.PERSON_HEADER]) <= serve.MAX_MY_ACCESS_HEADER
        with urllib.request.urlopen(urllib.request.Request(address, headers=sent)) as r:
            assert len(json.load(r)["rows"]) == 201
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(address, headers=hdr(AwsPerson("not a name", ("g-1",), True))))
        assert e.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
    log = "".join(capfd.readouterr())
    assert log.count(PATH) == 2 and not any(word in log for word in ("hana", "g-", "not a name", "v1."))


def test_a_failure_names_no_one():
    class Broken(AccessTool):
        def my_access(self, who):
            raise RuntimeError(f"no row for {who.username}")

    assert "hana" not in repr(HANA) and "g-0" not in repr(HANA)
    status, doc = service(Broken()).handle("GET", PATH, hdr())
    assert status == 500 and "hana" not in json.dumps(doc)


def test_the_manifest_says_it_with_a_real_true():
    m = Tool().manifest()
    assert check_manifest({**m, "my_access": True}) == check_manifest({**m, "my_access": False}) == check_manifest(m) == []
    assert check_manifest({**m, "my_access": "yes"}) == ["my_access must be true or false"]
