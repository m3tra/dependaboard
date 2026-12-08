# TODO

Deferred review items (all low severity) and v2 ideas. Items cite symbols, not line numbers, since those drift.

## Logging
- `RedactingFormatter` does not match base64 of the token at other alignments (token embedded after a prefix, e.g. `user:token` basic auth). The token is never sent in such a form by this app.

## Fix status and risk signals (from the final review of ADR 0010)
- `GitHubClient._post_query` still takes any query string. Drop the parameter and use `FIX_QUERY` directly, so a future caller cannot send another document.
- EPSS shows two decimals (the design said one), and `_bounded_float` accepts `-0.0`, which would render `-0.00%`.
- `_read_fix_page`: `hasNextPage` true with a missing or non-string `endCursor` stops silently. Log a warning and add a test.
- The "Fix status unavailable for N repos" notice also counts alerts that are merely absent from GraphQL (race, or past the page cap), and it hides when the filters match nothing.
- `make_fix_failure`: a whitespace-only title gives a blank tooltip, and control or bidi characters are not stripped (autoescaped, so not XSS, but they can spoof the visible text).
- Tests: no case for a duplicate alert number across GraphQL pages, and the comment in `test_malformed_nodes_skipped` is misleading.

## Static assets
- `static/vendor/chart.umd.min.js` (last line): the `sourceMappingURL` comment causes a 404 in devtools. The vendored file is kept unmodified on purpose.

## Misc
- An unhandled 500 is logged 3 times (request log, `log.exception`, uvicorn).
- `.github/dependabot.yml` has no `pre-commit` ecosystem entry, and the `github-actions` entry has no workflows yet.
- Starlette's TestClient emits a deprecation warning ("install `httpx2` instead"), so test output isn't pristine.
- Charts show filtered data (repo, ecosystem, dev and transitive checkboxes) while tiles and severity chips show snapshot totals; consider a caption if confusing.
- No favicon; browsers log a harmless `/favicon.ico` 404.

## v2 ideas
- Reachability: REST alerts now carry a `reachability` verdict (is a vulnerable function reachable from the repo's code). Show it as another risk signal. GitHub exposes no timestamp for failed Dependabot fixes, so "how long ago" stays unavailable.
- Dismiss action (needs a write token and a new ADR; v1 is read-only per ADR 0001).
- Trend history: persist snapshots and chart alert counts over time.
- Organization repos and repos where the user is a collaborator.
