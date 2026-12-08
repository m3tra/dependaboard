# dependaboard v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local, read-only web dashboard that aggregates open Dependabot alerts across the user's owned GitHub repos.

**Architecture:** The CLI resolves a token, configures logging, and starts uvicorn on 127.0.0.1 serving a FastAPI app. The app holds an in-memory snapshot cache. A fetcher built on an httpx GET-only client fills the cache: it lists owned repos, then fetches each repo's alerts concurrently. Pages are rendered server-side with Jinja2 (autoescaped, no JS). Filtering and sorting are pure functions over allow-listed query params.

**Tech Stack:**
- Runtime: Python 3.12, uv, FastAPI, uvicorn, Jinja2, httpx.
- Tests: pytest, pytest-asyncio, pytest-cov, respx.
- Quality: ruff, ty, pre-commit.

**Spec:** `docs/superpowers/specs/2026-12-08-dependaboard-design.md`

## Global Constraints

- Read-only. The only outbound HTTP call is `GitHubClient._get` (GET). Never add another verb.
- Bind host is always `127.0.0.1`. Allowed Host headers: `127.0.0.1`, `localhost`.
- The token is never logged, rendered, or written to disk. Every handler on the root logger carries `RedactingFilter`.
- GitHub API:
  - base `https://api.github.com`
  - `X-GitHub-Api-Version: 2022-11-28`
  - `Accept: application/vnd.github+json`
  - `User-Agent: dependaboard`
  - timeout: connect 5s, read 15s
  - `follow_redirects=False`
- Pagination: `per_page=100`. Follow `next` only when the scheme is `https` and the host is `api.github.com`. At most 50 pages per listing.
- Concurrency: a semaphore of 8 for per-repo fetches.
- Repo owner and name must match `^[A-Za-z0-9_.-]{1,100}$`.
- Alert links are rendered only if they start with `https://github.com/`.
- CSP: `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`. Also `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`.
- FastAPI is created with `docs_url=None, redoc_url=None, openapi_url=None`, and debug off.
- Log format: `%(asctime)s %(levelname)s %(name)s: %(message)s`.
- Coverage: branch coverage on, `fail_under = 80`. `--cov` is **not** in pytest addopts. The gate is `uv run pytest --cov`.
- Tests assert behavior, never just line execution. Each test name states the behavior.
- Lint and format: `uv run ruff check --fix && uv run ruff format` in one command. Never fix lint by hand.
- Imports go at the top of each file.
- Keep `docs/` current (added 2026-12-08 at the user's request): a new architectural decision gets an ADR, a new domain term goes in the glossary, and anything deferred goes in `docs/TODO.md`. Task 10 builds the full knowledge base.
- Every task follows `docs/quality-checklist.md` (SonarQube-style rules for security, reliability, maintainability, compatibility and accessibility; added 2026-12-08 at the user's request). Implementers apply it, and reviewers verify every diff against it.
- Commits are conventional-commit style, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Account with zero repos, or every repo filtered out.** The page renders an empty state with "0 open". It is not an error (Task 7 test `test_index_empty_snapshot_shows_empty_state`, Task 4 test `test_snapshot_with_no_repos`).
2. **Alert JSON with a null `first_patched_version` or a missing summary or html_url.** The alert still shows, with "—" in place of the missing values. An unparseable `created_at` skips just that alert (Task 2 tests `test_parse_alert_optional_fields_missing`, `test_parse_alert_bad_created_at_returns_none`).
3. **Token rejected when listing repos (401).** The page shows a 502 banner with a hint, not a 500 (Task 7 test `test_index_listing_failure_shows_banner_502`).
4. **Whitespace in tokens.** A `gh` token with a trailing newline is stripped. A whitespace-only `GITHUB_TOKEN` counts as unset (Task 3 tests `test_gh_token_is_stripped`, `test_blank_env_token_falls_back_to_gh`).
5. **Rate limit hit mid-run.** The remaining repos are marked `rate_limited` without sending further requests (Task 5 test `test_rate_limit_short_circuits_remaining_repos`).

## Prerequisite (before Task 1)

The repo has no commits. With the user's OK:
1. Commit the untouched scaffold on `main` as `chore: initial uv scaffold`. That commit also includes `docs/superpowers/`.
2. Create branch `feat/v1-dashboard`. All tasks commit there.

## File Map

| File | Responsibility |
|---|---|
| `pyproject.toml` | deps, dev group, ruff/ty/pytest/coverage config |
| `.pre-commit-config.yaml` | ruff-check, ruff-format, ty hooks |
| `.github/dependabot.yml` | Dependabot for `uv` and `github-actions` ecosystems, weekly |
| `src/dependaboard/models.py` | enums, dataclasses, tolerant JSON parsers, URL guard |
| `src/dependaboard/logging_setup.py` | `RedactingFilter`, `configure_logging` |
| `src/dependaboard/auth.py` | `resolve_token`, `AuthError` |
| `src/dependaboard/github.py` | GET-only client, pagination, status classification, snapshot fetch |
| `src/dependaboard/view.py` | query param allow-listing, filter, sort, counts, age |
| `src/dependaboard/app.py` | `create_app`, `SnapshotCache`, routes, hardening middleware |
| `src/dependaboard/templates/index.html`, `error.html` | pages |
| `src/dependaboard/static/style.css` | styles (no inline CSS) |
| `src/dependaboard/cli.py` | argparse, wiring, uvicorn start |
| `src/dependaboard/__init__.py` | `main()` delegates to `cli.main` |
| `tests/conftest.py` | sample alert/repo JSON factories |
| `tests/test_<module>.py` | one per module |
| `README.md`, `docs/adr/0001-*.md`, `docs/adr/0002-*.md` | docs |

---

### Task 1: Project tooling

**Files:**
- Modify: `pyproject.toml`
- Create: `.pre-commit-config.yaml`, `.github/dependabot.yml`, `tests/__init__.py` (empty), `tests/test_smoke.py`

**Interfaces:**
- Produces: a working `uv run pytest`, `uv run pre-commit run --all-files`, and the coverage gate.

- [ ] **Step 1: Add dependencies**

Run: `uv add fastapi uvicorn jinja2 httpx && uv add --dev pytest pytest-asyncio pytest-cov respx ruff ty pre-commit`
Expected: `uv.lock` is updated and the install succeeds.

- [ ] **Step 2: Add tool config to `pyproject.toml`**
  - Set `description` to "Local read-only dashboard for Dependabot alerts across your GitHub repos".
  - `[tool.ruff]`: `target-version = "py312"`.
  - `[tool.ruff.lint]`: `select = ["E","F","I","B","UP","S","SIM","RUF","PT"]`.
  - `[tool.ruff.lint.per-file-ignores]`: `"tests/**" = ["S101","S105","S106"]`.
  - `[tool.ty.environment]`: `python-version = "3.12"`.
  - `[tool.pytest.ini_options]`: `testpaths = ["tests"]`, `asyncio_mode = "auto"`.
  - `[tool.coverage.run]`: `branch = true`, `source = ["dependaboard"]`.
  - `[tool.coverage.report]`: `fail_under = 80`, `show_missing = true`.

- [ ] **Step 3: Write `.pre-commit-config.yaml`**
  - Repo `https://github.com/astral-sh/ruff-pre-commit`, hooks `ruff-check` (args `[--fix]`) then `ruff-format`.
  - Local hook: `id: ty`, `name: ty check`, `entry: uv run ty check`, `language: system`, `types: [python]`, `pass_filenames: false`.
  - Then run `uv run pre-commit autoupdate` to pin the ruff rev to the latest tag.

- [ ] **Step 4: Write `.github/dependabot.yml`**

Version 2. Updates for `package-ecosystem: "uv"` (directory `/`) and `"github-actions"` (directory `/`), both `schedule.interval: weekly`.

- [ ] **Step 5: Write smoke test `tests/test_smoke.py::test_package_imports`**

```python
import dependaboard


def test_package_imports():
    assert callable(dependaboard.main)
```

- [ ] **Step 6: Verify the tooling**

Run: `uv run pre-commit install && uv run pre-commit run --all-files && uv run pytest`
Expected: all hooks pass, and `1 passed`.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml uv.lock .pre-commit-config.yaml .github/dependabot.yml tests/
git commit -m "chore: add deps, ruff/ty pre-commit, coverage config"
```

---

### Task 2: Models and tolerant parsers

**Files:**
- Create: `src/dependaboard/models.py`, `tests/conftest.py`, `tests/test_models.py`

**Interfaces:**
- Produces:
  - `class Severity(StrEnum)`: `CRITICAL="critical"`, `HIGH="high"`, `MEDIUM="medium"`, `LOW="low"`, `UNKNOWN="unknown"`. Property `rank -> int` (4, 3, 2, 1, 0).
  - `class RepoStatus(StrEnum)`: `OK="ok"`, `ALERTS_DISABLED="alerts_disabled"`, `FORBIDDEN="forbidden"`, `RATE_LIMITED="rate_limited"`, `ERROR="error"`.
  - `@dataclass(frozen=True) class Repo`: `owner: str`, `name: str`, `fork: bool`, `archived: bool`. Property `full_name -> str` (`"owner/name"`).
  - `@dataclass(frozen=True) class Alert`: `repo: str`, `number: int`, `package: str`, `ecosystem: str`, `severity: Severity`, `summary: str`, `ghsa_id: str`, `manifest_path: str`, `created_at: datetime` (tz-aware), `patched_version: str | None`, `html_url: str | None`.
  - `@dataclass(frozen=True) class RepoResult`: `repo: str`, `status: RepoStatus`, `alerts: tuple[Alert, ...] = ()`, `message: str = ""`.
  - `@dataclass(frozen=True) class Snapshot`: `results: tuple[RepoResult, ...]`, `fetched_at: datetime`.
    - Property `alerts -> list[Alert]`: all alerts from `OK` results.
    - Method `repos_with(status: RepoStatus) -> list[RepoResult]`.
  - `REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")`.
  - `def safe_github_url(value: object) -> str | None`.
  - `def parse_repo(raw: object) -> Repo | None`.
  - `def parse_alert(raw: object, repo: str) -> Alert | None`.

API field mapping for `parse_alert`:

| Field | Source | Notes |
|---|---|---|
| number | `number` | int, required |
| package | `dependency.package.name` | str, required |
| ecosystem | `dependency.package.ecosystem` | str, required |
| manifest_path | `dependency.manifest_path` | default `""` |
| ghsa_id | `security_advisory.ghsa_id` | default `""` |
| summary | `security_advisory.summary` | default `""` |
| severity | `security_advisory.severity` | unknown or missing → `UNKNOWN` |
| patched_version | `security_vulnerability.first_patched_version.identifier` | `None` if absent or null |
| created_at | `created_at` | ISO 8601 via `datetime.fromisoformat`; naive → assume UTC; required |
| html_url | `html_url` | passed through `safe_github_url` |

Any required field missing or of the wrong type → return `None` and log a WARNING naming the repo and alert number, never the raw payload. `parse_repo` needs `owner.login` and `name` matching `REPO_NAME_RE`. `fork` and `archived` default to `False` when they aren't bools.

- [ ] **Step 1: Write fixtures in `tests/conftest.py`**

`alert_json(**overrides) -> dict` and `repo_json(owner="me", name="app", **overrides) -> dict` build valid GitHub-shaped dicts. The default alert is: number 1, package `requests`, ecosystem `pip`, severity `high`, created `2026-11-01T00:00:00Z`, patched `2.32.0`, html_url `https://github.com/me/app/security/dependabot/1`.

- [ ] **Step 2: Write failing tests in `tests/test_models.py`**

- `test_parse_alert_valid`: all fields are mapped. `created_at == datetime(2026,11,1,tzinfo=UTC)`, `severity is Severity.HIGH`.
- `test_parse_alert_optional_fields_missing`: `first_patched_version=None`, summary removed, html_url removed → `patched_version is None`, `summary == ""`, `html_url is None`.
- `test_parse_alert_unknown_severity`: `"severity": "bogus"` → `Severity.UNKNOWN`.
- `test_parse_alert_bad_created_at_returns_none`: `"created_at": "yesterday"` → `None`.
- `test_parse_alert_missing_package_returns_none`.
- Parametrized `test_parse_alert_non_dict_returns_none` over `None`, `[]`, `"x"`.
- `test_parse_alert_number_must_be_int`: `"number": "1"` → `None`.
- Parametrized `test_safe_github_url_rejects` over `"javascript:alert(1)"`, `"http://github.com/x"`, `"https://github.com.evil.com/x"`, `"https://evil.com/https://github.com/"`, `None`, `5` → `None`.
- `test_safe_github_url_accepts_github` returns the input unchanged.
- Parametrized `test_parse_repo_rejects_bad_names` over `"../x"`, `"a/b"`, `""`, `"a"*101`, and owner `"me?x=1"` → `None`.
- `test_parse_repo_valid`: `full_name == "me/app"`, `fork is False`.
- `test_snapshot_alerts_only_from_ok_results`: a disabled result's alerts are excluded. `repos_with(ALERTS_DISABLED)` returns that result.
- `test_severity_rank_order`: `CRITICAL.rank > HIGH.rank > MEDIUM.rank > LOW.rank > UNKNOWN.rank`.

- [ ] **Step 3: Run to verify they fail**

Run: `uv run pytest tests/test_models.py -q`
Expected: collection error / ImportError for `dependaboard.models`.

- [ ] **Step 4: Implement `src/dependaboard/models.py` per the Interfaces**

The parsers navigate nested dicts with a small helper, `_dig(data: object, *keys: str) -> object | None`, that returns `None` on any non-dict hop.

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_models.py -q`
Expected: all pass.

- [ ] **Step 6: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/models.py tests/conftest.py tests/test_models.py
git commit -m "feat: add alert/repo models with defensive parsers"
```

---

### Task 3: Logging with redaction, and token resolution

**Files:**
- Create: `src/dependaboard/logging_setup.py`, `src/dependaboard/auth.py`, `tests/test_logging_setup.py`, `tests/test_auth.py`

**Interfaces:**
- Produces:
  - `LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"`.
  - `class RedactingFilter(logging.Filter)`:
    - `__init__(self) -> None`
    - `add_secret(self, secret: str) -> None` ignores empty or whitespace input.
    - `filter(record) -> bool`: renders `record.getMessage()`, replaces every secret with `"***"`, sets `record.msg` to the result and `record.args = None`, and always returns `True`. If `record.exc_info` is set, it pre-renders `record.exc_text` with `logging.Formatter().formatException` and redacts that too.
  - `def configure_logging(level: str) -> RedactingFilter`:
    - Clears root handlers and installs one `StreamHandler(sys.stderr)` with `LOG_FORMAT` and the returned filter.
    - Sets the root level.
    - Sets the `uvicorn`, `uvicorn.error` and `uvicorn.access` loggers to propagate with no own handlers.
  - `class AuthError(Exception)`.
  - `def resolve_token(env: Mapping[str, str] | None = None) -> str`, where `env` defaults to `os.environ`:
    1. Use `env["GITHUB_TOKEN"].strip()` if non-empty.
    2. Else `gh = shutil.which("gh")`. None → `AuthError("No GITHUB_TOKEN set and gh CLI not found")`.
    3. Run `subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=10, check=False)`, marked `# noqa: S603` with a comment saying the args are fixed.
    4. A timeout, `OSError`, non-zero exit, or empty stripped stdout → `AuthError` with a message that never includes stdout.
    5. On success, log a WARNING: "Using gh CLI token; it has broader scopes than needed. Prefer a fine-grained read-only GITHUB_TOKEN." Then return the stripped stdout.

- [ ] **Step 1: Write failing tests**

`tests/test_logging_setup.py`:
- `test_secret_redacted_in_message_and_args`: after `add_secret("tok123")`, `logger.warning("value %s", "tok123")` → caplog text contains `***` and not `tok123`. Attach the filter to the caplog handler.
- `test_secret_redacted_in_exception_text`: `logger.exception` inside `except` of `ValueError("tok123")` → no `tok123` in the formatted output.
- `test_blank_secret_ignored`: `add_secret("  ")`, then the message `"a  b"` is unchanged.
- `test_configure_logging_sets_level_and_single_handler`: after `configure_logging("DEBUG")` there is exactly 1 root handler, the root level is DEBUG, and `logging.getLogger("uvicorn.access").handlers == []` and `.propagate is True`. A fixture restores the root logger state.

`tests/test_auth.py` (monkeypatch `dependaboard.auth.shutil.which` and `dependaboard.auth.subprocess.run`; the `run` fake records its calls):
- `test_env_token_wins_and_gh_not_called`.
- `test_blank_env_token_falls_back_to_gh`: env `{"GITHUB_TOKEN": "  "}` → gh is used.
- `test_gh_token_is_stripped`: stdout `"ghotok\n"` → `"ghotok"`.
- `test_gh_fallback_logs_warning`: caplog has a WARNING containing "broader scopes".
- `test_gh_called_without_shell`: the recorded args `[path, "auth", "token"]` include `timeout=10`, and `shell` is not True.
- `test_gh_missing_raises`.
- `test_gh_timeout_raises`: the fake raises `subprocess.TimeoutExpired`.
- `test_gh_nonzero_exit_raises_without_leaking_output`: stdout `"secretish"`, returncode 1 → `AuthError`, and `"secretish" not in str(err)`.
- `test_gh_empty_output_raises`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_logging_setup.py tests/test_auth.py -q`
Expected: ImportError.

- [ ] **Step 3: Implement both modules per the Interfaces**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_logging_setup.py tests/test_auth.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/logging_setup.py src/dependaboard/auth.py tests/test_logging_setup.py tests/test_auth.py
git commit -m "feat: add token resolution and secret-redacting logging"
```

---

### Task 4: GitHub client — GET-only transport, pagination, repo listing

**Files:**
- Create: `src/dependaboard/github.py`, `tests/test_github.py`

**Interfaces:**
- Consumes: `Repo`, `parse_repo`, `RepoStatus` (Task 2).
- Produces:
  - Constants:
    - `API_BASE = "https://api.github.com"`, `API_HOST = "api.github.com"`, `API_VERSION = "2022-11-28"`
    - `MAX_PAGES = 50`, `CONCURRENCY = 8`
    - `TIMEOUT = httpx.Timeout(15.0, connect=5.0)`
  - `class FetchError(Exception)`: `__init__(self, status: RepoStatus, message: str)` with attributes `.status` and `.message`.
  - `def build_client(token: str) -> httpx.AsyncClient`:
    - `base_url=API_BASE`, with the Global Constraints headers plus `Authorization: Bearer <token>`
    - `timeout=TIMEOUT`, `follow_redirects=False`
    - `limits=httpx.Limits(max_connections=CONCURRENCY)`
  - `def is_allowed_next_url(url: str) -> bool`: parsed scheme is `https` and hostname is `API_HOST`.
  - `def classify_error(response: httpx.Response) -> FetchError`:

    | Response | Status | Message |
    |---|---|---|
    | 429, or 403 with `x-ratelimit-remaining: 0` | `RATE_LIMITED` | "GitHub rate limit reached" |
    | 401 | `FORBIDDEN` | "Token rejected (invalid or expired)" |
    | 403 whose JSON `message` lowercased contains `"disabled"` or `"not available"` | `ALERTS_DISABLED` | "Dependabot alerts are off" |
    | Any other 403 | `FORBIDDEN` | "Token lacks access (needs Dependabot alerts: read)" |
    | Anything else | `ERROR` | f"GitHub returned HTTP {code}" |

    Body parse failures are treated as having no message.
  - `class GitHubClient`:
    - `__init__(self, client: httpx.AsyncClient)`
    - `async _get(self, url: str, params: Mapping[str, str | int] | None = None) -> httpx.Response`:
      - The **only** network call.
      - If `self.rate_limited` is set, raise `FetchError(RATE_LIMITED, ...)` without sending.
      - `httpx.TimeoutException` → `FetchError(ERROR, "GitHub request timed out")`. Other `httpx.HTTPError` → `FetchError(ERROR, "Network error talking to GitHub")`. Both are logged at WARNING with the URL path only.
      - Non-2xx → `classify_error`. A `RATE_LIMITED` result sets `self.rate_limited = True` before raising.
      - Logs `x-ratelimit-remaining` at DEBUG.
    - `async _get_paginated(self, path: str, params: Mapping[str, str | int]) -> list[object]`:
      - Merges `per_page=100`.
      - Each page's JSON must be a list; anything else, or invalid JSON, → `FetchError(ERROR, "Unexpected response from GitHub")`.
      - Follows `response.links["next"]["url"]` only if `is_allowed_next_url`. Otherwise it logs a WARNING and stops.
      - Stops after `MAX_PAGES` pages with a WARNING.
    - `async list_owned_repos(self, include_forks: bool, include_archived: bool) -> list[Repo]`:
      - `/user/repos` with `affiliation=owner`.
      - Drops unparseable entries (`parse_repo` → None), forks, and archived repos unless the flags allow them.

- [ ] **Step 1: Write failing tests (respx, `@respx.mock`)**

- `test_build_client_headers`: the client has `Authorization == "Bearer t"`, the API version header, `follow_redirects is False`, and `base_url` `https://api.github.com`.
- `test_list_owned_repos_follows_pagination`: page 1 has a `Link: <https://api.github.com/user/repos?page=2>; rel="next"` header → repos from both pages are returned, and the first request has query `affiliation=owner&per_page=100`.
- `test_pagination_refuses_off_host_next`: Link to `https://evil.com/x` → only page-1 data, the evil route is never called (`respx` route `.called is False`), and caplog has a WARNING.
- `test_pagination_refuses_http_next`: Link to `http://api.github.com/...` → not followed.
- `test_pagination_stops_at_max_pages`: monkeypatch `MAX_PAGES` to 3, and every page links to the next → exactly 3 calls.
- `test_list_owned_repos_filters_forks_and_archived` (both flag combinations).
- `test_list_owned_repos_skips_invalid_names`.
- `test_non_list_json_raises_fetch_error`: a dict body → `FetchError` with `.status is RepoStatus.ERROR`.
- Parametrized `test_classify_error` over these cases:

  | Status code | Headers / body | Expected |
  |---|---|---|
  | 403 | `x-ratelimit-remaining: 0` | `RATE_LIMITED` |
  | 429 | — | `RATE_LIMITED` |
  | 401 | — | `FORBIDDEN` |
  | 403 | body message "Dependabot alerts are disabled for this repository." | `ALERTS_DISABLED` |
  | 403 | body message "Dependabot alerts are not available for archived repositories." | `ALERTS_DISABLED` |
  | 403 | body message "Resource not accessible by personal access token" | `FORBIDDEN` |
  | 403 | non-JSON body | `FORBIDDEN` |
  | 404 | — | `ERROR` |
  | 502 | — | `ERROR` |
  | 301 | — | `ERROR` |
- `test_get_timeout_becomes_fetch_error`: the respx side effect is `httpx.ConnectTimeout` → `FetchError(ERROR)`, and the message contains "timed out".
- `test_rate_limited_client_sends_no_more_requests`: after a 429, the next `_get` raises `RATE_LIMITED` and the route call count is unchanged.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_github.py -q`
Expected: ImportError.

- [ ] **Step 3: Implement the Task 4 parts of `src/dependaboard/github.py`**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_github.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/github.py tests/test_github.py
git commit -m "feat: add GET-only GitHub client with guarded pagination"
```

---

### Task 4b: Extend ruff to SonarQube-equivalent rules (added 2026-12-08)

**Files:**
- Modify: `pyproject.toml`, plus any `src/` or `tests/` file that needs a fix
- Commit: `docs/quality-checklist.md` (the controller has already written it)

**Interfaces:**
- Produces:
  - `[tool.ruff.lint] select = ["E","F","I","B","UP","S","SIM","RUF","PT","C90","BLE","TRY","ASYNC","DTZ","ARG","ERA","G","T20","PTH","PL","RET","PIE"]`.
  - `[tool.ruff.lint.mccabe] max-complexity = 10`.
  - `[tool.ruff.lint.pylint] max-args = 6`.
  - Per-file ignores for `tests/**`: the existing ones plus `PLR2004` (magic values) and `ARG` (fixture args).
  - Each `# noqa` gets a one-line reason. No blanket file-level ignores in `src/`.

- [ ] **Step 1: Update the config.** Run `uv run ruff check --fix && uv run ruff format`, then `uv run ruff check` to list what remains.
- [ ] **Step 2: Fix the remaining violations** in code, preserving behavior. Where a rule conflicts with a plan-mandated design (for example the boundary `except Exception` in `fetch_repo_alerts`, or `T20` in the CLI), add a targeted `# noqa: CODE  # reason`.
- [ ] **Step 3: Verify.** `uv run pre-commit run --all-files && uv run pytest -q` → hooks pass, and all tests pass with the same count as before.
- [ ] **Step 4: Commit**

```bash
git add pyproject.toml docs/quality-checklist.md src tests
git commit -m "chore: enforce SonarQube-equivalent ruff rules and quality checklist"
```

---

### Task 5: Per-repo alerts and snapshot fetch

**Files:**
- Modify: `src/dependaboard/github.py`, `tests/test_github.py`

**Interfaces:**
- Consumes: Task 4 `GitHubClient`, `FetchError`, `build_client`. Task 2 `parse_alert`, `RepoResult`, `Snapshot`.
- Produces:
  - `async GitHubClient.fetch_repo_alerts(self, repo: Repo) -> RepoResult`:
    - Calls `/repos/{owner}/{name}/dependabot/alerts` with `state=open`.
    - Invalid alerts are dropped via `parse_alert`.
    - **Never raises.** A `FetchError` → `RepoResult(repo.full_name, err.status, (), err.message)`. Any other `Exception` → `log.exception` and `RepoResult(..., RepoStatus.ERROR, (), "Unexpected error")`.
    - Non-OK statuses are logged at WARNING with the repo name and status.
  - `async GitHubClient.fetch_snapshot(self, include_forks: bool, include_archived: bool) -> Snapshot`:
    - Lists repos. A `FetchError` there propagates.
    - Then runs `asyncio.gather` over `fetch_repo_alerts`, each wrapped in `async with asyncio.Semaphore(CONCURRENCY)`.
    - Results are sorted by repo name, and `fetched_at = datetime.now(UTC)`.
    - Logs INFO when it starts and when it ends, with repo count, alert count, and duration in ms.
  - `type Fetcher = Callable[[], Awaitable[Snapshot]]`.
  - `def make_fetcher(token: str, include_forks: bool, include_archived: bool) -> Fetcher`: returns an async closure that opens `build_client(token)` with `async with` and runs `fetch_snapshot`.

- [ ] **Step 1: Write failing tests**

- `test_fetch_repo_alerts_ok`: two valid alerts and one malformed one → `status OK`, 2 alerts, and a caplog WARNING for the skipped one.
- `test_fetch_repo_alerts_empty_ok`: `[]` → OK with no alerts.
- `test_fetch_repo_alerts_disabled`: 403 disabled message → `ALERTS_DISABLED`.
- `test_fetch_repo_alerts_unexpected_exception_becomes_error`: monkeypatch `parse_alert` to raise `RuntimeError` → `ERROR`, "Unexpected error", and no raise.
- `test_one_repo_failure_does_not_affect_others`: three repos, the middle returns 500 → the others are OK with alerts and the middle is ERROR.
- `test_rate_limit_short_circuits_remaining_repos`: `CONCURRENCY` is monkeypatched to 1. The first repo returns 429 → all later repos are `RATE_LIMITED`, and their routes are never called.
- `test_snapshot_with_no_repos`: `/user/repos` returns `[]` → `Snapshot.results == ()`, with no error.
- `test_snapshot_listing_failure_propagates`: a 401 on `/user/repos` → `FetchError` with `FORBIDDEN`.
- `test_only_get_requests_are_sent`: after a full `fetch_snapshot` with several repos, `all(call.request.method == "GET" for call in respx_mock.calls)`.
- `test_make_fetcher_returns_snapshot`: end to end via respx, the closure returns a `Snapshot`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_github.py -q`
Expected: the new tests fail with AttributeError.

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_github.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/github.py tests/test_github.py
git commit -m "feat: fetch per-repo alerts concurrently into a snapshot"
```

---

### Task 6: View logic

**Files:**
- Create: `src/dependaboard/view.py`, `tests/test_view.py`

**Interfaces:**
- Consumes: `Alert`, `Severity` (Task 2).
- Produces:
  - `class SortKey(StrEnum)`: `SEVERITY="severity"`, `REPO="repo"`, `PACKAGE="package"`, `ECOSYSTEM="ecosystem"`, `AGE="age"`.
  - `@dataclass(frozen=True) class ViewParams`: `severity: Severity | None = None`, `repo: str | None = None`, `ecosystem: str | None = None`, `sort: SortKey = SortKey.SEVERITY`, `desc: bool = True`.
  - `def parse_view_params(query: Mapping[str, str], known_repos: Collection[str], known_ecosystems: Collection[str]) -> ViewParams`:
    - Reads the keys `severity`, `repo`, `ecosystem`, `sort`, `dir`.
    - Any value that isn't allowed → the default. `dir` must be `"asc"` or `"desc"`.
    - Repo and ecosystem must be in the known collections.
  - `def filter_alerts(alerts: Iterable[Alert], params: ViewParams) -> list[Alert]`.
  - `def sort_alerts(alerts: Iterable[Alert], key: SortKey, desc: bool) -> list[Alert]`:
    - First sort by the tie-break `(created_at, repo.casefold(), number)` ascending.
    - Then stable-sort by the primary key with `reverse=desc`.
    - Primary keys: `SEVERITY` → `severity.rank`; `REPO`, `PACKAGE` and `ECOSYSTEM` → `casefold()`; `AGE` → `-created_at.timestamp()`, so desc means oldest first.
  - `def severity_counts(alerts: Iterable[Alert]) -> dict[Severity, int]`: every Severity is a key (0 default), ordered by rank descending.
  - `def age_days(alert: Alert, now: datetime) -> int`: `max(0, (now - alert.created_at).days)`.

- [ ] **Step 1: Write failing tests**

Use a local helper `mk(repo, sev, created, pkg="p", eco="pip", n=1)` built on `Alert`.
- `test_parse_defaults_on_empty_query` → `ViewParams()`.
- `test_parse_accepts_valid_values`.
- Parametrized `test_parse_ignores_invalid` over `severity=nope`, `sort=__class__`, `dir=sideways`, `repo=unknown/repo`, `ecosystem=<script>` → each field falls back to its default.
- `test_filter_by_each_field_and_combined`.
- `test_default_sort_severity_then_oldest`: two HIGH alerts (newer and older) and one CRITICAL → `[critical, high-older, high-newer]`.
- `test_sort_age_desc_is_oldest_first` and `test_sort_age_asc_is_newest_first`.
- `test_sort_repo_case_insensitive`.
- `test_sort_is_deterministic_for_full_ties`: same severity and created_at, different numbers → ordered by number.
- `test_severity_counts_includes_zero_buckets`: keys are `[CRITICAL, HIGH, MEDIUM, LOW, UNKNOWN]`.
- `test_age_days_never_negative`: a future created_at → 0.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_view.py -q`
Expected: ImportError.

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_view.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/view.py tests/test_view.py
git commit -m "feat: add allow-listed view params, filter, sort, counts"
```

---

### Task 7: Web app — cache, routes, templates

**Files:**
- Create: `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/templates/error.html`, `src/dependaboard/static/style.css`, `tests/test_app.py`

**Interfaces:**
- Consumes: `Fetcher`, `FetchError` (Tasks 4–5). Everything in `view.py` (Task 6). `Snapshot`, `RepoStatus` (Task 2).
- Produces:
  - `@dataclass(frozen=True) class Settings`: `port: int`. Property `allowed_origins -> frozenset[str]` = `{f"http://127.0.0.1:{port}", f"http://localhost:{port}"}`.
  - `ALLOWED_HOSTS = ["127.0.0.1", "localhost"]`.
  - `class SnapshotCache`:
    - `__init__(self, fetcher: Fetcher)`
    - `async get(self) -> Snapshot`: fetches if empty.
    - `async refresh(self) -> Snapshot`.
    - Collapse algorithm: keep `self._generation: int`. `refresh` reads `gen = self._generation` before `async with self._lock`. Inside, if `self._generation != gen`, someone else just refreshed, so return the current snapshot. Otherwise fetch, store, and increment. `get` uses the same lock path when empty.
  - `def create_app(fetcher: Fetcher, settings: Settings) -> FastAPI`:
    - Stores the cache on `app.state.cache`.
    - Mounts `/static` from the package `static/` directory.
    - Templates are loaded from the package `templates/` via `jinja2.Environment(loader=PackageLoader("dependaboard", "templates"), autoescape=True)` passed to `Jinja2Templates(env=...)`.
  - `GET /`:
    - Gets the snapshot, parses the view params from `request.query_params` against the snapshot's repos and ecosystems, then filters and sorts.
    - Renders `index.html` with: `alerts`, `counts`, `params`, `repos` (sorted), `ecosystems` (sorted), `disabled` (`repos_with(ALERTS_DISABLED)`), `problems` (results with `FORBIDDEN`, `RATE_LIMITED` or `ERROR`), `fetched_at`, `now`, `age_days`, `total_repos`.
    - A `FetchError` while loading the snapshot → `error.html` with status **502**, showing `err.message` plus the hint "Check GITHUB_TOKEN (fine-grained, Dependabot alerts: read) or run `gh auth refresh -s security_events`".
  - `POST /refresh`: calls `cache.refresh()` and returns `RedirectResponse("/", status_code=303)`. A `FetchError` returns the same 502 page.
  - Template rules:
    - No inline `style=` or `<style>`, and no `<script>`. Task 8b later adds the only scripts: two same-origin `src` tags and one JSON data block.
    - No `|safe`.
    - Links get `rel="noopener noreferrer"`.
    - `html_url` is rendered only if it isn't None.
    - `patched_version` None renders as `—`.
    - The filter form is a GET with selects for severity, repo, ecosystem, sort, dir, and an Apply button.
    - Refresh is a POST form with no fields.

- [ ] **Step 1: Write failing tests**

Use a fixture `client(snapshot)` that builds `TestClient(create_app(stub, Settings(port=8000)), base_url="http://127.0.0.1:8000")`, where `stub` is an async fake that counts its calls and returns the given snapshot (or raises the given exception).
- `test_index_renders_alerts_and_counts`: the body contains the package name, the repo, "High", and the alert's html_url.
- `test_index_empty_snapshot_shows_empty_state`: no results → 200 and "0 open".
- `test_index_lists_disabled_and_problem_repos`.
- `test_index_filters_via_query`: `?severity=critical` → the HIGH alert's package is absent.
- `test_index_ignores_unknown_query_values`: `?repo=<script>x</script>` → 200, and the raw `<script>x</script>` is not in the body.
- `test_snapshot_cached_across_loads`: two GETs → the stub is called once.
- `test_refresh_refetches_and_redirects`: POST with `Origin: http://127.0.0.1:8000` → 303 to `/`, and the stub is called twice in total.
- `test_concurrent_refreshes_collapse`: `SnapshotCache` with a slow fetcher (an `asyncio.Event` gate); two `refresh()` calls in `asyncio.gather` → the fetcher is called once.
- `test_index_listing_failure_shows_banner_502`: the stub raises `FetchError(FORBIDDEN, "Token rejected (invalid or expired)")` → 502, and the body contains the message and `security_events`.
- `test_alert_summary_is_escaped`: summary `<script>alert(1)</script>` → the body contains `&lt;script&gt;`, not `<script>alert(1)`.
- `test_missing_html_url_renders_no_link`: an alert with `html_url=None` → no `href="None"`.
- `test_static_css_served`: `GET /static/style.css` → 200 with `text/css`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_app.py -q`
Expected: ImportError.

- [ ] **Step 3: Implement the app, templates and CSS**

- CSS: severity color classes `sev-critical`, `sev-high`, `sev-medium`, `sev-low`, `sev-unknown`, a readable table, and a system font stack.
- Confirm that uv_build ships `templates/` and `static/` inside the package: `uv build`, then list the wheel contents.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_app.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/app.py src/dependaboard/templates src/dependaboard/static tests/test_app.py
git commit -m "feat: add dashboard routes, snapshot cache, templates"
```

---

### Task 8: HTTP hardening and request logging

**Files:**
- Modify: `src/dependaboard/app.py`, `tests/test_app.py`

**Interfaces:**
- Produces, inside `create_app`:
  - `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`.
  - `TrustedHostMiddleware(allowed_hosts=ALLOWED_HOSTS)`.
  - `SECURITY_HEADERS: dict[str, str]` (module constant, values from Global Constraints), added to **every** response by an HTTP middleware, including static files, errors, and 400s from the host check. Middleware order must make that true: add the headers middleware last, so it is outermost.
  - Request-logging middleware: logger `dependaboard.http`, INFO, `"%s %s -> %d (%.0f ms)"` with method, `request.url.path` (never the query), status, and duration.
  - `def is_same_origin(request: Request, settings: Settings) -> bool`:
    1. If an `Origin` header is present, it must be in `settings.allowed_origins`.
    2. Else if `Sec-Fetch-Site` is present, it must equal `same-origin`.
    3. Else the `Referer`'s scheme://host:port must be in `allowed_origins`.
    4. Else return False.
  - `POST /refresh` returns **403** (plain "Forbidden") when `is_same_origin` is False, and logs a WARNING.
  - `@app.exception_handler(Exception)`: `log.exception("Unhandled error")`, then return `error.html` with status 500 and the generic text "Something went wrong. Check the server logs.", with no exception details.
    - This response must set `SECURITY_HEADERS` itself. Starlette's `ServerErrorMiddleware` sits outside the user middleware, so the headers middleware never sees a 500.

- [ ] **Step 1: Write failing tests**

- `test_bad_host_rejected`: header `Host: evil.com` → 400.
- `test_localhost_host_allowed`: `Host: localhost:8000` → 200.
- `test_security_headers_present`: on `/`, `/static/style.css`, and a 404 → each `SECURITY_HEADERS` item is present with its exact value.
- `test_docs_and_openapi_disabled`: `/docs`, `/redoc` and `/openapi.json` → 404.
- Parametrized `test_refresh_csrf_rejected` over: `Origin: http://evil.com`; `Origin: null`; no headers; `Sec-Fetch-Site: cross-site`; `Referer: http://evil.com/` → 403, and the stub is not called again.
- Parametrized `test_refresh_csrf_allowed` over: `Origin: http://localhost:8000`; `Sec-Fetch-Site: same-origin`; `Referer: http://127.0.0.1:8000/` → 303.
- `test_unhandled_error_is_generic_500`: the stub raises `RuntimeError("db password hunter2")`, with `TestClient(raise_server_exceptions=False)` → 500, `"hunter2" not in body`, `"Traceback" not in body`, the CSP header is present, and caplog has the exception.
- `test_request_log_excludes_query`: `GET /?repo=secretvalue` → caplog has `GET / -> 200` and no `secretvalue`.
- `test_get_refresh_not_allowed`: `GET /refresh` → 405.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_app.py -q`
Expected: the new tests fail.

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_app.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/app.py tests/test_app.py
git commit -m "feat: harden app with host check, CSRF, CSP, safe errors"
```

---

### Task 8b: Charts (added 2026-12-08 at the user's request)

**Files:**
- Create:
  - `src/dependaboard/static/vendor/chart.umd.min.js` (vendored, unmodified, with its MIT license header kept)
  - `src/dependaboard/static/vendor/CHARTJS_VERSION` (one line: the version)
  - `src/dependaboard/static/charts.js`
  - `tests/test_charts.py`
- Modify:
  - `src/dependaboard/view.py`, `tests/test_view.py`
  - `src/dependaboard/app.py`, `templates/index.html`, `static/style.css`, `tests/test_app.py`

**Interfaces:**
- Consumes: `Alert`, `Severity` (Task 2), `SECURITY_HEADERS` (Task 8), the `GET /` context (Task 7).
- Produces:
  - `AGE_BUCKETS: tuple[tuple[str, int | None], ...] = (("<7d", 7), ("7–30d", 30), ("30–90d", 90), (">90d", None))`. Upper bounds are exclusive, in days, from `age_days`.
  - `TOP_REPOS = 15`.
  - `def chart_data(alerts: Sequence[Alert], now: datetime) -> dict[str, object]`, returning:
    ```
    {"severity": {"labels": [...], "counts": [...]},          # all 5 severities, rank desc
     "repos": {"labels": [...], "series": {sev: [...], ...}}, # repos by total desc then name; >TOP_REPOS → last label "Other" (sums the rest); series per severity aligned to labels
     "ecosystems": {"labels": [...], "counts": [...]},        # count desc then name
     "age": {"labels": [4 bucket labels], "counts": [...]}}
    ```
    The output is JSON-serializable, with plain str and int only.
  - `GET /` passes `chart_data(filtered_alerts, now)` to the template as `charts`.
  - Template: a charts section with four `<canvas>` elements, ids `chart-severity`, `chart-repos`, `chart-ecosystems` and `chart-age`, each with an `aria-label`. Then:
    - `<script type="application/json" id="chart-data">{{ charts|tojson }}</script>`
    - `<script src="/static/vendor/chart.umd.min.js" defer></script>`
    - `<script src="/static/charts.js" defer></script>`
  - `charts.js`:
    - Reads `#chart-data` with `JSON.parse(textContent)` and builds the four charts:
      - severity: bar
      - repos: horizontal stacked bar
      - ecosystems: bar
      - age: bar
    - Uses the same severity colors as the CSS classes.
    - No `eval`, `innerHTML`, `new Function`, or string-to-code timers.
    - If `window.Chart` or the data element is missing, it returns and does nothing.
  - CSS: a responsive grid of chart cards with a fixed max height.
  - Vendoring: download the latest Chart.js **4.x** `dist/chart.umd.min.js` from the official npm package (`https://registry.npmjs.org/chart.js` → the tarball; or `npm pack chart.js@4`). Write its version to `CHARTJS_VERSION`, and record its SHA-256 in `tests/test_charts.py` as a constant.

- [ ] **Step 1: Write failing tests**

`tests/test_view.py`:
- `test_chart_data_severity_counts_all_levels`.
- `test_chart_data_repos_stacked_and_sorted`: series lengths equal the labels length, and the per-label sums equal the repo totals.
- `test_chart_data_groups_repos_beyond_top_into_other`: 17 repos → 16 labels, the last is "Other", and the sums are preserved.
- `test_chart_data_ecosystems_sorted`.
- `test_chart_data_age_buckets_boundaries`: ages 0, 6, 7, 29, 30, 89, 90 and 400 days land in the right buckets.
- `test_chart_data_empty`: all counts 0, empty repo labels, and `json.dumps` succeeds.

`tests/test_charts.py`:
- `test_vendored_chartjs_hash_pinned`: the file's SHA-256 equals the constant.
- `test_vendored_version_is_4x`.
- `test_charts_js_has_no_dangerous_sinks`: the file contains none of `eval(`, `innerHTML`, `new Function`, `document.write`.

`tests/test_app.py`:
- `test_csp_allows_only_self_scripts`: the CSP header equals the Global Constraints value exactly.
- `test_index_embeds_chart_data_json`: the `#chart-data` block's text parses as JSON and its severity counts match the filtered alerts. With `?severity=critical`, only critical counts are non-zero.
- `test_chart_data_block_escapes_html`: a repo or ecosystem containing `</script><script>alert(1)</script>` → the raw `</script><script>` is not in the body.
- `test_index_has_no_inline_executable_script`: every `<script` tag either has `src="/static/` or is `type="application/json"`.
- `test_static_chart_assets_served`: both JS files → 200 with a JavaScript content type, and the security headers are present.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_view.py tests/test_charts.py tests/test_app.py -q`
Expected: the new tests fail.

- [ ] **Step 3: Vendor Chart.js, implement `chart_data`, the template, `charts.js` and the CSS**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_view.py tests/test_charts.py tests/test_app.py -q`
Expected: all pass.

- [ ] **Step 5: Manual browser check**

Start the app with a stub snapshot, or with the real token if Task 9 isn't done: a scratch script calling `uvicorn.run(create_app(stub, Settings(8000)))`. The four charts render, and the browser console shows no CSP violations.

- [ ] **Step 6: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/static src/dependaboard/templates src/dependaboard/view.py src/dependaboard/app.py tests/test_view.py tests/test_charts.py tests/test_app.py
git commit -m "feat: add severity, repo, ecosystem and age charts"
```

---

### Task 9: CLI wiring and `.env` token source

**Files:**
- Create: `src/dependaboard/cli.py`, `tests/test_cli.py`
- Modify:
  - `src/dependaboard/__init__.py`
  - `src/dependaboard/auth.py`, `tests/test_auth.py` (`.env` support, added 2026-12-08 at the user's request)
  - `tests/test_smoke.py` (delete it once the CLI tests cover import)
  - `.gitignore` (the controller has already added `.env` and `.env.*`; commit it)
  - `pyproject.toml` and `uv.lock` (add the `python-dotenv` runtime dependency)

**Interfaces:**
- Consumes: `configure_logging` (Task 3), `resolve_token` and `AuthError` (Task 3), `make_fetcher` (Task 5), `create_app` and `Settings` (Tasks 7–8).
- Produces:
  - `auth.resolve_token` grows to `resolve_token(env: Mapping[str, str] | None = None, env_file: Path | None = Path(".env")) -> str`. The order is:
    1. `env["GITHUB_TOKEN"]`, stripped.
    2. `dotenv_values(env_file).get("GITHUB_TOKEN")`, stripped. Only when `env_file` is not None and `env_file.is_file()`. Wrap it in `try/except (OSError, UnicodeDecodeError, ValueError)`. On failure, log a WARNING with the path only and continue. Never touch `os.environ`.
    3. The gh fallback, unchanged.

    Logs a DEBUG line naming the source (`env`, `.env file`, or `gh`). Never the value.
  - `HOST = "127.0.0.1"`.
  - `def port_type(value: str) -> int`: int in 1024–65535, else `argparse.ArgumentTypeError`.
  - `def build_parser() -> argparse.ArgumentParser` with these options:
    - `--port` (port_type, default 8000)
    - `--no-browser`
    - `--include-forks`
    - `--include-archived`
    - `--log-level` (choices DEBUG, INFO, WARNING, ERROR; default INFO)
    - `--env-file` (`Path`, default `Path(".env")`)
  - `def main(argv: Sequence[str] | None = None) -> int`:
    1. Parse the arguments, then `redactor = configure_logging(args.log_level)`.
    2. `resolve_token(env_file=args.env_file)`. An `AuthError` → `log.error(str(err))` and return 2.
    3. `redactor.add_secret(token)`.
    4. Log INFO with the startup config: port, flags, and the env-file path. Never the token itself.
    5. Build the app. Unless `--no-browser`, start `threading.Timer(1.0, webbrowser.open, args=[url])` as a daemon.
    6. Run `uvicorn.run(app, host=HOST, port=args.port, log_config=None, server_header=False)` and return 0.
  - `__init__.main() -> None`: `raise SystemExit(cli.main())`.

- [ ] **Step 1: Write failing tests**

Monkeypatch `dependaboard.cli.uvicorn.run`, `dependaboard.cli.resolve_token`, `dependaboard.cli.webbrowser.open`, and `threading.Timer` (run immediately).
- Parametrized `test_port_type_rejects` over `"80"`, `"70000"`, `"abc"`.
- `test_parser_defaults`: port 8000, INFO, and all flags False.
- `test_main_runs_uvicorn_on_localhost`: the run kwargs have `host == "127.0.0.1"`, `port == 8123`, `log_config is None`, `server_header is False`. Returns 0.
- `test_main_auth_failure_returns_2_and_skips_server`: run is not called, and caplog has the error message.
- `test_main_registers_token_for_redaction`: after main with the token `"tok_abc"`, `logging.getLogger("x").warning("tok_abc")` output (captured via capsys from the stderr handler) contains `***`, not `tok_abc`.
- `test_no_browser_flag_skips_open`, and `test_browser_opened_by_default` with URL `http://127.0.0.1:8000/`.
- `test_entry_point_exits_with_cli_code`: monkeypatch `cli.main` to return 2 → `dependaboard.main()` raises `SystemExit(2)`.
- `test_env_file_flag_passed_to_resolve_token`: `--env-file x.env` → the fake receives `env_file == Path("x.env")`.

New tests in `tests/test_auth.py` (use `tmp_path` for the files):
- `test_env_var_beats_dotenv`: env `{"GITHUB_TOKEN": "a"}` and `.env` with `GITHUB_TOKEN=b` → `"a"`, and gh not called.
- `test_dotenv_used_when_env_unset`: `.env` with `GITHUB_TOKEN=b` → `"b"`, gh not called, and `os.environ` has no `GITHUB_TOKEN` afterwards.
- `test_dotenv_value_stripped_and_quoted_ok`: `GITHUB_TOKEN="  b  "` → `"b"`.
- `test_dotenv_blank_falls_back_to_gh`: `GITHUB_TOKEN=` → gh is used.
- `test_missing_dotenv_falls_back_to_gh_silently`: no WARNING in caplog.
- `test_env_file_none_skips_dotenv`.
- `test_unreadable_dotenv_warns_without_contents`: monkeypatch `dotenv_values` to raise `OSError` → a WARNING containing the path, gh fallback used, and the file contents never appear in caplog.
- `test_dotenv_token_never_logged`: at DEBUG level, caplog has no `"b-secret"`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_cli.py -q`
Expected: ImportError.

- [ ] **Step 3: Implement `cli.py`, update `__init__.py`, delete `tests/test_smoke.py`**

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_cli.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
uv run ruff check --fix && uv run ruff format
git add src/dependaboard/cli.py src/dependaboard/__init__.py src/dependaboard/auth.py tests/test_cli.py tests/test_auth.py tests/test_smoke.py .gitignore pyproject.toml uv.lock
git commit -m "feat: add CLI entry point and .env token source"
```

---

### Task 10: Docs knowledge base and full verification

**Files:**
- Modify: `README.md`
- Create the `docs/` knowledge base (layout requested by the user on 2026-12-08):
  ```
  docs/
    README.md                 # index: what lives where, how to keep it current
    quality-checklist.md      # exists (Task 4b)
    TODO.md                   # deferred items + v2 ideas
    references.md             # external sources
    glossary.md               # domain terms
    adr/
      README.md               # ADR template + index table
      0001-local-web-app-read-only.md
      0002-security-posture.md
      0003-token-sources-env-dotenv-gh.md
      0004-charts-vendored-chartjs.md
      0005-quality-gates-ruff-ty-coverage.md
    wiki/
      architecture.md         # module map, request + fetch flow (mermaid diagrams), snapshot cache
      setup-and-tokens.md     # install, fine-grained PAT steps, .env, gh fallback
      development.md          # pre-commit, tests, coverage gate, TDD, updating Chart.js
      security-model.md       # threat model summary; links ADR 0002
      troubleshooting.md      # per RepoStatus: what it means + fix (403 scope, alerts off, rate limit, 401)
    superpowers/              # existing specs + plans (leave as is)
  ```

- [ ] **Step 1: Write `README.md`**
  - What dependaboard is, and the install (`uv sync`).
  - **Token setup:** a fine-grained PAT with "Dependabot alerts: read" and "Metadata: read" on all repos, exported as `GITHUB_TOKEN` or put in a git-ignored `.env` file (`GITHUB_TOKEN=...`, `--env-file` to point elsewhere). The `gh` fallback and its broader-scope warning. The `security_events` note for classic tokens.
  - Usage and flags.
  - Charts, and how to update the vendored Chart.js: download, replace the file, bump `CHARTJS_VERSION`, update the pinned hash in `tests/test_charts.py`.
  - Dev workflow: `uv run pre-commit install`, `uv run pytest --cov`.

- [ ] **Step 2: Write the knowledge base**

The **controller** provides deferred-item notes from its progress ledger as an input file. Turn them into `docs/TODO.md`, grouped by area, each with a file:line where one exists. Add the v2 ideas: dismiss action, trend history, org repos.

- **`docs/glossary.md`:** at least these terms, alphabetical, one or two lines each:
  - alert, advisory/GHSA
  - ecosystem, manifest
  - severity
  - repo status (each value)
  - snapshot, fetcher
  - fine-grained PAT
  - secondary rate limit
  - CSP, CSRF, DNS rebinding
- **`docs/references.md`:** official links, each with one line on why it matters:
  - GitHub REST "Dependabot alerts" and "List repositories for the authenticated user"
  - pagination, rate limits, fine-grained PAT permissions
  - OWASP Top 10 2021
  - Chart.js docs
  - FastAPI, Starlette `TrustedHostMiddleware`, httpx, respx
  - SonarQube Python rules, ruff rules
  - WCAG 2.2 quick reference
- **wiki pages:** accurate to the code as built. Read `src/` before writing, and never describe planned-but-unbuilt behavior.
- **`docs/README.md`:** an index linking everything, plus the maintenance rules (the Global Constraints "Keep `docs/` current" line).
- **ADR rules:** ADRs are Context / Decision / Consequences / Status, each under one page. `adr/README.md` holds the template and an index table.
  - **0001:** local web app over a terminal table or static report; read-only v1; an in-memory snapshot plus a Refresh button; charts via vendored Chart.js with `script-src 'self'`.
  - **0002:** the security posture. Map each OWASP Top 10 item to its control as the spec lists them (localhost bind + TrustedHost, CSRF origin check, CSP and headers, autoescape and URL allow-list, SSRF pagination guard, token redaction, lockfile and Dependabot, generic errors and logging).
  - **0003:** token lookup order: env → `.env` (dotenv_values, no `os.environ` mutation) → gh with a warning. Why least privilege comes first.
  - **0004:** charts via vendored, hash-pinned Chart.js and `script-src 'self'` vs. server-drawn SVG (the user chose richer interactivity). JSON data block, no inline JS, manual update process.
  - **0005:** quality gates: ruff with the SonarQube-equivalent rule sets, ty, branch coverage ≥ 80%, pre-commit, and the quality checklist.

- [ ] **Step 3: Run the full gate**

Run: `uv run pre-commit run --all-files && uv run pytest --cov`
Expected: hooks pass, all tests pass, `Required test coverage of 80% reached`, and branch coverage is shown.

- [ ] **Step 4: Manual check with the real account** (the user supplies the token)

Run: `uv run dependaboard --log-level DEBUG`
Expected:
- The browser opens and the counts match the GitHub Security tab for one or two repos.
- Filters and sort work, and links open the right alerts.
- Repos with alerts off are listed.
- The logs show the fetch summary, and the token does not appear in the logs.

- [ ] **Step 5: Security spot-checks** (with the server running)

```bash
curl -s -o /dev/null -w "%{http_code}\n" -H "Host: evil.com" http://127.0.0.1:8000/          # 400
curl -s -o /dev/null -w "%{http_code}\n" -X POST -H "Origin: http://evil.com" http://127.0.0.1:8000/refresh  # 403
curl -sI http://127.0.0.1:8000/ | grep -i content-security-policy  # CSP present
```

- [ ] **Step 6: Commit**

```bash
git add README.md docs/README.md docs/TODO.md docs/references.md docs/glossary.md docs/adr docs/wiki
git commit -m "docs: add README and docs knowledge base (ADRs, wiki, glossary, refs, TODO)"
```
