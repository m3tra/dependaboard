# 0008. Refresh progress via polling

## Status
Accepted. First-load progress and cancel were added by [0009](0009-first-load-progress-and-cancel.md).

## Context
Refresh was a blocking form POST: the page hung for the whole GitHub fetch. The user wanted live progress. See `docs/superpowers/specs/2026-12-08-refresh-progress-design.md`.

## Decision
- `POST /refresh/start` (same CSRF guard as `/refresh`) runs the refresh as a background task and returns 202. `GET /refresh/status` returns `{state, done, total, message}`. A static `refresh.js` polls every 500 ms, shows "N / M repos", and reloads on `done`.
- A shared `Progress` counter is fed by `fetch_snapshot`; the `Fetcher` type stays zero-argument.
- Only one fetch runs at a time: starting while running is a no-op, and `refresh()` still collapses concurrent callers.
- Failures show `FetchError.message` or a generic message; details go to the log.
- CSP gains `connect-src 'self'`. Nothing else changes: no inline script or style.
- Progressive enhancement: with JS off the Refresh button still does the blocking `POST /refresh`. The first page load still blocks until the first fetch finishes.
- Rejected: SSE (long-lived connections, disconnect and cleanup edge cases, harder tests) and a spinner without counts.

## Consequences
- The same-origin `connect-src` also lets any future same-origin script call the app's own endpoints.
- Progress is lost on server restart (in memory only).
- Polling costs about two local requests per second while a refresh runs.
