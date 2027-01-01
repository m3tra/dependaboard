"""Filtering, sorting and refreshing the alerts, in a browser."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.e2e.conftest import Program
from tests.e2e.serve import GO, LATER, ONE_PULL

LOAD_MS = 20_000
# Past the limit of one refresh a minute, before the app fetches by itself (5).
AGE = timedelta(minutes=2)


def expect_open(page: Page, count: int) -> None:
    heading = page.get_by_role("heading", name=f"{count} open alerts")
    expect(heading).to_be_visible(timeout=LOAD_MS)


def expect_packages(page: Page, *names: str) -> None:
    cells = page.locator("#alerts tbody .c-pkg")
    expect(cells).to_have_text([re.compile(rf"\b{name}\b") for name in names])


def make_older(snapshot: Path) -> None:
    saved = json.loads(snapshot.read_text(encoding="utf-8"))
    saved["snapshot"]["fetched_at"] = (datetime.now(UTC) - AGE).isoformat()
    snapshot.write_text(json.dumps(saved), encoding="utf-8")


def test_filter_then_sort(
    start: Callable[..., Program], open_page: Callable[..., Page]
) -> None:
    page = open_page(start(signed_in=True))
    expect_open(page, 4)
    # By severity; packages used in development only have a table of their own.
    expect_packages(page, "requests", "lodash", "jinja2", "pytest")
    page.get_by_label("Ecosystem").select_option("pip")
    expect_packages(page, "requests", "jinja2", "pytest")
    page.get_by_role("link", name="Package", exact=True).first.click()
    expect_packages(page, "jinja2", "requests", "pytest")
    expect(page).to_have_url(re.compile(r"[?&]ecosystem=pip(&|$)"))
    expect(page).to_have_url(re.compile(r"[?&]sort=package(&|$)"))
    page.reload()
    expect_packages(page, "jinja2", "requests", "pytest")


def test_fix_available_box_and_one_pull_request(
    start: Callable[..., Program], open_page: Callable[..., Page]
) -> None:
    page = open_page(start(ONE_PULL, signed_in=True))
    expect_open(page, 5)
    expect_packages(page, "requests", "lodash", "jinja2", "pytest")
    lead, linked = (page.locator("#alerts tbody tr").nth(n) for n in (0, 1))
    expect(linked).to_contain_text("Same pull request")
    expect(linked.locator(".name")).to_be_visible()
    lefts = [row.locator(".name").bounding_box() for row in (lead, linked)]
    assert lefts[0]
    assert lefts[1]
    assert lefts[1]["x"] > lefts[0]["x"] + 10
    box = page.get_by_label("Fix available only")
    expect(box).to_be_checked()
    box.uncheck()
    expect_packages(page, "requests", "lodash", "flask", "jinja2", "pytest")
    expect(box).not_to_be_checked()
    page.reload()
    expect_packages(page, "requests", "lodash", "flask", "jinja2", "pytest")
    box.check()
    expect_packages(page, "requests", "lodash", "jinja2", "pytest")
    page.get_by_role("link", name="No fix yet 1").click()
    expect_packages(page, "flask")
    expect(box).to_be_disabled()


def test_refresh_shows_progress_and_the_new_alert(
    start: Callable[..., Program], open_page: Callable[..., Page], tmp_path: Path
) -> None:
    first = start(signed_in=True)
    page = open_page(first)
    expect_open(page, 4)
    page.wait_for_load_state()
    first.stop()
    make_older(first.home / ".cache" / "dependaboard" / "snapshot.json")

    page = open_page(start(LATER, signed_in=True))
    expect_open(page, 4)
    page.get_by_role("button", name="Refresh").click()
    expect(page.locator("#refresh-text")).to_have_text("Refreshing: 1 / 2 repos")
    (tmp_path / GO).touch()
    expect_open(page, 5)
    expect_packages(page, "requests", "urllib3", "lodash", "jinja2", "pytest")
