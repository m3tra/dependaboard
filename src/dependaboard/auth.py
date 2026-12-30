"""Find a GitHub token the user set: GITHUB_TOKEN env var, then .env files."""

import logging
import os
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

logger = logging.getLogger(__name__)

_ENV_VAR = "GITHUB_TOKEN"
_MSG_MALFORMED = "GitHub token is malformed (contains whitespace or control characters)"


class AuthError(Exception):
    """Raised when the GitHub token that was set cannot be used."""


def _user_env_file() -> Path | None:
    """Per-user env file, so an installed tool works from any directory."""
    try:
        return Path.home() / ".config" / "dependaboard" / ".env"
    except RuntimeError:  # home directory cannot be determined
        return None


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
) -> str | None:
    """The first token found, or None; raise AuthError if it is malformed."""
    token = _find_token(env, env_file)
    if token is None:
        return None
    if not token.isprintable() or any(ch.isspace() for ch in token):
        # Fixed message: never include the token itself.
        raise AuthError(_MSG_MALFORMED)
    return token


def _find_token(env: Mapping[str, str] | None, env_file: Path | None) -> str | None:
    if env is None:
        env = os.environ

    token = env.get(_ENV_VAR, "").strip()
    if token:
        logger.debug("GitHub token source: env")
        return token

    for source, path in (
        (".env file", env_file),
        ("user env file", _user_env_file()),
    ):
        token = _token_from_dotenv(path)
        if token:
            logger.debug("GitHub token source: %s", source)
            return token

    return None
