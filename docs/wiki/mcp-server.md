# MCP server

`dependaboard mcp` serves alerts to an agent over the Model Context Protocol, on stdin/stdout. It opens no network port. Decision: [ADR 0015](../adr/0015-mcp-server.md).

## Tools

All tools are read-only and take no token or URL.

| Tool | Arguments | Returns |
|---|---|---|
| `get_alert_summary` | none | `total_open`, `by_severity`, `by_ecosystem`, `by_repo`, `repos_scanned`, `data` |
| `list_alerts` | `severity`, `repo`, `ecosystem`, `include_dev`, `include_transitive`, `include_advisory_text`, `sort`, `descending`, `limit` (1-200, default 50), `offset` | `total_matching`, `next_offset`, `alerts`, `data` |
| `refresh_alerts` | none | `refreshed`, `retry_after_seconds`, `summary` |

- `summary` (the advisory text) is null unless `include_advisory_text` is true. It is written by the advisory's author, so it is the likeliest carrier of prompt injection.
- `pull_request_url` is null when there is no open Dependabot pull request. If `pull_request_unknown` is true, it is null because the fix status could not be fetched or the token may not read pull requests, so one may exist.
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

- The first call fetches every repo and can take a minute. Later calls use the cache ([architecture](architecture.md#snapshot-cache)).
- The web page and each agent session are separate processes. With the same token and flags they reuse the snapshot saved on disk ([ADR 0017](../adr/0017-snapshot-saved-on-disk.md)), but running processes each count their own one-minute limit.
- Text from GitHub has control and hidden characters removed and is cut at 500 characters. The server also tells the agent to treat it as data. This lowers the risk of prompt injection but does not remove it, see [security model](security-model.md).
- MCP clients often start the server in the current project's directory, and a `.env` there that holds `GITHUB_TOKEN` wins over the per-user file. Pass `--env-file` to pin one.
- Logs go to stderr with the token redacted. stdout carries only the protocol.
