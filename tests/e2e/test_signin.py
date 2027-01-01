"""Signing in with GitHub, in a browser."""

from collections.abc import Callable

from playwright.sync_api import BrowserContext, Page, expect

from tests.e2e.conftest import Program, watched_page
from tests.e2e.serve import ACCOUNT, USER_CODE

LOAD_MS = 20_000
SIGN_IN = "Sign in with GitHub"


def sign_in(page: Page) -> None:
    """From the start page to the alerts; the page moves on by itself."""
    page.get_by_role("button", name=SIGN_IN).click()
    expect(page.get_by_role("button", name=f"Copy code: {USER_CODE}")).to_be_visible()
    expect_alerts(page)


def expect_alerts(page: Page) -> None:
    heading = page.get_by_role("heading", name="4 open alerts")
    expect(heading).to_be_visible(timeout=LOAD_MS)
    expect(page.get_by_title(f"Signed in as {ACCOUNT}")).to_be_visible()


def test_watcher_reports_a_csp_violation(
    start: Callable[..., Program], new_context: Callable[..., BrowserContext]
) -> None:
    page, problems = watched_page(new_context(), start())
    assert problems == []
    page.evaluate(
        "document.body.insertAdjacentHTML('beforeend', '<p style=\"color: red\">x</p>')"
    )
    expect(page.locator("body > p")).to_be_attached()
    assert any("Content Security Policy" in problem for problem in problems)


def test_sign_in_see_the_alerts_sign_out(
    start: Callable[..., Program], open_page: Callable[..., Page]
) -> None:
    program = start()
    page = open_page(program)
    sign_in(page)
    saved = program.home / ".cache" / "dependaboard"
    assert (saved / "snapshot.json").exists()
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_text("You are signed out.")).to_be_visible()
    page.reload()
    expect(page.get_by_role("button", name=SIGN_IN)).to_be_visible()
    assert not (program.home / ".config" / "dependaboard" / "login.json").exists()
    assert list(saved.iterdir()) == []  # the alerts and everything else kept


def test_still_signed_in_after_a_restart(
    start: Callable[..., Program], open_page: Callable[..., Page]
) -> None:
    first = start()
    page = open_page(first)
    sign_in(page)
    page.wait_for_load_state()
    first.stop()
    page = open_page(start())
    expect_alerts(page)
    expect(page.get_by_role("button", name=SIGN_IN)).to_have_count(0)


def test_sign_in_without_javascript(
    start: Callable[..., Program], open_page: Callable[..., Page]
) -> None:
    sign_in(open_page(start(), java_script_enabled=False))
