# Table-first page with installed versions: design

Status: Implemented (approved 2026-12-28). Decision record: [ADR 0025](../../adr/0025-table-first-page.md).

Mock: board "A. Table first" on the [design canvas](https://claude.ai/artifact/Eh8AH2HJWWRkNiC3yEYzTZ#artboard-TableFirst) (private, clickable, made-up data). Where the mock and this document differ, this document wins.

## Intent
The page shows tiles and charts first and the alerts last. On a 1440 x 900 screen the first alert starts at 937 px, below the fold. In half a window the fix, age and EPSS columns are off screen. The user reviewed three directions, picked A, "Table first", and asked that it also show the installed version of each package.

## Goals
- The first alert is visible without scrolling, at 1440 x 900 (295 px in the mock) and in half that width (381 px).
- Every alert shows the installed version, or says that it is unknown, next to the version that fixes it.
- Everything today's page can do stays reachable, see "Where everything goes".
- No column is cut off or needs sideways scrolling down to a 640 px wide window.

## Non-goals
- New GitHub requests or token permissions.
- Rating the jump between two versions (major, minor). The rules differ by ecosystem, so the page shows both versions and leaves the judgment to the reader.
- Sorting by version, a theme toggle, web fonts, a build step, filtering in the browser.

## Anti-goals
- A guess that looks like a fact: a version range must not look like an installed version, and a missing version says "Unknown".
- Weaker security rules: CSP, autoescape, allow-listed params, read-only.
- A page that needs JavaScript to show, open or filter alerts.

## Approaches
**Layout.** A: the table first, with the overview in a side column. B: a queue of steps to work through. C: a panel per repository. The user picked A.

**Where the installed version comes from**
1. `dependency.version_requirement` in the REST alert (picked). GitHub [added it on 2026-10-20](https://github.blog/changelog/2026-10-20-dependabot-alerts-rest-api-now-includes-dependency-versions). It is in the response the app already downloads: no extra request, no new permission.
2. `vulnerableRequirements` in GraphQL: the same data, but GraphQL is best effort ([ADR 0010](../../adr/0010-read-only-graphql.md)), so versions would vanish with every GraphQL failure.
3. The SBOMs: they hold every version in a repo, but are slow and optional, and do not say which version an alert is about. The search keeps using them.

**Where it is shown.** In its own column, with the fixed version below it (picked). Beside the package name it would compete with the logo and up to two tags. Two separate columns would take the width the commands need.

## Part 1: the installed version
`Alert` gets a new field, read in `parse_alert`, cleaned like other GitHub text and cut at 100 characters.

| GitHub sends | The page shows |
|---|---|
| `4.0.3`, `= 0.7.3`, `==2.32.3` | **4.0.3**, **0.7.3**, **2.32.3** |
| `>= 0.4.5,< 0.5.0`, `~1.8.1` | Allows **>= 0.4.5, < 0.5.0**, Allows **~1.8.1** |
| `null`, an empty text, no field | Unknown |

- It is a version when, after an optional `=` or `==`, one version remains: a digit (`v` before it is fine), then only letters, digits and `. + - _ !`. Anything else is a range, which GitHub sends for a manifest without a lock file. A range is shown as sent, with a space after each comma.
- Below it stands "Fixed in 4.0.4", or nothing when there is no fix.
- The Packages view lists each distinct installed version, plus "Unknown" if an alert has none.
- GitHub sends one version per alert, even when a lock file holds several vulnerable ones. The wiki says so.
- The MCP tool `list_alerts` returns `installed_version`: the version or the range, null when unknown. Its description explains the difference.
- `store._FORMAT` goes up, so an older saved snapshot is not shown as a page full of "Unknown". The SBOM file uses the same key, so the SBOMs load again once after the update.

**Not known yet:** how often GitHub sends a range or nothing for the user's own alerts. The first commit shows it, before the page is built. If many are missing, filling them in from the SBOMs is a separate decision.

## Part 2: the page

```text
dependaboard                                                        Updated 14:32  [Refresh]
16 open alerts  [1 critical|   8 high   |4 medium|3 low]  4 new, 5 closed since 21 Dec  [Mark as seen]

All 16  Ready to merge 1  Update by hand 11  PR needs work 2  No fix yet 2      | 23 of 38 repos
[Search] [Repository] [Ecosystem] [ ] Runtime only [ ] Direct only  [Alerts|Packages] are not watched
                                                                                |
5 runtime alerts                                                                | Open alerts
Severity  Package             Repository   Installed       Next step   Odds Age | (trend)
Critical  form-data           orchard-api  4.0.3           Update by hand       |
CVSS 9.4  form-data uses ...               Fixed in 4.0.4  [npm update "form-data"]
                                                                                | By repository
11 development-only alerts                                                      | (bars)
```

### Heading row
- The `<h1>` is the total, "16 open alerts". The severity bar beside it is a row of filter links, as wide as their share; a click on the selected one clears it. Severities without alerts stay, small and without color, but "unknown" appears only when an alert has it.
- "4 new, 5 closed since 21 Dec", "Show new" and "Mark as seen" work as today ([ADR 0019](../../adr/0019-seen-alerts.md)). "Closed" replaces "gone".

### Next-step tabs and filters
- Tabs: All, Ready to merge, Update by hand, PR needs work, PR waiting, No fix yet, Unknown. As today, a tab shows only if an open alert is in that state or the tab is selected.
- The `action` param takes the tab's value. "Update by hand" is a new value that covers `fix_failed` and `no_pr`; those two in old bookmarks open it. MCP keeps its seven values.
- The filter row holds search, repository, ecosystem (with counts), "Runtime only" (`dev=0`), "Direct only" (`transitive=0`), the result count ("2 of 16 alerts"), "Clear filters" and the Alerts / Packages switch. Alerts with an unknown scope or relationship are never hidden, as today.
- The numbers on the severity bar, the tabs, the ecosystem list and the repository card count what the other filters leave over.

### Table
Runtime alerts first, then development-only ones, each in a box with its own heading.

| Column | Content |
|---|---|
| Severity | Badge, CVSS score below |
| Package | Ecosystem logo (its name if there is no logo), package name, "New" and "Transitive" tags, summary on one line. The package name opens the row |
| Repository | Link to the repository, in text color |
| Installed | See part 1 |
| Next step | See below |
| Exploit odds | EPSS with one decimal; "<0.1%" below that; 5% or more stands out |
| Age | "12 d" |

Missing scores show a dash and sort last, as today.

| Next action | Text | Below it |
|---|---|---|
| `merge`, `fix_pr`, `wait_pr` | The label from `checks_view`, such as "Merge conflicts" | Link to the pull request |
| `fix_failed`, `no_pr` | Update by hand | The command to copy, or the version when there is no command |
| `no_fix` | No fix yet | Nothing |
| `unknown` | Unknown | The reason (no access to pull requests, or fix status unavailable), then the command or version as above |

- An opened row adds the full summary, manifest path, CVE (or GHSA) ID and "View alert on GitHub". In Next step it adds why there is no pull request, with GitHub's title of a failed fix, the fix note as text instead of a tooltip, and the version to copy where a file offers both.
- After copying, the text stays and the icon turns into a check mark for two seconds, so nothing moves. Screen readers hear "Copied".
- Opened rows close when a filter changes, as the package lists do today.

### Packages view
- The same table with one row per package. A package with one alert is simply that alert's row.
- Otherwise the row shows the worst severity, "3 alerts", the repository or "2 repos", all installed and fixed versions, counts such as "3 to update by hand", the highest odds and the oldest age. It opens to its alerts, as normal rows.
- It shows a command only if all its alerts are in one repository and share that command.
- A package takes the place of its first alert in the chosen order, so the sort links work in both views.

### Search results
"Installed in 3 repos" below the alerts replaces "Packages in SBOMs". Content, limits, jump link and the notes about loading, outdated or missing SBOMs stay ([ADR 0020](../../adr/0020-sbom-search.md)).

### Side column
1. **"23 of 38 repos are not watched."** Folded lists of repos with alerts off (each with its settings link) and repos without `dependabot.yml`, then repos that could not be read, with message and settings link. Count and list leave out archived repos, as `alerts_off_warning` does. Only the parts that apply are shown; with nothing to report it reads "All 38 repos are watched".
2. **"Open alerts."** The trend chart with its range select, in two layers: critical and high, and all. A sentence gives the peak and today's number. The notes about ignored filters and incomplete history stay.
3. **"By repository."** One filter link per repository with alerts, with a bar split by severity; a click on the selected one clears it. The first 15, the rest folded. Below it, a folded list of watched repos without alerts.

### Widths
- From 1312 px the side column (280 px) is right of the table; below that its cards move under the table.
- Below 988 px, Repository, Installed and Exploit odds fold into the other cells: "4.0.3 in orchard-api, fixed in 4.0.4" under the name and "Odds 1.9%" under the CVSS score. Sorting by a folded column needs a wider window.
- Below 640 px the table scrolls sideways inside its box. The page itself never does.

## Where everything goes

| Today | New place |
|---|---|
| Tiles, coverage strip | Heading row, side column |
| Alerts-off and no-`dependabot.yml` lists, repositories with problems | First card |
| Coverage details | "By repository" card |
| Charts by severity, repository, ecosystem, age | Severity bar, "By repository" card, counts in the ecosystem list, Age column |
| Trend chart, range, notes | "Open alerts" card |
| New chip, Mark as seen | Heading row |
| Severity, action and view chips | Severity bar, tabs, switch |
| Search, selects, checkboxes, `<noscript>` Apply | Filter row |
| CVSS, Ecosystem, Summary, Patched in, Fix, Alert columns | Severity, Package, Package, Installed, Next step, opened row |
| Copy fix, Copy version, their tooltips | Next step, opened row |
| Refresh, progress, Cancel | Header |
| Refresh-failed notice, rate-limit banner | Above the heading row |
| "Fix status unavailable" notice, empty states | Above the table, in its place |

## Calls made for you
These change how the page works today, and were not asked for. Any of them can be struck.
1. "Fix failed" and "No PR" become one tab, because the work is the same.
2. Numbers follow the other filters. Today they always count all open alerts, so a click can show fewer alerts than its number promised.
3. The four small charts go. Chart.js stays for the trend.
4. Packages follow the sort order instead of "worst, then most alerts".
5. CVSS and Ecosystem lose their sort links along with their columns. Old URLs still sort, and Severity still sorts by CVSS within a level.
6. Times are local instead of UTC, because server and browser are the same computer. A time that is not from today includes the date. The trend still counts UTC days.
7. MCP returns the installed version too.
8. Exploit odds stand out from 5%. The limit is a guess, to be changed if it marks too many alerts or too few.

## Constraints
- `#charts`, now only the trend card, must stay a direct child of `#live`: `filters.js` relies on it to keep the chart when it has not changed. A grid on `#live` allows that.
- `filters.js` swaps only `a.chip` and `a.sort` links in place. Every filter link needs that, including the bar, tabs, switch, repository bars and "Clear filters".
- WCAG AA in both themes: text contrast 4.5:1, targets of at least 24 px, a skip link to the table, one `<h1>` on every page (the brand has it today, also on the error and loading pages). `--pr-open` has no light value today (2.54:1 on white); `#1a7f37` gives 5.08:1. Add it and the new text-on-severity color to the tested tokens.
- `view.py` stays pure. Tests get a fixed time zone, as they get a fixed clock.

Tried in Chromium under the app's own security headers, so no inline style or script is needed:
- Rows open with `<details>`. Text in other cells and a package's alert rows follow with CSS `:has()`.
- The severity bar gets its widths from 20 classes, the repository bars from SVG attributes.
- Columns fold with container queries. Table headings stay in view while scrolling.

## Left to the builder
Names, markup, CSS, exact column widths, and how the tests are split. Tests that pin today's look are replaced, not kept beside new ones.

## Delivery
1. Installed version in the data, the saved snapshot and MCP. Compare it with a few real lock files before going on.
2. View logic: tabs, counts, package order, bar widths.
3. Template, CSS and `charts.js`. Remove what is no longer used.

Each step is test-first and updates README, wiki and glossary where they describe it. ADR 0025 records the layout and the version source. It replaces the layout part of [ADR 0006](../../adr/0006-ui-dark-console-overview.md) and amends [0007](../../adr/0007-dependabot-coverage-panel.md) and [0018](../../adr/0018-next-action-and-package-groups.md).

For `docs/TODO.md`: the `requirements.txt` command does nothing for some ranges. `pur` 7.4.0 moves `==2.32.3` and `>=2.31`, but leaves `~=2.31.0`, `<=2.31` and `>=2.31,<2.32.4` alone, while [ADR 0023](../../adr/0023-fix-commands-for-every-ecosystem.md) says it leaves all ranges alone. With the installed version known, the button can be hidden there.

Done when the goals hold in a real browser at 640, 720, 1280 and 1440 px, in both themes and without JavaScript, and axe finds no WCAG A or AA problem.
