import logging

import httpx
import pytest
import respx

from dependaboard import github
from dependaboard.github import (
    FetchError,
    GitHubClient,
    build_client,
    classify_error,
    is_allowed_next_url,
)
from dependaboard.models import RepoStatus
from tests.conftest import repo_json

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
    assert any(r.levelno == logging.WARNING for r in caplog.records)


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


@pytest.mark.parametrize(
    ("code", "kwargs", "expected"),
    [
        (403, {"headers": {"x-ratelimit-remaining": "0"}}, RepoStatus.RATE_LIMITED),
        (429, {}, RepoStatus.RATE_LIMITED),
        (401, {}, RepoStatus.FORBIDDEN),
        (
            403,
            {
                "json": {
                    "message": "Dependabot alerts are disabled for this repository."
                }
            },
            RepoStatus.ALERTS_DISABLED,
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
        ),
        (
            403,
            {"json": {"message": "Resource not accessible by personal access token"}},
            RepoStatus.FORBIDDEN,
        ),
        (403, {"content": b"<html>nope"}, RepoStatus.FORBIDDEN),
        (403, {"json": ["not", "a", "dict"]}, RepoStatus.FORBIDDEN),
        (404, {}, RepoStatus.ERROR),
        (502, {}, RepoStatus.ERROR),
        (301, {}, RepoStatus.ERROR),
    ],
)
def test_classify_error(code, kwargs, expected):
    err = classify_error(httpx.Response(code, **kwargs))
    assert isinstance(err, FetchError)
    assert err.status is expected
    assert err.message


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
    with caplog.at_level(logging.DEBUG):
        async with build_client("sekret-token") as client:
            await GitHubClient(client)._get("/user/repos", {"affiliation": "owner"})
    assert "sekret-token" not in caplog.text
    assert "affiliation" not in caplog.text
