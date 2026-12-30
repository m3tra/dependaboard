# 0002. Security posture

## Status
Accepted. Amended by [0026](0026-sign-in-with-github.md): the app has a sign-in, saves it on disk, and sends two kinds of login requests to github.com.

## Context
The app holds a GitHub token and serves a page from the user's machine. OWASP Top 10 (2021) is the checklist.

## Decision
| OWASP | Control (where) |
|---|---|
| A01 Broken access control | Bind 127.0.0.1 only (`cli.HOST`). `TrustedHostMiddleware` allows `127.0.0.1` and `localhost` (stops DNS rebinding). `POST /refresh` needs a same-origin `Origin`, else `Sec-Fetch-Site: same-origin`, else `Referer` (`app.is_same_origin`); otherwise 403. |
| A02 Cryptographic failures | HTTPS only to `api.github.com` with default TLS verification. The token is never written to disk. |
| A03 Injection | Jinja2 autoescape on, no `|safe`. Query params are allow-listed (`view.parse_view_params`). `html_url` rendered only under `https://github.com/` (`models.safe_github_url`). Repo names are regex-checked before entering URL paths. Charts get data via a JSON data block and are drawn on canvas. |
| A04 Insecure design | Read-only scope (REST GET, plus one fixed read-only GraphQL query, [ADR 0010](0010-read-only-graphql.md)), least-privilege token (ADR 0003), bounded work: 50 pages per listing, 8 concurrent requests, explicit timeouts. |
| A05 Misconfiguration | CSP, `nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on every response. No `/docs`, `/redoc` or OpenAPI. No debug mode. |
| A06 Vulnerable components | `uv.lock` plus `.github/dependabot.yml` (uv, pre-commit, github-actions). Vendored Chart.js is hash-pinned and updated by hand. |
| A07 Auth failures | No app login (localhost only). 401 from GitHub shows "Token rejected". |
| A08 Integrity failures | Chart.js pinned by SHA-256 in a test; lockfile for Python deps. |
| A09 Logging failures | `RedactingFormatter` masks the token (raw, URL-encoded and base64 forms) in the final log text, tracebacks included, without mutating the shared log record, and never raises. Only the request path is logged, never the query string (uvicorn access log is off for this reason). httpx/httpcore are set to WARNING because they log full URLs. |
| A10 SSRF | Base URL fixed. A `Link: next` URL is followed only if it is https, host `api.github.com`, no userinfo, port 443 (`github.is_allowed_next_url`). Redirects are not followed. |

Errors shown to the user are generic (`GENERIC_ERROR`); tracebacks go to the log.

## Consequences
- Controls are tested individually. Redaction matches the literal token only.
- Another origin (reverse proxy, remote access) is out of scope and would need a new ADR.
