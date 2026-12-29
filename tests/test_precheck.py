"""The check before each save: secrets and private details, never printing the value."""

import runpy
import subprocess
import sys
import warnings

import pytest

from tidewater_toolkit import precheck
from tidewater_toolkit.schedule import install_steps, service_unit
from tidewater_toolkit.testing import secret_problems

# Built from parts, so this file itself holds none of them.
KEY_BLOCK = "-----BEGIN RSA " + "PRIVATE KEY-----"
GH = "ghp" + "_" + "a1B2" * 9
AWS_SECRET = "aws_secret_access_key = " + "wJalrXUtnFEMI/K7MDENG/bPxRfiCY" + "EXAMPLEKEY"
PASSWORD = 'password = "' + "correct-horse-battery" + '"'


def test_secret_check_finds_each_kind(tmp_path):
    f = tmp_path / "leak.txt"
    f.write_text("\n".join([KEY_BLOCK, GH, AWS_SECRET, PASSWORD, "sk-" + "x" * 30]) + "\n")
    kinds = sorted(p.split(" holds ")[1] for p in secret_problems([f]))
    assert kinds == sorted(["a private key", "a GitHub token", "an AWS secret access key",
                            "a password or token in the text", "an API key"])


def test_made_up_values_can_be_marked(tmp_path):
    f = tmp_path / "t.py"
    f.write_text(PASSWORD + "  # secret-check: made up\n")
    assert secret_problems([f]) == []


def test_precheck_reads_what_git_would_save(tmp_path, capsys):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    (tmp_path / "ok.md").write_text("A plain file. Account 111122223333 is AWS's example.\n")
    (tmp_path / "ignored.txt").write_text(GH + "\n")
    (tmp_path / "blob.bin").write_bytes(b"\0\1" + GH.encode())
    assert precheck.main([str(tmp_path)]) == 0
    (tmp_path / "new.py").write_text("email = 'someone" + "@mail.test.org'\n")
    assert precheck.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "new.py:1 holds an email address" in out and "mail.test" not in out


def test_service_unit_keeps_the_service_running():
    unit = service_unit("buckets-serve", ["buckets", "serve"], "Buckets service")
    text = unit["buckets-serve.service"]
    assert "ExecStart=/usr/bin/env buckets serve" in text and "Restart=on-failure" in text
    assert install_steps("buckets-serve", "service")[-1] == "systemctl --user enable --now buckets-serve.service"


def test_github_ssh_login_is_not_an_email(tmp_path):
    from tidewater_toolkit.testing import scrub_problems
    f = tmp_path / "pyproject.toml"
    f.write_text('dep = { git = "ssh://git@github.com/someone/some-repo.git" }\n')
    assert scrub_problems([f]) == []


def test_the_public_packages_address_is_let_through_and_only_that_one(tmp_path):
    from tidewater_toolkit.testing import scrub_problems
    f = tmp_path / "pyproject.toml"
    f.write_text('maintainer = "Tidewater <packages@' + 'tidewater.tools>"\n')
    assert scrub_problems([f]) == []
    f.write_text('maintainer = "Someone <someone@' + 'tidewater.tools>"\n')
    assert len(scrub_problems([f])) == 1


# ------------------------------------------------------------ what the check reads, and what it leaves

def repo(folder):
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    return folder


def outside_git(folder, monkeypatch):
    """A folder git finds no working copy for, wherever the tests' own folder happens to be."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(folder.parent))
    return folder


def names(folder):
    return [p.relative_to(folder).as_posix() for p in precheck.files_in(folder)]


def test_a_folder_outside_git_is_read_whole_but_for_what_tools_make(tmp_path, monkeypatch, capsys):
    folder = outside_git(tmp_path / "tool", monkeypatch)
    for name in ("b.py", "a/deep/c.md", ".venv/lib/x.py", ".git/config", "a/__pycache__/c.txt", ".pytest_cache/v"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("plain\n")
    assert names(folder) == ["a/deep/c.md", "b.py"]
    assert precheck.main([str(folder)]) == 0
    assert capsys.readouterr().out == "Checked 2 files: nothing private, no secrets.\n"
    (folder / "a/deep/c.md").write_text("plain\n" + GH + "\n")
    assert precheck.main([str(folder)]) == 1
    out = capsys.readouterr().out
    assert out == "  c.md:2 holds a GitHub token\nChecked 2 files: 1 problem to fix before saving.\n" and GH not in out


def test_without_git_on_the_machine_the_folder_is_still_checked(tmp_path, monkeypatch, capsys):
    repo(tmp_path)
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    (tmp_path / "ignored.txt").write_text(GH + "\n")
    empty = tmp_path / "no-programs"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    # With no git to say what is ignored, an ignored file is read too: stricter, never looser.
    assert names(tmp_path) == [".gitignore", "ignored.txt"]
    assert precheck.main([str(tmp_path)]) == 1
    assert "ignored.txt:1 holds a GitHub token" in capsys.readouterr().out


def test_a_git_that_does_not_answer_in_time_does_not_skip_the_check(tmp_path, monkeypatch):
    (tmp_path / "leak.txt").write_text(GH + "\n")

    def hangs(args, **given):
        raise subprocess.TimeoutExpired(args, given["timeout"])
    monkeypatch.setattr(precheck.subprocess, "run", hangs)
    assert precheck.main([str(tmp_path)]) == 1


def test_files_no_text_check_can_read_are_left_out(tmp_path):
    repo(tmp_path)
    (tmp_path / "text.md").write_text("plain é\n")
    (tmp_path / "latin1.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    (tmp_path / "nul.txt").write_bytes(b"plain\0text\n")
    (tmp_path / "big.txt").write_bytes(b"x" * (precheck.MAX_BYTES + 1))
    (tmp_path / "just-fits.txt").write_bytes(b"x" * precheck.MAX_BYTES)
    (tmp_path / "empty.txt").write_bytes(b"")
    (tmp_path / "gone.txt").symlink_to(tmp_path / "nowhere")
    (tmp_path / "folder").mkdir()
    assert names(tmp_path) == ["empty.txt", "just-fits.txt", "text.md"]


def test_a_file_that_cannot_be_opened_is_left_out_not_a_crash(tmp_path, monkeypatch):
    repo(tmp_path)
    (tmp_path / "ok.md").write_text("plain\n")
    (tmp_path / "locked.md").write_text("plain\n")
    real = precheck.Path.read_bytes

    def read_bytes(self):
        if self.name == "locked.md":
            raise PermissionError(13, "Permission denied")
        return real(self)
    monkeypatch.setattr(precheck.Path, "read_bytes", read_bytes)
    assert names(tmp_path) == ["ok.md"]


def test_a_file_deleted_but_not_yet_saved_as_deleted_is_left_out(tmp_path):
    repo(tmp_path)
    (tmp_path / "kept.md").write_text("plain\n")
    (tmp_path / "gone.md").write_text("plain\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    (tmp_path / "gone.md").unlink()
    assert names(tmp_path) == ["kept.md"]


def test_only_the_named_folder_of_a_working_copy_is_read(tmp_path, capsys):
    repo(tmp_path)
    (tmp_path / "part").mkdir()
    (tmp_path / "part/ok.md").write_text("plain\n")
    (tmp_path / "leak.txt").write_text(GH + "\n")
    assert precheck.main([str(tmp_path / "part")]) == 0
    assert capsys.readouterr().out == "Checked 1 file: nothing private, no secrets.\n"
    assert precheck.main([str(tmp_path)]) == 1


def test_a_file_name_with_spaces_or_other_letters_is_still_read(tmp_path, capsys):
    repo(tmp_path)
    (tmp_path / "my notes é.txt").write_text(GH + "\n")
    assert precheck.main([str(tmp_path)]) == 1
    assert "my notes é.txt:1 holds a GitHub token" in capsys.readouterr().out


# ------------------------------------------------------------ what it finds

@pytest.mark.parametrize("name", sorted(precheck.SKIP_SCRUB))
def test_lock_and_licence_files_are_read_for_secrets_only(tmp_path, capsys, name):
    repo(tmp_path)
    (tmp_path / name).write_text("author = 'someone" + "@mail.test.org'\naccount 9876" + "54321098\n")
    assert precheck.main([str(tmp_path)]) == 0
    (tmp_path / name).write_text("author = 'someone" + "@mail.test.org'\n" + GH + "\n")
    assert precheck.main([str(tmp_path)]) == 1
    assert f"  {name}:2 holds a GitHub token\nChecked 1 file: 1 problem to fix" in capsys.readouterr().out


def test_every_private_detail_and_secret_is_listed_and_no_value_is_printed(tmp_path, capsys):
    repo(tmp_path)
    values = ["9876" + "54321098", "someone" + "@mail.test.org", "AKIA" + "ABCDEFGHIJKLMNOP", "192.168" + ".7.20", GH]
    (tmp_path / "notes.md").write_text("\n".join(values) + "\n")
    assert precheck.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert out.splitlines() == ["  notes.md:1 holds an AWS account ID", "  notes.md:2 holds an email address",
                                "  notes.md:3 holds an AWS access key ID", "  notes.md:4 holds a private network address",
                                "  notes.md:5 holds a GitHub token", "Checked 1 file: 5 problems to fix before saving."]
    assert not any(value in out for value in values)


def test_several_folders_are_counted_together_and_one_bad_one_fails_all(tmp_path, capsys):
    clean, bad = repo(tmp_path / "clean"), repo(tmp_path / "bad")
    (clean / "a.md").write_text("plain\n")
    (clean / "b.md").write_text("plain\n")
    (bad / "c.md").write_text(PASSWORD + "\n")
    assert precheck.main([str(clean), str(bad)]) == 1
    assert capsys.readouterr().out == ("  c.md:1 holds a password or token in the text\n"
                                       "Checked 3 files: 1 problem to fix before saving.\n")
    assert precheck.main([str(bad), str(clean)]) == 1
    assert precheck.main([str(clean), str(clean)]) == 0


def test_an_empty_folder_passes_and_says_it_read_nothing(tmp_path, capsys):
    repo(tmp_path)
    assert precheck.main([str(tmp_path)]) == 0
    assert capsys.readouterr().out == "Checked 0 files: nothing private, no secrets.\n"


def test_a_folder_that_is_not_there_is_read_as_empty(tmp_path, capsys):
    """As it stands today (in the handoff note as a question): a mistyped folder name passes."""
    assert precheck.main([str(tmp_path / "no-such-folder")]) == 0
    assert capsys.readouterr().out == "Checked 0 files: nothing private, no secrets.\n"


# ------------------------------------------------------------ how it is run

def test_with_no_folder_named_it_reads_the_one_it_is_run_in(tmp_path, monkeypatch, capsys):
    repo(tmp_path)
    (tmp_path / "leak.txt").write_text(GH + "\n")
    monkeypatch.chdir(tmp_path)
    assert precheck.main([]) == 1
    monkeypatch.setattr(sys, "argv", ["precheck"])
    assert precheck.main() == 1
    (tmp_path / "leak.txt").unlink()
    (tmp_path / "ok.md").write_text("plain\n")
    monkeypatch.setattr(sys, "argv", ["precheck", "."])
    assert precheck.main() == 0
    assert capsys.readouterr().out.splitlines()[-1] == "Checked 1 file: nothing private, no secrets."


def test_run_as_a_program_its_exit_code_says_whether_to_save(tmp_path):
    repo(tmp_path)
    (tmp_path / "ok.md").write_text("plain\n")

    def run():
        return subprocess.run([sys.executable, "-m", "tidewater_toolkit.precheck", str(tmp_path)],
                              capture_output=True, text=True)
    done = run()
    assert (done.returncode, done.stdout, done.stderr) == (0, "Checked 1 file: nothing private, no secrets.\n", "")
    (tmp_path / "leak.txt").write_text(GH + "\n")
    done = run()
    assert done.returncode == 1 and GH not in done.stdout + done.stderr
    assert done.stdout == "  leak.txt:1 holds a GitHub token\nChecked 2 files: 1 problem to fix before saving.\n"


def test_the_module_run_by_name_ends_with_the_checks_answer(tmp_path, monkeypatch):
    repo(tmp_path)
    (tmp_path / "leak.txt").write_text(GH + "\n")
    monkeypatch.setattr(sys, "argv", ["precheck", str(tmp_path)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)     # the module is already loaded by this test file
        with pytest.raises(SystemExit) as stop:
            runpy.run_module("tidewater_toolkit.precheck", run_name="__main__")
    assert stop.value.code == 1


# ------------------------------------------------------------ what is saved is what git add took

def test_a_secret_that_is_staged_is_found_though_the_file_was_corrected_since(tmp_path, capsys):
    repo(tmp_path)
    (tmp_path / "part").mkdir()
    for name in ("corrected.txt", "part/deleted.txt"):
        (tmp_path / name).write_text("plain\n" + GH + "\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    (tmp_path / "corrected.txt").write_text("plain\n")
    (tmp_path / "part/deleted.txt").unlink()
    assert precheck.main([str(tmp_path)]) == 1
    said = capsys.readouterr().out
    staged = "holds a GitHub token, in the version marked for saving (git add)"
    assert f"  corrected.txt:2 {staged}\n  deleted.txt:2 {staged}\nChecked 1 file: 2 problems" in said and GH not in said
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    assert precheck.main([str(tmp_path)]) == 0


def test_a_secret_in_both_versions_is_named_once(tmp_path, capsys):
    repo(tmp_path)
    (tmp_path / "leak.txt").write_text(GH + "\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    (tmp_path / "leak.txt").write_text(GH + "\nmore\n")
    assert precheck.main([str(tmp_path / ".")]) == 1
    assert capsys.readouterr().out == "  leak.txt:1 holds a GitHub token\nChecked 1 file: 1 problem to fix before saving.\n"


def test_a_text_file_too_large_to_search_does_not_pass_and_a_picture_does(tmp_path, capsys):
    repo(tmp_path)
    (tmp_path / "picture.png").write_bytes(b"\x89PNG\0" + b"x" * precheck.MAX_BYTES)
    assert precheck.main([str(tmp_path)]) == 0
    (tmp_path / "big.txt").write_bytes(b"x" * precheck.MAX_BYTES + "é".encode())
    assert precheck.main([str(tmp_path)]) == 1
    assert "  big.txt is too large to search (over 2,000,000 bytes)\n" in capsys.readouterr().out
