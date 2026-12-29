# Table-First Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put the alerts first on the page, show the installed version of every package next to the version that fixes it, and move the overview into a side column.

**Architecture:** The server still renders everything and filters stay GET links. `models.parse_alert` reads one more field. The pure modules `view.py` (counts, steps, bars) and `wording.py` (new: text for versions, times and scores) prepare the data, and `index.html` and `style.css` get the new layout. Every task replaces one part of the page, so the page works after each commit.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, plain CSS and JavaScript, vendored Chart.js 4, pytest, node for the script tests.

**Spec:** `docs/superpowers/specs/2026-12-28-table-first-page-design.md`. Its mock, linked there, shows the look with made-up data; where they differ, the spec wins.

## Global Constraints

- Read-only. No new GitHub requests or token permissions. MCP changes only by `installed_version`.
- `wording.py` joins the pure modules (`view.py`, `models.py`, `seen.py`, `sbom.py`, `fix_command.py`), which import only each other.
- Strict CSP: no `style=`, no inline script, no `|safe`, no web font; autoescape on. Hex colors only in the two `:root` blocks.
- Showing, opening, filtering and sorting alerts works without JavaScript.
- Query values are allow-listed, unknown ones ignored. Old URLs keep working: `action=fix_failed`, `action=no_pr`, `sort=cvss`, `sort=ecosystem`, `dev=0`, `transitive=0`.
- What depends on the filters is inside `#live`. `#charts` is a direct child of `#live`.
- Every link that filters or sorts in place has the class `swap` and a stable `id`, unique on the page.
- A range never looks like an installed version. A missing version says "Unknown".
- WCAG AA in both themes: text contrast 4.5:1, targets of at least 24 px, one `<h1>` on every page.
- Repositories are shown without owner when all have the same owner, else by full name.
- Quoted texts are exact.
- What a task replaces goes in the same commit: old markup, CSS, functions, and tests that pin the old look. Tests of behavior that stays are adapted, not dropped.
- Tests assert behavior and are mutation-checked. New page tests go in `tests/test_page.py`, which imports the builders of `tests/test_app.py`. Tests that check a time pass `tz` and a fixed clock.
- From Task 3 on, look at the page in a browser before the commit: both themes, 1440 and 720 px wide, with made-up data served by a throwaway script (`create_app` with a stub fetcher).
- Ruff allows complexity 10 and 6 arguments. `_index_context` stays below by giving each part of the page its own function that returns a dict, as `_sbom_context` does. Helpers that need no request data are registered once in `env.globals`.
- Before each commit: `uv run ruff check --fix && uv run ruff format && uv run ty check`. Commit messages end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

- A tab, severity or sort link used by keyboard: focus stays on it and the page does not jump. If the link is gone afterwards ("Clear filters"), focus goes to `#alerts` (Task 3).
- Data fetched shortly before midnight: the local day decides whether a date is shown, not the UTC day (Task 2).
- Alerts without a scope: the heading says "runtime or unmarked", not "runtime" (Task 5).
- Repositories that could not be read, or none at all: the card never says "All 38 repos are watched" (Task 7).
- The selected repository is past the first 15, or has no matching alert: it stays visible, so a click can clear it (Task 7).

## Page outline

The ids and classes that tests, styles and scripts share. Earlier parts stay in place until their task replaces them.

```text
a.skip                                                                     Task 2
header.site-header    p.brand, #refresh-status, .header-meta (time, Refresh)
main
  p.notice (refresh failed), section.rate-limit-banner
  #live
    section.heading   h1, nav.severities (a#sev-high.swap.part ...),       Task 3
                      #changes (text, a#show-new.swap, Mark as seen)
    div.work
      nav.tabs        a#step-all.swap.tab, a#step-merge ...                Task 4
      div.filter-row  form.filters, #result-count, a#clear.swap,
                      nav.switch (a#view-alerts.swap, a#view-package.swap)
      p.notice ...    link to #used-in, "Fix status unavailable ..."
      div#alerts      section.box (h2, table.list) x 1-2, or p.empty       Tasks 2, 5, 6
      section.box#used-in                                                  Task 8
    section.card.watch                                                     Task 7
    section.card#charts
    script#chart-data
    section.card.repos   a#repo-me/app.swap.repo-bar ...
  p#announce.visually-hidden[role=status]                                  Task 4
```

---

### Task 0: Branch

- [ ] **Step 1:** `git switch -c feat/table-first-page`
- [ ] **Step 2:** Commit the spec and this plan as `docs: design and plan for the table-first page`

### Task 1: Installed version in the data, the saved snapshot and MCP

**Files:**
- Create: `src/dependaboard/wording.py`, `tests/test_wording.py`
- Modify: `src/dependaboard/models.py` (`Alert`, `parse_alert`), `src/dependaboard/store.py` (`_FORMAT`), `src/dependaboard/mcp_server.py` (`AlertRow`, `_alert_row`, `list_alerts`)
- Test: `tests/test_models.py`, `tests/test_store.py`, `tests/test_mcp_server.py`
- Docs: `docs/wiki/mcp-server.md`, `docs/wiki/architecture.md`, `docs/glossary.md`, `README.md`, `CLAUDE.md`

**Interfaces:**
- Produces: `Alert.installed: str = ""`, the last field: as GitHub sent it but clean, empty when unknown
- Produces, in `wording.py`: frozen `Installed(text: str, is_range: bool)` and `installed(alert: Alert) -> Installed | None`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_models.py
@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("4.0.3", "4.0.3"),
        (">= 0.4.5,< 0.5.0", ">= 0.4.5,< 0.5.0"),
        ("  4.0.3\n", "4.0.3"),
        ("4.0\u202e.3\x00", "4.0.3"),
        ("9" * 150, "9" * 100),
        ("", ""),
        (None, ""),
        (5, ""),
        (["4.0.3"], ""),
    ],
)
def test_installed_version_is_kept_as_sent_but_clean(sent, kept):
    parsed = parse_alert(_with_dependency(version_requirement=sent), "me/app")
    assert parsed is not None
    assert parsed.installed == kept


# tests/test_wording.py
@pytest.mark.parametrize(
    ("sent", "text", "is_range"),
    [
        ("4.0.3", "4.0.3", False),
        ("= 0.7.3", "0.7.3", False),
        ("==2.32.3", "2.32.3", False),
        ("v1.2.0-rc.1+build_5", "v1.2.0-rc.1+build_5", False),
        ("1!2.0", "1!2.0", False),
        (">= 0.4.5,< 0.5.0", ">= 0.4.5, < 0.5.0", True),
        ("~1.8.1", "~1.8.1", True),
        ("==2.31.*", "==2.31.*", True),
        ("1.2.3, 1.2.4", "1.2.3, 1.2.4", True),
        ("latest", "latest", True),
    ],
)
def test_installed_tells_a_version_from_a_range(sent, text, is_range):
    assert installed(make_alert(installed=sent)) == Installed(text, is_range)
```

  Also:
  - `installed(make_alert(installed=""))` is `None`; an alert without the field parses to `""`.
  - `test_store.py`: `full_snapshot()` gets `installed="2.31.0"`. `test_snapshot_from_the_previous_format_is_ignored` uses the key `b"5:False:False:tok"` and says "Format 5 did not record installed versions."
  - `test_mcp_server.py`: the expected row in `test_list_returns_alert_fields_worst_first` gains `"installed_version": None`. New `test_installed_version_reads_like_on_the_page`: `"4.0.3"` gives `"4.0.3"`, `">= 2.31,< 3"` gives `">= 2.31, < 3"`, `""` gives `None`.
- [ ] **Step 2:** Run `uv run pytest tests/test_models.py tests/test_wording.py tests/test_store.py tests/test_mcp_server.py -q`. Expected: FAIL, no module `wording` and no field `installed`.
- [ ] **Step 3: Implement**
  - `models.py`: `INSTALLED_MAX = 100`. `parse_alert` reads `dependency.version_requirement` with `_dig`, `_str_or` and `clean_text`, then cuts it.
  - `wording.installed`: a version is a full ASCII match of `={0,2}\s*(v?[0-9][A-Za-z0-9.+_!-]*)`, and the group is its text. Anything else is a range, with one space after each comma.
  - `store._FORMAT = 6`.
  - MCP: `installed_version: str | None` after `patched_version`, through `_text`. The docstring of `list_alerts` says: it is the version in use, or the range a manifest allows when there is no lock file (`>= 0.4.5, < 0.5.0`); null when GitHub did not say; one version per alert, even when a lock file holds several.
- [ ] **Step 4:** Run the same tests. Expected: PASS.
- [ ] **Step 5: Docs.** The same explanation in the MCP page and as "Installed version" in the glossary. `wording.py` in the module table of the architecture page and in the layering line of `CLAUDE.md`. The `list_alerts` row in `README.md`.
- [ ] **Step 6:** Commit as `feat: read the installed version of each alert's package`
- [ ] **Step 7: Compare with real alerts.** Run `uv run dependaboard --no-browser --port 8787`, load the page once, wait until `GET /refresh/status` says `done`, stop it. A throwaway script outside the repo reads `~/.cache/dependaboard/snapshot.json` and prints counts only: ecosystem, manifest file name, and version, range or unknown. Compare about three alerts with lock files cloned on this computer. **Stop and ask the user before Task 2** if more than a quarter is unknown, or if a range without an operator (`2` or `4.17` from a `package.json`) shows up as a version.

### Task 2: Page frame: local times, headings, skip link

**Files:**
- Create: `tests/page.py`, `tests/test_page.py`
- Modify: `src/dependaboard/wording.py`, `src/dependaboard/app.py` (`Settings`, `_index_context`), all four templates, `src/dependaboard/static/style.css`
- Test: `tests/test_wording.py`, `tests/test_app.py`
- Docs: `docs/wiki/architecture.md`

**Interfaces:**
- Produces:
  - `Settings.tz: tzinfo | None = None`; `None` is the zone of this computer
  - `wording.counted(count: int, noun: str) -> str`: "1 alert", "0 alerts", "16 alerts"
  - `wording.when(moment: datetime, now: datetime, tz: tzinfo | None, *, day_only: bool = False) -> str`; templates call `when(moment, day_only=false)`
  - `<div id="alerts" tabindex="-1">` around the tables or the empty message
  - `tests/page.py`: `parse(html: str) -> Node` and `Node` with `attrs: dict[str, str]`, `classes: list[str]`, `all(selector) -> list[Node]`, `one(selector) -> Node`, `text() -> str`, `shown() -> str`

`tests/page.py` builds a tree with `html.parser` in about 80 lines. A selector is `tag`, `.class`, `tag.class` or `#id`. `one` fails unless exactly one node matches, and `parse` fails on tags closed out of order. `text()` is all text with single spaces. `shown()` is what a wide page shows before anything is opened: no `visually-hidden`, `narrow` or `when-open` element, no SVG title, and only the `<summary>` of a closed `<details>`.

- [ ] **Step 1: Write the failing tests**

```python
NOW = datetime(2026, 12, 28, 13, 32, tzinfo=UTC)
PLUS_ONE = timezone(timedelta(hours=1))


@pytest.mark.parametrize(
    ("moment", "full", "day"),
    [
        ("2026-12-28T13:30", "14:30", "14:30"),
        ("2026-12-27T23:10", "00:10", "00:10"),  # today here, yesterday in UTC
        ("2026-12-27T22:50", "27 Dec, 23:50", "27 Dec"),
        ("2026-12-21T08:05", "21 Dec, 09:05", "21 Dec"),
        ("2025-12-31T09:00", "31 Dec 2025, 10:00", "31 Dec 2025"),
    ],
)
def test_when_uses_the_local_day(moment, full, day):
    at = datetime.fromisoformat(moment).replace(tzinfo=UTC)
    assert when(at, NOW, PLUS_ONE) == full
    assert when(at, NOW, PLUS_ONE, day_only=True) == day
```

  In `test_page.py`:
  - `test_every_page_has_one_heading`: `parse(...).one("h1").text()` is `1 open alert` on the page, `Could not load alerts` on the 502 and 500 pages, `Refreshed a moment ago` on the 429 page, `Fetching Dependabot alerts…` while loading. `.brand` holds none of them.
  - `test_first_link_skips_to_the_alerts`: the first `<a>` reads `Skip to alerts` and leads to `#alerts`, which exists with `tabindex="-1"` with alerts, without any, and with filters that match nothing.
  - `test_times_are_local`, with `tz=PLUS_ONE`, the clock at `NOW` and data from 13:30 UTC: `.header-meta` starts with `Updated 14:30`, its `<time>` has `datetime="2026-12-28T13:30:00+00:00"`, the refresh-failed notice ends with `Showing data from 14:30.`, and a limit reset at 13:44:30 UTC reads `Limit resets at 14:44 (in about 13 min).`

  In `test_app.py`, `client_at` and `_changed_client` pass `tz=UTC` and a fixed clock, and `test_fetched_time_is_shown_in_utc` goes.
- [ ] **Step 2:** Run `uv run pytest tests/test_wording.py tests/test_page.py -q`. Expected: FAIL on missing names.
- [ ] **Step 3: Implement**
  - `when` does not use `%-d`, which Windows lacks. The "since" date of the changes line uses `day_only`.
  - `base.html`: `<p class="brand">`, and a `skip` block before the header that only `index.html` fills. `error.html` and `loading.html`: `<h1>`. `index.html`: `<h1>{{ counted(total_open, "open alert") }}</h1>` replaces the hidden heading above the tiles; the header loses the repo count.
  - CSS: `h1` 26px/1.2, weight 650; `.brand` 700 18px in the mono stack; `.skip` off screen until it has focus.
- [ ] **Step 4:** Run `uv run pytest tests/test_wording.py tests/test_page.py tests/test_app.py tests/test_style.py -q`. Expected: PASS.
- [ ] **Step 5:** Architecture page: times are local, tests pass a zone. Commit as `feat: local times, one page heading and a skip link`

### Task 3: Heading row with the severity bar

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`, `src/dependaboard/static/filters.js`
- Test: `tests/test_view.py`, `tests/test_page.py`, `tests/test_app.py`, `tests/test_style.py`, `tests/test_filters_js.py`, `tests/js/filters_harness.mjs`
- Docs: `docs/wiki/architecture.md`, `README.md`

**Interfaces:**
- Consumes: `counted`, `when`, `parse`
- Produces, in `view.py`:
  - `matching(alerts: Iterable[Alert], params: ViewParams) -> list[Alert]`: `filter_alerts`, `filter_by_search` and `filter_by_action` in one. Not `new_only`, which needs the marks of `seen.py`.
  - `severity_href(params: ViewParams, severity: Severity) -> str`: the link of the selected severity clears it
  - `bar_shares(counts: Mapping[Severity, int]) -> dict[Severity, int]`: `max(1, round(20 * n / largest))`, 0 for none
- Produces, for Tasks 4 and 7: in `app.py`, `pool` is `new_alerts(alerts, seen)` when `params.new_only`, else `alerts`. The numbers beside a filter count `matching(pool, replace(params, <that field>=None))`.
- Produces: classes `fill-<severity>` (background and SVG `fill`), token `--on-sev`; `filters.js` handles `#live a.swap` and restores focus with `{ preventScroll: true }`

- [ ] **Step 1: Write the failing tests**
  - `test_view.py`: `bar_shares` for counts critical to unknown: `1, 8, 4, 3, 0` gives `2, 20, 10, 8, 0`; `1, 200, 0, 0, 0` gives `1, 20, 0, 0, 0`; all zero stays zero. `severity_href(ViewParams(severity=Severity.HIGH, repo="o/r"), Severity.HIGH) == "/?repo=o%2Fr"`. `matching` equals the alerts that pass severity, search and action together.
  - `test_page.py`, with one critical, two high (one with `scope="development"`) and one low alert:
    - `test_severity_bar_shows_every_count`: the links in `.severities` read `1 critical`, `2 high`, `0 medium`, `1 low`. They have the classes `share-10`, `share-20`, none, `share-10`; `0 medium` has `part-off` and no `fill-` class.
    - `test_unknown_severity_shows_only_when_needed`: a fifth link `1 unknown` with such an alert; `0 unknown` on `/?severity=unknown` without one; otherwise no such link.
    - `test_numbers_follow_the_other_filters`: `/?dev=0` reads `1 high`; `/?severity=high` keeps all four numbers of `/`. The `<h1>` reads `4 open alerts` each time. With the data of `_changed_client`, `/?new=1` reads `1 high` and `1 low`, although three alerts are open.
    - `test_selected_severity_clears_itself`: on `/?severity=high&dev=0`, `#sev-high` has `aria-current="true"` and leads to `/?dev=0`; the other links have `part-off`.
    - `test_changes_stand_beside_the_heading`, with the data of `_changed_client`: `#changes` reads `2 new, 1 closed since 1 Dec Show new Mark as seen`. On `/?new=1` the link reads `Show all` and leads to `/`. After marking, `#changes` reads `No changes since 2 Dec`.
    - `test_in_place_links_can_get_their_focus_back`: on `/`, `/?group=package` and `/?severity=low&q=x`, every link in `#live` whose href starts with `/` has the class `swap` and an id, and no id occurs twice on the page.
    - `test_every_class_on_the_page_is_styled`: every class in the rendered page is in `style.css`, except the hooks `swap` and `rate-limit-banner`, and `copy-label` until Task 5.
  - `test_style.py`: `TOKENS` gains `--on-sev` and `--pr-open`; contrast of at least 4.5 for `--on-sev` on every `--sev-*` and for `--pr-open` on `--bg` and `--panel`. The hand-kept selector list becomes `test_every_styled_class_is_used`: every class in `style.css` occurs in a template, a script or `view.py`, or starts with a prefix the templates complete (`share-`, `fill-`, `sev-`, and `seg-` until Task 7).
  - Script harness: the fake link answers only to `#live a.swap`, and `focus` records its options. Expected: `[["repo", {"preventScroll": true}]]`; in a new scenario `focus-gone`, `[["alerts", {"preventScroll": true}]]`.
- [ ] **Step 2:** Run `uv run pytest tests/test_view.py tests/test_page.py tests/test_style.py tests/test_filters_js.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces and the heading row of the outline, first in `#live`.
  - The tiles and severity chips go. The form keeps its hidden `severity` input. The remaining chips and sort links get `swap` and ids.
  - Tooltip of the changes line: "Closed means fixed or dismissed. Repositories that failed to load are not counted."
  - Tokens: `--on-sev` `#0d1117` dark, `#ffffff` light; `--pr-open` `#1a7f37` light.
  - CSS: heading row gap 12px 24px, padding 18px 0 10px. `.severities` flex `1 1 420px`, `max-width: 620px`, gap 2px, wraps. `.part` `min-height: 34px`, padding 0 12px, `flex-basis: 0`, `min-width: max-content`, weight 600, text `--on-sev`. `.share-1` to `.share-20` set `flex-grow`. `.part-off` is `--text` on `--panel` with an inset 1px border.
- [ ] **Step 4:** Run the tests of Step 2 and `tests/test_app.py`. Expected: PASS once the tests for tiles, severity chips, "gone" and the New chip are replaced.
- [ ] **Step 5:** Architecture page and README describe the bar, whose numbers it shows, and the changes line. Commit as `feat: severity bar and changes beside the page heading`

### Task 4: Next-step tabs and one filter row

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`, `src/dependaboard/static/filters.js`
- Test: `tests/test_view.py`, `tests/test_page.py`, `tests/test_app.py`, `tests/test_logos.py`, `tests/test_filters_js.py`, `tests/js/filters_harness.mjs`
- Docs: `docs/wiki/architecture.md`, `docs/wiki/troubleshooting.md`, `README.md`

**Interfaces:**
- Consumes: `matching`, `pool`, `counted`
- Produces, in `view.py`:
  - `Step(StrEnum)` in tab order: `MERGE="merge"`, `BY_HAND="by_hand"`, `FIX_PR="fix_pr"`, `WAIT_PR="wait_pr"`, `NO_FIX="no_fix"`, `UNKNOWN="unknown"`
  - `step(alert: Alert) -> Step`, from `next_action`; `step_label(step: Step) -> str`; `step_counts(alerts: Iterable[Alert]) -> dict[Step, int]`, every step in tab order; `step_href(params: ViewParams, step: Step | None) -> str`
  - `ViewParams.action: Step | None = None`; `matching` filters by it
  - `repo_names(repos: Iterable[str]) -> dict[str, str]`: full name to shown name; templates get it as `names`
- Produces: `<p id="announce" class="visually-hidden" role="status">` after `#live`
- `step_href` replaces `action_href`. `NextAction`, `next_action`, `action_counts` and `filter_by_action` stay for MCP, `action_label` and `action_phrase` until Task 6.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("by_hand", Step.BY_HAND),
        ("fix_failed", Step.BY_HAND),  # old bookmarks
        ("no_pr", Step.BY_HAND),
        ("merge", Step.MERGE),
        ("unknown", Step.UNKNOWN),
        ("MERGE", None),
        ("nope", None),
        ("", None),
    ],
)
def test_action_param_takes_tabs_and_old_bookmarks(value, expected):
    assert parse_view_params({"action": value}, REPOS, ECOS).action is expected
```

  Also in `test_view.py`: `step_label` gives "Ready to merge", "Update by hand", "PR needs work", "PR waiting", "No fix yet", "Unknown"; a failed fix and a missing PR are both `BY_HAND`; every step round-trips through its link; `trend_ignores` names it "next step"; `repo_names` drops the owner for `me/app, me/lib`, keeps full names for `me/app, you/app`, and returns `x` for `x`.

  In `test_page.py`, with a critical alert whose PR is ready (npm), a high one with a failed fix (pip) and a low one without a PR (pip):
  - `test_tabs_count_what_the_other_filters_leave`: `/` shows `All 3`, `Ready to merge 1`, `Update by hand 2`. `/?severity=low` shows `All 1`, `Ready to merge 0`, `Update by hand 1`: a tab stays while any open alert is in that state. `/?action=no_fix` adds `No fix yet 0`, which is current, and says "No alerts match these filters."
  - `test_old_action_link_opens_update_by_hand`: `/?action=fix_failed` marks `#step-by_hand` as current and lists both pip alerts.
  - `test_filter_row_controls`: every control has a `<label>`. The lists start with `All repositories` and `All ecosystems`; the ecosystems read `npm (1)`, `pip (2)`, and on `/?severity=low` `npm (0)`, `pip (1)`. The boxes `Runtime only` (`name="dev" value="0"`) and `Direct only` (`name="transitive" value="0"`) are checked only when the URL has that `0`, and have no hidden twin.
  - `test_result_count`: `#result-count` reads `3 alerts`; `1 of 3 alerts` on `/?severity=low`; `3 packages` and `1 of 3 packages` in the package view.
  - `test_clear_filters`: `#clear` exists only when a filter is on and leads to `/`, or to `/?group=package` in the package view.
  - Script harness: after a swap `#announce` holds the text of `#result-count`.
- [ ] **Step 2:** Run `uv run pytest tests/test_view.py tests/test_page.py tests/test_filters_js.py -q`. Expected: FAIL on missing names.
- [ ] **Step 3: Implement** `div.work` with the tabs and the filter row of the outline.
  - Search placeholder: "Search package, CVE or text". The labels of search and lists are visually hidden. "Apply" stays in `<noscript>`. The empty message ends with its own link, `#clear-empty`.
  - CSS: tabs `min-height: 40px`, gap 22px, a 2px `--accent` line under the current one. Controls 34px high; search flex `1 1 180px`, `max-width: 280px`. Selected switch: `--text` on 22% `--accent` (`--muted` fails AA there). `.chip` and `.filter-bar` rules go.
- [ ] **Step 4:** Run the tests of Step 2, `tests/test_app.py`, `tests/test_logos.py`, `tests/test_style.py` and `tests/test_mcp_server.py`. Expected: PASS once the chip and checkbox tests are replaced; the MCP tests need no change.
- [ ] **Step 5:** Architecture page and README: tabs, what their numbers count, old values. Troubleshooting: "Next step says Unknown". Commit as `feat: next-step tabs and one filter row`

### Task 5: Alerts table

**Files:**
- Create: `src/dependaboard/static/icons.svg` (symbols `copy` and `check`, used like `vendor/logos.svg`)
- Modify: `src/dependaboard/wording.py`, `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`, `src/dependaboard/static/copy.js`
- Test: `tests/test_wording.py`, `tests/test_page.py`, `tests/test_app.py`, `tests/test_style.py`, `tests/test_logos.py`, `tests/test_copy_js.py`, `tests/js/copy_harness.mjs`
- Docs: `docs/wiki/architecture.md`, `docs/wiki/setup-and-tokens.md`, `docs/wiki/troubleshooting.md`, `docs/wiki/mcp-server.md`, `docs/wiki/development.md`, `README.md`, `CLAUDE.md`

**Interfaces:**
- Consumes: `installed`, `step`, `names`, `#announce`, `Node.shown`
- Produces, in `wording.py`:
  - `odds(epss: float | None) -> str`; `LIKELY_PERCENT = 5.0`; `likely(epss: float | None) -> bool`, true when the rounded value reaches it
  - `section_title(alerts: Collection[Alert], count: int, noun: str) -> str`
- Produces, in `index.html`: macros `alert_row(a, child=false)` and `copy_box(text, kind)` with kind `command` or `version`; `<button class="copy" data-copy="...">`

A row, which Task 6 reuses:

```text
tr
  td.c-sev         badge, .sub "CVSS 9.4", .narrow "Odds 1.9%"
  td.c-pkg         details
                     summary: logo, .name, .tag ..., .narrow line, .visually-hidden "in orchard-api, alert 12"
                     full summary; "package-lock.json, CVE-2026-1234"; "View alert on GitHub"
                   .one: the summary on one line, hidden while the row is open
  td.c-repo.wide   link in text color
  td.c-have.wide   version, .sub "Fixed in 4.0.4"
  td.c-next        label, reason, link or copy box, then .when-open extras
  td.c-odds.wide.num, td.c-age.num
```

- [ ] **Step 1: Write the failing tests.** `first_row(**changes)` in `test_page.py` gives the only alert row of a page with `make_alert(**changes)`.

```python
PR = {"pr_url": "https://github.com/me/app/pull/9"}
NPM = {
    "ecosystem": "npm",
    "package": "lodash",
    "manifest_path": "package-lock.json",
    "patched_version": "4.17.21",
}
UPDATE = 'npm update "lodash"'
NO_PR = {"fix_status": FixStatus.OK}
FAILED = {"fix_status": FixStatus.FAILED, "fix_failure": FixFailure("Too old")}
WHY = "Dependabot has not opened a pull request."


@pytest.mark.parametrize(
    ("changes", "closed", "opened"),
    [
        (PR | {"pr_checks": PrChecks.READY}, "Ready to merge Open pull request", ""),
        (
            PR | {"pr_checks": PrChecks.CONFLICT},
            "Merge conflicts Open pull request",
            "",
        ),
        (PR | {"pr_checks": None}, "PR waiting Open pull request", ""),
        (
            NPM | FAILED,
            f"Update by hand {UPDATE}",
            "Dependabot could not update it: Too old",
        ),
        (NPM | NO_PR, f"Update by hand {UPDATE}", WHY),
        (
            NPM | NO_PR | {"manifest_path": "package.json"},
            "Update by hand lodash@4.17.21",
            WHY,
        ),
        (
            NO_PR,
            'Update by hand uvx pur -r "requirements.txt" --only "requests"',
            f"{WHY} Moves to the latest version, which can be a new major one, and does"
            " not update hashes. Needs uv. Or set the version yourself:"
            " requests==2.32.0",
        ),
        ({"patched_version": None}, "No fix yet", ""),
        (NPM, f"Unknown Fix status unavailable. {UPDATE}", ""),
        (
            NPM | NO_PR | {"pr_denied": True},
            f"Unknown The token cannot read pull requests here. {UPDATE}",
            "",
        ),
    ],
)
def test_next_step_says_what_to_do(changes, closed, opened):
    cell = first_row(**changes).one(".c-next")
    assert cell.shown() == closed
    assert cell.text() == f"{closed} {opened}".strip()


@pytest.mark.parametrize(
    ("sent", "patched", "cell", "folded"),
    [
        ("4.0.3", "4.0.4", "4.0.3 Fixed in 4.0.4", "4.0.3 in app, fixed in 4.0.4"),
        (
            ">= 2.31,< 3",
            "2.32.4",
            "Allows >= 2.31, < 3 Fixed in 2.32.4",
            "Allows >= 2.31, < 3 in app, fixed in 2.32.4",
        ),
        ("", "2.0", "Unknown Fixed in 2.0", "Unknown version in app, fixed in 2.0"),
        ("1.0", None, "1.0", "1.0 in app"),
    ],
)
def test_installed_version_stands_above_the_fixed_one(sent, patched, cell, folded):
    row = first_row(installed=sent, patched_version=patched)
    assert row.one(".c-have").shown() == cell
    assert row.one(".c-pkg").one(".narrow").text() == folded
```

  Also:
  - `odds` and `likely`: `None` gives `—`, false; `0.0` and `0.099` give `<0.1%`, false; `1.94` gives `1.9%`, false; `4.94` gives `4.9%`, false; `4.96` gives `5.0%`, true; `97.3` gives `97.3%`, true.
  - `test_columns`: `Severity, Package, Repository, Installed, Next step, Exploit odds, Age`. All but Installed and Next step have a sort link. `aria-sort` stands only on the active one, and on none for `/?sort=cvss`, which still sorts.
  - `test_row_in_short_and_in_full`: for a new, transitive alert the package cell shows `requests New Transitive Bad thing`; its `<details>` also holds `requirements.txt, GHSA-xxxx-yyyy-zzzz` (the CVE ID when there is one) and the link `View alert on GitHub`, which is missing without `html_url`. The severity cell shows `High CVSS 7.5`, or `High CVSS —`; age reads `38 d` at `FIXED_NOW`.
  - `test_two_boxes`: runtime alerts first, with the headings `1 runtime alert` and `2 development-only alerts`. With an alert without a scope the first reads `2 runtime or unmarked alerts`. Each table's hidden `<caption>` repeats its heading. No box for an empty part.
  - `test_copy_box`: the button's text equals `data-copy`; `aria-label` is `Copy command: npm update "lodash"` or `Copy version: lodash@4.17.21`. PR and alert links have an `aria-label` that starts with their text and names package and repository.
  - Markup in a package name, a version, a manifest path and a fix title is escaped.
  - Script harness for `copy.js`: a click adds the class `copied` and writes "Copied" to `#announce`; both are cleared after 2 s. A second click, also on another button, restarts one shared timer and leaves one button marked. The prompt still appears when copying fails.
  - `test_logos.py`: the logo has `role="img"` and a `<title>` with the ecosystem; without a logo the name itself shows. `test_logo_file_only_draws_shapes` also covers `icons.svg`.
- [ ] **Step 2:** Run `uv run pytest tests/test_wording.py tests/test_page.py tests/test_copy_js.py tests/test_logos.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**
  - The words of a command are `inline-block` spans with real spaces between them, so a line never breaks inside `--upgrade-package`.
  - The sort link of Exploit odds has the title "EPSS: chance of being exploited in the next 30 days". Ids: `sort-run-<key>` and `sort-dev-<key>`.
  - Opening shows `.when-open` and hides `.one` with `tr:has(details[open])`.
  - CSS, wide: `table-layout: fixed`; columns 9, 24, 11, 11.5, 27.5, 10.5 and 6.5%; cells padding 9px 10px, top aligned; `.name` 600 15px mono; `.ver` 600 14px mono; `.sub` 13px `--muted`; copy box `min-height: 28px`, 13px/1.4 mono, `--pr-open` border when copied. Badge `min-width: 62px`: critical is solid with `--on-sev`, high tinted with a border, medium only a border, low and unknown `--muted`. Likely odds are `--sev-high`, weight 600.
  - CSS, headings: `th` sticky, 13px 600, on `--bg`. `.box` has `position: relative`, radius 8px and `overflow: clip`, and `html` has `scroll-padding-top: 2.75rem`, so the heading never covers what has focus.
  - CSS, narrow: `main` is the container (`container-type: inline-size`). Up to 939px `.wide` hides, `.narrow` shows, and the columns are 14.5, 36.5, 39.5 and 9.5%. Up to 574px the box scrolls and the table keeps `min-width: 575px`.
  - `fix_note` answers for every requirements file, so show it only beside a command. The old package view uses the new copy box until Task 6.
- [ ] **Step 4:** Run the tests of Step 2, `tests/test_app.py` and `tests/test_style.py`. Expected: PASS once the tests for the old columns, the splitter, the Fix icons and "Copy fix" are replaced.
- [ ] **Step 5:** Docs: the table and its words replace "Fix column", "PR icon", "Copy fix" and "Copy version". Commit as `feat: alerts table with installed versions and next steps`

### Task 6: Packages in the same table

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/wording.py`, `src/dependaboard/fix_command.py`, `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`
- Test: `tests/test_view.py`, `tests/test_wording.py`, `tests/test_fix_command.py`, `tests/test_page.py`, `tests/test_app.py`, `tests/test_logos.py`
- Docs: `docs/wiki/architecture.md`, `README.md`

**Interfaces:**
- Consumes: `alert_row`, `copy_box`, `installed`, `step`, `step_counts`
- Produces:
  - `view.PackageGroup`, frozen: `alerts: tuple[Alert, ...]`, `worst: Alert` (severity, then CVSS), `repos: tuple[str, ...]`, `fixed_versions: tuple[str, ...]`, `steps: tuple[tuple[Step, int], ...]`, `epss: float | None` (highest), `oldest: Alert`
  - `view.package_groups(alerts: Iterable[Alert]) -> list[PackageGroup]`: a group stands where its first alert stands and keeps the order of its alerts
  - `view.alert_groups(alerts: Iterable[Alert]) -> list[PackageGroup]`: one group per alert, so both views share one template loop
  - `view.step_phrase(step: Step, count: int) -> str`
  - `wording.installed_all(alerts: Iterable[Alert]) -> list[Installed | None]`: distinct, by text, `None` last
  - `fix_command.shared_command(alerts: Collection[Alert]) -> str | None`: only when all are in one repository and have the same command
- Removes: `action_label`, `action_phrase`, `affected_repo_count`

- [ ] **Step 1: Write the failing tests**
  - `test_view.py`: sorted by age, packages come in the order of their oldest alert, and the alerts in a group keep that order. The same name in two ecosystems stays two groups. `step_phrase` for 1 and 2: `ready to merge`; `to update by hand`; `PR needs work`, `PRs need work`; `PR waiting`, `PRs waiting`; `without a fix`; `unknown`.
  - `installed_all` of `4.0.3`, `""`, `4.0.1`, `4.0.3` gives 4.0.1, 4.0.3, `None`. `shared_command` is `None` for two repositories, for different commands, and when one alert has none.
  - `test_package_row_sums_up_its_alerts`, with three alerts for `requests` in `me/a` and `me/b`: `2.30.0` failed, `2.31.0` failed, unknown version with a failing PR, fixed in `2.32.0` twice and `3.0`, with 9.1 as highest CVSS and 7.5% as highest odds. The cells show, in order: `High CVSS 9.1`; `requests 3 alerts`; `2 repos`; `2.30.0 2.31.0 Unknown Fixed in 2.32.0, 3.0`; `2 to update by hand, 1 PR needs work`; `7.5%`; `38 d`. Three `tr.child` follow, with the text of those alerts' rows in the Alerts view.
  - `test_package_with_one_alert_is_that_alert`: its row has the text of the one in the Alerts view, and there is no `.child`.
  - `test_package_tags`: `2 new` when two of three are new; `Transitive` only when all are.
  - `test_package_view_can_be_sorted`: `/?group=package&sort=age` orders the packages and its sort links keep `group=package`.
  - `test_package_command_is_shown_once_for_one_repository`: two `package-lock.json` alerts in one repository show the command in the package row; in two repositories they do not.
  - Headings: `2 runtime packages`, and `1 development-only package` only when all its alerts are.
- [ ] **Step 2:** Run `uv run pytest tests/test_view.py tests/test_wording.py tests/test_fix_command.py tests/test_page.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** One `<tbody>` per group: the package row, whose `<details>` holds only its `<summary>`, then the `.child` rows. CSS shows them with `tbody:has(.group-row details[open]) > .child`; a child cell is tinted with 55% `--panel`, and the first has a 4px inset line. Installed versions stand one per line, in the folded line with commas.
- [ ] **Step 4:** Run the tests of Step 2, `tests/test_app.py`, `tests/test_style.py` and `tests/test_logos.py`. Expected: PASS once the tests of the old package table are replaced.
- [ ] **Step 5:** Architecture page and README. Commit as `feat: packages in the same table, in the chosen order`

### Task 7: Side column

**Files:**
- Modify: `src/dependaboard/view.py`, `src/dependaboard/wording.py`, `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`, `src/dependaboard/static/charts.js`
- Test: `tests/test_view.py`, `tests/test_wording.py`, `tests/test_page.py`, `tests/test_app.py`, `tests/test_style.py`, `tests/test_charts.py`, `tests/test_trend_js.py`, `tests/js/trend_harness.mjs`
- Docs: `docs/wiki/architecture.md`, `docs/glossary.md`, `README.md`

**Interfaces:**
- Consumes: `pool`, `matching`, `names`, `fill-<severity>`, `counted`
- Produces:
  - `wording.watch_title(off: int, unread: int, total: int) -> str`; `off` and `total` leave out archived repos
  - `wording.trend_note(labels: Sequence[str], values: Sequence[int], days: int) -> str`; of equal peaks it names the latest
  - `view.TREND_RANGES = (30, 90, 180, 365)`; `view.trend_data(open_alerts, closed, now, days=365)` returns `{"labels", "serious", "all"}`, which is also the whole content of `#chart-data`; `serious` is critical and high
  - `view.RepoBar`, frozen: `repo: str`, `total: int`, `parts: tuple[tuple[Severity, int, int], ...]` (severity, x, width)
  - `view.repo_bars(alerts: Iterable[Alert], selected: str | None) -> list[RepoBar]`: most alerts first, then by name; a width is `max(1, round(92 * n / largest))`, worst severity first
  - `view.repo_href(params: ViewParams, repo: str) -> str`: the link of the selected repository clears it
- Removes: `chart_data`, `_repo_chart`, `_ecosystem_chart`, `bar_cells`, `AGE_BUCKETS`, `BAR_CELLS`, `OTHER_LABEL`, and the four small charts in `charts.js`

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(
    ("off", "unread", "total", "title"),
    [
        (23, 1, 38, "23 of 38 repos are not watched"),
        (1, 0, 38, "1 of 38 repos is not watched"),
        (0, 2, 38, "2 repos could not be read"),
        (0, 1, 1, "1 repo could not be read"),
        (0, 0, 38, "All 38 repos are watched"),
        (0, 0, 1, "1 repo is watched"),
        (0, 0, 0, "No repos to watch"),
    ],
)
def test_watch_title(off, unread, total, title):
    assert watch_title(off, unread, total) == title


DAYS = [(date(2025, 1, 11) + timedelta(days=i)).isoformat() for i in range(365)]


@pytest.mark.parametrize(
    ("values", "note"),
    [
        ([0] * 355 + [26] * 5 + [16] * 5, "Peak of 26 on 5 Jan, 16 today."),
        ([0] * 345 + [26] * 10 + [16] * 10, "Peak of 26 on 31 Dec 2025, 16 today."),
        ([0] * 364 + [16], "16 today, the highest in these 30 days."),
        ([9] * 335 + [0] * 30, "No open alerts in these 30 days."),
    ],
)
def test_trend_note(values, note):
    assert trend_note(DAYS, values, 30) == note
```

  Also:
  - `repo_bars` of one critical and two high alerts in `o/a` and one low in `o/b`: `RepoBar("o/a", 3, ((CRITICAL, 0, 31), (HIGH, 31, 61)))`, then `RepoBar("o/b", 1, ((LOW, 0, 31),))`. `repo_bars([], "o/x") == [RepoBar("o/x", 0, ())]`.
  - The `trend_data` tests move to `serious` and `all`: a medium alert counts only in `all`.
  - `test_watch_card`, with two repos off (one archived), one without `dependabot.yml`, one forbidden with a message and one fine: the title is `1 of 4 repos is not watched`; the folded lists are `1 repo with alerts off` with the link `Turn on`, and `1 repo without dependabot.yml`; the forbidden repo is visible with its message and the link `Settings`; the archived one is nowhere in the card. With nothing to report the card is only its title.
  - `test_repo_card`: 20 repos with alerts and one without give 15 bars and a folded `5 more repos`. On `/?repo=` the last of them, that list is open and its bar has `aria-current="true"` and leads to `/`. With `&severity=critical` and no such alert the bar still shows, with 0. Below: `1 watched repo has no open alerts.` and its folded name.
  - `test_trend_card`: `#charts` holds one canvas, the range list and four sentences, of which only the one for 90 days is not `hidden`. The notes about ignored filters and incomplete history stay. `test_view_switch_keeps_the_chart_section_identical` stays unchanged.
  - Trend harness: datasets `Critical and high`, `All`, in that order; `fill` is `origin`; not stacked. After the range 30 is chosen, only that sentence shows. After a swap the kept range cuts labels **and** data: 30 values, the first for `d335`. Today only the labels are cut, so after a filter click the chart shows the wrong days.
- [ ] **Step 2:** Run `uv run pytest tests/test_view.py tests/test_wording.py tests/test_page.py tests/test_trend_js.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the three cards of the outline.
  - Watch card, under the title when repos are off: "Dependabot alerts are off there, so this page cannot show their problems." Then "8 watched repos have no dependabot.yml, so they get no version updates." (one: "has", "it gets"). Unreadable repos as `name: status (message)`, `Settings` only for `forbidden`. Border `--sev-high` when repos are off or unreadable.
  - Repository card: `<svg width="92" height="10">` with one `<rect class="fill-...">` per part, then the number. "No matching alerts." when there is no bar.
  - `charts.js`: `serious` solid in `--sev-high`; `all` as a 1.5px `--accent` line over a fill of the same color plus `4d`, or no fill color when the token is empty. `pointRadius: 0`, no Chart.js legend but an HTML one, 3 x ticks without grid, y from 0 in whole numbers with at most 4 ticks. Restore the kept range before reading any data. `.chart-box` 9rem high. The canvas is labeled "Open alerts over time: critical and high, and all"; its fallback text gives today's two numbers. All four sentences are in the page, so `filters.js` still sees when a chart has not changed.
  - CSS: `#live` is a grid of `minmax(0, 1fr) 280px`, gap 14px 24px, items at the start. The heading row spans both columns and `.work` has `grid-row: 2 / span 4` with `grid-template-rows: repeat(4, auto) 1fr`: the empty last row takes the extra height, or a long table would pull the cards apart. Up to 1247px of container width the cards stand below the table in `repeat(auto-fit, minmax(min(260px, 100%), 1fr))`. Folded lists scroll beyond 12rem. A repo bar is at least 28px high, tinted with 16% `--accent` when selected.
- [ ] **Step 4:** Run the tests of Step 2, `tests/test_app.py`, `tests/test_style.py`, `tests/test_charts.py` and `tests/test_filters_js.py`. Expected: PASS once the tests of the strip, the coverage panel, the problems panel and the small charts are replaced.
- [ ] **Step 5:** Docs: one chart instead of five, the three cards, "watched" in the glossary. Commit as `feat: overview in a side column`

### Task 8: Search results, decision record, browser check

**Files:**
- Create: `docs/adr/0025-table-first-page.md`
- Modify: `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`
- Test: `tests/test_page.py`, `tests/test_app.py`
- Docs: `docs/adr/README.md`, the status lines of ADRs 0006, 0007 and 0018, `docs/wiki/architecture.md`, `README.md`, `docs/TODO.md`, the spec's status

- [ ] **Step 1: Write the failing test** `test_search_lists_where_a_package_is_installed`, with the data of `_sbom_client`: `/?q=lodash` has the link `Installed in 1 repo` to `#used-in`, whose heading reads the same. Columns: `Package, Repository, Installed, Open alerts`; cells `lodash`, `app`, `4.17.20`, `None`. The notes on loading and unavailable SBOMs stay. `/?q=left-pad` reads `Not found in the 1 package list loaded`, and without any loaded list `No package lists loaded yet`. Without a search there is no `#used-in`.
- [ ] **Step 2:** Run `uv run pytest tests/test_page.py tests/test_app.py -q`. Expected: FAIL on the new words.
- [ ] **Step 3: Implement** in the `.box` and `.list` styles, with "Every match in the package lists (SBOMs) of your repos, with or without an alert. Only the repository and ecosystem filters apply here." Remove what is left of `.table`, `.table-wrap`, `.pkg`, `.panel` and other unused rules.
- [ ] **Step 4:** Run the same tests and `tests/test_style.py`. Expected: PASS. Commit as `feat: list where a searched package is installed`
- [ ] **Step 5: Browser check** with a throwaway Playwright and axe script against the app with made-up data; no new dependency in the repo. In both themes, at 640, 720, 1280 and 1440 px, with and without JavaScript, and at 360 px for the page width:
  - The first alert starts above 330 px at 1440 x 900 and above 420 px at 720 x 900.
  - No cut column and no sideways scrolling from 640 px up; the page itself never scrolls sideways.
  - Open a row, filter, clear, switch to packages, open a package, sort from a stuck heading, copy, change the trend range and then filter. Focus stays, the page does not jump, no CSP message in the console.
  - axe finds no WCAG A or AA problem, also with a row open and with no match.

  Each defect gets a failing test first where a test can catch it.
- [ ] **Step 6: Docs.** ADR 0025: table first with a side column; the version from `dependency.version_requirement` and how it is told from a range; tabs that join two next actions while MCP keeps seven; numbers that follow the other filters; local times; one chart; odds stand out from 5%. It replaces the layout part of 0006 and amends 0007 and 0018. README intro describes the new page. TODO gets the spec's note on `pur` and ranges. The spec's status becomes "Implemented".
- [ ] **Step 7: Full gate.** `uv run pytest --cov`, `uv run ty check`, `uv run ruff check`. Expected: all pass, coverage at least 80%.
- [ ] **Step 8:** Commit as `docs: record the table-first page`
