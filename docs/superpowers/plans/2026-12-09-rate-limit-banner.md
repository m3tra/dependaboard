# Rate-Limit Banner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a banner at the top of the page, naming which GitHub sources were rate limited and when the limit resets.

**Architecture:** `GitHubClient` records a `RateLimit` (source + optional reset time) at each place it already marks a limit; `fetch_snapshot` puts them on `Snapshot.rate_limits`; a pure `view.rate_limit_banner` shapes them; `index.html` renders a `panel-warn` section.

**Tech Stack:** Python 3.12, FastAPI/Jinja2, httpx + respx, pytest, ruff, ty.

**Spec:** [docs/superpowers/specs/2026-12-09-rate-limit-banner-design.md](../specs/2026-12-09-rate-limit-banner-design.md)

## Global Constraints

- Read-only and strict CSP preserved: no JS, no inline script/style, no `style=`, no `|safe`; autoescape on.
- Header values are untrusted: `x-ratelimit-reset` and `retry-after` are accepted only as plain digit strings; a reset must fall within `now` to `now + 24h`, else it is treated as unknown. Raw header text is never rendered.
- A missing or bad reset never breaks the fetch or the page; the banner just omits the time.
- First limit event per source wins. Banner order: REST, GraphQL, closed.
- Existing per-repo statuses, the problems panel and the "unavailable" notes are unchanged.
- No terminal log changes, no auto-retry.
- Quality bar: ruff (broad rules), ty, no `# type: ignore`, imports at file top. Tests are test-first; GitHub mocked with `respx` (every GraphQL-touching test needs a GraphQL route).
- Docs describe built behavior only. New ADR 0012; update the wiki in the same commit.

## Review Focus

- Reset header huge, negative, past, non-numeric, or with whitespace/signs (`+5`, `1e3`): treated as unknown (Task 1).
- GraphQL in-body `RATE_LIMITED` (HTTP 200, errors) with no rate-limit headers: event recorded with `reset_at=None` (Task 1).
- Only the closed-history call limited: banner mentions history only, not repo alerts (Tasks 2 and 3).
- All three limited with different resets: all three listed, latest reset shown (Task 2).
- Reset already passed when the page renders: no reset text, banner still shown (Task 2).
- Hostile header values never reach HTML (Task 3).

## File Structure

- `src/dependaboard/models.py`: `RateLimitSource`, `RateLimit`, `Snapshot.rate_limits`.
- `src/dependaboard/github.py`: `parse_reset`, event recording in `GitHubClient`, wiring in `fetch_snapshot`.
- `src/dependaboard/view.py`: `RateLimitBanner`, `rate_limit_banner`.
- `src/dependaboard/app.py`, `templates/index.html`, `static/style.css`: context key and banner section.
- `docs/adr/0012-rate-limit-banner.md`, `docs/adr/README.md`, `docs/wiki/architecture.md`.
- Tests: `tests/test_github.py`, `tests/test_view.py`, `tests/test_app.py`.

---

### Task 1: Record rate-limit events and carry them on the snapshot

**Files:**
- Modify: `src/dependaboard/models.py`, `src/dependaboard/github.py`
- Test: `tests/test_github.py`, `tests/test_models.py`

**Interfaces:**
- Produces:
  - `class RateLimitSource(StrEnum): REST = "rest"; GRAPHQL = "graphql"; CLOSED = "closed"`
  - `@dataclass(frozen=True) class RateLimit: source: RateLimitSource; reset_at: datetime | None = None`
  - `Snapshot.rate_limits: tuple[RateLimit, ...] = ()` (new defaulted field, after `fetched_at`)
  - `github.parse_reset(headers: Mapping[str, str], now: datetime) -> datetime | None`
  - `GitHubClient.rate_limit_events: dict[RateLimitSource, RateLimit]`

- [ ] **Step 1: Write failing tests.** In `tests/test_github.py`:
  - `parse_reset` parametrized with `now = datetime(2026,12,9,12,0,tzinfo=UTC)`: `{"x-ratelimit-reset": "<epoch of now+600s>"}` gives `now + 10 min`; `{"retry-after": "60"}` gives `now + 60 s`; when both exist the epoch header wins; each of `{}`, `"abc"`, `"-5"`, `"+5"`, `"1e3"`, `" 60"`, `""`, `"99999999999"` (far future), `"0"` and an epoch in the past gives `None`; an epoch exactly `now + 24h` is accepted and `now + 24h + 1s` gives `None`.
  - `test_rest_limit_records_event_with_reset`: open route returns 429 with `x-ratelimit-reset` header 10 minutes ahead (use `time.time()`-based epoch, assert within 2 s); after `fetch_repo_alerts`, `client.rate_limit_events` has exactly `RateLimitSource.REST` with a non-None `reset_at`.
  - `test_graphql_in_body_limit_records_event_without_reset`: GraphQL route returns HTTP 200 with the `RATE_LIMITED` errors body the existing GraphQL rate-limit test uses and no limit headers; event for `GRAPHQL` has `reset_at is None`; no `REST` event.
  - `test_closed_limit_records_closed_event_only`: closed route 429; events keys are `{CLOSED}`.
  - `test_first_event_per_source_wins`: two repos, the second repo's open call is short-circuited by the sticky flag; the stored REST event keeps the first reset.
  - `test_fetch_snapshot_carries_rate_limits_in_source_order`: `CONCURRENCY` patched to 1, two repos. Repo a: open returns one alert, GraphQL returns the in-body `RATE_LIMITED` body, closed returns 429. Repo b: open returns 429. `snapshot.rate_limits` has sources `[REST, GRAPHQL, CLOSED]` in that order, regardless of the order the events happened.
  - In `tests/test_models.py`: `Snapshot(results, when).rate_limits == ()`.
- [ ] **Step 2: Run** `uv run pytest tests/test_github.py tests/test_models.py -k "reset or rate_limit or limit_records or carries" -q`. Expected: FAIL (names undefined).
- [ ] **Step 3: Implement.** `models.py`: the two types and the `Snapshot` field. `github.py`: `parse_reset` (digits only via `str.isascii() and str.isdigit()`; epoch header first, else `retry-after` as seconds from `now`; accept only `now <= result <= now + 24h`; wrap int conversion/overflow so any failure returns None). In `GitHubClient`, `rate_limit_events` starts empty; add `_record_limit(source, headers)` using `setdefault` (first wins) with `parse_reset(headers, datetime.now(UTC))`; call it in `_request` where `_mark_limited` is called (source from `closed`/method: CLOSED, GRAPHQL for POST, else REST) and in the GraphQL in-body `RATE_LIMITED` branch with that response's headers. `fetch_snapshot` builds `rate_limits=tuple(events[s] for s in (REST, GRAPHQL, CLOSED) if s in events)` and passes it to `Snapshot`.
- [ ] **Step 4: Run** `uv run pytest tests/test_github.py tests/test_models.py tests/test_app.py tests/test_cli.py -q`. Expected: all PASS (existing `Snapshot(...)` callers keep working via the default).
- [ ] **Step 5: Lint/types** `uv run ruff check --fix && uv run ruff format && uv run ty check`.
- [ ] **Step 6: Commit** `git add -A && git commit -m "feat: record rate-limit events with reset time on the snapshot"`.

### Task 2: Banner view logic

**Files:**
- Modify: `src/dependaboard/view.py`
- Test: `tests/test_view.py`

**Interfaces:**
- Consumes: `RateLimit`, `RateLimitSource` (Task 1).
- Produces:
  - `@dataclass(frozen=True) class RateLimitBanner: sources: tuple[RateLimitSource, ...]; reset_at: datetime | None; minutes: int | None`
  - `rate_limit_banner(limits: Sequence[RateLimit], now: datetime) -> RateLimitBanner | None`

- [ ] **Step 1: Write failing tests** in `tests/test_view.py`:
  - `test_banner_none_without_limits`: `rate_limit_banner((), NOW) is None`.
  - `test_banner_lists_sources_in_given_order_and_dedupes`.
  - `test_banner_uses_latest_reset_and_rounds_minutes_up`: resets `NOW+90s` and `NOW+10min` give `reset_at == NOW+10min`, `minutes == 10`; a single reset `NOW+61s` gives `minutes == 2`; `NOW+5s` gives `minutes == 1`.
  - `test_banner_without_any_reset_has_no_time`: `reset_at is None`, `minutes is None`, sources still listed.
  - `test_banner_ignores_resets_in_the_past`: a limit with `reset_at = NOW - 1 min` gives `reset_at is None` and `minutes is None` but the banner is still returned.
- [ ] **Step 2: Run** `uv run pytest tests/test_view.py -k banner -q`. Expected: FAIL.
- [ ] **Step 3: Implement** both in `view.py`. Latest reset among limits whose `reset_at` is later than `now`; `minutes = max(1, ceil(seconds / 60))`.
- [ ] **Step 4: Run** `uv run pytest tests/test_view.py -q`. Expected: PASS.
- [ ] **Step 5: Lint/types, then commit** `git commit -am "feat: rate-limit banner view logic"`.

### Task 3: Render the banner

**Files:**
- Modify: `src/dependaboard/app.py` (`_index_context`), `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css` (only if `panel-warn` needs a spacing tweak)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `Snapshot.rate_limits`, `rate_limit_banner`.
- Produces: context key `rate_limit_banner: RateLimitBanner | None`; DOM `<section class="panel panel-warn rate-limit-banner" role="alert">` above the stats area, absent when None.

- [ ] **Step 1: Write failing tests** in `tests/test_app.py` (snapshots built with `Snapshot(results, FETCHED_AT, rate_limits=...)`; the app's `now` is the real clock, so build resets relative to `datetime.now(UTC)`):
  - `test_banner_absent_without_rate_limits`: no `rate-limit-banner` in body.
  - `test_banner_for_rest_limit`: body has `role="alert"`, "GitHub rate limit reached", "Repo alerts may be missing", a `<time datetime=` with the reset, "UTC", "in about", and "Click Refresh after that"; it does not contain "Closed-alert history is incomplete".
  - `test_banner_only_history_limit`: only "Closed-alert history is incomplete" appears (not the repo alerts or fix status sentences).
  - `test_banner_all_three_sources`: all three sentences present, in REST, fix status, history order.
  - `test_banner_without_reset_omits_time`: no `<time` and no "resets" text, sentences still present.
  - `test_existing_problem_rows_still_render_with_banner`: a `RATE_LIMITED` repo still appears in the problems panel.
  - Existing CSP/no-inline guards still pass (full `tests/test_app.py` and `tests/test_style.py` run).
- [ ] **Step 2: Run** `uv run pytest tests/test_app.py -k banner -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** `_index_context` adds `"rate_limit_banner": rate_limit_banner(snapshot.rate_limits, now)`. Template: heading line "GitHub rate limit reached." then one sentence per source present ("Repo alerts may be missing." / "Fix status is incomplete." / "Closed-alert history is incomplete."), then when `reset_at` is set `Limit resets at <time datetime="{{ reset_at.isoformat() }}">{{ reset_at.strftime("%H:%M") }} UTC</time> (in about {{ minutes }} min).`, then "Click Refresh after that." Reuse the existing `panel panel-warn` classes.
- [ ] **Step 4: Run** `uv run pytest tests/test_app.py tests/test_style.py -q`. Expected: PASS.
- [ ] **Step 5: Verify in the real page** (use the `run` skill). Real GitHub limits cannot be forced, so render the banner by starting the app on a stub snapshot (a small script in the scratchpad that builds `create_app` with a fake fetcher returning a snapshot with all three limits), screenshot it with Playwright, and report what was seen; delete the script and screenshot afterwards.
- [ ] **Step 6: Lint/types, then commit** `git commit -am "feat: rate-limit banner on the dashboard"`.

### Task 4: Docs and full gate

**Files:**
- Create: `docs/adr/0012-rate-limit-banner.md`
- Modify: `docs/adr/README.md`, `docs/wiki/architecture.md`, `CLAUDE.md` (one clause in the Architecture rules about rate limits and the banner), `README.md` only if it lists page notices.

- [ ] **Step 1: ADR 0012.** Context (limits were easy to miss; GraphQL and history failures did not say why), Decision (client records `RateLimit` events, snapshot carries them, banner with sources and reset, header parsing rules, first event wins), Consequences (reset time best effort; GraphQL in-body limit usually has none; banner reflects only the last fetch; no notification outside the page).
- [ ] **Step 2: Wiki.** Update the fetch-flow bullets and the template-context paragraph in `docs/wiki/architecture.md`; add the ADR to the index.
- [ ] **Step 3: Full gate** `uv run ruff check --fix && uv run ruff format`, `uv run ty check`, `uv run pytest --cov` (coverage ≥ 80%).
- [ ] **Step 4: Commit** `git add -A && git commit -m "docs: ADR 0012 and wiki for the rate-limit banner"`.
