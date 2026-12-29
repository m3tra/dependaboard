# Sign in with GitHub Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user signs in on github.com with a short code instead of creating and pasting a token.

**Architecture:** An `Access` object hands the fetchers a valid token: a fixed one (`GITHUB_TOKEN`, `.env`) or one from the saved sign-in, renewed when needed. A `LoginFlow` runs GitHub's device flow in the background and the page shows its state. A new `SetupNeeded` error, raised by a fetch, tells the page and the MCP server that the user must sign in or choose repositories.

**Tech Stack:** Python 3.12, FastAPI, Jinja, httpx, pydantic, respx, pytest. No new dependency.

**Spec:** [2026-12-29-github-login-design.md](../specs/2026-12-29-github-login-design.md)

## Global Constraints
- Only `https://github.com/login/device/code` and `https://github.com/login/oauth/access_token` receive login requests. No client secret anywhere.
- `GitHubClient._request` stays the only path that sends a token to the API: REST GET and the one fixed query.
- Order of access: `GITHUB_TOKEN`, `.env` (or `--env-file`), `~/.config/dependaboard/.env`, saved sign-in. No `gh`.
- Renew when less than 10 minutes are left.
- Every token, renewal key and device code goes to `RedactingFormatter.add_secret` before anything else can log it. Never in a page, an error, a `repr` or test output. The browser gets the user code only.
- POST routes use `is_same_origin`. CSP unchanged, no inline script or style.
- Tests pass `tmp_path` and mock GitHub with `respx`; they never touch the real file.
- Imports at file top. `uv run ruff check --fix && uv run ruff format` and `uv run ty check` before each commit. Run only the affected test files, the full suite at the end.

## Review Focus
1. Two processes renew at once: the loser must pick up the winner's keys, not sign the user out (Task 4).
2. Signed out, or signed in as someone else, in one process: the other must not go on serving the old account's alerts (Tasks 5 and 7).
3. The network drops while waiting for the code or while renewing: keep waiting, keep the sign-in (Tasks 3, 4 and 6).
4. "Sign in" is clicked twice, or in two tabs: one code, one background task (Task 6).
5. The sign-in file is damaged or cannot be deleted: a clear message, no crash, no false "signed out" (Tasks 2 and 7).

---

### Task 1: Check the real GitHub App

**Needs the user:** the registered app's client ID and URL name, the app installed on some but not all of their repositories, and a code confirmed on github.com.

**Files:** a throwaway script in the scratchpad, not in the repo.

- [ ] **Step 1: Write the script.** It runs the device flow, keeps the keys in memory only, and prints yes/no and counts: never a key, a repository name or an alert.
- [ ] **Step 2: Run it and note each answer**

| Check | Expected |
|---|---|
| Access token lifetime | 28800 seconds, with a renewal key |
| Renewing without a client secret | Works; the old access token then gets 401 |
| `/user/installations` and its repositories | Exactly as many repositories as the user chose |
| Alerts, `contents/.github/dependabot.yml`, SBOM report on one of them | Not 403 |
| `FIX_QUERY` on a private repository with an open Dependabot pull request | No permission errors, `statusCheckRollup` filled |

- [ ] **Step 3: Record the results** in the design doc under "To check first". If one is not as expected, tell the user before Task 2.

### Task 2: Optional token, and the sign-in file

**Files:**
- Modify: `src/dependaboard/auth.py`, `src/dependaboard/cli.py`, `src/dependaboard/store.py`
- Test: `tests/test_auth.py`, `tests/test_cli.py`, `tests/test_store.py`

**Interfaces, produces:**
- `auth.resolve_token(env, env_file) -> str | None`: None when no source has a token. `AuthError` only for a malformed one. All `gh` code and its tests go.
- `store.Login`: frozen dataclass `account_id: int`, `account: str`, `access_token: str`, `expires_at: datetime`, `refresh_token: str`; both keys have `repr=False`.
- `store.LoginStore(path: Path | None)` with `load() -> Login | None`, `save(login) -> bool`, `delete() -> bool` (True when the file is gone), and `store.make_login_store()` for `~/.config/dependaboard/login.json`.
- `store._write` returns whether it saved.

- [ ] **Step 1: Failing tests**
  - `test_no_source_gives_none`; `test_gh_is_never_run` (patch `subprocess.run` to fail the test).
  - `test_login_round_trip`; `test_login_repr_hides_the_keys`; `test_login_file_is_private_to_the_user` (like the snapshot test).
  - `test_damaged_login_file_is_ignored_with_a_warning`: the warning holds the path, not the contents.
  - `test_delete_reports_a_file_that_stays`: `Path.unlink` raises `PermissionError`, result False; a missing file gives True.
  - `test_main_without_token_returns_2`: until Task 8 the CLI still exits with 2 when there is no token.
- [ ] **Step 2: Run them, expect FAIL**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run the three files, expect PASS**
- [ ] **Step 5: Commit** `feat: sign-in file; stop using the gh token`

### Task 3: Talk to GitHub's login endpoints

**Files:** Create `src/dependaboard/github_login.py`, `tests/test_github_login.py`

**Interfaces, produces:**
- Constants `CLIENT_ID`, `APP_SLUG`, `VERIFY_URL = "https://github.com/login/device"`, `INSTALL_URL = f"https://github.com/apps/{APP_SLUG}/installations/new"`, `REVOKE_URL = "https://github.com/settings/apps/authorizations"`.
- `DeviceCode(user_code: str, device_code: str (repr=False), interval: int, expires_in: int)`; `Keys(access_token, refresh_token (both repr=False), expires_in: int)`.
- `LoginRefused(Exception)` with `code: str`, GitHub's error word if it is a known one, else `"unknown"`.
- `class GitHubLogin(on_secret: Callable[[str], None])` with `async request_code() -> DeviceCode`, `async poll(device_code: str) -> Keys`, `async renew(refresh_token: str) -> Keys`. No connection, a 5xx or an answer of the wrong shape raises `FetchError(RepoStatus.ERROR, ...)`.

- [ ] **Step 1: Failing tests**
  - Each call posts to the exact address with the exact fields, and no `client_secret`.
  - `poll` raises `LoginRefused` for `authorization_pending`, `slow_down`, `expired_token` and `access_denied` (GitHub sends these with status 200); an unlisted word gives `"unknown"`.
  - A user code that does not match `[A-Z0-9]{4}-[A-Z0-9]{4}`, a missing key, an interval that is not a positive number, an answer that is not JSON: `FetchError`, without the answer's text in message or log.
  - Every key is passed to `on_secret`; a redirect is not followed.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement** with `httpx.AsyncClient`, `Accept: application/json`, the existing `TIMEOUT`, no redirects.
- [ ] **Step 4: Run, expect PASS**
- [ ] **Step 5: Commit** `feat: client for GitHub's device login`

### Task 4: Access that renews itself

**Files:**
- Create: `src/dependaboard/access.py`, `tests/test_access.py`
- Modify: `src/dependaboard/github.py`, `src/dependaboard/sbom_fetch.py`, `src/dependaboard/store.py`, `src/dependaboard/cli.py`
- Test: also `tests/test_github.py`, `tests/test_sbom.py`, `tests/test_store.py`, `tests/test_cli.py`

**Interfaces**
- Consumes: `LoginStore`, `Login`, `GitHubLogin`.
- Produces in `github.py`:
  - `class Setup(StrEnum)`: `SIGN_IN`, `ENDED`, `CHOOSE_REPOS`; `class SetupNeeded(FetchError)` with `setup: Setup`.
  - `class TokenRejected(FetchError)`, which `classify_error` returns for 401, with today's status and message.
  - `class Access(Protocol)`: `account: str | None` (None for a fixed token), `async token() -> str`, `key() -> str`, `rejected(token: str) -> None`.
  - `make_fetcher(access, ...)` and `make_sbom_fetcher(access)` take an `Access` instead of a token.
- Produces in `access.py`: `FixedAccess(token)`, `LoginAccess(store, github, clock, on_secret, retry_wait=1.0)`.
- `make_store` and `make_sbom_store` take `key: Callable[[], str]`, read at every load and save.

**Rules for `LoginAccess`**
- `token()` reads the file every time, so a sign-in or sign-out in another process counts at once. No login: `SetupNeeded(SIGN_IN)`.
- At least 10 minutes left: return it. Less: renew inside one `asyncio.Lock`, reading the file again after getting the lock.
- `LoginRefused("bad_refresh_token")`: wait `retry_wait`, read again; if the file has another renewal key use that login, else delete it and raise `SetupNeeded(ENDED)`. Any other refusal is a `FetchError` and keeps the login.
- If saving fails, keep the new login in memory, prefer it over the file until a save works, and warn once.
- `rejected(token)`: if the file still holds this token, delete it and raise `SetupNeeded(ENDED)`; otherwise return, and the fetcher tries once more with the new one.
- `key()` is `f"account:{account_id}"`; `FixedAccess.key()` is the token. `store_key` hashes either, as today.

- [ ] **Step 1: Failing tests**, one for each rule, plus:
  - `test_two_fetches_at_once_renew_once`: snapshot and SBOM fetch together, one POST.
  - `test_another_process_renewed_first`: the file changes during the wait, and the user stays signed in.
  - `test_network_error_keeps_the_login`.
  - `test_saved_alerts_survive_a_renewal`: same store key before and after, another key for another account.
  - `test_fixed_token_rejected_shows_the_error_page`: a 401 with `GITHUB_TOKEN` stays today's error.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run the five files, expect PASS**
- [ ] **Step 5: Commit** `feat: access that renews itself`

### Task 5: Repositories from the installations, and no stale account

**Files:**
- Modify: `src/dependaboard/github.py`, `src/dependaboard/cache.py`, `src/dependaboard/sbom_cache.py`, `src/dependaboard/store.py`
- Test: `tests/test_github.py`, `tests/test_cache.py`, `tests/test_sbom.py`, `tests/test_store.py`

**Interfaces, produces:**
- `GitHubClient.list_installed_repos(account: str, include_forks, include_archived) -> list[Repo]`; `fetch_snapshot` uses it when `access.account` is set. `_paginate` gets `items_key: str | None = None` for answers that wrap the list.
- `GitHubClient.fetch_account() -> tuple[int, str]` from `GET /user`.
- `SnapshotCache.clear()`, `SbomCache.clear()`: cancel the running fetch, empty the memory, forget the refresh limit. `SnapshotStore.delete()`, `SbomStore.delete()`, `SeenStore.clear()`: also remove the file, True when it is gone.

- [ ] **Step 1: Failing tests**
  - Repositories of two installations and several pages are joined; a suspended installation is skipped; repositories of another owner are left out, comparing names without case; the fork and archive flags apply.
  - No repository before the flags apply: `SetupNeeded(CHOOSE_REPOS)`. All of them left out by the flags: an empty snapshot, as today.
  - `test_setup_needed_drops_the_old_alerts`: after `SetupNeeded`, `cache.get()` raises instead of serving expired data, and `snapshot` is None.
  - Other fetch errors still serve the old data.
  - `test_clear_during_a_fetch_saves_nothing`: the cancelled fetch does not bring the old account's file back.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run the four files, expect PASS**
- [ ] **Step 5: Commit** `feat: watch the repositories chosen at sign-in`

### Task 6: The sign-in pages

**Files:**
- Create: `src/dependaboard/login_flow.py`, `src/dependaboard/templates/signin.html`, `src/dependaboard/static/login.js`, `tests/test_login_flow.py`, `tests/test_signin_page.py`, `tests/test_login_js.py`
- Modify: `src/dependaboard/app.py`, `src/dependaboard/static/style.css`

**Interfaces**
- Consumes: `GitHubLogin`, `LoginStore`, `SetupNeeded`, `fetch_account`, the `clear` methods.
- Produces:
  - `class LoginState(StrEnum)`: `IDLE`, `WAITING`, `EXPIRED`, `DENIED`, `FAILED`, `SIGNED_OUT`.
  - `class LoginFlow(github, store, fetch_account, on_change)`: `state`, `user_code`, `async start()`, `cancel()`, `sign_out() -> bool`, `async aclose()`. `on_change` empties the caches after a sign-in and a sign-out.
  - `create_app(..., login: LoginFlow | None = None, access: Access | None = None)`.
  - Routes: `POST /login/start`, `POST /login/cancel`, `GET /login/status` (`{"state": ...}` only), `POST /login/sign-out`. With a fixed token they answer 404.

**Behavior**
- `GET /` renders `signin.html` with status 200 on `SetupNeeded`. The page has four views: start, code, choose repositories, and a notice (ended, expired, denied, failed, signed out) above the start view. Copy as in the design's sketches.
- The flow waits `interval` seconds between polls and 5 more after `slow_down`. A `FetchError` while polling does not end it; the code's expiry does.
- The code view has `data-copy` on a `button.copy` (existing `copy.js`), a link to `VERIFY_URL` with `target="_blank" rel="noopener noreferrer"`, and a cancel button. `login.js` asks `/login/status` every 2 seconds and reloads when it is no longer `waiting`; without JavaScript a `<noscript>` refresh every 5 seconds does it.
- "Check again" is the existing `POST /refresh`.

- [ ] **Step 1: Failing tests**
  - Flow, with a fake clock and sleep: pending, then success saves the login and calls `on_change` once; `slow_down` lengthens the wait; expired and denied; the network drops once and the flow goes on; `fetch_account` fails and the state is `FAILED` with nothing saved.
  - `test_second_start_keeps_the_first_code`; `test_cancel_then_start_gives_a_new_code`; `test_shutdown_ends_the_wait`.
  - Page: each view shows its text and one `h1`; no key or device code in any page or in `/login/status`; each POST from another origin gets 403; with a fixed token there is no sign-in route.
  - Script: reloads on a change, keeps asking after one failed request, stops after 5.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run the new files, `test_app.py` and `test_style.py`, expect PASS**
- [ ] **Step 5: Commit** `feat: sign in with GitHub on the page`

### Task 7: Account name, change repositories, sign out

**Files:**
- Modify: `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/templates/signin.html`, `src/dependaboard/static/style.css`
- Test: `tests/test_page.py`, `tests/test_signin_page.py`

- [ ] **Step 1: Failing tests**
  - The header shows the account name and "Sign out", the watch card links to `INSTALL_URL` as "Change repositories"; with a fixed token none of the three.
  - Sign out removes the sign-in, snapshot, SBOM and seen files, goes to `/`, and that page links to `REVOKE_URL`.
  - `test_sign_out_that_cannot_delete_says_so`: a file that stays gives an error page naming its path.
  - Signing in as another account shows none of the first one's alerts, with a fetch of the first still running.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement.** The header must not get taller at 360, 640 and 1440 px; the account name is cut with an ellipsis.
- [ ] **Step 4: Run both files and `test_style.py`, expect PASS**
- [ ] **Step 5: Commit** `feat: show the account and sign out`

### Task 8: Wire it up

**Files:**
- Modify: `src/dependaboard/cli.py`, `src/dependaboard/mcp_server.py`, `src/dependaboard/app.py`
- Test: `tests/test_cli.py`, `tests/test_mcp_server.py`

- [ ] **Step 1: Failing tests**
  - Without a token `main()` starts the server with a `LoginAccess` and a flow; with one, a `FixedAccess` and no flow. A malformed token still returns 2.
  - The redactor knows the keys from the file and the renewed ones.
  - `dependaboard mcp` without a sign-in starts; a tool answers "Not signed in. Run `dependaboard` and sign in, or set GITHUB_TOKEN." and works once the file exists, without a restart. `CHOOSE_REPOS` and `ENDED` have their own message.
  - After a sign-out elsewhere a tool gives that error instead of old alerts.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement.** `AUTH_HINT` no longer mentions `gh`.
- [ ] **Step 4: Run both files, expect PASS**
- [ ] **Step 5: Commit** `feat: start without a token`

### Task 9: Docs and final checks

**Files:**
- Create: `docs/adr/0026-sign-in-with-github.md`
- Modify: status lines of ADR 0014 and 0002, `docs/adr/README.md`, `docs/wiki/setup-and-tokens.md`, `architecture.md`, `troubleshooting.md`, `development.md` (the GitHub App's settings), `docs/glossary.md`, `docs/references.md`, `docs/README.md`, `README.md`, `CLAUDE.md`, `.env.example`, the design doc's status

- [ ] **Step 1: Write the docs.** ADR 0026 supersedes 0014 and says what changes in 0002: the sign-in is saved on disk, and two fixed POST addresses on github.com.
- [ ] **Step 2: Search for leftovers.** `grep -rn "gh auth\|gh CLI" src docs README.md CLAUDE.md .env.example` finds only older ADRs, plans and specs.
- [ ] **Step 3: Full gate**, tests split into parallel parts: all pass, coverage at least 80%; ruff and ty clean.
- [ ] **Step 4: Real browser** with a fake GitHub: every view, dark and light, 360, 720 and 1440 px, with and without JavaScript; axe finds no WCAG A/AA problem; no CSP message.
- [ ] **Step 5: Real sign-in** by the user, with `GITHUB_TOKEN` out of the way: sign in, restart, sign out.
- [ ] **Step 6: Commit** `docs: record the GitHub sign-in`
