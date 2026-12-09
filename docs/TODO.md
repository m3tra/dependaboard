# TODO

Deferred review items (all low severity) and v2 ideas. Items cite symbols, not line numbers, since those drift.

## Logging
- `RedactingFormatter` does not match base64 of the token at other alignments (token embedded after a prefix, e.g. `user:token` basic auth). The token is never sent in such a form by this app.

## Static assets
- `static/vendor/chart.umd.min.js` (last line): the `sourceMappingURL` comment causes a 404 in devtools. The vendored file is kept unmodified on purpose.

## Misc
- Starlette's TestClient emits a deprecation warning ("install `httpx2` instead"), so test output isn't pristine.
- No favicon; browsers log a harmless `/favicon.ico` 404.

## v2 ideas
- Reachability: REST alerts now carry a `reachability` verdict (is a vulnerable function reachable from the repo's code). Show it as another risk signal. GitHub exposes no timestamp for failed Dependabot fixes, so "how long ago" stays unavailable.
- Dismiss action (needs a write token and a new ADR; v1 is read-only per ADR 0001).
- Trend history: persist snapshots and chart alert counts over time.
- Organization repos and repos where the user is a collaborator.
