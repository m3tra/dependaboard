# dependaboard: live refresh progress and top-of-page coverage (design)

## Intent
Two asks from the user: (1) Refresh should show its progress live instead of hanging, (2) the coverage numbers should be at the top with the tiles and charts, not far down the page. The On/Off lists may stay lower.

## Decisions (made with the user)
- **Polling, not SSE.** The page polls a JSON status endpoint. Same user experience for a ~40-repo localhost fetch, no long-lived connections, ordinary request tests.
- **Coverage strip at the top**: legend and 20-cell bar move into the top stats area under the tiles and above the charts. The lists panel (On/Off lists, Enable links) stays lower, along with the problems panel.
- **Progressive enhancement**: with JS off, Refresh stays the existing blocking `POST /refresh`.

## Approaches considered
| Option | Trade-off | Picked |
|---|---|---|
| SSE stream | Instant push; streaming lifecycle (disconnects, cleanup), harder tests | No |
| Polling JSON | Up to 0.5 s lag; simple and testable | Yes |
| Spinner only, no counts | Least work; less information | No (counts are cheap) |

## Goals
- While refreshing: a bar and "N / M repos" text; automatic reload when done; an error message (and re-enabled button) if it fails.
- Coverage numbers visible with the tiles and charts on page load.

## Non-goals
- No progress on the very first page load (still blocks, as today).
- No cancel button, no SSE/WebSocket, no new dependencies, no build step.

## Anti-goals
- Weakening the CSP beyond adding `connect-src 'self'`; inline script or style; leaking error details to the page; two concurrent GitHub fetches; breaking read-only or the CSRF guard.

## Design
- `github.py`: `@dataclass class Progress` with `total: int = 0`, `done: int = 0`, `reset(total)`, `advance()`. `GitHubClient.fetch_snapshot(include_forks, include_archived, progress: Progress | None = None)` sets `total` after listing repos and calls `advance()` as each repo finishes. `make_fetcher(token, forks, archived, progress: Progress | None = None)` forwards it. `Fetcher` stays zero-arg, so existing stubs keep working.
- `app.py`:
  - `SnapshotCache` gains `progress: Progress`, a `state` (`"idle" | "running" | "done" | "error"`), a `message`, and `start_refresh() -> None` that launches `refresh()` as a background `asyncio` task (kept referenced) only if none is running. Errors set state `error` with `FetchError.message` or a generic message; details go to the logs.
  - `POST /refresh/start`: same CSRF guard; starts the task; returns 202 with the status JSON. `GET /refresh/status`: returns `{"state", "done", "total", "message"}`. Legacy `POST /refresh` unchanged.
  - `create_app(fetcher, settings, progress: Progress | None = None)`.
  - CSP gains `connect-src 'self'`.
- `cli.py`: create one `Progress`, pass it to `make_fetcher` and `create_app`.
- `static/refresh.js` (no inline code, no dangerous sinks, `textContent` only): on submit of the refresh form, `preventDefault`, POST `/refresh/start`, poll `/refresh/status` every 500 ms, update a `<progress>` element's `value`/`max` and text, `location.reload()` on `done`, show the message on `error`. After several consecutive poll failures, stop and show an error. If `fetch` is missing, do nothing (form submits normally).
- Templates/CSS: a `role="status" aria-live="polite"` region (hidden until active) with `<progress>`; the coverage strip in the top stats section; the lists panel keeps On/Off lists. New classes styled with existing tokens; AA contrast tested.
- Docs: ADR 0008, security-model (CSP), architecture (endpoints, context), TODO.

## Constraints
Same quality bar as before: ruff + ty clean, branch coverage >= 80%, robust tests, autoescape, no `|safe`, CSRF on every POST, localhost only.

## Tests
- `Progress` counting; fetcher reports total and done; `fetch_snapshot` still works with `progress=None`.
- Status endpoint states (idle, running, done, error); `POST /refresh/start` CSRF rejected/allowed; double start collapses to one fetch; error path sets a generic message and logs.
- CSP header includes `connect-src 'self'` and nothing else changed; no `style=` in HTML.
- Page: coverage strip appears before the chart section; lists panel no longer holds the legend/bar; the refresh form and status region present; script tag points to `/static/refresh.js`.
- `refresh.js` static checks: no dangerous sinks, no `var`, no `==`, uses `textContent`.

## Left to the builder
Exact markup, CSS values, poll interval details, wording of status text.
