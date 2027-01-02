# MCP server

`dependaboard mcp` serves alerts to an agent over the Model Context Protocol, on stdin/stdout. It opens no network port. Decisions: [ADR 0015](../adr/0015-mcp-server.md) and [ADR 0024](../adr/0024-mcp-next-action-fix-search.md).

## Tools

All tools are read-only and take no token or URL.

| Tool | Arguments | Returns |
|---|---|---|
| `get_alert_summary` | none | `total_open`, `by_severity`, `by_next_action`, `by_ecosystem`, `by_repo`, `repos_scanned`, `data` |
| `list_alerts` | `severity`, `next_action`, `search`, `repo`, `ecosystem`, `include_dev`, `include_transitive`, `include_advisory_text`, `sort`, `descending`, `limit` (1-200, default 50), `offset` | `total_matching`, `next_offset`, `alerts`, `data` |
| `refresh_alerts` | none | `refreshed`, `retry_after_seconds`, `summary` |

- `summary` (the advisory text) is null unless `include_advisory_text` is true. It is written by the advisory's author, so it is the likeliest carrier of prompt injection.
- `installed_version` is the version in use, or the range a manifest allows when there is no lock file (`>= 0.4.5, < 0.5.0`). It is null when GitHub did not say. GitHub sends one version per alert, even when a lock file holds several.
- `pull_request_url` is null when there is no open Dependabot pull request. If `pull_request_unknown` is true, it is null because the fix status could not be fetched or the token may not read pull requests, so one may exist.
- `next_action` is the same value the web page shows: `merge`, `fix_pr`, `fix_failed`, `no_pr`, `wait_pr`, `unknown` or `no_fix` ([ADR 0018](../adr/0018-next-action-and-package-groups.md)).
- `fix_folder` is the folder in the repository where `fix_command` runs (`.` for the root).
- `fix_command`, `fix_note` and `fixed_package` are the command, its limits and the version to copy on the web page ([ADR 0023](../adr/0023-fix-commands-for-every-ecosystem.md)). All are null when a pull request is open or no fixed version exists. `fix_note` can come without a command: then another npm package holds the fix back and the note names it. The server never runs a command, and tells the agent to ask the user first.
- `search` works like the search box for alerts: every word must appear in the package, GHSA ID, CVE ID or advisory summary. It looks in the summary even when the result leaves it out. More than 100 characters is an error. It does not search SBOMs.
- An unknown `repo` or `ecosystem` is an error that lists the known values. The web page ignores unknown values, but an agent would take the unfiltered or empty result as fact. Matching ignores case.
- `refresh_alerts` within a minute of the last fetch is not an error: it returns `refreshed: false`, the wait in seconds and the cached summary.

## The `data` object

| Field | Meaning |
|---|---|
| `fetched_at` | When the data was fetched (UTC) |
| `stale` | Older than 5 minutes, because a newer fetch failed or is not allowed yet |
| `last_refresh_error` | Why the last fetch failed, or null |
| `complete` | False when any repo could not be checked or has alerts turned off |
| `problem_repos` | Repos that could not be checked, with status and message |
| `alerts_disabled_repos` | Repos where Dependabot alerts are off |
| `rate_limited` | GitHub limits hit in the last fetch: `rest`, `graphql`, `closed` |

## Behavior to know

- It uses the token or the sign-in of the web page. Without either it starts anyway, and each tool answers "Not signed in. Run `dependaboard` and sign in, or set GITHUB_TOKEN." After signing in it works without a restart; after signing out it stops serving the old alerts.
- The first call fetches every repo and can take a minute. Later calls use the cache ([architecture](architecture.md#snapshot-cache)).
- The web page and each agent session are separate processes. With the same token or account and the same flags they reuse the snapshot saved on disk ([ADR 0017](../adr/0017-snapshot-saved-on-disk.md)), but running processes each count their own one-minute limit.
- Text from GitHub has control and hidden characters removed and is cut at 500 characters. A fix command or fixed package longer than that is left out, never cut. The server also tells the agent to treat it as data. This lowers the risk of prompt injection but does not remove it, see [security model](security-model.md).
- MCP clients often start the server in the current project's directory, and a `.env` there that holds `GITHUB_TOKEN` wins over the per-user file. Pass `--env-file` to pin one.
- Logs go to stderr with the token redacted. stdout carries only the protocol.
