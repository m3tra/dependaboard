# 0020. Search packages in SBOMs

## Status
Accepted. Extends [0002](0002-security-posture.md) and [0017](0017-snapshot-saved-on-disk.md).

## Context
The search only covered open alerts. "Which repos use this package?" matters before Dependabot raises an alert, and for repos without one.

## Decision
- Packages come from GitHub's SBOM export of the dependency graph. The one-call endpoint is closing down, so the app uses the report flow: `generate-report`, poll `fetch-report`, then download from the signed URL it redirects to.
- All requests are GET. `generate-report` starts a temporary job at GitHub and changes nothing in the repo.
- The download host is not GitHub's API, so it gets a separate client without the token. The host must be on an allow-list, redirects are not followed, the size is capped and the signed URL is never logged. The report URL must be a `fetch-report` path on `api.github.com`, because that request carries the token.
- Matches are shown in their own section, not as alert rows: most have no alert. Every word must be in the package name or version. Only the repository and ecosystem filters apply.
- SBOMs load in the background after the alerts, 4 repos at a time, and are kept for 24 hours in `~/.cache/dependaboard/sbom.json`. Failures are retried after an hour and keep earlier data. Only names, versions and ecosystems are stored.
- Gaps are always shown (still loading, unavailable, not updated), so "not found" is never mistaken for "not used".

## Consequences
- Private repos need the optional **Contents: Read-only** permission. Repos with the dependency graph off have no SBOM; GitHub answers 404 for both.
- GitHub allows 100 reports a minute. With more repos than that, the rest are retried an hour later.
- **Refresh** does not reload SBOMs. MCP tools do not expose them.
- If GitHub moves the downloads to another host, SBOMs become unavailable until the allow-list is updated.
