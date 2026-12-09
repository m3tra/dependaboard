# 0013. Dynamic filtering

## Status
Accepted. Refines the "filtering reloads the page" part of [0006](0006-ui-dark-console-overview.md).

## Context
Filtering needed an Apply click and a full page reload, which jumped scroll back to the top.

## Decision
- Filters stay server-side GET links and a GET form; the server and the allow-listed query params are unchanged.
- `index.html` wraps the parts that depend on filters (charts section, `chart-data` JSON, filter bar, notice, table) in `<div id="live">`. Tiles, coverage and header stay outside.
- `static/filters.js` listens (delegated on `document`) for form `change`/`submit` and plain clicks on `a.chip` / `a.sort`. It fetches the URL, parses the HTML with `DOMParser`, and replaces `#live` with the parsed node (no `innerHTML`). It sets `aria-busy`, restores focus by element id, and updates the URL with `history.replaceState`. A newer request aborts the older one.
- It emits `dependaboard:before-swap` and `dependaboard:swapped`; `charts.js` destroys its Chart.js instances on the first and redraws on the second, keeping the chosen trend range.
- Any unexpected response (non-OK, not HTML, no `#live`, network error) falls back to `location.assign(url)`. Without JS the form works and a `<noscript>` Apply button is shown.

## Consequences
- CSP is unchanged: first-party script only, no inline code.
- `replaceState` means filter changes do not add history entries; Back leaves the dashboard.
- The `#live` region must keep containing everything that depends on filters, or the swap leaves it stale (guarded by a test).
