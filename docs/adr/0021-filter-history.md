# 0021. Filter changes in the browser history

## Status
Accepted. Refines [0013](0013-dynamic-filtering.md), where Back left the dashboard.

## Context
`filters.js` updated the URL with `replaceState`, so Back skipped every filter change and left the page.

## Decision
- A change of filters, sort or view adds one history entry (`pushState`) when the new content is in the page. Repeating the shown URL replaces the entry instead.
- `popstate` loads the URL the browser moved to through the same fetch and swap, without a new entry. The search box then shows that entry's text, even when it has the focus.
- A `popstate` for the URL already shown (a jump to `#used-in`, or Back while a change is loading) fetches nothing and cancels a running change.

## Consequences
- Leaving the dashboard with Back takes one press per filter change.
- Back asks the server again, so it shows current data, not the page as it was.
