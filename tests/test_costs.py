"""Costs: AWS's cost answers read, kept for a day and added up. Made-up answers in the shape AWS documents; a stand-in
client that botocore checks, so a request AWS would not take fails here. No call to AWS."""

import copy
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from botocore.exceptions import ClientError

from tidewater_toolkit import aws, costs, files
from tidewater_toolkit.testing import ACCOUNT, FakeAws

START, END = date(2026, 11, 29), date(2026, 12, 4)
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
S3, EC2, RED = "Amazon Simple Storage Service", "Amazon Elastic Compute Cloud - Compute", "Amazon Redshift"


def result(day, groups, estimated=False):
    after = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    return {"TimePeriod": {"Start": day, "End": after}, "Total": {}, "Estimated": estimated,
            "Groups": [{"Keys": list(keys), "Metrics": {"UnblendedCost": {"Amount": amount, "Unit": "USD"}}}
                       for *keys, amount in groups]}


# 11-30 is settled with no lines, 12-02 is split over two pages, 12-03 is estimated and still empty.
ANSWERS = {
    "service": [
        [result("2026-11-29", [(S3, "Usage", "1.1000000001"), (EC2, "Usage", "4"), ("Tax", "Tax", "0.55")]),
         result("2026-11-30", []),
         result("2026-12-01", [(EC2, "SavingsPlanCoveredUsage", "3"), (EC2, "SavingsPlanNegation", "-3"),
                               (EC2, "SavingsPlanRecurringFee", "2"), (costs.EC2_OTHER, "Usage", "0.9"),
                               (S3, "Refund", "-0.2")], True),
         result("2026-12-02", [(costs.VPC, "Usage", "0.5")], True)],
        [result("2026-12-02", [(RED, "Usage", "7"), (RED, "Credit", "-6"), ("AWS Key Management Service", "Usage", "0.03")], True),
         result("2026-12-03", [], True)]],
    "usage": [[result("2026-12-01", [(costs.EC2_OTHER, "EBS:VolumeUsage.gp3", "0.5"), (costs.EC2_OTHER, "USE2-EBS:SnapshotUsage", "0.2"),
                                     (costs.EC2_OTHER, "NatGateway-Hours", "0.2")], True),
               result("2026-12-02", [(costs.VPC, "PublicIPv4:InUseAddress", "0.12"), (costs.VPC, "VpcEndpoint-Hours", "0.38")], True)]],
    "tag:Project": [
        [result("2026-11-29", [("Project$crm", S3, "1.1000000001"), ("Project$", EC2, "4")]),
         result("2026-12-01", [("Project$crm", EC2, "2")], True)],
        [result("2026-12-01", [("Project$crm", costs.EC2_OTHER, "0.9")], True),
         result("2026-12-02", [("Project$No tag", costs.VPC, "0.5"), ("Project$crm", RED, "7"),
                               ("Project$", "AWS Key Management Service", "0.03")], True)]],
    "tag:Environment": [[result("2026-11-29", [("Environment$", "all", "15.5300000001")])]],
    "tag:Owner": [[result("2026-11-29", [("Owner$pat", "all", "15.5300000001")])]],
}
MONTH = costs.this_month(NOW)
BEFORE = [[result("2026-10-01", [(S3, "Usage", "2"), (S3, "Credit", "-1")]), result("2026-11-01", [], True)]]
REQUESTS = 8          # the seven pages above and the months before


def stand_in(answers=ANSWERS, now=NOW, before=BEFORE, forecast=None, tags=costs.TAGS):
    """Cost Explorer behind the allow-list, which answers each expected request once, in order."""
    answers = copy.deepcopy(answers)      # a test may change what it was given
    fake = FakeAws(allow=costs.ALLOW_FORECAST if forecast else costs.ALLOW)
    stub = fake.stubber("ce", costs.REGION)
    start, end = costs.this_month(now)
    asked = [(answers[name], question) for name, question in costs.questions(start, end, tags).items()]
    if before:
        asked.append((before, {**costs.questions(start.replace(year=start.year - 1), start)["service"], "Granularity": "MONTHLY"}))
    for n, (pages, question) in enumerate(asked):
        token = {}
        for m, page in enumerate(pages, 1):
            more = {"NextPageToken": f"{n}-{m}"} if m < len(pages) else {}
            stub.add_response("get_cost_and_usage", {"ResultsByTime": page, **more}, {**question, **token})
            token = more
    if forecast:
        stub.add_response("get_cost_forecast", *forecast)
    return fake.client("ce", costs.REGION), stub


def ask(client, folder, now=NOW, account=ACCOUNT, **kw):
    return costs.ask(client, folder=folder, account=account, now=now, **kw)


def kept(folder, now=NOW, account=ACCOUNT):
    return costs.kept(folder=folder, account=account, now=now)


def a_reading(answers=ANSWERS, start=START, end=END, **kw):
    pages = {name: [{"ResultsByTime": page} for page in each] for name, each in copy.deepcopy(answers).items()}
    return costs.Reading(start, end, costs.TAGS, pages, NOW, **kw)


@pytest.fixture
def spent():
    return costs.group(a_reading())


def amounts(group):
    return {r.name: r.amount for r in group.rows}


def test_a_reading_counts_its_requests_and_what_they_cost(tmp_path):
    client, stub = stand_in()
    look = ask(client, tmp_path)
    stub.assert_no_pending_responses()
    assert (look.state, look.words, look.requests, look.cost, look.month_requests) == ("ok", "", REQUESTS, D("0.08"), REQUESTS)
    assert (look.reading.start, look.reading.end) == MONTH


def test_the_only_call_is_the_listed_one():
    with pytest.raises(aws.CallRefused):
        stand_in()[0].get_cost_forecast()


def test_kinds_are_told_apart_and_add_up(spent):
    assert spent.total == costs.Spent(D("15.5300000001"), D("-6"), D("-0.2"), D("0.55"))
    assert spent.total.total == D("9.8800000001")
    assert spent.currency == "USD"


def test_every_split_adds_up_to_the_total(spent):
    known = [d.spent.total for d in spent.days if d.spent]
    assert sum(known) == sum(m.spent.total for m in spent.months) == spent.total.total
    for group in (spent.by_service, spent.by_tool, *spent.by_tag.values()):
        assert group.unmatched == 0
        assert sum(r.amount for r in group.rows) == spent.total.charges
        for row in group.rows:
            assert not row.parts or sum(p.amount for p in row.parts) == row.amount


def test_nothing_spent_is_zero_and_not_known_is_not(spent):
    by_day = {d.name: d for d in spent.days}
    assert len(by_day) == 5
    assert by_day["2026-11-30"].spent == costs.Spent() and not by_day["2026-11-30"].estimated
    assert by_day["2026-12-03"].spent is None and by_day["2026-12-03"].estimated
    assert spent.not_known == 1


def test_the_estimated_month_is_told_apart(spent):
    assert [(m.name, m.estimated, m.not_known) for m in spent.months] == [("2026-11", False, 0), ("2026-12", True, 1)]


def test_by_tool(spent):
    assert amounts(spent.by_tool) == {"Redshift": D(7), "EC2": D("7.02"), "S3": D("1.1000000001"), costs.OTHER: D("0.41")}
    assert spent.by_tool.rows[-1].name == costs.OTHER
    parts = {r.name: amounts(costs.Group(r.parts)) for r in spent.by_tool.rows}
    assert parts["EC2"] == {"Servers": D(6), "Disks": D("0.5"), "Backups": D("0.2"), "Addresses": D("0.12"),
                            "Network and other": D("0.2")}
    assert parts[costs.OTHER] == {costs.VPC: D("0.38"), "AWS Key Management Service": D("0.03")}


def test_no_tag_is_its_own_row_always_there(spent):
    project = spent.by_tag["Project"]
    assert [(r.name, r.value, r.amount) for r in project.rows] == [
        ("crm", "crm", D("11.0000000001")), ("No tag", "No tag", D("0.5")), ("No tag", None, D("4.03"))]
    assert [(r.name, r.value, r.amount) for r in spent.by_tag["Owner"].rows][-1] == ("No tag", None, D(0))
    assert spent.by_tag["Environment"].only_untagged and not project.only_untagged


def test_answers_that_differ_show_the_difference():
    other = {**ANSWERS, "tag:Owner": [[result("2026-11-29", [("Owner$pat", S3, "15")])]], "usage": [[]]}
    spent = costs.group(a_reading(other))
    assert spent.by_tag["Owner"].unmatched == D("0.5300000001")
    # With no usage types the addresses cannot be told from the rest of the network service; the sum still holds.
    assert sum(r.amount for r in spent.by_tool.rows) == spent.total.charges
    assert amounts(spent.by_tool)[costs.OTHER] == D("0.53")


def test_no_figure_at_all_is_not_known():
    empty = {name: [[result("2026-12-03", [], True)]] for name in ANSWERS}
    spent = costs.group(a_reading(empty))
    assert spent.total is None and spent.estimated and spent.not_known == 5
    assert [m.spent for m in spent.months] == [None, None]
    assert [(r.name, r.amount) for r in spent.by_tag["Project"].rows] == [("No tag", None)]


def test_two_currencies_are_refused():
    reading = a_reading()
    reading.answers["service"][0]["ResultsByTime"][0]["Groups"][0]["Metrics"]["UnblendedCost"]["Unit"] = "EUR"
    with pytest.raises(costs.CostsError, match="more than one currency"):
        costs.group(reading)


@pytest.mark.parametrize("bad", ["", "NaN", None])
def test_a_cost_with_no_figure_is_refused_not_zero(bad):
    reading = a_reading()
    reading.answers["service"][0]["ResultsByTime"][0]["Groups"][0]["Metrics"]["UnblendedCost"]["Amount"] = bad
    with pytest.raises(costs.CostsError, match="no figure"):
        costs.group(reading)


def test_recent_and_estimated_days_are_not_final(spent):
    assert {d.name: d.not_final for d in spent.days} == {
        "2026-11-29": False, "2026-11-30": False, "2026-12-01": True, "2026-12-02": True, "2026-12-03": True}
    assert [m.not_final for m in spent.months] == [False, True] and spent.not_final


def test_the_last_two_days_are_not_final_even_when_aws_does_not_mark_them():
    settled = {**ANSWERS, "service": [[result("2026-12-01", []), result("2026-12-02", [(S3, "Usage", "1")]), result("2026-12-03", [])]]}
    days = costs.group(a_reading(settled, *MONTH)).days
    assert [d.not_final for d in days] == [False, True, True]
    assert [d.spent and d.spent.charges for d in days] == [0, 1, None]      # nothing yet today is not zero


def test_the_months_before_are_beside_the_sums(tmp_path):
    out = costs.group(ask(stand_in()[0], tmp_path).reading)
    assert [(m.name, m.spent and m.spent.total, m.not_final) for m in out.before] == [("2026-10", 1, False), ("2026-11", None, True)]
    assert [m.name for m in out.months] == ["2026-12"]


# ------------------------------------------------------------ asked once a day, kept until then

def test_opening_a_page_never_asks(tmp_path):
    look = kept(tmp_path)
    assert (look.state, look.reading, look.month_requests) == (costs.NEVER, None, 0) and look.words
    asked = ask(stand_in()[0], tmp_path)
    later = kept(tmp_path, NOW + timedelta(days=9))
    assert later.state == "ok" and later.reading == asked.reading and later.reading.read_at == NOW
    assert kept(tmp_path, account="444455556666").reading is None


def test_a_second_ask_on_the_same_day_makes_no_request(tmp_path):
    first = ask(stand_in()[0], tmp_path)
    again = ask(None, tmp_path, NOW.replace(hour=23, minute=59))
    assert (again.requests, again.reading) == (0, first.reading)


def test_the_next_day_and_another_account_are_asked(tmp_path):
    ask(stand_in()[0], tmp_path)
    assert ask(stand_in()[0], tmp_path, account="444455556666").month_requests == 2 * REQUESTS
    tomorrow = NOW + timedelta(days=1)
    assert ask(stand_in(now=tomorrow)[0], tmp_path, tomorrow).requests == REQUESTS       # November is estimated still


def test_closed_months_are_asked_once(tmp_path):
    ask(stand_in(before=[[result("2026-11-01", [(S3, "Usage", "2")])]])[0], tmp_path)
    tomorrow, january = NOW + timedelta(days=1), datetime(2027, 1, 2, tzinfo=timezone.utc)
    assert ask(stand_in(now=tomorrow, before=None)[0], tmp_path, tomorrow).requests == REQUESTS - 1
    look = ask(stand_in(now=january)[0], tmp_path, january)
    assert (look.requests, look.month_requests) == (REQUESTS, REQUESTS)


def test_the_file_is_private_and_names_no_account(tmp_path):
    ask(stand_in()[0], tmp_path)
    path = tmp_path / costs.FILE_NAME
    assert path.stat().st_mode & 0o777 == 0o600 and ACCOUNT not in path.read_text()


class Plain:
    """Answers everything with nothing; fails at the request named, and looks at the count in the file each time."""

    def __init__(self, folder=None, fail_at=0, error=None):
        self.folder, self.fail_at, self.error, self.n, self.counted, self.asked = folder, fail_at, error, 0, [], []

    def get_cost_and_usage(self, **asked):
        self.n += 1
        self.asked.append(asked)
        if self.folder:
            self.counted.append(json.loads((self.folder / costs.FILE_NAME).read_text())["requests"]["2026-12"])
        if self.n == self.fail_at:
            raise self.error
        return {"ResultsByTime": []}


def test_each_request_is_counted_before_it_is_sent_and_a_cut_off_keeps_what_was_paid_for(tmp_path):
    cut = Plain(tmp_path, 4, ConnectionError("cut off"))
    with pytest.raises(ConnectionError):
        ask(cut, tmp_path)
    assert cut.counted == [1, 2, 3, 4] and kept(tmp_path).month_requests == 4
    rest = Plain()
    look = ask(rest, tmp_path)
    assert (look.requests, look.month_requests) == (3, 7)
    assert [a["GroupBy"][0]["Key"] for a in rest.asked] == ["Environment", "Owner", "SERVICE"]


@pytest.mark.parametrize("again", [False, True])
def test_figures_paid_for_are_shown_when_the_program_stopped_right_after_the_last_answer(tmp_path, monkeypatch, again):
    yesterday = NOW - timedelta(days=1)
    ask(stand_in(now=yesterday)[0], tmp_path, yesterday)
    real, asked = files.write_whole, len(costs.questions(START, END))

    def stops(path, data, *more):
        real(path, data, *more)
        [account] = json.loads(data)["accounts"].values()
        if len(account.get("next", {}).get("answers", ())) == asked:
            raise KeyboardInterrupt
    monkeypatch.setattr(files, "write_whole", stops)
    with pytest.raises(KeyboardInterrupt):
        ask(stand_in()[0], tmp_path)
    monkeypatch.setattr(files, "write_whole", real)
    assert kept(tmp_path).reading.read_at == yesterday
    look = ask(None, tmp_path, again=again, before=False)
    assert look.requests == 0 and look.reading.read_at == NOW and kept(tmp_path).reading == look.reading


def test_a_folder_that_cannot_be_saved_to_is_refused_before_any_request(tmp_path):
    (tmp_path / "file").write_text("")
    with pytest.raises(files.NotSaved):
        ask(None, tmp_path / "file")


def test_pages_without_end_stop(tmp_path):
    class Endless:
        n = 0

        def get_cost_and_usage(self, **_):
            self.n += 1
            return {"ResultsByTime": [], "NextPageToken": f"t{self.n}"}

    client = Endless()
    with pytest.raises(costs.CostsError, match="longer than 20 pages"):
        ask(client, tmp_path)
    assert client.n == costs.MAX_PAGES == kept(tmp_path).month_requests


# ------------------------------------------------------------ the monthly limit

def test_at_the_limit_nothing_is_asked_and_the_last_answer_stays(tmp_path):
    first = ask(stand_in()[0], tmp_path)
    tomorrow = NOW + timedelta(days=1)
    look = ask(None, tmp_path, tomorrow, limit="0.13")       # 8 used, 6 needed, 13 paid for
    assert (look.state, look.requests, look.reading) == (costs.LIMIT, 0, first.reading)
    assert "$0.08 of your $0.13 is used, and this needs $0.06 more" in look.words
    assert kept(tmp_path, tomorrow).words == look.words
    for limit, state in (("0.13", costs.LIMIT), ("0.14", costs.OK), ("0.05", costs.LIMIT)):       # as the limit is now
        now = costs.kept(folder=tmp_path, account=ACCOUNT, now=tomorrow, limit=limit)
        assert (now.state, now.reading) == (state, first.reading) and (f"of your ${limit}" in now.words) is (state == costs.LIMIT)
    assert kept(tmp_path, datetime(2027, 1, 1, tzinfo=timezone.utc)).state == "ok"
    assert ask(stand_in(now=tomorrow)[0], tmp_path, tomorrow).state == "ok"       # the usual limit again


def test_an_answer_with_more_pages_than_the_limit_pays_for_stops_at_it(tmp_path):
    client = stand_in()[0]
    look = ask(client, tmp_path, limit="0.07")        # six questions fit, their eight pages do not
    assert (look.state, look.requests, look.month_requests) == (costs.LIMIT, 7, 7)
    assert "needs $0.01 more" in look.words


def test_an_asking_stops_at_the_most_it_may_cost(tmp_path):
    look = ask(stand_in()[0], tmp_path, at_most=7)        # its eight pages do not fit
    assert (look.state, look.requests, look.month_requests) == (costs.STOPPED, 7, 7) and "$0.07" in look.words
    assert kept(tmp_path).state == costs.STOPPED
    none = ask(None, tmp_path / "new", at_most=5)         # six questions: not even begun
    assert (none.state, none.requests) == (costs.STOPPED, 0)


def test_cut_short_before_the_first_figures_no_words_say_they_stay(tmp_path):
    for name, most, ends in (("stopped", {"at_most": 5}, "expected. There are no figures yet."),
                             ("limit", {"limit": "0.05"}, "more. There are no figures until next month, or until the limit is raised.")):
        first = ask(None, tmp_path / name, **most)
        assert first.reading is None and first.words.endswith(ends) and "last figures" not in first.words
        assert kept(tmp_path / name).words == first.words
        ask(stand_in()[0], tmp_path / name)
        later = ask(None, tmp_path / name, NOW + timedelta(days=1), **most)
        assert later.reading and "The last figures stay" in later.words


def test_the_usual_limit_is_three_dollars(tmp_path):
    path = tmp_path / costs.FILE_NAME
    path.write_text(json.dumps({"version": costs.FILE_VERSION, "requests": {"2026-12": 295}, "accounts": {}}))
    assert ask(None, tmp_path).state == costs.LIMIT
    path.write_text(json.dumps({"version": costs.FILE_VERSION, "requests": {"2026-12": 294}, "accounts": {}}))
    assert ask(Plain(), tmp_path).month_requests == 300


@pytest.mark.parametrize("limit", ["-1", "much", "NaN", None])
def test_a_limit_that_is_no_amount_is_refused(tmp_path, limit):
    with pytest.raises(costs.CostsError, match="monthly limit"):
        ask(None, tmp_path, limit=limit)


@pytest.mark.parametrize("text", ["", "{", "[]", '{"version": 9}', '{"version": 2, "accounts": {}}',
                                  '{"version": 2, "requests": {}}', '{"version": 2, "requests": {"2026-12": -1}}',
                                  '{"version": 2, "requests": {"2026-12": "4"}}'])
def test_a_damaged_count_stops_the_asking_and_is_left_as_it_is(tmp_path, text):
    path = tmp_path / costs.FILE_NAME
    path.write_text(text)
    look = ask(None, tmp_path)
    assert (look.state, look.month_requests, look.requests) == (costs.DAMAGED, None, 0) and costs.FILE_NAME in look.words
    assert path.read_text() == text and kept(tmp_path) == look


def test_a_damaged_count_still_shows_the_last_answer(tmp_path):
    first = ask(stand_in()[0], tmp_path)
    path = tmp_path / costs.FILE_NAME
    path.write_text(json.dumps({**json.loads(path.read_text()), "requests": None}))
    assert (kept(tmp_path).state, kept(tmp_path).reading) == (costs.DAMAGED, first.reading)


def test_a_damaged_answer_is_asked_again_and_counted(tmp_path):
    ask(stand_in()[0], tmp_path)
    path = tmp_path / costs.FILE_NAME
    doc = json.loads(path.read_text())
    next(iter(doc["accounts"].values()))["last"]["answers"]["service"] = 1
    path.write_text(json.dumps(doc))
    assert kept(tmp_path).reading is None
    assert ask(stand_in(before=[[]])[0], tmp_path).month_requests == 2 * REQUESTS - 1


# ------------------------------------------------------------ when AWS refuses

class Pages:
    """Answers with page after page; no: AWS refuses from this request on."""

    def __init__(self, pages, no=99):
        self.pages, self.no, self.asked = pages, no, 0

    def get_cost_and_usage(self, **asked):
        self.asked += 1
        if self.asked >= self.no:
            raise aws_error("AccessDeniedException", "not authorized to perform: ce:GetCostAndUsage")
        return {"ResultsByTime": [], **({"NextPageToken": str(self.asked)} if self.asked < self.pages else {})}


def test_one_question_more_is_counted_in_the_same_month_and_stops_where_it_must(tmp_path):
    ask(stand_in()[0], tmp_path)
    before = kept(tmp_path)

    def one(client, at_most=3, **kw):
        return costs.ask_one(client, {}, folder=tmp_path, at_most=at_most, now=NOW, **kw)
    whole = one(Pages(2))
    assert (whole.state, len(whole.pages), whole.requests, whole.cost) == (costs.OK, 2, 2, D("0.02"))
    long = one(Pages(9))
    assert (long.state, long.pages, long.requests) == (costs.STOPPED, None, 3)
    used = REQUESTS + 5
    client = Pages(9)
    over = one(client, limit=D(used + 1) / 100)
    assert (over.state, over.pages, over.requests, client.asked) == (costs.LIMIT, None, 1, 1)
    assert one(client, limit=D(used + 1) / 100).requests == 0 and client.asked == 1       # at the limit nothing is sent
    no = one(Pages(1, no=1))
    assert (no.state, no.refused_by, no.pages, no.requests) == (costs.REFUSED, costs.PERMISSION, None, 1)
    after = kept(tmp_path)
    assert after.month_requests == used + 2 and (after.state, after.reading) == (before.state, before.reading)
    (tmp_path / costs.FILE_NAME).write_text("{", encoding="utf-8")
    assert one(client).state == costs.DAMAGED and client.asked == 1


def aws_error(code, message):
    return ClientError({"Error": {"Code": code, "Message": message}}, "GetCostAndUsage")


@pytest.mark.parametrize("code, message, state, words", [
    ("AccessDeniedException", "User not enabled for cost explorer access", costs.NOT_OPEN, "not opened in this account"),
    ("DataUnavailableException", "The requested data is unavailable.", costs.NOT_OPEN, "not opened in this account"),
    ("AccessDeniedException", "User is not authorized to perform: ce:GetCostAndUsage", costs.REFUSED, "ce:GetCostAndUsage"),
])
def test_not_opened_and_refused_are_states_of_their_own(tmp_path, code, message, state, words):
    look = ask(Plain(fail_at=1, error=aws_error(code, message)), tmp_path)
    assert (look.state, look.reading, look.requests) == (state, None, 1) and words in look.words
    assert kept(tmp_path).state == state
    assert ask(stand_in()[0], tmp_path).state == "ok" == kept(tmp_path).state      # put right: it may be tried the same day


@pytest.mark.parametrize("message, by, says, not_said", [
    ("User: x is not authorized to perform: ce:GetCostAndUsage on resource: * because no identity-based policy allows the "
     "ce:GetCostAndUsage action", costs.PERMISSION, "permission ce:GetCostAndUsage is missing", "organization"),
    ("User: x is not authorized to perform: ce:GetCostAndUsage on resource: * with an explicit deny in a service control policy",
     costs.ORGANIZATION, "main account", "permission"),
    ("Linked account does not have access", costs.ORGANIZATION, "main account", "permission"),
    ("Access denied", None, "does not say why", None)])
def test_a_refusal_says_who_refuses_only_when_aws_does(tmp_path, message, by, says, not_said):
    look = ask(Plain(fail_at=1, error=aws_error("AccessDeniedException", message)), tmp_path)
    assert (look.state, look.refused_by) == (costs.REFUSED, by) and says in look.words
    assert not_said is None or not_said not in look.words
    assert kept(tmp_path).refused_by == by and message not in (tmp_path / costs.FILE_NAME).read_text()
    assert ask(stand_in()[0], tmp_path).refused_by is None


def test_a_refusal_keeps_the_last_answer(tmp_path):
    first = ask(stand_in()[0], tmp_path)
    look = ask(Plain(fail_at=1, error=aws_error("AccessDeniedException", "no")), tmp_path, NOW + timedelta(days=1))
    assert (look.state, look.reading) == (costs.REFUSED, first.reading)


def test_other_trouble_comes_through(tmp_path):
    with pytest.raises(ClientError):
        ask(Plain(fail_at=1, error=aws_error("ExpiredTokenException", "expired")), tmp_path)
    assert kept(tmp_path).month_requests == 1


# ------------------------------------------------------------ the forecast

FORECAST = ({"Total": {"Amount": "41.5", "Unit": "USD"}, "ForecastResultsByTime": []},
            {"TimePeriod": {"Start": "2026-12-03", "End": "2027-01-01"}, "Metric": "UNBLENDED_COST", "Granularity": "MONTHLY"})


def test_the_forecast_is_off_unless_asked_for_and_counted_like_any_request(tmp_path):
    assert ask(stand_in()[0], tmp_path).reading.forecast is None
    look = ask(stand_in({name: [] for name in ANSWERS}, before=None, forecast=FORECAST)[0], tmp_path, forecast=True)
    assert look.reading.forecast == costs.Forecast(date(2026, 12, 3), date(2027, 1, 1), D("41.5"), "USD")
    assert (look.requests, look.month_requests) == (1, REQUESTS + 1)
    assert ask(None, tmp_path, forecast=True).requests == 0


class Ahead(Plain):
    def __init__(self, error):
        super().__init__()
        self.wrong = error

    def get_cost_forecast(self, **_):
        raise self.wrong


def test_too_little_history_is_no_forecast_and_a_refused_one_keeps_the_reading(tmp_path):
    look = ask(Ahead(aws_error("DataUnavailableException", "too little")), tmp_path, forecast=True)
    assert look.state == "ok" and look.reading.forecast.amount is None
    other = ask(Ahead(aws_error("AccessDeniedException", "no")), tmp_path, account="444455556666", forecast=True)
    assert other.state == costs.REFUSED and "ce:GetCostForecast" in other.words and other.reading


def test_the_month_so_far_is_in_utc():
    late = datetime(2026, 11, 30, 23, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert costs.this_month(late) == (date(2026, 12, 1), date(2026, 12, 2))
    with pytest.raises(costs.CostsError):
        costs.questions(END, END)


# ------------------------------------------------------------ idle things

def idle(what, cost=None, since=None, **kw):
    return costs.IdleThing("EC2", what, "us-east-1", "not attached to a server", None if cost is None else D(cost), since, **kw)


def test_idle_things_are_added_up_and_ordered():
    new, old = idle("disk c", "8", date(2026, 12, 1)), idle("disk d", "8", date(2026, 10, 1))
    unknown, dear = idle("disk a"), idle("disk b", "20.5", owner="pat", project="crm")
    out = costs.idle_sum([unknown, new, old, dear])
    assert out == costs.IdleSum((dear, old, new, unknown), D("36.5"), 1, "USD")


def test_idle_sums_never_show_unknown_as_zero():
    assert costs.idle_sum([]).month_cost == 0
    assert costs.idle_sum([idle("disk a")]).month_cost is None
    with pytest.raises(costs.CostsError, match="more than one currency"):
        costs.idle_sum([idle("disk a", "1"), idle("disk b", "1", currency="EUR")])


def test_an_idle_thing_goes_to_json_and_back():
    thing = idle("disk a", "8.10", date(2026, 12, 1), owner="pat")
    assert costs.IdleThing.from_dict(json.loads(json.dumps(thing.to_dict()))) == thing
    assert costs.IdleThing.from_dict(idle("disk a").to_dict()) == idle("disk a")


@pytest.mark.parametrize("change", [{"why": " "}, {"month_cost": "-1"}, {"month_cost": "some"}, {"since": "soon"}, {"size": 1}])
def test_a_bad_idle_thing_is_refused(change):
    with pytest.raises(costs.CostsError):
        costs.IdleThing.from_dict({**idle("disk a", "1").to_dict(), **change})


# ------------------------------------------------------------ last month too, two tags at once, one account, once more

class Counting:
    """Answers every question with one settled, empty day, and keeps what was asked."""

    def __init__(self):
        self.asked = []

    def get_cost_and_usage(self, **kw):
        self.asked.append(kw)
        return {"ResultsByTime": [result(kw["TimePeriod"]["Start"], [])]}

    def get_cost_forecast(self, **kw):
        self.asked.append(kw)
        return {"Total": {"Amount": "1", "Unit": "USD"}}


WIDE = {"tags": ("Project", "Owner"), "usage": False, "pair": ("Project", "Owner"), "before_tag": "Project",
        "last_month": True, "only_account": True, "forecast": True}


def test_a_wide_reading_asks_for_last_month_in_the_same_questions(tmp_path):
    client = Counting()
    look = ask(client, tmp_path, **WIDE)
    assert look.requests == 7 and look.reading.start == date(2026, 11, 1)
    assert set(look.reading.answers) == {"service", "tag:Project", "tag:Owner", "pair"} and set(look.reading.before_by) == {"Project"}
    mine = {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [ACCOUNT]}}
    assert all(mine in q["Filter"].get("And", [q["Filter"]]) for q in client.asked)
    assert look.reading.forecast and costs.group(look.reading).total is not None      # adds up without the usage question
    assert kept(tmp_path).reading.start == date(2026, 11, 1)


def test_again_asks_this_month_once_more_but_not_the_months_before(tmp_path):
    client = Counting()
    ask(client, tmp_path, **WIDE)
    assert ask(client, tmp_path, **WIDE).requests == 0
    assert ask(client, tmp_path, again=True, **WIDE).requests == 5
    assert ask(client, tmp_path, again=True, limit="0.16", **WIDE).state == costs.LIMIT
