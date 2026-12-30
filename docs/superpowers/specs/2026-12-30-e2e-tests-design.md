# Browser tests (e2e): design

Status: approved on 2026-12-30.

## Why

No test opens the app in a real browser. Sign-in, phone layout, contrast and the CSP were checked by hand, so a later change can break them unnoticed. The app is going public, and the maintainer will not repeat those checks before every release.

**Success:** a change that breaks one of the flows below in the browser makes CI fail and names the flow.

## Goals

- A small set of tests that run the real program and use it like a person does, in Chromium.
- No access to the real GitHub, the user's settings or their sign-in.
- `uv run pytest` stays as it is: same tests, no browser needed.

## Non-goals

- Splitting the other tests into `unit` and `integration`. They are all fast and offline, and one test file per module is easy to find.
- Every filter, message or error page. The existing tests cover those without a browser.
- Comparing screenshots. They differ between computers and fail for no reason.
- Firefox and Safari. Can be added later with one option.
- Testing GitHub itself, or the MCP server.

## Approaches

1. **The real program in its own process, with GitHub faked inside that process (chosen).** A small start script turns on `respx`, which the tests already use, then calls `cli.main`. This covers arguments, sign-in, stores, server and shutdown. Tried once in a throwaway script: the page went from start, to code, to "Choose the repositories to watch".
2. **A fake GitHub server and a setting for GitHub's address.** Closer to real network traffic, but the app would get a setting that can send a user's token to another address. Rejected for that risk.
3. **The app with a stub fetcher, as in `test_signin_page.py`, plus a browser.** Least work, but it skips `cli.main`, the real fetch and the real sign-in client, which is where the parts meet.

## Design

```text
tests/e2e/
  conftest.py       starts and stops the program, watches the browser
  serve.py          fakes GitHub, then calls cli.main
  test_*.py         the tests
```

**The made-up GitHub (`serve.py`).** Fixed answers for the sign-in, account, installations, repositories, open and closed alerts, GraphQL and SBOMs. Two repos and a handful of alerts, with made-up names. The first question for keys gets "not confirmed yet", the next one gets the keys, so no test has to steer it. Any request without a prepared answer fails inside the process; none can reach the network.

**Isolation.** Each test gets its own process, free port and empty home folder in `tmp_path` (`HOME`, `USERPROFILE`), and no `GITHUB_TOKEN`. The working folder is `tmp_path` too, so a `.env` in the project is never read. The process is stopped after the test, also when it fails, and its log is shown on failure.

**Checked in every test.** The browser may only talk to the app's own address. The test fails on any CSP violation, script error or failed request.

### The tests

| # | Test | What it proves |
|---|---|---|
| 1 | Sign in, see the alerts, sign out | The code shows, the page moves on by itself, the alerts and the account name appear; after signing out no alerts are left |
| 2 | Still signed in after a restart | A second process with the same home folder shows the alerts without a new code |
| 3 | Sign in with JavaScript off | The page works by reloading |
| 4 | Filter, then sort | The table shows the right rows in the right order, and the address keeps both choices |
| 5 | Refresh | Progress shows, then the page reloads with an alert that was not there before |
| 6 | Phone width (360 px) | No sideways scrolling on the start, code and alerts pages |
| 7 | Accessibility | axe finds no WCAG A or AA problem on those pages, in the light and the dark theme |

Test 5 has to get past the limit of one refresh a minute. It starts with a saved snapshot two minutes old, not with a changed limit: old enough for a refresh, too new (under five minutes) for the app to fetch by itself.

### Running them

```bash
uv run playwright install chromium   # once
uv run pytest tests/e2e
```

- A new dependency group `e2e` holds `pytest-playwright` and `axe-playwright-python`. Neither ships with the app. It is installed by default, like `dev`, because `ty` checks these tests too; only the browser is a separate download.
- `norecursedirs` in `pyproject.toml` keeps `tests/e2e` out of a plain `uv run pytest`. The separate run also keeps Playwright's event loop away from the `asyncio` tests.
- These tests do not count towards the 80% coverage gate.
- CI gets a separate job on Ubuntu with one Python version. On failure it keeps Playwright's trace for 7 days. Actions are pinned to commit SHAs and `zizmor` stays clean.
- Waiting is always for something on the page, never a fixed time. No automatic retries: a test that fails now and then gets fixed or removed.

## Done when

- All seven pass locally on Windows and in CI on Ubuntu.
- Each test was seen failing once, with the behavior it guards broken in a copy.
- `uv run pytest` collects the same tests as before.
- `docs/wiki/development.md`, `CLAUDE.md` and the quality checklist name the new command, and an ADR records approach 1.

## Left to the builder

How the tests are spread over files, the exact made-up data, and whether tests 6 and 7 share a page visit.
