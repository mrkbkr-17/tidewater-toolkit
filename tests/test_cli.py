import argparse
import io
import json

import pytest
from tidewater_toolkit import cli
from tidewater_toolkit.plan import Call


def args(*argv):
    p = argparse.ArgumentParser(parents=[cli.common_arguments("DEMO_SETTINGS")])
    return p.parse_args(list(argv))


def test_common_arguments():
    a = args("--json", "--settings", "s.toml", "--profile", "me")
    assert (a.json, a.settings, a.profile) == (True, "s.toml", "me")


def test_emit_json_or_text():
    out = io.StringIO()
    assert cli.emit(args("--json"), out, {"status": "planned"}, "text") == cli.EXIT_OK
    assert json.loads(out.getvalue()) == {"status": "planned"}
    out = io.StringIO()
    cli.emit(args(), out, {}, "for people\n\n")
    assert out.getvalue() == "for people\n"


def test_fail_json_and_text():
    out, err = io.StringIO(), io.StringIO()
    assert cli.fail(args("--json"), out, err, "refused", "no", {"name": "taken"}) == cli.EXIT_FAILED
    assert json.loads(out.getvalue()) == {"status": "error", "error": "refused", "message": "no",
                                          "problems": {"name": "taken"}}
    out, err = io.StringIO(), io.StringIO()
    cli.fail(args(), out, err, "aws", "no sign-in")
    assert err.getvalue() == "Error (aws): no sign-in\n" and out.getvalue() == ""
    cli.fail(args(), out, err, "refused", "x", {"a": "b"})
    assert "Refused:\n  a: b\n" in err.getvalue()


def test_exit_codes():
    assert [cli.apply_exit(s) for s in ("done", "differs", "refused", "failed")] == [0, 3, 1, 1]


def test_refused_lists_problems():
    e = cli.Refused({"a": "bad", "b": "worse"})
    assert e.problems == {"a": "bad", "b": "worse"} and str(e) == "a: bad; b: worse"


def test_account_plain_message():
    class NoSignIn:
        def account_id(self):
            raise RuntimeError("secret details")

    with pytest.raises(cli.NoAws) as e:
        cli.account(NoSignIn(), "or use --offline")
    assert "RuntimeError" in str(e.value) and "secret details" not in str(e.value)
    assert str(e.value).endswith("Sign in, or use --offline.")


def test_typed_name():
    err = io.StringIO()
    assert cli.ask_typed_name("b1", "bucket", err, io.StringIO("b1\n")) == "b1"
    assert "Type the bucket name to delete it (b1)" in err.getvalue()
    assert cli.ask_typed_name("b1", "bucket", err, io.StringIO("")) == ""


def test_texts():
    assert cli.calls_text([Call("CreateBucket", {}, "make it", "s3")]) == ["  1. CreateBucket: make it"]

    class R:
        status, message = "differs", "read back"
        calls = [{"operation": "A", "ok": True}, {"operation": "B", "ok": True, "skipped": True},
                 {"operation": "C", "ok": False, "error": "AccessDenied"}]
        differences = [{"setting": "tags"}]

    assert cli.result_text(R()).splitlines() == ["Result: differs. read back", "  A: ok", "  B: skipped",
                                                 "  C: failed (AccessDenied)", "  differs: tags"]


def test_account_expired_sign_in_in_plain_words():
    from botocore.exceptions import TokenRetrievalError

    class Expired:
        def account_id(self):
            raise TokenRetrievalError(provider="sso", error_msg="secret details")

    with pytest.raises(cli.NoAws) as e:
        cli.account(Expired(), "or use --offline")
    text = str(e.value)
    assert "The AWS sign-in has run out" in text and "aws sso login" in text and "secret details" not in text
    assert text.endswith("(or use --offline.)")
