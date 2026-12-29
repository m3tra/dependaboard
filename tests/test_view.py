import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast
from urllib.parse import parse_qsl, urlsplit

import pytest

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
from dependaboard.view import (
    AGE_BUCKETS,
    BAR_CELLS,
    MAX_SEARCH,
    TOP_REPOS,
    TREND_DAYS,
    Coverage,
    Grouping,
    NextAction,
    SortKey,
    Step,
    ViewParams,
    action_counts,
    action_label,
    action_phrase,
    affected_repo_count,
    age_days,
    alerts_off_warning,
    bar_cells,
    bar_shares,
    clear_href,
    config_missing,
    coverage,
    filter_alerts,
    filter_by_action,
    filter_by_search,
    fix_unknown_repo_count,
    group_href,
    is_filtered,
    matching,
    new_href,
    next_action,
    package_groups,
    parse_view_params,
    rate_limit_banner,
    repo_names,
    severity_counts,
    severity_href,
    sort_alerts,
    sort_href,
    step,
    step_counts,
    step_href,
    step_label,
    to_query,
    trend_data,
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


def test_severity_link_of_the_selected_severity_clears_it():
    p = ViewParams(severity=Severity.HIGH, repo="o/r")
    assert severity_href(p, Severity.HIGH) == "/?repo=o%2Fr"


@pytest.mark.parametrize(
    ("counts", "shares"),
    [
        ((1, 8, 4, 3, 0), (2, 20, 10, 8, 0)),
        ((1, 200, 0, 0, 0), (1, 20, 0, 0, 0)),
        ((0, 0, 0, 0, 0), (0, 0, 0, 0, 0)),
    ],
)
def test_bar_shares_keep_small_counts_visible(counts, shares):
    order = list(severity_counts([]))
    found = bar_shares(dict(zip(order, counts, strict=True)))
    assert tuple(found[severity] for severity in order) == shares


def test_view_and_order_are_not_filters():
    order = ViewParams(group=Grouping.PACKAGE, sort=SortKey.AGE, desc=False)
    assert not is_filtered(order)
    assert is_filtered(replace(order, show_dev=False))


def test_matching_applies_severity_search_and_action_together():
    wanted = mk("o/a", Severity.HIGH, T0, "lodash")
    others = [
        mk("o/a", Severity.LOW, T0, "lodash", n=2),
        mk("o/a", Severity.HIGH, T0, "axios", n=3),
        replace(wanted, number=4, patched_version="1.0"),
    ]
    p = ViewParams(severity=Severity.HIGH, search="lod", action=Step.NO_FIX)
    assert matching([*others, wanted], p) == [wanted]
    assert matching(others, ViewParams()) == others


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


def _res(repo: str, status: RepoStatus, n_alerts: int = 0) -> RepoResult:
    alerts = tuple(
        Alert(
            repo=repo,
            number=i,
            package="p",
            ecosystem="pip",
            severity=Severity.LOW,
            summary="s",
            ghsa_id="g",
            manifest_path="m",
            created_at=T0,
            patched_version=None,
            html_url=None,
        )
        for i in range(n_alerts)
    )
    return RepoResult(repo, status, alerts)


def _cov(on: int, off: int, unknown: int) -> Coverage:
    results = (
        [_res(f"o/on{i}", RepoStatus.OK) for i in range(on)]
        + [_res(f"o/off{i}", RepoStatus.ALERTS_DISABLED) for i in range(off)]
        + [_res(f"o/unk{i}", RepoStatus.ERROR) for i in range(unknown)]
    )
    return coverage(results)


def test_coverage_partitions_by_status():
    cov = coverage(
        [
            _res("o/ok", RepoStatus.OK),
            _res("o/off", RepoStatus.ALERTS_DISABLED),
            _res("o/forbidden", RepoStatus.FORBIDDEN),
            _res("o/error", RepoStatus.ERROR),
            _res("o/limited", RepoStatus.RATE_LIMITED),
        ]
    )
    assert [r.repo for r in cov.on] == ["o/ok"]
    assert [r.repo for r in cov.off] == ["o/off"]
    assert {r.repo for r in cov.unknown} == {"o/forbidden", "o/error", "o/limited"}
    assert cov.total == 5


def test_coverage_sorting():
    cov = coverage(
        [
            _res("o/b", RepoStatus.OK, 1),
            _res("o/a", RepoStatus.OK, 1),
            _res("o/c", RepoStatus.OK, 3),
            _res("o/z", RepoStatus.ALERTS_DISABLED),
            _res("o/m", RepoStatus.ALERTS_DISABLED),
        ]
    )
    assert [r.repo for r in cov.on] == ["o/c", "o/a", "o/b"]
    assert [r.repo for r in cov.off] == ["o/m", "o/z"]


def test_coverage_empty():
    cov = coverage([])
    assert (cov.on, cov.off, cov.unknown) == ((), (), ())
    assert cov.total == 0


def test_bar_cells_length_and_grouping():
    cells = bar_cells(_cov(14, 26, 0))
    assert len(cells) == BAR_CELLS == 20
    assert cells == ["on"] * 7 + ["off"] * 13


def test_bar_cells_single_state():
    assert bar_cells(_cov(0, 5, 0)) == ["off"] * 20


def test_bar_cells_minimum_one_cell():
    cells = bar_cells(_cov(1, 39, 0))
    assert len(cells) == 20
    assert cells.count("on") >= 1
    assert cells.count("off") >= 1


def test_bar_cells_empty():
    assert bar_cells(_cov(0, 0, 0)) == []


@pytest.mark.parametrize("triple", [(1, 1, 38), (3, 0, 17), (14, 26, 0), (7, 7, 7)])
def test_bar_cells_always_sums(triple):
    on, off, unknown = triple
    cells = bar_cells(_cov(on, off, unknown))
    assert len(cells) == 20
    for state, n in (("on", on), ("off", off), ("unknown", unknown)):
        assert (cells.count(state) >= 1) == (n > 0)
    assert cells == sorted(cells, key=["on", "off", "unknown"].index)


@pytest.mark.parametrize("cells", [0, 1, 2])
def test_bar_cells_rejects_too_few_cells(cells):
    with pytest.raises(ValueError, match="at least 3"):
        bar_cells(_cov(1, 1, 1), cells)


@pytest.mark.parametrize(
    ("triple", "expected"),
    [
        ((1, 1, 38), (1, 1, 18)),
        ((3, 0, 17), (3, 0, 17)),
        ((14, 26, 0), (7, 13, 0)),
        ((7, 7, 7), (7, 7, 6)),
        ((2, 3, 1), (7, 10, 3)),
    ],
)
def test_bar_cells_exact_split(triple, expected):
    cells = bar_cells(_cov(*triple))
    assert (cells.count("on"), cells.count("off"), cells.count("unknown")) == expected


def _epss(value, n):
    return replace(mk("o/a", Severity.HIGH, T0, n=n), epss=value)


def test_sort_epss_desc_and_asc_none_last():
    alerts = [_epss(0.5, 1), _epss(None, 2), _epss(2.0, 3), _epss(None, 4)]
    desc = sort_alerts(alerts, SortKey.EPSS, desc=True)
    asc = sort_alerts(alerts, SortKey.EPSS, desc=False)
    assert [a.epss for a in desc] == [2.0, 0.5, None, None]
    assert [a.epss for a in asc] == [0.5, 2.0, None, None]
    assert [a.number for a in desc[2:]] == [a.number for a in asc[2:]]


def test_sort_cvss_desc_and_asc_none_last():
    scores = [5.0, None, 9.8, None]
    alerts = [
        replace(mk("o/a", Severity.HIGH, T0, n=n), cvss=score, epss=float(n))
        for n, score in enumerate(scores)
    ]
    desc = sort_alerts(alerts, SortKey.CVSS, desc=True)
    asc = sort_alerts(alerts, SortKey.CVSS, desc=False)
    assert [a.cvss for a in desc] == [9.8, 5.0, None, None]
    assert [a.cvss for a in asc] == [5.0, 9.8, None, None]


def test_sort_severity_orders_by_cvss_within_each_severity():
    high, low = Severity.HIGH, Severity.LOW
    rows = [(low, 3.1), (high, None), (high, 7.1), (low, None), (high, 8.8), (low, 9.9)]
    alerts = [
        replace(mk("o/a", severity, T0, n=n), cvss=score)
        for n, (severity, score) in enumerate(rows)
    ]
    desc = sort_alerts(alerts, SortKey.SEVERITY, desc=True)
    asc = sort_alerts(alerts, SortKey.SEVERITY, desc=False)
    assert [(a.severity, a.cvss) for a in desc] == [
        (high, 8.8),
        (high, 7.1),
        (high, None),
        (low, 9.9),
        (low, 3.1),
        (low, None),
    ]
    assert [(a.severity, a.cvss) for a in asc] == [
        (low, 3.1),
        (low, 9.9),
        (low, None),
        (high, 7.1),
        (high, 8.8),
        (high, None),
    ]


def test_sort_cvss_link_starts_highest_first():
    assert parse_view_params({"sort": "cvss"}, REPOS, ECOS).sort is SortKey.CVSS
    assert sort_href(ViewParams(), SortKey.CVSS) == "/?sort=cvss"


def test_sort_epss_ties_are_deterministic():
    alerts = [_epss(1.0, 3), _epss(1.0, 1), _epss(1.0, 2)]
    first = sort_alerts(alerts, SortKey.EPSS, desc=True)
    assert [a.number for a in first] == [
        a.number for a in sort_alerts(list(reversed(alerts)), SortKey.EPSS, True)
    ]


def test_sort_epss_in_query_roundtrip():
    assert parse_view_params({"sort": "epss"}, REPOS, ECOS).sort is SortKey.EPSS
    assert sort_href(ViewParams(), SortKey.EPSS) == "/?sort=epss"
    assert sort_href(ViewParams(sort=SortKey.EPSS), SortKey.EPSS) == (
        "/?sort=epss&dir=asc"
    )
    assert parse_view_params({"sort": "bogus"}, REPOS, ECOS).sort is SortKey.SEVERITY


def _fix(repo, status, n):
    return replace(mk(repo, Severity.LOW, T0, n=n), fix_status=status)


def test_fix_unknown_repo_count():
    alerts = [
        _fix("o/a", FixStatus.UNKNOWN, 1),
        _fix("o/a", FixStatus.UNKNOWN, 2),
        _fix("o/b", FixStatus.UNKNOWN, 3),
        _fix("o/c", FixStatus.OK, 4),
        _fix("o/d", FixStatus.FAILED, 5),
    ]
    assert fix_unknown_repo_count(alerts) == 2
    assert fix_unknown_repo_count([]) == 0


def _deps(n, scope=None, relationship=None):
    return replace(
        mk("o/a", Severity.HIGH, T0, n=n), scope=scope, relationship=relationship
    )


def test_dependency_filters_default_to_shown():
    params = parse_view_params({}, REPOS, ECOS)
    assert (params.show_dev, params.show_transitive) == (True, True)


@pytest.mark.parametrize(
    ("query", "dev", "transitive"),
    [
        ({"dev": "0"}, False, True),
        ({"transitive": "0"}, True, False),
        ({"dev": "0", "transitive": "0"}, False, False),
        ({"dev": "1", "transitive": "1"}, True, True),
        ({"dev": "", "transitive": "false"}, True, True),
        ({"dev": "00", "transitive": " 0"}, True, True),
    ],
)
def test_parse_dependency_filters_only_exact_zero_hides(query, dev, transitive):
    params = parse_view_params(query, REPOS, ECOS)
    assert (params.show_dev, params.show_transitive) == (dev, transitive)


def test_to_query_emits_dependency_filters_only_when_hidden():
    assert to_query(ViewParams()) == "/"
    assert to_query(ViewParams(show_dev=False)) == "/?dev=0"
    assert to_query(ViewParams(show_transitive=False)) == "/?transitive=0"
    assert to_query(ViewParams(show_dev=False, show_transitive=False)) == (
        "/?dev=0&transitive=0"
    )


@pytest.mark.parametrize(
    ("dev", "transitive"), [(False, True), (True, False), (False, False)]
)
def test_dependency_filters_round_trip(dev, transitive):
    params = ViewParams(show_dev=dev, show_transitive=transitive)
    query = dict(parse_qsl(urlsplit(to_query(params)).query))
    assert parse_view_params(query, REPOS, ECOS) == params


def test_links_keep_dependency_filters():
    params = ViewParams(show_dev=False)
    assert "dev=0" in severity_href(params, Severity.LOW)
    assert "dev=0" in sort_href(params, SortKey.PACKAGE)


def test_filter_hides_dev_alerts_only_when_dev_unchecked():
    dev = _deps(1, scope="development")
    runtime = _deps(2, scope="runtime")
    unknown = _deps(3)
    got = filter_alerts([dev, runtime, unknown], ViewParams(show_dev=False))
    assert got == [runtime, unknown]
    assert filter_alerts([dev, runtime, unknown], ViewParams()) == [
        dev,
        runtime,
        unknown,
    ]


def test_filter_hides_transitive_alerts_only_when_transitive_unchecked():
    trans = _deps(1, relationship="transitive")
    direct = _deps(2, relationship="direct")
    inconclusive = _deps(3, relationship="inconclusive")
    unknown = _deps(4)
    got = filter_alerts(
        [trans, direct, inconclusive, unknown], ViewParams(show_transitive=False)
    )
    assert got == [direct, inconclusive, unknown]


def test_filter_alert_matching_either_unchecked_group_is_hidden():
    both = _deps(1, scope="development", relationship="transitive")
    dev_only = _deps(2, scope="development", relationship="direct")
    trans_only = _deps(3, scope="runtime", relationship="transitive")
    plain = _deps(4, scope="runtime", relationship="direct")
    alerts = [both, dev_only, trans_only, plain]
    assert filter_alerts(alerts, ViewParams(show_dev=False)) == [trans_only, plain]
    assert filter_alerts(alerts, ViewParams(show_transitive=False)) == [
        dev_only,
        plain,
    ]
    assert filter_alerts(alerts, ViewParams(show_dev=False, show_transitive=False)) == [
        plain
    ]


NOW = datetime(2026, 12, 9, 15, tzinfo=UTC)


def day(month: int, d: int, hour: int = 0) -> datetime:
    return datetime(2026, month, d, hour, tzinfo=UTC)


def closed_mk(sev, created, closed, repo="o/a", eco="pip", **kw):
    return ClosedAlert(repo, sev, eco, created, closed, **kw)


def series_at(data: dict[str, Any], sev: str, iso_day: str) -> int:
    return data["series"][sev][data["labels"].index(iso_day)]


def test_trend_counts_open_alerts_per_day_by_severity():
    data = cast(
        "dict[str, Any]", trend_data([mk("o/a", Severity.HIGH, day(12, 1))], [], NOW)
    )
    assert len(data["labels"]) == TREND_DAYS == 365
    assert data["labels"][-1] == "2026-12-09"
    assert series_at(data, "high", "2026-11-30") == 0
    assert series_at(data, "high", "2026-12-01") == 1
    assert series_at(data, "high", "2026-12-09") == 1
    assert series_at(data, "low", "2026-12-09") == 0


def test_trend_closed_alert_counts_until_close_day():
    closed = [closed_mk(Severity.CRITICAL, day(12, 1), day(12, 5, 10))]
    data = cast("dict[str, Any]", trend_data([], closed, NOW))
    assert series_at(data, "critical", "2026-12-01") == 1
    assert series_at(data, "critical", "2026-12-04") == 1
    assert series_at(data, "critical", "2026-12-05") == 0
    assert series_at(data, "critical", "2026-12-09") == 0


def test_trend_same_day_create_and_close_never_counted():
    closed = [closed_mk(Severity.LOW, day(12, 3, 1), day(12, 3, 20))]
    data = cast("dict[str, Any]", trend_data([], closed, NOW))
    assert sum(data["series"]["low"]) == 0


def test_trend_alert_created_before_window_counts_from_first_day():
    old = mk("o/a", Severity.MEDIUM, day(12, 1) - timedelta(days=800))
    data = cast("dict[str, Any]", trend_data([old], [], NOW))
    assert data["series"]["medium"][0] == 1
    assert data["series"]["medium"][-1] == 1


def test_trend_alert_closed_before_window_never_counted():
    created = day(12, 1) - timedelta(days=800)
    closed = [closed_mk(Severity.LOW, created, created + timedelta(days=10))]
    data = cast("dict[str, Any]", trend_data([], closed, NOW))
    assert sum(data["series"]["low"]) == 0


def test_trend_empty_inputs_all_zero():
    data = cast("dict[str, Any]", trend_data([], [], NOW))
    assert list(data["series"]) == ["critical", "high", "medium", "low", "unknown"]
    assert all(sum(col) == 0 and len(col) == 365 for col in data["series"].values())


def test_trend_stacks_open_and_closed_of_same_severity():
    open_alerts = [mk("o/a", Severity.HIGH, day(12, 1))]
    closed = [closed_mk(Severity.HIGH, day(12, 1), day(12, 8))]
    data = cast("dict[str, Any]", trend_data(open_alerts, closed, NOW))
    assert series_at(data, "high", "2026-12-07") == 2
    assert series_at(data, "high", "2026-12-08") == 1


def test_filter_alerts_applies_to_closed_alerts():
    items = [
        closed_mk(Severity.HIGH, T0, T0, repo="o/a", eco="pip"),
        closed_mk(Severity.LOW, T0, T0, repo="o/b", eco="npm"),
        closed_mk(Severity.LOW, T0, T0, scope="development"),
        closed_mk(Severity.LOW, T0, T0, relationship="transitive"),
    ]
    assert filter_alerts(items, ViewParams(repo="o/b")) == [items[1]]
    assert filter_alerts(items, ViewParams(severity=Severity.HIGH)) == [items[0]]
    assert filter_alerts(items, ViewParams(ecosystem="npm")) == [items[1]]
    assert items[2] not in filter_alerts(items, ViewParams(show_dev=False))
    assert items[3] not in filter_alerts(items, ViewParams(show_transitive=False))


def test_chart_data_includes_trend():
    alerts = [mk("o/a", Severity.HIGH, day(12, 1))]
    closed = [closed_mk(Severity.LOW, day(12, 1), day(12, 4))]
    data = cast("dict[str, Any]", _chart_data(alerts, NOW, closed))
    assert data["trend"] == trend_data(alerts, closed, NOW)
    assert "trend" in chart_data(alerts, NOW)


def limit(source: RateLimitSource, reset: datetime | None = None) -> RateLimit:
    return RateLimit(source, reset)


def test_banner_none_without_limits():
    assert rate_limit_banner((), NOW) is None


def test_banner_lists_sources_in_given_order_and_dedupes():
    limits = [
        limit(RateLimitSource.REST),
        limit(RateLimitSource.CLOSED),
        limit(RateLimitSource.REST),
    ]
    banner = rate_limit_banner(limits, NOW)
    assert banner is not None
    assert banner.sources == (RateLimitSource.REST, RateLimitSource.CLOSED)


def test_banner_uses_latest_reset_and_rounds_minutes_up():
    soon = NOW + timedelta(seconds=90)
    later = NOW + timedelta(minutes=10)
    banner = rate_limit_banner(
        [limit(RateLimitSource.REST, soon), limit(RateLimitSource.CLOSED, later)], NOW
    )
    assert banner is not None
    assert banner.reset_at == later
    assert banner.minutes == 10
    for seconds, minutes in ((61, 2), (5, 1), (60, 1)):
        single = rate_limit_banner(
            [limit(RateLimitSource.REST, NOW + timedelta(seconds=seconds))], NOW
        )
        assert single is not None
        assert single.minutes == minutes


def test_banner_without_any_reset_has_no_time():
    banner = rate_limit_banner([limit(RateLimitSource.GRAPHQL)], NOW)
    assert banner is not None
    assert banner.sources == (RateLimitSource.GRAPHQL,)
    assert banner.reset_at is None
    assert banner.minutes is None


def test_banner_ignores_resets_in_the_past():
    past = NOW - timedelta(minutes=1)
    banner = rate_limit_banner([limit(RateLimitSource.REST, past)], NOW)
    assert banner is not None
    assert banner.reset_at is None
    assert banner.minutes is None
    assert banner.reset_passed is True


def test_banner_reset_equal_to_now_counts_as_passed():
    banner = rate_limit_banner([limit(RateLimitSource.REST, NOW)], NOW)
    assert banner is not None
    assert banner.reset_at is None
    assert banner.reset_passed is True


def test_banner_reset_passed_only_when_known_resets_are_all_past():
    unknown = rate_limit_banner([limit(RateLimitSource.GRAPHQL)], NOW)
    upcoming = rate_limit_banner(
        [
            limit(RateLimitSource.REST, NOW - timedelta(minutes=1)),
            limit(RateLimitSource.CLOSED, NOW + timedelta(minutes=3)),
        ],
        NOW,
    )
    assert unknown is not None
    assert unknown.reset_passed is False
    assert upcoming is not None
    assert upcoming.reset_passed is False
    assert upcoming.minutes == 3


def test_trend_uses_utc_day_for_offset_timestamps():
    # 23:30 at UTC-5 on Dec 4 is 04:30 UTC on Dec 5: still open on Dec 4 (UTC),
    # gone on Dec 5. Reading the local date would stop one day early.
    minus_five = timezone(timedelta(hours=-5))
    closed = [
        closed_mk(
            Severity.HIGH,
            datetime(2026, 12, 1, tzinfo=UTC),
            datetime(2026, 12, 4, 23, 30, tzinfo=minus_five),
        )
    ]
    data = cast("dict[str, Any]", trend_data([], closed, NOW))
    assert series_at(data, "high", "2026-12-04") == 1
    assert series_at(data, "high", "2026-12-05") == 0
    # Created 20:00 at UTC-5 on Nov 30 is 01:00 UTC on Dec 1.
    early = [
        closed_mk(
            Severity.LOW,
            datetime(2026, 11, 30, 20, 0, tzinfo=minus_five),
            datetime(2026, 12, 3, tzinfo=UTC),
        )
    ]
    data = cast("dict[str, Any]", trend_data([], early, NOW))
    assert series_at(data, "low", "2026-11-30") == 0
    assert series_at(data, "low", "2026-12-01") == 1


def test_config_missing_lists_only_ok_repos_confirmed_without_config():
    results = [
        replace(_res("o/b", RepoStatus.OK), has_config=False),
        replace(_res("o/a", RepoStatus.OK), has_config=False),
        replace(_res("o/has", RepoStatus.OK), has_config=True),
        _res("o/unknown", RepoStatus.OK),
        replace(_res("o/off", RepoStatus.ALERTS_DISABLED), has_config=False),
        replace(_res("o/old", RepoStatus.OK), has_config=False, archived=True),
    ]
    assert [r.repo for r in config_missing(results)] == ["o/a", "o/b"]


def test_alerts_off_warning_skips_archived_repos():
    results = [
        _res("o/b", RepoStatus.ALERTS_DISABLED),
        replace(_res("o/old", RepoStatus.ALERTS_DISABLED), archived=True),
        _res("o/a", RepoStatus.ALERTS_DISABLED),
        _res("o/on", RepoStatus.OK),
    ]
    assert [r.repo for r in alerts_off_warning(results)] == ["o/a", "o/b"]


PR = "https://github.com/o/a/pull/1"


def actionable(**changes):
    """An alert with a patch and a known fix status: "No PR" unless changed."""
    base = replace(
        mk("o/a", Severity.HIGH, T0), patched_version="2", fix_status=FixStatus.OK
    )
    return replace(base, **changes)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (
            {"patched_version": None, "pr_url": PR, "pr_checks": PrChecks.READY},
            "no_fix",
        ),
        ({"pr_url": PR, "pr_checks": PrChecks.READY}, "merge"),
        ({"pr_url": PR, "pr_checks": PrChecks.FAILING}, "fix_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.CONFLICT}, "fix_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.BLOCKED}, "fix_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.PENDING}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.DRAFT}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.NO_ACCESS}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.UNKNOWN}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": None}, "wait_pr"),
        ({"fix_status": FixStatus.FAILED}, "fix_failed"),
        ({"fix_status": FixStatus.FAILED, "pr_denied": True}, "fix_failed"),
        ({"fix_status": FixStatus.UNKNOWN}, "unknown"),
        ({"pr_denied": True}, "unknown"),
        ({}, "no_pr"),
    ],
)
def test_next_action(changes, expected):
    assert next_action(actionable(**changes)).value == expected


def test_action_labels_in_display_order():
    assert [action_label(a) for a in NextAction] == [
        "Ready to merge",
        "PR needs work",
        "Fix failed",
        "No PR",
        "PR waiting",
        "Unknown",
        "No fix yet",
    ]


def test_action_counts_cover_every_action_in_order():
    counts = action_counts([actionable(), actionable(), actionable(pr_denied=True)])
    assert list(counts) == list(NextAction)
    assert {a: n for a, n in counts.items() if n} == {
        NextAction.NO_PR: 2,
        NextAction.UNKNOWN: 1,
    }


def test_filter_by_action():
    todo, unknown = actionable(), actionable(pr_denied=True)
    assert filter_by_action([todo, unknown], NextAction.UNKNOWN) == [unknown]
    assert filter_by_action([todo, unknown], NextAction.MERGE) == []
    assert filter_by_action([todo, unknown], None) == [todo, unknown]


@pytest.mark.parametrize("chosen", list(Step))
def test_step_round_trips_through_its_link(chosen):
    link = step_href(ViewParams(severity=Severity.LOW), chosen)
    query = dict(parse_qsl(urlsplit(link).query))
    expected = ViewParams(action=chosen, severity=Severity.LOW)
    assert parse_view_params(query, REPOS, ECOS) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("by_hand", Step.BY_HAND),
        ("fix_failed", Step.BY_HAND),  # old bookmarks
        ("no_pr", Step.BY_HAND),
        ("merge", Step.MERGE),
        ("unknown", Step.UNKNOWN),
        ("MERGE", None),
        ("nope", None),
        ("", None),
    ],
)
def test_action_param_takes_tabs_and_old_bookmarks(value, expected):
    assert parse_view_params({"action": value}, REPOS, ECOS).action is expected


def test_step_labels_in_tab_order():
    assert [step_label(s) for s in Step] == [
        "Ready to merge",
        "Update by hand",
        "PR needs work",
        "PR waiting",
        "No fix yet",
        "Unknown",
    ]


def test_failed_fix_and_missing_pull_request_are_one_step():
    failed = actionable(fix_status=FixStatus.FAILED)
    alerts = [actionable(), failed, actionable(pr_denied=True)]
    assert [step(a) for a in alerts] == [Step.BY_HAND, Step.BY_HAND, Step.UNKNOWN]
    counts = step_counts(alerts)
    assert list(counts) == list(Step)
    assert {s: n for s, n in counts.items() if n} == {Step.BY_HAND: 2, Step.UNKNOWN: 1}


@pytest.mark.parametrize(
    ("repos", "names"),
    [
        (["me/app", "me/lib"], ["app", "lib"]),
        (["me/app", "you/app"], ["me/app", "you/app"]),
        (["x"], ["x"]),
        ([], []),
    ],
)
def test_repo_names_drop_an_owner_that_says_nothing(repos, names):
    assert repo_names(repos) == dict(zip(repos, names, strict=True))


def test_links_keep_the_action_and_action_links_keep_the_rest():
    params = ViewParams(action=Step.MERGE, repo="o/a")
    assert "action=merge" in severity_href(params, Severity.LOW)
    assert "action=merge" in sort_href(params, SortKey.AGE)
    assert step_href(params, Step.BY_HAND) == "/?repo=o%2Fa&action=by_hand"
    assert step_href(params, None) == "/?repo=o%2Fa"


def test_chart_data_trend_can_use_other_alerts():
    one, two = actionable(), actionable(number=2)
    plain = _chart_data([one], T0)
    wider = _chart_data([one], T0, trend_open=[one, two])
    assert wider["trend"] == _chart_data([one, two], T0)["trend"]
    assert wider["trend"] != plain["trend"]
    assert {k: v for k, v in wider.items() if k != "trend"} == {
        k: v for k, v in plain.items() if k != "trend"
    }


def test_package_groups_merge_repos():
    low = replace(mk("o/a", Severity.LOW, T0), patched_version="2")
    crit = replace(mk("o/b", Severity.CRITICAL, T0), patched_version="1")
    high = replace(mk("o/b", Severity.HIGH, T0, n=2), patched_version="2")
    (group,) = package_groups([low, crit, high])
    assert (group.package, group.ecosystem) == ("p", "pip")
    assert group.severity is Severity.CRITICAL
    assert group.repo_count == 2
    assert group.patched_versions == ("1", "2")
    assert group.alerts == (crit, high, low)


def test_same_name_in_two_ecosystems_stays_apart():
    groups = package_groups(
        [mk("o/a", Severity.LOW, T0, eco=eco) for eco in ("pip", "npm")]
    )
    assert [(g.package, g.ecosystem) for g in groups] == [("p", "npm"), ("p", "pip")]


def test_package_groups_order():
    alerts = [
        mk("o/a", Severity.HIGH, T0, pkg="b"),
        mk("o/a", Severity.HIGH, T0, pkg="A"),
        *[mk("o/a", Severity.HIGH, T0, pkg="z", n=n) for n in (1, 2)],
        *[mk("o/a", Severity.LOW, T0, pkg="many", n=n) for n in (1, 2, 3)],
        mk("o/a", Severity.CRITICAL, T0, pkg="y"),
    ]
    order = [g.package for g in package_groups(alerts)]
    assert order == ["y", "z", "A", "b", "many"]


def test_package_group_without_patch():
    (group,) = package_groups([mk("o/a", Severity.LOW, T0)])
    assert group.patched_versions == ()
    assert group.actions == ((NextAction.NO_FIX, 1),)


def test_package_group_actions_skip_zero_and_keep_display_order():
    (group,) = package_groups(
        [
            actionable(patched_version=None),
            actionable(),
            actionable(fix_status=FixStatus.FAILED),
            actionable(),
        ]
    )
    assert group.actions == (
        (NextAction.FIX_FAILED, 1),
        (NextAction.NO_PR, 2),
        (NextAction.NO_FIX, 1),
    )


def test_package_groups_of_nothing():
    assert package_groups([]) == []


def test_grouping_param():
    grouped = ViewParams(group=Grouping.PACKAGE)
    assert parse_view_params({"group": "package"}, REPOS, ECOS) == grouped
    assert parse_view_params({"group": "nope"}, REPOS, ECOS) == ViewParams()
    assert to_query(grouped) == "/?group=package"
    assert to_query(ViewParams(group=Grouping.ALERTS)) == "/"


def test_links_keep_the_grouping():
    params = ViewParams(group=Grouping.PACKAGE, severity=Severity.LOW, repo="o/a")
    assert "group=package" in severity_href(params, Severity.HIGH)
    assert "group=package" in step_href(params, Step.MERGE)
    assert clear_href(params) == "/?group=package"
    assert group_href(params, Grouping.ALERTS) == "/?severity=low&repo=o%2Fa"


def test_action_phrases_read_well_after_a_count():
    phrases = {a: (action_phrase(a, 1), action_phrase(a, 2)) for a in NextAction}
    assert phrases == {
        NextAction.MERGE: ("1 ready to merge", "2 ready to merge"),
        NextAction.FIX_PR: ("1 PR needs work", "2 PRs need work"),
        NextAction.FIX_FAILED: ("1 fix failed", "2 fixes failed"),
        NextAction.NO_PR: ("1 without a PR", "2 without a PR"),
        NextAction.WAIT_PR: ("1 PR waiting", "2 PRs waiting"),
        NextAction.UNKNOWN: ("1 unknown", "2 unknown"),
        NextAction.NO_FIX: ("1 without a fix", "2 without a fix"),
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Lodash \t  proto ", "Lodash proto"),
        ("   ", ""),
        ("a\x00b\u202ec", "a b c"),
        ("x" * (MAX_SEARCH + 5), "x" * MAX_SEARCH),
    ],
)
def test_search_text_is_tidied(raw: str, expected: str) -> None:
    assert parse_view_params({"q": raw}, REPOS, ECOS).search == expected


def test_search_survives_every_link_except_clear() -> None:
    params = ViewParams(search="a&b ü")
    links = (
        severity_href(params, Severity.HIGH),
        step_href(params, Step.MERGE),
        group_href(params, Grouping.PACKAGE),
        sort_href(params, SortKey.AGE),
    )
    for link in links:
        assert ("q", "a&b ü") in parse_qsl(urlsplit(link).query), link
    assert "q=" not in clear_href(params)
    assert "q=" not in to_query(ViewParams())


@pytest.mark.parametrize(
    ("search", "found"),
    [
        ("", [1, 2]),
        ("LODASH", [1]),
        ("ghsa-aaaa", [1]),
        ("cve-2026-2", [2]),
        ("pollution", [1]),
        ("lodash pollution", [1]),
        ("lodash smuggling", []),
        ("o/a", []),
    ],
)
def test_search_needs_every_word_in_the_name_ids_or_summary(
    search: str, found: list[int]
) -> None:
    alerts = [
        replace(
            mk("o/a", Severity.HIGH, T0, pkg="lodash", n=1),
            summary="Prototype Pollution",
            ghsa_id="GHSA-aaaa-bbbb-cccc",
        ),
        replace(
            mk("o/a", Severity.HIGH, T0, pkg="urllib3", n=2),
            summary="Request smuggling",
            cve_id="CVE-2026-2222",
        ),
    ]
    assert [a.number for a in filter_by_search(alerts, search)] == found


def test_new_only_needs_an_exact_1_and_survives_links() -> None:
    assert parse_view_params({"new": "1"}, REPOS, ECOS).new_only
    assert not parse_view_params({"new": "yes"}, REPOS, ECOS).new_only
    params = ViewParams(new_only=True)
    assert severity_href(params, Severity.LOW) == "/?severity=low&new=1"
    assert new_href(params) == "/"
    assert new_href(ViewParams()) == "/?new=1"
    assert clear_href(params) == "/"
