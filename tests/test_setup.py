"""The shared setup of a tool: its file, the way back from AWS, a change of level, and leaving. AWS is a stand-in throughout."""

import http.client
import json
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from setup_examples.rds import FACTS, HERE

from tidewater_toolkit import serve
from tidewater_toolkit.aws import RoleSwitchFailed
from tidewater_toolkit.setup import (Ask, Connect, Connection, Damaged, Facts, Link, Page, Record, SetupCalls, SetupError, TurnedOff,
                                     WrongAnswers, access, in_use, sample_connection, signin, template, trial, turn_on_step)
from tidewater_toolkit.setup import record as record_module
from tidewater_toolkit.testing import ACCOUNT, SECRET

OTHER, REGION = "444455556666", "us-east-1"
UUID = "12345678-1234-1234-1234-123456789012"
WAY_BACK = {"region": REGION, "address": "https://console.example", "return_key": "key"}
OWN_FILES = json.loads((HERE / "rds-files.json").read_text())


@dataclass
class Settings:
    state_dir: str
    role_arn: str = ""
    account_id: str = ""


def no(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Any")


class Aws:
    """The new role: it sees two databases and is refused the list of users."""

    def __init__(self, look=None, users=None):
        self.look, self.users = look, users or no("AccessDenied")

    def client(self, service, region):
        return self

    def describe_db_instances(self, **asked):
        if self.look:
            raise self.look
        return {"DBInstances": [{}], "Marker": "next"} if "Marker" not in asked else {"DBInstances": [{}]}

    def list_users(self, **_):
        if isinstance(self.users, Exception):
            raise self.users
        return self.users


def value(level="look", account=ACCOUNT, facts=FACTS, stack="tidewater-rds", mark=""):
    return Connection(facts, account, REGION, UUID, UUID, stack, level, mark).value


def a_page(tmp_path, aws=None, facts=FACTS, **settings):
    clock = iter(range(0, 1000, 4))
    return Page(facts, Settings(str(tmp_path / "state"), **settings), aws=lambda c: aws or Aws(), sleep=lambda s: None, steady=lambda: next(clock))


def turned_on(tmp_path, level="look", facts=FACTS):
    page = a_page(tmp_path, facts=facts)
    page.file({"level": level, **WAY_BACK})
    page.test({"value": value(level)})
    assert page.save({"value": value(level)}) == {"saved": True}
    return page


def refused(call, *given):
    with pytest.raises(SetupError) as e:
        call(*given)
    assert e.value.doc()["error"] == e.value.message
    return e.value.status, e.value.message


# ------------------------------------------------------------ the setup file

@pytest.mark.parametrize("level", FACTS.values)
def test_the_file_has_the_role_the_trust_and_the_permissions_rds_has_today(level):
    made = json.loads(template.text(template.document(FACTS, level, {}, "CERTIFICATE", "https://console.example", "key")))
    own = OWN_FILES[level]
    for doc in (made, own):         # the level's name, a word for people, is new
        del doc["Resources"]["TidewaterRdsRole"]["Properties"]["Description"], doc["Metadata"]["Tidewater"]["Level"]
        for resource in doc["Resources"].values():      # and so is the mark: today's is created-by
            tags = resource["Properties"].pop("Tags")
            assert tags[0] == ({"Key": "ManagedBy", "Value": "tidewater-rds"} if doc is made else {"Key": "created-by", "Value": "tidewater-rds/turn-on"})
            assert tags[1:] == [{"Key": "TidewaterLevel", "Value": level}]
    assert made == own


def test_the_file_a_person_gets_holds_a_certificate_and_no_key(tmp_path):
    text = a_page(tmp_path).file({"level": "look", **WAY_BACK})["text"]
    assert text.count("BEGIN CERTIFICATE") == 1 and "PRIVATE KEY" not in text
    folder = tmp_path / "state" / "sign-in"
    assert {p.name: oct(p.stat().st_mode)[-3:] for p in folder.iterdir()} == {n: "600" for n in ("ca.pem", "computer.key", "computer.pem")}


@pytest.mark.parametrize("level", FACTS.values)
def test_the_part_for_one_file_is_the_same_under_other_names(level):
    whole = json.dumps(template.document(FACTS, level, {}, "CERTIFICATE", "", "")["Resources"], sort_keys=True)
    part = template.part(FACTS, level, {}, "CERTIFICATE")
    assert (part["tool"], part["label"]) == ("rds", "Rds") and all(name.startswith("Rds") for name in part["resources"])
    back = json.dumps(part["resources"], sort_keys=True).replace("RdsThisComputer", "ThisComputer").replace('"RdsRole"', '"TidewaterRdsRole"')
    assert json.loads(back) == json.loads(whole) and "${RdsThisComputer.TrustAnchorId}" in part["value"]["Fn::Sub"]


def test_no_file_and_no_test_before_the_tool_is_ready(tmp_path):
    page = a_page(tmp_path, facts=replace(FACTS, ready=False))
    assert refused(page.file, {"level": "look", **WAY_BACK})[0] == refused(page.test, {"value": value()})[0] == 403
    assert not (tmp_path / "state").exists() and page.words()["on"] is False


def test_what_the_console_draws(tmp_path):
    doc = a_page(tmp_path).words()
    assert [level["title"] for level in doc["levels"]] == ["View", "Operate", "Manage"] and doc["stack"] == "tidewater-rds"
    assert [level["value"] for level in doc["levels"] if level.get("suggested")] == ["start-stop-backup"]
    assert doc["does"]["undo"].startswith("To undo it, delete the stack tidewater-rds in AWS. ") and "ChangeSettings" in doc["does"]["rules"]


# ------------------------------------------------------------ back from AWS

def test_test_then_save_then_on(tmp_path):
    page = turned_on(tmp_path)
    doc = page.words()
    assert (doc["on"], doc["level"], doc["account"], doc["region_now"]) == (True, "look", ACCOUNT, REGION)
    assert in_use(FACTS, page.settings).connection == signin.parse(FACTS, value())
    assert refused(page.save, {"value": value()}) == (409, "Test the connection first. Nothing was saved.")
    assert refused(page.file, {"level": "look", **WAY_BACK})[0] == 409


def test_the_checks_of_a_good_test(tmp_path):
    page = a_page(tmp_path)
    page.file({"level": "look", **WAY_BACK})
    found = page.test({"value": value(), "account": ACCOUNT})
    assert [c["ok"] for c in found["checks"]] == [True] * 3 and found["checks"][1]["sentence"] == "2 databases in us-east-1."


@pytest.mark.parametrize("aws, oks", [
    (Aws(RoleSwitchFailed("role", no("AccessDenied"))), [False]), (Aws(no("AccessDenied")), [True, False, True]),
    (Aws(users={"Users": []}), [True, True, False]), (Aws(users=no("Throttling")), [True, True, None])])
def test_what_aws_may_say_instead(tmp_path, aws, oks):
    page = a_page(tmp_path, aws)
    page.file({"level": "look", **WAY_BACK})
    assert [c["ok"] for c in page.test({"value": value()})["checks"]] == oks
    if False in oks:
        assert refused(page.save, {"value": value()})[0] == 409 and not Record(FACTS, page.settings.state_dir).kept()


def test_a_stack_in_another_account_is_refused_before_aws_is_asked(tmp_path):
    page = a_page(tmp_path)
    page.file({"level": "look", **WAY_BACK})
    page.aws = lambda c: pytest.fail("AWS was asked")
    assert refused(page.test, {"value": value(), "account": OTHER})[1].startswith("This is a different AWS account")
    page.settings.account_id = OTHER
    assert "account_id" in refused(page.test, {"value": value()})[1]
    assert refused(turned_on(tmp_path / "on").test, {"value": value(account=OTHER)})[1].startswith("That is another AWS account than the one RDS")


@pytest.mark.parametrize("given", ["", None, "AKIA" + "A" * 16, "tidewater-ec2:1:x", value().replace(":look", ":all")])
def test_another_value_is_refused_and_not_repeated(tmp_path, given):
    status, words = refused(a_page(tmp_path).parse, {"value": given})
    assert status == 400 and (not given or given not in words)


def test_a_certificate_that_has_run_out_is_not_given_out_again(tmp_path, monkeypatch):
    key = signin.Key(FACTS, tmp_path)
    old, ask = key.certificate(), signin._openssl

    def years_later(*args, data=None):      # openssl has no other clock: the first certificate is asked about a time after its five years
        late = "-checkend" in args and Path(args[-1]).read_text() in first
        return ask(*(str((signin.DAYS + 1) * 86400) if late and one == "0" else one for one in args), data=data)
    first = {p.read_text() for p in (tmp_path / "sign-in").glob("*.pem")}
    monkeypatch.setattr(signin, "_openssl", years_later)
    page = Page(FACTS, Settings(str(tmp_path)), aws=lambda c: pytest.fail("AWS was asked"))
    assert key.there() and not key.works() and "has expired" in refused(page.test, {"value": value()})[1]
    new = key.certificate()
    assert new != old and key.works() and key.certificate() == new


@pytest.mark.parametrize("trouble", [http.client.BadStatusLine("x"), http.client.IncompleteRead(b""), OSError()])
def test_a_garbled_answer_at_sign_in_is_no_answer(tmp_path, trouble):
    signin.Key(FACTS, tmp_path).certificate()

    def post(*_):
        raise trouble
    link = Link(signin.parse(FACTS, value()))
    aws = signin.OwnSignIn(tmp_path, link.connection, {}, post=post)
    with pytest.raises(RoleSwitchFailed) as e:
        aws.role_keys(None)()
    assert e.value.cause_code == "EndpointConnectionError"


# ------------------------------------------------------------ another level, up and down

def test_the_level_goes_up_and_down(tmp_path):
    page = turned_on(tmp_path)
    for level in ("everything", "look"):
        before = page.words()["level"]
        page.file({"level": level, "change": True, **WAY_BACK})
        assert page.words()["level"] == before         # until save it works as before
        page.test({"value": value(level)})
        page.save({"value": value(level)})
        assert page.words()["level"] == level
    link = in_use(FACTS, page.settings)
    with pytest.raises(ValueError):
        access(FACTS, page.settings, link, {}, "everything")
    assert refused(page.file, {"level": "look", "change": True, **WAY_BACK, "region": "eu-west-1"})[0] == 409


# ------------------------------------------------------------ a level that asks

FOLDERS = Ask("folders", "list", "Folders", "One on each line.", required=True, most=5)


def checked(level, typed, region):
    if not typed.get("folders"):
        raise WrongAnswers({"folders": "Write at least one."})
    return {"folders": typed["folders"]}


def filled(statement, answers):
    return [{**statement, "Resource": answers["folders"]}] if statement["Sid"] == "SeeDatabases" and answers else [statement]


ASKING = replace(FACTS, check_answers=checked, fill=filled, levels=(replace(FACTS.levels[0], asks=(FOLDERS,)), *FACTS.levels[1:]))


def test_the_answers_go_in_the_file_and_come_back_by_their_mark(tmp_path):
    page = a_page(tmp_path, facts=ASKING)
    assert refused(page.file, {"level": "look", **WAY_BACK})[0] == 409
    assert refused(page.file, {"level": "look", **WAY_BACK, "answers": {}})[0] == 422
    text = page.file({"level": "look", **WAY_BACK, "answers": {"folders": ["REGION/x"]}})["text"]
    assert json.loads(text)["Resources"]["TidewaterRdsRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Resource"] == ["REGION/x"]
    given = {"value": value(facts=ASKING, mark=re.search(r":look:([0-9a-f]{32})", text)[1])}
    page.test(given)
    page.save(given)
    assert page.words()["answers_now"] == {"folders": ["REGION/x"]}
    assert "does not know" in refused(page.test, {"value": value(facts=ASKING, mark="0" * 32)})[1]


def test_a_console_that_asks_nothing_is_fine_when_no_answer_is_needed(tmp_path):
    tick = Ask("errors", "toggle", "Error messages", "Also show them.")
    facts = replace(FACTS, levels=(replace(FACTS.levels[0], asks=(tick,)), *FACTS.levels[1:]),
                    check_answers=lambda level, typed, region: {"errors": typed.get("errors", False)})
    page = a_page(tmp_path, facts=facts)
    assert re.search(r":look:[0-9a-f]{32}", page.file({"level": "look", **WAY_BACK})["text"])
    assert refused(page.file, {"level": "look", **WAY_BACK, "answers": "yes"})[0] == 409


# ------------------------------------------------------------ what a tool may hand in besides

NEVER = {"Sid": "NeverDelete", "Effect": "Deny", "Action": "rds:DeleteDBInstance", "Resource": "arn:aws:rds:REGION:ACCOUNT:db:*"}


@pytest.mark.parametrize("level", FACTS.values)
def test_what_aws_must_refuse_is_in_the_role_at_every_level_and_in_the_rules(tmp_path, level):
    facts = replace(FACTS, denies=(NEVER,))
    rules = template.statements(facts, level, {})
    assert rules[-1] == {**NEVER, "Resource": {"Fn::Sub": "arn:aws:rds:${AWS::Region}:${AWS::AccountId}:db:*"}}
    assert rules[:-1] == template.statements(FACTS, level, {})
    assert "Always refused, at every level" in a_page(tmp_path, facts=facts).words()["does"]["rules"]


def test_more_things_in_the_stack_get_the_tags_of_the_setup():
    more = {"Group": {"Type": "AWS::A::B", "Properties": {"Tags": [{"Key": "Team", "Value": "x"}, {"Key": "ManagedBy", "Value": "other"}]}},
            "Job": {"Type": "AWS::A::C", "Properties": {"Tags": {}}}, "Policy": {"Type": "AWS::A::D", "Properties": {}}}
    made = template.document(replace(FACTS, resources=lambda level, answers: more), "look", {}, "CERTIFICATE", "", "")["Resources"]
    tags = made["TidewaterRdsRole"]["Properties"]["Tags"]
    assert made["Group"]["Properties"]["Tags"] == [*tags, {"Key": "Team", "Value": "x"}]
    assert made["Job"]["Properties"]["Tags"] == {"ManagedBy": "tidewater-rds", "TidewaterLevel": "look"} and made["Policy"] == more["Policy"]


def test_what_a_level_allows_shows_beside_what_aws_itself_allows(tmp_path):
    first = replace(FACTS.levels[0], can=(("Databases", ""),), end="No changes.", loses="The group goes.")
    facts = replace(FACTS, aws=("A little further.",), levels=(first, *FACTS.levels[1:]))
    look, operate = turned_on(tmp_path, "start-stop-backup", facts).words()["levels"][:2]
    assert look["end"] == f"No changes. {first.allows} The group goes."
    assert operate["text"] == f"{FACTS.levels[1].text} {FACTS.levels[1].allows}" and "end" not in operate
    with pytest.raises(ValueError):
        replace(facts, levels=(replace(first, end="x" * 390), *FACTS.levels[1:]))


def test_a_persons_own_sign_in_counts_as_on_until_the_setup_is_used(tmp_path):
    page = a_page(tmp_path)
    page.own_sign_in = lambda: True
    connect = Connect(FACTS, page.settings, own_sign_in=lambda: True)
    assert page.words()["on"] is True and "level" not in page.words() and "own AWS sign-in" in connect.where()["another_way"]
    page.file({"level": "look", **WAY_BACK})
    page.test({"value": value()})
    page.save({"value": value()})
    assert page.words()["level"] == "look"
    connect.disconnect()
    assert page.words()["on"] is False and "another_way" not in connect.where()


def test_the_setup_step_says_whether_the_tool_is_on_and_where(tmp_path):
    step = turn_on_step(FACTS)
    assert step["id"] == "turn-on" and len(step["title"]) <= 40
    waits = a_page(tmp_path / "off").answer("GET", step["endpoint"], {})
    done = turned_on(tmp_path / "on").answer("POST", step["endpoint"], {"action": "continue"})
    assert waits["status"] == "waiting" and done["status"] == "done" and done["view"]["values"] == {"account": ACCOUNT}


# ------------------------------------------------------------ leaving

def test_off_for_now_and_on_again(tmp_path):
    page, changed = turned_on(tmp_path), []
    connect = Connect(FACTS, page.settings, lambda: changed.append(1))
    aws = access(FACTS, page.settings, in_use(FACTS, page.settings), {"rds": ("DescribeDBInstances",)})
    assert connect.where()["state"] == "on" and connect.pause() == {"state": "paused"} and connect.where()["connected"] is False
    with pytest.raises(TurnedOff):
        aws.client("rds", REGION)
    connect._account = lambda link: (_ for _ in ()).throw(no("AccessDenied"))
    with pytest.raises(SetupError) as e:
        connect.resume()
    assert e.value.doc()["reason"] == "gone" and connect.where()["state"] == "paused"
    connect._account = lambda link: ACCOUNT
    assert connect.resume() == {"state": "on"} and connect.where()["connected"] is True and changed == [1, 1]


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """RDS as an installed service, and somebody else on the same computer with a folder of their own."""
    monkeypatch.setattr(record_module, "INSTALLED", tmp_path)
    page = turned_on(tmp_path / "rds")
    return Connect(FACTS, page.settings, account=lambda link: ACCOUNT), Record(FACTS, tmp_path / "home").door(), tmp_path / "rds" / "public" / "off-for-now"


def test_off_for_now_stops_everybody_on_this_computer(installed):
    connect, door, mark = installed
    door()
    connect.pause()
    with pytest.raises(TurnedOff, match="off for now"):
        door()
    assert oct(mark.stat().st_mode)[-3:] == "644" and oct(mark.parent.stat().st_mode)[-3:] == "755"
    connect.resume()
    door()
    connect.pause()
    connect.disconnect()        # not off for now any more: a person's own sign-in is theirs again
    door()
    assert not mark.exists()


def test_a_mark_that_was_left_or_lost_is_put_right_when_the_service_starts(installed):
    class Service(SetupCalls, serve.Service):
        pass
    connect, door, mark = installed
    mark.parent.mkdir(exist_ok=True)
    mark.write_text("left behind")
    Service(object(), SECRET, tool_id="rds", connect=connect)
    door()
    connect.pause()
    mark.unlink()
    Service(object(), SECRET, tool_id="rds", connect=connect)
    assert mark.exists()


def test_off_for_now_that_cannot_be_said_to_everybody_is_not_half_done(installed):
    connect, door, mark = installed
    mark.parent.write_text("a file in the folder's place")
    with pytest.raises(SetupError, match="nothing has changed"):
        connect.pause()
    assert connect.where()["state"] == "on"


def test_disconnect_deletes_the_key_and_the_record(tmp_path):
    page = turned_on(tmp_path)
    connect = Connect(FACTS, page.settings, delete_read=lambda: True)
    connect.pause()
    gone = connect.disconnect()
    assert gone["was"]["stack"] == "tidewater-rds" and gone["read_deleted"] is True
    assert [p.name for p in (tmp_path / "state").iterdir()] == ["turned-off"] and connect.where()["state"] == "left"
    assert connect.disconnect()["was"] is None and page.words()["on"] is False


def test_a_damaged_record_is_never_read_as_not_connected(tmp_path):
    page = turned_on(tmp_path)
    (tmp_path / "state" / "turn-on.json").write_text("{")
    with pytest.raises(Damaged):
        in_use(FACTS, page.settings)


# ------------------------------------------------------------ the sample, the service, the facts

def test_the_sample_gives_a_file_aws_refuses_and_can_be_walked(tmp_path):
    settings = Settings(str(tmp_path), account_id=ACCOUNT)
    page = Page(FACTS, settings, aws=lambda c: Aws(), sample=True)
    doc = json.loads(page.file({"level": "look", **WAY_BACK})["text"])
    assert doc["Resources"] == {} and "Outputs" not in doc
    given = {"value": doc["Metadata"]["PasteThisInTheSample"]}
    page.test(given)
    page.save(given)
    assert page.words()["on"] and given["value"] == sample_connection(FACTS, "look", ACCOUNT).value
    assert all(x["Type"].startswith("MadeUpSample::") for x in template.part(FACTS, "look", {}, "", sample=True)["resources"].values())
    with pytest.raises(ValueError):
        Page(FACTS, settings, sample=True)


def signed(roles=("admin",), team=True, audience="rds"):
    claims = {"sub": "pat", "name": "Pat", "roles": list(roles), "team": team, "iat": int(time.time()), "exp": int(time.time()) + 60, "aud": audience}
    return {serve.PERSON_HEADER: serve.sign_claims(SECRET, serve.PERSON_FORM, claims)}


def test_only_an_admin_the_console_signed_gets_in(tmp_path):
    class Service(SetupCalls, serve.Service):
        pass
    page = a_page(tmp_path)
    service = Service(object(), SECRET, tool_id="rds", setup=page, connect=Connect(FACTS, page.settings))
    assert service.handle("GET", "/v1/setup/page", signed())[0] == 200
    assert service.handle("POST", "/v1/setup/connect/where", signed(), b"{}")[1]["state"] == "off"
    for headers in (signed(roles=()), signed(roles=("viewer",)), signed(team=False), signed(audience="ec2"), {}):
        status, doc = service.handle("GET", "/v1/setup/page", headers)
        assert status in (401, 403) and doc["error"]
    assert Service(object(), open=True, setup=page).handle("GET", "/v1/setup/page")[0] == 403


@pytest.mark.parametrize("wrong", [{"id": "R DS"}, {"suggested": "all"}, {"levels": FACTS.levels[:1] * 2}, {"shows": "x" * 401},
                                   {"denies": ({**NEVER, "Effect": "Allow"},)}])
def test_facts_that_do_not_fit_are_refused_at_the_start(wrong):
    with pytest.raises(ValueError):
        replace(FACTS, role_name="", **wrong)


def test_the_test_may_send_only_what_the_facts_name():
    assert trial.allowed(FACTS) == {"rds": ("DescribeDBInstances",), "iam": ("ListUsers",)}
    assert isinstance(FACTS, Facts) and Link(sample_connection(FACTS, "look", ACCOUNT)).answers == {}
