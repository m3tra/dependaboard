# 0028. Hide alerts without a fix, group alerts by pull request

## Status
Accepted. Amends [0018](0018-next-action-and-package-groups.md) and [0025](0025-table-first-page.md).

## Context
An alert without a patched version leaves nothing to do but wait, yet it stood among the alerts that can be fixed. One Dependabot pull request can fix several alerts, and each was listed on its own, as if each needed its own work.

## Decision
- "Fix available only" is a filter that is on at first. `nofix=1` turns it off. It is the only filter that hides alerts by default, so the page says what it leaves out: the heading still counts every open alert, the "No fix yet" tab keeps its number and opens them, and an empty list says how many are hidden.
- The trend chart ignores it, because closed alerts are stored without their patched version, and says so when it matters.
- The MCP tools do not have it: they never hide gaps ([0015](0015-mcp-server.md)).
- In the Alerts view, alerts with the same open pull request stand together. The worst one is placed by the chosen order, the others follow it, indented and always visible.
- Rejected: a closed row to open, as for packages (hides alerts behind a click), and grouping in the Packages view too (two levels in one table).

## Consequences
- A new critical alert without a fix is not in the list at first, only in the heading and on its tab.
- The order of a column is broken inside a group, on purpose.
- Alerts whose pull request cannot be read are not grouped.
