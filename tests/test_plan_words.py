"""Plans in plain words, the exact calls under Details (plan_words, moved from tidewater-s3 with s3compat).
Offline: made-up calls only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tidewater_toolkit import plan_words as W
from tidewater_toolkit.plan import Call


@pytest.mark.parametrize("service, operation, purpose, words", [
    ("s3", "PutBucketTagging", "Set the tags (ManagedBy marks it as managed by this tool)",
     "Label the bucket with its tags (owner, purpose and the rest), marking it as managed by this tool"),
    ("s3", "PutBucketTagging", "Record old-version rules in the bucket's tags",
     "Write old-version rules into the bucket's tags, as the record"),
    ("s3", "PutBucketOwnershipControls", "anything",
     "Switch off per-object sharing (ACLs), so the bucket's own account owns every object"),
    ("s3", "PutBucketEncryption", "Default encryption with KMS", "Encrypt new objects by default with this account's own key for the region (KMS)"),
    ("s3", "PutBucketEncryption", "Default encryption S3-managed (AES256)", "Encrypt new objects by default with keys S3 manages"),
    ("s3", "PutBucketVersioning", "Switch versioning on",
     "Keep earlier versions of objects that are replaced or deleted (versioning on)"),
    ("s3", "PutBucketPolicy", "Require secure transport", "Rewrite the bucket's access rules: encrypted connections only"),
    ("s3", "PutBucketReplication", "copy new objects to b2 (GLACIER_IR)", "Have S3 copy new objects to b2, stored as Glacier Instant"),
    ("kms", "CreateGrant", "Allow use of the bucket key", "Let them use the bucket's encryption key (KMS)"),
    ("backup", "DeleteBackupPlan", "remove the backup plan", "Remove the backup plan"),
])
def test_each_rule_says_its_call_in_plain_words(service, operation, purpose, words):
    assert W.step(Call(operation, {}, purpose, service)) == words
    assert W.step({"service": service, "operation": operation, "purpose": purpose}) == words


def test_a_rule_fits_only_its_own_service_and_operation():
    assert W.step(Call("PutBucketTagging", {}, "Switch versioning on", "s3")) == "Switch versioning on"
    assert W.step(Call("CreateGrant", {}, "Allow use of the bucket key", "s3")) == "Allow use of the bucket key"


def test_a_call_with_no_reason_still_has_a_line():
    assert W.step(Call("PutBucketTagging", {}, "", "s3")) == "A change with no reason recorded (see Details)"
    assert W.step({"operation": "X", "parameters": {}}) == "A change with no reason recorded (see Details)"


def test_storage_class_names_read_as_words_anywhere_in_a_step():
    assert W.step(Call("X", {}, "move to DEEP_ARCHIVE then STANDARD_IA", "s3")) == \
        "Move to Glacier Deep Archive then Standard-IA"
    assert W.step(Call("X", {}, "MY_STANDARD_IA_THING stays", "s3")) == "MY_STANDARD_IA_THING stays"


def test_details_show_a_policy_as_the_json_it_is_and_leave_the_call_as_it_was():
    policy = {"Version": "2012-10-17", "Statement": [{"Sid": "A", "Effect": "Deny", "Principal": "*",
                                                      "Action": "s3:*", "Resource": "arn:aws:s3:::b"}]}
    call = Call("PutBucketPolicy", {"Bucket": "b", "Policy": json.dumps(policy)}, "Require secure transport", "s3")
    (head, where) = W.details([call])
    assert head == "  1. PutBucketPolicy: Require secure transport"
    assert json.loads(where.split("; parameters: ", 1)[1]) == {"Bucket": "b", "Policy": policy}
    assert W.parameters({"parameters": {"Policy": "{not json"}}) == {"Policy": "{not json"}
    assert call.parameters["Policy"] == json.dumps(policy)   # the plan file keeps the text: checksums still hold


def test_plan_lines_with_and_without_calls():
    call = Call("PutBucketVersioning", {"Bucket": "b"}, "Switch versioning on", "s3")
    assert W.plan_lines([call], ["A note."]) == [
        W.STEPS_HEAD, "  - Keep earlier versions of objects that are replaced or deleted (versioning on)",
        "Note: A note.", "", W.DETAILS_HEAD, "  1. PutBucketVersioning: Switch versioning on",
        '     service s3; parameters: {"Bucket": "b"}']
    assert W.plan_lines([], ["Nothing to do: it is on."]) == [W.NONE_LINE, "Note: Nothing to do: it is on."]
    region_call = SimpleNamespace(operation="CreateRole", purpose="make it", service="iam", region="us-east-1",
                                  parameters={"RoleName": "r"})
    assert W.details([region_call])[1] == '     service iam, region us-east-1; parameters: {"RoleName": "r"}'


def test_the_s3_compatible_engine_reads_plain_then_details():
    from tidewater_toolkit.s3compat.engine import EnginePlan
    calls = [Call("CreateBucket", {"Bucket": "b"}, "make the bucket", "s3"),
             Call("PutBucketVersioning", {"Bucket": "b", "VersioningConfiguration": {"Status": "Enabled"}},
                  "Switch versioning on", "s3")]
    text = EnginePlan(provider="minio", action="create", bucket="b", region="us-east-1", endpoint="http://x:9000",
                      calls=calls, notes=["n"], limits=["l"]).text().splitlines()
    i, j = text.index(W.STEPS_HEAD), text.index(W.DETAILS_HEAD_S3)   # its own address: not AWS
    assert text[i + 1:i + 3] == ["  - Make the bucket",
                                 "  - Keep earlier versions of objects that are replaced or deleted (versioning on)"]
    assert text[i + 3:j] == ["Provider limit: l", "Note: n", ""]
    assert text[j + 1] == "  1. CreateBucket: make the bucket"
    assert text[j + 3] == "  2. PutBucketVersioning: Switch versioning on"
