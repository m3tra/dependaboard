"""Pure logic for what changed since the user last marked the alerts as seen."""

from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import AwareDatetime

from dependaboard.models import Alert, RepoResult, RepoStatus, Snapshot


@dataclass(frozen=True)
class Seen:
    """The open alert numbers per repo when the user last marked them as seen."""

    at: AwareDatetime
    alerts: dict[str, frozenset[int]]


def _open_numbers(results: Iterable[RepoResult]) -> dict[str, frozenset[int]]:
    """Only repos that loaded: for the others the open alerts are not known."""
    return {
        r.repo: frozenset(a.number for a in r.alerts)
        for r in results
        if r.status is RepoStatus.OK
    }


def mark_seen(snapshot: Snapshot, previous: Seen | None) -> Seen:
    """Mark all open alerts; repos that did not load keep their earlier mark."""
    kept = {} if previous is None else previous.alerts
    return Seen(snapshot.fetched_at, kept | _open_numbers(snapshot.results))


def _is_new(alert: Alert, seen: Seen) -> bool:
    known = seen.alerts.get(alert.repo)
    # A repo never seen (it failed to load, or was left out) may hold old alerts.
    return alert.created_at > seen.at if known is None else alert.number not in known


def new_alerts(alerts: Iterable[Alert], seen: Seen) -> list[Alert]:
    return [a for a in alerts if _is_new(a, seen)]


def gone_count(results: Iterable[RepoResult], seen: Seen) -> int:
    """Seen alerts no longer open, in repos that loaded."""
    return sum(
        len(seen.alerts.get(repo, frozenset()) - numbers)
        for repo, numbers in _open_numbers(results).items()
    )
