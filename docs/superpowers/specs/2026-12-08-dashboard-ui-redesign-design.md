# dependaboard: UI redesign (design)

## Intent

The v1 dashboard works but looks plain. The user wants a more professional, modern look for the weekly check-in. Behaviour, data, and security posture stay as they are; this is a presentation change.

## Decisions (made with the user)

- **Visual style: B, "security console".**
  - Dark near-black background with outlined panels.
  - Monospace package names.
  - Strong severity accents.
- **Layout: 1, "overview stack".**
  - One scroll: header, then number tiles, then a strip of four compact charts, then filters, then the alert table, then repo status.
- **Interaction: page reload.**
  - Filters, chips and sort are plain links or GET forms. The server keeps filtering and sorting; there is no client-side filtering.

## Approaches considered

| Choice | Options | Picked | Why |
|---|---|---|---|
| Style | A clean SaaS (light), B security console (dark), C editorial (minimal) | B | User's pick from mockups |
| Layout | 1 overview stack, 2 sidebar + main, 3 table first | 1 | User's pick from mockups |
| Filtering | Page reload; instant in-browser JS | Reload | No duplicated filter logic in JS, works without JS, back button and bookmarks work, no new attack surface |

## Goals

- **Look:** professional and modern, consistent across the index, error and 500 pages.
- **Load:** the first screen answers "how bad is it": open total, critical, high, and repos affected out of total.
- **Noise:** the 26 "alerts off" repos stop dominating the page.
- **Filtering:** one click for severity, with no Apply step.

## Non-goals

- No client-side filtering or sorting.
- No new runtime dependencies, no web fonts, no build step.
- No manual theme toggle.
- No new data or API calls.

## Anti-goals

- Weakening the CSP, for example with inline styles, inline scripts, `unsafe-inline` or external hosts.
- Breaking the existing guarantees:
  - autoescaping
  - the `safe_github_url` gate
  - the allow-listed query params
- Losing accessibility relative to today: semantic table, labels, chart text fallbacks.

## Design

### Theme (`static/style.css`, rewritten)

- **Tokens.** CSS custom properties for every colour, set to GitHub-dark-like values: background `#0d1117`, panel `#161b22`, border `#30363d`, text `#e6edf3`, muted `#8b949e`.
- **Severity colours.** Critical red, high orange, medium yellow, low blue, unknown grey, used for badges, tiles and charts alike.
- **Light scheme.** `@media (prefers-color-scheme: light)` swaps the tokens. The default is dark.
- **Fonts.** System sans stack for text, system monospace (`ui-monospace, Consolas, ...`) for package names and versions.
- **Accessibility:**
  - every text/background pair meets WCAG AA contrast in both schemes
  - visible `:focus-visible` rings
  - `prefers-reduced-motion` respected
  - the layout stays usable at about 360px wide (tiles and charts wrap, and the table scrolls horizontally inside its panel)

### Page (`templates/index.html`, `base.html`, `error.html`)

1. **Header bar.**
   - Brand mark and "dependaboard".
   - "N repos · fetched HH:MM UTC".
   - Refresh button. It stays a POST form, so the CSRF check is unchanged.
2. **Number tiles.**
   - Open total, Critical, High, and Repos affected shown as "X / N".
   - The X count comes from a new pure view helper.
3. **Chart strip.** The same four Chart.js charts, made compact, each with the same text fallback as today.
4. **Filter bar.**
   - **Severity chips** (All, Critical, High, Medium, Low, Unknown) are links. They keep the other current params, and the active chip is marked with `aria-current="true"`.
   - **Repo, ecosystem, sort and direction** stay as a compact GET form with an Apply button, because without JS a select cannot submit itself.
5. **Alert table.**
   - Each sortable column header is a link that sorts by that column. Clicking the active column flips the direction.
   - Severity shows as a pill.
   - The package name is in monospace. A long summary is clipped with an ellipsis, and its full text goes in the `title` attribute (autoescaped).
   - The "View on GitHub" link keeps the existing `safe_github_url` gating.
6. **Repo status.**
   - **"Repositories with problems"** (forbidden, error, rate limited): a visible warning panel, because the user can act on it.
   - **"Alerts off (N)"**: a native `<details>` element, collapsed by default. It needs no JS.
7. **Empty state.** When nothing matches the filters: a calm panel with a "Clear filters" link.

### Charts (`static/charts.js`)

- **Colours.** Read the theme colours from CSS custom properties with `getComputedStyle`. CSP allows this, since it is script-src 'self'.
- **Theme match.** Grid, ticks and legends match the theme. Severity bars use the shared severity colours.
- **Size.** Compact height, so the strip stays one row on a laptop screen.

### Server side (small, pure, tested)

- **`view.py` helpers:**
  - **Filter links:** build the query string for a chip or a header link from the current allow-listed params. Only known keys and values are emitted, and the result is URL-encoded.
  - **Repos affected:** count the repos with at least one open alert.
- **`app.py`:** pass the new values into the template context. Routes, middleware and headers don't change.

## Constraints

- **CSP:** unchanged. No `style=` attributes, no inline `<script>` apart from the existing `application/json` data block, and no external origins.
- **Libraries:** Chart.js stays the vendored, hash-pinned 4.6.3.
- **Quality bar:** the same as v1:
  - ruff and ty clean
  - branch coverage of at least 80%, with robust tests
  - the SonarQube-style checklist in `docs/quality-checklist.md`
- **Documentation:** ADR 0006 records the visual and interaction choices, and `docs/wiki/architecture.md` is updated if the template context changes.

## Tests (behaviour, not pixels)

- **Chip links:**
  - keep the other params
  - drop unknown params
  - are URL-encoded
  - mark the active chip with `aria-current`
- **Header sort links** flip direction on the active column.
- **Repos affected** count is correct, including for repos in a non-ok status.
- **Page structure:**
  - "Alerts off" renders inside a collapsed `<details>`
  - the problems panel renders only when there are problems
  - the empty state shows the Clear filters link
- **XSS and security:**
  - a repo or ecosystem name containing `"><script>` stays escaped in chip hrefs and labels
  - the existing security tests still pass unchanged
- **No inline styles:** no `style=` attribute appears in rendered HTML. This guards the CSP.

## Left to the builder

- Exact spacing, radii and shadows, and the exact shade of each severity colour within AA contrast.
- The brand mark glyph.
- Whether the "Repos affected" tile also links to anything.
