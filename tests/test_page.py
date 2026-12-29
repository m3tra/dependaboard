"""What the page shows, read from its HTML as a tree."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from dependaboard.app import Settings, create_app
from dependaboard.github import FetchError
from dependaboard.models import (
    Alert,
    RateLimit,
    RateLimitSource,
    RepoResult,
    RepoStatus,
    Snapshot,
)
from tests.page import Node, parse
from tests.test_app import (
    BASE_URL,
    FIXED_NOW,
    Gate,
    Stub,
    _async_client,
    client_at,
    make_alert,
    snapshot_with,
)

NOW = datetime(2026, 12, 28, 13, 32, tzinfo=UTC)
PLUS_ONE = timezone(timedelta(hours=1))


def page(*alerts: Alert, url: str = "/") -> Node:
    return parse(client_at(snapshot_with(*alerts)).get(url).text)


def _heading(html: str) -> str:
    root = parse(html)
    assert root.one(".brand").text() == "dependaboard"
    assert root.one(".brand").all("h1") == []
    return root.one("h1").text()


@pytest.mark.parametrize(
    ("outcome", "status", "heading"),
    [
        (snapshot_with(make_alert()), 200, "1 open alert"),
        (FetchError(RepoStatus.ERROR, "x"), 502, "Could not load alerts"),
        (ZeroDivisionError(), 500, "Could not load alerts"),
    ],
)
def test_every_page_has_one_heading(outcome, status, heading) -> None:
    app = create_app(Stub(outcome), Settings(port=8000))
    response = TestClient(app, base_url=BASE_URL).get("/")
    assert response.status_code == status
    assert _heading(response.text) == heading


def test_limited_refresh_page_has_one_heading() -> None:
    client = client_at(snapshot_with(make_alert()))
    client.post("/refresh", headers={"Origin": BASE_URL})
    response = client.post("/refresh", headers={"Origin": BASE_URL})
    assert response.status_code == 429
    assert _heading(response.text) == "Refreshed a moment ago"


async def test_loading_page_has_one_heading() -> None:
    gate = Gate(snapshot_with(make_alert()))
    app = create_app(gate, Settings(port=8000, first_load_wait=0))
    async with await _async_client(app) as client:
        shown = await client.get("/")
        gate.release.set()
        await app.state.cache.get()
    assert _heading(shown.text) == "Fetching Dependabot alerts…"


@pytest.mark.parametrize(
    ("alerts", "url"),
    [
        ((make_alert(),), "/"),
        ((make_alert(),), "/?group=package"),
        ((), "/"),
        ((make_alert(),), "/?severity=low"),
    ],
)
def test_first_link_skips_to_the_alerts(alerts, url) -> None:
    root = page(*alerts, url=url)
    first = root.all("a")[0]
    assert (first.text(), first.attrs["href"]) == ("Skip to alerts", "#alerts")
    assert root.one("#alerts").attrs["tabindex"] == "-1"


def test_times_are_local() -> None:
    fetched = NOW - timedelta(minutes=2)
    limit = RateLimit(RateLimitSource.REST, NOW + timedelta(minutes=12, seconds=30))
    result = RepoResult("me/app", RepoStatus.OK, (make_alert(),))
    stub, now = Stub(Snapshot((result,), fetched, (limit,))), [fetched]
    settings = Settings(port=8000, tz=PLUS_ONE)
    client = TestClient(
        create_app(stub, settings, clock=lambda: now[0]), base_url=BASE_URL
    )
    client.get("/")
    now[0], stub.outcome = NOW, FetchError(RepoStatus.ERROR, "timed out")
    client.post("/refresh", headers={"Origin": BASE_URL})
    root = parse(client.get("/").text)
    meta = root.one(".header-meta")
    assert meta.text().startswith("Updated 14:30 ")
    assert meta.one("time").attrs["datetime"] == "2026-12-28T13:30:00+00:00"
    shown = root.one("main").text()
    assert "Last refresh failed: timed out. Showing data from 14:30." in shown
    assert "Limit resets at 14:44 (in about 13 min)." in shown


def test_older_data_shows_its_date() -> None:
    assert FIXED_NOW.day != 1
    assert page().one(".header-meta").text().startswith("Updated 1 Dec, 00:00 ")
