"""Settings files under odd input.

Whatever is in a tool's settings file, its variables, or the shared tags, naming, profile and package files, they are
read or refused with the module's own error: one plain line, not too long. The odd files come from a seeded
generator, so a failure repeats. Made-up values in temp folders; no network, no AWS.
"""

from __future__ import annotations

import os
import random
import re
from dataclasses import dataclass, field

import pytest
from tidewater_toolkit import deb, naming, tags
from tidewater_toolkit import settings as kit
from tidewater_toolkit.s3compat.profiles import ProfileError, load_profile
from tidewater_toolkit.settings import SettingsError

ESC, RLO, NUL, BACKSLASH = chr(0x1B), chr(0x202E), chr(0), chr(92)
PYTHON_WORDS = re.compile(r"Traceback|Errno|object has no|NoneType|<class |int_max_str|recursion|codec can't|unhashable|"
                          r"not subscriptable|not iterable|__init__|KeyError")
OLD = {"label": "name", "colour": "the console picks colours now"}


@dataclass(frozen=True)
class Demo:
    name: str = "demo"
    days: int = 7
    on: bool = False
    regions: tuple[str, ...] = ("us-east-1",)
    keys: dict[str, str] = field(default_factory=dict)


def plain(error, kind):
    words = str(error)
    assert type(error) is kind and words.isprintable() and len(words) < 700, words
    assert not PYTHON_WORDS.search(words), words
    return words


def said(tmp_path, text, **kw):
    """The one line a settings file is refused with, without the file's name at its end."""
    f = tmp_path / "s.toml"
    f.write_bytes(text if isinstance(text, bytes) else text.encode())
    with pytest.raises(SettingsError) as e:
        kit.load(Demo, f, environ={}, **kw)
    words = plain(e.value, SettingsError)
    assert str(f) in words
    return words.removesuffix(f" (settings file: {f})")


@pytest.mark.parametrize("text, words", [
    ("nmae = 'x'", "unknown setting 'nmae'; did you mean name?"),
    ("Regions = []", "unknown setting 'Regions'; did you mean regions?"),
    ("[time]\ndays = 1\ndayz = 2", "unknown setting 'dayz' (in [time]); did you mean days?"),
    ("shape = 1", "unknown setting 'shape'; check the spelling, or take it out"),
    ("[time.more]\ndays = 1", "unknown setting 'more' (in [time]); check the spelling, or take it out"),
    ('"a' + BACKSLASH + 'nb" = 1', "unknown setting 'a" + BACKSLASH + "nb'; check the spelling, or take it out"),
])
def test_an_unknown_key_is_named_with_the_nearest_one(tmp_path, text, words):
    assert said(tmp_path, text) == words


@pytest.mark.parametrize("text, words", [
    ("days = '7'", "days must be a whole number, like days = 30 (no quotes); it is text"),
    ("days = 1.5", "days must be a whole number, like days = 30 (no quotes); it is a number with a point"),
    ("on = 'true'", "on must be true or false, like on = true (no quotes); it is text"),
    ("name = 2026-12-19", 'name must be text, like name = "words" (in quotes); it is a date or time'),
    ("regions = 'x'", 'regions must be a list of text values, like regions = ["one", "two"]; it is text'),
    ("regions = ['x', 1]",
     'regions must be a list of text values, like regions = ["one", "two"]; item 2 is a whole number'),
    ("[[keys]]\na = 1", 'keys must be a table, like keys = { name = "value" }; it is a list'),
])
def test_a_wrong_type_is_named_with_the_right_form(tmp_path, text, words):
    assert said(tmp_path, text) == words


def test_a_value_is_never_shown(tmp_path):
    for line in ("days = 'made-up-private'", "on = 'made-up-private'", "keys = 'made-up-private'"):
        assert "private" not in said(tmp_path, line)
    for var in ("X_DAYS", "X_ON", "X_KEYS"):
        with pytest.raises(SettingsError) as e:
            kit.load(Demo, env_prefix="X_", environ={var: "made-up-private"})
        assert var in str(e.value) and "private" not in str(e.value)


@pytest.mark.parametrize("text, words", [
    ("label = 'x'", "setting 'label' is now called name; rename it"),
    ("[names]\nlabel = 'x'", "setting 'label' (in [names]) is now called name; rename it"),
    ("[label]\na = 1", "setting 'label' is now called name; rename it"),
    ("colour = 1", "setting 'colour' is no longer used (the console picks colours now); take it out"),
])
def test_an_old_name_says_what_to_write_instead(tmp_path, text, words):
    assert said(tmp_path, text, old_names=OLD) == words


def test_an_old_name_may_still_head_a_group(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text("[label]\ndays = 3\n")
    assert kit.load(Demo, f, environ={}, old_names=OLD).days == 3


def test_an_old_variable_is_named_and_only_when_the_tool_lists_it():
    for var, words in (("X_LABEL", "X_LABEL is now called X_NAME; rename the variable"),
                       ("X_COLOUR", "X_COLOUR is no longer used (the console picks colours now); unset the variable")):
        with pytest.raises(SettingsError) as e:
            kit.load(Demo, env_prefix="X_", environ={var: "x"}, old_names=OLD)
        assert str(e.value) == words
        assert kit.load(Demo, env_prefix="X_", environ={var: "x"}) == Demo()


# ------------------------------------------------------------ files that cannot be read

UNREADABLE = [
    (b'name = "\xe9"', "is not UTF-8 text; save it as UTF-8"),
    ('name = "x"'.encode("utf-16"), "is not UTF-8 text; save it as UTF-8"),
    (b"a = " + b"[" * 5000, "nested too deeply"),
    (b"a = " + b"9" * 5000, "a whole number in it is too long"),
    (b"a = \x00", "is not valid TOML"),
    (b"a = 1\na = 2", "is not valid TOML"),
]


def package(path):
    return deb.load(path.parent)


READERS = [(lambda p: kit.load(Demo, p, environ={}), SettingsError), (tags.load_rules, tags.TagRulesError),
           (naming.load_naming, naming.NamingError), (load_profile, ProfileError), (package, deb.DebError)]
NAMES = ["settings", "tags", "naming", "profile", "package"]


@pytest.mark.parametrize("read, kind", READERS, ids=NAMES)
def test_a_file_that_cannot_be_read_says_what_to_do(tmp_path, read, kind):
    f = tmp_path / "pyproject.toml"
    for content, words in UNREADABLE:
        f.write_bytes(content)
        with pytest.raises(kind) as e:
            read(f)
        assert words in plain(e.value, kind)
    f.unlink()
    f.mkdir()
    with pytest.raises(kind) as e:
        read(f)
    assert "is a folder" in plain(e.value, kind)


@pytest.mark.parametrize("read, kind", READERS[:4], ids=NAMES[:4])
def test_a_path_no_file_can_have(read, kind):
    for path, words in (("~no-such-person/x.toml", "a home folder this machine does not have"),
                        ("a" + NUL, "a name no file can have"), ("x" * 300, "cannot be read")):
        with pytest.raises(kind) as e:
            read(path)
        assert words in plain(e.value, kind)


def test_a_mark_windows_editors_put_in_front_is_passed_over(tmp_path):
    f = tmp_path / "s.toml"
    f.write_bytes(b"\xef\xbb\xbfdays = 3\r\n")
    assert kit.load(Demo, f, environ={}).days == 3


@pytest.mark.parametrize("value, words", [
    ("[" * 100_000, "nested too deeply"), ('{"a": ' + "9" * 5000 + "}", "too long"), ("[]", "it is a list"),
    ("null", "it is empty"),
], ids=["deep", "digits", "list", "null"])
def test_an_odd_table_variable_is_named(value, words):
    with pytest.raises(SettingsError) as e:
        kit.load(Demo, env_prefix="X_", environ={"X_KEYS": value})
    got = plain(e.value, SettingsError)
    assert got.startswith("X_KEYS must be a JSON object, like ") and words in got


# ------------------------------------------------------------ any file at all

def toml(value):
    """value as a TOML text, every unusual character escaped."""
    return '"' + "".join(c if c.isascii() and c.isprintable() and c not in '"' + BACKSLASH
                         else BACKSLASH + "u%04X" % ord(c) for c in value) + '"'


WORDS = ["", "x", "x" * 900, "a\nb", ESC + "[2J", RLO, NUL, "{", "{a.b}", "{scope}", "required", "https://{region}{",
         "http://[::1", "aws:x", "us-east-1", "tw-demo", "Owner"]
KEYS = ["name", "days", "on", "regions", "keys", "nmae", "label", "version", "tag", "rules", "key", "rule", "values",
        "help", "s3", "redshift_schema", "ec2_server", "pattern", "profile", "endpoint", "features", "prices", "notes", "addressing",
        "default_region", "encryption_kinds", "endpoint_values", "project", "tool", "tidewater", "deb", "scripts",
        "summary", "maintainer", "serve", "commands", "environment", "license", "description", "secret_key", *WORDS]
ATOMS = [toml(w) for w in WORDS] + ["0", "-1", "1", "0x" + "f" * 5000, "1.5", "nan", "-inf", "true", "false",
                                    "2026-12-19", "02:30:00"]


def value(r, depth=0):
    how = r.random()
    if depth > 2 or how < 0.5:
        return r.choice(ATOMS)
    if how < 0.75:
        return "[" + ", ".join(value(r, depth + 1) for _ in range(r.randrange(4))) + "]"
    return "{" + ", ".join(f"{toml(k)} = {value(r, depth + 1)}" for k in r.sample(KEYS, r.randrange(4))) + "}"


GOOD = {
    "settings": {"name": '"x"', "days": "1", "on": "true", "regions": '["x"]', "keys": '{a = "b"}'},
    "tags": {"version": "1", "tag": '[{key = "Owner", rule = "required", values = ["a"], help = "x"}]'},
    "naming": {"version": "1", "s3": '{pattern = "{scope}-{environment}-{code}"}'},
    "profile": {"key": '"made-up"', "label": '"Made-up"', "endpoint": '"https://{region}.example.com"',
                "regions": '["a"]', "features": '["versioning"]', "default_region": '"a"', "prices": "{egress_gb = 1}",
                "notes": '{cors = "x"}', "encryption_kinds": '["SSE-S3"]', "addressing": '"path"'},
    "package": {"project": '{name = "tidewater-demo", version = "1.2.3", description = "x", license = "x", '
                           'scripts = {tw-demo = "demo:main"}}',
                "tool": '{tidewater = {deb = {summary = "x", maintainer = "Example <packages@example.com>", '
                        'serve = ["tw-demo"]}}}'},
}


# The same files' inner tables, changed one field at a time.
INNER = {
    "tags": ("tag", "[{%s}]", {"key": '"Owner"', "rule": '"required"', "values": '["a"]', "help": '"x"'}),
    "naming": ("s3", "{%s}", {"pattern": '"{scope}-{environment}-{code}"'}),
    "package": ("tool", "{tidewater = {deb = {%s}}}", {
        "summary": '"x"', "maintainer": '"Example <packages@example.com>"', "serve": '["tw-demo"]',
        "commands": '["tw-demo"]', "environment": '{A = "b"}', "settings": '""', "depends": '["x"]', "tool": '"demo"'}),
}


@pytest.mark.parametrize("what", NAMES)
def test_the_good_files_read(tmp_path, what):
    f = tmp_path / "pyproject.toml"
    f.write_text("".join(f"{k} = {v}\n" for k, v in GOOD[what].items()))
    READERS[NAMES.index(what)][0](f)


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("what", NAMES)
def test_any_file_is_read_or_refused_in_one_plain_line(tmp_path, what, seed):
    r = random.Random(f"{what}-{seed}")
    read, kind = READERS[NAMES.index(what)]
    f = tmp_path / "pyproject.toml"
    for _ in range(80):
        doc = {} if r.random() < 0.2 else dict(GOOD[what])
        for _ in range(r.randrange(1, 3)):
            doc[r.choice([*GOOD[what], *KEYS])] = value(r)
        if what in INNER and r.random() < 0.6:
            key, form, inside = INNER[what]
            inside = {**inside, r.choice([*inside, *inside, *KEYS]): value(r)}
            doc = {**GOOD[what], key: form % ", ".join(f"{toml(k)} = {v}" for k, v in inside.items())}
        text = "".join(f"{toml(k)} = {v}\n" for k, v in doc.items())
        if r.random() < 0.3:                        # damaged by a bad save
            at = r.randrange(len(text))
            text = text[:at] + r.choice(['"', "[", "}", "=", "\n", NUL, ""]) + text[at + r.randrange(20):]
        f.write_text(text, encoding="utf-8")
        try:
            read(f)
        except Exception as e:
            if type(e) is not kind:
                pytest.fail(f"{type(e).__name__}: {str(e)[:200]} for {ascii(text)[:600]}")
            plain(e, kind)


def test_an_installed_tools_closed_settings_say_run_it_with_sudo(tmp_path, monkeypatch):
    file = tmp_path / "s3/settings.toml"
    file.parent.mkdir()
    file.write_text("x = 1\n")
    monkeypatch.setattr(kit, "PACKAGED", (tmp_path,))
    assert kit.read_toml(file) == {"x": 1}
    file.chmod(0)
    if os.access(file, os.R_OK):
        pytest.skip("root reads every file")
    with pytest.raises(kit.AdminOnly, match="^Only an administrator of this computer can do this. Run it with sudo.$"):
        kit.read_toml(file)
    monkeypatch.setattr(kit, "PACKAGED", (tmp_path / "elsewhere",))
    with pytest.raises(SettingsError, match="cannot be read"):       # somebody's own file
        kit.read_toml(file)
