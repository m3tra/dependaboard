# TODO

Deferred review items (all low severity) and v2 ideas. Items cite symbols, not line numbers, since those drift.

## Tests
- `test_parse_alert_failure_logs_warning_without_payload` (`tests/test_models.py`): the `"7" in caplog.text` assertion is near-vacuous; assert the full message. No test covers the `number=True` guard in `models.parse_alert` (only `"1"` is tested).
- `tests/test_github.py`: tz-aware `fetched_at` is asserted only in the no-repos test.
- `tests/test_app.py`: security headers are not asserted on 303 (`test_refresh_refetches_and_redirects`) and 405 (`test_get_refresh_not_allowed`) responses.
- `tests/test_charts.py`: the chart token test is substring-only.
- `tests/test_style.py`: the dark "unknown" badge sits at exactly 4.5:1 contrast (passes AA, no margin).

## Logging
- `RedactingFilter.filter`: the fallback `str(record.msg)` can itself raise if `__str__` raises.
- `RedactingFilter.filter`: `formatException` is unguarded although the docs say the filter never raises.
- `RedactingFilter._redact`: redaction matches the literal token only, not encoded forms (URL-encoded, base64).
- `RedactingFilter.filter`: setting `record.args = None` affects other handlers that read args (none today).

## GitHub client
- `github.py` (`retry-after` check): any 403 with `retry-after` sets a sticky `rate_limited` that halts the whole run. GitHub uses it for secondary limits, so this is accepted.

## App and templates
- `SnapshotCache.refresh` (`app.py`): after a failed fetch, queued refresh waiters retry one by one (harmless locally).
- `index.html` header: the "UTC" label assumes `fetched_at` is UTC (true today).
- `models.safe_github_url` accepts odd paths under `https://github.com/` (link target only). Templates trust the model's sanitized `html_url`.
- `app.py` `ALLOWED_HOSTS` and `Settings.allowed_origins` assume a port above 1023; a portless origin (port 80) is not handled. The CLI forbids ports below 1024.

## CLI
- `cli.py` (`threading.Timer` + `webbrowser.open`): the browser opens after 1 s even if uvicorn fails to bind. See [troubleshooting](wiki/troubleshooting.md).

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
- The `127.0.0.1` and API host literals are duplicated across modules (`app.py` `ALLOWED_HOSTS` and `Settings.allowed_origins`, `cli.py` `HOST`, `github.py` `API_BASE`/`API_HOST`).
- Starlette's TestClient emits a deprecation warning about httpx usage, so test output isn't pristine.
- Charts show filtered data while tiles and chips show snapshot totals; consider a caption if confusing.
- No favicon; browsers log a harmless `/favicon.ico` 404.

## v2 ideas
- Show which alerts had a failed Dependabot fix-PR attempt, plus how long ago. GraphQL `RepositoryVulnerabilityAlert.dependabotUpdate { error { title body errorType } }` has the failure but no timestamp, so "how long ago" is unavailable. GraphQL is POST-only, so this needs a new ADR relaxing ADR 0001's GET-only rule (read-only queries, no mutations).
- Dismiss action (needs a write token and a new ADR; v1 is read-only per ADR 0001).
- Trend history: persist snapshots and chart alert counts over time.
- Organization repos and repos where the user is a collaborator.
