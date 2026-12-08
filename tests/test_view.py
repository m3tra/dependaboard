from datetime import UTC, datetime, timedelta

import pytest

from dependaboard.models import Alert, Severity
from dependaboard.view import (
    SortKey,
    ViewParams,
    age_days,
    filter_alerts,
    parse_view_params,
    severity_counts,
    sort_alerts,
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
