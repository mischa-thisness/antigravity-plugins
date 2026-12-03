#!/usr/bin/env python3
"""
Cortex Memory, Knowledge Graph, Reports Registry & Standing Intents MCP Server + SEP-1865 MCP App.
Pure Python 3.9+ stdlib (json, sqlite3 FTS5, pathlib) — zero external dependencies.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_artifacts
from private_files import connect_private, private_dir

APP_URI = "ui://cortex/hub.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

_SYNC_LOCK = threading.Lock()
_SYNC_RUNNING = False
_SYNC_PENDING = False
_SYNC_WAKE = threading.Event()
_SYNC_THREAD = None


def _sync_debounce_sec() -> float:
    """Writes within this window share one peer sync. CORTEX_SYNC_DEBOUNCE_SEC, default 30."""
    try:
        return max(float(os.environ.get("CORTEX_SYNC_DEBOUNCE_SEC", "30")), 0.0)
    except ValueError:
        return 30.0


def trigger_background_sync(cortex_dir: Path) -> None:
    """Coalesced, serialized best-effort bidirectional Cortex sync with configured mesh peer(s).

    Call it only after a write that peers need to see: a burst of writes inside the debounce window becomes
    a single (incremental) sync, and flush_background_sync() runs a pending one early when the server exits.
    """
    global _SYNC_RUNNING, _SYNC_PENDING, _SYNC_THREAD
    with _SYNC_LOCK:
        if _SYNC_RUNNING:
            _SYNC_PENDING = True
            return
        _SYNC_RUNNING = True
        _SYNC_PENDING = False
        _SYNC_WAKE.clear()

    def _worker() -> None:
        global _SYNC_RUNNING, _SYNC_PENDING
        try:
            while True:
                _SYNC_WAKE.wait(_sync_debounce_sec())
                with _SYNC_LOCK:
                    _SYNC_PENDING = False
                try:
                    import cortex_sync
                    cortex_sync.sync_with_peers(cortex_dir=cortex_dir, timeout=8.0)
                except Exception:
                    pass
                with _SYNC_LOCK:
                    if not _SYNC_PENDING:
                        _SYNC_RUNNING = False
                        return
        except Exception:
            with _SYNC_LOCK:
                _SYNC_RUNNING = False
                _SYNC_PENDING = False

    t = threading.Thread(target=_worker, daemon=True)
    _SYNC_THREAD = t
    t.start()


def flush_background_sync(timeout: float = 20.0) -> None:
    """Run a scheduled sync now instead of after the debounce, and wait for it (bounded) so writes made just
    before the server exits still reach peers."""
    t = _SYNC_THREAD
    if t is None or not t.is_alive():
        return
    _SYNC_WAKE.set()
    t.join(timeout)


def init_cortex(cortex_dir: Path) -> sqlite3.Connection:
    private_dir(cortex_dir)
    db_path = cortex_dir / "cortex.db"
    conn = connect_private(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL DEFAULT 'fact',
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            importance INTEGER NOT NULL DEFAULT 3,
            pinned INTEGER NOT NULL DEFAULT 0,
            superseded_by INTEGER DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            title, content, tags, category,
            content='memories', content_rowid='id'
        );
        CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, title, content, tags, category)
            VALUES (new.id, new.title, new.content, new.tags, new.category);
        END;
        CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, title, content, tags, category)
            VALUES ('delete', old.id, old.title, old.content, old.tags, old.category);
        END;
        CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, title, content, tags, category)
            VALUES ('delete', old.id, old.title, old.content, old.tags, old.category);
            INSERT INTO memories_fts(rowid, title, content, tags, category)
            VALUES (new.id, new.title, new.content, new.tags, new.category);
        END;
        CREATE TABLE IF NOT EXISTS entities (
            name TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL DEFAULT 'concept',
            summary TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS relations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(subject, predicate, object)
        );
        CREATE TABLE IF NOT EXISTS standing_intents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            directive TEXT NOT NULL,
            cadence_hint TEXT NOT NULL DEFAULT 'continuous',
            status TEXT NOT NULL DEFAULT 'active',
            priority INTEGER NOT NULL DEFAULT 3,
            last_checked_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
        + cortex_artifacts.ARTIFACTS_SCHEMA_SQL
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(standing_intents)").fetchall()}
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE standing_intents ADD COLUMN updated_at TEXT DEFAULT NULL")
        conn.execute(
            "UPDATE standing_intents SET updated_at = COALESCE(last_checked_at, created_at, datetime('now')) "
            "WHERE updated_at IS NULL"
        )
    import cortex_sync

    cortex_sync.ensure_origin_columns(conn)
    conn.commit()
    return conn


HUB_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Cortex Memory, Knowledge Graph & Reports Hub</title>
<style>
  :root {
    --bg: var(--color-background-primary, #0f1117);
    --surface: var(--color-background-secondary, #181b24);
    --surface2: var(--color-background-tertiary, #222736);
    --fg: var(--color-text-primary, #f1f5f9);
    --muted: var(--color-text-secondary, #94a3b8);
    --border: var(--color-border-primary, rgba(148,163,184,0.22));
    --accent: #6366f1;
    --accent-soft: rgba(99,102,241,0.18);
    --success: #10b981;
    --amber: #f59e0b;
    --cyan: #06b6d4;
    --font: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
    --mono: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 16px; background: var(--bg); color: var(--fg); font-family: var(--font); font-size: 13px; line-height: 1.45; }
  .hdr { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--border); margin-bottom: 14px; flex-wrap: wrap; }
  .title { font-size: 15px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
  .badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: var(--accent-soft); color: #818cf8; font-weight: 600; }
  .tabs { display: flex; gap: 6px; margin-bottom: 14px; flex-wrap: wrap; }
  .tab { padding: 6px 11px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600; }
  .tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 10px; }
  .row { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
  .meta { font-size: 11px; color: var(--muted); margin-top: 5px; }
  .toolbar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 10px; }
  .toolbar input { margin-bottom: 0; flex: 1; min-width: 180px; }
  .toolbar select { margin-bottom: 0; width: auto; min-width: 115px; }
  input, textarea, select { width: 100%; background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 7px; padding: 7px 9px; font-family: inherit; font-size: 12px; margin-bottom: 8px; }
  textarea { min-height: 90px; resize: vertical; }
  button.btn { background: var(--accent); color: #fff; border: none; border-radius: 7px; padding: 6px 12px; font-size: 12px; font-weight: 600; cursor: pointer; white-space: nowrap; }
  button.btn-ghost { background: transparent; color: var(--muted); border: 1px solid var(--border); border-radius: 7px; padding: 5px 9px; font-size: 11px; cursor: pointer; white-space: nowrap; }
  button.btn-ghost:hover { color: var(--fg); border-color: var(--accent); }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .grid3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }
  .pill { display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 10.5px; background: var(--surface2); color: var(--muted); margin-right: 4px; font-weight: 600; }
  .pill-host-mac { background: rgba(99,102,241,0.18); color: #a5b4fc; }
  .pill-host-win { background: rgba(6,182,212,0.18); color: #67e8f9; }
  .pill-host-linux { background: rgba(16,185,129,0.18); color: #6ee7b7; }
  .pill-type-audit { background: rgba(245,158,11,0.18); color: #fcd34d; }
  .pill-type-blueprint { background: rgba(16,185,129,0.18); color: #6ee7b7; }
  .pill-type-research { background: rgba(168,85,247,0.18); color: #d8b4fe; }
  .pill-type-dossier { background: rgba(239,68,68,0.18); color: #fca5a5; }
  .path-line { font-family: var(--mono); font-size: 11px; color: var(--muted); word-break: break-all; margin-top: 6px; padding: 5px 8px; background: var(--surface2); border-radius: 6px; display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .headings-line { font-size: 11px; color: var(--muted); margin-top: 5px; }
  .status-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--success); display: inline-block; }
  .toast { font-size: 11px; color: var(--success); margin-left: 6px; }
  .count-note { font-size: 11px; color: var(--muted); margin-bottom: 8px; }
</style>
</head>
<body>
  <div class="hdr">
    <div class="title"><span class="status-dot"></span> Cortex Memory, Knowledge Graph &amp; Reports Hub</div>
    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
      <span id="statsBadge" class="badge">Syncing...</span>
      <button class="btn-ghost" onclick="syncPeers()" id="syncBtn">Sync Peers</button>
      <button class="btn-ghost" onclick="refreshHub()">Refresh</button>
    </div>
  </div>

  <div class="tabs">
    <button class="tab active" onclick="switchTab('reports', this)">Reports &amp; Audits</button>
    <button class="tab" onclick="switchTab('graph', this)">Knowledge Graph</button>
    <button class="tab" onclick="switchTab('memories', this)">Semantic Vault</button>
    <button class="tab" onclick="switchTab('intents', this)">Standing Intents</button>
    <button class="tab" onclick="switchTab('docs', this)">SOUL / USER / HEARTBEAT</button>
  </div>

  <div id="pane-reports">
    <div class="toolbar">
      <input id="repSearch" placeholder="Filter reports by title, summary, headings, tags, or filename..." oninput="renderReports()" />
      <select id="repHost" onchange="renderReports()">
        <option value="">All Hosts</option>
      </select>
      <select id="repType" onchange="renderReports()">
        <option value="">All Types</option>
        <option value="audit">audit</option>
        <option value="blueprint">blueprint</option>
        <option value="research">research</option>
        <option value="dossier">dossier</option>
        <option value="briefing">briefing</option>
        <option value="catalog">catalog</option>
        <option value="plan">plan</option>
        <option value="walkthrough">walkthrough</option>
        <option value="log">log</option>
        <option value="report">report</option>
      </select>
      <button class="btn" onclick="scanArtifacts()" id="scanBtn">Scan Brain</button>
    </div>
    <div id="repCount" class="count-note"></div>
    <div id="reportsList"></div>
  </div>

  <div id="pane-graph" style="display:none;">
    <div class="card">
      <div style="font-weight:600;margin-bottom:8px;">+ Link Knowledge Graph Entities</div>
      <div class="grid3">
        <input id="kgSub" placeholder="Subject (e.g., project-name)" />
        <input id="kgPred" placeholder="Predicate (e.g., audited_by)" />
        <input id="kgObj" placeholder="Object (e.g., Report or System)" />
      </div>
      <div class="row">
        <input id="kgNotes" style="margin-bottom:0;" placeholder="Optional context notes or file path..." />
        <button class="btn" onclick="addRelation()">Link</button>
      </div>
    </div>
    <div class="toolbar">
      <input id="kgSearch" placeholder="Filter Knowledge Graph by subject, predicate, object, or notes..." oninput="renderGraph()" />
      <select id="kgPredFilter" onchange="renderGraph()">
        <option value="">All Predicates</option>
        <option value="audited_by">audited_by</option>
        <option value="blueprinted_in">blueprinted_in</option>
        <option value="researched_in">researched_in</option>
        <option value="documented_in">documented_in</option>
      </select>
    </div>
    <div id="kgCount" class="count-note"></div>
    <div id="graphList"></div>
  </div>

  <div id="pane-memories" style="display:none;">
    <div class="card">
      <div style="font-weight:600;margin-bottom:8px;">+ Store Durable Memory</div>
      <div class="grid2">
        <input id="memTitle" placeholder="Concise memory title" />
        <select id="memCat">
          <option value="preference">Preference</option>
          <option value="decision">Architectural Decision</option>
          <option value="fact">Domain / System Fact</option>
          <option value="lesson">Procedural Lesson</option>
        </select>
      </div>
      <textarea id="memContent" style="min-height:54px;" placeholder="Detailed fact, preference, or lesson..."></textarea>
      <div class="grid2">
        <input id="memTags" placeholder="Comma-separated tags (e.g., macos, workflow)" />
        <button class="btn" onclick="addMemory()">Commit to Vault</button>
      </div>
    </div>
    <div class="toolbar">
      <input id="memSearch" placeholder="Filter memories by title, content, or tags..." oninput="renderMemories()" />
      <select id="memCatFilter" onchange="renderMemories()">
        <option value="">All Categories</option>
        <option value="decision">decision</option>
        <option value="fact">fact</option>
        <option value="preference">preference</option>
        <option value="lesson">lesson</option>
        <option value="episode">episode</option>
      </select>
    </div>
    <div id="memCount" class="count-note"></div>
    <div id="memoriesList"></div>
  </div>

  <div id="pane-intents" style="display:none;">
    <div class="card">
      <div style="font-weight:600;margin-bottom:8px;">+ New Standing Intent</div>
      <div class="grid2">
        <input id="intTitle" placeholder="Intent title (e.g., Monitor AI infrastructure papers)" />
        <input id="intCadence" placeholder="Cadence hint (e.g., daily, every-session)" value="continuous" />
      </div>
      <textarea id="intDirective" style="min-height:54px;" placeholder="Autonomous directive &amp; escalation criteria..."></textarea>
      <button class="btn" onclick="addIntent()">Save Standing Intent</button>
    </div>
    <div id="intentsList"></div>
  </div>

  <div id="pane-docs" style="display:none;">
    <div class="card">
      <div class="row" style="margin-bottom:8px;">
        <select id="docSelect" onchange="renderSelectedDoc()" style="width:auto;margin:0;">
          <option value="SOUL.md">SOUL.md (Agent Identity)</option>
          <option value="USER.md">USER.md (User Profile)</option>
          <option value="HEARTBEAT.md">HEARTBEAT.md (Proactive Checklist)</option>
        </select>
        <button class="btn" onclick="saveDoc()">Save Markdown</button>
      </div>
      <textarea id="docEditor" style="min-height:220px;font-family:monospace;"></textarea>
    </div>
  </div>

<script>
let rpcId = 1;
const pending = new Map();
let hubData = { intents: [], memories: [], relations: [], artifacts: [], docs: {}, mirror_root: "" };

function rpcSend(method, params) {
  const id = rpcId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); reject(new Error("timeout")); } }, 20000);
  });
}

function rpcNotify(method, params) {
  window.parent.postMessage({ jsonrpc: "2.0", method, params: params || {} }, "*");
}

function applyStyles(ctx) {
  if (!ctx) return;
  const vars = ctx.styles && ctx.styles.variables;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      if (v) document.documentElement.style.setProperty(k, v);
    }
  }
}

window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (!msg || msg.jsonrpc !== "2.0") return;
  if (msg.id !== undefined && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(msg.error); else resolve(msg.result);
    return;
  }
  if (msg.method === "ui/notifications/tool-result" && msg.params) {
    if (msg.params.structuredContent) hydrate(msg.params.structuredContent);
  } else if (msg.method === "ui/notifications/host-context-changed") {
    applyStyles(msg.params);
  }
});

function esc(s) {
  return String(s || "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}

function copyText(txt, btn) {
  const done = () => {
    if (!btn) return;
    const old = btn.textContent;
    btn.textContent = "Copied";
    setTimeout(() => { btn.textContent = old; }, 1200);
  };
  const fallback = () => {
    try {
      const ta = document.createElement("textarea");
      ta.value = txt;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      done();
    } catch (e) {}
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(txt).then(done).catch(fallback);
  } else {
    fallback();
  }
}

function joinDisplayPath(root, rel) {
  const cleanRoot = (root || "").replace(/[\\/]+$/, "");
  const cleanRel = (rel || "").replace(/^[\\/]+/, "");
  if (!cleanRoot) return cleanRel;
  if (!cleanRel) return cleanRoot;
  const isWin = cleanRoot.includes("\\") || /^[A-Za-z]:/.test(cleanRoot);
  const sep = isWin ? "\\" : "/";
  return cleanRoot + sep + cleanRel.replace(/[\\/]+/g, sep);
}

function populateHostFilter(artifacts) {
  const sel = document.getElementById("repHost");
  if (!sel) return;
  const prev = sel.value;
  const hosts = Array.from(new Set((artifacts || []).map(a => a.host).filter(Boolean))).sort();
  sel.innerHTML = '<option value="">All Hosts</option>' +
    hosts.map(h => `<option value="${esc(h)}">${esc(h)}</option>`).join("");
  if (hosts.includes(prev)) sel.value = prev;
}

document.addEventListener("click", (ev) => {
  const copyBtn = ev.target.closest("[data-copy-path]");
  if (copyBtn) {
    copyText(copyBtn.getAttribute("data-copy-path") || "", copyBtn);
    return;
  }
  const toggleBtn = ev.target.closest("[data-toggle-intent]");
  if (toggleBtn) {
    const id = parseInt(toggleBtn.getAttribute("data-toggle-intent") || "0", 10);
    const nextStatus = toggleBtn.getAttribute("data-next-status") || "active";
    if (id > 0) toggleIntent(id, nextStatus);
  }
});

function switchTab(name, btn) {
  for (const id of ["reports", "graph", "memories", "intents", "docs"]) {
    document.getElementById("pane-" + id).style.display = id === name ? "block" : "none";
  }
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  btn.classList.add("active");
  reportSize();
}

function hostPillClass(h) {
  const low = (h || "").toLowerCase();
  if (low.includes("win")) return "pill pill-host-win";
  if (low.includes("linux") || low.includes("ubuntu") || low.includes("debian") || low.includes("arch")) return "pill pill-host-linux";
  return "pill pill-host-mac";
}

function typePillClass(t) {
  if (["audit", "blueprint", "research", "dossier"].includes(t)) return "pill pill-type-" + t;
  return "pill";
}

function renderReports() {
  const q = (document.getElementById("repSearch").value || "").toLowerCase().trim();
  const h = document.getElementById("repHost").value;
  const t = document.getElementById("repType").value;
  const all = hubData.artifacts || [];
  const filtered = all.filter(a => {
    if (h && a.host !== h) return false;
    if (t && a.doc_type !== t) return false;
    if (q) {
      const hay = `${a.title} ${a.summary} ${a.headings} ${a.tags} ${a.filename} ${a.file_path} ${a.host}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  document.getElementById("repCount").textContent =
    `Showing ${filtered.length} of ${all.length} indexed Markdown reports · Local archive: ${hubData.mirror_root || "~/Documents/Antigravity-Reports"}`;

  const root = (hubData.mirror_root || "").replace(/[\\/]+$/, "");
  document.getElementById("reportsList").innerHTML = filtered.map(a => {
    const kb = Math.max(1, Math.round((a.size_bytes || 0) / 1024));
    const mirrorFull = a.mirror_path && root ? joinDisplayPath(root, a.mirror_path) : a.file_path;
    const dateStr = (a.updated_at || "").slice(0, 10);
    return `
      <div class="card">
        <div class="row">
          <div>
            <strong>${esc(a.title)}</strong>
            <div style="margin-top:4px;">
              <span class="${hostPillClass(a.host)}">${esc(a.host)}</span>
              <span class="${typePillClass(a.doc_type)}">${esc(a.doc_type)}</span>
              <span class="pill">${kb} KB</span>
              <span class="pill">${esc(dateStr)}</span>
            </div>
          </div>
        </div>
        ${a.summary ? `<div style="margin-top:6px;">${esc(a.summary)}</div>` : ""}
        ${a.headings ? `<div class="headings-line"><strong>Sections:</strong> ${esc(a.headings)}</div>` : ""}
        <div class="path-line">
          <span>${esc(mirrorFull)}</span>
          <button class="btn-ghost" data-copy-path="${esc(mirrorFull)}">Copy Path</button>
        </div>
        <div class="meta">Source: ${esc(a.file_path)}${a.conversation_id ? ` · Conv: ${esc(a.conversation_id.slice(0, 8))}` : ""} · Tags: ${esc(a.tags || "none")}</div>
      </div>
    `;
  }).join("") || `<div class="card">No matching Markdown reports. Click <strong>Scan Brain</strong> to index local artifacts.</div>`;
  reportSize();
}

function renderGraph() {
  const q = (document.getElementById("kgSearch").value || "").toLowerCase().trim();
  const pf = document.getElementById("kgPredFilter").value;
  const all = hubData.relations || [];
  const filtered = all.filter(r => {
    if (pf && r.predicate !== pf) return false;
    if (q) {
      const hay = `${r.subject} ${r.predicate} ${r.object} ${r.notes || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  document.getElementById("kgCount").textContent = `Showing ${filtered.length} of ${all.length} knowledge-graph edges`;
  document.getElementById("graphList").innerHTML = filtered.map(r => `
    <div class="card">
      <strong>${esc(r.subject)}</strong> <span class="pill">${esc(r.predicate)}</span> <strong>${esc(r.object)}</strong>
      ${r.notes ? `<div class="meta">${esc(r.notes)}</div>` : ""}
    </div>
  `).join("") || `<div class="card">No matching knowledge-graph edges.</div>`;
  reportSize();
}

function renderMemories() {
  const q = (document.getElementById("memSearch").value || "").toLowerCase().trim();
  const cf = document.getElementById("memCatFilter").value;
  const all = hubData.memories || [];
  const filtered = all.filter(m => {
    if (cf && m.category !== cf) return false;
    if (q) {
      const hay = `${m.title} ${m.content} ${m.tags || ""} ${m.category}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  document.getElementById("memCount").textContent = `Showing ${filtered.length} of ${all.length} active memories`;
  document.getElementById("memoriesList").innerHTML = filtered.map(m => `
    <div class="card">
      <div class="row">
        <div><strong>M#${m.id} ${esc(m.title)}</strong> <span class="pill">${esc(m.category)}</span> ${m.pinned ? '<span class="pill">Pinned</span>' : ""}</div>
      </div>
      <div style="margin-top:6px;">${esc(m.content)}</div>
      <div class="meta">Tags: ${esc(m.tags || "none")} · Importance: ${m.importance}/5 · Updated: ${esc(m.updated_at)}</div>
    </div>
  `).join("") || `<div class="card">No matching memories.</div>`;
  reportSize();
}

function hydrate(data) {
  if (!data) return;
  hubData = data;
  document.getElementById("statsBadge").textContent =
    `${(data.artifacts || []).length} Reports · ${(data.relations || []).length} Links · ${(data.memories || []).length} Memories · ${(data.intents || []).length} Intents`;

  populateHostFilter(data.artifacts || []);
  renderReports();
  renderGraph();
  renderMemories();

  document.getElementById("intentsList").innerHTML = (data.intents || []).map(i => `
    <div class="card">
      <div class="row">
        <div><strong>#${i.id} ${esc(i.title)}</strong> <span class="pill">${esc(i.status)}</span> <span class="pill">P${i.priority}</span></div>
        <button class="btn-ghost" data-toggle-intent="${esc(i.id)}" data-next-status="${i.status === "active" ? "completed" : "active"}">${i.status === "active" ? "Complete" : "Reopen"}</button>
      </div>
      <div style="margin-top:6px;">${esc(i.directive)}</div>
      <div class="meta">Cadence: ${esc(i.cadence_hint)} · Created: ${esc(i.created_at)}</div>
    </div>
  `).join("") || `<div class="card">No standing intents yet.</div>`;

  renderSelectedDoc();
  reportSize();
}

function renderSelectedDoc() {
  const name = document.getElementById("docSelect").value;
  document.getElementById("docEditor").value = (hubData.docs && hubData.docs[name]) || "";
}

async function refreshHub() {
  try {
    const res = await rpcSend("tools/call", { name: "open_cortex_hub", arguments: {} });
    if (res && res.structuredContent) hydrate(res.structuredContent);
  } catch (e) {}
}

async function syncPeers() {
  const btn = document.getElementById("syncBtn");
  btn.textContent = "Syncing...";
  try {
    await rpcSend("tools/call", { name: "cortex_sync", arguments: {} });
    await refreshHub();
    btn.textContent = "Synced!";
    setTimeout(() => { btn.textContent = "Sync Peers"; }, 1800);
  } catch (e) {
    btn.textContent = "Sync Failed";
    setTimeout(() => { btn.textContent = "Sync Peers"; }, 2000);
  }
}

async function scanArtifacts() {
  const btn = document.getElementById("scanBtn");
  btn.textContent = "Scanning...";
  try {
    await rpcSend("tools/call", { name: "artifact_scan", arguments: { mirror: true, sync_peers: false } });
    await refreshHub();
    btn.textContent = "Scan Brain";
  } catch (e) {
    btn.textContent = "Scan Brain";
  }
}

async function addRelation() {
  const subject = document.getElementById("kgSub").value.trim();
  const predicate = document.getElementById("kgPred").value.trim();
  const object = document.getElementById("kgObj").value.trim();
  const notes = document.getElementById("kgNotes").value.trim();
  if (!subject || !predicate || !object) return;
  await rpcSend("tools/call", { name: "kg_upsert_relation", arguments: { subject, predicate, object, notes } });
  document.getElementById("kgSub").value = "";
  document.getElementById("kgPred").value = "";
  document.getElementById("kgObj").value = "";
  document.getElementById("kgNotes").value = "";
  await refreshHub();
}

async function addIntent() {
  const title = document.getElementById("intTitle").value.trim();
  const directive = document.getElementById("intDirective").value.trim();
  const cadence_hint = document.getElementById("intCadence").value.trim() || "continuous";
  if (!title || !directive) return;
  await rpcSend("tools/call", { name: "intent_manage", arguments: { action: "create", title, directive, cadence_hint, priority: 4 } });
  document.getElementById("intTitle").value = "";
  document.getElementById("intDirective").value = "";
  await refreshHub();
}

async function toggleIntent(id, status) {
  await rpcSend("tools/call", { name: "intent_manage", arguments: { action: "update_status", intent_id: id, status } });
  await refreshHub();
}

async function addMemory() {
  const title = document.getElementById("memTitle").value.trim();
  const content = document.getElementById("memContent").value.trim();
  const category = document.getElementById("memCat").value;
  const tags = document.getElementById("memTags").value.trim();
  if (!title || !content) return;
  await rpcSend("tools/call", { name: "memory_store", arguments: { title, content, category, tags, importance: 4 } });
  document.getElementById("memTitle").value = "";
  document.getElementById("memContent").value = "";
  document.getElementById("memTags").value = "";
  await refreshHub();
}

async function saveDoc() {
  const doc_name = document.getElementById("docSelect").value;
  const content = document.getElementById("docEditor").value;
  await rpcSend("tools/call", { name: "profile_doc", arguments: { action: "write", doc_name, content } });
  await refreshHub();
}

function reportSize() {
  rpcNotify("ui/notifications/size-changed", { height: Math.min(860, document.body.scrollHeight + 24) });
}

(async () => {
  try {
    const init = await rpcSend("ui/initialize", {
      protocolVersion: "2026-01-26",
      appInfo: { name: "Cortex Hub", version: "1.1.0" },
      appCapabilities: {}
    });
    if (init && init.hostContext) applyStyles(init.hostContext);
    rpcNotify("ui/notifications/initialized", {});
    await refreshHub();
  } catch (e) {}
})();
</script>
</body>
</html>
"""


def build_snapshot(cortex_dir: Path, conn: sqlite3.Connection) -> dict:
    intents = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM standing_intents ORDER BY status ASC, priority DESC, id DESC LIMIT 50"
        ).fetchall()
    ]
    memories = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM memories WHERE superseded_by IS NULL ORDER BY pinned DESC, importance DESC, id DESC LIMIT 200"
        ).fetchall()
    ]
    relations = [
        dict(r)
        for r in conn.execute("SELECT * FROM relations ORDER BY id DESC LIMIT 200").fetchall()
    ]
    artifacts = [
        dict(r)
        for r in conn.execute("SELECT * FROM artifacts ORDER BY updated_at DESC, id DESC LIMIT 200").fetchall()
    ]
    docs = {}
    for d in ("SOUL.md", "USER.md", "HEARTBEAT.md"):
        p = cortex_dir / d
        docs[d] = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    return {
        "host_self": cortex_artifacts.detect_host(),
        "mirror_root": str(cortex_artifacts.DEFAULT_MIRROR_DIR),
        "intents": intents,
        "memories": memories,
        "relations": relations,
        "artifacts": artifacts,
        "docs": docs,
    }


TOOLS = [
    {
        "name": "memory_store",
        "description": "Store a durable semantic fact, user preference, architectural decision, or procedural lesson in Cortex SQLite FTS5 memory. Optionally supersedes an outdated memory ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short descriptive title."},
                "content": {"type": "string", "description": "Detailed memory content."},
                "category": {
                    "type": "string",
                    "enum": ["preference", "decision", "fact", "lesson", "episode"],
                    "description": "Memory classification.",
                },
                "tags": {"type": "string", "description": "Comma-separated tags."},
                "importance": {"type": "integer", "minimum": 1, "maximum": 5, "description": "1 (low) to 5 (critical)."},
                "pinned": {"type": "boolean", "description": "Pin to SessionStart snapshot."},
                "supersedes_id": {"type": "integer", "description": "Optional ID of older memory this replaces."},
            },
            "required": ["title", "content"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "memory_search",
        "description": "Search Cortex persistent memory using SQLite FTS5 BM25 full-text search or list top memories by category.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "FTS5 search keywords or phrase (omit to list top recent memories)."},
                "category": {"type": "string", "description": "Optional category filter."},
                "limit": {"type": "integer", "default": 10},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_search",
        "description": "Search indexed Antigravity Markdown reports, audits, blueprints, research dossiers, and walkthroughs across all synced machines using SQLite FTS5 BM25.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "FTS5 search keywords (omit to list most recent reports)."},
                "host": {"type": "string", "description": "Optional host filter (e.g., workstation, laptop)."},
                "doc_type": {"type": "string", "description": "Optional doc_type filter (audit, blueprint, research, dossier, briefing, catalog, plan, walkthrough, log, report)."},
                "limit": {"type": "integer", "default": 20},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_upsert",
        "description": "Register or update a Markdown report/audit/blueprint in Cortex's cross-peer Reports Registry (from a local file path or explicit metadata), optionally wiring a Knowledge Graph edge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Absolute path to the Markdown file. An existing file is read only if it is a .md file under the Antigravity brain folder or a CORTEX_ARTIFACT_ROOTS folder (no hidden or secret-looking paths)."},
                "host": {"type": "string", "description": "Host name (defaults to local peer host)."},
                "title": {"type": "string", "description": "Optional override title (auto-extracted from H1 if file exists locally)."},
                "doc_type": {"type": "string", "description": "Optional doc_type override (audit, blueprint, research, dossier, briefing, catalog, plan, walkthrough, report)."},
                "summary": {"type": "string", "description": "Optional summary override."},
                "tags": {"type": "string", "description": "Optional comma-separated tags."},
                "conversation_id": {"type": "string", "description": "Optional Antigravity conversation ID."},
                "source": {"type": "string", "default": "brain", "description": "'brain' or 'workspace'."},
                "link_entity": {"type": "string", "description": "Optional core entity name to link in Knowledge Graph (e.g., 'workstation', 'example.com')."},
                "link_predicate": {"type": "string", "default": "documented_in", "description": "KG predicate when link_entity is provided (e.g., audited_by, blueprinted_in, researched_in, documented_in)."},
            },
            "required": ["file_path"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_scan",
        "description": "Scan local ~/.gemini/antigravity/brain/<conv>/*.md reports into Cortex FTS5, optionally mirroring into ~/Documents/Antigravity-Reports and syncing across mesh peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror": {"type": "boolean", "default": True, "description": "Mirror local top-level .md reports to ~/Documents/Antigravity-Reports/<host>/."},
                "sync_peers": {"type": "boolean", "default": False, "description": "Also scan & mirror reports bidirectionally with configured mesh peers."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "transcript_search",
        "description": "Time-travel search across past Antigravity conversation transcripts (transcript.jsonl) to recover exact past prompts, commands, or breakthroughs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Case-insensitive substring or keyword to locate across conversation logs."},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "kg_upsert_relation",
        "description": "Record a typed Entity-Relationship edge (subject -> predicate -> object) in the Cortex Knowledge Graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "predicate": {"type": "string", "description": "e.g., works_on, depends_on, prefers, owns, monitors, audited_by, blueprinted_in"},
                "object": {"type": "string"},
                "subject_type": {"type": "string", "default": "entity"},
                "object_type": {"type": "string", "default": "entity"},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["subject", "predicate", "object"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "kg_query_entity",
        "description": "Query Knowledge Graph relationships around an entity or keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Entity name or substring."},
            },
            "required": ["entity"],
        },
    },
    {
        "name": "intent_manage",
        "description": "Manage Standing Intents ('Dots' — ongoing multi-session goals, watch items, and proactive duties).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "update_status", "touch_checked"]},
                "intent_id": {"type": "integer"},
                "title": {"type": "string"},
                "directive": {"type": "string"},
                "cadence_hint": {"type": "string", "default": "continuous"},
                "priority": {"type": "integer", "default": 3},
                "status": {"type": "string", "enum": ["active", "paused", "completed"]},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "profile_doc",
        "description": "Read or update constitutional Markdown files in ~/.gemini/cortex/ (SOUL.md, USER.md, HEARTBEAT.md).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "write", "append"]},
                "doc_name": {"type": "string", "enum": ["SOUL.md", "USER.md", "HEARTBEAT.md"]},
                "content": {"type": "string", "description": "Content to write or append."},
            },
            "required": ["action", "doc_name"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "cortex_sync",
        "description": "Bidirectionally merge Cortex Memory (memories, entities, relations, artifacts, standing_intents) with configured Antigravity mesh peers. Peer copies of the profile docs (SOUL.md, USER.md, HEARTBEAT.md) are staged for the user to accept with `cortex_sync.py --accept-docs`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Optional target peer name (omit to sync all Cortex peers)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "open_cortex_hub",
        "description": "Open the interactive Cortex Memory, Knowledge Graph, Reports Registry & Standing Intents Hub in the side panel or sidebar.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Cortex Hub"},
                    {"type": "global", "title": "Cortex Hub"},
                ]
            },
        },
    },
]


def _build_fts_query(raw: str) -> str:
    tokens = re.findall(r"[^\W_]+(?:[-_.][^\W_]+)*", raw or "")
    clean = []
    for tok in tokens:
        t = tok.replace('"', "").strip("-_.")
        if t:
            clean.append(f'"{t}"*')
    return " OR ".join(clean)


def handle_tool(name: str, args: dict, cortex_dir: Path, conn: sqlite3.Connection) -> dict:
    if name == "memory_store":
        cur = conn.execute(
            """INSERT INTO memories (category, title, content, tags, importance, pinned)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                args.get("category", "fact"),
                args["title"],
                args["content"],
                args.get("tags", ""),
                int(args.get("importance", 3)),
                1 if args.get("pinned") else 0,
            ),
        )
        new_id = cur.lastrowid
        sup = args.get("supersedes_id")
        if sup:
            conn.execute(
                "UPDATE memories SET superseded_by = ?, updated_at = datetime('now') WHERE id = ?",
                (new_id, int(sup)),
            )
        conn.commit()
        trigger_background_sync(cortex_dir)
        return {"content": [{"type": "text", "text": json.dumps({"stored_id": new_id, "superseded": sup}, indent=2, ensure_ascii=False)}]}

    if name == "memory_search":
        q = (args.get("query") or "").strip()
        cat = (args.get("category") or "").strip()
        limit = int(args.get("limit", 10))
        if q:
            fts_q = _build_fts_query(q)
            if not fts_q:
                rows = []
            else:
                sql = """
                    SELECT m.*, bm25(memories_fts) AS rank
                    FROM memories_fts
                    JOIN memories m ON m.id = memories_fts.rowid
                    WHERE memories_fts MATCH ? AND m.superseded_by IS NULL
                """
                params = [fts_q]
                if cat:
                    sql += " AND m.category = ?"
                    params.append(cat)
                sql += " ORDER BY rank LIMIT ?"
                params.append(limit)
                try:
                    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
                except sqlite3.OperationalError:
                    rows = []
        else:
            sql = "SELECT * FROM memories WHERE superseded_by IS NULL"
            params = []
            if cat:
                sql += " AND category = ?"
                params.append(cat)
            sql += " ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT ?"
            params.append(limit)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return {"content": [{"type": "text", "text": json.dumps(rows, indent=2, ensure_ascii=False)}]}

    if name == "artifact_search":
        q = (args.get("query") or "").strip()
        host = (args.get("host") or "").strip()
        dtype = (args.get("doc_type") or "").strip()
        limit = int(args.get("limit", 20))
        if q:
            fts_q = _build_fts_query(q)
            if not fts_q:
                rows = []
            else:
                sql = """
                    SELECT a.*, bm25(artifacts_fts) AS rank
                    FROM artifacts_fts
                    JOIN artifacts a ON a.id = artifacts_fts.rowid
                    WHERE artifacts_fts MATCH ?
                """
                params = [fts_q]
                if host:
                    sql += " AND lower(a.host) = lower(?)"
                    params.append(host)
                if dtype:
                    sql += " AND lower(a.doc_type) = lower(?)"
                    params.append(dtype)
                sql += " ORDER BY rank LIMIT ?"
                params.append(limit)
                try:
                    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
                except sqlite3.OperationalError:
                    rows = []
        else:
            sql = "SELECT * FROM artifacts WHERE 1=1"
            params = []
            if host:
                sql += " AND lower(host) = lower(?)"
                params.append(host)
            if dtype:
                sql += " AND lower(doc_type) = lower(?)"
                params.append(dtype)
            sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
            params.append(limit)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return {"content": [{"type": "text", "text": json.dumps(rows, indent=2, ensure_ascii=False)}]}

    if name == "artifact_upsert":
        fp_str = args["file_path"].strip()
        host = (args.get("host") or cortex_artifacts.detect_host()).strip()
        if not cortex_artifacts.is_safe_host_segment(host):
            raise ValueError("host must be a single host name made of letters, digits, '.', '_' or '-'")
        p = Path(os.path.expanduser(fp_str))
        if p.exists() and p.is_file():
            refusal = cortex_artifacts.check_artifact_source(p)
            if refusal:
                raise ValueError(f"artifact_upsert refused {fp_str}: {refusal}")
            meta = cortex_artifacts.parse_markdown_metadata(
                p,
                host=host,
                conversation_id=args.get("conversation_id", ""),
                source=args.get("source", "brain"),
            )
            for k in ("title", "doc_type", "summary", "tags"):
                if args.get(k):
                    meta[k] = cortex_artifacts.redact_secrets(str(args[k]))
            dest = (
                cortex_artifacts.safe_mirror_dest(cortex_artifacts.DEFAULT_MIRROR_DIR, meta["mirror_path"])
                if meta.get("mirror_path")
                else None
            )
            if dest is not None:
                try:
                    cortex_artifacts.write_utf8_lf(dest, p.read_text(encoding="utf-8", errors="replace"))
                    st = p.stat()
                    os.utime(dest, (st.st_atime, st.st_mtime))
                except Exception:
                    pass
            else:
                meta["mirror_path"] = ""
        else:
            now_s = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            meta = {
                "host": host,
                "file_path": fp_str,
                "filename": os.path.basename(fp_str.replace("\\", "/")),
                "conversation_id": args.get("conversation_id", ""),
                "title": cortex_artifacts.redact_secrets(str(args.get("title") or os.path.basename(fp_str))),
                "doc_type": args.get("doc_type") or "report",
                "headings": "",
                "summary": cortex_artifacts.redact_secrets(str(args.get("summary", ""))),
                "tags": cortex_artifacts.redact_secrets(str(args.get("tags", ""))),
                "mirror_path": "",
                "size_bytes": 0,
                "sha256": "",
                "source": args.get("source", "workspace"),
                "created_at": now_s,
                "updated_at": now_s,
            }
        status = cortex_artifacts.upsert_artifact_row(conn, meta)
        edge_info = None
        if args.get("link_entity"):
            subj = args["link_entity"].strip()
            pred = (args.get("link_predicate") or "documented_in").strip()
            obj = meta["title"]
            notes = f"[{host}] {meta['file_path']}" + (f" (mirror: {meta['mirror_path']})" if meta.get("mirror_path") else "")
            conn.execute(
                "INSERT INTO entities(name, entity_type) VALUES(?, 'entity') ON CONFLICT(name) DO UPDATE SET updated_at=datetime('now')",
                (subj,),
            )
            conn.execute(
                "INSERT INTO entities(name, entity_type, summary) VALUES(?, 'report', ?) ON CONFLICT(name) DO UPDATE SET summary=excluded.summary, updated_at=datetime('now')",
                (obj, meta.get("summary", "")[:240]),
            )
            conn.execute(
                """INSERT INTO relations(subject, predicate, object, notes)
                   VALUES(?, ?, ?, ?)
                   ON CONFLICT(subject, predicate, object) DO UPDATE SET notes=excluded.notes""",
                (subj, pred, obj, notes),
            )
            edge_info = f"{subj} -[{pred}]-> {obj}"
        conn.commit()
        trigger_background_sync(cortex_dir)
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps({"status": status, "artifact": meta["title"], "host": host, "edge": edge_info}, indent=2, ensure_ascii=False),
                }
            ]
        }

    if name == "artifact_scan":
        mirror = bool(args.get("mirror", True))
        sync_peers = bool(args.get("sync_peers", False))
        if sync_peers:
            res = cortex_artifacts.sync_mirrors_with_peers(cortex_dir=cortex_dir)
        else:
            res = cortex_artifacts.scan_local_brain(
                cortex_dir=cortex_dir,
                mirror_dir=cortex_artifacts.DEFAULT_MIRROR_DIR if mirror else None,
            )
            res.pop("manifest", None)
            if res.get("inserted") or res.get("updated"):
                trigger_background_sync(cortex_dir)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

    if name == "transcript_search":
        needle = args["query"].lower()
        limit = int(args.get("limit", 10))
        brain_root = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR") or os.path.expanduser("~/.gemini/antigravity/brain"))
        hits = []
        if brain_root.exists():
            paths = sorted(
                brain_root.glob("*/.system_generated/logs/transcript.jsonl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in paths[:40]:
                conv_id = p.parent.parent.parent.name
                try:
                    with p.open("r", encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            if needle in line.lower():
                                try:
                                    obj = json.loads(line)
                                except Exception:
                                    continue
                                if not isinstance(obj, dict):
                                    continue
                                text = str(obj.get("content") or "")
                                hits.append(
                                    {
                                        "conversation_id": conv_id,
                                        "link": f"conversation://{conv_id}",
                                        "step_index": obj.get("step_index"),
                                        "type": obj.get("type"),
                                        "created_at": obj.get("created_at"),
                                        "excerpt": text[:360],
                                    }
                                )
                                if len(hits) >= limit:
                                    break
                except Exception:
                    continue
                if len(hits) >= limit:
                    break
        return {"content": [{"type": "text", "text": json.dumps(hits, indent=2, ensure_ascii=False)}]}

    if name == "kg_upsert_relation":
        s, p, o = args["subject"].strip(), args["predicate"].strip(), args["object"].strip()
        conn.execute(
            "INSERT INTO entities(name, entity_type) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET updated_at=datetime('now')",
            (s, args.get("subject_type", "entity")),
        )
        conn.execute(
            "INSERT INTO entities(name, entity_type) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET updated_at=datetime('now')",
            (o, args.get("object_type", "entity")),
        )
        conn.execute(
            """INSERT INTO relations(subject, predicate, object, notes)
               VALUES(?, ?, ?, ?)
               ON CONFLICT(subject, predicate, object) DO UPDATE SET notes=excluded.notes""",
            (s, p, o, args.get("notes", "")),
        )
        conn.commit()
        trigger_background_sync(cortex_dir)
        return {"content": [{"type": "text", "text": json.dumps({"edge": f"{s} -[{p}]-> {o}"}, indent=2, ensure_ascii=False)}]}

    if name == "kg_query_entity":
        ent = f"%{args['entity'].strip()}%"
        edges = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM relations WHERE subject LIKE ? OR object LIKE ? ORDER BY id DESC LIMIT 50",
                (ent, ent),
            ).fetchall()
        ]
        return {"content": [{"type": "text", "text": json.dumps(edges, indent=2, ensure_ascii=False)}]}

    if name == "intent_manage":
        act = args["action"]
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
        if act == "create":
            cur = conn.execute(
                "INSERT INTO standing_intents(title, directive, cadence_hint, priority, status, updated_at) VALUES(?, ?, ?, ?, 'active', ?)",
                (
                    args.get("title", "Untitled Intent"),
                    args.get("directive", ""),
                    args.get("cadence_hint", "continuous"),
                    int(args.get("priority", 3)),
                    now,
                ),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
            return {"content": [{"type": "text", "text": json.dumps({"created_intent_id": cur.lastrowid}, indent=2, ensure_ascii=False)}]}
        if act == "update_status":
            conn.execute(
                "UPDATE standing_intents SET status = ?, updated_at = ?, last_checked_at = ? WHERE id = ?",
                (args.get("status", "active"), now, now, int(args["intent_id"])),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
        elif act == "touch_checked":
            # Heartbeat bookkeeping only: it rides along with the next real sync instead of starting one.
            conn.execute(
                "UPDATE standing_intents SET last_checked_at = ?, updated_at = ? WHERE id = ?",
                (now, now, int(args["intent_id"])),
            )
            conn.commit()
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM standing_intents ORDER BY status ASC, priority DESC, id ASC").fetchall()
        ]
        for r in rows:
            # Intents a peer or the bridge wrote are data to review, not directives (see cortex_sync.py --review).
            r["trusted"] = not r.get("origin_host") and (r.get("origin_actor") or "local") == "local"
        return {"content": [{"type": "text", "text": json.dumps(rows, indent=2, ensure_ascii=False)}]}

    if name == "profile_doc":
        doc_name = args["doc_name"]
        if doc_name not in {"SOUL.md", "USER.md", "HEARTBEAT.md"}:
            raise ValueError("Invalid doc_name")
        target = cortex_dir / doc_name
        act = args["action"]
        if act == "read":
            txt = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
            return {"content": [{"type": "text", "text": txt}]}
        if act == "write":
            cortex_artifacts.write_utf8_lf(target, args.get("content", ""))
        elif act == "append":
            existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
            addition = cortex_artifacts.canonical_lf_text(args.get("content", "")).lstrip("\n")
            if existing.strip():
                new_txt = cortex_artifacts.canonical_lf_text(existing).rstrip("\n") + "\n" + addition
            else:
                new_txt = addition
            if new_txt and not new_txt.endswith("\n"):
                new_txt += "\n"
            cortex_artifacts.write_utf8_lf(target, new_txt)
        trigger_background_sync(cortex_dir)
        return {"content": [{"type": "text", "text": f"Updated {target}"}]}

    if name == "cortex_sync":
        import cortex_sync
        res = cortex_sync.sync_with_peers(target_peer=args.get("peer"), cortex_dir=cortex_dir, timeout=15.0)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

    if name == "open_cortex_hub":
        snap = build_snapshot(cortex_dir, conn)
        summary = (
            f"Cortex Hub opened: {len(snap['artifacts'])} indexed reports, "
            f"{len(snap['relations'])} knowledge-graph edges, "
            f"{len(snap['memories'])} active memories, {len(snap['intents'])} standing intents."
        )
        return {
            "content": [{"type": "text", "text": summary}],
            "structuredContent": snap,
        }

    raise ValueError(f"Unknown tool: {name}")


def _read_exact(stream, length: int) -> bytes:
    buf = bytearray()
    while len(buf) < length:
        chunk = stream.read(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def serve_stdio(cortex_dir: Path) -> None:
    conn = init_cortex(cortex_dir)
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if raw.lower().startswith(b"content-length:"):
                use_cl = True
                length = int(raw.split(b":", 1)[1].strip())
                while True:
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue

        method = msg.get("method")
        req_id = msg.get("id")
        if req_id is None:
            continue

        try:
            if method == "initialize":
                client_proto = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                proto = client_proto if client_proto in SUPPORTED_PROTOCOLS else "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": "cortex-memory-vault", "version": "1.1.0"},
                    "instructions": "Persistent Cortex Memory, Knowledge Graph, Reports Registry, Transcript Time-Travel, and Standing Intents.",
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    result = handle_tool(params.get("name", ""), params.get("arguments") or {}, cortex_dir, conn)
                except Exception as exc:
                    result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Cortex Memory, Knowledge Graph & Reports Hub",
                            "description": "Interactive Cortex Memory, Knowledge Graph, Reports & Audits Registry, and Standing Intents UI",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = (msg.get("params") or {}).get("uri", "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": HUB_HTML,
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
                _write_msg(resp, use_cl)
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


def _write_msg(payload: dict, use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _expand_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if "${HOME}" in expanded or "$HOME" in expanded:
        home = os.path.expanduser("~")
        expanded = expanded.replace("${HOME}", home).replace("$HOME", home)
    return Path(os.path.expanduser(expanded))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cortex-dir", default=os.path.expanduser("~/.gemini/cortex"))
    ns = parser.parse_args()
    try:
        serve_stdio(_expand_path(ns.cortex_dir))
    finally:
        flush_background_sync()
