"""Scheduled runs: on this machine as a systemd user timer or a cron line, or in the cloud as a
small AWS Lambda function started by EventBridge Scheduler (runs while every machine is off).

Nothing here installs, starts or creates anything. Timer and cron text is returned (and written to
a folder when asked) with the commands that would install it. The cloud function is returned as
the exact calls that would set it up, for a preview; a tool's own setup makes them, after the
person's yes.

A run is daily at a time ("02:30") or every few minutes (every_minutes, a whole divisor of 60).
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any, Mapping, Sequence

from .files import make_folder, write_whole
from .plan import ACCOUNT_PLACEHOLDER, Call

# Where user-level installs put commands, so a timer or cron finds the tool without a full path.
USER_PATH = "{home}/.local/bin:/usr/local/bin:/usr/bin:/bin"
TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,60}$")
EVERY_MINUTES = (5, 10, 15, 20, 30, 60)
HANDLER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*\.[A-Za-z_][A-Za-z0-9_]*$")
TIMEZONE_RE = re.compile(r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+)*$")


def check_every(minutes: int) -> int:
    """Return minutes when it is one of EVERY_MINUTES, else raise ValueError."""
    if minutes not in EVERY_MINUTES:
        raise ValueError(f"every_minutes must be one of {', '.join(map(str, EVERY_MINUTES))}")
    return minutes


def _when(at: str | None, every_minutes: int | None) -> tuple[int, int] | int:
    """(hour, minute) for a daily run, or the minutes between runs. Exactly one must be given."""
    if (at is None) == (every_minutes is None):
        raise ValueError("give a daily time (at) or every_minutes, not both")
    return check_every(every_minutes) if every_minutes is not None else parse_time(at or "")


def parse_time(hhmm: str) -> tuple[int, int]:
    """Parse a daily clock time into integer hours and minutes or raise ValueError."""
    m = TIME_RE.fullmatch(hhmm or "")
    if not m:
        raise ValueError(f"{hhmm!r} is not a time like 02:30")
    return int(m.group(1)), int(m.group(2))


# A percent sign has a meaning of its own in both: systemd puts something in its place, and cron ends the command there.

def _for_systemd(text: str) -> str:
    return _one_line(text).replace("%", "%%")


def _one_line(text: str) -> str:
    """The text, or ValueError: a line break would start a line of its own in a unit file or a crontab."""
    if re.search(r"[\r\n\0]", text):
        raise ValueError("a scheduled run's command, description and files must each be one line")
    return text


def _systemd_command(command: Sequence[str]) -> str:
    """The command as ExecStart takes it. Plain words stay as they are. systemd reads quotes and backslashes in its
    own way, not as a shell does, and puts a variable in place of a dollar sign, also inside quotes."""
    def word(text: str) -> str:
        text = _for_systemd(text)
        if shlex.quote(text) == text:
            return text
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'").replace("$", "$$") + "'"
    return " ".join(map(word, command))


def _for_cron(text: str) -> str:
    return _one_line(text).replace("%", "\\%")


def _for_shell(path: str) -> str:
    """A path quoted for the shell, with ~/ as the home folder still."""
    return '"$HOME"/' + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


def systemd_units(name: str, command: Sequence[str], at: str | None, description: str,
                  environment_file: str | None = None, success_codes: Sequence[int] = (),
                  every_minutes: int | None = None) -> dict[str, str]:
    """{file name: text} for a systemd user service and its timer, daily at a time or every few
    minutes. Daily: Persistent=true runs a missed night when the machine is next on, and a random
    delay of up to ten minutes spreads load. Every few minutes: on the clock (:00, :15, ...), no
    delay, so a run's window is the minutes since the one before. When the machine's clock is set forward or
    back a run can be missed or come twice: a tool that must not miss anything starts from where its last run
    ended, not from the minutes between runs."""
    if not NAME_RE.fullmatch(name):
        raise ValueError("the unit name uses lowercase letters, digits and hyphens")
    when = _when(at, every_minutes)
    env = f"EnvironmentFile=-{_for_systemd(environment_file)}\n" if environment_file else ""
    if success_codes:  # for example "differences found": the run worked, the unit is not failed
        env += f"SuccessExitStatus={' '.join(str(c) for c in success_codes)}\n"
    path, description = USER_PATH.format(home="%h"), _for_systemd(description)
    service = (f"[Unit]\nDescription={description}\n\n"
               f"[Service]\nType=oneshot\nEnvironment=PATH={path}\n{env}"
               f"ExecStart=/usr/bin/env {_systemd_command(command)}\n")
    if isinstance(when, tuple):
        hour, minute = when
        timer = (f"[Unit]\nDescription={description} (daily)\n\n"
                 f"[Timer]\nOnCalendar=*-*-* {hour:02d}:{minute:02d}:00\nPersistent=true\n"
                 f"RandomizedDelaySec=600\n\n[Install]\nWantedBy=timers.target\n")
    else:
        calendar = "*-*-* *:00:00" if when == 60 else f"*-*-* *:00/{when}:00"
        timer = (f"[Unit]\nDescription={description} (every {when} minutes)\n\n"
                 f"[Timer]\nOnCalendar={calendar}\nAccuracySec=1s\n\n[Install]\nWantedBy=timers.target\n")
    return {f"{name}.service": service, f"{name}.timer": timer}


def service_unit(name: str, command: Sequence[str], description: str) -> dict[str, str]:
    """{file name: text} for a systemd user service that keeps a tool's /v1/ service running
    (restarted if it stops). Written out only, like the timer."""
    if not NAME_RE.fullmatch(name):
        raise ValueError("the unit name uses lowercase letters, digits and hyphens")
    path, description = USER_PATH.format(home="%h"), _for_systemd(description)
    text = (f"[Unit]\nDescription={description}\nAfter=network-online.target\n\n"
            f"[Service]\nType=simple\nEnvironment=PATH={path}\nExecStart=/usr/bin/env {_systemd_command(command)}\n"
            f"Restart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n")
    return {f"{name}.service": text}


def cron_line(command: Sequence[str], at: str | None, log_file: str | None = None,
              every_minutes: int | None = None) -> str:
    """Render a cron entry, daily at a time or every few minutes, optionally appending both output
    streams to a log, whose folder is made when it is not there."""
    when = _when(at, every_minutes)
    if isinstance(when, tuple):
        hour, minute = when
        spec = f"{minute} {hour} * * *"
    else:
        spec = "0 * * * *" if when == 60 else f"*/{when} * * * *"
    first = out = ""
    if log_file:
        # The shell opens the log before it starts the command, so without the log's folder the command would never run.
        folder = log_file.rpartition("/")[0]
        first = f"mkdir -p {_for_shell(folder)} && " if folder not in ("", "~") else ""
        out = f" >>{_for_shell(log_file)} 2>&1"
    path = USER_PATH.format(home="$HOME")
    return f'{spec} {_for_cron(first)}PATH="{path}" {_for_cron(shlex.join(command) + out)}\n'


def install_steps(name: str, kind: str) -> list[str]:
    """The commands a person runs to install what write_files wrote (one per line)."""
    if kind == "service":
        return ["mkdir -p ~/.config/systemd/user",
                f"cp {name}.service ~/.config/systemd/user/",
                "systemctl --user daemon-reload",
                f"systemctl --user enable --now {name}.service"]
    if kind == "systemd":
        return ["mkdir -p ~/.config/systemd/user",
                f"cp {name}.service {name}.timer ~/.config/systemd/user/",
                "systemctl --user daemon-reload",
                f"systemctl --user enable --now {name}.timer"]
    if kind == "function":
        return [f"Run the tool's setup with --apply to make the function {name} and its schedule (after your yes)"]
    return ["crontab -l > crontab.now", f"cat {name}.cron >> crontab.now", "crontab crontab.now"]


def write_files(folder: str | Path, files: dict[str, str]) -> list[Path]:
    """Create the folder, write the supplied files and return their paths. Each is saved whole or not at all; on a
    problem (files.NotSaved) the ones before it are there and the ones after it are not."""
    d = make_folder(Path(folder).expanduser())
    return [write_whole(d / fname, text) for fname, text in files.items()]


# ------------------------------------------------------------ the cloud function (AWS Lambda)

def schedule_expression(at: str | None = None, every_minutes: int | None = None) -> str:
    """EventBridge Scheduler's expression: "rate(15 minutes)", or "cron(30 2 * * ? *)" daily."""
    when = _when(at, every_minutes)
    if isinstance(when, tuple):
        hour, minute = when
        return f"cron({minute} {hour} * * ? *)"
    return "rate(1 hour)" if when == 60 else f"rate({when} minutes)"


def cloud_function(name: str, handler: str, *, region: str, function_role_arn: str, scheduler_role_arn: str,
                   bundle: str, at: str | None = None, every_minutes: int | None = None,
                   timezone: str = "UTC", event: Mapping[str, Any] | None = None,
                   environment: Mapping[str, str] | None = None, runtime: str = "python3.12",
                   memory_mb: int = 256, timeout_seconds: int = 300, tags: Mapping[str, str] | None = None,
                   account_id: str = ACCOUNT_PLACEHOLDER) -> list[Call]:
    """The exact calls that set up a small AWS Lambda function and the EventBridge Scheduler
    schedule that starts it (daily at a time, or every few minutes), for a preview. Nothing is
    called here.

    bundle: the zip of the tool and its kit (the function's code); the setup that makes these
    calls reads it, so the plan names the file rather than holding its bytes. The two roles are
    the setup's own: the function's (the tool's narrow permissions) and the scheduler's (may only
    start this function). environment: settings for the tool, never secrets (the function signs in
    with its role). event: what each run is given (for example {"apply": true}).
    """
    if not NAME_RE.fullmatch(name):
        raise ValueError("the function name uses lowercase letters, digits and hyphens")
    if not HANDLER_RE.fullmatch(handler):
        raise ValueError("handler is module.function, like tidewater_tool.function.handler")
    if not TIMEZONE_RE.fullmatch(timezone):
        raise ValueError(f"{timezone!r} is not a time zone name, like UTC or Europe/Paris")
    if not 128 <= memory_mb <= 10240 or not 3 <= timeout_seconds <= 900:
        raise ValueError("memory_mb must be 128 to 10240 and timeout_seconds 3 to 900 (Lambda's limits)")
    for key in (environment or {}):
        if re.search(r"(?i)secret|password|token|key$", key):
            raise ValueError(f"{key}: no secrets in the function's settings (it signs in with its role)")
    expression = schedule_expression(at, every_minutes)
    function_arn = f"arn:aws:lambda:{region}:{account_id}:function:{name}"
    create: dict[str, Any] = {
        "FunctionName": name, "Runtime": runtime, "Handler": handler, "Role": function_role_arn,
        "Code": {"ZipFile": f"file:{bundle}"}, "MemorySize": memory_mb, "Timeout": timeout_seconds,
        "Architectures": ["arm64"], "Publish": True,
        "Environment": {"Variables": dict(environment or {})},
        "Tags": dict(tags or {}),
    }
    target_input = "{}" if event is None else json.dumps(dict(event), sort_keys=True)
    schedule = {
        "Name": name, "ScheduleExpression": expression, "ScheduleExpressionTimezone": timezone,
        "FlexibleTimeWindow": {"Mode": "OFF"}, "State": "ENABLED",
        "Target": {"Arn": function_arn, "RoleArn": scheduler_role_arn, "Input": target_input,
                   "RetryPolicy": {"MaximumRetryAttempts": 0}},
    }
    every = f"daily at {at} ({timezone})" if at else f"every {every_minutes} minutes"
    return [
        Call("CreateFunction", create, f"Make the function {name} from {bundle}", "lambda"),
        Call("CreateSchedule", schedule, f"Start {name} {every}", "scheduler"),
    ]
