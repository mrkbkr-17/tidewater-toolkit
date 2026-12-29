"""Shared tag rules (made-up keys and values, a temporary folder; nothing reaches AWS)."""

import os
import stat

import pytest

from tidewater_toolkit import tags as T


def write(tmp_path, text):
    p = tmp_path / "tags.toml"
    p.write_text(text, encoding="utf-8")
    return p


GOOD = """
version = 1

[[tag]]
key = "Owner"
rule = "required"
help = "Who is responsible for it"

[[tag]]
key = "Environment"
rule = "required"
values = ["dev", "test", "prod"]

[[tag]]
key = "cost-center"
rule = "suggested"
"""


def test_the_file_wins_and_says_where_it_came_from(tmp_path):
    p = write(tmp_path, GOOD)
    rules = T.load_rules(p, fallback_required=["Team"])
    assert rules.source == "file" and rules.path == str(p)
    assert rules.required == ["Owner", "Environment"] and rules.suggested == ["cost-center"]
    assert rules.get("Environment").values == ("dev", "test", "prod")
    assert rules.get("Owner").help == "Who is responsible for it"


def test_no_file_uses_the_tools_own_settings(tmp_path):
    rules = T.load_rules(tmp_path / "none.toml", fallback_required=["Owner"], fallback_suggested=["env", "Owner"])
    assert rules.source == "tool" and rules.required == ["Owner"] and rules.suggested == ["env"]


def test_the_environment_names_the_file(tmp_path):
    p = write(tmp_path, GOOD)
    assert T.rules_path(environ={T.RULES_ENV: str(p)}) == p
    assert T.load_rules(environ={T.RULES_ENV: str(p)}).source == "file"
    assert T.rules_path(environ={}).name == "tags.toml"


def test_check_names_the_field_in_plain_words(tmp_path):
    rules = T.load_rules(write(tmp_path, GOOD))
    assert rules.problems({"Owner": "sam", "Environment": "dev"}) == {}
    found = rules.problems({"Environment": "staging"}, field="tag")
    assert list(found) == ["tag"]
    words = found["tag"]
    assert "Please fill in Owner: it is a required tag" in words
    assert "Environment may be dev, test or prod, not staging" in words
    assert "Settings > Tags" in words
    both = rules.problems({})["tags"]
    assert "Owner and Environment: they are required tags" in both
    with pytest.raises(T.TagProblem) as e:
        rules.check({"Owner": " "})
    assert "tags" in e.value.problems


def test_keys_the_tool_fills_are_skipped_and_suggested_values_may_be_empty(tmp_path):
    rules = T.load_rules(write(tmp_path, GOOD + '\n[[tag]]\nkey = "Tier"\nrule = "suggested"\nvalues = ["gold"]\n'))
    assert rules.missing({"Environment": "dev"}, skip=["Owner"]) == []
    assert rules.problems({"Owner": "sam", "Environment": "dev", "Tier": ""}) == {}
    assert "Tier may be gold, not tin" in rules.problems({"Owner": "sam", "Environment": "dev", "Tier": "tin"})["tags"]


def test_a_tool_fallback_says_no_console_place(tmp_path):
    rules = T.fallback_rules(["Owner"])
    assert rules.problems({}, setting="setting required_tags") == {
        "tags": "Please fill in Owner: it is a required tag (tag rules: setting required_tags)"}
    assert rules.problems({}) == {"tags": "Please fill in Owner: it is a required tag"}


@pytest.mark.parametrize("text, words", [
    ("version = 2", "version"),
    ("colour = 1", "colour: not a tag rules setting"),
    ('[[tag]]\nrule = "required"', "tag 1: key is missing"),
    ('[[tag]]\nkey = "aws:x"', "kept by AWS"),
    ('[[tag]]\nkey = "a,b"', "a key may use"),
    ('[[tag]]\nkey = "Owner"\n[[tag]]\nkey = "Owner"', "tag 2: Owner is there twice"),
    ('[[tag]]\nkey = "Owner"\nrule = "must"', "Owner: rule must be required or suggested"),
    ('[[tag]]\nkey = "Owner"\nvalues = [1]', "Owner: values must be a list"),
    ('[[tag]]\nkey = "Owner"\nvalues = ["a;b"]', "Owner: a value may use"),
    ('[[tag]]\nkey = "Owner"\nshade = 1', "shade is not a field"),
    ("[[tag", "not valid TOML"),
])
def test_a_broken_file_is_refused_never_skipped(tmp_path, text, words):
    with pytest.raises(T.TagRulesError) as e:
        T.load_rules(write(tmp_path, text), fallback_required=["Owner"])
    assert words in str(e.value)


def test_save_round_trips_and_writes_a_readable_file(tmp_path):
    rules = T.load_rules(write(tmp_path, GOOD))
    target = tmp_path / "sub" / "rules.toml"
    assert T.save_rules(rules, target) == target
    again = T.load_rules(target)
    assert again.rules == rules.rules
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o644
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".")]
    odd = T.parse_rules({"rules": [{"key": "cost center", "help": 'say "hi" \\ b', "values": "x, y"}]})
    T.save_rules(odd, target)
    assert T.load_rules(target).rules == odd.rules and odd.rules[0].values == ("x", "y")


@pytest.mark.parametrize("hidden", ["\r", "\t", "\x00", "\x1b", "\x7f", "\x85", "\N{ZERO WIDTH SPACE}"])
def test_a_hidden_character_in_the_help_does_not_stop_the_save(tmp_path, hidden):
    """Pasted text often brings one along; nobody sees it, so nobody could fix it."""
    rules = T.parse_rules({"rules": [{"key": "Team", "help": f"The team{hidden}that uses it"}]})
    target = T.save_rules(rules, tmp_path / "t.toml")
    assert T.load_rules(target).rules == rules.rules


def test_save_refuses_rules_the_tools_would_refuse(tmp_path):
    with pytest.raises(T.TagRulesError):
        T.save_rules([T.TagRule("aws:no")], tmp_path / "t.toml")
    assert not (tmp_path / "t.toml").exists()


def test_seed_starts_with_the_three_and_never_changes_a_file(tmp_path):
    p = tmp_path / "tags.toml"
    assert T.seed_rules(p) == (p, True) and not p.exists()       # dry run
    assert T.seed_rules(p, apply=True) == (p, True)
    assert T.load_rules(p).required == ["Owner", "Project", "Environment"]
    assert T.load_rules(p).get("Environment").values == ("dev", "qa", "prod")
    p.write_text(GOOD, encoding="utf-8")
    assert T.seed_rules(p, apply=True) == (p, False)
    assert T.load_rules(p).required == ["Owner", "Environment"]


@pytest.mark.parametrize("value, pairs", [
    (None, []), ("", []),
    ("env=dev\ntest", [("env", "dev"), ("test", "")]),
    ("env=dev, test", [("env", "dev"), ("test", "")]),
    (["env=dev", "test"], [("env", "dev"), ("test", "")]),
    ({"env": "dev", "test": None}, [("env", "dev"), ("test", "")]),
    ([{"key": "env", "value": "dev"}, {"key": "", "value": ""}], [("env", "dev")]),
    ({"key": "env", "value": "dev"}, [("env", "dev")]),
])
def test_tags_in_any_shape_bare_word_is_an_empty_value(value, pairs):
    assert T.parse_tags(value) == pairs


def test_tags_dict_checks_keys_values_and_twins():
    assert T.tags_dict([("env", "dev"), ("test", "")]) == {"env": "dev", "test": ""}
    for pairs, words in ([("", "x")], "no key"), ([("a", "1"), ("a", "2")], "twice"), ([("aws:a", "")], "AWS"):
        with pytest.raises(T.TagProblem) as e:
            T.tags_dict(pairs, field="tag")
        assert words in e.value.problems["tag"]
    with pytest.raises(T.TagProblem):
        T.parse_tags(42)


def test_rule_rows_for_forms(tmp_path):
    rules = T.load_rules(write(tmp_path, GOOD))
    rows = T.rule_rows(rules, {"Owner": "sam"})
    assert rows[0] == {"key": "Owner", "value": "sam", "locked": True, "help": "Who is responsible for it"}
    assert rows[1]["choices"] == ["dev", "test", "prod"] and len(rows) == 2
    assert rules.to_dict()["rules"][2] == {"key": "cost-center", "rule": "suggested", "values": [], "new_values": False, "help": ""}


# ------------------------------------------------------------ one list: what is wrong with a set of tags

LIST = """
version = 1
[[tag]]
key = "Owner"
rule = "required"
[[tag]]
key = "Project"
rule = "required"
values = ["crm", "finance"]
[[tag]]
key = "Environment"
rule = "required"
values = ["dev", "qa", "prod"]
[[tag]]
key = "cost-center"
rule = "required"
values = ["4200", "4310"]
[[tag]]
key = "team"
rule = "suggested"
values = ["data", "web"]
new_values = true
"""
FORM = ("Owner", "Project", "Environment")


@pytest.fixture
def one_list(tmp_path):
    return T.load_rules(write(tmp_path, LIST))


@pytest.mark.parametrize("tags, key, words", [
    ({}, "cost-center", "Pick a cost-center."),
    ({"cost-center": ""}, "cost-center", "Pick a cost-center."),
    ({"cost-center": "9"}, "cost-center", '"9" is not a value for cost-center. Pick one from the list.'),
    ({"cost-center": "4200", "env": "dev"}, "env", "Use Environment, so it's spelled the same everywhere."),
    ({"cost-center": "4200", "Cost_Center": "1"}, "Cost_Center", "Use cost-center, so it's spelled the same everywhere."),
    ({"cost-center": "4200", "customer": "x"}, "customer", '"customer" is not on the list. Pick a tag from the list.'),
    ({"cost-center": "4200", "managed by": "x"}, "managed by", "Tidewater adds managed by by itself. Pick another tag."),
    ({"cost-center": "4200", "TwScan": "x"}, "TwScan", "Tidewater adds TwScan by itself. Pick another tag."),
    ({"cost-center": "4200", "team": ""}, "team", "Pick a value for team, or remove it."),
    ({"cost-center": "4200", "team": "a!"}, "team", "Use letters, digits, spaces and + - = . _ : / @ for team."),
    ([{"key": "cost-center", "value": "4200"}, {"key": "team", "value": "web"}, {"key": "team", "value": "data"}],
     "team", "team is there twice. Keep one."),
    ([{"key": "cost-center", "value": "4200"}, {"key": "", "value": "web"}], "", 'The value "web" needs a tag.'),
])
def test_something_new_is_told_what_is_wrong(one_list, tags, key, words):
    found = T.check_tags(one_list, tags, skip=FORM)
    assert found.problems == {key: words} and not found.ok
    with pytest.raises(T.TagProblem) as e:
        found.refuse()
    assert e.value.problems == {"tags": words}


def test_something_new_that_is_right(one_list):
    assert T.check_tags(one_list, "cost-center=4200\nteam=a new one", skip=FORM).ok
    mine = {"Owner": "sam", "Project": "sam", "Environment": "dev", "cost-center": "4200"}
    assert T.check_tags(one_list, mine, personal="sam").ok
    assert T.check_tags(one_list, mine).problems == {"Project": '"sam" is not a value for Project. Pick one from the list.'}
    assert T.check_tags(one_list, {"cost-center": "4200"}).problems == {
        "Owner": "Enter an Owner.", "Project": "Pick a Project.", "Environment": "Pick an Environment."}


def test_what_exists_keeps_every_tag_and_value_it_has(one_list):
    was = {"env": "test", "Environment": "test", "customer": "x", "team": "", "ManagedBy": "tidewater-buckets", "TwScan": "on",
           "aws:cloudformation:stack-name": "s", "Data sensitivity": "high"}
    same = T.check_tags(one_list, was, was=was)
    assert same.ok and same.offer == ("cost-center",)
    assert same.offer_words == ("Your settings now ask for cost-center. This one doesn't have it yet. You can add it here.")
    assert same.notes == {"env": "Not on your list. It stays until you remove it.",
                          "customer": "Not on your list. It stays until you remove it.",
                          "Environment": "test is no longer on the list. It stays until you pick another."}
    assert T.check_tags(one_list, {**was, "env": "other"}, was=was).ok       # an old tag may get another value
    assert T.check_tags(one_list, {}, was=was).ok                            # and may be taken off
    assert T.check_tags(one_list, {"cost-center": "old"}, was={"cost-center": "old"}).ok
    assert T.check_tags(one_list, {}, was={"cost-center": "4200"}).offer == ("cost-center",)


def test_what_a_change_adds_is_checked(one_list):
    was = {"cost-center": "4200", "Environment": "test"}
    assert set(T.check_tags(one_list, {**was, "env": "dev"}, was=was).problems) == {"env"}
    assert set(T.check_tags(one_list, {**was, "Environment": "stage"}, was=was).problems) == {"Environment"}
    assert set(T.check_tags(one_list, {**was, "customer": "x"}, was={}).problems) == {"customer", "Environment"}


def test_people_may_type_their_own_when_the_switch_is_on(tmp_path):
    rules = T.load_rules(write(tmp_path, LIST.replace("version = 1", "version = 1\nother_tags = true")))
    assert rules.other_tags and T.check_tags(rules, {"cost-center": "4200", "customer": "x"}, skip=FORM).ok
    assert "env" in T.check_tags(rules, {"cost-center": "4200", "env": "x"}, skip=FORM).problems


def test_a_list_from_before_and_no_list_at_all(tmp_path):
    old = T.load_rules(write(tmp_path, '[[tag]]\nkey = "Owner"\n[[tag]]\nkey = "env"\nvalues = ["dev"]\nrule = "suggested"\n'))
    assert not old.other_tags and not old.get("env").new_values
    assert T.check_tags(old, {"Owner": "sam", "Project": "x", "Environment": "test", "env": "dev"}).ok
    assert T.save_rules(old, tmp_path / "again.toml") and T.load_rules(tmp_path / "again.toml").rules == old.rules
    assert "new_values =" not in T.rules_text(old).split("version", 1)[1]        # what an older toolkit would refuse
    none = T.load_rules(tmp_path / "none.toml", fallback_required=["Owner"])
    assert T.check_tags(none, {"Owner": "sam", "env": "dev", "any": ""}).ok
    assert T.check_tags(none, {"env": "dev"}).problems == {"Owner": "Enter an Owner."}


def test_the_new_fields_round_trip_and_must_be_true_or_false(one_list, tmp_path):
    rules = T.TagRules(one_list.rules, "file", "", other_tags=True)
    T.save_rules(rules, tmp_path / "x.toml")
    again = T.load_rules(tmp_path / "x.toml")
    assert again.rules == rules.rules and again.other_tags and again.get("team").new_values
    assert not again.problems({"Owner": "a", "Project": "crm", "Environment": "dev", "cost-center": "4200", "team": "new"})
    assert "choices" not in next(r for r in T.rule_rows(T.TagRules((T.TagRule("a", "required", ("x",), "", True),))))
    for data, words in ({"other_tags": "yes"}, "other_tags"), ({"tag": [{"key": "a", "new_values": 1}]}, "new_values"):
        with pytest.raises(T.TagRulesError, match=words):
            T.parse_rules(data)


# ------------------------------------------------------------ a change to the list

@pytest.mark.parametrize("name, words", [
    ("", "Enter a name for the tag, like cost-center."),
    ("a!", "Use letters, digits, spaces and + - = . _ : / @ for the name."),
    ("aws:x", "AWS keeps names that start with aws: for itself. Use another name."),
    ("Created By", "Tidewater adds Created By by itself. Use another name."),
    ("team", "team is already on the list."),
    ("CostCenter", 'cost-center is already on the list. AWS would see "CostCenter" as another tag.'),
    ("env", 'Environment is already on the list. AWS would see "env" as another tag.'),
    ("source-system", None), ("Twitter", None),
])
def test_a_new_name_for_the_list(one_list, name, words):
    assert T.name_problem(name, one_list) == words


def test_an_older_list_can_be_saved_again_but_not_made_worse(one_list):
    odd = T.TagRules((T.TagRule("env"), T.TagRule("Environment"), T.TagRule("DataSensitivity"), T.TagRule("Owner", "suggested")))
    assert T.check_list(odd, odd) == {}
    assert set(T.check_list(T.TagRules((*one_list.rules, T.TagRule("Team"))), one_list)) == {"Team"}
    assert set(T.check_list(T.TagRules(one_list.rules[3:]), one_list)) == set(FORM)
    empty = T.TagRules(tuple(T.TagRule("Environment") if r.key == "Environment" else r for r in one_list.rules))
    assert T.check_list(empty, one_list) == {"Environment": "Keep at least one value for Environment."}


def test_looks_like_is_only_a_hint():
    names = ["cost-center", "Environment", "team"]
    assert [T.looks_like(k, names) for k in ("CostCenter", "env", "cost", "teams", "customer", "team")] == [
        "cost-center", "Environment", "cost-center", "team", None, None]


# ------------------------------------------------------------ the lists tools kept, copied once

def test_the_tools_own_lists_are_copied_once(tmp_path):
    p = write(tmp_path, '[[tag]]\nkey = "Owner"\n[[tag]]\nkey = "team"\nrule = "suggested"\nvalues = ["data"]\n')
    s3 = [{"key": "Environment", "values": ["dev", "test"]}, {"key": "cost-center"}, {"key": "owner"},
          {"key": "team", "values": ["web"]}, {"key": "ManagedBy"}]
    assert T.bring_in_once({"s3": s3}, p).added and T.load_rules(p).get("cost-center") is None      # dry run
    found = T.bring_in_once({"s3": s3}, p, apply=True)
    rules = T.load_rules(p)
    assert [r.key for r in rules.rules] == ["Owner", "team", "Environment", "cost-center", "Project"]
    assert rules.get("Environment").values == ("dev", "test") and rules.get("team").values == ("data", "web")
    assert [(a["tool"], a["key"]) for a in found.added] == [("s3", "Environment"), ("s3", "cost-center"), ("s3", "team"), ("", "Project")]
    assert found.left_out == ({"tool": "s3", "key": "owner", "like": "Owner"}, {"tool": "s3", "key": "ManagedBy", "like": ""})
    T.save_rules([r for r in rules.rules if r.key != "cost-center"], p)
    again = T.bring_in_once({"s3": s3, "glue": [{"key": "Environment", "values": ["prod"]}]}, p, apply=True)
    assert T.load_rules(p).get("cost-center") is None                       # what an admin took off stays off
    assert [a["tool"] for a in again.added] == ["glue"] and set(T.brought_in(p)) == {"s3", "glue"}


def test_with_no_list_yet_the_copy_starts_one(tmp_path):
    p = tmp_path / "tags.toml"
    T.bring_in_once({}, p, apply=True)
    assert T.load_rules(p).required == list(FORM) and T.load_rules(p).get("Environment").values == ("dev", "qa", "prod")


# ------------------------------------------------------------ the mark

def test_one_mark_and_the_older_ones():
    assert T.mark("s3") == ("ManagedBy", "tidewater-s3")
    for tool, tags in (("s3", {"ManagedBy": "tidewater-buckets"}), ("s3", {"ManagedBy": "tidewater-s3"}),
                       ("redshift", {"created-by": "tidewater-redshift"}), ("bedrock", {"tidewater-bedrock": "created"})):
        assert T.made_by(tags, tool)
    assert not T.made_by({"ManagedBy": "tidewater-glue"}, "s3")
    assert not T.made_by({"created-by": "tidewater-rds/turn-on"}, "rds")     # its role, not a database
    assert all(T.is_own(m.key) for marks in T.OLD_MARKS.values() for m in marks)
