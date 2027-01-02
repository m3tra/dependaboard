# Architecture

## Module map (`src/dependaboard/`)

| Module | Role |
|---|---|
| `__init__.py` | `main()` entry point, calls `cli.main` |
| `cli.py` | argparse flags, token resolution, logging setup, `server.GracefulServer`, browser opener thread, clean Ctrl+C exit |
| `auth.py` | `resolve_token`: env, `.env`, per-user env file; None without a token |
| `access.py` | `FixedAccess` (a token the user set) and `LoginAccess` (the saved sign-in, renewed when needed) |
| `github_login.py` | `GitHubLogin`: GitHub's device login, three calls to two fixed addresses; the app's public client ID and links |
| `login_flow.py` | `LoginFlow`: get a code, wait for the user, save the sign-in; sign out |
| `logging_setup.py` | `configure_logging`, `RedactingFormatter` |
| `github.py` | `GitHubClient`, pagination guard, error classification, `make_fetcher` |
| `models.py` | `Alert`, `ClosedAlert`, `Repo`, `RepoResult`, `Snapshot`, `Severity`, `RepoStatus`, tolerant parsers |
| `view.py` | Pure logic: allow-listed query params, filter, sort, counts, `trend_data`, `repo_bars`; link helpers `to_query`, `severity_href`, `sort_href`; `package_groups` |
| `server.py` | `GracefulServer`: cancels the running fetch when shutdown starts |
| `cache.py` | `SnapshotCache`: one shared fetch, 5-minute expiry, one-minute refresh limit |
| `store.py` | `LoginStore`: the sign-in on disk; `SnapshotStore`, `make_store`: last snapshot on disk; `SeenStore`, `make_seen_store`: alerts marked as seen; `SbomStore`, `make_sbom_store`: SBOM packages |
| `sbom.py` | Pure: parse SBOMs and search their packages |
| `sbom_fetch.py` | Fetch SBOM reports; downloads use a client without the token |
| `sbom_cache.py` | `SbomCache`: background loading, 24 h expiry, hourly retry |
| `seen.py` | Pure logic for new and closed alerts since the last mark |
| `fix_command.py` | Pure logic for the commands and versions to copy and the MCP fix fields |
| `wording.py` | Pure texts: `installed` tells an installed version from a range (`installed_all` for a package); `when` writes a local time, with the date unless it is today; `counted`; `odds` and `likely` for EPSS; `section_title` for a table heading; `watch_title`; `trend_note` |
| `mcp_server.py` | `create_mcp_server`: read-only MCP tools ([MCP server](mcp-server.md)) |
| `app.py` | `create_app`, CSRF check, middleware, routes |
| `templates/`, `static/` | `index.html`, `signin.html`, `error.html`, `base.html`, `account.html`; `style.css`, `charts.js`, `copy.js`, `login.js`, `filters.js`, `refresh.js`, vendored Chart.js |

Dependency direction: `cli` to all; `access` and `login_flow` to `github_login`, `github` and `store`; `github_login` to `github`; `app` and `mcp_server` to `cache`, `view`, `models`, `fix_command`, `wording`, `github` (neither imports the other); `cache` to `github`, `models` and `store`; `store` to `models`. `view` and `models` import nothing from the rest.

## Startup

```mermaid
flowchart LR
    A[cli.main] --> B[configure_logging]
    B --> C[resolve_token]
    C -->|malformed: AuthError| X[exit 2]
    C -->|token| D[FixedAccess]
    C -->|none| L[LoginAccess and LoginFlow]
    D --> E[make_fetcher]
    L --> E
    E -->|mcp| M[create_mcp_server: stdio]
    E -->|serve| F[create_app]
    F --> G[Thread: open browser once the server is bound]
    F --> H[uvicorn.run 127.0.0.1]
```

## Request flow

```mermaid
sequenceDiagram
    participant B as Browser
    participant M as Middleware
    participant R as Route
    participant S as SnapshotCache
    participant G as GitHub
    B->>M: GET /
    M->>M: add headers (outermost), then request log, then TrustedHost
    M->>R: index
    R->>S: get()
    alt cached
        S-->>R: Snapshot
        S->>G: fetcher() in background if older than 5 min
    else first load
        S->>G: fetcher()
        G-->>S: Snapshot
    end
    R-->>B: index.html (filters, sort, charts JSON)
    B->>R: POST /refresh (Origin check)
    R->>S: refresh()
    R-->>B: 303 to /
```

Middleware order: the security-headers middleware is outermost, then the request log, then `TrustedHostMiddleware` (so even a rejected bad Host gets the headers).

A `FetchError` becomes `error.html` with status 502. Any other exception becomes a generic 500 page and is logged once with its traceback: the fetch task marks an exception it already logged (`Refresh crashed`) so the handler skips it, and `_App.__call__` swallows the re-raise Starlette does after the handler answers, so uvicorn does not log it again. The access line (`GET '/' -> 500`) is separate.

## Template context and UI

Times on the page are local (`wording.when`), because the server and the browser run on the same computer. A time that is not from today includes the date. `Settings.tz` is None, the zone of this computer; tests pass a fixed zone and clock. The trend chart still counts UTC days.

`app._index_context` builds the context of `index.html` from one function per part of the page: `_heading_context`, `_filter_context` and `_watch_context`, `_trend_context`, `_repo_context`. Helpers that need no request data (links, labels, `counted`) are template globals, listed in `app.TEMPLATE_HELPERS`.

The heading row has the total as the page's `<h1>`, the severity bar and the changes line. The total counts all open alerts. The bar is a row of filter links, each as wide as its share of the largest count (`view.bar_shares`, classes `share-1` to `share-20`, because the CSP forbids inline styles). A click on the selected severity clears it. Its numbers count what the other filters leave over: `view.matching` applied to the pool, which is all open alerts, or only the new ones with `?new=1`. "Unknown" appears only when an open alert has it or it is selected.

`view.next_action` gives each alert one of seven actions; MCP returns those ([ADR 0018](../adr/0018-next-action-and-package-groups.md)). The page joins them into six steps (`view.step`), shown as tabs above the list: Ready to merge, Update by hand (a failed fix or a missing pull request, because the work is the same), PR needs work, PR waiting, No fix yet, Unknown. A tab links to `?action=<step>`; the old values `fix_failed` and `no_pr` open "Update by hand". A tab shows only if an open alert is in that state or the tab is selected; its number counts what the other filters leave over, so it can be 0. The trend chart ignores this filter, because closed alerts have no next step, and a note says so.

The filter row holds the search, the repository and ecosystem lists (with counts), "Runtime only", "Direct only" and "Fix available only", then the result count ("2 of 16 alerts"), "Clear filters" and the Alerts / Packages switch. The boxes send `dev=0` and `transitive=0`; only an exact `0` hides, and alerts with an unknown scope or relationship are never hidden. "Fix available only" is ticked at first and hides alerts without a patched version ([ADR 0028](../adr/0028-hide-unfixed-group-pull-requests.md)); only an exact `nofix=1` shows them. An unticked box sends nothing, so a hidden `nofix=1` stands before the box, which sends `nofix=0`; the last value wins. The "No fix yet" tab shows them whatever the box says, and there the box is disabled. Its number counts them also while they are hidden, "All" does not. An empty list says how many are hidden. The trend chart still counts them, and a note says so. The form has hidden inputs for the active severity, step, view and order. Repositories are shown without their owner when all have the same one (`view.repo_names`). After a filter change `filters.js` copies the result count to `#announce`, a status element outside `#live`, so screen readers hear it.

The search box sends `?q=...`. `view.filter_by_search` keeps alerts whose package name, GHSA ID, CVE ID or summary contain every word, ignoring case. `parse_view_params` collapses spaces, drops control characters and cuts the text at `MAX_SEARCH` (100). The search runs on Enter or when the box loses focus, not on each key. Like the tabs it does not apply to the trend chart, because closed alerts are stored without that text.

A search also lists the repos where a matching package is installed ("Installed in N repos"), from their SBOMs, below the alerts, with or without an alert, and says which SBOMs are missing ([ADR 0020](../adr/0020-sbom-search.md)).

The changes line counts new and closed alerts since the user last pressed **Mark as seen** (`POST /seen`). New alerts carry a `new` tag, and "Show new" (`?new=1`) shows only those. The first page view marks everything as seen. The counts cover all open alerts, not just the filtered ones ([ADR 0019](../adr/0019-seen-alerts.md)).

An alert with a patched version and no open pull request shows the command that updates it, when its manifest has a known one, otherwise the fixed version. The text itself is the button (`copy_box`). The command runs in the folder of the manifest; "Run in `folder/`" stands before it, on the line of the next step, unless that is the repository root ([ADR 0030](../adr/0030-commands-run-in-the-manifest-folder.md)). An opened row adds the limits of the command and, for a command, the version to set by hand. `static/copy.js` copies the text, shows a check mark for 2 seconds and says "Copied" to screen readers, or shows the text in a prompt when the clipboard is not available ([ADR 0022](../adr/0022-fix-command.md), commands per manifest in [ADR 0023](../adr/0023-fix-commands-for-every-ecosystem.md)).

`npm update` changes nothing, without an error, when another package requires an older version. So for npm alerts without a pull request the fetch also reads their `package-lock.json` (`GitHubClient._check_npm_updates`, one request per lock file, best effort) and `npm_lock.check_update` looks for packages whose range rules out the fix. The result is `Alert.npm_update`. When something holds the package back, the command sets an override instead, and the opened row names the package. Where an override does not work there is no command, only the explanation and the version ([ADR 0029](../adr/0029-npm-packages-held-back.md)).

In the Alerts view, alerts with the same open pull request form one group (`view.alert_groups`). The worst one (severity, then CVSS) stands where the order puts it; the others follow it, indented, in a row with the class `linked` that says "Same pull request". Filters apply first, so the worst of the alerts left over leads. A group is in the development-only box only when all its shown alerts are; otherwise its development alerts have a tag. Counts are of alerts, not groups.

An Alerts / Packages switch sets `?group=package`. The table stays the same, with one row per ecosystem and package (`view.package_groups`): the worst severity, the number of alerts, every installed and fixed version, how many alerts have which next step, the highest exploit odds and the oldest age. The row opens to its alerts, as normal rows; CSS shows them with `:has()`. A package with one alert is just that alert's row. The package row has a command only when all its alerts are in one folder of one repository and share it (`fix_command.shared_command`); the opened row shows the limits of that command. A package stands where its first alert would, so the header links sort both views. It is in the development-only box only when all its shown alerts are. "Clear filters" keeps the view.

The table comes first; three cards stand beside it, or below it when the page is narrower than 1248 px (`#live` is a grid):

- **Watched repositories** (`_watch_context`, `wording.watch_title`): how many repositories have alerts off, with folded lists of those and of repositories without `dependabot.yml`, and the repositories that could not be read, with the reason. Archived repositories are left out of the lists and the counts. Settings links go through `settings_url`.
- **Open alerts** (`_trend_context`): the trend chart, see below.
- **By repository** (`_repo_context`, `view.repo_bars`): a filter link per repository with a bar split by severity, a small gap between the parts, drawn as SVG because the CSP allows no inline style. The numbers follow the other filters. The first 15 are shown and the rest are folded; the selected repository always stays in sight. Watched repositories without alerts are listed below.

Without matches the page shows an empty state with a "Clear filters" link. Every repository name in the table and lists links to the repository (`repo_url`); a malformed name stays plain text. `repo_names` leaves the owner out when all repositories have the same one.

The alerts are in one or two boxes, each with a heading and a table: runtime and unmarked alerts first, then development-only ones (`view.dev_sections`, `wording.section_title`). Sorting is done only through the header links (`aria-sort`) and applies within each box. Sorting by severity orders alerts of the same severity by CVSS; alerts without a score show a dash and sort last. CVSS is the v3 score, or the v4 score when the advisory has only that one; GitHub sends 0 for a missing score, so 0 counts as none.

Each row shows the installed version, or "Allows" and the range when the manifest gives only that, or "Unknown" (`wording.installed`), above the version with the fix. "Exploit odds" is the EPSS score, highlighted from 5% (`wording.LIKELY_PERCENT`). "Next step" says what to do in the words of the tabs, with the state of an open pull request or a command to copy. When the token may not read pull requests, or the fix status is missing, it says so. A click on the package opens the row (`<details>`, no JavaScript) and shows the full summary, manifest, CVE or GHSA ID, the link to the alert, and why Dependabot has no pull request. Below 940 px of table width the columns Repository, Installed and Exploit odds fold into the other cells.

`fix_unknown_repos` drives a "Fix status unavailable for N repos" notice: repos with at least one alert whose fix status is unknown (GraphQL failed, or the alert was missing from its response). It shows whatever the filters match.

Filtering is dynamic: the form has no Apply button (only inside `<noscript>`), and `static/filters.js` fetches the new GET URL on any change or click on a link with the class `swap`, then swaps the `#live` region (everything that depends on the filters) in place. `filters.js` restores the scroll position after the swap, because the browser anchors it to the chart that stayed, and focus returns to the control with the same `id`, or goes to `#alerts` when that control is gone. So every link that filters or sorts needs that class and a stable `id`. When the chart data and chart notes are unchanged (switching between alerts and packages, or sorting), the drawn charts stay in the page and only the rest of `#live` is replaced, so they do not redraw. Each change adds a history entry, so Back and Forward step through the filters ([ADR 0021](../adr/0021-filter-history.md)). Any odd response (non-HTML, error status, no `#live`) falls back to a normal navigation ([ADR 0013](../adr/0013-dynamic-filtering.md), [ADR 0006](../adr/0006-ui-dark-console-overview.md), [ADR 0007](../adr/0007-dependabot-coverage-panel.md)).

The "Open alerts" chart (`chart-trend`) has two layers: critical and high, drawn over all alerts. `view.trend_data` gives 365 daily points (UTC days) of both from open and closed alerts, which is the whole content of `#chart-data`. The range select (30, 90, 180, 365 days, default 90) slices them in `charts.js` without a reload. The page holds one sentence per range (`wording.trend_note`) with the peak and today's number; `charts.js` shows the one that fits. When `closed_ok` is false for some repos (`closed_unavailable` context key), a note says the history is incomplete for N repos (a failed fetch, or one cut short by the 50-page cap; with a repo filter only that repo is counted). Known limit: reopened alerts count as never closed.

When `Snapshot.rate_limits` is not empty, `index.html` shows a `rate-limit-banner` (`panel-warn`, `role="alert"`) at the top, built by `view.rate_limit_banner`: which parts are affected (repo alerts, fix status, closed-alert history), the latest reset as local time plus "in about N min" when known, and "Click Refresh after that." Without a known reset it says "Click Refresh in a few minutes."; once the reset time has passed (the snapshot stays cached) it says "The limit should have reset by now. Click Refresh." It reflects the last fetch only, and is a plain labelled section, not a live region.

`style.css` defines colour tokens on `:root` (dark) and in `prefers-color-scheme: light`. High and medium differ in brightness as well as hue, at least 1.5:1 (`tests/test_style.py`). `charts.js` reads them with `getComputedStyle` on load; `.chart-box` fixes the height and the chart uses `maintainAspectRatio: false`.

## Sign-in

```mermaid
sequenceDiagram
    participant B as Browser
    participant F as LoginFlow
    participant G as github.com
    B->>F: POST /login/start
    F->>G: request a code
    G-->>F: user code, device code
    B->>B: page shows the user code, login.js asks /login/status
    loop every few seconds
        F->>G: confirmed?
    end
    G-->>F: access token, renewal key
    F->>F: GET /user, then save login.json
    B->>B: reload: first load of the alerts
```

`make_fetcher` asks `Access.token()` before each fetch. `LoginAccess` reads `login.json` every time, because another process may have signed in, signed out or renewed. With less than 10 minutes left it renews: one shared task, shielded from a cancelled refresh, since GitHub sends the new keys only once. When GitHub refuses the renewal key, it waits a second and reads the file again, in case another process used the key first; only then does the page say that the sign-in has ended. It leaves the file alone, because the other process may just be slow: once that one saves its keys, both go on. A fetch that gets a 401 marks the token as rejected and starts over once with a renewed one. A network error never ends the sign-in. Keys that cannot be saved stay in memory (`LoginStore`), and every read tries to save them again.

`SetupNeeded` is the `FetchError` that says what the user must do: sign in, sign in again, or choose repositories. `SnapshotCache` then drops the old alerts, in memory and on disk, instead of serving them. `app._setup_page` renders `signin.html` with status 200; the MCP tools answer with an error.

Both caches get `Access.key` as `owner` and compare it at each read: when the account changes, in this process or another, they drop their data and cancel a running fetch. The files are stored under a hash of the same key. Sign-out deletes the four files and names any that is left ([ADR 0026](../adr/0026-sign-in-with-github.md)).

## Fetch flow

```mermaid
flowchart TD
    A[fetch_snapshot] -->|token| B[list_owned_repos: /user/repos affiliation=owner]
    A -->|sign-in| I[list_installed_repos: /user/installations, repos of the same owner]
    B --> C[skip forks/archived unless flagged]
    I --> C
    C --> D[per repo, 8 at a time: /repos/o/n/dependabot/alerts state=open, then state=fixed,dismissed,auto_dismissed]
    D --> E{result}
    E -->|ok| F[RepoResult ok + alerts + closed]
    E -->|FetchError| G[RepoResult with status + message]
    F --> H[Snapshot sorted by repo, fetched_at UTC]
    G --> H
```

- `GitHubClient._get` and `_post_query` (one shared `_request` path) are the only methods that send the token. `_post_query` only posts the constant `FIX_QUERY` to `/graphql` ([ADR 0010](../adr/0010-read-only-graphql.md)). Pages are capped at 50 per listing; 100 items per page. Per repo, `GET .../contents/.github/dependabot.yml` (then `.yaml`) sets `RepoResult.has_config` (best effort: 404 on both means missing, any other failure means unknown). The GraphQL query also reads each alert's `dependabotUpdate.pullRequest`; open ones become `Alert.pr_url`, and `classify_pr_checks` turns the PR's `isDraft`, `mergeable`, `mergeStateStatus` and `statusCheckRollup` into `Alert.pr_checks` (ready, pending, failing, conflict, blocked, draft, unknown), shown in the Checks column and returned by the MCP tools as `pull_request_checks`.
- `fetch_repo_alerts` never raises: one bad repo never breaks the page. After REST succeeds it calls `fetch_fix_failures` (GraphQL, cursor-paginated) and merges `FixStatus` by alert number; any GraphQL failure leaves that repo's alerts `unknown` and never fails the repo. Repos with no alerts skip the call. Then it calls `fetch_closed_alerts` (a second REST GET, `state=fixed,dismissed,auto_dismissed`) in its own try: any failure gives `closed=()` and `closed_ok=False` on the `RepoResult` and never fails the repo. A rate limit on that call sets a separate sticky `closed_rate_limited` flag and never `rate_limited`, so open fetches for later repos continue ([ADR 0011](../adr/0011-closed-alert-history.md)).
- After a rate limit, `GitHubClient.rate_limited` is sticky and remaining repos get `rate_limited` without further requests. Any 403 carrying `retry-after` counts as a rate limit (GitHub uses it for secondary limits), so the run halts rather than keep hitting the API.
- Each time a limit is marked, `GitHubClient._record_limit` stores a `RateLimit` (source `rest`, `graphql` or `closed`, reset time from `retry-after`, else `x-ratelimit-reset`, when plausible) in `rate_limit_events`; `fetch_snapshot` puts them on `Snapshot.rate_limits` ([ADR 0012](../adr/0012-rate-limit-banner.md)).
- A listing failure (for example a bad token on `/user/repos`) raises `FetchError` and the whole page shows the error.

## Shutdown

`server.GracefulServer` is a `uvicorn.Server` that cancels the running GitHub fetch (`SnapshotCache.cancel`) as soon as shutdown starts. uvicorn waits for open requests before it tells the app to shut down, and a legacy `POST /refresh` waits for the whole fetch, so without this Ctrl+C blocked until the fetch finished (about 30 s in a probe). Cancelling first releases those requests with the usual redirect, and the process exits in well under a second. `cli.SHUTDOWN_TIMEOUT_SECONDS` (10) is the ceiling for any other open connection. After a clean shutdown uvicorn re-raises the Ctrl+C that caused it, so `cli.main` catches `KeyboardInterrupt`, logs "Stopped" and returns 0 instead of printing a traceback. Tests: `tests/test_server.py` (real uvicorn in a thread, plus a real subprocess that receives SIGINT).

## Snapshot cache

`SnapshotCache` keeps one `Snapshot` in memory and a copy on disk (`SnapshotStore`, `~/.cache/dependaboard/snapshot.json`). When memory is empty or expired it takes a newer saved copy before fetching, so a restart within 5 minutes does not fetch ([ADR 0017](../adr/0017-snapshot-saved-on-disk.md)). It expires after 5 minutes (`SNAPSHOT_TTL`), checked on read. `get()` (MCP) returns it, or waits for a fetch when it is missing or expired. `get_within()` (web page) returns an expired one at once and starts a background fetch; `index.html` then sets `data-resume` so `refresh.js` follows it and reloads, and `filters.js` loads the full page instead of swapping. If the fetch fails, the old snapshot stays and the page shows "Last refresh failed". With data present, a fetch may start at most once a minute after the last attempt ended (`MIN_REFRESH_INTERVAL`); otherwise `RefreshLimited` is raised, which the routes answer with 429 and `Retry-After` ([ADR 0016](../adr/0016-cache-expiry-and-refresh-limit.md)). `refresh()` runs one shared fetch task: callers that arrive while it is running await the same task (shielded, so cancelling one caller does not cancel the fetch) and get the same snapshot or the same error instead of fetching again. `aclose()` cancels it on shutdown.

## Refresh progress
`SnapshotCache` runs one shared fetch for every path (first load, `POST /refresh`, `POST /refresh/start`) and exposes `GET /refresh/status` (`state` idle, running, done, error or cancelled, plus `done`, `total`, `message`). `POST /refresh/cancel` cancels it and keeps the old snapshot. A first load that takes over 1 s returns `loading.html`, which resumes polling and reloads when done ([ADR 0009](../adr/0009-first-load-progress-and-cancel.md)). `github.Progress` is fed by `fetch_snapshot` and shared with the app by `cli.main`. `static/refresh.js` polls the status and reloads when done ([ADR 0008](../adr/0008-refresh-progress-polling.md)). On the dashboard the progress bar sits in the top bar, which always reserves its space (`visibility`, not `display`), so the page does not move when it appears or disappears.
