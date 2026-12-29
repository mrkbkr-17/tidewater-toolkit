"""One Debian package per Tidewater tool, all made the same way (docs/deb-packages.md).

    tw-deb plan                        what the package will be; builds nothing
    tw-deb build --arch amd64 --arch arm64
    tw-deb check dist/deb/*.deb        lintian, any error or warning fails
    tw-deb build --tidy                the same, without what is not for the people who install it (tidy.py)
    tw-deb search dist/deb/*.deb       looks for private names and details in the finished packages

A tool adds a [tool.tidewater.deb] table to its pyproject.toml and runs this from its own folder. The
package carries its own Python and the locked dependencies, so it does not lean on the system's Python.
Nothing here installs, publishes or signs anything.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
from dataclasses import dataclass, field, fields, replace
from email.utils import formatdate
from pathlib import Path
from typing import Any, Sequence

from .. import tool_page
from ..settings import TomlProblem, near, shown, toml_table
from . import tidy

PYTHON = "3.13.18"  # the bundled Python (python-build-standalone); a security fix in it is a new revision
ARCHES = {"amd64": "x86_64", "arm64": "aarch64"}
GLIBC = "2.28"  # wheels may need nothing newer; Debian 12 has 2.36
DEPENDS = ("adduser", "ca-certificates", f"libc6 (>= {GLIBC})", "tzdata")
TEMPLATES = Path(__file__).parent / "templates"
SCRIPTS = ("postinst", "prerm", "postrm")
CONSOLE = "tidewater-console"  # the console's package; every other tool needs it unless its table says not
PLUGINS = "/etc/tidewater/console/plugins.d"            # where the console reads which tools are plugged in
SHIPPED_PLUGINS = "/usr/share/tidewater/console-plugins"  # each tool's plug-in file as its package ships it
PLUGIN_KEYS = {"id", "base_url", "manifest", "token_file"}
ON_DEMAND_KEYS = ("service", "socket")
EXEC_KEYS = {"ExecStart", "ExecStartPre", "ExecStartPost", "ExecCondition", "ExecReload", "ExecStop", "ExecStopPre",
             "ExecStopPost"}
# What a second service may not say: a user that stays, or a folder that outlives it.
SECOND_NEVER = ("User", "Group", "SupplementaryGroups", "StateDirectory", "CacheDirectory", "LogsDirectory",
                "ConfigurationDirectory", "RuntimeDirectoryPreserve")
# The service's memory limit, unless a tool gives its own: slowed above high, stopped and started again at max. The numbers
# behind it are in docs/deb-packages.md, "Memory limit". high is close below max on purpose: a service that runs away is
# slowed so hard that with a wide gap it stands still for many minutes and is never started again.
MEMORY_MAX = "1G"
MEMORY_GAP = 24  # MB between the two when a tool does not give high itself
MEMORY_LEAST = {"max": 128, "high": 100}  # MB; below it a service may not even start, and would be restarted for ever
MEMORY_SIZE = re.compile(r"([1-9][0-9]{0,5})([MG])")
LOCAL_URL = re.compile(r"http://(127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{0,4})")
# One Debian dependency: a package name, perhaps with one version rule, perhaps with alternatives after |.
ONE_DEPENDS = r"[a-z0-9][a-z0-9+.-]+(:any)?( \((<<|<=|=|>=|>>) [0-9][A-Za-z0-9.+~:-]*\))?"
DEPENDS_RULE = re.compile(rf"{ONE_DEPENDS}( \| {ONE_DEPENDS})*")
# One package in conflicts or replaces: the same without alternatives, which Debian allows in neither.
OTHER_RULE = re.compile(ONE_DEPENDS.replace("(:any)?", ""))
SHARED = {"TIDEWATER_TAGS_FILE": "/etc/tidewater/tags/tags.toml",
          "TIDEWATER_NAMING_FILE": "/etc/tidewater/naming/naming.toml"}
STAYS_LINES, STAYS_COLUMNS = 40, 78  # the most a stays_in_aws text may hold
STAYS_END = "TIDEWATER_STAYS"  # ends that text in postrm, so no line of it may be this
# Left out of the bundled Python: no service or command needs them.
UNUSED = ("BUILD", "include", "share", "lib/pkgconfig", "lib/libpython*", "lib/itcl*", "lib/tcl*", "lib/tk*",
          "lib/thread*", "lib/libtcl*", "lib/python3*/config-*", "lib/python3*/ensurepip", "lib/python3*/idlelib",
          "lib/python3*/test", "lib/python3*/tkinter", "lib/python3*/turtledemo", "lib/python3*/turtle.py",
          "lib/python3*/lib-dynload/_tkinter*", "lib/python3*/site-packages/*", "lib/python3*/EXTERNALLY-MANAGED",
          "bin/idle*", "bin/pip*", "bin/pydoc*", "bin/*-config",
          # Berkeley DB is built into this one, and its licence asks for the whole source of any program that uses it.
          "lib/python3*/lib-dynload/_dbm*")
# The licences of the libraries built into the bundled Python (and into lxml, for a tool that has it), whose own licence file
# names none of them. A new PYTHON: look whether the texts changed.
LIBRARIES = Path(__file__).parent / "python-library-licences.txt"
LIBRARIES_NAME = "LICENSE-libraries.txt"   # what it is called in a package, beside Python's LICENSE.txt
ON_EVERY_DEBIAN = ("Apache-2.0",)   # its text is in /usr/share/common-licenses, so a package only has to name it
# The owner's line in a tool's LICENSE. At the start of the line: the Apache text has an example of one, further in.
OWNER_LINE = re.compile(r"^Copyright [0-9]{4} \S.*$", re.M)
NO_OWNER = "${licensor name}"   # what the licence's published text has where the owner's name goes


class DebError(ValueError):
    """The package cannot be made. The message says why in plain words."""


@dataclass(frozen=True)
class Tool:
    """What the package is made from: pyproject.toml's [project] and its [tool.tidewater.deb] table."""
    package: str
    version: str
    description: str
    licence: str
    scripts: dict[str, str]
    summary: str                                      # one line, at most 80 characters
    maintainer: str                                   # Name <address>, shown by apt
    serve: list[str]                                  # the service's command and its arguments
    tool: str = ""                                    # the folder name; the package name without tidewater-
    commands: list[str] = field(default_factory=list)  # linked in /usr/bin; every script when empty
    environment: dict[str, str] = field(default_factory=dict)  # for the service; {etc} and {data} are filled in
    settings: str = ""                                # a starter settings file in the repository
    depends: list[str] = field(default_factory=list)  # Debian packages this tool needs besides the shared ones
    conflicts: list[str] = field(default_factory=list)  # packages that are never installed together with this one
    replaces: list[str] = field(default_factory=list)  # packages this one takes the place of; with conflicts apt removes them
    needs_console: bool = True                        # adds tidewater-console to Depends (never for the console)
    console_plugin: dict[str, str] = field(default_factory=dict)  # how the console reaches the service
    homepage: str = ""
    before_remove: list[str] = field(default_factory=list)  # a command that says what stays when the package goes
    on_demand: dict[str, str] = field(default_factory=dict)  # a second service and its socket: two unit files
    memory: dict[str, str] = field(default_factory=dict)  # the service's memory limit: high and max, like "1000M" or "2G"
    own_account: bool = False                         # the service runs as a user of its own, not as tidewater
    own_settings: bool = False                        # with own_account: the service may change its settings file too
    stays_in_aws: str = ""                            # a text file in the repository: what stays in AWS at a remove
    stays_words: str = ""                             # what that file says; read by load, never in the table

    @property
    def opt(self) -> str:
        """Where the program itself goes. The package manager owns it: nothing of the person's is kept there."""
        return f"/opt/tidewater/{self.tool}"

    @property
    def etc(self) -> str:
        """Where its settings are."""
        return f"/etc/tidewater/{self.tool}"

    @property
    def data(self) -> str:
        """Where it keeps what it saves while it runs."""
        return f"/var/lib/tidewater/{self.tool}"

    @property
    def account(self) -> str:
        """The user the service runs as."""
        return self.package if self.own_account else "tidewater"

    @property
    def home(self) -> str:
        """Where the service keeps things. With an account of its own: one folder in {data} that only it can open."""
        return f"{self.data}/state" if self.own_account else self.data

    def fill(self, text: str) -> str:
        """A command or a value of the tool with its real folders in place of {etc} and {data}."""
        return text.replace("{etc}", self.etc).replace("{data}", self.data)

    @property
    def memory_limit(self) -> dict[str, str]:
        """The service's memory limit, high and max, as systemd reads them."""
        top = self.memory.get("max", MEMORY_MAX)
        return {"high": self.memory.get("high") or f"{_megabytes(top) - MEMORY_GAP}M", "max": top}

    @property
    def second(self) -> str:
        """The second service's name, without .service or .socket; "" for a package with one service."""
        return Path(self.on_demand["service"]).stem if self.on_demand else ""

    @property
    def all_depends(self) -> list[str]:
        """The package's Depends: the shared ones, the table's, and the console unless told otherwise."""
        named = {re.split(r"[ :(]", d, maxsplit=1)[0] for one in self.depends for d in one.split(" | ")}
        console = [CONSOLE] if self.needs_console and self.package != CONSOLE and CONSOLE not in named else []
        return sorted({*DEPENDS, *self.depends, *console})

    @property
    def plugin(self) -> dict[str, str]:
        """The console's plug-in file for this tool (the console's registration format), or {} for none."""
        if not self.console_plugin:
            return {}
        given = self.console_plugin
        return {"id": given.get("id", self.tool), "base_url": given["base_url"],
                "manifest": given.get("manifest", "/v1/plugin.json"),
                "token_file": self.fill(given.get("token_file", "{data}/console.token")),
                **({"account": self.account} if self.own_account else {})}


def _megabytes(size: str) -> int:
    """512M or 2G in MB; 0 for anything else."""
    found = MEMORY_SIZE.fullmatch(size)
    return int(found[1]) * (1024 if found[2] == "G" else 1) if found else 0


NOT_IN_TABLE = {"package", "version", "description", "licence", "scripts", "stays_words"}


def load(folder: Path) -> Tool:
    """Read and check the tool's pyproject.toml."""
    try:
        doc = toml_table(folder / "pyproject.toml")
        project = doc["project"]
        given = doc["tool"]["tidewater"]["deb"]
        if not all(isinstance(table, dict) for table in (project, given, project.get("scripts", {}))):
            raise TypeError
    except TomlProblem as e:
        raise DebError(f"pyproject.toml {e}") from None
    except (OSError, KeyError, TypeError, AttributeError):
        raise DebError("run this in a tool's folder whose pyproject.toml has a [tool.tidewater.deb] table") from None
    known = {f.name: f for f in fields(Tool) if f.name not in NOT_IN_TABLE}
    for key, value in given.items():
        if key not in known:
            raise DebError(f"[tool.tidewater.deb] {shown(key)}: unknown setting{near(key, known)}")
        kind = str(known[key].type).split("[")[0]
        if kind == "bool":
            if not isinstance(value, bool):
                raise DebError(f"[tool.tidewater.deb] {key}: expected true or false")
            continue
        items = [value] if kind == "str" else list(value.values()) if isinstance(value, dict) else value
        if type(value).__name__ != kind or not all(isinstance(v, str) for v in items):
            raise DebError(f"[tool.tidewater.deb] {key}: expected {kind} of text")
    for key in ("summary", "maintainer", "serve"):
        if not given.get(key):
            raise DebError(f"[tool.tidewater.deb] {key} is needed")
    if not all(isinstance(project.get(key), str) for key in ("name", "version", "description", "license")):
        raise DebError("[project] needs name, version, description and license as text")
    given = {"tool": project["name"].removeprefix("tidewater-"), "commands": list(project.get("scripts", {})), **given}
    tool = Tool(package=project["name"], version=project["version"], description=project["description"],
                licence=project["license"], scripts=dict(project.get("scripts", {})), **given)
    _check(tool, folder)
    return replace(tool, stays_words=_stays_words(tool, folder)) if tool.stays_in_aws else tool


def _check(tool: Tool, folder: Path) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9-]+", tool.package) or not re.fullmatch(r"[a-z][a-z0-9-]*", tool.tool):
        raise DebError("the package and tool names use lowercase letters, digits and hyphens")
    if tool.tool in ("tags", "naming", "people"):
        raise DebError(f"{tool.tool} is the name of a shared folder; pick another tool name")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tool.version):
        raise DebError("the version must look like 1.2.3")
    if len(tool.summary) > 80 or tool.summary.endswith("."):
        raise DebError("summary: at most 80 characters and no full stop at the end")
    if not re.fullmatch(r"[^<>]+ <[^<>\s@]+@[^<>\s@]+>", tool.maintainer):
        raise DebError("maintainer must look like Name <address>")
    for name in {*tool.commands, tool.serve[0]}:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", name) or \
                not re.fullmatch(r"[A-Za-z_][\w.]*:[A-Za-z_]\w*", str(tool.scripts.get(name, ""))):
            raise DebError(f"{shown(name)} is not a command in [project.scripts]")
    for arg in tool.serve[1:]:
        if not re.fullmatch(r"[A-Za-z0-9_./:={}-]+", arg):
            raise DebError("serve: an argument uses letters, digits and _ . / : = - only")
    if tool.before_remove and tool.before_remove[0] not in tool.commands:
        raise DebError(f"before_remove: {shown(tool.before_remove[0])} is not one of the package's commands")
    for arg in tool.before_remove[1:]:
        if not re.fullmatch(r"[A-Za-z0-9_./:={}-]+", arg):
            raise DebError("before_remove: an argument uses letters, digits and _ . / : = - only")
    for name, value in tool.environment.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or re.search(r'["\\$`\x00-\x1f]', value):
            raise DebError(f"environment {shown(name)}: use a capital name, and no quotes, $, backslash or line break")
    for one in tool.depends:
        if not DEPENDS_RULE.fullmatch(one):
            raise DebError(f"depends {shown(one)}: a package name, perhaps with one version rule, like "
                           f"\"{CONSOLE} (>= 1.0)\"")
    for key, others in (("conflicts", tool.conflicts), ("replaces", tool.replaces)):
        for one in others:
            if not OTHER_RULE.fullmatch(one):
                raise DebError(f"{key} {shown(one)}: a package name, perhaps with one version rule, like \"tidewater-old (<< 2.0)\"")
            if one.split(" ")[0] == tool.package:
                raise DebError(f"{key}: a package does not name itself")
    needed = {re.split(r"[ :(]", d, maxsplit=1)[0] for d in tool.all_depends if " | " not in d}
    if both := sorted(needed & {one for one in tool.conflicts if " " not in one}):
        raise DebError(f"conflicts: {both[0]} is also in depends, so no one could install this package")
    if any(re.search(r"[$\x00-\x1f]", text) for text in (tool.summary, tool.description, tool.maintainer,
                                                         tool.licence, tool.homepage)):
        raise DebError("the texts must be one line each, without $")
    _check_plugin(tool)
    _check_on_demand(tool, folder)
    _check_memory(tool)
    if tool.own_account:
        _check_own_account(tool)
    elif tool.own_settings:
        raise DebError("own_settings: only together with own_account; another service may change its settings anyway")
    if tool.settings and not _in_folder(folder, tool.settings):
        raise DebError(f"settings: no file {shown(tool.settings)} in this folder")


def _in_folder(folder: Path, name: str) -> bool:
    try:
        path = (folder / name).resolve()
        return path.is_relative_to(folder.resolve()) and path.is_file()
    except (OSError, ValueError):       # too long, or a character no file name can have
        return False


def _check_plugin(tool: Tool) -> None:
    """The [tool.tidewater.deb.console_plugin] table: what the console's registration file allows, on this machine."""
    given = tool.console_plugin
    if not given:
        return
    where = "[tool.tidewater.deb.console_plugin]"
    if tool.package == CONSOLE:
        raise DebError(f"{where}: the console does not plug into itself")
    for key in given:
        if key not in PLUGIN_KEYS:
            raise DebError(f"{where} {shown(key)}: unknown setting{near(key, PLUGIN_KEYS)}")
    if "base_url" not in given:
        raise DebError(f"{where} base_url is needed, like http://127.0.0.1:21101")
    plugin = tool.plugin
    found = LOCAL_URL.fullmatch(plugin["base_url"])
    if not found or int(found[2]) > 65535:
        raise DebError(f"{where} base_url: http:// on this machine (127.0.0.1, localhost or [::1]) and a port, "
                       "nothing after it")
    if not re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", plugin["id"]) or len(plugin["id"]) > 40:
        raise DebError(f"{where} id: lower case letters, digits and single hyphens, at most 40 characters")
    if not re.fullmatch(r"/v1/[A-Za-z0-9._/-]{1,196}", plugin["manifest"]) or ".." in plugin["manifest"]:
        raise DebError(f"{where} manifest: a /v1/ address, like /v1/plugin.json")
    token = plugin["token_file"]
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", token) or ".." in token or \
            not token.startswith((tool.etc + "/", tool.data + "/")):
        raise DebError(f"{where} token_file: a file under {{data}} or {{etc}} (default {{data}}/console.token)")


def _check_memory(tool: Tool) -> None:
    """The [tool.tidewater.deb.memory] table: a size systemd reads, and room between slowing down and stopping."""
    where = "[tool.tidewater.deb.memory]"
    for key in tool.memory:
        if key not in MEMORY_LEAST:
            raise DebError(f"{where} {shown(key)}: unknown setting{near(key, MEMORY_LEAST)}")
    for key, least in MEMORY_LEAST.items():
        if key in tool.memory and not _megabytes(tool.memory[key]):
            raise DebError(f"{where} {key}: a whole number with M or G behind it, like \"{MEMORY_MAX}\"")
        if key in tool.memory and _megabytes(tool.memory[key]) < least:
            raise DebError(f"{where} {key}: at least {least}M, or the service may not even start")
    high, top = tool.memory_limit["high"], tool.memory_limit["max"]
    if _megabytes(high) >= _megabytes(top):
        raise DebError(f"{where}: high ({high}) must be lower than max ({top})")


def _check_own_account(tool: Tool) -> None:
    """own_account = true: what the install scripts cannot do for such a service is refused."""
    if tool.package == CONSOLE:
        raise DebError("own_account: the console is what the user tidewater is for")
    if len(tool.package) > 32:
        raise DebError("own_account: the package's name becomes a user's name, at most 32 characters")
    if tool.before_remove and tool.stays_in_aws:
        raise DebError("before_remove and stays_in_aws both say what stays in AWS: keep one of them")
    if tool.plugin and tool.plugin["token_file"] != f"{tool.data}/console.token":
        raise DebError("own_account: leave token_file out; the console's copy is {data}/console.token")


def _stays_words(tool: Tool, folder: Path) -> str:
    """The stays_in_aws file. Its words go into postrm as they are and root's terminal shows them: plain and short."""
    if not tool.own_account:
        raise DebError("stays_in_aws: only together with own_account; another package uses before_remove")
    if not _in_folder(folder, tool.stays_in_aws):
        raise DebError(f"stays_in_aws: no file {shown(tool.stays_in_aws)} in this folder")
    try:
        text = (folder / tool.stays_in_aws).read_text(encoding="utf-8").strip("\n")
    except UnicodeDecodeError:
        raise DebError("stays_in_aws: not UTF-8 text") from None
    lines = text.split("\n")
    if not text.strip():
        raise DebError("stays_in_aws: the file is empty")
    if not re.fullmatch(r"[\n -~]*", text):
        raise DebError("stays_in_aws: plain letters, digits and signs only (ASCII), no tabs")
    if len(lines) > STAYS_LINES or max(map(len, lines)) > STAYS_COLUMNS:
        raise DebError(f"stays_in_aws: at most {STAYS_LINES} lines of {STAYS_COLUMNS} characters")
    if STAYS_END in lines:
        raise DebError(f"stays_in_aws: no line may be {STAYS_END}")
    return text


def _unit(text: str) -> dict[tuple[str, str], list[str]]:
    """A systemd unit file as {(section, key): values}, every line of a repeated key kept."""
    found: dict[tuple[str, str], list[str]] = {}
    section = ""
    for line in map(str.strip, text.splitlines()):
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif "=" in line and not line.startswith(("#", ";")):
            key, value = line.split("=", 1)
            found.setdefault((section, key.strip()), []).append(value.strip())
    return found


def _check_on_demand(tool: Tool, folder: Path) -> None:
    """The [tool.tidewater.deb.on_demand] table: a second service that its socket starts, as a user made for each run,
    keeping nothing on disk. So the install scripts have no user or folder to make, and a purge none to delete."""
    given = tool.on_demand
    if not given:
        return
    where = "[tool.tidewater.deb.on_demand]"
    for key in given:
        if key not in ON_DEMAND_KEYS:
            raise DebError(f"{where} {shown(key)}: unknown setting{near(key, ON_DEMAND_KEYS)}")
    units = {}
    for key in ON_DEMAND_KEYS:
        if key not in given:
            raise DebError(f"{where} {key} is needed: a unit file in this folder")
        if not _in_folder(folder, given[key]):
            raise DebError(f"{where} {key}: no file {shown(given[key])} in this folder")
        if not re.fullmatch(rf"{tool.package}-[a-z0-9][a-z0-9-]*\.{key}", Path(given[key]).name):
            raise DebError(f"{where} {key}: the file must be named like {tool.package}-sample.{key}")
        try:
            text = (folder / given[key]).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise DebError(f"{where} {key}: not UTF-8 text") from None
        if re.search(r"\\\s*$", text, re.M):
            raise DebError(f"{where} {key}: write each setting on one line, with no backslash at the end")
        units[key] = _unit(text)
    if Path(given["socket"]).stem != tool.second:
        raise DebError(f"{where}: the service and the socket need the same name")
    service, socket = units["service"], units["socket"]
    if service.get(("Service", "DynamicUser")) != ["yes"]:
        raise DebError(f"{where} service: DynamicUser=yes is needed, once: a user of its own, made for each run")
    for key in SECOND_NEVER:
        if ("Service", key) in service:
            raise DebError(f"{where} service: no {key}=: it runs as a user made for each run and keeps nothing on disk")
    if ("Service", "ExecStart") not in service:
        raise DebError(f"{where} service: ExecStart is needed")
    ours = {f"{tool.opt}/bin/{command}" for command in {*tool.commands, tool.serve[0]}}
    for (_, key), lines in service.items():
        if key in EXEC_KEYS and any(line.split(" ")[0] not in ours for line in lines):
            raise DebError(f"{where} service: {key} must start one of the package's commands, "
                           f"like {tool.opt}/bin/{tool.serve[0]}")
    if not any(key.startswith("Listen") for _, key in socket):
        raise DebError(f"{where} socket: it listens nowhere; give a ListenStream")
    for _, key in socket:
        if key in EXEC_KEYS or key in ("Service", "Accept"):
            raise DebError(f"{where} socket: no {key}=: it only starts the service of the same name")
    if socket.get(("Install", "WantedBy")) != ["sockets.target"]:
        raise DebError(f"{where} socket: [Install] WantedBy=sockets.target is needed, or it is gone after a restart")


# ------------------------------------------------------------ the files

def render(name: str, values: dict[str, str]) -> str:
    """A template with every @NAME@ filled in. Its lines from "# @second" to "# @end" are only for a package with a
    second service, those from "# @own" for a service with an account of its own, those from "# @shared" for one that
    runs as tidewater, those from "# @stays" for a package with a stays_in_aws text, those from "# @settings" for own_settings; the marks themselves never stay."""
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    keep = {"second": values.get("SECOND"), "own": values.get("OWN"), "shared": not values.get("OWN"),
            "stays": values.get("STAYS"), "settings": values.get("OWNSETTINGS")}
    text = re.sub(r"(?ms)^ *# @(second|own|shared|stays|settings)\n(.*?)^ *# @end\n", lambda m: m[2] if keep[m[1]] else "", text)
    return re.sub(r"@([A-Z]+)@", lambda m: values[m[1]], text)


def values(tool: Tool, revision: str = "1") -> dict[str, str]:
    """What each @WORD@ in the templates stands for, for this tool. fill puts them in."""
    return {"PACKAGE": tool.package, "TOOL": tool.tool, "NAME": f"TIDEWATER {tool.tool.upper()}", "SUMMARY": tool.summary, "LICENCE": tool.licence,
            "VERSION": f"{tool.version}-{revision}", "MAINTAINER": tool.maintainer,
            "ISCONSOLE": "yes" if tool.package == CONSOLE else "no", "PLUGIN": tool.plugin.get("id", ""),
            "PLUGINS": PLUGINS, "SHIPPED": SHIPPED_PLUGINS, "SECOND": tool.second,
            "MEMORYHIGH": tool.memory_limit["high"], "MEMORYMAX": tool.memory_limit["max"],
            "OWN": tool.account if tool.own_account else "", "USER": tool.account, "HOME": tool.home,
            "OWNSETTINGS": "yes" if tool.own_settings else "",
            "STAYS": tool.stays_words, "STAYSEND": STAYS_END,
            "LEAVES": " ".join([f"{tool.opt}/bin/{tool.before_remove[0]}", *map(tool.fill, tool.before_remove[1:])])
            if tool.before_remove else "",
            "SERVE": " ".join([f"{tool.opt}/bin/{tool.serve[0]}", *map(tool.fill, tool.serve[1:])])}


def service_env(tool: Tool) -> str:
    """What the service runs with. Its own file, so setup can be run with exactly the same."""
    env = {"HOME": tool.home, **SHARED, **{k: tool.fill(v) for k, v in tool.environment.items()}}
    return "".join(f'{name}="{value}"\n' for name, value in env.items())


def launcher(tool: Tool, command: str) -> str:
    """A command that uses only the bundled Python: not the person's own packages or PYTHON* variables."""
    module, function = tool.scripts[command].split(":")
    return (f"#!{tool.opt}/python/bin/python3 -IBu\nimport sys\n\nfrom {module} import {function}\n\n"
            f"sys.exit({function}())\n")


def copyright_values(tool: Tool, folder: Path, when: int, revision: str = "1") -> dict[str, str]:
    """Who owns the tool and on what terms, for its copyright file. A licence that Debian does not have is given in full, from the
    tool's own LICENSE, as each tool may have another one."""
    if tool.licence in ON_EVERY_DEBIAN:
        return {"OWNER": f" {time.strftime('%Y', time.gmtime(when))} the {tool.package} authors", "TERMS": tool.licence}
    try:
        text = (folder / "LICENSE").read_text(encoding="utf-8")
    except OSError:
        raise DebError(f"no LICENSE file: the package has to hold the text of {tool.licence}") from None
    owner = OWNER_LINE.search(text)
    if tool.licence not in text or not owner:
        raise DebError(f"LICENSE must be the text of {tool.licence}, with a line like \"Copyright 2026 Name\"")
    if NO_OWNER in owner[0] and "+" not in revision:
        raise DebError(f"LICENSE still says {NO_OWNER}: write the owner's name there. Until then only a try can be built, like --revision 1+try1")
    # The format wants each further line set in by a space, and a full stop on an empty one.
    terms = "\n".join(f" {line}" if line.strip() else " ." for line in text.strip().splitlines())
    return {"OWNER": f"\n {owner[0]}", "TERMS": f"{tool.licence}\n{terms}"}


def stage(tool: Tool, folder: Path, root: Path, when: int, revision: str = "1") -> None:
    """Write everything in the package except Python and the dependencies under root."""
    v = values(tool, revision)
    opt, doc = root / tool.opt[1:], root / "usr/share/doc" / tool.package
    starter = (folder / tool.settings).read_text(encoding="utf-8") if tool.settings else \
        f"# Settings of {tool.package}. Empty: the defaults. Upgrades never change this file.\n"
    for path, text in {
        **{opt / "bin" / c: launcher(tool, c) for c in {*tool.commands, tool.serve[0]}},
        opt / "bin/memory-note": render("memory-note", v),
        opt / "service.env": service_env(tool), opt / "settings.toml": starter,
        root / f"usr/lib/systemd/system/{tool.package}.service": render("service", v),
        root / f"usr/share/lintian/overrides/{tool.package}": render("lintian-overrides", v),
        doc / "copyright": render("copyright", {**v, **copyright_values(tool, folder, when, revision)}),
        **{root / "usr/lib/systemd/system" / Path(unit).name: (folder / unit).read_text(encoding="utf-8")
           for unit in tool.on_demand.values()},
        **({root / SHIPPED_PLUGINS[1:] / f"{tool.plugin['id']}.json": plugin_text(tool)} if tool.plugin else {}),
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "usr/bin").mkdir(parents=True)
    for command in tool.commands:
        (root / "usr/bin" / command).symlink_to(f"{tool.opt}/bin/{command}")
    logs = {"changelog.Debian.gz": render("changelog", {**v, "DATE": formatdate(when)})}
    if (folder / "CHANGELOG.md").is_file():
        logs["changelog.gz"] = (folder / "CHANGELOG.md").read_text(encoding="utf-8")
    for name, text in logs.items():
        (doc / name).write_bytes(gzip.compress(text.encode(), 9, mtime=0))
    if (folder / "NOTICE").is_file():
        shutil.copyfile(folder / "NOTICE", doc / "NOTICE")


def plugin_text(tool: Tool) -> str:
    """The plug-in file as the console reads it (its docs/console-plugins.md, "Registration")."""
    return json.dumps(tool.plugin, indent=2) + "\n"


def nfpm_config(tool: Tool, arch: str, root: Path, scripts: Path, revision: str = "1", page: str = "") -> str:
    """The nfpm file. Values are written as JSON text, which YAML reads as it is. page is the tool's page on one line."""
    given = {"NAME": tool.package, "ARCH": arch, "VERSION": tool.version, "RELEASE": revision,
             "MAINTAINER": tool.maintainer, "HOMEPAGE": tool.homepage, "LICENCE": tool.licence,
             "DESCRIPTION": "\n".join([tool.summary, *textwrap.wrap(tool.description, 76)]),
             "DEPENDS": tool.all_depends, "CONFLICTS": tool.conflicts, "REPLACES": tool.replaces,
             "FIELDS": {tool_page.FIELD: page} if page else {},
             "ROOT": f"{root}/", **{name.upper(): str(scripts / name) for name in SCRIPTS}}
    return render("nfpm.yaml", {k: json.dumps(v) for k, v in given.items()})


# ------------------------------------------------------------ the build

def _run(args: Sequence[str | Path], cwd: Path, env: dict[str, str] | None = None) -> str:
    done = subprocess.run([str(a) for a in args], cwd=cwd, env={**os.environ, **(env or {})}, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode:
        raise DebError(f"{Path(args[0]).name} {args[1]} failed:\n{(done.stdout + done.stderr).strip()[-3000:]}")
    return done.stdout


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def split_requirements(text: str) -> tuple[str, list[str]]:
    """uv export's list as (from the package index, with hashes) and (from Git or a folder, as the lock says)."""
    index, source, keep = [], [], False
    for line in text.splitlines():
        if line.startswith((" ", "\t")):
            if keep:
                index.append(line)
        elif line and not line.startswith("#"):
            keep = bool(re.match(r"[A-Za-z0-9._-]+(\[[^\]]*\])?==", line))
            (index if keep else source).append(line)
    return "\n".join(index) + "\n", source


def _python(tool: Tool, folder: Path, work: Path, arch: str) -> Path:
    """The bundled Python with the tool and its locked dependencies in it."""
    name = f"cpython-{PYTHON}-linux-{ARCHES[arch]}-gnu"
    _run(["uv", "python", "install", "--no-bin", "--install-dir", work / "python", name], folder)
    home = work / "root" / tool.opt[1:] / "python"
    home.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(work / "python" / name, home)
    for pattern in UNUSED:
        for path in list(home.glob(pattern)):
            _remove(path)
    site = next(home.glob("lib/python3.*")) / "site-packages"
    shutil.copyfile(LIBRARIES, site.parent / LIBRARIES_NAME)
    for path in site.parent.glob("_sysconfigdata*.py"):  # uv writes the folder it unpacked to in here
        path.write_text(path.read_text().replace(str(work / "python" / name), f"{tool.opt}/python"))

    export = _run(["uv", "export", "--quiet", "--frozen", "--no-dev", "--no-emit-project", "--no-editable",
                   "--format", "requirements-txt"], folder)
    index, source = split_requirements(export)
    (work / "requirements.txt").write_text(index)
    _run(["uv", "build", "--quiet", "--wheel", "--out-dir", work / "wheels", "."], folder)
    install = ["uv", "pip", "install", "--quiet", "--target", site, "--python", PYTHON, "--python-version", PYTHON,
               "--python-platform", f"{ARCHES[arch]}-manylinux_{GLIBC.replace('.', '_')}"]
    if index.strip():
        _run([*install, "--no-deps", "--require-hashes", "--only-binary", ":all:", "-r", work / "requirements.txt"],
             folder)
    _run([*install, "--no-deps", *source, *(work / "wheels").glob("*.whl")], folder)
    for pattern in ("bin", ".lock", "*.dist-info/direct_url.json", "*.dist-info/uv_*.json"):  # say where it was built
        for path in list(site.glob(pattern)):
            _remove(path)
    for record in site.glob("*.dist-info/RECORD"):  # list only what is still there
        lines = record.read_text(encoding="utf-8").splitlines(keepends=True)
        record.write_text("".join(x for x in lines if (site / x.split(",")[0]).exists()), encoding="utf-8")
    # Compiled now: the service cannot write here, and files Python wrote later would outlive the package.
    _run(["uv", "run", "--quiet", "--no-project", "--python", PYTHON, "python", "-m", "compileall", "-q", "-f", "-j0",
          "--invalidation-mode", "unchecked-hash", "-s", work / "root", "-p", "/", home / "lib"], folder)
    return home


def _finish(tool: Tool, work: Path) -> None:
    """The same file modes on every build machine, and nothing that names the build machine's folders."""
    root, build = work / "root", str(work).encode()
    programs = {root / tool.opt[1:] / "bin", root / tool.opt[1:] / "python/bin"}
    for path in [root, *root.rglob("*")]:
        if path.is_symlink():
            if str(path.readlink()).startswith(str(work)):
                raise DebError(f"{path.relative_to(root)} links to the build folder")
        elif path.is_dir():
            path.chmod(0o755)
        else:
            path.chmod(0o755 if path.parent in programs else 0o644)
            if build in path.read_bytes():
                raise DebError(f"{path.relative_to(root)} names the build folder")


def build_time(folder: Path) -> int:
    """SOURCE_DATE_EPOCH, else the last commit's time, so the same commit gives the same package."""
    return int(os.environ.get("SOURCE_DATE_EPOCH") or _run(["git", "log", "-1", "--format=%ct"], folder).strip())


def build(tool: Tool, folder: Path, arch: str, out: Path, revision: str = "1", nfpm: str = "nfpm",
          tidy_up: bool = False) -> Path:
    """Make one .deb in out, and the pictures of the tool's own page in out/pages, for beside the package."""
    for program in ("uv", nfpm):
        if not shutil.which(program):
            raise DebError(f"{program} is not installed here (docs/licences.md says where it comes from)")
    if not (folder / "uv.lock").is_file():
        raise DebError("no uv.lock: the package holds exactly the locked dependencies")
    try:
        page, pictures = tool_page.from_folder(folder, tool.package, f"{tool.version}-{revision}")
    except tool_page.PageError as error:
        raise DebError(str(error)) from None
    when = build_time(folder)
    env = {"SOURCE_DATE_EPOCH": str(when)}
    out.mkdir(parents=True, exist_ok=True)
    target = out.resolve() / f"{tool.package}_{tool.version}-{revision}_{arch}.deb"
    with tempfile.TemporaryDirectory(prefix="tw-deb-") as tmp:
        work = Path(tmp).resolve()
        stage(tool, folder, work / "root", when, revision)
        _python(tool, folder, work, arch)
        if tidy_up:
            tidy.clean(work / "root", tool.summary)
        _finish(tool, work)
        scripts = work / "scripts"
        scripts.mkdir()
        for name in SCRIPTS:
            (scripts / name).write_text(render(name, values(tool, revision)), encoding="utf-8")
        for path in [work / "root", *(work / "root").rglob("*")]:
            os.utime(path, (when, when), follow_symlinks=False)
        (work / "nfpm.yaml").write_text(nfpm_config(tool, arch, work / "root", scripts, revision, page), encoding="utf-8")
        _run([nfpm, "package", "--config", work / "nfpm.yaml", "--packager", "deb", "--target", target], work, env)
    for path, data in pictures.items():
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        (out / path).write_bytes(data)
    return target


def check(files: Sequence[Path]) -> None:
    """Lintian on each package; an error or a warning fails. What we do on purpose is in lintian-overrides."""
    if not shutil.which("lintian"):
        raise DebError("lintian is not installed here: nothing was checked")
    for path in files:
        if not path.is_file():
            raise DebError(f"no file {path}")
    print(_run(["lintian", "--fail-on", "error,warning", "--profile", "debian", "--tag-display-limit", "0", *files],
               Path.cwd()).strip() or "lintian: clean")


def plan(tool: Tool, revision: str = "1") -> str:
    """The package in plain words."""
    return "\n".join([
        f"{tool.package} {tool.version}-{revision}: {tool.summary}",
        f"  Program    {tool.opt} (Python {PYTHON} and the locked dependencies inside)",
        f"  Commands   {', '.join('/usr/bin/' + c for c in tool.commands)}",
        f"  Service    {tool.package}.service, as the user {tool.account}: {values(tool)['SERVE']}",
        f"  Memory     slowed above {tool.memory_limit['high']}, stopped and started again at {tool.memory_limit['max']}",
        *([f"  On demand  {tool.second}.service, started by {tool.second}.socket when someone opens it; "
           "a user made for each run, nothing kept on disk"] if tool.second else []),
        f"  Settings   {tool.etc} (kept on upgrade and remove; gone on purge)",
        f"  Data       {tool.data} (kept on upgrade and remove; gone on purge)",
        *([f"  Removal    says what stays in AWS: {tool.stays_in_aws}"] if tool.stays_in_aws else []),
        f"  People     /var/lib/tidewater/people/{tool.tool} (each person's own undo notes, like /tmp)",
        f"  Console    " + (f"plugged in at install: {PLUGINS}/{tool.plugin['id']}.json -> {tool.plugin['base_url']}"
                            if tool.plugin else "the console itself" if tool.package == CONSOLE else "not plugged in"),
        f"  Needs      {', '.join(tool.all_depends)}",
        *([f"  Never with {', '.join(tool.conflicts)}"] if tool.conflicts else []),
        *([f"  Replaces   {', '.join(tool.replaces)}"] if tool.replaces else [])])


def main(argv: Sequence[str] | None = None) -> int:
    """Run tw-deb in a tool's folder."""
    parser = argparse.ArgumentParser(prog="tw-deb", description="Make a Tidewater tool's Debian package.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="show what the package will be; builds nothing")
    make = commands.add_parser("build", help="make the .deb files")
    make.add_argument("--arch", action="append", choices=sorted(ARCHES), help="repeat for both; default: this machine's")
    make.add_argument("--out", type=Path, default=Path("dist/deb"))
    make.add_argument("--revision", default="1", help="goes up when only the packaging changes (default 1); "
                      "13+tools1 is a try: newer than 13, older than 14")
    make.add_argument("--nfpm", default="nfpm", help="the nfpm program")
    make.add_argument("--tidy", action="store_true", help="leave out what is not for the people who install it")
    commands.add_parser("check", help="run lintian").add_argument("files", nargs="+", type=Path)
    commands.add_parser("search", help="look for private names and details").add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            check(args.files)
            return 0
        if args.command == "search":
            return tidy.search(args.files)
        tool = load(Path.cwd())
        if args.command == "plan":
            print(plan(tool))
            return 0
        if not re.fullmatch(r"[1-9][0-9]*(\+[a-z]+[1-9][0-9]*)?", args.revision):
            raise DebError("the revision is a whole number from 1; for a try, with a word and a number after it: 13+tools1")
        here = {machine: arch for arch, machine in ARCHES.items()}.get(platform.machine())
        for arch in args.arch or ([here] if here else []):
            print(build(tool, Path.cwd(), arch, args.out, args.revision, args.nfpm, **({"tidy_up": True} if args.tidy else {})))
    except (DebError, tidy.TidyError, OSError) as error:
        parser.exit(1, f"tw-deb: {error}\n")
    return 0
