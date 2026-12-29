"""Plans: the exact, ordered AWS calls a tool will make, sealed with a checksum.

The same plan is what the preview shows, what a plan file holds, and what apply makes, so a
preview is never a guess. A plan file carries a checksum over its canonical JSON: a file that was
changed by hand after it was made is refused, so the file that was reviewed is the file applied.

A tool keeps its own plan type (its fields are its own); it builds the plan's body as a plain
dict and uses these helpers to seal, write, read and check it.

The account ID may be unknown when a plan is made (no AWS access, or made for someone else to
review). Then the plan holds ACCOUNT_PLACEHOLDER, and apply fills in the account it runs in.

A plan file may be anything by the time it comes back: edited, cut short, huge, or made by another
version. Every problem is one PlanError in plain words, raised before any call is made. The checksum
catches a change; it is not a signature, so the fields of a plan are checked as well.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from tidewater_toolkit import files, measure, strict_json
from tidewater_toolkit.hide import mask_text, masked

ACCOUNT_PLACEHOLDER = "<account-id>"
# Parameters AWS takes as JSON text (policies). Previews show them as the JSON they are.
JSON_TEXT_PARAMETERS = ("Policy", "PolicyDocument", "AssumeRolePolicyDocument")
MAX_PLAN_BYTES = 5 * measure.MB    # a plan is a few kilobytes
MAX_DEPTH = 100               # lists and objects inside each other; a policy needs about ten
_OPERATION = re.compile(r"[A-Za-z][A-Za-z0-9]{0,127}")
_SERVICE = re.compile(r"[a-z][a-z0-9-]{0,63}")
# Characters that move the cursor or reverse text (control characters other than tab and line break, and
# the direction overrides), so a plan could read differently from what it does.
_HIDING = re.compile("[" + "".join(map(chr, (*range(9), *range(11, 32), *range(127, 160), *range(0x202A, 0x202F),
                                             *range(0x2066, 0x206A)))) + "]")


class PlanError(ValueError):
    """A plan or plan file that cannot be used (wrong kind or version, changed by hand, malformed)."""


class PlanNotSaved(files.NotSaved, PlanError):
    """A plan file that could not be saved (disk full or read-only, no permission). What was there is unchanged. Both a
    PlanError and an OSError, so a tool that catches either says it in plain words."""


@dataclass(frozen=True)
class Call:
    """One AWS API call: the service, the operation as named in the AWS API reference, its exact
    parameters, and why it is made (for the person reading the preview)."""

    operation: str
    parameters: dict[str, Any]
    purpose: str
    service: str

    def to_dict(self) -> dict[str, Any]:
        """Return the exact call fields used in the plan file."""
        return {"service": self.service, "operation": self.operation, "purpose": self.purpose,
                "parameters": self.parameters}

    def shown(self) -> dict[str, Any]:
        """For people: a policy travels as JSON text; show it as the JSON it is. Secrets are hidden, so this
        is never what apply sends."""
        d = self.to_dict()
        d["purpose"] = mask_text(self.purpose)
        d["parameters"] = shown_parameters(self.parameters)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Call":
        """A call read from a plan file. A tool's own Call type may give service a default."""
        def malformed(why: str) -> PlanError:
            return PlanError(f"a call in the plan is malformed ({why})")

        if not isinstance(d, dict) or "operation" not in d or not isinstance(d.get("parameters"), dict):
            raise malformed("each call needs an operation and its parameters")
        if not (isinstance(d["operation"], str) and _OPERATION.fullmatch(d["operation"])):
            raise malformed("its operation is not the name of an AWS operation")
        if not all(isinstance(k, str) for k in d["parameters"]):
            raise malformed("a parameter's name is not text")
        purpose = d.get("purpose", "")
        if not shows_plainly(purpose):
            raise malformed("its purpose is not one line of plain text")
        kwargs: dict[str, Any] = {"operation": d["operation"], "parameters": dict(d["parameters"]), "purpose": purpose}
        if d.get("service"):
            if not (isinstance(d["service"], str) and _SERVICE.fullmatch(d["service"])):
                raise malformed("its service is not the name of an AWS service")
            kwargs["service"] = d["service"]
        try:
            return cls(**kwargs)
        except TypeError as e:  # the tool's Call has no default service
            raise malformed("it does not name its service") from e


def shows_plainly(text: Any, lines: bool = False) -> bool:
    """Whether text is a string that shows as it is: no control characters and nothing that reverses
    it. lines allows line breaks and tabs."""
    return isinstance(text, str) and not _HIDING.search(text) and (lines or not re.search(r"[\n\t]", text))


def short(text: str, most: int = 80) -> str:
    """Text from a plan as one line of at most this many characters, for an error message."""
    line = " ".join(text.split())
    return line if len(line) <= most else line[:most - 3] + "..."


def check_plain(value: Any) -> None:
    """Refuse what no plan holds: nesting past MAX_DEPTH, numbers that are not finite or past 64 bits,
    broken text, names that are not text."""
    level, depth = [value], 0
    while level:
        depth += 1
        below: list[Any] = []
        for v in level:
            if isinstance(v, str):
                try:
                    v.encode()
                except UnicodeEncodeError as e:
                    raise PlanError("the plan is malformed (it holds broken text)") from e
            elif isinstance(v, dict):
                if not all(isinstance(k, str) for k in v):
                    raise PlanError("the plan is malformed (a name in it is not text)")
                below += [*v.keys(), *v.values()]
            elif isinstance(v, (list, tuple)):
                below += v
            elif isinstance(v, float):
                if not math.isfinite(v):
                    raise PlanError("the plan is malformed (it holds a number that is not finite)")
            elif isinstance(v, int):
                if v.bit_length() > 64:
                    raise PlanError("the plan is malformed (it holds a number that is too large)")
            elif v is not None:
                raise PlanError("the plan is malformed (it holds a value that is not JSON)")
        if below and depth > MAX_DEPTH:
            raise PlanError(f"the plan is malformed (it is nested more than {MAX_DEPTH} deep)")
        level = below


def shown_parameters(parameters: Mapping[str, Any]) -> dict[str, Any]:
    """A call's parameters for people: a policy as the JSON it is, and secrets hidden."""
    params = dict(parameters)
    for key in JSON_TEXT_PARAMETERS:
        if isinstance(params.get(key), str):
            params[key] = json_or_text(params[key])
    return masked(params)


def json_or_text(text: str) -> Any:
    """The JSON a text holds, for showing; the text itself when it is not JSON a plan could hold."""
    try:
        value = json.loads(text)
        check_plain(value)
        return value
    except (ValueError, RecursionError):
        return text


def canonical(value: Any) -> str:
    """The one JSON text of a value: sorted keys, no spaces, ASCII only."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def checksum(body: dict[str, Any]) -> str:
    """Return the SHA-256 digest of the canonical body with a sha256 prefix."""
    return "sha256:" + hashlib.sha256(canonical(body).encode()).hexdigest()


def seal(body: dict[str, Any]) -> dict[str, Any]:
    """The body with its checksum added, as written to a plan file."""
    return {**body, "checksum": checksum(body)}


def check_header(d: Any, kind: str, version: int, what: str) -> None:
    """Refuse a document that is not a plan of this kind and version. what names it for people."""
    if not isinstance(d, dict) or d.get("kind") != kind:
        raise PlanError(f"this is not a {what} plan file")
    check_plain(d)
    found = d.get("version")
    if type(found) is not int:  # True and 1.0 equal 1, but no tool writes them
        raise PlanError("this plan version is not supported (it is not a whole number); make the plan again")
    if found != version:
        made = "an older version of the tool; make it again" if found < version else \
            "a newer version of the tool; update this tool or make the plan again"
        raise PlanError(f"plan version {found} is not supported (this tool reads {version}): it was made by {made}")


def check_checksum(d: dict[str, Any], expected: str) -> None:
    """expected: the checksum of the plan as rebuilt from the file. A mismatch means it was edited. The
    file's own fields must give the same checksum too, so a field the tool does not read, or one it read
    as another type, is not passed over."""
    if d.get("checksum") != expected or checksum({k: v for k, v in d.items() if k != "checksum"}) != expected:
        raise PlanError("the plan file was changed after it was made (checksum does not match); make it again")


def write_file(path: str | Path, sealed: dict[str, Any]) -> Path:
    """Write a sealed plan as UTF-8 JSON and return its path. One too large to read back is not written. The file is
    saved whole or not at all (files.write_whole); PlanNotSaved says why not."""
    p = Path(path)
    data = (json.dumps(sealed, indent=2, sort_keys=False) + "\n").encode()
    if len(data) > MAX_PLAN_BYTES:
        raise PlanError(f"the plan is too large for a plan file (more than {measure.size(MAX_PLAN_BYTES)})")
    try:
        return files.write_whole(p, data, what="the plan file")
    except files.NotSaved as e:
        problem = PlanNotSaved(str(e))
        problem.errno, problem.strerror, problem.filename = e.errno, e.strerror, e.filename
        raise problem from e
    except ValueError as e:  # a NUL in the path
        raise PlanError("the plan file's path is not a path") from e


def read_file(path: str | Path) -> Any:
    """The JSON in a plan file, with plain errors. The caller checks kind, version and checksum."""
    try:
        with Path(path).open("rb") as f:
            data = f.read(MAX_PLAN_BYTES + 1)
    except FileNotFoundError as e:
        raise PlanError(f"plan file not found: {path}") from e
    except IsADirectoryError as e:
        raise PlanError(f"{path} is a folder, not a plan file") from e
    except PermissionError as e:
        raise PlanError(f"the plan file cannot be read (permission denied): {path}") from e
    except OSError as e:
        raise PlanError(f"the plan file cannot be read ({(e.strerror or type(e).__name__).lower()}): {path}") from e
    except ValueError as e:  # a NUL in the path
        raise PlanError("the plan file's path is not a path") from e
    if len(data) > MAX_PLAN_BYTES:
        raise PlanError(f"the file is too large to be a plan file (more than {measure.size(MAX_PLAN_BYTES)}): {path}")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=strict_json.once_each)
    except strict_json.Twice as e:
        raise PlanError("the plan file is malformed (it gives the same name twice in one place)") from e
    except UnicodeDecodeError as e:
        raise PlanError(f"the plan file is not UTF-8 text, so not a plan file: {path}") from e
    except json.JSONDecodeError as e:
        raise PlanError(f"the plan file is not JSON ({e})") from e
    except ValueError as e:  # Python reads no number of more than a few thousand digits
        raise PlanError("the plan file is malformed (it holds a number that is too large)") from e
    except RecursionError as e:
        raise PlanError(f"the plan file is malformed (it is nested more than {MAX_DEPTH} deep)") from e


def check_account_id(account_id: str) -> None:
    """Raise PlanError unless the account is a string of twelve digits."""
    if not (isinstance(account_id, str) and account_id.isascii() and account_id.isdigit() and len(account_id) == 12):
        raise PlanError("the account ID must be 12 digits")


def fill_account(body: dict[str, Any], planned: str, account_id: str) -> dict[str, Any] | None:
    """The body with ACCOUNT_PLACEHOLDER replaced by the signed-in account, or None when the plan
    already names that account. A plan made for another account is refused."""
    check_account_id(account_id)
    if planned != ACCOUNT_PLACEHOLDER:
        if planned != account_id:
            raise PlanError("this plan was made for a different AWS account than the one signed in")
        return None
    return json.loads(json.dumps(body).replace(ACCOUNT_PLACEHOLDER, account_id))
