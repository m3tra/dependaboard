# Failed-fix marker and risk signals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show which open alerts had a failed Dependabot fix attempt (own column, symbol plus hover text), and add scope, direct/transitive, EPSS and CVSS signals to the alert table.

**Architecture:** REST stays the source of truth. After REST returns a repo's alerts, one read-only GraphQL query (cursor-paginated) fetches `dependabotUpdate.error` per alert and is merged in by alert number. A GraphQL failure leaves that repo's alerts at `FixStatus.UNKNOWN`; it never fails the repo. The four new REST-derived fields are parsed tolerantly in `parse_alert`.

**Tech Stack:** Python 3.12, httpx, respx, FastAPI/Jinja2, pytest (asyncio_mode auto), ruff, ty.

**Spec:** `docs/superpowers/specs/2026-12-08-failed-fix-and-risk-signals-design.md`

## Global Constraints

- Never a GraphQL `mutation`. The query is one module constant; only variables `owner`, `name`, `cursor` vary; nothing is interpolated into the query text.
- GraphQL goes only to `https://api.github.com/graphql` via `GitHubClient._post_query`. `_get` and `_post_query` are the only senders and share one guarded request path (rate-limit flag, timeouts, no redirects, error classification).
- The error body is never stored, rendered or logged. Only the error title is kept, truncated to 200 characters.
- Token never logged or rendered. Logs name repos, never payloads.
- Jinja2 autoescape only: no `|safe`, no `style=` attributes, CSP unchanged.
- Gate before each commit: `uv run ruff check --fix && uv run ruff format`, then the affected test files. Final gate `uv run pytest --cov` (branch coverage at least 80%), `uv run ty check`.
- Non-vacuous tests: after each guard is written, mutate it (remove or invert it) and watch a test fail, then restore.
- Imports at file top. Keep functions small (ruff C901 is on).
- Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

1. GraphQL answers HTTP 200 with an `errors` array or no `data`: REST alerts still render, alerts are `UNKNOWN`. (Task 2)
2. An alert present in REST but absent from GraphQL (closed in between, or beyond the page cap): `UNKNOWN`, not `OK`. (Task 2)
3. Hostile or huge error title (`"><script>`, 10 000 chars): escaped on the page, truncated in the model. (Tasks 2, 4)
4. EPSS or CVSS that is missing, null, a string, a bool, NaN, infinite or out of range: parsed to `None`, sorting never raises and `None` sorts last in both directions. (Tasks 1, 3)
5. GraphQL hits the rate limit mid-run: the shared flag is set, repos already done keep their data, later repos report rate limited as today. (Task 2)

## File Structure

- `src/dependaboard/models.py`: `FixStatus`, `FixFailure`, new `Alert` fields, parser changes.
- `src/dependaboard/github.py`: `_request` shared path, `_post_query`, query constant, `fetch_fix_failures`, enrichment inside `fetch_repo_alerts`.
- `src/dependaboard/view.py`: `SortKey.EPSS`, `fix_unknown_repo_count`.
- `src/dependaboard/app.py`: one context key.
- `src/dependaboard/templates/index.html`, `static/style.css`: columns, tags, notice.
- `docs/adr/0010-read-only-graphql.md` (new), ADR 0001 status line, ADR README row, ADR 0002, `docs/wiki/architecture.md`, `README.md`, `docs/TODO.md`.
- Tests: `tests/test_models.py`, `tests/test_github.py`, `tests/test_view.py`, `tests/test_app.py`, `tests/test_style.py`, `tests/conftest.py`.

---

### Task 1: Alert model and parser

**Files:**
- Modify: `src/dependaboard/models.py`
- Modify: `tests/conftest.py` (extend `alert_json` defaults is NOT wanted; tests pass overrides), `tests/test_models.py`

**Interfaces:**
- Produces in `models.py`:
  - `class FixStatus(StrEnum)`: `OK = "ok"`, `FAILED = "failed"`, `UNKNOWN = "unknown"`.
  - `@dataclass(frozen=True) class FixFailure: title: str`.
  - `FIX_TITLE_MAX = 200`; `def make_fix_failure(title: object) -> FixFailure` returning a failure whose title is `title` truncated to `FIX_TITLE_MAX` when it is a non-empty `str`, else `"Dependabot update failed"`.
  - `Alert` gains trailing defaulted fields: `scope: str | None = None`, `relationship: str | None = None`, `epss: float | None = None`, `cvss: float | None = None`, `fix_status: FixStatus = FixStatus.UNKNOWN`, `fix_failure: FixFailure | None = None`.
  - `parse_alert` fills `scope`, `relationship`, `epss`, `cvss`. It leaves `fix_status` at `UNKNOWN`.

- [ ] **Step 1: Write failing tests in `tests/test_models.py`**
  - `test_parse_alert_risk_fields`: with `alert_json(dependency={"package": {...}, "manifest_path": "r.txt", "scope": "development", "relationship": "transitive"}, security_advisory={..., "cvss": {"score": 7.5}, "epss": {"percentage": 0.25}})` assert `scope == "development"`, `relationship == "transitive"`, `cvss == 7.5`, `epss == 0.25`.
  - `test_parse_alert_risk_fields_default_none`: plain `alert_json()` gives all four `None`, `fix_status is FixStatus.UNKNOWN`, `fix_failure is None`.
  - Parametrized `test_parse_alert_rejects_odd_scope_and_relationship`: scope values `"RUNTIME"`, `"x<script>"`, `5`, `None`, `["runtime"]`; relationship values `"sideways"`, `7`, `None`: field is `None`. Accepted sets: scope `{"runtime","development"}`, relationship `{"direct","transitive","inconclusive"}`.
  - Parametrized `test_parse_alert_rejects_odd_numbers` for both `epss.percentage` and `cvss.score`: `"0.5"`, `True`, `None`, `float("nan")`, `float("inf")`, `-1`, `101` (epss only; cvss range 0 to 10, so `10.5` for cvss): result `None`, and the alert itself still parses.
  - `test_make_fix_failure_truncates_and_falls_back`: 10 000-char title gives length 200; `""`, `None`, `5` give `"Dependabot update failed"`.
- [ ] **Step 2: Run to verify failure**
  Run: `uv run pytest tests/test_models.py -q`
  Expected: FAIL (ImportError for `FixStatus`).
- [ ] **Step 3: Implement** the types and parser changes in `models.py`. Use a small `_bounded_float(value, low, high) -> float | None` helper (reject bool, non-int/float, non-finite, out of range) and a `_one_of(value, allowed) -> str | None` helper. EPSS range is 0 to 100 (GitHub's schema documents `percentage` as 0 to 100); CVSS 0 to 10.
- [ ] **Step 4: Run to verify pass**, then mutation-check: widen the epss range or drop the bool rejection and see a test fail; restore.
  Run: `uv run pytest tests/test_models.py -q`
  Expected: PASS
- [ ] **Step 5: Commit** `feat(models): parse scope, relationship, EPSS and CVSS; fix status types`

---

### Task 2: GraphQL fix status in the GitHub client

**Files:**
- Modify: `src/dependaboard/github.py`
- Modify: `tests/test_github.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: `FixStatus`, `FixFailure`, `make_fix_failure`, `Alert` from Task 1.
- Produces in `github.py`:
  - `GRAPHQL_PATH = "/graphql"`, `FIX_QUERY: str` (module constant, text below).
  - `GitHubClient._request(self, method: str, url: str, *, params=None, json=None) -> httpx.Response`: the old `_get` body generalised (same rate-limit guard, timeout and network error mapping, error classification, debug log now using `method`). `_get` becomes a one-line wrapper with unchanged behaviour and signature.
  - `GitHubClient._post_query(self, query: str, variables: Mapping[str, str | None]) -> dict[str, object]`: POSTs `{"query": query, "variables": variables}` to `GRAPHQL_PATH`, returns the `data` object. Raises `FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)` when the body is not JSON, not an object, has a non-empty `errors`, or `data` is not a dict. Logs the count of errors at WARNING, never their text.
  - `GitHubClient.fetch_fix_failures(self, repo: Repo) -> dict[int, FixFailure | None]`: maps each open alert number to its failure or `None`. Paginates with `pageInfo.hasNextPage` and `endCursor`, at most `MAX_PAGES` pages. Skips malformed nodes. Raises `FetchError`.
  - `fetch_repo_alerts` enriches after REST success when `alerts` is non-empty: alert number in the map with a failure gives `FAILED` plus `fix_failure`; in the map with `None` gives `OK`; not in the map gives `UNKNOWN`. Any `FetchError` or other `Exception` from enrichment: WARNING with repo name and status only, alerts stay `UNKNOWN`, result status stays `OK`. Zero alerts means no GraphQL call. Use `dataclasses.replace`.
- `FIX_QUERY` text (exact):

```graphql
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    vulnerabilityAlerts(first: 100, states: [OPEN], after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { number dependabotUpdate { error { title errorType } } }
    }
  }
}
```

- [ ] **Step 1: Test helpers in `tests/conftest.py`**: `graphql_page(nodes, has_next=False, cursor=None) -> dict` building `{"data": {"repository": {"vulnerabilityAlerts": {"pageInfo": {...}, "nodes": nodes}}}}`, and `gql_node(number, title=None) -> dict` (`dependabotUpdate` is `None` when no title, else `{"error": {"title": title, "errorType": "x"}}`). Add `GRAPHQL_URL = "https://api.github.com/graphql"`.
- [ ] **Step 2: Replace the GET-only test** in `tests/test_github.py` (`test_only_get_requests_are_sent`) with `test_only_get_and_read_only_graphql_requests_are_sent`: every call is GET, or POST to `GRAPHQL_URL` whose JSON body has a `query` starting `query`, containing no `mutation` (case-insensitive), `variables` keys exactly `{"owner","name","cursor"}`, and whose query text equals `FIX_QUERY`. Add a `GRAPHQL_URL` route to this and to every existing `fetch_snapshot` or `fetch_repo_alerts` test that returns alerts, so call counts stay meaningful (respx would otherwise raise inside the guarded path and silently produce `UNKNOWN`).
- [ ] **Step 3: Write failing tests** (respx):
  - `test_fix_status_ok_failed_and_missing`: REST alerts 1, 2, 3; GraphQL nodes 1 (no error), 2 (title `"Could not update"`); expect alert 1 `OK`, alert 2 `FAILED` with `fix_failure.title == "Could not update"`, alert 3 `UNKNOWN`.
  - `test_zero_alert_repo_skips_graphql`: no POST made.
  - `test_graphql_variables_are_passed_not_interpolated`: repo name `a.b-c`; body variables `{"owner":"me","name":"a.b-c","cursor":None}` and the `query` text has no `a.b-c`.
  - `test_fix_failures_paginate`: page 1 `has_next=True, cursor="C1"`, page 2 with cursor variable `"C1"`; both pages' alerts classified.
  - `test_fix_failures_page_cap`: endless `hasNextPage` stops after `MAX_PAGES` POSTs and logs a warning; no hang.
  - Parametrized `test_graphql_failure_leaves_unknown_and_keeps_rest`: HTTP 200 with `{"errors":[{"message":"x"}]}`; 200 with `{"data": None}`; 200 with non-JSON body; 200 with a JSON list; 401; 403; 500; `httpx.ReadTimeout` side effect. Each: result status `OK`, alerts present with `UNKNOWN`, caplog contains the repo name and not the error message text or the token.
  - `test_graphql_rate_limit_sets_flag`: 403 with `x-ratelimit-remaining: 0` on POST sets `client.rate_limited`, alerts of that repo stay `UNKNOWN`; a following `fetch_repo_alerts` for another repo returns `RATE_LIMITED` as today.
  - `test_hostile_title_truncated_in_model`: 10 000-char title gives length 200; body text field in the payload is never present on the alert or in caplog.
  - `test_malformed_nodes_skipped`: nodes containing `None`, `"x"`, `{"number": "1"}`, `{"number": True}`, `{"number": 4, "dependabotUpdate": {"error": "oops"}}` do not crash; the last gives alert 4 `FAILED` with the fallback title only if `error` is a dict, otherwise `OK` (rule: `FAILED` only when `error` is a dict).
- [ ] **Step 4: Run to verify failure**
  Run: `uv run pytest tests/test_github.py -q`
  Expected: FAIL (missing names).
- [ ] **Step 5: Implement** per Interfaces. Keep `fetch_repo_alerts` complexity low: put merge in `_merge_fix_status(alerts, failures) -> tuple[Alert, ...]` and the guarded call in `async def _enrich(self, repo, alerts) -> tuple[Alert, ...]`.
- [ ] **Step 6: Run to verify pass**, then mutate: change the not-in-map branch to `OK`; remove the `errors` check; make `_post_query` target another path; drop the `MAX_PAGES` bound. Each must fail a test. Restore.
  Run: `uv run pytest tests/test_github.py -q`
  Expected: PASS
- [ ] **Step 7: Commit** `feat(github): read-only GraphQL fix status merged into alerts`

---

### Task 3: View helpers and context

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/app.py`
- Modify: `tests/test_view.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: `Alert.epss`, `Alert.fix_status`, `FixStatus`.
- Produces:
  - `SortKey.EPSS = "epss"`. Added to `_DESC_FIRST` (highest first on first click). Alerts with `epss is None` sort after all others in both directions, ties broken by the existing stable order.
  - `fix_unknown_repo_count(alerts: Iterable[Alert]) -> int`: number of distinct repos having at least one alert with `FixStatus.UNKNOWN`.
  - `app.py` index context key `"fix_unknown_repos": fix_unknown_repo_count(alerts)` where `alerts` is the same unfiltered snapshot list used for `affected_repos`.

- [ ] **Step 1: Write failing tests**
  - `test_sort_epss_desc_and_asc_none_last`: alerts with epss `0.5`, `None`, `2.0`, `None`: desc order `2.0, 0.5, None, None`; asc `0.5, 2.0, None, None`; ties between the Nones are deterministic.
  - `test_sort_epss_in_query_roundtrip`: `parse_view_params({"sort": "epss"})` yields `SortKey.EPSS`; `sort_href` from another column gives `sort=epss` with descending default; unknown sort value still falls back to default.
  - `test_fix_unknown_repo_count`: two alerts UNKNOWN in one repo plus one in another plus one `OK`/`FAILED` repo gives `2`; empty gives `0`.
  - In `tests/test_app.py`: `test_index_context_has_fix_unknown_repos` rendering with a stub snapshot (assert the number through the rendered notice is Task 4; here assert only via a context-level helper test if the file exposes one, otherwise skip this and rely on Task 4).
- [ ] **Step 2: Run to verify failure**
  Run: `uv run pytest tests/test_view.py -q`
  Expected: FAIL
- [ ] **Step 3: Implement.** For None-last in both directions, sort in two partitions: alerts with a value (sorted with `reverse=desc` as today) then alerts without (in the stable tie-break order), concatenated. Keep `_SORT_KEYS` typed.
- [ ] **Step 4: Run to verify pass**, mutate (put Nones first when desc) and see failure. Restore.
- [ ] **Step 5: Commit** `feat(view): EPSS sort and fix-status unknown count`

---

### Task 4: Template and styles

**Files:**
- Modify: `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`
- Modify: `tests/test_app.py`, `tests/test_style.py`

**Interfaces:**
- Consumes: Task 1 fields, Task 3 `fix_unknown_repos` and `SortKey.EPSS` (template already receives `sort_keys`).

Rendering rules (the builder chooses spacing, glyph colour tokens and exact class names, but behaviour is fixed):
- New column header "Fix" after "Patched in": `FAILED` renders `⚠` (U+26A0) in a `span` with `title="Dependabot fix failed: {{ title }}"` plus a `visually-hidden` span with the same text; `UNKNOWN` renders `?` with `title="Fix status unavailable"` plus visually-hidden "Fix status unavailable"; `OK` renders empty.
- "Patched in" cell shows `no fix` (instead of `—`) when `patched_version` is `None`.
- Package cell appends `<span class="tag">dev</span>` when `scope == "development"` and `<span class="tag">transitive</span>` when `relationship == "transitive"`. Nothing for other values.
- New sortable column "EPSS" (`sort_th("epss", "EPSS")`) after "Age (days)": `{{ "%.2f"|format(a.epss) }}%` or `—`; the cell `title` is `CVSS {{ "%.1f"|format(a.cvss) }}` when `cvss` is set. (Two decimals is the plan's call: typical EPSS is below 1%.)
- When `fix_unknown_repos > 0`, a notice `<p class="notice" role="status">Fix status unavailable for N repos</p>` (singular "repo" for 1) above the table.

- [ ] **Step 1: Write failing tests** in `tests/test_app.py` using the existing stub-fetcher pattern (build `Alert(...)` with the new fields):
  - failed alert: response HTML contains `Dependabot fix failed: Could not update` and `⚠`; OK alert row contains neither; UNKNOWN row contains `Fix status unavailable`.
  - `test_hostile_fix_title_is_escaped`: title `"><script>alert(1)</script>` appears only as `&#34;&gt;&lt;script&gt;` form, never raw `<script>alert`.
  - tags: `dev` and `transitive` appear for matching alerts and not for `scope="runtime"`, `relationship="direct"`.
  - `no fix` shown when `patched_version=None`.
  - EPSS cell shows `0.25%` for `epss=0.25`; `—` when None; CVSS in title.
  - `?sort=epss` renders the `aria-sort` on the EPSS header and orders rows highest first.
  - notice: shows `Fix status unavailable for 2 repos` for two repos with UNKNOWN alerts, singular for one, absent when none.
  - the existing "no `style=` attribute" test still passes with these rows present (add the new alert kinds to that test's data).
  - In `tests/test_style.py`: add the new classes to the styled-class list and keep the contrast tests green for any new colour pair.
- [ ] **Step 2: Run to verify failure**
  Run: `uv run pytest tests/test_app.py tests/test_style.py -q`
  Expected: FAIL
- [ ] **Step 3: Implement** template and CSS using existing tokens only (no new hex colours unless the contrast test covers them; the warning glyph can use `--sev-high`). The table already scrolls horizontally inside `.table-wrap`; do not break the 360px layout.
- [ ] **Step 4: Run to verify pass**, then `uv run pytest tests/test_app.py tests/test_style.py tests/test_charts.py -q`.
- [ ] **Step 5: Commit** `feat(ui): fix-failed column, risk tags, EPSS column`

---

### Task 5: ADR, docs and live check

**Files:**
- Create: `docs/adr/0010-read-only-graphql.md`
- Modify: `docs/adr/0001-local-web-app-read-only.md` (status line only), `docs/adr/README.md`, `docs/adr/0002-security-posture.md`, `docs/wiki/architecture.md`, `README.md`, `docs/TODO.md`

- [ ] **Step 1: Write ADR 0010.** Status Accepted, amends 0001. Context: failure info exists only in GraphQL; GraphQL is POST. Decision: GET for REST; POST allowed only to `/graphql` with one constant read-only query; enforced by `_post_query` and by the test that rejects any `mutation` or extra variable. GraphQL is enrichment: failure degrades to "?" and never hides REST data. Consequences: no timestamp for the failure; one extra call per repo with alerts; token permission note. ADR 0001 gets the status line `Accepted. Amended by [0010](0010-read-only-graphql.md).` and nothing else changes in its body. Add the README index row.
- [ ] **Step 2: Update 0002, architecture wiki, README.** Wherever they say requests are GET only, point to ADR 0010. README: new columns and symbol meaning; token note (see Step 3).
- [ ] **Step 3: Live check against the real API** (needs the user's token, from the environment as usual; never print it). Run the app, open the dashboard in the browser tool, and confirm: (a) a failed-fix alert, if any exists, shows the symbol and title; (b) EPSS shown matches the percentage GitHub's UI shows for one alert (this settles whether `epss.percentage` is already a percent; if it is a 0 to 1 fraction, multiply by 100 in the parser, change the range check and tests, and say so in the final message); (c) a fine-grained PAT with only "Dependabot alerts: read" and "Metadata: read" still gets fix status; if it does not, the repos show "?" and the notice, and README plus the forbidden hint must say which permission is needed. If no token is usable, say so and leave (b) and (c) listed as unverified; do not guess.
- [ ] **Step 4: Remove the fix-PR item from `docs/TODO.md` v2 ideas**; add: reachability verdict (`reachability` in REST alerts) as a v2 idea; note "no timestamp for failed fixes".
- [ ] **Step 5: Full gate.** `uv run pytest --cov` (coverage at least 80%, expect about 99%), `uv run ty check`, `uv run pre-commit run --all-files`.
  Expected: all pass.
- [ ] **Step 6: Commit** `docs: ADR 0010 read-only GraphQL, README and wiki`
