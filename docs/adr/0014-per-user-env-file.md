# 0014. Token sources: add a per-user env file

## Status
Superseded by [0026](0026-sign-in-with-github.md). Supersedes [0003](0003-token-sources-env-dotenv-gh.md).

## Context
Installed with `uv tool install`, `dependaboard` runs from any directory, but `./.env` is only found in the directory that holds it. Elsewhere the only options were `--env-file` on every run, a `GITHUB_TOKEN` visible to every process, or the broad `gh` token.

## Decision
`auth.resolve_token` tries, in order:
1. `GITHUB_TOKEN` environment variable.
2. `.env` file (`--env-file`, default `./.env`).
3. `~/.config/dependaboard/.env`, the same path on every OS. Skipped if the home directory cannot be determined.
4. `gh auth token` (10 s timeout, fixed argv, no shell), with a warning that its scopes are broader than needed.

Both files are parsed with `dotenv_values`. `os.environ` is never mutated, so child processes (`gh`) do not inherit the token. Unreadable files are skipped with a warning naming the path only.

If none works, `AuthError` is raised and the CLI exits with code 2.

## Consequences
- The installed tool works from any directory without flags.
- Least-privilege sources still win over `gh`, and a local `.env` still overrides the per-user file.
- A missing `--env-file` falls through to the per-user file, as it already did to `gh`.
- The per-user file is plain text outside the repo; its permissions are the user's responsibility.
- Whichever source wins is logged at DEBUG (source name only), and the token is registered with the log redactor right after resolution.
