# 0006. Dark console UI with overview layout

## Status
Accepted. The layout is replaced by [0025](0025-table-first-page.md).

## Context
The first dashboard was a plain light page. We redesigned it and compared three mockups: A (clean SaaS, light), B (dark "security console") and C (editorial). We also compared three layouts: 1 (overview stack), a sidebar, and table-first. Filtering could run in the browser or on the server. See the design spec in `docs/superpowers/specs/2026-12-08-dashboard-ui-redesign-design.md`.

## Decision
- Style B, the dark console, is the default theme. A light scheme applies automatically through `prefers-color-scheme`. There is no toggle.
- Layout 1, the overview stack: severity chips and counts, charts, then the sortable alerts table.
- Filtering and sorting reload the page (GET query params, allow-listed in `view.py`). Rejected: in-browser JS filtering. Reasons: no duplicated filter logic, it works without JS, back button and bookmarks keep working, and there is less attack surface.
- CSP is unchanged: `script-src 'self'`, no inline script or style. `charts.js` reads theme colours from CSS custom properties (`--sev-*`, `--text`, `--muted`, `--border`, `--accent`) once on load. It falls back to Chart.js defaults if a token is empty.
- WCAG AA contrast is enforced by `tests/test_style.py`, including text on tinted surfaces.

## Consequences
- One source of truth for colours: `style.css` tokens feed both CSS and charts.
- Charts do not follow a live change of the OS colour scheme until reload.
- Every filter change is a round trip to the local server, which is cheap because data comes from the cached snapshot.
- Contrast regressions fail the test suite.
- No manual theme choice for users.
