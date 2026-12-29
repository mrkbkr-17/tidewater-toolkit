"""`console ensure`: the one installer step every tool shares (console plug-in contract, section 8b).

The free console is installed once; each tool plugs into it. This step:

1. makes the tool's token file if it is missing (a random shared secret, owner-only);
2. looks for the console at the configured address (`GET <console>/v1/console.json`);
3. when none answers and a start command is set (and found), starts the console and asks again;
4. writes the tool's plug-in file into the console's plug-ins folder
   (`<plugins_dir>/<id>.json`, written aside and renamed, owner-only), unless the same file is
   already there.

A console in a container on this machine (its port on 127.0.0.1, its settings folder mounted from
here) answers with its own path for the plug-ins folder, which is not a path on this machine. Then
the plug-in file goes to the local folder mounted into it: the setting (`TIDEWATER_CONSOLE_PLUGINS_DIR`
here), else `~/.config/tidewater-console/plugins.d` when it is there. The tool's token file is
outside the console's reach, so a copy is kept inside that folder (`tokens/<id>.token`, owner-only,
kept in step with the tool's file), and the plug-in file names it by the console's own path.

Whatever program listens at that address can answer, so its answer is not simply believed: it is asked directly (no
proxy, no redirect), and a folder it names is written to only when it is under the person's own settings (~/.config).
Any other folder has to be named by the person, with TIDEWATER_CONSOLE_PLUGINS_DIR.

Dry run by default: it reads and reports, and changes nothing until `apply=True`. Running it again
changes nothing. A console on another machine is not handled here: add the tool on that console's
own Operate > Services page.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePath, PurePosixPath
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

from . import files
from .serve import CONTRACT, is_loopback, make_token_file, read_token

CONSOLE_URL_ENV = "TIDEWATER_CONSOLE_URL"
PLUGINS_DIR_ENV = "TIDEWATER_CONSOLE_PLUGINS_DIR"
TOKENS_FOLDER = "tokens"  # inside the plug-ins folder, so a console in a container sees it too
DEFAULT_CONSOLE_URL = "http://127.0.0.1:21090"
DEFAULT_PLUGINS_DIR = "~/.config/tidewater-console/plugins.d"
OWN_SETTINGS = "~/.config"  # the only place where a console's answer alone may have a file written
# The free console's own command. Until its package is released, a machine without it gets the
# plain steps instead of an install.
DEFAULT_START_COMMAND = ("tidewater-console", "start")
START_WAIT_SECONDS = 20


class ConsoleError(ValueError):
    """A console answered, but not in a way this kit can work with (another contract, a bad answer)."""


@dataclass(frozen=True)
class PlugIn:
    """What the console needs to reach a tool: the plug-in file's content."""

    id: str
    base_url: str
    token_file: str
    manifest: str = "/v1/plugin.json"

    def to_dict(self) -> dict[str, str]:
        """Return the registration fields with the path the console reads."""
        return {"id": self.id, "base_url": self.base_url, "manifest": self.manifest, "token_file": self.token_file}


@dataclass
class Step:
    """One setup action, its state and optional explanation."""
    what: str
    state: str          # "ok" (already so), "would" (dry run), "done" (changed now), "needs" (a person), "failed"
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        """Return the action, state and detail for JSON output."""
        return {"what": self.what, "state": self.state, "detail": self.detail}


@dataclass
class EnsureResult:
    """The setup outcome with ordered steps and an optional registration path."""
    status: str                          # "done", "planned", "unchanged", "needs-console", "failed"
    console_url: str
    steps: list[Step] = field(default_factory=list)
    plug_in_file: str | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the outcome with each step converted to a plain dictionary."""
        return {"status": self.status, "console_url": self.console_url, "plug_in_file": self.plug_in_file,
                "message": self.message, "steps": [s.to_dict() for s in self.steps]}


def console_url(setting: str = "", environ: dict[str, str] | None = None) -> str:
    """The setting if given, else TIDEWATER_CONSOLE_URL, else the default local address."""
    env = os.environ if environ is None else environ
    url = (setting or env.get(CONSOLE_URL_ENV, "") or DEFAULT_CONSOLE_URL).rstrip("/")
    try:
        parts = urlsplit(url)
        usable = parts.scheme in ("http", "https") and bool(parts.hostname) and parts.port != 0   # .port raises too
    except ValueError:      # a bracket that is not closed, or a port that is not a number
        usable = False
    if not usable:
        raise ConsoleError(f"the console address must be http:// or https://, not {url!r}")
    return url


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        """Follow none: urllib then raises the redirect as an HTTPError."""
        return None


# The console is asked directly: a proxy from the environment would answer in its place, for 127.0.0.1 too.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects())


def _fetch_json(url: str, timeout: float = 3.0) -> dict[str, Any] | None:
    """The JSON at url, or None when nothing answers there."""
    try:
        with _DIRECT.open(url, timeout=timeout) as r:  # noqa: S310 (an address the person set)
            return json.loads(r.read(100_000).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise ConsoleError(f"{url} points to another address, which is not followed; "
                               "set the console's own address") from e
        return None
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        return None
    except (ValueError, http.client.HTTPException) as e:    # not JSON, or not even HTTP
        raise ConsoleError(f"something answers at {url}, but not with JSON") from e


def find_console(url: str, fetch: Callable[[str], dict[str, Any] | None] = _fetch_json) -> dict[str, Any] | None:
    """The console's answer ({contract, version, plugins_dir}), or None when no console answers."""
    try:
        info = fetch(f"{url}/v1/console.json")
    except urllib.error.HTTPError:
        info = None
    if info is None:
        return None
    if not isinstance(info, dict) or info.get("contract") != CONTRACT:
        got = info.get("contract") if isinstance(info, dict) else None
        raise ConsoleError(f"the console at {url} speaks contract {got!r}; this tool speaks {CONTRACT!r}")
    return info


def plug_in_text(plug_in: PlugIn) -> str:
    """Render the registration as indented JSON with a final newline."""
    return json.dumps(plug_in.to_dict(), indent=2) + "\n"


def local_plugins_dir(setting: str = "", environ: dict[str, str] | None = None) -> str:
    """The plug-ins folder on this machine when set (the setting, else TIDEWATER_CONSOLE_PLUGINS_DIR); "" if not."""
    env = os.environ if environ is None else environ
    return (setting or env.get(PLUGINS_DIR_ENV, "")).strip()


@dataclass(frozen=True)
class Folders:
    """Where the plug-in file goes. local: the folder on this machine; console: the same folder as the
    console sees it. They differ when the console runs in a container with the folder mounted."""

    local: Path
    console: PurePath

    @property
    def in_container(self) -> bool:
        """Report whether the local and console paths differ."""
        return str(self.local) != str(self.console)


def plug_in_folders(info: dict[str, Any], setting: str = "") -> Folders | None:
    """The console's plug-ins folder here and as it sees it; None when the person has to name it (setting): it is not
    on this machine, or it is outside their own settings."""
    reported = str(info.get("plugins_dir") or DEFAULT_PLUGINS_DIR)
    console = PurePosixPath(reported) if reported.startswith("/") else PurePath(Path(reported).expanduser())
    if setting:
        return Folders(Path(setting).expanduser(), console)
    here = Path(reported).expanduser()
    if _under_own_settings(here):
        if here.is_dir() or _can_make(here):  # a console on this machine (its folder may not be made yet)
            return Folders(here, console)
    elif here.is_dir():  # it is here, but only the person can say that it is the right one
        return None
    default = Path(DEFAULT_PLUGINS_DIR).expanduser()
    if default.is_dir():  # a console in a container, its settings folder mounted from here
        return Folders(default, console)
    return None


def _under_own_settings(folder: Path) -> bool:
    """Whether a folder is inside the person's own settings. One with .. in it is not: it can lead out again."""
    return ".." not in folder.parts and folder != Path(OWN_SETTINGS).expanduser() and \
        folder.is_relative_to(Path(OWN_SETTINGS).expanduser())


def _can_make(folder: Path) -> bool:
    """True when the nearest folder above that exists here is one this user may write in (not /)."""
    for above in folder.parents:
        if above.exists():
            return above != Path(above.anchor) and above.is_dir() and os.access(above, os.W_OK)
    return False


def token_copy(folders: Folders, plug_in: PlugIn) -> tuple[Path, str]:
    """The console's copy of the token: (the path here, the path the console reads)."""
    name = f"{plug_in.id}.token"
    return folders.local / TOKENS_FOLDER / name, str(folders.console / TOKENS_FOLDER / name)


def write_token_copy(source: Path, target: Path) -> None:
    """Copy the token aside, then rename; owner-only file in an owner-only folder. Never printed."""
    files.make_folder(target.parent, 0o700, "the console's token folder")
    os.chmod(target.parent, 0o700)
    files.write_whole(target, source.read_bytes(), mode=0o600, what="the console's copy of the token")


def write_plug_in(folder: Path, plug_in: PlugIn) -> Path:
    """Write <folder>/<id>.json owner-only: aside first, then renamed, so the console never reads half a file."""
    files.make_folder(folder, 0o700, "the console's plug-ins folder")
    return files.write_whole(folder / f"{plug_in.id}.json", plug_in_text(plug_in), mode=0o600, what="the plug-in file")


def _token_problem(token: Path) -> str | None:
    """Why the tool would refuse this token file when it starts, in plain words; None when it would take it."""
    try:
        read_token(token)
    except OSError as e:
        return f"the token file {token} cannot be read ({files.reason(e)})"
    except UnicodeDecodeError:
        return f"the token file {token} is not text"
    except ValueError as e:
        return str(e)
    return None


def start_console(command: Sequence[str]) -> str | None:
    """Start the console with its own command. None when started; else why not, in plain words."""
    if not command:
        return "no start command is set"
    if shutil.which(command[0]) is None:
        return f"the free console's command ({command[0]}) is not installed on this machine"
    try:
        done = subprocess.run(list(command), capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"the console's start command did not finish ({type(e).__name__})"
    if done.returncode != 0:
        return f"the console's start command ended with exit {done.returncode}"
    return None


def ensure(plug_in: PlugIn, url: str, apply: bool = False, start_command: Sequence[str] = DEFAULT_START_COMMAND,
           fetch: Callable[[str], dict[str, Any] | None] = _fetch_json,
           start: Callable[[Sequence[str]], str | None] = start_console,
           wait_seconds: float = START_WAIT_SECONDS, sleep: Callable[[float], None] = time.sleep,
           plugins_dir: str | None = None) -> EnsureResult:
    """Set the console up if it is missing, then plug the tool in. Dry run unless apply.

    plugins_dir: the console's plug-ins folder on this machine; default TIDEWATER_CONSOLE_PLUGINS_DIR,
    else found from the console's answer (see the module's notes on a console in a container)."""
    result = EnsureResult("planned", url)
    changed = False

    token = Path(plug_in.token_file).expanduser()
    if token.exists():
        problem = _token_problem(token)
        if problem:  # said now, as the tool would not start with it
            result.steps.append(Step("token file", "failed", problem))
            result.status = "failed"
            result.message = "The token file cannot be used, so nothing was changed. Fix it, or delete it to get a new one, then run this again."
            return result
        result.steps.append(Step("token file", "ok", f"{token} is there"))
    elif apply:
        make_token_file(token)
        changed = True
        result.steps.append(Step("token file", "done", f"made {token} (owner-only)"))
    else:
        result.steps.append(Step("token file", "would", f"make {token} (a random secret, owner-only)"))

    info = find_console(url, fetch)
    if info is None:
        how = " ".join(start_command) if start_command else ""
        if not apply:
            result.steps.append(Step("console", "would",
                                     f"no console answers at {url}; start it with: {how}" if how else
                                     f"no console answers at {url}"))
            result.steps.append(Step("plug-in file", "would", "write it once the console answers"))
            result.message = "Dry run: nothing changed. Add --apply to do this."
            return result
        why = start(start_command)
        if why is None:
            waited = 0.0
            while info is None and waited < wait_seconds:
                sleep(1.0)
                waited += 1.0
                info = find_console(url, fetch)
            if info is None:
                why = f"the console was started but does not answer at {url} yet"
        if info is None:
            result.steps.append(Step("console", "needs", why or ""))
            result.status = "needs-console"
            result.message = (f"No console at {url}: {why}. Install the free console (package tidewater-console) "
                              f"and start it, or set the console address, then run this again.")
            return result
        changed = True
        result.steps.append(Step("console", "done", f"started; it answers at {url}"))
    else:
        result.steps.append(Step("console", "ok", f"version {info.get('version', '?')} answers at {url}"))

    host = urlsplit(url).hostname or ""
    if not is_loopback(host):
        result.steps.append(Step("plug-in file", "needs",
                                 "the console is on another machine: add the tool on its Operate > Services page"))
        result.status = "needs-console"
        result.message = "The console is on another machine; add this tool there (Operate > Services)."
        return result

    folders = plug_in_folders(info, local_plugins_dir(plugins_dir or ""))
    if folders is None:
        result.steps.append(Step("plug-in file", "needs",
                                 f"the console's folder ({info.get('plugins_dir')}) is not among your own settings "
                                 f"({OWN_SETTINGS}) on this machine; set {PLUGINS_DIR_ENV} to the folder the console uses"))
        result.status = "needs-console"
        result.message = (f"The console keeps its plug-ins in another place: set {PLUGINS_DIR_ENV} to that folder on this "
                          f"machine (for a console in a container, the one mounted into it), then run this again.")
        return result
    folder = folders.local
    target = folder / f"{plug_in.id}.json"
    result.plug_in_file = str(target)

    if folders.in_container:
        copy_here, copy_there = token_copy(folders, plug_in)
        plug_in = replace(plug_in, token_file=copy_there)
        same = token.exists() and copy_here.exists() and copy_here.read_bytes() == token.read_bytes()
        if same:
            result.steps.append(Step("token for the console", "ok", f"{copy_here} is in step"))
        elif apply:
            had = copy_here.exists()
            write_token_copy(token, copy_here)
            changed = True
            result.steps.append(Step("token for the console", "done",
                                     f"{'renewed' if had else 'copied'} to {copy_here} (owner-only); "
                                     f"the console reads it as {copy_there}"))
        else:
            result.steps.append(Step("token for the console", "would",
                                     f"copy the token to {copy_here} (owner-only); the console reads it as {copy_there}"))
    current = target.read_text(encoding="utf-8") if target.exists() else None
    if current == plug_in_text(plug_in):
        result.steps.append(Step("plug-in file", "ok", f"{target} is already there"))
    elif apply:
        write_plug_in(folder, plug_in)
        changed = True
        result.steps.append(Step("plug-in file", "done",
                                 f"{'replaced' if current is not None else 'wrote'} {target}; the console picks it up"))
    else:
        result.steps.append(Step("plug-in file", "would",
                                 f"{'replace' if current is not None else 'write'} {target}"))

    if apply:
        result.status = "done" if changed else "unchanged"
        result.message = "Done." if changed else "Already set up: nothing changed."
    else:
        pending = any(s.state == "would" for s in result.steps)
        result.status = "planned" if pending else "unchanged"
        result.message = ("Dry run: nothing changed. Add --apply to do this." if pending
                          else "Already set up: nothing to do.")
    return result


def steps_text(result: EnsureResult) -> str:
    """Format the console address, steps and final message for people."""
    marks = {"ok": "already so", "would": "dry run", "done": "done", "needs": "needs you", "failed": "failed"}
    lines = [f"Console: {result.console_url}"]
    lines += [f"  {s.what} ({marks.get(s.state, s.state)}): {s.detail}" for s in result.steps]
    lines.append(result.message)
    return "\n".join(lines)
