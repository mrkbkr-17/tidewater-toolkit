"""Plan and undo files that older toolkit versions really wrote.

tests/old_files holds them byte for byte, made by each version's own code from git (scripts/make_old_files.py). Each one
either loads and does exactly what it says, or is refused in one plain line before any call. Offline, stand-in provider.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_plan_file_fuzz import plainly
from tidewater_toolkit import plan as kit
from tidewater_toolkit.apply import method_name, run_calls
from tidewater_toolkit.plan import Call, PlanError
from tidewater_toolkit.s3compat import LOCALSTACK, Engine, Recipe, profile_from_dict
from tidewater_toolkit.s3compat.engine import EnginePlan
from tidewater_toolkit.s3compat.standin import StandInAccess, StandInS3

FOLDER = Path(__file__).parent / "old_files"
INDEX = json.loads((FOLDER / "index.json").read_text())
FILES = sorted({(name, file) for v in INDEX for name, file in v["files"].items()})
NAME, ACCOUNT = "made-up-bucket", "111122223333"
FEW = profile_from_dict({"key": "made-up", "label": "Made-up Cloud", "endpoint": "https://s3.{region}.example.com",
                         "regions": ["eu-1"], "features": ["tagging"]})


def files(*names):
    found = [f for name, f in FILES if name in names]
    assert found, names
    return pytest.mark.parametrize("file", found)


def read_tool(path, kind):
    """As a tool reads its own plan or undo file with the toolkit's helpers."""
    doc = kit.read_file(path)
    kit.check_header(doc, kind, 1, "Demo")
    calls = [Call.from_dict(c) for c in doc["calls"]]
    kit.check_checksum(doc, kit.checksum({**{k: v for k, v in doc.items() if k != "checksum"},
                                          "calls": [c.to_dict() for c in calls]}))
    return doc, calls


def engine(file, bucket=True):
    """An engine for the file's provider, with the bucket there unless the plan makes it."""
    profile = FEW if "few-features" in file else LOCALSTACK
    s3 = StandInS3(profile)
    e = Engine(profile, StandInAccess(profile, s3), sleep=lambda _s: None)
    if bucket:
        assert e.apply(e.plan_create(NAME, Recipe(tags={"Owner": "pat"})))["ok"]
    s3.calls.clear()
    return e, s3


def changes_made(s3):
    return [(m, kw) for m, kw in s3.calls if m.startswith(("create_", "put_", "delete_"))]


def asked(doc):
    return [(method_name(c["operation"]), c["parameters"]) for c in doc["calls"]]


# ------------------------------------------------------------ the files themselves

def test_every_version_has_its_files_and_no_file_is_left_over():
    assert {v["version"] for v in INDEX} >= {"0.1.0", "0.2.0", "0.3.0", "0.4.0", "0.5.0", "0.6.0"}
    assert all({"tool-plan", "tool-undo"} <= set(v["files"]) for v in INDEX)
    assert all({"s3-create", "s3-change", "s3-delete"} <= set(v["files"]) for v in INDEX if v["version"] >= "0.6.0")
    assert {f for _, f in FILES} == {p.name for p in FOLDER.iterdir()} - {"index.json"}


# ------------------------------------------------------------ a tool's own plan and undo files

@files("tool-plan", "tool-undo")
def test_a_tools_file_loads_applies_and_saves_back_the_same(file, tmp_path):
    kind = "demo/undo" if "undo" in file else "demo/plan"
    doc, calls = read_tool(FOLDER / file, kind)
    assert kit.write_file(tmp_path / file, doc).read_bytes() == (FOLDER / file).read_bytes()
    body = {k: v for k, v in doc.items() if k != "checksum"}
    filled = kit.fill_account(body, doc["account_id"], ACCOUNT)
    if kind == "demo/plan":
        assert kit.ACCOUNT_PLACEHOLDER not in json.dumps(filled)
        calls = [Call.from_dict(c) for c in filled["calls"]]
    else:
        assert filled is None       # it already names this account
    sent = []

    class Client:
        def __getattr__(self, method):
            return lambda **kw: sent.append((method, kw))

    assert run_calls(calls, lambda _c: Client()).ok
    assert sent == [(method_name(c.operation), c.parameters) for c in calls] and len(sent) == 2


@files("tool-plan", "tool-undo")
def test_a_tools_file_for_another_account_or_kind_is_refused(file):
    kind, other = ("demo/undo", "demo/plan") if "undo" in file else ("demo/plan", "demo/undo")
    with pytest.raises(PlanError, match="not a Demo plan file") as e:
        read_tool(FOLDER / file, other)
    plainly(e.value)
    if kind == "demo/undo":
        doc, _ = read_tool(FOLDER / file, kind)
        with pytest.raises(PlanError, match="different AWS account") as e:
            kit.fill_account(doc, doc["account_id"], "444455556666")
        plainly(e.value)


@pytest.mark.parametrize("name, kind, words", [("tool-two-lines", "demo/plan", "its purpose is not one line of plain text"),
                                               ("tool-not-finite", "demo/undo", "a number that is not finite")])
def test_what_older_versions_let_through_is_refused_in_plain_words(name, kind, words):
    found = [f for n, f in FILES if n == name]
    assert found
    for file in found:
        with pytest.raises(PlanError, match=words) as e:
            read_tool(FOLDER / file, kind)
        plainly(e.value)


def test_a_file_larger_than_older_versions_minded_is_refused(tmp_path):
    """They had no limit, and wrote it just like this."""
    path = tmp_path / "p.json"
    path.write_text(json.dumps(kit.seal({"kind": "demo/undo", "version": 1, "notes": "x" * kit.MAX_PLAN_BYTES}), indent=2) + "\n")
    with pytest.raises(PlanError, match="too large to be a plan file") as e:
        kit.read_file(path)
    path.unlink()
    plainly(e.value)


# ------------------------------------------------------------ S3-compatible plans

@files("s3-change")
def test_an_old_change_loads_and_is_refused_as_it_does_not_say_what_it_found(file, tmp_path):
    """It would write its whole sets of tags and rules over newer ones, and nothing in it can tell."""
    doc = kit.read_file(FOLDER / file)
    assert kit.write_file(tmp_path / file, EnginePlan.from_dict(doc).to_dict()).read_bytes() == (FOLDER / file).read_bytes()
    e, s3 = engine(file)
    with pytest.raises(PlanError, match="[Mm]ake the plan again") as caught:
        e.apply(doc, typed=NAME)
    plainly(caught.value)
    assert changes_made(s3) == []


@files("s3-create", "s3-create-kms", "s3-create-few-features", "s3-delete")
def test_an_s3_plan_loads_and_makes_exactly_its_calls(file, tmp_path):
    doc = kit.read_file(FOLDER / file)
    plan = EnginePlan.from_dict(doc)
    assert kit.write_file(tmp_path / file, plan.to_dict()).read_bytes() == (FOLDER / file).read_bytes()
    assert NAME in plan.text() and "Details" in plan.text()
    e, s3 = engine(file, bucket="create" not in file)
    result = e.apply(doc, typed=NAME)
    assert result["ok"] and changes_made(s3) == asked(doc) != []


@files("s3-refused")
def test_a_plan_that_was_refused_then_is_refused_now(file):
    e, s3 = engine(file)
    with pytest.raises(PlanError, match="this plan was refused: type the bucket's name back") as caught:
        e.apply(kit.read_file(FOLDER / file), typed=NAME)
    plainly(caught.value)
    assert s3.calls == []


@files("s3-create", "s3-create-few-features")
def test_an_old_create_cut_off_after_its_first_call_can_go_on(file):
    doc = kit.read_file(FOLDER / file)
    e, s3 = engine(file, bucket=False)
    first = doc["calls"][0]
    assert first["operation"] == "CreateBucket"
    s3.create_bucket(**first["parameters"])
    s3.calls.clear()
    assert e.apply(doc, resume=True)["ok"]
    assert changes_made(s3) == asked(doc)[1:]


def tags_last(doc):
    return doc["calls"][-1]["operation"] == "PutBucketTagging" and len(doc["calls"]) > 2


OLD_ORDER = [f for name, f in FILES if name in ("s3-create", "s3-create-kms")
             and tags_last(json.loads((FOLDER / f).read_text()))]
NEW_ORDER = [f for name, f in FILES if name in ("s3-create", "s3-create-kms")
             and not tags_last(json.loads((FOLDER / f).read_text()))]


def cut_off_after(file, made):
    """The bucket as the plan's first calls leave it: an engine, its stand-in and the plan."""
    doc = kit.read_file(FOLDER / file)
    e, s3 = engine(file, bucket=False)
    for c in doc["calls"][:made]:
        getattr(s3, method_name(c["operation"]))(**c["parameters"])
    s3.calls.clear()
    return e, s3, doc


def test_there_are_old_creates_with_their_tags_last_and_new_ones_with_them_second():
    assert OLD_ORDER and NEW_ORDER
    for file in OLD_ORDER:
        assert [c["operation"] for c in json.loads((FOLDER / file).read_text())["calls"]][-3:] == [
            "PutBucketPolicy", "PutBucketLifecycleConfiguration", "PutBucketTagging"]


@pytest.mark.parametrize("file", OLD_ORDER)
def test_an_old_create_cut_off_at_any_call_before_its_tags_can_go_on_and_then_be_removed(file):
    doc = kit.read_file(FOLDER / file)
    whole, whole_s3 = engine(file, bucket=False)
    assert whole.apply(doc)["ok"]
    for made in range(1, len(doc["calls"])):        # made calls arrived; the last, the tags, never did
        e, s3, doc = cut_off_after(file, made)
        assert "tagging" not in s3.buckets[NAME]["settings"]
        if "lifecycle" in s3.buckets[NAME]["settings"]:         # S3 names its own choice, though the plan named none
            s3.buckets[NAME]["settings"]["small_files"] = "all_storage_classes_128K"
        result = e.apply(doc, resume=True)
        assert result["ok"], doc["calls"][made - 1]["operation"]
        assert changes_made(s3) == asked(doc)[1:]
        assert s3.buckets == whole_s3.buckets
        assert e.apply(e.plan_delete(NAME, NAME), typed=NAME)["gone"] is True and s3.buckets == {}


@pytest.mark.parametrize("file", OLD_ORDER)
@pytest.mark.parametrize("made", [-2, -1], ids=["after-its-access-rules", "after-its-clear-up-rules"])
def test_before_going_on_the_tool_can_neither_change_nor_remove_it(file, made):
    """Why resume has to take it: without its tags the bucket is not the tool's."""
    e, s3, _doc = cut_off_after(file, made)
    assert "not marked as managed" in e.plan_change(NAME, Recipe(tags={"Owner": "pat"})).refused
    assert "not marked as managed" in e.plan_delete(NAME, NAME).refused
    assert changes_made(s3) == []


def theirs(settings, feature):
    """Rules that are nearly the plan's, as someone else's bucket could hold."""
    if feature == "policy":
        doc = json.loads(settings["policy"])
        return [json.dumps({**doc, "Statement": [*doc["Statement"], {"Sid": "theirs", "Effect": "Allow"}]}),
                json.dumps({**doc, "Statement": [{**doc["Statement"][0], "Resource": "arn:aws:s3:::another"}]}),
                json.dumps({**doc, "Statement": [{"Sid": "theirs", "Effect": "Allow"}]})]
    rules = settings["lifecycle"]
    longer = {**rules[0], "NoncurrentVersionExpiration": {"NoncurrentDays": 8}}
    return [[*rules, {"ID": "theirs", "Status": "Enabled", "Filter": {}, "Expiration": {"Days": 1}}],
            [longer, rules[1]], rules[:1], [{**rules[0], "Status": "Disabled"}, rules[1]]]


@pytest.mark.parametrize("file", OLD_ORDER)
@pytest.mark.parametrize("feature", ["policy", "lifecycle"])
def test_rules_that_are_not_exactly_the_old_plans_own_are_still_left_alone(file, feature):
    e, s3, doc = cut_off_after(file, -1)
    for other in theirs(s3.buckets[NAME]["settings"], feature):
        s3.buckets[NAME]["settings"][feature] = other
        s3.calls.clear()
        with pytest.raises(PlanError, match="in use") as caught:
            e.apply(doc, resume=True)
        plainly(caught.value)
        assert changes_made(s3) == []


@pytest.mark.parametrize("file", OLD_ORDER)
@pytest.mark.parametrize("more, why", [({"objects": 1}, "in use"), ({"uploads": 1}, "in use"),
                                       ({"tags": [{"Key": "Owner", "Value": "sam"}]}, "in use"),
                                       ({"tags": [{"Key": "ManagedBy", "Value": "tidewater-buckets"}]},
                                        "make a change plan")])
def test_an_old_plans_own_rules_do_not_let_a_bucket_in_use_through(file, more, why):
    e, s3, doc = cut_off_after(file, -1)
    more = dict(more)
    if "tags" in more:
        s3.buckets[NAME]["settings"]["tagging"] = more.pop("tags")
    s3.buckets[NAME].update(more)
    with pytest.raises(PlanError, match=why) as caught:
        e.apply(doc, resume=True)
    plainly(caught.value)
    assert changes_made(s3) == []


@pytest.mark.parametrize("file", NEW_ORDER)
def test_a_plan_that_sets_its_tags_second_is_not_let_through_with_rules_and_no_tags(file):
    """Such a plan cannot leave that behind: rules with no tags are someone else's, even when they match."""
    e, s3, doc = cut_off_after(file, len(kit.read_file(FOLDER / file)["calls"]))
    del s3.buckets[NAME]["settings"]["tagging"]
    with pytest.raises(PlanError, match="in use"):
        e.apply(doc, resume=True)
    assert changes_made(s3) == []


def test_an_old_plan_whose_rules_are_not_shaped_as_the_tools_is_refused_not_broken():
    e, s3, doc = cut_off_after(OLD_ORDER[0], -1)
    body = {k: v for k, v in doc.items() if k != "checksum"}
    for operation, parameters in [("PutBucketPolicy", {"Bucket": NAME, "Policy": 7}),
                                  ("PutBucketPolicy", {"Bucket": NAME}),
                                  ("PutBucketLifecycleConfiguration", {"Bucket": NAME, "LifecycleConfiguration": 7}),
                                  ("PutBucketLifecycleConfiguration", {"Bucket": NAME, "LifecycleConfiguration":
                                                                       {"Rules": [7]}})]:
        calls = [{**c, "parameters": parameters} if c["operation"] == operation else c for c in body["calls"]]
        plan = EnginePlan.from_dict(kit.seal({**body, "calls": calls}))
        with pytest.raises(PlanError, match="in use") as caught:
            e.apply(plan, resume=True)
        plainly(caught.value)
        assert changes_made(s3) == []


# ------------------------------------------------------------ edited, or from another format

@pytest.mark.parametrize("name, file", FILES)
def test_an_old_file_that_was_edited_or_is_of_another_format_is_refused(name, file):
    doc = json.loads((FOLDER / file).read_text())
    e, s3 = engine(file)

    def use(d):
        if name.startswith("s3-"):
            e.apply(d, typed=NAME)
        else:
            kit.check_header(d, doc["kind"], 1, "Demo")
            kit.check_checksum(d, d["checksum"])

    body = {k: v for k, v in doc.items() if k != "checksum"}
    cases = [(kit.seal({**body, "version": 0}), "older version"), (kit.seal({**body, "version": 2}), "newer version")]
    if name != "tool-not-finite":       # refused for its number before anything else
        cases.append(({**doc, "extra": 1}, "changed after it was made"))
    else:
        cases = [(doc, "not finite")]
    for changed, words in cases:
        with pytest.raises(PlanError, match=words) as caught:
            use(changed)
        plainly(caught.value)
    assert s3.calls == []
