"""The shared S3-compatible engine (plan G4): profiles, addresses, access, engine, pages, on stand-in answers.

No network: every client is the StandInS3 (or a recorder) behind the engine's allowed-calls list.
Moved here from tidewater-s3; tw-s3 keeps its own endpoint_url tests.
"""

from __future__ import annotations

import io
import json
from dataclasses import replace

import pytest
from tidewater_toolkit.aws import CallRefused
from tidewater_toolkit.plan import PlanError

from tidewater_toolkit.s3compat import (AWS, BUILT_IN, ENGINE_ALLOWED, FEATURES, LOCALSTACK, Engine, EndpointAccess,
                                   EndpointRefused, ProfileError, Recipe, check_endpoint, load_profile,
                                   profile_from_dict)
from tidewater_toolkit.s3compat import pages as PG
from tidewater_toolkit.s3compat.addresses import is_loopback
from tidewater_toolkit.s3compat.engine import OLD_VERSIONS_ID, TLS_SID, EnginePlan, name_problem
from tidewater_toolkit.s3compat.standin import STAND_IN_CASES, StandInAccess, StandInS3

NAME = "made-up-bucket"
GUARDS = ("private", "acls_off", "versioning", "encryption", "tls_only", "lifecycle", "record")


def bare(**more):
    """A made-up provider with only the given features."""
    d = {"key": "made-up", "label": "Made-up Cloud", "endpoint": "https://s3.{region}.example.com",
         "regions": ["eu-1", "us-2"], "features": []}
    d.update(more)
    return profile_from_dict(d)


def engine(profile=LOCALSTACK, s3=None, **kw):
    s3 = s3 or StandInS3(profile)
    return Engine(profile, StandInAccess(profile, s3), sleep=lambda _s: None, **kw), s3


def made(profile=LOCALSTACK, recipe=None, region=None):
    e, s3 = engine(profile)
    result = e.apply(e.plan_create(NAME, recipe or Recipe(tags={"Owner": "pat"}), region))
    assert result["ok"], result
    s3.calls.clear()
    return e, s3


def states(checks):
    return {c["key"]: c["state"] for c in checks}


# ------------------------------------------------------------ profiles

def test_built_in_profiles_are_aws_and_localstack():
    assert set(BUILT_IN) == {"aws", "localstack"}
    assert AWS.features == LOCALSTACK.features == frozenset(FEATURES)
    assert AWS.endpoint_for("eu-west-2") is None
    assert LOCALSTACK.endpoint_for("us-east-1") == "http://localhost:4566"
    assert LOCALSTACK.for_tests and not AWS.for_tests


@pytest.mark.parametrize("profile", list(BUILT_IN.values()), ids=list(BUILT_IN))
@pytest.mark.parametrize("feature", list(FEATURES))
def test_every_declared_feature_has_a_stand_in_case(profile, feature):
    assert feature in STAND_IN_CASES
    if profile.offers(feature):
        e, _ = made(profile)
        fact = e.read(NAME)[feature]
        assert fact.state == "read", fact
        for method in STAND_IN_CASES[feature]:
            assert callable(getattr(StandInS3(profile), method))


@pytest.mark.parametrize("feature", list(FEATURES))
def test_a_feature_left_out_is_not_on_this_provider_and_never_called(feature):
    profile = bare(features=[f for f in FEATURES if f != feature], encryption_kinds=["SSE-S3"])
    e, s3 = made(profile, region="eu-1")
    assert e.read(NAME)[feature].state == "not-on-provider"
    called = {m for m, _ in s3.calls}
    assert not called & set(STAND_IN_CASES[feature])
    e2, s3b = engine(profile)
    plan = e2.plan_create(NAME, region="eu-1")
    assert not {c.operation for c in plan.calls} & {"".join(p.title() for p in m.split("_"))
                                                    for m in STAND_IN_CASES[feature]}
    assert any(feature != "tagging" and FEATURES[feature] in x for x in plan.notes + plan.limits) or \
        feature in ("object_lock", "logging", "replication", "notifications", "metrics", "cors", "tagging")


def test_a_provider_that_says_not_implemented_reads_as_not_on_this_provider():
    e, s3 = made()
    s3.fail["get_bucket_cors"] = "NotImplemented"
    assert e.read(NAME)["cors"].to_dict() == {"feature": "cors", "state": "not-on-provider", "value": None,
                                                "code": "NotImplemented"}


@pytest.mark.parametrize("change, words", [
    ({"features": ["teleport"]}, "unknown features: teleport"),
    ({"secret_access_key": "x"}, "keys never go in a profile"),
    ({"notes": {"versioning": 3}}, "notes map a feature"),
    ({"notes": {"teleport": "x"}}, "notes map a feature"),
    ({"regions": []}, "at least one region"),
    ({"regions": ["Bad Region"]}, "is not a region name"),
    ({"default_region": "mars-1"}, "default_region must be one of"),
    ({"key": "Made Up"}, "key uses lowercase"),
    ({"label": 3}, "label is required"),
    ({"endpoint": "https://{account_id}.example.com"}, "endpoint_values does not list"),
    ({"endpoint": "http://s3.example.com"}, "plain http is only for a server on this machine"),
    ({"endpoint": "https://pat:pw@example.com"}, "must not hold a user name"),
    ({"prices": {"storage_gb_month": -1}}, "0 or more"),
    ({"prices": {"lunch": 1}}, "prices may set"),
    ({"addressing": "sideways"}, "virtual or path"),
    ({"always_private": "yes"}, "true or false"),
    ({"regions": "eu-1"}, "list of words"),
    ({"encryption_kinds": ["ROT13"], "features": ["encryption"]}, "encryption_kinds may be"),
    ({"encryption_kinds": [], "features": ["encryption"]}, "at least one kind"),
    ({"colour": "blue"}, "unknown profile settings: colour"),
])
def test_profile_mistakes_are_said_in_plain_words(change, words):
    with pytest.raises(ProfileError, match=words):
        bare(**change)


def test_profile_not_a_table():
    with pytest.raises(ProfileError, match="table"):
        profile_from_dict(["no"])


def test_profile_from_toml_file(tmp_path):
    path = tmp_path / "made-up.toml"
    path.write_text('[profile]\nkey = "made-up"\nlabel = "Made-up Cloud"\nendpoint = "https://{account_id}.example.com"\n'
                    'endpoint_values = ["account_id"]\nregions = ["auto"]\nfeatures = ["versioning"]\n'
                    '[profile.prices]\nstorage_gb_month = 0.015\n', encoding="utf-8")
    p = load_profile(path)
    assert p.endpoint_for("auto", {"account_id": "abc123"}) == "https://abc123.example.com"
    assert p.price("storage_gb_month") == 0.015
    assert p.price("egress_gb") is None
    assert p.price("egress_gb", {"egress_gb": 0.01}) == 0.01
    assert p.to_dict()["endpoint_values"] == ["account_id"]
    with pytest.raises(ProfileError, match="needs account_id"):
        p.endpoint_for("auto")
    with pytest.raises(ProfileError, match="only letters"):
        p.endpoint_for("auto", {"account_id": "a.b/c"})
    with pytest.raises(ProfileError, match="has no region"):
        p.endpoint_for("eu-1", {"account_id": "x"})
    with pytest.raises(ProfileError, match="not found"):
        load_profile(tmp_path / "missing.toml")
    (tmp_path / "bad.toml").write_text("= =", encoding="utf-8")
    with pytest.raises(ProfileError, match="not valid TOML"):
        load_profile(tmp_path / "bad.toml")


@pytest.mark.parametrize("region", ["other.example/", "a.b", "x@other", "", "eu 1", "-eu"])
def test_a_region_never_changes_the_address(region):
    """A provider that takes any region puts the name into its address: it must not lead to another host."""
    anywhere = bare(regions=["eu-1", "*"])
    assert anywhere.endpoint_for("ap-9") == "https://s3.ap-9.example.com"
    with pytest.raises(ProfileError, match="is not a region name"):
        anywhere.endpoint_for(region)
    if region:      # none given is the provider's own first region
        for profile in (anywhere, AWS):
            plan = engine(profile)[0].plan_create(NAME, region=region)
            assert "is not a region name" in plan.refused and not plan.calls


def test_why_not_carries_the_profiles_note():
    p = bare(notes={"versioning": "the provider keeps no old versions"})
    assert p.why_not("versioning") == "Versioning: not on this provider (the provider keeps no old versions)"
    with pytest.raises(ProfileError):
        p.offers("teleport")


# ------------------------------------------------------------ addresses and access

@pytest.mark.parametrize("url", ["https://s3.example.com", "http://localhost:4566", "http://127.0.0.1:9000",
                                 "http://[::1]:4566", "https://s3.eu-1.example.com/base"])
def test_addresses_taken(url):
    assert check_endpoint(url) == url


@pytest.mark.parametrize("url, words", [
    ("http://s3.example.com", "plain http"), ("ftp://x", "is not an address"), ("https://pat@example.com", "user name"),
    ("https://s3.example.com/?x=1", "is not an address"), ("localhost:4566", "is not an address")])
def test_addresses_refused(url, words):
    with pytest.raises(EndpointRefused, match=words):
        check_endpoint(url)


def test_is_loopback():
    assert is_loopback("http://localhost:4566") and not is_loopback("https://s3.example.com")
    assert not is_loopback(None) and not is_loopback("nonsense")


class Recorder:
    def __init__(self):
        self.sessions, self.clients = [], []

    def __call__(self, **kw):
        self.sessions.append(kw)
        return self

    def client(self, service, **kw):
        self.clients.append((service, kw))
        return StandInS3(LOCALSTACK)


def test_access_sends_the_profiles_address_and_the_own_keys_profile():
    rec = Recorder()
    a = EndpointAccess(LOCALSTACK, keys_profile="made-up-profile", session_factory=rec)
    a.client("s3", "us-east-1").list_buckets()
    assert rec.sessions == [{"profile_name": "made-up-profile"}]
    assert rec.clients == [("s3", {"region_name": "us-east-1", "endpoint_url": "http://localhost:4566"})]
    assert a.client("s3", "us-east-1") is a.client("s3", "us-east-1")


def test_access_for_aws_uses_aws_addresses_and_an_own_address_wins():
    rec = Recorder()
    EndpointAccess(AWS, session_factory=rec).client("s3", "eu-west-2")
    assert rec.clients[-1] == ("s3", {"region_name": "eu-west-2"}) and rec.sessions == [{}]
    EndpointAccess(AWS, endpoint_url="http://localhost:4567", session_factory=rec).client("s3", "eu-west-2")
    assert rec.clients[-1][1]["endpoint_url"] == "http://localhost:4567"
    with pytest.raises(EndpointRefused):
        EndpointAccess(AWS, endpoint_url="http://s3.example.com")


def test_access_refuses_any_call_off_the_list_before_it_is_sent():
    a = EndpointAccess(LOCALSTACK, session_factory=Recorder())
    client = a.client("s3", "us-east-1")
    for method in ("get_object", "put_object", "delete_object", "delete_objects", "put_bucket_acl",
                   "delete_bucket_policy", "delete_public_access_block"):
        with pytest.raises(CallRefused):
            getattr(client, method)
    with pytest.raises(ProfileError, match="no iam calls"):
        a.client("iam", "us-east-1")


def test_access_with_real_boto3_sets_path_addressing_and_user_agent():
    a = EndpointAccess(LOCALSTACK)
    client = a.client("s3", "us-east-1")
    assert client.meta.endpoint_url == "http://localhost:4566"
    assert client.meta.config.s3["addressing_style"] == "path"
    assert "tw-s3compat/1" in client.meta.config.user_agent_extra


def test_the_engine_never_touches_objects():
    ops = set(ENGINE_ALLOWED["s3"])
    assert ENGINE_ALLOWED.keys() == {"s3"}
    assert not {op for op in ops if op.endswith(("Object", "Objects")) or op.startswith(("GetObject", "PutObject"))
                and op != "GetObjectLockConfiguration"}
    assert {"ListObjectVersions", "ListMultipartUploads"} <= ops  # emptiness only


# ------------------------------------------------------------ create, check, change, delete

def test_create_on_localstack_holds_every_guardrail():
    e, s3 = engine()
    plan = e.plan_create(NAME, Recipe(tags={"Owner": "pat"}))
    assert [c.operation for c in plan.calls] == [
        "CreateBucket", "PutBucketTagging", "PutPublicAccessBlock", "PutBucketOwnershipControls",
        "PutBucketVersioning", "PutBucketEncryption", "PutBucketPolicy", "PutBucketLifecycleConfiguration"]
    assert plan.calls[0].parameters == {"Bucket": NAME}
    assert not plan.limits
    result = e.apply(plan)
    assert result["ok"] and set(states(result["check"]).values()) == {"ok"}
    assert s3.buckets[NAME]["settings"]["tagging"] == [{"Key": "ManagedBy", "Value": "tidewater-buckets"},
                                                       {"Key": "Owner", "Value": "pat"}]
    assert "http://localhost:4566" in plan.text() and "Details, the exact S3 API calls in order:" in plan.text()
    assert "AWS calls" not in plan.text() and "object_lock" not in states(result["check"])


def test_details_say_aws_calls_only_for_aws_itself():
    e, _ = engine(AWS)
    text = e.plan_create(NAME, region="eu-west-2").text()
    assert "on AWS (eu-west-2)" in text and "Details, the exact AWS calls in order:" in text
    e, _ = engine(bare(features=["versioning"]))
    text = e.plan_create(NAME, region="eu-1").text()
    assert "Details, the exact S3 API calls in order:" in text and "AWS calls" not in text


# ------------------------------------------------------------ object lock, only when the bucket is made

LOCKED = Recipe(tags={"Owner": "pat"}, object_lock=True)


def test_object_lock_is_off_unless_asked_and_set_by_create_bucket():
    assert Recipe().object_lock is False
    e, s3 = engine()
    plan = e.plan_create(NAME, LOCKED)
    assert plan.calls[0].operation == "CreateBucket"
    assert plan.calls[0].parameters == {"Bucket": NAME, "ObjectLockEnabledForBucket": True}
    assert [c.operation for c in plan.calls[1:]] == [c.operation for c in e.plan_create(NAME).calls[1:]]
    text = plan.text()
    assert "  - Make the bucket, with object lock on (it can never be turned off)" in text
    assert '"ObjectLockEnabledForBucket": true' in text
    result = e.apply(EnginePlan.from_dict(json.loads(json.dumps(plan.to_dict()))))
    assert result["ok"] and set(states(result["check"]).values()) == {"ok"}
    assert result["check"][-1] == {"key": "object_lock", "label": "Object lock", "state": "ok",
                                   "line": "Object lock is on; it can never be turned off."}
    assert e.read(NAME)["object_lock"].value == "on"
    assert e.plan_change(NAME, LOCKED).calls == [] and not e.plan_change(NAME, LOCKED).notes
    made_plain, _ = made()
    assert made_plain.read(NAME)["object_lock"].value == "off"


@pytest.mark.parametrize("features, recipe, words", [
    (["versioning", "tagging"], LOCKED, "object lock cannot be turned on: Object lock: not on this provider"),
    (["object_lock", "tagging"], LOCKED, "object lock cannot be turned on: Versioning: not on this provider"),
    (["object_lock", "versioning"], Recipe(object_lock="yes"), "object lock is on or off"),
])
def test_object_lock_refusals(features, recipe, words):
    e, s3 = engine(bare(features=features))
    plan = e.plan_create(NAME, recipe, "eu-1")
    assert words in plan.refused and not plan.calls and "Nothing will be sent." in plan.text()
    assert not s3.calls


def test_a_provider_that_takes_the_call_and_sets_no_lock_is_said():
    class Forgetful(StandInS3):
        def create_bucket(self, **kw):
            kw.pop("ObjectLockEnabledForBucket", None)
            return super().create_bucket(**kw)

    e, _ = engine(s3=Forgetful(LOCALSTACK))
    result = e.apply(e.plan_create(NAME, LOCKED))
    found = result["check"][-1]
    assert found["key"] == "object_lock" and found["state"] == "differs" and "fix" not in found
    assert "the provider did not set it" in found["line"]
    e, s3 = engine()
    s3.fail["get_object_lock_configuration"] = "AccessDenied"
    assert e.apply(e.plan_create(NAME, LOCKED))["check"][-1]["line"] == "Could not read object lock (AccessDenied)."


def test_a_change_plan_never_sets_object_lock_and_says_so():
    e, s3 = made()
    plan = e.plan_change(NAME, LOCKED)
    assert plan.calls == [] and plan.refused is None
    assert plan.notes == [f"Object lock is set only when a bucket is made; {NAME}'s is not on and stays so."]
    assert not [m for m, _ in s3.calls if not m.startswith(("get_", "list_"))]


def _cut_off(lock):
    """A bucket as a create leaves it when it stops right after CreateBucket."""
    e, s3 = engine()
    kw = {"ObjectLockEnabledForBucket": True} if lock else {}
    s3.create_bucket(Bucket=NAME, **kw)
    return e, s3


def test_going_on_with_a_create_keeps_to_the_plans_object_lock():
    e, s3 = _cut_off(lock=True)
    result = e.apply(e.plan_create(NAME, LOCKED), resume=True)
    assert result["ok"] and set(states(result["check"]).values()) == {"ok"}
    assert [m for m, _ in s3.calls].count("create_bucket") == 1
    e, s3 = _cut_off(lock=False)
    with pytest.raises(PlanError, match="was made without object lock"):
        e.apply(e.plan_create(NAME, LOCKED), resume=True)
    e, s3 = _cut_off(lock=True)
    with pytest.raises(PlanError, match="has object lock on, which this plan does not ask for"):
        e.apply(e.plan_create(NAME, Recipe(tags={"Owner": "pat"})), resume=True)
    e, s3 = _cut_off(lock=True)
    s3.fail["get_object_lock_configuration"] = "AccessDenied"
    with pytest.raises(PlanError, match="could not look at"):
        e.apply(e.plan_create(NAME, LOCKED), resume=True)
    assert not [m for m, _ in s3.calls if m.startswith("put_")]


def test_create_sends_the_region_unless_the_profile_says_not():
    e, _ = engine()
    assert e.plan_create(NAME, region="eu-west-2").calls[0].parameters == {
        "Bucket": NAME, "CreateBucketConfiguration": {"LocationConstraint": "eu-west-2"}}
    p = bare(location_constraint=False)
    e2, _ = engine(p)
    assert e2.plan_create(NAME, region="us-2").calls[0].parameters == {"Bucket": NAME}


@pytest.mark.parametrize("name, region, recipe, words", [
    ("Bad_Name", None, Recipe(), "3 to 63"),
    ("a.b.c", None, Recipe(), "3 to 63"),
    ("xn-made-up", None, Recipe(), "keeps for itself"),
    ("made--up", None, Recipe(), "keeps for itself"),
    (NAME, "mars-1", Recipe(), None),
    (NAME, None, Recipe(encryption="SSE-KMS"), "needs a key"),
    (NAME, None, Recipe(old_version_days=0), "1 to 3650"),
    (NAME, None, Recipe(tags={"ManagedBy": "me"}), "ManagedBy is the tool's"),
])
def test_create_refusals(name, region, recipe, words):
    e, _ = engine(bare(regions=["eu-1"], features=["encryption"], encryption_kinds=["SSE-S3"])
                  if region == "mars-1" else LOCALSTACK)
    plan = e.plan_create(name, recipe, region)
    assert plan.refused and not plan.calls
    if words:
        assert words in plan.refused
    else:
        assert "has no region mars-1" in plan.refused
    assert plan.text().endswith("Nothing will be sent.")
    with pytest.raises(PlanError, match="refused"):
        e.apply(plan)


def test_a_kind_of_encryption_the_provider_lacks_is_refused():
    e, _ = engine(bare(features=["encryption"], encryption_kinds=["SSE-S3"]))
    assert "offers SSE-S3 encryption, not SSE-KMS" in e.plan_create(NAME, Recipe(encryption="SSE-KMS",
                                                                               kms_key="alias/x"), "eu-1").refused


def test_sse_kms_with_a_key():
    e, s3 = engine()
    r = Recipe(encryption="SSE-KMS", kms_key="alias/made-up")
    assert e.apply(e.plan_create(NAME, r))["ok"]
    assert states(e.check(NAME, r))["encryption"] == "ok"
    assert states(e.check(NAME))["encryption"] == "differs"
    rule = s3.buckets[NAME]["settings"]["encryption"]["Rules"][0]
    assert rule["ApplyServerSideEncryptionByDefault"] == {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "alias/made-up"}


OWN_CHOICES = Recipe(encryption="SSE-KMS", kms_key="alias/made-up", old_version_days=30, unfinished_upload_days=3, tags={"Owner": "pat"})


def test_the_check_after_a_plan_compares_with_the_choices_it_was_made_for():
    e, s3 = engine()
    result = e.apply(json.loads(json.dumps(e.plan_create(NAME, OWN_CHOICES).to_dict())))     # as from a plan file
    assert result["ok"] and set(states(result["check"]).values()) == {"ok"}
    # A change of one thing: the settings it leaves alone are the person's choices too.
    result = e.apply(e.plan_change(NAME, replace(OWN_CHOICES, tags={"Owner": "ana"})))
    assert [c["operation"] for c in result["calls"]] == ["PutBucketTagging"]
    assert set(states(result["check"]).values()) == {"ok"}


@pytest.mark.parametrize("call, key", [("put_bucket_encryption", "encryption"), ("put_bucket_lifecycle_configuration", "lifecycle"),
                                       ("put_bucket_tagging", "record")])
def test_the_check_after_a_plan_still_finds_what_the_provider_did_not_set(monkeypatch, call, key):
    e, s3 = engine()
    monkeypatch.setattr(s3, call, lambda **asked: {}, raising=False)
    result = e.apply(e.plan_create(NAME, OWN_CHOICES))
    assert result["ok"] and [k for k, state in states(result["check"]).items() if state != "ok"] == [key]


def test_a_bucket_as_made_needs_no_change():
    e, s3 = made()
    plan = e.plan_change(NAME, Recipe(tags={"Owner": "pat"}))
    assert plan.calls == [] and plan.refused is None
    assert "Calls: none, nothing to do." in plan.text()
    assert all(m.startswith(("get_", "list_")) for m, _ in s3.calls)


DRIFT = {
    "private": ("public_access_block", {"BlockPublicAcls": False, "IgnorePublicAcls": True, "BlockPublicPolicy": True,
                                        "RestrictPublicBuckets": True}, "PutPublicAccessBlock"),
    "acls_off": ("ownership_controls", {"Rules": [{"ObjectOwnership": "ObjectWriter"}]}, "PutBucketOwnershipControls"),
    "versioning": ("versioning", "Suspended", "PutBucketVersioning"),
    "encryption": ("encryption", {"Rules": []}, "PutBucketEncryption"),
    "tls_only": ("policy", json.dumps({"Statement": []}), "PutBucketPolicy"),
    "lifecycle": ("lifecycle", [], "PutBucketLifecycleConfiguration"),
    "record": ("tagging", [{"Key": "ManagedBy", "Value": "tidewater-buckets"}], "PutBucketTagging"),
}


@pytest.mark.parametrize("key", list(DRIFT))
def test_each_difference_is_found_and_only_it_is_repaired(key):
    feature, value, call = DRIFT[key]
    e, s3 = made()
    s3.buckets[NAME]["settings"][feature] = value
    found = {c["key"]: c for c in e.check(NAME, Recipe(tags={"Owner": "pat"}))}
    assert found[key]["state"] == "differs" and found[key]["fix"] is True
    assert [k for k, c in found.items() if c["state"] != "ok"] == [key]
    plan = e.plan_change(NAME, Recipe(tags={"Owner": "pat"}))
    assert [c.operation for c in plan.calls] == [call]
    result = e.apply(plan, plan.confirm)        # the lifecycle's asks for the name (test_s3compat_typed_name.py)
    assert result["ok"] and set(states(result["check"]).values()) == {"ok"}


def test_change_keeps_other_policy_statements_lifecycle_rules_and_tags():
    e, s3 = made()
    other = {"Sid": "ReadForAnalytics", "Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::111122223333:root"},
             "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{NAME}/*"}
    s3.buckets[NAME]["settings"]["policy"] = json.dumps({"Statement": other})
    s3.buckets[NAME]["settings"]["lifecycle"] = [{"ID": "theirs", "Status": "Enabled", "Filter": {"Prefix": "tmp/"},
                                                  "Expiration": {"Days": 3}}]
    s3.buckets[NAME]["settings"]["tagging"].append({"Key": "Team", "Value": "made-up"})
    plan = e.plan_change(NAME, Recipe(tags={"Owner": "pat"}))
    ops = {c.operation: c for c in plan.calls}
    assert set(ops) == {"PutBucketPolicy", "PutBucketLifecycleConfiguration"}
    policy = json.loads(ops["PutBucketPolicy"].parameters["Policy"])
    assert [s.get("Sid") for s in policy["Statement"]] == ["ReadForAnalytics", TLS_SID]
    assert "keeping the policy's other statements" in ops["PutBucketPolicy"].purpose
    rules = ops["PutBucketLifecycleConfiguration"].parameters["LifecycleConfiguration"]["Rules"]
    assert [r["ID"] for r in rules] == ["theirs", OLD_VERSIONS_ID, "tidewater-unfinished-uploads"]
    assert e.apply(plan, NAME)["ok"]        # nothing deleted old versions before
    s3.buckets[NAME]["settings"]["tagging"] = [{"Key": "ManagedBy", "Value": "tidewater-buckets"},
                                               {"Key": "Team", "Value": "made-up"}]
    tags = e.plan_change(NAME, Recipe(tags={"Owner": "pat"})).calls[0].parameters["Tagging"]["TagSet"]
    assert {"Key": "Team", "Value": "made-up"} in tags and {"Key": "Owner", "Value": "pat"} in tags


def test_change_and_delete_leave_a_bucket_not_managed_alone():
    e, s3 = made()
    s3.buckets[NAME]["settings"]["tagging"] = [{"Key": "ManagedBy", "Value": "someone-else"}]
    assert "not marked as managed" in e.plan_change(NAME).refused
    assert "left alone" in e.plan_delete(NAME, NAME).refused


def test_change_refused_when_something_could_not_be_read():
    e, s3 = made()
    s3.fail["get_bucket_encryption"] = "AccessDenied"
    assert states(e.check(NAME))["encryption"] == "not-read"
    assert "could not read default encryption (AccessDenied)" in e.plan_change(NAME).refused


@pytest.mark.parametrize("op", ["plan_change", "plan_delete"])
def test_a_missing_bucket_is_said(op):
    e, _ = engine()
    plan = getattr(e, op)("no-such-bucket", *(["no-such-bucket"] if op == "plan_delete" else []))
    assert plan.refused == "there is no bucket no-such-bucket on this provider"


def test_region_lookup_trouble_is_said():
    e, s3 = made()
    s3.fail["get_bucket_location"] = "AccessDenied"
    assert e.plan_change(NAME).refused == f"could not find {NAME}'s region (AccessDenied)"


def test_delete_needs_the_name_typed_back_and_an_empty_bucket():
    e, s3 = made()
    assert "type the bucket's name back" in e.plan_delete(NAME, "wrong").refused
    s3.buckets[NAME]["objects"] = 3
    assert "is not empty" in e.plan_delete(NAME, NAME).refused
    s3.buckets[NAME]["objects"], s3.buckets[NAME]["uploads"] = 0, 1
    assert "unfinished uploads" in e.plan_delete(NAME, NAME).refused
    s3.buckets[NAME]["uploads"] = 0
    s3.fail["list_object_versions"] = "AccessDenied"
    assert "could not see whether" in e.plan_delete(NAME, NAME).refused
    del s3.fail["list_object_versions"]
    plan = e.plan_delete(NAME, NAME)
    assert [c.operation for c in plan.calls] == ["DeleteBucket"]
    assert ("list_object_versions", {"Bucket": NAME, "MaxKeys": 1}) in s3.calls
    with pytest.raises(PlanError, match="type the bucket's name back"):
        e.apply(plan)
    with pytest.raises(PlanError, match="type the bucket's name back"):
        e.apply(plan, typed="wrong")
    result = e.apply(plan.to_dict(), typed=NAME)
    assert result == {"ok": True, "calls": [{"operation": "DeleteBucket", "ok": True}], "bucket": NAME,
                      "action": "delete", "gone": True}


def test_delete_on_a_provider_without_tags_names_the_limit():
    p = bare(features=["versioning"])
    e, s3 = made(p, region="eu-1")
    plan = e.plan_delete(NAME, NAME)
    assert plan.calls and any("cannot tell that it made this bucket" in x for x in plan.limits)


def test_plan_files_are_sealed_and_checked():
    e, _ = engine()
    doc = e.plan_create(NAME).to_dict()
    assert EnginePlan.from_dict(json.loads(json.dumps(doc))).body() == {k: v for k, v in doc.items() if k != "checksum"}
    tampered = {**doc, "bucket": "other-bucket"}
    with pytest.raises(PlanError, match="changed after it was made"):
        e.apply(tampered)
    with pytest.raises(PlanError, match="not a S3-compatible plan"):
        EnginePlan.from_dict({"kind": "other"})
    with pytest.raises(PlanError, match="malformed"):
        EnginePlan.from_dict({"kind": "tidewater-s3compat-plan", "version": 1})
    other, _ = engine(bare(features=["versioning"]))
    with pytest.raises(PlanError, match="for localstack, not made-up"):
        other.apply(doc)


def test_apply_stops_at_the_first_failure():
    e, s3 = engine()
    s3.fail["put_bucket_ownership_controls"] = "AccessDenied"
    result = e.apply(e.plan_create(NAME))
    assert not result["ok"]
    assert result["failed"] == {"operation": "PutBucketOwnershipControls", "code": "AccessDenied"}
    assert [x["operation"] for x in result["calls"]] == ["CreateBucket", "PutBucketTagging", "PutPublicAccessBlock",
                                                         "PutBucketOwnershipControls"]


def test_a_bucket_not_seen_yet_after_create_is_waited_out():
    class Slow(StandInS3):
        misses = 2

        def put_public_access_block(self, **kw):
            if self.misses:
                self.misses -= 1
                self.calls.append(("put_public_access_block", kw))
                from tidewater_toolkit.s3compat.standin import error
                raise error("NoSuchBucket", "PutPublicAccessBlock")
            return super().put_public_access_block(**kw)

    waits = []
    s3 = Slow(LOCALSTACK)
    e = Engine(LOCALSTACK, StandInAccess(LOCALSTACK, s3), sleep=waits.append)
    assert e.apply(e.plan_create(NAME))["ok"]
    assert len(waits) == 2


def test_apply_reports_each_call_as_it_goes():
    e, _ = engine()
    seen = []
    e.apply(e.plan_create(NAME), on_call=seen.append)
    assert len(seen) == 8 and all(x["ok"] for x in seen)


def test_apply_finishes_and_says_so_when_its_progress_cannot_be_written_down():
    e, _ = engine()

    def full(_entry):
        raise OSError(28, "No space left on device")

    result = e.apply(e.plan_create(NAME), on_call=full)
    assert result["ok"] and len(result["calls"]) == 8 and "the disk is full" in result["unsaved"]
    e, _ = engine()
    assert "unsaved" not in e.apply(e.plan_create(NAME))


# ------------------------------------------------------------ guardrails held by the provider

def test_guardrails_a_provider_holds_on_its_own_are_met_and_said():
    p = bare(features=["versioning", "tagging"], always_private=True, always_encrypted=True, https_only=True)
    e, _ = made(p, region="eu-1")
    found = {c["key"]: c for c in e.check(NAME)}
    assert found["private"]["line"] == "Made-up Cloud keeps every bucket private on its own."
    assert found["encryption"]["line"] == "Made-up Cloud encrypts every object on its own."
    assert found["tls_only"]["line"] == "Made-up Cloud answers only on https."
    assert found["acls_off"]["state"] == "provider-limit"
    assert found["lifecycle"]["state"] == "not-on-provider"
    plan = engine(p)[0].plan_create(NAME, region="eu-1")
    assert any("keeps every bucket private" in n for n in plan.notes)


def test_limits_on_a_bare_provider_are_named_never_skipped():
    p = bare()
    e, _ = engine(p)
    plan = e.plan_create(NAME, region="eu-1")
    assert [c.operation for c in plan.calls] == ["CreateBucket"]
    text = plan.text()
    for words in ("Public access block: not on this provider", "ACLs cannot be turned off",
                  "Versioning: not on this provider", "objects may be kept unencrypted",
                  "plain http cannot be refused", "Bucket tags: not on this provider"):
        assert words in text


# ------------------------------------------------------------ list and region

def test_list_buckets_follows_pages():
    class Paged(StandInS3):
        def list_buckets(self, **kw):
            self.calls.append(("list_buckets", kw))
            if "ContinuationToken" not in kw:
                return {"Buckets": [{"Name": "a-made-up"}], "ContinuationToken": "t1"}
            return {"Buckets": [{"Name": "b-made-up", "CreationDate": "2026-01-01"}]}
    e = Engine(LOCALSTACK, StandInAccess(LOCALSTACK, Paged(LOCALSTACK)))
    assert e.list_buckets() == [{"name": "a-made-up", "created": None}, {"name": "b-made-up", "created": "2026-01-01"}]


def test_region_of_reads_s3s_answers():
    e, s3 = made(region="eu-west-2")
    assert e.region_of(NAME) == "eu-west-2"
    s3.buckets[NAME]["region"] = "us-east-1"
    assert e.region_of(NAME) == "us-east-1"
    p = bare(features=["tagging"])
    e2, s3b = made(p, region="eu-1")
    assert e2.region_of(NAME) == "eu-1"
    s3b.buckets[NAME]["region"] = "elsewhere-9"
    assert e2.region_of(NAME) == "eu-1"


def test_eu_means_ireland():
    class Eu(StandInS3):
        def get_bucket_location(self, **kw):
            return {"LocationConstraint": "EU"}
    e = Engine(AWS, StandInAccess(AWS, Eu(AWS)))
    assert e.region_of(NAME) == "eu-west-1"


@pytest.mark.parametrize("name", ["abc", "a" * 63, "made-up-1"])
def test_names_taken(name):
    assert name_problem(name) is None


# ------------------------------------------------------------ pages

def rows(n, profile=LOCALSTACK):
    e, s3 = made(profile)
    checks = e.check(NAME, Recipe(tags={"Owner": "pat"}))
    return [{"name": f"made-up-{i:04d}", "region": "us-east-1", "checks": checks} for i in range(n)]


def test_overview_counts_and_limits():
    doc = PG.overview(LOCALSTACK, rows(3))
    assert doc["kind"] == "summary" and doc["line"] == "3 buckets on LocalStack (for tests only)"
    assert [(c["label"], c["value"], c.get("of")) for c in doc["cards"]] == [
        ("Buckets", 3, None), ("Private", 3, 3), ("Versioned", 3, 3), ("Encrypted", 3, 3), ("TLS only", 3, 3)]
    assert "checks" not in doc
    p = bare(features=["versioning", "tagging"])
    drifted = rows(2)
    drifted[0] = {**drifted[0], "checks": [{**c, "state": "differs"} if c["key"] == "versioning" else c
                                           for c in drifted[0]["checks"]]}
    doc = PG.overview(p, drifted, example=True)
    assert doc["example"] is True
    labels = [c["label"] for c in doc["checks"]]
    assert "Differences" in labels and "Public access block" in labels


def test_bucket_list_searches_and_pages_a_thousand_and_more():
    many = rows(1234)
    first = PG.bucket_list(LOCALSTACK, many)
    assert first["line"] == "1,234 buckets" and len(first["rows"]) == PG.PAGE_SIZE + 1
    assert first["rows"][-1]["key"] == "next" and "after=made-up-0099" in first["rows"][-1]["open"]
    last = PG.bucket_list(LOCALSTACK, many, after="made-up-1199")
    assert len(last["rows"]) == 34 and last["rows"][-1]["key"] != "next"
    found = PG.bucket_list(LOCALSTACK, many, q="MADE-UP-12")
    assert found["line"] == "34 of 1,234 buckets"
    assert PG.bucket_list(LOCALSTACK, [])["empty"] == "No buckets on LocalStack yet."
    assert first["actions"][0]["form"] == "/v1/forms/new"
    assert first["rows"][0]["tone"] == "ok" and first["rows"][0]["status"] == "All guardrails hold."


def test_bucket_page_shows_every_feature_and_what_is_missing():
    p = bare(features=["versioning", "tagging", "encryption", "policy", "lifecycle", "public_access_block", "cors"],
             encryption_kinds=["SSE-S3"], notes={"ownership_controls": "ACLs are always on there"})
    e, s3 = made(p, region="eu-1")
    facts = e.read(NAME)
    s3.fail["get_bucket_cors"] = "AccessDenied"
    facts = e.read(NAME)
    doc = PG.bucket_page(p, NAME, "eu-1", facts, e.check(NAME, facts=facts))
    by = {f["label"]: f for f in doc["facts"]}
    assert by["Object ownership (ACLs off)"]["value"] == "not on this provider"
    assert by["Object ownership (ACLs off)"]["details"] == "ACLs are always on there"
    assert by["CORS (browser access)"]["value"] == "not read (AccessDenied)"
    assert by["Default encryption"]["value"] == "SSE-S3"
    assert by["Public access block"]["value"] == "all blocked"
    assert by["Bucket policies"]["value"] == "1 statement, TLS only"
    assert by["Lifecycle rules"]["value"] == "2 rules"
    assert by["Bucket tags"]["value"] == "ManagedBy=tidewater-buckets, Owner=pat"
    assert by["Versioning"]["value"] == "Enabled"
    assert by["ACLs off"]["value"] == "provider limit"
    assert doc["tone"] == "attention"
    delete = [a for a in doc["actions"] if a["key"] == "delete"][0]
    assert delete["confirm_name"] == NAME


def test_new_bucket_form_follows_the_profile():
    full = PG.new_bucket_form(LOCALSTACK)
    keys = [f["key"] for f in full["fields"]]
    assert keys == ["name", "region", "encryption", "kms_key", "old_version_days", "unfinished_upload_days",
                    "object_lock", "owner"]
    assert full["fields"][4]["label"] == "Keep earlier versions for (days)"
    lock = full["fields"][6]
    assert lock["kind"] == "check" and not lock.get("default") and "never be turned off" in lock["help"]
    assert "object_lock" not in [f["key"] for f in PG.new_bucket_form(bare(features=["object_lock", "tagging"]))["fields"]]
    assert full["submit"]["plan"] == {"action": "create", "provider": "localstack"}
    assert [c["value"] for c in full["fields"][1]["choices"]] == ["us-east-1"]
    assert full["fields"][1]["allow_other"] is True
    small = PG.new_bucket_form(bare(features=["versioning"]))
    assert [f["key"] for f in small["fields"]] == ["name", "region"]
    assert "On Made-up Cloud: Public access block: not on this provider" in small["line"]
    assert small["line"].endswith(".") and ".;" not in small["line"]


def test_provider_page_prices_and_keys():
    p = bare(features=["versioning"], prices={"storage_gb_month": 0.006})
    doc = PG.provider_page(p, {"egress_gb": 0.01})
    by = {f["label"]: f["value"] for f in doc["facts"]}
    assert by["Storage, per GB a month"] == "$0.006" and by["Data out, per GB"] == "$0.01"
    assert by["Reads, per 1,000"] == "no price set"
    assert by["CORS (browser access)"] == "not on this provider" and by["Versioning"] == "yes"
    assert "never in Tidewater files" in by["Keys"]
    assert PG.provider_page(LOCALSTACK)["tone"] == "ok"
    assert PG.provider_page(LOCALSTACK)["status"] == "Every guardrail can be held."


def test_provider_limits_need_no_aws():
    assert PG.provider_limits(LOCALSTACK) == []
    assert len(PG.provider_limits(bare())) == 7
