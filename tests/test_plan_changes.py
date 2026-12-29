"""Before and after in plain words (plan_changes) and secrets kept out of plan text (hide).

Made-up values only; the odd states come from a seeded generator, so a
failure repeats. No network, no AWS.
"""

from __future__ import annotations

import copy
import json
import random
import time
from datetime import datetime, timezone

import pytest
from tidewater_toolkit import plan_changes as C
from tidewater_toolkit import plan_words as W
from tidewater_toolkit.cli import calls_text
from tidewater_toolkit.hide import HIDDEN, mask_text, masked, secret_name
from tidewater_toolkit.plan import Call, PlanError, checksum
from tidewater_toolkit.s3compat import LOCALSTACK, Engine, Recipe
from tidewater_toolkit.s3compat.engine import EnginePlan
from tidewater_toolkit.s3compat.standin import StandInAccess, StandInS3

CANARY = "Zq7canary9Xw"   # the made-up secret: never in anything shown
KEY_ID = "AKIA" + "B" * 16
RLO, ESC, BACKSLASH = chr(0x202E), chr(0x1B), chr(92)


def said(before, after, **kw):
    return [c.line for c in C.changes(before, after, **kw)]


@pytest.mark.parametrize("before, after, lines", [
    ({"versioning": False}, {"versioning": True}, ["Versioning: from off to on"]),
    ({"days": 7}, {"days": 30}, ["Days: from 7 to 30"]),
    ({}, {"owner": "data-team"}, ["Owner: set to data-team"]),
    ({"owner": None}, {"owner": "pat"}, ["Owner: set to pat"]),
    ({"owner": "pat"}, {}, ["Owner: removed (was pat)"]),
    ({"owner": ""}, {"owner": "pat"}, ["Owner: from empty to pat"]),
    ({"a": 1, "gone": None}, {"a": 1}, []),
    ({"kms_key_id": "a"}, {"kms_key_id": "b"}, ["KMS key ID: from a to b"]),
    ({"ClusterStatus": "paused"}, {"ClusterStatus": "available"}, ["Cluster status: from paused to available"]),
    ({"readers": ["sam", "kim"]}, {"readers": ["kim", "ana"]}, ["Readers: adds ana; removes sam"]),
    ({"readers": ["a", "b"]}, {"readers": ["b", "a"]}, ["Readers: the same items in another order (see Details)"]),
    ({}, {"readers": ["a", "b"]}, ["Readers: set to a, b"]),
    ({"readers": ["a"]}, {"readers": []}, ["Readers: from a to empty"]),
    ({"size": {"nodes": 2, "node_type": "x"}}, {"size": {"nodes": 4, "node_type": "x"}}, ["Size, nodes: from 2 to 4"]),
    ({"tags": [{"Key": "cost-center", "Value": "1"}]}, {"tags": [{"Key": "cost-center", "Value": "2"}]},
     ["Tags, cost-center: from 1 to 2"]),
    ({"rules": [{"ID": "old", "Days": 1}, {"ID": "b", "Days": 2}]},
     {"rules": [{"ID": "b", "Days": 3}, {"ID": "old", "Days": 1}]}, ["Rules, b, Days: from 2 to 3"]),
    ({"rules": [{"ID": "a"}, {"ID": "b"}]}, {"rules": [{"ID": "b"}, {"ID": "a"}]},
     ["Rules: the same items in another order (see Details)"]),
    ({"rules": [{"ID": "a", "Days": 1}, {"ID": "b"}]}, {"rules": [{"ID": "b"}]}, ["Rules, a: removed (see Details)"]),
    ({"x": 7}, {"x": "7"}, ["X: changes in a way that does not show here (see Details)"]),
    ({"x": "a b"}, {"x": "a  b"}, ["X: changes in a way that does not show here (see Details)"]),
    ({"Policy": '{"Statement": []}'}, {"Policy": '{"Statement":[]}'}, []),
    ({"DataOwner": 1, "data_owner": 1}, {"DataOwner": 2, "data_owner": 1}, ["DataOwner: from 1 to 2"]),
    (None, None, []),
    ("off", "on", ["Settings: from off to on"]),
])
def test_each_kind_of_change_is_one_plain_line(before, after, lines):
    assert said(before, after) == lines


def test_a_policy_is_compared_statement_by_statement():
    def policy(action):
        return json.dumps({"Statement": [{"Sid": "Read", "Action": action}, {"Sid": "Tls", "Effect": "Deny"}]})
    assert said({"Policy": policy("s3:GetObject")}, {"Policy": policy("s3:*")}) == \
        ["Policy, Statement, Read, Action: from s3:GetObject to s3:*"]


def test_labels_and_words_are_the_tools_own():
    found = said({"keep": {"days": 7}, "n": 1}, {"keep": {"days": 1}, "n": 2},
                 labels={"keep.days": "Backups kept", "n": "Nodes"}, words={"days": lambda n: f"{n} day" + "s" * (n != 1)})
    assert found == ["Backups kept: from 7 days to 1 day", "Nodes: from 1 to 2"]
    assert said({}, {"days": 3}, words={"days": lambda n: f"{n:d} days"}) == ["Days: set to 3 days"]


def test_a_label_too_long_keeps_its_end_the_settings_name():
    """Before, the end was cut and the setting's name with it."""
    deep = lambda v: {"parameters": {"wlm_json_configuration": {"Queue etl": {"extra_capacity": v}}}}
    (c,) = C.changes(deep(False), deep(True))
    assert c.label == "...wlm json configuration, Queue etl, extra capacity" and c.line == c.label + ": from off to on"
    assert not c.folded and C.full_lines([c]) == []
    # One that fits is not touched, to the character; one more and its first name goes.
    fits = "a" * 28 + ", " + "b" * 30
    assert len(fits) == C.LONGEST and said({"k": 1}, {"k": 2}, labels={"k": fits}) == [f"{fits}: from 1 to 2"]
    assert said({"k": 1}, {"k": 2}, labels={"k": "a" + fits}) == [f"...{'b' * 30}: from 1 to 2"]
    # The cut is between two names, never inside one, and as many names stay as fit.
    names = ", ".join(["first group", "second group of things", "third group", "queue reports", "priority"])
    assert said({"k": 1}, {"k": 2}, labels={"k": names}) == [
        "...second group of things, third group, queue reports, priority: from 1 to 2"]
    assert said({"k": 1}, {"k": 2}, labels={"k": names.replace("things", "settings")}) == [
        "...third group, queue reports, priority: from 1 to 2"]
    # No comma to cut at (a tool's own long label, or one long name): the last LONGEST characters.
    assert said({"k": 1}, {"k": 2}, labels={"k": "x" * 30 + "The setting's name " * 3}) == [
        "..." + ("x" * 30 + "The setting's name " * 3).strip()[-C.LONGEST:].strip() + ": from 1 to 2"]
    long_name = "n" * 100
    (c,) = C.changes({"tags": [{"Key": long_name, "Value": "a"}]}, {"tags": [{"Key": long_name, "Value": "b"}]})
    assert c.label == "..." + "n" * 57 + "..." and len(c.label) <= C.LONGEST + 6
    # Every label stays short, whatever the depth, and a secret in a label stays out.
    state = lambda v: {"a" * 40: {"b" * 40: {"c" * 40: {f"password={CANARY} " + "d" * 70: v}}}}
    for c in C.changes(state(1), state(2), labels={"x": "y"}):
        assert len(c.label) <= C.LONGEST + 6 and CANARY not in c.line


def test_a_long_value_is_folded_to_the_part_that_differs_and_whole_in_details():
    a, b = "x" * 300 + "OLD" + "y" * 300, "x" * 300 + "NEW" + "y" * 300
    (c,) = C.changes({"note": a}, {"note": b})
    assert c.folded and "OLD" in c.line and "NEW" in c.line and len(c.line) < 200 and "..." in c.line
    assert C.full_lines([c]) == ["  - Note", f'      before: "{a}"', f'      after:  "{b}"']
    assert C.full_lines(C.changes({"n": 1}, {"n": 2})) == []
    (many,) = C.changes({}, {"readers": [f"person-{i}" for i in range(40)]})
    assert many.folded and many.line.endswith("person-4 and 35 more") and "person-39" in many.after
    assert c.to_dict() == {"label": "Note", "line": c.line, "before": c.before, "after": c.after, "folded": True}


def test_text_that_hides_or_reverses_itself_is_written_out():
    (c,) = C.changes({"n": "a"}, {"n": f"b{RLO}c{ESC}[2J\nd"})
    assert c.line == f"N: from a to b{BACKSLASH}u202ec{BACKSLASH}u001b[2J d"
    assert RLO not in c.after and ESC not in c.after


def test_other_kinds_of_value_and_too_deep():
    at = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert said({"at": None, "s": {"b", "a"}}, {"at": at, "s": ("a", "b")}) == ["At: set to Jan 2 2026 00:00:00 UTC"]
    assert "fingerprint" in said({"zip": b"ab"}, {"zip": b"cd"})[0]
    deep = {}
    for _ in range(150):
        deep = {"a": deep}
    with pytest.raises(PlanError, match="nested more than 100 deep"):
        C.changes({}, deep)


# ------------------------------------------------------------ nothing secret shown

@pytest.mark.parametrize("name", ["password", "MasterUserPassword", "DB_PASSWORD", "api-key", "apiKey", "SecretString",
                                  "client_secret", "token", "GITHUB_TOKEN", "SessionToken", "Credentials", "dbpassword",
                                  "aws_secret_access_key", "private_key", "Authorization", "PLAINTEXT_PASSWORDS"])
def test_names_that_are_secret(name):
    assert secret_name(name)


@pytest.mark.parametrize("name", ["SecretArn", "PasswordLength", "token_days", "Owner", "Key", "KMSMasterKeyID", "bypass",
                                  "ClientToken", "ClientRequestToken", "NextToken", "compass", "", "TokenIssueTime",
                                  "HttpTokens", "http_tokens", "MetadataHttpTokens"])
def test_names_that_are_not(name):
    assert not secret_name(name)


def test_the_metadata_setting_is_shown_and_real_tokens_are_not():
    from tidewater_toolkit.hide import HIDDEN, masked
    shown = masked({"MetadataOptions": {"HttpTokens": "required", "HttpEndpoint": "enabled"}, "http_tokens": "optional",
                    "MetadataHttpTokens": "required", "SessionToken": CANARY, "Tokens": [CANARY], "ApiTokens": CANARY,
                    "HttpToken": CANARY})
    assert shown["MetadataOptions"] == {"HttpTokens": "required", "HttpEndpoint": "enabled"}
    assert shown["http_tokens"] == "optional" and shown["MetadataHttpTokens"] == "required"
    assert shown["SessionToken"] == shown["ApiTokens"] == shown["HttpToken"] == HIDDEN and shown["Tokens"] == [HIDDEN]


# Each holds the made-up secret the way real text would.
TEXTS = [
    f"password={CANARY}", f"password: {CANARY}", f"password:{CANARY}", f"PWD = '{CANARY} more'", f'"token": "{CANARY}"',
    f"db_password='it''s {CANARY}'", f"secret='{CANARY}", f"CREATE USER a PASSWORD '{CANARY}'",
    f"create user a identified by '{CANARY}'", f"copy t credentials 'aws_secret_access_key={CANARY}'",
    f"SECRET_ACCESS_KEY '{CANARY}'", f"postgres://pat:{CANARY}@db.example.com/x", f"https://pat:a/b@{CANARY}@h.example.com",
    f"https://b.example.com/k?X-Amz-Signature={CANARY}&x=1", f"Authorization: Basic {CANARY}", f"Bearer {CANARY}{CANARY}",
    f"eyJhbGciOiJI.{CANARY}.{CANARY}", "-----BEGIN " + f"PRIVATE KEY-----\n{CANARY}\n-----END " + "PRIVATE KEY-----",
    "-----BEGIN RSA " + f"PRIVATE KEY-----\n{CANARY}", json.dumps({"password": CANARY}),
    json.dumps({"in": json.dumps({"password": CANARY})}),
]


@pytest.mark.parametrize("text", TEXTS)
def test_secrets_inside_text_are_hidden(text):
    for shown in (mask_text(text), masked(text)):
        assert CANARY not in shown and HIDDEN in shown
        assert masked(shown) == shown   # hiding twice changes nothing
    assert all(CANARY not in line for line in said({"note": "a"}, {"note": text}))
    assert all(CANARY not in line for line in said({"note": text}, {}))


def test_a_name_and_value_pair_kept_as_text():
    assert CANARY not in masked(json.dumps([{"name": "api_token", "value": CANARY}]))


def test_ordinary_text_is_left_alone():
    for text in ("arn:aws:secretsmanager:us-east-1:111122223333:secret:db-AbCdEf", "Basic monitoring", "s3:GetObject",
                 "Rotate the password every 30 days", "https://s3.example.com:9000/a", "refuse plain http (TLS only)",
                 "bearer of news", "token bucket"):
        assert mask_text(text) == text


def test_a_secret_that_changes_is_said_and_not_shown():
    assert said({"password": "a"}, {"password": CANARY}) == [f"Password: changes {HIDDEN}"]
    assert said({}, {"password": CANARY}) == [f"Password: set {HIDDEN}"]
    assert said({"password": CANARY}, {}) == [f"Password: removed {HIDDEN}"]
    assert said({"password": CANARY}, {"password": CANARY}) == []
    assert said({"ManagePassword": False}, {"ManagePassword": True}) == ["Manage password: from off to on"]
    sql = "CREATE USER a PASSWORD '{}'"
    assert said({"sql": sql.format("a")}, {"sql": sql.format(CANARY)}) == [f"SQL: changes {HIDDEN}"]
    assert said({"k": [KEY_ID]}, {"k": [KEY_ID[:-1] + "C"]}) == [f"K: adds {HIDDEN}; removes {HIDDEN}"]
    tags = said({"tags": [{"Key": "db-password", "Value": "a"}]}, {"tags": [{"Key": "db-password", "Value": CANARY}]})
    assert tags == [f"Tags, db-password: changes {HIDDEN}"]
    assert said({"e": {"Name": "token", "Value": "a"}}, {"e": {"Name": "token", "Value": CANARY}}) == \
        [f"E, Value: changes {HIDDEN}"]


def test_a_secret_never_reaches_the_tools_own_words():
    assert said({}, {"password": CANARY}, words={"password": lambda v: f"it is {v}"}) == [f"Password: set {HIDDEN}"]
    assert said({}, {"note": f"token={CANARY}"}, words={"note": lambda v: f"it is {v}"}) == \
        [f"Note: set to it is token={HIDDEN}"]


def test_plan_text_hides_secrets_and_the_call_keeps_them():
    call = Call("CreateCluster", {"MasterUserPassword": CANARY, "Tags": [{"Key": "api-token", "Value": CANARY}],
                                  "Policy": json.dumps({"password": CANARY}), "Nodes": 2},
                f"make it with password={CANARY}", "redshift")
    before = checksum(call.to_dict())
    found = C.changes({"password": "a", "note": "n"}, {"password": CANARY, "note": "n" * 500 + f" token={CANARY}"})
    text = "\n".join(W.plan_lines([call], [f"password={CANARY}"], changes=found) + calls_text([call])) + json.dumps(call.shown())
    assert CANARY not in text and '"Nodes": 2' in text and W.CHANGES_HEAD in text and W.FULL_HEAD in text
    assert call.parameters["MasterUserPassword"] == CANARY and checksum(call.to_dict()) == before


def test_hiding_is_quick_on_odd_text():
    started = time.monotonic()
    for piece in ("password", "://a:", "eyJ", "token='", "a" * 10, "-----BEGIN PRIVATE " + "KEY", "Bearer ", "password  ",
                  BACKSLASH + "'"):
        mask_text(piece * (200_000 // len(piece)))
    assert time.monotonic() - started < 20


def test_a_long_name_in_capitals_is_read_at_once():
    """A tag's key can be 128 characters. One in capitals with a hyphen at its end once kept the tool busy for good."""
    started = time.monotonic()
    for name in ("A" * 127 + "-", "aB" * 60 + "-", "A1" * 60 + "."):
        assert C.changes({}, {name: "x"})[0].line.endswith("set to x")
    assert time.monotonic() - started < 5


# ------------------------------------------------------------ any two states

NAMES = ["owner", "node_type", "Policy", "Tags", "cost-center", "x" * 90, f"odd{RLO}name", "Id", "Name", "Value", "", "a.b"]
SECRETS = ["password", "MasterUserPassword", "api_token", "DB_SECRET"]


def state(r, depth=0):
    pick = r.randrange(11 if depth < 4 else 7)
    if pick < 7:
        return [None, True, r.randrange(5), r.random(), r.choice(["", "a", "b\nc", RLO, "z" * 200]),
                r.choice(TEXTS), f"plain {r.randrange(9)}"][pick]
    if pick == 7:
        return [state(r, depth + 1) for _ in range(r.randrange(4))]
    if pick == 8:
        return [{"Key": r.choice(NAMES), "Value": "v" + str(r.randrange(3))} for _ in range(r.randrange(4))] + \
            [{"Key": r.choice(SECRETS), "Value": CANARY + str(r.randrange(3))}]
    out = {r.choice(NAMES): state(r, depth + 1) for _ in range(r.randrange(5))}
    if r.random() < 0.5:
        out[r.choice(SECRETS)] = r.choice([CANARY, {"in": [CANARY]}, None, CANARY + "2"])
    return json.dumps(out) if pick == 9 else out


def without_none(v):
    if isinstance(v, str) and v and v[0] in "{[":
        try:
            v = json.loads(v)
        except ValueError:
            return v
    if isinstance(v, dict):
        return {k: without_none(x) for k, x in v.items() if x is not None}
    return [without_none(x) for x in v] if isinstance(v, list) else v


@pytest.mark.parametrize("seed", range(40))
def test_any_two_states_every_change_said_nothing_secret_shown(seed):
    r = random.Random(seed)
    for _ in range(25):
        before = {"a": state(r), "b": state(r)}
        after = {"a": state(r), "b": copy.deepcopy(before["b"])} if r.random() < 0.5 else {"a": state(r), "b": state(r)}
        found = C.changes(before, after)
        if json.dumps(without_none(before), sort_keys=True) != json.dumps(without_none(after), sort_keys=True):
            assert found, (before, after)
        for c in found:
            shown = json.dumps(c.to_dict(), ensure_ascii=False) + "".join(C.full_lines([c]))
            assert CANARY not in shown, (before, after)
            assert c.line.isprintable() and len(c.line) < 900, c.line
            assert RLO not in shown and ESC not in shown
        assert C.changes(after, after) == []


# ------------------------------------------------------------ the S3-compatible engine

def test_a_change_plan_says_before_and_after_and_its_file_is_as_it_was():
    s3 = StandInS3(LOCALSTACK)
    e = Engine(LOCALSTACK, StandInAccess(LOCALSTACK, s3), sleep=lambda _s: None)
    create = e.plan_create("made-up-bucket", Recipe(tags={"Owner": "pat"}))
    assert create.changes == [] and W.CHANGES_HEAD not in create.text()
    assert e.apply(create)["ok"]
    settings = s3.buckets["made-up-bucket"]["settings"]
    settings["versioning"] = "Suspended"
    settings["lifecycle"] = []
    settings["tagging"].append({"Key": "api-token", "Value": CANARY})
    plan = e.plan_change("made-up-bucket", Recipe(tags={"Owner": "ana"}))
    assert [c.line for c in plan.changes] == [
        "Versioning: from paused to on", "Earlier versions removed: from never to after 7 days",
        "Unfinished uploads removed: from never to after 7 days", "Tag, Owner: from pat to ana"]
    text = plan.text()
    assert "Before and after:\n  - Versioning: from paused to on" in text and CANARY not in text
    assert "changes" not in plan.to_dict()
    again = EnginePlan.from_dict(plan.to_dict())
    assert again == plan and again.changes == []
    assert CANARY in json.dumps(plan.to_dict())   # the tag is kept, not rewritten as hidden
    assert e.apply(plan, plan.confirm)["ok"]
    assert e.plan_change("made-up-bucket", Recipe(tags={"Owner": "ana"})).changes == []


def test_what_a_plug_in_does_to_the_calls_is_what_is_said():
    """A provider's engine may take calls out or change them (MinIO's does): the lines follow its calls."""
    class Other(Engine):
        def _fix_calls(self, plan, name, recipe, facts, everything):
            super()._fix_calls(plan, name, recipe, facts, everything)
            plan.calls = [c for c in plan.calls if c.operation != "PutBucketVersioning"]
            if not everything:
                policy = {"Statement": [s for s in facts["policy"].value["statements"] if s.get("Sid") != "Anyone"]}
                plan.calls.append(Call("PutBucketPolicy", {"Bucket": name, "Policy": json.dumps(policy)}, "close it", "s3"))

    s3 = StandInS3(LOCALSTACK)
    e = Other(LOCALSTACK, StandInAccess(LOCALSTACK, s3), sleep=lambda _s: None)
    assert e.apply(e.plan_create("made-up-bucket"))["ok"]
    settings = s3.buckets["made-up-bucket"]["settings"]
    policy = json.loads(settings["policy"])
    policy["Statement"] += [{"Sid": "Anyone", "Effect": "Allow", "Principal": "*", "Action": "s3:GetObject"},
                            {"Effect": "Deny", "Principal": "*", "Action": "s3:PutObject"}]
    settings["policy"] = json.dumps(policy)
    plan = e.plan_change("made-up-bucket")
    assert [c.line for c in plan.changes] == ["Access rules, Anyone: removed (see Details)"]
    assert W.FULL_HEAD in plan.text() and '"Action": "s3:GetObject"' in plan.text()
