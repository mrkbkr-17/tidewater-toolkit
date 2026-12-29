"""A service with a user of its own (own_account = true). Offline; the scripts run with stand-ins, which keep who owns what
in a list, as a test cannot make users."""

import json
import os
import subprocess

import pytest
from test_deb import LEAVES, PLUGIN, PROJECT, TABLE, folder, write  # noqa: F401  (folder is a fixture)

from tidewater_toolkit import deb

OWN = "own_account = true\n"
ME = "tidewater-demo"
# Who owns a file is kept by its inode, so it moves along with a rename. Nothing said: tidewater's, as an older version left it.
PROGRAMS = {
    "stat": """who=$(grep "^$(ls -di "$3" | awk '{print $1}') " "$OWNERS" | tail -1 | cut -d' ' -f2); echo "${who:-tidewater}" """,
    "chown": """echo "$(ls -di "$2" | awk '{print $1}') ${1%%:*}" >>"$OWNERS" """,
    "chgrp": """echo "$1" >>"$OWNERS.groups" """,
    "install": """who=${RUN_AS:-root}; for last in "$@"; do
    [ "$before" = -o ] && who=$last; [ "$before" = -m ] && mode=$last; from=$before; before=$last; done
[ "$1" = -d ] && mkdir "$last" || cp "$from" "$last"
chmod "${mode:-0755}" "$last"
echo "$(ls -di "$last" | awk '{print $1}') $who" >>"$OWNERS" """,
    "runuser": """[ "$1 $3" = "-u --" ] || exit 9
who=$2; shift 3
echo "$who $*" >>"$OWNERS.runs"
[ "$who $1 $BREAK" != "tidewater-demo tar yes" ] || { echo "tar: disk full" >&2; exit 2; }
RUN_AS=$who exec "$@" """,
    "getent": "exit 0", "adduser": "exit 0", "systemctl": "exit 0", "deb-systemd-helper": "exit 0", "deb-systemd-invoke": "exit 0",
    "userdel": """echo "userdel $*" >>"$OWNERS.runs" """,
}


@pytest.fixture
def machine(tmp_path, folder):  # noqa: F811
    """Runs a script of the package with its folders under tmp_path."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for made in ("etc/tidewater/console/plugins.d", "etc/tidewater/tags", "etc/tidewater/naming", "var/lib/tidewater/people",
                 "opt/tidewater/demo", "usr/share/tidewater/console-plugins"):
        (tmp_path / made).mkdir(parents=True)
    (tmp_path / "opt/tidewater/demo/settings.toml").write_text("new = 1\n")
    (tmp_path / "owners").touch()
    made = [write(folder, PROJECT + TABLE + OWN + PLUGIN)]

    def run(name, *args, broken=False):
        for program, body in PROGRAMS.items():
            # runuser starts with an empty environment (env -i), so the stand-ins are told their list and fault here.
            (bin_ / program).write_text(f"#!/bin/sh\nOWNERS='{tmp_path}/owners'\nBREAK={'yes' if broken else 'no'}\n{body}\n")
            (bin_ / program).chmod(0o755)
        text = deb.render(name, deb.values(made[-1]))
        for path in ("/etc/tidewater", "/var/lib/tidewater", "/opt/tidewater", "/usr/share/tidewater", "/run/systemd"):
            text = text.replace(path, f"{tmp_path}{path}")
        done = subprocess.run(["sh", "-s", "--", *args], input=text, text=True, capture_output=True, timeout=60,
                              env={"PATH": f"{bin_}:/usr/bin:/bin"})
        return done.returncode, done.stdout + done.stderr

    def owner(path):
        kept = dict(line.split() for line in (tmp_path / "owners").read_text().splitlines())
        return kept.get(str((tmp_path / path).stat().st_ino), "tidewater")
    run.owner, run.data, run.etc = owner, tmp_path / "var/lib/tidewater/demo", tmp_path / "etc/tidewater/demo"
    run.take = made.append
    run.runs = lambda: (tmp_path / "owners.runs").read_text()
    return run


def older(machine):
    """What a version that ran as tidewater left."""
    (machine.data / "state").mkdir(parents=True)
    (machine.data / "state/catalog.db").write_text("names")
    (machine.data / "state/catalog.db").chmod(0o600)
    (machine.data / "console.token").write_text("a" * 64)
    machine.etc.mkdir(parents=True)
    (machine.etc / "settings.toml").write_text("mine = 1\n")


def test_the_unit_the_plug_in_file_and_the_plan(folder):  # noqa: F811
    tool = write(folder, PROJECT + TABLE + OWN + PLUGIN)
    deb.stage(tool, folder, folder / "root", when=0)
    unit = (folder / "root/usr/lib/systemd/system/tidewater-demo.service").read_text()
    assert f"User={ME}\nGroup={ME}\n" in unit and "User=tidewater\n" not in unit
    writes = [line for line in unit.splitlines() if line.startswith(("ReadWritePaths", "WorkingDirectory"))]
    assert writes == ["WorkingDirectory=/var/lib/tidewater/demo/state",
                      "ReadWritePaths=/var/lib/tidewater/demo/state /var/lib/tidewater/demo/public"]
    env = (folder / "root/opt/tidewater/demo/service.env").read_text()
    assert 'HOME="/var/lib/tidewater/demo/state"' in env and "TIDEWATER_TAGS_FILE" in env
    assert json.loads(deb.plugin_text(tool))["account"] == ME and f"as the user {ME}:" in deb.plan(tool)


def test_a_tool_without_it_has_nothing_of_it(folder):  # noqa: F811
    tool = write(folder, PROJECT + TABLE + PLUGIN)
    assert "account" not in tool.plugin
    for name in (*deb.SCRIPTS, "service"):
        text = deb.render(name, deb.values(tool))
        assert not any(word in text for word in ("as_own", "userdel tidewater-demo", "@own", "@shared", "@end")), name


@pytest.mark.parametrize("name", deb.SCRIPTS)
def test_the_scripts_are_valid_shell(folder, name):  # noqa: F811
    text = deb.render(name, deb.values(write(folder, PROJECT + TABLE + OWN + PLUGIN)))
    assert "@" not in text.replace('"$@"', "")
    subprocess.run(["sh", "-n"], input=text, text=True, check=True)


@pytest.mark.parametrize("text, words", [
    (PROJECT + TABLE + OWN + LEAVES + 'stays_in_aws = "stays.txt"\n', "keep one of them"),
    ((PROJECT + TABLE).replace('"tidewater-demo"', '"tidewater-console"') + OWN, "the console"),
    ((PROJECT + TABLE).replace('"tidewater-demo"', f'"tidewater-{"x" * 30}"') + OWN, "at most 32"),
    (PROJECT + TABLE + OWN + PLUGIN + 'token_file = "{etc}/token"\n', "token_file"),
    (PROJECT + TABLE + 'own_account = "yes"\n', "true or false"),
])
def test_what_does_not_go_together_is_refused(folder, text, words):  # noqa: F811
    with pytest.raises(deb.DebError, match=words):
        write(folder, text)


def test_a_first_install(machine):
    code, out = machine("postinst", "configure", "")
    assert code == 0, out
    mine, consoles = machine.data / "state/console.token", machine.data / "console.token"
    assert len(consoles.read_text()) == 64 and mine.read_text() == consoles.read_text()
    assert {oct(p.stat().st_mode & 0o777) for p in (mine, consoles)} == {"0o600"}
    assert [machine.owner(p) for p in (machine.data, machine.data / "state", consoles, machine.etc)] == ["root", ME, "tidewater", "root"]
    assert (machine.etc / "settings.toml").stat().st_mode & 0o777 == 0o640
    assert (machine.etc / "settings.toml").read_text() == "new = 1\n" and (machine.data / "plugin-id").read_text() == "demo-pages"


def test_an_older_versions_file_moves_over_and_the_old_one_is_gone(machine):
    older(machine)
    (machine.data / "other").mkdir()
    code, out = machine("postinst", "configure", "1.0.0-1")
    assert code == 0, out
    state = machine.data / "state"
    assert (state / "catalog.db").read_text() == "names" and (state / "catalog.db").stat().st_mode & 0o777 == 0o600
    assert (machine.owner(state), machine.owner(machine.data), machine.owner(machine.etc)) == (ME, "root", "root")
    assert sorted(p.name for p in machine.data.iterdir()) == ["console.token", "other", "plugin-id", "public", "state"]
    assert (state / "console.token").read_text() == "a" * 64 and (machine.etc / "settings.toml").read_text() == "mine = 1\n"
    # Read as the old user and written as the new one, never by root.
    asked = [line.split(" /")[0] for line in machine.runs().splitlines()]
    assert {"tidewater tar -C", f"{ME} tar -C"} <= set(asked)
    inode = state.stat().st_ino
    assert machine("postinst", "configure", "1.2.3-1")[0] == 0 and state.stat().st_ino == inode      # once is enough


@pytest.mark.parametrize("own", [OWN, ""])
def test_other_users_cannot_list_the_settings_and_data_folders(machine, folder, own):  # noqa: F811
    machine.take(write(folder, PROJECT + TABLE + own + PLUGIN))
    older(machine)
    mode = lambda path: path.stat().st_mode & 0o777
    machine.etc.chmod(0o755)
    machine.data.chmod(0o700)                                # someone's own choice
    code, out = machine("postinst", "configure", "1.0.0-1")
    assert code == 0, out
    assert (mode(machine.etc), mode(machine.data)) == (0o711, 0o711 if own else 0o700)      # own: the move sets it
    machine.data.chmod(0o700)
    assert machine("postinst", "configure", "1.2.3-1")[0] == 0 and mode(machine.data) == 0o700
    assert (machine.etc / "settings.toml").read_text() == "mine = 1\n"


@pytest.mark.parametrize("own", [OWN, OWN + "own_settings = true\n", ""])
def test_an_update_closes_the_settings_file_once_and_keeps_a_chosen_mode(machine, folder, own):  # noqa: F811
    machine.take(write(folder, PROJECT + TABLE + own + PLUGIN))
    assert machine("postinst", "configure", "")[0] == 0
    file = machine.etc / "settings.toml"
    mode = lambda: file.stat().st_mode & 0o777
    assert mode() == 0o640
    machine.etc.chmod(0o755)                                 # as an older version made them
    file.chmod(0o644)
    code, out = machine("postinst", "configure", "1.0.0-1")
    assert (code, mode(), machine.etc.stat().st_mode & 0o777) == (0, 0o640, 0o711), out
    file.chmod(0o644)                                        # opened again, on purpose
    assert machine("postinst", "configure", "1.2.3-1")[0] == 0 and mode() == 0o644
    machine.etc.chmod(0o755)
    file.chmod(0o600)                                        # someone's own choice before the update
    assert machine("postinst", "configure", "1.0.0-1")[0] == 0 and mode() == 0o600


def test_the_aws_files_move_too_and_a_link_stays_in_their_place(machine):
    older(machine)
    aws = machine.data / "aws"
    aws.mkdir()
    (aws / "credentials").write_text("made-up")
    (aws / "credentials").chmod(0o600)
    (aws / "elsewhere").symlink_to("/etc/hostname")
    code, out = machine("postinst", "configure", "1.0.0-1")
    assert code == 0, out
    new = machine.data / "state/aws"
    assert (new / "credentials").read_text() == "made-up" and (new / "credentials").stat().st_mode & 0o777 == 0o600
    assert (new / "elsewhere").is_symlink() and aws.is_symlink() and aws.resolve() == new and not (machine.data / "aws.old").exists()
    # Cut off with the copy in place and the old one still there, half deleted or whole.
    for name in ("aws", "aws.old"):
        aws.unlink()
        (machine.data / name).mkdir()
        (machine.data / name / "credentials").write_text("old")
        assert machine("postinst", "configure", "1.0.0-1")[0] == 0
        assert (new / "credentials").read_text() == "made-up" and aws.is_symlink() and not (machine.data / "aws.old").exists()


def test_a_service_that_changes_its_settings_owns_them(tmp_path, folder):  # noqa: F811
    with pytest.raises(deb.DebError, match="only together with own_account"):
        write(folder, PROJECT + TABLE + "own_settings = true\n")
    tool = write(folder, PROJECT + TABLE + OWN + "own_settings = true\n" + PLUGIN)
    assert "ReadWritePaths=/etc/tidewater/demo\n" in deb.render("service", deb.values(tool))
    subprocess.run(["sh", "-n"], input=deb.render("postinst", deb.values(tool)), text=True, check=True)


@pytest.mark.parametrize("from_older", [True, False])
def test_its_settings_file_and_folder_are_handed_over_once(machine, folder, from_older):  # noqa: F811
    machine.take(write(folder, PROJECT + TABLE + OWN + "own_settings = true\n" + PLUGIN))
    if from_older:
        older(machine)
    file = machine.etc / "settings.toml"
    for _ in range(2):
        code, out = machine("postinst", "configure", "1.0.0-1")
        assert code == 0, out
        assert (machine.owner(machine.etc), machine.owner(file)) == (ME, ME)
        assert file.read_text() == ("mine = 1\n" if from_older else "new = 1\n")
    file.unlink()                                            # someone deleted it: the service's user writes it again, not root
    assert machine("postinst", "configure", "1.2.3-1")[0] == 0
    assert file.read_text() == "new = 1\n" and f"{ME} install -m 0640" in machine.runs()


def test_a_state_folder_that_is_a_link_is_not_followed(machine, tmp_path):
    older(machine)
    (machine.data / "state").rename(tmp_path / "other-disk")
    (machine.data / "state").symlink_to(tmp_path / "other-disk")
    code, out = machine("postinst", "configure", "1.0.0-1")
    assert code == 1 and "is a link" in out and (tmp_path / "other-disk/catalog.db").read_text() == "names"


def test_the_tools_own_words_at_a_remove_are_asked_as_its_own_user(folder):  # noqa: F811
    v = deb.values(write(folder, PROJECT + TABLE + OWN + LEAVES))
    before, after = deb.render("prerm", v), deb.render("postrm", v)
    assert f"runuser -u {ME} -- sh" in before and "/var/lib/tidewater/demo/state/stays.txt" in before
    assert f'runuser -u {ME} -- cat "$stays"' in after and "stays=/var/lib/tidewater/demo/state/stays.txt" in after


def test_a_move_that_fails_stops_the_update_and_keeps_the_old_file(machine):
    older(machine)
    code, out = machine("postinst", "configure", "1.0.0-1", broken=True)
    assert code == 1 and "Nothing was deleted" in out and "sudo dpkg --configure -a" in out and "disk full" in out
    assert (machine.data / "state/catalog.db").read_text() == "names" and not (machine.data / "state.new").exists()
    assert machine("postinst", "configure", "1.0.0-1")[0] == 0                                       # and again, put right
    assert (machine.data / "state/catalog.db").read_text() == "names" and machine.owner(machine.data / "state") == ME


@pytest.mark.parametrize("cut", ["while copying", "between the two renames", "before the old one was deleted"])
def test_a_move_that_was_cut_off_goes_on(machine, cut):
    older(machine)
    assert machine("postinst", "configure", "1.0.0-1")[0] == 0
    state = machine.data / "state"
    old, new = state.with_name("state.old"), state.with_name("state.new")
    if cut == "while copying":                      # the old one is in place, half a copy beside it
        os.rename(state, new)
        (new / "catalog.db").write_text("na")
        state.mkdir()
        (state / "catalog.db").write_text("names")
    else:
        old.mkdir()
        (old / "catalog.db").write_text("names")
        if cut == "between the two renames":
            os.rename(state, new)
    code, out = machine("postinst", "configure", "1.0.0-1")
    assert code == 0, out
    assert (state / "catalog.db").read_text() == "names" and machine.owner(state) == ME and not old.exists() and not new.exists()


def test_remove_keeps_everything_and_purge_deletes_it_and_the_user(machine):
    assert machine("postinst", "configure", "")[0] == 0
    assert machine("prerm", "remove")[0] == machine("postrm", "remove")[0] == 0
    assert (machine.data / "state/console.token").exists() and "userdel" not in machine.runs()
    code, out = machine("postrm", "purge")
    assert code == 0 and not machine.data.exists() and not machine.etc.exists()
    assert f"userdel {ME}\n" in machine.runs() and "userdel tidewater\n" not in machine.runs(), out


# ------------------------------------------------------------ what stays in AWS, from a text file

STAYS = 'stays_in_aws = "stays.txt"\n'
WORDS = "In AWS there may still be the stack $DEMO's `demo`.\nTo delete it: AWS CloudFormation, Delete."


def stays_script(tmp_path, folder, *args):  # noqa: F811
    """postrm of a package with such a text, run under tmp_path."""
    (folder / "stays.txt").write_text(WORDS + "\n")
    text = deb.render("postrm", deb.values(write(folder, PROJECT + TABLE + OWN + STAYS + PLUGIN)))
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    for program in ("runuser", "getent", "userdel", "systemctl", "deb-systemd-helper"):
        (bin_ / program).write_text("#!/bin/sh\nexit 0\n")
        (bin_ / program).chmod(0o755)
    for path in ("/etc/tidewater", "/var/lib/tidewater", "/run/systemd"):
        text = text.replace(path, f"{tmp_path}{path}")
    done = subprocess.run(["sh", "-s", "--", *args], input=text, text=True, capture_output=True, timeout=60,
                          env={"PATH": f"{bin_}:/usr/bin:/bin"})
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_remove_says_what_stays_in_aws_and_a_purge_only_later(tmp_path, folder):  # noqa: F811
    data = tmp_path / "var/lib/tidewater/demo"
    data.mkdir(parents=True)
    assert stays_script(tmp_path, folder, "upgrade", "2.0.0") == ""
    assert f"\n{WORDS}\n" in stays_script(tmp_path, folder, "remove")
    at_once = stays_script(tmp_path, folder, "purge")
    assert WORDS not in at_once and "The list above" in at_once and not data.exists()
    later = stays_script(tmp_path, folder, "purge")          # nothing says that they were shown a moment ago
    assert WORDS in later and "The list above" in later


@pytest.mark.parametrize("text, words", [("", "empty"), ("caf\xe9", "ASCII"), ("a\tb", "ASCII"), ("x" * 79, "at most"),
                                         ("x\n" * 41, "at most"), ("a\nTIDEWATER_STAYS\nid", "no line may be")])
def test_a_text_that_cannot_be_shown_is_refused(folder, text, words):  # noqa: F811
    (folder / "stays.txt").write_text(text, encoding="utf-8")
    with pytest.raises(deb.DebError, match=words):
        write(folder, PROJECT + TABLE + OWN + STAYS)


def test_the_text_needs_a_file_and_an_account_of_its_own(folder):  # noqa: F811
    with pytest.raises(deb.DebError, match="no file"):
        write(folder, PROJECT + TABLE + OWN + STAYS)
    (folder / "stays.txt").write_text("words")
    with pytest.raises(deb.DebError, match="only together with own_account"):
        write(folder, PROJECT + TABLE + STAYS)
