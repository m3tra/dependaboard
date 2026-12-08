import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from dependaboard.app import ALLOWED_HOSTS, Settings, SnapshotCache, create_app
from dependaboard.github import FetchError
from dependaboard.models import Alert, RepoResult, RepoStatus, Severity, Snapshot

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


def test_refresh_refetches_and_redirects(client: TestClient, stub: Stub) -> None:
    client.get("/")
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
