"""The real program with a made-up GitHub: python -m tests.e2e.serve PORT [switches].

GitHub is faked inside this process, so nothing here can reach the network and
the app needs no setting for another address. Switches:

--later        one more alert, and the second repo answers only once the file
               `go` is there
--one-pull     one pull request fixes both alerts of the first repo, which has one
               more alert, without a fix
--unconfirmed  the code of a sign-in is never confirmed
"""

import asyncio
import json
import logging
import sys
from pathlib import Path

import httpx
import respx

from dependaboard.cli import main
from tests.conftest import GRAPHQL_URL, alert_json, graphql_page, repo_json

ACCOUNT = "octocat"
ACCOUNT_ID = 7
USER_CODE = "WDJB-0001"
LATER = "--later"
UNCONFIRMED = "--unconfirmed"
ONE_PULL = "--one-pull"
GO = Path("go")
API = "https://api.github.com"
SHOP = f"{API}/repos/{ACCOUNT}/shop"
BLOG = f"{API}/repos/{ACCOUNT}/blog"

log = logging.getLogger("tests.e2e.serve")


def alert(
    repo: str, number: int, package: str, ecosystem: str, severity: str, scope: str
) -> dict:
    return alert_json(
        number=number,
        html_url=f"https://github.com/{ACCOUNT}/{repo}/security/dependabot/{number}",
        dependency={
            "package": {"name": package, "ecosystem": ecosystem},
            "manifest_path": "package.json" if ecosystem == "npm" else "pyproject.toml",
            "scope": scope,
            "relationship": "direct",
            "version_requirement": "= 1.0.0",
        },
        security_advisory={
            "ghsa_id": f"GHSA-aaaa-bbbb-000{number}",
            "summary": f"Made-up problem in {package}",
            "severity": severity,
        },
        security_vulnerability={"first_patched_version": {"identifier": "1.0.1"}},
    )


SHOP_ALERTS = [
    alert("shop", 1, "requests", "pip", "critical", "runtime"),
    alert("shop", 2, "lodash", "npm", "high", "runtime"),
]
BLOG_ALERTS = [
    alert("blog", 1, "jinja2", "pip", "medium", "runtime"),
    alert("blog", 2, "pytest", "pip", "low", "development"),
]
LATER_ALERT = alert("shop", 3, "urllib3", "pip", "critical", "runtime")
UNFIXED_ALERT = alert("shop", 4, "flask", "pip", "critical", "runtime") | {
    "security_vulnerability": {"first_patched_version": None}
}
PULL = {
    "url": f"https://github.com/{ACCOUNT}/shop/pull/9",
    "state": "OPEN",
    "isDraft": False,
    "mergeable": "MERGEABLE",
    "mergeStateStatus": "CLEAN",
    "statusCheckRollup": {"state": "SUCCESS"},
}


def not_mocked(request: httpx.Request) -> httpx.Response:
    log.error("not mocked: %s %s", request.method, request.url.path)
    raise httpx.ConnectError("", request=request)


def fake_sign_in(github: respx.MockRouter, confirmed: bool) -> None:
    github.post("https://github.com/login/device/code").respond(
        json={
            "device_code": "d" * 40,
            "user_code": USER_CODE,
            "expires_in": 900,
            "interval": 1,
        }
    )
    keys = {
        "access_token": "ghu_" + "a" * 36,
        "refresh_token": "ghr_" + "b" * 76,
        "expires_in": 28800,
    }
    waiting = httpx.Response(200, json={"error": "authorization_pending"})
    github.post("https://github.com/login/oauth/access_token").mock(
        side_effect=[waiting, httpx.Response(200, json=keys)]
        if confirmed
        else lambda _request: waiting
    )
    github.get(f"{API}/user").respond(json={"id": ACCOUNT_ID, "login": ACCOUNT})


def fix_status(request: httpx.Request) -> httpx.Response:
    """Both alerts of the first repo have the same pull request."""
    shop = json.loads(request.content)["variables"]["name"] == "shop"
    update = {"pullRequest": PULL, "error": None}
    nodes = [{"number": n, "dependabotUpdate": update} for n in (1, 2)]
    return httpx.Response(200, json=graphql_page(nodes if shop else []))


def fake_repos(github: respx.MockRouter, later: bool, one_pull: bool) -> None:
    async def blog_alerts(_request: httpx.Request) -> httpx.Response:
        while later and not GO.exists():  # noqa: ASYNC110, ASYNC240  # the test makes it
            await asyncio.sleep(0.05)
        return httpx.Response(200, json=BLOG_ALERTS)

    shop_alerts = [*SHOP_ALERTS, LATER_ALERT] if later else SHOP_ALERTS
    if one_pull:
        shop_alerts = [*shop_alerts, UNFIXED_ALERT]
    installed = [repo_json(ACCOUNT, "shop"), repo_json(ACCOUNT, "blog")]
    github.get(f"{API}/user/installations/1/repositories").respond(
        json={"repositories": installed}
    )
    github.get(f"{API}/user/installations").respond(
        json={
            "installations": [
                {"id": 1, "suspended_at": None, "account": {"login": ACCOUNT}}
            ]
        }
    )
    opened = {"state": "open"}
    github.get(f"{SHOP}/dependabot/alerts", params=opened).respond(json=shop_alerts)
    github.get(f"{BLOG}/dependabot/alerts", params=opened).mock(side_effect=blog_alerts)
    for repo in (SHOP, BLOG):
        github.get(f"{repo}/dependabot/alerts").respond(json=[])  # closed ones
        github.get(f"{repo}/dependency-graph/sbom/generate-report").respond(404)
    github.get(f"{SHOP}/contents/.github/dependabot.yml").respond(json={})
    github.get(url__startswith=f"{BLOG}/contents/.github/").respond(404)
    graphql = github.post(GRAPHQL_URL)
    if one_pull:
        graphql.mock(side_effect=fix_status)
    else:
        graphql.respond(json=graphql_page([]))


def run(port: str, *switches: str) -> int:
    with respx.mock(assert_all_called=False) as github:
        fake_sign_in(github, UNCONFIRMED not in switches)
        fake_repos(github, LATER in switches, ONE_PULL in switches)
        github.route().mock(side_effect=not_mocked)
        return main(["--port", port, "--no-browser"])


if __name__ == "__main__":
    raise SystemExit(run(*sys.argv[1:]))
