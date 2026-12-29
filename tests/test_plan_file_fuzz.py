"""Plan files under odd input, by property.

Whatever a plan file holds, it is either the plan that was made or refused with one PlanError: one plain line, not
too long, and no call of any kind made first. The changes come from a seeded random generator, so a failure repeats.
Made-up plans in temp folders and a stand-in provider; no network, no AWS.
"""

from __future__ import annotations

import copy
import json
import random
import re

import pytest
from tidewater_toolkit import plan as kit
from tidewater_toolkit import plan_words
from tidewater_toolkit.apply import run_calls
from tidewater_toolkit.plan import MAX_DEPTH, MAX_PLAN_BYTES, Call, PlanError
from tidewater_toolkit.s3compat import LOCALSTACK, Engine, Recipe
from tidewater_toolkit.s3compat.engine import PLAN_KIND, EnginePlan
from tidewater_toolkit.s3compat.standin import StandInAccess, StandInS3
from tidewater_toolkit.serve import HttpError, _json

NAME = "made-up-bucket"
SEEDS = range(40)
ROUNDS = 25
ESC, RLO, NUL, BROKEN = chr(0x1B), chr(0x202E), chr(0), chr(0xD800)
# Words of Python that a person should never read.
PYTHON_WORDS = re.compile(r"Traceback|Errno|object has no|NoneType|<class |int_max_str|recursion|codec can't|unhashable|"
                          r"not subscriptable|indices must|__init__|KeyError")
ODD = [None, True, False, 0, -1, 1, 1.0, 1.5, 2**63, 10**400, float("nan"), float("inf"), "", " ", "x", "x" * 5000, NAME,
       "other-bucket", ESC + "[2J", RLO + "x", NUL, "a\nb", BROKEN, "日本語", "__class__", "DeleteBucket", "delete", [], {},
       [[]], [None], {"a": 1}, [["Bucket", NAME]], {"operation": "DeleteBucket", "parameters": {"Bucket": NAME}}]


def deep(n):
    value = "x"
    for _ in range(n):
        value = [value]
    return value


def recorded():
    """An engine on a stand-in with one managed bucket; its calls so far forgotten."""
    s3 = StandInS3(LOCALSTACK)
    e = Engine(LOCALSTACK, StandInAccess(LOCALSTACK, s3), sleep=lambda _s: None)
    assert e.apply(e.plan_create(NAME, Recipe(tags={"Owner": "pat"})))["ok"]
    return e, s3


@pytest.fixture(scope="module")
def plans():
    """One sealed plan of each kind."""
    e, s3 = recorded()
    s3.buckets[NAME]["settings"].pop("versioning")
    out = [e.plan_create("new-bucket"), e.plan_change(NAME), e.plan_delete(NAME, NAME)]
    assert all(p.calls and not p.refused for p in out)
    return [p.to_dict() for p in out]


def plainly(e):
    words = str(e)
    assert type(e) is PlanError and words and "\n" not in words and len(words) < 400, words
    assert not PYTHON_WORDS.search(words) and ESC not in words and RLO not in words, words


def refused(doc, match="", typed=NAME):
    """doc is refused by the engine in plain words, with nothing sent to the provider."""
    e, s3 = recorded()
    s3.calls.clear()
    with pytest.raises(PlanError, match=match or None) as caught:
        e.apply(doc, typed=typed)
    plainly(caught.value)
    assert s3.calls == []


def places(value, path=()):
    """The path of every value in a document."""
    found = [path]
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, v in items:
        found += places(v, (*path, key))
    return found


def change(r, doc):
    """doc with one value replaced, removed, added or repeated, somewhere; None when that changed nothing."""
    new = copy.deepcopy(doc)
    path = r.choice(places(new)[1:])
    parent = new
    for key in path[:-1]:
        parent = parent[key]
    how = r.random()
    if how < 0.6:
        parent[path[-1]] = copy.deepcopy(r.choice(ODD))
    elif how < 0.75:
        del parent[path[-1]]
    elif isinstance(parent, dict):
        parent[r.choice(["extra", "Extra", "", "force", "region2"])] = copy.deepcopy(r.choice(ODD))
    else:
        parent.append(copy.deepcopy(parent[path[-1]]))
    return None if json.dumps(new, sort_keys=True) == json.dumps(doc, sort_keys=True) else new


# ------------------------------------------------------------ any change at all

@pytest.mark.parametrize("seed", SEEDS)
def test_any_change_to_a_plan_is_refused_before_any_call(seed, plans):
    r = random.Random(seed)
    for _ in range(ROUNDS):
        doc = change(r, r.choice(plans))
        if doc is not None:
            refused(doc)


@pytest.mark.parametrize("seed", SEEDS)
def test_a_changed_plan_sealed_again_is_refused_plainly_or_is_a_whole_plan(seed, plans):
    """Anyone can work out the checksum again, so the fields are checked too. What is let through makes only calls of
    the plan's own kind, on the plan's own bucket."""
    r = random.Random(1000 + seed)
    for _ in range(ROUNDS):
        doc = change(r, r.choice(plans))
        if doc is None:
            continue
        doc.pop("checksum", None)
        try:
            doc = kit.seal(doc)
        except (ValueError, TypeError):  # cannot be written as JSON at all
            continue
        e, s3 = recorded()
        s3.calls.clear()
        try:
            plan = EnginePlan.from_dict(doc)
            assert plan.to_dict() == doc
            plan.text()
            e.apply(doc, typed=plan.bucket)
        except PlanError as error:
            plainly(error)
            assert s3.calls == []
            continue
        changes = [(m, kw) for m, kw in s3.calls if m.startswith(("put_", "create_", "delete_"))]
        assert all(kw["Bucket"] == plan.bucket for _, kw in changes)
        assert plan.action == "delete" or not any(m.startswith("delete_") for m, _ in changes)


@pytest.mark.parametrize("seed", SEEDS)
def test_damaged_bytes_are_refused_or_still_the_same_plan(seed, plans, tmp_path):
    r = random.Random(2000 + seed)
    doc = r.choice(plans)
    path = kit.write_file(tmp_path / "p.json", doc)
    whole = path.read_bytes()
    for _ in range(ROUNDS):
        data = bytearray(whole)
        at = r.randrange(len(data))
        how = r.randrange(4)
        if how == 0:
            data = data[:at]
        elif how == 1:
            data[at] = r.randrange(256)
        elif how == 2:
            data[at:at] = bytes(r.randrange(256) for _ in range(r.randrange(1, 6)))
        else:
            del data[at:at + r.randrange(1, 40)]
        path.write_bytes(bytes(data))
        try:
            read = EnginePlan.from_dict(kit.read_file(path))
        except PlanError as e:
            plainly(e)
        else:  # a space or a line break between two values
            assert read.to_dict() == doc


# ------------------------------------------------------------ the file itself

@pytest.mark.parametrize("data, words", [
    (b"", "not JSON"), (b"{", "not JSON"), (b"\xff\xfe{}", "not UTF-8"), (b"\xef\xbb\xbf{}", "not JSON"),
    (b"PK\x03\x04", "not JSON"), (b"\x00" * 50, "not JSON"),
    (b'{"version": 1, "version": 2}', "same name twice"), (b'{"a": {"b": 1, "b": 1}}', "same name twice"),
    (b'{"version": ' + b"9" * 5000 + b"}", "number that is too large"),
    (b"[" * 200_000, "nested"), (b'{"a":' * 200_000, "nested"),
])
def test_a_file_that_is_no_plan(data, words, tmp_path):
    (tmp_path / "p.json").write_bytes(data)
    with pytest.raises(PlanError, match=words) as e:
        kit.read_file(tmp_path / "p.json")
    plainly(e.value)


def test_a_huge_file_is_refused_without_reading_it_all(tmp_path):
    path = tmp_path / "p.json"
    with path.open("wb") as f:
        f.truncate(50_000_000_000)  # a file with a hole: takes no disk, and would not fit in memory
    with pytest.raises(PlanError, match="too large to be a plan file") as e:
        kit.read_file(path)
    path.unlink()  # pytest keeps the folder, and anything that adds up sizes would count it whole
    plainly(e.value)


def test_a_plan_too_large_to_read_back_is_not_written(tmp_path):
    path = tmp_path / "p.json"
    with pytest.raises(PlanError, match="too large for a plan file"):
        kit.write_file(path, kit.seal({"notes": "x" * MAX_PLAN_BYTES}))
    assert not path.exists()
    room = MAX_PLAN_BYTES - len(json.dumps({"notes": ""}, indent=2)) - 1
    assert kit.read_file(kit.write_file(path, {"notes": "x" * room})) == {"notes": "x" * room}


def test_places_that_are_not_a_file(tmp_path):
    (tmp_path / "file").write_text("{}")
    for path, words in ((tmp_path, "is a folder"), (tmp_path / "none", "not found"), (tmp_path / "file" / "p", "cannot be read"),
                        (tmp_path / ("x" * 300), "cannot be read"), ("a" + NUL, "not a path")):
        with pytest.raises(PlanError, match=words):
            kit.read_file(path)


def test_a_file_that_may_not_be_read(tmp_path, monkeypatch):
    def no(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("pathlib.Path.open", no)
    with pytest.raises(PlanError, match="permission denied"):
        kit.read_file(tmp_path / "p.json")


# ------------------------------------------------------------ kind and version

@pytest.mark.parametrize("version, words", [
    (0, "older version of the tool; make it again"), (-3, "older version"), (2, "newer version of the tool; update"),
    (2**63, "newer version"), (10**400, "number that is too large"), (True, "whole number"), (1.0, "whole number"),
    ("1", "whole number"), (None, "whole number"), ([1], "whole number"), (float("nan"), "not finite"),
])
def test_another_version_is_refused_and_says_what_to_do(version, words, plans):
    for doc in plans:
        body = {k: v for k, v in doc.items() if k != "checksum"}
        refused({**doc, "version": version}, words)
        if version != 10**400:
            refused(kit.seal({**body, "version": version}), words)


@pytest.mark.parametrize("doc", [None, [], "x", 1, {}, {"kind": None}, {"kind": [PLAN_KIND]}, {"kind": PLAN_KIND + " "}])
def test_not_a_plan_at_all(doc):
    with pytest.raises(PlanError, match="not a S3-compatible plan file"):
        EnginePlan.from_dict(doc)


def test_nesting_has_a_limit():
    kit.check_plain(deep(MAX_DEPTH))
    for n in (MAX_DEPTH + 1, 100_000):
        with pytest.raises(PlanError, match="nested"):
            kit.check_plain(deep(n))


@pytest.mark.parametrize("value, words", [(BROKEN, "broken text"), ({BROKEN: 1}, "broken text"), ({1: 1}, "not text"),
                                          (float("-inf"), "not finite"), (2**64, "too large"), (b"x", "not JSON")])
def test_values_no_plan_holds(value, words):
    with pytest.raises(PlanError, match=words):
        kit.check_plain({"a": [value]})


# ------------------------------------------------------------ calls, sealed again

@pytest.mark.parametrize("call", [
    None, [], "x", {}, {"operation": "X"}, {"operation": "X", "parameters": [["Bucket", "b"]], "service": "s3"},
    {"operation": "X", "parameters": {1: 2}, "service": "s3"}, {"operation": "X", "parameters": {}},
    *({"operation": op, "parameters": {}, "service": "s3"} for op in (None, 1, "", "__init__", "a b", "X\n", "X" * 200, RLO)),
    *({"operation": "X", "parameters": {}, "service": s} for s in (1, "S3", "s3\n", "../s3", ["s3"])),
    *({"operation": "X", "parameters": {}, "service": "s3", "purpose": p} for p in (None, 1, ESC + "[2K", RLO, "a\nb")),
])
def test_a_malformed_call(call):
    with pytest.raises(PlanError, match="a call in the plan is malformed") as e:
        Call.from_dict(call)
    plainly(e.value)


def sealed(doc, **fields):
    return kit.seal({**{k: v for k, v in doc.items() if k != "checksum"}, **fields})


def test_calls_the_plan_would_never_make(plans):
    create, _, delete = plans
    wipe = {"service": "s3", "operation": "DeleteBucket", "purpose": "tidy", "parameters": {"Bucket": "new-bucket"}}
    refused(sealed(create, calls=[*create["calls"], wipe]), "a create plan never makes the call s3 DeleteBucket")
    refused(sealed(create, calls=[{**wipe, "service": "iam"}]), "never makes the call iam")
    refused(sealed(create, calls=[{**wipe, "operation": "DeleteObjects"}]), "never makes the call s3 DeleteObjects")
    refused(sealed(create, calls=[*create["calls"], {**wipe, "operation": "PutObject"}]), "does not make the call PutObject")
    refused(sealed(delete, calls=[{**wipe, "parameters": {"Bucket": "other-bucket"}}]), "not for this plan's bucket")
    refused(sealed(delete, calls=[{**wipe, "parameters": {}}]), "not for this plan's bucket")


def test_a_delete_cannot_drop_the_typed_name(plans):
    for confirm in (None, "", "other-bucket"):
        refused(sealed(plans[2], confirm=confirm), "typed back", typed=confirm)
    refused(plans[2], "type the bucket's name back", typed=None)


def test_a_plan_for_another_place(plans):
    refused(sealed(plans[0], action="empty"), "does not create, change or delete")
    refused(sealed(plans[0], provider="other"), "this plan is for other")
    refused(sealed(plans[0], endpoint="https://s3.example.com"), "was made for https://s3.example.com, not")
    refused(sealed(plans[0], refused=""), "refused")


@pytest.mark.parametrize("field", ["provider", "region", "endpoint", "bucket", "refused", "confirm"])
def test_a_message_never_repeats_a_huge_field(field, plans):
    for doc in plans:
        refused(sealed(doc, **{field: "x" * 100_000}))


def test_a_provider_may_allow_more_settings_than_the_engine(plans):
    """As Backblaze B2's plug-in does with PutBucketAcl: its own access says which calls it makes."""
    class Access(StandInAccess):
        def client(self, service, region):
            return self.s3

    s3 = StandInS3(LOCALSTACK)
    s3.put_bucket_acl = lambda **kw: s3.calls.append(("put_bucket_acl", kw))
    s3.buckets[NAME] = {"region": "us-east-1", "settings": {}, "objects": 0, "uploads": 0}
    call = {"service": "s3", "operation": "PutBucketAcl", "purpose": "private", "parameters": {"Bucket": NAME, "ACL": "private"}}
    doc = sealed(plans[1], calls=[call])
    refused(doc, "does not make the call PutBucketAcl")
    assert Engine(LOCALSTACK, Access(LOCALSTACK, s3)).apply(doc)["ok"]


def test_a_region_the_provider_does_not_have():
    from test_s3compat import bare

    s3 = StandInS3(bare())
    e = Engine(bare(), StandInAccess(bare(), s3))
    with pytest.raises(PlanError, match="has no region"):
        e.apply(sealed(e.plan_create(NAME, region="eu-1").to_dict(), region="mars-1"))
    assert s3.calls == []


def test_a_field_the_tool_does_not_read_is_a_change():
    """Every tool checks through check_checksum, so none passes over an unknown field."""
    body = {"kind": "demo", "version": 1}
    kit.check_checksum(kit.seal(body), kit.checksum(body))
    with pytest.raises(PlanError, match="changed after it was made"):
        kit.check_checksum({**kit.seal(body), "extra": 1}, kit.checksum(body))


# ------------------------------------------------------------ showing and the service

@pytest.mark.parametrize("policy", ["[" * 100_000, "[" * 500 + "]" * 500, "9" * 5000, "NaN", "{", ""])
def test_a_policy_that_is_not_one_is_shown_as_its_text(policy):
    call = Call("PutBucketPolicy", {"Bucket": NAME, "Policy": policy}, "p", "s3")
    assert call.shown()["parameters"]["Policy"] == policy
    assert plan_words.parameters(call)["Policy"] == policy
    plan_words.details([call])


@pytest.mark.parametrize("body", [b"[" * 200_000, b'{"plan": ' + b"9" * 5000 + b"}", b"\xff", b"{"])
def test_the_service_answers_a_body_it_cannot_read(body):
    with pytest.raises(HttpError, match="not JSON") as e:
        _json(body)
    assert e.value.status == 400


@pytest.mark.parametrize("account", ["١٢٣٤٥٦٧٨٩٠١٢", "²" * 12, "111122223333\n", 111122223333, None])
def test_account_ids_are_twelve_plain_digits(account):
    with pytest.raises(PlanError, match="12 digits"):
        kit.check_account_id(account)


# ------------------------------------------------------------ a plan for another account

MINE = "111122223333"
OTHERS = ["444455556666", "123456789012", "777788889999"]


def account_plan(account):
    """A made-up tool's sealed plan, for one account, with the account inside its calls too."""
    call = Call("PutBucketPolicy", {"Bucket": f"b-{account}", "Policy": json.dumps({"Resource": f"arn:aws:iam::{account}:role/r"})},
                "keep it private", "s3")
    return kit.seal({"kind": "demo/plan", "version": 1, "account_id": account, "calls": [call.to_dict()]})


def apply_as(path, signed_in):
    """What an AWS tool does with a plan file, using the kit's helpers. Returns the calls it would make."""
    d = kit.read_file(path)
    kit.check_header(d, "demo/plan", 1, "Demo")
    body = {k: v for k, v in d.items() if k != "checksum"}
    kit.check_checksum(d, kit.checksum(body))
    filled = kit.fill_account(body, body["account_id"], signed_in) or body
    made = []

    class Client:
        def put_bucket_policy(self, **kw):
            made.append(kw)

    assert run_calls([Call.from_dict(c) for c in filled["calls"]], lambda _c: Client()).ok
    return made


def test_a_plan_for_this_account_or_for_any_is_applied_here(tmp_path):
    here = apply_as(kit.write_file(tmp_path / "mine.json", account_plan(MINE)), MINE)
    assert here == apply_as(kit.write_file(tmp_path / "any.json", account_plan(kit.ACCOUNT_PLACEHOLDER)), MINE)
    assert here[0]["Bucket"] == f"b-{MINE}" and MINE in here[0]["Policy"]


@pytest.mark.parametrize("seed", SEEDS)
def test_a_plan_for_another_account_is_refused_before_any_call(seed, tmp_path, monkeypatch):
    """Another account, or one a digit, a space or a letter's case away from this one, sealed as a tool would."""
    monkeypatch.setattr(f"{__name__}.run_calls", lambda *_a, **_k: pytest.fail("a call was made"))
    r = random.Random(seed)
    at = r.randrange(12)
    near = MINE[:at] + str((int(MINE[at]) + r.randrange(1, 10)) % 10) + MINE[at + 1:]
    for account in [r.choice(OTHERS), near, MINE[::-1], MINE[:at], MINE + MINE[at], f" {MINE}", f"{MINE}\n", "",
                    kit.ACCOUNT_PLACEHOLDER.upper(), f"{kit.ACCOUNT_PLACEHOLDER} "]:
        with pytest.raises(PlanError, match="different AWS account") as e:
            apply_as(kit.write_file(tmp_path / "p.json", account_plan(account)), MINE)
        plainly(e.value)
        assert not re.search(r"[0-9]{6}", str(e.value))  # it never repeats an account number


@pytest.mark.parametrize("account", ODD)
def test_an_account_that_is_not_one_is_refused(account):
    with pytest.raises(PlanError, match="different AWS account") as e:
        kit.fill_account({"account_id": account}, account, MINE)
    plainly(e.value)


@pytest.mark.parametrize("planned", [MINE, kit.ACCOUNT_PLACEHOLDER, OTHERS[0]])
def test_changing_the_account_by_hand_is_an_edit(planned, tmp_path):
    for other in {MINE, kit.ACCOUNT_PLACEHOLDER, OTHERS[0]} - {planned}:
        path = kit.write_file(tmp_path / "p.json", {**account_plan(planned), "account_id": other})
        with pytest.raises(PlanError, match="changed after it was made") as e:
            apply_as(path, MINE)
        plainly(e.value)
