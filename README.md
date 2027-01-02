# dependaboard

A local, read-only dashboard for Dependabot alerts. It lists every open alert across the GitHub repos you own, with filters, sorting, a chart of open alerts over time (built from fixed and dismissed alerts too) and a bar per repository. Nothing is ever written to GitHub. The table shows the installed version of each package next to the version with the fix, and the next step for each alert: the state of an open Dependabot pull request (ready to merge, checks running or failing, conflicts, blocked) with a link to it, or what to update by hand and why Dependabot could not. The page also warns about repos with Dependabot alerts off or no `.github/dependabot.yml` (checked best effort), lists development-only alerts in their own table, tags transitive ones, and shows CVSS scores and the odds of being exploited (EPSS). Where there is a fix but no pull request, click the command to copy it; it updates the package with your package manager (npm, Yarn, pnpm, uv, Poetry, Cargo, Go, Maven and more). Where no command can do it, you copy the fixed version to set by hand. Tabs group the alerts by next step (ready to merge, update by hand, PR needs work, no fix yet and so on) and show how many your other filters leave in each. Search by package, CVE, GHSA ID or summary text; a search also lists every repo that uses a matching package, from GitHub's SBOMs, even without an alert. Alerts without a fix are hidden at first; untick **Fix available only** or open the **No fix yet** tab to see them. Alerts that one pull request fixes stand together, the worst first and the others indented below it. Switch from **Alerts** to **Packages** to see one row per package across all repos, which opens to its alerts.

## Install

```bash
uv sync
```

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

To run `dependaboard` from any directory, install it as a uv tool from the repo root:

```bash
uv tool install --reinstall .       # repeat after pulling changes
```

## Sign in

Start dependaboard and click **Sign in with GitHub**. Enter the code it shows on github.com, then choose the repositories it may read. You do this once; the sign-in lasts as long as you use it at least every 6 months.

Access is read-only. GitHub's page mentions read access to code: dependaboard uses it only for the list of packages in a repository, to see whether it has a `dependabot.yml`, and to read `package-lock.json`, which tells whether npm can install a fix. Your access is saved on your computer in `~/.config/dependaboard/login.json` (plain text) and sent only to GitHub. **Sign out** deletes it together with the saved alerts; the page then links to the GitHub setting that withdraws the permission.

### Or use a token

A token wins over the sign-in. Create a fine-grained personal access token at <https://github.com/settings/personal-access-tokens/new> with:

- Repository access: **All repositories**
- Repository permissions: **Dependabot alerts: Read-only** and **Metadata: Read-only**
- Optional, for private repos: **Pull requests: Read-only** (alerts with an open Dependabot pull request), **Commit statuses: Read-only** (the pull request's state; without it the Next step cell says "Missing permission") and **Contents: Read-only** (the "No dependabot.yml" warning, commands for npm packages that another package holds back, and searching packages in SBOMs). Without them those features show nothing for private repos; everything else still works.

Then provide it in one of these ways. The first match wins:

1. Environment variable: `export GITHUB_TOKEN=github_pat_...`
2. A git-ignored `.env` file in the working directory containing `GITHUB_TOKEN=...` (start from `cp .env.example .env`). Use `--env-file PATH` to point elsewhere. The file is read directly and never loaded into `os.environ`.
3. `~/.config/dependaboard/.env`, in the same format (on Windows, `%USERPROFILE%\.config\dependaboard\.env`). It is found from any directory.

A classic token needs the `security_events` scope (or `repo` for private repos).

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

The first page load fetches all alerts, unless a recent run saved them; the **Refresh** button fetches again. Repos where alerts are off, or where fetching failed, are listed separately. See [troubleshooting](docs/wiki/troubleshooting.md).

The bar at the top shows how many alerts there are of each severity, after your other filters; click a severity to filter by it, and again to clear it. The line beside it counts alerts that are new or closed since you last pressed **Mark as seen**. New ones carry a `new` tag, and **Show new** lists only those. This is kept in `~/.cache/dependaboard/seen.json` on your computer; delete it to start over.

Package lists (SBOMs) load in the background and are kept for 24 hours in `~/.cache/dependaboard/sbom.json`; delete it before starting to load them again. Repos with the dependency graph off have none.

Alerts are cached for 5 minutes, also across restarts: the last result is saved in `~/.cache/dependaboard/snapshot.json` (plain text, readable only by you on macOS and Linux; delete it any time). Opening or filtering the page after that shows the cached data and fetches new data behind it. **Refresh** fetches sooner, at most once a minute.

## Use from an agent (MCP)

`dependaboard mcp` runs a read-only [MCP](https://modelcontextprotocol.io) server on stdin/stdout instead of the web page. The agent's MCP client starts it. Install the tool and sign in once on the web page (or set a token, see above), then register it, for example in Claude Code:

```bash
claude mcp add dependaboard -- dependaboard mcp
```

| Tool | What it does |
|---|---|
| `get_alert_summary` | Counts by severity, next action, ecosystem and repo |
| `list_alerts` | Alerts with their installed version, next action and fix command; filters, search, sorting and paging; advisory text only on request |
| `refresh_alerts` | Fetches from GitHub now, at most once a minute |

`--include-forks`, `--include-archived`, `--log-level` and `--env-file` work here too. Details: [MCP server](docs/wiki/mcp-server.md).

## Charts and updating Chart.js

Charts use a vendored, hash-pinned Chart.js 4.x (`src/dependaboard/static/vendor/chart.umd.min.js`). Dependabot cannot update it, so update it by hand:

1. Download the new `chart.umd.min.js` (or `.umd.js`, whichever the current file is) from the Chart.js release and replace the vendored file.
2. Update `src/dependaboard/static/vendor/CHARTJS_VERSION` (line 1 version, line 2 `sha512-` SRI hash).
3. Update `CHARTJS_SHA256` in `tests/test_charts.py`.
4. Update the versions and copyright lines in `THIRD_PARTY.md`.
5. Run `uv run pytest tests/test_charts.py`.

## Development

```bash
uv run pre-commit install
uv run pytest --cov
uv run playwright install chromium   # once, for the browser tests
uv run pytest tests/e2e
```

More in the [docs index](docs/README.md): architecture, security model, ADRs, glossary and TODO.

## License

[MIT](LICENSE). Bundled work by others: [THIRD_PARTY.md](THIRD_PARTY.md).
