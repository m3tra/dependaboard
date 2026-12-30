# dependaboard docs

Knowledge base for the developer and for agents. Start here.

| Where | What |
|---|---|
| [wiki/architecture.md](wiki/architecture.md) | Module map, request and fetch flows, snapshot cache |
| [wiki/mcp-server.md](wiki/mcp-server.md) | MCP server for agents: tools, data status, limits |
| [wiki/setup-and-tokens.md](wiki/setup-and-tokens.md) | Install, sign in with GitHub, or use a token (fine-grained PAT, `.env`, per-user env file) |
| [wiki/development.md](wiki/development.md) | Pre-commit, tests, coverage gate, the GitHub App, updating Chart.js |
| [wiki/security-model.md](wiki/security-model.md) | Threat model summary |
| [wiki/troubleshooting.md](wiki/troubleshooting.md) | Per-status meanings and fixes |
| [adr/](adr/README.md) | Architecture decision records |
| [quality-checklist.md](quality-checklist.md) | Checklist every change must meet |
| [glossary.md](glossary.md) | Domain terms |
| [references.md](references.md) | Official external sources |
| [TODO.md](TODO.md) | Deferred items and v2 ideas |
| [superpowers/](superpowers/) | Original design spec and implementation plan |

## Keeping docs current

- Change behavior, flags, statuses or messages: update the matching wiki page in the same commit.
- Make a significant decision or reverse one: add an ADR (never rewrite history; supersede the old one).
- Add a term the UI or logs expose: add it to the glossary.
- Finish or discover a deferred item: update `TODO.md`.
- Never describe planned behavior as built. Docs describe the code on the branch.
