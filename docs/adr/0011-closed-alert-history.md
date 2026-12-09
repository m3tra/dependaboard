# 0011. Closed-alert history for the open-alerts trend

## Status
Accepted. Extends [0010](0010-read-only-graphql.md)'s best-effort enrichment idea to REST.

## Context
We want a GitHub-style "open alerts over time" chart. Open alerts alone carry no history: to know how many alerts were open on a past day we also need the alerts that have since been fixed or dismissed, with their close time. Nothing is persisted, so the history has to come from GitHub on every fetch.

## Decision
- Per repo, after the open-alert fetch, send a second REST GET to `/repos/{owner}/{repo}/dependabot/alerts` with `state=fixed,dismissed,auto_dismissed` (`GitHubClient.fetch_closed_alerts`). It goes through `_request`, so the read-only and rate-limit rules are unchanged.
- Each entry becomes a `ClosedAlert` (repo, severity, ecosystem, scope, relationship, `created_at`, `closed_at`). `closed_at` is the first parseable of `fixed_at`, `dismissed_at`, `auto_dismissed_at`; entries with none are dropped.
- The closed fetch is best effort. Any failure (HTTP error, timeout, rate limit, unexpected exception) leaves the repo's open alerts and `RepoStatus.OK` untouched; the repo gets `closed=()` and `closed_ok=False`, and the page says closed history is incomplete for N repos (only repos matching the repo filter are counted). A listing cut short (page cap, or an off-host next link refused) keeps the alerts it read but also sets `closed_ok=False`.
- `view.trend_data` builds a 365-day series per severity: an alert counts on each UTC day from its creation day up to, not including, its close day. The same filters as the other charts apply. `charts.js` slices the series for the 30/90/180/365 day dropdown, so changing it does not reload the page.

## Consequences
- Two REST calls per repo instead of one. A rate limit on the closed call sets its own sticky `closed_rate_limited` flag (like `graphql_rate_limited` in ADR 0010), so it only stops further closed fetches and never sets `rate_limited`; later repos' open fetches still run. If `rate_limited` is already set, closed fetches are skipped too.
- Timestamps that cannot be converted to UTC (year 1 or 9999 with an offset) are rejected by the parsers instead of crashing the page.
- An alert that was reopened loses its close date on GitHub, so it counts as never closed.
- Closed alerts beyond the page cap (50 pages of 100, newest first) are not fetched, so very old history of a repo with a huge closed backlog is truncated and undercounted. A warning is logged and the repo counts as incomplete in the page note.
- Dismissed-then-fixed alerts use whichever close time GitHub reports.
- `tojson` sorts object keys, so `charts.js` orders the layers by its own severity list instead of key order.
