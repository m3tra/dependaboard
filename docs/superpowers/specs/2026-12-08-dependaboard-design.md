# dependaboard: design (v1)

## Context
Personal GitHub accounts get no Security Overview, and GitHub has no user-level Dependabot alerts endpoint (only org and enterprise ones). The user wants one place to see open Dependabot alerts across all their personal repos during an occasional check-in (roughly weekly), then go fix things on GitHub. The repo is a fresh `uv` scaffold (Python 3.12, no deps, entry point `dependaboard:main` in `src/dependaboard/__init__.py`, empty README).

The user's bar: simple, but **built right**:
- server logging
- strictly read-only
- defensive code
- ruff and ty in a pre-commit hook
- at least 80% coverage with branch coverage on, from meaningful tests
- OWASP Top 10 kept in mind throughout

Next step after approval:
1. Copy this design to `docs/superpowers/specs/2026-12-08-dependaboard-design.md`.
2. Run superpowers:writing-plans to produce the task plan.
3. Build test-first.

## Goals
- Run `dependaboard` → a local web app starts and the browser opens to a dashboard of all **open** Dependabot alerts across repos the user **owns**.
- Sort and filter by severity, repo, and ecosystem. Each alert links to its GitHub page.
- Clearly list repos where alerts are turned off or fetching failed. One bad repo never breaks the page.

## Non-goals (v1)
- Any write to GitHub (dismiss, reopen, fix PRs).
- Hosting or remote access, scheduled refresh, history or trends, notifications.
- Org repos or repos where the user is only a collaborator.

## Anti-goals
- Token leaks: the token is never logged, rendered, or written to disk.
- Reachable from anything but localhost.
- Heavy frontend: no JS framework or build step. The only JS is one vendored, hash-pinned Chart.js file plus a small first-party `charts.js` (added 2026-12-08).
- Tests that only chase coverage.

## Approaches considered
| Option | Trade-off | Verdict |
|---|---|---|
| Terminal table (rich) | Least code; no interactive sort/filter | Not picked |
| Static HTML report | No server, sort/filter in browser JS | Not picked |
| **Local web app** | A server process, but room for actions later | **User's pick** |

## Design

### Stack
- **Runtime:** FastAPI + uvicorn + Jinja2 for server-rendered HTML, httpx `AsyncClient` for the GitHub API, argparse for the CLI, stdlib `logging`.
- **Dev:** pytest, pytest-asyncio, pytest-cov, respx (httpx mocks), ruff, ty, pre-commit.

### Read-only, enforced in code
- The GitHub client wrapper (`github.py`) exposes only a private `_get()`. No other HTTP verb exists in the codebase.
- A test asserts that every recorded outbound request is a GET.
- App routes: `GET /` and `POST /refresh`. Refresh only re-reads from GitHub.

### Auth: least privilege first
1. The `GITHUB_TOKEN` env var comes first. The README recommends a fine-grained PAT with **Dependabot alerts: read** and **Metadata: read**, set to all repos.
2. If it's not set, read `GITHUB_TOKEN` from a `.env` file (added 2026-12-08 at the user's request):
   - Default path is `./.env` in the current directory; `--env-file PATH` overrides it.
   - Parsed with python-dotenv `dotenv_values()`, which does **not** modify `os.environ`, so the token never reaches child processes.
   - A missing file is skipped silently. An unreadable or invalid file logs a WARNING that names only the path, never the contents.
   - `.env` and `.env.*` are in `.gitignore`.
3. If neither is set, fall back to `gh auth token`:
   - Run it with an argument list, `shell=False`, a timeout, and stdout captured.
   - Log a **warning** that this token is broader than needed.
4. If none works, exit non-zero with a clear message.

The token lives in memory only. A logging `Filter` redacts the token value from every log record, as a second line of defense.

### Data fetch (`github.py`)
1. `GET /user/repos?affiliation=owner&per_page=100`, paginated via the `Link` header. Drop forks and archived repos unless flags say otherwise.
2. For each repo, `GET /repos/{owner}/{repo}/dependabot/alerts?state=open&per_page=100`, paginated.
   - Requests run concurrently through `asyncio.gather`, capped by a semaphore of 8.
   - Each repo is wrapped so one failure can't cancel the rest.
3. Each repo gets a status:

| Status | When |
|---|---|
| `ok` | 0 or more alerts fetched |
| `alerts_disabled` | 403 whose body says Dependabot alerts are disabled |
| `forbidden` | Any other 403, such as a scope problem. The UI hint: fine-grained PAT, or `gh auth refresh -s security_events` |
| `rate_limited` | 403/429 with `X-RateLimit-Remaining: 0`. Stop issuing requests. No retry storms. |
| `error` | 404, 5xx, timeout, or bad JSON. A generic message is stored; the details go to the logs. |

### Defensive rules
These cover OWASP A10 (SSRF) and A03 (Injection):
- **Fixed base URL:** `https://api.github.com`, with TLS verification on (the httpx default).
- **Pagination:** follow a `Link: next` URL only if its scheme is `https` and its host is `api.github.com`. Hard cap of 50 pages per listing.
- **Repo names:** owner and name must match `^[A-Za-z0-9_.-]{1,100}$` before they go into a URL path. Repos that don't match are skipped and logged.
- **Limits:** every request has a timeout (connect 5s, read 15s), and the client is created with explicit limits.
- **Parsing:** API JSON goes through tolerant parsers (`.get()`, type checks). A malformed alert is skipped and logged; it doesn't crash the repo.
- **Alert links:** the `html_url` is rendered only if it starts with `https://github.com/`. Anything else is dropped, which blocks `javascript:` links.
- **Required headers:** `Accept: application/vnd.github+json`, `X-GitHub-Api-Version`, `User-Agent: dependaboard`.

### Models (`models.py`)
- Frozen dataclass `Alert`: repo, number, package, ecosystem, severity (enum), summary, ghsa_id, manifest_path, created_at, patched_version (optional), html_url (optional).
- Frozen dataclass `RepoResult`: repo, status (enum), alerts, message.
- Dataclass `Snapshot`: list of `RepoResult`, plus fetched_at.

### Caching
- The app holds one in-memory `Snapshot`, guarded by an `asyncio.Lock` so concurrent refreshes collapse into one.
- The first `GET /` fetches the snapshot; later loads reuse it.
- `POST /refresh` fetches again, then answers 303 → `/`.

### View logic (`view.py`, pure functions)
- `filter_alerts(...)`, `sort_alerts(...)`, `severity_counts(...)`.
- Default sort: severity (critical→low), then oldest first.
- Query params are **allow-listed**:

| Param | Accepted values |
|---|---|
| severity | Severity enum |
| sort key | Fixed set |
| direction | `asc` / `desc` |
| repo, ecosystem | Must be among the values present in the snapshot |

Unknown values are ignored; they never error or get reflected back.

### HTTP hardening (`app.py`)
Built as `create_app(fetcher, settings)`, which makes it testable with a stub fetcher. The OWASP categories each rule addresses are in brackets.

- **Localhost only.** Bind `127.0.0.1` only. `TrustedHostMiddleware` allows only `localhost` and `127.0.0.1`, which defends against DNS rebinding. [A01, A05]
- **CSRF on `POST /refresh`.** Reject with 403 unless `Origin` (or `Referer`) is the app's own origin, or `Sec-Fetch-Site` is `same-origin`. [A01]
- **No auto docs.** `docs_url`, `redoc_url` and `openapi_url` are set to None. [A05]
- **Security headers middleware.** [A05]
  - CSP `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: no-referrer`
  - `Cache-Control: no-store`
- **No inline CSS.** Styles live in one static CSS file, so the CSP needs no `unsafe-inline`.
- **Autoescaping.** Jinja2 autoescape is explicitly on, and there is no `|safe` anywhere. [A03]
- **Generic errors.** The exception handler returns a generic 500 page and logs the traceback server-side. No debug mode. [A05, A09]
- **Request logging.** Middleware logs method, path, status, and duration. The query string isn't logged. [A09]

### Charts (added 2026-12-08 at the user's request)
- **Charts:**
  - alerts by severity
  - alerts per repo, stacked by severity (top 15 repos, the rest grouped as "Other")
  - alerts per ecosystem
  - alerts by age bucket: `<7d`, `7–30d`, `30–90d`, `>90d`
- All four follow the active filters.
- **Library:** Chart.js 4.x, vendored at `static/vendor/chart.umd.min.js` and served same-origin. Its version and SHA-256 are pinned by a test. Dependabot can't update a vendored file, so the README documents the manual update step.
- **Data passing:** the server computes the chart data in a pure `view.chart_data(...)`. The template embeds it as `<script type="application/json" id="chart-data">{{ data|tojson }}</script>`, which is a data block and never runs. First-party `static/charts.js` reads it with `JSON.parse(el.textContent)` and draws the charts.
- **CSP:** gains `script-src 'self'`. Still no inline scripts, no `unsafe-eval`, and no `innerHTML`. Chart.js draws its labels on a canvas, so repo names can't inject markup.
- **Without JS:** the table and severity counts still work.

### Logging
- **Setup:** `logging.basicConfig`-style setup in the CLI.
- **Levels:** `--log-level` (default INFO), applied to both app and uvicorn loggers.
- **Format:** `%(asctime)s %(levelname)s %(name)s: %(message)s`, plus the token-redaction filter.
- **What gets logged:**
  - startup config (no secrets)
  - fetch start and end, with repo and alert counts and duration
  - per-repo non-ok status at WARNING
  - rate-limit remaining at DEBUG
  - unexpected exceptions with a traceback

### CLI (`cli.py`, wired from `dependaboard:main`)
- Usage: `dependaboard [--port 8000] [--no-browser] [--include-forks] [--include-archived] [--log-level INFO]`
- Validates the port range, resolves the token, then starts uvicorn on 127.0.0.1 and opens the browser.

### Page (`templates/index.html`, `static/style.css`)
```
dependaboard            fetched 3m ago  [Refresh]
Critical 1 | High 4 | Medium 5 | Low 2   (12 open, 5 repos)
Filter: [severity v] [repo v] [ecosystem v] [Apply]
SEV ^  REPO      PACKAGE   ECO  AGE  FIXED IN  SUMMARY
crit   api-svc   requests  pip  40d  2.32.0    ...  -> GitHub
...
Alerts off: old-blog, scratch    Problems: foo (forbidden: token scope)
```

### Quality tooling (`pyproject.toml`, `.pre-commit-config.yaml`)
- **Ruff:**
  - Rules: E, F, I, B, UP, S (bandit/security), SIM, RUF, PT.
  - Allow `S101` (assert) in tests.
  - Format with `ruff format`.
- **ty:**
  - `[tool.ty]` config.
  - Run in a local pre-commit hook: `uv run ty check`.
- **pre-commit:**
  - `astral-sh/ruff-pre-commit` hooks: `ruff-check --fix`, then `ruff-format`.
  - Local `ty` hook.
  - Revs pinned. [A08]
- **Coverage:** `[tool.coverage.run] branch = true, source = ["dependaboard"]` and `[tool.coverage.report] fail_under = 80, show_missing = true`.
  - `--cov` is **not** in pytest addopts. That keeps single-file test runs possible (user preference).
  - The full gate is run as `uv run pytest --cov`.
- **Dependencies:** pinned through `uv.lock`. Turn on Dependabot for this repo too. [A06, A08]

### Test strategy (robust, behavior-focused)
- **`github.py`** (respx):
  - pagination across pages
  - an off-host `Link` header is refused
  - the page cap holds
  - each status case maps to the right status: 200 empty and populated, 403 disabled, 403 scope, rate-limited, 404, 5xx, timeout, bad JSON
  - a malformed alert is skipped while the others survive
  - a bad repo name is skipped
  - one repo failing doesn't affect the others
  - all outbound requests are GET
- **`auth.py`:**
  - env var beats gh
  - gh fallback logs a warning
  - gh missing, a gh timeout, or a gh non-zero exit gives a clear error
  - the token never appears in captured logs
- **`view.py`:**
  - every filter combination
  - sort order, including ties and None values
  - unknown params are ignored
  - counts
- **`app.py`** (TestClient + stub fetcher):
  - the page renders the data, the empty state, and the alerts-off and problems lists
  - the snapshot is cached across loads
  - refresh refetches
  - **Security:**
    - an XSS payload in an alert summary is escaped
    - a `javascript:` URL is not rendered
    - a bad Host gives 400
    - a cross-origin refresh gives 403
    - security headers are present
    - `/docs` and `/openapi.json` return 404
    - the 500 page leaks nothing
- **`cli.py`:** argument parsing, port validation, and that uvicorn is called with host 127.0.0.1 (patched).

### Files
- `src/dependaboard/` holds `__init__.py`, `cli.py`, `auth.py`, `logging_setup.py`, `github.py`, `models.py`, `view.py`, `app.py`, `templates/index.html`, and `static/style.css`
- `tests/` has one test module per source module, plus `conftest.py` with fixtures (sample alert JSON)
- At the root:
  - `pyproject.toml` gets deps, a dev group, and the ruff, ty, coverage and pytest config
  - `.pre-commit-config.yaml`
  - `.github/dependabot.yml`
  - `README.md` covers setup, the token, and usage
- `docs/`:
  - `adr/0001-local-web-app-read-only.md`
  - `adr/0002-security-posture.md`
  - specs

## Left to the builder
- Exact CSS and markup.
- Pagination helper shape.
- Whether to show a "repos with 0 alerts" count or list.

## Verification
- `uv run pre-commit run --all-files`: ruff and ty are clean.
- `uv run pytest --cov`: all tests pass, and branch coverage is at least 80%.
- **Manual:** run `uv run dependaboard` with a fine-grained read-only PAT.
  - The page loads, and the counts match GitHub's Security tab for one or two repos.
  - Filters and sort work, and links open the right alerts.
  - A repo with alerts turned off is listed under "Alerts off".
  - The logs show the fetch summary with no token in them.
- **Manual security spot-checks:**
  - `curl -H "Host: evil.com" http://127.0.0.1:8000/` → 400
  - `curl -X POST -H "Origin: http://evil.com" http://127.0.0.1:8000/refresh` → 403
  - the response headers include the CSP
