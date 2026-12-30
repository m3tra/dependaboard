import logging
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dependaboard.auth import AuthError, resolve_token


@pytest.fixture(autouse=True)
def isolated_lookup(tmp_path, monkeypatch):
    """Keep the ./.env and per-user lookups off any real token file."""
    monkeypatch.chdir(tmp_path)
    home = str(tmp_path / "home")
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)


@pytest.fixture(autouse=True)
def no_subprocess(monkeypatch):
    """The gh CLI's token can usually write, so it is never asked for."""

    def fail(*_args, **_kwargs):
        pytest.fail("a program was started")

    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)


def test_env_token_is_stripped():
    assert resolve_token({"GITHUB_TOKEN": " envtok "}) == "envtok"


def test_no_source_gives_none(caplog):
    caplog.set_level(logging.DEBUG)
    assert resolve_token({}) is None
    assert caplog.records == []


def test_gh_is_never_run(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    assert resolve_token({}) is None


def test_blank_env_token_counts_as_none():
    assert resolve_token({"GITHUB_TOKEN": "  "}) is None


_LEAKY = "denied b-secret"


def _dotenv(tmp_path, content):
    path = tmp_path / ".env"
    path.write_text(content, encoding="utf-8")
    return path


def test_env_var_beats_dotenv(tmp_path):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b\n")
    assert resolve_token({"GITHUB_TOKEN": "a"}, env_file=path) == "a"


def test_dotenv_used_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b\n")
    assert resolve_token({}, env_file=path) == "b"
    assert "GITHUB_TOKEN" not in os.environ


def test_dotenv_value_stripped_and_quoted_ok(tmp_path):
    path = _dotenv(tmp_path, 'GITHUB_TOKEN="  b  "\n')
    assert resolve_token({}, env_file=path) == "b"


def test_dotenv_blank_counts_as_none(tmp_path):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=\n")
    assert resolve_token({}, env_file=path) is None


def test_missing_dotenv_is_silent(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    assert resolve_token({}, env_file=tmp_path / "nope.env") is None
    assert not [
        r
        for r in caplog.records
        if r.name == "dependaboard.auth"
        and r.levelno >= logging.WARNING
        and "env file" in r.getMessage()
    ]


def test_env_file_none_skips_dotenv(tmp_path):
    _dotenv(tmp_path, "GITHUB_TOKEN=b\n")
    assert resolve_token({}, env_file=None) is None


def test_unreadable_dotenv_warns_without_contents(tmp_path, caplog, monkeypatch):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b-secret\n")

    def boom(_path, **_kwargs):
        raise OSError(_LEAKY)  # test stub

    monkeypatch.setattr("dependaboard.auth.dotenv_values", boom)
    caplog.set_level(logging.DEBUG)
    assert resolve_token({}, env_file=path) is None
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(str(path) in m for m in warnings)
    assert "b-secret" not in caplog.text


def test_dotenv_token_never_logged(tmp_path, caplog):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b-secret\n")
    caplog.set_level(logging.DEBUG)
    assert resolve_token({}, env_file=path) == "b-secret"
    assert "b-secret" not in caplog.text


def _auth_warnings(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "dependaboard.auth" and "env file" in r.getMessage()
    ]


@pytest.mark.parametrize(
    "exc",
    [
        UnicodeDecodeError("utf-8", bytes([255]), 0, 1, "bad"),
        ValueError("bad"),
    ],
)
def test_dotenv_parse_errors_warn_and_fall_back(tmp_path, caplog, monkeypatch, exc):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b-secret\n")

    def boom(_path, **_kwargs):
        raise exc

    monkeypatch.setattr("dependaboard.auth.dotenv_values", boom)
    assert resolve_token({}, env_file=path) is None
    assert any(str(path) in m for m in _auth_warnings(caplog))


def test_dotenv_directory_is_skipped_silently(tmp_path, caplog):
    assert resolve_token({}, env_file=tmp_path) is None
    assert _auth_warnings(caplog) == []


def test_is_file_permission_error_warns_and_falls_back(tmp_path, caplog, monkeypatch):
    path = tmp_path / ".env"

    def deny(_self):
        raise PermissionError

    monkeypatch.setattr(Path, "is_file", deny)
    assert resolve_token({}, env_file=path) is None
    assert any(str(path) in m for m in _auth_warnings(caplog))


def test_dotenv_does_not_interpolate(tmp_path):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=ab${HOME}cd\n")
    assert resolve_token({}, env_file=path) == "ab${HOME}cd"


MALFORMED = "GitHub token is malformed"


@pytest.mark.parametrize("secret", ["ab cd-SECRET", "ab\x07cd-SECRET"])
def test_env_malformed_token_raises_without_leak(secret):
    with pytest.raises(AuthError, match=MALFORMED) as exc:
        resolve_token({"GITHUB_TOKEN": secret})
    assert "SECRET" not in str(exc.value)


def test_dotenv_multiline_token_raises_without_leak(tmp_path):
    path = _dotenv(tmp_path, 'GITHUB_TOKEN="ab\ncd-SECRET"\n')
    with pytest.raises(AuthError, match=MALFORMED) as exc:
        resolve_token({}, env_file=path)
    assert "SECRET" not in str(exc.value)


def _user_dotenv(tmp_path, content):
    folder = tmp_path / "home" / ".config" / "dependaboard"
    folder.mkdir(parents=True)
    return _dotenv(folder, content)


def test_user_env_file_used_when_no_local_dotenv(tmp_path):
    _user_dotenv(tmp_path, "GITHUB_TOKEN=usertok\n")
    assert resolve_token({}) == "usertok"


def test_user_env_file_used_when_local_dotenv_has_no_token(tmp_path):
    _dotenv(tmp_path, "OTHER=x\n")
    _user_dotenv(tmp_path, "GITHUB_TOKEN=usertok\n")
    assert resolve_token({}) == "usertok"


def test_local_dotenv_beats_user_env_file(tmp_path):
    _dotenv(tmp_path, "GITHUB_TOKEN=localtok\n")
    _user_dotenv(tmp_path, "GITHUB_TOKEN=usertok\n")
    assert resolve_token({}) == "localtok"


def test_unknown_home_gives_none(monkeypatch):
    def no_home():
        raise RuntimeError

    monkeypatch.setattr(Path, "home", no_home)
    assert resolve_token({}) is None
