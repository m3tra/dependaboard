# 0015. MCP server over stdio

## Status
Accepted. Extends [0001](0001-local-web-app-read-only.md); extended by [0024](0024-mcp-next-action-fix-search.md).

## Context
The alerts should also be usable by an agent, not only in a browser.

## Decision
- A `dependaboard mcp` command, built on the official `mcp` Python SDK, with three read-only tools: `get_alert_summary`, `list_alerts`, `refresh_alerts`.
- stdio transport: no port, no authentication to design, and the client owns the process lifetime.
- It reuses `SnapshotCache`, `make_fetcher` and the pure functions in `view.py`. `SnapshotCache` moved from `app.py` to `cache.py` so the MCP server does not depend on the web app.
- Every result says how fresh and complete its data is. Unknown filter values are errors.
- Advisory summaries, the text an outside author controls most freely, are left out unless the agent passes `include_advisory_text=true`.
- GitHub text is stripped of hidden characters, bounded, and declared untrusted in the server instructions.
- Rejected: an HTTP endpoint on the running dashboard. It would share live state with the page, but needs the dashboard running and opens another way in from the browser.

## Consequences
- The web page and each agent session are separate processes. They share data only through the saved snapshot ([ADR 0017](0017-snapshot-saved-on-disk.md)).
- `mcp` adds about 17 packages to the install.
- Prompt injection through advisory text is reduced, not eliminated.
- Dismissing alerts or opening fixes stays out of scope: it needs a write token and a new ADR.
