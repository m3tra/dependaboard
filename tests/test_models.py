import math
from datetime import UTC, datetime

import pytest

from dependaboard.models import (
    FIX_TITLE_MAX,
    ROLLUP_DENIED,
    Alert,
    ClosedAlert,
    FixStatus,
    PrChecks,
    RepoResult,
    RepoStatus,
    Severity,
    Snapshot,
    classify_pr_checks,
    make_fix_failure,
    parse_alert,
    parse_closed_alert,
    parse_repo,
    safe_github_url,
    safe_repo_settings_url,
    safe_repo_url,
)
from tests.conftest import alert_json, repo_json


def test_parse_alert_valid():
    a = parse_alert(alert_json(), "me/app")
    assert a is not None
    assert a.repo == "me/app"
    assert a.number == 1
    assert a.package == "requests"
    assert a.ecosystem == "pip"
    assert a.severity is Severity.HIGH
    assert a.summary == "Bad thing"
    assert a.ghsa_id == "GHSA-xxxx-yyyy-zzzz"
    assert a.manifest_path == "requirements.txt"
    assert a.created_at == datetime(2026, 11, 1, tzinfo=UTC)
    assert a.patched_version == "2.32.0"
    assert a.html_url == "https://github.com/me/app/security/dependabot/1"


def test_parse_alert_optional_fields_missing():
    raw = alert_json(security_vulnerability={"first_patched_version": None})
    del raw["security_advisory"]["summary"]
    del raw["html_url"]
    a = parse_alert(raw, "me/app")
    assert a is not None
    assert a.patched_version is None
    assert a.summary == ""
    assert a.html_url is None


def test_parse_alert_unknown_severity():
    raw = alert_json()
    raw["security_advisory"]["severity"] = "bogus"
    a = parse_alert(raw, "me/app")
    assert a is not None
    assert a.severity is Severity.UNKNOWN


def test_parse_alert_naive_created_at_assumed_utc():
    a = parse_alert(alert_json(created_at="2026-11-01T00:00:00"), "me/app")
    assert a is not None
    assert a.created_at == datetime(2026, 11, 1, tzinfo=UTC)


def test_parse_alert_bad_created_at_returns_none():
    assert parse_alert(alert_json(created_at="yesterday"), "me/app") is None


def test_parse_alert_missing_package_returns_none():
    raw = alert_json()
    del raw["dependency"]["package"]
    assert parse_alert(raw, "me/app") is None


@pytest.mark.parametrize("raw", [None, [], "x"])
def test_parse_alert_non_dict_returns_none(raw):
    assert parse_alert(raw, "me/app") is None


def test_parse_alert_number_must_be_int():
    assert parse_alert(alert_json(number="1"), "me/app") is None


def test_parse_alert_failure_logs_warning_without_payload(caplog):
    with caplog.at_level("WARNING"):
        parse_alert(alert_json(number=7, created_at="SECRET-yesterday"), "me/app")
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["Skipping malformed alert 7 in me/app"]
    assert "SECRET-yesterday" not in caplog.text


@pytest.mark.parametrize("number", [True, False])
def test_parse_alert_bool_number_rejected_and_not_logged_as_number(number, caplog):
    with caplog.at_level("WARNING"):
        assert parse_alert(alert_json(number=number), "me/app") is None
    assert [r.getMessage() for r in caplog.records] == [
        "Skipping malformed alert ? in me/app"
    ]


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "http://github.com/x",
        "https://github.com.evil.com/x",
        "https://evil.com/https://github.com/",
        "https://github.com",
        "https://github.com?x",
        "https://github.com#x",
        "https://GITHUB.COM/x",
        "https://u@github.com/x",
        "https://github.com:443/x",
        "https://github.com/x\n",
        "https://github.com/a/../b",
        "https://github.com/a/./b",
        "https://github.com//evil.com",
        "https://github.com/a?x=1",
        "https://github.com/a#frag",
        "https://github.com/a b",
        "https://github.com/a\\b",
        "https://github.com/a/%2e%2e/b",
        None,
        5,
    ],
)
def test_safe_github_url_rejects(value):
    assert safe_github_url(value) is None


def test_safe_github_url_accepts_github():
    url = "https://github.com/me/app/security/dependabot/1"
    assert safe_github_url(url) == url


@pytest.mark.parametrize(
    "raw",
    [
        repo_json(name="../x"),
        repo_json(name="a/b"),
        repo_json(name=""),
        repo_json(name="a" * 101),
        repo_json(owner="me?x=1"),
        repo_json(name="app\n"),
        repo_json(owner="me\n"),
        repo_json(name="."),
        repo_json(name=".."),
        repo_json(owner="."),
        repo_json(owner=".."),
        None,
        "x",
    ],
)
def test_parse_repo_rejects_bad_names(raw):
    assert parse_repo(raw) is None


def test_parse_repo_valid():
    r = parse_repo(repo_json())
    assert r is not None
    assert r.full_name == "me/app"
    assert r.fork is False
    assert r.archived is False


def test_snapshot_alerts_only_from_ok_results():
    ok_alert = parse_alert(alert_json(), "me/app")
    bad_alert = parse_alert(alert_json(number=2), "me/old")
    assert isinstance(ok_alert, Alert)
    assert isinstance(bad_alert, Alert)
    ok = RepoResult("me/app", RepoStatus.OK, (ok_alert,))
    disabled = RepoResult("me/old", RepoStatus.ALERTS_DISABLED, (bad_alert,))
    snap = Snapshot((ok, disabled), datetime(2026, 11, 2, tzinfo=UTC))
    assert snap.alerts == [ok_alert]
    assert snap.repos_with(RepoStatus.ALERTS_DISABLED) == [disabled]


def test_severity_rank_order():
    assert (
        Severity.CRITICAL.rank
        > Severity.HIGH.rank
        > Severity.MEDIUM.rank
        > Severity.LOW.rank
        > Severity.UNKNOWN.rank
    )


def test_settings_url_valid():
    assert (
        safe_repo_settings_url("me/app")
        == "https://github.com/me/app/settings/security_analysis"
    )


@pytest.mark.parametrize(
    "value",
    ["app", "a/b/c", "../app", "me/..", "", 'me/x" onmouseover=', "me/app\n", None, 42],
)
def test_repo_urls_reject(value):
    assert safe_repo_settings_url(value) is None
    assert safe_repo_url(value) is None


def test_repo_url_valid():
    assert safe_repo_url("me/app") == "https://github.com/me/app"


def test_parse_alert_risk_fields():
    raw = alert_json(
        dependency={
            "package": {"name": "requests", "ecosystem": "pip"},
            "manifest_path": "r.txt",
            "scope": "development",
            "relationship": "transitive",
        },
        security_advisory={
            "ghsa_id": "GHSA-xxxx-yyyy-zzzz",
            "summary": "Bad thing",
            "severity": "high",
            "cvss": {"score": 7.5},
            "epss": {"percentage": 0.25},
        },
    )
    a = parse_alert(raw, "me/app")
    assert a is not None
    assert a.scope == "development"
    assert a.relationship == "transitive"
    assert a.cvss == 7.5
    assert a.epss == pytest.approx(25.0)  # GitHub sends a 0..1 fraction


def test_parse_alert_risk_fields_default_none():
    a = parse_alert(alert_json(), "me/app")
    assert a is not None
    assert (a.scope, a.relationship, a.epss, a.cvss) == (None, None, None, None)
    assert a.fix_status is FixStatus.UNKNOWN
    assert a.fix_failure is None


def _with_dependency(**extra):
    dep = {"package": {"name": "requests", "ecosystem": "pip"}, **extra}
    return alert_json(dependency=dep)


@pytest.mark.parametrize("value", ["RUNTIME", "x<script>", 5, None, ["runtime"]])
def test_parse_alert_rejects_odd_scope(value):
    a = parse_alert(_with_dependency(scope=value), "me/app")
    assert a is not None
    assert a.scope is None


@pytest.mark.parametrize("value", ["sideways", 7, None])
def test_parse_alert_rejects_odd_relationship(value):
    a = parse_alert(_with_dependency(relationship=value), "me/app")
    assert a is not None
    assert a.relationship is None


@pytest.mark.parametrize("scope", ["runtime", "development"])
def test_parse_alert_accepts_known_scopes(scope):
    a = parse_alert(_with_dependency(scope=scope), "me/app")
    assert a is not None
    assert a.scope == scope


@pytest.mark.parametrize("rel", ["direct", "transitive", "inconclusive"])
def test_parse_alert_accepts_known_relationships(rel):
    a = parse_alert(_with_dependency(relationship=rel), "me/app")
    assert a is not None
    assert a.relationship == rel


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("4.0.3", "4.0.3"),
        (">= 0.4.5,< 0.5.0", ">= 0.4.5,< 0.5.0"),
        ("  4.0.3\n", "4.0.3"),
        ("4.0\u202e.3\x00", "4.0.3"),
        ("9" * 150, "9" * 100),
        ("", ""),
        (None, ""),
        (5, ""),
        (["4.0.3"], ""),
    ],
)
def test_installed_version_is_kept_as_sent_but_clean(sent, kept):
    parsed = parse_alert(_with_dependency(version_requirement=sent), "me/app")
    assert parsed is not None
    assert parsed.installed == kept


def test_alert_without_an_installed_version():
    parsed = parse_alert(alert_json(), "me/app")
    assert parsed is not None
    assert parsed.installed == ""


def _with_advisory(**extra):
    adv = {"ghsa_id": "G", "summary": "s", "severity": "high", **extra}
    return alert_json(security_advisory=adv)


_ODD_NUMBERS = ["0.5", True, None, math.nan, math.inf, -math.inf, -1]


@pytest.mark.parametrize("value", [*_ODD_NUMBERS, 1.01, 101])
def test_parse_alert_rejects_odd_epss(value):
    a = parse_alert(_with_advisory(epss={"percentage": value}), "me/app")
    assert a is not None
    assert a.epss is None


@pytest.mark.parametrize("value", [*_ODD_NUMBERS, 10.5])
def test_parse_alert_rejects_odd_cvss(value):
    a = parse_alert(_with_advisory(cvss={"score": value}), "me/app")
    assert a is not None
    assert a.cvss is None


@pytest.mark.parametrize(("value", "expected"), [(0, 0.0), (1, 100.0), (0.0035, 0.35)])
def test_parse_alert_epss_bounds_inclusive(value, expected):
    a = parse_alert(_with_advisory(epss={"percentage": value}), "me/app")
    assert a is not None
    assert a.epss == pytest.approx(expected)


def test_parse_alert_cvss_bounds_inclusive():
    a = parse_alert(_with_advisory(cvss={"score": 10}), "me/app")
    assert a is not None
    assert a.cvss == 10.0


def _severities(v3, v4):
    return {"cvss_v3": {"score": v3}, "cvss_v4": {"score": v4}}


@pytest.mark.parametrize(
    ("advisory", "expected"),
    [
        # GitHub sends 0.0 or null for a CVSS version that has no score.
        ({"cvss": {"score": None}, "cvss_severities": _severities(0.0, 8.7)}, 8.7),
        ({"cvss": {"score": 0.0}, "cvss_severities": _severities(0.0, 8.7)}, 8.7),
        ({"cvss": {"score": 7.5}, "cvss_severities": _severities(7.5, 8.7)}, 7.5),
        ({"cvss_severities": _severities(6.1, 8.7)}, 6.1),
        ({"cvss": {"score": 0.0}, "cvss_severities": _severities(0.0, 0.0)}, None),
        ({"cvss": {"score": 0.0}, "cvss_severities": _severities(0.0, 11)}, None),
        ({"cvss": {"score": 0.0}, "cvss_severities": "odd"}, None),
        ({"cvss": {"score": 0.0}}, None),
    ],
)
def test_parse_alert_cvss_falls_back_to_v4_and_drops_zero(advisory, expected):
    a = parse_alert(_with_advisory(**advisory), "me/app")
    assert a is not None
    assert a.cvss == expected


def test_make_fix_failure_truncates_and_falls_back():
    assert len(make_fix_failure("x" * 10_000).title) == FIX_TITLE_MAX == 200
    assert make_fix_failure("Could not update").title == "Could not update"
    for bad in ("", None, 5):
        assert make_fix_failure(bad).title == "Dependabot update failed"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Could\n not\tupdate  ", "Could not update"),
        ("\u202eevil\u202c", "evil"),
        ("a\u200bb", "ab"),
        ("\x00x\x1b[2J", "x[2J"),
        ("a\u2028b", "a b"),
    ],
)
def test_make_fix_failure_cleans_title(raw, expected):
    assert make_fix_failure(raw).title == expected


@pytest.mark.parametrize("raw", ["   ", "\n\t", "\u202e\u202c", "\x00\x01"])
def test_make_fix_failure_blank_after_cleaning_falls_back(raw):
    assert make_fix_failure(raw).title == "Dependabot update failed"


def test_make_fix_failure_cleans_before_truncating():
    assert make_fix_failure(" " * 150 + "x" * 300).title == "x" * FIX_TITLE_MAX


def test_parse_alert_negative_zero_is_plain_zero():
    a = parse_alert(_with_advisory(epss={"percentage": -0.0}), "me/app")
    assert a is not None
    assert a.epss is not None
    assert a.epss == 0.0
    assert math.copysign(1.0, a.epss) == 1.0


def test_make_fix_failure_truncation_leaves_no_trailing_space():
    title = make_fix_failure("x" * (FIX_TITLE_MAX - 1) + " " + "y" * 50).title
    assert title == "x" * (FIX_TITLE_MAX - 1)


def _dependency(**extra: object) -> dict:
    return {
        "package": {"name": "requests", "ecosystem": "pip"},
        "manifest_path": "requirements.txt",
        **extra,
    }


def test_parse_closed_alert_uses_fixed_at():
    raw = alert_json(state="fixed", fixed_at="2026-11-05T00:00:00Z")
    closed = parse_closed_alert(raw, "me/app")
    assert closed is not None
    assert closed.closed_at == datetime(2026, 11, 5, tzinfo=UTC)
    assert closed.created_at == datetime(2026, 11, 1, tzinfo=UTC)
    assert closed.severity is Severity.HIGH
    assert closed.repo == "me/app"
    assert closed.ecosystem == "pip"


def test_parse_closed_alert_falls_back_to_dismissed_then_auto_dismissed():
    dismissed = alert_json(fixed_at=None, dismissed_at="2026-11-06T00:00:00Z")
    auto = alert_json(auto_dismissed_at="2026-11-07T00:00:00Z")
    first = parse_closed_alert(dismissed, "me/app")
    second = parse_closed_alert(auto, "me/app")
    assert first is not None
    assert first.closed_at == datetime(2026, 11, 6, tzinfo=UTC)
    assert second is not None
    assert second.closed_at == datetime(2026, 11, 7, tzinfo=UTC)


@pytest.mark.parametrize(
    "extra",
    [{}, {"fixed_at": "garbage"}, {"fixed_at": 5}],
)
def test_parse_closed_alert_skips_missing_or_bad_close_date(extra):
    assert parse_closed_alert(alert_json(**extra), "me/app") is None


@pytest.mark.parametrize("raw", [None, [], "x"])
def test_parse_closed_alert_skips_non_dict_entries(raw):
    assert parse_closed_alert(raw, "me/app") is None


def test_parse_closed_alert_skips_missing_created_at():
    raw = alert_json(fixed_at="2026-11-05T00:00:00Z")
    del raw["created_at"]
    assert parse_closed_alert(raw, "me/app") is None


def test_parse_closed_alert_allow_lists_scope_and_relationship():
    base = {"fixed_at": "2026-11-05T00:00:00Z"}
    evil = parse_closed_alert(
        alert_json(**base, dependency=_dependency(scope="evil", relationship="x")),
        "me/app",
    )
    dependency = _dependency(scope="development", relationship="transitive")
    good = parse_closed_alert(alert_json(**base, dependency=dependency), "me/app")
    assert evil is not None
    assert evil.scope is None
    assert evil.relationship is None
    assert good is not None
    assert good.scope == "development"
    assert good.relationship == "transitive"


def test_snapshot_closed_only_from_ok_repos():
    when = datetime(2026, 11, 5, tzinfo=UTC)
    item = ClosedAlert("a/b", Severity.LOW, "pip", when, when)
    snap = Snapshot(
        (
            RepoResult("a/b", RepoStatus.OK, (), "", (item,)),
            RepoResult("a/c", RepoStatus.ERROR, (), "", (item,)),
        ),
        when,
    )
    assert snap.closed == [item]


HOSTILE_DATE = "0001-01-01T00:00:00+05:00"


def test_parse_closed_alert_skips_dates_that_overflow_utc_conversion():
    assert (
        parse_closed_alert(
            alert_json(created_at=HOSTILE_DATE, fixed_at="2026-11-05T00:00:00Z"),
            "me/app",
        )
        is None
    )
    assert parse_closed_alert(alert_json(fixed_at=HOSTILE_DATE), "me/app") is None


def test_parse_closed_alert_falls_back_past_overflowing_close_date():
    raw = alert_json(fixed_at=HOSTILE_DATE, dismissed_at="2026-11-06T00:00:00Z")
    closed = parse_closed_alert(raw, "me/app")
    assert closed is not None
    assert closed.closed_at == datetime(2026, 11, 6, tzinfo=UTC)


def test_parse_alert_skips_created_at_that_overflows_utc_conversion():
    assert parse_alert(alert_json(created_at=HOSTILE_DATE), "me/app") is None


def test_snapshot_rate_limits_default_empty():
    assert Snapshot((), datetime(2026, 12, 9, tzinfo=UTC)).rate_limits == ()


def _pull(**overrides: object) -> dict:
    pull: dict = {
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "statusCheckRollup": {"state": "SUCCESS"},
    }
    pull.update(overrides)
    return pull


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, PrChecks.READY),
        ({"statusCheckRollup": None}, PrChecks.READY),
        ({"mergeStateStatus": "HAS_HOOKS"}, PrChecks.READY),
        ({"isDraft": True}, PrChecks.DRAFT),
        ({"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}, PrChecks.CONFLICT),
        (
            {"statusCheckRollup": {"state": "FAILURE"}, "mergeStateStatus": "UNSTABLE"},
            PrChecks.FAILING,
        ),
        ({"statusCheckRollup": {"state": "ERROR"}}, PrChecks.FAILING),
        ({"mergeStateStatus": "UNSTABLE"}, PrChecks.FAILING),
        ({"statusCheckRollup": {"state": "PENDING"}}, PrChecks.PENDING),
        ({"statusCheckRollup": {"state": "EXPECTED"}}, PrChecks.PENDING),
        ({"mergeStateStatus": "BLOCKED"}, PrChecks.BLOCKED),
        ({"mergeStateStatus": "BEHIND"}, PrChecks.BLOCKED),
        ({"mergeStateStatus": "UNKNOWN", "mergeable": "UNKNOWN"}, PrChecks.UNKNOWN),
        ({"mergeStateStatus": "<script>"}, PrChecks.UNKNOWN),
        ({"mergeStateStatus": None, "statusCheckRollup": "x"}, PrChecks.UNKNOWN),
        ({"statusCheckRollup": {"state": ["FAILURE"]}}, PrChecks.READY),
        ({"mergeStateStatus": ["CLEAN"]}, PrChecks.UNKNOWN),
    ],
)
def test_classify_pr_checks(overrides, expected):
    assert classify_pr_checks(_pull(**overrides)) is expected


def test_classify_pr_checks_denied_rollup_is_missing_permission():
    pull = _pull(statusCheckRollup={"state": ROLLUP_DENIED}, mergeStateStatus="BLOCKED")
    assert classify_pr_checks(pull) is PrChecks.NO_ACCESS


@pytest.mark.parametrize(
    ("raw", "expected"), [("CVE-2026-1", "CVE-2026-1"), (None, "")]
)
def test_parse_alert_cve_is_optional(raw: str | None, expected: str) -> None:
    advisory = {"ghsa_id": "G", "summary": "s", "severity": "high", "cve_id": raw}
    alert = parse_alert(alert_json(security_advisory=advisory), "me/app")
    assert alert is not None
    assert alert.cve_id == expected
