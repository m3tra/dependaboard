// Drives static/copy.js against a fake DOM. Usage: node copy_harness.mjs <ok|denied|no-clipboard|other|version|twice>
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../../src/dependaboard/static/copy.js"), "utf8");
const scenario = process.argv[2];
const log = { copied: [], prompts: [], labels: [] };
const listeners = {};
const timers = [];
const label = {
  text: scenario === "version" ? "Copy version" : "Copy fix",
  get textContent() { return this.text; },
  set textContent(value) { this.text = value; log.labels.push(value); },
};
const button = {
  dataset: { copy: 'npm update "lodash"' },
  querySelector: () => label,
};
const clipboard = {
  writeText: (text) => {
    if (scenario === "denied") { return Promise.reject(new Error("no")); }
    log.copied.push(text);
    return Promise.resolve();
  },
};
const window = {
  navigator: scenario === "no-clipboard" ? {} : { clipboard },
  prompt: (_message, text) => log.prompts.push(text),
  setTimeout: (fn) => timers.push(fn),
};
vm.runInNewContext(source, {
  window, document: { addEventListener: (name, fn) => { listeners[name] = fn; } },
});
listeners.click({ target: { closest: () => (scenario === "other" ? null : button) } });
await new Promise((resolve) => setImmediate(resolve));
if (scenario === "twice") {
  listeners.click({ target: { closest: () => button } });
  await new Promise((resolve) => setImmediate(resolve));
}
timers.forEach((fn) => fn());
console.log(JSON.stringify(log));
