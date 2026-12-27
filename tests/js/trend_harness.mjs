// Drives static/charts.js trend chart against a fake DOM + Chart. Usage: node trend_harness.mjs <scenario>
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../../src/dependaboard/static/charts.js"), "utf8");
const scenario = process.argv[2];

const labels = Array.from({ length: 365 }, (_, i) => "d" + i);
const column = () => Array.from({ length: 365 }, (_, i) => i);
// Jinja's tojson sorts keys alphabetically, so the page never delivers severity order.
const series = { critical: column(), high: column(), low: column(), medium: column(), unknown: column() };
const chartData = { severity: { labels: [], counts: [] }, repos: { labels: [], series: {} },
  ecosystems: { labels: [], counts: [] }, age: { labels: [], counts: [] } };
if (scenario === "malformedEmpty") {
  chartData.trend = {};
} else if (scenario === "malformedSeries") {
  chartData.trend = { labels, series: null };
} else if (scenario === "malformedColumn") {
  chartData.trend = { labels, series: { critical: "nope", high: column() } };
} else if (scenario !== "missing") {
  chartData.trend = { labels, series };
}

if (scenario === "repoOrder") {
  chartData.repos = { labels: ["me/a"], series: { critical: [1], high: [2], low: [3], medium: [4], unknown: [5] } };
}
const repoCanvas = { id: "chart-repos" };
const canvas = { id: "chart-trend" };
const select = { value: scenario === "invalid" ? "abc" : "90",
  listeners: {}, addEventListener(name, fn) { this.listeners[name] = fn; } };
const nodes = {
  "chart-data": { textContent: JSON.stringify(chartData) },
  "chart-trend": canvas,
};
if (scenario === "repoOrder") {
  nodes["chart-repos"] = repoCanvas;
}
if (scenario !== "noselect") {
  nodes["trend-range"] = select;
}

const created = [];
const listeners = {};
const registry = {};
let destroyed = 0;
let updates = 0;
class Chart {
  constructor(target, config) {
    this.target = target;
    this.config = config;
    this.data = config.data;
    created.push(this);
    if (target.id) { registry[target.id] = this; }
  }
  destroy() { destroyed += 1; delete registry[this.target.id]; }
  static getChart(id) { return registry[id]; }
  update() { updates += 1; }
}
Chart.defaults = { plugins: { legend: { labels: {} } } };

const context = {
  window: { Chart },
  document: {
    documentElement: {},
    addEventListener: (name, fn) => { listeners[name] = fn; },
    getElementById: (id) => nodes[id] ?? null,
  },
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  console,
};
vm.runInNewContext(source, context);

const trend = created.find((c) => c.target === canvas);
const out = { drawn: trend !== undefined, updates };
const repo = created.find((c) => c.target === repoCanvas);
out.repo = repo && repo.data.datasets.map((d) => [d.label, d.data[0]]);
if (trend) {
  const describe = () => ({
    labels: trend.data.labels.length,
    first: trend.data.labels[0],
    last: trend.data.labels[trend.data.labels.length - 1],
    dataLengths: trend.data.datasets.map((d) => d.data.length),
    lastCritical: trend.data.datasets[0].data.slice(-1)[0],
  });
  if (scenario === "change30") {
    select.value = "30";
    select.listeners.change();
  }
  if (scenario === "changeBad") {
    select.value = "7";
    select.listeners.change();
  }
  out.type = trend.config.type;
  out.order = trend.data.datasets.map((d) => d.label);
  out.dataLengths = trend.data.datasets.map((d) => d.data.length);
  out.fill = trend.data.datasets.every((d) => d.fill === true);
  out.stacked = trend.config.options.scales.y.stacked;
  out.state = describe();
  out.updates = updates;
}
if (scenario === "swap") {
  select.value = "30";
  select.listeners.change();
  listeners["dependaboard:before-swap"]();
  out.destroyed = destroyed;
  // The swapped-in DOM brings a fresh select showing the default range.
  select.value = "90";
  created.length = 0;
  listeners["dependaboard:swapped"]();
  const again = created.find((c) => c.target === canvas);
  out.redrawn = again !== undefined;
  out.rangeKept = select.value;
  out.redrawnLabels = again ? again.data.labels.length : 0;
}
process.stdout.write(JSON.stringify(out));
