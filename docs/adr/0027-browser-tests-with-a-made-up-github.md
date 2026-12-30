# 0027. Browser tests with a made-up GitHub

## Status
Accepted.

## Context
No test opened the app in a real browser. Sign-in, phone width, contrast and the CSP were checked by hand, which nobody repeats before every release. See the [design](../superpowers/specs/2026-12-30-e2e-tests-design.md).

## Decision
- **The real program in its own process.** `tests/e2e/serve.py` turns on `respx`, then calls `cli.main`, so arguments, sign-in, stores, fetch and server are all the real ones. Rejected: the app with a stub fetcher, which skips the places where the parts meet.
- **No setting for GitHub's address.** A fake server would need one, and in a public app such a setting could send a user's token elsewhere.
- **Playwright with Chromium, axe for accessibility.** Both are development dependencies. No screenshot comparison, since pictures differ between computers, and no automatic retries.
- **Separate from the other tests.** They need a downloaded browser and are slower, so a plain `pytest` skips them, CI has a job for them, and they do not count towards coverage.
- **No split into unit and integration tests.** The other tests are all offline and fast, and one test file per module is easy to find.

## Consequences
- A change that breaks a main flow in the browser fails CI.
- A new kind of request to GitHub needs an answer in `serve.py` as well.
- The made-up answers can differ from the real GitHub. Only a real sign-in shows that.
- axe finds only part of all accessibility problems; keyboard use and wording still need a person.
- After an update of Playwright, developers download its browser again.
