# Quality checklist

Every change must meet this checklist. It covers the common SonarQube rule families: security, reliability, maintainability, compatibility and accessibility. Implementers apply it while writing code, and reviewers check every diff against it.

Items marked **[ruff]** are enforced automatically by ruff in pre-commit. The rest need a human (or agent) eye.

## Security
- [ ] **[ruff S]** No hardcoded secrets, `assert` used for control flow outside tests, `shell=True`, `eval`/`exec`, `pickle`, weak hashes or insecure temp files.
- [ ] Untrusted input (GitHub JSON, query params, headers) is validated or allow-listed before use. Nothing is reflected back unescaped.
- [ ] Outbound URLs are built only from fixed bases plus validated path segments. Network calls use `https` only.
- [ ] Secrets never reach logs, exceptions, HTML or disk. Messages carry paths, not full URLs with queries.
- [ ] Regexes run on untrusted input are anchored and have no nested quantifiers (ReDoS).
- [ ] HTTP responses carry the security headers. No debug mode, and error pages are generic.

## Reliability
- [ ] **[ruff BLE, TRY]** No bare or blind `except` that silently swallows errors. A broad catch is allowed only at a boundary, and it must log (`log.exception`) and convert the error. Exception: a logging filter may catch broadly without logging, because logging from inside it would recurse; it must still fail safe (never raise, fall back to a safe value).
- [ ] **[ruff B]** No mutable default arguments. No loop-variable closures.
- [ ] Resources are closed through context managers (`with` / `async with`): HTTP clients, files, subprocesses.
- [ ] **[ruff ASYNC]** No blocking calls (`time.sleep`, sync I/O, `subprocess`) inside `async def`. Every created task is awaited or stored.
- [ ] **[ruff DTZ]** Datetimes are timezone-aware (`datetime.now(UTC)`), never `utcnow()` or naive `now()`.
- [ ] Every external call has a timeout. Loops over external data are bounded.
- [ ] Return types are consistent. `None` is handled explicitly where it can occur.

## Maintainability
- [ ] **[ruff C90]** Cyclomatic complexity ≤ 10 per function. Keep cognitive complexity low: early returns, no nesting deeper than 3 levels.
- [ ] **[ruff PLR]** At most 6 arguments per function, a bounded number of branches and returns, and no magic numbers outside named constants (tests excluded).
- [ ] **[ruff ARG, F]** No unused imports, variables or arguments.
- [ ] **[ruff ERA]** No commented-out code. No TODO without a linked reason.
- [ ] A string literal repeated 3 or more times becomes a constant.
- [ ] No identical `if`/`else` branches and no duplicated logic blocks.
- [ ] **[ruff G]** Logging uses `%`-style args, never f-strings or `.format()` in log calls.
- [ ] **[ruff T20]** No `print` in library code (CLI user output excepted).
- [ ] Names state intent. One responsibility per function and module.

## Compatibility
- [ ] Python 3.12+ only. No deprecated stdlib APIs (`datetime.utcnow`, `asyncio.get_event_loop` outside a running loop).
- [ ] **[ruff PTH]** Paths use `pathlib`. Nothing assumes `/` vs `\`. Files are opened with an explicit `encoding="utf-8"`.
- [ ] Works on Windows, macOS and Linux. No POSIX-only calls or signals.
- [ ] JS runs in current evergreen browsers. Use `const`/`let` (never `var`) and `===`/`!==`. No browser globals beyond `window.Chart`.

## Accessibility (HTML templates)
- [ ] `<html lang="en">`, a meaningful `<title>`, and one `<h1>`. Landmarks: `<header>`, `<main>`.
- [ ] Every form control has a `<label for>`. Buttons have visible text.
- [ ] Data tables use `<th scope="col">` and a `<caption>` (it may be visually hidden).
- [ ] Color is never the only signal: severity shows text as well as color. Text contrast is at least 4.5:1.
- [ ] Each `<canvas>` chart has `role="img"` and an `aria-label` summarizing it, plus a text fallback inside the canvas.
- [ ] Links have descriptive text, or an `aria-label` when the text is just "→". No positive `tabindex`. Focus outlines are not removed.

## Tests
- [ ] Every test asserts observable behavior. No test passes simply because nothing raised, unless "doesn't raise" is the behavior under test, and then it says so in its name.
- [ ] Changes to templates, CSS, JavaScript, the sign-in or `cli.py` pass `uv run pytest tests/e2e`.
- [ ] No skipped or xfail tests without a reason. No sleeps. Tests are deterministic (inject time).
