#!/usr/bin/env python3
"""
Life OS Localhost Plaid Link & OAuth Companion Bridge (127.0.0.1 only).

Provides a zero-dependency, session-authenticated local browser UI for:
1. Securely entering & verifying Plaid API keys locally (never exposed to LLM chat).
2. Pre-flight institution capability check (Robinhood, Chime, Venmo, PayPal — 0 Trial slots used).
3. Launching official Plaid Link v2 SDK in your real Chrome/desktop browser
   (full 1Password autofill, passkeys, and native OAuth popup flow for Robinhood & Chime).
4. Supporting Update Mode (re-auth) without consuming a new 10-item Trial slot.
5. Exchanging public_token -> access_token strictly on localhost and immediately syncing
   balances, transactions, recurring streams, liabilities & Robinhood holdings into life_os.db.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_finance as lf  # noqa: E402
from private_files import private_file  # noqa: E402

DEFAULT_PORT = 18765
SESSION_TTL_SEC = 1800

_SERVER_LOCK = threading.Lock()
_SERVER_INSTANCE: Optional["PlaidLinkBridge"] = None


BRIDGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Life — Plaid Financial Connect</title>
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
<style>
  :root {
    --bg: #0b0f17; --surface: #121826; --surface2: #1a2234; --fg: #f1f5f9;
    --muted: #94a3b8; --border: rgba(148,163,184,0.22); --accent: #6366f1;
    --ok: #10b981; --warn: #f59e0b; --danger: #ef4444; --sky: #38bdf8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 24px; background: var(--bg); color: var(--fg);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif;
    font-size: 14px; line-height: 1.5;
  }
  .wrap { max-width: 820px; margin: 0 auto; }
  .hdr { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 18px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
  .title { font-size: 20px; font-weight: 800; display: flex; align-items: center; gap: 10px; }
  .chip { font-size: 11.5px; font-weight: 700; padding: 3px 10px; border-radius: 999px; background: var(--surface2); border: 1px solid var(--border); color: var(--muted); }
  .chip.ok { background: rgba(16,185,129,0.16); color: #6ee7b7; border-color: rgba(16,185,129,0.45); }
  .chip.warn { background: rgba(245,158,11,0.16); color: #fcd34d; border-color: rgba(245,158,11,0.45); }
  .chip.accent { background: rgba(99,102,241,0.18); color: #c7d2fe; border-color: rgba(99,102,241,0.45); }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 14px; }
  .card h2 { margin: 0 0 6px; font-size: 15px; font-weight: 800; }
  .muted { color: var(--muted); font-size: 12.8px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; margin-top: 12px; }
  label { display: block; font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--muted); margin-bottom: 4px; }
  input, select {
    width: 100%; padding: 8px 11px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--surface2); color: var(--fg); font-family: inherit; font-size: 13px;
  }
  input:focus, select:focus { outline: none; border-color: var(--accent); }
  button {
    font-family: inherit; font-size: 13px; font-weight: 700; border-radius: 8px;
    padding: 9px 14px; cursor: pointer; border: 1px solid var(--border);
    background: var(--surface2); color: var(--fg); transition: filter 0.12s;
    display: inline-flex; align-items: center; gap: 6px;
  }
  button:hover { filter: brightness(1.12); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn-ok { background: linear-gradient(135deg, #059669, #0d9488); border-color: rgba(16,185,129,0.7); color: #fff; }
  .btn-warn { background: rgba(245,158,11,0.18); border-color: rgba(245,158,11,0.5); color: #fcd34d; }
  .btn-row { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
  .log {
    margin-top: 12px; padding: 11px 13px; border-radius: 9px; background: #070b12;
    border: 1px solid var(--border); font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 12px; max-height: 240px; overflow-y: auto; white-space: pre-wrap; color: #cbd5e1;
  }
  .inst-row {
    display: flex; justify-content: space-between; align-items: center; gap: 10px;
    padding: 8px 10px; border-radius: 8px; background: var(--surface2);
    border: 1px solid var(--border); margin-top: 7px; flex-wrap: wrap;
  }
  .pill { font-size: 10.8px; font-weight: 700; padding: 2px 7px; border-radius: 999px; background: var(--bg); border: 1px solid var(--border); color: var(--muted); }
  .pill.ok { color: #6ee7b7; border-color: rgba(16,185,129,0.4); }
  .pill.accent { color: #c7d2fe; border-color: rgba(99,102,241,0.4); }
  .banner { padding: 10px 13px; border-radius: 9px; margin-bottom: 12px; font-size: 12.8px; }
  .banner.warn { background: rgba(245,158,11,0.13); border: 1px solid rgba(245,158,11,0.45); color: #fde68a; }
  .banner.ok { background: rgba(16,185,129,0.13); border: 1px solid rgba(16,185,129,0.45); color: #a7f3d0; }
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <div class="title">💰 Life — Plaid Financial Connect</div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;" id="statusChips">
      <span class="chip">Loading...</span>
    </div>
  </div>

  <div class="banner warn">
    <strong>🛡️ Plaid Trial Plan Guard:</strong> Free Trial includes <strong>10 lifetime Production Items</strong> (deleting an Item does NOT restore a slot).
    Use <strong>Pre-Flight Search</strong> below (0 slots) first, link each institution once with multi-product consent, and always use <strong>Re-Auth (Update Mode)</strong> if a bank ever needs re-login.
  </div>

  <div class="card" id="setupCard">
    <h2>1. Local Plaid Credentials (Saved strictly to ~/.config/life-os/plaid_secrets.json)</h2>
    <div class="muted">Paste from <a href="https://dashboard.plaid.com/developers/keys" target="_blank" style="color:var(--sky);">dashboard.plaid.com/developers/keys</a>. Secrets stay strictly on <code>127.0.0.1</code> and are never written to git or <code>life_os.db</code>.</div>
    <div class="grid">
      <div>
        <label>Environment</label>
        <select id="cfgEnv">
          <option value="production" selected>Production (Free Trial · 10 Live Items)</option>
          <option value="sandbox">Sandbox (Free Mock Testing)</option>
        </select>
      </div>
      <div>
        <label>client_id</label>
        <input type="text" id="cfgClientId" placeholder="e.g., 674b..." autocomplete="off" />
      </div>
      <div>
        <label>Production Secret</label>
        <input type="password" id="cfgProdSecret" placeholder="Paste Production secret..." autocomplete="off" />
      </div>
      <div>
        <label>Sandbox Secret (Optional)</label>
        <input type="password" id="cfgSandboxSecret" placeholder="Optional Sandbox secret..." autocomplete="off" />
      </div>
    </div>
    <div class="btn-row">
      <button class="btn-primary" onclick="saveKeys(false)">💾 Save &amp; Verify Keys</button>
      <button class="btn-ok" onclick="saveKeys(true)">🔐 Save + Backup to 1Password Bot</button>
    </div>
  </div>

  <div class="card" id="connectCard">
    <h2>2. Connect Your Financial Institutions (Plaid Link OAuth)</h2>
    <div class="muted">Click a preset below to open Plaid Link in your browser with full 1Password &amp; passkey support. Connecting automatically syncs balances, 24 months of transactions, recurring bills, credit card due dates, and full Robinhood holdings/trades into Life OS.</div>
    <div class="btn-row">
      <button class="btn-ok" id="btnLinkRh" onclick="launchPlaidLink('robinhood_investing')">📈 Connect Robinhood (Investing + Cash + Card)</button>
      <button class="btn-primary" id="btnLinkBank" onclick="launchPlaidLink('bank_wallet_card')">🏦 Connect Bank / Wallet / Card (Chime, Venmo, PayPal, RH Banking)</button>
      <button class="btn-warn" id="btnLinkLiab" onclick="launchPlaidLink('liabilities_card')">💳 Credit Card / Liabilities Only</button>
    </div>
    <div id="connectedList" style="margin-top:12px;"></div>
  </div>

  <div class="card">
    <h2>3. Pre-Flight Institution Checker (0 Trial Slots Used)</h2>
    <div class="muted">Verify exact Plaid coverage for Robinhood, Chime, Venmo, PayPal, or any bank BEFORE linking.</div>
    <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap;">
      <input type="text" id="searchQ" placeholder="Search institution (e.g. Robinhood, Chime, Venmo, PayPal)..." style="flex:1;min-width:220px;" onkeydown="if(event.key==='Enter') runInstSearch()" />
      <button class="btn-primary" onclick="runInstSearch()">🔍 Search</button>
      <button onclick="quickPreflight()">⚡ Check All 4 (Robinhood, Chime, Venmo, PayPal)</button>
    </div>
    <div id="searchResults"></div>
  </div>

  <div class="card">
    <h2>Activity Log</h2>
    <div class="log" id="logBox">Ready on 127.0.0.1.</div>
  </div>
</div>

<script>
const PARAMS = new URLSearchParams(window.location.search);
const SESSION = PARAMS.get("session") || "";
const AUTO_TOKEN = __INITIAL_LINK_TOKEN__;
const AUTO_ENV = __INITIAL_ENV__;
const AUTO_UPDATE_ITEM = __INITIAL_UPDATE_ITEM__;

function log(msg) {
  const box = document.getElementById("logBox");
  const ts = new Date().toLocaleTimeString();
  box.textContent = `[${ts}] ${msg}\\n` + box.textContent;
}

async function api(path, body) {
  const res = await fetch(path + "?session=" + encodeURIComponent(SESSION), {
    method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok || data.error) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

async function refreshStatus() {
  try {
    const st = await api("/api/status");
    const c = st.config || {};
    document.getElementById("cfgEnv").value = c.env || "production";
    const chips = [];
    chips.push(`<span class="chip ${c.configured ? 'ok' : 'warn'}">${c.configured ? '✅ Plaid Connected (' + c.client_id_masked + ')' : '⚠️ Keys Needed'}</span>`);
    chips.push(`<span class="chip accent">${(c.env || 'production').toUpperCase()}</span>`);
    chips.push(`<span class="chip ${c.trial_slots_used >= 8 ? 'warn' : ''}">Trial Slots: ${c.trial_slots_used || 0} / ${c.trial_slots_cap || 10}</span>`);
    document.getElementById("statusChips").innerHTML = chips.join("");

    const items = st.items || [];
    const listEl = document.getElementById("connectedList");
    if (items.length) {
      listEl.innerHTML = `<div class="muted" style="margin-bottom:4px;"><strong>Connected Institutions (${items.length}):</strong></div>` + items.map(it => `
        <div class="inst-row">
          <div>
            <strong>${esc(it.institution_name || it.item_id)}</strong>
            <span class="pill ${it.status === 'active' ? 'ok' : ''}">${esc(it.status)}</span>
            <span class="pill accent">${esc(it.env)}</span>
            <div class="muted">${esc((it.products || []).join(", ")) || "syncing"} · last sync: ${esc(it.last_sync_at || "pending")}</div>
          </div>
          <div style="display:flex;gap:6px;">
            <button data-item="${esc(it.item_id)}" onclick="reauthItem(this.dataset.item)">🔄 Re-Auth (0 Slots)</button>
            <button data-item="${esc(it.item_id)}" onclick="syncOne(this.dataset.item)">↻ Sync Now</button>
          </div>
        </div>
      `).join("");
    } else {
      listEl.innerHTML = `<div class="muted" style="margin-top:8px;">No institutions linked yet. Connect Robinhood or Chime above!</div>`;
    }
  } catch (e) {
    log("Status error: " + e.message);
  }
}

function esc(s) {
  return String(s == null ? "" : s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

async function saveKeys(backupOp) {
  try {
    log("Validating & saving Plaid credentials locally...");
    const res = await api("/api/configure", {
      env: document.getElementById("cfgEnv").value,
      client_id: document.getElementById("cfgClientId").value.trim(),
      production_secret: document.getElementById("cfgProdSecret").value.trim(),
      sandbox_secret: document.getElementById("cfgSandboxSecret").value.trim(),
      backup_1password: !!backupOp,
    });
    document.getElementById("cfgProdSecret").value = "";
    document.getElementById("cfgSandboxSecret").value = "";
    if (res.validation && res.validation.ok) {
      log(`✅ Verified! Plaid ${res.validation.env.toUpperCase()} reachable (${res.validation.total_us_institutions} US institutions available).`);
    } else {
      log("⚠️ Saved, validation response: " + JSON.stringify(res.validation));
    }
    if (res.onepassword_backup) {
      log("1Password backup: " + JSON.stringify(res.onepassword_backup));
    }
    await refreshStatus();
  } catch (e) {
    log("❌ Save keys failed: " + e.message);
  }
}

function openPlaidWidget(linkToken, envName, updateItemId) {
  if (typeof Plaid === "undefined") {
    log("❌ Plaid Link JS failed to load from cdn.plaid.com. Check internet connection.");
    return;
  }
  const opts = {
    token: linkToken,
    onSuccess: async (public_token, metadata) => {
      const inst = (metadata && metadata.institution) || {};
      log(`✅ OAuth succeeded for ${inst.name || updateItemId || "institution"}! Exchanging token & running full initial sync...`);
      try {
        if (updateItemId) {
          const sr = await api("/api/sync", { item_id: updateItemId });
          log(`✅ Re-authenticated & synced ${updateItemId}: ` + JSON.stringify(sr.items || sr));
        } else {
          const ex = await api("/api/exchange", {
            public_token,
            env: envName,
            institution_id: inst.institution_id || "",
            institution_name: inst.name || "",
          });
          const s = ex.sync || {};
          log(`🎉 Connected ${ex.institution_name}! Accounts: ${s.accounts || 0}, Txns: ${s.tx_added || 0}, Holdings: ${s.holdings || 0}, Inv Txns: ${s.inv_txns || 0}, Recurring: ${s.recurring || 0}. Return to Life OS Money tab!`);
        }
        await refreshStatus();
      } catch (e) {
        log("❌ Exchange/Sync error: " + e.message);
      }
    },
    onExit: (err, metadata) => {
      if (err) {
        log("⚠️ Plaid Link exited with error: " + (err.display_message || err.error_message || err.error_code));
      } else {
        log("Plaid Link closed.");
      }
    },
  };
  if (PARAMS.get("oauth_state_id")) {
    opts.receivedRedirectUri = window.location.href;
  }
  const handler = Plaid.create(opts);
  handler.open();
}

async function launchPlaidLink(preset) {
  try {
    log(`Requesting link_token (${preset})...`);
    const res = await api("/api/link-token", { preset });
    log("Opening Plaid Link widget...");
    openPlaidWidget(res.link_token, res.env, "");
  } catch (e) {
    log("❌ Link token error: " + e.message);
  }
}

async function reauthItem(itemId) {
  try {
    log(`Starting Update Mode re-auth for ${itemId} (0 Trial slots used)...`);
    const res = await api("/api/link-token", { preset: "update_item", item_id: itemId });
    openPlaidWidget(res.link_token, res.env, itemId);
  } catch (e) {
    log("❌ Update mode error: " + e.message);
  }
}

async function syncOne(itemId) {
  try {
    log(`Syncing ${itemId} (balances, txns, holdings, liabilities)...`);
    const res = await api("/api/sync", { item_id: itemId, refresh_quotes: true });
    log("✅ Sync complete: " + JSON.stringify(res.snapshot || res));
    await refreshStatus();
  } catch (e) {
    log("❌ Sync failed: " + e.message);
  }
}

async function runInstSearch(overrideQ) {
  const q = (overrideQ || document.getElementById("searchQ").value || "").trim();
  if (!q) return;
  try {
    const res = await api("/api/search-institutions", { query: q });
    const rows = res.institutions || [];
    const el = document.getElementById("searchResults");
    if (!rows.length) {
      el.innerHTML = `<div class="muted" style="margin-top:8px;">No institutions found for "${esc(q)}".</div>`;
      return;
    }
    el.innerHTML = rows.slice(0, 12).map(inst => `
      <div class="inst-row">
        <div>
          <strong>${esc(inst.name)}</strong> <span class="pill">${esc(inst.institution_id)}</span>
          ${inst.oauth ? '<span class="pill ok">OAuth</span>' : '<span class="pill">Credentials</span>'}
          <div class="muted">${esc(inst.url || "")}</div>
        </div>
        <div style="display:flex;gap:4px;flex-wrap:wrap;">
          ${(inst.products || []).map(p => `<span class="pill ${['investments','transactions','liabilities'].includes(p) ? 'accent' : ''}">${esc(p)}</span>`).join("")}
        </div>
      </div>
    `).join("");
  } catch (e) {
    log("❌ Institution search error: " + e.message);
  }
}

async function quickPreflight() {
  const targets = ["Robinhood", "Chime", "Venmo", "PayPal"];
  const el = document.getElementById("searchResults");
  el.innerHTML = `<div class="muted" style="margin-top:8px;">Checking live Plaid catalog for Robinhood, Chime, Venmo, PayPal...</div>`;
  let html = "";
  for (const name of targets) {
    try {
      const res = await api("/api/search-institutions", { query: name });
      const top = (res.institutions || []).slice(0, 3);
      html += `<div style="margin-top:10px;font-weight:700;color:#c7d2fe;">${esc(name)} (${top.length} top matches)</div>`;
      if (!top.length) {
        html += `<div class="muted">Not found in Plaid US catalog (use CSV/manual fallback).</div>`;
      } else {
        html += top.map(inst => `
          <div class="inst-row">
            <div>
              <strong>${esc(inst.name)}</strong> <span class="pill">${esc(inst.institution_id)}</span>
              ${inst.oauth ? '<span class="pill ok">OAuth</span>' : '<span class="pill">Creds</span>'}
            </div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;">
              ${(inst.products || []).map(p => `<span class="pill ${['investments','transactions','liabilities'].includes(p) ? 'accent' : ''}">${esc(p)}</span>`).join("")}
            </div>
          </div>
        `).join("");
      }
    } catch (e) {
      html += `<div class="muted">${esc(name)}: error (${esc(e.message)})</div>`;
    }
  }
  el.innerHTML = html;
  log("✅ Pre-flight check complete (0 Trial slots consumed).");
}

refreshStatus().then(() => {
  if (AUTO_TOKEN) {
    log("Auto-opening Plaid Link...");
    openPlaidWidget(AUTO_TOKEN, AUTO_ENV || "production", AUTO_UPDATE_ITEM || "");
  }
});
</script>
</body>
</html>
"""


def _js(value: str) -> str:
    """JSON string that is also safe inside an inline <script> ("</script>" in a value would end the block)."""
    return json.dumps(value).replace("<", "\\u003c")


class _BridgeServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second process bind the same port and receive this bridge's requests.
    allow_reuse_address = os.name != "nt"


class PlaidLinkBridge:
    def __init__(self, data_dir: Path, port: int = DEFAULT_PORT) -> None:
        self.data_dir = Path(data_dir)
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.httpd = self._bind_server(port)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="life-os-plaid-bridge")
        self.thread.start()

    def _bind_server(self, port: int) -> ThreadingHTTPServer:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return  # Silent; never pollute MCP stdout/stderr

            def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
                raw = json.dumps(obj, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _send_html(self, code: int, html: str) -> None:
                raw = html.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _check_session(self) -> Optional[Dict[str, Any]]:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                tok = (qs.get("session") or [""])[0]
                return bridge.get_session(tok)

            def _open_db(self) -> sqlite3.Connection:
                bridge.data_dir.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(private_file(bridge.data_dir / "life_os.db"), timeout=25.0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA busy_timeout = 25000")
                lf.ensure_finance_schema(conn)
                return conn

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                sess = self._check_session()
                if sess is None:
                    self._send_html(403, "<html><body style='background:#0b0f17;color:#f1f5f9;font-family:sans-serif;padding:24px;'><h2>Session expired or invalid</h2><p>Launch Plaid Connect again from Life OS Money tab.</p></body></html>")
                    return
                if parsed.path in ("/", "/link", "/setup", "/oauth-callback"):
                    html = (
                        BRIDGE_HTML
                        .replace("__INITIAL_LINK_TOKEN__", _js(sess.get("link_token") or ""))
                        .replace("__INITIAL_ENV__", _js(sess.get("env") or "production"))
                        .replace("__INITIAL_UPDATE_ITEM__", _js(sess.get("update_item_id") or ""))
                    )
                    # Consume auto-launch token after first page load so refresh doesn't loop
                    sess["link_token"] = ""
                    self._send_html(200, html)
                    return
                if parsed.path == "/api/status":
                    conn = self._open_db()
                    try:
                        items = [dict(r) for r in conn.execute("SELECT item_id, env, institution_id, institution_name, products_json, status, last_sync_at FROM fin_items ORDER BY institution_name ASC").fetchall()]
                        for it in items:
                            try:
                                it["products"] = json.loads(it.pop("products_json", "[]") or "[]")
                            except Exception:
                                it["products"] = []
                        self._send_json(200, {"ok": True, "config": lf.get_public_config_status(conn), "items": items})
                    finally:
                        conn.close()
                    return
                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                sess = self._check_session()
                if sess is None:
                    self._send_json(403, {"error": "Invalid or expired session"})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(length, 262144)) if length > 0 else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8", errors="replace"))
                except Exception:
                    body = {}

                conn = self._open_db()
                try:
                    if parsed.path == "/api/configure":
                        res = lf.configure_plaid(
                            client_id=str(body.get("client_id") or ""),
                            production_secret=str(body.get("production_secret") or ""),
                            sandbox_secret=str(body.get("sandbox_secret") or ""),
                            env=str(body.get("env") or "production"),
                            validate=True,
                            backup_1password=bool(body.get("backup_1password")),
                        )
                        self._send_json(200, res)
                        return

                    if parsed.path == "/api/link-token":
                        preset = str(body.get("preset") or "bank_wallet_card")
                        item_id = str(body.get("item_id") or "").strip()
                        cfg = lf.load_secrets()
                        access_tok = ""
                        target_env = str(body.get("env") or cfg.get("env") or "production")
                        if item_id:
                            it_sec = (cfg.get("items") or {}).get(item_id) or {}
                            access_tok = it_sec.get("access_token") or ""
                            target_env = it_sec.get("env") or target_env
                            if not access_tok:
                                self._send_json(400, {"error": f"No access_token stored locally for {item_id}"})
                                return
                        client = lf.get_client(env=target_env)
                        lt = client.create_link_token(
                            preset=preset,
                            access_token=access_tok,
                            redirect_uri=cfg.get("redirect_uri") or "",
                        )
                        self._send_json(200, {"ok": True, "link_token": lt["link_token"], "env": target_env})
                        return

                    if parsed.path == "/api/exchange":
                        res = lf.register_linked_item(
                            conn,
                            public_token=str(body.get("public_token") or ""),
                            env=str(body.get("env") or "") or None,
                            institution_id=str(body.get("institution_id") or ""),
                            institution_name=str(body.get("institution_name") or ""),
                            auto_sync=True,
                        )
                        self._send_json(200, res)
                        return

                    if parsed.path == "/api/sync":
                        res = lf.sync_all_items(
                            conn,
                            item_id=str(body.get("item_id") or ""),
                            refresh_quotes=bool(body.get("refresh_quotes", True)),
                        )
                        self._send_json(200, res)
                        return

                    if parsed.path == "/api/search-institutions":
                        client = lf.get_client()
                        rows = client.search_institutions(str(body.get("query") or ""))
                        self._send_json(200, {"ok": True, "institutions": rows})
                        return

                    self._send_json(404, {"error": "Unknown API endpoint"})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                finally:
                    conn.close()

        for candidate_port in (port, 0):
            try:
                return _BridgeServer(("127.0.0.1", candidate_port), Handler)
            except OSError:
                continue
        raise RuntimeError("Could not bind localhost Plaid Link bridge port")

    def create_session(self, *, link_token: str = "", env: str = "production", update_item_id: str = "") -> str:
        now = time.time()
        tok = secrets.token_urlsafe(24)
        with self._lock:
            # Prune expired
            expired = [k for k, v in self.sessions.items() if now - v["created_at"] > SESSION_TTL_SEC]
            for k in expired:
                self.sessions.pop(k, None)
            self.sessions[tok] = {
                "created_at": now,
                "link_token": link_token,
                "env": env,
                "update_item_id": update_item_id,
            }
        return tok

    def get_session(self, tok: str) -> Optional[Dict[str, Any]]:
        if not tok:
            return None
        with self._lock:
            s = self.sessions.get(tok)
            if not s:
                return None
            if time.time() - s["created_at"] > SESSION_TTL_SEC:
                self.sessions.pop(tok, None)
                return None
            return s

    def url_for(self, session_tok: str) -> str:
        return f"http://127.0.0.1:{self.port}/link?session={session_tok}"


def ensure_bridge(data_dir: Path) -> PlaidLinkBridge:
    global _SERVER_INSTANCE
    with _SERVER_LOCK:
        if _SERVER_INSTANCE is None:
            _SERVER_INSTANCE = PlaidLinkBridge(data_dir)
        return _SERVER_INSTANCE


def start_link_session(
    data_dir: Path,
    *,
    preset: str = "bank_wallet_card",
    item_id: str = "",
    env: str = "",
    setup_only: bool = False,
    open_browser: bool = False,
) -> Dict[str, Any]:
    bridge = ensure_bridge(data_dir)
    cfg = lf.load_secrets()
    target_env, cid, sec = lf.get_active_secret(cfg, env=env or None)

    link_token = ""
    if not setup_only and cid and sec:
        access_tok = ""
        if item_id:
            it_sec = (cfg.get("items") or {}).get(item_id) or {}
            access_tok = it_sec.get("access_token") or ""
            target_env = it_sec.get("env") or target_env
            if not access_tok:
                raise ValueError(f"No access_token found locally for item_id={item_id}")
        client = lf.get_client(env=target_env)
        lt = client.create_link_token(
            preset=preset,
            access_token=access_tok,
            redirect_uri=cfg.get("redirect_uri") or "",
        )
        link_token = lt["link_token"]

    sess_tok = bridge.create_session(link_token=link_token, env=target_env, update_item_id=item_id)
    url = bridge.url_for(sess_tok)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    return {
        "ok": True,
        "url": url,
        "port": bridge.port,
        "env": target_env,
        "preset": preset,
        "update_item_id": item_id,
        "keys_configured": bool(cid and sec),
        "auto_launch_link": bool(link_token),
        "expires_in_seconds": SESSION_TTL_SEC,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Life OS Plaid Link Localhost Bridge")
    parser.add_argument("--data-dir", default=str(Path.home() / ".gemini" / "cortex"))
    parser.add_argument("--preset", default="robinhood_investing")
    parser.add_argument("--setup-only", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    ns = parser.parse_args()

    res = start_link_session(
        Path(ns.data_dir),
        preset=ns.preset,
        setup_only=ns.setup_only,
        open_browser=not ns.no_browser,
    )
    print(json.dumps(res, indent=2))
    print("Plaid Link Bridge running on 127.0.0.1 — press Ctrl+C to stop.", file=sys.stderr)
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
