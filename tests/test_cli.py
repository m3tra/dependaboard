import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import dependaboard
from dependaboard import cli
from dependaboard.access import FixedAccess, LoginAccess
from dependaboard.app import SnapshotCache, create_app
from dependaboard.auth import AuthError
from dependaboard.store import Login, make_login_store


class _FakeServer:
    """Stands in for uvicorn.Server; `started` is True as if already bound."""

    def __init__(self, started=True, should_exit=False):
        self.started = started
        self.should_exit = should_exit


class _ImmediateThread:
    def __init__(self, target, args=(), daemon=None):
        self._target = target
        self._args = args
        self.daemon = daemon

    def start(self):
        self._target(*self._args)


@pytest.fixture
def fakes(monkeypatch):
    state = SimpleNamespace(
        run=[],
        open=[],
        resolve=[],
        events=[],
        token="tok_abc",
        err=None,
        server_args=None,
    )

    def fake_resolve(**kwargs):
        state.resolve.append(kwargs)
        if state.err:
            raise state.err
        return state.token

    class FakeConfig:
        def __init__(self, app, **kwargs):
            state.run.append(kwargs)

    class FakeServer(_FakeServer):
        def __init__(self, config, cache):
            super().__init__()
            state.server_args = (config, cache)

        def run(self):
            state.events.append("server.run")

    class RecordingThread(_ImmediateThread):
        def start(self):
            state.events.append("thread.start")
            super().start()

    def fake_open(url):
        state.events.append("browser.open")
        state.open.append(url)

    monkeypatch.setattr("dependaboard.cli.resolve_token", fake_resolve)
    monkeypatch.setattr("dependaboard.cli.uvicorn.Config", FakeConfig)
    monkeypatch.setattr("dependaboard.cli.GracefulServer", FakeServer)
    monkeypatch.setattr("dependaboard.cli.webbrowser.open", fake_open)
    monkeypatch.setattr("dependaboard.cli.threading.Thread", RecordingThread)
    return state


@pytest.mark.parametrize("value", ["80", "70000", "abc"])
def test_port_type_rejects(value):
    with pytest.raises(argparse.ArgumentTypeError):
        cli.port_type(value)


def test_port_type_accepts_valid_port():
    assert cli.port_type("8123") == 8123


def test_parser_defaults():
    args = cli.build_parser().parse_args([])
    assert args.port == 8000
    assert args.log_level == "INFO"
    assert args.env_file == Path(".env")
    assert args.no_browser is False
    assert args.include_forks is False
    assert args.include_archived is False


def test_main_runs_uvicorn_on_localhost(fakes):
    assert cli.main(["--port", "8123", "--no-browser"]) == 0
    (kwargs,) = fakes.run
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 8123
    assert kwargs["log_config"] is None
    assert kwargs["server_header"] is False
    assert kwargs["access_log"] is False


def test_main_auth_failure_returns_2_and_skips_server(fakes, capsys):
    fakes.err = AuthError("no token anywhere")
    assert cli.main(["--no-browser"]) == 2
    assert fakes.run == []
    assert "no token anywhere" in capsys.readouterr().err


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def apps(monkeypatch):
    """What `create_app` was called with."""
    made = []

    def spy(*args, **kwargs):
        made.append(kwargs)
        return create_app(*args, **kwargs)

    monkeypatch.setattr("dependaboard.cli.create_app", spy)
    return made


def test_main_without_token_offers_the_sign_in(fakes, home, apps):
    fakes.token = None
    assert cli.main(["--no-browser"]) == 0
    assert len(fakes.run) == 1
    assert isinstance(apps[0]["access"], LoginAccess)
    assert apps[0]["login"].path == home / ".config" / "dependaboard" / "login.json"


def test_main_with_a_token_has_no_sign_in(fakes, home, apps):
    assert cli.main(["--no-browser"]) == 0
    assert isinstance(apps[0]["access"], FixedAccess)
    assert apps[0]["login"] is None


def test_keys_of_the_saved_sign_in_are_redacted(fakes, home, apps, capsys):
    later = datetime.now(UTC) + timedelta(hours=8)
    make_login_store().save(Login(7, "octocat", "acc_SECRET", later, "ref_SECRET"))
    fakes.token = None
    assert cli.main(["--no-browser"]) == 0
    assert asyncio.run(apps[0]["access"].token()) == "acc_SECRET"
    logging.getLogger("x").warning("acc_SECRET ref_SECRET")
    err = capsys.readouterr().err
    assert "*** ***" in err
    assert "SECRET" not in err


def test_main_registers_token_for_redaction(fakes, capsys):
    assert cli.main(["--no-browser"]) == 0
    logging.getLogger("x").warning("tok_abc")
    err = capsys.readouterr().err
    assert "***" in err
    assert "tok_abc" not in err


def test_no_browser_flag_skips_open(fakes):
    cli.main(["--no-browser"])
    assert fakes.open == []


def test_browser_opened_by_default(fakes):
    cli.main([])
    assert fakes.open == ["http://127.0.0.1:8000/"]


def test_entry_point_exits_with_cli_code(monkeypatch):
    monkeypatch.setattr("dependaboard.cli.main", lambda: 2)
    with pytest.raises(SystemExit) as exc:
        dependaboard.main()
    assert exc.value.code == 2


def test_env_file_flag_passed_to_resolve_token(fakes):
    cli.main(["--no-browser", "--env-file", "x.env"])
    assert fakes.resolve == [{"env_file": Path("x.env")}]


def test_main_wires_one_progress_into_fetcher_and_app(fakes, monkeypatch):
    seen = {}

    def fake_make_fetcher(access, forks, archived, progress=None):
        seen["fetcher"] = progress
        return lambda: None

    def fake_create_app(fetcher, settings, **kwargs):
        seen["app"] = kwargs.get("progress")
        return SimpleNamespace(state=SimpleNamespace(cache=object()))

    monkeypatch.setattr("dependaboard.cli.make_fetcher", fake_make_fetcher)
    monkeypatch.setattr("dependaboard.cli.create_app", fake_create_app)
    assert cli.main(["--no-browser"]) == 0
    assert seen["fetcher"] is not None
    assert seen["fetcher"] is seen["app"]


def test_browser_waits_for_server_to_start(fakes):
    cli.main([])
    assert fakes.events == ["thread.start", "browser.open", "server.run"]


def test_browser_thread_is_daemon(fakes, monkeypatch):
    seen = []

    class SpyThread(_ImmediateThread):
        def __init__(self, target, args=(), daemon=None):
            super().__init__(target, args, daemon)
            seen.append(daemon)

    monkeypatch.setattr("dependaboard.cli.threading.Thread", SpyThread)
    cli.main([])
    assert seen == [True]


def test_open_when_started_opens_only_after_server_is_up(monkeypatch):
    class Server:
        should_exit = False
        polls = 0

        @property
        def started(self):
            self.polls += 1
            return self.polls >= 3

    server = Server()
    polls_at_open = []
    monkeypatch.setattr(
        "dependaboard.cli.webbrowser.open",
        lambda _url: polls_at_open.append(server.polls),
    )
    cli._open_when_started(server, "http://x/", timeout=1, interval=0.001)
    assert polls_at_open == [3]


def test_open_when_started_skips_when_server_is_exiting(monkeypatch):
    opened = []
    monkeypatch.setattr("dependaboard.cli.webbrowser.open", opened.append)
    server = _FakeServer(started=False, should_exit=True)
    cli._open_when_started(server, "http://x/", timeout=1, interval=0.001)
    assert opened == []


def test_open_when_started_gives_up_after_timeout(monkeypatch, caplog):
    opened = []
    monkeypatch.setattr("dependaboard.cli.webbrowser.open", opened.append)
    server = _FakeServer(started=False)
    with caplog.at_level(logging.WARNING):
        cli._open_when_started(server, "http://x/", timeout=0.02, interval=0.005)
    assert opened == []
    assert "browser" in caplog.text.lower()


def test_main_gives_server_the_apps_cache_to_cancel_on_shutdown(fakes, monkeypatch):
    apps = []
    real_create_app = cli.create_app

    def spy(*args, **kwargs):
        apps.append(real_create_app(*args, **kwargs))
        return apps[-1]

    monkeypatch.setattr("dependaboard.cli.create_app", spy)
    cli.main(["--no-browser"])
    _config, cache = fakes.server_args
    assert isinstance(cache, SnapshotCache)
    assert cache is apps[0].state.cache


def test_main_sets_a_graceful_shutdown_ceiling(fakes):
    cli.main(["--no-browser"])
    (kwargs,) = fakes.run
    assert kwargs["timeout_graceful_shutdown"] == cli.SHUTDOWN_TIMEOUT_SECONDS
    assert 0 < cli.SHUTDOWN_TIMEOUT_SECONDS <= 30


def test_main_returns_zero_and_logs_when_stopped_with_ctrl_c(
    fakes, monkeypatch, capsys
):
    class Interrupted(_FakeServer):
        def __init__(self, config, cache):
            super().__init__()

        def run(self):
            raise KeyboardInterrupt

    monkeypatch.setattr("dependaboard.cli.GracefulServer", Interrupted)
    assert cli.main(["--no-browser"]) == 0
    # main() reconfigures root logging, so read what it wrote to stderr.
    assert "Stopped" in capsys.readouterr().err


class _ServerCrash(Exception):
    pass


def test_main_does_not_swallow_other_errors(fakes, monkeypatch):
    class Broken(_FakeServer):
        def __init__(self, config, cache):
            super().__init__()

        def run(self):
            raise _ServerCrash

    monkeypatch.setattr("dependaboard.cli.GracefulServer", Broken)
    with pytest.raises(_ServerCrash):
        cli.main(["--no-browser"])


def test_mcp_command_runs_stdio_server_without_web_server(fakes, monkeypatch):
    runs = []

    class FakeMcp:
        def run(self, transport):
            runs.append(transport)

    def fake_create(cache, **_kwargs):
        assert isinstance(cache, SnapshotCache)
        return FakeMcp()

    monkeypatch.setattr("dependaboard.cli.create_mcp_server", fake_create)
    assert cli.main(["mcp", "--env-file", "x.env"]) == 0
    assert runs == ["stdio"]
    assert fakes.resolve == [{"env_file": Path("x.env")}]
    assert (fakes.run, fakes.open) == ([], [])


def test_mcp_command_auth_failure_keeps_stdout_clean(fakes, capsys):
    fakes.err = AuthError("no token anywhere")
    assert cli.main(["mcp"]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "no token anywhere" in err


@pytest.mark.parametrize("command", ["serve", "mcp"])
def test_both_commands_use_the_saved_snapshot(fakes, monkeypatch, command):
    made, used = [], []

    def fake_make_store(key, forks, archived):
        made.append((key(), forks, archived))
        return "the store"

    class SpyCache(SnapshotCache):
        def __init__(self, *args, store=None, **kwargs):
            super().__init__(*args, **kwargs)
            used.append(store)

    monkeypatch.setattr("dependaboard.cli.make_store", fake_make_store)
    monkeypatch.setattr("dependaboard.cli.SnapshotCache", SpyCache)
    monkeypatch.setattr("dependaboard.app.SnapshotCache", SpyCache)
    monkeypatch.setattr(
        "dependaboard.cli.create_mcp_server",
        lambda cache, **_kwargs: SimpleNamespace(run=lambda transport: None),
    )
    assert cli.main([command, "--no-browser", "--include-forks"]) == 0
    assert made == [("tok_abc", True, False)]
    assert used == ["the store"]


def test_web_command_uses_the_saved_seen_list(fakes, monkeypatch):
    seen, used = object(), []
    monkeypatch.setattr("dependaboard.cli.make_seen_store", lambda: seen)

    def spy_create_app(*args, **kwargs):
        used.append(kwargs)
        return create_app(*args, **kwargs)

    monkeypatch.setattr("dependaboard.cli.create_app", spy_create_app)
    assert cli.main(["--no-browser"]) == 0
    assert used[0]["seen"] is seen
