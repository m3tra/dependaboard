"""GitHub token resolution: GITHUB_TOKEN env var first, then the gh CLI."""

import logging
import os
import shutil
import subprocess
from collections.abc import Mapping

logger = logging.getLogger(__name__)

_MSG_NO_SOURCE = "No GITHUB_TOKEN set and gh CLI not found"
_MSG_TIMEOUT = "gh auth token timed out"
_MSG_CANNOT_RUN = "Could not run gh CLI"
_MSG_FAILED = "gh auth token failed; run `gh auth login` or set GITHUB_TOKEN"
_MSG_EMPTY = "gh auth token returned no token"


class AuthError(Exception):
    """Raised when no GitHub token can be resolved."""


def resolve_token(env: Mapping[str, str] | None = None) -> str:
    if env is None:
        env = os.environ

    token = env.get("GITHUB_TOKEN", "").strip()
    if token:
        return token

    gh = shutil.which("gh")
    if gh is None:
        raise AuthError(_MSG_NO_SOURCE)

    try:
        # Args are fixed (resolved gh path + literal args); no shell involved.
        result = subprocess.run(  # noqa: S603
            [gh, "auth", "token"],
            capture_output=True,
            text=True,
            timeout=10,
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

    logger.warning(
        "Using gh CLI token; it has broader scopes than needed. "
        "Prefer a fine-grained read-only GITHUB_TOKEN."
    )
    return token
