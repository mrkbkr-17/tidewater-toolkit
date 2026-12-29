"""Nightly runs: timer and cron text, never installed."""

import subprocess

import pytest
from tidewater_toolkit import schedule


def test_systemd_units():
    files = schedule.systemd_units("demo-check", ["demo", "check", "--settings", "/a b/s.toml"], "02:30",
                                   "Demo check", success_codes=(3,))
    service, timer = files["demo-check.service"], files["demo-check.timer"]
    assert "ExecStart=/usr/bin/env demo check --settings '/a b/s.toml'" in service
    assert "Environment=PATH=%h/.local/bin:" in service
    assert "SuccessExitStatus=3" in service and "Type=oneshot" in service
    assert "OnCalendar=*-*-* 02:30:00" in timer and "Persistent=true" in timer


def test_cron_and_steps(tmp_path):
    line = schedule.cron_line(["demo", "check"], "23:05", "/var/log/x.log")
    assert line.startswith('5 23 * * * mkdir -p /var/log && PATH="$HOME/.local/bin:') and line.endswith(" demo check >>/var/log/x.log 2>&1\n")
    assert schedule.cron_line(["d"], "01:00", "~/st/x.log").endswith(' d >>"$HOME"/st/x.log 2>&1\n')
    assert all("&&" not in s and ";" not in s for s in schedule.install_steps("demo-check", "cron"))
    written = schedule.write_files(tmp_path / "out", {"a.timer": "x"})
    assert written[0].read_text() == "x"


@pytest.mark.parametrize("log", ["~/state of things/50%/x.log", "{tmp}/new/folder/x.log", "~/x.log", "x.log"])
def test_the_cron_line_runs_when_the_logs_folder_is_not_there_yet(tmp_path, log):
    home = tmp_path / "home"
    home.mkdir()
    log = log.replace("{tmp}", str(tmp_path))
    line = schedule.cron_line(["echo", "it ran"], "02:30", log)
    # What cron gives its shell: all after the five times, with each \\% as a percent sign.
    command = line.split(" ", 5)[5].rstrip("\n").replace(r"\%", "%")
    for times in (1, 2):
        subprocess.run(["/bin/sh", "-c", command], cwd=home, env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, check=True, timeout=30)
        assert (home / log.removeprefix("~/")).read_text() == "it ran\n" * times
    assert "mkdir" not in schedule.cron_line(["d"], "02:30")


def test_a_percent_sign_stays_one_in_the_timer_the_service_and_cron():
    command = ["demo", "--settings", "/a/50%/s.toml"]
    timer = schedule.systemd_units("demo-check", command, "02:30", "Demo", environment_file="/a/50%/env")["demo-check.service"]
    assert "ExecStart=/usr/bin/env demo --settings /a/50%%/s.toml\n" in timer and "EnvironmentFile=-/a/50%%/env\n" in timer
    assert "Environment=PATH=%h/.local/bin:" in timer       # systemd's own mark for the home folder
    assert "ExecStart=/usr/bin/env demo --settings /a/50%%/s.toml\n" in schedule.service_unit("demo-serve", command, "Demo")["demo-serve.service"]
    assert schedule.cron_line(command, "02:30", "/a/50%/x.log").endswith(r" demo --settings /a/50\%/s.toml >>/a/50\%/x.log 2>&1" + "\n")


@pytest.mark.parametrize("bad", ["2:30", "24:00", "noon", ""])
def test_bad_times(bad):
    with pytest.raises(ValueError):
        schedule.parse_time(bad)


def test_every_few_minutes_timer_and_cron():
    files = schedule.systemd_units("demo-guard", ["demo", "guard"], None, "Demo guard", every_minutes=15)
    timer = files["demo-guard.timer"]
    assert "OnCalendar=*-*-* *:00/15:00" in timer and "RandomizedDelaySec" not in timer
    assert "every 15 minutes" in timer
    assert schedule.systemd_units("demo-guard", ["d"], None, "D", every_minutes=60)["demo-guard.timer"].count("*:00:00") == 1
    assert schedule.cron_line(["demo", "guard"], None, every_minutes=15).startswith("*/15 * * * * PATH=")
    assert schedule.cron_line(["d"], None, every_minutes=60).startswith("0 * * * * ")


@pytest.mark.parametrize("at, every", [(None, None), ("02:30", 15), (None, 7), (None, 0)])
def test_one_of_time_or_every(at, every):
    with pytest.raises(ValueError):
        schedule.cron_line(["d"], at, every_minutes=every)


def test_schedule_expression():
    assert schedule.schedule_expression(every_minutes=15) == "rate(15 minutes)"
    assert schedule.schedule_expression(every_minutes=60) == "rate(1 hour)"
    assert schedule.schedule_expression("02:30") == "cron(30 2 * * ? *)"


def _function(**over):
    kw = dict(region="eu-west-1", function_role_arn="arn:aws:iam::<account-id>:role/demo-fn",
              scheduler_role_arn="arn:aws:iam::<account-id>:role/demo-start", bundle="dist/demo.zip",
              every_minutes=15, event={"apply": True}, environment={"DEMO_REGIONS": "*"})
    kw.update(over)
    return schedule.cloud_function("demo-guard", "demo.function.handler", **kw)


def test_cloud_function_is_two_exact_calls_and_calls_nothing():
    create, sched = _function()
    assert (create.service, create.operation) == ("lambda", "CreateFunction")
    assert create.parameters["Code"] == {"ZipFile": "file:dist/demo.zip"}
    assert create.parameters["Environment"] == {"Variables": {"DEMO_REGIONS": "*"}}
    assert create.parameters["Timeout"] == 300 and create.parameters["Handler"] == "demo.function.handler"
    assert (sched.service, sched.operation) == ("scheduler", "CreateSchedule")
    p = sched.parameters
    assert p["ScheduleExpression"] == "rate(15 minutes)" and p["ScheduleExpressionTimezone"] == "UTC"
    assert p["Target"]["Arn"] == "arn:aws:lambda:eu-west-1:<account-id>:function:demo-guard"
    assert p["Target"]["Input"] == '{"apply": true}'
    assert "every 15 minutes" in sched.purpose
    daily = _function(every_minutes=None, at="02:30", timezone="Europe/Paris")[1]
    assert daily.parameters["ScheduleExpression"] == "cron(30 2 * * ? *)"
    assert daily.parameters["ScheduleExpressionTimezone"] == "Europe/Paris"
    assert schedule.install_steps("demo-guard", "function")[0].startswith("Run the tool's setup")


@pytest.mark.parametrize("over", [
    {"environment": {"DEMO_SECRET": "x"}}, {"environment": {"API_TOKEN": "x"}}, {"timeout_seconds": 901},
    {"timezone": "not a zone"}, {"memory_mb": 64},
])
def test_cloud_function_refuses(over):
    with pytest.raises(ValueError):
        _function(**over)


def test_systemd_gets_quotes_backslashes_and_dollar_signs_in_its_own_way():
    """systemd reads \\ and \' inside single quotes, and $$ as one dollar sign (systemd.service, "Command lines")."""
    command = ["demo", "/a/it's", "C:\\x y", "$HOME/50%", "plain"]
    line = "ExecStart=/usr/bin/env demo '/a/it\\'s' 'C:\\\\x y' '$$HOME/50%%' plain\n"
    assert line in schedule.service_unit("demo", command, "Demo")["demo.service"]
    assert line in schedule.systemd_units("demo", command, "02:30", "Demo")["demo.service"]


def test_a_line_break_cannot_add_a_line_to_a_unit_or_a_crontab():
    odd = "x\nExecStartPre=/bin/other"
    for write in (lambda: schedule.service_unit("demo", ["demo", odd], "Demo"),
                  lambda: schedule.service_unit("demo", ["demo"], odd),
                  lambda: schedule.systemd_units("demo", ["demo"], "02:30", odd),
                  lambda: schedule.systemd_units("demo", ["demo"], "02:30", "Demo", environment_file=odd),
                  lambda: schedule.cron_line(["demo", odd], "02:30"),
                  lambda: schedule.cron_line(["demo"], "02:30", log_file=odd)):
        with pytest.raises(ValueError, match="one line"):
            write()


def test_a_percent_sign_in_the_description_stays_one():
    files = schedule.systemd_units("demo", ["demo"], "02:30", "Demo 50%")
    assert all("Description=Demo 50%%" in text for text in files.values())
