"""Signing in: get a code, wait for the user to confirm it on GitHub, save the keys."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from dependaboard.github import FetchError
from dependaboard.github_login import (
    DENIED,
    EXPIRED,
    PENDING,
    SLOW_DOWN,
    DeviceCode,
    Keys,
    LoginRefused,
)
from dependaboard.store import Login, LoginStore

_SLOW_DOWN_SECONDS = 5  # GitHub asks for this much more between two tries
log = logging.getLogger(__name__)


class LoginState(StrEnum):
    IDLE = "idle"
    WAITING = "waiting"
    EXPIRED = "expired"
    DENIED = "denied"
    FAILED = "failed"
    SIGNED_OUT = "signed_out"


class DeviceLogin(Protocol):
    async def request_code(self) -> DeviceCode: ...

    async def poll(self, device_code: str) -> Keys: ...


class LoginFlow:
    """At most one sign-in at a time; it goes on while no page is open."""

    def __init__(
        self,
        github: DeviceLogin,
        store: LoginStore,
        fetch_account: Callable[[str], Awaitable[tuple[int, str]]],
        clock: Callable[[], datetime],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._github = github
        self._store = store
        self._fetch_account = fetch_account
        self._clock = clock
        self._sleep = sleep
        self._task: asyncio.Task[None] | None = None
        self._answered = asyncio.Event()
        self.state = LoginState.IDLE
        self.user_code = ""

    @property
    def path(self) -> Path | None:
        return self._store.path

    async def start(self) -> None:
        """Return once there is a code to show, or none could be had."""
        if self._task is None or self._task.done():
            self._answered = asyncio.Event()
            self._task = asyncio.create_task(self._run(self._answered))
        await self._answered.wait()

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._answered.set()  # a task cancelled before it ran cannot do this
        self._task = None
        self.state, self.user_code = LoginState.IDLE, ""

    def sign_out(self) -> bool:
        """Whether no sign-in is left on this computer."""
        self.cancel()
        if not self._store.delete():
            return False
        self.state = LoginState.SIGNED_OUT
        log.info("Signed out")
        return True

    async def aclose(self) -> None:
        """End a running wait (app shutdown)."""
        task = self._task
        self.cancel()
        if task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _run(self, answered: asyncio.Event) -> None:
        try:
            state = await self._sign_in(answered)
        except (FetchError, LoginRefused) as err:
            log.warning("Sign-in failed: %s", err)
            state = LoginState.FAILED
        except Exception:
            log.exception("Sign-in crashed")
            state = LoginState.FAILED
        finally:
            answered.set()
        self.state, self.user_code = state, ""

    async def _sign_in(self, answered: asyncio.Event) -> LoginState:
        code = await self._github.request_code()
        deadline = self._clock() + timedelta(seconds=code.expires_in)
        self.state, self.user_code = LoginState.WAITING, code.user_code
        answered.set()
        wait = code.interval
        while self._clock() < deadline:
            await self._sleep(wait)
            try:
                keys = await self._github.poll(code.device_code)
            except FetchError:
                continue  # the network may come back before the code ends
            except LoginRefused as refused:
                if refused.code == EXPIRED:
                    break
                if refused.code == DENIED:
                    return LoginState.DENIED
                if refused.code not in (PENDING, SLOW_DOWN):
                    raise
                wait += _SLOW_DOWN_SECONDS if refused.code == SLOW_DOWN else 0
                continue
            await self._save(keys)
            return LoginState.IDLE
        return LoginState.EXPIRED

    async def _save(self, keys: Keys) -> None:
        expires_at = self._clock() + timedelta(seconds=keys.expires_in)
        number, name = await self._fetch_account(keys.access_token)
        self._store.save(
            Login(number, name, keys.access_token, expires_at, keys.refresh_token)
        )
        log.info("Signed in")
