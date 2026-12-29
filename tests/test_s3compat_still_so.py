"""A saved plan is made only while the bucket is still as the plan found it, and only a whole refusal of plain http counts as one.
Stand-in answers only: no network, no keys."""

from __future__ import annotations

import json

import pytest
from test_s3compat import NAME, made

from tidewater_toolkit.plan import PlanError, seal
from tidewater_toolkit.s3compat import Recipe
from tidewater_toolkit.s3compat.engine import TLS_SID, is_tls_only, tls_statement


def settings(s3):
    return s3.buckets[NAME]["settings"]


def refused(e, s3, plan, words):
    """Refused with the name typed too, and nothing was sent but reads."""
    s3.calls.clear()
    with pytest.raises(PlanError, match=words):
        e.apply(plan, NAME)
    assert NAME in s3.buckets and not [m for m, _ in s3.calls if m.startswith(("put_", "delete_"))]


# ------------------------------------------------------------ delete

def test_a_call_for_another_bucket_is_refused():
    e, s3 = made()
    s3.buckets["other-bucket"] = {"region": "us-east-1", "settings": {}}
    body = e.plan_delete(NAME, NAME).body()
    call = {**body["calls"][0], "parameters": {"Bucket": "other-bucket"}}
    refused(e, s3, seal({**body, "calls": [call]}), "not for this plan's bucket")
    refused(e, s3, seal({**body, "action": "change", "confirm": None, "calls": [call]}), "never makes the call")
    assert "other-bucket" in s3.buckets


def test_no_delete_when_the_tags_cannot_be_read():
    e, s3 = made()
    s3.fail["get_bucket_tagging"] = "AccessDenied"
    plan = e.plan_delete(NAME, NAME)
    assert plan.calls == [] and plan.limits == [] and "couldn’t read the tags" in plan.refused and "AccessDenied" in plan.refused


@pytest.mark.parametrize("change, words", [
    (lambda s3: settings(s3).pop("tagging"), "not marked as managed"),
    (lambda s3: s3.fail.update(get_bucket_tagging="AccessDenied"), "couldn’t read the tags"),
    (lambda s3: s3.buckets[NAME].update(objects=1), "is not empty"),
    (lambda s3: s3.buckets[NAME].update(uploads=1), "unfinished uploads"),
    (lambda s3: s3.fail.update(list_object_versions="AccessDenied"), "could not see whether")])
def test_a_saved_delete_looks_again_before_it_deletes(change, words):
    e, s3 = made()
    plan = e.plan_delete(NAME, NAME).to_dict()
    change(s3)
    refused(e, s3, plan, words)


# ------------------------------------------------------------ change

OWN_RULE = {"ID": "mine", "Status": "Enabled", "Filter": {"Prefix": "tmp/"}, "Expiration": {"Days": 3}}
OWN_STATEMENT = {"Sid": "Mine", "Effect": "Deny", "Principal": "*", "Action": "s3:DeleteObject", "Resource": f"arn:aws:s3:::{NAME}/keep/*"}


def a_change(e, s3):
    """A plan that writes the tags, the policy and the clear-up rules."""
    settings(s3)["policy"] = json.dumps({"Version": "2012-10-17", "Statement": []})
    plan = e.plan_change(NAME, Recipe(old_version_days=30, tags={"Team": "blue"}))
    assert {c.operation for c in plan.calls} == {"PutBucketTagging", "PutBucketPolicy", "PutBucketLifecycleConfiguration"}
    return plan


@pytest.mark.parametrize("change, words", [
    (lambda s: s["tagging"].append({"Key": "Cost", "Value": "7"}), "tags of"),
    (lambda s: next(t for t in s["tagging"] if t["Key"] == "Owner").update(Value="lee"), "tags of"),
    (lambda s: s["lifecycle"].append(OWN_RULE), "lifecycle rules of"),
    (lambda s: s.update(policy=json.dumps({"Statement": [OWN_STATEMENT]})), "bucket policies of")], ids=["tag", "tag's value", "rule", "statement"])
def test_a_saved_change_does_not_write_over_a_newer_set(change, words):
    e, s3 = made()
    plan = json.loads(json.dumps(a_change(e, s3).to_dict()))
    change(settings(s3))
    refused(e, s3, plan, words + ".* changed after this plan was made")
    assert e.apply(e.plan_change(NAME, Recipe(old_version_days=30, tags={"Team": "blue"})), NAME)["ok"]     # made again, it keeps what is new


def test_a_change_is_made_when_only_the_order_or_something_else_differs():
    e, s3 = made()
    plan = a_change(e, s3)
    settings(s3)["tagging"].reverse()
    settings(s3)["lifecycle"].reverse()
    settings(s3)["versioning"] = "Suspended"
    assert e.apply(plan, NAME)["ok"]


def test_what_cannot_be_compared_is_refused():
    e, s3 = made()
    plan = a_change(e, s3)
    older = {k: v for k, v in plan.body().items() if k != "found"}      # a file from before the plan kept what it found
    refused(e, s3, seal(older), "made by an older version")
    s3.fail["get_bucket_policy"] = "AccessDenied"
    refused(e, s3, plan, "couldn’t read the bucket policies")


# ------------------------------------------------------------ what the plan does not speak of stays

SMALL = "varies_by_storage_class"
BLOCKED = {"EncryptionType": ["SSE-C"]}


def test_a_change_keeps_what_the_bucket_had_beside_the_sets():
    e, s3 = made()
    # An older policy, where a "$" and braces are plain letters: under the newer version they would be a variable.
    older = {"Version": "2008-10-17", "Id": "made-up", "Statement": [{**OWN_STATEMENT, "Resource": f"arn:aws:s3:::{NAME}/$" + "{a}"}]}
    settings(s3).update(policy=json.dumps(older), small_files=SMALL,
                        encryption={"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
                                               "BucketKeyEnabled": True, "BlockedEncryptionTypes": BLOCKED}]})
    recipe = Recipe(encryption="SSE-KMS", kms_key="alias/made-up", old_version_days=30, tags={"Owner": "pat"})
    assert e.apply(e.plan_change(NAME, recipe).to_dict())["ok"]
    after = settings(s3)
    assert json.loads(after["policy"]) == {**older, "Statement": [*older["Statement"], tls_statement(NAME)]}
    assert after["small_files"] == SMALL
    assert after["encryption"]["Rules"] == [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "alias/made-up"},
                                             "BucketKeyEnabled": True, "BlockedEncryptionTypes": BLOCKED}]
    assert e.apply(e.plan_change(NAME, Recipe(tags={"Owner": "pat"})), NAME)["ok"]       # and back
    assert settings(s3)["encryption"]["Rules"] == [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
                                                    "BucketKeyEnabled": True, "BlockedEncryptionTypes": BLOCKED}]


def test_a_policy_without_a_version_gets_none_and_a_new_policy_gets_todays():
    e, s3 = made()
    settings(s3)["policy"] = json.dumps({"Statement": [OWN_STATEMENT]})
    assert e.apply(e.plan_change(NAME, Recipe(tags={"Owner": "pat"})))["ok"]
    assert "Version" not in json.loads(settings(s3)["policy"])
    del settings(s3)["policy"]
    assert e.apply(e.plan_change(NAME, Recipe(tags={"Owner": "pat"})))["ok"]
    assert json.loads(settings(s3)["policy"]) == {"Version": "2012-10-17", "Statement": [tls_statement(NAME)]}


def test_double_encryption_and_a_bucket_key_that_is_off_stay_with_another_key():
    e, s3 = made()
    rule = {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms:dsse", "KMSMasterKeyID": "alias/one"}, "BucketKeyEnabled": False}
    settings(s3)["encryption"] = {"Rules": [rule]}
    assert e.apply(e.plan_change(NAME, Recipe(encryption="SSE-KMS", kms_key="alias/two", tags={"Owner": "pat"})))["ok"]
    assert settings(s3)["encryption"]["Rules"] == [{**rule, "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms:dsse",
                                                                                                 "KMSMasterKeyID": "alias/two"}}]


@pytest.mark.parametrize("change, words", [
    (lambda s: s["encryption"]["Rules"][0].update(BlockedEncryptionTypes=BLOCKED), "default encryption of"),
    (lambda s: s.update(small_files=SMALL), "changed after this plan"),
    (lambda s: s.update(policy=json.dumps({"Id": "newer", "Statement": []})), "bucket policies of")])
def test_a_saved_change_does_not_write_over_a_newer_choice(change, words):
    e, s3 = made()
    settings(s3)["policy"] = json.dumps({"Id": "older", "Statement": []})
    plan = e.plan_change(NAME, Recipe(encryption="SSE-KMS", kms_key="alias/made-up", old_version_days=30, tags={"Owner": "pat"})).to_dict()
    change(settings(s3))
    refused(e, s3, plan, words)


# ------------------------------------------------------------ plain http

WHOLE = tls_statement(NAME)


@pytest.mark.parametrize("change", [
    {}, {"Principal": {"AWS": ["*"]}, "Action": ["s3:*"], "Condition": {"Bool": {"aws:SecureTransport": ["false"]}}}, {"Resource": "*"}])
def test_a_whole_refusal_of_plain_http_counts(change):
    assert is_tls_only({**WHOLE, **change})


NARROWER = {
    "one action": {"Action": "s3:GetObject"}, "one person": {"Principal": {"AWS": "arn:aws:iam::111122223333:root"}},
    "all but one": {"Principal": None, "NotPrincipal": {"AWS": "arn:aws:iam::111122223333:root"}},
    "objects only": {"Resource": f"arn:aws:s3:::{NAME}/*"}, "bucket only": {"Resource": f"arn:aws:s3:::{NAME}"},
    "one folder": {"Resource": [f"arn:aws:s3:::{NAME}/a", f"arn:aws:s3:::{NAME}/a/*"]},
    "one more condition": {"Condition": {**WHOLE["Condition"], "StringEquals": {"aws:PrincipalOrgID": "o-madeup"}}},
    "one more key": {"Condition": {"Bool": {"aws:SecureTransport": "false", "aws:ViaAWSService": "false"}}}}


@pytest.mark.parametrize("how", list(NARROWER))
def test_a_part_of_a_refusal_does_not_count_and_is_put_right(how):
    e, s3 = made()
    part = {**WHOLE, **NARROWER[how], "Sid": "Part"}
    settings(s3)["policy"] = json.dumps({"Statement": [part, {**part, "Sid": TLS_SID}]})
    assert {c["key"]: c["state"] for c in e.check(NAME)}["tls_only"] == "differs"
    assert e.apply(e.plan_change(NAME, Recipe(tags={"Owner": "pat"})))["ok"]
    assert json.loads(settings(s3)["policy"])["Statement"] == [part, WHOLE]     # the other one is kept, and no name is there twice
