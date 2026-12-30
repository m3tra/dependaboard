# Troubleshooting

## Per-repo status

Repos with a problem appear in a separate list on the dashboard, with the message below.

| Status | Message | Meaning and fix |
|---|---|---|
| `alerts_disabled` | Dependabot alerts are off | Enable Dependabot alerts in the repo's Security settings, or ignore it. |
| `forbidden` | Token lacks access (needs Dependabot alerts: read) | 403. Add "Dependabot alerts: Read-only" and include the repo in the token's repository access. Classic tokens need `security_events`. |
| `forbidden` | Token rejected (invalid or expired) | 401. Create a new token; check you exported the right one (`--log-level DEBUG` shows the source). With a sign-in: sign out and in again. |
| `rate_limited` | GitHub rate limit reached | Primary or secondary limit. Wait, then Refresh. The run stops early; remaining repos show this status. |
| `error` | Timeout, network error, unexpected response, or `GitHub returned HTTP N` | Transient or GitHub-side. Check connectivity and Refresh. Details are in the logs. |

## Whole-page errors

If listing repos fails (bad token, network), you get a 502 page with the message and a hint. Fix the token and restart, or Refresh once the cause is gone. A generic 500 page ("Something went wrong") means a bug; the traceback is in the server log.

## Signing in

| Message | Meaning and fix |
|---|---|
| The code has expired. | Codes work for 15 minutes. Sign in again for a new one. |
| You declined on GitHub. | "Cancel" was pressed on github.com. Sign in again. |
| Signing in did not work. | GitHub could not be reached or gave an unexpected answer. The log says which. |
| Your sign-in has ended. | You revoked it on GitHub, or did not use it for 6 months. Sign in again. |
| GitHub did not renew the sign-in. | GitHub answered with an error it does not document. Try later; if it stays, sign out and in again. |
| Choose the repositories to watch | The GitHub App may read none of the repositories you own. Click **Choose on GitHub**, then **Check again**. Organization repositories do not count. |
| Not everything was deleted | A file could not be removed at sign-out, often because another program has it open. Delete the files listed. |

The **Authorize** button on github.com is grey for a few seconds at first. If it stays grey, turn off script blockers for github.com or use another browser.

A repository is missing: add it with **Change repositories**. A new repository is only included if you chose "All repositories" on GitHub.

The page never offers a sign-in: a token is set and wins (env var, `.env` or `~/.config/dependaboard/.env`). Remove it and restart.

`Could not read the sign-in ...; ignoring it` in the log: the file is damaged. Sign in again to replace it. `Could not save ...login.json`: the sign-in works until dependaboard stops.

## Browser opens but the page does not load

The browser opens only after the server has bound its port (it waits up to 10 s). If the port is already taken, uvicorn logs the bind error and exits, and no browser window opens. Pick a free port: `--port 8765`. Ports below 1024 are rejected.

If the page loads before data is ready, wait: the first load fetches every repo before rendering.

## Page shows 400 Invalid host header

You reached the server by a name other than `127.0.0.1` or `localhost`. Use one of those.

## Next step says Unknown

The fix status could not be fetched (see any rate-limit banner), or the token may not read pull requests in that repo. In the second case the Next step cell says "The token cannot read pull requests here.": add "Pull requests: Read-only" to the token ([setup](setup-and-tokens.md)), then Refresh.

## Refresh returns 403

The request was not same-origin (browser extension, proxy stripping `Origin`, or a different port than `--port`). Reload from `http://127.0.0.1:PORT/` and retry.

## Refresh is limited to once a minute

A refresh finished, failed or was cancelled less than a minute ago. Wait the number of seconds shown (the response is 429 with `Retry-After`). The limit protects your GitHub rate limit ([ADR 0016](../adr/0016-cache-expiry-and-refresh-limit.md)).

## "Last refresh failed" above the alerts

The data expired and the automatic refresh failed, so the page still shows the older data. The message names the cause; the next page load more than a minute later tries again.

## Old data after a restart

The last result is reused for 5 minutes, also after a restart. Click Refresh, or delete `~/.cache/dependaboard/snapshot.json` before starting.

## Charts missing

The table still works without JS. Check that scripts are not blocked and the console for 404s on `/static/...`. The `sourceMappingURL` 404 for Chart.js is harmless.

## Malformed token

`GitHub token is malformed (contains whitespace or control characters)` means the token (from `GITHUB_TOKEN` or an env file) holds a space, newline or other control character after stripping the ends. Re-copy the token without line breaks and check that a quoted `.env` value is on one line. Exit code is 2. See [setup](setup-and-tokens.md).

## Token in logs?

It should never be. Report it as a bug with the log line (token removed).
