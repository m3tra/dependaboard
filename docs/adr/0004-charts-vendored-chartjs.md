# 0004. Charts via vendored Chart.js

## Status
Accepted

## Context
The user asked for richer, interactive charts after the first design, which had server-drawn SVG. A JS library conflicts with the "no heavy frontend" goal and with a strict CSP unless handled carefully.

## Decision
- Vendor Chart.js 4.x at `static/vendor/chart.umd.min.js`, served same-origin. No CDN, no build step.
- Pin it: `CHARTJS_VERSION` holds version and sha512 SRI; `tests/test_charts.py` pins the SHA-256.
- CSP stays `script-src 'self'`. No inline script, `unsafe-eval` or `innerHTML`.
- `view.chart_data` computes aggregates server-side. The template embeds them as `<script type="application/json" id="chart-data">`, a data block that never executes. First-party `static/charts.js` parses it and draws on canvas.
- Updates are manual (README lists the steps) because Dependabot cannot update a vendored file.

## Consequences
- Interactive charts, with labels drawn on canvas so repo names cannot inject markup.
- Maintenance burden: someone must update the file and both pins.
- Without JS, the table and severity counts still work.
- Rejected: server-drawn SVG (simpler, but less interactive).
