"""GitHub token resolution: GITHUB_TOKEN env var, then .env file, then the gh CLI."""

import logging
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

logger = logging.getLogger(__name__)

_GH_TIMEOUT_SECONDS = 10
_ENV_VAR = "GITHUB_TOKEN"
_MSG_NO_SOURCE = "No GITHUB_TOKEN set and gh CLI not found"
_MSG_TIMEOUT = "gh auth token timed out"
_MSG_CANNOT_RUN = "Could not run gh CLI"
_MSG_FAILED = "gh auth token failed; run `gh auth login` or set GITHUB_TOKEN"
_MSG_EMPTY = "gh auth token returned no token"
_MSG_MALFORMED = "GitHub token is malformed (contains whitespace or control characters)"


class AuthError(Exception):
    """Raised when no GitHub token can be resolved."""


def _token_from_dotenv(env_file: Path | None) -> str:
    """Read the token from a .env file without touching os.environ."""
    if env_file is None:
        return ""
    try:
        if not env_file.is_file():
            return ""
        value = dotenv_values(env_file, interpolate=False).get(_ENV_VAR)
    except (OSError, UnicodeDecodeError, ValueError):
        # Path only: never the contents, which may hold the secret.
        logger.warning("Could not read env file %s; ignoring it", env_file)
        return ""
    return (value or "").strip()


def resolve_token(
    env: Mapping[str, str] | None = None,
    env_file: Path | None = Path(".env"),
) -> str:
    """Return the first usable token; raise AuthError if none or malformed."""
    token = _find_token(env, env_file)
    if not token.isprintable() or any(ch.isspace() for ch in token):
        # Fixed message: never include the token itself.
        raise AuthError(_MSG_MALFORMED)
    return token


def _find_token(env: Mapping[str, str] | None, env_file: Path | None) -> str:
    if env is None:
        env = os.environ

    token = env.get(_ENV_VAR, "").strip()
    if token:
        logger.debug("GitHub token source: env")
        return token

    token = _token_from_dotenv(env_file)
    if token:
        logger.debug("GitHub token source: .env file")
        return token

    gh = shutil.which("gh")
    if gh is None:
        raise AuthError(_MSG_NO_SOURCE)

    try:
        result = subprocess.run(  # noqa: S603  # fixed argv, no shell
            [gh, "auth", "token"],
            capture_output=True,
            text=True,
            timeout=_GH_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AuthError(_MSG_TIMEOUT) from None
    except OSError:
        raise AuthError(_MSG_CANNOT_RUN) from None

    if result.returncode != 0:
        raise AuthError(_MSG_FAILED)
    token = (result.stdout or "").strip()
    if not token:
        raise AuthError(_MSG_EMPTY)

    logger.debug("GitHub token source: gh")
    logger.warning(
        "Using gh CLI token; it has broader scopes than needed. "
        "Prefer a fine-grained read-only GITHUB_TOKEN."
    )
    return token
