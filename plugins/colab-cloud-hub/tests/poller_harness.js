#!/usr/bin/env node
// Test harness for the "polite poller" in cloud_hub_ui.html (used by test_peer_polling.py).
// Extracts the real createPoller() source from the page and drives it with a fake clock and a
// fake document, then prints the observations as JSON. No browser, no network.
"use strict";
const fs = require("fs");
const vm = require("vm");

const html = fs.readFileSync(process.argv[2], "utf8");
const start = html.indexOf("function createPoller(");
const end = html.indexOf("async function fetchSnapshot(");
if (start < 0 || end < start) {
  console.error("createPoller not found");
  process.exit(2);
}
const source = html.slice(start, end);

function makeWorld() {
  let now = 0;
  let seq = 0;
  const timers = new Map();
  const listeners = [];
  const documentStub = {
    hidden: false,
    addEventListener(type, fn) { if (type === "visibilitychange") listeners.push(fn); },
  };
  const sandbox = {
    document: documentStub,
    setTimeout(fn, ms) { seq += 1; timers.set(seq, { at: now + ms, fn }); return seq; },
    clearTimeout(id) { timers.delete(id); },
    Date: { now: () => now },
    Math, Number, Boolean, Promise,
  };
  vm.createContext(sandbox);
  vm.runInContext(source + "\nthis.createPoller = createPoller;", sandbox);
  const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
  return {
    createPoller: sandbox.createPoller,
    document: documentStub,
    pendingTimers: () => timers.size,
    nextDelay: () => (timers.size ? Math.min(...[...timers.values()].map(t => t.at)) - now : null),
    flush,
    // Advance the fake clock, firing due timers in order and letting promises settle in between.
    async advance(ms) {
      const target = now + ms;
      for (;;) {
        let dueId = null;
        for (const [id, t] of timers) {
          if (t.at <= target && (dueId === null || t.at < timers.get(dueId).at)) dueId = id;
        }
        if (dueId === null) break;
        const t = timers.get(dueId);
        timers.delete(dueId);
        now = t.at;
        t.fn();
        await flush();
      }
      now = target;
      await flush();
    },
    async setHidden(hidden) {
      documentStub.hidden = hidden;
      listeners.forEach(fn => fn());
      await flush();
    },
  };
}

// A task whose completion the test controls.
function manualTask() {
  const calls = [];
  const task = arg => new Promise((resolve, reject) => { calls.push({ arg, resolve, reject }); });
  return { calls, task };
}

(async () => {
  const out = {};

  // 1. In-flight guard: ticks never overlap a slow request, and never queue behind it.
  {
    const w = makeWorld();
    const m = manualTask();
    const p = w.createPoller(m.task);
    p.setIntervalMs(5000);
    await w.advance(5000);
    const startedAfterFirstTick = m.calls.length;
    await w.advance(60000);
    out.inflight = {
      startedAfterFirstTick,
      startedWhileSlow: m.calls.length,
      timersWhileSlow: w.pendingTimers(),
      skippedReturn: await p.now(false),
    };
    m.calls[0].resolve();
    await w.flush();
    out.inflight.rearmedDelay = w.nextDelay();
    await w.advance(5000);
    out.inflight.startedAfterSettle = m.calls.length;
  }

  // 2. Forced refresh during an in-flight request runs exactly once more afterwards.
  {
    const w = makeWorld();
    const m = manualTask();
    const p = w.createPoller(m.task);
    p.now(false);
    await w.flush();
    p.now(true);
    p.now(true);
    await w.flush();
    const before = m.calls.length;
    m.calls[0].resolve();
    await w.flush();
    out.forced = { before, after: m.calls.length, arg: m.calls[1] && m.calls[1].arg };
    m.calls[1].resolve();
    await w.flush();
    out.forced.final = m.calls.length;
  }

  // 3. Hidden panel: no requests; one catch-up when visible again.
  {
    const w = makeWorld();
    let count = 0;
    const p = w.createPoller(async () => { count += 1; });
    p.setIntervalMs(30000);
    await w.advance(30000);
    const visibleCount = count;
    await w.setHidden(true);
    const timersHidden = w.pendingTimers();
    await w.advance(600000);
    const hiddenCount = count;
    await w.setHidden(false);
    out.hidden = { visibleCount, timersHidden, hiddenCount, afterShow: count, rearmed: w.nextDelay() };
  }

  // 4. Backoff after failures, reset after a success; paused interval arms nothing.
  {
    const w = makeWorld();
    let fail = true;
    const delays = [];
    const p = w.createPoller(async () => { if (fail) throw new Error("boom"); }, {
      maxBackoffMs: 120000,
      onError(_e, retryMs) { delays.push(retryMs); },
    });
    p.setIntervalMs(30000);
    for (let i = 0; i < 4; i += 1) await w.advance(w.nextDelay());
    fail = false;
    await w.advance(w.nextDelay());
    out.backoff = { delays, afterSuccess: w.nextDelay() };
    p.setIntervalMs(0);
    out.backoff.pausedTimers = w.pendingTimers();
  }

  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
