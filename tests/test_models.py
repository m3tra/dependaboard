from datetime import UTC, datetime

import pytest

from dependaboard.models import (
    Alert,
    RepoResult,
    RepoStatus,
    Severity,
    Snapshot,
    parse_alert,
    parse_repo,
    safe_github_url,
    safe_repo_settings_url,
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
def test_settings_url_rejects(value):
    assert safe_repo_settings_url(value) is None
