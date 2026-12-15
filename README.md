# dependaboard

A local, read-only dashboard for Dependabot alerts. It lists every open alert across the GitHub repos you own, with filters, sorting and five charts, including open alerts over time (a stacked area chart by severity, with a range dropdown, built from fixed and dismissed alerts too). Nothing is ever written to GitHub. The table also flags alerts whose Dependabot fix attempt failed (⚠), tags dev-only and transitive dependencies, and shows EPSS exploit likelihood.

## Install

```bash
uv sync
```

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

To run `dependaboard` from any directory, install it as a uv tool from the repo root and put the token in `~/.config/dependaboard/.env` (see below):

```bash
uv tool install --reinstall .       # repeat after pulling changes
```

## Token setup

Create a fine-grained personal access token at <https://github.com/settings/personal-access-tokens/new> with:

- Repository access: **All repositories**
- Repository permissions: **Dependabot alerts: Read-only** and **Metadata: Read-only**

Then provide it in one of these ways. The first match wins:

1. Environment variable: `export GITHUB_TOKEN=github_pat_...`
2. A git-ignored `.env` file in the working directory containing `GITHUB_TOKEN=...` (start from `cp .env.example .env`). Use `--env-file PATH` to point elsewhere. The file is read directly and never loaded into `os.environ`.
3. `~/.config/dependaboard/.env`, in the same format (on Windows, `%USERPROFILE%\.config\dependaboard\.env`). It is found from any directory.
4. Fallback: the `gh` CLI (`gh auth token`). Its token usually has broader scopes than needed, so dependaboard logs a warning. Prefer options 1 to 3.

A classic token needs the `security_events` scope (or `repo` for private repos). With `gh`, run `gh auth refresh -s security_events`.

## Usage

```bash
uv run dependaboard                 # serves http://127.0.0.1:8000 and opens the browser
uv run dependaboard --port 8765 --no-browser
```

| Flag | Default | Meaning |
|---|---|---|
| `--port N` | 8000 | Port to bind on 127.0.0.1 (1024-65535) |
| `--no-browser` | off | Do not open the browser |
| `--include-forks` | off | Include forked repos |
| `--include-archived` | off | Include archived repos |
| `--log-level L` | INFO | DEBUG, INFO, WARNING or ERROR |
| `--env-file PATH` | `.env` | File to read `GITHUB_TOKEN` from, before the per-user file |

The first page load fetches all alerts; the **Refresh** button fetches again. Repos where alerts are off, or where fetching failed, are listed separately. See [troubleshooting](docs/wiki/troubleshooting.md).

## Charts and updating Chart.js

Charts use a vendored, hash-pinned Chart.js 4.x (`src/dependaboard/static/vendor/chart.umd.min.js`). Dependabot cannot update it, so update it by hand:

1. Download the new `chart.umd.min.js` (or `.umd.js`, whichever the current file is) from the Chart.js release and replace the vendored file.
2. Update `src/dependaboard/static/vendor/CHARTJS_VERSION` (line 1 version, line 2 `sha512-` SRI hash).
3. Update `CHARTJS_SHA256` in `tests/test_charts.py`.
4. Run `uv run pytest tests/test_charts.py`.

## Development

```bash
uv run pre-commit install
uv run pytest --cov
```

More in the [docs index](docs/README.md): architecture, security model, ADRs, glossary and TODO.
