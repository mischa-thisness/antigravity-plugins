let rpcId = 1;
const pending = new Map();
let ATLAS = null;
let canSendMessage = false;
let currentTab = "pulse";
let capSubtab = "skills"; // skills | mcp | guardrails
let anaSubtab = "overview"; // overview | sessions | voice
let hexSubtab = "trainer"; // trainer | sandbox | annotate | parity
let sysViewMode = "atlas"; // atlas | services | all
let sysStackFilter = "All";

let anaDays = 0;
let anaHost = "all";
let skillCat = "All";
let skillSort = "most_used";
let skillUsageFilter = "all";
let skillViewMode = "rows"; // rows | cards
let expandAutoRouter = false;
let mcpViewMode = "grouped"; // grouped | flat
let mcpFilterMode = "all"; // all | unused | jit
let mcpCat = "All";
let mcpSort = "most_used";
let pluginCat = "All";
let pluginWeight = "All";
let pluginSort = "most_used";

let syncBusy = false;
let dictBusy = false;
let tokBusy = false;
let tokDays = 0;
let tokHours = 0;
let tokHost = "all";
let tokSurface = "all";
let tokChartMode = "total";
let tokSessionMode = "trees";
let tokSessionSort = "total";
let tokSessionQuery = "";
let tokSessionDetail = null;
let tokSessionLoading = false;
let showAddVocabForm = false;
let testRouteResult = null;
let testRouteQuery = "wrap this up";
let showAddRouteForm = false;

let scLayer = "all";
let scAppFocus = "all";
let scMouseMod = "bare";
let scHideMastered = false;
let scQuery = "";
let scBusy = false;
let showAddCustomShortcut = false;

let advisorBusy = false;
let advisorState = { status: "idle" };
let _hydratingTabs = new Set();

const STOPWORDS = new Set(["a", "an", "the", "to", "for", "of", "in", "on", "my", "me", "and", "or", "with", "make", "create", "do", "run", "get", "show", "find", "use", "how"]);

// 100% Backward-Compatible Legacy Deep-Link Router (all 12 legacy tabs + 3 subtabs)
const LEGACY_TAB_MAP = {
  pulse: { tab: "pulse" },
  starter: { tab: "pulse" },
  omni: { tab: "omni" },
  "omni-studio": { tab: "omni" },
  omninotes: { tab: "omni" },
  omni_notes: { tab: "omni" },
  notes: { tab: "omni" },
  training: { tab: "omni" },
  input: { tab: "input" },
  shortcuts: { tab: "input" },
  keyboard: { tab: "input" },
  keychron: { tab: "input" },
  mouse: { tab: "input" },
  hex: { tab: "hex" },
  dictation: { tab: "hex", hexSub: "trainer" },
  annotate: { tab: "hex", hexSub: "annotate" },
  capabilities: { tab: "capabilities", capSub: "skills" },
  skills: { tab: "capabilities", capSub: "skills" },
  autoroute: { tab: "capabilities", capSub: "skills", expandAuto: true },
  mcp: { tab: "capabilities", capSub: "mcp" },
  plugins: { tab: "capabilities", capSub: "mcp" },
  agents: { tab: "capabilities", capSub: "guardrails" },
  guardrails: { tab: "capabilities", capSub: "guardrails" },
  system: { tab: "system" },
  analytics: { tab: "analytics", anaSub: "overview" },
  tokens: { tab: "analytics", anaSub: "sessions" },
};

function resolveRouteTarget(rawTab, rawSubtab) {
  const t = String(rawTab || "pulse").trim().toLowerCase();
  const s = String(rawSubtab || "").trim().toLowerCase();
  const mapped = Object.assign({ tab: "pulse" }, LEGACY_TAB_MAP[t] || { tab: "pulse" });
  if (s === "dictation") {
    return { tab: "hex", hexSub: "trainer" };
  }
  if (s === "tokens") {
    return { tab: "analytics", anaSub: "sessions" };
  }
  if (s === "usage" || s === "overview") {
    return { tab: "analytics", anaSub: "overview" };
  }
  return mapped;
}

function rpcSend(method, params) {
  const id = rpcId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { method, resolve, reject });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); reject(new Error("timeout")); } }, 90000);
  });
}

function rpcNotify(method, params) {
  window.parent.postMessage({ jsonrpc: "2.0", method, params: params || {} }, "*");
}

function applyStyles(ctx) {
  if (!ctx || !ctx.styles || !ctx.styles.variables) return;
  for (const [k, v] of Object.entries(ctx.styles.variables)) {
    if (v) document.documentElement.style.setProperty(k, v);
  }
}

// Instant edge-clamped rollover tooltip controller for any [data-tip] element
let _tipAnchor = null;
function showRolloverTip(el) {
  const tipEl = document.getElementById("cmdTooltip");
  if (!tipEl || !el) return;
  const text = el.getAttribute("data-tip") || "";
  if (!text) return;
  _tipAnchor = el;
  tipEl.textContent = text;
  tipEl.classList.add("vis");
  const r = el.getBoundingClientRect();
  const tr = tipEl.getBoundingClientRect();
  const pad = 10;
  let left = r.left + (r.width / 2) - (tr.width / 2);
  left = Math.max(pad, Math.min(window.innerWidth - tr.width - pad, left));
  let top = r.bottom + 8;
  if (top + tr.height + pad > window.innerHeight && r.top - tr.height - 8 > pad) {
    top = r.top - tr.height - 8;
  }
  tipEl.style.left = Math.round(left) + "px";
  tipEl.style.top = Math.round(Math.max(pad, top)) + "px";
}
function hideRolloverTip() {
  const tipEl = document.getElementById("cmdTooltip");
  if (tipEl) tipEl.classList.remove("vis");
  _tipAnchor = null;
}
document.addEventListener("mouseover", (ev) => {
  const el = ev.target && ev.target.closest ? ev.target.closest("[data-tip]") : null;
  if (el) {
    if (el !== _tipAnchor) showRolloverTip(el);
  } else if (_tipAnchor) {
    hideRolloverTip();
  }
});
document.addEventListener("focusin", (ev) => {
  if (_restoringFocus) return;
  const el = ev.target && ev.target.closest ? ev.target.closest("[data-tip]") : null;
  if (el) showRolloverTip(el);
});
document.addEventListener("focusout", hideRolloverTip);
document.addEventListener("mouseout", (ev) => {
  if (_tipAnchor && (!ev.relatedTarget || !_tipAnchor.contains(ev.relatedTarget))) hideRolloverTip();
});
window.addEventListener("scroll", hideRolloverTip, true);

// Cards, rows and SVG slots that act on click also act on Enter/Space and can be reached with Tab.
const CLICKABLE = "[data-jump-tab], [data-inspect-kind], [data-tok-session], .hw-hotspot[onclick]";
function makeClickablesFocusable(root) {
  root.querySelectorAll(CLICKABLE).forEach(el => {
    if (el.matches("button, a, input, select, summary")) return;
    el.setAttribute("tabindex", "0");
    if (el.tagName !== "TR") el.setAttribute("role", "button");
  });
}
document.addEventListener("keydown", (ev) => {
  if ((ev.key !== "Enter" && ev.key !== " ") || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const el = ev.target;
  if (!el || !el.matches || !el.matches(CLICKABLE) || el.matches("button, a, input, select, summary")) return;
  ev.preventDefault();
  el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    closeSheets();
    return;
  }
  const tag = (ev.target && ev.target.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (ev.key === "/") {
    ev.preventDefault();
    const q = document.getElementById("q");
    if (q) q.focus();
  } else if (ev.key === "?") {
    ev.preventDefault();
    openPlaybookSheet();
  }
});

window.addEventListener("message", (ev) => {
  if (ev.source !== window.parent) return; // only the host may answer calls or push data
  const msg = ev.data;
  if (!msg || msg.jsonrpc !== "2.0") return;
  if (msg.id !== undefined && pending.has(msg.id)) {
    const { method, resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    const r = msg.result;
    if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
    else if (method === "tools/call" && r && r.isError && !r.structuredContent) {
      // A tool that raised comes back as a normal result; callers only report rejected calls.
      reject(new Error(String((r.content && r.content[0] && r.content[0].text) || "Tool failed").replace(/^Error: /, "")));
    } else resolve(r);
    return;
  }
  if (msg.method === "ui/notifications/tool-result" && msg.params && msg.params.structuredContent) {
    hydrate(msg.params.structuredContent);
  } else if (msg.method === "ui/notifications/host-context-changed") {
    applyStyles(msg.params);
  }
});

function esc(s) {
  return String(s || "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}
function fmtNum(n) {
  const x = Number(n || 0);
  if (x >= 10000) return (x / 1000).toFixed(1) + "k";
  return x.toLocaleString();
}
function fileUri(path) {
  let p = String(path || "");
  if (!p) return "";
  if (/^[A-Za-z]:[\\/]/.test(p)) p = "/" + p.replace(/\\/g, "/");
  return "file://" + p.split("/").map(encodeURIComponent).join("/").replace(/^\/([A-Za-z])%3A\//, "/$1:/");
}
function jsArg(v) { return esc(JSON.stringify(v)); }
function fmtTok(n) {
  const x = Number(n || 0);
  if (x >= 1e9) return (x / 1e9).toFixed(2) + "B";
  if (x >= 1e6) return (x / 1e6).toFixed(x >= 1e8 ? 1 : 2) + "M";
  if (x >= 1e3) return (x / 1e3).toFixed(x >= 1e5 ? 0 : 1) + "K";
  return Math.round(x).toLocaleString();
}
function fmtUsd(n) {
  const x = Number(n || 0);
  if (x >= 1000) return "$" + Math.round(x).toLocaleString();
  if (x >= 10) return "$" + x.toFixed(1);
  return "$" + x.toFixed(2);
}
function fmtDur(sec) {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  if (s < 60) return s + "s";
  const m = Math.floor(s / 60);
  if (m < 60) return m + "m";
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}
function relTime(iso) {
  if (!iso) return "never";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso.slice(0, 10);
  const sec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (sec < 60) return "just now";
  if (sec < 3600) return Math.floor(sec / 60) + "m ago";
  if (sec < 86400) return Math.floor(sec / 3600) + "h ago";
  const days = Math.floor(sec / 86400);
  if (days < 30) return days + "d ago";
  return iso.slice(0, 10);
}
function showToast(msg, ms = 4200) {
  const el = document.getElementById("toastBar");
  if (!el) return;
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => { el.style.display = "none"; }, ms);
}
function copyText(txt, btn) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).catch(() => fallbackCopy(txt));
    } else {
      fallbackCopy(txt);
    }
  } catch (e) { fallbackCopy(txt); }
  if (btn) {
    const old = btn.textContent;
    btn.classList.add("copied");
    btn.textContent = btn.classList.contains("cmd-copy") ? `✓ ${old}` : "Copied!";
    setTimeout(() => { btn.textContent = old; btn.classList.remove("copied"); }, 850);
  }
}
function fallbackCopy(txt) {
  const ta = document.createElement("textarea");
  ta.value = txt;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); } catch (e) {}
  document.body.removeChild(ta);
}

function cmdPill(cmdText, tip) {
  const t = tip || `Click to copy ${cmdText}`;
  return `<button type="button" class="cmd cmd-copy" data-copy="${esc(cmdText)}" data-tip="${esc(t)}">${esc(cmdText)}</button>`;
}

async function sendPrompt(txt, newConv) {
  const params = { role: "user", content: [{ type: "text", text: txt }] };
  if (newConv) params._meta = { "com.google.antigravity/message": { target: "new" } };
  try {
    await rpcSend("ui/message", params);
    showToast("Sent action to chat.", 2200);
  } catch (e) {
    copyText(txt);
    showToast("Opened from sidebar (no active chat) — prompt copied to clipboard!", 3800);
  }
}

async function openFileInPane(fileUri, fallbackKind, fallbackTarget) {
  if (fileUri) {
    try {
      const res = await rpcSend("com.google.antigravity/toggle-aux-pane", { tabType: "fileView", uri: fileUri });
      if (res && !res.isError) {
        showToast("Opened file in side pane.", 2200);
        return;
      }
    } catch (_) {}
  }
  if (fallbackKind && fallbackTarget) {
    await inspectItem(fallbackKind, fallbackTarget);
  }
}

let _sheetReturnFocus = null;
function openSheet(sheet, focusEl) {
  // Opening one sheet from another still returns to where the first was opened.
  const back = _sheetReturnFocus || document.activeElement;
  closeSheets();
  _sheetReturnFocus = back;
  document.getElementById("sheetBackdrop")?.classList.add("open");
  if (!sheet) return;
  sheet.classList.add("open");
  document.querySelectorAll(".top, .tabs, #content").forEach(el => { el.inert = true; });
  (focusEl || sheet.querySelector(".sheet-head button:last-child"))?.focus({ preventScroll: true });
}

function closeSheets() {
  const open = document.querySelector(".inspect-sheet.open");
  document.getElementById("sheetBackdrop")?.classList.remove("open");
  if (!open) return;
  open.classList.remove("open");
  document.querySelectorAll(".top, .tabs, #content").forEach(el => { el.inert = false; });
  if (_sheetReturnFocus && _sheetReturnFocus.isConnected) refocus(_sheetReturnFocus);
  _sheetReturnFocus = null;
}

function openPlaybookSheet() {
  openSheet(document.getElementById("playbookSheet"), document.getElementById("pbFilter"));
  if (typeof renderPlaybookSheet === "function") renderPlaybookSheet();
}

async function inspectItem(kind, target) {
  const titleEl = document.getElementById("sheetTitle");
  const metaEl = document.getElementById("sheetMeta");
  const richEl = document.getElementById("sheetRich");
  const preEl = document.getElementById("sheetPre");
  const copyBtn = document.getElementById("sheetCopyBtn");
  openSheet(document.getElementById("inspectSheet"));
  if (titleEl) titleEl.textContent = `${kind}: ${target}`;
  if (metaEl) { metaEl.style.display = "none"; metaEl.innerHTML = ""; }
  if (richEl) richEl.innerHTML = `<div class="muted">Loading ${esc(kind)} details...</div>`;
  if (preEl) { preEl.style.display = "none"; preEl.textContent = ""; }
  if (copyBtn) copyBtn.style.display = "none";

  try {
    const res = await rpcSend("tools/call", { name: "atlas_inspect", arguments: { kind, target } });
    const txt = (res && res.content && res.content[0] && res.content[0].text) || "";
    let parsed = null;
    try { parsed = JSON.parse(txt); } catch (_) {}
    if (parsed && typeof parsed === "object") {
      const chips = [];
      if (parsed.plugin) chips.push(`<span class="pill">Plugin: ${esc(parsed.plugin)}</span>`);
      if (parsed.estTokens) chips.push(`<span class="pill">~${fmtNum(parsed.estTokens)} tok</span>`);
      if (parsed.usage && parsed.usage.total) chips.push(`<span class="pill pill-use">${fmtNum(parsed.usage.total)}× (${parsed.usage.uses7d || 0}/7d)</span>`);
      const actBtns = [];
      if (kind === "skill") {
        const sk = (ATLAS && ATLAS.skills || []).find(x => x.name === parsed.name);
        if (sk && sk.jitDisabled) {
          actBtns.push(`<button class="btn" data-prompt="${esc(`Run JIT plugin ${sk.plugin} for skill /${sk.name} using command-deck/scripts/jit_plugins.py`)}">⚡ Run via JIT</button>`);
        } else {
          actBtns.push(`<button class="btn" data-prompt="${esc(`Use /${parsed.name} for this task.`)}">▶ Run in Chat</button>`);
        }
        actBtns.push(cmdPill(`/${parsed.name}`));
      } else if (kind === "rule" || kind === "hook") {
        actBtns.push(`<button class="btn-council" data-prompt="${esc(`/council Audit and optimize ${parsed.path || target} for token efficiency and safety.`)}">⚖️ /council Optimize</button>`);
      }
      if (parsed.path) {
        actBtns.push(`<button class="btn-sec" data-open-uri="${esc(fileUri(parsed.path))}">📂 Open File</button>`);
      }
      if (metaEl && (chips.length || actBtns.length)) {
        metaEl.innerHTML = `<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:space-between;"><div class="chips">${chips.join("")}</div><div class="chips">${actBtns.join("")}</div></div>`;
        metaEl.style.display = "block";
      }
      const body = parsed.content || JSON.stringify(parsed, null, 2);
      if (richEl) richEl.innerHTML = parsed.path ? `<div class="muted mono" style="font-size:11px;margin-bottom:6px;word-break:break-all;">${esc(parsed.path)}</div>` : "";
      if (preEl) { preEl.textContent = body; preEl.style.display = "block"; }
      if (copyBtn) copyBtn.style.display = "inline-block";
    } else {
      if (richEl) richEl.innerHTML = "";
      if (preEl) { preEl.textContent = txt; preEl.style.display = "block"; }
      if (copyBtn) copyBtn.style.display = "inline-block";
    }
  } catch (e) {
    if (richEl) richEl.innerHTML = `<div style="color:#fb7185;">${esc(String(e))}</div>`;
  }
}

function iconHtml(iconKey, fallbackKind = "kind:plugin", small = false) {
  const reg = (ATLAS && ATLAS.icons) || {};
  const entry = reg[iconKey] || reg[fallbackKind] || reg["kind:plugin"];
  if (!entry || !entry.src) return "";
  const cls = small === "lg" ? "ico-box ico-box-lg" : (small ? "ico-box ico-box-sm" : "ico-box");
  const fb = entry.fallback && entry.fallback !== entry.src ? ` data-fb="${esc(entry.fallback)}"` : "";
  return `<span class="${cls}"><img class="ico-img" src="${esc(entry.src)}" alt=""${fb} loading="lazy" /></span>`;
}

document.addEventListener("error", (ev) => {
  const img = ev.target;
  if (img && img.tagName === "IMG" && img.dataset && img.dataset.fb && img.src !== img.dataset.fb) {
    img.src = img.dataset.fb;
  }
}, true);

function tokenizeQuery(q) {
  const clean = (q || "").trim().toLowerCase();
  if (!clean) return { raw: [], expanded: new Set() };
  const raw = clean.split(/[^a-z0-9_-]+/).filter(t => t.length >= 2 && !STOPWORDS.has(t));
  const expanded = new Set(raw);
  const syn = (ATLAS && ATLAS.synonyms) || {};
  for (const t of raw) {
    for (const s of (syn[t] || [])) expanded.add(s.toLowerCase());
  }
  return { raw, expanded };
}

function scoreSearch(primary, secondary, q, parsed) {
  if (!q) return 1;
  const p = (primary || "").toLowerCase();
  const s = (secondary || "").toLowerCase();
  let sc = 0;
  if (p.includes(q)) sc += 30;
  for (const tok of parsed.raw) {
    if (p.includes(tok)) sc += 14;
    else if (s.includes(tok)) sc += 6;
  }
  for (const tok of parsed.expanded) {
    if (parsed.raw.includes(tok)) continue;
    if (p.includes(tok)) sc += 8;
    else if (s.includes(tok)) sc += 3;
  }
  return sc;
}

function categoryOptions(items, currentVal) {
  const cats = Array.from(new Set(items.map(i => i.category || "Antigravity Core & Workflows"))).sort();
  return ["All", ...cats].map(c => `<option value="${esc(c)}" ${c === currentVal ? "selected" : ""}>${esc(c)}</option>`).join("");
}

function usagePill(u) {
  const tot = (u && u.total) || 0;
  if (!tot) return `<span class="pill pill-zero">0×</span>`;
  const w7 = (u && u.uses7d) || 0;
  return `<span class="pill pill-use">${fmtNum(tot)}×${w7 ? ` · ${w7}/7d` : ""}</span>`;
}

function weightPill(w) {
  const cls = w === "Heavy" ? "pill-heavy" : (w === "Medium" ? "pill-med" : "pill-lean");
  return `<span class="pill ${cls}">${esc(w || "Lean")}</span>`;
}

function updateTopBadges() {
  if (!ATLAS) return;
  const st = ATLAS.stats || {};
  const sum = (ATLAS.analytics && ATLAS.analytics.summary) || {};
  const bh = document.getElementById("brandHeader");
  if (bh) {
    bh.innerHTML = `${iconHtml("command-deck", "kind:plugin", false)} <span>Command</span>`;
  }
  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };

  // Pulse triage count badge
  const scSum = (ATLAS.shortcutsAtlas && ATLAS.shortcutsAtlas.summary) || {};
  const sysSum = (ATLAS.systemInventory && ATLAS.systemInventory.summary) || {};
  const omniSt = ATLAS.omniStudio || {};
  const omniCnt = omniSt.counts || {};
  const triageCount = Number(scSum.conflictCount || 0) + Number(sysSum.failedServiceCount || 0) + Number(omniCnt.reviewQueue || 0);
  const pb = document.getElementById("pulseBadge");
  if (pb) {
    pb.textContent = triageCount > 0 ? `${triageCount}!` : "LIVE";
    pb.className = `tab-badge ${triageCount > 0 ? "tab-badge-warn" : "tab-badge-on"}`;
  }

  // Omni Studio badge
  const omniRt = omniSt.runtime || {};
  const ob = document.getElementById("omniBadge");
  if (ob) {
    const rq = Number(omniCnt.reviewQueue || 0);
    if (omniRt.active) {
      ob.textContent = `LIVE · ${omniRt.activeBrain || "3.8 Live"}`;
      ob.className = "tab-badge tab-badge-on";
    } else if (rq > 0) {
      ob.textContent = `${omniCnt.rulesActive || 0}R · ${rq}Q`;
      ob.className = "tab-badge tab-badge-on";
    } else {
      ob.textContent = `${omniCnt.rulesActive || 0}R · ${omniCnt.openTotal || 0}T`;
      ob.className = "tab-badge";
    }
  }

  // Input & Mouse badge
  const scb = document.getElementById("scBadge");
  if (scb) {
    const cf = Number(scSum.conflictCount || 0);
    const totalSc = Number(scSum.totalShortcuts || 0);
    scb.textContent = cf > 0 ? `${totalSc || "…"} · ${cf}!` : (totalSc ? fmtNum(totalSc) : "Matrix");
    scb.className = `tab-badge ${cf > 0 ? "tab-badge-warn" : ""}`;
  }

  // Hex Studio badge
  const dsum = (ATLAS.dictationAudit && ATLAS.dictationAudit.summary) || {};
  const hb = document.getElementById("hexBadge");
  if (hb) {
    const hs = Number(dsum.healthScore || 0);
    hb.textContent = hs > 0 ? `${hs}/100` : "57✓";
    hb.className = `tab-badge ${hs >= 85 ? "tab-badge-on" : ""}`;
  }

  // Capabilities badge
  setTxt("capBadge", `${st.skillCount || 0} · ${fmtNum(st.mcpToolCount || 0)}`);

  // System badge
  const sysb = document.getElementById("sysBadge");
  if (sysb) {
    const fc = Number(sysSum.failedServiceCount || 0);
    const tc = Number(sysSum.totalCount || 0);
    sysb.textContent = fc > 0 ? `${tc || "…"} · ${fc}!` : (tc ? fmtNum(tc) : "Atlas");
    sysb.className = `tab-badge ${fc > 0 ? "tab-badge-warn" : ""}`;
  }

  // Analytics badge
  setTxt("anaBadge", fmtNum((sum.totalSkillUses || 0) + (sum.totalModeUses || 0)));
}

// Lazy slice-on-demand hydration so cold open stays <250ms & <=240KB
async function ensureTabHydrated(tab) {
  if (!ATLAS || _hydratingTabs.has(tab)) return;
  if (tab === "omni" && ATLAS.omniStudio && ATLAS.omniStudio.isStub) {
    _hydratingTabs.add(tab);
    try { await refreshOmniStudio(true); } finally { _hydratingTabs.delete(tab); }
  } else if (tab === "input" && ATLAS.shortcutsAtlas && ATLAS.shortcutsAtlas.isStub) {
    _hydratingTabs.add(tab);
    try { await refreshShortcutsAtlas(); } finally { _hydratingTabs.delete(tab); }
  } else if (tab === "system" && ATLAS.systemInventory && ATLAS.systemInventory.isStub) {
    _hydratingTabs.add(tab);
    try { await refreshSystemInventory(); } finally { _hydratingTabs.delete(tab); }
  } else if (tab === "hex" && ATLAS.dictationAudit && ATLAS.dictationAudit.isStub) {
    _hydratingTabs.add(tab);
    try {
      const res = await rpcSend("tools/call", { name: "atlas_dictation_audit", arguments: { action: "status" } });
      if (res && res.structuredContent && res.structuredContent.audit && ATLAS) {
        ATLAS.dictationAudit = res.structuredContent.audit;
        if (res.structuredContent.hexAnnotate) ATLAS.hexAnnotate = res.structuredContent.hexAnnotate;
        if (res.structuredContent.sayItOnce) ATLAS.sayItOnce = res.structuredContent.sayItOnce;
        updateTopBadges();
        render();
      }
    } catch (_) {} finally { _hydratingTabs.delete(tab); }
  } else if (tab === "capabilities" && !ATLAS.ruleDiet) {
    _hydratingTabs.add(tab);
    try {
      const res = await rpcSend("tools/call", { name: "atlas_jit_manage", arguments: { action: "rule_diet_audit" } });
      if (res && res.structuredContent && res.structuredContent.ruleDiet && ATLAS) {
        ATLAS.ruleDiet = res.structuredContent.ruleDiet;
        render();
      }
    } catch (_) {} finally { _hydratingTabs.delete(tab); }
  } else if (tab === "analytics" && ((ATLAS.tokenBurn && ATLAS.tokenBurn.isPulseStub) || !ATLAS.cacheForensics || !(ATLAS.harnessAdvisor && ATLAS.harnessAdvisor._full))) {
    _hydratingTabs.add(tab);
    try {
      if (ATLAS.tokenBurn && ATLAS.tokenBurn.isPulseStub) {
        await refreshTokenBurn(tokDays, tokHours, tokHost, tokSurface, false, false);
      } else {
        const jobs = [];
        if (!ATLAS.cacheForensics) {
          jobs.push(
            rpcSend("tools/call", { name: "atlas_token_burn", arguments: { action: "cache_forensics" } })
              .then(res => {
                if (res && res.structuredContent && res.structuredContent.cacheForensics && ATLAS) {
                  ATLAS.cacheForensics = res.structuredContent.cacheForensics;
                }
              }).catch(() => {})
          );
        }
        if (!(ATLAS.harnessAdvisor && ATLAS.harnessAdvisor._full)) {
          jobs.push(
            rpcSend("tools/call", { name: "atlas_token_burn", arguments: { action: "harness_advisor" } })
              .then(res => {
                if (res && res.structuredContent && res.structuredContent.harnessAdvisor && ATLAS) {
                  ATLAS.harnessAdvisor = Object.assign({ _full: true }, res.structuredContent.harnessAdvisor);
                }
              }).catch(() => {})
          );
        }
        await Promise.all(jobs);
        render();
      }
    } catch (_) {} finally { _hydratingTabs.delete(tab); }
  }
}

function setTab(t, btn) {
  const resolved = resolveRouteTarget(t, "");
  if (resolved.tab !== "input" && typeof scQuizState !== "undefined" && scQuizState) stopSm2Quiz(); // gives the window manager its keys back
  currentTab = resolved.tab;
  if (resolved.capSub) capSubtab = resolved.capSub;
  if (resolved.anaSub) anaSubtab = resolved.anaSub;
  if (resolved.hexSub) hexSubtab = resolved.hexSub;
  if (resolved.expandAuto) expandAutoRouter = true;
  document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
  const targetBtn = btn || document.querySelector(`.tab[data-tab="${currentTab}"]`);
  if (targetBtn) targetBtn.classList.add("active");
  render();
  ensureTabHydrated(currentTab);
}

function hydrate(data, keepView) {
  ATLAS = data;
  if (data.analytics && data.analytics.filter) {
    anaDays = Number(data.analytics.filter.days || 0);
    anaHost = data.analytics.filter.host || "all";
  }
  if (data.tokenBurn && data.tokenBurn.filter) {
    tokDays = Number(data.tokenBurn.filter.days || 0);
    tokHours = Number(data.tokenBurn.filter.hours || 0);
    tokHost = data.tokenBurn.filter.host || "all";
    tokSurface = data.tokenBurn.filter.surface || "all";
  }
  if (data.pulseAdvisor) advisorState = data.pulseAdvisor;
  updateTopBadges();
  if (typeof data.initialFilterQuery === "string" && data.initialFilterQuery.trim()) {
    const qEl = document.getElementById("q");
    if (qEl) { qEl.value = data.initialFilterQuery.trim(); document.getElementById("qClear")?.classList.add("vis"); }
  }
  if (!keepView) {
    const route = resolveRouteTarget(data.initialTab || "pulse", data.initialSubtab || "");
    currentTab = route.tab;
    if (route.capSub) capSubtab = route.capSub;
    if (route.anaSub) anaSubtab = route.anaSub;
    if (route.hexSub) hexSubtab = route.hexSub;
    if (route.expandAuto) expandAutoRouter = true;
  }
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.getAttribute("data-tab") === currentTab));
  render();
  ensureTabHydrated(currentTab);
}

function clearSearch() {
  const q = document.getElementById("q");
  if (q) q.value = "";
  document.getElementById("qClear")?.classList.remove("vis");
  render();
}
function onSearch() {
  const val = document.getElementById("q")?.value || "";
  document.getElementById("qClear")?.classList.toggle("vis", val.length > 0);
  render();
}

async function reloadAtlas() {
  try {
    const res = await rpcSend("tools/call", { name: "open_command_deck", arguments: { tab: currentTab } });
    // A rescan stays on the tab and subtab the person is looking at.
    if (res && res.structuredContent) hydrate(res.structuredContent, !!ATLAS);
    else if (!ATLAS) renderLoadError("The server sent no data.");
  } catch (e) {
    if (!ATLAS) renderLoadError(e);
    else showToast("Rescan error: " + String(e));
  }
}

// Unified click delegate
document.addEventListener("click", (ev) => {
  const copyBtn = ev.target.closest("[data-copy]");
  if (copyBtn) { ev.stopPropagation(); copyText(copyBtn.getAttribute("data-copy") || "", copyBtn); return; }
  const promptBtn = ev.target.closest("[data-prompt]");
  if (promptBtn) { ev.stopPropagation(); sendPrompt(promptBtn.getAttribute("data-prompt") || "", false); return; }
  const openBtn = ev.target.closest("[data-open-uri]");
  if (openBtn) {
    ev.stopPropagation();
    openFileInPane(openBtn.getAttribute("data-open-uri"), openBtn.getAttribute("data-fb-kind"), openBtn.getAttribute("data-fb-target"));
    return;
  }
  const jitBtn = ev.target.closest("[data-jit-standby]");
  if (jitBtn) { ev.stopPropagation(); convertPluginToJit(jitBtn.getAttribute("data-jit-standby") || ""); return; }
  const cleanCacheBtn = ev.target.closest("[data-clean-orphan-mcp]");
  if (cleanCacheBtn) { ev.stopPropagation(); cleanOrphanMcpCache(cleanCacheBtn.getAttribute("data-clean-orphan-mcp") || ""); return; }
  const jumpTab = ev.target.closest("[data-jump-tab]");
  if (jumpTab) {
    ev.stopPropagation();
    const jt = jumpTab.getAttribute("data-jump-tab") || "pulse";
    const jq = jumpTab.getAttribute("data-jump-query") || "";
    if (jq) {
      const qEl = document.getElementById("q");
      if (qEl) { qEl.value = jq; document.getElementById("qClear")?.classList.add("vis"); }
    }
    setTab(jt);
    return;
  }
  const inspectBtn = ev.target.closest("[data-inspect-kind]");
  if (inspectBtn) {
    inspectItem(inspectBtn.getAttribute("data-inspect-kind") || "", inspectBtn.getAttribute("data-inspect-target") || "");
    return;
  }
  const daysBtn = ev.target.closest("[data-days]");
  if (daysBtn) { refreshAnalytics(Number(daysBtn.getAttribute("data-days")), anaHost, false); return; }
  const hostBtn = ev.target.closest("[data-host]");
  if (hostBtn) { refreshAnalytics(anaDays, hostBtn.getAttribute("data-host") || "all", false); return; }
  const ufBtn = ev.target.closest("[data-ufilter]");
  if (ufBtn) { skillUsageFilter = ufBtn.getAttribute("data-ufilter") || "all"; render(); return; }
  const capSubBtn = ev.target.closest("[data-cap-sub]");
  if (capSubBtn) { capSubtab = capSubBtn.getAttribute("data-cap-sub") || "skills"; render(); return; }
  const hexSubBtn = ev.target.closest("[data-hex-sub]");
  if (hexSubBtn) { hexSubtab = hexSubBtn.getAttribute("data-hex-sub") || "trainer"; render(); return; }
  const sysModeBtn = ev.target.closest("[data-sys-mode]");
  if (sysModeBtn) { sysViewMode = sysModeBtn.getAttribute("data-sys-mode") || "atlas"; render(); return; }
  const toggleBtn = ev.target.closest("[data-toggle-rule]");
  if (toggleBtn) { ev.stopPropagation(); toggleAutoRule(toggleBtn.getAttribute("data-toggle-rule"), toggleBtn.getAttribute("data-next") === "1"); return; }
  const delBtn = ev.target.closest("[data-del-rule]");
  if (delBtn) { ev.stopPropagation(); deleteAutoRule(delBtn.getAttribute("data-del-rule")); return; }
  const subBtn = ev.target.closest("[data-ana-sub]");
  if (subBtn) { anaSubtab = subBtn.getAttribute("data-ana-sub") || "overview"; render(); return; }
  const tokWinBtn = ev.target.closest("[data-tok-win]");
  if (tokWinBtn) {
    const d = Number(tokWinBtn.getAttribute("data-tok-days") || 0);
    const h = Number(tokWinBtn.getAttribute("data-tok-hours") || 0);
    refreshTokenBurn(d, h, tokHost, tokSurface, false, false);
    return;
  }
  const tokHostBtn = ev.target.closest("[data-tok-host]");
  if (tokHostBtn) { refreshTokenBurn(tokDays, tokHours, tokHostBtn.getAttribute("data-tok-host") || "all", tokSurface, false, false); return; }
  const tokSurfBtn = ev.target.closest("[data-tok-surf]");
  if (tokSurfBtn) { refreshTokenBurn(tokDays, tokHours, tokHost, tokSurfBtn.getAttribute("data-tok-surf") || "all", false, false); return; }
  const tokChartBtn = ev.target.closest("[data-tok-chart]");
  if (tokChartBtn) { tokChartMode = tokChartBtn.getAttribute("data-tok-chart") || "total"; render(); return; }
  const tokSmodeBtn = ev.target.closest("[data-tok-smode]");
  if (tokSmodeBtn) { tokSessionMode = tokSmodeBtn.getAttribute("data-tok-smode") || "trees"; render(); return; }
  const tokSessBtn = ev.target.closest("[data-tok-session]");
  if (tokSessBtn) { inspectTokenSession(tokSessBtn.getAttribute("data-tok-session") || ""); return; }
  const addVocBtn = ev.target.closest("[data-add-vocab]");
  if (addVocBtn) { quickAddHexVocab(addVocBtn.getAttribute("data-add-vocab"), addVocBtn.getAttribute("data-sounds-like") || "", addVocBtn); return; }
  const addReplBtn = ev.target.closest("[data-add-repl]");
  if (addReplBtn) { quickAddHexRepl(addReplBtn.getAttribute("data-add-repl"), addReplBtn.getAttribute("data-repl-out") || "", addReplBtn); return; }
  const scLayerBtn = ev.target.closest("[data-sc-layer]");
  if (scLayerBtn) { scLayer = scLayerBtn.getAttribute("data-sc-layer") || "all"; render(); return; }
  const scPinBtn = ev.target.closest("[data-sc-pin]");
  if (scPinBtn) { ev.stopPropagation(); toggleShortcutPin(scPinBtn.getAttribute("data-sc-pin")); return; }
  const scMastBtn = ev.target.closest("[data-sc-master]");
  if (scMastBtn) { ev.stopPropagation(); toggleShortcutMastered(scMastBtn.getAttribute("data-sc-master")); return; }
  const scDelBtn = ev.target.closest("[data-sc-del]");
  if (scDelBtn) { ev.stopPropagation(); deleteCustomShortcutItem(scDelBtn.getAttribute("data-sc-del")); return; }
  const omniSubBtn = ev.target.closest("[data-omni-sub]");
  if (omniSubBtn) { omniSubtab = omniSubBtn.getAttribute("data-omni-sub") || "stream"; render(); return; }
  const omniCtrlBtn = ev.target.closest("[data-omni-ctrl]");
  if (omniCtrlBtn) { runOmniControl(omniCtrlBtn.getAttribute("data-omni-ctrl") || ""); return; }
  const omniStatusBtn = ev.target.closest("[data-omni-note-status]");
  if (omniStatusBtn) { updateOmniNoteStatus(omniStatusBtn.getAttribute("data-omni-note-id") || "", omniStatusBtn.getAttribute("data-omni-note-status") || ""); return; }
  const omniCorrBtn = ev.target.closest("[data-omni-correct]");
  if (omniCorrBtn) {
    omniCorrDraft = { kind: "rule", area: "general", priority: "P1", title: "", bad: omniCorrBtn.getAttribute("data-omni-correct") || "", good: "" };
    render();
    return;
  }
  const omniAcceptIdx = ev.target.closest("[data-omni-accept-prop]");
  if (omniAcceptIdx) { acceptOmniProposal(Number(omniAcceptIdx.getAttribute("data-omni-accept-prop"))); return; }
  const omniDismissIdx = ev.target.closest("[data-omni-dismiss-prop]");
  if (omniDismissIdx) { dismissOmniProposal(Number(omniDismissIdx.getAttribute("data-omni-dismiss-prop"))); return; }
  const omniDelGl = ev.target.closest("[data-omni-del-glossary]");
  if (omniDelGl) { deleteOmniGlossaryTerm(omniDelGl.getAttribute("data-omni-del-glossary") || ""); return; }
  const omniAccQ = ev.target.closest("[data-omni-accept-q]");
  if (omniAccQ) { handleOmniQueue(omniAccQ.getAttribute("data-omni-accept-q") || "", true); return; }
  const omniDisQ = ev.target.closest("[data-omni-dismiss-q]");
  if (omniDisQ) { handleOmniQueue(omniDisQ.getAttribute("data-omni-dismiss-q") || "", false); return; }
});

function renderLoadError(e) {
  const root = document.getElementById("content");
  if (!root) return;
  root.innerHTML = `
    <div class="card" role="alert" style="margin-top:12px;">
      <div class="card-title"><span>Command could not load</span><button class="btn" onclick="render();reloadAtlas();">Try again</button></div>
      <div class="muted">${esc(String(e))}</div>
    </div>`;
}

// Every render replaces the whole tab, so carry over what the person was doing: focus, caret,
// half-typed fields and sections they opened or closed.
let _restoringFocus = false;
function refocus(el) {
  _restoringFocus = true;
  try { el.focus({ preventScroll: true }); } finally { _restoringFocus = false; }
}
function fieldDefault(el) {
  if (el.tagName !== "SELECT") return el.defaultValue;
  const o = Array.from(el.options).find(x => x.defaultSelected) || el.options[0];
  return o ? o.value : "";
}
function fieldKey(el) {
  const scope = el.closest("[data-scope]");
  return el.id + "|" + (scope ? scope.getAttribute("data-scope") : "");
}
function sameElementKey(el) {
  const attrs = Array.from(el.attributes).filter(a => !["class", "style", "open", "disabled"].includes(a.name));
  return el.tagName + attrs.map(a => a.name + "=" + a.value).join("|") + el.textContent.trim();
}
function detailsKey(d) { return (d.querySelector("summary strong, summary")?.textContent || "").trim(); }
const KEPT_FIELDS = "input[id]:not([type=checkbox]):not([data-no-keep]), textarea[id], select[id]";

function captureUiState(root) {
  const st = { fields: new Map(), details: new Map(), focus: null };
  root.querySelectorAll(KEPT_FIELDS).forEach(el => {
    const def = fieldDefault(el);
    if (el.value !== def) st.fields.set(fieldKey(el), { def, value: el.value });
  });
  root.querySelectorAll("details").forEach(d => {
    if (d.__rendered !== undefined && d.open !== d.__rendered) st.details.set(detailsKey(d), d.open);
  });
  const a = document.activeElement;
  if (a && a !== root && root.contains(a)) {
    st.focus = { id: a.id, key: a.id ? "" : sameElementKey(a), tag: a.tagName };
    try { st.focus.sel = [a.selectionStart, a.selectionEnd]; } catch (_) {}
  }
  return st;
}
function restoreUiState(root, st) {
  root.querySelectorAll(KEPT_FIELDS).forEach(el => {
    const saved = st.fields.get(fieldKey(el));
    if (saved && saved.def === fieldDefault(el)) el.value = saved.value;
  });
  root.querySelectorAll("details").forEach(d => {
    d.__rendered = d.open;
    const kept = st.details.get(detailsKey(d));
    if (kept !== undefined) d.open = kept;
  });
  if (!st.focus) return;
  const f = st.focus;
  const el = f.id ? document.getElementById(f.id) : Array.from(root.querySelectorAll(f.tag)).find(x => sameElementKey(x) === f.key);
  if (!el) return;
  refocus(el);
  if (f.sel && f.sel[0] != null) { try { el.setSelectionRange(f.sel[0], f.sel[1]); } catch (_) {} }
}

function render() {
  const root = document.getElementById("content");
  if (!root) return;
  if (!ATLAS) {
    root.innerHTML = `<div class="muted" style="padding:18px;">Loading Command v3.1...</div>`;
    return;
  }
  const kept = captureUiState(root);
  renderTab(root);
  makeClickablesFocusable(root);
  restoreUiState(root, kept);
}

function renderTab(root) {
  if (currentTab === "pulse" && typeof renderPulseTab === "function") {
    renderPulseTab(root);
  } else if (currentTab === "omni" && typeof renderOmniStudioTab === "function") {
    renderOmniStudioTab(root);
  } else if (currentTab === "input" && typeof renderInputTab === "function") {
    renderInputTab(root);
  } else if (currentTab === "hex" && typeof renderHexStudioTab === "function") {
    renderHexStudioTab(root);
  } else if (currentTab === "capabilities" && typeof renderCapabilitiesTab === "function") {
    renderCapabilitiesTab(root);
  } else if (currentTab === "system" && typeof renderSystemTab === "function") {
    renderSystemTab(root);
  } else if (currentTab === "analytics" && typeof renderAnalyticsTab === "function") {
    renderAnalyticsTab(root);
  } else if (typeof renderPulseTab === "function") {
    renderPulseTab(root);
  }
}

(async function boot() {
  render();
  try {
    const init = await rpcSend("ui/initialize", {
      appInfo: { name: "Command", version: "3.1.0" },
      appCapabilities: {},
      protocolVersion: "2026-01-26"
    });
    if (init && init.hostContext) applyStyles(init.hostContext);
    if (init && init.hostCapabilities && init.hostCapabilities.message) canSendMessage = true;
    rpcNotify("ui/notifications/initialized", {});
    await reloadAtlas();
  } catch (e) {
    if (!ATLAS) renderLoadError(e);
  }
})();
