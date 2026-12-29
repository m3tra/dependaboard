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
const chartData = { labels, serious: column(), all: column() };
if (scenario === "malformedEmpty") {
  delete chartData.labels;
} else if (scenario === "malformedColumn") {
  chartData.serious = "nope";
}
const canvas = { id: "chart-trend" };
const select = { value: scenario === "invalid" ? "abc" : "90",
  listeners: {}, addEventListener(name, fn) { this.listeners[name] = fn; } };
const notes = ["30", "90", "180", "365"].map((days) => ({ dataset: { days }, hidden: days !== "90" }));
const nodes = { "chart-trend": canvas };
if (scenario !== "missing") {
  nodes["chart-data"] = { textContent: JSON.stringify(chartData) };
}
if (scenario !== "noselect") {
  nodes["trend-range"] = select;
}
const tokens = scenario === "tokens" ? { "--accent": "#112233", "--sev-high": "#445566" } : {};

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
    querySelectorAll: (selector) => (selector === ".trend-note" ? notes : []),
  },
  getComputedStyle: () => ({ getPropertyValue: (name) => tokens[name] ?? "" }),
  console,
};
vm.runInNewContext(source, context);

const trend = created.find((c) => c.target === canvas);
const out = { drawn: trend !== undefined, updates };
const shownNotes = () => notes.filter((n) => !n.hidden).map((n) => n.dataset.days);
if (trend) {
  const describe = () => ({
    labels: trend.data.labels.length,
    first: trend.data.labels[0],
    last: trend.data.labels[trend.data.labels.length - 1],
    dataLengths: trend.data.datasets.map((d) => d.data.length),
    lastValue: trend.data.datasets[0].data.slice(-1)[0],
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
  out.fill = trend.data.datasets.map((d) => d.fill);
  out.colors = trend.data.datasets.map((d) => [d.backgroundColor, d.borderColor]);
  out.notes = shownNotes();
  out.stacked = Boolean(trend.config.options.scales.y.stacked);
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
  notes.forEach((n) => { n.hidden = n.dataset.days !== "90"; });
  created.length = 0;
  listeners["dependaboard:swapped"]();
  const again = created.find((c) => c.target === canvas);
  out.redrawn = again !== undefined;
  out.rangeKept = select.value;
  out.redrawnLabels = again.data.labels;
  out.redrawnData = again.data.datasets.map((d) => d.data);
  out.notes = shownNotes();
}
process.stdout.write(JSON.stringify(out));
