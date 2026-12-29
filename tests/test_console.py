"""console ensure: the first tool on a clean machine starts the console and plugs in; the second
tool next to it only plugs in; a second run changes nothing. No real console is touched: a tiny
fake console answers on a free local port."""

import json
import socket
import stat
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tidewater_toolkit import console as c


class FakeConsole:
    def __init__(self, plugins_dir, contract="v1"):
        answer = json.dumps({"contract": contract, "version": "0.1.0", "plugins_dir": str(plugins_dir)}).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.endswith("/v1/console.json"):      # a proxy is sent the whole address
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(answer)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def free_url():
    s = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = s.server_address[1]
    s.server_close()
    return f"http://127.0.0.1:{port}"


def plug(tmp_path, tool="buckets", port=21101):
    return c.PlugIn(tool, f"http://127.0.0.1:{port}", str(tmp_path / tool / "console.token"))


@pytest.fixture
def plugins(own_home):
    return own_home / ".config" / "console-of-this-test" / "plugins.d"


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """A made-up home folder, so no test can reach the real console's folder on this machine."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv(c.PLUGINS_DIR_ENV, raising=False)
    return home


# The console's own path for its folder, inside its container: not a path on this machine.
IN_CONTAINER = "/no-such-root-tidewater-test/.config/tidewater-console/plugins.d"


def test_first_tool_on_a_clean_machine_starts_the_console_then_plugs_in(tmp_path, plugins):
    url = free_url()
    started = {}

    def start(command):  # the console's own start command, faked: it comes up on url
        started["command"] = list(command)
        port = int(url.rsplit(":", 1)[1])
        fake = FakeConsole(plugins)
        fake.server.server_close()
        fake.server = ThreadingHTTPServer(("127.0.0.1", port), fake.server.RequestHandlerClass)
        threading.Thread(target=fake.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        started["fake"] = fake
        return None

    p = plug(tmp_path)
    dry = c.ensure(p, url, apply=False, start=start)
    assert dry.status == "planned" and not started and not plugins.exists()
    assert not (tmp_path / "buckets" / "console.token").exists()

    done = c.ensure(p, url, apply=True, start=start, start_command=("tidewater-console", "start"),
                    sleep=lambda s: None)
    try:
        assert done.status == "done", done.message
        assert started["command"] == ["tidewater-console", "start"]
        f = plugins / "buckets.json"
        assert json.loads(f.read_text()) == p.to_dict()
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        token = tmp_path / "buckets" / "console.token"
        assert stat.S_IMODE(token.stat().st_mode) == 0o600
        assert [s.state for s in done.steps] == ["done", "done", "done"]
    finally:
        started["fake"].stop()


def test_second_tool_next_to_an_existing_console_only_plugs_in(tmp_path, plugins):
    fake = FakeConsole(plugins)
    try:
        def start(command):
            raise AssertionError("a console is there: nothing is started")

        first = c.ensure(plug(tmp_path, "buckets"), fake.url, apply=True, start=start)
        second = c.ensure(plug(tmp_path, "warehouse", 21102), fake.url, apply=True, start=start)
        assert first.status == second.status == "done"
        assert sorted(p.name for p in plugins.iterdir()) == ["buckets.json", "warehouse.json"]
        assert second.steps[1].state == "ok"   # the console was already there

        again = c.ensure(plug(tmp_path, "warehouse", 21102), fake.url, apply=True, start=start)
        assert again.status == "unchanged" and all(s.state == "ok" for s in again.steps)
        dry = c.ensure(plug(tmp_path, "warehouse", 21102), fake.url, apply=False, start=start)
        assert dry.status == "unchanged"

        moved = c.ensure(plug(tmp_path, "warehouse", 21109), fake.url, apply=True, start=start)
        assert moved.status == "done" and "replaced" in moved.steps[2].detail
        assert json.loads((plugins / "warehouse.json").read_text())["base_url"].endswith(":21109")
    finally:
        fake.stop()


def test_no_console_and_no_start_command_says_what_to_do(tmp_path):
    url = free_url()
    r = c.ensure(plug(tmp_path), url, apply=True, start_command=("no-such-console-command-here", "start"),
                 sleep=lambda s: None)
    assert r.status == "needs-console"
    assert "not installed" in r.steps[-1].detail and "tidewater-console" in r.message


def test_started_console_that_never_answers(tmp_path):
    r = c.ensure(plug(tmp_path), free_url(), apply=True, start=lambda cmd: None, wait_seconds=3,
                 sleep=lambda s: None)
    assert r.status == "needs-console" and "does not answer" in r.message


def test_another_contract_is_refused(tmp_path, plugins):
    fake = FakeConsole(plugins, contract="v9")
    try:
        with pytest.raises(c.ConsoleError, match="contract"):
            c.ensure(plug(tmp_path), fake.url)
    finally:
        fake.stop()


def test_a_console_on_another_machine_is_added_there(tmp_path, plugins):
    info = {"contract": "v1", "version": "1", "plugins_dir": str(plugins)}
    r = c.ensure(plug(tmp_path), "https://console.example.com", apply=True, fetch=lambda u: info)
    assert r.status == "needs-console" and "Operate > Services" in r.message
    assert not plugins.exists()


def test_console_url_from_setting_environment_or_default():
    assert c.console_url("", {}) == c.DEFAULT_CONSOLE_URL
    assert c.console_url("", {c.CONSOLE_URL_ENV: "http://127.0.0.1:9/"}) == "http://127.0.0.1:9"
    assert c.console_url("http://127.0.0.1:8", {c.CONSOLE_URL_ENV: "http://127.0.0.1:9"}) == "http://127.0.0.1:8"
    with pytest.raises(c.ConsoleError):
        c.console_url("ftp://x", {})


def test_console_in_a_container_gets_the_file_in_the_mounted_folder_and_a_token_it_can_read(tmp_path, own_home):
    mounted = own_home / ".config" / "tidewater-console" / "plugins.d"   # mounted into the container
    mounted.mkdir(parents=True)
    fake = FakeConsole(IN_CONTAINER)
    try:
        p = plug(tmp_path)
        dry = c.ensure(p, fake.url, apply=False)
        assert dry.status == "planned"
        assert [s.what for s in dry.steps] == ["token file", "console", "token for the console", "plug-in file"]
        assert list(mounted.iterdir()) == [] and not (tmp_path / "buckets").exists()

        done = c.ensure(p, fake.url, apply=True)
        assert done.status == "done", done.message
        assert "copied" in done.steps[2].detail
        assert done.plug_in_file == str(mounted / "buckets.json")
        written = json.loads((mounted / "buckets.json").read_text())
        assert written["token_file"] == f"{IN_CONTAINER}/tokens/buckets.token"   # the console's own path
        assert written["base_url"] == p.base_url and written["id"] == "buckets"
        copy = mounted / "tokens" / "buckets.token"
        tool_token = tmp_path / "buckets" / "console.token"
        assert copy.read_bytes() == tool_token.read_bytes()
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600
        assert stat.S_IMODE(copy.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE((mounted / "buckets.json").stat().st_mode) == 0o600
        assert sorted(x.name for x in mounted.iterdir()) == ["buckets.json", "tokens"]   # no leftovers
        assert all(tool_token.read_text().strip() not in s.detail for s in done.steps)  # never shown

        again = c.ensure(p, fake.url, apply=True)
        assert again.status == "unchanged" and all(s.state == "ok" for s in again.steps)

        tool_token.write_text("a-new-made-up-token-" + "y" * 32 + "\n")   # the tool's token was renewed
        assert c.ensure(p, fake.url, apply=False).status == "planned"
        renewed = c.ensure(p, fake.url, apply=True)
        assert renewed.status == "done" and "renewed" in renewed.steps[2].detail
        assert copy.read_bytes() == tool_token.read_bytes()
    finally:
        fake.stop()


@pytest.mark.parametrize("text,mode,words", [("short", 0o600, "too short"), ("x" * 40, 0o644, "read by others"),
                                             (b"\xff" * 40, 0o600, "not text")])
def test_a_token_file_the_tool_will_refuse_later_is_not_called_ready(tmp_path, plugins, text, mode, words):
    p = plug(tmp_path)
    token = tmp_path / "buckets" / "console.token"
    token.parent.mkdir()
    token.write_bytes(text if isinstance(text, bytes) else text.encode())
    token.chmod(mode)
    before = token.read_bytes()
    fake = FakeConsole(plugins)
    try:
        for apply in (False, True):
            r = c.ensure(p, fake.url, apply=apply)
            assert r.status == "failed" and [s.state for s in r.steps] == ["failed"] and words in r.steps[0].detail
        assert not plugins.exists() and token.read_bytes() == before
    finally:
        fake.stop()


@pytest.mark.parametrize("where", ["elsewhere", "home/.config/../elsewhere", "home/.config"])
def test_a_folder_outside_the_persons_own_settings_is_not_written_to(tmp_path, where):
    """Whatever program answers at the address names the folder, so it alone does not decide."""
    folder = tmp_path / where
    (tmp_path / "home" / ".config").mkdir()
    (tmp_path / "home" / "elsewhere").mkdir()
    (tmp_path / "elsewhere").mkdir()
    fake = FakeConsole(folder)
    try:
        r = c.ensure(plug(tmp_path), fake.url, apply=True)
        assert r.status == "needs-console" and c.PLUGINS_DIR_ENV in r.message
        assert not list(tmp_path.rglob("buckets.json"))
        named = c.ensure(plug(tmp_path), fake.url, apply=True, plugins_dir=str(folder))     # the person says so
        assert named.status == "done" and (folder / "buckets.json").exists()
    finally:
        fake.stop()


def test_the_console_is_asked_directly_and_not_through_a_proxy(tmp_path, monkeypatch):
    proxy = FakeConsole(tmp_path / "from-the-proxy")
    monkeypatch.setattr(urllib.request, "_opener", None)    # urllib keeps the proxies of its first call
    try:
        for name in ("http_proxy", "HTTP_PROXY", "all_proxy"):
            monkeypatch.setenv(name, proxy.url)
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        assert c.find_console(free_url()) is None
    finally:
        proxy.stop()


def test_a_redirect_is_not_followed(plugins):
    other = FakeConsole(plugins)

    class Sends(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"{other.url}/v1/console.json")
            self.end_headers()

        def log_message(self, *a):
            pass

    first = ThreadingHTTPServer(("127.0.0.1", 0), Sends)
    threading.Thread(target=first.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        with pytest.raises(c.ConsoleError, match="not followed"):
            c.find_console(f"http://127.0.0.1:{first.server_address[1]}")
    finally:
        first.shutdown()
        first.server_close()
        other.stop()


def test_the_local_folder_can_be_set(tmp_path, monkeypatch):
    mine = tmp_path / "console-settings" / "plugins.d"
    fake = FakeConsole(IN_CONTAINER)
    try:
        r = c.ensure(plug(tmp_path), fake.url, apply=True, plugins_dir=str(mine))
        assert r.status == "done" and (mine / "buckets.json").exists() and (mine / "tokens" / "buckets.token").exists()
        other = tmp_path / "from-env"
        monkeypatch.setenv(c.PLUGINS_DIR_ENV, str(other))
        r = c.ensure(plug(tmp_path, "warehouse", 21102), fake.url, apply=True)
        assert r.status == "done" and (other / "warehouse.json").exists()
    finally:
        fake.stop()


def test_a_container_console_whose_folder_is_not_found_here_says_what_to_set(tmp_path):
    fake = FakeConsole(IN_CONTAINER)
    try:
        r = c.ensure(plug(tmp_path), fake.url, apply=True)
        assert r.status == "needs-console" and c.PLUGINS_DIR_ENV in r.message
        assert r.steps[-1].state == "needs"
    finally:
        fake.stop()


def test_a_console_on_this_machine_keeps_the_tools_own_token_file(tmp_path, plugins):
    plugins.mkdir(parents=True)
    fake = FakeConsole(plugins)
    try:
        p = plug(tmp_path)
        r = c.ensure(p, fake.url, apply=True)
        assert json.loads((plugins / "buckets.json").read_text())["token_file"] == p.token_file
        assert not (plugins / "tokens").exists()
        assert "token for the console" not in [s.what for s in r.steps]
    finally:
        fake.stop()


def test_start_console_reports_command_outcome(monkeypatch):
    from unittest.mock import Mock

    run = Mock()
    monkeypatch.setattr(c.subprocess, "run", run)
    monkeypatch.setattr(c.shutil, "which", lambda name: name)
    assert c.start_console([]) == "no start command is set"
    run.assert_not_called()
    run.return_value.returncode = 0
    assert c.start_console(["demo", "start"]) is None
    assert run.call_args.args[0] == ["demo", "start"]
    run.return_value.returncode = 2
    assert "exit 2" in c.start_console(["demo", "start"])


def test_setup_report_in_json_and_text():
    step = c.Step("Register", "would", "demo")
    result = c.EnsureResult("planned", "example", [step], message="Ready")
    assert result.to_dict() == {
        "status": "planned", "console_url": "example", "plug_in_file": None,
        "steps": [{"what": "Register", "state": "would", "detail": "demo"}],
        "message": "Ready",
    }
    assert c.steps_text(result).splitlines() == ["Console: example", "  Register (dry run): demo", "Ready"]


@pytest.mark.parametrize("address", ["http://[", "http://127.0.0.1:port", "http://127.0.0.1:99999"])
def test_an_address_that_cannot_be_read_is_said_in_words(address):
    with pytest.raises(c.ConsoleError, match="the console address must be"):
        c.console_url(address)


def test_a_program_that_does_not_speak_http_is_said_in_words():
    """Another program may sit on the console's port, such as a database."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        def greet():
            caller, _ = listener.accept()
            with caller:
                caller.recv(1000)
                caller.sendall(b"hello\n")
        threading.Thread(target=greet, daemon=True).start()
        with pytest.raises(c.ConsoleError, match="something answers at"):
            c._fetch_json(f"http://127.0.0.1:{listener.getsockname()[1]}/v1/console.json")
