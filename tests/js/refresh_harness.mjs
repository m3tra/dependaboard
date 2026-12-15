// Drives static/refresh.js against a fake DOM. Usage: node refresh_harness.mjs <scenario>
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../../src/dependaboard/static/refresh.js"), "utf8");
const scenario = process.argv[2];

const timers = [];
const log = { reloads: 0, fetches: [] };
const button = { disabled: false };
const el = (extra) => Object.assign({ textContent: "", hidden: true, max: 1, value: 0 }, extra);
const nodes = {
  "refresh-form": {
    listeners: {},
    addEventListener(name, fn) { this.listeners[name] = fn; },
    querySelector() { return button; },
  },
  "refresh-status": el({}),
  "refresh-progress": el({}),
  "refresh-text": el({}),
  "refresh-cancel": el({
    disabled: false,
    listeners: {},
    addEventListener(name, fn) { this.listeners[name] = fn; },
  }),
};
let cancelled = false;
const resume = scenario.startsWith("resume");
if (resume) {
  // The loading page has no refresh form; the status region asks to be resumed.
  // An expired dashboard page keeps its form and asks to be resumed too.
  if (scenario !== "resume-with-form") {
    delete nodes["refresh-form"];
  }
  nodes["refresh-status"].dataset = { resume: "true" };
  nodes["refresh-status"].hidden = false;
  nodes["refresh-cancel"].hidden = false;
}

const statuses = {
  done: [{ state: "running", done: 1, total: 4 }, { state: "done", done: 4, total: 4 }],
  error: [{ state: "error", done: 0, total: 0, message: "boom" }],
  zero: [{ state: "running", done: 0, total: 0 }, { state: "done", done: 0, total: 0 }],
  idle: [{ state: "idle", done: 0, total: 0 }],
  progress: [{ state: "running", done: 3, total: 10 }, { state: "done", done: 10, total: 10 }],
  cancel: [{ state: "running", done: 1, total: 4 }],
  "cancel-fails": [{ state: "running", done: 1, total: 4 }],
  "resume-done": [{ state: "running", done: 1, total: 4 }, { state: "done", done: 4, total: 4 }],
  "resume-error": [{ state: "running", done: 1, total: 4 }, { state: "error", message: "boom" }],
  "resume-cancelled": [{ state: "cancelled", done: 1, total: 4 }],
  "resume-idle": [{ state: "idle", done: 0, total: 0 }],
  "resume-with-form": [{ state: "running", done: 3, total: 10 }],
  "resume-running": [{ state: "running", done: 3, total: 10 }],
  "cancel-race": [{ state: "running", done: 1, total: 4 }, { state: "done", done: 4, total: 4 }],
}[scenario] ?? [];
let statusIndex = 0;

function fakeFetch(url) {
  log.fetches.push(url);
  if (url === "/refresh/start") {
    if (scenario === "limited") {
      return Promise.resolve({ ok: false, status: 429, json: async () => ({ retry_after: 42 }) });
    }
    const status = scenario === "start-fails" ? 403 : 202;
    return Promise.resolve({ ok: status === 202, status, json: async () => ({}) });
  }
  if (url === "/refresh/cancel") {
    const status = scenario === "cancel-fails" ? 403 : 200;
    cancelled = status === 200 && scenario !== "cancel-race";
    return Promise.resolve({ ok: status === 200, status, json: async () => ({}) });
  }
  if (scenario === "poll-fails" || scenario === "resume-poll-fails") {
    return Promise.reject(new Error("network"));
  }
  const next = cancelled
    ? { state: "cancelled", done: 1, total: 4 }
    : statuses[Math.min(statusIndex, statuses.length - 1)];
  statusIndex += 1;
  return Promise.resolve({ ok: true, status: 200, json: async () => next });
}

const window = {
  fetch: scenario === "no-fetch" ? undefined : fakeFetch,
  setTimeout: (fn) => { timers.push(fn); return timers.length; },
  location: { reload: () => { log.reloads += 1; } },
};
const context = {
  window,
  document: { getElementById: (id) => nodes[id] ?? null },
  Number, Math, Error, Promise,
};
vm.createContext(context);
vm.runInContext(source, context);

const form = nodes["refresh-form"];
const settle = () => new Promise((resolve) => setImmediate(resolve));

if (resume) {
  for (let i = 0; i < 40; i += 1) {
    await settle();
    for (const tick of timers.splice(0)) { tick(); await settle(); }
  }
} else if (form.listeners.submit) {
  let prevented = false;
  form.listeners.submit({ preventDefault: () => { prevented = true; } });
  const cancelBtn = nodes["refresh-cancel"];
  log.cancelShownOnStart = cancelBtn.hidden === false;
  for (let i = 0; i < 40; i += 1) {
    await settle();
    if (scenario.startsWith("cancel") && i === 3) {
      cancelBtn.listeners.click();
    }
    for (const tick of timers.splice(0)) { tick(); await settle(); }
  }
  log.prevented = prevented;
}
log.listener = Boolean(form && form.listeners.submit);
log.cancelHidden = nodes["refresh-cancel"].hidden;
log.cancelDisabled = nodes["refresh-cancel"].disabled;
log.text = nodes["refresh-text"].textContent;
log.buttonDisabled = button.disabled;
log.regionHidden = nodes["refresh-status"].hidden;
log.max = nodes["refresh-progress"].max;
log.value = nodes["refresh-progress"].value;
console.log(JSON.stringify(log));
