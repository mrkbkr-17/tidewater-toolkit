"""Files on a full or read-only disk.

Whatever goes wrong while a file is saved, the file that was there is byte for byte the same, nothing is left beside it,
and the message is one plain line. The faults are put in at each step the save takes; a file size limit, /dev/full and a
folder that takes no files are the system's own refusals, with nothing made up.
"""

from __future__ import annotations

import errno
import json
import os
import resource
import stat
import subprocess
import sys
from contextlib import contextmanager

import pytest
from tidewater_toolkit import console, files, naming, plan, schedule, serve, tags
from tidewater_toolkit.apply import run_calls
from tidewater_toolkit.plan import Call, PlanError

SEALED = plan.seal({"kind": "demo/plan", "version": 1, "notes": "x" * 5000})
PLUG_IN = console.PlugIn("demo", "http://127.0.0.1:1", "/made/up")


def save_token_copy(p):
    source = p.parent.parent / "source.token"
    source.write_text("made-up-" + "x" * 40)
    console.write_token_copy(source, p)


# Every file the toolkit saves for a tool: the name it is saved under, and how.
WRITERS = {
    "plan": ("p.json", lambda p: plan.write_file(p, SEALED)),
    "undo": ("undo.json", lambda p: files.write_whole(p, json.dumps(SEALED), 0o600, "the undo file")),
    "tags": ("tags.toml", lambda p: tags.save_rules([tags.TagRule("Owner")], p)),
    "naming": ("naming.toml", lambda p: naming.save_naming({"s3": "{scope}-{environment}-{code}"}, p)),
    "timer": ("a.timer", lambda p: schedule.write_files(p.parent, {"a.timer": "x" * 5000})),
    "plug-in": ("demo.json", lambda p: console.write_plug_in(p.parent, PLUG_IN)),
    "token copy": ("demo.token", save_token_copy),
}
# The step that fails, the error the system gives, and the words for it.
FAULTS = [("open", errno.ENOSPC, "the disk is full"), ("open", errno.EROFS, "the disk is read-only"),
          ("open", errno.EACCES, "permission denied"), ("write", errno.ENOSPC, "the disk is full"),
          ("write", errno.EDQUOT, "your space on this disk is used up"), ("write", errno.EIO, "the disk reported an error"),
          ("fsync", errno.ENOSPC, "the disk is full"), ("fsync", errno.EIO, "the disk reported an error"),
          ("replace", errno.ENOSPC, "the disk is full"), ("replace", errno.EBUSY, "held in place by the system"),
          ("replace", errno.EROFS, "the disk is read-only")]


def break_disk(monkeypatch, step, code):
    """Make one step of a save fail. A write takes a part first, as a disk that fills up does."""
    real = getattr(os, step)
    parts = []

    def fails(*a, **k):
        if step == "write" and not parts:
            parts.append(1)
            return real(a[0], bytes(a[1][:7]))
        raise OSError(code, os.strerror(code), "/a/name/nobody/knows.tmp")

    monkeypatch.setattr(files.os, step, fails)


def folder_state(folder):
    return {p.name: (p.read_bytes(), stat.S_IMODE(p.stat().st_mode)) for p in folder.iterdir()}


def plainly(e, words):
    text = str(e)
    assert words in text and "\n" not in text
    assert "Errno" not in text and ".tmp" not in text and "Traceback" not in text


@contextmanager
def no_file_larger_than(size):
    """The system's own limit on a file's size: a write is cut short, then refused."""
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


# ------------------------------------------------------------ every file, every step

@pytest.mark.parametrize("old", [None, b'was = "there"'], ids=["new", "replaces"])
@pytest.mark.parametrize("step, code, words", FAULTS, ids=[f"{s}-{errno.errorcode[c]}" for s, c, _ in FAULTS])
@pytest.mark.parametrize("writer", WRITERS)
def test_a_failed_save_changes_nothing(writer, step, code, words, old, tmp_path, monkeypatch):
    name, save = WRITERS[writer]
    folder = tmp_path / "out"
    folder.mkdir()
    path = folder / name
    if old is not None:
        path.write_bytes(old)
        path.chmod(0o640)
    before = folder_state(folder)
    with monkeypatch.context() as m:
        break_disk(m, step, code)
        with pytest.raises(files.NotSaved) as e:
            save(path)
    plainly(e.value, words)
    assert str(path) in str(e.value) and e.value.errno == code and e.value.filename == str(path)
    assert folder_state(folder) == before
    save(path)                                  # space again: the same save works
    assert path.exists() and folder_state(folder) != before and len(list(folder.iterdir())) == 1


@pytest.mark.parametrize("code, words", [(errno.ENOSPC, "the disk is full"), (errno.EROFS, "the disk is read-only")])
def test_a_folder_that_cannot_be_made(code, words, tmp_path, monkeypatch):
    def no(*_a, **_k):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr("pathlib.Path.mkdir", no)
    for save in (lambda: tags.save_rules([tags.TagRule("Owner")], tmp_path / "new" / "t.toml"),
                 lambda: serve.make_token_file(tmp_path / "new" / "token"),
                 lambda: schedule.write_files(tmp_path / "new", {"a": "x"})):
        with pytest.raises(files.NotSaved) as e:
            save()
        plainly(e.value, words)
    assert list(tmp_path.iterdir()) == []


def test_a_token_that_could_not_be_saved_is_made_the_next_time(tmp_path, monkeypatch):
    path = tmp_path / "token"
    with monkeypatch.context() as m:
        break_disk(m, "write", errno.ENOSPC)
        with pytest.raises(files.NotSaved, match="the token file could not be saved"):
            serve.make_token_file(path)
    assert list(tmp_path.iterdir()) == []       # half a token would be kept for good
    assert len(serve.read_token(serve.make_token_file(path))) >= serve.MIN_TOKEN_CHARS


# ------------------------------------------------------------ the system's own refusals

def test_a_write_the_system_cuts_short(tmp_path):
    path = plan.write_file(tmp_path / "p.json", plan.seal({"kind": "first"}))
    before = folder_state(tmp_path)
    with no_file_larger_than(1000), pytest.raises(PlanError) as e:
        plan.write_file(path, SEALED)
    plainly(e.value, "larger than this disk or user may write")
    assert folder_state(tmp_path) == before and plan.read_file(path) == plan.seal({"kind": "first"})


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="no /dev/full here")
def test_the_systems_own_full_disk():
    with pytest.raises(PlanError) as e:
        plan.write_file("/dev/full", SEALED)
    plainly(e.value, "the disk is full; free some space and try again")


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write anywhere")
def test_a_folder_and_a_file_that_may_not_be_written(tmp_path):
    path = tmp_path / "p.json"
    path.write_text("old")
    path.chmod(0o444)
    with pytest.raises(PlanError, match="permission denied"):       # a rename would have replaced it
        plan.write_file(path, SEALED)
    path.chmod(0o644)
    tmp_path.chmod(0o555)
    try:                                                            # the file may be written, but only in place
        with pytest.raises(PlanError, match="permission denied"):
            plan.write_file(path, SEALED)
    finally:
        tmp_path.chmod(0o755)
    assert path.read_text() == "old" and len(list(tmp_path.iterdir())) == 1


def test_a_file_on_a_read_only_disk_says_so(tmp_path, monkeypatch):
    path = tmp_path / "p.json"
    path.write_text("old")
    monkeypatch.setattr(files.os, "access", lambda *_a: False)
    monkeypatch.setattr(files.os, "statvfs", lambda _p: type("Disk", (), {"f_flag": os.ST_RDONLY})())
    with pytest.raises(PlanError) as e:
        plan.write_file(path, SEALED)
    plainly(e.value, "the disk is read-only; save it somewhere else")


def test_places_a_plan_cannot_be_saved(tmp_path):
    (tmp_path / "file").write_text("{}")
    for path, words in ((tmp_path, "it is a folder"), (tmp_path / "none" / "p", "no such folder"),
                        (tmp_path / "file" / "p", "its folder is a file"), (tmp_path / ("x" * 300), "name is too long"),
                        ("a" + chr(0), "not a path")):
        with pytest.raises(PlanError) as e:
            plan.write_file(path, SEALED)
        plainly(e.value, words)
    with pytest.raises(files.NotSaved, match="its folder is a file"):
        schedule.write_files(tmp_path / "file", {"a": "x"})


# ------------------------------------------------------------ what a good save keeps

def test_permissions_and_links_are_kept(tmp_path):
    path, link = tmp_path / "p.json", tmp_path / "link.json"
    path.write_text("old")
    path.chmod(0o600)
    link.symlink_to(path)
    assert plan.write_file(link, SEALED) == link
    assert link.is_symlink() and plan.read_file(path) == SEALED and stat.S_IMODE(path.stat().st_mode) == 0o600
    new = plan.write_file(tmp_path / "new.json", SEALED)
    (tmp_path / "usual").write_text("")
    assert new.stat().st_mode == (tmp_path / "usual").stat().st_mode


def test_a_private_files_copy_is_private_from_the_start(tmp_path, monkeypatch):
    path, seen, real = tmp_path / "p.json", [], os.write
    path.write_text("old")
    path.chmod(0o600)
    monkeypatch.setattr(files.os, "write", lambda fd, b: (seen.append(stat.S_IMODE(os.fstat(fd).st_mode)), real(fd, b))[1])
    plan.write_file(path, SEALED)
    assert seen == [0o600]


def test_the_disk_has_the_file_before_it_takes_the_name(tmp_path, monkeypatch):
    steps = []
    for name in ("write", "fsync", "replace"):
        real = getattr(os, name)
        monkeypatch.setattr(files.os, name, lambda *a, _n=name, _r=real: (steps.append(_n), _r(*a))[1])
    plan.write_file(tmp_path / "p.json", SEALED)
    assert steps == ["write", "fsync", "replace", "fsync"]          # the last one is the folder


def test_a_file_system_without_fsync_still_saves(tmp_path, monkeypatch):
    break_disk(monkeypatch, "fsync", errno.EINVAL)
    assert plan.read_file(plan.write_file(tmp_path / "p.json", SEALED)) == SEALED


def test_standard_output_is_written_to_not_replaced(tmp_path):
    code = ("from tidewater_toolkit import plan; print('before', flush=True); "
            "plan.write_file('/dev/stdout', {'a': 1}); print('after')")
    piped = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert piped == 'before\n{\n  "a": 1\n}\nafter\n'
    with (tmp_path / "out").open("a") as f:
        subprocess.run([sys.executable, "-c", code], stdout=f, check=True)
    assert (tmp_path / "out").read_text() == piped and len(list(tmp_path.iterdir())) == 1


def test_a_stop_in_the_middle_leaves_nothing(tmp_path, monkeypatch):
    def stop(*_a):
        raise KeyboardInterrupt

    monkeypatch.setattr(files.os, "fsync", stop)
    with pytest.raises(KeyboardInterrupt):
        plan.write_file(tmp_path / "p.json", SEALED)
    assert list(tmp_path.iterdir()) == []


def test_the_first_trouble_is_said_when_the_clean_up_fails_too(tmp_path, monkeypatch):
    break_disk(monkeypatch, "write", errno.ENOSPC)
    break_disk(monkeypatch, "unlink", errno.EROFS)
    with pytest.raises(files.NotSaved, match="the disk is full"):
        files.write_whole(tmp_path / "f", "x" * 100)


# ------------------------------------------------------------ before and during an apply

def test_check_save_finds_a_full_disk_before_anything_changes(tmp_path, monkeypatch):
    path = tmp_path / "undo.json"
    files.check_save(path, what="the undo file")
    assert list(tmp_path.iterdir()) == []
    path.write_text("old")
    before = folder_state(tmp_path)
    files.check_save(path)
    with no_file_larger_than(1000), pytest.raises(files.NotSaved, match="the undo file could not be saved"):
        files.check_save(path, what="the undo file")
    files.check_save(path, room=500)
    break_disk(monkeypatch, "fsync", errno.ENOSPC)
    with pytest.raises(files.NotSaved, match="the disk is full"):
        files.check_save(path)
    assert folder_state(tmp_path) == before


def test_check_save_sends_nothing_to_a_pipe():
    code = "from tidewater_toolkit import files; files.check_save('/dev/stdout')"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, check=True).stdout == b""


def test_an_apply_goes_on_and_keeps_its_results_when_they_cannot_be_written_down(tmp_path, monkeypatch):
    made, calls = [], [Call(op, {}, "why", "s3") for op in ("CreateBucket", "PutBucketTagging", "PutBucketPolicy")]

    class Client:
        def __getattr__(self, name):
            return lambda **_k: made.append(name)

    entries = []

    def keep(entry):
        entries.append(entry)
        files.write_whole(tmp_path / "run.json", json.dumps(entries), what="the run's record")

    with monkeypatch.context() as m:
        break_disk(m, "write", errno.ENOSPC)
        run = run_calls(calls, lambda _c: Client(), on_call=keep)
    assert made == ["create_bucket", "put_bucket_tagging", "put_bucket_policy"]
    assert run.ok and [e["operation"] for e in run.entries] == [c.operation for c in calls]
    plainly(run.unsaved, "the run's record could not be saved (the disk is full")
    assert list(tmp_path.iterdir()) == []
    assert run_calls(calls, lambda _c: Client(), on_call=keep).unsaved is None

    def raw(_entry):
        raise OSError(errno.EROFS, "Read-only file system", "/x")

    assert run_calls(calls, lambda _c: Client(), on_call=raw).unsaved == "the disk is read-only; save it somewhere else"

    def bug(_entry):
        raise KeyError("a mistake in the tool")

    with pytest.raises(KeyError):               # only a disk's trouble is passed over
        run_calls(calls, lambda _c: Client(), on_call=bug)


def test_a_run_that_fails_on_a_full_disk_says_both(monkeypatch):
    class Client:
        def put_bucket_tagging(self, **_k):
            raise ValueError("no")

    def keep(_entry):
        raise OSError(errno.ENOSPC, "No space left on device")

    run = run_calls([Call("PutBucketTagging", {}, "why", "s3")], lambda _c: Client(), on_call=keep)
    assert run.failed == "PutBucketTagging" and run.code == "ValueError" and "the disk is full" in run.unsaved
