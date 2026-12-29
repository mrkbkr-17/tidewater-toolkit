"""The Debian kit: what the package holds and what it refuses. Offline: nothing is built or installed here;
docs/deb-packages.md says how the real build and install were tried."""

import gzip
import json
from pathlib import Path
import re
import subprocess

import pytest

from tidewater_toolkit import console, deb

PROJECT = """[project]
name = "tidewater-demo"
version = "1.2.3"
description = "Shows how a tool is packaged, with a description long enough that it has to go over two lines"
license = "Apache-2.0"

[project.scripts]
tw-demo = "tidewater_demo.cli:main"
tw-demo-image = "tidewater_demo.image:main"
"""
TABLE = """
[tool.tidewater.deb]
summary = "Made-up tool"
maintainer = "Example Packager <packages@example.com>"
commands = ["tw-demo"]
serve = ["tw-demo", "serve", "--settings={etc}/settings.toml"]
environment = { DEMO_STATE = "{data}/state" }
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "pyproject.toml").write_text(PROJECT + TABLE)
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n")
    return tmp_path


@pytest.fixture
def root(folder):
    out = folder / "root"
    deb.stage(deb.load(folder), folder, out, when=0, revision="2")
    return out


def test_the_layout(root):
    assert (root / "usr/bin/tw-demo").readlink() == Path("/opt/tidewater/demo/bin/tw-demo")
    assert not (root / "usr/bin/tw-demo-image").exists()
    assert (root / "opt/tidewater/demo/bin/tw-demo").read_text().startswith(
        "#!/opt/tidewater/demo/python/bin/python3 -IBu\n")
    assert not (root / "etc").exists()  # made at install, so an upgrade never asks about a changed file
    log = gzip.decompress((root / "usr/share/doc/tidewater-demo/changelog.Debian.gz").read_bytes()).decode()
    assert log.startswith("tidewater-demo (1.2.3-2) stable;")


def test_the_service(root):
    unit = (root / "usr/lib/systemd/system/tidewater-demo.service").read_text()
    assert "ExecStart=/opt/tidewater/demo/bin/tw-demo serve --settings=/etc/tidewater/demo/settings.toml\n" in unit
    assert "User=tidewater\n" in unit
    env = (root / "opt/tidewater/demo/service.env").read_text().splitlines()
    assert 'HOME="/var/lib/tidewater/demo"' in env
    assert 'DEMO_STATE="/var/lib/tidewater/demo/state"' in env
    assert 'TIDEWATER_TAGS_FILE="/etc/tidewater/tags/tags.toml"' in env


def test_a_starter_settings_file_comes_from_the_repository(folder):
    (folder / "start.toml").write_text("region = 1\n")
    (folder / "pyproject.toml").write_text(PROJECT + TABLE + 'settings = "start.toml"\n')
    deb.stage(deb.load(folder), folder, folder / "root", when=0)
    assert (folder / "root/opt/tidewater/demo/settings.toml").read_text() == "region = 1\n"


@pytest.mark.parametrize("name", deb.SCRIPTS)
def test_the_install_scripts_are_valid_shell(folder, name):
    text = deb.render(name, deb.values(deb.load(folder)))
    assert not re.search("@[A-Z]+@", text)
    subprocess.run(["sh", "-n"], input=text, text=True, check=True)


def test_only_purge_deletes_settings_and_data(folder):
    v = deb.values(deb.load(folder))
    before, purge = deb.render("postrm", v).split('if [ "$1" = purge ]; then\n    if command')
    assert "rm -rf /etc/tidewater/demo /var/lib/tidewater/demo /var/lib/tidewater/people/demo\n" in purge
    # Before purge, the only files removed are an older version's plug-in file and its record.
    allowed = {'*) as_tidewater rm -f "$plugins/$old.json" || true ;;', 'as_tidewater rm -f "$record"'}
    for text in (deb.render("prerm", v), deb.render("postinst", v)):
        assert all(line.strip() in allowed for line in text.splitlines() if re.search(r"\brm ", line))
    # Before purge, only the plug-in file goes (on remove), and only for a tool that has one.
    assert [line.strip() for line in before.splitlines() if "rm " in line] == [
        'env -i PATH="$PATH" runuser -u tidewater -- rm -f "/etc/tidewater/console/plugins.d/$1.json" || true']


def test_the_nfpm_file(folder):
    tool = deb.load(folder)
    lines = deb.nfpm_config(tool, "arm64", folder / "root", folder / "scripts", "2").splitlines()
    found = dict(line.split(": ", 1) for line in lines if ": " in line and not line.startswith(("#", " ")))
    assert (json.loads(found["name"]), json.loads(found["arch"])) == ("tidewater-demo", "arm64")
    assert (json.loads(found["version"]), json.loads(found["release"])) == ("1.2.3", "2")
    assert "adduser" in json.loads(found["depends"])
    description = json.loads(found["description"]).splitlines()
    assert description[0] == "Made-up tool" and len(description) == 3


def test_requirements_split_into_index_and_source():
    index, source = deb.split_requirements(
        "# made by uv\nboto3==1.2 \\\n    --hash=sha256:aa\n    # via demo\n"
        "tidewater-toolkit @ git+https://example.com/kit.git@abc\n    # via demo\njmespath[x]==1 ; python_version > '3'\n")
    assert index == "boto3==1.2 \\\n    --hash=sha256:aa\n    # via demo\njmespath[x]==1 ; python_version > '3'\n"
    assert source == ["tidewater-toolkit @ git+https://example.com/kit.git@abc"]


def test_a_file_that_names_the_build_folder_is_refused(folder, root):
    tool = deb.load(folder)
    deb._finish(tool, folder)
    assert (root / "opt/tidewater/demo/bin/tw-demo").stat().st_mode & 0o777 == 0o755
    assert (root / "opt/tidewater/demo/service.env").stat().st_mode & 0o777 == 0o644
    (root / "opt/tidewater/demo/leak").write_text(f"made in {folder}")
    with pytest.raises(deb.DebError, match="names the build folder"):
        deb._finish(tool, folder)


@pytest.mark.parametrize("old, new, words", [
    ('summary = "Made-up tool"', "", "summary is needed"),
    ('summary = "Made-up tool"', f'summary = "{"x" * 81}"', "at most 80"),
    ('summary = "Made-up tool"', "summary = 3", "expected str"),
    ("Example Packager <packages@example.com>", "Example", "Name <address>"),
    ('commands = ["tw-demo"]', 'commands = ["tw-other"]', "not a command"),
    ('serve = ["tw-demo", "serve"', 'serve = ["tw-demo", "a b; c"', "serve: an argument"),
    ('"{data}/state"', "'a\"b'", "environment DEMO_STATE"),
    ('commands = ["tw-demo"]', 'comands = ["tw-demo"]', "comands: unknown setting"),
    ('commands = ["tw-demo"]', 'tool = "tags"', "shared folder"),
    ('commands = ["tw-demo"]', 'tool = "people"', "shared folder"),
    ('commands = ["tw-demo"]', 'settings = "../other.toml"', "no file"),
    ('version = "1.2.3"', 'version = "1.2"', "look like 1.2.3"),
])
def test_refused_in_plain_words(folder, old, new, words):
    text = (PROJECT + TABLE)
    assert old in text
    (folder / "pyproject.toml").write_text(text.replace(old, new))
    with pytest.raises(deb.DebError, match=words):
        deb.load(folder)


def test_plan_builds_nothing(folder, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    before = sorted(folder.rglob("*"))
    assert deb.main(["plan"]) == 0
    assert "tidewater-demo 1.2.3-1: Made-up tool" in capsys.readouterr().out
    assert sorted(folder.rglob("*")) == before


@pytest.mark.parametrize("args, words", [(["build", "--arch", "amd64", "--nfpm", "no-such-nfpm"], "not installed here"),
                                         (["build", "--revision", "0"], "whole number from 1"),
                                         (["check", "x.deb"], "nothing was checked")])
def test_a_missing_program_fails(folder, monkeypatch, capsys, args, words):
    monkeypatch.chdir(folder)
    monkeypatch.setattr(deb.shutil, "which", lambda program: "/bin/true" if program == "uv" else None)
    with pytest.raises(SystemExit) as stop:
        deb.main(args)
    assert stop.value.code == 1 and words in capsys.readouterr().err


PLUGIN = """
[tool.tidewater.deb.console_plugin]
id = "demo-pages"
base_url = "http://127.0.0.1:21199"
"""


def write(folder, text):
    (folder / "pyproject.toml").write_text(text)
    return deb.load(folder)


def depends(tool):
    lines = deb.nfpm_config(tool, "amd64", Path("/r"), Path("/s")).splitlines()
    return json.loads(next(line for line in lines if line.startswith("depends: ")).split(": ", 1)[1])


def test_a_tool_needs_the_console_unless_its_table_says_not(folder):
    assert "tidewater-console" in depends(deb.load(folder))
    assert "tidewater-console" not in depends(write(folder, PROJECT + TABLE + "needs_console = false\n"))
    versioned = depends(write(folder, PROJECT + TABLE + 'depends = ["tidewater-console (>= 1.4.0)", "jq | curl"]\n'))
    assert "tidewater-console (>= 1.4.0)" in versioned and "tidewater-console" not in versioned
    assert "jq | curl" in versioned
    console = (PROJECT + TABLE).replace('"tidewater-demo"', '"tidewater-console"')
    assert "tidewater-console" not in depends(write(folder, console))


@pytest.mark.parametrize("bad", ["Upper", "a, b", "jq (>= 1.0", "jq (~ 1)", "jq; rm -rf /", "jq (>= $X)", ""])
def test_depends_takes_package_names_and_version_rules_only(folder, bad):
    with pytest.raises(deb.DebError, match="depends"):
        write(folder, PROJECT + TABLE + f"depends = [{json.dumps(bad)}]\n")


def test_a_package_says_what_it_takes_the_place_of(folder):
    tool = write(folder, PROJECT + TABLE + 'conflicts = ["tidewater-old"]\nreplaces = ["tidewater-old", "tidewater-older (<< 2.0)"]\n')
    lines = deb.nfpm_config(tool, "amd64", Path("/r"), Path("/s")).splitlines()
    assert 'conflicts: ["tidewater-old"]' in lines and 'replaces: ["tidewater-old", "tidewater-older (<< 2.0)"]' in lines
    assert "Never with tidewater-old" in deb.plan(tool)
    none = deb.nfpm_config(write(folder, PROJECT + TABLE), "amd64", Path("/r"), Path("/s")).splitlines()
    assert "conflicts: []" in none and "replaces: []" in none


@pytest.mark.parametrize("key", ["conflicts", "replaces"])
@pytest.mark.parametrize("bad", ["Upper", "a, b", "old | older", "old:any", "old (~ 1)", "old; rm -rf /", "", "tidewater-demo", "tidewater-demo (<< 1.0)"])
def test_conflicts_and_replaces_take_other_packages_names_only(folder, key, bad):
    with pytest.raises(deb.DebError, match=key):
        write(folder, PROJECT + TABLE + f"{key} = [{json.dumps(bad)}]\n")


def test_a_package_does_not_conflict_with_what_it_needs(folder):
    with pytest.raises(deb.DebError, match="also in depends"):
        write(folder, PROJECT + TABLE + 'conflicts = ["tidewater-console"]\n')


def test_needs_console_is_true_or_false(folder):
    with pytest.raises(deb.DebError, match="true or false"):
        write(folder, PROJECT + TABLE + 'needs_console = "no"\n')


def test_the_plug_in_file_is_shipped_in_the_consoles_format(folder):
    tool = write(folder, PROJECT + TABLE + PLUGIN)
    deb.stage(tool, folder, folder / "root", when=0)
    shipped = folder / "root/usr/share/tidewater/console-plugins/demo-pages.json"
    assert json.loads(shipped.read_text()) == {
        "id": "demo-pages", "base_url": "http://127.0.0.1:21199", "manifest": "/v1/plugin.json",
        "token_file": "/var/lib/tidewater/demo/console.token"}
    assert "plugins.d/demo-pages.json -> http://127.0.0.1:21199" in deb.plan(tool)


def test_no_table_no_plug_in_file(root):
    assert not (root / "usr/share/tidewater").exists()


def test_the_scripts_plug_in_and_unplug(folder):
    v = deb.values(write(folder, PROJECT + TABLE + PLUGIN))
    postinst, postrm = deb.render("postinst", v), deb.render("postrm", v)
    assert 'elif [ -n "demo-pages" ] && [ -d /etc/tidewater/console ]; then\n        plug_in "demo-pages"' in postinst
    assert "if [ no = yes ]; then" in postinst
    assert 'unplug "demo-pages"' in postrm
    assert "systemctl restart" not in postinst  # the console reads its folder again by itself
    # An older version's id is unplugged by the package, not only the current one, and only a plain id.
    assert 'record="$data/plugin-id"' in postinst and '*) as_tidewater rm -f "$plugins/$old.json" || true ;;' in postinst
    assert '""|*[!a-z0-9-]*) ;;' in postinst and '"demo-pages") ;;' in postinst
    assert '*) unplug "$old" ;;' in postrm
    console = deb.values(write(folder, (PROJECT + TABLE).replace('"tidewater-demo"', '"tidewater-console"')))
    assert "if [ yes = yes ]; then" in deb.render("postinst", console)


def test_the_folders_people_share(folder):
    text = deb.render("postinst", deb.values(deb.load(folder)))
    assert 'for dir in "$etc" "$data"; do\n        [ -d "$dir" ] || install -d -o tidewater -g tidewater -m 0711 "$dir"' in text
    assert 'install -m 0640 /opt/tidewater/demo/settings.toml "$etc/settings.toml"' in text
    assert 'mkdir -m 1777 "$people/demo"' in text   # as root, so root:root; refuses a link already there
    # The folder above it is root's: in the tool's own data folder the service's user could swap it for a link.
    assert 'for dir in /etc/tidewater /var/lib/tidewater "$people"; do' in text and "$data/people" not in text
    assert "/var/lib/tidewater/people/demo\n" in deb.render("postrm", deb.values(deb.load(folder)))
    assert 'install -d -m 2750 "$plugins"' in text  # GNU install would keep the setgid bit above; uutils not
    assert "umask 077" in text.split("console.token")[1]
    assert "usermod" not in text and "adduser tidewater" not in text and "gpasswd" not in text and "2775" not in text


@pytest.mark.parametrize("line, words", [
    ('id = "x"', "base_url is needed"),
    ('base_url = "http://192.0.2.1:21199"', "base_url: http:// on this machine"),
    ('base_url = "http://127.0.0.1:99999"', "base_url: http://"),
    ('base_url = "http://127.0.0.1:21199/x?y"', "base_url: http://"),
    ('base_url = "http://127.0.0.1:1"\nid = "Bad_Id"', "id: lower case"),
    ('base_url = "http://127.0.0.1:1"\nmanifest = "/v2/plugin.json"', "manifest"),
    ('base_url = "http://127.0.0.1:1"\nmanifest = "/v1/../x"', "manifest"),
    ('base_url = "http://127.0.0.1:1"\ntoken_file = "/home/someone/t"', "token_file"),
    ('base_url = "http://127.0.0.1:1"\ntoken_file = "{data}/../x"', "token_file"),
    ('base_url = "http://127.0.0.1:1"\nport = "1"', "port: unknown setting"),
])
def test_a_wrong_plug_in_table_is_refused(folder, line, words):
    with pytest.raises(deb.DebError, match=words):
        write(folder, PROJECT + TABLE + "\n[tool.tidewater.deb.console_plugin]\n" + line + "\n")


def test_the_console_does_not_plug_into_itself(folder):
    with pytest.raises(deb.DebError, match="itself"):
        write(folder, (PROJECT + TABLE).replace('"tidewater-demo"', '"tidewater-console"') + PLUGIN)


def test_the_console_address_and_code_come_last(folder):
    tool = deb.render("postinst", deb.values(write(folder, PROJECT + TABLE + PLUGIN)))
    assert tool.rstrip().endswith('ask_console setup-code --show-if-pending || true\nfi')
    assert 'if [ "$1" = configure ] && [ no = yes ] && [ -x "$console" ]; then' in tool
    console = deb.render("postinst", deb.values(write(folder, (PROJECT + TABLE).replace('"tidewater-demo"', '"tidewater-console"'))))
    assert console.index('prepare --upgrade-from "$2"') < console.index('deb-systemd-invoke start')


# ------------------------------------------------------------ the scripts run, with stand-ins for the system's programs

RUNUSER = """[ "$1 $2 $3" = "-u tidewater --" ] || exit 9
shift 3
env | cut -d= -f1 >>"@LOG@.env"
AS=tidewater exec "$@"
"""


def run(tmp_path, folder, name, *args, table=PLUGIN, console="exit 0", others=True):
    """The script with its folders under tmp_path. Returns (exit code, output, each rm as "who path")."""
    log, bin_, opt = tmp_path / "log", tmp_path / "bin", tmp_path / "opt/tidewater/console/bin"
    for made in (bin_, opt, tmp_path / "etc/tidewater/console/plugins.d", tmp_path / "etc/tidewater/demo",
                 tmp_path / "etc/tidewater/tags", tmp_path / "etc/tidewater/naming", tmp_path / "var/lib/tidewater/demo",
                 *([tmp_path / "var/lib/tidewater/console"] if others else []),
                 tmp_path / "opt/tidewater/demo", tmp_path / "usr/share/tidewater/console-plugins"):
        made.mkdir(parents=True, exist_ok=True)
    for tool in ("demo", "console"):
        (tmp_path / "opt/tidewater" / tool / "settings.toml").write_text("")
    programs = {"runuser": RUNUSER.replace("@LOG@", str(log)), "rm": f'echo "${{AS:-root}} $*" >>"{log}"\nexec /bin/rm "$@"',
                **dict.fromkeys(("getent", "adduser", "systemctl", "deb-systemd-helper", "deb-systemd-invoke"), "exit 0")}
    for program, body in programs.items():
        (bin_ / program).write_text(f"#!/bin/sh\n{body}\n")
        (bin_ / program).chmod(0o755)
    (opt / "tidewater-console").write_text(f"#!/bin/sh\n{console}\n")
    (opt / "tidewater-console").chmod(0o755)
    project = PROJECT + TABLE + table
    if not table:
        project = project.replace('"tidewater-demo"', '"tidewater-console"')
    text = deb.render(name, deb.values(write(folder, project)))
    for path in ("/etc/tidewater", "/var/lib/tidewater", "/opt/tidewater", "/usr/share/tidewater", "/run/systemd"):
        text = text.replace(path, f"{tmp_path}{path}")
    done = subprocess.run(["sh", "-s", "--", *args], input=text, text=True, capture_output=True, timeout=60,
                          env={"PATH": f"{bin_}:/usr/bin:/bin", "MADE_UP_ROOT_VALUE": "x"})
    return done.returncode, done.stdout + done.stderr, log.read_text().splitlines() if log.exists() else []


@pytest.mark.parametrize("name, args", [("postinst", ["configure", "1.0.0-1"]), ("postrm", ["remove"])])
def test_root_deletes_nothing_in_the_service_users_folder(tmp_path, folder, name, args):
    # The service's user may have made plugins.d a link and written any id down: root would delete that file there.
    record = tmp_path / "var/lib/tidewater/demo/plugin-id"
    record.parent.mkdir(parents=True)
    record.write_text("daemon")
    code, out, removed = run(tmp_path, folder, name, *args)
    assert code == 0, out
    assert any(line.endswith("plugins.d/daemon.json") for line in removed)
    assert all(line.startswith("tidewater ") for line in removed), removed


def test_an_installed_tool_is_plugged_in_by_its_package_and_not_by_setup(tmp_path, folder):
    """The install script puts the plug-in file in the console's folder under /etc itself, with no setting. Setup run by
    hand (`console.ensure`) does not write there on the console's word alone: the person has to name that folder."""
    shipped = tmp_path / "usr/share/tidewater/console-plugins/demo-pages.json"
    shipped.parent.mkdir(parents=True)
    shipped.write_text(deb.plugin_text(write(folder, PROJECT + TABLE + PLUGIN)))
    code, out, _removed = run(tmp_path, folder, "postinst", "configure", "")
    assert code == 0, out
    plugged_in = tmp_path / deb.PLUGINS[1:] / "demo-pages.json"
    assert plugged_in.read_text() == shipped.read_text() and plugged_in.stat().st_mode & 0o777 == 0o600

    answer = {"plugins_dir": deb.PLUGINS}
    named = console.plug_in_folders(answer, deb.PLUGINS)
    assert str(named.local) == deb.PLUGINS and not named.in_container


def test_setup_by_hand_beside_an_installed_console_asks_for_its_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))      # no console settings of this machine's user
    assert console.plug_in_folders({"plugins_dir": deb.PLUGINS}) is None


def test_the_service_user_never_sees_roots_environment(tmp_path, folder):
    assert run(tmp_path, folder, "postinst", "configure", "")[0] == 0
    assert run(tmp_path, folder, "postrm", "remove")[0] == 0
    assert "MADE_UP_ROOT_VALUE" not in (tmp_path / "log.env").read_text()


def test_a_console_call_that_fails_never_stops_the_install(tmp_path, folder):
    code, out, _ = run(tmp_path, folder, "postinst", "configure", "", table="", console="env; exit 1")
    assert code == 0, out
    assert "sudo tidewater-console setup-code" in out and "MADE_UP_ROOT_VALUE" not in out


def test_a_console_call_that_hangs_is_stopped(folder):
    text = deb.render("postinst", deb.values(deb.load(folder)))
    calls = [line for line in text.splitlines() if '"$console"' in line and "-x" not in line]
    assert calls == ['    env -i PATH="$PATH" timeout -k 5 60 "$console" "$@" </dev/null']


# ------------------------------------------------------------ what stays behind when the package goes

LEAVES = 'before_remove = ["tw-demo", "uninstall", "--brief"]\n'


def leaving(tmp_path, folder, body):
    """The tool's command as body, then a remove. Returns what each script said."""
    command = tmp_path / "opt/tidewater/demo/bin/tw-demo"
    command.parent.mkdir(parents=True)
    command.write_text(f"#!/bin/sh\n{body}\n")
    command.chmod(0o755)
    before = run(tmp_path, folder, "prerm", "remove", table=LEAVES + PLUGIN)
    after = run(tmp_path, folder, "postrm", "remove", table=LEAVES + PLUGIN)
    assert before[0] == after[0] == 0, (before, after)
    return before[1], after[1]


def test_a_remove_shows_the_tools_words_last_as_the_services_user(tmp_path, folder):
    before, after = leaving(tmp_path, folder, 'echo "$AS stays: $*"; env')
    assert before == "" and "tidewater stays: uninstall --brief\n" in after and "MADE_UP_ROOT_VALUE" not in after


def test_the_words_cannot_steer_roots_terminal(tmp_path, folder):
    assert "\x1b" not in leaving(tmp_path, folder, "printf 'a\\033[2Jb\\n'")[1]


def test_the_words_shown_are_kept_short(tmp_path, folder):
    after = leaving(tmp_path, folder, "yes stays | head -c 100000")[1]
    assert "stays" in after and len(after) < 8100


def test_a_command_that_fails_shows_nothing_and_stops_nothing(tmp_path, folder):
    assert leaving(tmp_path, folder, "echo half; exit 1") == ("", "")


def test_a_purge_shows_them_again_only_later(tmp_path, folder):
    leaving(tmp_path, folder, "echo stays")
    note = tmp_path / "var/lib/tidewater/demo/stays.txt"
    kept = note.read_text()
    assert "\nstays\n" not in run(tmp_path, folder, "postrm", "purge", table=LEAVES + PLUGIN)[1] and not note.exists()
    note.parent.mkdir(parents=True)
    note.write_text(kept)
    import os
    os.utime(note, (0, 0))
    assert "stays" in run(tmp_path, folder, "postrm", "purge", table=LEAVES + PLUGIN)[1]


def test_an_upgrade_or_a_tool_with_no_words_says_nothing(tmp_path, folder):
    assert run(tmp_path, folder, "prerm", "upgrade", "2.0.0", table=LEAVES + PLUGIN)[:2] == (0, "")
    assert run(tmp_path, folder, "prerm", "remove")[:2] == (0, "") and run(tmp_path, folder, "postrm", "remove")[:2] == (0, "")


def test_a_wrong_before_remove_is_refused(folder):
    for line, words in (('before_remove = ["tw-other"]', "not one of the package's commands"),
                        ('before_remove = ["tw-demo", "a; b"]', "before_remove: an argument"),
                        ('before_remove = "tw-demo"', "expected list")):
        with pytest.raises(deb.DebError, match=words):
            write(folder, PROJECT + TABLE + line + "\n")


# ------------------------------------------------------------ the closing message of a purge

def test_a_purge_ends_with_what_stays_in_the_install_messages_look(tmp_path, folder):
    leaving(tmp_path, folder, "echo stays")
    (tmp_path / "var/lib/tidewater/console").rmdir()   # no other Tidewater package is left
    out = run(tmp_path, folder, "postrm", "purge", table=LEAVES + PLUGIN, others=False)[1]
    lines = out.splitlines()
    assert "#" * 64 in lines and "#   TIDEWATER DEMO IS REMOVED" in lines and lines[-1] == "-" * 64
    assert all(len(line) <= 64 and line.isascii() for line in lines), out
    assert "        sudo userdel tidewater" in lines and "No Tidewater" in out, out    # the last package: the user may go
    assert "The list above names each part" in out


def test_a_purge_with_other_tools_left_keeps_the_user_and_points_to_the_readme(tmp_path, folder):
    out = run(tmp_path, folder, "postrm", "purge")[1]
    assert "Other Tidewater packages still use it" in out and "sudo userdel tidewater" in out
    assert "The list above" not in out and "part Uninstall" in out


def test_a_remove_or_an_upgrade_has_no_closing_message(tmp_path, folder):
    assert "IS REMOVED" not in run(tmp_path, folder, "postrm", "remove", table=LEAVES + PLUGIN)[1]
    assert "IS REMOVED" not in run(tmp_path, folder, "postrm", "upgrade", "2.0.0")[1]


TOOLS = sorted(Path(__file__).parents[1].glob("tools/*/pyproject.toml"))


@pytest.mark.parametrize("file", TOOLS, ids=lambda file: file.parent.name)
def test_every_tool_package_here_carries_the_public_address(file):
    """The one on the console's and S3's packages; apt shows it to everyone."""
    if "[tool.tidewater.deb]" in file.read_text(encoding="utf-8"):
        assert deb.load(file.parent).maintainer == "Tidewater <packages@tidewater.tools>"
