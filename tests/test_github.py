import inspect
import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from dependaboard import github
from dependaboard.access import FixedAccess
from dependaboard.github import (
    FIX_QUERY,
    FetchError,
    GitHubClient,
    Progress,
    Setup,
    SetupNeeded,
    TokenRejected,
    build_client,
    classify_error,
    is_allowed_next_url,
    parse_reset,
)
from dependaboard.models import (
    FixStatus,
    NpmBlocker,
    NpmUpdate,
    PrChecks,
    RateLimitSource,
    Repo,
    RepoResult,
    RepoStatus,
    Snapshot,
)
from tests.conftest import (
    GRAPHQL_URL,
    alert_json,
    gql_node,
    graphql_page,
    repo_json,
)

REPOS_URL = "https://api.github.com/user/repos"


def link(url: str) -> dict[str, str]:
    return {"Link": f'<{url}>; rel="next"'}


async def test_build_client_headers():
    client = build_client("t")
    try:
        assert client.headers["Authorization"] == "Bearer t"
        assert client.headers["X-GitHub-Api-Version"] == "2022-11-28"
        assert client.headers["Accept"] == "application/vnd.github+json"
        assert client.headers["User-Agent"] == "dependaboard"
        assert client.follow_redirects is False
        assert str(client.base_url).rstrip("/") == "https://api.github.com"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.github.com/x?page=2", True),
        ("http://api.github.com/x", False),
        ("https://evil.com/x", False),
        ("https://api.github.com.evil.com/x", False),
        ("not a url", False),
        ("https://u@api.github.com/x", False),
        ("https://u:p@api.github.com/x", False),
        ("https://api.github.com:8443/x", False),
        ("https://api.github.com:443/x", True),
        ("https://API.GITHUB.COM/x", True),
    ],
)
def test_is_allowed_next_url(url, expected):
    assert is_allowed_next_url(url) is expected


@respx.mock
async def test_list_owned_repos_follows_pagination():
    page1 = respx.get(
        REPOS_URL, params={"affiliation": "owner", "per_page": "100"}
    ).respond(
        200,
        json=[repo_json(name="a")],
        headers=link("https://api.github.com/user/repos?page=2"),
    )
    page2 = respx.get(REPOS_URL, params={"page": "2"}).respond(
        200, json=[repo_json(name="b")]
    )
    async with build_client("t") as client:
        repos = await GitHubClient(client).list_owned_repos(True, True)
    assert [r.name for r in repos] == ["a", "b"]
    assert page1.calls[0].request.url.query == b"affiliation=owner&per_page=100"
    assert page2.called


@respx.mock
async def test_pagination_refuses_off_host_next(caplog):
    respx.get(REPOS_URL).respond(
        200, json=[repo_json(name="a")], headers=link("https://evil.com/x")
    )
    evil = respx.get("https://evil.com/x").respond(200, json=[repo_json(name="evil")])
    async with build_client("t") as client:
        with caplog.at_level(logging.WARNING):
            repos = await GitHubClient(client).list_owned_repos(True, True)
    assert [r.name for r in repos] == ["a"]
    assert evil.called is False
    assert any(
        r.levelno == logging.WARNING and "Refusing" in r.getMessage()
        for r in caplog.records
    )


@respx.mock
async def test_pagination_refuses_http_next():
    respx.get(REPOS_URL).respond(
        200,
        json=[repo_json(name="a")],
        headers=link("http://api.github.com/user/repos?page=2"),
    )
    insecure = respx.get(
        "http://api.github.com/user/repos", params={"page": "2"}
    ).respond(200, json=[repo_json(name="b")])
    async with build_client("t") as client:
        repos = await GitHubClient(client).list_owned_repos(True, True)
    assert [r.name for r in repos] == ["a"]
    assert insecure.called is False


@respx.mock
async def test_pagination_stops_at_max_pages(monkeypatch):
    monkeypatch.setattr(github, "MAX_PAGES", 3)
    route = respx.get(url__startswith=REPOS_URL).respond(
        200,
        json=[repo_json(name="a")],
        headers=link("https://api.github.com/user/repos?page=9"),
    )
    async with build_client("t") as client:
        await GitHubClient(client).list_owned_repos(True, True)
    assert route.call_count == 3


@pytest.mark.parametrize(
    ("forks", "archived", "expected"),
    [
        (False, False, ["plain"]),
        (True, False, ["plain", "fork"]),
        (False, True, ["plain", "arch"]),
        (True, True, ["plain", "fork", "arch"]),
    ],
)
@respx.mock
async def test_list_owned_repos_filters_forks_and_archived(forks, archived, expected):
    respx.get(REPOS_URL).respond(
        200,
        json=[
            repo_json(name="plain"),
            repo_json(name="fork", fork=True),
            repo_json(name="arch", archived=True),
        ],
    )
    async with build_client("t") as client:
        repos = await GitHubClient(client).list_owned_repos(forks, archived)
    assert [r.name for r in repos] == expected


@respx.mock
async def test_list_owned_repos_skips_invalid_names():
    respx.get(REPOS_URL).respond(
        200,
        json=[
            repo_json(name="ok"),
            repo_json(name=".."),
            repo_json(name="a/b"),
            "junk",
            None,
        ],
    )
    async with build_client("t") as client:
        repos = await GitHubClient(client).list_owned_repos(True, True)
    assert [r.name for r in repos] == ["ok"]


@respx.mock
async def test_non_list_json_raises_fetch_error():
    respx.get(REPOS_URL).respond(200, json={"message": "hi"})
    async with build_client("t") as client:
        with pytest.raises(FetchError) as exc:
            await GitHubClient(client).list_owned_repos(True, True)
    assert exc.value.status is RepoStatus.ERROR


@respx.mock
async def test_invalid_json_raises_fetch_error():
    respx.get(REPOS_URL).respond(200, content=b"<html>")
    async with build_client("t") as client:
        with pytest.raises(FetchError) as exc:
            await GitHubClient(client).list_owned_repos(True, True)
    assert exc.value.status is RepoStatus.ERROR


RATE = "GitHub rate limit reached"
DISABLED = "Dependabot alerts are off"
NO_ACCESS = "Token lacks access (needs Dependabot alerts: read)"


@pytest.mark.parametrize(
    ("code", "kwargs", "status", "message"),
    [
        (
            403,
            {"headers": {"x-ratelimit-remaining": "0"}},
            RepoStatus.RATE_LIMITED,
            RATE,
        ),
        (403, {"headers": {"retry-after": "60"}}, RepoStatus.RATE_LIMITED, RATE),
        (
            403,
            {"json": {"message": "You have exceeded a secondary rate limit."}},
            RepoStatus.RATE_LIMITED,
            RATE,
        ),
        (429, {}, RepoStatus.RATE_LIMITED, RATE),
        (401, {}, RepoStatus.FORBIDDEN, "Token rejected (invalid or expired)"),
        (
            403,
            {
                "json": {
                    "message": "Dependabot alerts are disabled for this repository."
                }
            },
            RepoStatus.ALERTS_DISABLED,
            DISABLED,
        ),
        (
            403,
            {
                "json": {
                    "message": (
                        "Dependabot alerts are not available for archived repositories."
                    )
                }
            },
            RepoStatus.ALERTS_DISABLED,
            DISABLED,
        ),
        (
            403,
            {"json": {"message": "Resource not accessible by personal access token"}},
            RepoStatus.FORBIDDEN,
            NO_ACCESS,
        ),
        (403, {"content": b"<html>nope"}, RepoStatus.FORBIDDEN, NO_ACCESS),
        (403, {"json": ["not", "a", "dict"]}, RepoStatus.FORBIDDEN, NO_ACCESS),
        (404, {}, RepoStatus.ERROR, "GitHub returned HTTP 404"),
        (502, {}, RepoStatus.ERROR, "GitHub returned HTTP 502"),
        (301, {}, RepoStatus.ERROR, "GitHub returned HTTP 301"),
    ],
)
def test_classify_error(code, kwargs, status, message):
    err = classify_error(httpx.Response(code, **kwargs))
    assert isinstance(err, FetchError)
    assert err.status is status
    assert err.message == message


@respx.mock
async def test_get_timeout_becomes_fetch_error():
    respx.get(REPOS_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    async with build_client("t") as client:
        with pytest.raises(FetchError) as exc:
            await GitHubClient(client)._get("/user/repos")
    assert exc.value.status is RepoStatus.ERROR
    assert "timed out" in exc.value.message


@respx.mock
async def test_get_network_error_becomes_fetch_error():
    respx.get(REPOS_URL).mock(side_effect=httpx.ConnectError("down"))
    async with build_client("t") as client:
        with pytest.raises(FetchError) as exc:
            await GitHubClient(client)._get("/user/repos")
    assert exc.value.status is RepoStatus.ERROR
    assert "Network error" in exc.value.message


@respx.mock
async def test_rate_limited_client_sends_no_more_requests():
    route = respx.get(REPOS_URL).respond(429)
    async with build_client("t") as client:
        gh = GitHubClient(client)
        with pytest.raises(FetchError) as first:
            await gh._get("/user/repos")
        assert first.value.status is RepoStatus.RATE_LIMITED
        calls = route.call_count
        with pytest.raises(FetchError) as second:
            await gh._get("/user/repos")
    assert second.value.status is RepoStatus.RATE_LIMITED
    assert route.call_count == calls


@respx.mock
async def test_logs_never_contain_token_or_query(caplog):
    respx.get(REPOS_URL).respond(200, json=[])
    # at_level uses setLevel, so the isEnabledFor cache is cleared on restore.
    with (
        caplog.at_level(logging.WARNING, logger="httpx"),
        caplog.at_level(logging.DEBUG),
    ):
        async with build_client("sekret-token") as client:
            await GitHubClient(client)._get("/user/repos", {"affiliation": "owner"})
    assert "sekret-token" not in caplog.text
    assert "affiliation" not in caplog.text


async def test_get_invalid_url_becomes_fetch_error():
    async with build_client("t") as client:
        with pytest.raises(FetchError) as exc:
            await GitHubClient(client)._get("https://api.github.com:bad/x")
    assert exc.value.status is RepoStatus.ERROR


def alerts_url(name: str, owner: str = "me") -> str:
    return f"https://api.github.com/repos/{owner}/{name}/dependabot/alerts"


def make_repo(name: str = "app", owner: str = "me") -> Repo:
    return Repo(owner=owner, name=name, fork=False, archived=False)


@respx.mock
async def test_fetch_repo_alerts_ok(caplog):
    route = respx.get(alerts_url("app")).respond(
        200, json=[alert_json(number=1), {"number": "bad"}, alert_json(number=2)]
    )
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1), gql_node(2)]))
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert result.repo == "me/app"
    assert [a.number for a in result.alerts] == [1, 2]
    assert route.calls[0].request.url.params["state"] == "open"
    assert any(
        r.levelno == logging.WARNING and r.name == "dependaboard.models"
        for r in caplog.records
    )


CLOSED_STATES = "fixed,dismissed,auto_dismissed"


def closed_json(**overrides: object) -> dict:
    return alert_json(state="fixed", fixed_at="2026-11-05T00:00:00Z", **overrides)


def mock_open(name: str = "app", alerts: list | None = None) -> respx.Route:
    route = respx.get(alerts_url(name), params={"state": "open"})
    return route.respond(200, json=[alert_json()] if alerts is None else alerts)


@respx.mock
async def test_fetch_repo_alerts_includes_closed_alerts():
    mock_open()
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(
        200, json=[closed_json(number=7)]
    )
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert len(result.alerts) == 1
    assert len(result.closed) == 1
    assert result.closed[0].repo == "me/app"
    assert result.closed_ok is True


@pytest.mark.parametrize(
    "failure",
    [
        {"status_code": 403, "json": {"message": "Forbidden"}},
        {"status_code": 500},
        {"side_effect": httpx.ConnectTimeout("slow")},
        {"status_code": 429},
    ],
)
@respx.mock
async def test_closed_failure_keeps_open_alerts(failure):
    mock_open()
    route = respx.get(alerts_url("app"), params={"state": CLOSED_STATES})
    if "side_effect" in failure:
        route.mock(side_effect=failure["side_effect"])
    else:
        route.respond(**failure)
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert [a.number for a in result.alerts] == [1]
    assert result.closed == ()
    assert result.closed_ok is False


@respx.mock
async def test_closed_rate_limit_does_not_block_later_repos_open_fetch(monkeypatch):
    monkeypatch.setattr(github, "CONCURRENCY", 1)
    respx.get(REPOS_URL).respond(200, json=[repo_json(name="a"), repo_json(name="b")])
    mock_open("a", alerts=[])
    respx.get(alerts_url("a"), params={"state": CLOSED_STATES}).respond(429)
    mock_open("b")
    respx.get(alerts_url("b"), params={"state": CLOSED_STATES}).respond(200, json=[])
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    by_name = {r.repo: r for r in snap.results}
    assert by_name["me/a"].status is RepoStatus.OK
    assert by_name["me/a"].closed_ok is False
    assert by_name["me/b"].status is RepoStatus.OK
    assert len(by_name["me/b"].alerts) == 1
    assert by_name["me/b"].closed_ok is False


@respx.mock
async def test_closed_entries_without_close_date_are_dropped():
    mock_open(alerts=[])
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(
        200, json=[closed_json(number=7), alert_json(number=8)]
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert len(result.closed) == 1
    assert result.closed_ok is True


@respx.mock
async def test_closed_truncated_at_max_pages_keeps_alerts_but_is_incomplete(
    monkeypatch, caplog
):
    monkeypatch.setattr(github, "MAX_PAGES", 1)
    mock_open(alerts=[])
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(
        200,
        json=[closed_json()],
        headers=link("https://api.github.com/repos/me/app/dependabot/alerts?page=2"),
    )
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert len(result.closed) == 1
    assert result.closed_ok is False
    assert "Stopped pagination" in caplog.text


@respx.mock
async def test_closed_off_host_next_link_keeps_alerts_but_is_incomplete():
    mock_open(alerts=[])
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(
        200,
        json=[closed_json()],
        headers=link("https://evil.example.com/next"),
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert len(result.closed) == 1
    assert result.closed_ok is False


@respx.mock
async def test_closed_fully_paginated_is_complete():
    mock_open(alerts=[])
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(
        200, json=[closed_json()]
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.closed_ok is True


@respx.mock
async def test_open_failure_fails_repo_without_closed_call():
    mock_open().respond(403, json={"message": "Resource not accessible"})
    closed = respx.get(alerts_url("app"), params={"state": CLOSED_STATES})
    closed.respond(200, json=[])
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.FORBIDDEN
    assert closed.called is False


@respx.mock
async def test_fetch_repo_alerts_empty_ok():
    respx.get(alerts_url("app")).respond(200, json=[])
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert result.alerts == ()


@respx.mock
async def test_fetch_repo_alerts_disabled(caplog):
    respx.get(alerts_url("app")).respond(
        403, json={"message": "Dependabot alerts are disabled for this repository."}
    )
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.ALERTS_DISABLED
    assert result.alerts == ()
    assert "me/app" in caplog.text


@respx.mock
async def test_fetch_repo_alerts_unexpected_exception_becomes_error(
    monkeypatch, caplog
):
    respx.get(alerts_url("app")).respond(200, json=[alert_json()])

    def boom(raw, repo):
        raise RuntimeError("boom")

    monkeypatch.setattr(github, "parse_alert", boom)
    with caplog.at_level(logging.ERROR):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert any(
        r.levelno == logging.ERROR and "me/app" in r.getMessage()
        for r in caplog.records
    )
    assert result.status is RepoStatus.ERROR
    assert result.message == "Unexpected error"
    assert result.alerts == ()


@respx.mock
async def test_one_repo_failure_does_not_affect_others():
    respx.get(REPOS_URL).respond(
        200, json=[repo_json(name="a"), repo_json(name="b"), repo_json(name="c")]
    )
    respx.get(alerts_url("a")).respond(200, json=[alert_json()])
    respx.get(alerts_url("b")).respond(500)
    respx.get(alerts_url("c")).respond(200, json=[alert_json()])
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    by_name = {r.repo: r for r in snap.results}
    assert by_name["me/a"].status is RepoStatus.OK
    assert len(by_name["me/a"].alerts) == 1
    assert by_name["me/b"].status is RepoStatus.ERROR
    assert by_name["me/c"].status is RepoStatus.OK
    assert len(by_name["me/c"].alerts) == 1


@respx.mock
async def test_rate_limit_short_circuits_remaining_repos(monkeypatch):
    monkeypatch.setattr(github, "CONCURRENCY", 1)
    respx.get(REPOS_URL).respond(
        200, json=[repo_json(name="a"), repo_json(name="b"), repo_json(name="c")]
    )
    first = respx.get(alerts_url("a")).respond(429)
    second = respx.get(alerts_url("b")).respond(200, json=[])
    third = respx.get(alerts_url("c")).respond(200, json=[])
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    assert [r.status for r in snap.results] == [RepoStatus.RATE_LIMITED] * 3
    assert first.call_count == 1
    assert second.called is False
    assert third.called is False


@respx.mock
async def test_snapshot_with_no_repos():
    respx.get(REPOS_URL).respond(200, json=[])
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    assert snap.results == ()
    assert snap.fetched_at.tzinfo is not None


@respx.mock
async def test_snapshot_with_repos_has_tz_aware_fetched_at():
    respx.get(REPOS_URL).respond(200, json=[repo_json(name="a")])
    respx.get(alerts_url("a")).respond(200, json=[])
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    assert len(snap.results) == 1
    assert snap.fetched_at.utcoffset() == timedelta(0)


@respx.mock
async def test_snapshot_listing_failure_propagates():
    respx.get(REPOS_URL).respond(401)
    async with build_client("t") as client:
        with pytest.raises(FetchError) as exc:
            await GitHubClient(client).fetch_snapshot(True, True)
    assert exc.value.status is RepoStatus.FORBIDDEN


@respx.mock
async def test_snapshot_results_sorted_by_repo_name():
    respx.get(REPOS_URL).respond(
        200, json=[repo_json(name="z"), repo_json(name="a"), repo_json(name="m")]
    )
    respx.get(url__startswith="https://api.github.com/repos/").respond(200, json=[])
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    assert [r.repo for r in snap.results] == ["me/a", "me/m", "me/z"]


@respx.mock
async def test_make_fetcher_returns_snapshot():
    respx.get(REPOS_URL).respond(200, json=[repo_json(name="a")])
    respx.get(alerts_url("a")).respond(200, json=[alert_json()])
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    snap = await github.make_fetcher(FixedAccess("t"), True, True)()
    assert isinstance(snap, Snapshot)
    assert len(snap.alerts) == 1


def test_progress_counts():
    p = Progress()
    assert (p.total, p.done) == (0, 0)
    p.reset(5)
    p.advance()
    p.advance()
    assert (p.total, p.done) == (5, 2)
    p.reset(3)
    assert (p.total, p.done) == (3, 0)


@respx.mock
async def test_fetch_snapshot_reports_progress():
    respx.get(REPOS_URL).respond(
        200, json=[repo_json(name="a"), repo_json(name="b"), repo_json(name="c")]
    )
    respx.get(alerts_url("a")).respond(200, json=[alert_json()])
    respx.get(alerts_url("b")).respond(
        403, json={"message": "Dependabot alerts are disabled for this repository."}
    )
    respx.get(alerts_url("c")).respond(500)
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    progress = Progress()
    async with build_client("t") as client:
        await GitHubClient(client).fetch_snapshot(True, True, progress)
    assert (progress.total, progress.done) == (3, 3)


@respx.mock
async def test_make_fetcher_forwards_progress():
    respx.get(REPOS_URL).respond(200, json=[repo_json(name="a")])
    respx.get(alerts_url("a")).respond(200, json=[])
    progress = Progress()
    await github.make_fetcher(FixedAccess("t"), True, True, progress)()
    assert (progress.total, progress.done) == (1, 1)


def _gql_body(call) -> dict:
    return json.loads(call.request.content)


@respx.mock
async def test_fix_status_ok_failed_and_missing():
    respx.get(alerts_url("app")).respond(
        200, json=[alert_json(number=1), alert_json(number=2), alert_json(number=3)]
    )
    respx.post(GRAPHQL_URL).respond(
        200, json=graphql_page([gql_node(1), gql_node(2, "Could not update")])
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    by_number = {a.number: a for a in result.alerts}
    assert by_number[1].fix_status is FixStatus.OK
    assert by_number[1].fix_failure is None
    assert by_number[2].fix_status is FixStatus.FAILED
    assert by_number[2].fix_failure is not None
    assert by_number[2].fix_failure.title == "Could not update"
    assert by_number[3].fix_status is FixStatus.UNKNOWN


@respx.mock
async def test_zero_alert_repo_skips_graphql():
    respx.get(alerts_url("app")).respond(200, json=[])
    gql = respx.post(GRAPHQL_URL).respond(200, json=graphql_page([]))
    async with build_client("t") as client:
        await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert gql.called is False


@respx.mock
async def test_graphql_variables_are_passed_not_interpolated():
    respx.get(alerts_url("a.b-c")).respond(200, json=[alert_json()])
    gql = respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        await GitHubClient(client).fetch_repo_alerts(make_repo("a.b-c"))
    body = _gql_body(gql.calls[0])
    assert body["variables"] == {"owner": "me", "name": "a.b-c", "cursor": None}
    assert body["query"] == FIX_QUERY
    assert "a.b-c" not in body["query"]


@respx.mock
async def test_fix_failures_paginate():
    respx.get(alerts_url("app")).respond(
        200, json=[alert_json(number=1), alert_json(number=2)]
    )
    gql = respx.post(GRAPHQL_URL).mock(
        side_effect=[
            httpx.Response(
                200, json=graphql_page([gql_node(1)], has_next=True, cursor="C1")
            ),
            httpx.Response(200, json=graphql_page([gql_node(2, "Boom")])),
        ]
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert [_gql_body(c)["variables"]["cursor"] for c in gql.calls] == [None, "C1"]
    assert [a.fix_status for a in result.alerts] == [FixStatus.OK, FixStatus.FAILED]


@respx.mock
async def test_fix_failures_page_cap(monkeypatch, caplog):
    monkeypatch.setattr(github, "MAX_PAGES", 3)
    respx.get(alerts_url("app")).respond(200, json=[alert_json()])
    gql = respx.post(GRAPHQL_URL).respond(
        200, json=graphql_page([gql_node(1)], has_next=True, cursor="C")
    )
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert gql.call_count == 3
    assert any("pages" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("flag", ["yes", 1, None, "true"])
@respx.mock
async def test_fix_failures_only_paginate_on_real_true(flag):
    respx.get(alerts_url("app")).respond(200, json=[alert_json()])
    page = graphql_page([gql_node(1)], cursor="C1")
    page["data"]["repository"]["vulnerabilityAlerts"]["pageInfo"]["hasNextPage"] = flag
    gql = respx.post(GRAPHQL_URL).respond(200, json=page)
    async with build_client("t") as client:
        await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert gql.call_count == 1


_ERR = "SECRET-ERROR-TEXT"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"errors": [{"message": _ERR}]}),
        httpx.Response(
            200,
            json={**graphql_page([gql_node(1)]), "errors": [{"message": _ERR}]},
        ),
        httpx.Response(200, json={"data": None}),
        httpx.Response(200, json={"data": {"repository": None}}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=[]),
        httpx.Response(401),
        httpx.Response(403),
        httpx.Response(500),
        httpx.ReadTimeout("slow"),
    ],
    ids=[
        "errors",
        "partial-data-with-errors",
        "no-data",
        "no-repository",
        "bad-json",
        "json-list",
        "401",
        "403",
        "500",
        "timeout",
    ],
)
@respx.mock
async def test_graphql_failure_leaves_unknown_and_keeps_rest(response, caplog):
    respx.get(alerts_url("app")).respond(200, json=[alert_json()])
    if isinstance(response, Exception):
        respx.post(GRAPHQL_URL).mock(side_effect=response)
    else:
        respx.post(GRAPHQL_URL).mock(return_value=response)
    with caplog.at_level(logging.DEBUG):
        async with build_client("tok-123") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert [a.fix_status for a in result.alerts] == [FixStatus.UNKNOWN]
    assert "me/app" in caplog.text
    assert _ERR not in caplog.text
    assert "tok-123" not in caplog.text


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403, headers={"x-ratelimit-remaining": "0"}),
        httpx.Response(429),
        httpx.Response(200, json={"errors": [{"type": "RATE_LIMITED"}]}),
    ],
    ids=["403", "429", "200-errors-type"],
)
@respx.mock
async def test_graphql_rate_limit_stops_graphql_but_never_hides_rest(response, caplog):
    respx.get(alerts_url("a")).respond(200, json=[alert_json()])
    respx.get(alerts_url("b")).respond(200, json=[alert_json()])
    gql = respx.post(GRAPHQL_URL).mock(return_value=response)
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            gh = GitHubClient(client)
            first = await gh.fetch_repo_alerts(make_repo("a"))
            second = await gh.fetch_repo_alerts(make_repo("b"))
    assert gh.graphql_rate_limited is True
    assert gh.rate_limited is False
    assert gql.call_count == 1
    for result in (first, second):
        assert result.status is RepoStatus.OK
        assert [a.fix_status for a in result.alerts] == [FixStatus.UNKNOWN]
    # Later repos skip GraphQL quietly: only the first one logged a warning.
    assert caplog.text.count("Fix status for") == 1


@respx.mock
async def test_graphql_flag_blocks_post_but_not_rest():
    respx.get(REPOS_URL).respond(200, json=[])
    gql = respx.post(GRAPHQL_URL).respond(200, json=graphql_page([]))
    async with build_client("t") as client:
        gh = GitHubClient(client)
        gh.graphql_rate_limited = True
        with pytest.raises(FetchError) as blocked:
            await gh._post_query({"owner": "o", "name": "n", "cursor": None})
        assert await gh.list_owned_repos(True, True) == []
    assert blocked.value.status is RepoStatus.RATE_LIMITED
    assert gql.called is False


@respx.mock
async def test_rest_rate_limit_does_not_set_graphql_flag():
    respx.get(alerts_url("a")).respond(429)
    async with build_client("t") as client:
        gh = GitHubClient(client)
        result = await gh.fetch_repo_alerts(make_repo("a"))
        assert gh.rate_limited is True
        assert gh.graphql_rate_limited is False
    assert result.status is RepoStatus.RATE_LIMITED


@respx.mock
async def test_hostile_title_truncated_and_body_never_kept(caplog):
    respx.get(alerts_url("app")).respond(200, json=[alert_json()])
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1, "x" * 10_000)]))
    with caplog.at_level(logging.DEBUG):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    failure = result.alerts[0].fix_failure
    assert failure is not None
    assert len(failure.title) == 200
    assert "SECRET-BODY" not in repr(result)
    assert "SECRET-BODY" not in caplog.text


@respx.mock
async def test_malformed_nodes_skipped():
    respx.get(alerts_url("app")).respond(
        200, json=[alert_json(number=1), alert_json(number=4), alert_json(number=5)]
    )
    nodes = [
        None,
        "x",
        {"number": "1"},
        {"number": True},
        gql_node(4, error="oops"),
        gql_node(5, error={"title": 7}),
    ]
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page(nodes))
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    by_number = {a.number: a for a in result.alerts}
    # A node numbered True must not be mistaken for alert 1 (True == 1 in Python).
    assert by_number[1].fix_status is FixStatus.UNKNOWN
    assert by_number[4].fix_status is FixStatus.OK
    assert by_number[5].fix_status is FixStatus.FAILED
    assert by_number[5].fix_failure is not None
    assert by_number[5].fix_failure.title == "Dependabot update failed"


@respx.mock
async def test_only_get_and_read_only_graphql_requests_are_sent():
    respx.get(REPOS_URL).respond(
        200, json=[repo_json(name="a"), repo_json(name="b"), repo_json(name="c")]
    )
    respx.get(url__startswith="https://api.github.com/repos/").respond(
        200, json=[alert_json()]
    )
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        await GitHubClient(client).fetch_snapshot(True, True)
    # 1 repo list + 3 repos x (open + closed alerts + 1 GraphQL + config check).
    assert len(respx.calls) == 13
    for call in respx.calls:
        if call.request.method == "GET":
            continue
        assert call.request.method == "POST"
        assert str(call.request.url) == GRAPHQL_URL
        body = _gql_body(call)
        assert body["query"] == FIX_QUERY
        assert body["query"].lstrip().startswith("query")
        assert "mutation" not in body["query"].lower()
        assert set(body["variables"]) == {"owner", "name", "cursor"}


@respx.mock
async def test_unexpected_fix_status_error_leaves_unknown(monkeypatch, caplog):
    respx.get(alerts_url("app")).respond(200, json=[alert_json()])

    async def boom(self, repo):
        raise RuntimeError

    monkeypatch.setattr(GitHubClient, "fetch_fix_failures", boom)
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert [a.fix_status for a in result.alerts] == [FixStatus.UNKNOWN]
    assert "Unexpected error fetching fix status for me/app" in caplog.text


def test_post_query_cannot_be_given_another_document():
    params = list(inspect.signature(GitHubClient._post_query).parameters)
    assert params == ["self", "variables"]


@pytest.mark.parametrize("cursor", [None, 5, "", ["C"]])
@respx.mock
async def test_next_page_without_usable_cursor_warns_and_stops(cursor, caplog):
    respx.get(alerts_url("app")).respond(
        200, json=[alert_json(number=1), alert_json(number=2)]
    )
    page = graphql_page([gql_node(1, "Boom")], has_next=True)
    page["data"]["repository"]["vulnerabilityAlerts"]["pageInfo"]["endCursor"] = cursor
    gql = respx.post(GRAPHQL_URL).respond(200, json=page)
    with caplog.at_level(logging.WARNING):
        async with build_client("t") as client:
            result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert gql.call_count == 1
    assert [a.fix_status for a in result.alerts] == [
        FixStatus.FAILED,
        FixStatus.UNKNOWN,
    ]
    assert any(
        "me/app" in r.getMessage() and "cursor" in r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING
    )


@pytest.mark.parametrize("failed_first", [True, False])
@respx.mock
async def test_failure_on_any_page_wins_for_a_duplicate_alert_number(failed_first):
    respx.get(alerts_url("app")).respond(200, json=[alert_json(number=1)])
    failed, ok = gql_node(1, "Boom"), gql_node(1)
    first, second = (failed, ok) if failed_first else (ok, failed)
    respx.post(GRAPHQL_URL).mock(
        side_effect=[
            httpx.Response(200, json=graphql_page([first], has_next=True, cursor="C")),
            httpx.Response(200, json=graphql_page([second])),
        ]
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert [a.fix_status for a in result.alerts] == [FixStatus.FAILED]
    assert result.alerts[0].fix_failure is not None
    assert result.alerts[0].fix_failure.title == "Boom"


RESET_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
RESET_EPOCH = int(RESET_NOW.timestamp())
DAY = 24 * 3600


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (
            {"x-ratelimit-reset": str(RESET_EPOCH + 600)},
            RESET_NOW + timedelta(minutes=10),
        ),
        ({"retry-after": "60"}, RESET_NOW + timedelta(seconds=60)),
        (
            {"x-ratelimit-reset": str(RESET_EPOCH + 3000), "retry-after": "60"},
            RESET_NOW + timedelta(seconds=60),
        ),
        (
            {"x-ratelimit-reset": str(RESET_EPOCH - 60), "retry-after": "60"},
            RESET_NOW + timedelta(seconds=60),
        ),
        (
            {"x-ratelimit-reset": str(RESET_EPOCH + 600), "retry-after": "abc"},
            RESET_NOW + timedelta(minutes=10),
        ),
        (
            {"x-ratelimit-reset": str(RESET_EPOCH + 600), "retry-after": "9" * 18},
            RESET_NOW + timedelta(minutes=10),
        ),
        (
            {"x-ratelimit-reset": str(RESET_EPOCH + 600), "retry-after": "99999999"},
            RESET_NOW + timedelta(minutes=10),
        ),
        ({"x-ratelimit-reset": str(RESET_EPOCH + DAY)}, RESET_NOW + timedelta(days=1)),
        ({"x-ratelimit-reset": str(RESET_EPOCH + DAY + 1)}, None),
        ({}, None),
        ({"retry-after": "abc"}, None),
        ({"retry-after": "-5"}, None),
        ({"retry-after": "+5"}, None),
        ({"retry-after": "1e3"}, None),
        ({"retry-after": " 60"}, None),
        ({"retry-after": ""}, None),
        ({"retry-after": "0"}, None),
        ({"x-ratelimit-reset": "99999999999"}, None),
        ({"x-ratelimit-reset": str(RESET_EPOCH - 60)}, None),
        ({"retry-after": "9" * 400}, None),
    ],
)
def test_parse_reset(headers, expected):
    assert parse_reset(headers, RESET_NOW) == expected


@respx.mock
async def test_rest_limit_records_event_with_reset():
    reset = int(time.time()) + 600
    respx.get(alerts_url("app")).respond(429, headers={"x-ratelimit-reset": str(reset)})
    async with build_client("t") as client:
        gh = GitHubClient(client)
        await gh.fetch_repo_alerts(make_repo())
    assert list(gh.rate_limit_events) == [RateLimitSource.REST]
    event = gh.rate_limit_events[RateLimitSource.REST]
    assert event.reset_at is not None
    assert abs(event.reset_at.timestamp() - reset) < 2


@respx.mock
async def test_graphql_in_body_limit_records_event_without_reset():
    mock_open()
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200, json=[])
    respx.post(GRAPHQL_URL).respond(200, json={"errors": [{"type": "RATE_LIMITED"}]})
    async with build_client("t") as client:
        gh = GitHubClient(client)
        await gh.fetch_repo_alerts(make_repo())
    assert list(gh.rate_limit_events) == [RateLimitSource.GRAPHQL]
    assert gh.rate_limit_events[RateLimitSource.GRAPHQL].reset_at is None


@respx.mock
async def test_closed_limit_records_closed_event_only():
    mock_open()
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(429)
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        gh = GitHubClient(client)
        await gh.fetch_repo_alerts(make_repo())
    assert list(gh.rate_limit_events) == [RateLimitSource.CLOSED]


@respx.mock
async def test_fetch_snapshot_carries_rate_limits_in_source_order(monkeypatch):
    monkeypatch.setattr(github, "CONCURRENCY", 1)
    respx.get(REPOS_URL).respond(200, json=[repo_json(name="a"), repo_json(name="b")])
    mock_open("a")
    respx.get(alerts_url("a"), params={"state": CLOSED_STATES}).respond(429)
    respx.get(alerts_url("b")).respond(429)
    respx.post(GRAPHQL_URL).respond(200, json={"errors": [{"type": "RATE_LIMITED"}]})
    async with build_client("t") as client:
        snap = await GitHubClient(client).fetch_snapshot(True, True)
    assert [r.source for r in snap.rate_limits] == [
        RateLimitSource.REST,
        RateLimitSource.GRAPHQL,
        RateLimitSource.CLOSED,
    ]


async def test_record_limit_keeps_first_event_per_source():
    # Reachable in practice: several repos are fetched concurrently, so more than
    # one in-flight request can come back limited before the sticky flag is seen.
    async with build_client("t") as client:
        gh = GitHubClient(client)
        gh._record_limit(
            RateLimitSource.REST, {"x-ratelimit-reset": str(int(time.time()) + 100)}
        )
        kept = gh.rate_limit_events[RateLimitSource.REST]
        gh._record_limit(
            RateLimitSource.REST, {"x-ratelimit-reset": str(int(time.time()) + 900)}
        )
    assert gh.rate_limit_events == {RateLimitSource.REST: kept}


@respx.mock
async def test_retry_after_only_records_reset():
    respx.get(alerts_url("app")).respond(403, headers={"retry-after": "90"})
    async with build_client("t") as client:
        gh = GitHubClient(client)
        await gh.fetch_repo_alerts(make_repo())
    event = gh.rate_limit_events[RateLimitSource.REST]
    assert event.reset_at is not None
    remaining = (event.reset_at - datetime.now(UTC)).total_seconds()
    assert 80 < remaining <= 90


@respx.mock
async def test_graphql_in_body_limit_with_reset_header_records_reset():
    mock_open()
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200, json=[])
    reset = int(time.time()) + 300
    respx.post(GRAPHQL_URL).respond(
        200,
        json={"errors": [{"type": "RATE_LIMITED"}]},
        headers={"x-ratelimit-reset": str(reset)},
    )
    async with build_client("t") as client:
        gh = GitHubClient(client)
        await gh.fetch_repo_alerts(make_repo())
    event = gh.rate_limit_events[RateLimitSource.GRAPHQL]
    assert event.reset_at is not None
    assert abs(event.reset_at.timestamp() - reset) < 2


@respx.mock
async def test_closed_call_blocked_by_rest_limit_records_no_closed_event():
    route = respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200)
    async with build_client("t") as client:
        gh = GitHubClient(client)
        gh.rate_limited = True
        with pytest.raises(FetchError) as exc:
            await gh.fetch_closed_alerts(make_repo())
    assert exc.value.status is RepoStatus.RATE_LIMITED
    assert gh.rate_limit_events == {}
    assert route.called is False


def config_url(name: str, filename: str = "dependabot.yml") -> str:
    return f"https://api.github.com/repos/me/{name}/contents/.github/{filename}"


def mock_alerts_only() -> None:
    mock_open(alerts=[])
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200, json=[])


@respx.mock
async def test_config_present_yml():
    mock_alerts_only()
    respx.get(config_url("app")).respond(200, json={"name": "dependabot.yml"})
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.has_config is True


@respx.mock
async def test_config_present_yaml_extension():
    mock_alerts_only()
    respx.get(config_url("app")).respond(404, json={"message": "Not Found"})
    respx.get(config_url("app", "dependabot.yaml")).respond(200, json={})
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.has_config is True


@respx.mock
async def test_config_missing_when_both_404():
    mock_alerts_only()
    respx.get(config_url("app")).respond(404, json={"message": "Not Found"})
    respx.get(config_url("app", "dependabot.yaml")).respond(404, json={})
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.has_config is False


@pytest.mark.parametrize(
    "failure",
    [
        {"status_code": 500},
        {"status_code": 403, "json": {"message": "Forbidden"}},
        {"status_code": 429},
        {"side_effect": httpx.ConnectTimeout("slow")},
    ],
)
@respx.mock
async def test_config_failure_is_unknown_and_keeps_alerts(failure):
    mock_open()
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200, json=[])
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    route = respx.get(config_url("app"))
    if "side_effect" in failure:
        route.mock(side_effect=failure["side_effect"])
    else:
        route.respond(**failure)
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.status is RepoStatus.OK
    assert [a.number for a in result.alerts] == [1]
    assert result.has_config is None


@respx.mock
async def test_config_not_checked_when_alerts_off():
    respx.get(alerts_url("app")).respond(
        403, json={"message": "Dependabot alerts are disabled for this repository."}
    )
    config = respx.get(config_url("app")).respond(404)
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.has_config is None
    assert config.called is False


@respx.mock
@pytest.mark.parametrize(
    ("pull", "expected"),
    [
        ({"url": "https://github.com/me/app/pull/9", "state": "OPEN"}, True),
        ({"url": "https://github.com/me/app/pull/9", "state": "MERGED"}, False),
        ({"url": "https://evil.example/pull/9", "state": "OPEN"}, False),
        ({"state": "OPEN"}, False),
        (None, False),
    ],
)
async def test_open_pr_url_attached_only_when_open_and_safe(pull, expected):
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {"pullRequest": pull, "error": None}
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([node]))
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    expected_url = "https://github.com/me/app/pull/9" if expected else None
    assert result.alerts[0].pr_url == expected_url
    assert result.alerts[0].fix_status is FixStatus.OK


def mock_alerts_only_with_open() -> None:
    mock_open()
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200, json=[])


@respx.mock
@pytest.mark.parametrize("archived", [True, False])
async def test_result_records_archived_flag(archived):
    respx.get(alerts_url("app")).respond(
        403, json={"message": "Dependabot alerts are disabled for this repository."}
    )
    repo = Repo(owner="me", name="app", fork=False, archived=archived)
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(repo)
    assert result.archived is archived


def _pull_request_forbidden(node_index: int = 0) -> dict:
    return {
        "type": "FORBIDDEN",
        "path": [
            "repository",
            "vulnerabilityAlerts",
            "nodes",
            node_index,
            "dependabotUpdate",
            "pullRequest",
        ],
        "message": "Resource not accessible by personal access token",
    }


@respx.mock
async def test_unreadable_pull_request_keeps_fix_status():
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {"pullRequest": None, "error": None}
    body = {**graphql_page([node]), "errors": [_pull_request_forbidden()]}
    respx.post(GRAPHQL_URL).respond(200, json=body)
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].fix_status is FixStatus.OK
    assert result.alerts[0].pr_url is None


@respx.mock
async def test_other_graphql_error_beside_pull_request_error_still_fails():
    mock_alerts_only_with_open()
    body = {
        **graphql_page([gql_node(1)]),
        "errors": [_pull_request_forbidden(), {"message": "boom"}],
    }
    respx.post(GRAPHQL_URL).respond(200, json=body)
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].fix_status is FixStatus.UNKNOWN


@respx.mock
@pytest.mark.parametrize(
    ("rollup", "state", "expected"),
    [
        ({"state": "SUCCESS"}, "CLEAN", PrChecks.READY),
        ({"state": "FAILURE"}, "UNSTABLE", PrChecks.FAILING),
        ({"state": "PENDING"}, "BLOCKED", PrChecks.PENDING),
    ],
)
async def test_open_pr_checks_attached(rollup, state, expected):
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {
        "pullRequest": {
            "url": "https://github.com/me/app/pull/9",
            "state": "OPEN",
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": state,
            "statusCheckRollup": rollup,
        },
        "error": None,
    }
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([node]))
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].pr_checks is expected


@respx.mock
async def test_no_open_pr_means_no_checks():
    mock_alerts_only_with_open()
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([gql_node(1)]))
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].pr_checks is None


@respx.mock
async def test_unreadable_check_rollup_keeps_fix_status():
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {
        "pullRequest": {
            "url": "https://github.com/me/app/pull/9",
            "state": "OPEN",
            "mergeStateStatus": "BLOCKED",
            "statusCheckRollup": None,
        },
        "error": None,
    }
    error = _pull_request_forbidden()
    error["path"] = [*error["path"], "statusCheckRollup"]
    respx.post(GRAPHQL_URL).respond(
        200, json={**graphql_page([node]), "errors": [error]}
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].fix_status is FixStatus.OK
    assert result.alerts[0].pr_url == "https://github.com/me/app/pull/9"


@respx.mock
async def test_denied_check_rollup_keeps_pr_icon_and_reports_missing_permission():
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {
        "pullRequest": {
            "url": "https://github.com/me/app/pull/9",
            "state": "OPEN",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": None,
        },
        "error": None,
    }
    error = _pull_request_forbidden()
    error["path"] = [*error["path"], "statusCheckRollup"]
    respx.post(GRAPHQL_URL).respond(
        200, json={**graphql_page([node]), "errors": [error]}
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    alert = result.alerts[0]
    assert alert.fix_status is FixStatus.OK
    assert alert.pr_url == "https://github.com/me/app/pull/9"
    assert alert.pr_checks is PrChecks.NO_ACCESS
    assert alert.pr_denied is False


@respx.mock
async def test_denied_pull_request_is_not_reported_as_missing_checks_permission():
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {"pullRequest": None, "error": None}
    respx.post(GRAPHQL_URL).respond(
        200, json={**graphql_page([node]), "errors": [_pull_request_forbidden()]}
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].pr_checks is None
    assert result.alerts[0].pr_denied is True


@respx.mock
@pytest.mark.parametrize("index", [99, -1, "0", None, False])
async def test_bad_index_in_denied_path_is_ignored(index):
    mock_alerts_only_with_open()
    node = gql_node(1)
    node["dependabotUpdate"] = {"pullRequest": None, "error": None}
    error = _pull_request_forbidden(index)
    respx.post(GRAPHQL_URL).respond(
        200, json={**graphql_page([node]), "errors": [error]}
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].fix_status is FixStatus.OK
    assert result.alerts[0].pr_denied is False


@respx.mock
@pytest.mark.parametrize("path", [["pullRequest"], ["x", "pullRequest"]])
async def test_short_denied_path_is_ignored(path):
    mock_alerts_only_with_open()
    respx.post(GRAPHQL_URL).respond(
        200,
        json={**graphql_page([gql_node(1)]), "errors": [{"path": path}]},
    )
    async with build_client("t") as client:
        result = await GitHubClient(client).fetch_repo_alerts(make_repo())
    assert result.alerts[0].fix_status is FixStatus.OK
    assert result.alerts[0].pr_denied is False


class FakeAccess:
    """A sign-in whose access is renewed after GitHub rejected it."""

    def __init__(self, *tokens: str) -> None:
        self.tokens = list(tokens)
        self.account: str | None = None

    async def token(self) -> str:
        return self.tokens[0]

    def rejected(self, token: str) -> None:
        assert token == self.tokens[0]
        if len(self.tokens) > 1:
            self.tokens.pop(0)

    def key(self) -> str:
        return "account:7"

    async def aclose(self) -> None:
        """Nothing runs."""


def only_for(
    token: str, answer: httpx.Response
) -> Callable[[httpx.Request], httpx.Response]:
    def reply(request: httpx.Request) -> httpx.Response:
        good = request.headers["authorization"] == f"Bearer {token}"
        return answer if good else httpx.Response(401)

    return reply


@respx.mock
async def test_rejected_access_is_tried_once_more_after_a_renewal():
    route = respx.get(REPOS_URL)
    route.side_effect = only_for("new", httpx.Response(200, json=[]))
    snapshot = await github.make_fetcher(FakeAccess("old", "new"), True, True)()
    assert snapshot.results == ()
    assert route.call_count == 2


@respx.mock
async def test_renewed_access_that_is_rejected_too_is_an_error():
    route = respx.get(REPOS_URL).respond(401)
    with pytest.raises(TokenRejected):
        await github.make_fetcher(FakeAccess("old", "new"), True, True)()
    assert route.call_count == 2


@respx.mock
async def test_rejected_fixed_token_is_not_tried_again():
    route = respx.get(REPOS_URL).respond(401)
    with pytest.raises(TokenRejected) as err:
        await github.make_fetcher(FixedAccess("t"), True, True)()
    assert err.value.message == "Token rejected (invalid or expired)"
    assert route.call_count == 1


INSTALLS_URL = "https://api.github.com/user/installations"


def install(number: int, *repos: dict, **fields: object) -> dict:
    respx.get(f"{INSTALLS_URL}/{number}/repositories").respond(
        json={"total_count": len(repos), "repositories": list(repos)}
    )
    return {"id": number, "suspended_at": None, **fields}


def installs(*found: dict) -> None:
    respx.get(INSTALLS_URL).respond(
        json={"total_count": len(found), "installations": list(found)}
    )


async def installed(forks: bool = True, archived: bool = True) -> list[str]:
    async with build_client("t") as client:
        repos = await GitHubClient(client).list_installed_repos("Me", forks, archived)
    return [repo.full_name for repo in repos]


@respx.mock
async def test_repos_come_from_every_installation_and_page():
    installs({"id": 1}, install(2, repo_json(name="c")))
    first = f"{INSTALLS_URL}/1/repositories"
    respx.get(first, params={"page": "2"}).respond(
        json={"repositories": [repo_json(name="b")]}
    )
    respx.get(first, params={"per_page": "100"}).respond(
        json={"repositories": [repo_json(name="a")]}, headers=link(f"{first}?page=2")
    )
    assert await installed() == ["me/a", "me/b", "me/c"]


@respx.mock
async def test_suspended_and_odd_installations_are_skipped():
    installs(
        install(1, repo_json(name="a"), suspended_at="2026-12-01T00:00:00Z"),
        {"id": "../../user", "suspended_at": None},
        {"id": True},
        install(2, repo_json(name="b")),
    )
    assert await installed() == ["me/b"]


@respx.mock
async def test_repos_of_other_owners_are_left_out():
    """The owner is compared without case: "Me" is "me"."""
    installs(install(1, repo_json(name="a"), repo_json(owner="acme", name="b")))
    assert await installed() == ["me/a"]


@respx.mock
async def test_installation_of_an_organization_is_not_asked_for():
    """One that refuses, for example until a SAML login, must not end the page."""
    organization = {"id": 1, "account": {"login": "acme"}}
    mine = install(2, repo_json(name="a"), account={"login": "me"})
    installs(organization, mine)
    assert await installed() == ["me/a"]


@respx.mock
async def test_installed_repos_follow_the_flags():
    installs(
        install(
            1,
            repo_json(name="a"),
            repo_json(name="f", fork=True),
            repo_json(name="z", archived=True),
        )
    )
    assert await installed(forks=False, archived=False) == ["me/a"]
    assert await installed(forks=True, archived=False) == ["me/a", "me/f"]


@respx.mock
@pytest.mark.parametrize("found", [(), (repo_json(owner="acme"),)])
async def test_no_repo_asks_to_choose_some(found: tuple[dict, ...]):
    installs(*([install(1, *found)] if found else []))
    with pytest.raises(SetupNeeded) as needed:
        await installed()
    assert needed.value.setup is Setup.CHOOSE_REPOS


@respx.mock
async def test_repos_all_left_out_by_the_flags_are_no_missing_choice():
    installs(install(1, repo_json(fork=True)))
    assert await installed(forks=False) == []


@respx.mock
@pytest.mark.parametrize("body", [[], {}, {"installations": {}}])
async def test_odd_installations_answer_is_an_error(body: object):
    """Not "no repositories chosen", which would be a wrong claim."""
    respx.get(INSTALLS_URL).respond(json=body)
    with pytest.raises(FetchError) as err:
        await installed()
    assert not isinstance(err.value, SetupNeeded)


@respx.mock
async def test_sign_in_fetches_the_installed_repos():
    installs(install(1, repo_json(name="a")))
    respx.get(alerts_url("a")).respond(json=[])
    access = FakeAccess("t")
    access.account = "me"
    snapshot = await github.make_fetcher(access, True, True)()
    assert [r.repo for r in snapshot.results] == ["me/a"]


@respx.mock
async def test_access_renewed_elsewhere_during_a_fetch_repeats_it():
    """Otherwise every repo after that moment would look forbidden."""
    installs(install(1, repo_json(name="a")))
    route = respx.get(alerts_url("a"))
    route.side_effect = only_for("new", httpx.Response(200, json=[]))
    access = FakeAccess("old", "new")
    access.account = "me"
    snapshot = await github.make_fetcher(access, True, True)()
    assert [r.status for r in snapshot.results] == [RepoStatus.OK]


@respx.mock
async def test_fetch_account():
    respx.get("https://api.github.com/user").respond(json={"id": 7, "login": "octocat"})
    async with build_client("t") as client:
        assert await GitHubClient(client).fetch_account() == (7, "octocat")


@respx.mock
@pytest.mark.parametrize(
    "body",
    [[], {}, {"id": "7", "login": "o"}, {"id": 7, "login": "a b"}, {"id": 7}],
)
async def test_odd_account_answer_is_an_error(body: object):
    respx.get("https://api.github.com/user").respond(json=body)
    async with build_client("t") as client:
        with pytest.raises(FetchError):
            await GitHubClient(client).fetch_account()


LOCK_URL = "https://api.github.com/repos/me/app/contents/web/package-lock.json"
LOCK = {
    "packages": {
        "node_modules/parser": {
            "version": "1.4.4",
            "dependencies": {"js-yaml": "4.2.0"},
        },
        "node_modules/js-yaml": {"version": "4.2.0"},
    }
}


def npm_alert(number: int = 1, path: str = "web/package-lock.json") -> dict:
    return alert_json(
        number=number,
        dependency={
            "package": {"name": "js-yaml", "ecosystem": "npm"},
            "manifest_path": path,
            "version_requirement": "= 4.2.0",
        },
        security_vulnerability={"first_patched_version": {"identifier": "4.3.3"}},
    )


async def fetch_npm(alerts: list[dict], pull: dict | None = None) -> RepoResult:
    mock_open(alerts=alerts)
    respx.get(alerts_url("app"), params={"state": CLOSED_STATES}).respond(200, json=[])
    respx.get(config_url("app")).respond(200, json={})
    node = {"number": 1, "dependabotUpdate": {"pullRequest": pull, "error": None}}
    respx.post(GRAPHQL_URL).respond(200, json=graphql_page([node]))
    async with build_client("t") as client:
        return await GitHubClient(client).fetch_repo_alerts(make_repo())


@respx.mock
async def test_lock_file_is_read_once_and_tells_what_holds_a_package_back():
    lock = respx.get(LOCK_URL).respond(200, json=LOCK)
    result = await fetch_npm([npm_alert(1), npm_alert(2)])
    blocker = NpmBlocker("parser", "1.4.4", "4.2.0")
    expected = NpmUpdate("4.2.0", (blocker,), can_override=True)
    assert [a.npm_update for a in result.alerts] == [expected, expected]
    assert lock.call_count == 1
    sent = lock.calls.last.request.headers
    assert sent["accept"] == "application/vnd.github.raw+json"
    assert sent["authorization"] == "Bearer t"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(404),
        httpx.Response(403, json={"message": "Forbidden"}),
        httpx.Response(200, text="{"),
        httpx.Response(200, text="[" * 200_000),
        httpx.Response(200, json=[]),
        httpx.ConnectTimeout("slow"),
        RuntimeError("bug"),
    ],
)
@respx.mock
async def test_unreadable_lock_file_keeps_the_alerts(answer):
    respx.get(LOCK_URL).mock(side_effect=[answer])
    result = await fetch_npm([npm_alert()])
    assert result.status is RepoStatus.OK
    assert [a.npm_update for a in result.alerts] == [None]


@respx.mock
async def test_lock_file_is_not_read_without_need():
    lock = respx.get(url__regex=r".*package-lock\.json").respond(200, json=LOCK)
    pull = {"url": "https://github.com/me/app/pull/9", "state": "OPEN"}
    await fetch_npm([npm_alert()], pull)
    await fetch_npm([npm_alert(2, "../package-lock.json"), alert_json(number=3)])
    assert not lock.called
