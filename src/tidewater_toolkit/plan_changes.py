"""Before and after in plain words, for a plan's text and its card in the console.

A tool gives the settings as they are and as the plan leaves them (its plan's before and expected, say);
`changes` finds every difference and says each in one line:

    Versioning: from off to on
    Owner: set to data-team
    Readers: adds ana; removes sam
    Master user password: changes (hidden)

Long values are folded: the line shows the part that differs, and `full_lines` gives both values whole, for Details.
A label too long keeps its end, the setting's name: "...wlm json configuration, Queue etl, extra capacity: from off to on".
Nothing secret is shown in either (hide.py). A change that cannot be shown, because it is hidden or too small to see,
is still said. The plan itself is not read or changed here.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from tidewater_toolkit import dates, measure
from tidewater_toolkit.hide import HIDDEN, mask_text, masked, secret_keys
from tidewater_toolkit.plan import _HIDING, MAX_DEPTH, PlanError, json_or_text

CHANGES_HEAD = "Before and after:"
FULL_HEAD = "Long values in full:"
NOT_SET = "not set"
LONGEST = 60        # characters of a value shown in a line
MOST_ITEMS = 5      # items of a list named in a line
_IDS = ("Sid", "ID", "Id", "id", "Name", "name", "Key", "key")
_WORD = re.compile(r"[A-Z]+(?![a-z])s?|[A-Z]?[a-z]+|[0-9]+")
# snake_case, one word, or camelCase. No repeat inside a repeat: on a long name in capitals that takes time without end.
_SETTING = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)+|[a-z]+|([A-Z][a-z]*|[a-z]+)[A-Z][A-Za-z0-9]*")
_ACRONYMS = {"acl": "ACL", "acls": "ACLs", "arn": "ARN", "arns": "ARNs", "aws": "AWS", "cors": "CORS", "gb": "GB",
             "id": "ID", "ids": "IDs", "iam": "IAM", "ip": "IP", "kms": "KMS", "mb": "MB", "sql": "SQL",
             "sse": "SSE", "ssl": "SSL", "tls": "TLS", "url": "URL", "vpc": "VPC"}


@dataclass(frozen=True)
class Change:
    """One difference: its label, the line for people, and both values whole (secrets hidden). folded: the line
    leaves something out, so the whole values belong under Details."""

    label: str
    line: str
    before: str
    after: str
    folded: bool = False

    def to_dict(self) -> dict[str, Any]:
        """The change as data, for a console."""
        return {"label": self.label, "line": self.line, "before": self.before, "after": self.after,
                "folded": self.folded}


def _clean(text: str) -> str:
    """Text that shows as it is: characters that hide or reverse text are written out."""
    return _HIDING.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


def _line(text: str) -> str:
    return _clean(" ".join(mask_text(text).split()))


def _plain(value: Any, depth: int = 0) -> Any:
    """A value as JSON would hold it, so two states compare the same however they were read. JSON kept as text is
    read, so a policy written with other spacing is no change."""
    if depth > MAX_DEPTH:
        raise PlanError(f"the settings to compare are nested more than {MAX_DEPTH} deep")
    if isinstance(value, Mapping):
        return {str(k): _plain(v, depth + 1) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [_plain(v, depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(v, depth + 1) for v in value), key=_dump)
    if isinstance(value, (bytes, bytearray)):
        return f"{measure.size(len(value))} (fingerprint {hashlib.sha256(value).hexdigest()[:12]})"
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):   # a policy kept as text
        try:
            return _plain(json_or_text(value), depth + 1) if json_or_text(value) != value else value
        except PlanError:
            return value
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _scalars(value: Any) -> bool:
    return isinstance(value, list) and not any(isinstance(v, (dict, list)) for v in value)


def _pairs(value: Any) -> dict[str, Any] | None:
    """A list of {Key, Value} as one object, or None when it is not one."""
    if not isinstance(value, list) or not value:
        return None
    out: dict[str, Any] = {}
    for v in value:
        if not isinstance(v, dict) or len(v) != 2:
            return None
        low = {k.lower(): x for k, x in v.items()}
        name = low.get("key", low.get("name"))
        if "value" not in low or not isinstance(name, str) or name in out:
            return None
        out[name] = low["value"]
    return out


def _by_id(value: Any, key: str) -> dict[str, Any] | None:
    """A list of objects by the name each carries under key, or None when one has none or two share one."""
    if not isinstance(value, list) or not value:
        return None
    out: dict[str, Any] = {}
    for v in value:
        name = v.get(key) if isinstance(v, dict) else None
        if not isinstance(name, str) or not name or name in out:
            return None
        out[name] = {k: x for k, x in v.items() if k != key}
    return out


def _named(before: Any, after: Any) -> tuple[Any, Any] | None:
    """Both sides as objects by name, when both are lists that can be (an empty or missing side counts)."""
    if not isinstance(before, list) and not isinstance(after, list):
        return None
    for read in (_pairs, *(lambda v, k=k: _by_id(v, k) for k in _IDS)):
        sides = [{} if v is None or v == [] else read(v) for v in (before, after)]
        if None not in sides:
            return sides[0], sides[1]
    return None


def label_words(name: str, first: bool = True) -> str:
    """A setting's name in words: kms_key_id is KMS key ID. A name that is not a setting's (a tag such as
    cost-center) stays as it is."""
    if not _SETTING.fullmatch(name[:200]) or name[:1].isupper() and len(_WORD.findall(name)) == 1:
        return name
    words = [_ACRONYMS.get(w.lower(), w.lower()) for w in _WORD.findall(name)]
    if first:
        words[0] = words[0][:1].upper() + words[0][1:]
    return " ".join(words)


def _cut(text: str, start: int = 0) -> tuple[str, bool]:
    """At most LONGEST characters from start on, with dots where something is left out."""
    if len(text) <= LONGEST:
        return text, False
    start = min(start, len(text) - LONGEST)
    return ("..." if start else "") + text[start:start + LONGEST].strip() + \
        ("..." if start + LONGEST < len(text) else ""), True


def _cut_label(text: str) -> str:
    """A label of at most LONGEST characters: one too long keeps its end, where the setting's name is, and loses its
    start, at the comma between two names when there is one."""
    if len(text) <= LONGEST:
        return text
    at = text.find(", ", max(0, len(text) - LONGEST - 2))
    return "..." + (text[at + 2:] if at >= 0 else text[-LONGEST:]).strip()


def _items(values: list[Any]) -> tuple[str, bool]:
    shown = [_cut(_value(v)) for v in values[:MOST_ITEMS]]
    more = len(values) - len(shown)
    return ", ".join(s for s, _ in shown) + (f" and {more} more" if more else ""), bool(more) or any(c for _, c in shown)


def _value(value: Any) -> str:
    """One masked value in words, not cut."""
    if value is None:
        return NOT_SET
    if isinstance(value, bool):
        return "on" if value else "off"
    if value in ("", [], {}):
        return "empty"
    if _scalars(value):
        return ", ".join(_value(v) for v in value)
    if isinstance(value, (dict, list)):
        return _line(json.dumps(value, ensure_ascii=False))
    return _line(dates.exact_text(str(value))) or "only spaces"


def _apart(a: str, b: str) -> int:
    """Where to start showing two long texts: a little before they first differ."""
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return max(0, at - LONGEST // 3)


class _Walk:
    def __init__(self, labels: Mapping[str, str], words: Mapping[str, Callable[[Any], str]]) -> None:
        self.labels, self.words, self.out = labels, words, []

    def label(self, path: tuple[str, ...], shown: tuple[str, ...]) -> str:
        return self.labels.get(".".join(path)) or ", ".join(shown) or "Settings"

    def add(self, label: str, line: str, before: Any, after: Any, secret: bool, folded: bool = False) -> None:
        def whole(v: Any) -> str:
            return NOT_SET if v is None else _clean(json.dumps(masked(v, secret), ensure_ascii=False))
        label = _cut_label(_line(label))
        self.out.append(Change(label, f"{label}: {line}", whole(before), whole(after), folded))

    def walk(self, path: tuple[str, ...], shown: tuple[str, ...], before: Any, after: Any, secret: bool) -> None:
        if _dump(before) == _dump(after):
            return
        label = self.label(path, shown)
        if secret and not all(v is None or isinstance(v, bool) for v in (before, after)):
            gone, new = after in (None, "", [], {}), before in (None, "", [], {})
            self.add(label, f"{'changes' if gone == new else 'removed' if gone else 'set'} {HIDDEN}", before, after, True)
            return
        tell = self.words.get(".".join(path)) or (self.words.get(path[-1]) if path else None)
        if tell is None and path and after is None and isinstance(before, dict) and before:
            self.add(label, "removed (see Details)", before, after, False, True)
            return
        if tell is None and self.inside(path, shown, before, after):
            return
        self.one(label, before, after, tell)

    def inside(self, path: tuple[str, ...], shown: tuple[str, ...], before: Any, after: Any) -> bool:
        """Go into two objects, or two lists of named things. False when there is nothing to go into."""
        named = _named(before, after)
        b, a = named or (before, after)
        if not all(v is None or isinstance(v, dict) for v in (b, a)) or not (b or a):
            return False
        hidden = secret_keys(b or {}) | secret_keys(a or {})
        b, a = b or {}, a or {}
        names = list(dict.fromkeys([*a, *b]))   # what is taken out comes last
        words = {n: self.labels.get(n) or (n if named else label_words(n, not shown)) for n in names}
        twice = {w for w, n in Counter(words.values()).items() if n > 1}
        count = len(self.out)
        for n in names:
            word = n if words[n] in twice else words[n]
            self.walk((*path, n), (*shown, _cut(_line(word))[0]), b.get(n), a.get(n), n in hidden)
        if len(self.out) == count:   # every part is the same, yet the whole is not
            self.add(self.label(path, shown), "the same items in another order (see Details)", before, after,
                     False, True)
        return True

    def one(self, label: str, before: Any, after: Any, tell: Callable[[Any], str] | None) -> None:
        b, a = masked(before), masked(after)
        if tell is None and _scalars(before) and _scalars(after) and before and after:
            # Compared before hiding, so a change between two hidden items is still said.
            have, want = Counter(map(_dump, before)), Counter(map(_dump, after))
            new, gone = ([masked(json.loads(v)) for v in (x - y).elements()] for x, y in ((want, have), (have, want)))
            said = [(word, *_items(v)) for word, v in (("adds", new), ("removes", gone)) if v]
            line = "; ".join(f"{word} {text}" for word, text, _ in said) or "the same items in another order (see Details)"
            self.add(label, line, before, after, False, not said or any(cut for *_, cut in said))
            return

        def words(raw: Any, safe: Any) -> str:
            return _line(str(tell(raw))) if tell is not None and raw is not None else _value(safe)
        was, will = words(before, b), words(after, a)
        if was == will:
            # What differs is hidden, or does not show in words (spaces, or 7 and "7").
            if _dump(b) == _dump(a):
                self.add(label, f"changes {HIDDEN}", before, after, False)
            else:
                self.add(label, "changes in a way that does not show here (see Details)", before, after, False, True)
            return
        start = _apart(was, will) if before is not None and after is not None else 0
        (was, cut_b), (will, cut_a) = (
            _items(v) if tell is None and _scalars(v) and v else _cut(text, start)
            for v, text in ((b, was), (a, will)))
        line = f"set to {will}" if before is None else f"removed (was {was})" if after is None else f"from {was} to {will}"
        self.add(label, line, before, after, False, cut_a or cut_b)


def changes(before: Any, after: Any, *, labels: Mapping[str, str] | None = None,
            words: Mapping[str, Callable[[Any], str]] | None = None) -> list[Change]:
    """Every difference between two states, in the order the settings come after, then those taken out. A missing setting and one that is None
    are the same, and a group of settings taken out is one line. labels: a setting's name, or its path with dots, to what people call it. words: the same to a
    function that says its value ({"days": lambda n: f"{n} days"}); a secret never reaches one by name."""
    w = _Walk(labels or {}, words or {})
    w.walk((), (), _plain(before), _plain(after), False)
    return w.out


def change_lines(found: Iterable[Change], indent: str = "  ") -> list[str]:
    """One line per change."""
    return [f"{indent}- {c.line}" for c in found]


def full_lines(found: Iterable[Change], indent: str = "  ") -> list[str]:
    """Both values of each folded change, whole, for Details."""
    return [line for c in found if c.folded
            for line in (f"{indent}- {c.label}", f"{indent}    before: {c.before}", f"{indent}    after:  {c.after}")]
