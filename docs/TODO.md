# TODO

Deferred review items (all low severity) and v2 ideas. Items cite symbols, not line numbers, since those drift.

## Logging
- `RedactingFormatter` does not match base64 of the token at other alignments (token embedded after a prefix, e.g. `user:token` basic auth). The token is never sent in such a form by this app.

## Static assets
- `static/vendor/chart.umd.min.js` (last line): the `sourceMappingURL` comment causes a 404 in devtools. The vendored file is kept unmodified on purpose.

## Fix commands
- The `requirements.txt` command does nothing for some ranges: `pur` 7.4.0 moves `==2.32.3` and `>=2.31`, but leaves `~=2.31.0`, `<=2.31` and `>=2.31,<2.32.4` alone, while ADR 0023 says it leaves all ranges alone. `Alert.installed` now holds the range, so the command can be hidden there.

- Only `package-lock.json` is checked for packages that hold a fix back (ADR 0029). Yarn, pnpm, uv, Poetry, Bundler and Composer stay inside version ranges too; they only get a note.

## Sign-in
- A damaged `login.json` shows the normal sign-in page; only the log says that it could not be read.
- If the network drops between the confirmed code and `GET /user`, the user has to enter a new code.
- Check with a private repository that has an open Dependabot pull request that its state (Checks and Commit statuses) can be read with a sign-in.
- Publish on PyPI, so people can start it with `uvx dependaboard`. Check the licenses of the dependencies in CI then (`pip-licenses`).
- Keep the sign-in in the system's keychain where there is one.

## Misc
- Starlette's TestClient emits a deprecation warning ("install `httpx2` instead"), so test output isn't pristine.

## v2 ideas
- Reachability: REST alerts now carry a `reachability` verdict (is a vulnerable function reachable from the repo's code). Show it as another risk signal. GitHub exposes no timestamp for failed Dependabot fixes, so "how long ago" stays unavailable.
- Dismiss action (needs a write token and a new ADR; v1 is read-only per ADR 0001).
- Trend history across restarts: the trend is rebuilt from GitHub's closed alerts each fetch; keeping more than the latest snapshot would add history for reopened alerts.
- Organization repos and repos where the user is a collaborator.
