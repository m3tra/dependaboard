# Dependabot Coverage Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show how many repos have Dependabot alerts on, off, or unknown, and which, with a link to enable alerts on each off repo.

**Architecture:** Pure helpers (`models.safe_repo_settings_url`, `view.coverage`, `view.bar_cells`) feed new template context keys. The index template gets an "Alerts on X / N" tile and a coverage panel that replaces the old "Alerts off" `<details>`. No new routes, GitHub calls, or JS.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, pytest, plain CSS tokens.

**Spec:** docs/superpowers/specs/2026-12-08-dependabot-coverage-design.md

## Global Constraints

- CSP unchanged; no `style=` attributes, no inline scripts, no external origins.
- Jinja autoescape on, no `|safe`.
- ruff + ty clean (run `uv run ruff check --fix && uv run ruff format`, never fix lint by hand); imports at file top.
- Branch coverage >= 80%; tests assert behaviour, not substrings that can pass vacuously.
- Every CSS class used in templates has a rule in `static/style.css` (enforced by tests/test_style.py); new colour pairs meet WCAG AA text 4.5:1 (non-text bar cells 3:1).
- Never log, render or commit the token or `.env`.
- Run only affected test files while developing. Commits end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- States: **On** = `RepoStatus.OK`; **Off** = `ALERTS_DISABLED`; **Unknown** = `FORBIDDEN`, `ERROR`, `RATE_LIMITED`. Unknown is never counted as off.

## Ruling vs spec

Spec said the bar uses fixed `w-0..w-100` width classes. Replaced with 20 fixed cells (`<span class="seg seg-on|seg-off|seg-unknown">`), allocated by `bar_cells`. Same no-inline-style guarantee, simpler, exact.

## Review Focus

1. Empty snapshot (0 repos): panel and tile render, no divide-by-zero, no bar. Test in Task 2.
2. Hostile/malformed repo name (`a/b/c`, `..`, `x" onmouseover=`, no slash): no link, name escaped. Task 1 + Task 2.
3. Only one state present (all off): bar fills 20 cells, other lists absent. Task 1.
4. Tiny non-zero share (1 of 40): still gets >=1 cell. Task 1.
5. Unknown repos present: shown separately, never added to off count. Task 1 + Task 2.

---

### Task 1: Pure helpers

**Files:**
- Modify: `src/dependaboard/models.py`, `src/dependaboard/view.py`
- Test: `tests/test_models.py`, `tests/test_view.py`

**Interfaces:**
- Consumes: `REPO_NAME_RE`, `_DOT_SEGMENTS` (models.py); `RepoResult`, `RepoStatus`.
- Produces:
  - `safe_repo_settings_url(full_name: object) -> str | None` in models.py. Returns `https://github.com/<owner>/<name>/settings/security_analysis` only if `full_name` is a str that splits on `/` into exactly two parts, each matching `REPO_NAME_RE` and not in `_DOT_SEGMENTS`; else None.
  - `@dataclass(frozen=True) class Coverage` in view.py: `on: tuple[RepoResult, ...]`, `off: tuple[RepoResult, ...]`, `unknown: tuple[RepoResult, ...]`, property `total: int`.
  - `coverage(results: Iterable[RepoResult]) -> Coverage`. `off` sorted by repo name; `on` sorted by (-len(alerts), repo); `unknown` sorted by repo.
  - `BAR_CELLS = 20`; `bar_cells(cov: Coverage, cells: int = BAR_CELLS) -> list[str]` returning exactly `cells` strings from `"on" | "off" | "unknown"` (grouped in that order), or `[]` when `cov.total == 0`. Largest-remainder allocation; every non-empty state gets at least one cell (take it from the state with the most cells).

- [ ] **Step 1: Write failing tests**
  - test_models.py: `test_settings_url_valid` (`"me/app"` gives exact URL above); `test_settings_url_rejects` parametrized over `"app"`, `"a/b/c"`, `"../app"`, `"me/.."`, `""`, `'me/x" onmouseover='`, `"me/app\n"`, `None`, `42` -> None.
  - test_view.py: `test_coverage_partitions_by_status` (one result per status: OK, ALERTS_DISABLED, FORBIDDEN, ERROR, RATE_LIMITED gives on=1, off=1, unknown=3, total=5; unknown repos not in off); `test_coverage_sorting` (on: more alerts first then name; off alphabetical); `test_coverage_empty` (all empty, total 0); `test_bar_cells_length_and_grouping` (14 on / 26 off / 0 unknown -> len 20, ordered on-block then off-block, counts 7/13); `test_bar_cells_single_state` (all off -> 20 x "off"); `test_bar_cells_minimum_one_cell` (1 on / 39 off -> on count >= 1, len 20); `test_bar_cells_empty` (-> `[]`); `test_bar_cells_always_sums` over a few (on, off, unknown) triples incl. (1,1,38), (3,0,17).

- [ ] **Step 2: Run to verify fail** — `uv run pytest tests/test_models.py tests/test_view.py -q` -> ImportError/failures.
- [ ] **Step 3: Implement** the signatures above in models.py / view.py (add imports at top of view.py: `RepoResult`, `RepoStatus`).
- [ ] **Step 4: Lint + run tests** — `uv run ruff check --fix && uv run ruff format`, then the same pytest command; all pass.
- [ ] **Step 5: Commit** — `feat(view): coverage partition, bar cells and repo settings URL helpers`.

---

### Task 2: Page, styles, docs

**Files:**
- Modify: `src/dependaboard/app.py`, `src/dependaboard/templates/index.html`, `src/dependaboard/static/style.css`, `docs/wiki/architecture.md`, `docs/wiki/glossary.md` (or wherever the glossary lives), `docs/TODO.md`
- Create: `docs/adr/0007-dependabot-coverage-panel.md` (match numbering/format of existing ADRs in `docs/adr/`)
- Test: `tests/test_app.py`, `tests/test_style.py`

**Interfaces:**
- Consumes: `coverage`, `bar_cells`, `Coverage`, `safe_repo_settings_url` from Task 1.
- Produces: template context keys `coverage: Coverage`, `bar: list[str]`, `settings_url: Callable[[object], str | None]`. Removes the `disabled` key.

- [ ] **Step 1: Write failing tests** (test_app.py, using `make_snapshot`/`build_client`; mixed snapshot of 2 OK (one with an alert), 3 off, 1 FORBIDDEN):
  - `test_coverage_tile_and_counts`: page shows an "Alerts on" tile with `2 / 6`, and the panel heading "Dependabot coverage" with the on/off/unknown counts 2, 3, 1.
  - `test_off_repos_link_to_settings`: each off repo has `<a href="https://github.com/me/off1/settings/security_analysis"` with `rel="noopener noreferrer"`; the OK repos have no settings link.
  - `test_off_list_collapsed_and_old_details_gone`: off list is inside `<details>` without `open`; no element with class `alerts-off` remains.
  - `test_unknown_visible_only_when_present`: forbidden repo name appears outside any `<details>` in a section labelled Unknown; with no unknown repos the Unknown section is absent.
  - `test_unknown_not_counted_as_off`: off count equals number of ALERTS_DISABLED only.
  - `test_hostile_repo_name_no_link_and_escaped`: RepoResult repo `me/x"><script>alert(1)</script>` is ALERTS_DISABLED -> body has no raw `<script>alert(1)` and no settings href containing it; escaped text present.
  - `test_empty_snapshot_renders`: zero results -> 200, tile `0 / 0`, no `seg` spans.
  - `test_bar_has_20_cells_and_no_inline_style`: count of `class="seg ` spans == 20; no `style=` anywhere; CSP header equals `SECURITY_HEADERS` value unchanged.
  - test_style.py: add `.seg`, `.seg-on`, `.seg-off`, `.seg-unknown`, `.coverage`, `.coverage-legend`, `.coverage-bar` and any other new template classes to the class-coverage list; add `test_bar_cell_colours_nontext_contrast` asserting >= 3.0 between each cell colour token (`--accent`, `--sev-high`, `--sev-unknown`) and `--panel` in dark and light.
- [ ] **Step 2: Run to verify fail** — `uv run pytest tests/test_app.py tests/test_style.py -q`.
- [ ] **Step 3: Implement.**
  - app.py `_index_context`: add `coverage` = `coverage(snapshot.results)` (alias the import to avoid shadowing the key name), `bar` = `bar_cells(cov)`, `settings_url` = `safe_repo_settings_url`; drop `disabled`.
  - index.html: add "Alerts on" tile (`{{ coverage.on|length }} / {{ total_repos }}`, label "Alerts on"). Replace the `alerts-off` details with a `<section class="panel coverage" aria-labelledby="coverage-heading">`: heading, legend line "N on · N off · N unknown" (text, so state is not colour-only), `<div class="coverage-bar" role="img" aria-label="...">` of `<span class="seg seg-{{ state }}"></span>` cells, then `<details>` for On (name + open-alert count) and Off (name + Enable link when `settings_url(r.repo)` is truthy, with `rel="noopener noreferrer"`), and an always-visible Unknown list (reason + link if safe) only when non-empty. Keep the existing problems panel but add the same safe link per repo.
  - style.css: rules for the new classes using existing tokens only (cells: on `--accent`, off `--sev-high`, unknown `--sev-unknown`); remove the dead `details.alerts-off` rules or retarget them to the new details; keep `:focus-visible` on new links; layout works at 360px.
  - Docs: ADR 0007 (decision, three-state model, link rationale, 20-cell bar ruling), architecture.md context keys, glossary entries On/Off/Unknown coverage, TODO: tidy any resolved item.
- [ ] **Step 4: Lint, fix old tests, run** — `uv run ruff check --fix && uv run ruff format`; update any existing test_app assertions that expected the old "Alerts off (N)" summary; `uv run pytest tests/test_app.py tests/test_style.py tests/test_view.py tests/test_models.py -q` passes. Then full gate once: `uv run pytest --cov` (>= 80% branch) and `uv run ty check`.
- [ ] **Step 5: Live check** — `uv run dependaboard --no-browser`, fetch `/` and confirm 200, coverage panel text, CSP header intact; then kill the server (`taskkill //IM dependaboard.exe //F`).
- [ ] **Step 6: Commit** — `feat(ui): Dependabot coverage panel with enable links`.
