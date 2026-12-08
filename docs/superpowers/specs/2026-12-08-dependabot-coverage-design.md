# dependaboard: Dependabot coverage panel (design)

## Intent
The user wants to see how many repos have Dependabot alerts enabled vs disabled, and which. Two uses: an at-a-glance coverage number, and working through the "off" list to enable alerts (user: "i want both"). Display-only: the snapshot already holds the data.

## Decisions (made with the user)
- One "Dependabot coverage" panel plus an "Alerts on X / N" tile.
- Three states, kept separate: **On** (status ok), **Off** (alerts_disabled), **Unknown** (forbidden, error, rate_limited). Unknown is never counted as off.
- Each Off repo links to `https://github.com/<owner>/<repo>/settings/security_analysis`.
- Panel replaces the old "Alerts off" `<details>`. The problems panel stays; its repos also link out.

## Approaches considered
| Option | Trade-off | Picked |
|---|---|---|
| Coverage panel + tile on the index page | One scroll, no new routes | Yes |
| Separate `/coverage` page | More routes; splits the picture for a weekly glance | No |
| Tile only | No "which" answer | No |

## Goals
- Counts on/off/unknown, with a segmented bar, and the repo lists behind collapsed `<details>` (Unknown always visible when non-empty).
- Off repos: alphabetical, each with an Enable link. On repos: open alerts descending, then alphabetical.

## Non-goals
- No new GitHub calls or token permissions. No writes. No client-side JS.

## Anti-goals
- Weakening the CSP (no inline styles/scripts), counting unknown as off, rendering an unvalidated URL.

## Design
- `models.py`: `safe_repo_settings_url(full_name) -> str | None`. Validates owner/name against the existing name pattern; returns None otherwise (like `safe_github_url`).
- `view.py`: pure `coverage(results) -> Coverage` (frozen dataclass: on, off, unknown tuples of RepoResult, sorted as above; counts derived). Plus a bar-class helper mapping a share to a fixed 5% step class.
- `app.py`: pass `coverage` and `settings_url` into the template context.
- `index.html`/`style.css`: panel, tile, bar segments via fixed width classes (`w-0`..`w-100` in 5 steps). Every class has a CSS rule; AA contrast tested for new colour pairs.
- Docs: ADR 0007, architecture/glossary updates, TODO tidy.

## Constraints
Same as the UI redesign: CSP unchanged, ruff + ty clean, branch coverage >= 80%, robust tests, autoescape, no `|safe`.

## Tests
- Counts sum to total; unknown not in off; empty snapshot works.
- Sort orders as specified.
- Settings URL: valid name gives link; hostile or malformed name gives None and no link rendered; output escaped.
- Panel/tiles render; Unknown shown only when non-empty; no `style=` in HTML; CSP header unchanged.
- Bar classes: rounding to 5%, sums sensible, zero total safe.

## Left to the builder
Exact markup, colours (within AA), segment rounding so bar fills 100%.
