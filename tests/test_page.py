"""What the page shows, read from its HTML as a tree."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dependaboard.app import Settings, create_app
from dependaboard.github import FetchError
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
from dependaboard.sbom_cache import SbomCache
from tests.page import Node, parse
from tests.test_app import (
    BASE_URL,
    FIXED_NOW,
    SAME_ORIGIN,
    Gate,
    Stub,
    _async_client,
    _changed_client,
    _sbom_client,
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
HOOKS = {"swap", "rate-limit-banner", "watch", "repos"}


@pytest.mark.parametrize("url", LINKED_VIEWS)
def test_every_class_on_the_page_is_styled(url: str) -> None:
    client, _ = _changed_client()
    root = parse(client.get(url).text)
    used = {name for node in root.everything() for name in node.classes}
    assert used - HOOKS - css_classes() == set()


READY = {"pr_url": "https://github.com/me/app/pull/9", "pr_checks": PrChecks.READY}
THREE = (
    make_alert(
        number=1, package="aa", ecosystem="npm", severity=Severity.CRITICAL, **READY
    ),
    make_alert(number=2, package="bb", fix_status=FixStatus.FAILED),
    make_alert(number=3, package="cc", severity=Severity.LOW, fix_status=FixStatus.OK),
)


def _tabs(url: str) -> dict[str, dict[str, str]]:
    return {a.text(): a.attrs for a in page(*THREE, url=url).one(".tabs").all("a")}


def test_tabs_count_what_the_other_filters_leave() -> None:
    tabs = _tabs("/")
    assert list(tabs) == ["All 3", "Ready to merge 1", "Update by hand 2"]
    assert [t for t, attrs in tabs.items() if "aria-current" in attrs] == ["All 3"]
    low = _tabs("/?severity=low")
    assert list(low) == ["All 1", "Ready to merge 0", "Update by hand 1"]
    assert low["Update by hand 1"]["href"] == "/?severity=low&action=by_hand"
    chosen = _tabs("/?action=no_fix")
    assert "aria-current" in chosen["No fix yet 0"]
    empty = page(*THREE, url="/?action=no_fix").one("#alerts").text()
    assert empty == "No alerts match these filters. Clear filters"


def test_old_action_link_opens_update_by_hand() -> None:
    root = page(*THREE, url="/?action=fix_failed")
    assert root.one("#step-by_hand").attrs["aria-current"] == "true"
    text = root.one("#alerts").text()
    assert "bb" in text
    assert "cc" in text
    assert "aa" not in text


def _options(root: Node, name: str) -> list[str]:
    return [option.text() for option in root.one(name).all("option")]


def test_filter_row_controls() -> None:
    root = page(*THREE)
    form = root.one("form.filters")
    labelled = {label.attrs["for"] for label in form.all("label")}
    inputs = [i for i in form.all("input") if i.attrs["type"] != "hidden"]
    controls = [*inputs, *form.all("select")]
    assert {c.attrs["id"] for c in controls} == labelled
    assert _options(root, "#repo") == ["All repositories", "app"]
    ecosystems = _options(root, "#ecosystem")
    assert ecosystems == ["All ecosystems", "npm (1)", "pip (2)"]
    low = page(*THREE, url="/?severity=low")
    assert _options(low, "#ecosystem")[1:] == ["npm (0)", "pip (1)"]


@pytest.mark.parametrize(("query", "checked"), [("", 0), ("0", 1), ("1", 0)])
@pytest.mark.parametrize(
    ("name", "label"), [("dev", "Runtime only"), ("transitive", "Direct only")]
)
def test_filter_boxes_send_only_the_zero_that_hides(name, label, query, checked):
    form = page(*THREE, url=f"/?{name}={query}").one("form.filters")
    (box,) = [i for i in form.all("input") if i.attrs["name"] == name]
    assert (box.attrs["type"], box.attrs["value"]) == ("checkbox", "0")
    assert ("checked" in box.attrs) is bool(checked)
    texts = {node.attrs["for"]: node.text() for node in form.all("label")}
    assert texts[box.attrs["id"]] == label


UNFIXED = make_alert(
    number=4, package="dd", severity=Severity.CRITICAL, patched_version=None
)


def _sent(root: Node) -> str:
    """What the browser sends for the "Fix available only" box: the last one wins."""
    fields = [
        i.attrs
        for i in root.one("form.filters").all("input")
        if i.attrs["name"] == "nofix" and "disabled" not in i.attrs
    ]
    sent = [f["value"] for f in fields if f["type"] == "hidden" or "checked" in f]
    return "&".join(f"nofix={value}" for value in sent)


def _names(root: Node) -> list[str]:
    return [row.one(".name").text() for row in _rows(root)]


def test_alerts_without_a_fix_are_hidden_at_first_but_counted() -> None:
    root = page(*THREE, UNFIXED)
    assert _names(root) == ["aa", "bb", "cc"]
    assert root.one("h1").text() == "4 open alerts"
    assert root.one("#result-count").text() == "3 of 4 alerts"
    assert root.one("#step-all").text() == "All 3"
    assert root.one("#step-no_fix").text() == "No fix yet 1"
    assert _severities(root)[0] == "1 critical"
    assert root.all("#clear") == []
    assert "ignores these filters: fix available." in root.one("#charts").text()


def test_fix_available_box_works_as_a_plain_form() -> None:
    box = page(*THREE, UNFIXED).one("#nofix")
    assert "checked" in box.attrs
    for url, sent in (("/", "nofix=1&nofix=0"), ("/?nofix=1", "nofix=1")):
        root = page(*THREE, UNFIXED, url=url)
        assert _sent(root) == sent
        again = page(*THREE, UNFIXED, url=f"/?{sent}")
        assert _names(again) == _names(root)
    assert _names(page(*THREE, UNFIXED, url="/?nofix=1")) == ["aa", "dd", "bb", "cc"]


@pytest.mark.parametrize(("query", "sent"), [("", ""), ("&nofix=1", "nofix=1")])
def test_no_fix_tab_shows_them_and_keeps_the_choice(query, sent) -> None:
    root = page(*THREE, UNFIXED, url=f"/?action=no_fix{query}")
    assert _names(root) == ["dd"]
    box = root.one("#nofix").attrs
    assert "disabled" in box
    assert "checked" not in box
    assert _sent(root) == sent


def test_empty_list_says_that_alerts_without_a_fix_are_hidden() -> None:
    root = page(UNFIXED)
    empty = root.one("#alerts")
    assert empty.text() == "1 alert without a fix is hidden. Show"
    assert empty.one("a").attrs["href"] == "/?nofix=1"
    both = page(UNFIXED, replace(UNFIXED, number=5), url="/?group=package&q=dd")
    assert both.one("#alerts").text() == (
        "No alerts match these filters. Clear filters"
        " 2 alerts without a fix are hidden. Show"
    )
    link = both.one("#show-unfixed").attrs["href"]
    assert link == "/?q=dd&group=package&nofix=1"
    assert page().one("#alerts").text() == "No open alerts."
    # Showing them would not fill another tab.
    other = page(UNFIXED, url="/?action=merge").one("#alerts").text()
    assert other == "No alerts match these filters. Clear filters"


def test_alerts_of_one_pull_request_stand_together() -> None:
    alerts = (
        make_alert(number=1, package="solo", severity=Severity.MEDIUM),
        make_alert(number=2, package="minor", severity=Severity.LOW, **READY),
        make_alert(number=3, package="major", **READY),
    )
    root = page(*alerts)
    rows = _rows(root)
    assert [row.one(".name").text() for row in rows] == ["major", "minor", "solo"]
    assert ["linked" in row.classes for row in rows] == [False, True, False]
    assert all("child" not in row.classes for row in rows)
    assert rows[0].one(".c-next").shown() == "Ready to merge Open pull request"
    assert rows[1].one(".c-next").text() == "Same pull request"
    # Rows are alerts, whatever they are grouped by.
    assert root.one("#result-count").text() == "3 alerts"
    assert root.one("#run-heading").text() == "3 runtime or unmarked alerts"
    low = page(*alerts, url="/?severity=low")
    assert low.one("#result-count").text() == "1 of 3 alerts"
    (alone,) = _rows(low)
    assert "linked" not in alone.classes
    assert alone.one(".c-next").all("a")


def test_development_alert_outside_its_own_table_says_so() -> None:
    dev = make_alert(number=2, severity=Severity.LOW, scope="development", **READY)
    _, row = _rows(page(make_alert(number=1, **READY), dev))
    assert [tag.text() for tag in row.all(".tag")] == ["Development"]
    (alone,) = _rows(page(dev))
    assert alone.all(".tag") == []


@pytest.mark.parametrize(
    ("url", "text"),
    [
        ("/", "3 alerts"),
        ("/?severity=low", "1 of 3 alerts"),
        ("/?group=package", "3 packages"),
        ("/?group=package&severity=low", "1 of 3 packages"),
        ("/?action=no_fix", "0 of 3 alerts"),
    ],
)
def test_result_count(url: str, text: str) -> None:
    assert page(*THREE, url=url).one("#result-count").text() == text


@pytest.mark.parametrize(
    ("url", "href"),
    [
        ("/", None),
        ("/?group=package&sort=age", None),
        ("/?dev=0", "/"),
        ("/?group=package&severity=low", "/?group=package"),
    ],
)
def test_clear_filters(url: str, href: str | None) -> None:
    links = page(*THREE, url=url).all("#clear")
    assert [a.attrs["href"] for a in links] == ([href] if href else [])


def _rows(root: Node) -> list[Node]:
    return [row for body in root.one("#alerts").all("tbody") for row in body.all("tr")]


def first_row(**changes: object) -> Node:
    """The only alert row of a page with this alert."""
    (row,) = _rows(page(make_alert(**changes), url="/?nofix=1"))
    return row


PR = {"pr_url": "https://github.com/me/app/pull/9"}
NPM = {
    "ecosystem": "npm",
    "package": "lodash",
    "manifest_path": "package-lock.json",
    "patched_version": "4.17.21",
}
UPDATE = 'npm update "lodash"'
NO_PR = {"fix_status": FixStatus.OK}
FAILED = {"fix_status": FixStatus.FAILED, "fix_failure": FixFailure("Too old")}
WHY = "Dependabot has not opened a pull request."
PUR_NOTE = (
    "Moves to the latest version, which can be a new major one, and does not update"
    " hashes. Needs uv."
)
NPM_NOTE = (
    "Changes nothing when another package requires an older version. Then that package"
    " needs an update first."
)
OR_BY_HAND = "Or set the version yourself: requests==2.32.0"


@pytest.mark.parametrize(
    ("changes", "closed", "opened"),
    [
        (PR | {"pr_checks": PrChecks.READY}, "Ready to merge Open pull request", ""),
        (
            PR | {"pr_checks": PrChecks.CONFLICT},
            "Merge conflicts Open pull request",
            "",
        ),
        (PR | {"pr_checks": None}, "PR waiting Open pull request", ""),
        (
            NPM | FAILED,
            f"Update by hand {UPDATE}",
            f"Dependabot could not update it: Too old {NPM_NOTE}",
        ),
        (NPM | NO_PR, f"Update by hand {UPDATE}", f"{WHY} {NPM_NOTE}"),
        (
            NPM | NO_PR | {"manifest_path": "package.json"},
            "Update by hand lodash@4.17.21",
            WHY,
        ),
        (
            NO_PR,
            'Update by hand uvx pur -r "requirements.txt" --only "requests"',
            f"{WHY} {PUR_NOTE} {OR_BY_HAND}",
        ),
        ({"patched_version": None}, "No fix yet", ""),
        (NPM, f"Unknown Fix status unavailable. {UPDATE}", NPM_NOTE),
        (
            NPM | NO_PR | {"pr_denied": True},
            f"Unknown The token cannot read pull requests here. {UPDATE}",
            NPM_NOTE,
        ),
    ],
)
def test_next_step_says_what_to_do(changes, closed, opened):
    cell = first_row(**changes).one(".c-next")
    assert cell.shown() == closed
    assert cell.text() == f"{closed} {opened}".strip()


@pytest.mark.parametrize(
    ("sent", "patched", "cell", "folded"),
    [
        ("4.0.3", "4.0.4", "4.0.3 Fixed in 4.0.4", "4.0.3 in app, fixed in 4.0.4"),
        (
            ">= 2.31,< 3",
            "2.32.4",
            "Allows >= 2.31, < 3 Fixed in 2.32.4",
            "Allows >= 2.31, < 3 in app, fixed in 2.32.4",
        ),
        ("", "2.0", "Unknown Fixed in 2.0", "Unknown version in app, fixed in 2.0"),
        ("1.0", None, "1.0", "1.0 in app"),
    ],
)
def test_installed_version_stands_above_the_fixed_one(sent, patched, cell, folded):
    row = first_row(installed=sent, patched_version=patched)
    assert row.one(".c-have").shown() == cell
    assert row.one(".c-pkg").one(".narrow").text() == folded


def _headers(url: str) -> list[Node]:
    return page(make_alert(), url=url).one("#alerts").all("th")


def test_columns() -> None:
    headers = _headers("/")
    assert [th.text() for th in headers] == [
        "Severity",
        "Package",
        "Repository",
        "Installed",
        "Next step",
        "Exploit odds",
        "Age",
    ]
    unsorted = [th.text() for th in headers if not th.all("a")]
    assert unsorted == ["Installed", "Next step"]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", {"Severity": "descending"}),
        ("sort=age&dir=asc", {"Age": "ascending"}),
        ("sort=cvss", {}),
    ],
)
def test_only_the_active_column_is_marked(query, expected) -> None:
    headers = _headers(f"/?{query}")
    marked = {th.text(): th.attrs for th in headers if "aria-sort" in th.attrs}
    assert {name: attrs["aria-sort"] for name, attrs in marked.items()} == expected


def test_old_sort_link_still_sorts() -> None:
    alerts = (
        make_alert(number=1, package="low", cvss=1.0),
        make_alert(number=2, package="top", cvss=9.0, severity=Severity.LOW),
    )
    rows = _rows(page(*alerts, url="/?sort=cvss"))
    assert [row.one(".name").text() for row in rows] == ["top", "low"]


def test_row_in_short_and_in_full() -> None:
    client, _ = _changed_client()
    new = make_alert(number=9, relationship="transitive", cvss=7.5, epss=1.94)
    now = snapshot_with(new)
    cast("FastAPI", client.app).state.cache._snapshot = now
    (row,) = _rows(parse(client.get("/").text))
    package = row.one(".c-pkg")
    assert package.shown() == "requests New Transitive Bad thing"
    opened = package.one("details").text()
    assert "requirements.txt, GHSA-xxxx-yyyy-zzzz" in opened
    assert "in app, alert 9" in package.one("summary").text()
    assert row.one(".c-sev").shown() == "High CVSS 7.5"
    assert row.one(".c-sev").one(".narrow").text() == "Odds 1.9%"
    assert row.one(".c-odds").text() == "1.9%"
    assert row.one(".c-age").text() == "38 d"


def test_row_prefers_the_cve_and_admits_a_missing_score() -> None:
    row = first_row(cve_id="CVE-2026-1", cvss=None, html_url=None)
    assert "requirements.txt, CVE-2026-1" in row.one("details").text()
    assert row.one(".c-sev").shown() == "High CVSS —"
    assert row.one("details").all("a") == []


def test_row_links_say_where_they_lead() -> None:
    row = first_row(**PR, relationship="direct")
    assert row.one(".c-pkg").shown() == "requests Bad thing"
    alert = row.one("details").one("a")
    assert alert.text() == "View alert on GitHub"
    assert alert.attrs["href"] == "https://github.com/me/app/security/dependabot/1"
    pull = row.one(".c-next").one("a")
    assert pull.attrs["href"] == PR["pr_url"]
    for link in (alert, pull):
        label = link.attrs["aria-label"]
        assert label.startswith(link.text())
        assert "requests in app" in label
    repo = row.one(".c-repo").one("a")
    assert (repo.text(), repo.attrs["href"]) == ("app", "https://github.com/me/app")


REQUESTS = (
    make_alert(
        number=1,
        repo="me/a",
        installed="2.30.0",
        cvss=9.1,
        epss=0.5,
        created_at=FIXED_NOW - timedelta(days=3),
        fix_status=FixStatus.FAILED,
    ),
    make_alert(
        number=2, repo="me/b", installed="2.31.0", epss=7.5, fix_status=FixStatus.FAILED
    ),
    make_alert(
        number=3,
        repo="me/b",
        severity=Severity.LOW,
        cvss=9.9,
        patched_version="3.0",
        pr_url="https://github.com/me/b/pull/1",
        pr_checks=PrChecks.FAILING,
    ),
)


def _package_rows(*alerts: Alert, query: str = "") -> list[Node]:
    return _rows(page(*alerts, url=f"/?group=package{query}"))


def test_package_row_sums_up_its_alerts() -> None:
    first, *children = _package_rows(*REQUESTS)
    assert [cell.shown() for cell in first.all("td")] == [
        "High CVSS 9.1",
        "requests 3 alerts",
        "2 repos",
        "2.30.0 2.31.0 Unknown Fixed in 2.32.0, 3.0",
        "2 to update by hand, 1 PR needs work",
        "7.5%",
        "38 d",
    ]
    folded = first.one(".c-pkg").one(".narrow").text()
    assert folded == "2.30.0, 2.31.0, Unknown in 2 repos, fixed in 2.32.0, 3.0"
    assert all("child" in row.classes for row in children)
    alone = _rows(page(*REQUESTS))
    assert [row.text() for row in children] == [row.text() for row in alone]


def test_package_shows_its_worst_severity_in_any_order() -> None:
    row = _package_rows(*REQUESTS, query="&sort=severity&dir=asc")[0]
    assert row.one(".c-sev").shown() == "High CVSS 9.1"


def test_package_without_any_known_version_says_so() -> None:
    row = _package_rows(REQUESTS[2], replace(REQUESTS[2], number=4))[0]
    folded = row.one(".c-pkg").one(".narrow").text()
    assert folded == "Unknown version in b, fixed in 3.0"


def test_package_with_one_alert_is_that_alert() -> None:
    (row,) = _package_rows(REQUESTS[0])
    assert row.text() == _rows(page(REQUESTS[0]))[0].text()
    assert "child" not in row.classes


def test_package_in_one_repository_names_it() -> None:
    row = _package_rows(*REQUESTS[1:])[0]
    link = row.one(".c-repo").one("a")
    assert (link.text(), link.attrs["href"]) == ("b", "https://github.com/me/b")


def test_package_tags() -> None:
    client, _ = _changed_client()
    rows = _rows(parse(client.get("/?group=package").text))
    fresh = [tag.text() for row in rows for tag in row.all(".tag-new")]
    assert fresh == ["2 new", "New", "New"]
    for second, tags in (("transitive", ["Transitive"]), ("direct", [])):
        alerts = [
            make_alert(number=n, relationship=kind)
            for n, kind in ((1, "transitive"), (2, second))
        ]
        row = _package_rows(*alerts)[0]
        assert [tag.text() for tag in row.all(".tag")] == tags


def test_package_view_can_be_sorted() -> None:
    old = make_alert(number=9, package="old", severity=Severity.LOW, repo="me/a")
    alerts = (replace(REQUESTS[0], number=8), REQUESTS[0], old)
    url = "/?group=package&sort=age"
    root = page(*alerts, url=url)
    names = [r.one(".name").text() for r in _rows(root) if "child" not in r.classes]
    assert names == ["old", "requests"]
    links = [a.attrs["href"] for a in root.one("thead").all("a")]
    assert links
    assert all("group=package" in href for href in links)


def test_package_command_is_shown_once_for_one_repository() -> None:
    def command(*repos: str) -> list[str]:
        alerts = [
            make_alert(number=n, repo=repo, **NPM, **NO_PR)
            for n, repo in enumerate(repos)
        ]
        cell = _package_rows(*alerts)[0].one(".c-next")
        return [button.attrs["data-copy"] for button in cell.all("button")]

    assert command("me/a", "me/a") == [UPDATE]
    assert command("me/a", "me/b") == []


def _sections(*alerts: Alert, url: str = "/") -> list[str]:
    boxes = page(*alerts, url=url).one("#alerts").all("section")
    titles = [box.one("h2").text() for box in boxes]
    assert [box.one("caption").text() for box in boxes] == titles
    return titles


def test_two_boxes() -> None:
    dev = [make_alert(number=n, scope="development") for n in (1, 2)]
    runtime = make_alert(number=3, scope="runtime", severity=Severity.LOW)
    unmarked = make_alert(number=4)
    dev_title = "2 development-only alerts"
    assert _sections(*dev, runtime) == ["1 runtime alert", dev_title]
    both = ["2 runtime or unmarked alerts", dev_title]
    assert _sections(*dev, runtime, unmarked) == both
    assert _sections(*dev) == [dev_title]


def test_opened_package_row_shows_the_limits_of_its_command() -> None:
    row = _package_rows(*(make_alert(number=n, **NO_PR) for n in (1, 2)))[0]
    cell = row.one(".c-next")
    assert PUR_NOTE not in cell.shown()
    assert cell.text().endswith(PUR_NOTE)
    apart = [make_alert(number=n, repo=f"me/{n}", **NO_PR) for n in (1, 2)]
    assert PUR_NOTE not in _package_rows(*apart)[0].text()


def test_package_headings_count_packages() -> None:
    mixed = [
        make_alert(number=n, scope=scope)
        for n, scope in enumerate(("development", "runtime"))
    ]
    other = make_alert(number=5, package="other", scope="runtime")
    tool = [make_alert(number=n, package="tool", scope="development") for n in (6, 7)]
    assert _sections(*mixed, other, *tool, url="/?group=package") == [
        "2 runtime packages",
        "1 development-only package",
    ]
    unmarked = make_alert(number=8, package="zz", severity=Severity.LOW)
    titles = _sections(other, unmarked, url="/?group=package")
    assert titles == ["2 runtime or unmarked packages"]


@pytest.mark.parametrize(
    ("manifest", "label"),
    [
        ("package-lock.json", 'Copy command: npm update "lodash"'),
        ("package.json", "Copy version: lodash@4.17.21"),
    ],
)
def test_copy_box(manifest: str, label: str) -> None:
    button = first_row(**(NPM | NO_PR | {"manifest_path": manifest})).one("button.copy")
    assert button.attrs["aria-label"] == label
    assert button.text() == button.attrs["data-copy"] == label.partition(": ")[2]


def test_likely_odds_stand_out() -> None:
    assert first_row(epss=5.0).one(".c-odds").all(".likely")
    assert not first_row(epss=4.9).all(".likely")


@pytest.mark.parametrize(
    "changes",
    [
        {"package": "<i>x"},
        {"installed": "<i>x"},
        {"patched_version": "<i>x"},
        {"manifest_path": "<i>x"},
        {"summary": "<i>x"},
        {"fix_status": FixStatus.FAILED, "fix_failure": FixFailure("<i>x")},
    ],
)
def test_text_from_github_is_escaped(changes: dict[str, object]) -> None:
    alerts = [make_alert(number=n, **changes) for n in (1, 2)]
    rows = _package_rows(*alerts)
    assert len(rows) == 3
    assert "<i>x" in rows[1].text()
    assert [node for row in rows for node in row.all("i")] == []


OFF = RepoStatus.ALERTS_DISABLED
OFF_WHY = "Dependabot alerts are off there, so this page cannot show their problems."
SETTINGS = "https://github.com/me/{}/settings/security_analysis"


def results_page(*results: RepoResult, url: str = "/") -> Node:
    return parse(client_at(Snapshot(results, NOW)).get(url).text)


def test_watch_card() -> None:
    root = results_page(
        RepoResult("me/dark", OFF),
        RepoResult("me/attic", OFF, archived=True),
        RepoResult("me/plain", RepoStatus.OK, has_config=False),
        RepoResult("me/secret", RepoStatus.FORBIDDEN, message="No access"),
        RepoResult("me/fine", RepoStatus.OK, has_config=True),
    )
    card = root.one(".card.watch")
    assert card.one("h2").text() == "1 of 4 repos is not watched"
    assert OFF_WHY in card.shown()
    assert (
        "1 watched repo has no dependabot.yml, so it gets no version updates."
        in card.shown()
    )
    off, no_config = card.all("details")
    assert off.text() == "1 repo with alerts off dark Turn on"
    assert off.all("a")[1].attrs["href"] == SETTINGS.format("dark")
    assert no_config.text() == "1 repo without dependabot.yml plain"
    assert "secret: forbidden (No access) Settings" in card.shown()
    links = {a.text(): a.attrs["href"] for a in card.all("a")}
    assert links["Settings"] == SETTINGS.format("secret")
    assert "attic" not in card.text()
    assert "panel-warn" in card.classes


def test_watch_card_with_several_of_each() -> None:
    card = results_page(
        *(RepoResult(f"me/off{n}", OFF) for n in (1, 2)),
        *(RepoResult(f"me/on{n}", RepoStatus.OK, has_config=False) for n in (1, 2)),
        RepoResult("me/busy", RepoStatus.RATE_LIMITED, message="Slow down"),
        RepoResult("me/broken", RepoStatus.ERROR, message="Boom"),
    ).one(".card.watch")
    assert card.one("h2").text() == "2 of 6 repos are not watched"
    assert (
        "2 watched repos have no dependabot.yml, so they get no version updates."
        in card.shown()
    )
    assert [d.one("summary").text() for d in card.all("details")] == [
        "2 repos with alerts off",
        "2 repos without dependabot.yml",
    ]
    assert "broken: error (Boom)" in card.shown()
    assert "busy: rate limited (Slow down)" in card.shown()
    assert "Settings" not in card.shown()


@pytest.mark.parametrize(
    ("results", "title"),
    [
        ((RepoResult("me/a", RepoStatus.OK),), "1 repo is watched"),
        ((), "No repos to watch"),
    ],
)
def test_watch_card_with_nothing_to_report_is_its_title(results, title) -> None:
    card = results_page(*results).one(".card.watch")
    assert card.text() == title
    assert "panel-warn" not in card.classes


def test_unread_repos_are_never_called_watched() -> None:
    card = results_page(
        RepoResult("me/a", RepoStatus.OK),
        RepoResult("me/b", RepoStatus.ERROR, message="Boom"),
    ).one(".card.watch")
    assert card.one("h2").text() == "1 repo could not be read"
    assert "panel-warn" in card.classes


def _many_repos() -> tuple[RepoResult, ...]:
    """r01 has the most alerts, r20 one; "quiet" has none."""
    return (
        *(
            RepoResult(
                f"me/r{n:02}",
                RepoStatus.OK,
                tuple(make_alert(repo=f"me/r{n:02}", number=i) for i in range(21 - n)),
            )
            for n in range(1, 21)
        ),
        RepoResult("me/quiet", RepoStatus.OK),
    )


def _bar_names(node: Node) -> list[str]:
    return [bar.shown() for bar in node.all(".repo-bar")]


def test_repo_card() -> None:
    card = results_page(*_many_repos()).one(".card.repos")
    assert card.one("h2").text() == "By repository"
    more, quiet = card.all("details")
    assert _bar_names(card)[:2] == ["r01 20", "r02 19"]
    assert len(_bar_names(card)) == 20
    assert _bar_names(more) == ["r16 5", "r17 4", "r18 3", "r19 2", "r20 1"]
    assert more.one("summary").text() == "5 more repos"
    assert "open" not in more.attrs
    assert "1 watched repo has no open alerts." in card.shown()
    assert quiet.text() == "1 repo without alerts quiet"
    first = card.all(".repo-bar")[0]
    assert first.text() == "r01 20 alerts"
    assert first.attrs["href"] == "/?repo=me%2Fr01"
    (part,) = first.all("rect")
    assert (part.classes, part.attrs["width"]) == (["fill-high"], "80")


def test_selected_repo_stays_in_sight() -> None:
    root = results_page(*_many_repos(), url="/?repo=me%2Fr20")
    more = root.one(".card.repos").all("details")[0]
    # Not in the folded list, which is closed and scrolls.
    assert _bar_names(more) == ["r16 5", "r17 4", "r18 3", "r19 2"]
    assert more.one("summary").text() == "4 more repos"
    (chosen,) = [b for b in root.all(".repo-bar") if "aria-current" in b.attrs]
    assert chosen.shown() == "r20 1"
    assert chosen.attrs["href"] == "/"
    assert len(root.all(".repo-bar")) == 20
    none = results_page(*_many_repos(), url="/?repo=me%2Fr20&severity=critical")
    (bar,) = none.all(".repo-bar")
    assert bar.shown() == "r20 0"
    assert bar.attrs["href"] == "/?severity=critical"


def test_repo_card_without_matches() -> None:
    card = page(make_alert(), url="/?severity=low").one(".card.repos")
    assert card.text() == "By repository No matching alerts."


def test_trend_card() -> None:
    root = page(make_alert(), make_alert(number=2, severity=Severity.LOW))
    live = root.one("#live")
    assert root.one("#charts") in live.children
    card = root.one("#charts")
    canvas = card.one("canvas")
    assert canvas.attrs["role"] == "img"
    label = "Open alerts over time: critical and high, and all"
    assert canvas.attrs["aria-label"] == label
    assert canvas.text() == "Today: 1 critical and high, 2 in all."
    ranges = [option.attrs["value"] for option in card.all("option")]
    notes = {note.attrs["data-days"]: note for note in card.all(".trend-note")}
    assert list(notes) == ranges == ["30", "90", "180", "365"]
    shown = [days for days, note in notes.items() if "hidden" not in note.attrs]
    assert shown == ["90"]
    assert notes["30"].text() == "2 today, the highest in these 30 days."
    assert [key.text() for key in card.all(".key")] == ["Critical and high", "All"]


def test_search_lists_where_a_package_is_installed() -> None:
    client, _ = _sbom_client()
    with client:
        assert parse(client.get("/").text).all("#used-in") == []
        root = parse(client.get("/?q=lodash").text)
        missing = parse(client.get("/?q=left-pad").text)
    (link,) = [a for a in root.all("a") if a.attrs["href"] == "#used-in"]
    box = root.one("#used-in")
    assert link.text() == box.one("h2").text() == "Installed in 1 repo"
    assert box.one("caption").text() == "Installed in 1 repo"
    headers = [th.text() for th in box.all("th")]
    assert headers == ["Package", "Repository", "Installed", "Open alerts"]
    assert [td.shown() for td in box.all("td")] == ["lodash", "app", "4.17.20", "None"]
    note = "Every match in the package lists (SBOMs) of your repos, with or without an"
    assert f"{note} alert. Only the repository and ecosystem filters apply here." in (
        box.text()
    )
    assert "The SBOM for 1 repo is still loading" in box.text()
    assert "SBOM unavailable for 1 repo: the package may be used there" in box.text()
    assert "off: <no access>" in box.one("details").text()
    title = "Not found in the 1 package list loaded"
    assert missing.one("#used-in").one("h2").text() == title
    assert missing.one("#used-in").all("table") == []


def test_search_before_any_package_list_has_loaded() -> None:
    async def fetch(_repos: Sequence[str], _on_result: object) -> None:
        return None

    app = create_app(
        Stub(snapshot_with(make_alert())),
        Settings(port=8000),
        sboms=SbomCache(fetch),
    )
    with TestClient(app, base_url=BASE_URL) as client:
        box = parse(client.get("/?q=lodash").text).one("#used-in")
    assert box.one("h2").text() == "No package lists loaded yet"


@pytest.mark.parametrize(
    ("path", "hint"),
    [("package-lock.json", ""), ("apps/web/package-lock.json", "Run in apps/web/ ")],
)
def test_folder_stands_before_the_command(path: str, hint: str) -> None:
    changes = NPM | NO_PR | {"manifest_path": path}
    assert first_row(**changes).one(".c-next").shown() == (
        f"Update by hand {hint}{UPDATE}"
    )
    label = first_row(**changes).one(".c-next").all("p")[0]
    assert label.text() == f"Update by hand {hint}".strip()
    both = [make_alert(number=n, **changes) for n in (1, 2)]
    group = _rows(page(*both, url="/?group=package"))[0]
    assert f"{hint}{UPDATE}" in group.one(".c-next").shown()
    assert ("Run in" in group.one(".c-next").shown()) is bool(hint)


@pytest.mark.parametrize("can_override", [True, False])
def test_opened_row_names_the_package_that_holds_the_fix_back(can_override) -> None:
    blocker = NpmBlocker("parser", "1.4.4", "4.2.0")
    held = NpmUpdate("4.2.0", (blocker,), can_override)
    cell = first_row(**NPM, **NO_PR, npm_update=held).one(".c-next")
    why = "parser 1.4.4 requires lodash 4.2.0, so a normal update changes nothing."
    assert why in cell.text()
    assert why not in cell.shown()
    assert ("npm pkg set" in cell.shown()) is can_override
