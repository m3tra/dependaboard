"""Cache expiry (5 minutes) and the refresh limit (one per minute)."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dependaboard.cache import (
    MIN_REFRESH_INTERVAL,
    SNAPSHOT_TTL,
    RefreshLimited,
    SnapshotCache,
)
from dependaboard.github import FetchError, Setup, SetupNeeded
from dependaboard.models import RepoStatus, Snapshot
from dependaboard.store import SnapshotStore

START = datetime(2026, 12, 1, tzinfo=UTC)
OLD = Snapshot((), START)
NEW = Snapshot((), START + timedelta(hours=1))
BOOM = FetchError(RepoStatus.ERROR, "boom")


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class Script:
    """Fetcher that plays back outcomes in order; the last one repeats."""

    def __init__(self, *outcomes: Snapshot | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def __call__(self) -> Snapshot:
        outcome = self.outcomes[min(self.calls, len(self.outcomes) - 1)]
        self.calls += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def clock() -> Clock:
    return Clock()


def test_periods_are_five_minutes_and_one_minute() -> None:
    assert timedelta(minutes=5) == SNAPSHOT_TTL
    assert timedelta(minutes=1) == MIN_REFRESH_INTERVAL


async def test_get_serves_cache_until_the_ttl_then_fetches(clock: Clock) -> None:
    fetch = Script(OLD, NEW)
    cache = SnapshotCache(fetch, clock=clock)
    assert await cache.get() is OLD
    clock.advance(SNAPSHOT_TTL - timedelta(seconds=1))
    assert await cache.get() is OLD
    assert fetch.calls == 1
    clock.advance(timedelta(seconds=1))
    assert await cache.get() is NEW
    assert fetch.calls == 2


async def test_clock_moved_back_counts_as_expired(clock: Clock) -> None:
    cache = SnapshotCache(Script(OLD, NEW), clock=clock)
    await cache.get()
    clock.advance(-timedelta(hours=1))
    assert await cache.get() is NEW


async def test_refresh_is_limited_to_once_a_minute(clock: Clock) -> None:
    fetch = Script(OLD, NEW)
    cache = SnapshotCache(fetch, clock=clock)
    await cache.refresh()
    clock.advance(timedelta(seconds=20))
    with pytest.raises(RefreshLimited) as limited:
        await cache.refresh()
    assert limited.value.retry_after == 40
    with pytest.raises(RefreshLimited):
        cache.start_refresh()
    assert (fetch.calls, cache.state) == (1, "done")
    clock.advance(timedelta(seconds=40))
    assert await cache.refresh() is NEW


async def test_joining_a_running_refresh_is_not_limited(clock: Clock) -> None:
    gate = asyncio.Event()

    async def slow() -> Snapshot:
        await gate.wait()
        return OLD

    cache = SnapshotCache(slow, clock=clock)
    first = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    second = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    gate.set()
    assert await asyncio.gather(first, second) == [OLD, OLD]


async def test_limit_counts_from_the_end_of_a_slow_fetch(clock: Clock) -> None:
    async def slow() -> Snapshot:
        clock.advance(timedelta(minutes=2))
        return OLD

    cache = SnapshotCache(slow, clock=clock)
    await cache.refresh()
    assert cache.retry_after() == 60


async def test_failed_load_without_data_can_be_retried_at_once(clock: Clock) -> None:
    cache = SnapshotCache(Script(BOOM, OLD), clock=clock)
    with pytest.raises(FetchError):
        await cache.refresh()
    assert await cache.refresh() is OLD


async def test_expired_data_survives_a_failed_refresh(clock: Clock) -> None:
    fetch = Script(OLD, BOOM, NEW)
    cache = SnapshotCache(fetch, clock=clock)
    await cache.get()
    clock.advance(SNAPSHOT_TTL)
    assert await cache.get() is OLD
    assert (cache.state, cache.message, cache.is_stale()) == ("error", "boom", True)
    # No retry storm: the next attempt waits for the one-minute limit.
    assert await cache.get() is OLD
    assert fetch.calls == 2
    clock.advance(MIN_REFRESH_INTERVAL)
    assert await cache.get() is NEW
    assert cache.is_stale() is False


async def test_expired_page_load_gets_old_data_and_fetches_behind_it(
    clock: Clock,
) -> None:
    cache = SnapshotCache(Script(OLD, NEW), clock=clock)
    await cache.get()
    clock.advance(SNAPSHOT_TTL)
    assert await cache.get_within(1.0) is OLD
    assert cache.state == "running"
    for _ in range(5):
        await asyncio.sleep(0)
    assert cache.state == "done"
    assert await cache.get_within(1.0) is NEW


async def test_cancelled_background_refresh_does_not_restart_at_once(
    clock: Clock,
) -> None:
    async def hang() -> Snapshot:
        clock.advance(timedelta(minutes=2))
        await asyncio.Event().wait()
        return NEW

    fetches = [Script(OLD), hang]

    async def fetch() -> Snapshot:
        return await fetches.pop(0)()

    cache = SnapshotCache(fetch, clock=clock)
    await cache.get()
    clock.advance(SNAPSHOT_TTL)
    await cache.get_within(1.0)
    await asyncio.sleep(0)
    assert cache.cancel() is True
    assert await cache.get_within(1.0) is OLD
    assert cache.state == "cancelled"


def files_in(folder: Path) -> list[Path]:
    return list(folder.iterdir())


class Owner:
    """Whose sign-in is saved; "" when nobody is signed in."""

    def __init__(self, name: str = "account:7") -> None:
        self.name = name

    def __call__(self) -> str:
        return self.name


def store_at(path: Path, owner: Owner) -> SnapshotStore:
    return SnapshotStore(path / "snapshot.json", owner)


@pytest.mark.parametrize("setup", list(Setup))
async def test_setup_needed_drops_the_old_alerts(
    clock: Clock, tmp_path: Path, setup: Setup
) -> None:
    owner = Owner()
    store = store_at(tmp_path, owner)
    fetch = Script(OLD, SetupNeeded(setup))
    cache = SnapshotCache(fetch, clock=clock, store=store, owner=owner)
    await cache.get()
    clock.advance(SNAPSHOT_TTL)
    for _ in range(2):  # the saved file must not bring them back either
        with pytest.raises(SetupNeeded):
            await cache.get()
        assert cache.snapshot is None
    assert store.load() is None


async def test_end_of_a_sign_in_found_in_the_background_is_shown_once(
    clock: Clock,
) -> None:
    owner = Owner()
    outcomes = Script(OLD, SetupNeeded(Setup.ENDED))

    async def fetch() -> Snapshot:
        if outcomes.calls:
            owner.name = ""  # what ending a sign-in does
        return await outcomes()

    cache = SnapshotCache(fetch, clock=clock, owner=owner)
    await cache.get()
    clock.advance(SNAPSHOT_TTL)
    assert await cache.get_within(1.0) is OLD
    for _ in range(5):
        await asyncio.sleep(0)
    assert cache.snapshot is None
    failure = cache.take_failure()
    assert isinstance(failure, SetupNeeded)
    assert failure.setup is Setup.ENDED


async def test_missing_sign_in_is_not_logged_as_a_failure(
    clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    cache = SnapshotCache(Script(SetupNeeded(Setup.SIGN_IN), BOOM), clock=clock)
    with caplog.at_level(logging.INFO, logger="dependaboard"):
        with pytest.raises(SetupNeeded):
            await cache.get()
        assert [(r.levelname, r.message) for r in caplog.records] == [
            ("INFO", "No alerts loaded: Not signed in")
        ]
        caplog.clear()
        with pytest.raises(FetchError):
            await cache.get()
        assert [(r.levelname, r.message) for r in caplog.records] == [
            ("WARNING", "Refresh failed: error")
        ]


async def test_clear_forgets_the_data_and_the_limit(clock: Clock) -> None:
    cache = SnapshotCache(Script(OLD, NEW), clock=clock)
    await cache.get()
    cache.clear()
    assert cache.snapshot is None
    assert cache.state == "idle"
    assert await cache.refresh() is NEW


async def test_clear_during_a_fetch_saves_nothing(clock: Clock, tmp_path: Path) -> None:
    gate = asyncio.Event()

    async def slow() -> Snapshot:
        await gate.wait()
        return OLD

    owner = Owner()
    store = store_at(tmp_path, owner)
    cache = SnapshotCache(slow, clock=clock, store=store, owner=owner)
    cache.start_refresh()
    await asyncio.sleep(0)
    assert cache.forget() is True
    gate.set()
    for _ in range(5):
        await asyncio.sleep(0)
    assert cache.snapshot is None
    assert files_in(tmp_path) == []


async def test_forget_also_deletes_the_saved_alerts(
    clock: Clock, tmp_path: Path
) -> None:
    owner = Owner()
    store = store_at(tmp_path, owner)
    cache = SnapshotCache(Script(OLD), clock=clock, store=store, owner=owner)
    await cache.get()
    assert cache.forget() is True
    assert store.load() is None


async def test_other_account_in_another_process_drops_the_old_alerts(
    clock: Clock,
) -> None:
    owner = Owner()
    cache = SnapshotCache(Script(OLD, NEW), clock=clock, owner=owner)
    await cache.get()
    owner.name = "account:8"
    assert cache.snapshot is None
    assert await cache.get() is NEW


async def test_alerts_fetched_for_the_previous_account_are_not_kept(
    clock: Clock, tmp_path: Path
) -> None:
    owner = Owner()
    outcomes = Script(OLD, NEW)

    async def fetch() -> Snapshot:
        snapshot = await outcomes()
        owner.name = "account:8"  # signed in as someone else meanwhile
        return snapshot

    store = store_at(tmp_path, owner)
    cache = SnapshotCache(fetch, clock=clock, store=store, owner=owner)
    assert await cache.refresh() is NEW
    assert store.load() == NEW
