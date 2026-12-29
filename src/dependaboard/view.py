"""Pure view logic: allow-listed query params, filtering, sorting, counts."""

import math
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Protocol
from urllib.parse import urlencode

from dependaboard.models import (
    Alert,
    ClosedAlert,
    FixStatus,
    PrChecks,
    RateLimit,
    RateLimitSource,
    RepoResult,
    RepoStatus,
    Severity,
)

_DIR_ASC = "asc"
_DIR_DESC = "desc"
_HIDDEN = "0"
_ONLY = "1"
_DEV_SCOPE = "development"
_TRANSITIVE = "transitive"
OTHER_LABEL = "Other"
BAR_CELLS = 20
BAR_SHARES = 20
_BAR_STATES = ("on", "off", "unknown")
_UNKNOWN_STATUSES = frozenset(
    {RepoStatus.FORBIDDEN, RepoStatus.ERROR, RepoStatus.RATE_LIMITED}
)
TOP_REPOS = 15
TREND_DAYS = 365
MAX_SEARCH = 100
_SECONDS_PER_MINUTE = 60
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
    CVSS = "cvss"


class Grouping(StrEnum):
    ALERTS = "alerts"
    PACKAGE = "package"


class NextAction(StrEnum):
    """What to do about an alert, in display order: most actionable first."""

    MERGE = "merge"
    FIX_PR = "fix_pr"
    FIX_FAILED = "fix_failed"
    NO_PR = "no_pr"
    WAIT_PR = "wait_pr"
    UNKNOWN = "unknown"
    NO_FIX = "no_fix"


class Step(StrEnum):
    """What the user has to do, in tab order; joins some next actions."""

    MERGE = "merge"
    BY_HAND = "by_hand"
    FIX_PR = "fix_pr"
    WAIT_PR = "wait_pr"
    NO_FIX = "no_fix"
    UNKNOWN = "unknown"


# A failed fix and a missing pull request leave the user the same work. Bookmarks
# made before the tabs hold these values.
_BY_HAND = {
    NextAction.FIX_FAILED.value: Step.BY_HAND,
    NextAction.NO_PR.value: Step.BY_HAND,
}


@dataclass(frozen=True)
class ViewParams:
    severity: Severity | None = None
    repo: str | None = None
    ecosystem: str | None = None
    action: Step | None = None
    group: Grouping = Grouping.ALERTS
    sort: SortKey = SortKey.SEVERITY
    desc: bool = True
    show_dev: bool = True
    show_transitive: bool = True
    search: str = ""
    new_only: bool = False


_SORT_KEYS: dict[SortKey, Callable[[Alert], float | str]] = {
    SortKey.SEVERITY: lambda a: a.severity.rank,
    SortKey.REPO: lambda a: a.repo.casefold(),
    SortKey.PACKAGE: lambda a: a.package.casefold(),
    SortKey.ECOSYSTEM: lambda a: a.ecosystem.casefold(),
    SortKey.AGE: lambda a: -a.created_at.timestamp(),
}


# Scores an alert may lack.
_SCORES: dict[SortKey, Callable[[Alert], float | None]] = {
    SortKey.CVSS: lambda a: a.cvss,
    SortKey.EPSS: lambda a: a.epss,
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


def _search_text(raw: str) -> str:
    """Single spaces, no control or format characters, limited length."""
    printable = "".join(c if c.isprintable() else " " for c in raw)
    return " ".join(printable.split())[:MAX_SEARCH].rstrip()


def parse_view_params(
    query: Mapping[str, str],
    known_repos: Collection[str],
    known_ecosystems: Collection[str],
) -> ViewParams:
    """Build ViewParams; anything not allow-listed silently falls back to default."""
    direction = query.get("dir")
    action = query.get("action", "")
    sort = _allowed_enum(SortKey, query.get("sort"))
    group = _allowed_enum(Grouping, query.get("group"))
    return ViewParams(
        severity=_allowed_enum(Severity, query.get("severity")),
        repo=_allowed_member(query.get("repo"), known_repos),
        ecosystem=_allowed_member(query.get("ecosystem"), known_ecosystems),
        action=_allowed_enum(Step, action) or _BY_HAND.get(action),
        group=Grouping.ALERTS if group is None else group,
        sort=SortKey.SEVERITY if sort is None else sort,
        desc=direction != _DIR_ASC,
        show_dev=query.get("dev") != _HIDDEN,
        show_transitive=query.get("transitive") != _HIDDEN,
        search=_search_text(query.get("q", "")),
        new_only=query.get("new") == _ONLY,
    )


def to_query(params: ViewParams) -> str:
    """Root-relative href for params; default-valued fields are omitted."""
    default = ViewParams()
    pairs = [
        ("q", params.search, default.search),
        ("severity", params.severity, default.severity),
        ("repo", params.repo, default.repo),
        ("ecosystem", params.ecosystem, default.ecosystem),
        ("action", params.action, default.action),
        ("new", _ONLY if params.new_only else "", ""),
        ("group", params.group, default.group),
        ("sort", params.sort, default.sort),
        ("dir", _DIR_DESC if params.desc else _DIR_ASC, _DIR_DESC),
        ("dev", "" if params.show_dev else _HIDDEN, ""),
        ("transitive", "" if params.show_transitive else _HIDDEN, ""),
    ]
    changed = [(name, value) for name, value, usual in pairs if value != usual]
    return "/?" + urlencode(changed) if changed else "/"


def severity_href(params: ViewParams, severity: Severity) -> str:
    """Filter by a severity; the link of the selected one clears it."""
    chosen = None if params.severity is severity else severity
    return to_query(replace(params, severity=chosen))


def step_href(params: ViewParams, step: Step | None) -> str:
    return to_query(replace(params, action=step))


def group_href(params: ViewParams, group: Grouping) -> str:
    return to_query(replace(params, group=group))


def new_href(params: ViewParams) -> str:
    """Turn the "new only" filter on, or off again."""
    return to_query(replace(params, new_only=not params.new_only))


def seen_href(params: ViewParams, at: datetime) -> str:
    """Mark the alerts fetched at `at` as seen, then come back to this view."""
    view = to_query(params).removeprefix("/").removeprefix("?")
    return "/seen?" + "&".join(filter(None, (urlencode({"at": at.isoformat()}), view)))


def trend_ignores(params: ViewParams) -> list[str]:
    """Active filters the trend cannot use: closed alerts lack that data."""
    active = {
        "search": params.search,
        "next step": params.action,
        "new": params.new_only,
    }
    return [name for name, value in active.items() if value]


def clear_href(params: ViewParams) -> str:
    """Drop the filters but stay in the same view."""
    return to_query(ViewParams(group=params.group))


def is_filtered(params: ViewParams) -> bool:
    """Whether anything but the view and its order was chosen."""
    return params != ViewParams(group=params.group, sort=params.sort, desc=params.desc)


_DESC_FIRST = frozenset({SortKey.SEVERITY, SortKey.CVSS, SortKey.AGE, SortKey.EPSS})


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


_CHECKS_VIEW = {
    PrChecks.READY: ("Ready to merge", "checks-ready"),
    PrChecks.PENDING: ("Checks running", "checks-wait"),
    PrChecks.FAILING: ("Checks failing", "checks-bad"),
    PrChecks.CONFLICT: ("Merge conflicts", "checks-bad"),
    PrChecks.BLOCKED: ("Blocked", "checks-warn"),
    PrChecks.DRAFT: ("Draft", "checks-wait"),
    PrChecks.NO_ACCESS: ("Missing permission", "checks-warn"),
    PrChecks.UNKNOWN: ("Unknown", "checks-wait"),
}


def checks_view(checks: PrChecks) -> tuple[str, str]:
    """Label and CSS class for a pull request's merge readiness."""
    return _CHECKS_VIEW[checks]


_ACTION_LABELS = {
    NextAction.MERGE: "Ready to merge",
    NextAction.FIX_PR: "PR needs work",
    NextAction.FIX_FAILED: "Fix failed",
    NextAction.NO_PR: "No PR",
    NextAction.WAIT_PR: "PR waiting",
    NextAction.UNKNOWN: "Unknown",
    NextAction.NO_FIX: "No fix yet",
}
_PR_NEEDS_WORK = frozenset({PrChecks.FAILING, PrChecks.CONFLICT, PrChecks.BLOCKED})


def action_label(action: NextAction) -> str:
    return _ACTION_LABELS[action]


# How each action reads after a count: one alert, several alerts.
_ACTION_PHRASES = {
    NextAction.MERGE: ("ready to merge", "ready to merge"),
    NextAction.FIX_PR: ("PR needs work", "PRs need work"),
    NextAction.FIX_FAILED: ("fix failed", "fixes failed"),
    NextAction.NO_PR: ("without a PR", "without a PR"),
    NextAction.WAIT_PR: ("PR waiting", "PRs waiting"),
    NextAction.UNKNOWN: ("unknown", "unknown"),
    NextAction.NO_FIX: ("without a fix", "without a fix"),
}


def action_phrase(action: NextAction, count: int) -> str:
    """Count and action as text, e.g. "3 fixes failed"."""
    one, many = _ACTION_PHRASES[action]
    return f"{count} {one if count == 1 else many}"


def _pr_action(checks: PrChecks | None) -> NextAction:
    if checks is PrChecks.READY:
        return NextAction.MERGE
    return NextAction.FIX_PR if checks in _PR_NEEDS_WORK else NextAction.WAIT_PR


def next_action(alert: Alert) -> NextAction:
    """The one thing to do next; missing data is UNKNOWN, never NO_PR."""
    if not alert.patched_version:
        return NextAction.NO_FIX
    if alert.pr_url:
        return _pr_action(alert.pr_checks)
    if alert.fix_status is FixStatus.FAILED:
        return NextAction.FIX_FAILED
    if alert.fix_status is FixStatus.UNKNOWN or alert.pr_denied:
        return NextAction.UNKNOWN
    return NextAction.NO_PR


def action_counts(alerts: Iterable[Alert]) -> dict[NextAction, int]:
    counts = dict.fromkeys(NextAction, 0)
    for alert in alerts:
        counts[next_action(alert)] += 1
    return counts


def step(alert: Alert) -> Step:
    action = next_action(alert)
    return _BY_HAND.get(action.value) or Step(action.value)


_STEP_LABELS = {
    Step.MERGE: "Ready to merge",
    Step.BY_HAND: "Update by hand",
    Step.FIX_PR: "PR needs work",
    Step.WAIT_PR: "PR waiting",
    Step.NO_FIX: "No fix yet",
    Step.UNKNOWN: "Unknown",
}


def step_label(step: Step) -> str:
    return _STEP_LABELS[step]


def step_counts(alerts: Iterable[Alert]) -> dict[Step, int]:
    counts = dict.fromkeys(Step, 0)
    for alert in alerts:
        counts[step(alert)] += 1
    return counts


def filter_by_action(alerts: Iterable[Alert], action: NextAction | None) -> list[Alert]:
    """Separate from `filter_alerts`, which also filters closed alerts."""
    return [a for a in alerts if action is None or next_action(a) is action]


def filter_by_search(alerts: Iterable[Alert], search: str) -> list[Alert]:
    """Alerts containing every word of `search`, ignoring case."""
    words = search.casefold().split()
    return [a for a in alerts if all(word in _searchable(a) for word in words)]


def _searchable(alert: Alert) -> str:
    parts = (alert.package, alert.ghsa_id, alert.cve_id, alert.summary)
    return "\n".join(parts).casefold()


def matching(alerts: Iterable[Alert], params: ViewParams) -> list[Alert]:
    """Alerts that pass every filter but `new_only`, which needs the seen marks."""
    found = filter_by_search(filter_alerts(alerts, params), params.search)
    return [a for a in found if params.action is None or step(a) is params.action]


def repo_names(repos: Iterable[str]) -> dict[str, str]:
    """Full name to shown name: the owner says nothing when all share it."""
    full = list(repos)
    if len({name.partition("/")[0] for name in full}) != 1:
        return {name: name for name in full}
    return {name: name.partition("/")[2] or name for name in full}


def config_missing(results: Iterable[RepoResult]) -> tuple[RepoResult, ...]:
    """Live OK repos confirmed to have no dependabot.yml; unchecked is never counted."""
    return tuple(
        sorted(
            (
                r
                for r in results
                if r.status is RepoStatus.OK
                and r.has_config is False
                and not r.archived
            ),
            key=lambda r: r.repo,
        )
    )


def alerts_off_warning(results: Iterable[RepoResult]) -> tuple[RepoResult, ...]:
    """Repos with alerts off that are worth a warning: archived ones are skipped."""
    return tuple(
        sorted(
            (
                r
                for r in results
                if r.status is RepoStatus.ALERTS_DISABLED and not r.archived
            ),
            key=lambda r: r.repo,
        )
    )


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


@dataclass(frozen=True)
class RateLimitBanner:
    sources: tuple[RateLimitSource, ...]
    reset_at: datetime | None
    minutes: int | None
    # True when GitHub gave a reset time but it is already behind us.
    reset_passed: bool = False


def rate_limit_banner(
    limits: Sequence[RateLimit], now: datetime
) -> RateLimitBanner | None:
    """Banner data for the limits hit in the last fetch; None when there were none."""
    if not limits:
        return None
    sources = tuple(dict.fromkeys(item.source for item in limits))
    known = [r for item in limits if (r := item.reset_at) is not None]
    upcoming = [r for r in known if r > now]
    if not upcoming:
        return RateLimitBanner(sources, None, None, reset_passed=bool(known))
    reset_at = max(upcoming)
    minutes = max(1, math.ceil((reset_at - now).total_seconds() / _SECONDS_PER_MINUTE))
    return RateLimitBanner(sources, reset_at, minutes)


class _Filterable(Protocol):
    @property
    def repo(self) -> str: ...
    @property
    def severity(self) -> Severity: ...
    @property
    def ecosystem(self) -> str: ...
    @property
    def scope(self) -> str | None: ...
    @property
    def relationship(self) -> str | None: ...


def filter_alerts[A: _Filterable](alerts: Iterable[A], params: ViewParams) -> list[A]:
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
    if key in _SCORES:
        return _sort_none_last(ordered, _SCORES[key], desc)
    if key is SortKey.SEVERITY:
        # The sort below is stable, so this orders alerts within each severity.
        ordered = _sort_none_last(ordered, _SCORES[SortKey.CVSS], desc)
    return sorted(ordered, key=_SORT_KEYS[key], reverse=desc)


def _sort_none_last(
    ordered: list[Alert], score: Callable[[Alert], float | None], desc: bool
) -> list[Alert]:
    """Alerts without a score go last whichever way the column sorts."""
    scored = [a for a in ordered if score(a) is not None]
    unscored = [a for a in ordered if score(a) is None]
    scored.sort(key=lambda a: score(a) or 0.0, reverse=desc)
    return scored + unscored


@dataclass(frozen=True)
class PackageGroup:
    """All shown alerts of one package in one ecosystem."""

    package: str
    ecosystem: str
    severity: Severity
    alerts: tuple[Alert, ...]
    repo_count: int
    patched_versions: tuple[str, ...]
    actions: tuple[tuple[NextAction, int], ...]


def is_dev(item: Alert | PackageGroup) -> bool:
    """A package counts as a dev dependency only if all its alerts are dev."""
    alerts = item.alerts if isinstance(item, PackageGroup) else (item,)
    return all(a.scope == _DEV_SCOPE for a in alerts)


def dev_sections[T: (Alert, PackageGroup)](
    items: Iterable[T],
) -> list[tuple[bool, list[T]]]:
    """(is dev, items) per table section: dev last, order kept, no empty section."""
    sections: dict[bool, list[T]] = {False: [], True: []}
    for item in items:
        sections[is_dev(item)].append(item)
    return [(dev, section) for dev, section in sections.items() if section]


def _package_group(alerts: Sequence[Alert]) -> PackageGroup:
    ordered = sort_alerts(alerts, SortKey.SEVERITY, desc=True)
    worst = ordered[0]
    return PackageGroup(
        package=worst.package,
        ecosystem=worst.ecosystem,
        severity=worst.severity,
        alerts=tuple(ordered),
        repo_count=affected_repo_count(ordered),
        # Text order, only to be stable: this is not a version ranking.
        patched_versions=tuple(
            sorted({a.patched_version for a in ordered if a.patched_version})
        ),
        actions=tuple((a, n) for a, n in action_counts(ordered).items() if n),
    )


def package_groups(alerts: Iterable[Alert]) -> list[PackageGroup]:
    """One group per ecosystem and package: worst first, then most alerts."""
    by_package: dict[tuple[str, str], list[Alert]] = {}
    for alert in alerts:
        by_package.setdefault((alert.ecosystem, alert.package), []).append(alert)
    return sorted(
        (_package_group(group) for group in by_package.values()),
        key=lambda g: (
            -g.severity.rank,
            -len(g.alerts),
            g.package.casefold(),
            g.ecosystem.casefold(),
        ),
    )


def severity_counts(alerts: Iterable[Alert]) -> dict[Severity, int]:
    counts = {sev: 0 for sev in sorted(Severity, key=lambda s: s.rank, reverse=True)}
    for alert in alerts:
        counts[alert.severity] += 1
    return counts


def bar_shares(counts: Mapping[Severity, int]) -> dict[Severity, int]:
    """Widths for the severity bar: 1 to `BAR_SHARES`, or 0 without alerts."""
    largest = max(counts.values(), default=0)
    return {
        severity: max(1, round(BAR_SHARES * count / largest)) if count else 0
        for severity, count in counts.items()
    }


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


def _utc_date(moment: datetime) -> date:
    return moment.astimezone(UTC).date()


def trend_data(
    open_alerts: Sequence[Alert],
    closed: Sequence[ClosedAlert],
    now: datetime,
    days: int = TREND_DAYS,
) -> dict[str, object]:
    """Open alerts per UTC day and severity, oldest first, ending on `now`'s date.

    An alert counts on every day from its creation day up to, but not including,
    its close day (so one created and closed the same day never shows).
    """
    last = _utc_date(now)
    first = last - timedelta(days=days - 1)
    severities = _severity_values()
    # Difference arrays: +1 where an alert starts counting, -1 where it stops.
    deltas = {sev: [0] * (days + 1) for sev in severities}

    def add(severity: Severity, created: datetime, ended: datetime | None) -> None:
        start = max(0, (_utc_date(created) - first).days)
        stop = days if ended is None else min(days, (_utc_date(ended) - first).days)
        if stop <= start:
            return
        deltas[severity.value][start] += 1
        deltas[severity.value][stop] -= 1

    for alert in open_alerts:
        add(alert.severity, alert.created_at, None)
    for item in closed:
        add(item.severity, item.created_at, item.closed_at)

    series: dict[str, list[int]] = {}
    for sev, delta in deltas.items():
        running, column = 0, []
        for step in delta[:days]:
            running += step
            column.append(running)
        series[sev] = column
    labels = [(first + timedelta(days=i)).isoformat() for i in range(days)]
    return {"labels": labels, "series": series}


def chart_data(
    alerts: Sequence[Alert],
    now: datetime,
    closed: Sequence[ClosedAlert] = (),
    trend_open: Sequence[Alert] | None = None,
) -> dict[str, object]:
    """JSON-serializable aggregates (plain str/int only) for the charts.

    `trend_open` replaces `alerts` in the trend when a filter does not apply to it.
    """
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
        "trend": trend_data(alerts if trend_open is None else trend_open, closed, now),
    }
