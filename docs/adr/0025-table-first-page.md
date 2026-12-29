# 0025. Table-first page with installed versions

## Status
Accepted. Replaces the layout part of [0006](0006-ui-dark-console-overview.md). Amends [0007](0007-dependabot-coverage-panel.md) and [0018](0018-next-action-and-package-groups.md).

## Context
Tiles and charts came first and the alerts last: on a 1440 x 900 screen the first alert started at 937 px. In half a window the fix, age and EPSS columns were off screen. The page showed which version fixes an alert, but not which one is installed. Three directions were compared and "table first" was picked. See the [design](../superpowers/specs/2026-12-28-table-first-page-design.md).

## Decision
- The table comes first. What is not watched, the trend and the repositories stand in a side column, or below the table when there is no room beside it. On narrow windows columns fold into other cells instead of being cut off.
- The installed version is `dependency.version_requirement` of the REST alert, so it needs no extra request or permission. Rejected: the same data in GraphQL, which is best effort ([0010](0010-read-only-graphql.md)), and the SBOMs, which are optional and do not say which version an alert is about.
- One version, on its own or after `=` or `==`, is an installed version. Anything else is a range and reads "Allows ...". A missing one reads "Unknown". The page never guesses.
- The tabs join "fix failed" and "no pull request" into "Update by hand", because the work is the same. `next_action` and the MCP tools keep the seven actions.
- Numbers beside a filter count what the other filters leave over, so a click shows as many alerts as its number says. Before, they counted all open alerts.
- Packages use the same table and follow the chosen order. Before, the order was fixed: worst, then most alerts.
- Times are local, because the server and the browser run on the same computer. The trend still counts UTC days.
- One chart, the trend, in two layers: critical and high, and all. The severity bar, the repository bars, the ecosystem list and the Age column replace the four small charts.
- Exploit odds (EPSS) stand out from 5%.

## Consequences
- CVSS and ecosystem have no column, so no sort link. Old URLs that sort by them still work, and so do the old filter values.
- Opened rows and package rows rely on the CSS selector `:has()`. In a browser without it the alerts of a package stay hidden; the Alerts view still lists them.
- GitHub sends one version per alert, even when a lock file holds several vulnerable ones.
- 5% is a guess. Change `wording.LIKELY_PERCENT` if it marks too many alerts or too few.
