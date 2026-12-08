import argparse
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import dependaboard
from dependaboard import cli
from dependaboard.auth import AuthError


class _ImmediateTimer:
    def __init__(self, _interval, function, args=()):
        self._function = function
        self._args = args
        self.daemon = False

    def start(self):
        self._function(*self._args)


@pytest.fixture
def fakes(monkeypatch):
    state = SimpleNamespace(run=[], open=[], resolve=[], token="tok_abc", err=None)

    def fake_resolve(**kwargs):
        state.resolve.append(kwargs)
        if state.err:
            raise state.err
        return state.token

    def fake_run(app, **kwargs):
        state.run.append(kwargs)

    monkeypatch.setattr("dependaboard.cli.resolve_token", fake_resolve)
    monkeypatch.setattr("dependaboard.cli.uvicorn.run", fake_run)
    monkeypatch.setattr("dependaboard.cli.webbrowser.open", state.open.append)
    monkeypatch.setattr("dependaboard.cli.threading.Timer", _ImmediateTimer)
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

    def fake_make_fetcher(token, forks, archived, progress=None):
        seen["fetcher"] = progress
        return lambda: None

    def fake_create_app(fetcher, settings, **kwargs):
        seen["app"] = kwargs.get("progress")
        return object()

    monkeypatch.setattr("dependaboard.cli.make_fetcher", fake_make_fetcher)
    monkeypatch.setattr("dependaboard.cli.create_app", fake_create_app)
    assert cli.main(["--no-browser"]) == 0
    assert seen["fetcher"] is not None
    assert seen["fetcher"] is seen["app"]
