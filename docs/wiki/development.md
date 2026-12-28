# Development

## Commands

```bash
uv sync
uv run pre-commit install
uv run pytest --cov                 # full run, branch coverage, fails under 80%
uv run pytest tests/test_view.py    # one file while iterating
uv run ruff check --fix && uv run ruff format
uv run ty check
```

Run only the affected test files while working; run the full suite before committing.

## Gates

See ADR 0005 and the [quality checklist](../quality-checklist.md). Pre-commit runs ruff check (with fix), ruff format and ty.

## Tests

- `respx` mocks GitHub; `create_app` takes a stub fetcher; `SnapshotCache` and `view` are pure or injectable, so no network is needed.
- `tests/conftest.py` restores logger levels between tests (uses `setLevel` so the logger cache is cleared).
- Work test-first (TDD). Tests assert behavior, not just coverage.

## Ecosystem logos

`static/vendor/logos.svg` holds one `<symbol>` per ecosystem, named as in Dependabot alerts. The shapes are from [Simple Icons](https://simpleicons.org/) 16.42.0 (CC0; the logos are their owners' trademarks), with `pip` using Python's, `pub` Dart's and `erlang` Erlang's. The colors are close to each brand's own, adjusted to a contrast of at least 3:1 on both themes (`tests/test_logos.py`). To add one, copy its path into a new symbol, set its `fill` and add the name to the `eco` macro in `index.html`; other ecosystems show only their name. In the ecosystem filter the logos need a browser with stylable selects (`appearance: base-select`, Chrome and Edge 135+); elsewhere the list is plain text.

## Updating Chart.js

1. Download the new `chart.umd.min.js` and replace `src/dependaboard/static/vendor/chart.umd.min.js`.
2. Update `static/vendor/CHARTJS_VERSION`: line 1 version, line 2 `sha512-` SRI.
3. Update `CHARTJS_SHA256` in `tests/test_charts.py`.
4. `uv run pytest tests/test_charts.py`.

## Dependencies

`uv.lock` is committed. Dependabot (uv, pre-commit and github-actions, weekly) opens update PRs. CI (`.github/workflows/ci.yml`) runs ruff, ty and `pytest --cov` on every push to main and every PR.
