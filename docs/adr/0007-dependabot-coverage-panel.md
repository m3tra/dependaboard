# 0007. Dependabot coverage panel

## Status
Accepted. Amended by [0025](0025-table-first-page.md): a card names the repos that are not watched, without tile and bar.

## Context
The dashboard showed repos with alerts off only as names in a collapsed line. Repos with alerts on and nothing open appeared nowhere. The user wanted both an at-a-glance coverage number and a way to work through the repos with alerts off. See `docs/superpowers/specs/2026-12-08-dependabot-coverage-design.md`.

## Decision
- A "Dependabot coverage" panel plus an "Alerts on X / N" tile on the index page. No new routes, GitHub calls or token permissions.
- Three states, kept separate: **on** (status `ok`), **off** (`alerts_disabled`), **unknown** (`forbidden`, `error`, `rate_limited`). Unknown is never counted as off. Unknown repos stay in the existing "Repositories with problems" panel.
- Each off repo links to `https://github.com/<owner>/<repo>/settings/security_analysis`. `safe_repo_settings_url` re-validates owner and name against the same pattern used for API paths and returns None otherwise, so no unvalidated text reaches an href.
- The bar is 20 fixed `<span>` cells (`bar_cells`, largest-remainder allocation, at least one cell per non-empty state). Rejected: percentage width classes. Cells keep the CSP (no inline styles) and are exact.
- Rejected: a separate `/coverage` page (more routes, splits the picture).

## Consequences
- Off and on lists are collapsed `<details>`; no JS.
- Links open in a new tab with `rel="noopener noreferrer"`.
- Bar colours reuse `--accent`, `--sev-high`, `--sev-unknown`; `tests/test_style.py` enforces 3:1 non-text contrast.
