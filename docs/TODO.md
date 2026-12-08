# TODO

Deferred review items (all low severity) and v2 ideas. Line numbers are as of this commit.

## Tests
- `tests/test_models.py:82` the `"7" in caplog.text` assertion is near-vacuous; assert the full message. No test covers the `number=True` guard in `models.parse_alert`.
- `tests/test_github.py:413` tz-aware `fetched_at` is asserted only in the no-repos test.
- `tests/test_app.py:294` security headers are not asserted on 303 and 405 responses.
- `tests/test_charts.py:27` the `"=="` check in `charts.js` is a loose string heuristic.

## Logging
- `logging_setup.py:34` the fallback `str(record.msg)` can itself raise if `__str__` raises.
- `logging_setup.py:39` `formatException` is unguarded although the docs say the filter never raises.
- `logging_setup.py:27` redaction matches the literal token only, not encoded forms (URL-encoded, base64).
- `logging_setup.py:36` setting `record.args = None` affects other handlers that read args (none today).

## GitHub client
- `github.py:95` any 403 with `retry-after` sets a sticky `rate_limited` that halts the whole run. GitHub uses it for secondary limits, so this is accepted.

## App and templates
- `app.py:107` after a failed fetch, queued refresh waiters retry one by one (harmless locally).
- `index.html:6` the "UTC" label assumes `fetched_at` is UTC (true today).
- `models.py:107` `safe_github_url` accepts odd paths under `https://github.com/` (link target only). Templates trust the model's sanitized `html_url`.
- `app.py:31` `ALLOWED_HOSTS` and `Settings.allowed_origins` assume a port above 1023; a portless origin (port 80) is not handled. The CLI forbids ports below 1024.

## CLI
- `cli.py:75` the browser opens after 1 s even if uvicorn fails to bind. See [troubleshooting](wiki/troubleshooting.md).

## Static assets
- `static/vendor/chart.umd.min.js:14` the `sourceMappingURL` comment causes a 404 in devtools. The vendored file is kept unmodified on purpose.

## Misc
- The Apply form's Direction select defaults to Descending, so a fresh Package or Repo sort via Apply runs Z to A. Header links start text columns ascending.
- An unhandled 500 is logged 3 times (request log, `log.exception`, uvicorn).
- `.github/dependabot.yml` has no `pre-commit` ecosystem entry, and the `github-actions` entry has no workflows yet.
- The `127.0.0.1` and API host literals are duplicated across modules (`app.py:31`, `app.py:63`, `cli.py:17`, `github.py:24-25`).
- Starlette's TestClient emits a deprecation warning about httpx usage, so test output isn't pristine.
- Charts show filtered data while tiles and chips show snapshot totals; consider a caption if confusing.
- No favicon; browsers log a harmless `/favicon.ico` 404.

## v2 ideas
- Dismiss action (needs a write token and a new ADR; v1 is read-only per ADR 0001).
- Trend history: persist snapshots and chart alert counts over time.
- Organization repos and repos where the user is a collaborator.
