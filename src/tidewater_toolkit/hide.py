"""Keeps secret values out of what people are shown: plan text, plan cards, Details.

Only what is shown changes. A plan and its calls keep the real values, so a plan still applies and its checksum
still holds. A value is hidden when its name says it is secret (MasterUserPassword, api_token, a tag or variable
called DB_PASSWORD), or when the text itself looks like one: an access key, a private key, a signed or signed-in
address, a password inside SQL or a settings line, a person's sign-in as the console sends it, AWS's XML, a Slack
address, a setup code. The console's log and the tools use the same list. A secret under an ordinary name that looks like ordinary text
cannot be told apart, so a tool must not put one there.
"""

from __future__ import annotations

import json
import re
from typing import Any

HIDDEN = "(hidden)"
_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_SECRET_IN = ("password", "passwd", "passphrase", "privatekey", "secretkey", "secretaccesskey", "secretstring",
              "secretbinary", "apikey", "sessiontoken", "connectionstring", "symmetrickey", "keymaterial")
_SECRET_LAST = {"secret", "secrets", "token", "tokens", "credential", "credentials", "pwd", "pass", "authorization",
                "cookie"}
# Names about a secret, not the secret: SecretArn, PasswordLength, token_days.
_ABOUT_LAST = {"arn", "arns", "id", "ids", "name", "names", "policy", "length", "enabled", "type", "version", "days",
               "hours", "minutes", "seconds", "expiry", "date"}
_NOT_SECRET = {"clienttoken", "clientrequesttoken", "idempotencytoken", "nexttoken", "continuationtoken",
               "httptokens", "metadatahttptokens"}   # the IMDSv2 setting (required or optional), not a token
_NAME_KEYS = {"key", "name", "parametername", "parameterkey", "optionname", "tagkey"}
_VALUE_KEYS = {"value", "values", "parametervalue", "optionvalue", "defaultvalue", "tagvalue"}

# A quoted value runs to its closing quote, or to the end when it has none.
_QUOTED = r"""'(?:''|\\.?|[^'\\])*(?:'|$)|"(?:""|\\.?|[^"\\])*(?:"|$)"""
_DONE = r"""\s*\\*["']?\(hidden\)"""   # hidden already
_NAMED = (r"(?:password|passwd|pwd|passphrase|secret(?:[_-]?string)?|token|api[_-]?key|access[_-]?key(?:[_-]?id)?|"
          r"private[_-]?key|symmetric[_-]?key|credentials?)")
# A setup code as it is shown, K7QM-4TXD: no 0, 1, I or O in it. Other words can look like that ("FULL-TEXT"), so it counts only
# close behind "setup code" and the like, or behind "code" when it has a digit.
_CODE = "[2-9A-HJ-NP-Z]{4}"
# Every pattern goes over a log's text too, so its time must stay in proportion to the text's length: no part without an upper
# limit may stand where a match can start at many places (tests/test_hide.py tries each with 1 MB).
_TEXT: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY.*?(?:-----END [A-Z ]{0,40}PRIVATE KEY-----|\Z)", re.S), HIDDEN),
    # Headers with a sign-in: the rest of the line. The second is a person's own AWS sign-in on its way to a tool.
    (re.compile(rf"(?i)(\b(?:authorization|x-tidewater-(?:aws-sign-in|person))\\*[\"']?\s*[:=](?!{_DONE})\s*)[^\r\n]+"),
     r"\1" + HIDDEN),
    # What those headers carry, with no name beside it: v1. and one long part, or two parts.
    (re.compile(r"(?<![\w-])v1(?:\.[\w-]{40,}={0,2}|(?:-needs)?\.[\w-]{16,}\.[\w-]{16,})"), HIDDEN),
    (re.compile(r"(?i)(\bhooks\.slack(?:-gov)?\.com/)(?:services|workflows|triggers)/[^\s\"'<>]+"), r"\1" + HIDDEN),
    # AWS's XML: an error can quote the request.
    (re.compile(r"(?i)(<(?:secretaccesskey|sessiontoken|token(?:-\d{1,3})?|(?:aws)?accesskeyid|signature(?:provided)?|"
                r"(?:master)?(?:user)?password)>)(?!\(hidden\))[^<\s][^<]*"), r"\1" + HIDDEN),
    (re.compile(rf"(?i:((?:setup|recovery)[ _-]?code\\*[\"']?\s{{0,3}}[:=]\s{{0,3}}\\*[\"']?|/start#))"
                rf"(?i:{_CODE}-?{_CODE})(?![\w-])"), r"\1" + HIDDEN),
    (re.compile(rf"((?i:(?:setup|recovery|user|device)[ _-]?code)[^\r\n]{{0,30}}?|(?<![A-Za-z])(?i:code)(?![A-Za-z])[^\r\n]{{0,30}}?(?=[A-Z-]{{0,8}}[2-9]))"
                rf"(?<![\w-]){_CODE}-{_CODE}(?![\w-])"), r"\1" + HIDDEN),
    (re.compile(r"(://[^\s/:@]{0,200}:)(?!\(hidden\)@)\S{1,1000}@"), r"\1" + HIDDEN + "@"),
    (re.compile(r"(?i)\b(x-amz-(?:signature|security-token|credential)|signature|sig)=(?!\(hidden\))[^&\s\"']+"),
     r"\1=" + HIDDEN),
    (re.compile(rf"(?is)({_NAMED}\\*[\"']?\s*(?:=>?|:(?=[\s\\\"']))(?!{_DONE})\s*)"
                rf"(?:\\*(?:{_QUOTED})|[^\s,;&\"'}})\]]+)"), r"\1" + HIDDEN),
    (re.compile(r"(?i)((?:password|passwd|pwd|passphrase|client[_-]?secret|secret[_-]?access[_-]?key|session[_-]?token|"
                r"security[_-]token):|_pass=)(?![\s\\\"']|\(hidden\))[^\s,;&\"'})\]]+"), r"\1" + HIDDEN),
    (re.compile(rf"(?is)\b((?:password|passphrase|credentials|secret_access_key|access_key_id|session_token|"
                rf"master_symmetric_key|identified\s+by)\s+)(?:{_QUOTED})"), r"\1" + HIDDEN),
    (re.compile(r"(?i)\b(bearer\s+)(?=\S*[0-9]|\S{20})[^\s\"',;]{8,}"), r"\1" + HIDDEN),
    (re.compile(r"(?<![\w-])eyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]*)?"), HIDDEN),
    (re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"), HIDDEN),
)


def secret_name(name: Any) -> bool:
    """Whether a setting, parameter, tag or variable of this name holds a secret."""
    parts = [p.lower() for p in _PARTS.findall(str(name)[:500])]
    if not parts or parts[-1] in _ABOUT_LAST or "".join(parts) in _NOT_SECRET:
        return False
    whole = "".join(parts)
    return parts[-1] in _SECRET_LAST or any(s in whole for s in _SECRET_IN) or \
        whole.endswith(("secret", "token", "credentials"))


def secret_keys(d: dict[Any, Any]) -> set[Any]:
    """The keys of an object whose values are secret: by their own name, or as the value of a name and value
    pair ({"Key": "db-password", "Value": ...})."""
    found = {k for k in d if secret_name(k)}
    if any(str(k).lower() in _NAME_KEYS and isinstance(v, str) and secret_name(v) for k, v in d.items()):
        found |= {k for k in d if str(k).lower() in _VALUE_KEYS}
    return found


def mask_text(text: str) -> str:
    """Text with anything that looks like a secret hidden."""
    for pattern, instead in _TEXT:
        text = pattern.sub(instead, text)
    return text


def masked(value: Any, secret: bool = False, _texts: int = 2) -> Any:
    """A copy of a value for showing, with its secrets hidden. secret: the value itself is one. On, off, not set
    and empty are still shown, as they give nothing away."""
    if isinstance(value, dict):
        hidden = secret_keys(value)
        out: dict[Any, Any] = {}
        for k, v in value.items():
            name = mask_text(k) if isinstance(k, str) else k
            while name in out:
                name = f"{name} "
            out[name] = masked(v, secret or k in hidden, _texts)
        return out
    if isinstance(value, (list, tuple)):
        return [masked(v, secret, _texts) for v in value]
    if value is None or isinstance(value, bool) or value in ("", b""):
        return value
    if secret:
        return HIDDEN
    if not isinstance(value, str):
        return value
    if _texts and value.lstrip()[:1] in ("{", "["):   # JSON kept as text
        try:
            held = json.loads(value)
            shown = masked(held, False, _texts - 1)
            if shown != held:
                return json.dumps(shown, ensure_ascii=False)
        except (ValueError, RecursionError):
            pass
    return mask_text(value)
