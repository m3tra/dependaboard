// Drives static/filters.js against a fake DOM. Usage: node filters_harness.mjs <scenario>
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../../src/dependaboard/static/filters.js"), "utf8");
const scenario = process.argv[2];

const log = { fetches: [], events: [], assigned: [], replaced: [], pushed: [], swaps: 0, aborted: 0, prevented: 0 };
const listeners = {};
const attrs = {};
// Chart scenarios: "charts-same", "charts-data" (new numbers), "charts-note" (new note).
const withCharts = scenario.startsWith("charts-");
const part = (name, textContent) => ({
  name, textContent, remove() { live.childNodes = live.childNodes.filter((n) => n !== this); },
});
const oldCharts = part("old-charts", "By severity");
const oldData = part("old-data", "{1}");
const newCharts = part("new-charts", scenario === "charts-note" ? "By severity, note" : "By severity");
const newData = part("new-data", scenario === "charts-data" ? "{2}" : "{1}");
const live = {
  childNodes: [oldCharts, oldData, part("old-table", "")],
  insertBefore: (node, before) => {
    window.scrollY = 999; // scroll anchoring follows whatever stays in the page
    const at = before === null ? live.childNodes.length : live.childNodes.indexOf(before);
    live.childNodes.splice(at, 0, node);
  },
  removeAttribute: (k) => { delete attrs[k]; },
  setAttribute: (k, v) => { attrs[k] = v; },
  replaceWith: (n) => { window.scrollY = 0; log.swaps += 1; log.swappedHtml = n.html; },
};
const focused = [];
const announce = { textContent: "" };
const focusable = (id) => ({
  id,
  focus(options) {
    focused.push(options ? [id, options] : [id]);
    // What is inside a closed <details> cannot take the focus.
    if (scenario !== "focus-folded" || id === "alerts") { doc.activeElement = this; }
  },
});
// Text typed while the request was running must survive the swap.
const typed = { id: "q", type: "search", value: "lodash new" };
const freshSearch = {
  id: "q", type: "search", value: "lodash", defaultValue: "lodash",
  focus(options) { focused.push(["q", options]); doc.activeElement = this; },
  setSelectionRange: (from, to) => { log.caret = [from, to]; },
};
const newNode = (html) => ({ html, childNodes: [part("new-top", ""), newCharts, newData, part("new-table", "")] });
const doc = {
  activeElement: scenario === "search-focus" || scenario === "back-search" ? typed : { id: scenario === "focus" || scenario === "focus-folded" ? "repo" : scenario === "focus-gone" ? "clear" : "" },
  getElementById: (id) => (id === "live" ? live : id === "repo" || id === "alerts" ? focusable(id)
    : id === "result-count" ? { textContent: log.swaps ? "2 of 16 alerts" : "16 alerts" } : id === "announce" ? announce
    : id === "q" ? (scenario === "search-pending" ? { value: "lodash & co", defaultValue: "" } : freshSearch)
    : id === "refresh-status" ? { hidden: scenario !== "refresh-followed" }
    : withCharts && id === "charts" ? oldCharts : withCharts && id === "chart-data" ? oldData : null),
  importNode: (n) => n,
  addEventListener: (name, fn) => { listeners[name] = fn; },
  dispatchEvent: (e) => { log.events.push(e.type); },
};

class Controller { constructor() { this.signal = {}; } abort() { log.aborted += 1; } }
const pending = [];
function fakeFetch(url, opts) {
  log.fetches.push(url);
  log.accept = opts.headers.Accept;
  const status = scenario === "http-error" ? 502 : 200;
  const type = scenario === "json" ? "application/json" : "text/html; charset=utf-8";
  const body = scenario === "no-live" ? "<html>loading</html>" : "<html>" + url + "</html>";
  const response = {
    ok: status === 200, status,
    headers: { get: () => type },
    text: async () => body,
  };
  if (scenario === "race") {
    return new Promise((resolve) => pending.push(() => resolve(response)));
  }
  if (scenario === "network") { return Promise.reject(new Error("down")); }
  return Promise.resolve(response);
}

const window = {
  fetch: scenario === "no-fetch" ? undefined : fakeFetch,
  DOMParser: class {
    parseFromString(html) {
      const status = { dataset: scenario.startsWith("refresh-") ? { resume: "true" } : {} };
      return { getElementById: (id) => (id === "refresh-status" ? status : id === "live" && !html.includes("loading") ? newNode(html)
        : withCharts && id === "charts" ? newCharts : withCharts && id === "chart-data" ? newData : null) };
    }
  },
  AbortController: Controller,
  CustomEvent: class { constructor(type) { this.type = type; } },
  URLSearchParams: class {
    constructor(entries) { this.entries = [...entries]; }
    toString() { return this.entries.map(([k, v]) => k + "=" + v).join("&"); }
  },
  FormData: class { constructor(form) { return form.entries; } },
  history: {
    replaceState: (_s, _t, url) => { log.replaced.push(url); goTo(url); },
    pushState: (_s, _t, url) => { log.pushed.push(url); goTo(url); },
  },
  location: { assign: (u) => log.assigned.push(u) },
  addEventListener: (name, fn) => { listeners[name] = fn; },
  URL,
  scrollX: 5,
  scrollY: 700,
  scrollTo: (x, y) => { window.scrollX = x; window.scrollY = y; },
};
function goTo(url) {
  const { href, pathname, search } = new URL(url, "http://127.0.0.1:8000/");
  Object.assign(window.location, { href, pathname, search });
}
goTo("/");
// What the browser does for Back, Forward and #fragment links.
const travel = (url) => { goTo(url); listeners.popstate({}); };
const context = { window, document: doc, Error, Promise };
vm.createContext(context);
vm.runInContext(source, context);
const settle = () => new Promise((resolve) => setImmediate(resolve));

const form = {
  entries: [["repo", "me/app"], ["dev", "0"]],
  getAttribute: () => "/",
  matches: (sel) => sel === "form.filters",
  closest: (sel) => (sel === "form.filters" ? form : null),
};
const link = (href) => ({
  getAttribute: () => href,
  closest: (sel) => (sel === "#live a.swap" ? link(href) : null),
});
const click = (target, extra = {}) => ({
  button: 0, defaultPrevented: false, target,
  preventDefault: () => { log.prevented += 1; }, ...extra,
});

if (scenario === "no-fetch") {
  // Nothing should be wired.
} else if (scenario === "submit") {
  listeners.submit({ target: form, preventDefault: () => { log.prevented += 1; } });
} else if (scenario === "search-pending") {
  listeners.click(click(link("/?severity=high")));
} else if (scenario === "click" || scenario === "focus") {
  if (scenario === "click") listeners.click(click(link("/?severity=high")));
  else listeners.change({ target: form });
} else if (scenario === "modified-click") {
  listeners.click(click(link("/?severity=high"), { ctrlKey: true }));
  listeners.click(click(link("/?severity=high"), { button: 1 }));
  listeners.click(click({ closest: () => null }));
} else if (scenario === "search-cleared" || scenario === "search-entered") {
  const value = scenario === "search-cleared" ? "" : "lodash";
  listeners.search({ target: { value, closest: () => form } });
} else if (scenario === "same-url") {
  listeners.click(click(link("/?severity=high")));
  await settle();
  listeners.click(click(link("/?severity=high")));
} else if (scenario === "back") {
  listeners.click(click(link("/?severity=high")));
  await settle();
  travel("/");
} else if (scenario === "back-search") {
  travel("/?q=lodash");
} else if (scenario === "fragment") {
  travel("/#used-in");
} else if (scenario === "back-while-loading") {
  listeners.click(click(link("/?severity=high")));
  travel("/");
} else if (scenario === "race") {
  listeners.change({ target: form });
  form.entries = [["repo", "me/other"]];
  listeners.change({ target: form });
} else {
  listeners.change({ target: form });
}
await settle();
for (const resolve of pending) { resolve(); await settle(); }
await settle();

log.busy = attrs["aria-busy"];
log.focused = focused;
log.scroll = [window.scrollX, window.scrollY];
log.announced = announce.textContent;
log.searchValue = freshSearch.value;
log.parts = live.childNodes.map((n) => n.name);
log.listeners = Object.keys(listeners).sort();
console.log(JSON.stringify(log));
