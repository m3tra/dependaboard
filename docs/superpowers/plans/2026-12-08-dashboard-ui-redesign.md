# Dashboard UI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restyle the dependaboard dashboard as a dark "security console" overview stack, with one-click severity chips and sortable headers, without changing data, routes or the CSP.

**Architecture:**
- **Server side:** pure helpers in `view.py` build the filter and sort hrefs from the allow-listed `ViewParams`. `app.py` passes them into the template context with the unfiltered totals.
- **Templates and CSS:** templates are rewritten around a token-based `style.css`. Dark is the default, and `prefers-color-scheme: light` swaps the tokens.
- **Charts:** `charts.js` reads the same tokens through `getComputedStyle`.

**Tech Stack:** Python 3.12, FastAPI, Jinja2 (autoescape), vendored Chart.js 4.6.3, plain CSS, pytest + TestClient.

**Spec:** `docs/superpowers/specs/2026-12-08-dashboard-ui-redesign-design.md`

## Global Constraints

- The CSP is unchanged.
  - No `style=` attributes and no `<style>` elements.
  - No inline `<script>` except the existing `<script type="application/json" id="chart-data">`.
  - No external origins, no web fonts, no new dependencies, no build step.
- Autoescape stays on, with no `|safe`. Alert links still go through `safe_github_url`.
- **Query params** stay allow-listed: `severity`, `repo`, `ecosystem`, `sort`, `dir` only.
- **Routes:** `GET /`, `POST /refresh` (CSRF check unchanged), `/static/...`. No new routes.
- **Theme** tokens are CSS custom properties on `:root`:
  - **Names:** `--bg`, `--panel`, `--border`, `--text`, `--muted`, `--accent`, `--sev-critical`, `--sev-high`, `--sev-medium`, `--sev-low`, `--sev-unknown`.
  - **Dark defaults:** `--bg #0d1117`, `--panel #161b22`, `--border #30363d`, `--text #e6edf3`, `--muted #8b949e`.
  - **Light scheme:** the light values live inside `@media (prefers-color-scheme: light) { :root { ... } }`.
- **Contrast:** WCAG AA, 4.5:1, in both schemes, for these pairs:
  - `--text` and `--muted` on `--bg` and on `--panel`
  - `--accent` on `--panel`
  - each `--sev-*` on `--panel`
- **Fonts:** a system sans stack for text, `ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace` for package names and versions.
- **Accessibility:** keep `:focus-visible` rings, `prefers-reduced-motion`, the semantic table with `scope`, the canvas text fallbacks, the four canvas ids, and the `View on GitHub` link text. The layout must stay usable at 360px wide.
- **Quality:** ruff and ty clean (run `uv run ruff check --fix && uv run ruff format`; never fix lint by hand), branch coverage ≥ 80%, robust tests, `docs/quality-checklist.md`, LF line endings. Existing security tests in `tests/test_app.py` must keep passing unmodified; copy-only assertions may be updated.
- **Commit trailer:** `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

## Review Focus

1. **Odd repo names.** A repo name with `.`, `-` or `_`, or an ecosystem like `rust-crates`, must survive the round trip into a chip or header href and back through `parse_view_params` unchanged. The filter must still apply. (Task 1 round-trip test.)
2. **Combining filters.** Clicking a severity chip while a repo filter is active keeps the repo filter. The resulting empty table shows the "Clear filters" link, not a blank page. (Tasks 1 and 2.)
3. **Tiles under a filter.** Tiles and chip counts show snapshot totals, not filtered totals. Filtering to "low" must not make the Critical tile read 0. (Task 2.)
4. **Light mode.** Light mode must not drop below AA contrast. (Task 3 contrast test parses both token sets.)
5. **Long values.** A very long summary must not break the table. It is clipped by CSS, and the full text stays available in `title`, escaped. (Task 2 test for title plus escaping.)

---

### Task 1: View helpers for links and counts

**Files:**
- Modify: `src/dependaboard/view.py`
- Test: `tests/test_view.py`

**Interfaces:**
- Consumes: `ViewParams`, `SortKey`, `Severity`, `parse_view_params(query, known_repos, known_ecosystems)` (existing).
- Produces:
  - `to_query(params: ViewParams) -> str`: returns `"/"` for default params. Otherwise it returns `"/?" + urlencode(...)`, with keys in the order severity, repo, ecosystem, sort, dir. It omits fields at their default (no severity/repo/ecosystem, `sort=severity`, `desc=True`), and emits `dir=asc` only when `desc` is False.
  - `severity_href(params: ViewParams, severity: Severity | None) -> str`: `to_query` with severity replaced and the other fields kept.
  - `sort_href(params: ViewParams, key: SortKey) -> str`:
    - If `key == params.sort`, it flips `desc`.
    - Otherwise it sets `sort=key` with `desc` True for `SEVERITY` and `AGE` and False for `REPO`, `PACKAGE` and `ECOSYSTEM`.
    - Filters are kept.
  - `affected_repo_count(alerts: Iterable[Alert]) -> int`: the number of distinct `alert.repo` values.

- [ ] **Step 1: Write the failing tests** in `tests/test_view.py`:

```python
def test_to_query_default_is_root():
    assert to_query(ViewParams()) == "/"


def test_to_query_orders_and_omits_defaults():
    p = ViewParams(
        severity=Severity.HIGH, repo="m3tra/POS2", sort=SortKey.AGE, desc=False
    )
    assert to_query(p) == "/?severity=high&repo=m3tra%2FPOS2&sort=age&dir=asc"


@pytest.mark.parametrize("repo", ["o/a.b-c_d", "o/..x", "o/name with space"])
def test_query_round_trips_through_parser(repo):
    p = ViewParams(
        severity=Severity.LOW,
        repo=repo,
        ecosystem="rust-crates",
        sort=SortKey.PACKAGE,
        desc=False,
    )
    href = to_query(p)
    query = dict(parse_qsl(urlsplit(href).query))
    assert parse_view_params(query, [repo], ["rust-crates"]) == p


def test_severity_href_keeps_other_filters():
    p = ViewParams(repo="o/r", ecosystem="pip", sort=SortKey.REPO, desc=False)
    assert (
        severity_href(p, Severity.CRITICAL)
        == "/?severity=critical&repo=o%2Fr&ecosystem=pip&sort=repo&dir=asc"
    )
    assert severity_href(ViewParams(severity=Severity.HIGH), None) == "/"


def test_sort_href_flips_active_column():
    assert sort_href(ViewParams(), SortKey.SEVERITY) == "/?dir=asc"
    assert (
        sort_href(ViewParams(sort=SortKey.REPO, desc=False), SortKey.REPO)
        == "/?sort=repo"
    )


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (SortKey.AGE, "/?sort=age"),
        (SortKey.PACKAGE, "/?sort=package&dir=asc"),
    ],
)
def test_sort_href_new_column_default_direction(key, expected):
    assert sort_href(ViewParams(severity=Severity.LOW), key) == expected.replace(
        "/?", "/?severity=low&"
    )


def test_affected_repo_count_distinct():
    alerts = [make_alert(repo="o/a"), make_alert(repo="o/a"), make_alert(repo="o/b")]
    assert affected_repo_count(alerts) == 2
    assert affected_repo_count([]) == 0
```

(Use the existing alert factory in `tests/test_view.py`; add it if the module has none.)

- [ ] **Step 2: Run** `uv run pytest tests/test_view.py -q`. Expected: FAIL (ImportError on the new names).
- [ ] **Step 3: Implement** the four functions in `view.py`. Use `dataclasses.replace` and `urllib.parse.urlencode`. Values come only from `ViewParams` fields (`.value` for enums), so nothing outside the allow-list can be emitted.
- [ ] **Step 4: Run** `uv run pytest tests/test_view.py -q`. Expected: PASS.
- [ ] **Step 5: Lint and commit:** `uv run ruff check --fix && uv run ruff format`, then commit `feat(view): add filter/sort href helpers and affected repo count`.

---

### Task 2: Templates and context, overview stack

**Files:**
- Modify: `src/dependaboard/app.py` (`_index_context`)
- Modify: `src/dependaboard/templates/base.html`, `templates/index.html`, `templates/error.html`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes (from Task 1): `to_query`, `severity_href`, `sort_href`, `affected_repo_count`, `SortKey`.
- Produces: these context keys, added to the existing ones:
  - `overall_counts: dict[Severity, int]`: `severity_counts(snapshot.alerts)`, unfiltered.
  - `total_open: int`: `len(snapshot.alerts)`.
  - `affected_repos: int`: `affected_repo_count(snapshot.alerts)`.
  - `severity_href`, `sort_href`: the functions.
  - `sort_keys`: `list(SortKey)`.
  - `filtered: bool`: whether `to_query(params) != "/"` once sort and dir are ignored, meaning any of severity, repo or ecosystem is set.

**Markup contract.** Task 3 styles these class names, so use them exactly:
- `site-header`, `brand`, `header-meta`
- `tiles` > `tile` (plus `tile-critical`, `tile-high`)
- `chart-grid` > `chart-card`
- `filter-bar`, `chips` > `chip` (`aria-current="true"` on the active one)
- `filters` (the GET form)
- `table-wrap` > `table`, with `th` > `a.sort` (`aria-sort` on the active header)
- `badge sev-<value>`, `pkg` (monospace cell), `summary` (clipped cell)
- `panel panel-warn` (problems), `details.alerts-off`, `empty`

**Page order:**
1. Header: brand, "N repos · fetched HH:MM UTC", Refresh POST form.
2. Tiles: Open, Critical, High, "Repos affected X / N".
3. Chart strip.
4. Filter bar: chips with overall counts, then the form for repo, ecosystem, sort and dir, plus Apply.
5. Table, or the empty state.
6. The problems panel, if there are problems.
7. `<details class="alerts-off"><summary>Alerts off (N)</summary>…</details>`, if there are disabled repos.

`error.html` uses the same header and panel styles.

- [ ] **Step 1: Write the failing tests** in `tests/test_app.py`. Reuse `make_alert`, `make_snapshot` and `build_client`. Add a local helper `snapshot_with(*alerts: Alert) -> Snapshot`, which wraps `make_snapshot` with one OK `RepoResult` per distinct repo.

```python
def test_severity_chips_link_and_mark_active():
    client, _ = build_client(
        snapshot_with(make_alert(repo="o/r", severity=Severity.HIGH))
    )
    body = client.get("/?repo=o/r&severity=high").text
    assert 'href="/?severity=critical&amp;repo=o%2Fr"' in body
    assert re.search(r'<a[^>]*aria-current="true"[^>]*>\s*High', body)


def test_tiles_use_unfiltered_totals():
    client, _ = build_client(
        snapshot_with(
            make_alert(severity=Severity.CRITICAL),
            make_alert(severity=Severity.LOW, number=2),
        )
    )
    body = client.get("/?severity=low").text
    tile = re.search(r'class="tile tile-critical".*?</', body, re.S).group(0)
    assert ">1<" in tile


def test_affected_repos_tile_counts_out_of_total():
    # snapshot: 3 repo results, alerts in 2 of them
    ...
    assert re.search(r"2\s*/\s*3", body)


def test_sort_header_links_flip_direction(client):
    body = client.get("/").text
    assert 'href="/?dir=asc"' in body  # active severity column flips
    assert 'aria-sort="descending"' in body


def test_alerts_off_is_collapsed_details():
    # snapshot with 2 ALERTS_DISABLED repos
    assert re.search(
        r'<details class="alerts-off">\s*<summary>Alerts off \(2\)</summary>', body
    )
    assert '<details class="alerts-off" open' not in body


def test_problems_panel_only_when_problems(client):
    assert "panel-warn" not in client.get("/").text


def test_empty_filtered_state_offers_clear_link():
    body = client.get("/?severity=critical").text  # snapshot has no critical alerts
    assert 'class="empty"' in body and 'href="/"' in body and "Clear filters" in body


def test_long_summary_has_escaped_title():
    summary = '<b>x</b>"' + "y" * 300
    body = ...  # alert with that summary
    assert 'title="&lt;b&gt;x&lt;/b&gt;&#34;' in body
    assert "<b>x</b>" not in body


def test_hostile_repo_name_escaped_in_hrefs():
    # Repo names are regex-validated upstream; this guards the template anyway.
    repo = 'o/"><script>'
    body = ...  # snapshot containing that repo, GET /?repo=<quoted repo>
    assert "<script>" not in body.split('id="chart-data"')[0]


def test_rendered_pages_have_no_inline_style(client):
    for body in (client.get("/").text, client.get("/?severity=nope").text):
        assert "style=" not in body and "<style" not in body
```

The `...` lines build a snapshot with the stated contents through the existing factories. Write them out in full.

- [ ] **Step 2: Run** `uv run pytest tests/test_app.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - Add the context keys to `_index_context`. Keep its complexity under the ruff limit; extract a helper if needed.
  - Rewrite the three templates per the contract above.
  - Keep these unchanged:
    - every existing `id` (`summary-heading`, `chart-*`, `chart-data`)
    - the canvas `role` and `aria-label` and the fallback text
    - the `visually-hidden` table caption
    - the `View on GitHub` link and its aria-label
  - Existing copy-only assertions that changed (for example the "Dependabot alerts disabled" heading, now "Alerts off (N)") are updated in the same commit. Security tests are not touched.
- [ ] **Step 4: Run** `uv run pytest tests/test_app.py tests/test_view.py -q`. Expected: PASS.
- [ ] **Step 5: Lint and commit:** `feat(ui): overview stack templates with severity chips and sortable headers`.

---

### Task 3: Theme stylesheet

**Files:**
- Modify: `src/dependaboard/static/style.css` (full rewrite)
- Create: `tests/test_style.py`

**Interfaces:**
- Consumes: the markup contract class names from Task 2.
- Produces: the theme tokens named in Global Constraints. Task 4 reads them.

- [ ] **Step 1: Write the failing tests** in `tests/test_style.py`. Parse the CSS with small regexes; add no dependency.

```python
CSS = (Path(dependaboard.__file__).parent / "static" / "style.css").read_text("utf-8")
TOKENS = [
    "--bg",
    "--panel",
    "--border",
    "--text",
    "--muted",
    "--accent",
    "--sev-critical",
    "--sev-high",
    "--sev-medium",
    "--sev-low",
    "--sev-unknown",
]


def tokens(block: str) -> dict[str, str]: ...  # {name: "#rrggbb"} from "--x: #hex;"
def dark() -> dict[str, str]: ...  # first ":root {...}" block
def light() -> dict[
    str, str
]: ...  # ":root {...}" inside "@media (prefers-color-scheme: light)"
def contrast(a: str, b: str) -> float: ...  # WCAG 2.x relative luminance ratio


def test_dark_defaults_match_spec():
    t = dark()
    assert set(TOKENS) <= t.keys()
    assert (t["--bg"], t["--panel"], t["--border"], t["--text"], t["--muted"]) == (
        "#0d1117",
        "#161b22",
        "#30363d",
        "#e6edf3",
        "#8b949e",
    )


def test_light_scheme_overrides_every_token():
    assert set(TOKENS) <= light().keys()


@pytest.mark.parametrize("scheme", [dark, light])
@pytest.mark.parametrize(
    ("fg", "bg"),
    [
        ("--text", "--bg"),
        ("--text", "--panel"),
        ("--muted", "--bg"),
        ("--muted", "--panel"),
        ("--accent", "--panel"),
        *[
            (f"--sev-{s}", "--panel")
            for s in ("critical", "high", "medium", "low", "unknown")
        ],
    ],
)
def test_aa_contrast(scheme, fg, bg):
    t = scheme()
    assert contrast(t[fg], t[bg]) >= 4.5


def test_contrast_helper_known_values():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


def test_no_external_resources():
    assert "@import" not in CSS and "url(" not in CSS and "http" not in CSS


def test_accessibility_hooks_present():
    assert ":focus-visible" in CSS
    assert "prefers-reduced-motion" in CSS
    assert ".visually-hidden" in CSS
```

- [ ] **Step 2: Run** `uv run pytest tests/test_style.py -q`. Expected: FAIL (tokens missing).
- [ ] **Step 3: Implement** `style.css`:
  - Tokens and the light override.
  - Hex colours appear only in the two `:root` blocks; rules use `var(--...)`. A pill background may use `color-mix(in srgb, var(--sev-x) 15%, transparent)`.
  - **Header bar:** flex.
  - **Tiles:** a grid `repeat(auto-fit, minmax(9rem, 1fr))`.
  - **Chart grid:** `repeat(auto-fit, minmax(14rem, 1fr))`, with a compact chart height of about 160px.
  - **Chips:** rounded, outlined. The active one uses `--accent`.
  - **Table:** `.table-wrap { overflow-x: auto }`; `.summary` clipped to one line with an ellipsis and a max width; `.pkg` in the monospace stack.
  - **Status panels:** `.panel-warn` has a high-severity border; `details.alerts-off` is muted.
  - **Accessibility:** `:focus-visible` outline in `--accent`; `prefers-reduced-motion` turns transitions off.
  - **Narrow screens:** check usability at 360px.
- [ ] **Step 4: Run** `uv run pytest tests/test_style.py tests/test_app.py -q`. Expected: PASS.
- [ ] **Step 5: Lint and commit:** `feat(ui): dark console theme with light scheme and AA contrast tests`.

---

### Task 4: Themed charts, ADR and docs

**Files:**
- Modify: `src/dependaboard/static/charts.js`
- Modify: `tests/test_charts.py`
- Create: `docs/adr/0006-ui-dark-console-overview.md`
- Modify: `docs/adr/README.md` (index), `docs/wiki/architecture.md` (template context and view helpers), `docs/TODO.md` if any item is resolved or added

**Interfaces:**
- Consumes: the theme tokens from Task 3; the existing `chart-data` JSON shape (unchanged).
- Produces: nothing for later tasks.

- [ ] **Step 1: Write the failing tests** in `tests/test_charts.py`:

```python
def test_charts_js_reads_theme_tokens():
    js = CHARTS_JS.read_text("utf-8")
    assert "getComputedStyle" in js
    for name in (
        "--sev-critical",
        "--sev-high",
        "--sev-medium",
        "--sev-low",
        "--sev-unknown",
        "--text",
        "--muted",
        "--border",
        "--accent",
    ):
        assert name in js


def test_charts_js_has_no_hardcoded_colors():
    js = CHARTS_JS.read_text("utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", js)
    assert "rgb(" not in js
```

(Reuse the module's existing path constant for `charts.js`.)

- [ ] **Step 2: Run** `uv run pytest tests/test_charts.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Add `token(name)`, which returns `getComputedStyle(document.documentElement).getPropertyValue(name).trim()`.
  - Replace `SEVERITY_COLORS` and `NEUTRAL_COLOR` with token lookups.
  - Set Chart.js `color` (from `--muted`) and the grid and border colours (from `--border`).
  - Keep the existing safety properties: no `innerHTML`, no `eval`, and the JSON parse guard. The existing sink test must still pass.
  - Keep `maintainAspectRatio: false` so the CSS height controls the size.
  - Write ADR 0006, recording: style B, layout 1, page-reload filtering, auto light scheme with no toggle, and the unchanged CSP. Use the format of the existing ADRs.
  - Update the ADR index and the architecture wiki.
- [ ] **Step 4: Run** `uv run pytest --cov -q` (full gate). Expected: all pass, coverage ≥ 80%. Then run `uv run pre-commit run --all-files`; expected: clean.
- [ ] **Step 5: Commit:** `feat(ui): theme-aware charts; docs: ADR 0006 and architecture update`.

---

## Final verification (controller)

- Run `uv run dependaboard --no-browser --port 8765` with the real token.
- Fetch `/` and `/?severity=high`. Confirm 200 and that the response headers still carry the same CSP.
- Load the page once in a headless browser and check the console has no CSP violations.
