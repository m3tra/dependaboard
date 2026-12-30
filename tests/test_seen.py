"""What changed since the user last pressed "Mark as seen"."""

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dependaboard.models import Alert, RepoResult, RepoStatus, Severity, Snapshot
from dependaboard.seen import Seen, gone_count, mark_seen, new_alerts
from dependaboard.store import SeenStore, make_seen_store

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
LATER = NOW + timedelta(days=1)


def alert(repo: str, number: int, created: datetime = NOW) -> Alert:
    return Alert(
        repo=repo,
        number=number,
        package="requests",
        ecosystem="pip",
        severity=Severity.HIGH,
        summary="Bad thing",
        ghsa_id="GHSA-x",
        manifest_path="requirements.txt",
        created_at=created,
        patched_version=None,
        html_url=None,
    )


def ok(repo: str, *numbers: int, created: datetime = NOW) -> RepoResult:
    alerts = tuple(alert(repo, n, created) for n in numbers)
    return RepoResult(repo, RepoStatus.OK, alerts)


def failed(repo: str) -> RepoResult:
    return RepoResult(repo, RepoStatus.ERROR, (), "boom")


def snap(*results: RepoResult, at: datetime = NOW) -> Snapshot:
    return Snapshot(results, at)


def new_ids(snapshot: Snapshot, seen: Seen) -> set[tuple[str, int]]:
    return {(a.repo, a.number) for a in new_alerts(snapshot.alerts, seen)}


def test_new_and_gone_since_the_mark() -> None:
    seen = mark_seen(snap(ok("me/a", 1, 2, 3), ok("me/b", 1)), None)
    now = snap(ok("me/a", 3, 4), ok("me/b", 1, 2), at=LATER)
    assert new_ids(now, seen) == {("me/a", 4), ("me/b", 2)}
    assert gone_count(now.results, seen) == 2
    assert seen.at == NOW


def test_repo_that_fails_now_does_not_look_fixed() -> None:
    seen = mark_seen(snap(ok("me/a", 1, 2)), None)
    assert gone_count((failed("me/a"),), seen) == 0
    assert gone_count((), seen) == 0


def test_repo_that_failed_when_marking_keeps_its_earlier_mark() -> None:
    first = mark_seen(snap(ok("me/a", 1, 2)), None)
    second = mark_seen(snap(failed("me/a"), at=LATER), first)
    now = snap(ok("me/a", 2, 3))
    assert new_ids(now, second) == {("me/a", 3)}
    assert gone_count(now.results, second) == 1


def test_repo_never_seen_counts_only_alerts_created_after_the_mark() -> None:
    seen = mark_seen(snap(failed("me/a")), None)
    old = ok("me/a", 1, created=NOW - timedelta(days=9))
    recent = ok("me/b", 1, created=LATER)
    assert new_ids(snap(old, recent), seen) == {("me/b", 1)}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "new" / "seen.json"


def test_first_look_marks_everything_and_survives_a_restart(path: Path) -> None:
    first = snap(ok("me/a", 1))
    assert SeenStore(path).since(first) == mark_seen(first, None)
    later = snap(ok("me/a", 1, 2), at=LATER)
    seen = SeenStore(path).since(later)
    assert new_ids(later, seen) == {("me/a", 2)}


def test_mark_is_saved(path: Path) -> None:
    store = SeenStore(path)
    store.since(snap(ok("me/a", 1)))
    later = snap(ok("me/a", 1, 2), at=LATER)
    store.mark(later)
    assert new_ids(later, store.since(later)) == set()
    assert SeenStore(path).since(later) == store.since(later)


def test_mark_before_any_page_view_keeps_the_saved_marks(path: Path) -> None:
    SeenStore(path).since(snap(ok("me/a", 1), ok("me/b", 1)))
    store = SeenStore(path)
    store.mark(snap(ok("me/a", 1), failed("me/b"), at=LATER))
    assert set(store.since(snap()).alerts) == {"me/a", "me/b"}


@pytest.mark.parametrize(
    "content",
    [b"", b"[]", b"\xff", b'{"at": "2026-12-01T12:00:00", "alerts": {}}'],
    ids=["empty", "wrong-shape", "not-text", "no-timezone"],
)
def test_damaged_file_starts_over_with_a_warning(
    path: Path, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    path.parent.mkdir()
    path.write_bytes(content)
    snapshot = snap(ok("me/a", 1))
    with caplog.at_level(logging.WARNING):
        assert SeenStore(path).since(snapshot) == mark_seen(snapshot, None)
    assert str(path) in caplog.text


def test_unwritable_location_still_works_until_restart(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    store = SeenStore(blocker / "seen.json")
    with caplog.at_level(logging.WARNING):
        store.since(snap(ok("me/a", 1)))
    later = snap(ok("me/a", 1, 2))
    assert new_ids(later, store.since(later)) == {("me/a", 2)}
    assert "Could not save" in caplog.text


def test_make_seen_store_uses_the_home_cache_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    make_seen_store().since(snap(ok("me/a", 1)))
    assert (tmp_path / ".cache" / "dependaboard" / "seen.json").is_file()


def test_without_a_home_directory_it_works_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_home() -> Path:
        raise RuntimeError

    monkeypatch.setattr(Path, "home", no_home)
    store = make_seen_store()
    store.since(snap(ok("me/a", 1)))
    later = snap(ok("me/a", 2))
    assert new_ids(later, store.since(later)) == {("me/a", 2)}


def test_clear_forgets_the_mark_and_its_file(tmp_path: Path) -> None:
    path = tmp_path / "seen.json"
    store = SeenStore(path)
    first = store.mark(Snapshot((), datetime(2026, 12, 1, tzinfo=UTC)))
    later = Snapshot((), datetime(2026, 12, 2, tzinfo=UTC))
    assert store.since(later) == first
    assert store.clear() is True
    assert not path.exists()
    assert store.since(later) != first
    assert SeenStore(None).clear() is True
