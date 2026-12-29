"""Shared naming rule and its adapters (made-up names, a temporary folder; nothing reaches AWS)."""

import errno
import os
import stat
import tomllib

import pytest

from tidewater_toolkit import naming as N

S3, RS, EC2 = N.S3, N.REDSHIFT_SCHEMA, N.EC2_SERVER


# ------------------------------------------------------------ golden names: S3 must not change

@pytest.mark.parametrize("parts, name", [
    (dict(scope="project", project="crm", environment="dev", region="us-east-1", code="a7f3"), "crm-dev-use1-a7f3"),
    (dict(scope="personal", person="ana-ruiz", environment="dev", region="eu-west-1", code="zz99"),
     "ana-ruiz-dev-euw1-zz99"),
    (dict(scope="project", project="ledger", environment="prod", region="ap-southeast-2", code="f2a8"),
     "ledger-prod-apse2-f2a8"),
    (dict(scope="personal", person="dana-kowal", environment="dev", region="us-east-1", code="s5p2"),
     "dana-kowal-dev-use1-s5p2"),
])
def test_s3_default_pattern_names_are_the_ones_s3_made_before(parts, name):
    assert S3.suggest(**parts) == name


def test_s3_older_pattern_with_account_and_region():
    pattern = "{environment}-{owner}-{purpose}-{account}-{region}"
    assert S3.pattern_problem(pattern) is None
    assert S3.render(pattern, {"environment": "dev", "owner": "sales", "purpose": "exports",
                               "account": "111122223333", "region": "us-east-1"}) == "dev-sales-exports-111122223333-us-east-1"


@pytest.mark.parametrize("region, short", [("us-east-1", "use1"), ("eu-west-1", "euw1"), ("ap-southeast-2", "apse2"),
                                           ("ap-northeast-1", "apne1"), ("il-central-1", "ilc1"), ("local", "local")])
def test_region_short(region, short):
    assert N.region_short(region) == short


def test_codes_are_four_random_letters_or_digits():
    codes = {N.new_code() for _ in range(50)}
    assert all(N.CODE_RE.fullmatch(c) for c in codes) and len(codes) > 40


# ------------------------------------------------------------ Redshift schemas ({scope}_{environment})

def test_redshift_schema_is_project_and_environment():
    assert RS.default_pattern == "{scope}_{environment}"
    assert RS.suggest(scope="project", project="crm", environment="dev") == "crm_dev"
    assert RS.suggest(scope="personal", person="ana-ruiz", environment="dev") == "ana_ruiz_dev"
    assert RS.suggest(scope="personal", person="Ana Ruiz", environment="dev", region="us-east-1") == "ana_ruiz_dev"


def test_the_same_parts_give_both_services_their_own_form():
    parts = dict(scope="project", project="Sales Ops", environment="qa", region="us-east-1", code="b4c1")
    assert S3.suggest(**parts) == "sales-ops-qa-use1-b4c1"
    assert RS.suggest(**parts) == "sales_ops_qa"


@pytest.mark.parametrize("name, words", [
    ("select", "keeps for itself"), ("user", "keeps for itself"), ("public", "keeps for itself"),
    ("information_schema", "keeps for itself"), ("pg_stage", "starts or ends"),
    ("1crm_dev", "starting with a letter"), ("crm-dev", "underscores"), ("CRM_dev", "lowercase"),
    ("", "1 to 127"), ("a" * 128, "1 character over the 127-character limit"),
])
def test_redshift_refusals_in_plain_words(name, words):
    assert words in RS.problem(name)


def test_redshift_accepts_good_names():
    assert RS.problem("crm_dev") is None and RS.problem("a" * 127) is None and RS.problem("selected_dev") is None


def test_redshift_pattern_needs_who_but_no_code():
    assert RS.pattern_problem("{scope}_{environment}") is None
    assert RS.pattern_problem("{scope}_{environment}_{code}") is None
    assert "who it is for" in RS.pattern_problem("{environment}_data")
    assert "may use only" in RS.pattern_problem("{scope}_{region}")
    assert "underscores" in RS.pattern_problem("{scope}-{environment}")


# ------------------------------------------------------------ EC2 servers: named like buckets

@pytest.mark.parametrize("parts, name", [
    (dict(scope="project", project="crm", environment="dev", region="us-east-1", code="a7f3"), "crm-dev-use1-a7f3"),
    (dict(scope="personal", person="Ana Ruiz", environment="dev", region="eu-west-1", code="zz99"),
     "ana-ruiz-dev-euw1-zz99"),
])
def test_ec2_servers_are_named_like_buckets(parts, name):
    assert EC2.default_pattern == S3.default_pattern and EC2.fields == S3.fields
    assert EC2.suggest(**parts) == S3.suggest(**parts) == name


def test_ec2_makes_up_a_code():
    parts = dict(scope="project", project="crm", environment="dev", region="us-east-1")
    assert N.CODE_RE.fullmatch(EC2.suggest(**parts).removeprefix("crm-dev-use1-"))


@pytest.mark.parametrize("name, words", [
    ("ab", "an EC2 server name is 3 to 63"), ("a" * 64, "1 character over the 63-character limit"),
    ("crm--dev", "single hyphens"), ("-crm", "starting with a letter"), ("1crm-dev", "starting with a letter"),
    ("crm-dev-", "ending with a letter or digit"), ("Crm-dev", "an EC2 server name uses lowercase"),
    ("crm_dev", "single hyphens"), ("crm.dev", "single hyphens"), ("crm-dev\n", "single hyphens"),
])
def test_ec2_refusals_in_plain_words(name, words):
    assert words in EC2.problem(name)


def test_ec2_accepts_good_names():
    assert [EC2.problem(n) for n in ("crm", "a" * 63, "crm-dev-use1-a7f3", "sthree-crm")] == [None] * 4


def test_ec2_pattern_needs_who_and_a_code():
    assert EC2.pattern_problem("{project}-{purpose}-{code}") is None
    assert "needs {code}, so names stay apart" in EC2.pattern_problem("{scope}-{environment}-{account}")
    assert "who it is for" in EC2.pattern_problem("web-{environment}-{code}")
    assert "an EC2 server pattern may use only" in EC2.pattern_problem("{scope}-{team}-{code}")
    assert "an EC2 server pattern may hold only" in EC2.pattern_problem("{scope}_{code}")


def test_a_project_that_starts_with_a_digit_is_refused_for_a_server():
    with pytest.raises(N.NamingError) as e:
        EC2.suggest(scope="project", project="3rd party", environment="dev", region="us-east-1", code="a7f3")
    assert "starting with a letter" in str(e.value)


# ------------------------------------------------------------ S3 limits

@pytest.mark.parametrize("name, words", [
    ("ab", "3 to 63"), ("a" * 64, "1 character over"), ("crm--dev", "single hyphens"), ("-crm", "single hyphens"),
    ("Crm-dev", "lowercase"), ("sthree-crm", "keeps for itself"), ("crm-s3alias", "keeps for itself"),
])
def test_s3_refusals(name, words):
    assert words in S3.problem(name)


def test_s3_pattern_needs_who_and_something_that_keeps_names_apart():
    assert "names stay apart" in S3.pattern_problem("{scope}-{environment}")
    assert "who it is for" in S3.pattern_problem("data-{environment}-{code}")
    assert "may hold only" in S3.pattern_problem("{scope}_{environment}_{code}")
    assert "{name}" in S3.pattern_problem("{scope}-{code}-{Env}")
    assert S3.problem("a").startswith("an S3 bucket name is ")
    assert "give the S3 bucket pattern" in S3.pattern_problem("  ")


def test_missing_parts_name_the_field():
    with pytest.raises(N.NamingError) as e:
        S3.render(S3.default_pattern, {"scope": "crm", "code": "a1b2"})
    assert set(e.value.problems) == {"environment", "region_short"}
    with pytest.raises(N.NamingError) as e:
        RS.suggest(scope="project", environment="dev")
    assert e.value.problems == {"project": "name the project"}
    with pytest.raises(N.NamingError) as e:
        RS.suggest(scope="personal", person="", environment="dev")
    assert "short name" in e.value.problems["person"]
    with pytest.raises(N.NamingError) as e:
        RS.suggest(scope="team", project="x", environment="dev")
    assert "Project or Personal" in e.value.problems["scope"]


def test_a_reserved_word_suggestion_is_refused():
    with pytest.raises(N.NamingError) as e:
        RS.suggest("{scope}", scope="project", project="select")
    assert "keeps for itself" in str(e.value)


def test_short_name_and_part():
    assert N.short_name("ana.ruiz@example.com") == "ana.ruiz"
    assert RS.part("ana.ruiz") == "ana_ruiz" and S3.part("  Ana  Ruiz! ") == "ana-ruiz" and S3.part("crm-dev") == "crm-dev"


def test_unknown_service():
    with pytest.raises(N.NamingError) as e:
        N.adapter("glue_table")
    assert "s3, redshift_schema, ec2_server" in str(e.value)


# ------------------------------------------------------------ the shared file

def test_no_file_uses_the_tools_setting_then_the_default(tmp_path):
    rules = N.load_naming(tmp_path / "none.toml", fallback={"s3": "{scope}-{environment}-{account}"})
    assert rules.pattern("s3") == "{scope}-{environment}-{account}" and rules.source("s3") == "tool"
    assert rules.pattern("redshift_schema") == "{scope}_{environment}" and rules.source("redshift_schema") == "default"
    assert rules.path == ""


def test_the_file_wins_for_what_it_names(tmp_path):
    p = tmp_path / "naming.toml"
    p.write_text('version = 1\n[redshift_schema]\npattern = "{scope}_{environment}_{code}"\n', encoding="utf-8")
    rules = N.load_naming(p, fallback={"s3": "{scope}-{code}", "redshift_schema": "{scope}"})
    assert rules.source("redshift_schema") == "file" and rules.pattern("redshift_schema").endswith("{code}")
    assert rules.source("s3") == "tool" and rules.path == str(p)
    assert rules.suggest("redshift_schema", scope="project", project="crm", environment="dev", code="x1y2") == "crm_dev_x1y2"


def test_the_file_names_servers_and_an_older_file_works_as_before(tmp_path):
    p = tmp_path / "naming.toml"
    older = '[s3]\npattern = "{scope}-{code}"\n\n[redshift_schema]\npattern = "{scope}"\n'
    p.write_text(older, encoding="utf-8")
    rules = N.load_naming(p)
    assert rules.pattern("s3") == "{scope}-{code}" and rules.pattern("redshift_schema") == "{scope}"
    assert rules.pattern("ec2_server") == EC2.default_pattern and rules.source("ec2_server") == "default"
    N.save_naming({"s3": "{scope}-{code}", "ec2_server": "{scope}-{purpose}-{code}"}, p)
    rules = N.load_naming(p)
    assert rules.source("ec2_server") == "file"
    assert rules.suggest("ec2_server", scope="project", project="crm", purpose="web", code="x1y2") == "crm-web-x1y2"


def test_the_environment_names_the_file(tmp_path):
    p = tmp_path / "n.toml"
    assert N.naming_path(environ={N.NAMING_ENV: str(p)}) == p
    assert N.naming_path(environ={}).parts[-2:] == ("naming", "naming.toml")


@pytest.mark.parametrize("text, words", [
    ("version = 2\n", "version 1"),
    ("[s3]\npattern = \"{scope}-{environment}\"\n", "s3.pattern"),
    ("glue = \"x\"\n", "not a service"),
    ("[[glue]]\npattern = \"x\"\n", "not a service"),
    ("[glue]\npattern = \"x\"\n[s3]\npatern = \"{scope}-{code}\"\n", "patern is not one"),
    ("[glue]\npattern = \"x\"\n[s3]\npattern = \"{scope}\"\n", "s3.pattern"),
    ("[s3]\npattern = \"{scope}-{code}\"\nextra = 1\n", "one setting"),
    ("[s3\n", "not valid TOML"),
])
def test_a_broken_file_is_refused_in_plain_words(tmp_path, text, words):
    p = tmp_path / "naming.toml"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(N.NamingError) as e:
        N.load_naming(p)
    assert words in str(e.value)


def test_save_round_trips_and_is_readable_by_the_tools(tmp_path):
    p = tmp_path / "folder" / "naming.toml"
    N.save_naming({"s3": S3.default_pattern, "redshift_schema": "{scope}_{environment}"}, p)
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o644
    rules = N.load_naming(p)
    assert rules.source("s3") == rules.source("redshift_schema") == "file"
    assert [f.name for f in p.parent.iterdir()] == ["naming.toml"]


OTHERS = r'''
[made_up_service]   # a tool on a newer toolkit
pattern = "{scope}-{team}-\"\u007f\\é\t"
many = """
[s3]
two lines"""
on = true
size = 1_000
share = [0.5, 1e100, -inf]
"odd key" = {a = [], "b c" = {}, d = [{e = 1979-05-27T07:32:00.5Z}, 1979-05-27, 07:32:00]}

[made_up_service.inner]
off = false

["other table"]
'''


def test_a_table_for_another_tool_is_ignored(tmp_path):
    p = tmp_path / "naming.toml"
    p.write_text('version = 1\n[s3]\npattern = "{scope}-{code}"\n' + OTHERS, encoding="utf-8")
    rules = N.load_naming(p)
    assert rules.pattern("s3") == "{scope}-{code}" and rules.source("s3") == "file"
    assert [s["service"] for s in rules.to_dict()["services"]] == list(N.ADAPTERS)


def test_saving_keeps_the_table_of_another_tool_value_for_value(tmp_path):
    p = tmp_path / "naming.toml"
    p.write_text('version = 1\n[s3]\npattern = "{scope}-{code}"\n' + OTHERS, encoding="utf-8")
    before = tomllib.loads(OTHERS)
    for pattern in ("{scope}-{environment}-{code}", "{project}-{code}"):   # a second save too
        N.save_naming({"s3": pattern}, p)
        after = tomllib.loads(p.read_text(encoding="utf-8"))
        assert after.pop("version") == 1 and after.pop("s3") == {"pattern": pattern}
        assert after == before and list(after) == list(before)
    N.save_naming(N.load_naming(p), p)   # the rules as read, saved again
    after = tomllib.loads(p.read_text(encoding="utf-8"))
    assert {k: after[k] for k in before} == before


def test_a_file_that_cannot_be_read_is_kept_beside_the_new_one(tmp_path):
    p = tmp_path / "naming.toml"
    first, second = OTHERS.encode() + b"\n[s3\n", b"\xff not text"
    for held in (first, second, first):
        p.write_bytes(held)
        p.chmod(0o640)
        N.save_naming({"s3": "{scope}-{code}"}, p)
        assert N.load_naming(p).pattern("s3") == "{scope}-{code}"
    kept = tmp_path / "naming.toml.unreadable"
    assert kept.read_bytes() == first and stat.S_IMODE(kept.stat().st_mode) == 0o640
    assert (tmp_path / "naming.toml.unreadable-2").read_bytes() == second
    N.save_naming({"s3": "{scope}-{environment}-{code}"}, p)        # a file that can be read is not kept
    assert len(list(tmp_path.iterdir())) == 3                       # and the same one only once


def test_no_save_when_the_unreadable_file_cannot_be_kept(tmp_path, monkeypatch):
    p = tmp_path / "naming.toml"
    p.write_text("[s3", encoding="utf-8")
    real = N.files.write_whole

    def full(path, *a, **k):
        if "unreadable" in str(path):
            raise N.files.not_saved(OSError(errno.ENOSPC, "full"), path, "the copy")
        return real(path, *a, **k)

    monkeypatch.setattr(N.files, "write_whole", full)
    with pytest.raises(N.files.NotSaved, match="the disk is full"):
        N.save_naming({"s3": "{scope}-{code}"}, p)
    assert p.read_text(encoding="utf-8") == "[s3"


def test_a_refused_save_leaves_the_file_as_it_was(tmp_path):
    p = tmp_path / "naming.toml"
    p.write_text(OTHERS, encoding="utf-8")
    with pytest.raises(N.NamingError):
        N.save_naming({"s3": "{scope}"}, p)
    assert p.read_text(encoding="utf-8") == OTHERS


def test_save_refuses_a_bad_pattern_and_writes_nothing(tmp_path):
    p = tmp_path / "naming.toml"
    with pytest.raises(N.NamingError):
        N.save_naming({"s3": "{scope}"}, p)
    assert not p.exists()


def test_to_dict_lists_every_adapter(tmp_path):
    doc = N.load_naming(tmp_path / "none.toml").to_dict()
    assert [s["service"] for s in doc["services"]] == ["s3", "redshift_schema", "ec2_server"]
    assert doc["services"][1]["examples"] == ["crm_dev", "ana_ruiz_dev"] and doc["services"][1]["max"] == 127


def test_problems_of_many():
    assert N.problems("redshift_schema", ["crm_dev", "table", "9x"]).keys() == {"table", "9x"}
