# Sign in with GitHub: design

Status: Built 2026-12-30, approved 2026-12-29. Decisions: [ADR 0026](../../adr/0026-sign-in-with-github.md). Build plan: [2026-12-29-github-login.md](../plans/2026-12-29-github-login.md).

## Intent
Today everyone who runs dependaboard must create a GitHub token, paste it into a file and replace it when it expires. The app is meant to become public, and that step is the hardest part of starting. Signing in should replace it: click, confirm on github.com, see your alerts.

GitHub's API still needs a token. GitHub issues it at sign-in and the app renews it; the user never sees it.

## Goals
- A new user gets from the first start to their alerts without creating or pasting a token.
- Signing in lasts across restarts, and as long as the app is used at least once every 6 months.
- Access is read-only, and the user picks the repositories.
- The web page and `dependaboard mcp` share one sign-in.
- `GITHUB_TOKEN` and the `.env` files work as before.

## Non-goals
- Publishing on PyPI: the next piece of work, with its own design. It also needs a license, which the repo does not have.
- A hosted version or a TypeScript port.
- Several accounts at once, organization repositories, GitHub Enterprise.
- Signing in from the terminal.

## Anti-goals
- A client secret in the code, or a server of ours between the user and GitHub.
- A permission that can write.
- Showing no alerts when the truth is "not signed in" or "no repositories chosen".
- Losing the sign-in because the network was down.

## Approaches
**How the app is offered.** A: a local app that people run themselves. B: a TypeScript rewrite on GitHub Pages, plus a small login server, because GitHub's login endpoints refuse calls from other websites. C: the Python app hosted for everyone, with every user's access on one server. The user picked A.

**How to sign in**
1. A GitHub App with the device flow (picked). The user confirms a short code on github.com. Only the public client ID ships with the code; [renewing needs no secret either](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens).
2. A GitHub App with a browser redirect: one step less, but the token exchange needs a client secret, which cannot be kept secret in a public app.
3. An OAuth App: no install step, but [private repositories need the `repo` scope](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps), which can write.

**Where the sign-in is kept**
1. A file only the user can read, `~/.config/dependaboard/login.json` (picked). It is as safe as the `.env` file that holds a token there today, and works the same on every system.
2. The system's keychain, through the `keyring` package. Safer against a copied home folder, but it adds a dependency, and Linux without a desktop has no keychain, so the file would be needed anyway. It can be added later without changing the rest.
3. Memory only: a new sign-in at every start.

## The GitHub App
Registered once by the owner of this project. Its client ID and URL name are constants in the code; both are public.

| Setting | Value |
|---|---|
| Device flow | On |
| Expiring user tokens | On |
| Webhook | Off |
| Who can install it | Any account |

| Repository permission, all read-only | Used for |
|---|---|
| Metadata | Required by GitHub |
| Dependabot alerts | The alerts |
| Pull requests | The open Dependabot pull request |
| Commit statuses, Checks | Whether that pull request can be merged |
| Contents | Package search (SBOMs) and the missing `dependabot.yml` warning |

GitHub describes Contents as read access to code. The app reads only the SBOM and `.github/dependabot.yml`, and the sign-in page says so. Without this permission, both features stop working for private repositories.

## What the user sees
**1. Not signed in.** `/` shows this page instead of an error, and the app no longer exits when it finds no token.

```text
Sign in to see your Dependabot alerts
dependaboard only reads. Your access stays on this computer.
[Sign in with GitHub]
Prefer a token? Set GITHUB_TOKEN and restart.
```

**2. The code**

```text
Enter this code on GitHub
WDJB-MJHT  [Copy]
[Open github.com/login/device]          Waiting for GitHub...      Cancel
```

The page moves on by itself once GitHub confirms. Without JavaScript it reloads itself. An expired code (15 minutes) offers a new one; a refusal on GitHub says so and offers another try.

**3. Choose repositories**, only when the app is installed on none.

```text
Choose the repositories to watch
Signed in as octocat. GitHub asks which repositories dependaboard may read.
[Choose on GitHub]   [Check again]
```

**4. The alerts**, as today. The header adds the account name and "Sign out"; the side column adds "Change repositories", which opens the app's settings on GitHub. With `GITHUB_TOKEN`, none of these three appear.

**Sign out** deletes the saved sign-in, alerts, SBOMs and "seen" mark from the computer. It does not withdraw the permission on GitHub, which needs the client secret, so the page then links to the GitHub setting that does.

## Rules
**Which access is used:** `GITHUB_TOKEN`, then `.env` (or `--env-file`), then `~/.config/dependaboard/.env`, then the saved sign-in. The automatic use of `gh auth token` goes away: that token can usually write, and anyone with `gh` installed would never be offered the sign-in.

**Renewing**
- Access lasts 8 hours. It is renewed before a fetch when less than 10 minutes are left.
- Each renewal key works once, and the web page and the MCP server may run together. So the app reads the file again before renewing, and once more if GitHub refuses the key, in case the other process was first. Within one process only one renewal runs at a time.
- The new keys are saved before they are used. If they cannot be saved, the app goes on in memory and warns.
- If GitHub refuses the key for good, or answers 401, the sign-in page says "Your sign-in has ended". On a network error or a GitHub outage the sign-in is kept and the usual error is shown.

**Repositories.** With a sign-in the list comes from the app's installations (`/user/installations` and their repositories), limited to those the user owns, as today. Forks and archived repositories follow the existing flags. A suspended installation counts as not installed.

**Saved alerts.** They are filed under a hash of the token today. With a sign-in that would discard them at every renewal, so they are filed under the GitHub account ID instead.

**MCP.** `dependaboard mcp` uses the saved sign-in. Without one it starts anyway, and each tool answers with an error that says to run `dependaboard` and sign in. It works after that without a restart.

## Security
- The rule "the token is never written to disk" in ADR 0002 changes. A new ADR records the sign-in and supersedes ADR 0014.
- Calls to `github.com` go to two fixed addresses only: request a code, and get or renew access. These POSTs change nothing in a repository. `GitHubClient` stays the only path that sends the token to the API, still with REST GET and the one fixed query.
- Access tokens, renewal keys and device codes are registered with `RedactingFormatter` as soon as they arrive. Answers from the login endpoints are never logged.
- The page links to the fixed address `https://github.com/login/device`, not to one taken from an answer. The code shown is checked against a strict pattern.
- Starting, cancelling and signing out are POSTs with the existing same-origin check. The browser never receives a token or the device code.
- The CSP does not change.

## To check first, with the real app
The documentation does not settle these, so the first task tries them before anything is built on them:
- The failed-fix GraphQL query and the SBOM report work with this kind of token.
- The Checks permission fills in the pull request state for private repositories.
- An installation limited to some repositories lists exactly those.

**Result, 2026-12-30,** with the app installed on one private and one public repository:

- Access lasts 28800 seconds and comes with a renewal key. Renewing works without a client secret, and the old access then gets a 401.
- The installation lists exactly the chosen repositories.
- Alerts, `.github/dependabot.yml`, the SBOM report and the GraphQL query work on both, without permission errors.
- Not tried: the pull request state, because neither repository had an open Dependabot pull request.

If one fails, that feature degrades as it does today for a token without the permission, and the user hears about it before the build goes on.

## Left to the builder
Module and class names, route names, the exact file format, how the caches are emptied on a change of account, and the wording of errors in the style of the existing ones. Tests pass `tmp_path` and never touch the real file or GitHub.

## Done when
- A new user with no token reaches their alerts through the page, with and without JavaScript.
- A restart, an 8-hour gap and a second process keep the sign-in.
- Expired code, refusal, no installation, revoked access and no network each show their own message.
- No token, renewal key or device code appears in the logs, the page or an error.
- README, wiki, glossary, CLAUDE.md and the ADRs describe the new behavior.
