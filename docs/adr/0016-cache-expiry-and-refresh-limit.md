# 0016. Cache expiry and refresh limit

## Status
Accepted. Amends [0001](0001-local-web-app-read-only.md) (data was fetched only on first load and Refresh).

## Context
Cached data never expired, and nothing stopped repeated refreshes from using up the GitHub rate limit. An agent makes both worse.

## Decision
- A snapshot expires after 5 minutes (`cache.SNAPSHOT_TTL`). Fetching happens on the next read; there is no timer.
- Once there is data, a new fetch may start at most once a minute (`cache.MIN_REFRESH_INTERVAL`), counted from the end of the last attempt, also when it failed or was cancelled. The limit covers the Refresh button, `POST /refresh`, `POST /refresh/start` and the MCP tool. Joining a running fetch is always allowed.
- With no data yet there is no limit, so a failed first load can be retried at once.
- An expired page is shown at once while a background fetch runs; the page follows it and reloads. MCP reads wait for the new data instead.
- If that fetch fails, the old data stays, marked with the error.
- Refused web requests get 429 with `Retry-After`.

## Consequences
- An idle dashboard makes no requests.
- A page left open does not update until it is used.
- After fixing the cause of a failed refresh the user may wait up to a minute.
