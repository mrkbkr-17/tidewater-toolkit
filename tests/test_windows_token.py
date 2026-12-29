"""A tool started without --open reads its token file on Windows too, with the same safety. CI runs this file on Windows;
elsewhere a stand-in answers as Windows does."""

from __future__ import annotations

import ctypes
import os
import subprocess

import pytest
from tidewater_toolkit import serve, windows_access

ME = "S-1-5-21-1-2-3-1001"
OTHER = "S-1-5-21-1-2-3-1002"
OWN = f"O:{ME}D:AI(A;ID;FA;;;SY)(A;ID;FA;;;BA)(A;ID;FA;;;{ME})"          # a file in a person's own folder

FINE = [OWN,
        f"O:{ME}G:{ME}D:PAI(A;;FA;;;{ME})",
        f"O:{ME}D:(A;ID;FA;;;SY)(A;ID;FA;;;BA)(A;ID;FA;;;OW)",            # in a folder Python made with mode 0700
        f"O:BAD:(A;;FA;;;{ME})(A;;FA;;;SY)",                              # made as an administrator
        f"O:{ME}D:(D;;FA;;;WD)(A;;FA;;;{ME})"]
TOO_OPEN = [OWN + "(A;ID;0x1200a9;;;BU)",                                 # Users
            OWN + "(A;;FR;;;WD)",                                         # Everyone
            OWN + f"(A;;FR;;;{OTHER})",
            OWN + "(A;;FW;;;AU)",                                         # may only write: Linux refuses that too
            f"O:{ME}D:NO_ACCESS_CONTROL", f"O:{ME}", "",                  # no list: Windows lets everyone in
            OWN + "(XA;;FR;;;WD;(Member_of {SID(BA)}))", OWN + "(A;;FR)", OWN + "?"]      # not known: refused


@pytest.mark.parametrize("sddl", FINE)
def test_a_list_with_only_the_owner_is_fine(sddl):
    assert windows_access.only_owner(sddl, ME)


@pytest.mark.parametrize("sddl", TOO_OPEN)
def test_a_list_with_anyone_else_is_refused(sddl):
    assert not windows_access.only_owner(sddl, ME)


@pytest.fixture
def token(tmp_path):
    return serve.make_token_file(tmp_path / "tokens" / "demo.token")


def as_windows(monkeypatch, path, answer):
    os.chmod(path, 0o666)                     # what Windows says of every file
    monkeypatch.setattr(serve, "WINDOWS", True)
    monkeypatch.setattr(windows_access, "read", answer)


def test_the_token_is_read_on_windows(token, monkeypatch):
    as_windows(monkeypatch, token, lambda _p: (OWN, ME))
    assert len(serve.read_token(token)) >= serve.MIN_TOKEN_CHARS


def test_a_token_others_can_read_is_refused_on_windows_with_the_command_that_mends_it(token, monkeypatch):
    as_windows(monkeypatch, token, lambda _p: (OWN + "(A;;FR;;;WD)", ME))
    with pytest.raises(ValueError, match="readable by its owner only") as e:
        serve.read_token(token)
    assert f'icacls "{token}" /inheritance:r /grant:r "*{ME}:F"' in str(e.value) and "chmod" not in str(e.value)


def test_no_answer_from_windows_is_a_refusal(token, monkeypatch):
    def none(_p):
        raise OSError("Windows error 5")
    as_windows(monkeypatch, token, none)
    with pytest.raises(ValueError, match=r"did not say who can read .*Windows error 5"):
        serve.read_token(token)


@pytest.mark.skipif(os.name == "nt", reason="Linux and macOS")
@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o601])
def test_linux_and_macos_still_go_by_the_mode_and_never_ask_windows(mode, token, monkeypatch):
    monkeypatch.setattr(windows_access, "read", lambda _p: pytest.fail("asked Windows"))
    assert serve.read_token(token)
    os.chmod(token, mode)
    with pytest.raises(ValueError, match="chmod 600"):
        serve.read_token(token)


class Call:
    """One Windows call: takes argtypes and restype as the real one does."""

    def __init__(self, do):
        self.do = do

    def __call__(self, *a):
        return self.do(*a)


@pytest.mark.skipif(os.name == "nt", reason="the real calls are there")
@pytest.mark.parametrize("fails", ["", "GetNamedSecurityInfoW", "OpenProcessToken"])
def test_the_calls_to_windows_with_a_stand_in(fails, token, monkeypatch):
    texts = {k: ctypes.create_unicode_buffer(v) for k, v in {"sddl": OWN, "me": ME}.items()}
    freed, asked = [], []

    def give(ref, name):
        ref._obj.value = ctypes.addressof(texts[name])
        return 1

    def info(path, *a):
        asked.append(path)
        a[-1]._obj.value = 77
        return 5 if fails == "GetNamedSecurityInfoW" else 0

    def user(_token, _kind, buffer, _size, _needed):
        buffer[0] = 99
        return 1
    calls = {"GetNamedSecurityInfoW": info,
             "ConvertSecurityDescriptorToStringSecurityDescriptorW": lambda held, _v, _i, ref, _n: held.value == 77 and give(ref, "sddl"),
             "OpenProcessToken": lambda _p, _r, ref: fails != "OpenProcessToken",
             "GetTokenInformation": user,
             "ConvertSidToStringSidW": lambda sid, ref: sid == 99 and give(ref, "me"),
             "GetCurrentProcess": lambda: 1, "CloseHandle": lambda _h: 1, "LocalFree": lambda p: freed.append(p.value)}
    lib = type("Lib", (), {k: Call(v) for k, v in calls.items()})
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: lib, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    if fails:
        with pytest.raises(OSError, match="Windows error 5"):
            windows_access.read(token)
        return
    assert windows_access.read(token) == (OWN, ME)
    assert asked == [os.path.realpath(token)] and len(freed) == 3        # all that Windows handed out is given back


@pytest.mark.skipif(os.name != "nt", reason="needs a real Windows")
def test_on_a_real_windows(token):
    assert serve.read_token(token)
    subprocess.run(["icacls", str(token), "/grant", "*S-1-1-0:R"], check=True, capture_output=True)      # Everyone
    with pytest.raises(ValueError, match="readable by its owner only"):
        serve.read_token(token)
