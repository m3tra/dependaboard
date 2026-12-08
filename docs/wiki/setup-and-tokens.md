# Setup and tokens

## Install

```bash
uv sync
```

## Fine-grained PAT

1. GitHub, Settings, Developer settings, Personal access tokens, Fine-grained tokens, Generate new token.
2. Repository access: All repositories.
3. Permissions: Dependabot alerts: Read-only; Metadata: Read-only (always on).
4. Copy the token.

## Provide the token

Resolution order (see ADR 0003): env var, `.env`, `gh`.

```bash
export GITHUB_TOKEN=github_pat_...
# or, in a git-ignored .env next to where you run the command:
GITHUB_TOKEN=github_pat_...
# or another path:
uv run dependaboard --env-file ~/secrets/dependaboard.env
```

`.env` is read without touching `os.environ`. Quotes and `export` prefixes follow python-dotenv rules.

## gh fallback

If neither is set and `gh` is installed, `gh auth token` is used and a warning is logged because that token is broad. Classic tokens need `security_events` (`gh auth refresh -s security_events`).

## Failure

With no usable source the CLI logs the reason and exits with code 2.
