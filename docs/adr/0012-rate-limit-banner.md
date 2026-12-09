# 0012. Rate-limit banner

## Status
Accepted.

## Context
A GitHub rate limit was easy to miss. A REST limit was only a row in the "Repositories with problems" panel. A GraphQL or closed-history limit showed only as "unavailable" notes that did not say why. With the closed-alert history ([0011](0011-closed-alert-history.md)) doubling REST calls, limits are likelier.

## Decision
- `GitHubClient` records a `RateLimit` (source `rest`, `graphql` or `closed`, plus an optional reset time) at each place it marks a limit, including the GraphQL in-body `RATE_LIMITED` case. The first event per source is kept. `fetch_snapshot` puts them on `Snapshot.rate_limits`, ordered rest, graphql, closed.
- The reset time comes from `retry-after` (seconds, GitHub's secondary-limit signal), else `x-ratelimit-reset` (epoch seconds): the first plausible value wins, so a bad `retry-after` falls back to the epoch. Header values are untrusted: only plain ASCII digits are accepted, and a reset must be later than now and within 24 hours, otherwise it is treated as unknown. A GraphQL in-body limit may have no reset time (it depends on which headers the response carries).
- `view.rate_limit_banner` shapes the events (sources, the latest reset, minutes rounded up). `index.html` renders a `panel-warn` section with `role="alert"` above the stats: which parts are affected, the reset as UTC time plus "in about N min", and "Click Refresh after that." It is server-rendered, with no JS.
- Existing per-repo statuses, the problems panel and the "unavailable" notes stay.

## Consequences
- The reset time is best effort; a missing or implausible header only drops the time from the banner.
- The banner reflects the last fetch only; it clears on the next fetch that is not limited. The snapshot is cached, so after the reset time passes it stays and says the limit should have reset.
- Nothing outside the page is notified (no terminal log change, no auto-retry).
