# Architecture decision records

Each ADR: Context, Decision, Consequences, Status. One page at most. Supersede, never rewrite.

## Template

```markdown
# NNNN. Title

## Status
Accepted | Superseded by NNNN

## Context
What forces led to this?

## Decision
What we do.

## Consequences
Trade-offs, follow-ups.
```

## Index

| # | Title | Status |
|---|---|---|
| [0001](0001-local-web-app-read-only.md) | Local, read-only web app | Accepted |
| [0002](0002-security-posture.md) | Security posture | Accepted |
| [0003](0003-token-sources-env-dotenv-gh.md) | Token sources: env, .env, gh | Superseded by 0014 |
| [0004](0004-charts-vendored-chartjs.md) | Charts via vendored Chart.js | Accepted |
| [0005](0005-quality-gates-ruff-ty-coverage.md) | Quality gates | Accepted |
| [0006](0006-ui-dark-console-overview.md) | Dark console UI with overview layout | Accepted |
| [0007](0007-dependabot-coverage-panel.md) | Dependabot coverage panel | Accepted |
| [0008](0008-refresh-progress-polling.md) | Refresh progress via polling | Accepted |
| [0009](0009-first-load-progress-and-cancel.md) | First-load progress, cancel, one shared fetch | Accepted |
| [0010](0010-read-only-graphql.md) | Read-only GraphQL for fix status | Accepted |
| [0011](0011-closed-alert-history.md) | Closed-alert history for the trend chart | Accepted |
| [0012](0012-rate-limit-banner.md) | Rate-limit banner | Accepted |
| [0013](0013-dynamic-filtering.md) | Dynamic filtering without reload | Accepted |
| [0014](0014-per-user-env-file.md) | Token sources: add a per-user env file | Superseded by [0026](0026-sign-in-with-github.md) |
| [0015](0015-mcp-server.md) | MCP server over stdio | Accepted |
| [0016](0016-cache-expiry-and-refresh-limit.md) | Cache expiry and refresh limit | Accepted |
| [0017](0017-snapshot-saved-on-disk.md) | Last snapshot saved on disk | Accepted |
| [0018](0018-next-action-and-package-groups.md) | Next action and package groups | Accepted |
| [0019](0019-seen-alerts.md) | New alerts since the last "Mark as seen" | Accepted |
| [0020](0020-sbom-search.md) | Search packages in SBOMs | Accepted |
| [0021](0021-filter-history.md) | Filter changes in the browser history | Accepted |
| [0022](0022-fix-command.md) | Copyable fix command | Accepted |
| [0023](0023-fix-commands-for-every-ecosystem.md) | Fix commands for every Dependabot ecosystem | Accepted |
| [0024](0024-mcp-next-action-fix-search.md) | Next action, fixes and search in the MCP tools | Accepted |
| [0025](0025-table-first-page.md) | Table-first page with installed versions | Accepted |
| [0026](0026-sign-in-with-github.md) | Sign in with GitHub | Accepted |
| [0027](0027-browser-tests-with-a-made-up-github.md) | Browser tests with a made-up GitHub | Accepted |
| [0028](0028-hide-unfixed-group-pull-requests.md) | Hide alerts without a fix, group alerts by pull request | Accepted |
| [0029](0029-npm-packages-held-back.md) | Detect npm packages that another package holds back | Accepted |
| [0030](0030-commands-run-in-the-manifest-folder.md) | Fix commands run in the manifest's folder | Accepted |
