"""Pages as data: the kinds a console draws with its own parts (contract v1, section 4).

A tool never sends markup. Each builder returns a plain dict; the console draws it with the same
components as every other page. Text is plain; technical names go in `details`, shown smaller.

    summary  one line, compact cards with one big number each, optional split bar
    list     rows with a title, a plain status and one primary action; a row opens a detail page
    detail   facts, a short history, actions (each asks first or says how to undo it)
    form     fields with drop-downs and checks, and what to do with the answers
    files    one folder's files, with Upload and Download buttons and the sign-in they use. Only for a console that
             says it draws this kind (the header X-Tidewater-Draws: files); any other gets a list or detail page

Also here: the shapes of a status line (Now box), a Needs you item and an agent row.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from tidewater_toolkit import measure, money, needs, serve

CONTRACT = serve.CONTRACT
TONES = ("ok", "attention", "broken", "idle")
SIGN_IN_STATES = ("needed", "signed-in", "example")
FILES_BASE = "/v1/files/"
KIND = needs.KEY              # of a Needs you item
NEED_TONES = ("broken", "attention")
NEED_BUTTON = 40              # characters: a console shows "Open" for a longer one
FIELD_KINDS = ("text", "number", "choice", "choices", "check", "list", "hidden")


def _tone(tone: str) -> str:
    if tone not in TONES:
        raise ValueError(f"tone must be one of {', '.join(TONES)}")
    return tone


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


# ------------------------------------------------------------ parts

def card(label: str, value: int | float | str, unit: str | None = None, tone: str | None = None,
         details: str | None = None, *, of: int | float | None = None, context: str | None = None,
         series: list[float | None] | None = None) -> dict[str, Any]:
    """of: the whole it is part of (Encrypted 11 of 12). context: one small line (+1.4 GB this week).
    series: a trend line, oldest first."""
    return _clean({"label": label, "value": value, "unit": unit, "tone": tone and _tone(tone), "details": details,
                   "of": of, "context": context, "series": list(series) if series else None})


def money_card(label: str, value: int | float | None, per: str, *, estimate: bool = False, currency: str = "USD",
               tone: str | None = None, details: str | None = None, context: str | None = None,
               series: list[float | None] | None = None) -> dict[str, Any]:
    """A card whose big number is a cost: "about $35" with the unit "a month" (money.py). No figure: "not known"."""
    text = money.cost(value, per, estimate=estimate, currency=currency)
    unit = None if value is None else money.PER[per]
    return card(label, "not known" if unit is None else text.removesuffix(f" {unit}"), unit, tone, details,
                context=context, series=series)


def size_card(label: str, value: int | float | None, *, estimate: bool = False, tone: str | None = None,
              details: str | None = None, context: str | None = None,
              series: list[float | None] | None = None) -> dict[str, Any]:
    """A card whose big number is a size, from bytes: "1.81" with the unit "TB" (measure.py). No figure: "not known"."""
    text, unit = measure.size(value, estimate=estimate), None
    if value is not None:
        text, unit = text.rsplit(" ", 1)
    return card(label, text, unit, tone, details, context=context, series=series)


CHART_KINDS = ("line", "bar")


def chart(key: str, title: str, series: list[dict[str, Any]], *, unit: str | None = None, kind: str = "line",
          window: str | None = None, limit: dict[str, Any] | None = None, details: str | None = None) -> dict[str, Any]:
    """series: [{label, tone?, points: [[ISO date, number or None], ...]}]; bars stack their series."""
    if kind not in CHART_KINDS:
        raise ValueError(f"chart kind must be one of {', '.join(CHART_KINDS)}")
    for s in series:
        if s.get("tone") is not None:
            _tone(s["tone"])
    return _clean({"key": key, "title": title, "unit": unit, "kind": kind, "window": window,
                   "series": series, "limit": limit, "details": details})


def check(label: str, tone: str, line: str, *, at: str | None = None, details: str | None = None) -> dict[str, Any]:
    """Build a summary check with a tone and optional time and details."""
    return _clean({"label": label, "tone": _tone(tone), "line": line, "at": at, "details": details})


def event(at: str, what: str, *, tone: str | None = None, details: str | None = None) -> dict[str, Any]:
    """Build a timestamped activity entry for a summary."""
    return _clean({"at": at, "what": what, "tone": tone and _tone(tone), "details": details})


_WORST = {"broken": 0, "attention": 1, "idle": 2, "ok": 3}


def fact(label: str, value: Any, details: str | None = None) -> dict[str, Any]:
    """Pair a detail label and value with optional explanatory text."""
    return _clean({"label": label, "value": value, "details": details})


def action(key: str, label: str, *, plan: dict[str, Any] | None = None, form: str | None = None,
           ask_first: bool = True, undo: str | None = None, confirm_name: str | None = None,
           primary: bool = False) -> dict[str, Any]:
    """One action. plan: the POST /v1/plan body it sends (the console shows the plan, then the
    person confirms, then /v1/apply). form: a /v1/forms/ address to fill first instead.
    confirm_name: a name the person must type back before apply (removals)."""
    if (plan is None) == (form is None):
        raise ValueError("an action has either a plan body or a form")
    return _clean({"key": key, "label": label, "plan": plan, "form": form, "ask_first": ask_first,
                   "undo": undo, "confirm_name": confirm_name, "primary": primary or None})


def row(key: str, title: str, status: str, tone: str, *, open: str | None = None,
        action: dict[str, Any] | None = None, details: str | None = None, file: bool = False) -> dict[str, Any]:
    """open: the /v1/pages/ address of the row's detail page. file: on a files page, a file (not a folder or a way to
    another page): key is then the file's whole name, which Download sends."""
    return _clean({"key": key, "title": title, "status": status, "tone": _tone(tone), "open": open,
                   "action": action, "details": details, "file": file or None})


def field(key: str, label: str, kind: str = "text", *, choices: Iterable[Any] | None = None,
          required: bool = False, default: Any = None, help: str | None = None,
          allow_other: bool = False, pattern: str | None = None, suggest: str | None = None) -> dict[str, Any]:
    """choices: plain values or {value, label} pairs. allow_other: a choice field that also takes a typed value.

    suggest: a text built from the other fields, like "{environment}-{owner}-reports"; the console
    fills it into this field as they change, until the person types in the field themselves. Every
    {key} must name another field of the same form (form() checks it).
    """
    if kind not in FIELD_KINDS:
        raise ValueError(f"field kind must be one of {', '.join(FIELD_KINDS)}")
    opts = None
    if choices is not None:
        opts = [c if isinstance(c, dict) else {"value": c, "label": str(c)} for c in choices]
    return _clean({"key": key, "label": label, "kind": kind, "choices": opts, "required": required,
                   "default": default, "help": help, "allow_other": allow_other or None, "pattern": pattern,
                   "suggest": suggest})


# ------------------------------------------------------------ the parts of a files page

def _files_address(address: str) -> str:
    if not address.startswith(FILES_BASE):
        raise ValueError(f"a files button calls a {FILES_BASE} address, not {address!r}")
    return address


def sign_in(state: str, line: str, *, label: str | None = None) -> dict[str, Any]:
    """Whose sign-in the buttons use. needed: label is the button's text; signed-in: line says as whom."""
    if state not in SIGN_IN_STATES:
        raise ValueError(f"sign-in state must be one of {', '.join(SIGN_IN_STATES)}")
    if state == "needed" and not label:
        raise ValueError("a sign-in that is needed has a label for its button")
    return _clean({"state": state, "label": label, "line": line})


def upload(on: bool, line: str, *, part_bytes: int, max_bytes: int, label: str = "Upload",
           start: str = "/v1/files/upload/start", part: str = serve.PIECE_PATH,
           finish: str = "/v1/files/upload/finish", stop: str = "/v1/files/upload/stop",
           sum_header: str = serve.PIECE_SUM_HEADER) -> dict[str, Any]:
    """The Upload button. line: when off, why, and whom to ask. part_bytes: one piece, at most serve.MAX_PIECE, the
    largest the service takes. max_bytes: the largest file."""
    if not 1 <= part_bytes <= serve.MAX_PIECE:
        raise ValueError(f"part_bytes must be 1 to {serve.MAX_PIECE}, the largest piece the service takes")
    if max_bytes < 1:
        raise ValueError("max_bytes must be at least 1")
    return {"on": bool(on), "label": label, "line": line, "start": _files_address(start), "part": _files_address(part),
            "finish": _files_address(finish), "stop": _files_address(stop), "part_bytes": part_bytes,
            "max_bytes": max_bytes, "sum_header": sum_header}


def download(seconds: int, *, label: str = "Download", address: str = "/v1/files/download") -> dict[str, Any]:
    """The Download button of every row with file: true. seconds: how long a link lasts."""
    return {"label": label, "address": _files_address(address), "seconds": seconds}


# ------------------------------------------------------------ the kinds

def summary(title: str, line: str, cards: list[dict[str, Any]], bar: list[dict[str, Any]] | None = None, *,
            charts: list[dict[str, Any]] | None = None, checks: list[dict[str, Any]] | None = None,
            activity: list[dict[str, Any]] | None = None, example: bool = False) -> dict[str, Any]:
    """bar: an optional split bar, [{label, value, tone}]. checks are sent worst first, activity newest first."""
    checks = sorted(checks, key=lambda c: _WORST[c["tone"]]) if checks else None
    activity = sorted(activity, key=lambda a: a["at"], reverse=True) if activity else None
    return _clean({"contract": CONTRACT, "kind": "summary", "title": title, "line": line, "cards": cards, "bar": bar,
                   "charts": charts or None, "checks": checks, "activity": activity, "example": example or None})


def list_page(title: str, rows: list[dict[str, Any]], *, line: str | None = None, empty: str = "Nothing yet.",
              actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build a list page with rows, actions and a message for an empty list."""
    return _clean({"contract": CONTRACT, "kind": "list", "title": title, "line": line, "rows": rows,
                   "empty": empty, "actions": actions or []})


def detail(title: str, facts: list[dict[str, Any]], *, status: str | None = None, tone: str | None = None,
           history: list[dict[str, Any]] | None = None, actions: list[dict[str, Any]] | None = None,
           details: str | None = None) -> dict[str, Any]:
    """Build a detail page from facts and optional status, history and actions."""
    return _clean({"contract": CONTRACT, "kind": "detail", "title": title, "status": status,
                   "tone": tone and _tone(tone), "facts": facts, "history": history or [],
                   "actions": actions or [], "details": details})


def form(title: str, fields: list[dict[str, Any]], *, submit_label: str, plan: dict[str, Any],
         line: str | None = None) -> dict[str, Any]:
    """plan: the fixed part of the POST /v1/plan body; the console adds {"fields": {key: value}}."""
    keys = {f["key"] for f in fields}
    for f in fields:
        for ref in re.findall(r"{([a-z_][a-z0-9_]*)}", f.get("suggest") or ""):
            if ref not in keys or ref == f["key"]:
                raise ValueError(f"field {f['key']!r}: suggest names {ref!r}, which is not another field of this form")
    return _clean({"contract": CONTRACT, "kind": "form", "title": title, "line": line, "fields": fields,
                   "submit": {"label": submit_label, "plan": plan}})


def files(title: str, rows: list[dict[str, Any]], *, bucket: str, region: str, prefix: str, details: str, line: str,
          sign_in: dict[str, Any], upload: dict[str, Any], download: dict[str, Any], commands: list[dict[str, Any]],
          drive: dict[str, Any], note: str, not_yet: str, empty: str = "No files here.",
          commands_label: str = "Use commands instead", example: bool = False) -> dict[str, Any]:
    """One folder's files with its buttons. Build the parts with sign_in(), upload(), download() and row(file=True).

    prefix: the folder, "" for the top. commands: facts, drawn folded, each a copy box. drive: {label, line}.
    note: where files pass. not_yet: what the buttons do not do yet."""
    if sign_in["state"] == "needed" and upload["on"]:
        raise ValueError("upload is off until the person has signed in")
    return _clean({"contract": CONTRACT, "kind": "files", "title": title, "bucket": bucket, "region": region,
                   "prefix": prefix, "details": details, "sign_in": sign_in, "line": line, "rows": rows,
                   "empty": empty, "upload": upload, "download": download,
                   "commands": {"label": commands_label, "facts": commands}, "drive": drive, "note": note,
                   "not_yet": not_yet, "example": example or None})


# ------------------------------------------------------------ status, needs, agents

def status_line(tone: str, line: str, numbers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build the Now box line with up to four numbers."""
    numbers = numbers or []
    if len(numbers) > 4:
        raise ValueError("the Now box shows up to four numbers")
    return {"contract": CONTRACT, "tone": _tone(tone), "line": line, "numbers": numbers}


def choice(key: str, label: str, what: str) -> dict[str, Any]:
    """Describe one answer by key, display label and effect."""
    return {"key": key, "label": label, "what": what}


def need(id: str, title: str, why: str, *, choices: list[dict[str, Any]] | None = None,
         action: dict[str, Any] | None = None, own_words: bool = False, snooze: bool = True,
         undo: str | None = None, details: str | None = None, kind: str | None = None,
         button: str | None = None, tone: str | None = None) -> dict[str, Any]:
    """One Needs you item: one action, or 2 to 4 choices (the suggested one first, preselected). kind: the key of one of the kinds
    in the manifest's needs_you. button: the words of the button that opens the item on Home, a verb that says what is there ("Open"
    without it). tone: "broken" only for what does not work now, else "attention"."""
    if button is not None and not 0 < len(button.strip()) <= NEED_BUTTON:
        raise ValueError(f"a needs item's button has 1 to {NEED_BUTTON} characters")
    if tone is not None and tone not in NEED_TONES:
        raise ValueError("a needs item's tone is broken or attention")
    if kind is not None and not KIND.fullmatch(kind):
        raise ValueError("a kind is small letters, digits and hyphens, a letter first, at most 40")
    if choices is not None and not 2 <= len(choices) <= 4:
        raise ValueError("a needs item has 2 to 4 choices")
    if (choices is None) == (action is None):
        raise ValueError("a needs item has either choices or one action")
    d = _clean({"id": id, "kind": kind, "title": title, "why": why, "button": button, "tone": tone, "action": action, "own_words": own_words,
                "snooze": snooze, "undo": undo, "details": details})
    if choices is not None:
        d["choices"] = [{**c, "suggested": i == 0} for i, c in enumerate(choices)]
    return d


def agent(key: str, label: str, tone: str, *, last_run: str | None, next_run: str | None,
          count: dict[str, Any] | None = None, line: str | None = None) -> dict[str, Any]:
    """Build an agent row with run times, a tone and optional count and text."""
    return {"key": key, "label": label, "tone": _tone(tone), "last_run": last_run, "next_run": next_run,
            "count": count, "line": line}
