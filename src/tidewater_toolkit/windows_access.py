"""Who may open a file on Windows, read from its access list (standard library only).

Windows gives every file the mode 0666 whoever may read it, so a mode check there says nothing. What counts is the
file's access list, which Windows writes out as one line of text (SDDL): O:<owner>D:<flags>(entry)(entry)...
"""

from __future__ import annotations

import ctypes
import os
import re
from typing import Any

# The system itself and this machine's administrators: they can open every file, as root can on Linux. OW is "whoever
# owns the file" and LA the built-in administrator.
_ALWAYS = frozenset({"SY", "BA", "LA", "OW", "S-1-5-18", "S-1-5-32-544", "S-1-3-4"})
_LIST = re.compile(r"(?:O:(?P<owner>S-[0-9-]+|[A-Z]{2}))?(?:G:(?:S-[0-9-]+|[A-Z]{2}))?D:(?P<flags>[A-Z_]*)(?P<entries>(?:\([^()]*\))*)")


def only_owner(sddl: str, me: str) -> bool:
    """True when the list lets in only the file's owner, me (a SID), the system and administrators. Any right for
    anyone else is too much, as any group or other bit is on Linux. A list that is missing (Windows then lets everyone
    in) or holds something not known here is a no."""
    found = _LIST.fullmatch(sddl)
    if not found or "NO_ACCESS_CONTROL" in found["flags"]:
        return False
    fine = _ALWAYS | {me, found["owner"]}
    for entry in re.findall(r"\(([^()]*)\)", found["entries"]):
        parts = entry.split(";")
        if len(parts) != 6 or (parts[0] != "D" and parts[5] not in fine):      # D takes access away; the rest give it
            return False
    return True


def read(path: str | os.PathLike[str]) -> tuple[str, str]:
    """The file's owner and access list as SDDL, and the SID of the person running this. OSError when Windows does not say."""
    dll: Any = getattr(ctypes, "WinDLL")
    advapi, kernel = dll("advapi32", use_last_error=True), dll("kernel32", use_last_error=True)
    ptr, text, number = ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32
    out = ctypes.POINTER
    advapi.GetNamedSecurityInfoW.argtypes = [text, ctypes.c_int, number, ptr, ptr, ptr, ptr, out(ptr)]
    advapi.GetNamedSecurityInfoW.restype = number
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [ptr, number, number, out(ptr), ptr]
    advapi.OpenProcessToken.argtypes = [ptr, number, out(ptr)]
    advapi.GetTokenInformation.argtypes = [ptr, ctypes.c_int, ptr, number, out(number)]
    advapi.ConvertSidToStringSidW.argtypes = [ptr, out(ptr)]
    kernel.GetCurrentProcess.argtypes, kernel.GetCurrentProcess.restype = [], ptr
    kernel.CloseHandle.argtypes = [ptr]
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ptr], ptr

    def must(ok: int) -> None:
        if not ok:
            raise OSError(f"Windows error {getattr(ctypes, 'get_last_error')()}")

    def taken(p: Any) -> str:
        """The text Windows made there, and its memory given back."""
        try:
            return ctypes.wstring_at(p.value)
        finally:
            kernel.LocalFree(p)

    owner_and_list = 0x1 | 0x4
    held, line = ptr(), ptr()
    failed = advapi.GetNamedSecurityInfoW(os.path.realpath(path), 1, owner_and_list, None, None, None, None, ctypes.byref(held))
    if failed:
        raise OSError(f"Windows error {failed}")
    try:
        must(advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(held, 1, owner_and_list, ctypes.byref(line), None))
    finally:
        kernel.LocalFree(held)
    sddl = taken(line)

    process, sid, size = ptr(), ptr(), number()
    must(advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x8, ctypes.byref(process)))       # 0x8: to ask only
    try:
        user = (ptr * 32)()                   # the answer starts with a pointer to the SID, which is in here too
        must(advapi.GetTokenInformation(process, 1, user, ctypes.sizeof(user), ctypes.byref(size)))      # 1: the user
        must(advapi.ConvertSidToStringSidW(user[0], ctypes.byref(sid)))
    finally:
        kernel.CloseHandle(process)
    return sddl, taken(sid)
