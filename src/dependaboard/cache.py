"""Snapshot cache shared by the web app and the MCP server."""

import asyncio
import contextlib
import logging
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dependaboard.github import Fetcher, FetchError, Progress, SetupNeeded
from dependaboard.models import RepoStatus, Snapshot
from dependaboard.store import SnapshotStore

SNAPSHOT_TTL = timedelta(minutes=5)
MIN_REFRESH_INTERVAL = timedelta(minutes=1)
GENERIC_ERROR = "Something went wrong. Check the server logs."
_TRACEBACK_LOGGED = "_dependaboard_traceback_logged"
log = logging.getLogger("dependaboard")


def mark_traceback_logged(exc: BaseException) -> None:
    setattr(exc, _TRACEBACK_LOGGED, True)


def traceback_logged(exc: BaseException) -> bool:
    return getattr(exc, _TRACEBACK_LOGGED, False) is True


class RefreshCancelled(Exception):
    """The shared fetch was cancelled by the user while a caller waited on it."""


class RefreshLimited(Exception):
    """A refresh was asked for too soon after the previous one."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Refresh limited; retry after {retry_after}s")
        self.retry_after = retry_after


class SnapshotCache:
    """Holds the latest snapshot; concurrent refreshes collapse into one fetch.

    Data older than `SNAPSHOT_TTL` is fetched again on the next read. Once there is
    data to serve, fetches start at most once per `MIN_REFRESH_INTERVAL`, counted
    from the end of the last attempt, whatever its outcome. With no data yet a
    failed load may be retried at once.

    With a `store`, data saved by an earlier run or another process is used before
    fetching, under the same two rules.

    `owner` names the account signed in now. Its alerts are never shown to, or saved
    for, another one, even if the change happened in another process.
    """

    def __init__(
        self,
        fetcher: Fetcher,
        progress: Progress | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        store: SnapshotStore | None = None,
        owner: Callable[[], str] = lambda: "",
    ) -> None:
        self._store = store
        self._owner = owner
        self._loaded_for = ""  # whose data and running fetch these are
        self._fetcher = fetcher
        self._clock = clock
        self._loaded_at: datetime | None = None
        self._last_attempt: datetime | None = None
        self._snapshot: Snapshot | None = None
        self._inflight: asyncio.Task[Snapshot] | None = None
        # Outcome of a fetch nobody was waiting on (loading page, background
        # refresh); shown once on the next page load, then forgotten.
        self._failure: Exception | None = None
        self.progress = progress if progress is not None else Progress()
        self.state = "idle"
        self.message = ""

    @property
    def snapshot(self) -> Snapshot | None:
        self._check_owner()
        return self._snapshot

    def _check_owner(self) -> None:
        owner = self._owner()
        if owner != self._loaded_for:
            self.clear()
            self._loaded_for = owner

    def clear(self) -> None:
        """Back to the start: no data, no running fetch, no refresh limit."""
        if self._inflight is not None:
            self._inflight.cancel()
        self._inflight = self._snapshot = self._failure = None
        self._loaded_at = self._last_attempt = None
        self.state, self.message = "idle", ""

    @property
    def path(self) -> Path | None:
        return None if self._store is None else self._store.path

    def forget(self) -> bool:
        """Clear, and delete the saved data; whether none is left on disk."""
        self.clear()
        return self._store is None or self._store.delete()

    def _remaining(self, since: datetime | None, period: timedelta) -> timedelta:
        """Time left of `period`; zero if it is over or the clock moved back."""
        if since is None:
            return timedelta(0)
        elapsed = self._clock() - since
        return period - elapsed if timedelta(0) <= elapsed < period else timedelta(0)

    def _adopt_saved(self) -> None:
        """Take the saved snapshot if it is newer than the one in memory."""
        saved = self._store.load() if self._store is not None else None
        if saved is None:
            return
        if self._snapshot is None or saved.fetched_at > self._snapshot.fetched_at:
            self._snapshot = saved
            self._loaded_at = self._last_attempt = saved.fetched_at

    def is_stale(self) -> bool:
        return not self._remaining(self._loaded_at, SNAPSHOT_TTL)

    def retry_after(self) -> int:
        """Whole seconds until a new fetch may start; 0 when one may start now."""
        if self._snapshot is None:
            return 0
        left = self._remaining(self._last_attempt, MIN_REFRESH_INTERVAL)
        return math.ceil(left.total_seconds())

    def _must_refetch(self) -> bool:
        self._check_owner()
        if self.is_stale() and self.retry_after() == 0:
            self._adopt_saved()
        return self.is_stale() and self.retry_after() == 0

    async def get(self) -> Snapshot:
        """Current data, fetched again first if it expired.

        If that fetch fails the old snapshot is returned; `state` and `message`
        tell what went wrong. Raises only when there is no data at all.
        """
        must_refetch = self._must_refetch()
        old = self._snapshot
        if old is not None and not must_refetch:
            return old
        try:
            return await self.refresh()
        except SetupNeeded:
            raise  # signed out, or no repositories: the old data must go
        except Exception:
            if old is None:
                raise
            log.warning("Serving expired data: the refresh did not complete")
            return old

    async def get_within(self, seconds: float) -> Snapshot | None:
        """Snapshot if it is ready (or arrives within `seconds`), else None.

        Giving up waiting does not stop the fetch; it keeps running in the background.
        An expired snapshot is returned at once while a background fetch replaces it.
        """
        must_refetch = self._must_refetch()
        if self._snapshot is not None:
            if must_refetch:
                self.start_refresh()
            return self._snapshot
        try:
            return await asyncio.wait_for(self.refresh(), seconds)
        except TimeoutError:
            return None

    def show_later(self, failure: Exception) -> None:
        """Keep an outcome for the next page load."""
        self._failure = failure

    def take_failure(self) -> Exception | None:
        """Return and forget the stored outcome of an unwatched failed fetch."""
        failure, self._failure = self._failure, None
        return failure

    async def _fetch_for_owner(self) -> Snapshot:
        while True:
            self._loaded_for = owner = self._owner()
            snapshot = await self._fetcher()
            if self._owner() == owner:
                return snapshot
            log.info("The account changed during the fetch; fetching again")

    async def _fetch(self) -> Snapshot:
        """The one real fetch; every caller path goes through here."""
        try:
            self._snapshot = await self._fetch_for_owner()
            self._loaded_at = self._clock()
            if self._store is not None:
                self._store.save(self._snapshot)
        except FetchError as err:
            self.state, self.message = "error", err.message
            self._failure = err
            if isinstance(err, SetupNeeded):
                log.info("No alerts loaded: %s", err.message)
                self._snapshot = self._loaded_at = None
                self._loaded_for = self._owner()  # may have changed with it
                if self._store is not None:
                    self._store.delete()
            else:
                log.warning("Refresh failed: %s", err.status.value)
            raise
        except asyncio.CancelledError:
            # A newer fetch may already own the state; only the current one reports.
            if asyncio.current_task() is self._inflight:
                self.state, self.message = "cancelled", ""
            raise
        except Exception as exc:
            log.exception("Refresh crashed")
            mark_traceback_logged(exc)  # the 500 handler must not log it again
            self.state, self.message = "error", GENERIC_ERROR
            self._failure = FetchError(RepoStatus.ERROR, GENERIC_ERROR)
            raise
        finally:
            self._last_attempt = self._clock()
        self.state = "done"
        return self._snapshot

    def _ensure_fetch(self) -> asyncio.Task[Snapshot]:
        """Return the running fetch, or start one if the limit allows it."""
        self._check_owner()
        task = self._inflight
        if task is None or task.done():
            if self._snapshot is None:
                self._adopt_saved()
            wait = self.retry_after()
            if wait:
                raise RefreshLimited(wait)
            self._last_attempt = self._clock()
            self.state, self.message = "running", ""
            self._failure = None
            self.progress.reset(0)
            task = asyncio.create_task(self._fetch())
            # Mark the error retrieved even if every waiter was cancelled.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._inflight = task
        return task

    async def refresh(self) -> Snapshot:
        """Fetch once; callers that arrive mid-fetch share its result or error.

        Raises RefreshLimited when called too soon after the last attempt.
        """
        task = self._ensure_fetch()
        try:
            # shield: cancelling one waiter must not cancel the shared fetch.
            return await asyncio.shield(task)
        except Exception:
            self._failure = None  # delivered to this caller; nothing to show later
            raise
        except asyncio.CancelledError:
            # Fetch cancelled under a live waiter: report it. A cancelled waiter
            # (its own task is being cancelled) must keep propagating.
            current = asyncio.current_task()
            if task.cancelled() and not (current and current.cancelling()):
                self._failure = None
                raise RefreshCancelled from None
            raise

    def start_refresh(self) -> None:
        """Start a fetch in the background; a running one is not restarted.

        Raises RefreshLimited like `refresh` does.
        """
        self._ensure_fetch()

    def cancel(self) -> bool:
        """Cancel the running fetch, if any; the previous snapshot is kept."""
        task = self._inflight
        if task is None or task.done():
            return False
        self.state, self.message = "cancelled", ""
        self._failure = RefreshCancelled()
        self._last_attempt = self._clock()
        task.cancel()
        # Detach now so a refresh started right away gets a fresh fetch instead of
        # joining this dying one.
        self._inflight = None
        return True

    async def aclose(self) -> None:
        """Cancel a running fetch (app shutdown)."""
        task = self._inflight
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def status(self) -> dict[str, object]:
        return {
            "state": self.state,
            "done": self.progress.done,
            "total": self.progress.total,
            "message": self.message,
        }
