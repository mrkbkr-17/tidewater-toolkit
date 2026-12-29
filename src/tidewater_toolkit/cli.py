"""Command-line helpers every tool's CLI shares.

- every command takes --json (one JSON document on standard output), --settings FILE, --profile NAME
- dry run by default: a command shows its plan, and changes AWS only with --apply
- a removal asks for the resource's name typed back (--confirm NAME for scripts)
- exit codes: 0 ok, 1 refused or failed, 2 wrong usage, 3 differences found
"""

from __future__ import annotations

import argparse
import json
from typing import Any, TextIO

from tidewater_toolkit.hide import mask_text

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_DIFFERS = 0, 1, 2, 3


class Refused(ValueError):
    """A request that cannot become a plan. problems maps each field to what is wrong, in plain words."""

    def __init__(self, problems: dict[str, str]) -> None:
        self.problems = problems
        super().__init__("; ".join(f"{k}: {v}" for k, v in problems.items()))


class NoAws(Exception):
    """AWS could not be reached (no sign-in, expired sign-in, no network)."""


def common_arguments(settings_env: str) -> argparse.ArgumentParser:
    """The options every command takes; pass as parents=[...] to each subcommand."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print one JSON document")
    common.add_argument("--settings", metavar="FILE", help=f"settings file (TOML); default: ${settings_env}")
    common.add_argument("--profile", metavar="NAME", help="AWS profile to use")
    return common


def account(aws: Any, offline_hint: str = "") -> str:
    """The signed-in account ID, or NoAws with a plain message (never the error's details)."""
    try:
        return aws.account_id()
    except Exception as e:  # no credentials, expired sign-in, no network
        from .aws import sign_in_trouble
        hint = f", {offline_hint}" if offline_hint else ""
        words = sign_in_trouble(e)
        if words:
            raise NoAws(f"Could not reach AWS to find the account. {words}{f' ({offline_hint}.)' if offline_hint else ''}") from e
        raise NoAws(f"Could not reach AWS to find the account ({type(e).__name__}). Sign in{hint}.") from e


def emit(args: argparse.Namespace, out: TextIO, doc: dict[str, Any], text: str) -> int:
    """Print the JSON document with --json, otherwise the text for people."""
    if getattr(args, "json", False):
        out.write(json.dumps(doc, indent=2) + "\n")
    else:
        out.write(text.rstrip() + "\n")
    return EXIT_OK


def fail(args: argparse.Namespace, out: TextIO, err: TextIO, kind: str, message: str,
         problems: dict[str, str] | None = None) -> int:
    """Write JSON to out or plain errors to err and return EXIT_FAILED."""
    if getattr(args, "json", False):
        doc: dict[str, Any] = {"status": "error", "error": kind, "message": message}
        if problems:
            doc["problems"] = problems
        out.write(json.dumps(doc, indent=2) + "\n")
    else:
        if problems:
            err.write("Refused:\n" + "".join(f"  {k}: {v}\n" for k, v in problems.items()))
        else:
            err.write(f"Error ({kind}): {message}\n")
    return EXIT_FAILED


def apply_exit(status: str) -> int:
    """done -> 0, differs (made, but the read-back found differences) -> 3, anything else -> 1."""
    return {"done": EXIT_OK, "differs": EXIT_DIFFERS}.get(status, EXIT_FAILED)


def ask_typed_name(name: str, what: str, err: TextIO, inp: TextIO) -> str:
    """Ask for a name typed back before a removal. Returns what was typed ("" means stop)."""
    err.write(f"Type the {what} name to delete it ({name}), or press Enter to stop: ")
    err.flush()
    return (inp.readline() or "").strip()


def calls_text(calls: Any) -> list[str]:
    """A plan's calls as numbered lines: "  1. Operation: purpose"."""
    return [f"  {i}. {c.operation}: {mask_text(c.purpose)}" for i, c in enumerate(calls, 1)]


def result_text(result: Any) -> str:
    """An apply result (status, message, calls, differences) as lines for people."""
    lines = [f"Result: {result.status}. {result.message}"]
    for c in result.calls:
        state = "skipped" if c.get("skipped") else ("ok" if c["ok"] else f"failed ({c.get('error')})")
        if c.get("unknown"):
            state = f"no clear answer ({c.get('error')}): it may have been made, so look before trying again"
        lines.append(f"  {c['operation']}: {state}")
    for d in result.differences:
        lines.append(f"  differs: {d['setting']}")
    return "\n".join(lines)
