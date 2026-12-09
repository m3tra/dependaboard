# Open-Alerts Trend Chart Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a stacked-area "open alerts over time" chart (severity layers, range dropdown) built from a best-effort fetch of closed alerts.

**Architecture:** A second REST GET per repo (`state=fixed,dismissed,auto_dismissed`) yields `ClosedAlert`s, stored on `RepoResult`; a failure there never affects open data. A pure `view.trend_data` rebuilds a daily 365-day series per severity; `charts.js` draws it with Chart.js and a `<select>` slices the range client-side.

**Tech Stack:** Python 3.12, FastAPI/Jinja2, httpx + respx, vendored Chart.js 4, pytest, ruff, ty.

**Spec:** [docs/superpowers/specs/2026-12-09-open-alerts-trend-design.md](../specs/2026-12-09-open-alerts-trend-design.md)

## Global Constraints

- Read-only: REST GET only, through `GitHubClient._request`. No new GraphQL.
- Closed-alert fetch is best effort: any failure leaves the repo's open alerts and `RepoStatus.OK` untouched.
- Range dropdown values: 30, 90, 180, 365 days; default 90. Series is always 365 daily points.
- Layer order critical (bottom), high, medium, low, then unknown.
- Days are UTC; an alert is open on day D if `created_at <= end of D` and (not closed or `closed_at > end of D`).
- Strict CSP: no inline script/style, no `style=`, no `|safe`. `charts.js` keeps passing `tests/test_charts.py` guards (no `var`, no `==`/`!=`, no dangerous sinks).
- Quality bar: ruff (broad rules), ty, no `# type: ignore`, imports at file top.
- Tests are test-first, assert behavior, and mock GitHub with `respx` (every GraphQL-touching test needs a GraphQL route).
- Docs describe built behavior only. Update the wiki in the same commit as behavior. New ADR 0011.
- Existing filters (repo, severity, ecosystem, dev/transitive) apply to the trend chart. `chart-age` is unchanged.

## Review Focus

- Alert created and closed on the same day: never counted that day (test in Task 3).
- Closed call returns 403, 500, rate limit, or timeout: open alerts intact, `closed_ok=False` (Task 2).
- Closed payload with no close date, a garbage date, or a non-dict entry: skipped, no crash (Task 1).
- Alert created before the 365-day window and still open: window starts nonzero (Task 3).
- No alerts at all, or only open ones: all-zero series, chart still renders; trend JSON missing in the page: JS skips it (Tasks 3, 5).
- Repo with more closed alerts than `MAX_PAGES` allows: truncated with a warning, not a failure: `closed_ok` stays True (Task 2).

## File Structure

- `src/dependaboard/models.py`: `ClosedAlert`, `parse_closed_alert`, `RepoResult.closed/closed_ok`, `Snapshot.closed`.
- `src/dependaboard/github.py`: `fetch_closed_alerts`, wiring in `fetch_repo_alerts`.
- `src/dependaboard/view.py`: generic `filter_alerts`, `trend_data`, `chart_data(..., closed)`, `TREND_DAYS`.
- `src/dependaboard/app.py`, `templates/index.html`: context + card + unavailable note.
- `src/dependaboard/static/charts.js`, `static/style.css`: chart and select.
- `docs/adr/0011-closed-alert-history.md`, wiki pages, `docs/adr/README.md`.
- Tests: `tests/test_models.py`, `tests/test_github.py`, `tests/test_view.py`, `tests/test_app.py`, `tests/test_charts.py`.

---

### Task 1: ClosedAlert model and parser

**Files:**
- Modify: `src/dependaboard/models.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class ClosedAlert: repo: str; severity: Severity; ecosystem: str; created_at: datetime; closed_at: datetime; scope: str | None = None; relationship: str | None = None`
  - `parse_closed_alert(raw: object, repo: str) -> ClosedAlert | None`
  - `RepoResult.closed: tuple[ClosedAlert, ...] = ()`, `RepoResult.closed_ok: bool = True` (after `message`)
  - `Snapshot.closed -> list[ClosedAlert]` (closed alerts of repos with `RepoStatus.OK`)

- [ ] **Step 1: Write failing tests** in `tests/test_models.py`:
  - `test_parse_closed_alert_uses_fixed_at`: raw from `alert_json(state="fixed", fixed_at="2026-11-05T00:00:00Z")` parses with `closed_at == datetime(2026,11,5,tzinfo=UTC)`, `severity is Severity.HIGH`, `repo == "me/app"`.
  - `test_parse_closed_alert_falls_back_to_dismissed_then_auto_dismissed`: `dismissed_at` used when `fixed_at` is None; `auto_dismissed_at` when both are None.
  - `test_parse_closed_alert_skips_missing_or_bad_close_date`: no close fields, `fixed_at="garbage"`, `fixed_at=5` each return `None`.
  - `test_parse_closed_alert_skips_malformed_entries`: `None`, `[]`, `"x"`, missing `created_at`, `number` irrelevant (not required) all return `None` without raising.
  - `test_parse_closed_alert_allow_lists_scope_and_relationship`: `dependency.scope="evil"` gives `scope is None`; `"development"` is kept; `relationship="transitive"` is kept.
  - `test_snapshot_closed_only_from_ok_repos`: two `RepoResult`s, one `RepoStatus.OK` with a closed alert, one `RepoStatus.ERROR` with a closed alert; `Snapshot(...).closed` has only the first.
- [ ] **Step 2: Run** `uv run pytest tests/test_models.py -k closed` — expect FAIL (names undefined).
- [ ] **Step 3: Implement** in `models.py`. Reuse `_parse_created_at`, `_one_of`, `_dig`, `_SCOPES`, `_RELATIONSHIPS`, and the severity parsing from `parse_alert` (extract a small `_parse_severity(raw) -> Severity` helper and use it in both parsers). `closed_at` is the first of `fixed_at`, `dismissed_at`, `auto_dismissed_at` that parses. Log one warning like `parse_alert` when skipping.
- [ ] **Step 4: Run** `uv run pytest tests/test_models.py` — expect all PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: ClosedAlert model and tolerant parser"`.

### Task 2: Best-effort closed-alert fetch

**Files:**
- Modify: `src/dependaboard/github.py` (`fetch_repo_alerts`, new `fetch_closed_alerts`)
- Test: `tests/test_github.py`

**Interfaces:**
- Consumes: `ClosedAlert`, `parse_closed_alert`, `RepoResult.closed/closed_ok` (Task 1); `_get_paginated`.
- Produces: `async def fetch_closed_alerts(self, repo: Repo) -> tuple[ClosedAlert, ...]` on `GitHubClient`. Raises `FetchError` (caller handles). `fetch_repo_alerts` returns `RepoResult(..., closed=..., closed_ok=...)`.

- [ ] **Step 1: Write failing tests** in `tests/test_github.py` (respx; include the GraphQL route as the file's existing tests do):
  - `test_fetch_repo_alerts_includes_closed_alerts`: route `GET /repos/me/app/dependabot/alerts` matched with `params={"state": "fixed,dismissed,auto_dismissed"}` returns one fixed alert; the `state=open` route returns one open alert. Result has 1 alert, 1 closed, `closed_ok is True`.
  - `test_closed_failure_keeps_open_alerts`: for each of 403, 500, and `httpx.ConnectTimeout`, the closed route fails; result has `status is RepoStatus.OK`, the open alert present, `closed == ()`, `closed_ok is False`.
  - `test_closed_rate_limit_keeps_open_alerts`: closed route returns the rate-limit response used by the existing rate-limit tests; open alerts still returned, `closed_ok is False`.
  - `test_closed_entries_without_close_date_are_dropped`: closed route returns one valid and one entry lacking all close fields; `len(closed) == 1`, `closed_ok is True`.
  - `test_closed_truncated_at_max_pages_is_not_a_failure`: monkeypatch `github.MAX_PAGES` to 1; the closed route returns one alert plus a `Link: <...>; rel="next"` header; result has 1 closed alert and `closed_ok is True`.
  - `test_open_failure_still_fails_repo`: open route 403 gives the existing forbidden result and the closed route is not required to be called (existing test stays green).
- [ ] **Step 2: Run** `uv run pytest tests/test_github.py -k closed` — expect FAIL.
- [ ] **Step 3: Implement** `fetch_closed_alerts` (`_get_paginated` with `{"state": "fixed,dismissed,auto_dismissed"}`, parse each entry, drop `None`). In `fetch_repo_alerts`, after the open alerts parse, call it inside its own `try` that catches `FetchError` and `Exception` (log a warning for `FetchError`, `logger.exception` for others) and sets `closed=()`, `closed_ok=False`. The open path and its `except` blocks stay as they are.
- [ ] **Step 4: Fix existing tests.** Run `uv run pytest tests/test_github.py tests/test_app.py tests/test_cli.py`. Existing respx mocks without a `state` matcher now also answer the closed call. Where a test fails because of that, add an explicit closed route returning `[]` (or a `state`-specific open route). Do not weaken assertions.
- [ ] **Step 5: Run** the three files — all PASS.
- [ ] **Step 6: Commit** `git commit -am "feat: best-effort closed alert fetch"`.

### Task 3: Trend series in the view layer

**Files:**
- Modify: `src/dependaboard/view.py`
- Test: `tests/test_view.py`

**Interfaces:**
- Consumes: `Alert`, `ClosedAlert`, `ViewParams`.
- Produces:
  - `TREND_DAYS = 365`
  - `filter_alerts[A: _Filterable](alerts: Iterable[A], params: ViewParams) -> list[A]` where `_Filterable` is a `Protocol` with `repo`, `severity`, `ecosystem`, `scope`, `relationship` attributes (works for `Alert` and `ClosedAlert`; existing callers unchanged).
  - `trend_data(open_alerts: Sequence[Alert], closed: Sequence[ClosedAlert], now: datetime, days: int = TREND_DAYS) -> dict[str, object]` returning `{"labels": list[str], "series": {severity_value: list[int]}}`. Labels are ISO dates (`YYYY-MM-DD`), oldest first, ending on `now`'s UTC date. Series keys follow `_severity_values()` order.
  - `chart_data(alerts, now, closed=())` adds key `"trend"` = `trend_data(alerts, closed, now)`.

- [ ] **Step 1: Write failing tests** in `tests/test_view.py` (build alerts with the file's helper; add a `closed_alert(**kw)` helper):
  - `test_trend_counts_open_alerts_per_day_by_severity`: now = 2026-12-09; a high open alert created 2026-12-01 gives 0 on 11-30 and 1 from 12-01 through 12-09 in `series["high"]`; `labels[-1] == "2026-12-09"`, `len(labels) == 365`.
  - `test_trend_closed_alert_counts_until_close_day`: critical created 12-01, closed 12-05T10:00Z: counted on 12-01..12-04, not on 12-05 or later.
  - `test_trend_same_day_create_and_close_never_counted`.
  - `test_trend_alert_created_before_window_counts_from_first_day`: created a year+ ago, open: `series[...][0] == 1`.
  - `test_trend_empty_inputs_all_zero`: `series` has every severity key with 365 zeros.
  - `test_trend_series_order_critical_first`: `list(series) == ["critical","high","medium","low","unknown"]`.
  - `test_filter_alerts_applies_to_closed_alerts`: repo, severity, ecosystem and `show_dev=False` (scope `development`) filter `ClosedAlert`s the same way they filter `Alert`s.
  - `test_chart_data_includes_trend`: `chart_data(alerts, now, closed)["trend"]` equals `trend_data(...)`; calling `chart_data(alerts, now)` without `closed` still works.
- [ ] **Step 2: Run** `uv run pytest tests/test_view.py -k "trend or closed_alerts"` — expect FAIL.
- [ ] **Step 3: Implement.** Algorithm: for each alert build an inclusive day-index interval `[start, end)` against the window (`start = max(0, day(created_at) offset)`, `end = day(closed_at) offset` or `days` if open); skip if `end <= start`; then add +1/-1 to a per-severity difference array and prefix-sum it (O(alerts + days)). "Day offset" = number of UTC days from the window's first date, so created at 12-01 counts from the 12-01 index and closed at 12-05T10:00Z stops counting at the 12-05 index. Clamp to `[0, days]`.
- [ ] **Step 4: Run** `uv run pytest tests/test_view.py` — all PASS.
- [ ] **Step 5: Lint/types** `uv run ruff check --fix && uv run ruff format && uv run ty check`.
- [ ] **Step 6: Commit** `git commit -am "feat: trend series for open alerts over time"`.

### Task 4: App context and template card

**Files:**
- Modify: `src/dependaboard/app.py` (`_index_context`), `src/dependaboard/templates/index.html`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `Snapshot.closed`, `filter_alerts`, `chart_data(shown, now, closed)`.
- Produces: template context key `closed_unavailable: int` (count of `RepoStatus.OK` repos with `closed_ok is False`); DOM `<select id="trend-range">` with options `30`, `90` (selected), `180`, `365`, and `<canvas id="chart-trend">`.

- [ ] **Step 1: Write failing tests** in `tests/test_app.py`:
  - `test_index_renders_trend_card`: page contains `id="chart-trend"`, `id="trend-range"`, the four option values with `90` selected, and the JSON in `#chart-data` has a `trend` key with 365 labels.
  - `test_trend_respects_filters`: with `?repo=me/other` the embedded trend series only counts that repo's alerts.
  - `test_trend_unavailable_note_shown_when_closed_fetch_failed`: closed route fails for one repo; page shows "Closed-alert history unavailable for 1 repo"; open alerts still listed.
  - `test_no_trend_note_when_all_closed_fetches_ok`.
  - Existing CSP/no-inline guards in `test_app.py` still pass (the select has no inline handler or `style=`).
- [ ] **Step 2: Run** `uv run pytest tests/test_app.py -k trend` — expect FAIL.
- [ ] **Step 3: Implement.** In `_index_context`, `closed = filter_alerts(snapshot.closed, params)`, pass `chart_data(shown, now, closed)`, and compute `closed_unavailable`. Template: new `<figure class="chart-card chart-card-wide">` after the age card with a `<label for="trend-range">Range</label>` + `<select>` in the `figcaption`, the canvas with `role="img"` and an aria-label, and a visually-hidden text fallback listing today's open count per severity. The note renders as `<p class="chart-note">` when `closed_unavailable` is nonzero (pluralize "repo"/"repos").
- [ ] **Step 4: Run** `uv run pytest tests/test_app.py` — all PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: trend chart card and closed-history note"`.

### Task 5: Chart.js area chart and range select

**Files:**
- Modify: `src/dependaboard/static/charts.js`, `src/dependaboard/static/style.css`
- Test: `tests/test_charts.py`

**Interfaces:**
- Consumes: `data.trend` (`labels`, `series`), element ids `chart-trend`, `trend-range`.

- [ ] **Step 1: Write failing tests** in `tests/test_charts.py` (the file's `_code()` helper strips comments):
  - `test_charts_js_draws_trend_chart`: code references `chart-trend`, `trend-range`, `fill: true`, and a stacked y scale for the trend.
  - `test_charts_js_trend_is_skipped_without_data`: code guards `data.trend` being undefined/null before drawing (string check for the guard).
  - Existing guards (no `var`, no `==`, no sinks) still pass.
  - `tests/test_style.py` still passes (no inline style); add a `.trend-range` rule check only if that file already asserts per-class rules.
- [ ] **Step 2: Run** `uv run pytest tests/test_charts.py tests/test_style.py` — expect new tests FAIL.
- [ ] **Step 3: Implement** `trendChart(trend)` in `charts.js`: early return if `trend` is missing or the canvas/select is absent; datasets in `Object.keys(trend.series)` order with `fill: true`, `pointRadius: 0`, `borderWidth: 1`, `backgroundColor`/`borderColor` from `severityColor`; scales `x` (ticks `maxTicksLimit` ~8, `autoSkip`) and `y` with `stacked: true, beginAtZero: true, ticks.precision: 0`; tooltip `mode: "index", intersect: false`. A `slice(days)` helper takes the last N labels/points; on the select's `change` event parse the value with an allow-list (`30, 90, 180, 365`, else 90), replace `chart.data.labels` and each dataset's `data`, and call `chart.update()`. Initial range is the select's value. Call `trendChart(data.trend)` from `init`. CSS: `.chart-card-wide` spans the grid row; style the select with existing tokens.
- [ ] **Step 4: Run** `uv run pytest tests/test_charts.py tests/test_style.py tests/test_app.py` — PASS.
- [ ] **Step 5: Verify in the real app** (use the `run` skill): `uv run dependaboard --no-browser`, open the page with Playwright, confirm the area chart renders stacked in severity order, switching the select to 30 and 365 changes the x range, and there are no console errors. Report what was seen; if the token is unavailable, say so instead of claiming success.
- [ ] **Step 6: Commit** `git commit -am "feat: stacked area trend chart with range select"`.

### Task 6: Docs and full gate

**Files:**
- Create: `docs/adr/0011-closed-alert-history.md`
- Modify: `docs/adr/README.md`, wiki pages that mention charts or the fetch (find with `grep -rn "chart-age\|state=open\|By age" docs/wiki README.md`), `docs/TODO.md` if relevant, `CLAUDE.md` read-only bullet (add a short note that the closed fetch is a second best-effort GET).

- [ ] **Step 1: Write ADR 0011** (context: no history without closed alerts; decision: separate best-effort `state=fixed,dismissed,auto_dismissed` GET, 2× REST calls, trend only; consequences: reopened alerts show as never closed; repos beyond `MAX_PAGES` closed alerts truncate; closed failure only hides history, noted in UI). Add its line to the ADR index.
- [ ] **Step 2: Update wiki** pages found by the grep to describe the new chart, range select, closed fetch, `closed_ok`, and the known limits. Describe only built behavior.
- [ ] **Step 3: Full gate** `uv run ruff check --fix && uv run ruff format`, `uv run ty check`, `uv run pytest --cov` (must pass, coverage ≥ 80%), `zizmor .github --persona auditor` only if `.github` changed (it should not have).
- [ ] **Step 4: Commit** `git add -A && git commit -m "docs: ADR 0011 and wiki for open-alerts trend"`.
