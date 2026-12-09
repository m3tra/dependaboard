# Open-alerts trend chart: design

Status: awaiting approval.

## Intent

Show GitHub-style "open alerts over time": a stacked area chart, severity layers (critical at the bottom, then high, medium, low), layer height = number of open alerts of that severity on that day. A dropdown picks the range. Today only open alerts are fetched, so there is no history. Fetch closed alerts to rebuild it.

## Goals

- Stacked area chart, x = day, y = open count, layered by severity.
- Dropdown: 30, 90, 180, 365 days. Default 90.
- Chart respects the existing filters (repo, severity, ecosystem, dev/transitive) like the other charts.
- Read-only preserved: REST GET only, through `GitHubClient._request`.

## Non-goals

- No persistence, no snapshots on disk.
- No change to open-alert tiles, table, sorting or the existing `chart-age` bar chart.
- No per-package or per-repo trend lines.

## Anti-goals

- A failing or slow closed-alert fetch must never fail a repo's open data or the page.
- No inline JS or styles (strict CSP).

## Approaches considered

- A. Drop `state=open`, parse everything: mixes closed into open list, risks hitting `MAX_PAGES` and breaking open data. Rejected.
- B. Separate best-effort closed fetch (chosen): open path untouched; closed failure only degrades the trend.
- C. Derive from snapshot diffs: no history without persistence. Rejected.

## Design

### Data (github.py, models.py)

- Second paginated GET per repo: `/repos/{owner}/{repo}/dependabot/alerts` with `state=fixed,dismissed,auto_dismissed`.
- New frozen dataclass `ClosedAlert`: severity, ecosystem, scope, relationship, created_at, closed_at.
- `parse_closed_alert` is tolerant like `parse_alert`. `closed_at` = first parseable of `fixed_at`, `dismissed_at`, `auto_dismissed_at`. Missing or bad: skip with a warning. Severity, scope and relationship use the existing allow-lists.
- `fetch_repo_alerts` runs the closed fetch after the open one, in its own try/except. Any failure (including `FetchError`) yields an empty tuple and a warning. A `closed_ok` flag on `RepoResult` records whether it succeeded. The open result is never affected.
- The closed call uses its own rate-limit handling through `_request`. If REST is rate limited, behavior is as for the open call.
- `RepoResult` gains `closed: tuple[ClosedAlert, ...] = ()` and `closed_ok: bool = True`. `Snapshot` gains a `closed` property.

### View (view.py, pure)

- `trend_data(open_alerts, closed_alerts, now, days=365)` returns `{"labels": [ISO dates], "series": {severity: [counts]}}`. For each day D (UTC, end of day), a severity count = alerts with `created_at <= D` and (open, or `closed_at > D`).
- Open alerts use `created_at` and no close. Closed use both.
- The same filter predicates as `chart_data` apply to both lists. Repo filter uses the repo name, so `ClosedAlert` carries `repo`.
- Included in `chart_data` output under `"trend"`.

### UI (index.html, charts.js, style.css)

- New `chart-card` with a `<select id="trend-range">` (labelled) and `<canvas id="chart-trend">` with a text fallback for screen readers.
- `charts.js`: Chart.js line type with `fill: true`, `stacked` y axis, severity colors from the existing tokens, dataset order critical → low. The select slices the last N points and calls `chart.update()`.
- If `closed_ok` is false for any repo, the card shows a note: "Closed-alert history unavailable for N repos; trend may undercount."

### Docs and tests

- New ADR 0011: closed-alert fetch for the trend, best effort, 2× REST calls. Update wiki architecture and data pages and `docs/TODO.md` if needed.
- Known limit documented: reopened alerts lose their close date, so they count as never closed. Alerts dismissed and later fixed use whichever date GitHub reports.
- Tests (respx, test-first): the closed parser (valid, missing date, bad date, hostile values); closed-fetch failure leaves open alerts intact with `closed_ok=False`; `trend_data` boundaries (created and closed on the same day, filters, severity order); the app renders the select and the canvas and adds no inline style or script (existing guards); GraphQL routes in every test that touches them.

## Left to the builder

- Day boundary details (UTC end-of-day) and label format.
- Whether `closed_ok` is per-repo or a count.
- Exact CSS for the card and select.
