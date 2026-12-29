import json

import pytest
from tidewater_toolkit import plan as kit
from tidewater_toolkit.plan import ACCOUNT_PLACEHOLDER, Call, PlanError

BODY = {"kind": "demo/plan", "version": 1, "account_id": ACCOUNT_PLACEHOLDER,
        "calls": [{"service": "s3", "operation": "PutBucketPolicy", "purpose": "p",
                   "parameters": {"Bucket": f"b-{ACCOUNT_PLACEHOLDER}", "Policy": json.dumps({"a": 1})}}]}


def test_checksum_is_canonical():
    reordered = json.loads(json.dumps(BODY))
    reordered = {k: reordered[k] for k in reversed(list(reordered))}
    assert kit.checksum(BODY) == kit.checksum(reordered)
    assert kit.checksum(BODY).startswith("sha256:")
    assert kit.seal(BODY)["checksum"] == kit.checksum(BODY)


def test_file_round_trip_and_edit_refused(tmp_path):
    path = kit.write_file(tmp_path / "p.json", kit.seal(BODY))
    d = kit.read_file(path)
    kit.check_header(d, "demo/plan", 1, "Demo")
    kit.check_checksum(d, kit.checksum({k: v for k, v in d.items() if k != "checksum"}))
    d["calls"][0]["parameters"]["Bucket"] = "other"
    with pytest.raises(PlanError, match="changed after it was made"):
        kit.check_checksum(d, kit.checksum({k: v for k, v in d.items() if k != "checksum"}))


def test_header_and_read_errors(tmp_path):
    with pytest.raises(PlanError, match="not a Demo plan"):
        kit.check_header({"kind": "x"}, "demo/plan", 1, "Demo")
    with pytest.raises(PlanError, match="version 2"):
        kit.check_header({"kind": "demo/plan", "version": 2}, "demo/plan", 1, "Demo")
    with pytest.raises(PlanError, match="not found"):
        kit.read_file(tmp_path / "missing.json")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(PlanError, match="not JSON"):
        kit.read_file(tmp_path / "bad.json")


def test_fill_account():
    filled = kit.fill_account(BODY, ACCOUNT_PLACEHOLDER, "111122223333")
    assert filled["calls"][0]["parameters"]["Bucket"] == "b-111122223333"
    assert kit.fill_account(BODY, "111122223333", "111122223333") is None
    with pytest.raises(PlanError, match="different AWS account"):
        kit.fill_account(BODY, "444455556666", "111122223333")
    with pytest.raises(PlanError, match="12 digits"):
        kit.fill_account(BODY, ACCOUNT_PLACEHOLDER, "1234")


def test_call_shows_policies_as_json_and_reads_back():
    call = Call.from_dict(BODY["calls"][0])
    assert call.shown()["parameters"]["Policy"] == {"a": 1}
    assert call.to_dict() == BODY["calls"][0]
    with pytest.raises(PlanError, match="malformed"):
        Call.from_dict({"operation": "X"})
    with pytest.raises(PlanError, match="malformed"):  # the kit's Call needs its service named
        Call.from_dict({"operation": "X", "parameters": {}})


def test_a_tool_call_may_default_its_service():
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class S3Call(Call):
        service: str = "s3"

    assert S3Call.from_dict({"operation": "X", "parameters": {}}).service == "s3"
    assert S3Call("X", {}, "why").to_dict()["service"] == "s3"


def test_canonical_text_and_account_format():
    from tidewater_toolkit.testing import ACCOUNT

    assert kit.canonical({"z": 2, "a": "é"}) == r'{"a":"\u00e9","z":2}'
    kit.check_account_id(ACCOUNT)
    with pytest.raises(PlanError):
        kit.check_account_id("x" * 12)
