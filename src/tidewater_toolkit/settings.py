"""Settings: one TOML file plus environment overrides, checked at start, with plain errors.

A tool describes its settings as a frozen dataclass whose fields all have defaults (every default
is a setting a buyer may change). The kit reads the file, accepts it flat or grouped in tables,
checks each value's type from the field's type, applies environment overrides, and then runs the
tool's own validate() on the result.

Order: the defaults, then the file (path given, or the one the tool's file variable names), then
environment variables named PREFIX + FIELD in capitals (for example BUCKETS_MANAGED_BY).
In a variable, a list is comma-separated text and a table is JSON.

Anything wrong is one SettingsError, one plain line with the fix: an unknown name with the nearest real one, a
value of the wrong type with the right form, a file that cannot be read. A tool that renames or drops a setting
lists it in old_names, {old: new name, or a few words on why it went}; a file or variable that still has the old
name is then told what to write instead. A value is never shown (it may be private), only its type.
"""

from __future__ import annotations

import difflib
import json
import os
import tomllib
import typing
from dataclasses import fields, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, TypeVar

T = TypeVar("T")

# Where the Debian packages keep a tool's settings, and what its pages saved: closed to the computer's other users.
PACKAGED = (Path("/etc/tidewater"), Path("/var/lib/tidewater"))
ADMIN_ONLY = "Only an administrator of this computer can do this. Run it with sudo."


class SettingsError(ValueError):
    """The settings are not valid. The message says which setting and why."""


class AdminOnly(SettingsError):
    """The settings are an installed tool's own, and this user may not read them. One plain line, always the same."""

    def __init__(self) -> None:
        super().__init__(ADMIN_ONLY)


class TomlProblem(ValueError):
    """A TOML file that cannot be read. The words follow the file's name: "is not valid TOML: ..."."""


# What each kind of setting looks like, and how it is written.
_FORMS = {"list": ("a list of text values", '["one", "two"]'), "table": ("a table", '{ name = "value" }'),
          "int": ("a whole number", "30 (no quotes)"), "bool": ("true or false", "true (no quotes)"),
          "str": ("text", '"words" (in quotes)')}
_MAX_SHOWN = 60


def shown(value: Any) -> str:
    """A name or short value for a message: as it is when plain, else escaped, and cut when long."""
    try:
        text = value if isinstance(value, str) else repr(value)
    except ValueError:              # a whole number with more digits than Python will write
        return "a very long number"
    cut = text if len(text) <= _MAX_SHOWN else text[:_MAX_SHOWN] + "..."
    return cut if cut.isprintable() else repr(cut)[1:-1]


def _quoted(name: Any) -> str:
    text = str(name)
    return repr(text if len(text) <= _MAX_SHOWN else text[:_MAX_SHOWN] + "...")


def near(name: Any, known: Iterable[str]) -> str:
    """"; did you mean menu_label?" for a typo, a capital or a hyphen in a known name, else ""."""
    asked = str(name)[:200].lower().replace("-", "_").strip()
    found = difflib.get_close_matches(asked, sorted(known), n=1, cutoff=0.75)
    return f"; did you mean {found[0]}?" if found else ""


def type_words(value: Any) -> str:
    """What a value from a file is, in words: "text", "a whole number", "a list"."""
    for kind, words in ((bool, "true or false"), (int, "a whole number"), (float, "a number with a point"),
                        (str, "text"), ((list, tuple), "a list"), (Mapping, "a table")):
        if isinstance(value, kind):     # type: ignore[arg-type]
            return words
    return "empty" if value is None else "a date or time"


def shown_path(path: str | os.PathLike[str]) -> str:
    """A file's path for a message, whole, on one line."""
    text = os.fspath(path)
    return text if text.isprintable() else repr(text)[1:-1]


def home_path(path: str | os.PathLike[str]) -> Path:
    """The path with ~ filled in, or TomlProblem when this machine has no such home folder."""
    try:
        return Path(path).expanduser()
    except RuntimeError:
        raise TomlProblem("is in a home folder this machine does not have; give the full path") from None


def shared_file(path: str | os.PathLike[str] | None, environ: Mapping[str, str] | None, variable: str, default: str | os.PathLike[str],
                what: str, error: Callable[[str], Exception]) -> Path:
    """Where a file that all tools share is: the path given, else the one in this environment variable, else the default.
    what: how the message names it. error: makes the caller's own error from that message."""
    chosen = path or (os.environ if environ is None else environ).get(variable) or default
    try:
        return home_path(chosen)
    except TomlProblem as e:
        raise error(f"{what} {shown_path(chosen)} {e}") from None


def closed_to_you(path: str | os.PathLike[str]) -> bool:
    """Whether this is an installed tool's own file that this user may not read: a command then raises AdminOnly.
    A file somebody named elsewhere keeps its own words, as sudo may not be the way to that one."""
    try:
        real = Path(path).expanduser().resolve()
        return any(folder in real.parents for folder in PACKAGED) and real.exists() and not os.access(real, os.R_OK)
    except PermissionError:         # in a folder that is closed too
        return True
    except (OSError, ValueError, RuntimeError):     # a name no file can have, or no such home folder
        return False


def toml_text(value: str) -> str:
    """A text as TOML writes it, in quotes, on one line. Hidden characters are escaped, as TOML refuses them bare."""
    # JSON's escapes are TOML's too; TOML also wants DEL escaped.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_table(path: str | os.PathLike[str]) -> dict[str, Any]:
    """A TOML file's table. TomlProblem in plain words when it cannot be read, whatever is in it;
    FileNotFoundError when there is no such file, for the caller to say what that means."""
    p = home_path(path)
    try:
        text = p.read_text(encoding="utf-8-sig")    # Windows editors may put a mark in front
    except FileNotFoundError:
        raise
    except IsADirectoryError:
        raise TomlProblem("is a folder; name the file in it") from None
    except OSError as e:
        raise TomlProblem(f"cannot be read ({e.strerror or type(e).__name__})") from None
    except UnicodeDecodeError:
        raise TomlProblem("is not UTF-8 text; save it as UTF-8") from None
    except ValueError:
        raise TomlProblem("has a name no file can have") from None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise TomlProblem(f"is not valid TOML: {e}") from None
    except RecursionError:
        raise TomlProblem("is not valid TOML: lists or tables nested too deeply") from None
    except ValueError:
        raise TomlProblem("is not valid TOML: a whole number in it is too long") from None


def _kind(tp: Any) -> str:
    origin = typing.get_origin(tp) or tp
    if origin is tuple or origin is list:
        return "list"
    if origin is dict:
        return "table"
    if tp is bool:
        return "bool"
    if tp is int:
        return "int"
    if tp is str:
        return "str"
    raise TypeError(f"settings fields must be text, whole numbers, true/false, lists of text or tables; not {tp!r}")


def kinds(cls: type) -> dict[str, str]:
    """Each field's kind: str, int, bool, list (of text) or table."""
    hints = typing.get_type_hints(cls)
    return {f.name: _kind(hints[f.name]) for f in fields(cls)}


def _not_a_setting(key: Any, known: set[str], old_names: Mapping[str, str], group: Any = None) -> SettingsError:
    where = f" (in [{shown(group)}])" if group is not None else ""
    if key in old_names:
        new = old_names[key]
        if new in known:
            return SettingsError(f"setting {_quoted(key)}{where} is now called {new}; rename it")
        return SettingsError(f"setting {_quoted(key)}{where} is no longer used ({new}); take it out")
    return SettingsError(f"unknown setting {_quoted(key)}{where}"
                         + (near(key, known) or "; check the spelling, or take it out"))


def flatten(data: Mapping[str, Any], known: set[str], old_names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Accept the settings flat, or grouped in tables ([names], [retention], ...): keys are the same.
    An unknown or old name is refused by its own name, inside a group too."""
    if not isinstance(data, Mapping):
        raise SettingsError(f"the settings must be a table of names and values, not {type_words(data)}")
    old = old_names or {}
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key in known:
            out[key] = value
            continue
        wrong = [k for k in value if k not in known] if isinstance(value, dict) else []
        if not isinstance(value, dict) or (wrong and key in old):
            raise _not_a_setting(key, known, old)
        if wrong:
            raise _not_a_setting(wrong[0], known, old, key)
        out.update(value)
    return out


def _wrong_type(key: str, kind: str, value: Any) -> SettingsError:
    words, example = _FORMS[kind]
    if kind == "list" and isinstance(value, (list, tuple)):
        n, item = next((n, v) for n, v in enumerate(value, 1) if not isinstance(v, str))
        found = f"item {n} is {type_words(item)}"
    else:
        found = f"it is {type_words(value)}"
    return SettingsError(f"{key} must be {words}, like {key} = {example}; {found}")


def coerce(cls: type, data: Mapping[str, Any], old_names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Check each value against its field's kind; lists become tuples, tables become dicts."""
    kind = kinds(cls)
    values: dict[str, Any] = {}
    for key, value in flatten(data, set(kind), old_names).items():
        k = kind[key]
        if k == "list":
            good = isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value)
        elif k == "table":
            good = isinstance(value, dict)
        elif k == "int":
            good = isinstance(value, int) and not isinstance(value, bool)
        else:
            good = isinstance(value, bool if k == "bool" else str)
        if not good:
            raise _wrong_type(key, k, value)
        values[key] = tuple(value) if k == "list" else dict(value) if k == "table" else value
    return values


def from_env(cls: type, prefix: str, environ: Mapping[str, str] | None = None,
             old_names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The overrides found in the environment, as raw values (checked by coerce)."""
    env = os.environ if environ is None else environ
    known = kinds(cls)
    for name, new in (old_names or {}).items():
        var = prefix + name.upper()
        if name in known or var not in env:
            continue
        if new in known:
            raise SettingsError(f"{var} is now called {prefix}{new.upper()}; rename the variable")
        raise SettingsError(f"{var} is no longer used ({new}); unset the variable")
    out: dict[str, Any] = {}
    for name, k in known.items():
        var = prefix + name.upper()
        if var not in env:
            continue
        text = env[var]
        if k == "list":
            out[name] = [v.strip() for v in text.split(",") if v.strip()]
        elif k == "table":
            example = ', like {"name": "value"}'
            try:
                out[name] = json.loads(text)
            except json.JSONDecodeError as e:
                raise SettingsError(f"{var} must be a JSON object{example} ({e.msg})") from None
            except RecursionError:
                raise SettingsError(f"{var} must be a JSON object{example} (it is nested too deeply)") from None
            except ValueError:
                raise SettingsError(f"{var} must be a JSON object{example} (a number in it is too long)") from None
            if not isinstance(out[name], dict):
                raise SettingsError(f"{var} must be a JSON object{example}; it is {type_words(out[name])}")
        elif k == "int":
            try:
                out[name] = int(text)
            except ValueError:
                raise SettingsError(f"{var} must be a whole number, like 30") from None
        elif k == "bool":
            if text.lower() not in ("true", "false", "1", "0", "yes", "no"):
                raise SettingsError(f"{var} must be true or false")
            out[name] = text.lower() in ("true", "1", "yes")
        else:
            out[name] = text
    return out


def from_dict(cls: type[T], data: Mapping[str, Any], base: T | None = None,
              validate: Callable[[T], None] | None = None, old_names: Mapping[str, str] | None = None) -> T:
    """Apply checked values to a base or defaults, then run optional validation."""
    settings = replace(base if base is not None else cls(), **coerce(cls, data, old_names))
    if validate is not None:
        validate(settings)
    return settings


def read_toml(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Parse a TOML file; SettingsError in one plain line for a missing file or one that cannot be read."""
    try:
        return toml_table(path)
    except FileNotFoundError:
        raise SettingsError(f"settings file not found: {shown_path(home_path(path))}") from None
    except TomlProblem as e:
        if closed_to_you(path):
            raise AdminOnly from None
        raise SettingsError(f"settings file {e} (file: {shown_path(path)})") from None


def load(cls: type[T], path: str | os.PathLike[str] | None = None, *, file_env: str | None = None,
         env_prefix: str | None = None, environ: Mapping[str, str] | None = None,
         validate: Callable[[T], None] | None = None, old_names: Mapping[str, str] | None = None) -> T:
    """The settings in effect: defaults, then the file, then environment overrides, then validate.
    old_names: settings since renamed or dropped, {old: new name, or why it went}."""
    env = os.environ if environ is None else environ
    chosen = path or (env.get(file_env) if file_env else None) or None
    settings = cls()
    if chosen:
        data = read_toml(chosen)
        try:
            settings = from_dict(cls, data, settings, old_names=old_names)
        except SettingsError as e:
            raise SettingsError(f"{e} (settings file: {shown_path(chosen)})") from None
    if env_prefix:
        overrides = from_env(cls, env_prefix, env, old_names)
        if overrides:
            settings = from_dict(cls, overrides, settings)
    if validate is not None:
        validate(settings)
    return settings


def to_dict(settings: Any) -> dict[str, Any]:
    """The settings as plain JSON-ready values (tuples as lists)."""
    out: dict[str, Any] = {}
    for f in fields(settings):
        v = getattr(settings, f.name)
        out[f.name] = list(v) if isinstance(v, tuple) else (dict(v) if isinstance(v, dict) else v)
    return out
