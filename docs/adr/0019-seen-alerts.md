# 0019. New alerts since the last "Mark as seen"

## Status
Accepted. Extends [0017](0017-snapshot-saved-on-disk.md).

## Context
The page showed what is open now, but not what changed since the reader last looked.

## Decision
- An alert is new if it was not open when the user last pressed **Mark as seen**. Gone means it was open then and is not now: fixed or dismissed.
- Marking is a button, not automatic. An automatic mark would clear the tags on a reload or a background refresh, before they are read.
- `store.SeenStore` keeps the open alert numbers per repo and the time in `~/.cache/dependaboard/seen.json`. The first page view marks everything. A damaged file starts over with a warning; without a writable home it works until the app stops.
- Only repos that loaded are compared, and a repo that fails keeps its earlier mark, so an outage never looks like fixes. In a repo with no mark, only alerts created after the mark's time are new.
- `POST /seen` needs the same origin and carries the fetch time of the data on the page. If newer data has arrived since, nothing is marked and the page shows the newer data.
- `?new=1` filters to new alerts. The trend chart ignores it, as it does the search and the next action.

## Consequences
- Nothing is written to GitHub; the app stays read-only there.
- An alert that appears and is fixed between two marks is never reported.
- The mark is per computer, not per token. MCP tools neither read nor change it.
