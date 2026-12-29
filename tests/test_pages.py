"""Pages as data, and the shapes of status lines, needs items and agent rows."""

import pytest
from tidewater_toolkit import pages as P
from tidewater_toolkit import serve


def test_four_kinds():
    s = P.summary("Things", "All fine.", [P.card("Things", 3), P.card("Bad", 0, tone="ok")])
    assert (s["kind"], s["contract"], s["cards"][0]) == ("summary", "v1", {"label": "Things", "value": 3})
    act = P.action("fix", "Fix it", plan={"action": "fix"})
    page = P.list_page("Things", [P.row("a", "A", "Fine", "ok", open="/v1/pages/things/a", action=act)])
    assert page["rows"][0]["action"]["ask_first"] is True and page["empty"] == "Nothing yet."
    d = P.detail("A", [P.fact("Region", "us-east-1", details="x")], tone="attention",
                 actions=[P.action("del", "Delete", plan={"a": 1}, confirm_name="A")])
    assert d["actions"][0]["confirm_name"] == "A" and d["history"] == []
    f = P.form("New", [P.field("env", "Environment", "choice", choices=["dev", {"value": "qa", "label": "QA"}])],
               submit_label="Show the plan", plan={"type": "thing"})
    assert f["fields"][0]["choices"] == [{"value": "dev", "label": "dev"}, {"value": "qa", "label": "QA"}]
    assert f["submit"] == {"label": "Show the plan", "plan": {"type": "thing"}}


def files_page(**kw):
    up = {"part_bytes": serve.MAX_PIECE, "max_bytes": serve.MAX_PIECE * 10_000}
    parts = {"bucket": "demo-files", "region": "us-east-1", "prefix": "", "details": "s3://demo-files/", "line": "1 file",
             "sign_in": P.sign_in("signed-in", "Signed in to AWS as pat."), "upload": P.upload(True, "Pick files.", **up),
             "download": P.download(60), "commands": [P.fact("List", "aws s3 ls")],
             "drive": {"label": "Open as a drive", "line": "Not yet."}, "note": "n", "not_yet": "y"}
    return P.files("Files in demo-files", [P.row("a/", "a", "Folder", "idle", open="/v1/pages/x"),
                                           P.row("b.csv", "b.csv", "2 KB", "ok", file=True)], **{**parts, **kw})


def test_a_files_page():
    page = files_page()
    assert set(page) == {"contract", "kind", "title", "bucket", "region", "prefix", "details", "sign_in", "line", "rows",
                         "empty", "upload", "download", "commands", "drive", "note", "not_yet"}
    assert page["kind"] == "files" and page["prefix"] == ""
    assert "file" not in page["rows"][0] and page["rows"][1]["file"] is True
    assert set(page["upload"]) == {"on", "label", "line", "start", "part", "finish", "stop", "part_bytes", "max_bytes",
                                   "sum_header"}
    assert page["upload"]["part"] == serve.PIECE_PATH and page["download"]["address"] == "/v1/files/download"
    assert page["commands"]["label"] == "Use commands instead" and files_page(example=True)["example"] is True


def test_a_files_page_refuses_what_a_console_cannot_use():
    needed = P.sign_in("needed", "Sign in first.", label="Sign in to AWS")
    assert files_page(sign_in=needed, upload=P.upload(False, "x", part_bytes=1, max_bytes=1))["upload"]["on"] is False
    with pytest.raises(ValueError, match="until the person has signed in"):
        files_page(sign_in=needed)
    with pytest.raises(ValueError, match="label"):
        P.sign_in("needed", "x")
    with pytest.raises(ValueError, match="state"):
        P.sign_in("maybe", "x")
    with pytest.raises(ValueError, match="largest piece"):
        P.upload(True, "x", part_bytes=serve.MAX_PIECE + 1, max_bytes=1)
    with pytest.raises(ValueError, match="/v1/files/"):
        P.download(60, address="https://example.com/x")


def test_refusals():
    with pytest.raises(ValueError):
        P.row("a", "A", "x", "purple")
    with pytest.raises(ValueError):
        P.field("a", "A", "colour")
    with pytest.raises(ValueError):
        P.action("a", "A")
    with pytest.raises(ValueError):
        P.action("a", "A", plan={}, form="/v1/forms/x")
    with pytest.raises(ValueError):
        P.status_line("ok", "x", [{}] * 5)
    with pytest.raises(ValueError):
        P.need("n", "t", "w", choices=[P.choice("a", "A", "x")])
    with pytest.raises(ValueError):
        P.need("n", "t", "w")
    for bad in ({"button": "x" * 41}, {"button": " "}, {"tone": "ok"}):
        with pytest.raises(ValueError):
            P.need("n", "t", "w", action={"label": "Look"}, **bad)


def test_needs_item_marks_the_first_choice_suggested():
    n = P.need("n1", "Title", "Why", choices=[P.choice("a", "A", "does a"), P.choice("b", "B", "does b")],
               undo="Nothing changes yet.")
    assert [c["suggested"] for c in n["choices"]] == [True, False]
    assert n["own_words"] is False and n["snooze"] is True and "button" not in n and "tone" not in n
    n = P.need("n1", "Title", "Why", action={"label": "Look"}, button="Start the server", tone="broken")
    assert (n["button"], n["tone"]) == ("Start the server", "broken")
    row = P.agent("k", "Check", "idle", last_run=None, next_run="2026-12-16T02:30:00Z")
    assert row["tone"] == "idle" and row["last_run"] is None


def test_a_field_can_suggest_its_value_from_the_others():
    f = P.form("New", [P.field("env", "Environment"), P.field("name", "Name", suggest="{env}-reports")],
               submit_label="Go", plan={"type": "t"})
    assert f["fields"][1]["suggest"] == "{env}-reports" and "suggest" not in f["fields"][0]
    for bad in ("{nope}-x", "{name}-x"):
        with pytest.raises(ValueError, match="suggest names"):
            P.form("New", [P.field("env", "E"), P.field("name", "N", suggest=bad)], submit_label="Go", plan={})


def test_a_summary_can_carry_charts_checks_and_activity():
    cards = [P.card("Encrypted", 11, of=12, context="+1 this week", series=[10, 11])]
    ch = P.chart("size", "Size", [{"label": "Standard", "points": [["2026-12-01", 1.5], ["2026-12-02", None]]}],
                 unit="GB", kind="bar", window="Daily, last 30 days")
    checks = [P.check("Versioning", "ok", "All on"), P.check("Encryption", "broken", "One off")]
    act = [P.event("2026-12-01T00:00:00Z", "older"), P.event("2026-12-02T00:00:00Z", "newer", tone="ok")]
    s = P.summary("S3", "line", cards, charts=[ch], checks=checks, activity=act)
    assert s["cards"][0]["of"] == 12 and s["charts"][0]["kind"] == "bar"
    assert [c["label"] for c in s["checks"]] == ["Encryption", "Versioning"]
    assert [a["what"] for a in s["activity"]] == ["newer", "older"]
    assert "example" not in s and P.summary("S3", "l", [], example=True)["example"] is True
    with pytest.raises(ValueError):
        P.chart("k", "t", [], kind="pie")
