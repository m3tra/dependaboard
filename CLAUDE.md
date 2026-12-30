# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

dependaboard: a local, read-only FastAPI dashboard of open Dependabot alerts across the user's own GitHub repos. Python 3.12, managed with uv. User docs: [README.md](README.md). Developer knowledge base: [docs/README.md](docs/README.md) (wiki, ADRs, glossary, TODO).

## Commands

```bash
uv sync
uv run pre-commit install
uv run pytest tests/test_view.py                 # one file while iterating
uv run pytest tests/test_view.py::test_name      # one test
uv run pytest --cov                              # full gate: branch coverage, fails under 80%
uv run pytest tests/e2e                          # browser tests; skipped by the runs above
uv run ruff check --fix && uv run ruff format
uv run ty check
uv run dependaboard --no-browser                 # sign in on the page, or set GITHUB_TOKEN
zizmor .github --persona auditor                 # workflow lint; must stay clean
```

CI (`.github/workflows/ci.yml`) runs ruff, ty, `pytest --cov` and the browser tests; `zizmor.yml` runs on `.github/` changes. Actions are pinned to commit SHAs and Dependabot has a 7-day cooldown, both enforced by zizmor.

## Architecture

Request path: `cli.main` resolves the token or the saved sign-in into an `Access` (ADR 0026), builds a fetcher (`github.make_fetcher`), then `app.create_app(fetcher, ...)` (or, for `dependaboard mcp`, `mcp_server.create_mcp_server` on stdio), served by `server.GracefulServer` (a `uvicorn.Server` that cancels the in-flight fetch on shutdown). `cache.SnapshotCache` holds one in-memory `Snapshot`, expires it after 5 minutes, limits refreshes to one a minute (ADR 0016) and shares a single fetch task across first load, `POST /refresh`, and the progress/cancel endpoints. `store.SnapshotStore` saves the latest snapshot in `~/.cache/dependaboard/`, so restarts reuse it (ADR 0017); tests must pass `tmp_path`, never the real file (nor the real `login.json`). Full diagrams: [docs/wiki/architecture.md](docs/wiki/architecture.md).

Layering: `view.py`, `models.py`, `seen.py`, `sbom.py`, `fix_command.py` and `wording.py` are pure and import nothing from the rest (only each other). `app` and `mcp_server` use `cache`, `view`, `models`, `fix_command`, `wording` and `github`, never each other. `cli` wires everything.

Non-obvious rules that span files:

- **Read-only is enforced in code and tests.** `GitHubClient._request` is the only HTTP path that carries the token to the API; `sbom_fetch._download` gets signed SBOM reports without it (ADR 0020). REST GET is the source of truth. The single GraphQL call posts the constant `FIX_QUERY` (a query, never a mutation) to enrich alerts with failed-fix status. GraphQL is best effort: any failure leaves that repo's alerts at `FixStatus.UNKNOWN` and never fails the repo. The trend chart's closed-alert history is a second best-effort REST GET per repo (`state=fixed,dismissed,auto_dismissed`, ADR 0011): failure (or a listing cut short by the page cap) sets `closed_ok=False` and never fails the repo; its rate limit uses its own `closed_rate_limited` flag. Each limit hit is also recorded as a `RateLimit` on the snapshot and shown as a banner (ADR 0012). GraphQL rate limits use their own `graphql_rate_limited` flag so REST data is never hidden (ADR 0010).
- **One bad repo never breaks the page.** `fetch_repo_alerts` never raises; a repo gets a `RepoStatus`. Only a failure listing repos fails the whole page (`FetchError` becomes a 502 `error.html`).
- **API JSON is untrusted.** Parsers in `models.py` are tolerant and allow-list scope, relationship, EPSS (GitHub sends a 0-1 fraction, stored as percent) and CVSS. Fix-failure titles are stripped of control/format characters and capped at 200 chars. Links go through `safe_github_url`; repo names must match a strict regex before entering a URL path.
- **Filtering and sorting are server-side GET links**, not JS. Query params are allow-listed in `view.parse_view_params`; unknown values are ignored. Sorting is done only by header links. `dev=0` / `transitive=0` hide those alerts, and only an exact `0` hides.
- **Strict CSP, no inline anything.** Styles are in `static/style.css`, charts in `static/charts.js` (vendored, hash-pinned Chart.js). No `style=` attributes, no `|safe`, autoescape on. `tests/test_style.py` and `tests/test_app.py` guard this. `POST` routes check Origin/Sec-Fetch-Site; Host is restricted to localhost.
- **MCP tools are read-only and never hide gaps.** Every result carries `data` (freshness, completeness, problem repos); unknown filter values are errors, unlike the web page; GitHub text goes through `clean_text` and a length cap. stdout is protocol-only: never print (ADR 0015).
- **Fix commands end up in a terminal.** `fix_command.py` builds them only from text matching strict patterns, otherwise there is no command or version to copy; try a new tool's command for real before adding it (ADRs 0022, 0023).
- **Token handling.** `GITHUB_TOKEN` from env, a `.env` file or `~/.config/dependaboard/.env` (never loaded into `os.environ`) wins; else the sign-in in `~/.config/dependaboard/login.json`. Every token, renewal key and device code goes to `RedactingFormatter.add_secret` first. Never print one in checks or tests; the browser only ever gets the user code.
- **The sign-in is shared by processes.** `LoginAccess` reads the file at each use; a renewal key works once, so a refused one is only final after looking for keys another process saved. `SetupNeeded` (sign in, ended, choose repos) drops old alerts instead of serving them, and the caches drop their data when `Access.key()` changes. Login POSTs go only to the two fixed addresses in `github_login.py`, without a client secret.
- **An unhandled error logs one traceback.** `_App.__call__` swallows Starlette's re-raise after the 500 handler logged it; `_mark_traceback_logged` stops double logging of exceptions the fetch task already logged.

## Conventions

- Test-first; tests assert behavior and are mutation-checked, not written to chase coverage. Mock GitHub with `respx`; every GraphQL-touching test needs a GraphQL route, or the broad `except` in `_enrich` silently yields `UNKNOWN`.
- Browser tests (`tests/e2e/`, ADR 0027) run the real `cli.main` with GitHub faked in `serve.py`; a new GitHub request needs an answer there. Run them after changes to templates, CSS, JS, the sign-in or `cli.py`.
- `configure_logging` clears root handlers, so tests that need `main()` logs use `capsys`, not `caplog`.
- Quality bar is [docs/quality-checklist.md](docs/quality-checklist.md): ruff (broad rule set incl. S, TRY, PL, ERA), ty, no `# type: ignore`, imports at file top. Pre-commit runs ruff and ty.
- Docs describe built behavior only. Change behavior, flags or messages: update the matching wiki page in the same commit. Significant decision: new ADR in `docs/adr/` (supersede, don't rewrite). Deferred work goes in `docs/TODO.md`.
- Updating vendored Chart.js is manual (Dependabot can't): see [docs/wiki/development.md](docs/wiki/development.md).
- Known limit: CTRL_BREAK on Windows exits with code 3 (uvicorn re-raises SIGBREAK).
