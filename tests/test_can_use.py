"""What a person can use, worked out by the shared code: the same as S3, EC2 and Redshift send today.

can_use_examples holds each tool's own answers, taken from its own code (the commit is in the file), with made-up roles, people and things.
For EC2 and Redshift also what their code said of every role, action and thing, and how the tool itself placed each rule. Offline."""

import json
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from tidewater_toolkit import can_use as C
from tidewater_toolkit.serve import AwsPerson

EXAMPLES = Path(__file__).parent / "can_use_examples"
TOOLS = ("s3", "ec2", "redshift")


def example(tool):
    return json.loads((EXAMPLES / f"{tool}.json").read_text(encoding="utf-8"))


class Iam:
    """AWS's two reads, from an example. fail: the error code of the second one."""

    def __init__(self, page, stopped=(), fail=""):
        self.page, self.stopped, self.fail, self.asked = page, [tuple(s) for s in stopped], fail, 0

    def get_paginator(self, name):
        return SimpleNamespace(paginate=lambda **kw: [self.page] if name == "get_account_authorization_details" else self.simulated(kw))

    def simulated(self, kw):
        self.asked += 1
        if self.fail:
            raise ClientError({"Error": {"Code": self.fail, "Message": "made-up"}}, "SimulatePrincipalPolicy")
        at = kw["PolicySourceArn"].rsplit("/", 1)[1], kw["ContextEntries"][0]["ContextKeyValues"][0]
        return [{"EvaluationResults": [{"EvalActionName": a, "OrganizationsDecisionDetail": {"AllowedByOrganizations": at not in self.stopped}}
                                       for a in kw["ActionNames"]]}]


# ------------------------------------------------------------ the three tools' own answers

@pytest.mark.parametrize("tool", ["ec2", "redshift"])
def test_every_role_action_and_thing_comes_to_what_the_tool_says(tool):
    doc = example(tool)
    iam = Iam(doc["page"], doc["stopped"])
    roles = C.read_roles(iam, {role for role, _ in doc["group_list"].values()}, doc["actions"])
    limits = C.organization_limits(iam, roles.values(), sorted({c["region"] for c in doc["cases"]}), doc["actions"])
    said = set()
    for c in doc["cases"]:
        role = roles[c["role"]]
        assert len(role.all_rules()) == len(c["place"])
        placed = {id(rule): tuple(found) for rule, found in zip(role.all_rules(), c["place"], strict=True)}
        case = C.Case(c["action"], lambda rule, placed=placed: placed[id(rule)], {**C.known_of(role, c["username"], doc["account"], c["region"]), **c["known"]},
                      c["tags"], tuple(doc["tag_keys"]))
        organization = limits.get((role.name, c["region"], c["action"]), C.YES)
        sure, why, policies = c["verdict"]
        assert organization == c["organization"] and C.decide(role, case, organization) == (sure, why, tuple(policies)), c
        said.add((sure, why))
    assert {(C.NO, ""), (C.YES, ""), (C.UNSURE, C.NETWORK), (C.UNSURE, C.SECOND_STEP), (C.UNSURE, C.LABEL), (C.UNSURE, C.UNREAD),
            (C.UNSURE, C.WRITTEN)} <= said         # the example is worth something
    assert doc["why"] == C.WHY


@pytest.mark.parametrize("tool", TOOLS)
def test_each_answer_is_put_together_as_the_tool_sends_it(tool):
    doc = example(tool)
    groups = {which: tuple(v) for which, v in doc["group_list"].items()}
    roles = doc.get("roles") or [r["RoleName"] for r in doc["page"]["RoleDetailList"]]
    for one in doc["answers"]:
        sent, me = one["answer"], AwsPerson(one["username"], tuple(one["groups"]), one["groups_complete"])
        mine, unmatched = C.match_groups(me, groups, roles)
        through = [C.by_group(*g) for held in mine.values() for g in held]
        assert all(s in [*through, C.by_name(), {"how": "account"}] for r in sent["rows"] for s in r["comes_from"])
        rows = sorted(sent["rows"], key=lambda r: not r["sure"])           # the wrong way round: ready() puts them right
        # whole: these examples hold one role that could not be read, "Gone"
        assert C.ready(doc["kind"], me, rows, as_of=sent["as_of"], account=sent["account"], unmatched=unmatched, whole="Gone" not in mine,
                       stale=sent["stale"], refreshing=sent.get("refreshing", False)) == sent
    assert any(not r["sure"] for one in doc["answers"] for r in one["answer"]["rows"])
    for sent in doc["nothing"]:
        assert C.nothing(doc["kind"], sent["state"], **{k: sent[k] for k in ("account", "message", "why") if k in sent}) == sent


# ------------------------------------------------------------ who, and which rules are read

def test_only_the_roles_asked_for_are_kept_and_a_refusal_is_raised():
    doc = example("ec2")
    seen = []
    roles = C.read_roles(Iam(doc["page"]), {"Data"}, doc["actions"], lambda r: seen.append(r["RoleName"]))
    assert list(roles) == ["Data"] and len(seen) == len(doc["page"]["RoleDetailList"])
    assert "Data" not in repr(roles["Data"])
    with pytest.raises(ClientError):
        C.organization_limits(Iam({}, fail="AccessDenied"), roles.values(), ["us-east-1"], doc["actions"])
    slow = Iam({}, fail="Throttling")
    limits = C.organization_limits(slow, roles.values(), [f"r-{n}" for n in range(9)], doc["actions"])
    assert set(limits.values()) == {C.UNSURE} and slow.asked == 3
    assert C.read_rules({"Statement": [{"Effect": "Perhaps"}]}, "p", doc["actions"]) == ([], False)


def test_sources_and_words():
    a, b = C.by_group("g-1", "One"), C.by_name()
    assert C.sources([(False, a), (True, b), (True, a)]) == [b, a] and C.by_group("g-2") == {"how": "group", "id": "g-2"}
    assert C.sentence(C.join(["see it", "start it", "stop it"])) == "See it, start it and stop it." and C.join([]) == C.sentence("") == ""
    many = [{"sure": True}] * (C.MAX_ROWS + 1)
    doc = C.ready("server", AwsPerson("ana", (), True), many, as_of="", account="", unmatched=[], whole=True)
    assert len(doc["rows"]) == C.MAX_ROWS and doc["complete"] is False


def test_botocore_s_debug_lines_are_held_back_only_meanwhile():
    log = logging.getLogger("botocore")
    was = log.level
    log.setLevel(logging.DEBUG)
    try:
        with C.no_debug_lines():
            assert not log.isEnabledFor(logging.DEBUG)
        assert log.isEnabledFor(logging.DEBUG)
    finally:
        log.setLevel(was)


# ------------------------------------------------------------ the kept reading

class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def reading(state=C.READY, what=""):
    return SimpleNamespace(state=state, what=what)


@pytest.fixture
def clock():
    return Clock()


def test_one_reading_for_everybody_until_it_is_old(clock):
    kept, made = C.Kept(wait=5, clock=clock), []

    def work():
        made.append(1)
        return reading(what=len(made))
    assert kept.ask(work, may=False).state == C.NEEDS_PERMISSION and not made and not kept.holds()
    assert [kept.ask(work).reading.what for _ in range(3)] == [1, 1, 1]
    clock.now += 59
    assert kept.ask(work, again=True).reading.what == 1            # Refresh, too soon
    clock.now += 1
    assert kept.ask(work, again=True).reading.what == 2
    clock.now += 299
    assert kept.ask(work).reading.what == 2
    clock.now += 1
    assert kept.ask(work).reading.what == 3


def test_a_failed_reading_keeps_the_list_and_a_refused_one_takes_it_away(clock):
    kept = C.Kept(wait=5, clock=clock)
    assert kept.ask(reading).state == C.READY
    clock.now += 300

    def broken():
        raise RuntimeError("what AWS sent")
    look = kept.ask(broken)
    assert (look.state, look.stale, look.reading is not None) == (C.READY, True, True) and "what AWS" not in repr(look)
    clock.now += 60
    assert kept.ask(lambda: reading(C.NEEDS_PERMISSION)) == C.Look(C.NEEDS_PERMISSION)


def test_what_is_old_is_dropped_and_not_shown(clock):
    kept = C.Kept(wait=5, clock=clock)
    kept.ask(reading)
    clock.now += 3601
    kept.forget_old()
    assert not kept.holds()
    kept.ask(reading)
    for _ in range(24):
        clock.now += 3600
        look = kept.ask(lambda: reading(C.FAILED))
    assert look == C.Look(C.FAILED, too_old=True)
    always = C.Kept(wait=5, clock=clock, drop=None, show=None)
    always.ask(reading)
    clock.now += 10 ** 6
    assert always.ask(lambda: reading(C.FAILED)).stale is True


def test_a_reading_that_was_forgotten_never_comes_back(clock):
    kept, go = C.Kept(wait=0.01, clock=clock), threading.Event()

    def slow():
        go.wait(5)
        return reading()
    assert kept.ask(slow, "one") == C.Look(C.READING, refreshing=True)
    under_way = kept._last
    assert kept.ask(slow, "two").state == C.READING                # another account: the first one's reading is not for it
    go.set()
    assert under_way.wait(5) and kept.state() == ("", None)
    clock.now += 60
    kept.wait = 5
    assert kept.ask(reading, "two").state == C.READY


def test_a_tool_can_keep_something_of_its_own_beside_the_reading(clock):
    class Names(C.Kept):
        names = ""

        def ended(self, found):
            self.names = found.what
    kept = Names(wait=5, clock=clock)
    kept.ask(lambda: reading(what="roles"))
    assert kept.names == "roles"
