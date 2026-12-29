"""GET /v1/unused: the address, the fixed fields and the fingerprint. Made-up data; no call to AWS."""

import hashlib
import hmac
import json

import pytest
from tidewater_toolkit import costs, serve, unused
from tidewater_toolkit.serve import HttpError, Service
from tidewater_toolkit.testing import SECRET, console_header

NOW = 1_800_000_000.0
DISK = "arn:aws:ec2:us-east-1:111122223333:volume/vol-1"


def thing(**more):
    return {"id": "ec2:vol-1", "same_as": [unused.same_as(DISK)], "name": "old disk", "kind": "Disk", "why": "Attached to nothing",
            "region": "us-east-1", "project": None, "owner": "Sam O.", "amount": "16.00", "url": "/ec2/disks", **more}


def listed(*things, **more):
    return {"from": "ec2", "state": "ok", "words": "", "read_at": "2026-12-24T11:10:00+00:00", "things": list(things), **more}


NEVER = {"from": "ec2", "state": "never", "words": "Nothing was looked at yet.", "read_at": None, "things": []}


class Tool:
    def __init__(self, answer=None):
        if answer is not None:
            self.unused = lambda person: answer(person) if callable(answer) else answer


def get(tool, headers=None, method="GET"):
    service = Service(tool, SECRET, tool_id="demo", clock=lambda: NOW)
    return service.handle(method, "/v1/unused", console_header(now=NOW, audience="demo") if headers is None else headers)


def test_the_address_answers_the_list_only_to_the_signed():
    assert get(Tool(listed(thing()))) == (200, listed(thing()))
    assert get(Tool(NEVER)) == (200, NEVER)
    assert get(Tool(NEVER), {})[0] == 401
    assert get(Tool(NEVER), method="POST")[0] == 405
    assert get(Tool())[0] == 404


def test_the_tool_is_told_who_asks_and_may_refuse():
    def answer(person):
        raise HttpError(403, f"not for {person.id}")
    assert get(Tool(answer)) == (403, {"status": "error", "message": "not for pat"})


def test_a_wrong_list_is_never_passed_on_and_no_value_is_repeated():
    status, doc = get(Tool(listed(thing(owner="arn:aws:iam::111122223333:user/sam"))))
    assert status == 500 and "thing 1, owner holds an ARN" in doc["message"]
    assert "111122223333" not in json.dumps(doc)


def test_the_fingerprint_is_the_one_costs_gives_awss_rows():
    assert unused.same_as(DISK) == hashlib.sha256(DISK.encode()).hexdigest()[:16]
    for wrong in ("vol-1", "", None):
        with pytest.raises(unused.UnusedError):
            unused.same_as(wrong)


def test_null_is_not_known():
    row = thing(region=None, project=None, owner=None, amount=None, url=None)
    assert unused.check(listed(row))["things"] == [row]


def test_the_mark_tells_the_same_account_or_not_and_holds_no_number():
    one = unused.account_mark("111122223333")
    assert unused.account_mark("111122223333") == one                # remembered while the service runs
    unused._new_mark.cache_clear()
    again = unused.account_mark("111122223333")                      # as another tool, or after a restart
    mine, other = costs.fingerprint("111122223333"), costs.fingerprint("444455556666")
    assert one != again and unused.same_account(one, mine) and unused.same_account(again, mine)
    assert not unused.same_account(one, other) and not unused.same_account("1.x.y", mine)
    # nothing in it is a quick fingerprint of the number, with or without the random part
    _, salt, result = one.split(".")
    quick = [hashlib.sha256(v).hexdigest() for v in (b"111122223333", mine.encode(), bytes.fromhex(salt) + b"111122223333",
                                                     bytes.fromhex(salt) + mine.encode())]
    assert "111122223333" not in one and not any(result in q for q in quick)
    for wrong in ("11112222333", "1111-2222-3333", 111122223333, "", None):
        with pytest.raises(unused.UnusedError) as e:
            unused.account_mark(wrong)
        assert "1111" not in str(e.value)


def test_a_list_may_say_its_account_and_an_older_one_does_not():
    mark = unused.account_mark("111122223333")
    assert unused.check(listed(thing(), account=mark)) == listed(thing(), account=mark)
    assert get(Tool(listed(thing(), account=mark))) == (200, listed(thing(), account=mark))
    assert unused.check(listed(account=None)) == unused.check(listed()) == listed()
    status, doc = get(Tool(listed(account="111122223333")))
    assert status == 500 and "account must be a mark" in doc["message"] and "111122223333" not in json.dumps(doc)


KEY = "k" * 43


def brings(**claims):
    """The console's signed header with these claims beside the usual ones."""
    header = console_header(now=NOW, audience="demo")
    name, value = next(iter(header.items()))
    payload = {**json.loads(serve.from_base64url(value.split(".")[1])), **claims}
    body = serve.to_base64url(json.dumps(payload).encode())
    return {name: f"v1.{body}.{serve.to_base64url(hmac.new(SECRET.encode(), f'v1.{body}'.encode(), hashlib.sha256).digest())}"}


def test_with_the_consoles_key_no_mark_can_be_tried_back():
    status, doc = get(Tool(listed(thing())), brings(list_key=KEY))
    (made,) = doc["things"][0]["same_as"]
    assert status == 200 and doc["key"] == unused.key_name(KEY) and unused.check(doc) == doc
    assert made == unused.keyed_mark(KEY, unused.same_as(DISK)) and made not in (unused.same_as(DISK), unused.keyed_mark("n" * 43, unused.same_as(DISK)))
    assert unused.same_as(DISK) not in json.dumps(doc) and KEY not in json.dumps(doc)
    assert {**doc["things"][0], "same_as": thing()["same_as"]} == thing()            # nothing else changes
    with pytest.raises(unused.UnusedError):
        unused.with_key(doc, KEY)
    assert get(Tool(NEVER), brings(list_key=KEY)) == (200, {**NEVER, "key": unused.key_name(KEY)})


def test_a_thing_may_say_its_kind_of_saving_and_how_sure():
    said = unused.check(listed(thing(saving="nights", sure="likely")))["things"][0]
    assert (said["saving"], said["sure"]) == ("nights", "likely")
    assert unused.check(listed(thing(saving=None, sure=None))) == unused.check(listed(thing()))         # not said: not in the answer


@pytest.mark.parametrize("wrong", ["", "k" * 42, "k" * 44, "k" * 42 + "=", "é" * 43, None, 5, [KEY]])
def test_a_damaged_key_gives_no_list_and_is_not_repeated(wrong):
    status, doc = get(Tool(listed(thing())), brings(list_key=wrong))
    assert status == 400 and "damaged" in doc["message"] and "kkk" not in json.dumps(doc)


@pytest.mark.parametrize("doc, words", [
    (None, "must be an object"),
    ({k: v for k, v in listed().items() if k != "state"}, "has no state"),
    (listed(size=1), "a field too many"), (listed(account="1"), "account must be a mark"), (listed(account=1), "account must be a mark"),
    (listed(key=KEY), "never the key"), (listed(key=1), "never the key"),
    (listed(state="off"), "state must be"),
    (listed(words="x"), "words must be empty"),
    (listed(state="failed"), "words must be a text"),
    (listed(read_at="2026-12-24T11:10:00"), "time zone"),
    (listed(read_at=None), "do not fit the state"),
    ({**NEVER, "things": [thing()]}, "do not fit the state"),
    (listed(**{"from": "EC2"}), "short key"),
    (listed(thing(), thing()), "the same id"),
    (listed(*[thing()] * 2001), "more than 2000"),
    (listed({k: v for k, v in thing().items() if k != "amount"}), "thing 1 has no amount"),
    (listed(thing(size=1)), "a field too many"),
    (listed(thing(saving="Night hours")), "saving must be"), (listed(thing(saving=1)), "saving must be"), (listed(thing(sure="yes")), "sure must be"),
    (listed(thing(sure=["sure"])), "sure must be"),
    (listed(thing(id="s3:x")), "must start with"),
    (listed(thing(name="")), "name must be a text"),
    (listed(thing(why="a\nb")), "cannot be shown"),
    (listed(thing(kind="x" * 61)), "longer than 60")]
    + [(listed(thing(same_as=v)), "same_as must be") for v in ([], "abc", [DISK], None)]
    + [(listed(thing(amount=v)), "amount must be") for v in (16, 0.5, "-1", "NaN", "1e3", "$5", "")]
    + [(listed(thing(url=v)), "url must be") for v in ("https://example.com", "//example.com", "/\\example.com", "javascript:x")])
def test_what_is_refused(doc, words):
    with pytest.raises(unused.UnusedError, match=words):
        unused.check(doc)
