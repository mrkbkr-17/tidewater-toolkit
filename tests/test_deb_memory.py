"""The memory limit of a tool's service: its numbers, and the words when it was the limit that stopped the service.
Offline; that systemd really stops, says and starts again was tried by hand (docs/deb-packages.md, "Memory limit")."""

import os
import subprocess

import pytest

from test_deb import PROJECT, TABLE, folder, write  # noqa: F401
from tidewater_toolkit import deb

MEMORY = "\n[tool.tidewater.deb.memory]\n"


def unit(tool):
    return deb.render("service", deb.values(tool)).splitlines()


def test_every_service_has_a_limit(folder):  # noqa: F811
    lines = unit(deb.load(folder))
    assert "MemoryHigh=1000M" in lines and "MemoryMax=1G" in lines
    assert lines.index("[Service]") < lines.index("MemoryHigh=1000M") < lines.index("[Install]")
    assert "slowed above 1000M, stopped and started again at 1G" in deb.plan(deb.load(folder))


@pytest.mark.parametrize("given, high, top", [('max = "4G"', "4072M", "4G"), ('high = "384M"\nmax = "400M"', "384M", "400M"),
                                              ('high = "900M"', "900M", "1G")])
def test_a_tool_gives_its_own(folder, given, high, top):  # noqa: F811
    lines = unit(write(folder, PROJECT + TABLE + MEMORY + given + "\n"))
    assert f"MemoryHigh={high}" in lines and f"MemoryMax={top}" in lines
    assert sum(line.startswith("Memory") for line in lines) == 2


@pytest.mark.parametrize("given, words", [
    ('max = "lots"', "max: a whole number with M or G"),
    ('max = "0G"', "max: a whole number with M or G"),
    ('max = "1G\\nUser=root"', "max: a whole number with M or G"),
    ('high = "50%"', "high: a whole number with M or G"),
    ('max = "64M"', "max: at least 128M"),
    ('high = "2G"', "must be lower than max"),
    ('maximum = "1G"', "maximum: unknown setting"),
    ("max = 1024", "expected dict of text"),
])
def test_a_wrong_limit_is_refused(folder, given, words):  # noqa: F811
    with pytest.raises(deb.DebError, match=words):
        write(folder, PROJECT + TABLE + MEMORY + given + "\n")


def test_an_owners_own_limit_stays_through_an_update(folder):  # noqa: F811
    """systemctl edit writes /etc/systemd/system/<service>.d: the package ships nothing there and its scripts leave it alone."""
    tool = deb.load(folder)
    deb.stage(tool, folder, folder / "root", when=0)
    assert not (folder / "root/etc").exists() and not list(folder.rglob("*.service.d"))
    for name in deb.SCRIPTS:
        text = deb.render(name, deb.values(tool))
        assert "service.d" not in text and "/etc/systemd" not in text and "systemctl revert" not in text


@pytest.fixture
def note(tmp_path, folder):  # noqa: F811
    """The shipped script with this machine's /proc, /sys and systemd-notify swapped for folders here."""
    group, run = tmp_path / "sys/demo", tmp_path / "run"
    group.mkdir(parents=True)
    run.mkdir()
    (tmp_path / "cgroup").write_text("0::/demo\n")
    (group / "memory.max").write_text("1073741824\n")
    text = deb.render("memory-note", deb.values(deb.load(folder)))
    for old, new in (("/proc/self/cgroup", f"{tmp_path}/cgroup"), ("/sys/fs/cgroup", f"{tmp_path}/sys")):
        assert old in text
        text = text.replace(old, new)
    (tmp_path / "note").write_text(text)
    (tmp_path / "systemd-notify").write_text(f'#!/bin/sh\necho "$1" >"{tmp_path}/status"\n')
    (tmp_path / "systemd-notify").chmod(0o755)

    def call(word, result="", oom=0):
        (group / "memory.events").write_text(f"low 0\nhigh 9\nmax 7\noom {oom}\noom_kill 1\n")
        (tmp_path / "status").unlink(missing_ok=True)
        done = subprocess.run(["sh", tmp_path / "note", word], capture_output=True, text=True, check=True, env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}", "RUNTIME_DIRECTORY": str(run), "SERVICE_RESULT": result})
        status = tmp_path / "status"
        return done.stderr, status.read_text() if status.exists() else ""
    return call


def test_the_log_and_the_status_say_it_was_the_limit(note):
    log, _ = note("stopped", "oom-kill", oom=1)
    assert "tidewater-demo was stopped because it reached its memory limit of 1024 MB (MemoryMax)" in log
    assert "sudo systemctl edit tidewater-demo" in log
    log, status = note("started")
    assert "Started again after it reached its memory limit of 1024 MB (MemoryMax) at 20" in log
    assert status.startswith("--status=Started again after it reached its memory limit")
    # The next stop for another reason ends it.
    assert note("stopped", "success", oom=0) == ("", "") and note("started") == ("", "")


@pytest.mark.parametrize("result, oom", [("success", 0), ("exit-code", 0), ("oom-kill", 0)])
def test_any_other_stop_is_not_called_the_limit(note, result, oom):
    """The last one: the whole computer ran out of memory, not this service's limit."""
    assert note("stopped", result, oom) == ("", "") and note("started") == ("", "")
