"""Pure view logic: allow-listed query params, filtering, sorting, counts."""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from dependaboard.models import Alert, Severity

_DIR_ASC = "asc"
_DIR_DESC = "desc"


class SortKey(StrEnum):
    SEVERITY = "severity"
    REPO = "repo"
    PACKAGE = "package"
    ECOSYSTEM = "ecosystem"
    AGE = "age"


@dataclass(frozen=True)
class ViewParams:
    severity: Severity | None = None
    repo: str | None = None
    ecosystem: str | None = None
    sort: SortKey = SortKey.SEVERITY
    desc: bool = True


_SORT_KEYS: dict[SortKey, Callable[[Alert], float | str]] = {
    SortKey.SEVERITY: lambda a: a.severity.rank,
    SortKey.REPO: lambda a: a.repo.casefold(),
    SortKey.PACKAGE: lambda a: a.package.casefold(),
    SortKey.ECOSYSTEM: lambda a: a.ecosystem.casefold(),
    SortKey.AGE: lambda a: -a.created_at.timestamp(),
}


def _allowed_enum[E: StrEnum](enum_cls: type[E], value: object) -> E | None:
    """Map a raw string to an enum member via explicit membership check."""
    if not isinstance(value, str):
        return None
    for member in enum_cls:
        if member.value == value:
            return member
    return None


def _allowed_member(value: object, known: Collection[str]) -> str | None:
    return value if isinstance(value, str) and value in known else None


def parse_view_params(
    query: Mapping[str, str],
    known_repos: Collection[str],
    known_ecosystems: Collection[str],
) -> ViewParams:
    """Build ViewParams; anything not allow-listed silently falls back to default."""
    direction = query.get("dir")
    sort = _allowed_enum(SortKey, query.get("sort"))
    return ViewParams(
        severity=_allowed_enum(Severity, query.get("severity")),
        repo=_allowed_member(query.get("repo"), known_repos),
        ecosystem=_allowed_member(query.get("ecosystem"), known_ecosystems),
        sort=SortKey.SEVERITY if sort is None else sort,
        desc=direction != _DIR_ASC,
    )


def filter_alerts(alerts: Iterable[Alert], params: ViewParams) -> list[Alert]:
    return [
        a
        for a in alerts
        if (params.severity is None or a.severity is params.severity)
        and (params.repo is None or a.repo == params.repo)
        and (params.ecosystem is None or a.ecosystem == params.ecosystem)
    ]


def sort_alerts(alerts: Iterable[Alert], key: SortKey, desc: bool) -> list[Alert]:
    """Deterministic sort: stable tie-break first, then the primary key."""
    ordered = sorted(alerts, key=lambda a: (a.created_at, a.repo.casefold(), a.number))
    return sorted(ordered, key=_SORT_KEYS[key], reverse=desc)


def severity_counts(alerts: Iterable[Alert]) -> dict[Severity, int]:
    counts = {sev: 0 for sev in sorted(Severity, key=lambda s: s.rank, reverse=True)}
    for alert in alerts:
        counts[alert.severity] += 1
    return counts


def age_days(alert: Alert, now: datetime) -> int:
    """Whole days since creation, never negative; `now` must be tz-aware."""
    return max(0, (now - alert.created_at).days)
