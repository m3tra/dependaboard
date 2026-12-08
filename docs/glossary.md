# Glossary

- **Alert**: one open Dependabot finding for a dependency in a repo (`models.Alert`). Only `state=open` is fetched.
- **Advisory / GHSA**: the published vulnerability record (GitHub Security Advisory, id `GHSA-xxxx-xxxx-xxxx`) that an alert refers to.
- **CSP**: Content-Security-Policy header limiting what the browser may load. Here: same-origin only, no inline script or style.
- **CSRF**: cross-site request forgery. A foreign page making your browser POST to `/refresh`. Blocked by an Origin check.
- **DNS rebinding**: an attacker domain re-resolving to 127.0.0.1 to reach a local server. Blocked by the allowed-Host list.
- **Ecosystem**: package manager namespace of an alert, for example `pip`, `npm`, `rust`.
- **Fetcher**: async callable returning a `Snapshot` (`github.make_fetcher`). Injected into the app, so tests use a stub.
- **Fine-grained PAT**: GitHub personal access token scoped to chosen repos and permissions. Preferred over classic tokens.
- **Manifest**: the file declaring the vulnerable dependency (for example `requirements.txt`).
- **Repo status** (`models.RepoStatus`):
  - `ok`: alerts fetched.
  - `alerts_disabled`: Dependabot alerts are off for the repo.
  - `forbidden`: token rejected (401) or lacks access (403).
  - `rate_limited`: GitHub rate limit hit; remaining repos are skipped.
  - `error`: timeout, network failure, unexpected response or other HTTP error.
- **Secondary rate limit**: GitHub's abuse throttle on rapid or concurrent requests, reported as 403/429 with a message or `retry-after` header.
- **Severity**: `critical`, `high`, `medium`, `low` or `unknown` (anything unrecognized).
- **Snapshot**: immutable result of one full fetch (`models.Snapshot`): per-repo results plus `fetched_at`. Cached in memory until Refresh.
