# TODO

Deferred review items (all low severity) and v2 ideas. Items cite symbols, not line numbers, since those drift.

## Logging
- `RedactingFormatter` does not match base64 of the token at other alignments (token embedded after a prefix, e.g. `user:token` basic auth). The token is never sent in such a form by this app.

## Refresh and coverage
- Legacy blocking `POST /refresh` (the no-JS fallback) never updates the `SnapshotCache` status state, so `/refresh/status` can read stale `idle`/`done`.
- The very first page load blocks on the fetch and shows no progress; only the Refresh button is dynamic.
- No cancel button for a running refresh.
- The problems panel shows a "Settings" link for `error` and `rate_limited` repos too (product call; fine for now).

## Static assets
- `static/vendor/chart.umd.min.js` (last line): the `sourceMappingURL` comment causes a 404 in devtools. The vendored file is kept unmodified on purpose.

## Misc
- The Apply form's Direction select defaults to Descending, so a fresh Package or Repo sort via Apply runs Z to A. Header links start text columns ascending.
- An unhandled 500 is logged 3 times (request log, `log.exception`, uvicorn).
- `.github/dependabot.yml` has no `pre-commit` ecosystem entry, and the `github-actions` entry has no workflows yet.
- Starlette's TestClient emits a deprecation warning about httpx usage, so test output isn't pristine.
- Charts show filtered data while tiles and chips show snapshot totals; consider a caption if confusing.
- No favicon; browsers log a harmless `/favicon.ico` 404.

## v2 ideas
- Show which alerts had a failed Dependabot fix-PR attempt, plus how long ago. GraphQL `RepositoryVulnerabilityAlert.dependabotUpdate { error { title body errorType } }` has the failure but no timestamp, so "how long ago" is unavailable. GraphQL is POST-only, so this needs a new ADR relaxing ADR 0001's GET-only rule (read-only queries, no mutations).
- Dismiss action (needs a write token and a new ADR; v1 is read-only per ADR 0001).
- Trend history: persist snapshots and chart alert counts over time.
- Organization repos and repos where the user is a collaborator.
