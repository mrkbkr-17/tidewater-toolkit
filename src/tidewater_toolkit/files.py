"""Files saved whole or not at all, with plain words when the disk is full or read-only.

write_whole writes beside the file under a name of its own, makes sure the disk has taken it, then renames it over the
file. A reader finds the old file or the new one, never a part, and a save that fails leaves the old file as it was and
nothing beside it. Plan files, tag and naming rules, tokens and timer files are saved this way; a tool uses it for its
own files too (what an apply did, how to undo it).

write_private saves what only the tool itself reads: owner-only, and at that very name.

check_save is for before a change is made: it tries the same save with made-up content and takes it away again, so a
tool finds out that it cannot keep an undo file while nothing has changed yet. It is a check, not a promise: another
program can fill the disk a moment later.

Every problem is one NotSaved. It is an OSError, so code that catches those still works; its text is for people.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import stat
from collections.abc import Callable
from pathlib import Path

from . import measure

ASIDE = ".tidewater-"         # how the name of a file that is still being written starts
ROOM = 256 * measure.KB       # what check_save tries: far more than an undo file or a result takes
# The output of this very program, by the names the system gives it. It may be a file the shell opened, which must be
# written to and not replaced.
_OWN_OUTPUT = re.compile(r"/dev/(stdout|stderr|fd/\d+)|/proc/(self|\d+)/fd/\d+")
_WORDS = {
    errno.ENOSPC: "the disk is full; free some space and try again",
    errno.EDQUOT: "your space on this disk is used up; free some space and try again",
    errno.EROFS: "the disk is read-only; save it somewhere else",
    errno.EACCES: "permission denied",
    errno.EPERM: "permission denied",
    errno.ENOENT: "there is no such folder",
    errno.ENOTDIR: "its folder is a file",
    errno.EISDIR: "it is a folder; name a file in it",
    errno.ENAMETOOLONG: "its name is too long",
    errno.EFBIG: "it is larger than this disk or user may write",
    errno.EBUSY: "the file is held in place by the system, as a single file shared with a container is; "
                 "save it somewhere else",
    errno.EIO: "the disk reported an error",
}
# Windows writes a \r before every \n unless told that the file is bytes; no other system has the flag.
_BYTES = getattr(os, "O_BINARY", 0)
# fsync on a file system that has none: the file is written all the same.
_NO_SYNC = (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS)
# link on a file system that has none: the file is renamed into place instead.
_NO_LINKS = (errno.EPERM, errno.ENOTSUP, errno.ENOSYS)


class NotSaved(OSError):
    """A file that could not be saved. What was there before is unchanged. str() is one plain line; errno, strerror (the
    reason in plain words) and filename (the path as given) are set as on any OSError."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


def reason(e: OSError) -> str:
    """Why a file could not be saved, in plain words."""
    return _WORDS.get(e.errno or 0) or (e.strerror or type(e).__name__).lower()


def not_saved(e: OSError, path: object, what: str) -> NotSaved:
    """The NotSaved for an error of the system, in plain words. what: how the message names the file."""
    why = reason(e)
    problem = NotSaved(f"{what} could not be saved ({why}): {path}")
    problem.errno, problem.strerror, problem.filename = e.errno, why, str(path)
    return problem


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]      # a disk that is nearly full takes a part first, then says so


def _sync(fd: int) -> None:
    """Some disks say they are full only here, so nothing is renamed before it."""
    try:
        os.fsync(fd)
    except OSError as e:
        if e.errno not in _NO_SYNC:
            raise


def _sync_folder(folder: Path) -> None:
    """So the new name outlives a power cut. The file is already in place: a failure here is not a failed save."""
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _name_if_free(aside: Path, real: Path) -> bool:
    """Give a finished file its name unless that name is taken by now (False): a link is refused then, where a rename
    replaces."""
    try:
        os.link(aside, real)
    except FileExistsError:
        return False
    except OSError as e:
        if e.errno not in _NO_LINKS:
            raise
        os.replace(aside, real)
    return True


def _put(real: Path, data: bytes, mode: int | None, keep: bool = True, replace: bool = True, wait: bool = True,
         prefix: str = ASIDE) -> bool:
    """Write data beside real, then give it that name. False when replace is off and the name was taken by then."""
    aside = real.with_name(f"{prefix}{secrets.token_hex(8)}.tmp")
    made = False
    taken = True
    try:
        fd = os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BYTES, 0o666 if mode is None else mode)
        made = True
        try:
            _write_all(fd, data)
            # The umask took some away. Windows before Python 3.13 has no fchmod; its files have no such permissions, and
            # who may read one follows from its folder.
            if mode is not None and hasattr(os, "fchmod") and stat.S_IMODE(os.fstat(fd).st_mode) != mode:
                os.fchmod(fd, mode)
            if wait:
                _sync(fd)
        finally:
            os.close(fd)
        if keep and not replace:
            taken = _name_if_free(aside, real)        # the name beside it goes below
        elif keep:
            os.replace(aside, real)
            made = False
        if keep and wait:
            _sync_folder(real.parent)
    finally:
        if made:
            try:
                os.unlink(aside)
            except OSError:                   # a disk that just turned read-only: say what went wrong first
                pass
    return taken


def _save(path: str | os.PathLike[str], data: bytes, mode: int | None, keep: bool, replace: bool = True) -> None:
    given = os.path.abspath(path)
    real = Path(os.path.realpath(path))       # through a link, to the file it names
    try:
        there: int | None = real.stat().st_mode
    except FileNotFoundError:
        there = None
    if there is not None and stat.S_ISDIR(there):
        raise IsADirectoryError(errno.EISDIR, "Is a directory")
    if there is not None and not replace:
        return
    if _OWN_OUTPUT.fullmatch(given) or (there is not None and not stat.S_ISREG(there)):
        if keep:                              # a pipe or a device: there is nothing to rename over
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | _BYTES)     # after what the shell's file already holds
            try:
                _write_all(fd, data)
            finally:
                os.close(fd)
        return
    if there is not None and not os.access(real, os.W_OK):     # a rename would replace it all the same
        read_only = hasattr(os, "statvfs") and os.statvfs(real).f_flag & os.ST_RDONLY      # Windows has no statvfs
        raise OSError(errno.EROFS if read_only else errno.EACCES, "not writable")
    if mode is None and there is not None:
        mode = stat.S_IMODE(there)            # from the start, so a private file's copy is never open to others
    _put(real, data, mode, keep, replace)


def make_folder(folder: str | os.PathLike[str], mode: int = 0o777, what: str = "the folder") -> Path:
    """Make a folder and those above it, if missing. NotSaved when that cannot be."""
    p = Path(folder)
    try:
        p.mkdir(parents=True, exist_ok=True, mode=mode)
    except FileExistsError as e:
        raise not_saved(NotADirectoryError(errno.ENOTDIR, "Not a directory"), p, what) from e
    except OSError as e:
        raise not_saved(e, p, what) from e
    return p


def write_whole(path: str | os.PathLike[str], data: str | bytes, mode: int | None = None, what: str = "the file",
                replace: bool = True) -> Path:
    """Save the file in one step, or raise NotSaved and change nothing. Text is saved as UTF-8.

    mode: its permissions; without it a file already there keeps its own and a new one gets the usual. what: how the
    message names it ("the undo file"). A link keeps pointing at its file. A file that may not be written is refused, not
    replaced. A pipe or a device, /dev/stdout too, is written to as it is: what was sent before a failure stays sent.
    replace=False: a file already there stays as it is, also one that another program makes at the same moment."""
    try:
        _save(path, data.encode() if isinstance(data, str) else data, mode, keep=True, replace=replace)
    except OSError as e:
        raise not_saved(e, path, what) from e
    return Path(path)


def write_private(path: str | os.PathLike[str], data: str | bytes, *, mode: int = 0o600, wait: bool = True,
                  replace: bool = True, prefix: str = ASIDE, what: str = "the file",
                  error: Callable[[OSError], Exception] | None = None) -> bool:
    """Save a file of the tool's own state in one step, readable by its owner only: a key, a connection, a kept reading.

    Unlike write_whole it replaces the name itself. A link there is replaced and never followed, so nobody can lead a
    secret to another place, and a file that was made read-only is replaced too. Its folder must be there.
    wait=False does not wait for the disk: for what can be read again, as a power cut may then leave an empty file.
    replace=False keeps a file already there; the answer is whether this one was saved. prefix: how the name of the file
    beside it starts, for a tool that clears its own leftovers by name. mode: for the rare file others may read.
    error: makes the error to raise from the system's (lambda e: e raises that one as it is); without it, NotSaved."""
    try:
        return _put(Path(path), data.encode() if isinstance(data, str) else data, mode, replace=replace,
                    wait=wait, prefix=prefix)
    except OSError as e:
        problem = error(e) if error else not_saved(e, path, what)
        if problem is e:
            raise
        raise problem from e


def check_save(path: str | os.PathLike[str], room: int = ROOM, what: str = "the file") -> None:
    """Raise NotSaved when a file of this many bytes could not be saved there now. Leaves nothing behind, and a file
    already there is not touched. Call it before the first change, when that change must leave a file."""
    try:
        _save(path, bytes(room), 0o600, keep=False)
    except OSError as e:
        raise not_saved(e, path, what) from e
