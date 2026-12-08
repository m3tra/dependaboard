"""Pure view logic: allow-listed query params, filtering, sorting, counts."""

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlencode

from dependaboard.models import Alert, FixStatus, RepoResult, RepoStatus, Severity

_DIR_ASC = "asc"
_DIR_DESC = "desc"
_HIDDEN = "0"
_DEV_SCOPE = "development"
_TRANSITIVE = "transitive"
OTHER_LABEL = "Other"
BAR_CELLS = 20
_BAR_STATES = ("on", "off", "unknown")
_UNKNOWN_STATUSES = frozenset(
    {RepoStatus.FORBIDDEN, RepoStatus.ERROR, RepoStatus.RATE_LIMITED}
)
TOP_REPOS = 15
AGE_BUCKETS: tuple[tuple[str, int | None], ...] = (
    ("<7d", 7),
    ("7–30d", 30),  # noqa: RUF001
    ("30–90d", 90),  # noqa: RUF001
    (">90d", None),
)


class SortKey(StrEnum):
    SEVERITY = "severity"
    REPO = "repo"
    PACKAGE = "package"
    ECOSYSTEM = "ecosystem"
    AGE = "age"
    EPSS = "epss"


@dataclass(frozen=True)
class ViewParams:
    severity: Severity | None = None
    repo: str | None = None
    ecosystem: str | None = None
    sort: SortKey = SortKey.SEVERITY
    desc: bool = True
    show_dev: bool = True
    show_transitive: bool = True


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
        show_dev=query.get("dev") != _HIDDEN,
        show_transitive=query.get("transitive") != _HIDDEN,
    )


def to_query(params: ViewParams) -> str:
    """Root-relative href for params; default-valued fields are omitted."""
    pairs: list[tuple[str, str]] = []
    if params.severity is not None:
        pairs.append(("severity", params.severity.value))
    if params.repo is not None:
        pairs.append(("repo", params.repo))
    if params.ecosystem is not None:
        pairs.append(("ecosystem", params.ecosystem))
    if params.sort is not SortKey.SEVERITY:
        pairs.append(("sort", params.sort.value))
    if not params.desc:
        pairs.append(("dir", _DIR_ASC))
    if not params.show_dev:
        pairs.append(("dev", _HIDDEN))
    if not params.show_transitive:
        pairs.append(("transitive", _HIDDEN))
    return "/?" + urlencode(pairs) if pairs else "/"


def severity_href(params: ViewParams, severity: Severity | None) -> str:
    return to_query(replace(params, severity=severity))


_DESC_FIRST = frozenset({SortKey.SEVERITY, SortKey.AGE, SortKey.EPSS})


def sort_href(params: ViewParams, key: SortKey) -> str:
    """Re-clicking the active column flips direction; a new column uses its default."""
    if key == params.sort:
        return to_query(replace(params, desc=not params.desc))
    return to_query(replace(params, sort=key, desc=key in _DESC_FIRST))


@dataclass(frozen=True)
class Coverage:
    on: tuple[RepoResult, ...]
    off: tuple[RepoResult, ...]
    unknown: tuple[RepoResult, ...]

    @property
    def total(self) -> int:
        return len(self.on) + len(self.off) + len(self.unknown)


def coverage(results: Iterable[RepoResult]) -> Coverage:
    """Split repos into alerts on / off / unknown. Unknown is never counted as off."""
    results = list(results)
    on = sorted(
        (r for r in results if r.status is RepoStatus.OK),
        key=lambda r: (-len(r.alerts), r.repo),
    )
    off = sorted(
        (r for r in results if r.status is RepoStatus.ALERTS_DISABLED),
        key=lambda r: r.repo,
    )
    unknown = sorted(
        (r for r in results if r.status in _UNKNOWN_STATUSES), key=lambda r: r.repo
    )
    return Coverage(tuple(on), tuple(off), tuple(unknown))


def bar_cells(cov: Coverage, cells: int = BAR_CELLS) -> list[str]:
    """Allocate `cells` bar cells to on/off/unknown (largest remainder, min 1 each)."""
    if cells < len(_BAR_STATES):
        msg = f"cells must be at least {len(_BAR_STATES)}"
        raise ValueError(msg)
    if cov.total == 0:
        return []
    states = _BAR_STATES
    counts = [len(cov.on), len(cov.off), len(cov.unknown)]
    quotas = [c * cells / cov.total for c in counts]
    alloc = [int(q) for q in quotas]
    by_remainder = sorted(range(3), key=lambda i: quotas[i] - alloc[i], reverse=True)
    for i in by_remainder[: cells - sum(alloc)]:
        alloc[i] += 1
    for i in range(3):
        if counts[i] and alloc[i] == 0:
            alloc[alloc.index(max(alloc))] -= 1
            alloc[i] = 1
    return [state for state, n in zip(states, alloc, strict=True) for _ in range(n)]


def fix_unknown_repo_count(alerts: Iterable[Alert]) -> int:
    """Repos where fix status could not be fetched for at least one alert."""
    return len({a.repo for a in alerts if a.fix_status is FixStatus.UNKNOWN})


def affected_repo_count(alerts: Iterable[Alert]) -> int:
    return len({a.repo for a in alerts})


def filter_alerts(alerts: Iterable[Alert], params: ViewParams) -> list[Alert]:
    return [
        a
        for a in alerts
        if (params.severity is None or a.severity is params.severity)
        and (params.repo is None or a.repo == params.repo)
        and (params.ecosystem is None or a.ecosystem == params.ecosystem)
        and (params.show_dev or a.scope != _DEV_SCOPE)
        and (params.show_transitive or a.relationship != _TRANSITIVE)
    ]


def sort_alerts(alerts: Iterable[Alert], key: SortKey, desc: bool) -> list[Alert]:
    """Deterministic sort: stable tie-break first, then the primary key."""
    ordered = sorted(alerts, key=lambda a: (a.created_at, a.repo.casefold(), a.number))
    if key is SortKey.EPSS:
        return _sort_epss_none_last(ordered, desc)
    return sorted(ordered, key=_SORT_KEYS[key], reverse=desc)


def _sort_epss_none_last(ordered: list[Alert], desc: bool) -> list[Alert]:
    """Alerts without an EPSS score go last whichever way the column sorts."""
    scored = [a for a in ordered if a.epss is not None]
    unscored = [a for a in ordered if a.epss is None]
    scored.sort(key=lambda a: a.epss or 0.0, reverse=desc)
    return scored + unscored


def severity_counts(alerts: Iterable[Alert]) -> dict[Severity, int]:
    counts = {sev: 0 for sev in sorted(Severity, key=lambda s: s.rank, reverse=True)}
    for alert in alerts:
        counts[alert.severity] += 1
    return counts


def age_days(alert: Alert, now: datetime) -> int:
    """Whole days since creation, never negative; `now` must be tz-aware."""
    return max(0, (now - alert.created_at).days)


def _severity_values() -> list[str]:
    return [s.value for s in sorted(Severity, key=lambda s: s.rank, reverse=True)]


def _age_bucket_index(days: int) -> int:
    for index, (_, upper) in enumerate(AGE_BUCKETS):
        if upper is None or days < upper:
            return index
    return len(AGE_BUCKETS) - 1


def _repo_chart(alerts: Sequence[Alert]) -> dict[str, object]:
    per_repo: dict[str, Counter[str]] = {}
    for alert in alerts:
        per_repo.setdefault(alert.repo, Counter())[alert.severity.value] += 1
    ranked = sorted(per_repo, key=lambda r: (-per_repo[r].total(), r))
    shown, rest = ranked[:TOP_REPOS], ranked[TOP_REPOS:]
    columns = [per_repo[r] for r in shown]
    labels = list(shown)
    if rest:
        columns.append(sum((per_repo[r] for r in rest), Counter()))
        labels.append(OTHER_LABEL)
    series = {sev: [col[sev] for col in columns] for sev in _severity_values()}
    return {"labels": labels, "series": series}


def _ecosystem_chart(alerts: Sequence[Alert]) -> dict[str, object]:
    counts = Counter(a.ecosystem for a in alerts)
    labels = sorted(counts, key=lambda e: (-counts[e], e))
    return {"labels": labels, "counts": [counts[e] for e in labels]}


def chart_data(alerts: Sequence[Alert], now: datetime) -> dict[str, object]:
    """JSON-serializable aggregates (plain str/int only) for the four charts."""
    by_severity = Counter(a.severity.value for a in alerts)
    severities = _severity_values()
    ages = [0] * len(AGE_BUCKETS)
    for alert in alerts:
        ages[_age_bucket_index(age_days(alert, now))] += 1
    return {
        "severity": {
            "labels": severities,
            "counts": [by_severity[s] for s in severities],
        },
        "repos": _repo_chart(alerts),
        "ecosystems": _ecosystem_chart(alerts),
        "age": {"labels": [label for label, _ in AGE_BUCKETS], "counts": ages},
    }
