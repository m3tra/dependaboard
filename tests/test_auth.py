import logging
import subprocess
from types import SimpleNamespace

import pytest

from dependaboard.auth import AuthError, resolve_token

GH_PATH = "/usr/bin/gh"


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
