"""GitHub's device login: ask for a code, then for access, and renew that access.

These two addresses never see a client secret, and change nothing on GitHub.
"""

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import httpx

from dependaboard.github import TIMEOUT, FetchError
from dependaboard.models import RepoStatus

# The GitHub App this project registered. Both values are public.
CLIENT_ID = "Iv23liMiStOs415FFMrG"
APP_SLUG = "dependaboard-read-only"
VERIFY_URL = "https://github.com/login/device"
INSTALL_URL = f"https://github.com/apps/{APP_SLUG}/installations/new"
REVOKE_URL = "https://github.com/settings/apps/authorizations"

_CODE_URL = "https://github.com/login/device/code"
_ACCESS_URL = "https://github.com/login/oauth/access_token"
_DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_MSG_UNEXPECTED = "Unexpected answer from GitHub's sign-in"
_MSG_NETWORK = "Could not reach GitHub to sign in"
_USER_CODE = re.compile(r"[A-Z0-9]{4}-[A-Z0-9]{4}")
_KEY = re.compile(r"[!-~]+")  # visible ASCII: safe in a header
PENDING = "authorization_pending"
SLOW_DOWN = "slow_down"
EXPIRED = "expired_token"
DENIED = "access_denied"
BAD_RENEWAL = "bad_refresh_token"
_KNOWN = frozenset({PENDING, SLOW_DOWN, EXPIRED, DENIED, BAD_RENEWAL})
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeviceCode:
    user_code: str
    device_code: str = field(repr=False)
    interval: int
    expires_in: int


@dataclass(frozen=True)
class Keys:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int


class LoginRefused(Exception):
    """GitHub said no, or not yet. `code` is its word for why, if a known one."""

    def __init__(self, code: object) -> None:
        self.code = code if isinstance(code, str) and code in _KNOWN else "unknown"
        super().__init__(f"GitHub refused the sign-in ({self.code})")


def _text(body: Mapping[str, object], name: str, pattern: re.Pattern[str]) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
    return value


def _seconds(body: Mapping[str, object], name: str) -> int:
    value = body.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
    return value


async def _post(url: str, **fields: str) -> dict[str, object]:
    """Answers hold keys, so nothing of them goes into a log or an error."""
    try:
        async with httpx.AsyncClient(
            headers={"Accept": "application/json", "User-Agent": "dependaboard"},
            timeout=TIMEOUT,
            follow_redirects=False,
        ) as client:
            response = await client.post(url, data={"client_id": CLIENT_ID, **fields})
    except httpx.HTTPError as exc:
        log.warning("Network error at GitHub's sign-in (%s)", type(exc).__name__)
        raise FetchError(RepoStatus.ERROR, _MSG_NETWORK) from None
    if response.status_code != httpx.codes.OK:
        log.warning("GitHub's sign-in returned HTTP %d", response.status_code)
        raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
    if "error" in body:
        raise LoginRefused(body["error"])
    return body


class GitHubLogin:
    """`on_secret` hears of every key before anything else can log it."""

    def __init__(self, on_secret: Callable[[str], None]) -> None:
        self._on_secret = on_secret

    async def request_code(self) -> DeviceCode:
        body = await _post(_CODE_URL)
        device_code = _text(body, "device_code", _KEY)
        self._on_secret(device_code)
        return DeviceCode(
            _text(body, "user_code", _USER_CODE),
            device_code,
            _seconds(body, "interval"),
            _seconds(body, "expires_in"),
        )

    async def poll(self, device_code: str) -> Keys:
        """The keys, once the user has confirmed. LoginRefused until then."""
        return self._keys(
            await _post(_ACCESS_URL, device_code=device_code, grant_type=_DEVICE_GRANT)
        )

    async def renew(self, refresh_token: str) -> Keys:
        """New keys. The old ones stop working at once."""
        return self._keys(
            await _post(
                _ACCESS_URL, refresh_token=refresh_token, grant_type="refresh_token"
            )
        )

    def _keys(self, body: Mapping[str, object]) -> Keys:
        access, refresh = (
            _text(body, name, _KEY) for name in ("access_token", "refresh_token")
        )
        self._on_secret(access)
        self._on_secret(refresh)
        return Keys(access, refresh, _seconds(body, "expires_in"))
