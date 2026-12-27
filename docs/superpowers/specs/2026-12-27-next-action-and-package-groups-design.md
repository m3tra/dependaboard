# Next action and package groups: design

Status: implemented 2026-12-27.

## Intent
The dashboard shows alert data well but not what to do next. Two changes answer "what do I merge or bump today?": one next action per alert, and a view that groups alerts by package.

## Goals
- Every open alert has exactly one next action, with counts and a filter.
- Alerts for the same package can be read as one row.
- Gaps stay visible: missing data is shown as Unknown, never as "No PR".

## Non-goals
- Any write to GitHub (merge, dismiss, re-run). ADR 0001 stands.
- MCP changes, search, new API calls.

## Approaches
1. **Pure functions in `view.py`, rendered in the existing page (proposed).** One set of filters and charts; works without JS.
2. Separate packages page: duplicates filters and charts.
3. Grouping in the browser: contradicts ADR 0006.
4. Always grouped: loses the flat, sortable list.

## Part 1: next action
First match wins:

| State | When |
|---|---|
| No fix yet | no patched version |
| Ready to merge | open PR, checks `READY` |
| PR needs work | open PR, checks `FAILING`, `CONFLICT` or `BLOCKED` |
| PR waiting | open PR, checks `PENDING`, `DRAFT`, `NO_ACCESS` or `UNKNOWN` |
| Fix failed | `FixStatus.FAILED` |
| Unknown | `FixStatus.UNKNOWN`, or the token may not read the pull request |
| No PR | anything else |

- Chips with counts above the table link to `?action=...`, allow-listed like the other params. Counts cover all open alerts, like the severity chips.
- The filter form, sort links and severity chips keep the chosen action, and the reverse.
- `github.py` records when GraphQL denied access to an alert's pull request. The saved snapshot must keep that field, and older snapshots must still load or be discarded safely.
- The trend chart ignores this filter, because closed alerts have no action. A note under the chart says so while the filter is on.

## Part 2: package groups
- An Alerts / Packages switch uses `?group=package` and keeps all filters.
- A group is one ecosystem plus package name. Columns: worst severity, package, alert count, repo count, patched versions, next-action counts.
- Order: worst severity, then most alerts, then name. Column sorting stays in the Alerts view.
- Every distinct patched version is listed. No single "bump to" version is computed: the right one can depend on the major version a repo uses, and version ordering differs by ecosystem.
- Each group expands with a native `<details>` to its alerts: severity, repo, summary, manifest, patched version, next action (linked to the pull request when there is one), GitHub link.

## Constraints
- Everything that depends on filters stays inside `#live` (ADR 0013).
- Strict CSP, autoescape, no inline styles or scripts.
- `view.py` stays pure.

## Delivery
Two commits, part 1 then part 2, each test-first with wiki updates. One new ADR covers both.
