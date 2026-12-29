// Drives static/copy.js against a fake DOM.
// Usage: node copy_harness.mjs <ok|denied|no-clipboard|other|twice|two-buttons>
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../../src/dependaboard/static/copy.js"), "utf8");
const scenario = process.argv[2];
const log = { copied: [], prompts: [], states: [] };
const listeners = {};
const status = { textContent: "" };

function makeButton(text) {
  const classes = new Set();
  return {
    dataset: { copy: text },
    classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name) },
    marked: () => classes.has("copied"),
  };
}
const first = makeButton('npm update "lodash"');
const second = makeButton("lodash@4.17.21");
const clipboard = {
  writeText: (text) => {
    if (scenario === "denied") { return Promise.reject(new Error("no")); }
    log.copied.push(text);
    return Promise.resolve();
  },
};

// A clock that only moves when told to.
let now = 0;
let nextId = 1;
const timers = new Map();
const window = {
  navigator: scenario === "no-clipboard" ? {} : { clipboard },
  prompt: (_message, text) => log.prompts.push(text),
  setTimeout: (fn, ms) => { timers.set(nextId, { fn, at: now + ms }); return nextId++; },
  clearTimeout: (id) => timers.delete(id),
};
function wait(ms) {
  now += ms;
  for (const [id, timer] of [...timers]) {
    if (timer.at <= now) { timers.delete(id); timer.fn(); }
  }
}
const record = () => log.states.push([first.marked(), second.marked(), status.textContent]);
const settle = () => new Promise((resolve) => setImmediate(resolve));
async function click(button) {
  listeners.click({ target: { closest: (selector) => (selector === "button.copy" ? button : null) } });
  await settle();
  record();
}

vm.runInNewContext(source, {
  window,
  document: {
    addEventListener: (name, fn) => { listeners[name] = fn; },
    getElementById: (id) => (id === "announce" ? status : null),
  },
});
await click(scenario === "other" ? null : first);
if (scenario === "twice" || scenario === "two-buttons") {
  wait(1500);
  await click(scenario === "twice" ? first : second);
  wait(1500); // past the first click's two seconds
  record();
}
wait(2000);
record();
console.log(JSON.stringify(log));
