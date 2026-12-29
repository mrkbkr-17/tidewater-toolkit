"""The machine's clock is wrong, or is set forward or back, while a tool runs.

The role's keys, the console's person header, waiting and retrying, and plan files. No real clock is changed: the tests
hold the clocks themselves. No network, no AWS.
"""

from __future__ import annotations

import os
import random
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest
import tidewater_toolkit
from botocore.exceptions import ClientError
from tidewater_toolkit import aws as aws_module
from tidewater_toolkit import console, costs, plan
from tidewater_toolkit.apply import error_code, run_calls
from tidewater_toolkit.aws import AwsAccess, RoleSwitchFailed, aws_trouble, sign_in_trouble, trouble_words
from tidewater_toolkit.serve import CLOCK_SKEW, MAX_PERSON_SECONDS, HttpError, Person, read_person, sign_person
from tidewater_toolkit.testing import ACCOUNT

ROLE = f"arn:aws:iam::{ACCOUNT}:role/tool"
START = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
MINUTE, HOUR, DAY = 60, 3600, 86400
JUMPS = [-400 * DAY, -DAY, -2 * HOUR, -20 * MINUTE, 20 * MINUTE, 2 * HOUR, DAY, 400 * DAY]


class World:
    """The real time, this machine's clock (off by so much) and its steady count; and AWS, which knows the real time."""

    def __init__(self):
        self.real, self.off, self.asleep, self.switches = START.timestamp(), 0.0, 0.0, 0
        self.date_header, self.strict = True, False

    def wall(self):
        return self.real + self.off

    def steady(self):
        return self.real - self.asleep

    def passes(self, seconds):
        self.real += seconds

    def client(self, service, region_name=None):
        assert service == "sts"
        return self

    def assume_role(self, **_kw):
        if self.strict and abs(self.off) > 5 * MINUTE:
            raise refused("SignatureDoesNotMatch", "Signature expired: 20261217T090000Z is now earlier than made up")
        self.switches += 1
        now = datetime.fromtimestamp(self.real, timezone.utc)
        reply = {"Credentials": {"AccessKeyId": str(self.real + HOUR), "SecretAccessKey": "made-up",
                                 "SessionToken": "made-up", "Expiration": now + timedelta(hours=1)}}
        if self.date_header:
            reply["ResponseMetadata"] = {"HTTPHeaders": {"date": format_datetime(now, usegmt=True)}}
        return reply


def refused(code, message="made up"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Op")


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(aws_module, "_wall", w.wall)
    monkeypatch.setattr(aws_module, "_steady", w.steady)
    return w


def role_keys(world):
    aws = AwsAccess(role_arn=ROLE, allow={})
    aws._new_session = lambda **_kw: world
    return aws.session().get_credentials()


def left(world, creds):
    """Seconds AWS will still take the keys for (a stand-in key is named after its end)."""
    return float(creds.get_frozen_credentials().access_key) - world.real


# ------------------------------------------------------------ the role's keys

@pytest.mark.parametrize("jump", JUMPS)
def test_keys_never_outlive_their_hour_when_the_clock_jumps(world, jump):
    creds = role_keys(world)
    world.passes(10 * MINUTE)
    world.off = jump
    for _ in range(30):
        assert left(world, creds) >= 10 * MINUTE
        world.passes(5 * MINUTE)
    assert world.switches <= 5        # one for each 45 minutes, and one more for a jump forward


@pytest.mark.parametrize("off", JUMPS)
def test_a_clock_that_is_wrong_from_the_start(world, off):
    world.off = off
    creds = role_keys(world)
    assert left(world, creds) == HOUR and world.switches == 1
    world.passes(44 * MINUTE)
    assert left(world, creds) == 16 * MINUTE and world.switches == 1
    world.off = 0                     # put right while running
    world.passes(2 * MINUTE)
    assert left(world, creds) == HOUR and world.switches == 2


def test_a_paused_machine_whose_steady_count_stood_still(world):
    creds = role_keys(world)
    world.passes(3 * HOUR)
    world.asleep = 3 * HOUR
    assert left(world, creds) == HOUR and world.switches == 2


def test_keys_stay_good_through_any_jumps(world):
    for seed in range(40):
        rnd = random.Random(seed)
        world.off, world.asleep, world.switches = rnd.choice([0, *JUMPS]), 0.0, 0
        creds, forward, began = role_keys(world), 0, world.real
        for _ in range(60):
            world.passes(rnd.uniform(0, 20 * MINUTE))
            if rnd.random() < 0.3:
                jump = rnd.choice(JUMPS)
                forward += jump > 0
                world.off += jump
            assert left(world, creds) >= 10 * MINUTE, seed
        assert world.switches <= 1 + forward + (world.real - began) / (45 * MINUTE), seed


def test_an_answer_without_a_time_counts_from_this_machines_clock(world):
    world.date_header = False
    creds = role_keys(world)
    world.off = -DAY
    world.passes(50 * MINUTE)
    assert left(world, creds) == HOUR and world.switches == 2


@pytest.mark.parametrize("reply", [{}, {"ResponseMetadata": None}, {"ResponseMetadata": {"HTTPHeaders": {"date": "soon"}}},
                                   {"ResponseMetadata": {"HTTPHeaders": {"date": None}}}])
def test_an_unreadable_time_in_an_answer(world, reply):
    assert aws_module._answered_at(reply) == START


@pytest.mark.parametrize("zone", ["GMT", "-0000", "+0000"])
def test_aws_time_has_its_zone(world, zone):
    reply = {"ResponseMetadata": {"HTTPHeaders": {"date": f"Thu, 17 Dec 2026 11:00:00 {zone}"}}}
    assert aws_module._answered_at(reply) == START + timedelta(hours=2)


def test_the_clock_is_named_and_the_keys_work_again_once_it_is_right(world):
    world.strict = True
    creds = role_keys(world)
    world.off = 2 * HOUR
    with pytest.raises(RoleSwitchFailed, match="this machine's clock is wrong") as e:
        creds.get_frozen_credentials()
    assert e.value.cause_code == "RequestTimeTooSkewed" and "Sign in again" not in str(e.value)
    world.off = 0
    assert left(world, creds) == HOUR and world.switches == 1     # the keys it had were good all along


def test_the_real_clocks():
    assert abs(aws_module._wall() - time.time()) < 5
    first = aws_module._steady()
    assert aws_module._steady() >= first


# ------------------------------------------------------------ what AWS says about a wrong clock

@pytest.mark.parametrize("code,message", [
    ("SignatureDoesNotMatch", "Signature expired: 20261217T090000Z is now earlier than 20261217T104500Z"),
    ("SignatureDoesNotMatch", "Signature not yet current: 20261217T110000Z is still later than 20261217T091500Z"),
    ("InvalidSignatureException", "Signature expired: 20261217T090000Z is now earlier than 20261217T104500Z"),
    ("RequestTimeTooSkewed", "The difference between the request time and the current time is too large."),
    ("RequestInTheFuture", "made up")])
def test_a_wrong_clock_is_said_as_one(code, message):
    e = refused(code, message)
    for words in (sign_in_trouble(e), aws_trouble(e), trouble_words(error_code(e))):
        assert "this machine's clock is wrong" in words and "ign in" not in words


def test_a_wrong_secret_key_is_not_called_a_wrong_clock():
    for message in ("The request signature we calculated does not match the signature you provided.", "", None):
        e = refused("SignatureDoesNotMatch", message)
        assert error_code(e) == "SignatureDoesNotMatch" and "secret key" in sign_in_trouble(e)
    assert error_code(refused("AccessDenied", "Signature expired: made up")) == "AccessDenied"


def test_too_old_can_be_the_clock_or_the_sign_in():
    e = refused("RequestExpired", "Request has expired.")
    for words in (sign_in_trouble(e), aws_trouble(e), trouble_words("RequestExpired")):
        assert "clock" in words and "sign in again" in words


# ------------------------------------------------------------ the console's person header

SECRET = "made-up-" * 5
NOW = START.timestamp()


@pytest.mark.parametrize("jump,refusal", [
    (-400 * DAY, "not plausible"), (-HOUR, "not plausible"), (-CLOCK_SKEW - 1, "not plausible"),
    (-CLOCK_SKEW, None), (0, None), (120 + CLOCK_SKEW, None),
    (120 + CLOCK_SKEW + 1, "has expired"), (HOUR, "has expired"), (400 * DAY, "has expired")])
def test_a_person_header_when_the_tools_clock_jumps(jump, refusal):
    value = sign_person(SECRET, Person("pat"), 120, NOW, "demo")
    if refusal is None:
        assert read_person(SECRET, value, NOW + jump, "demo").id == "pat"
    else:
        with pytest.raises(HttpError, match=refusal) as e:
            read_person(SECRET, value, NOW + jump, "demo")
        assert e.value.status == 401 and "the console's clock and this one agree" in str(e.value.doc())
    assert read_person(SECRET, value, NOW, "demo").id == "pat"                       # nothing is remembered
    later = sign_person(SECRET, Person("pat"), 120, NOW + jump, "demo")              # both clocks jumped
    assert read_person(SECRET, later, NOW + jump, "demo").id == "pat"


def test_a_person_header_signed_for_too_long_is_not_blamed_on_the_clock(monkeypatch):
    monkeypatch.setattr("tidewater_toolkit.serve.MAX_PERSON_SECONDS", 10 * MAX_PERSON_SECONDS)
    value = sign_person(SECRET, Person("pat"), MAX_PERSON_SECONDS + 1, NOW)
    monkeypatch.undo()
    with pytest.raises(HttpError, match="not plausible") as e:
        read_person(SECRET, value, NOW)
    assert "clock" not in str(e.value.doc())


# ------------------------------------------------------------ waiting, retrying, plan files

@pytest.fixture
def jumping(monkeypatch):
    """Every look at the machine's clock gives another time, years apart."""
    rnd = random.Random(1)
    monkeypatch.setattr(time, "time", lambda: rnd.uniform(0, 4e9))


def test_waiting_for_the_console_counts_its_waits(jumping, tmp_path):
    waits = []
    plug_in = console.PlugIn("demo", "http://127.0.0.1:1", str(tmp_path / "token"))
    result = console.ensure(plug_in, "http://127.0.0.1:2", apply=True, start_command=("made-up",),
                            fetch=lambda _url: None, start=lambda _command: None, sleep=waits.append)
    assert result.status == "needs-console" and sum(waits) == console.START_WAIT_SECONDS


def test_a_retry_counts_its_tries(jumping):
    class Busy:
        def put_thing(self):
            raise refused("Throttling")
    waits = []
    run = run_calls([plan.Call("PutThing", {}, "why", "s3")], lambda _c: Busy(), sleep=waits.append,
                    retry=lambda _c, code: code == "Throttling")
    assert run.code == "Throttling" and len(waits) == 4


def test_a_plan_file_has_no_age(jumping, tmp_path):
    body = {"kind": "demo-plan", "version": 1, "calls": []}
    path = plan.write_file(tmp_path / "plan.json", plan.seal(body))
    text = path.read_bytes()
    for at in (0, NOW, 4e9):          # the file's own date, long ago or still to come
        os.utime(path, (at, at))
        read = plan.read_file(path)
        plan.check_header(read, "demo-plan", 1, "demo")
        plan.check_checksum(read, plan.checksum(body))
        assert plan.write_file(tmp_path / "again.json", plan.seal(body)).read_bytes() == text


# ------------------------------------------------------------ the paid cost questions

def test_the_count_of_paid_questions_survives_a_clock_that_jumps(monkeypatch, tmp_path):
    """Each calendar month keeps its own count, so a clock that comes back finds what was paid, and the limit still holds."""
    clock = [START]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)

    class CostExplorer:
        sent = 0

        def get_cost_and_usage(self, **_asked):
            self.sent += 1
            return {"ResultsByTime": []}

    monkeypatch.setattr(costs, "datetime", Clock)
    client, paid = CostExplorer(), {}
    for jump in [0, *JUMPS, *reversed(JUMPS), 0]:
        clock[0] = START + timedelta(seconds=jump)
        month, before = clock[0].strftime("%Y-%m"), client.sent
        look = costs.ask(client, folder=tmp_path, account=ACCOUNT, limit="0.10", again=True)
        paid[month] = paid.get(month, 0) + client.sent - before
        assert look.month_requests == paid[month] <= 10           # ten cents, however often the clock came by
        opened = client.sent
        assert costs.kept(folder=tmp_path, account=ACCOUNT).month_requests == paid[month] and client.sent == opened
    assert len(paid) == 3 and look.state == costs.LIMIT and look.reading is not None


def test_every_look_at_the_machines_clock_can_be_given_another_time():
    """Finds the looks itself, in every file. Where the time can be handed in (`now` or `clock`), a test can move it.

    A look that takes no time from outside needs a line here, with a test of what it does when the clock jumps. A wait
    or a time limit uses the steady count, never the clock."""
    looks = re.compile(r"\btime\.time\b|\bdatetime\.(?:now|utcnow|today)\b|\bdate\.today\b|\btime\.(?:localtime|gmtime)\(\)")
    handed_in = re.compile(r"\bnow is None\b|\bnow or\b|\b(?:now|clock): Callable\b")
    src = Path(tidewater_toolkit.__file__).parent
    found = {(p.relative_to(src).as_posix(), line.strip()) for p in src.rglob("*.py")
             for line in p.read_text(encoding="utf-8").splitlines() if looks.search(line)}
    assert "setup/signin.py" in {name for name, _line in found}      # folders inside are searched too
    assert {(name, line) for name, line in found if not handed_in.search(line)} == {
        ("aws.py", "return time.time()"),                                                  # _wall, which the tests above replace
        ("release.py", 'updated = f"{log[:start]}\\n\\n## {new} ({date.today()})\\n\\n{notes}\\n"')}      # the day in the notes
