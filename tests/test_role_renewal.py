"""The role's keys are renewed with the own sign-in as it is now.

A made-up AWS credentials file in a temp folder is rewritten while the session lives, as a machine sign-in that is
renewed every hour does. Real boto3 and botocore, but every request is answered before it is sent: no network, no AWS.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from botocore.awsrequest import AWSResponse
from tidewater_toolkit.aws import AwsAccess, RoleSwitchFailed, aws_trouble, sign_in_trouble, trouble_words
from tidewater_toolkit.testing import ACCOUNT

ROLE = f"arn:aws:iam::{ACCOUNT}:role/tool"


class Raw:
    def __init__(self, text):
        self.text = text

    def stream(self, *_a, **_kw):
        yield self.text.encode()


class Sts:
    """Answers AssumeRole, noting the key each request was signed with. The role's keys have five minutes left, inside
    botocore's must-renew window, so each time they are asked for is a renewal."""

    def __init__(self):
        self.signed_with, self.run_out = [], set()

    def answer(self, request, **_kw):
        auth = request.headers["Authorization"]
        key = re.search(r"Credential=(\w+)/", auth.decode() if isinstance(auth, bytes) else auth).group(1)
        self.signed_with.append(key)
        if key in self.run_out:
            return AWSResponse(request.url, 403, {}, Raw(
                "<ErrorResponse><Error><Code>ExpiredToken</Code><Message>made up</Message></Error></ErrorResponse>"))
        end = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        n = len(self.signed_with)
        return AWSResponse(request.url, 200, {}, Raw(
            f"<AssumeRoleResponse><AssumeRoleResult><Credentials><AccessKeyId>role{n}</AccessKeyId>"
            f"<SecretAccessKey>made-up</SecretAccessKey><SessionToken>made-up</SessionToken><Expiration>{end}</Expiration>"
            "</Credentials></AssumeRoleResult></AssumeRoleResponse>"))


@pytest.fixture
def sts():
    return Sts()


@pytest.fixture
def sign_in(tmp_path, monkeypatch):
    """Writes the machine's sign-in: sign_in(key) renews it, sign_in(None) takes the profile away."""
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")

    def write(key, config=""):
        text = f"[machine]\naws_access_key_id = {key}\naws_secret_access_key = made-up\n" if key else ""
        (tmp_path / "credentials").write_text(text)
        (tmp_path / "config").write_text(config)
    write("OWNKEY1")
    return write


def access(sts):
    aws = AwsAccess(profile="machine", role_arn=ROLE, allow={})
    new = aws._new_session

    def hooked(**kwargs):
        session = new(**kwargs)
        session.events.register("before-send.sts", sts.answer)
        return session
    aws._new_session = hooked
    return aws


def test_a_renewal_signs_with_the_sign_in_on_disk_now(sts, sign_in):
    creds = access(sts).session().get_credentials()
    assert sts.signed_with == ["OWNKEY1"]
    sign_in("OWNKEY2")
    sts.run_out.add("OWNKEY1")
    assert creds.get_frozen_credentials().access_key == "role2"
    sign_in("OWNKEY3")
    sts.run_out.add("OWNKEY2")
    assert creds.get_frozen_credentials().access_key == "role3"
    assert sts.signed_with == ["OWNKEY1", "OWNKEY2", "OWNKEY3"]


def test_a_sign_in_that_ran_out_is_said_plainly_and_mends_without_a_restart(sts, sign_in):
    creds = access(sts).session().get_credentials()
    sts.run_out.add("OWNKEY1")
    for _ in range(2):
        with pytest.raises(RoleSwitchFailed, match="role tool: The AWS sign-in has run out") as e:
            creds.get_frozen_credentials()
        assert e.value.cause_code == "ExpiredToken" and ACCOUNT not in str(e.value) and "OWNKEY" not in str(e.value)
    sign_in("OWNKEY2")
    assert creds.get_frozen_credentials().access_key.startswith("role") and sts.signed_with[-1] == "OWNKEY2"


def test_a_profile_taken_away_while_running(sts, sign_in):
    creds = access(sts).session().get_credentials()
    sign_in(None)
    with pytest.raises(RoleSwitchFailed, match="That AWS profile is not in the AWS config") as e:
        creds.get_frozen_credentials()
    assert sign_in_trouble(e.value) == str(e.value)


def test_a_profile_with_an_mfa_code_is_not_asked_again(sts, sign_in):
    sign_in("OWNKEY1", "[profile machine]\nregion = us-east-1\nmfa_serial = made-up\n")
    aws = access(sts)
    made, own_session = [], aws.own_session
    aws.own_session = lambda: made.append(1) or own_session()
    creds = aws.session().get_credentials()
    creds.get_frozen_credentials()
    assert len(sts.signed_with) == 2 and len(made) == 1


@pytest.mark.parametrize("name", ["RefreshWithMFAUnsupportedError", "CredentialRetrievalError", "InvalidGrantException"])
def test_a_sign_in_that_cannot_renew_itself_reads_as_run_out(name):
    failed = RoleSwitchFailed(ROLE, type(name, (Exception,), {})())
    assert "The AWS sign-in has run out" in str(failed) and name not in str(failed)


def test_a_failed_switch_kept_as_a_code_in_a_plans_results():
    words = trouble_words("RoleSwitchFailed")
    assert "could not switch to the tool's role" in words and "sign in again" in words
    coded = Exception()
    coded.response = {"Error": {"Code": "RoleSwitchFailed"}}
    assert aws_trouble(coded) == words
