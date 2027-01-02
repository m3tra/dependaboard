# Setup and tokens

## Install

```bash
uv sync
```

To run `dependaboard` from any directory, install it as a uv tool from the repo root: `uv tool install --reinstall .` (repeat after pulling changes). Then sign in, or put a token in the per-user file below.

## Sign in with GitHub

1. Start `dependaboard` and click **Sign in with GitHub**.
2. Copy the code, open <https://github.com/login/device> and enter it. The page goes on by itself. A code works for 15 minutes.
3. The first time, choose on GitHub which repositories dependaboard may read, then click **Check again**. Only repositories you own are shown. **Change repositories**, in the card about watched repositories, opens the same setting later.

GitHub asks for read access to code (Contents). The app uses it for three things: the list of packages in a repository (SBOM), whether it has a `dependabot.yml`, and the `package-lock.json` of npm alerts without a pull request, to see whether another package holds the fix back. The lock file itself is not saved.

The sign-in is saved in `~/.config/dependaboard/login.json` (on Windows, `%USERPROFILE%\.config\dependaboard\login.json`), in plain text; on Linux and macOS only you can read it. The web page and `dependaboard mcp` share it. GitHub's access lasts 8 hours and is renewed when needed; the sign-in ends after 6 months without use.

**Sign out** deletes the sign-in, the saved alerts, the SBOMs and the "seen" mark from your computer. The permission on GitHub stays until you revoke it at <https://github.com/settings/apps/authorizations>.

Decisions: [ADR 0026](../adr/0026-sign-in-with-github.md).

## Or: use a token

1. GitHub, Settings, Developer settings, Personal access tokens, Fine-grained tokens, Generate new token.
2. Repository access: All repositories.
3. Permissions: Dependabot alerts: Read-only; Metadata: Read-only (always on). Optional for private repos: Pull requests: Read-only (open Dependabot pull requests), Commit statuses: Read-only (their state under Next step, else "Missing permission") and Contents: Read-only (dependabot.yml check, and what holds an npm fix back).
4. Copy the token.

Classic tokens need `security_events` (or `repo` for private repositories).

## Provide the token

The first match wins: env var, `.env` (or `--env-file`), `~/.config/dependaboard/.env`, then the saved sign-in. So while a token is set, the page has no sign-in, account name or sign-out.

```bash
export GITHUB_TOKEN=github_pat_...
# or copy the template (cp .env.example .env) and fill in, git-ignored, next to where you run the command:
GITHUB_TOKEN=github_pat_...
# or another path:
uv run dependaboard --env-file ~/secrets/dependaboard.env
```

The per-user file `~/.config/dependaboard/.env` (on Windows, `%USERPROFILE%\.config\dependaboard\.env`) has the same format and works from any directory. It is used when the env var and the first file give no token, including when `--env-file` names a file that is missing or has no token.

Both files hold the token in plain text. On Linux and macOS, restrict the per-user file with `chmod 600 ~/.config/dependaboard/.env`.

`.env` is read without touching `os.environ`. Quotes and `export` prefixes follow python-dotenv rules.

## Malformed token

Whatever the source (env var or either env file), the token is stripped and must be non-empty, printable and free of whitespace. Otherwise the CLI stops with `GitHub token is malformed (contains whitespace or control characters)` and exit code 2. It does not fall through to the next source, and the message never shows the token. Typical causes are a pasted line break, a stray space inside the value or a multi-line quoted value in `.env`. Values in `.env` are taken literally: `${VAR}` is not expanded.
