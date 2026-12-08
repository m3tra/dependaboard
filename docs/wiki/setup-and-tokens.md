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
# or copy the template (cp .env.example .env) and fill in, git-ignored, next to where you run the command:
GITHUB_TOKEN=github_pat_...
# or another path:
uv run dependaboard --env-file ~/secrets/dependaboard.env
```

`.env` is read without touching `os.environ`. Quotes and `export` prefixes follow python-dotenv rules.

## gh fallback

If neither is set and `gh` is installed, `gh auth token` is used and a warning is logged because that token is broad. Classic tokens need `security_events` (`gh auth refresh -s security_events`).

## Malformed token

Whatever the source (env var, `.env` or `gh`), the token is stripped and must be non-empty, printable and free of whitespace. Otherwise the CLI stops with `GitHub token is malformed (contains whitespace or control characters)` and exit code 2. It does not fall through to the next source, and the message never shows the token. Typical causes are a pasted line break, a stray space inside the value or a multi-line quoted value in `.env`. Values in `.env` are taken literally: `${VAR}` is not expanded.

## Failure

With no usable source the CLI logs the reason and exits with code 2.
