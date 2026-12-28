# 0024. Next action, fixes and search in the MCP tools

## Status
Accepted. Extends [0015](0015-mcp-server.md); amends [0018](0018-next-action-and-package-groups.md).

## Context
The web page gained a next action, a search box and copyable fixes. An agent had to work out the action from several fields, and guess the command.

## Decision
- `list_alerts` returns `next_action`, `fix_command`, `fix_note`, `fixed_package` and `cve_id`, and filters by `next_action` and `search`. `get_alert_summary` adds `by_next_action`. All of it comes from the pure functions the web page uses, so both give the same answer.
- `fix_command` keeps the rules of [0022](0022-fix-command.md) and [0023](0023-fix-commands-for-every-ecosystem.md). The server never runs it, and its instructions tell the agent to ask the user before running it.
- A command longer than the text limit is left out, not cut: part of a command can do something else.
- An unknown `next_action` or a search over 100 characters is an error. The web page ignores or shortens these, but an agent would take the result as fact.
- Left out: package groups (an agent can group the rows), new alerts (the mark belongs to the person at the browser, [0019](0019-seen-alerts.md)) and SBOM search (it needs its own background loading and gap reporting, [0020](0020-sbom-search.md)).

## Consequences
- No new API calls and no writes to GitHub.
- Each alert takes more text in the agent's context. `limit` still bounds it.
- Asking the user first is an instruction, not a control: whether an agent can run commands is up to its own setup.
