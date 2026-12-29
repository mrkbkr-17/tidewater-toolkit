"""Saving files works the same on Linux, macOS and Windows. CI runs this file on all three; on Linux the calls Windows does
not have are also taken away, so a save that needs one fails here before it reaches CI."""

from __future__ import annotations

import os

import pytest
from tidewater_toolkit import files, naming, plan, tags

NOT_ON_WINDOWS = ("fchmod", "statvfs")


@pytest.fixture(params=["as it is", "without what Windows lacks"], autouse=True)
def system(request, monkeypatch):
    if request.param != "as it is":
        for name in NOT_ON_WINDOWS:
            monkeypatch.delattr(files.os, name, raising=False)


@pytest.mark.parametrize("mode", [None, 0o600, 0o666])      # 0o666: the umask takes some away, so it must be set
def test_a_file_is_saved_and_saved_over_byte_for_byte(mode, tmp_path):
    path = tmp_path / "a.txt"
    for data in (b"one\ntwo\n", b"other\r\nlines\n\x00\x1a end"):       # new, then over what is there
        files.write_whole(path, data, mode)
        assert path.read_bytes() == data
    files.write_whole(path, "text\n", mode)
    assert path.read_bytes() == b"text\n" and os.listdir(tmp_path) == ["a.txt"]


def test_what_a_tool_saves_can_be_saved_again(tmp_path):
    sealed = plan.seal({"kind": "demo/plan", "version": 1})
    for _ in range(2):
        plan.write_file(tmp_path / "p.json", sealed)
        tags.save_rules([tags.TagRule("Owner")], tmp_path / "tags.toml")
        naming.save_naming({"s3": "{scope}-{environment}-{code}"}, tmp_path / "naming.toml")
    assert plan.read_file(tmp_path / "p.json") == sealed and len(os.listdir(tmp_path)) == 3


def test_a_file_that_may_not_be_written_is_refused_in_plain_words(tmp_path, monkeypatch):
    path = tmp_path / "a.txt"
    path.write_bytes(b"old")
    monkeypatch.setattr(files.os, "access", lambda *_a: False)
    with pytest.raises(files.NotSaved, match="permission denied"):
        files.write_whole(path, "new")
    assert path.read_bytes() == b"old" and os.listdir(tmp_path) == ["a.txt"]
