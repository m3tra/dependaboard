# 0018. Next action and package groups

## Status
Accepted. Extends [0013](0013-dynamic-filtering.md). Amended by [0024](0024-mcp-next-action-fix-search.md): MCP tools now expose the action. Amended by [0025](0025-table-first-page.md): the page joins two actions into one tab, and packages follow the chosen order.

## Context
The dashboard listed alerts with fix and check status, but the reader had to combine the columns to decide what to do. The same package in several repos also took one row per alert.

## Decision
- `view.next_action` gives each open alert exactly one action. First match wins: no patched version, open PR (ready, needs work or waiting), failed Dependabot fix, unknown, no PR.
- Missing data is Unknown, never "No PR". `Alert.pr_denied` records that the token may not read the pull request; before, that looked the same as having none. The saved snapshot format was raised so older files are ignored.
- The filter is a server-side GET link (`action`). It is separate from `filter_alerts`, which also filters closed alerts: those have no action. The trend chart therefore ignores this filter and says so.
- `group=package` shows one row per ecosystem and package instead of one per alert, with the alerts in a native `<details>`. It lists every distinct patched version and does not name one version to bump to: the right one can depend on the major version a repo uses, and version order differs by ecosystem.
- Rejected: a separate packages page (duplicates filters and charts), grouping in the browser (contradicts [0006](0006-ui-dark-console-overview.md)) and always grouping (loses the flat, sortable list).

## Consequences
- No new API calls and no writes to GitHub.
- MCP tools do not expose the action or the groups. They do report `pull_request_unknown`, so an agent cannot mistake an unreadable pull request for none.
- The first start after the upgrade fetches again, because the saved snapshot is ignored.
