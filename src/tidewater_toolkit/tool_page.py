"""A tool's own page: what a console shows about the tool before it is installed.

The tool keeps the texts in page/page.json and the pictures in page/shots/. When its package is built, tw-deb puts the
texts in the package as one control field, Tidewater-Page, and the pictures in a folder for beside the package. A console
reads the field from the package list, before the install, and checks it with the same code.

Only Python's standard library, and nothing else of the toolkit: a console can use this file by itself.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

FIELD = "Tidewater-Page"
MAX_FIELD = 32 * 1024     # bytes, the whole field
MAX_PICTURE = 400 * 1024  # bytes, one picture
MAX_TEXT = 300            # characters
MAX_LABEL = 30            # characters: a feature's own label stands beside its level, on a phone too
MAX_SHOTS, MAX_GROUPS, MAX_FEATURES = 3, 8, 12
LEAST_CONTRAST = 4.5      # white text on the tool's colour
PNG = b"\x89PNG\r\n\x1a\n"
DOLLAR = "\\" + "u0024"   # a dollar sign as a JSON escape


class PageError(ValueError):
    """The page cannot be used. The message says which value is wrong, in plain words."""


# ------------------------------------------------------------ for the console

def read(field: str, package: str, version: str) -> dict[str, Any] | None:
    """The page in a package's Tidewater-Page field, or None when anything in it is wrong. Unknown keys are left out."""
    try:
        if len(field.encode()) > MAX_FIELD:
            return None
        return check(json.loads(field), package, version)
    except (ValueError, RecursionError):  # PageError and broken JSON are both a ValueError
        return None


def picture_matches(data: bytes, shot: dict[str, Any]) -> bool:
    """Whether a fetched picture is the one the page names. Stop a download that grows past MAX_PICTURE before this."""
    try:
        return picture_facts(data) == {key: shot[key] for key in ("sha256", "width", "height")}
    except PageError:
        return False


# ------------------------------------------------------------ for both

def check(page: Any, package: str, version: str) -> dict[str, Any]:
    """The page with only the keys of the form, or PageError. Each picture must be in this package version's own folder."""
    page = _table(page, "the page")
    if type(page.get("v")) is not int or page["v"] != 1:
        raise PageError("v: only 1 is known")
    levels = [{"title": _text(one, "title", where), "text": _text(one, "text", where)}
              for where, one in _tables(page, "levels", least=1)]
    names = {level["title"] for level in levels}
    how = page.get("how")
    return {
        "v": 1, "name": _text(page, "name"), "title": _text(page, "title"), "lead": _text(page, "lead"),
        "color": _color(page.get("color")),
        "shots": [_shot(one, where, pictures_folder(package, version)) for where, one in _tables(page, "shots", MAX_SHOTS)],
        "groups": [{"title": _text(group, "title", where),
                    "features": [_feature(one, inner, names)
                                 for inner, one in _tables(group, "features", MAX_FEATURES, least=1, where=where)]}
                   for where, group in _tables(page, "groups", MAX_GROUPS, least=1)],
        "levels": levels, "which": _text(page, "which"),
        # Both may be left out: the console then has its own words, for a tool with levels.
        **({"intro": _text(page, "intro")} if page.get("intro") is not None else {}),
        **({"how": {key: _text(_table(how, "how"), key, "how") for key in ("title", "text")}} if how is not None else {})}


def pictures_folder(package: str, version: str) -> str:
    """Where the pictures of one package version are, under the package repository's address."""
    return f"pages/{package}/{version}"


def picture_facts(data: bytes) -> dict[str, Any]:
    """A PNG's checksum and size, as the page gives them."""
    if len(data) > MAX_PICTURE:
        raise PageError(f"larger than {MAX_PICTURE // 1024} KB")
    if not data.startswith(PNG) or data[12:16] != b"IHDR" or len(data) < 33:
        raise PageError("not a PNG picture")
    width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if not width or not height:
        raise PageError("a picture without a size")
    return {"sha256": hashlib.sha256(data).hexdigest(), "width": width, "height": height}


def _table(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PageError(f"{where}: expected a table of names and values")
    return value


def _tables(parent: dict[str, Any], key: str, most: int | None = None, *, least: int = 0,
            where: str = "") -> list[tuple[str, dict[str, Any]]]:
    """The tables in a list, each with its place for a message, like "groups 2, features 1"."""
    place, found = _place(where, key), parent.get(key)
    if not isinstance(found, list) or len(found) < least or (most is not None and len(found) > most):
        raise PageError(f"{place}: expected a list of {f'{least} to {most}' if most is not None else f'at least {least}'}")
    return [(f"{place} {n}", _table(one, f"{place} {n}")) for n, one in enumerate(found, 1)]


def _place(where: str, key: str) -> str:
    return f"{where}, {key}" if where else key


def _text(parent: dict[str, Any], key: str, where: str = "", most: int = MAX_TEXT) -> str:
    """One line of plain text: a page shows it as it is, so nothing in it may look like HTML or a link."""
    value, place = parent.get(key), _place(where, key)
    if not isinstance(value, str) or not value.strip():
        raise PageError(f"{place}: a text is needed")
    if len(value) > most:
        raise PageError(f"{place}: at most {most} characters, this is {len(value)}")
    if not value.isprintable() or re.search(r"[<>]|://|\bwww\.", value, re.I):
        raise PageError(f"{place}: plain text on one line only, no HTML and no links")
    return value


def _color(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise PageError("color: expected a colour like #12305e")
    if _contrast_with_white(value) < LEAST_CONTRAST:
        raise PageError(f"color: white text on {value} is hard to read; pick a darker one")
    return value


def _contrast_with_white(color: str) -> float:
    """The contrast ratio as the web's accessibility rules (WCAG 2) define it, 1 to 21."""
    parts = [int(color[at:at + 2], 16) / 255 for at in (1, 3, 5)]
    red, green, blue = (part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
    return 1.05 / (0.2126 * red + 0.7152 * green + 0.0722 * blue + 0.05)


def _shot(shot: dict[str, Any], where: str, folder: str) -> dict[str, Any]:
    path, checksum = shot.get("path"), shot.get("sha256")
    if not isinstance(path, str) or not path.startswith(f"{folder}/") or not path.endswith(".png") \
            or not _is_name(path[len(folder) + 1:].removesuffix(".png")):
        raise PageError(f"{where}, path: expected {folder}/NAME.png")
    if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise PageError(f"{where}, sha256: expected 64 of 0-9 and a-f")
    for key in ("width", "height"):
        if type(shot.get(key)) is not int or shot[key] < 1:
            raise PageError(f"{where}, {key}: expected a whole number from 1")
    return {"label": _text(shot, "label", where), "alt": _text(shot, "alt", where), "path": path, "sha256": checksum,
            "width": shot["width"], "height": shot["height"]}


def _is_name(name: Any) -> bool:
    return isinstance(name, str) and bool(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name))


def _feature(feature: dict[str, Any], where: str, levels: set[str]) -> dict[str, Any]:
    """off: turned on in Settings, later. tick: has a tick of its own in the setup, so it may go without a level.
    With one level on the whole page any feature may: a label that is the same everywhere says nothing.
    label: a few words of the tool's own beside the level, such as what the feature is only for."""
    marks = {key: feature.get(key, False) for key in ("off", "tick")}
    for key, value in marks.items():
        if not isinstance(value, bool):
            raise PageError(f"{where}, {key}: expected true or false")
    if all(marks.values()):
        raise PageError(f"{where}: off or tick, not both")
    out: dict[str, Any] = {"title": _text(feature, "title", where), "text": _text(feature, "text", where)}
    if "level" in feature or not (marks["tick"] or len(levels) == 1):
        out["level"] = _text(feature, "level", where)
        if out["level"] not in levels:
            raise PageError(f"{where}, level: not one of the page's levels")
    if feature.get("label") is not None:
        out["label"] = _text(feature, "label", where, MAX_LABEL)
    return out | {key: True for key, value in marks.items() if value}


# ------------------------------------------------------------ for the build

def from_folder(folder: Path, package: str, version: str) -> tuple[str, dict[str, bytes]]:
    """The field's one line and the pictures by path, from a tool's page/ folder; ("", {}) for a tool without a page.

    In page/page.json a picture is {"name": "servers", "label": ..., "alt": ...}: name is its file, page/shots/servers.png.
    The path, checksum and size are filled in here."""
    source = folder / "page" / "page.json"
    if not source.exists():
        return "", {}
    try:
        page = _table(json.loads(source.read_text(encoding="utf-8")), "the page")
        pictures: dict[str, bytes] = {}
        shots = []
        for where, shot in _tables(page, "shots", MAX_SHOTS):
            path, data = _picture(folder, shot.get("name"), where, pictures_folder(package, version))
            pictures[path] = data
            shots.append({**shot, "path": path, **_facts_at(where, data)})
        line = one_line(check({**page, "shots": shots}, package, version))
    except (ValueError, RecursionError) as error:
        raise PageError(f"page/page.json: {error}") from None
    return line, pictures


def _picture(folder: Path, name: Any, where: str, target: str) -> tuple[str, bytes]:
    if not _is_name(name):
        raise PageError(f"{where}, name: the picture's file in page/shots without .png; lower case letters, digits and single hyphens")
    try:
        return f"{target}/{name}.png", (folder / "page" / "shots" / f"{name}.png").read_bytes()
    except OSError:
        raise PageError(f"{where}: no picture page/shots/{name}.png") from None


def _facts_at(where: str, data: bytes) -> dict[str, Any]:
    try:
        return picture_facts(data)
    except PageError as error:
        raise PageError(f"{where}: {error}") from None


def one_line(page: dict[str, Any]) -> str:
    """The page as the field holds it: JSON on one line, ASCII only."""
    # nfpm may fill in $NAME in what it is given, so a dollar sign goes in escaped. JSON has none outside a text.
    line = json.dumps(page, ensure_ascii=True, separators=(",", ":")).replace("$", DOLLAR)
    if len(line) > MAX_FIELD:
        raise PageError(f"the texts together are larger than {MAX_FIELD // 1024} KB")
    return line
