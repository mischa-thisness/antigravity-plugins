#!/usr/bin/env node
// Test harness for life_hub_ui.html (used by test_hub_ui.py).
// Runs the app's real script against a stub DOM, renders the dashboard state and cleaner scan
// given on stdin, and prints what the app wrote into each element plus the JSON-RPC messages it
// posted to the host. No browser, no network.
"use strict";
const fs = require("fs");
const vm = require("vm");

const htmlPath = process.argv[2];
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const html = fs.readFileSync(htmlPath, "utf8");
const script = html.slice(html.indexOf("<script>") + "<script>".length, html.lastIndexOf("</script>"));

// A value that tolerates any property read or call, for DOM APIs the test does not care about.
function blackhole() {
  const fn = function () {};
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.toPrimitive) return () => "";
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "length") return 0;
      return blackhole();
    },
    apply() { return blackhole(); },
    set() { return true; },
  });
}

const elements = new Map();
function makeElement(id) {
  const store = { id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false, dataset: {}, style: {} };
  store.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  store.querySelectorAll = () => [];
  store.querySelector = () => null;
  store.focus = () => {};
  return new Proxy(store, {
    get(t, prop) { return prop in t ? t[prop] : blackhole(); },
    set(t, prop, val) { t[prop] = val; return true; },
  });
}

const posted = [];
const listeners = {};
const documentStub = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeElement(id));
    return elements.get(id);
  },
  querySelectorAll: () => [],
  querySelector: () => null,
  addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  documentElement: makeElement("__root__"),
  body: { scrollHeight: 100 },
  createElement: () => makeElement("__created__"),
};
const windowStub = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener() {},
  open() {},
};
const context = vm.createContext({
  document: documentStub,
  window: windowStub,
  navigator: {},
  console,
  setTimeout: () => 0,
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
});

vm.runInContext(
  script +
    "\n;globalThis.__t = { hydrate, dispatchAct, act, actOn, esc, ACTIONS," +
    " setScan(d) { cleanerScanData = d; renderCleanerScanResults(); } };",
  context,
  { filename: "life_hub_ui.js" }
);
const t = context.__t;

t.hydrate(input.state);
if (input.scan) t.setScan(input.scan);

// Simulate delegated events on fake elements carrying the given data attributes.
const dispatched = [];
for (const d of input.dispatch || []) {
  const el = { dataset: d.dataset, checked: !!d.checked, tagName: d.tagName || "BUTTON" };
  el.closest = () => el;
  const before = posted.length;
  let error = "";
  try {
    t.dispatchAct(d.ev || "click", { target: el, key: "Enter", stopPropagation() {} });
  } catch (e) {
    error = String(e && e.message || e);
  }
  dispatched.push({ posted: posted.slice(before), error });
}

const rendered = {};
for (const [id, el] of elements) {
  if (typeof el.innerHTML === "string" && el.innerHTML) rendered[id] = el.innerHTML;
}

process.stdout.write(JSON.stringify({
  rendered,
  dispatched,
  listenerTypes: Object.keys(listeners).sort(),
  actionNames: Object.keys(t.ACTIONS).sort(),
  attrSample: t.act("whitelistPreviewItem", "gmail", input.hostile || "", "k"),
}));
