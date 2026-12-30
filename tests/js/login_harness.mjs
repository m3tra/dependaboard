// Drives static/login.js against a fake DOM.
// Usage: node login_harness.mjs '<JSON list of answers>'; the last one repeats.
// An answer is a state, "offline" (no connection) or "500".
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../../src/dependaboard/static/login.js"), "utf8");
const answers = JSON.parse(process.argv[2]);
const log = { fetches: [], waits: [], reloads: 0, text: "Waiting for GitHub…" };
const status = {
  set textContent(value) { log.text = value; },
  get textContent() { return log.text; },
};
const timers = [];
const window = {
  fetch: (url) => {
    const answer = answers[Math.min(log.fetches.length, answers.length - 1)];
    log.fetches.push(url);
    if (answer === "offline") { return Promise.reject(new Error("offline")); }
    const ok = answer !== "500";
    return Promise.resolve({ ok, status: ok ? 200 : 500, json: () => Promise.resolve({ state: answer }) });
  },
  setTimeout: (fn, ms) => { log.waits.push(ms); timers.push(fn); },
  location: { reload: () => { log.reloads += 1; } },
};
const settle = () => new Promise((resolve) => setImmediate(resolve));

vm.runInNewContext(source, {
  window,
  document: { getElementById: (id) => (id === "login-status" ? status : null) },
});
for (let turn = 0; turn < 12 && timers.length > 0; turn += 1) {
  timers.shift()();
  await settle();
}
console.log(JSON.stringify(log));
