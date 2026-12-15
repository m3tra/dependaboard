# 0001. Local, read-only web app

## Status
Accepted. Amended by [0010](0010-read-only-graphql.md) , [0016](0016-cache-expiry-and-refresh-limit.md) and [0017](0017-snapshot-saved-on-disk.md); extended by [0015](0015-mcp-server.md).

## Context
The user wants one view of Dependabot alerts across all owned repos, with sorting, filtering and charts. Options: a terminal table, a static HTML report, or a local web app.

## Decision
- A local FastAPI web app bound to 127.0.0.1, server-rendered with Jinja2.
- Read-only in v1: no write to GitHub.
- State is one in-memory `Snapshot`, fetched on first load and on the Refresh button (`POST /refresh`, 303 back to `/`). No database, no background polling.
- Charts are drawn by vendored Chart.js under `script-src 'self'` (see ADR 0004).

## Consequences
- Filtering, sorting and Refresh are interactive, which a static report cannot do.
- A server process and a small attack surface exist, handled in ADR 0002.
- Data is lost on exit and there is no history (a v2 idea in the TODO).
- Without a write token the blast radius of a leak is read access only.
