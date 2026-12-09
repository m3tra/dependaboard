# 0010. Read-only GraphQL for Dependabot fix status

## Status
Accepted. Amends [0001](0001-local-web-app-read-only.md): its "read-only" rule stays, but REST GET is no longer the only way to talk to GitHub.

## Context
We want to mark alerts whose Dependabot fix attempt failed. REST alerts do not carry that. Only GraphQL does: `RepositoryVulnerabilityAlert.dependabotUpdate { error { title errorType } }`. GraphQL is POST-only, which broke the "GET only" wording in ADR 0001 and the test that enforced it.

## Decision
- REST GET stays the source of truth for repos and alerts.
- One fixed GraphQL query (`github.FIX_QUERY`) is allowed, sent only to `https://api.github.com/graphql` through `GitHubClient._post_query`, which takes only variables (no query parameter), so no other document can be sent. It is a `query`, never a `mutation`. Owner, name and cursor travel as variables; nothing is interpolated into the text.
- A test records every outbound request: each must be a GET, or a POST to `/graphql` whose body is exactly `FIX_QUERY` with only the variables `owner`, `name`, `cursor`, and no `mutation` in it.
- GraphQL is enrichment. If it fails (HTTP error, timeout, `errors`, bad shape), that repo's alerts get fix status `unknown`, shown as "?" with a page notice. REST data is never hidden.
- Only the error title is kept: control and format characters (bidi overrides, zero-width) are dropped, whitespace is collapsed, and it is cut to 200 characters. A title that is empty after cleaning becomes "Dependabot update failed". If a failure is reported on any page for a repeated alert number, it wins. The error body is never stored, rendered or logged.
- Repos with no open alerts skip the call. A GraphQL rate limit (HTTP 403/429, or HTTP 200 with an `errors` entry of type `RATE_LIMITED`) sets a separate sticky `graphql_rate_limited` flag that stops further GraphQL calls. It never sets `rate_limited`, so REST fetches for the remaining repos are unaffected.

## Consequences
- No timestamp is available for a failure, so "how long ago" is not shown.
- One extra POST per repo that has alerts.
- A fine-grained token with Dependabot alerts read access was enough in a live check; the token's exact permission set could not be inspected.
- `epss.percentage` arrives as a 0 to 1 probability, not a percent, despite its name; the parser converts it (checked against the live API).
