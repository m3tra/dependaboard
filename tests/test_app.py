import asyncio
import json
import logging
import re
import time
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from dependaboard.app import (
    ALLOWED_HOSTS,
    GENERIC_ERROR,
    SECURITY_HEADERS,
    RefreshCancelled,
    Settings,
    SnapshotCache,
    create_app,
    is_same_origin,
)
from dependaboard.github import FetchError, Progress
from dependaboard.models import (
    Alert,
    ClosedAlert,
    FixFailure,
    FixStatus,
    PrChecks,
    RateLimit,
    RateLimitSource,
    RepoResult,
    RepoStatus,
    Severity,
    Snapshot,
)
from dependaboard.sbom import Package, RepoSbom
from dependaboard.sbom_cache import SbomCache
from dependaboard.store import SeenStore

BASE_URL = "http://127.0.0.1:8000"
FETCHED_AT = datetime(2026, 12, 1, tzinfo=UTC)


def make_alert(**overrides: object) -> Alert:
    data: dict = {
        "repo": "me/app",
        "number": 1,
        "package": "requests",
        "ecosystem": "pip",
        "severity": Severity.HIGH,
        "summary": "Bad thing",
        "ghsa_id": "GHSA-xxxx-yyyy-zzzz",
        "manifest_path": "requirements.txt",
        "created_at": datetime(2026, 11, 1, tzinfo=UTC),
        "patched_version": "2.32.0",
        "html_url": "https://github.com/me/app/security/dependabot/1",
    }
    data.update(overrides)
    return Alert(**data)


def make_snapshot(*results: RepoResult) -> Snapshot:
    return Snapshot(results, FETCHED_AT)


class Stub:
    def __init__(self, outcome: Snapshot | Exception) -> None:
        self.outcome = outcome
        self.calls = 0

    async def __call__(self) -> Snapshot:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def build_client(outcome: Snapshot | Exception) -> tuple[TestClient, Stub]:
    stub = Stub(outcome)
    return TestClient(create_app(stub, Settings(port=8000)), base_url=BASE_URL), stub


@pytest.fixture
def snapshot() -> Snapshot:
    return make_snapshot(
        RepoResult("me/app", RepoStatus.OK, (make_alert(),)),
    )


@pytest.fixture
def stub(snapshot: Snapshot) -> Stub:
    return Stub(snapshot)


@pytest.fixture
def client(stub: Stub) -> TestClient:
    return TestClient(create_app(stub, Settings(port=8000)), base_url=BASE_URL)


def test_settings_allowed_origins() -> None:
    assert Settings(port=8123).allowed_origins == frozenset(
        {"http://127.0.0.1:8123", "http://localhost:8123"}
    )
    assert ALLOWED_HOSTS == ["127.0.0.1", "localhost"]


def test_index_renders_alerts_and_counts(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert "requests" in body
    assert "me/app" in body
    assert "High" in body
    assert "https://github.com/me/app/security/dependabot/1" in body
    assert "1 open" in body


def test_index_empty_snapshot_shows_empty_state() -> None:
    client, _ = build_client(make_snapshot())
    response = client.get("/")
    assert response.status_code == 200
    assert "0 open" in response.text


def test_index_lists_disabled_and_problem_repos() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/off", RepoStatus.ALERTS_DISABLED),
            RepoResult("me/denied", RepoStatus.FORBIDDEN, message="Token lacks access"),
            RepoResult("me/busy", RepoStatus.RATE_LIMITED, message="Slow down"),
            RepoResult("me/broken", RepoStatus.ERROR, message="Boom"),
        )
    )
    body = client.get("/").text
    for expected in (
        "me/off",
        "me/denied",
        "me/busy",
        "me/broken",
        "Token lacks access",
    ):
        assert expected in body


def test_index_filters_via_query() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult(
                "me/app",
                RepoStatus.OK,
                (
                    make_alert(package="highpkg", severity=Severity.HIGH),
                    make_alert(number=2, package="critpkg", severity=Severity.CRITICAL),
                ),
            )
        )
    )
    body = client.get("/", params={"severity": "critical"}).text
    assert "critpkg" in body
    assert "highpkg" not in body


def test_index_ignores_unknown_query_values(client: TestClient) -> None:
    response = client.get("/", params={"repo": "<script>x</script>"})
    assert response.status_code == 200
    assert "<script>x</script>" not in response.text
    assert "requests" in response.text


def test_snapshot_cached_across_loads(client: TestClient, stub: Stub) -> None:
    client.get("/")
    client.get("/")
    assert stub.calls == 1


def test_refresh_refetches_and_redirects(snapshot: Snapshot) -> None:
    stub, now = Stub(snapshot), [FETCHED_AT]
    app = create_app(stub, Settings(port=8000), clock=lambda: now[0])
    client = TestClient(app, base_url=BASE_URL)
    client.get("/")
    now[0] += timedelta(minutes=1)
    response = client.post(
        "/refresh", headers={"Origin": BASE_URL}, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert stub.calls == 2


async def test_concurrent_refreshes_collapse(snapshot: Snapshot) -> None:
    gate = asyncio.Event()
    calls = 0

    async def slow() -> Snapshot:
        nonlocal calls
        calls += 1
        await gate.wait()
        return snapshot

    async def open_gate() -> None:
        gate.set()

    cache = SnapshotCache(slow)
    # Tasks run FIFO: both refreshes reach the lock before the gate opens.
    first = asyncio.create_task(cache.refresh())
    second = asyncio.create_task(cache.refresh())
    opener = asyncio.create_task(open_gate())
    results = await asyncio.gather(first, second, opener)
    assert calls == 1
    assert results[:2] == [snapshot, snapshot]


def test_index_listing_failure_shows_banner_502() -> None:
    error = FetchError(RepoStatus.FORBIDDEN, "Token rejected (invalid or expired)")
    client, _ = build_client(error)
    response = client.get("/")
    assert response.status_code == 502
    assert "Token rejected (invalid or expired)" in response.text
    assert "security_events" in response.text


def test_refresh_failure_shows_502() -> None:
    client, _ = build_client(FetchError(RepoStatus.ERROR, "GitHub request timed out"))
    response = client.post("/refresh", headers={"Origin": BASE_URL})
    assert response.status_code == 502
    assert "GitHub request timed out" in response.text


def test_alert_summary_is_escaped() -> None:
    alert = make_alert(summary="<script>alert(1)</script>")
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (alert,)))
    )
    body = client.get("/").text
    assert "&lt;script&gt;" in body
    assert "<script>alert(1)" not in body


def test_missing_html_url_renders_no_link() -> None:
    alert = make_alert(html_url=None, patched_version=None)
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (alert,)))
    )
    body = client.get("/").text
    assert 'href="None"' not in body
    assert "—" in body


def test_static_css_served(client: TestClient) -> None:
    response = client.get("/static/style.css")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")


async def test_failed_fetch_then_refresh_succeeds(snapshot: Snapshot) -> None:
    outcomes: list[Snapshot | Exception] = [
        FetchError(RepoStatus.ERROR, "boom"),
        snapshot,
    ]

    async def flaky() -> Snapshot:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    cache = SnapshotCache(flaky)
    with pytest.raises(FetchError):
        await cache.refresh()
    assert await cache.refresh() == snapshot
    assert await cache.get() == snapshot


async def test_concurrent_gets_on_empty_cache_fetch_once(snapshot: Snapshot) -> None:
    gate = asyncio.Event()
    calls = 0

    async def slow() -> Snapshot:
        nonlocal calls
        calls += 1
        await gate.wait()
        return snapshot

    async def open_gate() -> None:
        gate.set()

    cache = SnapshotCache(slow)
    first = asyncio.create_task(cache.get())
    second = asyncio.create_task(cache.get())
    opener = asyncio.create_task(open_gate())
    results = await asyncio.gather(first, second, opener)
    assert calls == 1
    assert results[:2] == [snapshot, snapshot]


def test_index_age_uses_injected_clock(snapshot: Snapshot, stub: Stub) -> None:
    fixed = datetime(2026, 12, 1, tzinfo=UTC)
    app = create_app(stub, Settings(port=8000), clock=lambda: fixed)
    body = TestClient(app, base_url=BASE_URL).get("/").text
    assert "<td>30</td>" in body


def test_github_link_label_starts_with_visible_text(client: TestClient) -> None:
    body = client.get("/").text
    assert 'aria-label="View on GitHub: alert 1 for requests in me/app"' in body


def test_bad_host_rejected(client: TestClient) -> None:
    response = client.get("/", headers={"Host": "evil.com"})
    assert response.status_code == 400


def test_localhost_host_allowed(client: TestClient) -> None:
    response = client.get("/", headers={"Host": "localhost:8000"})
    assert response.status_code == 200


def test_security_headers_present(client: TestClient) -> None:
    for path in ("/", "/static/style.css", "/nope"):
        response = client.get(path)
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value, (path, name)


def test_redirect_and_405_responses_have_security_headers(
    client: TestClient,
) -> None:
    redirect = client.post(
        "/refresh", headers={"Origin": BASE_URL}, follow_redirects=False
    )
    not_allowed = client.get("/refresh")
    assert redirect.status_code == 303
    assert not_allowed.status_code == 405
    for response in (redirect, not_allowed):
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value, (response.status_code, name)


def test_bad_host_response_has_security_headers(client: TestClient) -> None:
    response = client.get("/", headers={"Host": "evil.com"})
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_and_openapi_disabled(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.com"},
        {"Origin": "null"},
        {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
        {"Origin": "null", "Sec-Fetch-Site": "same-site"},
        {},
        {"Sec-Fetch-Site": "cross-site"},
        {"Referer": "http://evil.com/"},
        {"Referer": "http://[::1"},
        {"Referer": "garbage"},
    ],
)
def test_refresh_csrf_rejected(
    client: TestClient, stub: Stub, headers: dict[str, str]
) -> None:
    response = client.post("/refresh", headers=headers, follow_redirects=False)
    assert response.status_code == 403
    assert stub.calls == 0


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://localhost:8000"},
        {"Origin": "null", "Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "same-origin"},
        {"Referer": "http://127.0.0.1:8000/"},
    ],
)
def test_refresh_csrf_allowed(
    client: TestClient, stub: Stub, headers: dict[str, str]
) -> None:
    response = client.post("/refresh", headers=headers, follow_redirects=False)
    assert response.status_code == 303
    assert stub.calls == 1


def test_origin_takes_precedence_over_sec_fetch_site_reject(
    client: TestClient, stub: Stub
) -> None:
    headers = {"Origin": "http://evil.com", "Sec-Fetch-Site": "same-origin"}
    response = client.post("/refresh", headers=headers, follow_redirects=False)
    assert response.status_code == 403
    assert stub.calls == 0


def test_origin_takes_precedence_over_sec_fetch_site_allow(
    client: TestClient, stub: Stub
) -> None:
    headers = {"Origin": BASE_URL, "Sec-Fetch-Site": "cross-site"}
    response = client.post("/refresh", headers=headers, follow_redirects=False)
    assert response.status_code == 303
    assert stub.calls == 1


def test_refresh_csrf_rejection_logs_warning(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="dependaboard"):
        client.post("/refresh", headers={"Origin": "http://evil.com"})
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_unhandled_error_is_generic_500(caplog: pytest.LogCaptureFixture) -> None:
    stub = Stub(RuntimeError("db password hunter2"))
    app = create_app(stub, Settings(port=8000))
    client = TestClient(app, base_url=BASE_URL, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="dependaboard"):
        response = client.get("/")
    assert response.status_code == 500
    assert "Something went wrong. Check the server logs." in response.text
    assert "hunter2" not in response.text
    assert "Traceback" not in response.text
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert any(r.exc_info for r in caplog.records)


def test_request_log_excludes_query(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="dependaboard.http"):
        client.get("/?repo=secretvalue")
    assert "GET '/' -> 200" in caplog.text
    assert "secretvalue" not in caplog.text


def test_get_refresh_not_allowed(client: TestClient) -> None:
    assert client.get("/refresh").status_code == 405


CONTROL_PATH = "/%1b[2J"


def test_request_log_escapes_control_characters(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="dependaboard.http"):
        client.get(CONTROL_PATH)
    assert "\x1b" not in caplog.text
    assert r"\x1b" in caplog.text


def test_csrf_reject_logs_warning(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="dependaboard"):
        response = client.post("/refresh", headers={"Origin": "http://evil.com"})
    assert response.status_code == 403
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("/refresh" in r.getMessage() for r in warnings)


def test_unhandled_error_is_access_logged_as_500(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(Stub(RuntimeError("boom")), Settings(port=8000))
    client = TestClient(app, base_url=BASE_URL, raise_server_exceptions=False)
    with caplog.at_level(logging.INFO, logger="dependaboard.http"):
        client.get("/")
    assert "GET '/' -> 500" in caplog.text


def test_error_500_page_has_no_empty_hint() -> None:
    app = create_app(Stub(RuntimeError("boom")), Settings(port=8000))
    client = TestClient(app, base_url=BASE_URL, raise_server_exceptions=False)
    body = client.get("/").text
    assert 'class="hint"' not in body
    assert "Something went wrong" in body


def test_error_502_forbidden_shows_auth_hint() -> None:
    client, _ = build_client(FetchError(RepoStatus.FORBIDDEN, "x"))
    body = client.get("/").text
    assert 'class="hint"' in body
    assert "security_events" in body


@pytest.mark.parametrize("status", [RepoStatus.RATE_LIMITED, RepoStatus.ERROR])
def test_error_502_non_auth_has_no_hint(status: RepoStatus) -> None:
    client, _ = build_client(FetchError(status, "x"))
    body = client.get("/").text
    assert 'class="hint"' not in body
    assert "security_events" not in body


EXPECTED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
    "base-uri 'none'"
)
JSON_BLOCK_RE = re.compile(
    r'<script type="application/json" id="chart-data">(.*?)</script>', re.DOTALL
)


def chart_json(body: str) -> dict:
    match = JSON_BLOCK_RE.search(body)
    assert match is not None
    return json.loads(match.group(1))


def test_csp_allows_only_self_scripts(client: TestClient) -> None:
    assert client.get("/").headers["Content-Security-Policy"] == EXPECTED_CSP


def test_index_embeds_chart_data_json() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult(
                "me/app",
                RepoStatus.OK,
                (
                    make_alert(severity=Severity.HIGH),
                    make_alert(number=2, severity=Severity.CRITICAL),
                ),
            )
        )
    )
    assert chart_json(client.get("/").text)["severity"]["counts"] == [1, 1, 0, 0, 0]
    filtered = client.get("/", params={"severity": "critical"}).text
    assert chart_json(filtered)["severity"]["counts"] == [1, 0, 0, 0, 0]


def test_chart_data_block_escapes_html() -> None:
    evil = "</script><script>alert(1)</script>"
    alert = make_alert(ecosystem=evil)
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (alert,)))
    )
    body = client.get("/").text
    assert "</script><script>" not in body
    assert chart_json(body)["ecosystems"]["labels"] == [evil]


def test_index_has_no_inline_executable_script(client: TestClient) -> None:
    body = client.get("/").text
    tags = re.findall(r"<script\b[^>]*>", body)
    assert tags
    for tag in tags:
        assert 'src="/static/' in tag or 'type="application/json"' in tag, tag


def test_index_has_five_accessible_canvases(client: TestClient) -> None:
    body = client.get("/").text
    for name in ("severity", "repos", "ecosystems", "age", "trend"):
        match = re.search(rf'<canvas id="chart-{name}"[^>]*>', body)
        assert match is not None, name
        assert 'role="img"' in match.group(0)
        assert "aria-label=" in match.group(0)
    assert body.count("</canvas>") == 5


@pytest.mark.parametrize("name", ["vendor/chart.umd.min.js", "charts.js"])
def test_static_chart_assets_served(client: TestClient, name: str) -> None:
    response = client.get(f"/static/{name}")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    for header, value in SECURITY_HEADERS.items():
        assert response.headers[header] == value


def test_repos_canvas_fallback_lists_totals() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult(
                "me/app",
                RepoStatus.OK,
                (make_alert(), make_alert(number=2, severity=Severity.LOW)),
            )
        )
    )
    body = client.get("/").text
    match = re.search(r'<canvas id="chart-repos".*?</canvas>', body, re.DOTALL)
    assert match is not None
    assert "me/app: 2" in match.group(0)


def snapshot_with(*alerts: Alert) -> Snapshot:
    repos = sorted({a.repo for a in alerts})
    return make_snapshot(
        *(
            RepoResult(r, RepoStatus.OK, tuple(a for a in alerts if a.repo == r))
            for r in repos
        )
    )


def test_severity_chips_link_and_mark_active() -> None:
    client, _ = build_client(
        snapshot_with(make_alert(repo="o/r", severity=Severity.HIGH))
    )
    body = client.get("/?repo=o/r&severity=high").text
    assert 'href="/?severity=critical&amp;repo=o%2Fr"' in body
    assert re.search(r'<a[^>]*aria-current="true"[^>]*>\s*High', body)


def _severity_chip_classes(query: str) -> dict[str, str]:
    client, _ = build_client(snapshot_with(make_alert()))
    body = client.get(f"/{query}").text
    nav = body[body.index('aria-label="Filter by severity"') :].split("</nav>")[0]
    chips = re.findall(r'<a class="([^"]*)"[^>]*>(\w+) \d+</a>', nav)
    return {label: classes for classes, label in chips}


def test_severity_chips_have_the_badge_colors() -> None:
    assert _severity_chip_classes("") == {
        "All": "chip",
        "Critical": "chip sev-critical",
        "High": "chip sev-high",
        "Medium": "chip sev-medium",
        "Low": "chip sev-low",
        "Unknown": "chip sev-unknown",
    }


def test_choosing_a_severity_greys_out_the_others_but_not_all() -> None:
    assert _severity_chip_classes("?severity=high") == {
        "All": "chip",
        "Critical": "chip chip-off",
        "High": "chip sev-high",
        "Medium": "chip chip-off",
        "Low": "chip chip-off",
        "Unknown": "chip chip-off",
    }


def test_tiles_use_unfiltered_totals() -> None:
    client, _ = build_client(
        snapshot_with(
            make_alert(severity=Severity.CRITICAL),
            make_alert(severity=Severity.LOW, number=2),
        )
    )
    body = client.get("/?severity=low").text
    match = re.search(r'class="tile tile-critical".*?</', body, re.S)
    assert match
    assert ">1<" in match.group(0)


def test_affected_repos_tile_counts_out_of_total() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("o/a", RepoStatus.OK, (make_alert(repo="o/a"),)),
            RepoResult("o/b", RepoStatus.OK, (make_alert(repo="o/b"),)),
            RepoResult("o/c", RepoStatus.OK),
        )
    )
    assert re.search(r"2\s*/\s*3", client.get("/").text)


def test_sort_header_links_flip_direction(client: TestClient) -> None:
    body = client.get("/").text
    assert 'href="/?dir=asc"' in body
    assert 'aria-sort="descending"' in body


def _mixed_client() -> TestClient:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/on1", RepoStatus.OK, (make_alert(repo="me/on1"),)),
            RepoResult("me/on2", RepoStatus.OK),
            RepoResult("me/off1", RepoStatus.ALERTS_DISABLED),
            RepoResult("me/off2", RepoStatus.ALERTS_DISABLED),
            RepoResult("me/off3", RepoStatus.ALERTS_DISABLED),
            RepoResult("me/denied", RepoStatus.FORBIDDEN, message="No access"),
        )
    )
    return client


def _coverage_section(body: str) -> str:
    match = re.search(
        r'<section class="panel coverage".*?</section>', body, flags=re.DOTALL
    )
    assert match, "coverage panel missing"
    return match.group(0)


def _strip_section(body: str) -> str:
    match = re.search(
        r'<section class="coverage-strip".*?</section>', body, flags=re.DOTALL
    )
    assert match, "coverage strip missing"
    return match.group(0)


def test_coverage_strip_before_charts() -> None:
    body = _mixed_client().get("/").text
    tiles = body.index('class="tiles"')
    strip = body.index('class="coverage-strip"')
    assert tiles < strip < body.index('id="charts-heading"')


def test_strip_has_legend_and_bar_lists_panel_does_not() -> None:
    body = _mixed_client().get("/").text
    strip = _strip_section(body)
    for expected in ("2 on", "3 off", "1 unknown"):
        assert expected in strip
    assert len(re.findall(r'class="seg seg-', strip)) == 20
    panel = _coverage_section(body)
    assert "coverage-legend" not in panel
    assert "coverage-bar" not in panel
    assert 'class="seg' not in panel
    assert "Coverage details" in panel


def test_strip_empty_snapshot() -> None:
    client, _ = build_client(make_snapshot())
    body = client.get("/").text
    strip = _strip_section(body)
    assert "No repositories found" in strip
    assert "0 on" not in strip
    assert 'class="seg' not in strip
    assert "<details" not in body
    assert "Coverage details" not in body


def test_coverage_tile_and_counts() -> None:
    body = _mixed_client().get("/").text
    assert re.search(
        r'tile-value">2 / 6</span>\s*<span class="tile-label">Alerts on', body
    )
    section = _strip_section(body)
    assert "Dependabot coverage" in section
    assert "2 on" in section
    assert "3 off" in section
    assert "1 unknown" in section


def test_off_repos_link_to_settings() -> None:
    section = _mixed_client().get("/").text
    for name in ("off1", "off2", "off3"):
        assert re.search(
            rf'<a href="https://github.com/me/{name}/settings/security_analysis"'
            r'[^>]*rel="noopener noreferrer"',
            section,
        )
    assert "me/on1/settings" not in section
    assert "me/on2/settings" not in section


def test_coverage_lists_collapsed_and_old_details_gone() -> None:
    body = _mixed_client().get("/").text
    assert "alerts-off" not in body
    section = _coverage_section(body)
    details = re.findall(r"<details[^>]*>", section)
    assert len(details) == 1
    assert all("open" not in tag for tag in details)


def test_unknown_repos_in_visible_problems_panel_not_counted_as_off() -> None:
    body = _mixed_client().get("/").text
    assert "3 off" in _strip_section(body)
    assert "Dependabot alerts are off for 3 repos" in body
    panel = re.search(
        r'<section class="panel panel-warn" aria-labelledby="problems-heading"'
        r".*?</section>",
        body,
        flags=re.DOTALL,
    )
    assert panel
    assert "me/denied" in panel.group(0)
    assert "<details" not in panel.group(0)
    assert "me/denied" not in "".join(
        re.findall(r"<details.*?</details>", body, flags=re.DOTALL)
    )


def test_problems_panel_settings_link_only_for_forbidden_repos() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/denied", RepoStatus.FORBIDDEN, message="No access"),
            RepoResult("me/flaky", RepoStatus.ERROR, message="HTTP 502"),
            RepoResult("me/big", RepoStatus.RATE_LIMITED, message="Rate limit"),
        )
    )
    body = client.get("/").text
    panel = re.search(
        r'<section class="panel panel-warn" aria-labelledby="problems-heading"'
        r".*?</section>",
        body,
        flags=re.DOTALL,
    )
    assert panel
    rows = {
        name: next(
            li for li in re.findall(r"<li>.*?</li>", panel.group(0)) if name in li
        )
        for name in ("me/denied", "me/flaky", "me/big")
    }
    assert "me/denied/settings/security_analysis" in rows["me/denied"]
    assert "settings/security_analysis" not in rows["me/flaky"]
    assert "settings/security_analysis" not in rows["me/big"]


@pytest.mark.parametrize(
    "status",
    [
        RepoStatus.ALERTS_DISABLED,
        RepoStatus.OK,
        RepoStatus.FORBIDDEN,
        RepoStatus.ERROR,
        RepoStatus.RATE_LIMITED,
    ],
)
def test_hostile_repo_name_no_link_and_escaped(status: RepoStatus) -> None:
    hostile = 'me/x"><script>alert(1)</script>'
    client, _ = build_client(make_snapshot(RepoResult(hostile, status)))
    body = client.get("/").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "settings/security_analysis" not in body


def test_empty_snapshot_coverage_renders() -> None:
    client, _ = build_client(make_snapshot())
    response = client.get("/")
    assert response.status_code == 200
    assert re.search(
        r'tile-value">0 / 0</span>\s*<span class="tile-label">Alerts on', response.text
    )
    assert 'class="seg' not in response.text


def test_bar_has_20_cells_and_no_inline_style() -> None:
    response = _mixed_client().get("/")
    cells = re.findall(r'<span class="seg seg-(on|off|unknown)">', response.text)
    assert len(cells) == 20
    assert [cells.count(s) for s in ("on", "off", "unknown")] == [7, 10, 3]
    assert "style=" not in response.text
    assert (
        response.headers["Content-Security-Policy"]
        == SECURITY_HEADERS["Content-Security-Policy"]
    )


def test_problems_panel_only_when_problems(client: TestClient) -> None:
    assert "panel-warn" not in client.get("/").text
    bad, _ = build_client(make_snapshot(RepoResult("o/x", RepoStatus.ERROR)))
    assert "panel-warn" in bad.get("/").text


def test_empty_filtered_state_offers_clear_link(client: TestClient) -> None:
    body = client.get("/?severity=critical").text
    assert re.search(r'class="empty"[^>]*>[^<]*<a href="/">Clear filters</a>', body)


def test_long_summary_has_escaped_title() -> None:
    summary = '<b>x</b>"' + "y" * 300
    client, _ = build_client(snapshot_with(make_alert(summary=summary)))
    body = client.get("/").text
    assert 'title="&lt;b&gt;x&lt;/b&gt;&#34;' in body
    assert "<b>x</b>" not in body


def test_hostile_repo_name_escaped_in_hrefs() -> None:
    # Repo names are regex-validated upstream; this guards the template anyway.
    repo = 'o/"><script>'
    client, _ = build_client(snapshot_with(make_alert(repo=repo)))
    body = client.get("/", params={"repo": repo}).text
    page = re.sub(
        r'<script type="application/json" id="chart-data">.*?</script>',
        "",
        body,
        flags=re.S,
    )
    assert "<script>" not in page
    assert re.search(r"<option[^>]*>o/&#34;&gt;&lt;script&gt;</option>", page)
    assert re.search(r'<a class="chip" href="[^"]*repo=o%2F%22%3E%3Cscript%3E', page)


def test_rendered_pages_have_no_inline_style(client: TestClient) -> None:
    failing, _ = build_client(FetchError(RepoStatus.ERROR, "boom"))
    bodies = (
        client.get("/").text,
        client.get("/?severity=nope").text,
        failing.get("/").text,
    )
    for body in bodies:
        assert "style=" not in body
        assert "<style" not in body


# --- refresh progress ---------------------------------------------------


class Gate:
    """Fetcher that blocks until released, to observe the running state."""

    def __init__(self, outcome: Snapshot | Exception) -> None:
        self.outcome = outcome
        self.calls = 0
        self.release = asyncio.Event()

    async def __call__(self) -> Snapshot:
        self.calls += 1
        await self.release.wait()
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _wait_for_state(client: TestClient, wanted: str) -> dict:
    for _ in range(200):
        status = client.get("/refresh/status").json()
        if status["state"] == wanted:
            return status
        time.sleep(0.01)
    pytest.fail(f"state never became {wanted}: {status}")


def test_status_idle_before_any_refresh(client: TestClient) -> None:
    response = client.get("/refresh/status")
    assert response.status_code == 200
    assert response.json() == {"state": "idle", "done": 0, "total": 0, "message": ""}


def test_start_refresh_runs_and_reports_done(snapshot: Snapshot) -> None:
    stub = Stub(snapshot)
    with TestClient(create_app(stub, Settings(port=8000)), base_url=BASE_URL) as client:
        response = client.post("/refresh/start", headers={"Origin": BASE_URL})
        assert response.status_code == 202
        _wait_for_state(client, "done")
        assert stub.calls == 1
        assert client.get("/").status_code == 200
        assert stub.calls == 1


def test_start_collapses_double_start(snapshot: Snapshot) -> None:
    gate = Gate(snapshot)
    with TestClient(create_app(gate, Settings(port=8000)), base_url=BASE_URL) as client:
        headers = {"Origin": BASE_URL}
        first = client.post("/refresh/start", headers=headers)
        second = client.post("/refresh/start", headers=headers)
        assert first.status_code == second.status_code == 202
        assert _wait_for_state(client, "running")["state"] == "running"
        assert client.portal is not None
        client.portal.call(gate.release.set)
        _wait_for_state(client, "done")
        assert gate.calls == 1


def test_start_failure_with_fetch_error_shows_its_message() -> None:
    stub = Stub(FetchError(RepoStatus.ERROR, "boom"))
    with TestClient(create_app(stub, Settings(port=8000)), base_url=BASE_URL) as client:
        client.post("/refresh/start", headers={"Origin": BASE_URL})
        status = _wait_for_state(client, "error")
        assert status["message"] == "boom"


def test_start_failure_with_unexpected_error_is_generic_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stub = Stub(RuntimeError("secret-detail"))
    with (
        caplog.at_level(logging.ERROR, logger="dependaboard"),
        TestClient(create_app(stub, Settings(port=8000)), base_url=BASE_URL) as client,
    ):
        client.post("/refresh/start", headers={"Origin": BASE_URL})
        status = _wait_for_state(client, "error")
        body = client.get("/refresh/status").text
    assert status["message"] == GENERIC_ERROR
    assert "secret-detail" not in body
    assert any(r.exc_info for r in caplog.records)


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.com"},
        {},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
    ],
)
def test_start_csrf_rejected(
    client: TestClient, stub: Stub, headers: dict[str, str]
) -> None:
    response = client.post("/refresh/start", headers=headers)
    assert response.status_code == 403
    assert stub.calls == 0


@pytest.mark.parametrize(
    "headers",
    [{"Origin": BASE_URL}, {"Origin": "null", "Sec-Fetch-Site": "same-origin"}],
)
def test_start_csrf_allowed(snapshot: Snapshot, headers: dict[str, str]) -> None:
    stub = Stub(snapshot)
    with TestClient(create_app(stub, Settings(port=8000)), base_url=BASE_URL) as client:
        assert client.post("/refresh/start", headers=headers).status_code == 202
        _wait_for_state(client, "done")


def test_status_reports_progress_values(snapshot: Snapshot) -> None:
    progress = Progress()
    progress.reset(4)
    progress.advance()
    client = TestClient(
        create_app(Stub(snapshot), Settings(port=8000), progress=progress),
        base_url=BASE_URL,
    )
    status = client.get("/refresh/status").json()
    assert (status["done"], status["total"]) == (1, 4)


def test_csp_includes_connect_src_self(client: TestClient) -> None:
    csp = client.get("/").headers["Content-Security-Policy"]
    assert "connect-src 'self'" in csp
    assert csp.split("; ")[0] == "default-src 'none'"


def test_page_has_refresh_status_region_and_script(client: TestClient) -> None:
    body = client.get("/").text
    region = re.search(r'<div id="refresh-status"[^>]*>', body)
    assert region
    assert "hidden" in region.group(0)
    assert 'role="status"' in region.group(0)
    assert body.count("<progress ") == 1
    assert '<script src="/static/refresh.js"' in body
    assert re.search(r'<form[^>]*id="refresh-form"[^>]*action="/refresh"', body) or (
        re.search(r'<form[^>]*action="/refresh"[^>]*id="refresh-form"', body)
    )
    assert "style=" not in body


def test_refresh_status_sits_in_the_header(client: TestClient) -> None:
    body = client.get("/").text
    header = body[body.index("<header") : body.index("</header>")]
    assert body.count('id="refresh-status"') == 1
    for element_id in ("refresh-status", "refresh-progress", "refresh-cancel"):
        assert f'id="{element_id}"' in header


def test_static_refresh_js_served_with_security_headers(client: TestClient) -> None:
    response = client.get("/static/refresh.js")
    assert response.status_code == 200
    assert response.headers["Content-Security-Policy"] == EXPECTED_CSP


def test_start_resets_stale_progress(snapshot: Snapshot) -> None:
    progress = Progress()
    progress.reset(40)
    for _ in range(40):
        progress.advance()
    gate = Gate(snapshot)
    with TestClient(
        create_app(gate, Settings(port=8000), progress=progress), base_url=BASE_URL
    ) as client:
        response = client.post("/refresh/start", headers={"Origin": BASE_URL})
        assert (response.json()["done"], response.json()["total"]) == (0, 0)
        assert client.portal is not None
        client.portal.call(gate.release.set)
        _wait_for_state(client, "done")


def test_second_start_while_running_is_a_noop(snapshot: Snapshot) -> None:
    progress = Progress()
    gate = Gate(snapshot)
    with TestClient(
        create_app(gate, Settings(port=8000), progress=progress), base_url=BASE_URL
    ) as client:
        headers = {"Origin": BASE_URL}
        client.post("/refresh/start", headers=headers)
        progress.reset(10)
        progress.advance()
        second = client.post("/refresh/start", headers=headers)
        assert (second.json()["done"], second.json()["total"]) == (1, 10)
        assert client.portal is not None
        client.portal.call(gate.release.set)
        _wait_for_state(client, "done")


def test_failed_then_successful_start_clears_error(snapshot: Snapshot) -> None:
    outcomes: list[Snapshot | Exception] = [
        FetchError(RepoStatus.ERROR, "boom"),
        snapshot,
    ]

    async def flaky() -> Snapshot:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with TestClient(
        create_app(flaky, Settings(port=8000)), base_url=BASE_URL
    ) as client:
        headers = {"Origin": BASE_URL}
        client.post("/refresh/start", headers=headers)
        assert _wait_for_state(client, "error")["message"] == "boom"
        client.post("/refresh/start", headers=headers)
        status = _wait_for_state(client, "done")
        assert status["message"] == ""


def test_progress_element_has_accessible_name(client: TestClient) -> None:
    body = client.get("/").text
    assert re.search(r'<progress[^>]*aria-labelledby="refresh-text"', body)


async def test_start_refresh_keeps_counters_of_an_inflight_refresh(
    snapshot: Snapshot,
) -> None:
    progress = Progress()
    gate = Gate(snapshot)
    cache = SnapshotCache(gate, progress)
    inflight = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    progress.reset(5)
    progress.advance()
    cache.start_refresh()
    assert (progress.done, progress.total) == (1, 5)
    gate.release.set()
    await inflight
    await cache.aclose()


async def test_aclose_cancels_running_refresh(snapshot: Snapshot) -> None:
    cache = SnapshotCache(Gate(snapshot))
    cache.start_refresh()
    await asyncio.sleep(0)
    task = cache._inflight
    assert task is not None
    await cache.aclose()
    assert task.cancelled()


def test_lifespan_closes_cache_on_shutdown(snapshot: Snapshot) -> None:
    app = create_app(Stub(snapshot), Settings(port=8000))
    closed: list[bool] = []
    original = app.state.cache.aclose

    async def spy() -> None:
        closed.append(True)
        await original()

    app.state.cache.aclose = spy
    with TestClient(app, base_url=BASE_URL):
        assert closed == []
    assert closed == [True]


async def test_concurrent_waiters_share_one_failed_fetch() -> None:
    gate = asyncio.Event()
    calls = 0

    async def failing() -> Snapshot:
        nonlocal calls
        calls += 1
        await gate.wait()
        raise FetchError(RepoStatus.ERROR, "boom")

    cache = SnapshotCache(failing)
    first = asyncio.create_task(cache.refresh())
    second = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(first, second, return_exceptions=True)
    assert calls == 1
    assert all(isinstance(r, FetchError) for r in results)


async def test_cancelled_waiter_does_not_cancel_shared_fetch(
    snapshot: Snapshot,
) -> None:
    gate = asyncio.Event()
    calls = 0

    async def slow() -> Snapshot:
        nonlocal calls
        calls += 1
        await gate.wait()
        return snapshot

    cache = SnapshotCache(slow)
    first = asyncio.create_task(cache.refresh())
    second = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    first.cancel()
    await asyncio.sleep(0)
    gate.set()
    assert await second == snapshot
    assert calls == 1
    assert await cache.get() == snapshot


async def test_aclose_cancels_the_shared_fetch() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow() -> Snapshot:
        started.set()
        never: asyncio.Future[Snapshot] = asyncio.get_running_loop().create_future()
        try:
            return await never
        finally:
            cancelled.set()

    cache = SnapshotCache(slow)
    cache.start_refresh()
    await started.wait()
    await cache.aclose()
    assert cancelled.is_set()


def test_fetched_time_is_shown_in_utc() -> None:
    plus_two = timezone(timedelta(hours=2))
    snap = Snapshot((), datetime(2026, 12, 1, 12, 30, tzinfo=plus_two))
    client, _ = build_client(snap)
    assert "fetched 2026-12-01 10:30 UTC" in client.get("/").text


def _request(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    return Request(scope)


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://127.0.0.1"},
        {"Origin": "http://localhost"},
        {"Referer": "http://127.0.0.1/page"},
        {"Referer": "http://localhost:80/page"},
    ],
)
def test_portless_origin_allowed_on_port_80(headers: dict[str, str]) -> None:
    assert is_same_origin(_request(headers), Settings(port=80)) is True


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://127.0.0.1:8000"},
        {"Origin": "http://evil.com"},
        {"Referer": "http://127.0.0.1:8080/page"},
    ],
)
def test_other_ports_rejected_on_port_80(headers: dict[str, str]) -> None:
    assert is_same_origin(_request(headers), Settings(port=80)) is False


def test_portless_origin_rejected_on_other_ports() -> None:
    settings = Settings(port=8000)
    assert is_same_origin(_request({"Origin": "http://127.0.0.1"}), settings) is False


# --- status follows every fetch, not only background ones ----------------


def test_legacy_refresh_updates_status_to_done(snapshot: Snapshot) -> None:
    client, _ = build_client(snapshot)
    client.post("/refresh", headers={"Origin": BASE_URL}, follow_redirects=False)
    assert client.get("/refresh/status").json()["state"] == "done"


def test_legacy_refresh_failure_updates_status_to_error() -> None:
    client, _ = build_client(FetchError(RepoStatus.ERROR, "GitHub request timed out"))
    client.post("/refresh", headers={"Origin": BASE_URL})
    status = client.get("/refresh/status").json()
    assert status["state"] == "error"
    assert status["message"] == "GitHub request timed out"


def test_first_page_load_updates_status_to_done(snapshot: Snapshot) -> None:
    client, _ = build_client(snapshot)
    client.get("/")
    assert client.get("/refresh/status").json()["state"] == "done"


async def test_direct_refresh_reports_running_and_resets_counters(
    snapshot: Snapshot,
) -> None:
    progress = Progress()
    progress.reset(40)
    progress.advance()
    gate = Gate(snapshot)
    cache = SnapshotCache(gate, progress)
    task = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    assert cache.state == "running"
    assert (progress.done, progress.total) == (0, 0)
    gate.release.set()
    await task
    assert cache.state == "done"


async def test_unexpected_fetch_crash_reports_generic_error() -> None:
    async def crash() -> Snapshot:
        raise ZeroDivisionError

    cache = SnapshotCache(crash)
    with pytest.raises(ZeroDivisionError):
        await cache.refresh()
    assert cache.state == "error"
    assert cache.message == GENERIC_ERROR


# --- cancel --------------------------------------------------------------


async def test_cancel_stops_running_fetch_and_keeps_old_snapshot(
    snapshot: Snapshot,
) -> None:
    outcomes = [snapshot, None]
    gate = asyncio.Event()

    async def fetcher() -> Snapshot:
        outcome = outcomes.pop(0)
        if outcome is None:
            await gate.wait()
        return snapshot

    now = [FETCHED_AT]
    cache = SnapshotCache(fetcher, clock=lambda: now[0])
    await cache.refresh()
    now[0] += timedelta(minutes=1)
    cache.start_refresh()
    await asyncio.sleep(0)
    assert cache.cancel() is True
    assert cache.state == "cancelled"
    assert await cache.get() == snapshot


async def test_cancel_when_nothing_running_is_a_noop(snapshot: Snapshot) -> None:
    cache = SnapshotCache(Stub(snapshot))
    assert cache.cancel() is False
    assert cache.state == "idle"
    await cache.refresh()
    assert cache.cancel() is False
    assert cache.state == "done"


async def test_waiters_get_refresh_cancelled_when_fetch_is_cancelled(
    snapshot: Snapshot,
) -> None:
    cache = SnapshotCache(Gate(snapshot))
    waiter = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    cache.cancel()
    with pytest.raises(RefreshCancelled):
        await waiter


async def test_cancelling_a_waiter_itself_still_raises_cancelled_error(
    snapshot: Snapshot,
) -> None:
    cache = SnapshotCache(Gate(snapshot))
    waiter = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert cache.state == "running"
    await cache.aclose()


async def test_refresh_works_again_after_a_cancel(snapshot: Snapshot) -> None:
    calls = 0
    gate = asyncio.Event()

    async def fetcher() -> Snapshot:
        nonlocal calls
        calls += 1
        if calls == 1:
            await gate.wait()
        return snapshot

    cache = SnapshotCache(fetcher)
    cache.start_refresh()
    await asyncio.sleep(0)
    cache.cancel()
    assert await cache.refresh() == snapshot
    assert (calls, cache.state) == (2, "done")


def test_cancel_endpoint_cancels_running_refresh(snapshot: Snapshot) -> None:
    gate = Gate(snapshot)
    with TestClient(create_app(gate, Settings(port=8000)), base_url=BASE_URL) as client:
        client.post("/refresh/start", headers={"Origin": BASE_URL})
        _wait_for_state(client, "running")
        response = client.post("/refresh/cancel", headers={"Origin": BASE_URL})
        assert response.status_code == 200
        assert response.json()["state"] == "cancelled"
        assert client.get("/refresh/status").json()["state"] == "cancelled"


def test_cancel_endpoint_when_idle_is_ok_and_changes_nothing(
    client: TestClient,
) -> None:
    response = client.post("/refresh/cancel", headers={"Origin": BASE_URL})
    assert response.status_code == 200
    assert response.json()["state"] == "idle"


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "http://evil.com"}, {"Origin": "null"}, {}],
)
def test_cancel_endpoint_csrf_rejected(
    snapshot: Snapshot, headers: dict[str, str]
) -> None:
    gate = Gate(snapshot)
    with TestClient(create_app(gate, Settings(port=8000)), base_url=BASE_URL) as client:
        client.post("/refresh/start", headers={"Origin": BASE_URL})
        _wait_for_state(client, "running")
        response = client.post("/refresh/cancel", headers=headers)
        assert response.status_code == 403
        assert client.get("/refresh/status").json()["state"] == "running"


def test_get_cancel_not_allowed(client: TestClient) -> None:
    assert client.get("/refresh/cancel").status_code == 405


async def _async_client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url=BASE_URL)


async def _cancel_while_blocked(method: str, path: str, snapshot: Snapshot):
    gate = Gate(snapshot)
    app = create_app(gate, Settings(port=8000))
    async with await _async_client(app) as client:
        pending = asyncio.create_task(
            client.request(method, path, headers={"Origin": BASE_URL})
        )
        for _ in range(100):
            if gate.calls:
                break
            await asyncio.sleep(0.01)
        cancel = await client.post("/refresh/cancel", headers={"Origin": BASE_URL})
        assert cancel.status_code == 200
        return await pending


async def test_blocked_first_load_shows_cancelled_page(snapshot: Snapshot) -> None:
    response = await _cancel_while_blocked("GET", "/", snapshot)
    assert response.status_code == 503
    assert "cancelled" in response.text.lower()


async def test_blocked_legacy_refresh_redirects_when_cancelled(
    snapshot: Snapshot,
) -> None:
    response = await _cancel_while_blocked("POST", "/refresh", snapshot)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


async def test_dying_fetch_does_not_overwrite_state_of_the_new_one(
    snapshot: Snapshot,
) -> None:
    gate = asyncio.Event()

    async def fetcher() -> Snapshot:
        await gate.wait()
        return snapshot

    cache = SnapshotCache(fetcher)
    cache.start_refresh()
    await asyncio.sleep(0)
    cache.cancel()
    cache.start_refresh()  # new fetch before the cancelled one has unwound
    for _ in range(3):
        await asyncio.sleep(0)
    assert cache.state == "running"
    gate.set()
    await cache.refresh()
    assert cache.state == "done"


async def test_waiter_cancelled_together_with_fetch_still_gets_cancelled_error(
    snapshot: Snapshot,
) -> None:
    cache = SnapshotCache(Gate(snapshot))
    waiter = asyncio.create_task(cache.refresh())
    await asyncio.sleep(0)
    cache.cancel()
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter


# --- first load: grace period, loading page, stored outcome -------------


async def test_get_within_returns_snapshot_when_fetch_is_fast(
    snapshot: Snapshot,
) -> None:
    cache = SnapshotCache(Stub(snapshot))
    assert await cache.get_within(1.0) == snapshot


async def test_get_within_returns_none_when_slow_and_fetch_keeps_running(
    snapshot: Snapshot,
) -> None:
    gate = Gate(snapshot)
    cache = SnapshotCache(gate)
    assert await cache.get_within(0.01) is None
    assert cache.state == "running"
    gate.release.set()
    assert await cache.get_within(1.0) == snapshot
    assert gate.calls == 1


async def test_get_within_raises_fast_failure() -> None:
    cache = SnapshotCache(Stub(FetchError(RepoStatus.ERROR, "boom")))
    with pytest.raises(FetchError):
        await cache.get_within(1.0)


async def test_background_failure_is_stored_and_taken_once() -> None:
    err = FetchError(RepoStatus.ERROR, "boom")
    cache = SnapshotCache(Stub(err))
    cache.start_refresh()
    for _ in range(5):
        await asyncio.sleep(0)
    assert cache.take_failure() is err
    assert cache.take_failure() is None


async def test_background_cancel_is_stored_as_failure(snapshot: Snapshot) -> None:
    cache = SnapshotCache(Gate(snapshot))
    cache.start_refresh()
    await asyncio.sleep(0)
    cache.cancel()
    for _ in range(3):
        await asyncio.sleep(0)
    assert isinstance(cache.take_failure(), RefreshCancelled)


async def test_failure_delivered_to_a_waiter_is_not_kept() -> None:
    cache = SnapshotCache(Stub(FetchError(RepoStatus.ERROR, "boom")))
    with pytest.raises(FetchError):
        await cache.refresh()
    assert cache.take_failure() is None


async def test_new_fetch_clears_stored_failure(snapshot: Snapshot) -> None:
    outcomes: list[Snapshot | Exception] = [
        FetchError(RepoStatus.ERROR, "boom"),
        snapshot,
    ]

    async def flaky() -> Snapshot:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    cache = SnapshotCache(flaky)
    cache.start_refresh()
    for _ in range(5):
        await asyncio.sleep(0)
    cache.start_refresh()
    assert cache.take_failure() is None


async def test_unexpected_crash_is_stored_as_generic_failure() -> None:
    async def crash() -> Snapshot:
        raise ZeroDivisionError

    cache = SnapshotCache(crash)
    cache.start_refresh()
    for _ in range(5):
        await asyncio.sleep(0)
    failure = cache.take_failure()
    assert isinstance(failure, FetchError)
    assert failure.message == GENERIC_ERROR


def _slow_app(outcome: Snapshot | Exception) -> tuple:
    gate = Gate(outcome)
    app = create_app(gate, Settings(port=8000, first_load_wait=0.01))
    return gate, app


async def test_slow_first_load_shows_loading_page_and_fetch_continues(
    snapshot: Snapshot,
) -> None:
    gate, app = _slow_app(snapshot)
    async with await _async_client(app) as client:
        first = await client.get("/")
        second = await client.get("/")
        assert first.status_code == 200
        assert 'data-resume="true"' in first.text
        assert "Fetching Dependabot alerts" in first.text
        assert '<meta http-equiv="refresh"' in first.text
        assert "/static/refresh.js" in first.text
        assert "Cancel" in first.text
        assert second.status_code == 200
        assert gate.calls == 1  # reloading the loading page does not restart it
        gate.release.set()
        done = await client.get("/")
        assert done.status_code == 200
        assert "Dependabot alerts" in done.text
        assert 'data-resume="true"' not in done.text


async def test_loading_page_has_no_inline_script_or_style(snapshot: Snapshot) -> None:
    _, app = _slow_app(snapshot)
    async with await _async_client(app) as client:
        response = await client.get("/")
    body = response.text
    assert "style=" not in body
    assert "<style" not in body
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", body)
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


async def test_failure_after_loading_page_is_shown_once_then_retried() -> None:
    err = FetchError(RepoStatus.ERROR, "GitHub request timed out")
    gate, app = _slow_app(err)
    async with await _async_client(app) as client:
        assert "Fetching" in (await client.get("/")).text
        gate.release.set()
        for _ in range(20):
            await asyncio.sleep(0.01)
            if (await client.get("/refresh/status")).json()["state"] == "error":
                break
        shown = await client.get("/")
        assert shown.status_code == 502
        assert "GitHub request timed out" in shown.text
        gate.release.clear()
        retry = await client.get("/")
        assert "Fetching" in retry.text  # a new attempt, not the stale error
        assert gate.calls == 2


async def test_cancel_after_loading_page_shows_cancelled_page_once(
    snapshot: Snapshot,
) -> None:
    gate, app = _slow_app(snapshot)
    async with await _async_client(app) as client:
        await client.get("/")
        await client.post("/refresh/cancel", headers={"Origin": BASE_URL})
        shown = await client.get("/")
        assert shown.status_code == 503
        assert "cancelled" in shown.text.lower()
        assert "Fetching" in (await client.get("/")).text
        assert gate.calls == 2


async def test_loading_page_not_shown_once_a_snapshot_exists(
    snapshot: Snapshot,
) -> None:
    gate, app = _slow_app(snapshot)
    gate.release.set()
    async with await _async_client(app) as client:
        await client.get("/")
        gate.release.clear()
        again = await client.get("/")
        assert again.status_code == 200
        assert 'data-resume="true"' not in again.text
        assert gate.calls == 1


def _page(*alerts: Alert, repo: str = "me/app") -> str:
    client, _ = build_client(make_snapshot(RepoResult(repo, RepoStatus.OK, alerts)))
    return client.get("/").text


def _failed(title: str = "Could not update") -> Alert:
    return make_alert(fix_status=FixStatus.FAILED, fix_failure=FixFailure(title=title))


def test_failed_fix_shows_symbol_and_title() -> None:
    body = _page(_failed())
    assert "⚠" in body
    assert "Dependabot fix failed: Could not update" in body


def test_ok_fix_shows_no_marker() -> None:
    body = _page(make_alert(fix_status=FixStatus.OK))
    assert "⚠" not in body
    assert "Fix status unavailable" not in body


def test_unknown_fix_shows_question_mark_and_notice() -> None:
    body = _page(make_alert(fix_status=FixStatus.UNKNOWN))
    assert 'title="Fix status unavailable"' in body
    assert "Fix status unavailable for 1 repo<" in body


def test_hostile_fix_title_is_escaped() -> None:
    body = _page(_failed('"><script>alert(1)</script>'))
    assert "<script>alert(1)" not in body
    assert "&#34;&gt;&lt;script&gt;" in body


def test_tag_shown_only_for_transitive() -> None:
    """The splitter already marks dev dependencies."""
    both = _page(make_alert(scope="development", relationship="transitive"))
    assert ">dev</span>" not in both
    assert '<span class="tag">transitive</span>' in both
    plain = _page(make_alert(scope="runtime", relationship="direct"))
    assert 'class="tag"' not in plain


def test_no_fix_label_when_unpatched() -> None:
    assert "no fix" in _page(make_alert(patched_version=None))
    assert "no fix" not in _page(make_alert(patched_version="1.2.3"))


def test_epss_cell_shows_value() -> None:
    assert "<td>0.25%</td>" in _page(make_alert(epss=0.25))


def test_epss_missing_renders_dash() -> None:
    body = _page(make_alert(epss=None))
    assert "%" not in body.split("<tbody>")[1].split("</tbody>")[0]


@pytest.mark.parametrize("group", ["alerts", "package"])
@pytest.mark.parametrize(("cvss", "text"), [(7.5, "7.5"), (10.0, "10.0"), (None, "—")])
def test_cvss_column_sits_next_to_severity(
    group: str, cvss: float | None, text: str
) -> None:
    alert = make_alert(cvss=cvss)
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (alert,)))
    )
    # The last table: in the package view, the one listing a package's alerts.
    table = client.get(f"/?group={group}").text.split('<table class="table')[-1]
    headers = [
        re.sub(r"<[^>]+>", "", cell)
        for cell in re.findall(r"<th .*?</th>", table, flags=re.S)
    ]
    assert headers[:3] == ["Severity", "CVSS", "Repository"]
    cells = re.findall(r"<td.*?</td>", table, flags=re.S)
    assert "badge sev-" in cells[0]
    assert cells[1] == f"<td>{text}</td>"


@pytest.mark.parametrize("group", ["alerts", "package"])
def test_repository_cell_links_to_the_repository(group: str) -> None:
    client, _ = build_client(snapshot_with(make_alert(repo="me/app")))
    table = client.get(f"/?group={group}").text.split('<table class="table')[-1]
    cell = re.findall(r"<td.*?</td>", table, flags=re.S)[2]
    assert '<a href="https://github.com/me/app" target="_blank"' in cell
    assert ">me/app</a>" in cell


def test_repository_lists_link_to_the_repository() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/off", RepoStatus.ALERTS_DISABLED),
            RepoResult("me/bad", RepoStatus.FORBIDDEN),
        )
    )
    body = client.get("/").text
    for repo in ("me/off", "me/bad"):
        items = re.findall(rf"<li>[^\n]*{repo}[^\n]*</li>", body)
        assert items
        link = f'<li><a href="https://github.com/{repo}" target="_blank"'
        assert all(item.startswith(link) for item in items)


def test_malformed_repository_name_is_plain_text() -> None:
    client, _ = build_client(snapshot_with(make_alert(repo="me/a/b")))
    body = client.get("/").text
    assert "<td>me/a/b</td>" in body
    assert 'href="https://github.com/me/a/b"' not in body


@pytest.mark.parametrize("group", ["alerts", "package"])
def test_severity_header_and_cells_are_centered(group: str) -> None:
    client, _ = build_client(snapshot_with(make_alert()))
    body = client.get(f"/?group={group}").text
    badges = body.count('<span class="badge sev-')
    assert badges
    assert body.count('<td class="severity"><span class="badge sev-') == badges
    headers = re.findall(r"<th [^>]*>(?:<a [^>]*>)?Severity<", body)
    assert headers
    assert all('class="severity"' in header for header in headers)


def test_sort_epss_orders_rows_highest_first_none_last() -> None:
    alerts = (
        make_alert(number=1, package="pkg-low", epss=0.1),
        make_alert(number=2, package="pkg-none", epss=None),
        make_alert(number=3, package="pkg-high", epss=2.0),
    )
    client, _ = build_client(make_snapshot(RepoResult("me/app", RepoStatus.OK, alerts)))
    body = client.get("/?sort=epss").text
    order = [body.index(name) for name in ("pkg-high", "pkg-low", "pkg-none")]
    assert order == sorted(order)
    assert re.search(
        r'<th scope="col" aria-sort="descending"><a class="sort" href="/\?sort=epss',
        body,
    )


@pytest.mark.parametrize(("count", "text"), [(1, "1 repo<"), (2, "2 repos<")])
def test_fix_unknown_notice_counts_repos(count: int, text: str) -> None:
    results = tuple(
        RepoResult(f"me/r{i}", RepoStatus.OK, (make_alert(repo=f"me/r{i}"),))
        for i in range(count)
    )
    client, _ = build_client(make_snapshot(*results))
    assert f"Fix status unavailable for {text}" in client.get("/").text


def test_fix_unknown_notice_absent_when_all_known() -> None:
    assert "Fix status unavailable for" not in _page(
        make_alert(fix_status=FixStatus.OK)
    )


def test_new_columns_add_no_inline_style() -> None:
    body = _page(
        _failed(), make_alert(number=2, scope="development", epss=1.0, cvss=5.0)
    )
    assert "style=" not in body


def test_epss_zero_is_shown_not_treated_as_missing() -> None:
    assert "0.00%" in _page(make_alert(epss=0.0))


def _filter_form(body: str) -> str:
    match = re.search(r'<form [^>]*class="filters".*?</form>', body, flags=re.S)
    assert match
    return match.group(0)


def _hidden_inputs(form: str) -> dict[str, str]:
    pairs = re.findall(r'<input type="hidden" name="([a-z]+)" value="([^"]*)">', form)
    return {k: v for k, v in pairs if k in {"sort", "dir"}}


def test_filter_form_has_no_sort_or_direction_controls() -> None:
    form = _filter_form(_page(make_alert()))
    assert "Sort by" not in form
    assert "Direction" not in form
    assert '<select id="sort"' not in form
    assert '<select id="dir"' not in form
    assert _hidden_inputs(form) == {}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("sort=package&dir=asc", {"sort": "package", "dir": "asc"}),
        ("sort=age", {"sort": "age"}),
        ("dir=asc", {"dir": "asc"}),
        ("sort=epss", {"sort": "epss"}),
    ],
)
def test_filter_form_keeps_active_sort_in_hidden_inputs(
    query: str, expected: dict[str, str]
) -> None:
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (make_alert(),)))
    )
    form = _filter_form(client.get(f"/?{query}").text)
    assert _hidden_inputs(form) == expected


def test_applying_filters_keeps_sort_and_direction() -> None:
    alerts = (
        make_alert(number=1, package="bbb"),
        make_alert(number=2, package="aaa"),
    )
    client, _ = build_client(make_snapshot(RepoResult("me/app", RepoStatus.OK, alerts)))
    form = _filter_form(client.get("/?sort=package&dir=asc").text)
    # What the browser would submit: hidden inputs plus the chosen filter.
    submitted = {**_hidden_inputs(form), "repo": "me/app"}
    body = client.get("/", params=submitted).text
    assert body.index("aaa") < body.index("bbb")
    assert 'aria-sort="ascending"' in body


def test_every_sort_key_has_a_header_link() -> None:
    body = _page(make_alert())
    for key in ("severity", "repo", "package", "ecosystem", "age", "epss", "cvss"):
        assert f'class="sort" href="/?sort={key}' in body or (
            key == "severity" and 'class="sort" href="/?dir=asc"' in body
        )


def _dep_client() -> TestClient:
    alerts = (
        make_alert(number=1, package="pkg-dev", scope="development"),
        make_alert(number=2, package="pkg-trans", relationship="transitive"),
        make_alert(
            number=3,
            package="pkg-both",
            scope="development",
            relationship="transitive",
        ),
        make_alert(number=4, package="pkg-plain", scope="runtime"),
    )
    client, _ = build_client(make_snapshot(RepoResult("me/app", RepoStatus.OK, alerts)))
    return client


def _table_order(body: str, *names: str) -> list[str]:
    """The given texts in the order they appear in the first table."""
    table = body.split('<table class="table', 1)[1]
    return sorted(names, key=table.index)


_SPLITTER = "Development dependencies"


@pytest.mark.parametrize("group", ["alerts", "package"])
def test_dev_dependencies_are_listed_below_a_splitter(group: str) -> None:
    alerts = (
        make_alert(
            number=1, package="dev-a", scope="development", severity=Severity.CRITICAL
        ),
        make_alert(number=2, package="dev-b", scope="development"),
        make_alert(number=3, package="run-c", scope="runtime", severity=Severity.LOW),
        make_alert(number=4, package="odd-d", scope=None, severity=Severity.MEDIUM),
    )
    client, _ = build_client(make_snapshot(RepoResult("me/app", RepoStatus.OK, alerts)))
    body = client.get(f"/?group={group}").text
    expected = ["odd-d", "run-c", _SPLITTER, "dev-a", "dev-b"]
    assert _table_order(body, *sorted(expected)) == expected
    assert re.search(
        rf'<th scope="rowgroup" colspan="\d+">{_SPLITTER} \(2\)</th>', body
    )


@pytest.mark.parametrize("query", ["/", "/?group=package"])
def test_no_splitter_without_dev_dependencies(query: str) -> None:
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (make_alert(),)))
    )
    assert _SPLITTER not in client.get(query).text


@pytest.mark.parametrize("query", ["/", "/?group=package"])
def test_splitter_spans_every_column(query: str) -> None:
    alert = make_alert(scope="development")
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (alert,)))
    )
    table = client.get(query).text.split('<table class="table', 1)[1]
    columns = table.split("</thead>")[0].count('<th scope="col"')
    assert f'<th scope="rowgroup" colspan="{columns}">' in table


def test_package_used_outside_dev_stays_above_the_splitter() -> None:
    alerts = (
        make_alert(number=1, package="mixed", scope="development"),
        make_alert(number=2, package="mixed", scope="runtime"),
    )
    client, _ = build_client(make_snapshot(RepoResult("me/app", RepoStatus.OK, alerts)))
    assert _SPLITTER not in client.get("/?group=package").text


def _checkbox(body: str, name: str) -> str:
    for tag in re.findall(r"<input [^>]*>", body):
        if 'type="checkbox"' in tag and f'name="{name}"' in tag:
            return tag
    raise AssertionError(name)


def test_dependency_checkboxes_default_checked() -> None:
    body = _dep_client().get("/").text
    for name in ("dev", "transitive"):
        assert " checked" in _checkbox(body, name)
        assert f'<input type="hidden" name="{name}" value="0">' in body
    for pkg in ("pkg-dev", "pkg-trans", "pkg-both", "pkg-plain"):
        assert pkg in body


def test_unchecking_dev_hides_dev_rows() -> None:
    body = _dep_client().get("/?dev=0").text
    assert " checked" not in _checkbox(body, "dev")
    assert " checked" in _checkbox(body, "transitive")
    assert "pkg-dev" not in body
    assert "pkg-both" not in body
    assert "pkg-trans" in body
    assert "pkg-plain" in body


def test_unchecking_transitive_hides_transitive_rows() -> None:
    body = _dep_client().get("/?transitive=0").text
    assert " checked" not in _checkbox(body, "transitive")
    assert "pkg-trans" not in body
    assert "pkg-both" not in body
    assert "pkg-dev" in body
    assert "pkg-plain" in body


def test_form_submission_shape_checked_means_shown() -> None:
    # A browser sends the hidden 0 first, then the checkbox 1 when it is ticked.
    body = _dep_client().get("/?dev=0&dev=1&transitive=0&transitive=1").text
    for pkg in ("pkg-dev", "pkg-trans", "pkg-both", "pkg-plain"):
        assert pkg in body


@pytest.mark.parametrize(
    ("query", "alert"),
    [
        ("dev=0", make_alert(scope="development")),
        ("transitive=0", make_alert(relationship="transitive")),
    ],
)
def test_hiding_everything_shows_clear_filters(query: str, alert: Alert) -> None:
    client, _ = build_client(
        make_snapshot(RepoResult("me/app", RepoStatus.OK, (alert,)))
    )
    body = client.get(f"/?{query}").text
    assert "No alerts match these filters" in body
    assert 'href="/"' in body


def test_dependency_filters_survive_severity_chip_and_sort_links() -> None:
    body = _dep_client().get("/?dev=0&transitive=0").text
    assert re.search(r'class="chip" href="/\?[^"]*dev=0', body)
    assert re.search(r'class="sort" href="/\?[^"]*transitive=0', body)


async def test_unhandled_error_is_not_reraised_to_the_server(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Starlette re-raises after our handler answers, so uvicorn would log the
    # same traceback a second time. The app must answer 500 and stop there.
    app = create_app(Stub(RuntimeError("boom")), Settings(port=8000))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=True)
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        with caplog.at_level(logging.INFO):
            response = await client.get("/")
    assert response.status_code == 500
    assert "Something went wrong" in response.text


async def _tracebacks_for(app: FastAPI, caplog: pytest.LogCaptureFixture) -> list:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        with caplog.at_level(logging.DEBUG):
            response = await client.get("/")
    assert response.status_code == 500
    assert [r for r in caplog.records if "GET '/' -> 500" in r.getMessage()]
    return [r for r in caplog.records if r.exc_info]


async def test_fetch_crash_logs_exactly_one_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(Stub(RuntimeError("boom")), Settings(port=8000))
    records = await _tracebacks_for(app, caplog)
    assert [r.getMessage() for r in records] == ["Refresh crashed"]


async def test_route_crash_logs_exactly_one_traceback(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> dict:
        raise RuntimeError

    monkeypatch.setattr("dependaboard.app._index_context", broken)
    app = create_app(Stub(make_snapshot()), Settings(port=8000))
    records = await _tracebacks_for(app, caplog)
    assert [r.getMessage() for r in records] == ["Unhandled error"]


class _ServerBoom(Exception):
    pass


async def test_errors_not_logged_by_the_handler_still_propagate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(self, scope, receive, send):
        raise _ServerBoom

    monkeypatch.setattr(FastAPI, "__call__", boom)
    app = create_app(Stub(make_snapshot()), Settings(port=8000))
    nothing: Any = None
    with pytest.raises(_ServerBoom):
        await app({"type": "lifespan"}, nothing, nothing)
    # Once the handler has logged and answered, the same error is swallowed.
    await app({"type": "http", "dependaboard.logged": True}, nothing, nothing)


def _filter_client() -> TestClient:
    alerts = (
        make_alert(number=1, package="a", scope="development"),
        make_alert(number=2, package="b"),
        make_alert(number=3, package="c"),
    )
    client, _ = build_client(make_snapshot(RepoResult("me/app", RepoStatus.OK, alerts)))
    return client


@pytest.mark.parametrize("query", ["", "dev=0", "severity=high"])
def test_no_filtered_charts_note(query: str) -> None:
    body = _filter_client().get(f"/?{query}").text
    assert "Charts show the" not in body
    assert "match the filters" not in body


def test_fix_unknown_notice_survives_filters_matching_nothing() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/app", RepoStatus.OK, (make_alert(scope="development"),))
        )
    )
    body = client.get("/?dev=0").text
    assert "No alerts match these filters" in body
    assert "Fix status unavailable for 1 repo<" in body


def make_closed(**overrides: object) -> ClosedAlert:
    data: dict = {
        "repo": "me/app",
        "severity": Severity.LOW,
        "ecosystem": "pip",
        "created_at": datetime(2026, 10, 1, tzinfo=UTC),
        "closed_at": datetime(2026, 10, 20, tzinfo=UTC),
    }
    data.update(overrides)
    return ClosedAlert(**data)


def test_index_renders_trend_card() -> None:
    client = client_at(
        make_snapshot(
            RepoResult("me/app", RepoStatus.OK, (make_alert(),), "", (make_closed(),))
        )
    )
    body = client.get("/").text
    assert 'id="chart-trend"' in body
    assert 'id="trend-range"' in body
    for days in ("30", "90", "180", "365"):
        assert f'<option value="{days}"' in body
    assert re.search(r'<option value="90"[^>]*selected', body)
    trend = chart_json(body)["trend"]
    assert len(trend["labels"]) == 365
    assert trend["labels"][-1] == "2026-12-09"
    assert trend["series"]["high"][-1] == 1
    # Closed 10/01 to 10/20: counted on 10/19, gone on 10/20.
    assert series_on(trend, "low", "2026-10-19") == 1
    assert series_on(trend, "low", "2026-10-20") == 0


def series_on(trend: dict, severity: str, iso_day: str) -> int:
    return trend["series"][severity][trend["labels"].index(iso_day)]


def test_trend_respects_filters() -> None:
    client = client_at(
        make_snapshot(
            RepoResult("me/app", RepoStatus.OK, (make_alert(),), "", (make_closed(),)),
            RepoResult(
                "me/other",
                RepoStatus.OK,
                (make_alert(repo="me/other", severity=Severity.CRITICAL),),
            ),
        )
    )
    own = chart_json(client.get("/", params={"repo": "me/app"}).text)["trend"]
    assert series_on(own, "low", "2026-10-19") == 1
    trend = chart_json(client.get("/", params={"repo": "me/other"}).text)["trend"]
    assert trend["series"]["critical"][-1] == 1
    assert trend["series"]["high"][-1] == 0
    assert sum(trend["series"]["low"]) == 0


def test_trend_unavailable_note_shown_when_closed_fetch_failed() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/app", RepoStatus.OK, (make_alert(),), "", (), False),
            RepoResult("me/ok", RepoStatus.OK, (), "", ()),
        )
    )
    body = client.get("/").text
    assert "Closed-alert history is incomplete for 1 repo;" in body
    assert "the trend may undercount earlier days" in body


def test_trend_note_pluralizes() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/a", RepoStatus.OK, (), "", (), False),
            RepoResult("me/b", RepoStatus.OK, (), "", (), False),
        )
    )
    assert "history is incomplete for 2 repos;" in client.get("/").text


def test_trend_note_follows_repo_filter() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/a", RepoStatus.OK, (), "", (), False),
            RepoResult("me/b", RepoStatus.OK, (), "", (), False),
            RepoResult("me/c", RepoStatus.OK, (), "", ()),
        )
    )
    assert "incomplete for 1 repo;" in client.get("/", params={"repo": "me/a"}).text
    assert (
        "Closed-alert history is incomplete"
        not in client.get("/", params={"repo": "me/c"}).text
    )
    assert "incomplete for 2 repos;" in client.get("/").text


def test_no_trend_note_when_all_closed_fetches_ok(client: TestClient) -> None:
    assert "Closed-alert history is incomplete" not in client.get("/").text


FIXED_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def client_at(snapshot: Snapshot) -> TestClient:
    app = create_app(Stub(snapshot), Settings(port=8000), clock=lambda: FIXED_NOW)
    return TestClient(app, base_url=BASE_URL)


def limited_client(
    *limits: RateLimit, results: tuple[RepoResult, ...] = ()
) -> TestClient:
    base = results or (RepoResult("me/app", RepoStatus.OK, (make_alert(),)),)
    return client_at(Snapshot(base, FETCHED_AT, tuple(limits)))


def soon(minutes: int = 12) -> datetime:
    return FIXED_NOW + timedelta(minutes=minutes, seconds=30)


def test_banner_absent_without_rate_limits(client: TestClient) -> None:
    assert "rate-limit-banner" not in client.get("/").text


def test_banner_for_rest_limit() -> None:
    body = limited_client(RateLimit(RateLimitSource.REST, soon())).get("/").text
    assert "rate-limit-banner" in body
    assert 'role="alert"' not in body
    assert 'aria-label="GitHub rate limit"' in body
    assert "GitHub rate limit reached" in body
    assert "Repo alerts may be missing" in body
    assert '<time datetime="2026-12-09T12:12:30+00:00">12:12 UTC</time>' in body
    assert "in about 13 min" in body
    assert "Click Refresh after that" in body
    assert "Closed-alert history is incomplete" not in body
    assert "Fix status is incomplete" not in body


def test_banner_only_history_limit() -> None:
    body = limited_client(RateLimit(RateLimitSource.CLOSED)).get("/").text
    assert "Closed-alert history is incomplete" in body
    assert "Repo alerts may be missing" not in body
    assert "Fix status is incomplete" not in body


def test_banner_all_three_sources_in_order() -> None:
    body = (
        limited_client(
            RateLimit(RateLimitSource.REST, soon(5)),
            RateLimit(RateLimitSource.GRAPHQL),
            RateLimit(RateLimitSource.CLOSED, soon(2)),
        )
        .get("/")
        .text
    )
    repo = body.index("Repo alerts may be missing")
    fix = body.index("Fix status is incomplete")
    history = body.index("Closed-alert history is incomplete")
    assert repo < fix < history
    assert "in about 6 min" in body


def test_banner_without_reset_omits_time() -> None:
    body = limited_client(RateLimit(RateLimitSource.GRAPHQL)).get("/").text
    assert "Fix status is incomplete" in body
    assert "<time" not in body
    assert "Limit resets" not in body
    assert "Click Refresh in a few minutes" in body
    assert "after that" not in body


def test_banner_after_reset_passed_says_so() -> None:
    past = FIXED_NOW - timedelta(minutes=5)
    body = limited_client(RateLimit(RateLimitSource.REST, past)).get("/").text
    assert "The limit should have reset by now. Click Refresh." in body
    assert "<time" not in body
    assert "after that" not in body


def test_banner_keeps_problem_rows() -> None:
    limited = RepoResult(
        "me/slow", RepoStatus.RATE_LIMITED, (), "GitHub rate limit reached"
    )
    body = (
        limited_client(RateLimit(RateLimitSource.REST), results=(limited,))
        .get("/")
        .text
    )
    assert "rate-limit-banner" in body
    assert "me/slow</a>: rate limited" in body


def test_trend_card_sits_outside_the_auto_fit_chart_grid(client: TestClient) -> None:
    # A card spanning every column inside the auto-fit grid keeps empty tracks
    # alive, leaving blank space to the right of the four small charts.
    body = client.get("/").text
    grid = body.split('<div class="chart-grid">', 1)[1].split('class="chart-row"', 1)[0]
    assert grid.count("<figure") == 4
    assert "chart-trend" not in grid
    row = body.split('class="chart-row"', 1)[1]
    assert "chart-trend" in row.split("</figure>", 1)[0]


def test_index_filters_apply_without_button_unless_no_js(client: TestClient) -> None:
    body = client.get("/").text
    assert '<script src="/static/filters.js"' in body
    assert "<noscript><button" in body
    assert body.count("Apply</button>") == 1


def test_index_live_region_wraps_everything_filters_change(client: TestClient) -> None:
    body = client.get("/").text
    start = body.index('id="live"')
    live = body[start : body.index("</main>")]
    markers = (
        'class="filters"',
        'class="chips"',
        'id="chart-data"',
        "<table",
        'id="chart-severity"',
    )
    for marker in markers:
        assert marker in live, marker
    assert 'aria-label="View"' in live
    grouped = client.get("/?group=package").text
    assert 'class="group-alerts"' in grouped[grouped.index('id="live"') :]
    # Tiles and the header do not change with filters, so they stay outside.
    assert 'class="tiles"' not in live


def test_view_switch_keeps_the_chart_section_identical(client: TestClient) -> None:
    # filters.js leaves the drawn charts alone only when this part does not change.
    def charts(url: str) -> str:
        body = client.get(url).text
        start = body.index('<section id="charts"')
        return body[start : body.index("</script>", start)]

    assert 'id="chart-data"' in charts("/")
    assert charts("/") == charts("/?group=package")


def test_static_filters_js_served(client: TestClient) -> None:
    response = client.get("/static/filters.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]


# --- cache expiry and refresh limit --------------------------------------


def test_refresh_within_a_minute_is_refused(client: TestClient, stub: Stub) -> None:
    client.get("/")
    headers = {"Origin": BASE_URL}
    page = client.post("/refresh", headers=headers, follow_redirects=False)
    started = client.post("/refresh/start", headers=headers)
    for response in (page, started):
        assert response.status_code == 429
        assert 0 < int(response.headers["retry-after"]) <= 60
    assert "once a minute" in page.text
    assert started.json()["retry_after"] == int(started.headers["retry-after"])
    assert stub.calls == 1


async def test_expired_page_shows_old_data_and_follows_the_refresh(
    snapshot: Snapshot,
) -> None:
    gate, now = Gate(snapshot), [FETCHED_AT]
    gate.release.set()
    app = create_app(gate, Settings(port=8000), clock=lambda: now[0])
    async with await _async_client(app) as client:
        fresh = await client.get("/")
        assert "data-resume" not in fresh.text
        gate.release.clear()
        now[0] += timedelta(minutes=5)
        expired = await client.get("/")
        assert "requests" in expired.text
        region = re.search(r'<div id="refresh-status"[^>]*>', expired.text)
        assert region
        assert 'data-resume="true"' in region[0]
        assert "hidden" not in region[0]
        gate.release.set()
        await app.state.cache.refresh()
        assert "data-resume" not in (await client.get("/")).text
        assert gate.calls == 2


async def test_failed_background_refresh_is_reported_above_old_data(
    snapshot: Snapshot,
) -> None:
    stub, now = Stub(snapshot), [FETCHED_AT]
    app = create_app(stub, Settings(port=8000), clock=lambda: now[0])
    async with await _async_client(app) as client:
        assert "Last refresh failed" not in (await client.get("/")).text
        stub.outcome = FetchError(RepoStatus.ERROR, "timed <out>")
        now[0] += timedelta(minutes=5)
        await client.get("/")
        for _ in range(5):
            await asyncio.sleep(0)
        shown = await client.get("/")
    assert shown.status_code == 200
    assert "Last refresh failed: timed &lt;out&gt;" in shown.text
    assert "requests" in shown.text
    assert "data-resume" not in shown.text
    assert stub.calls == 2


def test_index_warns_about_alerts_off_and_missing_config() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/off", RepoStatus.ALERTS_DISABLED),
            RepoResult("me/noconf", RepoStatus.OK, has_config=False),
            RepoResult("me/conf", RepoStatus.OK, has_config=True),
        )
    )
    body = client.get("/").text
    assert "Dependabot alerts are off for" in body
    assert "No dependabot.yml" in body
    warning = body.split("No dependabot.yml", 1)[1].split("</section>", 1)[0]
    assert "me/noconf" in warning
    assert "me/conf" not in warning.replace("me/noconf", "")


def test_index_no_warnings_when_everything_configured() -> None:
    client, _ = build_client(
        make_snapshot(RepoResult("me/conf", RepoStatus.OK, has_config=True))
    )
    body = client.get("/").text
    assert "Dependabot alerts are off for" not in body
    assert "No dependabot.yml" not in body


def test_open_pr_shows_link_in_fix_column() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult(
                "me/app",
                RepoStatus.OK,
                (make_alert(pr_url="https://github.com/me/app/pull/9"),),
            )
        )
    )
    body = client.get("/").text
    assert 'class="fix-pr" href="https://github.com/me/app/pull/9"' in body


def test_no_pr_link_without_open_pr(client: TestClient) -> None:
    assert "fix-pr" not in client.get("/").text


def test_no_patched_version_shows_red_cross_in_fix_column() -> None:
    assert 'class="fix-none"' in _page(make_alert(patched_version=None))
    assert "fix-none" not in _page(make_alert(patched_version="1.2.3"))


def test_archived_repos_left_out_of_warnings() -> None:
    client, _ = build_client(
        make_snapshot(
            RepoResult("me/old-off", RepoStatus.ALERTS_DISABLED, archived=True),
            RepoResult("me/old-conf", RepoStatus.OK, has_config=False, archived=True),
        )
    )
    body = client.get("/").text
    assert "Dependabot alerts are off for" not in body
    assert "No dependabot.yml" not in body
    assert "1 off" in body


@pytest.mark.parametrize(
    ("checks", "label", "css"),
    [
        (PrChecks.READY, "Ready to merge", "checks-ready"),
        (PrChecks.FAILING, "Checks failing", "checks-bad"),
        (PrChecks.CONFLICT, "Merge conflicts", "checks-bad"),
        (PrChecks.PENDING, "Checks running", "checks-wait"),
        (PrChecks.BLOCKED, "Blocked", "checks-warn"),
    ],
)
def test_fix_column_shows_pr_state(checks, label, css) -> None:
    alert = make_alert(pr_url="https://github.com/me/app/pull/9", pr_checks=checks)
    body = _page(alert)
    assert ">Checks</th>" not in body
    # Icon and state share one cell.
    assert re.search(
        r'<td>\s*<span class="fix-icon">\s*<a class="fix-pr"(?:(?!</td>).)*'
        rf'<span class="{css}">{label}</span>',
        body,
        flags=re.S,
    )


def test_fix_column_has_no_pr_state_without_open_pr() -> None:
    body = _page(make_alert())
    assert 'class="checks-' not in body


def test_fix_column_says_missing_permission() -> None:
    alert = make_alert(
        pr_url="https://github.com/me/app/pull/9", pr_checks=PrChecks.NO_ACCESS
    )
    body = _page(alert)
    assert '<span class="checks-warn">Missing permission</span>' in body
    assert 'class="fix-pr"' in body


@pytest.mark.parametrize("group", ["alerts", "package"])
def test_alert_without_pr_offers_its_fix_command(group: str) -> None:
    alert = make_alert(
        package="lodash", manifest_path="package-lock.json", patched_version="4.17.21"
    )
    body = build_client(snapshot_with(alert))[0].get(f"/?group={group}").text
    assert body.count('class="copy-fix"') == 1
    assert 'data-copy="npm update &#34;lodash&#34;"' in body
    button = body.split('class="copy-fix"')[1].split("</button>")[0]
    # Outside the label, so it stays when copy.js changes the text.
    assert button.index("<svg") < button.index('class="copy-label"')
    assert 'aria-hidden="true"' in button.split("<svg")[1].split(">")[0]
    assert '<script src="/static/copy.js" defer></script>' in body


def test_copy_button_lines_up_with_and_without_an_icon() -> None:
    fixable = {"manifest_path": "package-lock.json", "patched_version": "4.17.21"}
    for status in (FixStatus.OK, FixStatus.FAILED, FixStatus.UNKNOWN):
        body = _page(make_alert(fix_status=status, **fixable))
        cell = body.split('class="copy-fix"')[0].rsplit("<td>", 1)[1]
        # The icon's slot has a fixed width and is there even when empty.
        assert cell.strip().startswith('<span class="fix-icon">'), status
        assert ("fix-" in cell.replace("fix-icon", "")) == (status != FixStatus.OK)


@pytest.mark.parametrize("group", ["alerts", "package"])
def test_alert_without_a_known_command_offers_its_version(group: str) -> None:
    alert = make_alert(
        ecosystem="npm",
        package="lodash",
        manifest_path="package.json",
        patched_version="4.17.21",
    )
    body = build_client(snapshot_with(alert))[0].get(f"/?group={group}").text
    assert body.count('class="copy-fix"') == 1
    assert 'data-copy="lodash@4.17.21"' in body
    assert '<span class="copy-label" aria-live="polite">Copy version</span>' in body


def test_requirements_file_offers_both_and_says_what_to_check() -> None:
    body = _page(
        make_alert(
            ecosystem="pip",
            package="jinja2",
            manifest_path="requirements.txt",
            patched_version="3.1.6",
        )
    )
    assert body.count('class="copy-fix"') == 2
    title = body.split('data-copy="uvx pur')[1].split('title="')[1].split('"')[0]
    assert "latest version" in title


@pytest.mark.parametrize("group", ["alerts", "package"])
def test_no_copy_button_without_a_fixed_version(group: str) -> None:
    alert = make_alert(manifest_path="package-lock.json", patched_version=None)
    body = build_client(snapshot_with(alert))[0].get(f"/?group={group}").text
    assert "copy-fix" not in body


def _action_client() -> TestClient:
    """One failed fix (high), one alert without a PR (low)."""
    alerts = (
        make_alert(package="failed-pkg", fix_status=FixStatus.FAILED),
        make_alert(
            number=2,
            package="todo-pkg",
            severity=Severity.LOW,
            fix_status=FixStatus.OK,
        ),
    )
    return build_client(snapshot_with(*alerts))[0]


def _action_chips(body: str) -> dict[str, str]:
    """Chip text to its opening tag, for the next action row only."""
    nav = re.search(
        r'<nav [^>]*aria-label="Filter by next action">(.*?)</nav>', body, re.S
    )
    assert nav
    return {text: tag for tag, text in re.findall(r"(<a [^>]*>)([^<]*)</a>", nav[1])}


def test_action_filter_shows_only_matching_alerts() -> None:
    body = _action_client().get("/?action=fix_failed").text
    assert "failed-pkg" in body
    assert "todo-pkg" not in body
    chips = _action_chips(body)
    assert [t for t, tag in chips.items() if "aria-current" in tag] == ["Fix failed 1"]


def test_action_chips_count_all_open_alerts_and_skip_empty_actions() -> None:
    body = _action_client().get("/?severity=low").text
    chips = _action_chips(body)
    assert list(chips) == ["Any action", "Fix failed 1", "No PR 1"]
    assert 'href="/?severity=low&amp;action=no_pr"' in chips["No PR 1"]
    assert "aria-current" in chips["Any action"]


def test_selected_action_keeps_its_chip_at_zero() -> None:
    body = _action_client().get("/?action=merge").text
    assert "aria-current" in _action_chips(body)["Ready to merge 0"]
    assert "No alerts match these filters." in body


def test_filter_form_carries_the_action() -> None:
    client = _action_client()
    hidden = '<input type="hidden" name="action" value="fix_failed">'
    assert hidden in client.get("/?action=fix_failed").text
    assert 'name="action"' not in client.get("/").text


def test_trend_ignores_the_action_filter_and_says_so() -> None:
    client = _action_client()
    note = "This chart ignores these filters: next action."
    plain, filtered = client.get("/").text, client.get("/?action=fix_failed").text
    assert note not in plain
    assert note in filtered
    assert chart_json(filtered)["trend"] == chart_json(plain)["trend"]
    assert chart_json(filtered)["severity"] != chart_json(plain)["severity"]


def test_package_view_replaces_the_sortable_list() -> None:
    client = _action_client()
    grouped, flat = client.get("/?group=package").text, client.get("/").text
    assert grouped.count('<details class="group-alerts">') == 2
    assert 'class="sort"' not in grouped
    assert "group-alerts" not in flat
    assert 'class="sort"' in flat


def test_package_view_row_sums_up_the_package() -> None:
    alerts = [
        make_alert(number=1, repo="me/a", fix_status=FixStatus.FAILED),
        make_alert(number=2, repo="me/b", fix_status=FixStatus.FAILED),
        make_alert(
            number=3,
            repo="me/b",
            patched_version="3.0",
            pr_url="https://github.com/me/b/pull/1",
            pr_checks=PrChecks.FAILING,
        ),
    ]
    body = build_client(snapshot_with(*alerts))[0].get("/?group=package").text
    cells = [
        " ".join(re.sub(r"<[^>]+>", " ", cell).split())
        for cell in re.findall(r"<td[^>]*>(.*?)</td>", body, re.DOTALL)[:6]
    ]
    assert cells == [
        "High",
        "requests pip",
        "3",
        "2",
        "2.32.0, 3.0",
        "1 PR needs work, 2 fixes failed",
    ]
    assert "Show 3 alerts" in body


def test_package_view_applies_filters() -> None:
    body = _action_client().get("/?group=package&severity=low").text
    assert "todo-pkg" in body
    assert "failed-pkg" not in body
    assert "Show 1 alert<" in body


def test_package_view_escapes_github_text() -> None:
    alert = make_alert(
        package="<img src=x>", patched_version="<b>1</b>", manifest_path="<i>m</i>"
    )
    body = build_client(snapshot_with(alert))[0].get("/?group=package").text
    for raw in ("<img src=x>", "<b>1</b>", "<i>m</i>"):
        assert raw not in body
    assert "&lt;img src=x&gt;" in body


def test_package_view_without_matches_clears_to_the_package_view() -> None:
    body = _action_client().get("/?group=package&action=merge").text
    assert "No alerts match these filters." in body
    assert '<a href="/?group=package">Clear filters</a>' in body


def test_grouping_alone_is_not_a_filter() -> None:
    body = build_client(snapshot_with())[0].get("/?group=package").text
    assert "No open alerts." in body


def test_filter_form_carries_the_grouping() -> None:
    client = _action_client()
    hidden = '<input type="hidden" name="group" value="package">'
    assert hidden in client.get("/?group=package").text
    assert 'name="group"' not in client.get("/").text


def test_view_switch_keeps_filters() -> None:
    body = _action_client().get("/?severity=low").text
    nav = re.search(r'<nav [^>]*aria-label="View">(.*?)</nav>', body, re.DOTALL)
    assert nav
    assert 'href="/?severity=low&amp;group=package"' in nav[1]
    assert re.search(r'<a [^>]*aria-current="true"[^>]*>Alerts</a>', nav[1])


def _expanded_rows(body: str) -> list[str]:
    details = re.search(r'<details class="group-alerts">(.*?)</details>', body, re.S)
    assert details
    return re.findall(r"<tr>(.*?)</tr>", details[1].split("<tbody>")[1], re.DOTALL)


def test_expanded_alerts_of_one_repo_can_be_told_apart() -> None:
    alerts = (
        make_alert(number=1, severity=Severity.LOW, summary="Slow <b>regex</b>"),
        make_alert(number=2, severity=Severity.CRITICAL, summary="Code execution"),
    )
    body = build_client(snapshot_with(*alerts))[0].get("/?group=package").text
    first, second = _expanded_rows(body)
    assert "sev-critical" in first
    assert "Code execution" in first
    assert "sev-low" in second
    assert "Slow &lt;b&gt;regex&lt;/b&gt;" in second


def test_expanded_alert_links_to_its_pull_request() -> None:
    url = "https://github.com/me/app/pull/7"
    alerts = (
        make_alert(number=1, pr_url=url, pr_checks=PrChecks.READY),
        make_alert(number=2, severity=Severity.LOW, fix_status=FixStatus.OK),
    )
    body = build_client(snapshot_with(*alerts))[0].get("/?group=package").text
    first, second = _expanded_rows(body)
    assert re.search(rf'<a href="{url}"[^>]*>Ready to merge</a>', first)
    assert "/pull/" not in second
    assert "No PR" in second


def test_same_package_in_two_ecosystems_has_distinct_expander_names() -> None:
    alerts = (make_alert(), make_alert(number=2, ecosystem="npm"))
    body = build_client(snapshot_with(*alerts))[0].get("/?group=package").text
    summaries = re.findall(r"<summary>(Show.*?)</summary>", body)
    names = {re.sub(r"<[^>]+>", "", text) for text in summaries}
    assert names == {
        "Show 1 alert for requests (pip)",
        "Show 1 alert for requests (npm)",
    }


def test_alerts_table_marks_an_unreadable_pull_request() -> None:
    text = "Token cannot read pull requests in this repo"
    denied = make_alert(fix_status=FixStatus.OK, pr_denied=True)
    body = build_client(snapshot_with(denied))[0].get("/").text
    assert f'<span class="fix-unknown" title="{text}">' in body
    readable = make_alert(fix_status=FixStatus.OK)
    assert text not in build_client(snapshot_with(readable))[0].get("/").text


def test_search_filters_the_list_and_charts_but_not_the_trend() -> None:
    client = _action_client()
    plain, found = client.get("/").text, client.get("/?q=TODO-pkg").text
    assert "todo-pkg" in found
    assert "failed-pkg" not in found
    assert sum(chart_json(found)["severity"]["counts"]) == 1
    assert chart_json(found)["trend"] == chart_json(plain)["trend"]
    assert "This chart ignores these filters: search." in found
    assert "This chart ignores" not in plain
    both = client.get("/?q=pkg&action=no_pr").text
    assert "This chart ignores these filters: search, next action." in both


def test_search_box_shows_the_search_escaped() -> None:
    body = _action_client().get("/", params={"q": '"><script>x'}).text
    assert 'value="&#34;&gt;&lt;script&gt;x"' in body
    assert "<script>x" not in body
    assert "No alerts match these filters." in body


def test_search_applies_in_the_package_view() -> None:
    body = _action_client().get("/?group=package&q=todo").text
    assert body.count('<details class="group-alerts">') == 1


def test_pages_link_a_favicon_that_is_served(client: TestClient) -> None:
    assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in (
        client.get("/").text
    )
    response = client.get("/static/favicon.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")


def _changed_client() -> tuple[TestClient, Snapshot]:
    """Two alerts seen; now one is gone and two are new."""
    stub = Stub(
        snapshot_with(make_alert(number=1), make_alert(number=2, package="kept-pkg"))
    )
    seen = SeenStore(None)
    first = TestClient(
        create_app(stub, Settings(port=8000), seen=seen), base_url=BASE_URL
    )
    assert "No changes since 2026-12-01 00:00 UTC" in first.get("/").text
    now = replace(
        snapshot_with(
            make_alert(number=2, package="kept-pkg"),
            make_alert(number=3, package="new-pkg"),
            make_alert(number=4, package="new-pkg", severity=Severity.LOW),
        ),
        fetched_at=FETCHED_AT + timedelta(days=1),
    )
    app = create_app(Stub(now), Settings(port=8000), seen=seen)
    return TestClient(app, base_url=BASE_URL), now


def _seen_action(body: str) -> str:
    match = re.search(r'<form method="post" action="(/seen[^"]*)"', body)
    assert match
    return match[1].replace("&amp;", "&")


SAME_ORIGIN = {"Origin": BASE_URL}


def test_page_counts_and_tags_what_changed() -> None:
    client, _ = _changed_client()
    body = client.get("/").text
    assert "2 new, 1 gone since 2026-12-01 00:00 UTC" in body
    assert body.count('<span class="tag tag-new">new</span>') == 2
    grouped = client.get("/?group=package").text
    assert grouped.count('<span class="tag tag-new">2 new</span>') == 1
    assert grouped.count('<span class="tag tag-new">new</span>') == 2


def test_new_filter_shows_only_new_alerts_and_keeps_other_filters() -> None:
    client, _ = _changed_client()
    body = client.get("/?new=1&severity=low").text
    assert sum(chart_json(body)["severity"]["counts"]) == 1
    assert "kept-pkg" not in client.get("/?new=1").text
    assert '<input type="hidden" name="new" value="1">' in body
    assert "This chart ignores these filters: new." in body
    chip = re.search(r'<a class="chip" href="([^"]*)"([^>]*)>New 2</a>', body)
    assert chip
    assert chip[1] == "/?severity=low"  # a second click turns it off
    assert "aria-current" in chip[2]


def test_mark_as_seen_clears_the_changes_and_returns_to_the_same_view() -> None:
    client, _ = _changed_client()
    action = _seen_action(client.get("/?severity=high&new=1&group=package").text)
    response = client.post(action, headers=SAME_ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/?severity=high&group=package#changes"
    body = client.get("/").text
    assert "No changes since 2026-12-02 00:00 UTC" in body
    assert "tag-new" not in body
    assert "Mark as seen" not in body


def test_mark_as_seen_ignores_data_the_user_has_not_looked_at() -> None:
    client, now = _changed_client()
    action = _seen_action(client.get("/").text)
    newer = replace(now, fetched_at=now.fetched_at + timedelta(minutes=9))
    cache = cast("FastAPI", client.app).state.cache
    cache._snapshot = newer
    client.post(action, headers=SAME_ORIGIN, follow_redirects=False)
    assert "2 new, 1 gone" in client.get("/").text


def test_mark_as_seen_needs_the_same_origin() -> None:
    client, _ = _changed_client()
    action = _seen_action(client.get("/").text)
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert client.post(action, headers=headers).status_code == 403
    assert "2 new, 1 gone" in client.get("/").text


def test_mark_as_seen_before_any_data_goes_to_the_page(client: TestClient) -> None:
    response = client.post("/seen", headers=SAME_ORIGIN, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def _sbom_client() -> tuple[TestClient, list[str]]:
    """me/app uses lodash without an alert; the SBOM of me/off did not load."""
    asked: list[str] = []

    async def fetch(repos: Sequence[str], on_result: Any) -> None:
        asked.extend(repos)
        now = datetime.now(UTC)
        on_result(RepoSbom("me/app", now, (Package("lodash", "4.17.20", "npm"),)))
        on_result(RepoSbom("me/off", now, None, "<no access>"))

    snapshot = make_snapshot(
        RepoResult("me/app", RepoStatus.OK, (make_alert(),)),
        RepoResult("me/late", RepoStatus.OK),
        RepoResult("me/off", RepoStatus.ALERTS_DISABLED),
    )
    app = create_app(Stub(snapshot), Settings(port=8000), sboms=SbomCache(fetch))
    return TestClient(app, base_url=BASE_URL), asked


def test_search_also_lists_packages_from_sboms() -> None:
    client, asked = _sbom_client()
    with client:
        assert "Packages in SBOMs" not in client.get("/").text
        body = client.get("/?q=lodash").text
        missing = client.get("/?q=left-pad").text
    assert asked == ["me/app", "me/late", "me/off"]  # also repos with alerts off
    assert "No alerts match these filters." in body
    assert '<a href="#used-in">Used in 1 repo</a>' in body
    section = body[body.index('id="used-in"') :]
    assert "4.17.20" in section
    assert "<td>none</td>" in section
    assert "The SBOM for 1 repo is still loading" in section
    assert "SBOM unavailable for 1 repo: the package may be used there" in section
    assert "me/off</a>: &lt;no access&gt;" in section
    assert "Not found in the 1 SBOM loaded." in missing


def test_page_works_without_sboms(client: TestClient) -> None:
    assert "SBOM" not in client.get("/?q=lodash").text
