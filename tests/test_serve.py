"""The /v1/ service: person check, routing, plain errors, the HTTP server, OpenAPI."""

import base64
import errno
import hashlib
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest
from tidewater_toolkit import serve
from tidewater_toolkit.cli import Refused
from tidewater_toolkit.serve import HttpError, NotFound, Person, Service, read_person, sign_person
from tidewater_toolkit.testing import SECRET, console_header

NOW = 1_800_000_000.0


class Tool:
    def manifest(self):
        return {"contract": "v1", "id": "demo", "name": "Demo", "version": "0.1.0",
                "section": {"label": "Demo"},
                "tabs": [{"key": "demo", "label": "Demo",
                          "page": {"kind": "list", "source": "/v1/pages/things"}}],
                "request_types": [{"key": "thing", "form": "/v1/forms/thing"}]}

    def status(self):
        return {"tone": "ok", "line": "fine", "numbers": []}

    def needs(self, person, user):
        return [{"id": "n1", "for": user}]

    def answer(self, need_id, body, person):
        if need_id != "n1":
            raise NotFound()
        return {"picked": body.get("choice"), "by": person.id}

    def agents(self):
        return [{"key": "a"}]

    def page(self, key, query, person):
        if key == "boom":
            raise RuntimeError("secret detail")
        if key == "expired":
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "ExpiredToken", "Message": "secret detail"}}, "ListBuckets")
        return {"kind": "list", "key": key, "q": query}

    def form(self, key, query, person):
        return {"kind": "form", "key": key}

    def plan(self, body, person):
        if not body.get("name"):
            raise Refused({"name": "enter a name"})
        return {"plan": body, "roles": list(person.roles)}

    def apply(self, body, person):
        if "admin" not in person.roles:
            raise HttpError(403, "not yours")
        return {"status": "done"}


def svc(**kw):
    return Service(Tool(), SECRET, tool_id="demo", openapi_doc={"openapi": "3.1.0"}, clock=lambda: NOW, **kw)


def hdr(**kw):
    return console_header(now=NOW, audience="demo", **kw)


def test_person_header_round_trip_and_refusals():
    value = sign_person(SECRET, Person("pat", "Pat", ("reader",)), 60, NOW, "demo")
    assert read_person(SECRET, value, NOW, "demo") == Person("pat", "Pat", ("reader",))
    tampered = value[:-2] + ("AA" if not value.endswith("AA") else "BB")
    for bad, words in [("", "missing"), (tampered, "signature"), (sign_person("other" * 8, Person("p"), 60, NOW), "signature")]:
        with pytest.raises(HttpError, match=words) as e:
            read_person(SECRET, bad, NOW, "demo")
        assert e.value.status == 401
    with pytest.raises(HttpError, match="expired"):
        read_person(SECRET, value, NOW + 600, "demo")
    with pytest.raises(HttpError, match="another tool"):
        read_person(SECRET, value, NOW, "other")
    # the console cannot mint a long-lived header: the lifetime is capped
    long = sign_person(SECRET, Person("p"), 99999, NOW)
    with pytest.raises(HttpError, match="expired"):
        read_person(SECRET, long, NOW + serve.MAX_PERSON_SECONDS + serve.CLOCK_SKEW + 1)


def test_open_endpoints_need_no_person_and_the_rest_do():
    s = svc()
    assert s.handle("GET", "/v1/health") == (200, {"status": "up", "contract": "v1"})
    assert s.handle("GET", "/v1/plugin.json")[1]["id"] == "demo"
    assert s.handle("GET", "/v1/openapi.json")[1] == {"openapi": "3.1.0"}
    for path in ("/v1/status", "/v1/needs", "/v1/agents", "/v1/pages/things", "/v1/forms/thing"):
        assert s.handle("GET", path)[0] == 401
        assert s.handle("GET", path, hdr())[0] == 200
    assert s.handle("POST", "/v1/apply", {}, b"{}")[0] == 401


def test_routes():
    s = svc()
    assert s.handle("GET", "/v1/forms/thing", hdr())[1] == {"kind": "form", "key": "thing"}
    assert s.handle("GET", "/v1/status", hdr())[1] == {"tone": "ok", "line": "fine", "numbers": []}
    assert s.handle("GET", "/v1/needs?user=sam", hdr())[1] == {"items": [{"id": "n1", "for": "sam"}]}
    assert s.handle("GET", "/v1/needs", hdr())[1]["items"][0]["for"] == "pat"
    assert s.handle("POST", "/v1/needs/n1/answer", hdr(), b'{"choice": "a"}')[1] == {"picked": "a", "by": "pat"}
    assert s.handle("POST", "/v1/needs/n2/answer", hdr(), b"{}")[0] == 404
    assert s.handle("GET", "/v1/pages/things/one?x=1", hdr())[1] == {"kind": "list", "key": "things/one", "q": {"x": "1"}}
    assert s.handle("GET", "/v1/agents", hdr())[1] == {"agents": [{"key": "a"}]}
    assert s.handle("GET", "/v1/nothing", hdr())[0] == 404
    assert s.handle("GET", "/elsewhere")[0] == 404
    assert s.handle("GET", "/v1/plan", hdr())[0] == 405
    assert s.handle("POST", "/v1/status", hdr())[0] == 405


def test_plan_and_apply_errors_are_plain():
    s = svc()
    assert s.handle("POST", "/v1/plan", hdr(roles=["r"]), b'{"name": "x"}') == (200, {"plan": {"name": "x"}, "roles": ["r"]})
    code, doc = s.handle("POST", "/v1/plan", hdr(), b"{}")
    assert code == 422 and doc["problems"] == {"name": "enter a name"}
    assert s.handle("POST", "/v1/plan", hdr(), b"not json")[0] == 400
    assert s.handle("POST", "/v1/plan", hdr(), b"[1]")[0] == 400
    assert s.handle("POST", "/v1/apply", hdr(), b"{}")[0] == 403
    assert s.handle("POST", "/v1/apply", hdr(roles=["admin"]), b"{}") == (200, {"status": "done"})
    code, doc = s.handle("GET", "/v1/pages/boom", hdr())
    assert code == 500 and "secret detail" not in json.dumps(doc)
    code, doc = s.handle("GET", "/v1/pages/expired", hdr())
    assert code == 500 and doc["error"] == "aws-sign-in" and "sign-in has run out" in doc["message"]
    assert "An admin has to sign in" in doc["message"] and "aws sso" not in doc["message"]
    assert "secret detail" not in json.dumps(doc)


def test_open_mode_is_local_only():
    with pytest.raises(ValueError, match="token"):
        Service(Tool())
    s = Service(Tool(), open=True)
    assert s.handle("POST", "/v1/apply", {}, b"{}")[0] == 403  # the local person holds no roles
    assert s.handle("GET", "/v1/status")[0] == 200
    with pytest.raises(ValueError, match="this machine only"):
        serve.make_server(s, "0.0.0.0", 0)
    assert serve.is_loopback("127.0.0.1") and serve.is_loopback("::1") and serve.is_loopback("localhost")
    assert not serve.is_loopback("192.0.2.1")


JSON_TYPE = {"Content-Type": "application/json"}


@pytest.mark.parametrize("method,headers,code", [
    ("GET", {"Host": "127.0.0.1:21101"}, 200),
    ("GET", {"Host": "LOCALHOST"}, 200),
    ("GET", {"Host": "[::1]:21101"}, 200),
    ("GET", {"Host": "192.0.2.7:21101"}, 200),                      # the address it was told to listen on
    ("GET", {"Host": "192.0.2.8:21101"}, 403),
    ("GET", {"Host": "evil.example"}, 403),                         # a page whose name was pointed at this machine
    ("GET", {"Host": "127.0.0.1.evil.example"}, 403),
    ("GET", {"Host": "evil.example@127.0.0.1"}, 403),
    ("GET", {"Host": ""}, 403),
    ("GET", {"Host": "127.0.0.1:21101", "Origin": "http://evil.example"}, 403),
    ("GET", {"Host": "127.0.0.1:21101", "Origin": "null"}, 403),
    ("GET", {"Host": "127.0.0.1:21101", "Origin": "http://127.0.0.1:3000"}, 403),   # another program's page
    ("GET", {"Host": "127.0.0.1:21101", "Origin": "http://127.0.0.1:21101"}, 200),
    ("GET", {"Origin": "http://evil.example"}, 403),
    ("POST", {"Host": "127.0.0.1", **JSON_TYPE}, 200),
    ("POST", {"Host": "127.0.0.1", "content-type": "Application/JSON; charset=utf-8"}, 200),
    ("POST", {"Host": "127.0.0.1", "Content-Type": "text/plain"}, 415),             # what a page may send unasked
    ("POST", {"Host": "127.0.0.1"}, 415),
])
def test_open_mode_refuses_what_a_web_page_sends(method, headers, code):
    s = Service(Tool(), open=True, listens_on="192.0.2.7")
    target, body = ("/v1/status", b"") if method == "GET" else ("/v1/plan", b'{"name": "x"}')
    assert s.handle(method, target, headers, body)[0] == code


def test_with_a_token_any_address_may_be_used():
    """A console calls by the name it knows the tool by; the signed header is what counts there."""
    assert svc().handle("GET", "/v1/status", {**hdr(), "Host": "tool.example", "Origin": "http://console.example"})[0] == 200


def test_open_mode_over_a_real_connection_knows_the_address_it_listens_on():
    service = Service(Tool(), open=True)
    server = serve.make_server(service, "localhost", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        assert service.listens_on == "localhost"
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/plan"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(url, data=b"{}", headers={"Content-Type": "text/plain"}))
        assert e.value.code == 415
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(url, headers={"Host": "evil.example"}))
        assert e.value.code == 403
    finally:
        server.shutdown()
        server.server_close()


def test_token_file(tmp_path):
    p = tmp_path / "d" / "console.token"
    serve.make_token_file(p)
    token = serve.read_token(p)
    assert len(token) >= serve.MIN_TOKEN_CHARS and oct(p.stat().st_mode & 0o777) == "0o600"
    serve.make_token_file(p)  # again: kept as it is
    assert serve.read_token(p) == token
    os.chmod(p, 0o644)
    with pytest.raises(ValueError, match="readable by its owner only"):
        serve.read_token(p)
    short = tmp_path / "short"
    short.write_text("abc")
    os.chmod(short, 0o600)
    with pytest.raises(ValueError, match="too short"):
        serve.read_token(short)
    with pytest.raises(ValueError, match="no token file"):
        serve.read_token(tmp_path / "missing")


@pytest.mark.parametrize("links", [True, False])
def test_two_setups_at_once_keep_one_token(tmp_path, monkeypatch, links):
    """The other setup's token lands while ours is still being written: ours must not take its place."""
    from tidewater_toolkit import files

    p, other = tmp_path / "console.token", "the-other-setup's-made-up-token-" + "y" * 20
    sync = files._sync

    def meanwhile(fd):
        sync(fd)
        p.write_text(other)
        p.chmod(0o600)

    def no_links(*a):
        raise OSError(errno.EPERM, "no links here")

    if links:
        monkeypatch.setattr(files, "_sync", meanwhile)
    else:  # a disk without hard links: still one whole file, without the promise about the same moment
        monkeypatch.setattr(files.os, "link", no_links)
    serve.make_token_file(p)
    assert len(serve.read_token(p)) >= serve.MIN_TOKEN_CHARS and (serve.read_token(p) == other) is links
    assert [f.name for f in tmp_path.iterdir()] == ["console.token"]


def test_real_http_server():
    server = serve.make_server(svc(), "127.0.0.1", 0)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/v1/health") as r:
            assert json.load(r)["status"] == "up"
            assert r.headers["Cache-Control"] == "no-store"
        req = urllib.request.Request(f"{base}/v1/plan", data=b'{"name": "x"}', headers={**hdr(), "Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            assert json.load(r)["plan"] == {"name": "x"}
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{base}/v1/status")
        assert e.value.code == 401
        # The server rejects the declared length before reading any body.
        big = urllib.request.Request(f"{base}/v1/plan", method="POST",
                                     headers={**hdr(), "Content-Length": str(serve.MAX_BODY + 1)})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(big)
        assert e.value.code == 413
    finally:
        server.shutdown()
        server.server_close()


def test_manifest_check():
    assert serve.check_manifest(Tool().manifest()) == []
    bad = {"contract": "v2", "id": "", "menu": [], "section": {"label": ""},
           "tabs": [{"key": "t", "page": {}}], "request_types": [{"key": "r", "form": "/elsewhere"}]}
    problems = " | ".join(serve.check_manifest(bad))
    for words in ("contract must be", "id is missing", "one menu entry", "section must be",
                  "/v1/pages/ source", "/v1/forms/ address"):
        assert words in problems
    # A tab's own section is ignored now; a manifest without section uses the tool's name.
    old = Tool().manifest()
    del old["section"]
    old["tabs"][0]["section"] = "anywhere"
    assert serve.check_manifest(old) == []
    assert any("one menu entry" in p for p in serve.check_manifest({**Tool().manifest(), "sections": []}))
    asks = Tool().manifest()
    asks["tabs"][0]["page"]["kind"] = "query"
    assert serve.check_manifest(asks) == []


def test_manifest_check_home_lead():
    m = Tool().manifest()
    m["tabs"] = [*m["tabs"], {"key": "demo-overview", "label": "Overview",
                              "page": {"kind": "summary", "source": "/v1/pages/overview"}}]
    other = next(t["key"] for t in m["tabs"] if t["page"]["kind"] != "summary")
    assert serve.check_manifest({**m, "home": {}}) == []
    assert serve.check_manifest({**m, "home": {"lead": "demo-overview"}}) == []
    # An address (what dropped Redshift from the console's menu on 2026-12-17) or another shape is refused.
    for bad in ("/v1/home", ["overview"], None, 3):
        assert any("home must be an object" in p for p in serve.check_manifest({**m, "home": bad}))
    for lead in ("no-such-tab", 7, ["x"], other):
        assert any("home lead must name" in p for p in serve.check_manifest({**m, "home": {"lead": lead}}))


def test_openapi_lists_every_fixed_endpoint():
    doc = serve.openapi("Demo", "0.1.0", "d", {"type": "object"})
    assert doc["openapi"] == "3.1.0" and doc["x-contract"] == "v1"
    assert set(doc["paths"]) == {"/v1/health", "/v1/plugin.json", "/v1/openapi.json", "/v1/status", "/v1/needs",
                                 "/v1/needs/{id}/answer", "/v1/agents", "/v1/pages/{key}", "/v1/forms/{key}",
                                 "/v1/plan", "/v1/apply"}
    assert doc["paths"]["/v1/health"]["get"]["security"] == []
    assert doc["components"]["securitySchemes"]["person"]["name"] == serve.PERSON_HEADER


def test_person_roles_and_json():
    person = Person("example", roles=("reader",))
    assert person.has_any([])
    assert person.has_any(("writer", "reader"))
    assert not person.has_any(["writer"])
    assert person.to_dict() == {"id": "example", "name": "", "roles": ["reader"]}


class TestBadContent:
    """A bad length, person header or body is answered in plain words, over a real connection."""

    @pytest.fixture
    def ask(self):
        """Send one raw request to a real server, headers as given; the answer's status and document."""
        server = serve.make_server(svc(), "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

        def send(headers: bytes, body: bytes = b"{}"):
            with socket.create_connection(server.server_address, timeout=5) as s:
                s.sendall(b"POST /v1/plan HTTP/1.1\r\nHost: x\r\n" + headers + b"\r\n" + body)
                answer = s.makefile("rb").read()
            head, _, text = answer.partition(b"\r\n\r\n")
            return int(head.split()[1]), json.loads(text)

        yield send
        server.shutdown()
        server.server_close()

    @pytest.mark.parametrize("length", [b"abc", b"-1", b"+2", b"1_0", b"2.0", b"0x2", b"2, 2", b"\xb2"])
    def test_a_content_length_that_is_no_number_gets_400(self, ask, length):
        status, doc = ask(b"Content-Length: " + length + b"\r\n")
        assert status == 400 and doc["message"] == "the Content-Length header is not a whole number"

    def test_a_content_length_past_the_limit_gets_413_however_long(self):
        assert serve._length(None) == serve._length("") == serve._length("0" * 5000) == 0
        assert serve._length("0002") == 2 and serve._length(str(serve.MAX_BODY)) == serve.MAX_BODY
        for text in (str(serve.MAX_BODY + 1), "9" * 5000):
            assert serve._length(text) > serve.MAX_BODY

    def test_a_person_header_outside_ascii_gets_401(self, ask):
        good = sign_person(SECRET, Person("mia")).encode()
        for value in (good[:-1] + b"\xe9", b"v1.\xe9.abc", b"v1.a.\xe9"):
            status, doc = ask(serve.PERSON_HEADER.encode() + b": " + value + b"\r\nContent-Length: 2\r\n")
            assert status == 401 and doc["message"] == "the person header is malformed"

    def test_a_time_without_end_gets_401(self, ask):
        for field in ("iat", "exp"):
            claims = {"sub": "mia", "iat": int(time.time()), "exp": int(time.time()) + 60, "aud": "", field: float("inf")}
            value = serve.sign_claims(SECRET, serve.PERSON_FORM, claims).encode()
            status, doc = ask(serve.PERSON_HEADER.encode() + b": " + value + b"\r\nContent-Length: 2\r\n")
            assert status == 401 and doc["message"] == "the person header is malformed"

    def test_a_body_nested_too_deeply_gets_400(self, ask):
        body = b'{"a":' + b"[" * 200_000 + b"]" * 200_000 + b"}"
        header = hdr()[serve.PERSON_HEADER].encode()
        status, doc = ask(serve.PERSON_HEADER.encode() + b": " + header
                          + b"\r\nContent-Length: " + str(len(body)).encode() + b"\r\n", body)
        assert status == 400 and doc["message"] == "the body is not JSON"


class TestFilePiece:
    """PUT /v1/files/upload/part: a body of bytes, on that one address and only for a tool that takes it."""

    PIECE = b"\x00\xff" * 1_000_000      # over the 1 MB of every other address

    class Files(Tool):
        def file_part(self, query, body, person, headers):
            return {"status": "sent", "part": query["part"], "bytes": len(body), "by": person.id, "headers": sorted(headers)}

    @pytest.fixture
    def send(self):
        """Send one raw request to a real server whose tool takes pieces; length: what Content-Length says."""
        service = Service(self.Files(), SECRET, tool_id="demo", clock=lambda: NOW)
        server = serve.make_server(service, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

        def go(line, headers, body=b"", length=None):
            head = {**headers, "Content-Length": str(len(body) if length is None else length)}
            text = f"{line} HTTP/1.1\r\nHost: x\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head.items()) + "\r\n"
            with socket.create_connection(server.server_address, timeout=5) as s:
                s.sendall(text.encode() + body)
                s.shutdown(socket.SHUT_WR)
                answer = s.makefile("rb").read()
            top, _, doc = answer.partition(b"\r\n\r\n")
            return int(top.split()[1]), json.loads(doc)

        yield go
        server.shutdown()
        server.server_close()

    def test_a_piece_arrives_whole(self, send):
        status, doc = send("PUT /v1/files/upload/part?part=1", hdr(), self.PIECE)
        assert status == 200 and doc["bytes"] == len(self.PIECE) and doc["by"] == "pat" and doc["part"] == "1"
        assert serve.PERSON_HEADER.lower() not in doc["headers"]

    def test_the_limits(self, send):
        part = "PUT /v1/files/upload/part?part=1"
        assert send(part, hdr(), length=serve.MAX_PIECE + 1)[0] == 413
        assert send("POST /v1/plan", hdr(), length=serve.MAX_BODY + 1)[0] == 413
        assert send("POST /v1/files/upload/part", hdr(), length=serve.MAX_BODY + 1)[0] == 413
        assert send(part, {}, length=serve.MAX_PIECE)[0] == 401      # answered without waiting for the bytes
        status, doc = send(part, hdr(), b"abc", length=2_000_000)
        assert status == 400 and "ended before" in doc["message"]

    def test_a_refused_piece_sent_whole_still_gets_its_answer(self, send):
        """The files page and the guards for broken requests together: the caller sends it all before it reads."""
        part = "PUT /v1/files/upload/part?part=1"
        assert send(part, {}, b"x" * serve.MAX_PIECE)[0] == 401
        assert send(part, hdr(), b"x" * (serve.MAX_PIECE + 1))[0] == 413
        assert send(part, hdr(), b"x" * serve.MAX_PIECE)[1]["bytes"] == serve.MAX_PIECE
        assert send(part, {**hdr(), "Transfer-Encoding": "chunked"}, b"abc")[0] == 411
        assert send(part, {**hdr(), "content-length": "2"}, b"abc")[0] == 400      # two lengths that differ

    def test_the_sum_and_an_empty_piece(self):
        s = Service(self.Files(), SECRET, tool_id="demo", clock=lambda: NOW)
        good = base64.b64encode(hashlib.sha256(b"abc").digest()).decode()
        path = serve.PIECE_PATH + "?part=1"
        assert s.handle("PUT", path, {**hdr(), "x-tidewater-sha256": good}, b"abc")[0] == 200
        status, doc = s.handle("PUT", path, {**hdr(), serve.PIECE_SUM_HEADER: good}, b"abd")
        assert status == 400 and "send it again" in doc["message"]
        assert s.handle("PUT", path, hdr(), b"")[0] == 400
        assert s.handle("PUT", path, hdr(), b"x" * (serve.MAX_PIECE + 1))[0] == 413
        assert s.handle("POST", path, hdr(), b"abc")[0] == 405
        assert s.handle("PUT", path, {}, b"abc")[0] == 401

    def test_a_tool_without_it_is_as_before(self):
        s = svc()
        assert s.handle("PUT", serve.PIECE_PATH, hdr(), b"abc")[0] == 404
        assert s.body_limit("PUT", serve.PIECE_PATH) == serve.MAX_BODY


class TestFilesCalls:
    """The other calls of a files page, and a page that gets the request's headers."""

    CALLS = [("/v1/files/upload/start", "file_start"), ("/v1/files/upload/finish", "file_finish"),
             ("/v1/files/upload/stop", "file_stop"), ("/v1/files/download", "file_download")]

    class Files(Tool):
        def file_start(self, body, person, headers):
            return {"call": "file_start", "body": body, "by": person.id, "headers": headers}

        def file_finish(self, body, person, headers):
            return {"call": "file_finish", "body": body, "by": person.id, "headers": headers}

        def file_stop(self, body, person, headers):
            return {"call": "file_stop", "body": body, "by": person.id, "headers": headers}

        def file_download(self, body, person, headers):
            return {"call": "file_download", "body": body, "by": person.id, "headers": headers}

        def page_with_headers(self, key, query, person, headers):
            return {"kind": "files" if headers.get("x-tidewater-draws") == "files" else "list", "key": key,
                    "q": query, "by": person.id, "headers": headers}

    @pytest.fixture
    def service(self):
        return Service(self.Files(), SECRET, tool_id="demo", clock=lambda: NOW)

    @pytest.mark.parametrize("path, name", CALLS)
    def test_each_call_reaches_its_method(self, service, path, name):
        sent = {**hdr(), "X-Demo-Sign-In": "made-up"}
        assert service.handle("POST", path, sent, b'{"key": "a.csv"}') == (200, {
            "call": name, "body": {"key": "a.csv"}, "by": "pat", "headers": {"x-demo-sign-in": "made-up"}})
        assert service.handle("POST", path, {}, b"{}")[0] == 401
        assert service.handle("GET", path, hdr())[0] == 405
        assert service.handle("POST", path, hdr(), b"[1]")[0] == 400
        assert service.body_limit("POST", path) == serve.MAX_BODY
        assert svc().handle("POST", path, hdr(), b"{}")[0] == 404      # a tool without the method, as before

    def test_a_page_gets_the_headers(self, service):
        path = "/v1/pages/buckets/demo/files?prefix=a/"
        status, doc = service.handle("GET", path, {**hdr(), "X-Tidewater-Draws": "files"})
        assert status == 200 and doc == {"kind": "files", "key": "buckets/demo/files", "q": {"prefix": "a/"}, "by": "pat",
                                         "headers": {"x-tidewater-draws": "files"}}
        assert service.handle("GET", path, hdr())[1]["kind"] == "list"
        assert service.handle("GET", path, {"X-Tidewater-Draws": "files"})[0] == 401
        assert service.handle("POST", path, hdr(), b"{}")[0] == 405

    def test_the_page_builder_names_the_same_addresses(self):
        from tidewater_toolkit import pages
        up = pages.upload(True, "x", part_bytes=1, max_bytes=1)
        assert {up["start"], up["finish"], up["stop"], pages.download(60)["address"]} == set(serve.FILE_CALLS)


def test_the_names_from_before_they_were_public_still_work():
    assert (serve._sign, serve._b64, serve._unb64) == (serve.sign_claims, serve.to_base64url, serve.from_base64url)
    assert serve.from_base64url(serve.to_base64url(b"any \xff bytes")) == b"any \xff bytes"
