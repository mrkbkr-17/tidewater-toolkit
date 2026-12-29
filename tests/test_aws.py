import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from tidewater_toolkit.apply import run_calls
from tidewater_toolkit.aws import AwsAccess, CallRefused, RoleSwitchFailed, sign_in_trouble
from tidewater_toolkit.plan import Call
from tidewater_toolkit.s3compat import LOCALSTACK, EndpointAccess
from tidewater_toolkit.testing import ACCOUNT, FakeAws

ALLOW = {"s3": ["GetBucketTagging", "ListObjectVersions"]}


def test_allowed_call_goes_through_and_others_are_refused_before_sending():
    aws = FakeAws(allow=ALLOW)
    s3 = aws.client("s3", "us-east-1")
    aws.stubber("s3").add_response("get_bucket_tagging", {"TagSet": []}, {"Bucket": "b"})
    assert s3.get_bucket_tagging(Bucket="b") == {"TagSet": []}
    with pytest.raises(CallRefused, match="s3 delete_object"):
        s3.delete_object(Bucket="b", Key="k")  # nothing stubbed: had it been sent, the stubber would fail
    with pytest.raises(CallRefused):
        s3.get_paginator("list_objects_v2")
    assert s3.get_paginator("list_object_versions") is not None
    assert s3.meta.region_name == "us-east-1"
    aws.stubber("s3").assert_no_pending_responses()


def test_a_service_not_listed_allows_nothing():
    with pytest.raises(CallRefused):
        FakeAws(allow=ALLOW).client("ec2", "us-east-1").describe_instances()


def test_a_refused_call_stops_a_plan_like_an_aws_error():
    aws = FakeAws(allow=ALLOW)
    run = run_calls([Call("DeleteBucket", {"Bucket": "b"}, "why", "s3")], lambda c: aws.client(c.service, "us-east-1"))
    assert run.code == "CallRefused"


class Session:
    made = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        Session.made.append(kwargs)

    def client(self, service, region_name=None):
        return Fake(service, region_name, self.kwargs)


class Fake:
    def __init__(self, service, region, kwargs):
        self.service, self.region, self.kwargs = service, region, kwargs

    def assume_role(self, RoleArn, RoleSessionName):
        assert RoleArn.endswith(":role/tool") and RoleSessionName == "demo"
        return {"Credentials": {"AccessKeyId": "id", "SecretAccessKey": "secret", "SessionToken": "token",
                                "Expiration": datetime.now(timezone.utc) + timedelta(hours=1)}}

    def get_caller_identity(self):
        return {"Account": ACCOUNT}

    def get_bucket_tagging(self, **params):
        return {"made_with": self.kwargs}


def test_own_sign_in_then_the_tools_narrow_role():
    Session.made = []
    aws = AwsAccess(profile="me", role_arn=f"arn:aws:iam::{ACCOUNT}:role/tool", allow=ALLOW,
                    session_name="demo", session_factory=Session)
    assert aws.account_id() == ACCOUNT
    assert Session.made[0] == {"profile_name": "me"}
    assert Session.made[1]["aws_session_token"] == "token"
    s3 = aws.client("s3", "eu-west-1")
    assert s3 is aws.client("s3", "eu-west-1")
    assert s3.get_bucket_tagging(Bucket="b")["made_with"]["aws_access_key_id"] == "id"
    with pytest.raises(CallRefused):
        s3.delete_bucket(Bucket="b")


def test_role_arn_must_be_a_role():
    with pytest.raises(ValueError, match="IAM role ARN"):
        AwsAccess(role_arn="arn:aws:iam::111122223333:user/me")


def test_session_and_guarded_client():
    from tidewater_toolkit.aws import GuardedClient, allow_list

    assert allow_list(ALLOW) == {"s3": frozenset({"get_bucket_tagging", "list_object_versions"})}
    aws = AwsAccess(allow=ALLOW, session_factory=Session)
    assert aws.session() is aws.session()
    assert isinstance(aws.client("s3", "us-east-1"), GuardedClient)


class OneAtATime:
    """A session as boto3's: two threads that make something from it at once is a fault, noted in clashes."""

    def __init__(self, **kwargs):
        self.busy, self.clashes, self.made = threading.Lock(), [], []

    def client(self, service, region_name=None, **_kwargs):
        if not self.busy.acquire(blocking=False):
            self.clashes.append(service)
            return self
        try:
            time.sleep(0.005)       # long enough for another thread to come in
            self.made.append((service, region_name))
            return self
        finally:
            self.busy.release()

    def get_caller_identity(self):
        return {"Account": ACCOUNT}


@pytest.mark.parametrize("kind", ["an access", "one whose own __init__ makes no lock", "other storage"])
def test_threads_make_one_session_and_one_client_at_a_time(kind):
    made = []

    def session(**kwargs):
        time.sleep(0.005)
        made.append(OneAtATime())
        return made[-1]

    if kind == "other storage":
        aws = EndpointAccess(LOCALSTACK, session_factory=session)
    else:
        aws = AwsAccess(allow=ALLOW, session_factory=session)
        if kind != "an access":
            del aws._making
    regions = ["us-east-1", "eu-west-1", "eu-west-2"] * 4
    with ThreadPoolExecutor(12) as threads:
        clients = list(threads.map(lambda region: aws.client("s3", region), regions))
        if kind != "other storage":
            assert set(threads.map(lambda _: aws.account_id(), range(12))) == {ACCOUNT}
    assert len(made) == 1 and made[0].clashes == []
    assert len({id(c) for c in clients}) == 3 and sorted(r for s, r in made[0].made if s == "s3") == sorted(set(regions))


def test_fake_account_without_a_sign_in():
    assert FakeAws().account_id() == ACCOUNT
    with pytest.raises(RuntimeError):
        FakeAws(account=None).account_id()


class Own:
    """The person's own session: an STS client whose role keys last as long as asked."""

    def __init__(self, lifetimes, fail=None):
        self.lifetimes, self.fail, self.calls = list(lifetimes), fail, 0

    def client(self, service, region_name=None):
        assert service == "sts"
        return self

    def assume_role(self, RoleArn, RoleSessionName):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        minutes = self.lifetimes.pop(0)
        return {"Credentials": {"AccessKeyId": f"id{self.calls}", "SecretAccessKey": f"secret{self.calls}",
                                "SessionToken": f"token{self.calls}",
                                "Expiration": datetime.now(timezone.utc) + timedelta(minutes=minutes)}}


def role_session(own):
    aws = AwsAccess(role_arn=f"arn:aws:iam::{ACCOUNT}:role/tool", allow=ALLOW)
    aws._new_session = lambda **kwargs: own  # only the person's own session is a stand-in
    return aws.session()


def test_role_keys_renew_before_they_run_out():
    # The first keys have five minutes left (inside botocore's ten-minute must-renew window), the
    # next last an hour: asking for the keys switches again once, then keeps the fresh ones.
    own = Own([5, 60])
    session = role_session(own)
    creds = session.get_credentials()
    assert own.calls == 1
    assert creds.get_frozen_credentials().access_key == "id2" and own.calls == 2
    assert creds.get_frozen_credentials().token == "token2" and own.calls == 2


def test_clients_made_before_the_renewal_use_the_new_keys():
    own = Own([5, 60])
    session = role_session(own)
    s3 = session.client("s3", region_name="us-east-1")
    assert s3._request_signer._credentials.get_frozen_credentials().access_key == "id2"


def test_keys_with_time_left_are_not_renewed():
    own = Own([60])
    creds = role_session(own).get_credentials()
    assert creds.get_frozen_credentials().access_key == "id1" and own.calls == 1


def test_a_failed_switch_says_so_plainly():
    from botocore.exceptions import ClientError

    expired = ClientError({"Error": {"Code": "ExpiredToken", "Message": "details 111122223333"}}, "AssumeRole")
    with pytest.raises(RoleSwitchFailed) as e:
        role_session(Own([], fail=expired)).get_credentials()
    text = str(e.value)
    assert text.startswith("Could not switch to the tool's role tool: The AWS sign-in has run out.")
    assert ACCOUNT not in text and "111122223333" not in text
    assert e.value.response["Error"]["Code"] == "RoleSwitchFailed" and e.value.cause_code == "ExpiredToken"
    denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "AssumeRole")
    with pytest.raises(RoleSwitchFailed, match="AWS said AccessDenied"):
        role_session(Own([], fail=denied)).get_credentials()


def test_sign_in_trouble_in_plain_words():
    from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError, TokenRetrievalError

    assert "No AWS sign-in" in sign_in_trouble(NoCredentialsError())
    assert "run out" in sign_in_trouble(TokenRetrievalError(provider="sso", error_msg="x"))
    assert "network" in sign_in_trouble(EndpointConnectionError(endpoint_url="https://sts.amazonaws.com"))
    assert "run out" in sign_in_trouble(ClientError({"Error": {"Code": "ExpiredTokenException"}}, "GetCallerIdentity"))
    assert sign_in_trouble(ClientError({"Error": {"Code": "NoSuchBucket"}}, "GetBucketTagging")) is None
    assert sign_in_trouble(ValueError("bug")) is None


@pytest.mark.parametrize("code,words", [
    ("ExpiredToken", "has run out"), ("UnauthorizedSSOTokenError", "has run out"),
    ("AccessDenied", "missing a permission"), ("UnauthorizedOperation", "missing a permission"),
    ("ReadTimeoutError", "did not answer in time"), ("Throttling", "busy"),
    ("EndpointConnectionError", "Could not reach AWS")])
def test_aws_trouble_in_plain_words(code, words):
    from tidewater_toolkit.aws import aws_trouble, trouble_words
    err = type(code, (Exception,), {})()
    assert words in aws_trouble(err)
    coded = Exception()
    coded.response = {"Error": {"Code": code}}
    assert words in aws_trouble(coded)
    assert words in trouble_words(code)
    assert aws_trouble(ValueError("x")) is None
    wrapped = RuntimeError("outer")
    wrapped.__cause__ = coded
    assert words in aws_trouble(wrapped)


def test_one_kind_of_trouble_has_one_sentence():
    from tidewater_toolkit import aws
    for code in ("ExpiredToken", "RequestExpired", "RequestInTheFuture", "ReadTimeoutError", "ConnectTimeoutError", "EndpointConnectionError"):
        e = type(code, (Exception,), {})()
        assert aws.sign_in_trouble(e) == aws.aws_trouble(e) == aws.trouble_words(code)


def test_a_page_never_shows_a_command():
    from tidewater_toolkit import aws
    for words in {*aws._SIGN_IN.values(), *aws.TROUBLE.values()}:
        shown = aws.for_page(words)
        assert "aws sso" not in shown and "--profile" not in shown and "NAME" not in shown
        assert shown == words or "dmin has to sign in to AWS" in shown
    assert aws.for_page(None) is None
