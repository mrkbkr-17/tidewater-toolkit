"""What a tool hands over as not in use, for Costs: one list, the same fields for every tool.

A tool with an unused method answers GET /v1/unused with such a list (serve.UnusedTool). The console reads it and passes it
on; no tool calls another. check holds the fields, on the way out of a tool and again where the list arrives."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import unicodedata
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from .fields import FAILED, NEVER, OK, Checks  # noqa: F401 (a tool reads the states from here)

LIST_FIELDS = ("from", "state", "words", "read_at", "things")
ACCOUNT, KEY = "account", "key"      # the two fields a list may leave out: tools from before them do
LIST_KEY = "list_key"                # in the console's signed note, on /v1/unused only: the key all tools share for same_as
THING_FIELDS = ("id", "same_as", "name", "kind", "why", "region", "project", "owner", "amount", "url")
SAVING, SURE = "saving", "sure"      # the two fields a thing may leave out: what kind of saving it is, and how sure
HOW_SURE = ("sure", "likely", "look")
MAX_THINGS = 2000
MAX_SAME = 100
_LONGEST = {"id": 300, "name": 300, "kind": 60, "why": 200, "region": 40, "project": 256, "owner": 256, "url": 500}
_MAY_BE_NULL = ("region", "project", "owner", "url")
_SAME = re.compile(r"[0-9a-f]{16}")
_MARK = re.compile(r"1\.([0-9a-f]{32})\.([0-9a-f]{32})")      # how it was made, the random part, the result
_SAVING = re.compile(r"[a-z][a-z-]{0,19}")
_AMOUNT = re.compile(r"[0-9]{1,9}(\.[0-9]{1,10})?")
_LIST_KEY = re.compile(r"[A-Za-z0-9_-]{43}")      # 32 random bytes, as secrets.token_urlsafe(32) writes them


class UnusedError(ValueError):
    """A list that does not have its fixed fields, in plain words. It names the place and never repeats a value."""


def _hides(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Cs") for c in text)


_CHECKS = Checks(UnusedError, _hides)
_text, _fields = _CHECKS.text, _CHECKS.fields


def same_as(arn: str) -> str:
    """The fingerprint of one AWS thing: the first 16 characters of the SHA-256 of its ARN, spelled as AWS spells it. Two
    lists that name one thing are told by it, and no account number travels.

    By itself it can be tried back: who knows the rest of the ARN finds the account's twelve digits in hours. So a tool keeps it to
    itself, and its service changes it with the console's key on the way out (with_key), when the console brings one."""
    if not isinstance(arn, str) or not arn.startswith("arn:"):
        raise UnusedError("a fingerprint is made from an ARN, not from a name or an id")
    return hashlib.sha256(arn.encode()).hexdigest()[:16]


def read_key(claims: Mapping[str, Any]) -> str | None:
    """The key in the payload of a console's signed note, None when it brings none. A damaged one is UnusedError and never "none":
    the marks would then go out unkeyed without anybody noticing."""
    if LIST_KEY not in claims:
        return None
    key = claims[LIST_KEY]
    if not isinstance(key, str) or not _LIST_KEY.fullmatch(key):
        raise UnusedError("the console's key for the lists of what is not in use is damaged, so no list is given or taken")
    return key


def _keyed(key: str, what: str) -> str:
    return hmac.new(key.encode(), what.encode(), hashlib.sha256).hexdigest()[:16]


def key_name(key: str) -> str:
    """What a list says of the key its marks were made with: enough to tell "the same key or not", never the key."""
    return _keyed(key, "name")


def keyed_mark(key: str, mark: str) -> str:
    """A thing's same_as, made with the key: without the key nobody can try account numbers against it."""
    return _keyed(key, f"thing:{mark}")


def with_key(doc: dict[str, Any], key: str) -> dict[str, Any]:
    """A list that check gave back, each same_as made with this key, and the key's name in the field key. The service does this
    (serve.Service): a tool's own unused method gives its list with same_as as before."""
    if doc.get(KEY):
        raise UnusedError("the list's same_as were made with a key already")
    return {**doc, "things": [{**t, "same_as": [keyed_mark(key, m) for m in t["same_as"]]} for t in doc["things"]], KEY: key_name(key)}


def _slow(fingerprint: str, salt: str) -> str:
    """About a tenth of a second and 32 MB for one try, on purpose: see account_mark."""
    return hashlib.scrypt(fingerprint.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3, maxmem=2**26, dklen=16).hex()


def account_mark(account: str) -> str:
    """What a list says of its AWS account in place of the number: enough to tell "the same account or not" (same_account).

    An account's number has only twelve digits, so a plain fingerprint of it is found by trying them all, in minutes. Here one
    try is slow, and the random part makes each mark another, so no table made before helps and two marks do not show that they are
    of one account. Trying all numbers takes thousands of years on one processor core. Who already guesses the number can check the guess.

    Give it the account the things were read in, not the one signed in now: they stay that account's, also after the tool is connected
    to another. A running service makes an account's mark once and gives the same one again."""
    if not isinstance(account, str) or not re.fullmatch("[0-9]{12}", account):
        raise UnusedError("an account's mark is made from the 12 digits of the AWS account, as text")
    return _new_mark(account)


@lru_cache(maxsize=16)
def _new_mark(account: str) -> str:
    salt = secrets.token_hex(16)
    return f"1.{salt}.{_slow(hashlib.sha256(account.encode()).hexdigest(), salt)}"


@lru_cache(maxsize=256)
def same_account(mark: str, fingerprint: str) -> bool:
    """Whether a list's mark is of this account, given as costs.fingerprint has it. The answer is remembered, as a page asks often."""
    found = _MARK.fullmatch(mark)
    return found is not None and hmac.compare_digest(_slow(fingerprint, found[1]), found[2])


def _thing(doc: Any, sender: str, where: str) -> dict[str, Any]:
    more = {k: doc[k] for k in (SAVING, SURE) if doc.get(k) is not None} if isinstance(doc, Mapping) else {}
    if SAVING in more and not (isinstance(more[SAVING], str) and _SAVING.fullmatch(more[SAVING])):
        raise UnusedError(f"{where}, saving must be one short word in small letters, like unused, nights or size")
    if SURE in more and more[SURE] not in HOW_SURE:
        raise UnusedError(f"{where}, sure must be sure, likely or look")
    _fields({k: v for k, v in doc.items() if k not in (SAVING, SURE)} if isinstance(doc, Mapping) else doc, THING_FIELDS, where)
    out: dict[str, Any] = {}
    for key in THING_FIELDS:
        value, at = doc[key], f"{where}, {key}"
        if key == "same_as":
            if not isinstance(value, (list, tuple)) or not 0 < len(value) <= MAX_SAME or not all(
                    isinstance(v, str) and _SAME.fullmatch(v) for v in value):
                raise UnusedError(f"{at} must be 1 to {MAX_SAME} fingerprints, each made by unused.same_as")
            out[key] = list(dict.fromkeys(value))
        elif key == "amount":
            if value is not None and not (isinstance(value, str) and _AMOUNT.fullmatch(value)):
                raise UnusedError(f"{at} must be dollars a month as text, like 16.00, or null when it is not known")
            out[key] = value
        else:
            out[key] = None if value is None and key in _MAY_BE_NULL else _text(value, at, _LONGEST[key])
    if not out["id"].startswith(f"{sender}:"):
        raise UnusedError(f"{where}, id must start with the list's own from and a colon")
    url = out["url"]
    if url is not None and (not url.startswith("/") or url.startswith("//") or "\\" in url):
        raise UnusedError(f"{where}, url must be a page of the console, starting with one /")
    return {**out, **more}


def check(doc: Any) -> dict[str, Any]:
    """The list with exactly its fields, or UnusedError. Null is "not known", never 0 or a guess.

    from: the tool's own short key, such as ec2. state: ok; never (nothing was looked at yet, so no things); failed (the
    last look did not work: things and read_at are of the one before). words: why, for people; empty when ok. read_at: when
    the tool last looked, with its time zone. In a thing, same_as begins with the thing itself; after it come the things it
    stands for, such as a stopped server's disks.
    A thing may also say saving, the kind of saving in one word (unused, nights, pause, storage, size, schedule, fails), and sure (sure,
    likely or look). Two things of one list may be two ways to save on the same thing: another id, the same first same_as.
    account: the mark of the AWS account the things are in (account_mark). key: the name of the key same_as was made with; the
    service writes it (with_key). Each may be null or left out: not said; then it is not in the answer."""
    mark = doc.get(ACCOUNT) if isinstance(doc, Mapping) else None
    if mark is not None and not (isinstance(mark, str) and _MARK.fullmatch(mark)):
        raise UnusedError("account must be a mark made by unused.account_mark, never the number, or null when it is not known")
    key = doc.get(KEY) if isinstance(doc, Mapping) else None
    if key is not None and not (isinstance(key, str) and _SAME.fullmatch(key)):
        raise UnusedError("key must be the name made by unused.key_name, never the key, or null when there is none")
    _fields({k: v for k, v in doc.items() if k not in (ACCOUNT, KEY)} if isinstance(doc, Mapping) else doc, LIST_FIELDS, "the list")
    sender, state, words, read_at, things = (doc[f] for f in LIST_FIELDS)
    _CHECKS.sender(sender)
    _CHECKS.state(state)
    if state == OK and words != "":
        raise UnusedError("words must be empty when the state is ok")
    if state != OK:
        _text(words, "words", 300)
    if read_at is not None:
        _CHECKS.time(read_at, "read_at")
    if not isinstance(things, (list, tuple)):
        raise UnusedError("things must be a list")
    if len(things) > MAX_THINGS:
        raise UnusedError(f"there are more than {MAX_THINGS} things in the list")
    _CHECKS.fits(state, read_at, things)
    rows = [_thing(one, sender, f"thing {n}") for n, one in enumerate(things, 1)]
    if len({r["id"] for r in rows}) < len(rows):
        raise UnusedError("two things have the same id")
    return {"from": sender, "state": state, "words": words, "read_at": read_at, "things": rows, **({ACCOUNT: mark} if mark else {}),
            **({KEY: key} if key else {})}
