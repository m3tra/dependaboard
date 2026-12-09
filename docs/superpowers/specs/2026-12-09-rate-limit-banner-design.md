# Rate-limit banner: design

Status: approved and built. Size: small change (short design).

## Intent

When GitHub rate-limits a fetch, say so prominently on the page. Today a REST limit is only a row in the "Repositories with problems" panel, and GraphQL or closed-history limits show only as "unavailable" notes that don't mention rate limits. The user wants a banner.

## Goals

- A banner at the top of the page whenever any source was rate limited during the last fetch.
- It names which sources were limited: repo alerts (REST), fix status (GraphQL), closed-alert history.
- It shows when the limit resets (UTC time plus "in about N min") when GitHub gave one.
- Existing per-repo status rows and notes stay as they are.

## Non-goals

- No terminal log changes, no desktop or external notifications, no auto-retry or auto-refresh.
- No persistence; the banner reflects only the current snapshot.
- No JS (strict CSP stays).

## Anti-goals

- A missing or malformed reset header must never break the fetch or the page; the banner just omits the reset time.
- Header values are untrusted: parse as integers, bound them, never render raw header text.

## Approaches

- A. Record the limit in the client when it happens and carry it on the snapshot (chosen). Names the source and the reset time.
- B. Infer from per-repo `rate_limited` statuses. Cannot cover GraphQL or history failures and has no reset time. Rejected.

## Design

- `models.RateLimitSource` (StrEnum): `REST`, `GRAPHQL`, `CLOSED`. `models.RateLimit` (frozen dataclass): `source: RateLimitSource`, `reset_at: datetime | None`. `Snapshot.rate_limits: tuple[RateLimit, ...] = ()`.
- `github.py`: `parse_reset(headers, now) -> datetime | None`. It tries `retry-after` (seconds from now) first, then `x-ratelimit-reset` (epoch seconds), and takes the first plausible one (amended after review). It accepts only digit strings, and returns None for missing, non-numeric, or out-of-range values (reset must fall within now to now+24h, else None).
- `GitHubClient` stores `rate_limit_events: dict[RateLimitSource, RateLimit]`, set at the same places the three flags are set (`_mark_limited`, and the GraphQL in-body `RATE_LIMITED` case, where the response headers are used if present). The first event per source wins. `fetch_snapshot` puts them on `Snapshot.rate_limits`, ordered REST, GRAPHQL, CLOSED.
- `view.rate_limit_banner(limits, now) -> RateLimitBanner | None`: pure. It returns the sources, plus the latest reset time and minutes remaining (min 1) when any limit has one.
- `index.html`: a `<section class="panel panel-warn" role="alert">` above the stats area, rendered only when the banner is not None. Text lists the affected parts ("Repo alerts may be missing", "Fix status is incomplete", "Closed-alert history is incomplete"), the reset as `<time datetime="...">HH:MM UTC</time>` plus "(in about N min)", and "Click Refresh after that."
- Tests (respx, test-first): `parse_reset` cases (epoch, retry-after, garbage, huge, negative, past); the client records REST, GraphQL (HTTP 200 + errors) and closed events independently; snapshot carries them; `rate_limit_banner` text inputs; the app renders the banner for each source and omits it when there is none; reset missing means no reset text; the CSP and inline guards still pass.
- Docs: ADR 0012 (short), the architecture wiki, README if it lists notices.

## Left to the builder

- Exact banner wording and CSS (reusing `panel-warn`).
- Whether the banner also appears on `error.html` (default: no).
