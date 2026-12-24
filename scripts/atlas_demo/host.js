/* Stand-in for the MCP Apps host. It loads one dashboard in a locked-down frame and answers its tool calls from
   made-up fixtures. Nothing here reaches a real server: every "action" only changes data held in this page. */
(() => {
  "use strict";
  const APPS = window.DEMO_APPS;
  const HANDLERS = (window.DEMO_HANDLERS = window.DEMO_HANDLERS || {});
  const $ = (id) => document.getElementById(id);
  const clone = (v) => (v === undefined ? v : JSON.parse(JSON.stringify(v)));
  const loaded = {};
  let current = null; // { app, frame, tools }
  let turn = 0;
  let calls = 0;
  let noticeTimer = 0;

  for (const app of APPS) {
    const link = document.createElement("a");
    link.href = "#" + app.id;
    link.style.setProperty("--app", app.accent);
    if (app.icon) {
      const img = document.createElement("img");
      img.src = app.icon;
      img.alt = "";
      link.append(img);
    }
    link.append(app.word);
    $("apps").append(link);
  }

  function notice(text) {
    $("notice").textContent = text;
    $("notice").classList.add("show");
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => $("notice").classList.remove("show"), 4200);
  }

  function record(name, detail, kind) {
    calls += 1;
    $("count").textContent = calls;
    // Dashboards that poll would bury everything else, so a repeat only counts up on the newest line.
    const last = $("calls").firstChild;
    if (last && last.dataset.key === name + detail) {
      last.dataset.times = Number(last.dataset.times) + 1;
      return;
    }
    const item = document.createElement("li");
    Object.assign(item.dataset, { key: name + detail, times: 1 });
    if (kind) item.className = kind;
    const code = document.createElement("code");
    code.textContent = name;
    item.append(code);
    if (detail) {
      const pre = document.createElement("pre");
      pre.textContent = detail.length > 1500 ? detail.slice(0, 1500) + "…" : detail;
      item.append(pre);
    }
    $("calls").prepend(item);
    while ($("calls").children.length > 80) $("calls").lastChild.remove();
  }

  function clearLog() {
    calls = 0;
    $("count").textContent = "0";
    $("calls").replaceChildren();
  }

  function addScript(src) {
    return new Promise((resolve, reject) => {
      const tag = document.createElement("script");
      tag.src = src;
      tag.onload = resolve;
      tag.onerror = () => reject(new Error("Could not load " + src));
      document.head.append(tag);
    });
  }

  function load(app) {
    loaded[app.id] ||= Promise.all([
      fetch("fixtures/" + app.id + ".json").then((r) => {
        if (!r.ok) throw new Error("Could not load the demo data");
        return r.json();
      }),
      addScript("handlers/" + app.id + ".js"),
    ]).then(([fixture]) => fixture);
    loaded[app.id].catch(() => delete loaded[app.id]);
    return loaded[app.id];
  }

  /* Images have to reach the frame as data: URIs, because its policy blocks every request. */
  async function dataUri(path) {
    const blob = await (await fetch(path)).blob();
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  }

  async function open(id) {
    const app = APPS.find((a) => a.id === id) || APPS[0];
    const mine = ++turn;
    current = null;
    clearLog();
    document.title = app.word + " · Antigravity Plugins live demo";
    [...$("apps").children].forEach((link, i) => {
      if (APPS[i] === app) {
        link.setAttribute("aria-current", "page");
        link.scrollIntoView({ block: "nearest", inline: "nearest" });
      } else link.removeAttribute("aria-current");
    });
    $("hint").textContent = app.hint;
    $("stage").querySelector("iframe")?.remove();
    $("status").textContent = "Loading " + app.word;
    try {
      const fixture = await load(app);
      if (mine !== turn) return;
      const openedAt = Date.now();
      const now = () => fixture.epoch + (Date.now() - openedAt);
      const tools = HANDLERS[app.id](clone(fixture.data), { now, clone, dataUri, notice, iso: (ms) => new Date(ms ?? now()).toISOString() });
      const frame = document.createElement("iframe");
      frame.title = app.word + " dashboard";
      // No allow-same-origin: the dashboard gets an opaque origin and cannot touch this page.
      // Forms may fire their submit handler; the page policy (form-action 'none') still stops a real submission.
      frame.setAttribute("sandbox", "allow-scripts allow-forms");
      frame.src = "apps/" + app.id + ".html#" + fixture.epoch;
      current = { app, frame, tools };
      $("stage").append(frame);
    } catch (err) {
      if (mine === turn) $("status").textContent = "This dashboard did not load. " + err.message;
    }
  }

  async function callTool(name, args) {
    const tool = Object.hasOwn(current.tools, name) ? current.tools[name] : null;
    if (!tool) {
      notice(name + " is not part of the demo.");
      document.documentElement.dataset.missing = ((document.documentElement.dataset.missing || "") + " " + name).trim();
      return { isError: true, content: [{ type: "text", text: name + " is not part of the demo." }] };
    }
    try {
      const out = clone(await tool(args)) ?? { ok: true };
      return { content: [{ type: "text", text: JSON.stringify(out) }], structuredContent: out };
    } catch (err) {
      // Handlers refuse with a plain Error. Any other kind is a bug in the demo, and test_demo.js looks for it here.
      if (err.constructor !== Error) document.documentElement.dataset.broken = name + ": " + err.message;
      return { isError: true, content: [{ type: "text", text: String(err.message || err) }] };
    }
  }

  const hideSecrets = (key, value) => (/secret|token|password|client_id/i.test(key) && value ? "(hidden)" : value);
  const textOf = (content) => [].concat(content || []).map((c) => c.text || "").join("\n");

  async function answer(method, params) {
    switch (method) {
      case "ui/initialize":
        $("status").textContent = "";
        return {
          protocolVersion: params.protocolVersion,
          hostInfo: { name: "Atlas demo", version: "1.0.0" },
          hostCapabilities: { message: {}, updateModelContext: {}, openLinks: {}, serverTools: {} },
          hostContext: { theme: "dark", displayMode: "fullscreen", platform: "web" },
        };
      case "tools/call":
        record(params.name, Object.keys(params.arguments || {}).length ? JSON.stringify(params.arguments, hideSecrets, 1) : "");
        return callTool(params.name, params.arguments || {});
      case "ui/message":
        record("Message to your agent", textOf(params.content), "message");
        notice("In Antigravity, this would go to your agent. Open Tool calls to read it.");
        return {};
      case "ui/update-model-context":
        record("Added to your next message", textOf(params.content), "message");
        notice("In Antigravity, this would be attached to your next message.");
        return {};
      case "ui/open-link":
        record("Open link", String(params.url || ""));
        notice("The demo does not open links. This one goes to " + params.url);
        return {};
      case "com.google.antigravity/toggle-aux-pane":
        record("Open file", String(params.uri || ""));
        notice("In Antigravity, this opens the file beside the chat.");
        return {};
      default:
        return { isError: true };
    }
  }

  window.addEventListener("message", async (event) => {
    const from = current;
    if (!from || event.source !== from.frame.contentWindow) return;
    const msg = event.data;
    if (!msg || msg.jsonrpc !== "2.0" || typeof msg.method !== "string" || msg.id === undefined) return;
    const result = await answer(msg.method, msg.params || {});
    if (from === current) from.frame.contentWindow.postMessage({ jsonrpc: "2.0", id: msg.id, result }, "*");
  });

  function showLog(show) {
    $("log").hidden = !show;
    $("toggle-log").setAttribute("aria-expanded", String(show));
  }
  $("toggle-log").addEventListener("click", () => showLog($("log").hidden));
  $("close-log").addEventListener("click", () => {
    showLog(false);
    $("toggle-log").focus();
  });
  $("reset").addEventListener("click", () => {
    open(location.hash.slice(1));
    notice("Back to the starting data.");
  });
  window.addEventListener("hashchange", () => open(location.hash.slice(1)));
  open(location.hash.slice(1));
})();
