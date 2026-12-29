"""GET /v1/catalog: the address, who gets it, the parts and the fixed fields. Made-up data; no call to AWS.

tests/catalog_examples/ has one example part for a table, one for a bucket and one for a database, for the tools to copy."""

import copy
import hashlib
import hmac
import json
from pathlib import Path

import pytest
from tidewater_toolkit import catalog
from tidewater_toolkit.serve import PERSON_HEADER, HttpError, Service, to_base64url, from_base64url
from tidewater_toolkit.testing import SECRET, console_header

NOW = 1_800_000_000.0
EXAMPLES = Path(__file__).parent / "catalog_examples"
TABLE, BUCKET, DATABASE = (json.loads((EXAMPLES / f"{n}.json").read_text(encoding="utf-8")) for n in ("table", "bucket", "database"))
NEVER = {"from": "redshift", "state": "never", "words": "Nothing was read yet.", "read_at": None, "next": None, "things": []}


def signed(*roles, **claims):
    """The header as the console signs it; claims: beside the toolkit's own, such as team."""
    header = console_header(roles=roles, now=NOW, audience="demo")[PERSON_HEADER]
    body = to_base64url(json.dumps({**json.loads(from_base64url(header.split(".")[1])), **claims}).encode())
    return {PERSON_HEADER: f"v1.{body}." + to_base64url(hmac.new(SECRET.encode(), f"v1.{body}".encode(), hashlib.sha256).digest())}


class Tool:
    def __init__(self, answer=None):
        if answer is not None:
            self.catalog = lambda person, after: answer(person, after) if callable(answer) else answer


def get(tool, headers=None, method="GET", query=""):
    service = Service(tool, SECRET, tool_id="demo", clock=lambda: NOW)
    return service.handle(method, "/v1/catalog" + query, signed(team=True) if headers is None else headers)


def part(where=(), value=None, base=TABLE):
    """An example part with one value changed, at a path such as ("things", 0, "name")."""
    doc = copy.deepcopy(base)
    at = doc
    for key in where[:-1]:
        at = at[key]
    if where:
        at[where[-1]] = value
    return doc


def many(n):
    return part(("things",), [{**TABLE["things"][0], "id": f"redshift:w/d/s.t{i}"} for i in range(n)])


@pytest.mark.parametrize("doc", [TABLE, BUCKET, DATABASE, NEVER, {**TABLE, "state": "failed", "words": "The last look did not work."}])
def test_a_right_part_comes_out_as_it_went_in(doc):
    assert catalog.check(doc) == doc
    assert get(Tool(doc)) == (200, doc)


def test_only_the_console_itself_and_its_admins_get_it():
    tool = Tool(TABLE)
    for headers in (signed(team=True), signed("house_admin", team=True), signed("edw_admin")):
        assert get(tool, headers)[0] == 200
    for headers in (signed("reader", team=False), signed("reader"), signed(), signed("edw_admin", team=False),
                    signed("reader", team="yes"), signed("reader", team=1)):
        status, doc = get(tool, headers)
        assert status == 403 and "sales.orders" not in json.dumps(doc)
    assert get(tool, {})[0] == 401
    assert Service(tool, open=True).handle("GET", "/v1/catalog")[0] == 200


def test_a_tool_without_a_list_and_another_method():
    assert get(Tool())[0] == 404
    assert get(Tool(TABLE), method="POST")[0] == 405


def test_the_parts_follow_each_other_and_the_tool_can_say_start_over():
    def answer(person, after):
        if after == "old":
            raise HttpError(409, "the list was read again; start over")
        return {None: part(("next",), "a b&c"), "a b&c": BUCKET}[after]
    assert get(Tool(answer))[1]["next"] == "a b&c"
    assert get(Tool(answer), query="?after=a%20b%26c") == (200, BUCKET)
    assert get(Tool(answer), query="?after=old")[0] == 409
    assert get(Tool(answer), query="?after=" + "x" * 501)[0] == 400


def test_a_next_that_never_ends_is_refused():
    status, doc = get(Tool(part(("next",), "again")), query="?after=again")
    assert status == 500 and "next is the same" in doc["message"]


def test_a_wrong_part_is_never_passed_on_and_no_value_is_repeated():
    status, doc = get(Tool(part(("things", 0, "owner"), "arn:aws:iam::111122223333:user/sam")))
    assert status == 500 and "thing 1, owner holds an ARN" in doc["message"]
    assert "111122223333" not in json.dumps(doc)


def test_null_is_not_known():
    row = {**TABLE["things"][0], "description": None, "owner": None, "rows": None, "bytes": None, "use": None}
    assert catalog.check(part(("things",), [row]))["things"] == [row]
    assert catalog.check(part(("things", 0, "use", "last"), None))["things"][0]["use"]["last"] is None


def test_the_limits_hold_at_their_edge():
    assert len(catalog.check(many(200))["things"]) == 200
    wide = part(("things", 0, "columns"), [[f"c{i}", "varchar", None] for i in range(1600)])
    assert len(catalog.check(wide)["things"][0]["columns"]) == 1600


def test_a_part_is_measured_as_the_service_sends_it():
    doc = many(200)
    for row in doc["things"]:
        row["description"] = chr(0xE9) * 900      # 2 bytes each in UTF-8, 6 as sent
    assert len(json.dumps(doc, ensure_ascii=False).encode()) < catalog.MAX_BYTES < catalog.size(doc)
    with pytest.raises(catalog.CatalogError, match="larger than 1,000,000 bytes"):
        catalog.check(doc)


T, U, D = ("things", 0), ("things", 0, "use"), ("things", 0, "use", "days", 0)


@pytest.mark.parametrize("doc, words", [
    (None, "must be an object"),
    ({k: v for k, v in TABLE.items() if k != "next"}, "has no next"),
    ({**TABLE, "account": "1"}, "a field too many"),
    (part(("state",), "off"), "state must be"),
    (part(("state",), []), "state must be"),
    (part(("state",), "failed") | {"words": ""}, "words must be a text"),
    (part(("words",), None), "words must be a text"),
    (part(("read_at",), "2026-12-24T06:00:00"), "read_at must be a time with its time zone"),
    (part(("read_at",), None), "do not fit the state"),
    (part(("state",), "never"), "do not fit the state"),
    (part(("from",), "Redshift"), "short key"),
    (part(("next",), ""), "next must be a text"),
    (part(("next",), 2), "next must be a text"),
    ({**TABLE, "things": [], "next": "x"}, "next must be null"),
    (part(("things",), {}), "things must be a list"),
    (many(201), "more than 200 entries"),
    (part(("things",), TABLE["things"] * 2), "the same id twice"),
    (part(("things",), ["x"]), "thing 1 must be an object"),
    (part((*T, "sql"), "select 1"), "a field too many"),
    (part((*T, "id"), "s3:x"), "id must start with"),
    (part((*T, "kind"), "index"), "kind must be one of"),
    (part((*T, "kind"), []), "kind must be one of"),
    (part((*T, "name"), " "), "name must be a text"),
    (part((*T, "name"), "x" * 301), "longer than 300"),
    (part((*T, "description"), "a\nb"), "cannot be shown"),
    (part((*T, "description"), f"a{chr(0x202E)}b"), "cannot be shown"),
    (part((*T, "description"), f"a{chr(0xD800)}b"), "cannot be shown"),
    (part((*T, "description"), ""), "description must be a text"),
    (part((*T, "facts"), [["Files", "1"]] * 9), "more than 8"),
    (part((*T, "facts"), [["Files"]]), "facts 1 must be"),
    (part((*T, "facts"), [["Files", 3]]), "facts 1, value must be a text"),
    (part((*T, "columns"), [["c", "int", None]] * 1601), "more than 1600"),
    (part((*T, "columns"), [["c", "int"]]), "columns 1 must be"),
    (part((*T, "columns"), ["abc"]), "columns 1 must be"),
    (part((*U, "last"), "today"), "use, last must be a time"),
    (part((*U, "text"), "select 1"), "use has a field too many"),
    (part((*U, "days"), TABLE["things"][0]["use"]["days"][:1] * 2), "the same day twice"),
    (part((*D, "people"), [["Sam O.", 1], ["Sam O.", 2]]), "the same name twice"),
    (part((*D, "people"), [["Sam O.", 0]]), "queries must be a whole number, 1 or more"),
    (part((*D, "programs"), 21), "queries must hold everything"),
    (part((*U, "together"), [[f"redshift:{i}", 1] for i in range(6)]), "more than 5"),
    (part((*U, "together"), [["s3:x", 1]]), "together 1, id must start with"),
    (part((*U, "together"), [[TABLE["things"][0]["id"], 1]]), "the same id twice")]
    + [(part((*T, "rows"), v), "rows must be a whole number") for v in (-1, 1.5, "3", True, 2 ** 53, float("nan"))]
    + [(part((*D, "day"), v), "day must be a day in UTC") for v in ("20261223", "2026-02-30", "2026-12-23T00:00", None)]
    + [(part((*T, "url"), v), "url must be") for v in ("https://example.com", "//example.com", "/\\example.com", None)])
def test_what_is_refused(doc, words):
    with pytest.raises(catalog.CatalogError, match=words):
        catalog.check(doc)
