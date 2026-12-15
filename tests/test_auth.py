import logging
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dependaboard.auth import AuthError, resolve_token

GH_PATH = "/usr/bin/gh"


@pytest.fixture(autouse=True)
def isolated_lookup(tmp_path, monkeypatch):
    """Keep the ./.env and per-user lookups off any real token file."""
    monkeypatch.chdir(tmp_path)
    home = str(tmp_path / "home")
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)


@pytest.fixture
def gh(monkeypatch):
    """Fake gh: found on PATH, records run() calls, configurable result."""
    state = SimpleNamespace(calls=[], stdout="ghotok\n", returncode=0, exc=None)
    monkeypatch.setattr("dependaboard.auth.shutil.which", lambda _name: GH_PATH)

    def fake_run(args, **kwargs):
        state.calls.append((args, kwargs))
        if state.exc:
            raise state.exc
        return SimpleNamespace(stdout=state.stdout, returncode=state.returncode)

    monkeypatch.setattr("dependaboard.auth.subprocess.run", fake_run)
    return state


def test_env_token_wins_and_gh_not_called(gh):
    assert resolve_token({"GITHUB_TOKEN": " envtok "}) == "envtok"
    assert gh.calls == []


def test_blank_env_token_falls_back_to_gh(gh):
    assert resolve_token({"GITHUB_TOKEN": "  "}) == "ghotok"
    assert len(gh.calls) == 1


def test_gh_token_is_stripped(gh):
    assert resolve_token({}) == "ghotok"


def test_gh_fallback_logs_warning(gh, caplog):
    with caplog.at_level(logging.WARNING):
        resolve_token({})
    assert any(
        r.levelno == logging.WARNING and "broader scopes" in r.getMessage()
        for r in caplog.records
    )


def test_gh_called_without_shell(gh):
    resolve_token({})
    args, kwargs = gh.calls[0]
    assert args == [GH_PATH, "auth", "token"]
    assert kwargs["timeout"] == 10
    assert kwargs.get("shell") is not True


def test_gh_missing_raises(monkeypatch):
    monkeypatch.setattr("dependaboard.auth.shutil.which", lambda _name: None)
    with pytest.raises(AuthError, match="gh CLI not found"):
        resolve_token({})


def test_gh_timeout_raises(gh):
    gh.exc = subprocess.TimeoutExpired(cmd="gh", timeout=10)
    with pytest.raises(AuthError):
        resolve_token({})


def test_gh_oserror_raises(gh):
    gh.exc = OSError("nope")
    with pytest.raises(AuthError):
        resolve_token({})


def test_gh_nonzero_exit_raises_without_leaking_output(gh):
    gh.stdout = "secretish"
    gh.returncode = 1
    with pytest.raises(AuthError) as exc_info:
        resolve_token({})
    assert "secretish" not in str(exc_info.value)


def test_gh_empty_output_raises(gh):
    gh.stdout = "  \n"
    with pytest.raises(AuthError):
        resolve_token({})


_LEAKY = "denied b-secret"


def _dotenv(tmp_path, content):
    path = tmp_path / ".env"
    path.write_text(content, encoding="utf-8")
    return path


def test_env_var_beats_dotenv(gh, tmp_path):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b\n")
    assert resolve_token({"GITHUB_TOKEN": "a"}, env_file=path) == "a"
    assert gh.calls == []


def test_dotenv_used_when_env_unset(gh, tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b\n")
    assert resolve_token({}, env_file=path) == "b"
    assert gh.calls == []
    assert "GITHUB_TOKEN" not in os.environ


def test_dotenv_value_stripped_and_quoted_ok(gh, tmp_path):
    path = _dotenv(tmp_path, 'GITHUB_TOKEN="  b  "\n')
    assert resolve_token({}, env_file=path) == "b"


def test_dotenv_blank_falls_back_to_gh(gh, tmp_path):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=\n")
    assert resolve_token({}, env_file=path) == "ghotok"
    assert len(gh.calls) == 1


def test_missing_dotenv_falls_back_to_gh_silently(gh, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    assert resolve_token({}, env_file=tmp_path / "nope.env") == "ghotok"
    assert not [
        r
        for r in caplog.records
        if r.name == "dependaboard.auth"
        and r.levelno >= logging.WARNING
        and "env file" in r.getMessage()
    ]


def test_env_file_none_skips_dotenv(gh, tmp_path):
    _dotenv(tmp_path, "GITHUB_TOKEN=b\n")
    assert resolve_token({}, env_file=None) == "ghotok"


def test_unreadable_dotenv_warns_without_contents(gh, tmp_path, caplog, monkeypatch):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b-secret\n")

    def boom(_path, **_kwargs):
        raise OSError(_LEAKY)  # test stub

    monkeypatch.setattr("dependaboard.auth.dotenv_values", boom)
    caplog.set_level(logging.DEBUG)
    assert resolve_token({}, env_file=path) == "ghotok"
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(str(path) in m for m in warnings)
    assert "b-secret" not in caplog.text


def test_dotenv_token_never_logged(gh, tmp_path, caplog):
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
def test_dotenv_parse_errors_warn_and_fall_back(gh, tmp_path, caplog, monkeypatch, exc):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=b-secret\n")

    def boom(_path, **_kwargs):
        raise exc

    monkeypatch.setattr("dependaboard.auth.dotenv_values", boom)
    assert resolve_token({}, env_file=path) == "ghotok"
    assert any(str(path) in m for m in _auth_warnings(caplog))


def test_dotenv_directory_is_skipped_silently(gh, tmp_path, caplog):
    assert resolve_token({}, env_file=tmp_path) == "ghotok"
    assert _auth_warnings(caplog) == []


def test_is_file_permission_error_warns_and_falls_back(
    gh, tmp_path, caplog, monkeypatch
):
    path = tmp_path / ".env"

    def deny(_self):
        raise PermissionError

    monkeypatch.setattr(Path, "is_file", deny)
    assert resolve_token({}, env_file=path) == "ghotok"
    assert any(str(path) in m for m in _auth_warnings(caplog))


def test_dotenv_does_not_interpolate(gh, tmp_path):
    path = _dotenv(tmp_path, "GITHUB_TOKEN=ab${HOME}cd\n")
    assert resolve_token({}, env_file=path) == "ab${HOME}cd"


MALFORMED = "GitHub token is malformed"


@pytest.mark.parametrize("secret", ["ab cd-SECRET", "ab\x07cd-SECRET"])
def test_env_malformed_token_raises_without_leak(gh, secret):
    with pytest.raises(AuthError, match=MALFORMED) as exc:
        resolve_token({"GITHUB_TOKEN": secret})
    assert "SECRET" not in str(exc.value)
    assert gh.calls == []


def test_dotenv_multiline_token_raises_without_leak(gh, tmp_path):
    path = _dotenv(tmp_path, 'GITHUB_TOKEN="ab\ncd-SECRET"\n')
    with pytest.raises(AuthError, match=MALFORMED) as exc:
        resolve_token({}, env_file=path)
    assert "SECRET" not in str(exc.value)


def test_gh_malformed_token_raises_without_leak(gh):
    gh.stdout = "ab cd-SECRET\n"
    with pytest.raises(AuthError, match=MALFORMED) as exc:
        resolve_token({})
    assert "SECRET" not in str(exc.value)
    # Token came from gh, so the message must not blame the env var.
    assert "GITHUB_TOKEN" not in str(exc.value)


def _user_dotenv(tmp_path, content):
    folder = tmp_path / "home" / ".config" / "dependaboard"
    folder.mkdir(parents=True)
    return _dotenv(folder, content)


def test_user_env_file_used_when_no_local_dotenv(gh, tmp_path):
    _user_dotenv(tmp_path, "GITHUB_TOKEN=usertok\n")
    assert resolve_token({}) == "usertok"
    assert gh.calls == []


def test_user_env_file_used_when_local_dotenv_has_no_token(gh, tmp_path):
    _dotenv(tmp_path, "OTHER=x\n")
    _user_dotenv(tmp_path, "GITHUB_TOKEN=usertok\n")
    assert resolve_token({}) == "usertok"


def test_local_dotenv_beats_user_env_file(gh, tmp_path):
    _dotenv(tmp_path, "GITHUB_TOKEN=localtok\n")
    _user_dotenv(tmp_path, "GITHUB_TOKEN=usertok\n")
    assert resolve_token({}) == "localtok"


def test_unknown_home_falls_back_to_gh(gh, monkeypatch):
    def no_home():
        raise RuntimeError

    monkeypatch.setattr(Path, "home", no_home)
    assert resolve_token({}) == "ghotok"


def test_no_source_message_names_user_env_file(monkeypatch):
    monkeypatch.setattr("dependaboard.auth.shutil.which", lambda _name: None)
    with pytest.raises(AuthError, match=r"~/\.config/dependaboard/\.env"):
        resolve_token({})
