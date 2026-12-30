"""Where a valid GitHub token comes from: one the user set, or the sign-in."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Protocol

from dependaboard.github import FetchError, Setup, SetupNeeded
from dependaboard.github_login import BAD_RENEWAL, Keys, LoginRefused
from dependaboard.models import RepoStatus
from dependaboard.store import Login, LoginStore

RENEW_BEFORE = timedelta(minutes=10)
RETRY_WAIT_SECONDS = 1.0
_MSG_NOT_RENEWED = "GitHub did not renew the sign-in. Try again later."
log = logging.getLogger(__name__)


class Renewer(Protocol):
    async def renew(self, refresh_token: str) -> Keys: ...


class FixedAccess:
    """The token from GITHUB_TOKEN or a .env file."""

    account: str | None = None

    def __init__(self, token: str) -> None:
        self._token = token

    async def token(self) -> str:
        return self._token

    def rejected(self, token: str) -> None:
        """There is no other token to try."""

    def key(self) -> str:
        return self._token

    async def aclose(self) -> None:
        """Nothing runs."""


class LoginAccess:
    """The saved sign-in, renewed when it is about to end.

    The file is read every time: another dependaboard process may have signed in,
    signed out or renewed. A renewal key works once, so whoever comes second is
    refused and must look for the first one's keys. It never deletes the file: it
    cannot tell a slow first one from access revoked on GitHub.
    """

    def __init__(
        self,
        store: LoginStore,
        github: Renewer,
        clock: Callable[[], datetime],
        on_secret: Callable[[str], None],
        retry_wait: float = RETRY_WAIT_SECONDS,
    ) -> None:
        self._store = store
        self._github = github
        self._clock = clock
        self._on_secret = on_secret
        self._retry_wait = retry_wait
        self._rejected: str | None = None
        self._refused_key: str | None = None
        self._renewal: asyncio.Task[Login] | None = None

    @property
    def account(self) -> str | None:
        login = self._store.load()
        return None if login is None else login.account

    def key(self) -> str:
        """Names the account, so saved alerts outlive a renewal."""
        login = self._store.load()
        return "" if login is None else f"account:{login.account_id}"

    def rejected(self, token: str) -> None:
        """GitHub answered 401: do not use this token again."""
        self._rejected = token

    async def token(self) -> str:
        login = self._login()
        if not self._is_good(login):
            login = await self._renewed()
        return login.access_token

    async def aclose(self) -> None:
        """Let a running renewal finish: its answer comes only once."""
        if self._renewal is not None:
            await asyncio.wait({self._renewal})

    def _login(self) -> Login:
        login = self._store.load()
        if login is None:
            raise SetupNeeded(Setup.SIGN_IN)
        self._on_secret(login.access_token)
        self._on_secret(login.refresh_token)
        if login.refresh_token == self._refused_key:
            raise SetupNeeded(Setup.ENDED)
        return login

    def _is_good(self, login: Login) -> bool:
        return (
            login.access_token != self._rejected
            and login.expires_at - self._clock() >= RENEW_BEFORE
        )

    async def _renewed(self) -> Login:
        """Join the running renewal or start one. Cancelling a caller leaves it be."""
        if self._renewal is None or self._renewal.done():
            self._renewal = asyncio.create_task(self._renew())
            # Mark the error retrieved even if every waiter was cancelled.
            self._renewal.add_done_callback(lambda t: t.cancelled() or t.exception())
        return await asyncio.shield(self._renewal)

    async def _renew(self) -> Login:
        old = self._login()
        try:
            keys = await self._github.renew(old.refresh_token)
        except LoginRefused as refused:
            if refused.code != BAD_RENEWAL:
                log.warning("%s", refused)
                raise FetchError(RepoStatus.ERROR, _MSG_NOT_RENEWED) from None
            return await self._after_refusal(old)
        if self._store.load() != old:
            # Signed out or in again meanwhile: that counts, not these keys.
            return self._login()
        expires_at = self._clock() + timedelta(seconds=keys.expires_in)
        new = Login(
            old.account_id,
            old.account,
            keys.access_token,
            expires_at,
            keys.refresh_token,
        )
        self._store.save(new)
        log.info("Sign-in renewed")
        return new

    async def _after_refusal(self, old: Login) -> Login:
        """Another process may have used the key first and be saving the new one."""
        self._refused_key = old.refresh_token
        await asyncio.sleep(self._retry_wait)
        try:
            return self._login()
        except SetupNeeded:
            log.warning("GitHub refused to renew the sign-in")
            raise
