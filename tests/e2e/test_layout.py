"""Phone width and accessibility of the pages everyone sees."""

from collections.abc import Callable

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Program
from tests.e2e.serve import UNCONFIRMED

LOAD_MS = 20_000
PHONE = {"width": 360, "height": 740}
WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
HEADINGS = {
    "start": "Sign in to see your Dependabot alerts",
    "code": "Enter this code on GitHub",
    "alerts": "4 open alerts",
}
Show = Callable[..., Page]


@pytest.fixture(params=HEADINGS)
def show(
    request: pytest.FixtureRequest,
    start: Callable[..., Program],
    open_page: Callable[..., Page],
) -> Show:
    """Opens one of the pages; the options are those of a browser context."""
    name = request.param
    program = start(UNCONFIRMED, signed_in=name == "alerts")

    def run(**options: object) -> Page:
        page = open_page(program, **options)
        button = page.get_by_role("button", name="Sign in with GitHub")
        if name == "code" and button.is_visible():
            button.click()
        heading = page.get_by_role("heading", name=HEADINGS[name])
        expect(heading).to_be_visible(timeout=LOAD_MS)
        return page

    return run


def test_no_sideways_scroll_on_a_phone(show: Show) -> None:
    page = show(viewport=PHONE)
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= PHONE["width"]


def test_no_accessibility_problems(show: Show) -> None:
    for theme in ("light", "dark"):
        page = show(color_scheme=theme)
        found = Axe().run(page, options={"runOnly": WCAG})
        assert found.violations_count == 0, f"{theme}: {found.generate_report()}"
