# Next Action and Package Groups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every open alert one next action with a filter, and add a view that groups alerts by package.

**Architecture:** Pure functions in `view.py` derive actions and groups from the snapshot; `app._index_context` passes them to `index.html`. `github.py` gains one signal: the token may not read an alert's pull request. No new API calls.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, pytest, respx.

**Spec:** `docs/superpowers/specs/2026-12-27-next-action-and-package-groups-design.md`

## Global Constraints

- Read-only: no writes to GitHub, no new API calls. MCP tools and output unchanged.
- `view.py` and `models.py` stay pure.
- Strict CSP: no inline styles or scripts, no `|safe`.
- Everything that depends on filters stays inside `<div id="live">`.
- Unknown query values are ignored.
- Missing data is shown as Unknown, never as "No PR".
- Imports at file top; no `# type: ignore`. Run `uv run ruff check --fix && uv run ruff format` before each commit.

## Review Focus

- Same package name in two ecosystems: two groups, never merged (Task 3).
- Markup in a package name or version: escaped in the group view (Task 3).
- Filters that match nothing in the package view: empty message, and "Clear filters" stays in the package view (Task 3).
- GraphQL error path with a bad or out-of-range index: ignored, the repo still loads (Task 1).
- Snapshot saved by the previous version: ignored and fetched again, not shown with wrong actions (Task 1).

---

### Task 0: Branch and commit the header change

- [ ] **Step 1:** `git switch -c feat/next-action-and-groups`
- [ ] **Step 2:** Commit the finished progress bar change (`index.html`, `style.css`, `test_app.py`, `test_style.py`, `architecture.md`) as `fix: refresh progress sits in the top bar and no longer moves the page`
- [ ] **Step 3:** Commit the spec and this plan as `docs: design and plan for next action and package groups`

### Task 1: Record unreadable pull requests

**Files:**
- Modify: `src/dependaboard/models.py` (`Alert`), `src/dependaboard/github.py`, `src/dependaboard/store.py` (`_FORMAT`)
- Test: `tests/test_github.py`, `tests/test_store.py`

**Interfaces:**
- Produces: `Alert.pr_denied: bool = False`, the last field of `Alert`.

- [ ] **Step 1: Write the failing tests**
  - Extend `test_denied_pull_request_is_not_reported_as_missing_checks_permission` with `assert result.alerts[0].pr_denied is True`.
  - Extend `test_denied_check_rollup_keeps_pr_icon_and_reports_missing_permission` with `assert alert.pr_denied is False`.
  - `test_bad_index_in_denied_path_is_ignored`, parametrized over index `99`, `-1`, `"0"` and `None`: `fix_status is FixStatus.OK`, `pr_denied is False`.
  - In `test_store.py`, `test_snapshot_from_the_previous_format_is_ignored`: save with a key computed as `store_key` did at format 3, load with today's `store_key`, expect `None`.
- [ ] **Step 2:** Run `uv run pytest tests/test_github.py tests/test_store.py -q`. Expected: the new assertions fail.
- [ ] **Step 3: Implement**
  - `_mark_denied_pulls(data: dict[str, object], errors: list[object]) -> None`, called beside `_mark_denied_rollups`. For an error path containing `"pullRequest"`, the node index is two places before it. If that node's `pullRequest` is not a dict, set it to `{"state": PULL_DENIED}`, where `PULL_DENIED = "DENIED"`. Reject `bool` and out-of-range indexes.
  - Widen `pull_requests` to `dict[int, OpenPr | None]` everywhere; `None` means denied. `_read_fix_page` stores `None` for a marked pull, never replacing an `OpenPr`.
  - `_merge_fix_status` sets `pr_denied` when the number is present with the value `None`.
  - Raise `_FORMAT` to `4`.
- [ ] **Step 4:** Run the same tests. Expected: PASS. No commit yet; this ships with Task 2.

### Task 2: Next action filter

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/app.py` (`_index_context`), `src/dependaboard/templates/index.html`
- Create: `docs/adr/0018-next-action-and-package-groups.md`
- Modify: `docs/adr/README.md`, `docs/wiki/architecture.md`, `docs/wiki/troubleshooting.md`, `README.md`
- Test: `tests/test_view.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: `Alert.pr_denied`.
- Produces, in `view.py`:
  - `NextAction(StrEnum)`, in display order: `MERGE="merge"`, `FIX_PR="fix_pr"`, `FIX_FAILED="fix_failed"`, `NO_PR="no_pr"`, `WAIT_PR="wait_pr"`, `UNKNOWN="unknown"`, `NO_FIX="no_fix"`
  - `next_action(alert: Alert) -> NextAction`
  - `action_label(action: NextAction) -> str`: "Ready to merge", "PR needs work", "Fix failed", "No PR", "PR waiting", "Unknown", "No fix yet"
  - `action_counts(alerts: Iterable[Alert]) -> dict[NextAction, int]`: every member, display order
  - `filter_by_action(alerts: Iterable[Alert], action: NextAction | None) -> list[Alert]`
  - `action_href(params: ViewParams, action: NextAction | None) -> str`
  - `ViewParams.action: NextAction | None = None`, query param `action`
  - `chart_data(alerts, now, closed=(), trend_open: Sequence[Alert] | None = None)`: the trend uses `trend_open` when given

`filter_alerts` stays unchanged: it also filters closed alerts, which have no action, and MCP uses it.

- [ ] **Step 1: Write the failing view tests**

```python
PR = "https://github.com/o/a/pull/1"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (
            {"patched_version": None, "pr_url": PR, "pr_checks": PrChecks.READY},
            "no_fix",
        ),
        ({"pr_url": PR, "pr_checks": PrChecks.READY}, "merge"),
        ({"pr_url": PR, "pr_checks": PrChecks.FAILING}, "fix_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.CONFLICT}, "fix_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.BLOCKED}, "fix_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.PENDING}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.DRAFT}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.NO_ACCESS}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": PrChecks.UNKNOWN}, "wait_pr"),
        ({"pr_url": PR, "pr_checks": None}, "wait_pr"),
        ({"fix_status": FixStatus.FAILED}, "fix_failed"),
        ({"fix_status": FixStatus.FAILED, "pr_denied": True}, "fix_failed"),
        ({"fix_status": FixStatus.UNKNOWN}, "unknown"),
        ({"pr_denied": True}, "unknown"),
        ({}, "no_pr"),
    ],
)
def test_next_action(changes, expected):
    base = replace(
        mk("o/a", Severity.HIGH, T0), patched_version="2", fix_status=FixStatus.OK
    )
    assert next_action(replace(base, **changes)).value == expected
```

  Also: `test_action_counts_cover_every_action_in_order`; `test_filter_by_action` (including `None` returns all); `action=merge` round-trips through `parse_view_params(to_query(...))`; `action=nope` and `action=MERGE` are ignored; `severity_href` and `sort_href` keep the action; `chart_data` with `trend_open` changes only `trend`.
- [ ] **Step 2: Write the failing page tests**
  - `/?action=fix_failed` lists only failed-fix alerts, and the chip for it has `aria-current="true"`.
  - Chip counts cover all open alerts even with `severity=low` set.
  - The form has a hidden `action` input when set, none otherwise.
  - "This chart ignores the next action filter." appears only when `action` is set, and today's trend values equal those of `/`.
  - An action that matches nothing shows "No alerts match these filters."
- [ ] **Step 3:** Run `uv run pytest tests/test_view.py tests/test_app.py -q`. Expected: FAIL on missing names.
- [ ] **Step 4: Implement** the interfaces above. In `index.html`, add a second `<nav class="chips" aria-label="Filter by next action">` inside `#live`: an "Any action" chip, then one chip per action with a non-zero count, plus the selected one even at zero. Add `params.action` to `filtered`.
- [ ] **Step 5:** Run the same tests plus `tests/test_github.py tests/test_store.py tests/test_mcp_server.py`. Expected: PASS.
- [ ] **Step 6: Docs.** ADR 0018 (Accepted) covers both features, with the rejected approaches from the spec. Architecture and README describe the filter. Troubleshooting explains the Unknown action: add "Pull requests: Read-only" to the token. Describe package groups in the wiki and README only in Task 3.
- [ ] **Step 7:** Commit as `feat: filter alerts by next action`

### Task 3: Package groups

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`, `docs/wiki/architecture.md`, `README.md`
- Test: `tests/test_view.py`, `tests/test_app.py`, `tests/test_style.py`

**Interfaces:**
- Consumes: `NextAction`, `next_action`, `action_label`, `action_counts`.
- Produces, in `view.py`:
  - `Grouping(StrEnum)`: `ALERTS="alerts"`, `PACKAGE="package"`
  - `ViewParams.group: Grouping = Grouping.ALERTS`, query param `group`, omitted from links at its default
  - `group_href(params: ViewParams, group: Grouping) -> str`
  - `clear_href(params: ViewParams) -> str`: drops everything except `group`
  - frozen `PackageGroup(package: str, ecosystem: str, severity: Severity, alerts: tuple[Alert, ...], repo_count: int, patched_versions: tuple[str, ...], actions: tuple[tuple[NextAction, int], ...])`
  - `package_groups(alerts: Iterable[Alert]) -> list[PackageGroup]`

- [ ] **Step 1: Write the failing view tests**
  - `test_package_groups_merge_repos`: 3 alerts for `p`/pip over 2 repos, severities low, critical, high, patched `"2"`, `"1"`, `"2"`. Expect one group with severity `CRITICAL`, `repo_count == 2`, `patched_versions == ("1", "2")`, and alerts ordered critical, high, low.
  - `test_same_name_in_two_ecosystems_stays_apart`: two groups.
  - `test_package_groups_order`: worst severity, then most alerts, then package name ignoring case, then ecosystem.
  - `test_package_group_without_patch`: `patched_versions == ()`, `actions == ((NextAction.NO_FIX, 1),)`.
  - `actions` holds non-zero counts only, in display order.
  - `group=package` round-trips, `group=nope` is ignored, `severity_href` keeps it, and `clear_href` keeps only it.
- [ ] **Step 2: Write the failing page tests**
  - `/?group=package` has one `<details class="group-alerts">` per group and no `class="sort"` links; `/` has the reverse.
  - Filters still apply: `/?group=package&severity=low` shows only groups with low alerts.
  - Package `<img src=x>` and patched version `<b>1</b>` are escaped.
  - With no matches, the empty message links to `/?group=package`.
  - The form has a hidden `group` input only in the package view.
  - Extend the existing test that guards the `#live` region to the switch and the groups table.
- [ ] **Step 3:** Run `uv run pytest tests/test_view.py tests/test_app.py -q`. Expected: FAIL.
- [ ] **Step 4: Implement**
  - Sort `patched_versions` as plain text: a stable order, not a version ranking.
  - Switch: `<nav class="chips" aria-label="View">` with "Alerts" and "Packages" chips. The `chip` class makes `filters.js` swap in place, so no JS changes.
  - Table columns: Severity, Package (with ecosystem), Alerts, Repos, Patched in, Next action. Each group is one `<tbody>`: a summary row, then a row with one full-width cell holding `<details class="group-alerts"><summary>Show N alerts</summary>` and an inner table: Repository, Manifest, Patched in, Next action, Alert link.
  - Show "no fix" when `patched_versions` is empty, joined with ", " otherwise. Actions read like "3 fix failed, 1 no PR": label with its first letter lowercased, except labels starting with "PR".
- [ ] **Step 5:** Run `uv run pytest tests/test_view.py tests/test_app.py tests/test_style.py tests/test_filters_js.py -q`. Expected: PASS.
- [ ] **Step 6:** Update the architecture page and README. Mark the spec's status "Implemented".
- [ ] **Step 7: Full gate.** `uv run pytest --cov`, `uv run ty check`, `uv run ruff check`. Expected: all pass, coverage at least 80%.
- [ ] **Step 8: Browser check with fake data** at 1280 and 375 px: switch views, filter, expand a group. No console errors and no sideways page scroll.
- [ ] **Step 9:** Commit as `feat: group alerts by package`
