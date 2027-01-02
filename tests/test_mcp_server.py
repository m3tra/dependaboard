"""MCP tools, driven through a real in-memory MCP client."""

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer

from dependaboard.access import LoginAccess
from dependaboard.cache import SnapshotCache
from dependaboard.github import FetchError, Setup, SetupNeeded
from dependaboard.github_login import GitHubLogin
from dependaboard.mcp_server import create_mcp_server
from dependaboard.models import (
    Alert,
    FixFailure,
    FixStatus,
    NpmBlocker,
    NpmUpdate,
    PrChecks,
    RateLimit,
    RateLimitSource,
    RepoResult,
    RepoStatus,
    Severity,
    Snapshot,
)
from dependaboard.store import Login, LoginStore

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def alert(**overrides: object) -> Alert:
    data: dict = {
        "repo": "me/app",
        "number": 1,
        "package": "requests",
        "ecosystem": "pip",
        "severity": Severity.HIGH,
        "summary": "Bad thing",
        "ghsa_id": "GHSA-xxxx-yyyy-zzzz",
        "manifest_path": "requirements.txt",
        "created_at": NOW - timedelta(days=10),
        "patched_version": "2.32.0",
        "html_url": "https://github.com/me/app/security/dependabot/1",
        "fix_status": FixStatus.OK,
    }
    data.update(overrides)
    return Alert(**data)


ALERTS = (
    alert(),
    alert(number=2, severity=Severity.CRITICAL, scope="development"),
    alert(number=3, severity=Severity.LOW, ecosystem="npm", relationship="transitive"),
)
HEALTHY = Snapshot((RepoResult("me/app", RepoStatus.OK, ALERTS),), NOW)


class Harness:
    def __init__(self, *outcomes: Snapshot | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0
        self.now = NOW
        self.cache = SnapshotCache(self.fetch, clock=lambda: self.now)
        self.server = create_mcp_server(self.cache, clock=lambda: self.now)

    async def fetch(self) -> Snapshot:
        outcome = self.outcomes[min(self.calls, len(self.outcomes) - 1)]
        self.calls += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def ok(self, tool: str, **arguments: object) -> dict:
        async with Client(self.server) as client:
            result = await client.call_tool(tool, arguments)
        assert not result.is_error, result.content
        assert isinstance(result.structured_content, dict)
        return result.structured_content

    async def error(self, tool: str, **arguments: object) -> str:
        async with Client(self.server) as client:
            result = await client.call_tool(tool, arguments)
        assert result.is_error
        return json.dumps([c.model_dump(mode="json") for c in result.content])


async def test_tools_are_listed_as_read_only() -> None:
    async with Client(Harness(HEALTHY).server) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == {
        "get_alert_summary",
        "list_alerts",
        "refresh_alerts",
    }
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True


async def test_summary_counts() -> None:
    out = await Harness(HEALTHY).ok("get_alert_summary")
    assert out["total_open"] == 3
    assert out["by_severity"] == {
        "critical": 1,
        "high": 1,
        "medium": 0,
        "low": 1,
        "unknown": 0,
    }
    assert out["by_ecosystem"] == {"npm": 1, "pip": 2}
    assert out["by_repo"] == {"me/app": 3}
    assert out["data"]["complete"] is True
    assert out["data"]["fetched_at"] == NOW.isoformat()


async def test_partial_data_is_never_reported_as_complete() -> None:
    snapshot = Snapshot(
        (
            RepoResult("me/bad", RepoStatus.FORBIDDEN, (), "Token lacks access"),
            RepoResult("me/off", RepoStatus.ALERTS_DISABLED),
        ),
        NOW,
        (RateLimit(RateLimitSource.GRAPHQL),),
    )
    out = await Harness(snapshot).ok("list_alerts")
    assert out["alerts"] == []
    data = out["data"]
    assert data["complete"] is False
    assert data["problem_repos"] == [
        {"repo": "me/bad", "status": "forbidden", "message": "Token lacks access"}
    ]
    assert data["alerts_disabled_repos"] == ["me/off"]
    assert data["rate_limited"] == ["graphql"]


async def test_alerts_disabled_alone_is_not_complete() -> None:
    snapshot = Snapshot((RepoResult("me/off", RepoStatus.ALERTS_DISABLED),), NOW)
    out = await Harness(snapshot).ok("get_alert_summary")
    assert out["data"]["complete"] is False


async def test_list_returns_alert_fields_worst_first() -> None:
    out = await Harness(HEALTHY).ok("list_alerts")
    assert [a["number"] for a in out["alerts"]] == [2, 1, 3]
    assert out["alerts"][1] == {
        "repo": "me/app",
        "number": 1,
        "package": "requests",
        "ecosystem": "pip",
        "severity": "high",
        "summary": None,
        "ghsa_id": "GHSA-xxxx-yyyy-zzzz",
        "cve_id": None,
        "manifest_path": "requirements.txt",
        "patched_version": "2.32.0",
        "installed_version": None,
        "next_action": "no_pr",
        "fix_command": 'uvx pur -r "requirements.txt" --only "requests"',
        "fix_folder": ".",
        "fix_note": "Moves to the latest version, which can be a new major one, and"
        " does not update hashes. Needs uv.",
        "fixed_package": "requests==2.32.0",
        "created_at": (NOW - timedelta(days=10)).isoformat(),
        "age_days": 10,
        "scope": None,
        "relationship": None,
        "epss_percent": None,
        "cvss": None,
        "dependabot_fix": "ok",
        "dependabot_fix_error": None,
        "pull_request_url": None,
        "pull_request_checks": None,
        "pull_request_unknown": False,
        "url": "https://github.com/me/app/security/dependabot/1",
    }


@pytest.mark.parametrize(
    ("sent", "returned"),
    [("4.0.3", "4.0.3"), (">= 2.31,< 3", ">= 2.31, < 3"), ("", None)],
)
async def test_installed_version_reads_like_on_the_page(sent, returned) -> None:
    alerts = (alert(installed=sent),)
    snapshot = Snapshot((RepoResult("me/app", RepoStatus.OK, alerts),), NOW)
    out = await Harness(snapshot).ok("list_alerts")
    assert out["alerts"][0]["installed_version"] == returned


@pytest.mark.parametrize(
    ("arguments", "numbers"),
    [
        ({"severity": "critical"}, [2]),
        ({"ecosystem": "NPM"}, [3]),
        ({"repo": "ME/App"}, [2, 1, 3]),
        ({"include_dev": False}, [1, 3]),
        ({"include_transitive": False}, [2, 1]),
        ({"descending": False}, [3, 1, 2]),
    ],
)
async def test_list_filters(arguments: dict, numbers: list[int]) -> None:
    out = await Harness(HEALTHY).ok("list_alerts", **arguments)
    assert [a["number"] for a in out["alerts"]] == numbers
    assert out["total_matching"] == len(numbers)


async def test_list_pages() -> None:
    harness = Harness(HEALTHY)
    first = await harness.ok("list_alerts", limit=2)
    assert ([a["number"] for a in first["alerts"]], first["next_offset"]) == ([2, 1], 2)
    rest = await harness.ok("list_alerts", limit=2, offset=2)
    assert ([a["number"] for a in rest["alerts"]], rest["next_offset"]) == ([3], None)
    assert first["total_matching"] == rest["total_matching"] == 3


@pytest.mark.parametrize(
    "arguments",
    [
        {"repo": "me/typo"},
        {"ecosystem": "cobol"},
        {"severity": "urgent"},
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"next_action": "merge_it"},
        {"search": "x" * 101},
    ],
)
async def test_bad_filters_are_errors_not_empty_lists(arguments: dict) -> None:
    message = await Harness(HEALTHY).error("list_alerts", **arguments)
    assert next(iter(arguments)) in message.lower()


async def test_github_text_is_stripped_of_hidden_characters_and_bounded() -> None:
    nasty = alert(
        summary="a\u202eb\x00c\n" + "x" * 5000,
        package="req\u200buests",
        fix_status=FixStatus.FAILED,
        fix_failure=FixFailure("No fix"),
    )
    snapshot = Snapshot((RepoResult("me/app", RepoStatus.OK, (nasty,)),), NOW)
    out = await Harness(snapshot).ok("list_alerts", include_advisory_text=True)
    (row,) = out["alerts"]
    assert row["summary"].startswith("abc xxx")
    assert len(row["summary"]) <= 500
    assert row["package"] == "requests"
    assert (row["dependabot_fix"], row["dependabot_fix_error"]) == ("failed", "No fix")


async def test_advisory_text_is_left_out_unless_asked_for() -> None:
    harness = Harness(HEALTHY)
    default = await harness.ok("list_alerts")
    assert "Bad thing" not in json.dumps(default)
    asked = await harness.ok("list_alerts", include_advisory_text=True)
    assert {a["summary"] for a in asked["alerts"]} == {"Bad thing"}


async def test_tools_share_the_cache_and_refetch_after_five_minutes() -> None:
    harness = Harness(HEALTHY)
    await harness.ok("get_alert_summary")
    await harness.ok("list_alerts")
    assert harness.calls == 1
    harness.now += timedelta(minutes=5)
    await harness.ok("list_alerts")
    assert harness.calls == 2


async def test_refresh_tool_is_limited_and_says_when_to_retry() -> None:
    harness = Harness(HEALTHY)
    first = await harness.ok("refresh_alerts")
    assert (first["refreshed"], first["retry_after_seconds"]) == (True, 0)
    harness.now += timedelta(seconds=15)
    second = await harness.ok("refresh_alerts")
    assert (second["refreshed"], second["retry_after_seconds"]) == (False, 45)
    assert second["summary"]["total_open"] == 3
    assert harness.calls == 1


async def test_first_fetch_failure_is_a_readable_tool_error() -> None:
    harness = Harness(FetchError(RepoStatus.FORBIDDEN, "Token rejected"))
    for tool in ("get_alert_summary", "list_alerts", "refresh_alerts"):
        assert "Token rejected" in await harness.error(tool)


@pytest.mark.parametrize(
    ("setup", "says"),
    [
        (
            Setup.SIGN_IN,
            "Not signed in. Run `dependaboard` and sign in, or set GITHUB_TOKEN.",
        ),
        (
            Setup.ENDED,
            "Your sign-in has ended. Run `dependaboard` and sign in again.",
        ),
        (
            Setup.CHOOSE_REPOS,
            "No repositories chosen. Run `dependaboard` and choose some.",
        ),
    ],
)
async def test_missing_setup_tells_what_to_do(setup: Setup, says: str) -> None:
    harness = Harness(SetupNeeded(setup))
    for tool in ("get_alert_summary", "list_alerts", "refresh_alerts"):
        assert says in await harness.error(tool)


@pytest.fixture
def signed_in(tmp_path: Path) -> tuple[LoginStore, MCPServer]:
    """A server whose access is the sign-in saved in `tmp_path`."""
    store = LoginStore(tmp_path / "login.json")
    access = LoginAccess(store, GitHubLogin([].append), lambda: NOW, [].append)

    async def fetch() -> Snapshot:
        await access.token()
        return HEALTHY

    cache = SnapshotCache(fetch, clock=lambda: NOW, owner=access.key)
    return store, create_mcp_server(cache, clock=lambda: NOW, access=access)


async def test_sign_in_and_out_elsewhere_count_without_a_restart(
    signed_in: tuple[LoginStore, MCPServer],
) -> None:
    store, server = signed_in
    async with Client(server) as client:
        assert (await client.call_tool("list_alerts", {})).is_error
        store.save(Login(7, "octocat", "a", NOW + timedelta(hours=8), "r"))
        assert not (await client.call_tool("list_alerts", {})).is_error
        store.delete()
        for tool in ("list_alerts", "get_alert_summary", "refresh_alerts"):
            gone = await client.call_tool(tool, {})
            assert gone.is_error, tool
            assert "Not signed in" in str(gone.content)


async def test_crash_details_do_not_reach_the_agent() -> None:
    message = await Harness(RuntimeError("secret detail")).error("list_alerts")
    assert "secret detail" not in message


async def test_old_data_after_a_failed_refresh_is_marked() -> None:
    harness = Harness(HEALTHY, FetchError(RepoStatus.ERROR, "timed out"))
    await harness.ok("list_alerts")
    harness.now += timedelta(minutes=5)
    out = await harness.ok("list_alerts")
    assert len(out["alerts"]) == 3
    assert out["data"]["stale"] is True
    assert out["data"]["last_refresh_error"] == "timed out"


async def test_real_process_starts_without_a_sign_in(tmp_path) -> None:
    home = str(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from dependaboard import main; main()", "mcp"],
        env={**env, "HOME": home, "USERPROFILE": home},
        cwd=tmp_path,
    )
    async with Client(params) as client:
        result = await client.call_tool("list_alerts", {})
    assert result.is_error
    assert "Not signed in" in str(result.content)


async def test_real_process_speaks_mcp_over_stdio(tmp_path) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from dependaboard import main; main()", "mcp"],
        env={**os.environ, "GITHUB_TOKEN": "not_a_real_token_for_tests"},
        cwd=tmp_path,
    )
    async with Client(params) as client:
        tools = (await client.list_tools()).tools
    assert len(tools) == 3


@pytest.mark.parametrize(
    "changes", [{"pr_denied": True}, {"fix_status": FixStatus.UNKNOWN}]
)
async def test_unreadable_pull_request_is_not_reported_as_none(changes: dict) -> None:
    snapshot = Snapshot(
        (RepoResult("me/app", RepoStatus.OK, (alert(**changes),)),), NOW
    )
    (row,) = (await Harness(snapshot).ok("list_alerts"))["alerts"]
    assert row["pull_request_url"] is None
    assert row["pull_request_unknown"] is True


PR_URL = "https://github.com/me/app/pull/7"
MIXED = Snapshot(
    (
        RepoResult(
            "me/app",
            RepoStatus.OK,
            (
                alert(cve_id="CVE-2026-0001"),
                alert(number=2, pr_url=PR_URL, pr_checks=PrChecks.READY),
                alert(number=3, package="flask", patched_version=None),
                alert(number=4, package="flask", fix_status=FixStatus.FAILED),
            ),
        ),
    ),
    NOW,
)


async def test_summary_counts_every_next_action() -> None:
    out = await Harness(MIXED).ok("get_alert_summary")
    assert out["by_next_action"] == {
        "merge": 1,
        "fix_pr": 0,
        "fix_failed": 1,
        "no_pr": 1,
        "wait_pr": 0,
        "unknown": 0,
        "no_fix": 1,
    }


@pytest.mark.parametrize(
    ("arguments", "numbers"),
    [
        ({"next_action": "merge"}, [2]),
        ({"next_action": "no_fix"}, [3]),
        ({"next_action": "wait_pr"}, []),
        ({"search": "FLASK"}, [3, 4]),
        ({"search": "cve-2026-0001"}, [1]),
        ({"search": "flask bad"}, [3, 4]),
        ({"search": "flask missing"}, []),
        ({"search": "flask", "next_action": "fix_failed"}, [4]),
        ({"search": ""}, [1, 2, 3, 4]),
    ],
)
async def test_list_filters_by_next_action_and_search(
    arguments: dict, numbers: list[int]
) -> None:
    out = await Harness(MIXED).ok("list_alerts", **arguments)
    assert sorted(a["number"] for a in out["alerts"]) == numbers
    assert out["total_matching"] == len(numbers)


async def test_nothing_to_run_when_a_pull_request_is_open_or_no_fix_exists() -> None:
    out = await Harness(MIXED).ok("list_alerts")
    rows = {a["number"]: a for a in out["alerts"]}
    assert rows[1]["cve_id"] == "CVE-2026-0001"
    for number, action in ((2, "merge"), (3, "no_fix")):
        row = rows[number]
        assert row["next_action"] == action
        fix = row["fix_command"], row["fix_note"], row["fixed_package"]
        assert fix == (None, None, None)


async def test_fixed_package_stands_in_when_there_is_no_command() -> None:
    by_hand = alert(ecosystem="npm", package="left-pad", manifest_path="package.json")
    snapshot = Snapshot((RepoResult("me/app", RepoStatus.OK, (by_hand,)),), NOW)
    (row,) = (await Harness(snapshot).ok("list_alerts"))["alerts"]
    assert (row["fix_command"], row["fixed_package"]) == (None, "left-pad@2.32.0")


@pytest.mark.parametrize(
    "changes",
    [
        {"package": 'x"; rm -rf ~; "'},
        {"package": "req\u200buests"},
        {"package": "a" * 600},
    ],
)
async def test_unsafe_or_overlong_fixes_are_left_out_not_cut(changes: dict) -> None:
    snapshot = Snapshot(
        (RepoResult("me/app", RepoStatus.OK, (alert(**changes),)),), NOW
    )
    (row,) = (await Harness(snapshot).ok("list_alerts"))["alerts"]
    fix = row["fix_command"], row["fix_note"], row["fixed_package"]
    assert fix == (None, None, None)


async def test_note_without_a_command_names_what_holds_the_fix_back() -> None:
    held = NpmUpdate("1.0.0", (NpmBlocker("parser", "1.4.4", "1.0.0"),), False)
    changes = {"ecosystem": "npm", "manifest_path": "package-lock.json"}
    found = alert(package="left-pad", npm_update=held, **changes)
    snapshot = Snapshot((RepoResult("me/app", RepoStatus.OK, (found,)),), NOW)
    (row,) = (await Harness(snapshot).ok("list_alerts"))["alerts"]
    assert (row["fix_command"], row["fix_folder"]) == (None, None)
    assert row["fix_note"].startswith("parser 1.4.4 requires left-pad 1.0.0")


async def test_folder_of_a_command_is_given() -> None:
    changes = {"ecosystem": "npm", "manifest_path": "web/package-lock.json"}
    found = alert(package="left-pad", **changes)
    snapshot = Snapshot((RepoResult("me/app", RepoStatus.OK, (found,)),), NOW)
    (row,) = (await Harness(snapshot).ok("list_alerts"))["alerts"]
    assert (row["fix_command"], row["fix_folder"]) == ('npm update "left-pad"', "web")
