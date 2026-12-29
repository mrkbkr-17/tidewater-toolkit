"""A second service and its socket in one package ([tool.tidewater.deb.on_demand]): the unit files, the install
scripts, and what is refused. Offline: nothing is installed or started; the system's programs are stand-ins."""

import json
import re
import subprocess

import pytest

from tidewater_toolkit import deb
from test_deb import PROJECT, TABLE, write

NAME = "tidewater-demo-sample"
SERVICE = """# A made-up sample copy.
[Unit]
Description=Made-up sample copy

[Service]
ExecStart=/opt/tidewater/demo/bin/tw-demo serve
DynamicUser=yes
RuntimeDirectory=tidewater-demo-sample
"""
SOCKET = """[Unit]
Description=Made-up sample copy: starts when someone opens it

[Socket]
ListenStream=21190

[Install]
WantedBy=sockets.target
"""
SECOND = f"""
[tool.tidewater.deb.on_demand]
service = "packaging/{NAME}.service"
socket = "packaging/{NAME}.socket"
"""


@pytest.fixture
def folder(tmp_path):
    here = tmp_path / "tool"
    (here / "packaging").mkdir(parents=True)
    (here / f"packaging/{NAME}.service").write_text(SERVICE)
    (here / f"packaging/{NAME}.socket").write_text(SOCKET)
    return here


def scripts(tool):
    return {name: deb.render(name, deb.values(tool)) for name in deb.SCRIPTS}


def test_both_unit_files_are_shipped_as_they_are(folder):
    tool = write(folder, PROJECT + TABLE + SECOND)
    deb.stage(tool, folder, folder / "root", when=0)
    units = folder / "root/usr/lib/systemd/system"
    assert sorted(p.name for p in units.iterdir()) == [f"{NAME}.service", f"{NAME}.socket", "tidewater-demo.service"]
    assert (units / f"{NAME}.service").read_text() == SERVICE and (units / f"{NAME}.socket").read_text() == SOCKET
    assert f"On demand  {NAME}.service, started by {NAME}.socket" in deb.plan(tool)


def test_a_package_with_one_service_has_nothing_of_it(folder):
    one = write(folder, PROJECT + TABLE)
    deb.stage(one, folder, folder / "root", when=0)
    assert [p.name for p in (folder / "root/usr/lib/systemd/system").iterdir()] == ["tidewater-demo.service"]
    assert "On demand" not in deb.plan(one)
    with_second = scripts(write(folder, PROJECT + TABLE + SECOND))
    for name, text in scripts(one).items():
        assert "socket" not in text and "@second" not in text and "@end" not in text, name
        # The second service only adds lines: without them the script is the one-service script.
        added = [line for line in with_second[name].splitlines() if line not in text.splitlines()]
        assert added and all(NAME in line or line.strip().startswith("#") for line in added), name


@pytest.mark.parametrize("name, args, asked", [
    ("postinst", ["configure", ""], [
        "helper unmask tidewater-demo.service", "helper --quiet was-enabled tidewater-demo.service",
        "helper enable tidewater-demo.service", f"helper unmask {NAME}.socket",
        f"helper --quiet was-enabled {NAME}.socket", f"helper enable {NAME}.socket",
        "invoke start tidewater-demo.service", f"invoke start {NAME}.socket"]),
    ("prerm", ["remove"], ["invoke stop tidewater-demo.service", f"invoke stop {NAME}.socket {NAME}.service"]),
    ("prerm", ["upgrade", "1.2.4"], ["invoke stop tidewater-demo.service", f"invoke stop {NAME}.socket {NAME}.service"]),
    ("postrm", ["remove"], []),
    ("postrm", ["purge"], ["helper purge tidewater-demo.service", f"helper purge {NAME}.socket"]),
])
@pytest.mark.parametrize("works", [True, False])
def test_what_each_script_asks_of_systemd(folder, tmp_path, name, args, asked, works):
    """Run for real with stand-ins. When systemd refuses the socket (its port is taken, say), the script still ends well."""
    log, bin_ = tmp_path / "log", tmp_path / "bin"
    bin_.mkdir()
    log.write_text("")
    for program in ("runuser", "getent", "adduser", "install", "mkdir", "systemctl"):
        (bin_ / program).write_text("#!/bin/sh\nexit 0\n")
    for program in ("helper", "invoke"):
        (bin_ / f"deb-systemd-{program}").write_text(
            f'#!/bin/sh\necho "{program} $*" >>"{log}"\n'
            + ("" if works else 'case "$*" in *was-enabled*) exit 0 ;; *.socket*) exit 1 ;; esac\n'))
    for path in bin_.iterdir():
        path.chmod(0o755)
    # What the stand-in install would have made: the script then looks at the modes of these two.
    for path in ("run/systemd/system", "etc/tidewater/demo", "var/lib/tidewater/demo"):
        (tmp_path / path).mkdir(parents=True)
    text = scripts(write(folder, PROJECT + TABLE + SECOND))[name]
    for path in ("/etc/tidewater", "/var/lib/tidewater", "/opt/tidewater", "/usr/share/tidewater", "/run/systemd"):
        text = text.replace(path, f"{tmp_path}{path}")
    done = subprocess.run(["sh", "-s", "--", *args], input=text, text=True, capture_output=True, timeout=60,
                          env={"PATH": f"{bin_}:/usr/bin:/bin"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert log.read_text().splitlines() == asked


@pytest.mark.parametrize("key, old, new, words", [
    ("service", "DynamicUser=yes\n", "", "DynamicUser=yes is needed"),
    ("service", "DynamicUser=yes", "DynamicUser=yes\nDynamicUser=no", "DynamicUser=yes is needed, once"),
    ("service", "DynamicUser=yes", "DynamicUser=yes\nUser = tidewater", "no User="),
    ("service", "RuntimeDirectory=", "StateDirectory=", "no StateDirectory="),
    ("service", "ExecStart=/opt/tidewater/demo/bin/tw-demo serve\n", "", "ExecStart is needed"),
    ("service", "ExecStart=/opt", "ExecStart=+/opt", "one of the package's commands"),
    ("service", "DynamicUser=yes", "DynamicUser=yes\nExecStartPre=/bin/sh -c id", "ExecStartPre must start one of"),
    ("service", "tw-demo serve", "tw-demo \\\n serve", "on one line"),
    ("socket", "ListenStream=21190\n", "", "listens nowhere"),
    ("socket", "ListenStream=21190", "ListenStream=21190\nExecStartPre=/bin/true", "no ExecStartPre="),
    ("socket", "ListenStream=21190", "ListenStream=21190\nService=tidewater-demo.service", "no Service="),
    ("socket", "WantedBy=sockets.target", "", "WantedBy=sockets.target is needed"),
])
def test_a_unit_file_that_would_leave_something_behind_is_refused(folder, key, old, new, words):
    path = folder / f"packaging/{NAME}.{key}"
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new))
    with pytest.raises(deb.DebError, match=re.escape(words)):
        write(folder, PROJECT + TABLE + SECOND)


@pytest.mark.parametrize("lines, words", [
    ({"service": f"packaging/{NAME}.service"}, "socket is needed"),
    ({"service": f"packaging/{NAME}.service", "socket": "gone.socket"}, "socket: no file"),
    ({"service": f"packaging/{NAME}.service", "socket": f"../tool/../{NAME}.socket"}, "socket: no file"),
    ({"service": f"packaging/{NAME}.service", "socket": f"packaging/{NAME}.service"}, "socket: the file must be named"),
    ({"service": "other.service", "socket": f"packaging/{NAME}.socket"}, "named like tidewater-demo-sample.service"),
    ({"service": f"packaging/{NAME}.service", "socket": "tidewater-demo-two.socket"}, "the same name"),
    ({"service": f"packaging/{NAME}.service", "socket": f"packaging/{NAME}.socket", "user": "x"}, "user: unknown setting"),
])
def test_a_wrong_table_is_refused(folder, lines, words):
    (folder.parent / f"{NAME}.socket").write_text(SOCKET)
    (folder / "other.service").write_text(SERVICE)
    (folder / "tidewater-demo-two.socket").write_text(SOCKET)
    table = "".join(f"{key} = {json.dumps(value)}\n" for key, value in lines.items())
    with pytest.raises(deb.DebError, match=words):
        write(folder, PROJECT + TABLE + "\n[tool.tidewater.deb.on_demand]\n" + table)
