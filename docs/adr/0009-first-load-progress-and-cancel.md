# 0009. First-load progress, cancel, and one shared fetch

## Status
Accepted. Extends [0008](0008-refresh-progress-polling.md), which left the first page load blocking and had no cancel.

## Context
After 0008 the Refresh button showed live progress, but the very first page load still hung until GitHub finished, nothing could be cancelled, and the legacy no-JS `POST /refresh` did not update `/refresh/status`. A failed fetch also made every queued waiter retry on its own.

## Decision
- **One shared fetch task** in `SnapshotCache`. Every path (first load, `POST /refresh`, `POST /refresh/start`) awaits the same task, so state, error message and counter reset live in one place, and all waiters get the same result or the same error. Waiters await it through `asyncio.shield`, so cancelling a request never cancels the fetch.
- **First load grace period.** `GET /` waits up to `FIRST_LOAD_WAIT_SECONDS` (1 s) for the fetch. Fast loads render the dashboard directly. Slower ones return `loading.html`: a progress bar and Cancel button. The same `refresh.js` runs in "resume" mode (`data-resume="true"`): it polls `/refresh/status` without starting anything and reloads when the state is no longer `running`, so the server renders the outcome.
- **Unwatched outcomes are shown once.** A fetch that fails or is cancelled while only the loading page was watching stores its outcome; the next `GET /` shows it (502 or 503 error page) and the one after retries. Outcomes delivered to a waiting caller are not stored.
- **Cancel.** `POST /refresh/cancel` (same CSRF guard) cancels the fetch and keeps the previous snapshot. Waiters get `RefreshCancelled`: the legacy refresh redirects to `/`, a blocked first load shows a 503 page. State `cancelled` is added to `/refresh/status`. A refresh started right after a cancel gets a fresh fetch; the dying one cannot overwrite its state.
- **No JS.** The loading page has `<noscript><meta http-equiv="refresh" content="3">`, so it still advances. The Refresh and Retry forms remain plain POSTs.
- No new CSP sources: the loading page has no inline script or style.

## Consequences
- A reload of the loading page does not restart the fetch.
- A fetch cancelled mid-way leaves the progress counters where they stopped until the next one resets them.
- One more state (`cancelled`) for clients of `/refresh/status`.
- Rejected: a separate loading route (duplicates the cache logic) and SSE (see 0008).
