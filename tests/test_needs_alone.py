"""The console's own header, for while no page is open: it reads GET /v1/needs and nothing else. Made-up data; no call to AWS."""

import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
from test_serve import NOW, Tool
from tidewater_toolkit import needs, pages, serve
from tidewater_toolkit.serve import PERSON_HEADER, HttpError, Person, Service, check_manifest, read_person, sign_alone, sign_person
from tidewater_toolkit.testing import SECRET, alone_header, console_header

PATH = "/v1/needs"
ITEM = {"id": "n1", "kind": "budget-likely", "title": "Over", "why": "Too much"}
ANSWER = {"items": [ITEM], "asked_aws": False, "read_at": "2027-01-15T08:00:00Z"}
YOU = {"asks_aws": False, "kinds": [{"key": "budget-likely", "name": "Likely over budget"}]}


class AloneTool(Tool):
    """The made-up tool with every address a tool can have; it keeps which of its methods were looked up."""

    def __init__(self, said=ANSWER):
        self.called, self.said = [], said

    def __getattribute__(self, name):
        value = object.__getattribute__(self, name)
        if name.startswith("_") or not callable(value):
            return value
        object.__getattribute__(self, "called").append(name)
        return value

    def needs_alone(self):
        return self.said

    def my_access(self, who):
        return {}

    unused = catalog = file_part = file_start = file_finish = file_stop = file_download = my_access


def service(tool=None, **kw):
    return Service(tool or AloneTool(), SECRET, tool_id="demo", openapi_doc={}, clock=lambda: NOW, **kw)


def alone(**kw):
    return alone_header(**{"now": NOW, "audience": "demo", **kw})


def signed(form="v1-needs", **claims):
    said = {"sub": "console", "aud": "demo", "iat": int(NOW), "exp": int(NOW) + 60, **claims}
    return {PERSON_HEADER: serve.sign_claims(SECRET, form, {k: v for k, v in said.items() if v is not None})}


ADDRESSES = [*serve.OPEN_PATHS, "/v1/status", "/v1/needs/n1/answer", "/v1/needs/n1", "/v1/agents", "/v1/pages/things", "/v1/forms/thing", "/v1/plan",
             "/v1/apply", serve.MY_ACCESS_PATH, serve.UNUSED_PATH, serve.CATALOG_PATH, serve.PIECE_PATH, *serve.FILE_CALLS, "/v1/settings",
             "/v1/setup/connect/pause", "/", "/v1/", "/elsewhere"]
OTHER_SPELLINGS = ["/v1/needs/", "/v1//needs", "/v1/needs?user=pat", "/v1/needs?", "/v1/needs#x", "/v1/%6eeds", "/V1/needs", "/v1/pages/../needs",
                   "http://demo/v1/needs", "/v1/needs/../apply", " /v1/needs", "http://["]


def test_it_reads_what_needs_somebody():
    s = service()
    assert s.handle("GET", PATH, alone()) == (200, ANSWER)
    assert s.handle("GET", PATH, {PERSON_HEADER.lower(): alone()[PERSON_HEADER]}) == (200, ANSWER)
    assert set(s.tool.called) == {"needs_alone"}


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "get"])
def test_every_other_address_and_method_is_refused_and_reaches_no_tool(method):
    s = service()
    for target in [*ADDRESSES, *OTHER_SPELLINGS, *([] if method == "GET" else [PATH])]:
        status, doc = s.handle(method, target, alone(), b'{"name": "x"}')
        assert (status, doc["message"]) == (403, serve.ALONE_ONLY), target
    assert set(s.tool.called) == {"needs_alone"}        # looked up to know that the tool has it


@pytest.mark.parametrize("more", [{"roles": ["admin"]}, {"roles": ["edw_admin"], "team": True}, {"team": True}, {"roles": []}, {"name": "Pat"},
                                  {"tool_roles": {"demo": "admin"}}, {"username": "hana.sato"}, {"sub": "pat"}, {"sub": None}, {"aud": None},
                                  {"aud": ""}, {"aud": "other"}, {"aud": ["demo"]}, {"iat": None}, {"exp": int(NOW) + 9999}, {"exp": int(NOW) - 60},
                                  {"iat": int(NOW) + 90, "exp": int(NOW) + 120}, {"exp": "soon"}])
def test_a_header_that_says_more_or_other_than_it_may_is_refused_everywhere(more):
    s = service()
    for target in (PATH, "/v1/status", "/v1/apply", "/v1/pages/things"):
        for method in ("GET", "POST"):
            assert s.handle(method, target, signed(**more), b"{}")[0] == 401, (method, target)
    assert set(s.tool.called) == {"needs_alone"}


def test_it_cannot_be_turned_into_a_persons_header_nor_a_persons_into_it():
    s = service()
    _form, body, seal = alone()[PERSON_HEADER].split(".")
    person = console_header(now=NOW, audience="demo", roles=["edw_admin"])[PERSON_HEADER].split(".")
    for value in (f"v1.{body}.{seal}", f"v1-needs.{person[1]}.{person[2]}", f"v1-needs.{body}.{person[2]}", f"v1-needs.{body}", "v1-needs", "v1-needs..",
                  f"V1-NEEDS.{body}.{seal}", f"v1-needs.{body}.{seal}.x", f"v1-needs.{body}.{seal}{chr(233)}", sign_alone("x" * 40, "demo", now=NOW)):
        for target in (PATH, "/v1/status"):
            assert s.handle("GET", target, {PERSON_HEADER: value})[0] == 401, value
    with pytest.raises(HttpError, match="not in the v1 form"):
        read_person(SECRET, alone()[PERSON_HEADER], NOW, "demo")
    assert set(s.tool.called) == {"needs_alone"}


def test_a_service_that_does_not_know_which_tool_it_is_takes_none():
    s = Service(AloneTool(), SECRET, clock=lambda: NOW)
    assert s.handle("GET", PATH, alone())[0] == s.handle("GET", PATH, alone(audience=""))[0] == 401


def test_a_tool_that_does_not_know_it_refuses_it_as_any_unknown_header():
    s = service(Tool())
    for target in (PATH, "/v1/status", "/v1/pages/things"):
        assert s.handle("GET", target, alone()) == s.handle("GET", target, {PERSON_HEADER: "v9.a.b"}) == (
            401, {"status": "error", "message": "the person header is missing or not in the v1 form"})


def test_a_tools_own_routes_and_person_check_are_never_reached():
    class Own(Service):
        def person(self, headers):
            raise AssertionError("asked for a person")

        def _route(self, *args):
            raise AssertionError("reached a route")

    s = Own(AloneTool(), SECRET, tool_id="demo", clock=lambda: NOW)
    assert s.handle("GET", PATH, alone())[0] == 200 and s.handle("POST", "/v1/unused", alone(), b"{}")[0] == 403


def test_people_get_what_they_got_before():
    before, now = service(Tool()), service()
    for headers in ({}, console_header(now=NOW, audience="demo"), console_header(now=NOW, audience="demo", roles=["admin"])):
        for target in (PATH, "/v1/needs?user=sam", "/v1/status", "/v1/plugin.json"):
            assert now.handle("GET", target, headers) == before.handle("GET", target, headers)
    assert "needs_alone" not in now.tool.called


def test_open_mode_checks_no_header_as_before():
    s = Service(AloneTool(), open=True)
    assert s.handle("GET", PATH, alone()) == s.handle("GET", PATH) == (200, {"items": [{"id": "n1", "for": "local"}]})


def test_over_a_real_connection_and_nothing_of_the_header_in_the_log(capfd):
    server = serve.make_server(service(), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    top = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(urllib.request.Request(top + PATH, headers=alone())) as r:
            assert json.load(r) == ANSWER
        for method, path, size, code in (("POST", "/v1/apply", 2, 403), ("PUT", serve.PIECE_PATH, serve.MAX_BODY + 1, 401)):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(urllib.request.Request(top + path, data=b"x" * size, headers=alone(), method=method))
            assert e.value.code == code
    finally:
        server.shutdown()
        server.server_close()
    log = "".join(capfd.readouterr())
    assert log.count(PATH) == 1 and "v1-needs" not in log


# ------------------------------------------------------------ the answer

def test_an_item_keeps_only_what_a_message_needs():
    item = pages.need("n1", "Over", "Too much", choices=[pages.choice("a", "A", "x"), pages.choice("b", "B", "y")], details="d", kind="budget-likely")
    at = datetime.fromtimestamp(NOW, timezone(timedelta(hours=2)))
    assert item["kind"] == "budget-likely" and needs.answer([item], asked_aws=False, read_at=at) == ANSWER
    assert needs.answer([{"id": "n2", "title": "No kind"}], asked_aws=True, read_at=None) == {
        "items": [{"id": "n2", "title": "No kind"}], "asked_aws": True, "read_at": None}
    assert "kind" not in pages.need("n1", "Over", "", action={"label": "Look"})
    with pytest.raises(ValueError):
        pages.need("n1", "Over", "", action={"label": "Look"}, kind="Over budget")
    with pytest.raises(needs.NeedsError):
        needs.answer([], asked_aws=False, read_at=datetime(2027, 1, 1))


@pytest.mark.parametrize("said", [None, [], {"items": []}, {**ANSWER, "asked_aws": "no"}, {**ANSWER, "items": None}, {**ANSWER, "read_at": 7},
                                  *({**ANSWER, "items": [{**ITEM, **bad}]} for bad in ({"id": ""}, {"id": 7}, {"title": None}, {"why": 7}, {"kind": "Two words"}))])
def test_a_tools_own_mistake_is_not_passed_on(said):
    status, doc = service(AloneTool(said)).handle("GET", PATH, alone())
    assert status == 500 and "is not right" in doc["message"] and "Too much" not in doc["message"]


def test_the_manifest_names_the_kinds():
    m = Tool().manifest()
    kind = YOU["kinds"][0]
    for good in (YOU, {"asks_aws": False, "kinds": []}, {**YOU, "asks_aws": True, "every_minutes": 1440}, {**YOU, "kinds": [{**kind, "one": "a", "many": "b"}]}):
        assert check_manifest({**m, "needs_you": good}) == []
    for bad in (None, [], {"kinds": []}, {"asks_aws": 1, "kinds": []}, {"asks_aws": False}, {**YOU, "asks_aws": True}, {**YOU, "every_minutes": 60},
                *({**YOU, "asks_aws": True, "every_minutes": n} for n in (5, True, "60", 60.0, 10081)), {**YOU, "kinds": [kind, kind]},
                *({**YOU, "kinds": [k]} for k in ("x", {"key": "a"}, {"name": "A"}, {**kind, "key": "Two words"}, {**kind, "name": " "}, {**kind, "name": "x" * 61},
                                                 {**kind, "one": 7}, {**kind, "colour": "red"}))):
        assert len(check_manifest({**m, "needs_you": bad})) == 1, bad


def test_signing_caps_the_time():
    value = sign_alone(SECRET, "demo", 99999, NOW)
    serve.check_alone(SECRET, value, NOW + 300, "demo")
    with pytest.raises(HttpError, match="expired"):
        serve.check_alone(SECRET, value, NOW + serve.MAX_PERSON_SECONDS + serve.CLOCK_SKEW + 1, "demo")
    assert sign_person(SECRET, Person("pat"), now=NOW).startswith("v1.") and value.startswith("v1-needs.")
