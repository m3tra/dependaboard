# Refresh Progress and Top Coverage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show live refresh progress (polling) and move the coverage numbers and bar to the top stats area.

**Architecture:** A mutable `Progress` object is fed by `fetch_snapshot` and read by a new `GET /refresh/status` JSON endpoint. `POST /refresh/start` runs the refresh as a background task. A static `refresh.js` polls and reloads. The coverage legend and bar move into the top stats section; the lists panel stays below.

**Tech Stack:** Python 3.12, FastAPI, asyncio, Jinja2, plain JS (no libs), pytest.

**Spec:** docs/superpowers/specs/2026-12-08-refresh-progress-design.md

## Global Constraints

- CSP is exactly the current policy plus `connect-src 'self'`; no inline script or style; no external origins.
- JS: no `eval(`, `innerHTML`, `new Function`, `document.write`, no `var`, no loose `==`; text only via `textContent`.
- Jinja autoescape on, no `|safe`. CSRF guard on every POST. Read-only: no GitHub write calls.
- ruff + ty clean (`uv run ruff check --fix && uv run ruff format`, never fix lint by hand); imports at file top.
- Branch coverage >= 80%; tests assert behaviour, no vacuous substring checks.
- Every CSS class used in templates has a rule in `static/style.css` (tests/test_style.py); new colour pairs meet AA (text 4.5:1, non-text 3:1).
- Run only affected test files while developing. Commits end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Existing zero-arg `Fetcher` type and test stubs stay valid.

## Review Focus

1. Two quick Refresh clicks or two tabs: exactly one GitHub fetch runs. Task 1.
2. Fetch fails mid-refresh: status becomes `error` with a generic/safe message, the page does not reload, the button re-enables. Tasks 1 and 3.
3. Status polled before any refresh ever started: `idle`, no crash. Task 1.
4. Zero repos: `total` 0 renders no divide-by-zero and the bar is not shown as NaN. Tasks 1 and 3.
5. JS off or `fetch` unavailable: the legacy blocking Refresh form still works. Task 3.

---

### Task 1: Progress tracking, status endpoints, CSP

**Files:**
- Modify: `src/dependaboard/github.py`, `src/dependaboard/app.py`, `src/dependaboard/cli.py`
- Test: `tests/test_github.py`, `tests/test_app.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `SnapshotCache`, `create_app`, `GitHubClient.fetch_snapshot`, `make_fetcher`, `FetchError`.
- Produces:
  - `github.Progress` (dataclass): `total: int = 0`, `done: int = 0`; `reset(total: int) -> None` (sets total, done=0); `advance() -> None` (done += 1).
  - `GitHubClient.fetch_snapshot(include_forks, include_archived, progress: Progress | None = None)`: calls `progress.reset(len(repos))` after listing and `progress.advance()` as each repo's fetch completes (even for non-ok results).
  - `make_fetcher(token, include_forks, include_archived, progress: Progress | None = None) -> Fetcher`.
  - `SnapshotCache(fetcher, progress: Progress | None = None)`: attributes `progress: Progress`, `state: str` in `{"idle","running","done","error"}`, `message: str`; `start_refresh() -> None` (no-op when a task is running; otherwise sets state `running` and launches a referenced background task that calls `refresh()` and sets `done`, or `error` + message: `FetchError.message` for FetchError, `GENERIC_ERROR` otherwise, logging the exception); `status() -> dict[str, object]` returning `{"state", "done", "total", "message"}`.
  - `create_app(fetcher, settings, progress: Progress | None = None)`.
  - `POST /refresh/start` (CSRF-checked like `/refresh`, 403 plain text on failure) returns 202 with `status()` JSON. `GET /refresh/status` returns 200 `status()` JSON.
  - `SECURITY_HEADERS["Content-Security-Policy"]` becomes `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`.

- [ ] **Step 1: Write failing tests**
  - test_github.py: `test_progress_counts` (reset(5) then advance twice: total 5, done 2; reset(3) clears done); `test_fetch_snapshot_reports_progress` (respx: 3 repos, one returns 403 disabled; after fetch, progress.total == 3 and done == 3); `test_fetch_snapshot_without_progress_still_works` (existing calls pass); `test_make_fetcher_forwards_progress`.
  - test_app.py (async-capable: use `TestClient` as a context manager so a background task keeps running on the app loop, or `httpx.AsyncClient` with `ASGITransport` if needed; the implementer picks and documents): `test_status_idle_before_any_refresh` (`{"state":"idle","done":0,"total":0,"message":""}`); `test_start_refresh_runs_and_reports_done` (stub fetcher; poll status until `done`, `calls == 1`; snapshot updated); `test_start_collapses_double_start` (gate fetcher with an `asyncio.Event`; two starts; release; `calls == 1`); `test_start_failure_sets_error_with_safe_message` (stub raises `FetchError(RepoStatus.ERROR, "boom")` -> state `error`, message `"boom"`; stub raises `RuntimeError("secret")` -> message equals `GENERIC_ERROR`, `"secret"` not in response, exception logged); `test_start_csrf` (parametrize rejected headers: `{"Origin":"http://evil.com"}`, `{}`, `{"Sec-Fetch-Site":"cross-site"}` -> 403, `stub.calls == 0`; allowed: `{"Origin": BASE_URL}`, `{"Origin":"null","Sec-Fetch-Site":"same-origin"}` -> 202); `test_status_reports_progress_values` (Progress passed to `create_app`, set via `reset(4)`/`advance()`, appears in JSON); `test_csp_includes_connect_src_self`; update any test comparing the exact CSP string.
  - test_cli.py: `test_main_wires_one_progress_into_fetcher_and_app` (patch `make_fetcher` and `create_app`; the same `Progress` instance reaches both).
- [ ] **Step 2: Run to verify fail** — `uv run pytest tests/test_github.py tests/test_app.py tests/test_cli.py -q`.
- [ ] **Step 3: Implement** the interfaces above. Keep the background task referenced on the cache (`self._task`) so it is not garbage-collected; log failures with `log.exception`; keep the lock-collapse logic in `refresh()` intact.
- [ ] **Step 4: Lint + run tests** — `uv run ruff check --fix && uv run ruff format`, the same pytest command, `uv run ty check`.
- [ ] **Step 5: Commit** — `feat(refresh): progress tracking, status endpoints and connect-src`.

---

### Task 2: Coverage strip at the top

**Files:**
- Modify: `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`
- Test: `tests/test_app.py`, `tests/test_style.py`

**Interfaces:**
- Consumes: context keys `coverage`, `bar`, `total_repos`.
- Produces: a `<section class="coverage-strip" aria-labelledby="coverage-strip-heading">` (heading `Dependabot coverage`, may be `visually-hidden`) placed after the tiles section and before the charts section, containing the legend (`.coverage-legend`) and the bar (`.coverage-bar` with `.seg` cells). The existing `<section class="panel coverage">` keeps only the On/Off `<details>` lists and loses legend and bar; its heading becomes `Coverage details`.

- [ ] **Step 1: Write failing tests** (adapt the existing coverage tests that read legend and bar from the old panel):
  - `test_coverage_strip_before_charts`: in the rendered body, index of the strip < index of `id="charts-heading"`, and index of the tiles section < index of the strip.
  - `test_strip_has_legend_and_bar_lists_panel_does_not`: legend "2 on", "3 off", "1 unknown" and exactly 20 `seg` cells inside the strip; the details panel contains neither legend nor `seg`; the two `<details>` stay collapsed.
  - `test_strip_empty_snapshot`: zero results -> 200, legend "0 on · 0 off · 0 unknown", no `seg` cells.
  - keep: tile counts, Enable links, hostile-name, no inline style, CSP.
  - test_style.py: add `.coverage-strip` to the styled-class list.
- [ ] **Step 2: Run to verify fail** — `uv run pytest tests/test_app.py tests/test_style.py -q`.
- [ ] **Step 3: Implement** the template move and the `.coverage-strip` rule (panel-like surface using existing tokens; tight spacing so tiles, strip and charts read as one stats area; works at 360px).
- [ ] **Step 4: Lint + run tests** (as Task 1).
- [ ] **Step 5: Commit** — `feat(ui): move coverage numbers and bar to the top stats area`.

---

### Task 3: Live progress UI, docs, live check

**Files:**
- Create: `src/dependaboard/static/refresh.js`, `docs/adr/0008-refresh-progress-polling.md`
- Modify: `src/dependaboard/templates/base.html` or `index.html` (script tag), `index.html` (status region), `static/style.css`, `docs/wiki/security-model.md`, `docs/wiki/architecture.md`, `docs/adr/README.md`, `docs/TODO.md`
- Test: `tests/test_charts.py` (or a new `tests/test_refresh_js.py`), `tests/test_app.py`, `tests/test_style.py`

**Interfaces:**
- Consumes: `POST /refresh/start`, `GET /refresh/status` JSON `{state, done, total, message}`.
- Produces:
  - Markup: the existing refresh form gets `id="refresh-form"`; a region `<div id="refresh-status" class="refresh-status" role="status" aria-live="polite" hidden>` containing `<progress id="refresh-progress" class="refresh-progress" max="1" value="0">` and `<span id="refresh-text" class="refresh-text"></span>`; `<script src="/static/refresh.js" defer></script>`.
  - `refresh.js` behaviour: guard `if (!window.fetch) return`; on `submit` of `#refresh-form`: `preventDefault`, disable the button, unhide the region, POST `/refresh/start`, poll `/refresh/status` every 500 ms; set `progress.max = Math.max(total, 1)` and `value = done`; text `"Refreshing: <done> / <total> repos"` (or `"Refreshing…"` while total is 0); on `done` call `location.reload()`; on `error` show the message, hide nothing else, re-enable the button, stop polling; after 5 consecutive failed polls or a non-OK start response (other than 202) show "Refresh failed, check the server" and re-enable. Text only via `textContent`.

- [ ] **Step 1: Write failing tests**
  - JS static: `test_refresh_js_has_no_dangerous_sinks` (same sinks list, no `var `, no loose `==`), `test_refresh_js_uses_textcontent_and_expected_endpoints` (contains `/refresh/start`, `/refresh/status`, `textContent`).
  - test_app.py: `test_page_has_refresh_status_region_and_script` (region has `hidden`, `role="status"`, one `<progress` element; `<script src="/static/refresh.js"` present; the legacy form still posts to `/refresh`); `test_static_refresh_js_served_with_security_headers` (GET `/static/refresh.js` -> 200, CSP header present); no `style=` anywhere.
  - test_style.py: add `.refresh-status`, `.refresh-progress`, `.refresh-text` to the styled-class list.
- [ ] **Step 2: Run to verify fail.**
- [ ] **Step 3: Implement** the markup, `refresh.js`, CSS (progress styled with tokens: track `--border`, fill `--accent`, via `progress` pseudo-elements; contrast >= 3:1 against `--panel`), and docs: ADR 0008 (polling over SSE, the `connect-src 'self'` change, progressive enhancement, first-load limitation), security-model CSP line, architecture endpoints, ADR index, TODO tidy.
- [ ] **Step 4: Lint, then run** `uv run pytest tests/test_app.py tests/test_style.py tests/test_charts.py -q` (plus the new JS test file if created); then the full gate once: `uv run pytest --cov` (>= 80%) and `uv run ty check`.
- [ ] **Step 5: Live check** — start `uv run dependaboard --no-browser --port 8765`; with Playwright, load `/`, confirm no console CSP errors on load, click Refresh, confirm the status region appears with counts, the page reloads and the "Alerts on" tile is unchanged; confirm the coverage strip is above the charts. Kill the server (`taskkill //IM dependaboard.exe //F`).
- [ ] **Step 6: Commit** — `feat(ui): live refresh progress via polling`.
