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
    Severity,
    Snapshot,
)
from tests.page import Node, parse
from tests.test_app import (
    BASE_URL,
    FIXED_NOW,
    SAME_ORIGIN,
    Gate,
    Stub,
    _async_client,
    _changed_client,
    _seen_action,
    client_at,
    make_alert,
    snapshot_with,
)
from tests.test_style import css_classes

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


FOUR = (
    make_alert(number=1, severity=Severity.CRITICAL),
    make_alert(number=2),
    make_alert(number=3, scope="development"),
    make_alert(number=4, severity=Severity.LOW),
)
FOUR_COUNTS = ["1 critical", "2 high", "0 medium", "1 low"]


def _severities(root: Node) -> list[str]:
    return [a.text() for a in root.one(".severities").all("a")]


def test_severity_bar_shows_every_count() -> None:
    root = page(*FOUR)
    assert _severities(root) == FOUR_COUNTS
    links = root.one(".severities").all("a")
    shares = [[c for c in a.classes if c.startswith("share-")] for a in links]
    assert shares == [["share-10"], ["share-20"], [], ["share-10"]]
    fills = [[c for c in a.classes if c.startswith("fill-")] for a in links]
    assert fills == [["fill-critical"], ["fill-high"], [], ["fill-low"]]
    assert ["part-off" in a.classes for a in links] == [False, False, True, False]


def test_unknown_severity_shows_only_when_needed() -> None:
    odd = make_alert(number=5, severity=Severity.UNKNOWN)
    assert _severities(page(*FOUR, odd)) == [*FOUR_COUNTS, "1 unknown"]
    chosen = page(*FOUR, url="/?severity=unknown")
    assert _severities(chosen) == [*FOUR_COUNTS, "0 unknown"]


def test_numbers_follow_the_other_filters() -> None:
    hidden = page(*FOUR, url="/?dev=0")
    assert _severities(hidden) == ["1 critical", "1 high", "0 medium", "1 low"]
    chosen = page(*FOUR, url="/?severity=high")
    assert _severities(chosen) == FOUR_COUNTS
    for root in (hidden, chosen):
        assert root.one("h1").text() == "4 open alerts"
    client, _ = _changed_client()
    new = parse(client.get("/?new=1").text)
    assert _severities(new) == ["0 critical", "1 high", "0 medium", "1 low"]
    assert new.one("h1").text() == "3 open alerts"


def test_selected_severity_clears_itself() -> None:
    root = page(*FOUR, url="/?severity=high&dev=0")
    chosen = root.one("#sev-high")
    assert chosen.attrs["aria-current"] == "true"
    assert chosen.attrs["href"] == "/?dev=0"
    others = [a for a in root.one(".severities").all("a") if a is not chosen]
    assert all("part-off" in a.classes for a in others)
    assert all("aria-current" not in a.attrs for a in others)
    assert root.one("#sev-low").attrs["href"] == "/?severity=low&dev=0"


def test_changes_stand_beside_the_heading() -> None:
    client, _ = _changed_client()
    root = parse(client.get("/").text)
    line = root.one(".heading").one("#changes")
    assert line.text() == "2 new, 1 closed since 1 Dec Show new Mark as seen"
    assert root.one("#show-new").attrs["href"] == "/?new=1"
    only_new = parse(client.get("/?new=1").text).one("#show-new")
    assert (only_new.text(), only_new.attrs["href"]) == ("Show all", "/")
    client.post(_seen_action(client.get("/").text), headers=SAME_ORIGIN)
    after = parse(client.get("/").text)
    assert after.one("#changes").text() == "No changes since 2 Dec"


LINKED_VIEWS = ["/", "/?group=package", "/?severity=low&q=x"]


@pytest.mark.parametrize("url", LINKED_VIEWS)
def test_in_place_links_can_get_their_focus_back(url: str) -> None:
    client, _ = _changed_client()
    root = parse(client.get(url).text)
    links = [a for a in root.one("#live").all("a") if a.attrs["href"].startswith("/")]
    assert links
    for link in links:
        assert "swap" in link.classes, link.text()
        assert link.attrs.get("id"), link.text()
    ids = [node.attrs["id"] for node in root.everything() if "id" in node.attrs]
    assert len(ids) == len(set(ids))


# Read by scripts or tests, not by the stylesheet.
HOOKS = {"swap", "rate-limit-banner", "copy-label"}


@pytest.mark.parametrize("url", LINKED_VIEWS)
def test_every_class_on_the_page_is_styled(url: str) -> None:
    client, _ = _changed_client()
    root = parse(client.get(url).text)
    used = {name for node in root.everything() for name in node.classes}
    assert used - HOOKS - css_classes() == set()
