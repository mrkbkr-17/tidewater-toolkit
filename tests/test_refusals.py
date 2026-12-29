"""Refusals no other test would miss.

Found by taking out each refusal in turn and running the tests: these could be taken out unnoticed. Where there is a
limit, the last value allowed is tried too. Made-up values; no network, no AWS.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from tidewater_toolkit import plan_changes, settings, tags
from tidewater_toolkit.aws import AwsAccess, GuardedClient, RoleSwitchFailed, aws_trouble, sign_in_trouble
from tidewater_toolkit.plan import MAX_DEPTH, PlanError, seal
from tidewater_toolkit.s3compat import LOCALSTACK, Engine
from tidewater_toolkit.s3compat.engine import EnginePlan
from tidewater_toolkit.s3compat.standin import StandInAccess, StandInS3
from tidewater_toolkit.testing import ACCOUNT

ESC = chr(0x1B)
ROLE = f"arn:aws:iam::{ACCOUNT}:role/tool"


# ------------------------------------------------------------ plans

@pytest.mark.parametrize("field", ["notes", "limits"])
@pytest.mark.parametrize("odd", [7, None, ["a"], ESC + "[2K"])
def test_a_note_or_limit_that_is_not_plain_text(field, odd):
    access = StandInAccess(LOCALSTACK, StandInS3(LOCALSTACK))
    body = Engine(LOCALSTACK, access, sleep=lambda _s: None).plan_create("made-up-bucket").body()
    assert EnginePlan.from_dict(seal({**body, field: ["a plain line"]}))
    with pytest.raises(PlanError, match="a note or a limit is not plain text"):
        EnginePlan.from_dict(seal({**body, field: ["a plain line", odd]}))


def test_json_kept_as_text_too_deep_to_compare_is_compared_as_text():
    def nested(inner):
        return "[" * (MAX_DEPTH - 1) + inner + "]" * (MAX_DEPTH - 1)

    assert plan_changes.changes({"policy": nested("1")}, {"policy": nested("1")}) == []
    assert len(plan_changes.changes({"policy": nested("1")}, {"policy": nested("2")})) == 1


# ------------------------------------------------------------ settings

def test_a_tool_cannot_declare_a_setting_of_a_kind_no_file_holds():
    @dataclass(frozen=True)
    class Odd:
        share: float = 0.5

    with pytest.raises(TypeError, match="settings fields must be text, whole numbers"):
        settings.kinds(Odd)


# ------------------------------------------------------------ tag rules

@pytest.mark.parametrize("data", [None, [], "Owner", 3])
def test_tag_rules_that_are_not_a_table(data):
    with pytest.raises(tags.TagRulesError, match="must be a table with a list of tags"):
        tags.parse_rules(data)


def test_too_many_tag_rules():
    rows = [{"key": f"k{n}"} for n in range(tags.MAX_RULES + 1)]
    assert len(tags.parse_rules({"tag": rows[:-1]}).rules) == tags.MAX_RULES
    with pytest.raises(tags.TagRulesError, match=f"at most {tags.MAX_RULES} tag rules"):
        tags.parse_rules({"tag": rows})


def test_too_many_allowed_values():
    values = [f"v{n}" for n in range(tags.MAX_VALUES + 1)]
    rules = tags.parse_rules({"tag": [{"key": "env", "values": [*values[:-1], "v0", " "]}]})   # twins and blanks go
    assert rules.get("env").values == tuple(values[:-1])
    with pytest.raises(tags.TagRulesError, match=f"env: at most {tags.MAX_VALUES} allowed values"):
        tags.parse_rules({"tag": [{"key": "env", "values": values}]})


def test_a_tag_key_missing_or_too_long():
    assert tags.key_problem("") == "a tag needs a key"
    assert tags.key_problem("k" * tags.MAX_KEY) is None
    with pytest.raises(tags.TagRulesError, match=f"a key is at most {tags.MAX_KEY} characters"):
        tags.parse_rules({"tag": [{"key": "k" * (tags.MAX_KEY + 1)}]})


@pytest.mark.parametrize("item", [42, None, ["env", "dev"]])
def test_a_tag_of_a_shape_that_cannot_be_read(item):
    with pytest.raises(tags.TagProblem) as e:
        tags.parse_tags(["env=dev", item], field="extra")
    assert e.value.problems == {"extra": "each tag is a key and a value, or text like env=dev"}


def test_check_passes_tags_that_keep_the_rules():
    rules = tags.parse_rules({"tag": [{"key": "Owner"}]})
    assert rules.check({"Owner": "sam"}) is None
    with pytest.raises(tags.TagProblem, match="Owner"):
        rules.check({})


# ------------------------------------------------------------ the AWS sign-in

def test_a_profile_this_machine_does_not_have(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    with pytest.raises(Exception) as e:
        AwsAccess(profile="made-up").session()
    assert sign_in_trouble(e.value) == "That AWS profile is not in the AWS config on this machine."


def test_a_failed_role_switch_keeps_its_own_words():
    failed = RoleSwitchFailed(ROLE, ValueError("x"))
    assert sign_in_trouble(failed) == aws_trouble(failed) == str(failed)
    outer = RuntimeError("outer")
    outer.__cause__ = failed
    assert aws_trouble(outer) == str(failed)


class Sts:
    calls = 0

    def client(self, service, region_name=None):
        return self

    def get_caller_identity(self):
        self.calls += 1
        return {"Account": ACCOUNT}


def test_only_no_list_at_all_leaves_a_client_unguarded():
    own = Sts()
    assert AwsAccess(session_factory=lambda **_kw: own).client("s3", "us-east-1") is own
    assert isinstance(AwsAccess(allow={}, session_factory=lambda **_kw: own).client("s3", "us-east-1"), GuardedClient)


def test_the_account_is_looked_up_once():
    own = Sts()
    access = AwsAccess(session_factory=lambda **_kw: own)
    assert access.account_id() == access.account_id() == ACCOUNT and own.calls == 1
