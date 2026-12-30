"""Loads SBOMs in the background and keeps them for a day."""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dependaboard.github import FetchError
from dependaboard.sbom import RepoSbom
from dependaboard.sbom_fetch import SbomFetcher
from dependaboard.store import SbomStore

SBOM_TTL = timedelta(hours=24)
SBOM_RETRY = timedelta(hours=1)
MIN_PAUSE = timedelta(minutes=1)
log = logging.getLogger(__name__)


class SbomCache:
    """SBOMs by repo. Only missing, expired or failed ones are fetched."""

    def __init__(
        self,
        fetcher: SbomFetcher,
        store: SbomStore | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        owner: Callable[[], str] = lambda: "",
    ) -> None:
        self._owner = owner
        self._loaded_for = ""
        self._fetcher = fetcher
        self._store = store
        self._clock = clock
        self._sboms: dict[str, RepoSbom] | None = None
        self._task: asyncio.Task[None] | None = None
        self._ended_at: datetime | None = None

    @property
    def sboms(self) -> Mapping[str, RepoSbom]:
        self._check_owner()
        if self._sboms is None:
            saved = self._store.load() if self._store is not None else ()
            self._sboms = {s.repo: s for s in saved}
        return self._sboms

    def _check_owner(self) -> None:
        """Drop the SBOMs of an account that is no longer the one signed in."""
        owner = self._owner()
        if owner != self._loaded_for:
            self.clear()
            self._loaded_for = owner

    def clear(self) -> None:
        """Back to the start: no data, no running fetch, no pause."""
        if self._task is not None:
            self._task.cancel()
        self._task = self._sboms = self._ended_at = None

    @property
    def path(self) -> Path | None:
        return None if self._store is None else self._store.path

    def forget(self) -> bool:
        """Clear, and delete the saved data; whether none is left on disk."""
        self.clear()
        return self._store is None or self._store.delete()

    def _is_over(self, since: datetime, period: timedelta) -> bool:
        """Also true if the clock moved back."""
        return not timedelta(0) <= self._clock() - since < period

    def _is_due(self, repo: str) -> bool:
        sbom = self.sboms.get(repo)
        if sbom is None:
            return True
        return self._is_over(sbom.checked_at, SBOM_RETRY if sbom.problem else SBOM_TTL)

    def ensure(self, repos: Sequence[str]) -> None:
        """Start fetching what is due, unless a fetch runs or has just ended."""
        self._check_owner()
        if self._task is not None and not self._task.done():
            return
        if self._ended_at and not self._is_over(self._ended_at, MIN_PAUSE):
            return
        due = [repo for repo in repos if self._is_due(repo)]
        if due:
            self._task = asyncio.create_task(self._fetch(due))

    def _keep(self, result: RepoSbom) -> None:
        """A failure keeps the packages loaded earlier."""
        self._check_owner()
        if asyncio.current_task() is not self._task:
            return
        old = self.sboms.get(result.repo)
        if result.packages is None and old is not None:
            result = replace(result, packages=old.packages)
        self._sboms = {**self.sboms, result.repo: result}

    async def _fetch(self, repos: Sequence[str]) -> None:
        log.info("Loading SBOMs for %d repos", len(repos))
        try:
            await self._fetcher(repos, self._keep)
        except FetchError as err:
            log.warning("SBOMs not loaded: %s", err.message)
        except Exception:
            log.exception("Loading SBOMs crashed")
        finally:
            self._check_owner()
            if asyncio.current_task() is self._task:  # else cleared meanwhile
                self._ended_at = self._clock()
                if self._store is not None:
                    self._store.save(self.sboms.values())
        log.info("SBOMs loaded")

    async def aclose(self) -> None:
        """Cancel a running fetch (app shutdown)."""
        if self._task is None or self._task.done():
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
