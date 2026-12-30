# 0026. Sign in with GitHub

## Status
Accepted. Supersedes [0014](0014-per-user-env-file.md). Amends [0002](0002-security-posture.md) and [0017](0017-snapshot-saved-on-disk.md).

## Context
Everyone had to create a GitHub token, paste it into a file and replace it when it expired. The app is meant for other people too, and that was the hardest part of starting. GitHub's API still needs a token, so GitHub should issue one at a sign-in and the app should renew it. See the [design](../superpowers/specs/2026-12-29-github-login-design.md).

## Decision
- **A GitHub App with the device flow.** The user confirms a short code on github.com. Only the public client ID ships with the code, and renewing needs no secret either. Rejected: a browser redirect, whose token exchange needs a client secret that a public app cannot keep; an OAuth App, whose scope for private repositories can also write.
- **Sources, first match wins:** `GITHUB_TOKEN`, `.env` (or `--env-file`), `~/.config/dependaboard/.env`, the saved sign-in. `gh auth token` is gone: that token can usually write, and whoever has `gh` would never be offered the sign-in.
- **The sign-in is kept in `~/.config/dependaboard/login.json`,** readable by the user only. It is as safe as the `.env` file next to it. A keychain needs another dependency, and a file as well where there is none.
- **The file is the truth, read at every use.** The web page and MCP servers are separate processes and share one sign-in. A renewal key works once, so a process whose key is refused waits a second and looks for keys another one saved, before it says that the sign-in has ended. It never deletes the file: a slow process and access revoked on GitHub look the same. A 401 leads to a renewal first, for the same reason.
- **Caches follow the account.** Saved alerts and SBOMs are filed under a hash of the account ID, so they survive a renewal. Data of an account that is no longer signed in is dropped at the next read.
- **Repositories come from the app's installations,** limited to those the user owns. None chosen is its own page, never "no alerts".
- **Two POST addresses on github.com** (`login/device/code`, `login/oauth/access_token`) join the read-only API calls. They change nothing in a repository and never get an API request's token.
- **Contents: read** is among the app's permissions, for the SBOMs and the `dependabot.yml` check. GitHub calls it access to code, so the sign-in page says what it is used for.

## Consequences
- A new user reaches their alerts without a token. The app starts without one; only a malformed token still exits with code 2.
- The token is now written to disk, against 0002. Signing out deletes it, with the saved alerts, SBOMs and "seen" mark. It cannot withdraw the permission on GitHub, which needs the client secret, so the page links to the setting that does.
- The sign-in ends after 6 months without use, or when the user revokes it.
- Whoever used the `gh` fallback has to sign in or set a token.
- Losing the GitHub App (its registration belongs to the project's owner) would end every sign-in; tokens would still work.
- The state of a Dependabot pull request in a private repository was not tried with this kind of access. If GitHub denies it, the page says so, as with a token without that permission.
