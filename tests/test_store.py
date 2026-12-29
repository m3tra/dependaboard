"""Snapshot saved on disk, so a restart does not fetch again."""

import hashlib
import logging
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dependaboard.cache import SNAPSHOT_TTL, RefreshLimited, SnapshotCache
from dependaboard.github import FetchError
from dependaboard.models import (
    Alert,
    ClosedAlert,
    FixFailure,
    FixStatus,
    RateLimit,
    RateLimitSource,
    RepoResult,
    RepoStatus,
    Severity,
    Snapshot,
)
from dependaboard.store import SnapshotStore, make_store, store_key

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
URL = "https://github.com/me/app/security/dependabot/1"


def full_snapshot(
    url: str = URL, at: datetime = NOW, pr_url: str | None = None
) -> Snapshot:
    alert = Alert(
        repo="me/app",
        number=1,
        package="requests",
        ecosystem="pip",
        severity=Severity.HIGH,
        summary="Bad thing",
        ghsa_id="GHSA-xxxx-yyyy-zzzz",
        manifest_path="requirements.txt",
        created_at=NOW - timedelta(days=3),
        patched_version=None,
        html_url=url,
        epss=0.35,
        fix_status=FixStatus.FAILED,
        fix_failure=FixFailure("No fix"),
        pr_url=pr_url,
        installed="2.31.0",
    )
    closed = ClosedAlert("me/app", Severity.LOW, "npm", NOW - timedelta(days=9), NOW)
    return Snapshot(
        (
            RepoResult("me/app", RepoStatus.OK, (alert,), "", (closed,)),
            RepoResult("me/bad", RepoStatus.ERROR, (), "boom"),
        ),
        at,
        (RateLimit(RateLimitSource.CLOSED, NOW),),
    )


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "new" / "snapshot.json"


class Fetch:
    def __init__(self, outcome: Snapshot | Exception) -> None:
        self.outcome = outcome
        self.calls = 0

    async def __call__(self) -> Snapshot:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_round_trip_keeps_everything(path: Path) -> None:
    SnapshotStore(path, "key").save(full_snapshot())
    assert SnapshotStore(path, "key").load() == full_snapshot()
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # no temp files


def test_other_key_is_not_loaded(path: Path) -> None:
    SnapshotStore(path, "key").save(full_snapshot())
    assert SnapshotStore(path, "other").load() is None


def test_key_depends_on_token_and_flags_and_hides_the_token() -> None:
    keys = {
        store_key("tok_secret", False, False),
        store_key("tok_secret", True, False),
        store_key("tok_secret", False, True),
        store_key("tok_other", False, False),
    }
    assert len(keys) == 4
    assert not any("tok" in key for key in keys)


def test_snapshot_from_the_previous_format_is_ignored(path: Path) -> None:
    """Format 5 did not record installed versions."""
    old_key = hashlib.sha256(b"5:False:False:tok").hexdigest()
    SnapshotStore(path, old_key).save(full_snapshot())
    assert SnapshotStore(path, store_key("tok", False, False)).load() is None


def test_missing_file_is_silent(path: Path, caplog) -> None:
    assert SnapshotStore(path, "key").load() is None
    assert caplog.records == []


@pytest.mark.parametrize(
    "content", [b"", b"{", b"[]", b'{"key": "key"}', b"\xff\xfe", b"null"]
)
def test_damaged_file_is_ignored_with_a_warning(
    path: Path, caplog, content: bytes
) -> None:
    path.parent.mkdir()
    path.write_bytes(content)
    with caplog.at_level(logging.WARNING):
        assert SnapshotStore(path, "key").load() is None
    assert str(path) in caplog.text


def test_saved_link_to_another_site_is_rejected(path: Path) -> None:
    SnapshotStore(path, "key").save(full_snapshot(url="https://evil.example/x"))
    assert SnapshotStore(path, "key").load() is None


def test_saved_pr_link_to_another_site_is_rejected(path: Path) -> None:
    SnapshotStore(path, "key").save(full_snapshot(pr_url="https://evil.example/pull/1"))
    assert SnapshotStore(path, "key").load() is None


def test_unwritable_location_only_warns(tmp_path: Path, caplog) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        SnapshotStore(blocker / "snapshot.json", "key").save(full_snapshot())
    assert "Could not save" in caplog.text


def test_failed_replace_leaves_no_temp_file(path: Path, caplog) -> None:
    path.mkdir(parents=True)  # a folder where the file should go
    with caplog.at_level(logging.WARNING):
        SnapshotStore(path, "key").save(full_snapshot())
    assert "Could not save" in caplog.text
    assert list(path.parent.iterdir()) == [path]


def test_make_store_uses_the_home_cache_folder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    store = make_store("tok_secret", False, False)
    assert store is not None
    store.save(full_snapshot())
    saved = tmp_path / ".cache" / "dependaboard" / "snapshot.json"
    assert "tok_secret" not in saved.read_text(encoding="utf-8")


def test_make_store_without_a_home_directory(monkeypatch) -> None:
    def no_home() -> Path:
        raise RuntimeError

    monkeypatch.setattr(Path, "home", no_home)
    assert make_store("tok", False, False) is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_file_is_private_to_the_user(path: Path) -> None:
    SnapshotStore(path, "key").save(full_snapshot())
    assert path.stat().st_mode & 0o077 == 0


def _cache(path: Path, fetch: Fetch, now: datetime) -> SnapshotCache:
    return SnapshotCache(fetch, clock=lambda: now, store=SnapshotStore(path, "key"))


async def test_restart_within_the_ttl_does_not_fetch(path: Path) -> None:
    first, second = Fetch(full_snapshot()), Fetch(full_snapshot())
    await _cache(path, first, NOW).get()
    restarted = _cache(path, second, NOW + SNAPSHOT_TTL - timedelta(seconds=1))
    assert await restarted.get_within(1.0) == full_snapshot()
    assert await restarted.get() == full_snapshot()
    assert (first.calls, second.calls) == (1, 0)


async def test_restart_after_the_ttl_shows_old_data_and_fetches(path: Path) -> None:
    newer = full_snapshot(at=NOW + SNAPSHOT_TTL)
    await _cache(path, Fetch(full_snapshot()), NOW).get()
    restarted = _cache(path, Fetch(newer), NOW + SNAPSHOT_TTL)
    assert await restarted.get_within(1.0) == full_snapshot()
    assert restarted.state == "running"
    assert await restarted.refresh() == newer
    assert SnapshotStore(path, "key").load() == newer


async def test_refresh_limit_survives_a_restart(path: Path) -> None:
    await _cache(path, Fetch(full_snapshot()), NOW).get()
    restarted = _cache(path, Fetch(full_snapshot()), NOW + timedelta(seconds=20))
    with pytest.raises(RefreshLimited) as limited:
        await restarted.refresh()
    assert limited.value.retry_after == 40


async def test_expired_process_picks_up_data_another_one_saved(path: Path) -> None:
    later = NOW + SNAPSHOT_TTL
    now = [NOW]
    fetch = Fetch(full_snapshot())
    store = SnapshotStore(path, "key")
    cache = SnapshotCache(fetch, clock=lambda: now[0], store=store)
    await cache.get()
    store.save(full_snapshot(at=later))
    now[0] = later
    assert await cache.get() == full_snapshot(at=later)
    assert fetch.calls == 1


async def test_failed_fetch_does_not_touch_the_saved_data(path: Path) -> None:
    await _cache(path, Fetch(full_snapshot()), NOW).get()
    store = SnapshotStore(path, "key")
    before = store.load()
    assert before is not None
    failing = Fetch(FetchError(RepoStatus.ERROR, "boom"))
    assert await _cache(path, failing, NOW + SNAPSHOT_TTL).get() == full_snapshot()
    assert failing.calls == 1
    assert store.load() == before


def test_unreadable_pull_request_survives_a_restart(path: Path) -> None:
    """Losing the flag would turn "Unknown" into "No PR"."""
    snapshot = full_snapshot()
    result = snapshot.results[0]
    denied = replace(result.alerts[0], pr_denied=True)
    saved = replace(snapshot, results=(replace(result, alerts=(denied,)),))
    SnapshotStore(path, "key").save(saved)
    loaded = SnapshotStore(path, "key").load()
    assert loaded is not None
    assert loaded.alerts[0].pr_denied is True
