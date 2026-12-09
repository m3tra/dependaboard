# dependaboard: failed-fix marker and risk signals (design)

## Intent

Weekly check-in answers "what needs me?". An alert whose Dependabot fix PR failed will never fix itself, and today the dashboard cannot tell it apart from one that is about to. The user wants a small symbol in its own column for those alerts, plus a few more signals that show how risky an alert is.

## Decisions (made with the user)

- Failed-fix marker comes from GitHub GraphQL `RepositoryVulnerabilityAlert.dependabotUpdate { error { title errorType } }`. REST has no such field.
- This needs POST, so a new ADR (0010) relaxes ADR 0001's "GET only" to "no writes": REST GET plus one fixed read-only GraphQL query.
- Extra signals, all already in the REST alert JSON we fetch (field names checked against GitHub's published OpenAPI description): `dependency.scope` (runtime/development), `dependency.relationship` (direct/transitive), `security_advisory.epss.percentage`, `security_advisory.cvss.score`.
- Rejected: guessing from "patch exists but no open Dependabot PR". Noisy (grouped PRs, ignore rules) and costs a call per repo.

## Approaches considered

| Option | Trade-off | Verdict |
|---|---|---|
| A. REST stays the source of truth; GraphQL is best-effort enrichment merged by alert number | Page never breaks on a GraphQL failure; two code paths | **Picked** (my call) |
| B. Replace REST with GraphQL entirely | One path, but rewrites working, tested fetch code and changes status classification | Not picked |
| C. Heuristic from open PRs (REST only) | No ADR change; unreliable | Not picked |

## Goals

- A narrow "Fix" column: a warning symbol when the fix attempt failed, hover/`title` text with the error title, accessible text for screen readers. Blank when no failure. A distinct "?" when status could not be fetched.
- "Patched in" shows an explicit "no fix" instead of a dash when no patched version exists.
- Package cell shows small tags "dev" (development scope) and "transitive" next to the monospace name.
- New sortable "EPSS" column (percent, two decimals because typical EPSS is below 1%; GitHub sends a 0 to 1 fraction, so the parser multiplies by 100) and the CVSS score in its hover text. Missing value renders "—" and sorts last.
- A page-level notice "Fix status unavailable for N repos" when GraphQL failed for some repos.

## Non-goals

- Timestamp or "how long ago" for the failure (GitHub does not expose one).
- Dependabot PR links, dismiss actions, any mutation.
- Reachability verdict (REST now has `reachability`); noted in TODO as a v2 idea.

## Anti-goals

- Any GraphQL `mutation`, or a query built from user or API data.
- A GraphQL failure breaking the page or hiding REST data.
- Weakening CSP, autoescaping, or the existing request guards.

## Design

### Model (`models.py`)
- `Alert` gains `scope: str | None`, `relationship: str | None`, `epss: float | None`, `cvss: float | None` (all tolerant parsing: wrong type gives None) and `fix_failure: FixFailure | None` plus `fix_status: FixStatus` enum `OK | FAILED | UNKNOWN` (default `UNKNOWN` until enriched).
- `FixFailure(title: str)`: title only, truncated to 200 chars. The error body is never stored or logged.

### GitHub client (`github.py`)
- `GitHubClient` gets `_post_query(query, variables)` beside `_get`. Both share one guarded request path (rate-limit flag, timeouts, error classification, no redirects). `_post_query` posts only to `API_BASE + "/graphql"`.
- One module constant holds the query text. Variables are `owner`, `name`, `cursor`. Nothing is interpolated into the query.
- Query lists open alerts for one repo (`first: 100`, cursor-paginated, capped at `MAX_PAGES`) returning `number` and `dependabotUpdate.error.{title, errorType}`.
- GraphQL answers HTTP 200 with an `errors` array on failure: treat a non-empty `errors` or a missing `data` as failure.
- After REST succeeds for a repo, fetch fix status and merge by alert number. Alert in REST but absent in GraphQL (race): `UNKNOWN`. Any GraphQL failure: all that repo's alerts `UNKNOWN`, a WARNING log with repo name only. Concurrency and progress reuse the existing semaphore.
- Rate limiting from GraphQL sets the same `rate_limited` flag.

### View and template
- `view.py`: `epss` becomes a sort key (None last, both directions). Allow-listed like the other keys.
- `index.html`: new columns and tags as in Goals. Error title rendered through autoescape only; no `|safe`, no inline style.

### Docs
- ADR 0010: relax read-only rule. ADR 0001 status gets "Amended by 0010" (body untouched). Update ADR 0002 and `docs/wiki/architecture.md` where they say "GET only". Remove the item from `docs/TODO.md`.

## Constraints
- Same bar as v1: ruff and ty clean, branch coverage at least 80%, non-vacuous tests (mutation-check the new guards).
- Token never logged or rendered. Query is a constant.

## Tests (behaviour)
- The existing "every outbound request is GET" test becomes: every request is a GET, or a POST to `/graphql` whose body is a `query` with no `mutation` token and whose variables are only owner, name, cursor.
- Merge by number; failed, ok, unknown cases; absent alert; pagination and page cap.
- GraphQL 200-with-errors, 401/403/5xx, timeout, bad JSON, rate limit: REST data still shown, alerts `UNKNOWN`, notice shown.
- Error title containing `"><script>` is escaped; over-long title truncated; body never appears in output or logs.
- Parser: scope, relationship, EPSS, CVSS missing, null, wrong type. EPSS sort with None in both directions.
- Template: marker, "?" state, tags, "no fix", unavailable notice, no `style=` attribute.

## Left to the builder
- Symbol glyph and column order. Whether `_post_query` and `_get` share a helper or a small base method. Exact GraphQL field spelling, to be confirmed against GitHub's GraphQL schema when writing the plan. Whether the fine-grained PAT "Dependabot alerts: read" permission covers the GraphQL query; if not, README and the "token lacks access" hint change.
