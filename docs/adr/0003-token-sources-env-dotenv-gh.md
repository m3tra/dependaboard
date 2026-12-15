# 0003. Token sources: env, .env, gh

## Status
Superseded by [0014](0014-per-user-env-file.md)

## Context
The app needs a GitHub token. A fine-grained PAT with only "Dependabot alerts: read" and "Metadata: read" is the least privilege that works. The `gh` CLI token is convenient but broad.

## Decision
`auth.resolve_token` tries, in order:
1. `GITHUB_TOKEN` environment variable.
2. `.env` file (`--env-file`, default `./.env`), parsed with `dotenv_values`. `os.environ` is never mutated, so child processes (`gh`) do not inherit the token. Unreadable files are skipped with a warning naming the path only.
3. `gh auth token` (10 s timeout, fixed argv, no shell), with a warning that its scopes are broader than needed.

If none works, `AuthError` is raised and the CLI exits with code 2.

## Consequences
- Least-privilege sources win over convenience.
- `.env` and `.env.*` are git-ignored.
- Whichever source wins is logged at DEBUG (source name only).
- The token is registered with the log redactor right after resolution.
