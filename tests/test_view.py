import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import parse_qsl, urlsplit

import pytest

from dependaboard.models import Alert, Severity
from dependaboard.view import (
    AGE_BUCKETS,
    TOP_REPOS,
    SortKey,
    ViewParams,
    affected_repo_count,
    age_days,
    filter_alerts,
    parse_view_params,
    severity_counts,
    severity_href,
    sort_alerts,
    sort_href,
    to_query,
)
from dependaboard.view import (
    chart_data as _chart_data,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
REPOS = {"o/a", "o/b"}
ECOS = {"pip", "npm"}


def mk(repo, sev, created, pkg="p", eco="pip", n=1):
    return Alert(
        repo=repo,
        number=n,
        package=pkg,
        ecosystem=eco,
        severity=sev,
        summary="s",
        ghsa_id="GHSA-x",
        manifest_path="m",
        created_at=created,
        patched_version=None,
        html_url=None,
    )


def test_parse_defaults_on_empty_query():
    assert parse_view_params({}, REPOS, ECOS) == ViewParams()


def test_parse_accepts_valid_values():
    query = {
        "severity": "high",
        "repo": "o/a",
        "ecosystem": "npm",
        "sort": "age",
        "dir": "asc",
    }
    assert parse_view_params(query, REPOS, ECOS) == ViewParams(
        severity=Severity.HIGH,
        repo="o/a",
        ecosystem="npm",
        sort=SortKey.AGE,
        desc=False,
    )


@pytest.mark.parametrize(
    "query",
    [
        {"severity": "nope"},
        {"sort": "__class__"},
        {"dir": "sideways"},
        {"repo": "unknown/repo"},
        {"ecosystem": "<script>"},
        {"severity": ""},
        {"severity": "HIGH"},
        {"repo": ""},
        {"repo": ["x"]},
    ],
)
def test_parse_ignores_invalid(query):
    assert parse_view_params(query, REPOS, ECOS) == ViewParams()


def test_filter_by_each_field_and_combined():
    a = mk("o/a", Severity.HIGH, T0, eco="pip", n=1)
    b = mk("o/b", Severity.LOW, T0, eco="npm", n=2)
    c = mk("o/a", Severity.LOW, T0, eco="npm", n=3)
    alerts = [a, b, c]
    assert filter_alerts(alerts, ViewParams(severity=Severity.LOW)) == [b, c]
    assert filter_alerts(alerts, ViewParams(repo="o/a")) == [a, c]
    assert filter_alerts(alerts, ViewParams(ecosystem="npm")) == [b, c]
    combined = ViewParams(severity=Severity.LOW, repo="o/a", ecosystem="npm")
    assert filter_alerts(alerts, combined) == [c]


def test_default_sort_severity_then_oldest():
    newer = mk("o/a", Severity.HIGH, T0 + timedelta(days=5), n=1)
    older = mk("o/a", Severity.HIGH, T0, n=2)
    crit = mk("o/a", Severity.CRITICAL, T0 + timedelta(days=9), n=3)
    result = sort_alerts([newer, older, crit], SortKey.SEVERITY, desc=True)
    assert result == [crit, older, newer]


def test_sort_age_desc_is_oldest_first():
    old = mk("o/a", Severity.LOW, T0, n=1)
    new = mk("o/a", Severity.LOW, T0 + timedelta(days=3), n=2)
    assert sort_alerts([new, old], SortKey.AGE, desc=True) == [old, new]


def test_sort_age_asc_is_newest_first():
    old = mk("o/a", Severity.LOW, T0, n=1)
    new = mk("o/a", Severity.LOW, T0 + timedelta(days=3), n=2)
    assert sort_alerts([old, new], SortKey.AGE, desc=False) == [new, old]


def test_sort_repo_case_insensitive():
    b = mk("Beta/x", Severity.LOW, T0, n=1)
    a = mk("alpha/x", Severity.LOW, T0, n=2)
    assert sort_alerts([b, a], SortKey.REPO, desc=False) == [a, b]


def test_sort_is_deterministic_for_full_ties():
    first = mk("o/a", Severity.HIGH, T0, n=1)
    second = mk("o/a", Severity.HIGH, T0, n=2)
    assert sort_alerts([second, first], SortKey.SEVERITY, desc=True) == [
        first,
        second,
    ]


def test_severity_counts_includes_zero_buckets():
    highs = [mk("o/a", Severity.HIGH, T0, n=1), mk("o/a", Severity.HIGH, T0, n=2)]
    counts = severity_counts(highs)
    assert list(counts) == [
        Severity.CRITICAL,
        Severity.HIGH,
        Severity.MEDIUM,
        Severity.LOW,
        Severity.UNKNOWN,
    ]
    assert counts[Severity.HIGH] == 2
    assert counts[Severity.CRITICAL] == 0


def test_age_days_never_negative():
    future = mk("o/a", Severity.LOW, T0 + timedelta(days=2))
    assert age_days(future, T0) == 0
    assert age_days(mk("o/a", Severity.LOW, T0), T0 + timedelta(days=7, hours=5)) == 7


def test_to_query_default_is_root():
    assert to_query(ViewParams()) == "/"


def test_to_query_orders_and_omits_defaults():
    p = ViewParams(
        severity=Severity.HIGH, repo="m3tra/POS2", sort=SortKey.AGE, desc=False
    )
    assert to_query(p) == "/?severity=high&repo=m3tra%2FPOS2&sort=age&dir=asc"


@pytest.mark.parametrize("repo", ["o/a.b-c_d", "o/..x", "o/name with space"])
def test_query_round_trips_through_parser(repo):
    p = ViewParams(
        severity=Severity.LOW,
        repo=repo,
        ecosystem="rust-crates",
        sort=SortKey.PACKAGE,
        desc=False,
    )
    href = to_query(p)
    query = dict(parse_qsl(urlsplit(href).query))
    assert parse_view_params(query, [repo], ["rust-crates"]) == p


def test_severity_href_keeps_other_filters():
    p = ViewParams(repo="o/r", ecosystem="pip", sort=SortKey.REPO, desc=False)
    assert (
        severity_href(p, Severity.CRITICAL)
        == "/?severity=critical&repo=o%2Fr&ecosystem=pip&sort=repo&dir=asc"
    )
    assert severity_href(ViewParams(severity=Severity.HIGH), None) == "/"


def test_sort_href_flips_active_column():
    assert sort_href(ViewParams(), SortKey.SEVERITY) == "/?dir=asc"
    assert (
        sort_href(ViewParams(sort=SortKey.REPO, desc=False), SortKey.REPO)
        == "/?sort=repo"
    )


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (SortKey.AGE, "/?sort=age"),
        (SortKey.PACKAGE, "/?sort=package&dir=asc"),
    ],
)
def test_sort_href_new_column_default_direction(key, expected):
    assert sort_href(ViewParams(severity=Severity.LOW), key) == expected.replace(
        "/?", "/?severity=low&"
    )


def test_affected_repo_count_distinct():
    alerts = [
        mk("o/a", Severity.LOW, T0),
        mk("o/a", Severity.LOW, T0, n=2),
        mk("o/b", Severity.LOW, T0, n=3),
    ]
    assert affected_repo_count(alerts) == 2
    assert affected_repo_count([]) == 0


def chart_data(alerts: list[Alert], now: datetime) -> dict[str, Any]:
    return cast("dict[str, Any]", _chart_data(alerts, now))


SEV_ORDER = ["critical", "high", "medium", "low", "unknown"]


def test_chart_data_severity_counts_all_levels():
    alerts = [
        mk("o/a", Severity.HIGH, T0, n=1),
        mk("o/a", Severity.HIGH, T0, n=2),
        mk("o/b", Severity.LOW, T0, n=3),
    ]
    data = chart_data(alerts, T0)["severity"]
    assert data["labels"] == SEV_ORDER
    assert data["counts"] == [0, 2, 0, 1, 0]


def test_chart_data_repos_stacked_and_sorted():
    alerts = [
        mk("o/b", Severity.HIGH, T0, n=1),
        mk("o/a", Severity.LOW, T0, n=2),
        mk("o/a", Severity.HIGH, T0, n=3),
        mk("o/c", Severity.LOW, T0, n=4),
    ]
    repos = chart_data(alerts, T0)["repos"]
    assert repos["labels"] == ["o/a", "o/b", "o/c"]
    assert list(repos["series"]) == SEV_ORDER
    for values in repos["series"].values():
        assert len(values) == len(repos["labels"])
    totals = [sum(repos["series"][s][i] for s in SEV_ORDER) for i in range(3)]
    assert totals == [2, 1, 1]
    assert repos["series"]["high"] == [1, 1, 0]


def test_chart_data_groups_repos_beyond_top_into_other():
    alerts = [mk(f"o/r{i:02d}", Severity.HIGH, T0, n=i) for i in range(17)]
    alerts.append(mk("o/r00", Severity.LOW, T0, n=99))
    repos = chart_data(alerts, T0)["repos"]
    assert len(repos["labels"]) == TOP_REPOS + 1
    assert repos["labels"][-1] == "Other"
    assert repos["labels"][0] == "o/r00"
    assert sum(sum(v) for v in repos["series"].values()) == len(alerts)
    assert repos["series"]["high"][-1] == 2
    assert all(len(v) == TOP_REPOS + 1 for v in repos["series"].values())


def test_chart_data_ecosystems_sorted():
    alerts = [
        mk("o/a", Severity.HIGH, T0, eco="pip", n=1),
        mk("o/a", Severity.HIGH, T0, eco="npm", n=2),
        mk("o/a", Severity.HIGH, T0, eco="npm", n=3),
        mk("o/a", Severity.HIGH, T0, eco="go", n=4),
    ]
    data = chart_data(alerts, T0)["ecosystems"]
    assert data["labels"] == ["npm", "go", "pip"]
    assert data["counts"] == [2, 1, 1]


def test_chart_data_age_buckets_boundaries():
    days = [0, 6, 7, 29, 30, 89, 90, 400]
    alerts = [
        mk("o/a", Severity.LOW, T0 - timedelta(days=d), n=i) for i, d in enumerate(days)
    ]
    data = chart_data(alerts, T0)["age"]
    assert data["labels"] == [label for label, _ in AGE_BUCKETS]
    assert data["counts"] == [2, 2, 2, 2]


def test_chart_data_empty():
    data = chart_data([], T0)
    assert data["severity"]["counts"] == [0, 0, 0, 0, 0]
    assert data["repos"]["labels"] == []
    assert data["ecosystems"] == {"labels": [], "counts": []}
    assert data["age"]["counts"] == [0, 0, 0, 0]
    assert json.dumps(data)
