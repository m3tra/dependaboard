"""Cache expiry (5 minutes) and the refresh limit (one per minute)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from dependaboard.cache import (
    MIN_REFRESH_INTERVAL,
    SNAPSHOT_TTL,
    RefreshLimited,
    SnapshotCache,
)
from dependaboard.github import FetchError
from dependaboard.models import RepoStatus, Snapshot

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
