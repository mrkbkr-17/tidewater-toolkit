"""Secrets in any text (hide.mask_text): the shapes a log or an answer of AWS can hold, and the time it takes.
Every secret here is made up. tests/test_plan_changes.py has the tests of plans."""

import time

import pytest

from tidewater_toolkit.hide import HIDDEN, mask_text

SECRET = "Zz9" + "k" * 34 + "41x"
SIGN_IN = "v1." + "QUJD" * 30
CODE = "K7QM-" + "4TXD"
SLACK = "https://hooks.slack.com/services/"
SHAPES = {
    "a private key": "-----BEGIN RSA PRIVATE " + f"KEY-----\n{SECRET}\n-----END RSA PRIVATE " + "KEY-----",
    "a private key with no end": "-----BEGIN PRIVATE " + f"KEY-----\n{SECRET}",
    "clientSecret in JSON": f'{{"clientSecret": "{SECRET}"}}',
    "clientSecret with an equals sign": f"clientSecret={SECRET}",
    "clientSecret close to its colon": f"clientSecret:{SECRET}",
    "a name before PASSWORD": f"DB_PASSWORD={SECRET}",
    "a name before PASS": f"DB_PASS={SECRET}",
    "AWS's settings file": f"aws_secret_access_key = {SECRET}",
    "AWS's settings file, the token": f"aws_session_token = {SECRET}",
    "a password without quotes": f"password: {SECRET}",
    "a password without a space": f"password:{SECRET}",
    "AWS's XML, the token": f"<SessionToken>{SECRET}</SessionToken>",
    "AWS's XML, a numbered token": f"<Token-0>{SECRET}</Token-0>",
    "AWS's XML, the key": f"<SecretAccessKey>{SECRET}</SecretAccessKey>",
    "AWS's XML, the signature": f"<SignatureProvided>{SECRET}</SignatureProvided>",
    "the request AWS signed": f"host:s3\nx-amz-security-token:{SECRET}\n\nhost;x-amz-date",
    "the header with a person's AWS sign-in": f"X-Tidewater-Aws-Sign-In: {SIGN_IN}",
    "that header in a list": f"(b'x-tidewater-aws-sign-in', b'{SIGN_IN}')",
    "the note that reads need no one": "v1-needs." + "a" * 40 + f".{SECRET}",
    "a Slack address": f"{SLACK}T00/B00/{SECRET}",
    "a setup code": f"Type this setup code: {CODE}",
    "a setup code in a sentence": f"The setup code is now {CODE}.",
    "a code without its kind": f"code {CODE}",
    "a setup code in a link": f"http://localhost:8080/start#{CODE}",
    "a setup code as typed": "setup_code=" + CODE.replace("-", "").lower(),
}


@pytest.mark.parametrize("text", SHAPES.values(), ids=SHAPES.keys())
def test_a_secret_of_every_shape_is_hidden(text):
    shown = mask_text(f"before {text}\nafter")
    assert HIDDEN in shown and shown.startswith("before ")
    for secret in (SECRET, SIGN_IN, CODE, CODE.replace("-", "").lower()):
        assert secret not in shown
    assert mask_text(shown) == shown    # hiding twice changes nothing


@pytest.mark.parametrize("text", [
    "See <Token> in the guide", "<NextToken>abc</NextToken>", "The console token file is missing.", "error code: AccessDenied",
    "status code 200, FULL-TEXT search", "a READ-ONLY code", "the version v1.2.3 of app-v1.27.4", "arn:aws:secretsmanager:eu-west-1:x:secret:name",
    "https://hooks.slack.com/", "3 pass=2", "Type the setup code: it is on the terminal"])
def test_ordinary_text_stays(text):
    assert mask_text(text) == text


# What each pattern starts with, again and again: the worst text for one that looks ahead without a limit.
PIECES = ["-----BEGIN PRIVATE " + "KEY", "clientSecret", "DB_PASSWORD=", "_PASS=", "aws_secret_access_key = ", "password:", "password: ",
          "<Token>", "<SessionToken>x", "</Token-0>", "x-tidewater-aws-sign-in", "X-Tidewater-Aws-Sign-In: ", "v1.", "v1.aaaaaaaaaaaaaaaaaaaa",
          "v1-needs.", "hooks.slack.com/", SLACK, "setup code", "setup code: ", "/start#", "code ", "K7QM-", "://a:", "eyJ", "Bearer ",
          "signature=", "a", "A", " ", "'", '"', "\\", "=", "-", "\n"]


def test_a_megabyte_takes_seconds_whatever_it_holds():
    """A pattern whose time grows with the square of the text needs minutes for this, and the program stands still."""
    texts = [piece * (1_000_000 // len(piece)) for piece in PIECES]
    texts += [f"{piece}{fill * 1_000_000}" for piece in ("password", "setup code", "authorization:", "v1.", "<Token>") for fill in (" ", "a")]
    for text in texts:
        started = time.monotonic()
        mask_text(text)
        assert time.monotonic() - started < 10, text[:30]
