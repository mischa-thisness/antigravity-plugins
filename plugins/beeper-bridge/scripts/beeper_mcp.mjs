#!/usr/bin/env node
/**
 * Beeper Sovereign MCP Server (macOS / Windows / Linux).
 *
 * 3-Tier Execution Architecture:
 *  1. Direct HTTP (`127.0.0.1:23373/v1/*`) when `BEEPER_ACCESS_TOKEN` or optional `op://${OP_VAULT}/Beeper Desktop API/token` is present.
 *  2. Zero-prompt Official `beeper` CLI (`@beeper/cli` v0.6.4 `authSource: desktop-db`) against `127.0.0.1:23373`.
 *     Auto-launches Beeper Desktop silently in the background (macOS `open -gj`, Windows detached `Beeper.exe`) when needed.
 *  3. Offline SQLite FTS5 (`BeeperTexts/index.db?mode=ro&immutable=1` / `?mode=ro`) sub-5ms fallback when Beeper is quit.
 *  + Optional Tailscale Peer Mesh fallback to a configured remote peer when local Beeper Desktop is offline.
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

import { cmdShimArgError } from "./beeper_cmdshim.mjs";
import { resolveOutboxFile } from "./beeper_outbox.mjs";

const SUPPORTED_PROTOCOLS = new Set([
  "2024-11-05",
  "2025-03-26",
  "2025-06-18",
  "2025-11-25",
  "2026-01-26",
]);

const IS_WIN = process.platform === "win32";
const IS_MAC = process.platform === "darwin";
const BASE_URL = (process.env.BEEPER_BASE_URL || "http://127.0.0.1:23373").replace(/\/+$/, "");
const OP_VAULT = (process.env.OP_VAULT || "Bot").trim() || "Bot";
const OP_BEEPER_REF = `op://${OP_VAULT}/Beeper Desktop API/token`;
const OP_TOKEN_FILE = path.join(os.homedir(), ".config", "op", "bot-service-token");
const MESH_DIR = path.join(os.homedir(), ".config", "antigravity-mesh");

const WIN_BEEPER_EXE_CANDIDATES = [
  process.env.LOCALAPPDATA
    ? path.join(process.env.LOCALAPPDATA, "Programs", "BeeperTexts", "Beeper.exe")
    : "",
  path.join(os.homedir(), "AppData", "Local", "Programs", "BeeperTexts", "Beeper.exe"),
  "C:\\Program Files\\Beeper\\Beeper.exe",
].filter(Boolean);
const WIN_BEEPER_EXE = WIN_BEEPER_EXE_CANDIDATES.find((p) => fs.existsSync(p)) || WIN_BEEPER_EXE_CANDIDATES[0];

const INDEX_DB_PATH = IS_WIN
  ? path.join(process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming"), "BeeperTexts", "index.db")
  : IS_MAC
    ? path.join(os.homedir(), "Library", "Application Support", "BeeperTexts", "index.db")
    : path.join(process.env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config"), "BeeperTexts", "index.db");

const MUTATING_TOOLS = new Set([
  "beeper_send_message",
  "beeper_delete_message",
  "beeper_edit_message",
  "beeper_start_chat",
  "beeper_react",
  "beeper_update_chat",
  "beeper_set_reminder",
  "beeper_configure_token",
  "beeper_stage_draft",
]);

function findInPath(names) {
  const dirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const name of names) {
    for (const dir of dirs) {
      const full = path.join(dir, name);
      try {
        if (fs.existsSync(full) && fs.statSync(full).isFile()) {
          return full;
        }
      } catch {
        // ignore permission/broken entries
      }
    }
  }
  return "";
}

function resolveOpBin() {
  if (IS_WIN) {
    const candidates = [
      process.env.LOCALAPPDATA
        ? path.join(process.env.LOCALAPPDATA, "Microsoft", "WinGet", "Links", "op.exe")
        : "",
      "C:\\Program Files\\1Password CLI\\op.exe",
      "C:\\Program Files (x86)\\1Password CLI\\op.exe",
    ].filter(Boolean);
    for (const c of candidates) {
      if (fs.existsSync(c)) return c;
    }
    return findInPath(["op.exe", "op"]) || "op.exe";
  }
  for (const c of ["/opt/homebrew/bin/op", "/usr/local/bin/op"]) {
    if (fs.existsSync(c)) return c;
  }
  return findInPath(["op"]) || (fs.existsSync("/opt/homebrew/bin/op-bot") ? "/opt/homebrew/bin/op-bot" : "op");
}

function resolveBeeperBin() {
  if (IS_WIN) {
    const candidates = [
      process.env.APPDATA ? path.join(process.env.APPDATA, "npm", "beeper.cmd") : "",
      process.env.LOCALAPPDATA
        ? path.join(process.env.LOCALAPPDATA, "Microsoft", "WinGet", "Links", "beeper.exe")
        : "",
      path.join(os.homedir(), ".local", "bin", "beeper.exe"),
      path.join(os.homedir(), ".local", "bin", "beeper.cmd"),
    ].filter(Boolean);
    for (const c of candidates) {
      if (fs.existsSync(c)) return c;
    }
    return findInPath(["beeper.exe", "beeper.cmd", "beeper.bat", "beeper"]) || "beeper";
  }
  const candidates = [
    "/opt/homebrew/bin/beeper",
    "/usr/local/bin/beeper",
    path.join(os.homedir(), ".local", "bin", "beeper"),
  ];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  return findInPath(["beeper"]) || "beeper";
}

function resolvePythonBin() {
  if (IS_WIN) {
    const fromPath = findInPath(["python.exe", "python3.exe", "python"]);
    if (fromPath) return fromPath;
    const fallbacks = [
      path.join(os.homedir(), "AppData", "Local", "Programs", "Python", "Python313", "python.exe"),
      path.join(os.homedir(), "AppData", "Local", "Programs", "Python", "Python312", "python.exe"),
    ];
    for (const c of fallbacks) {
      if (fs.existsSync(c)) return c;
    }
    return "python";
  }
  return findInPath(["python3", "python"]) || "/usr/bin/python3";
}

const OP_BIN = resolveOpBin();
const BEEPER_BIN = resolveBeeperBin();

let cachedOpToken = undefined;
let cachedDesktopToken = "";

function opBotEnv() {
  const env = { ...process.env };
  if (!env.OP_SERVICE_ACCOUNT_TOKEN && fs.existsSync(OP_TOKEN_FILE)) {
    try {
      const tok = fs.readFileSync(OP_TOKEN_FILE, "utf8").trim();
      if (tok) env.OP_SERVICE_ACCOUNT_TOKEN = tok;
    } catch {
      // ignore unreadable token file
    }
  }
  return env;
}

function redactSecret(text, secret) {
  let out = String(text || "");
  if (secret) {
    out = out.split(secret).join("<REDACTED>");
  }
  out = out.replace(/token\[password\]=[^\s"'`]+/gi, "token[password]=<REDACTED>");
  return out;
}

function readOpSecret(ref) {
  try {
    return execFileSync(OP_BIN, ["read", ref], {
      encoding: "utf8",
      env: opBotEnv(),
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 15000,
      windowsHide: true,
    }).trim();
  } catch {
    return "";
  }
}

function resolveNpmCmdJsTarget(cmdPath) {
  try {
    const content = fs.readFileSync(cmdPath, "utf8");
    const m = content.match(/"%dp0%\\([^"]+\.(?:m?c?js))"/i);
    if (!m) return "";
    const target = path.resolve(path.dirname(cmdPath), m[1].replace(/\\/g, path.sep));
    return fs.existsSync(target) ? target : "";
  } catch {
    return "";
  }
}

function escapeWinCmdArg(arg) {
  const s = String(arg);
  const crt = s.replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, "$1$1");
  const quoted = `"${crt}"`;
  return quoted.replace(/([()!^"<>&|%])/g, "^$1");
}

function execBeeperRaw(args, timeout = 30000) {
  const opts = {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    timeout,
    windowsHide: true,
  };
  if (IS_WIN && (/\.(?:cmd|bat)$/i.test(BEEPER_BIN) || !path.extname(BEEPER_BIN))) {
    if (/\.cmd$/i.test(BEEPER_BIN) && fs.existsSync(BEEPER_BIN)) {
      const jsTarget = resolveNpmCmdJsTarget(BEEPER_BIN);
      if (jsTarget) {
        return execFileSync(process.execPath, [jsTarget, ...args], opts);
      }
    }
    const shimError = cmdShimArgError(args);
    if (shimError) throw new Error(shimError);
    const escapedCmd = [escapeWinCmdArg(BEEPER_BIN), ...args.map(escapeWinCmdArg)].join(" ");
    return execFileSync("cmd.exe", ["/d", "/v:off", "/s", "/c", `"${escapedCmd}"`], {
      ...opts,
      windowsVerbatimArguments: true,
    });
  }
  return execFileSync(BEEPER_BIN, args, opts);
}

function sqlLiteral(val) {
  if (val === null || val === undefined) return "NULL";
  if (typeof val === "number" && Number.isFinite(val)) return String(val);
  if (typeof val === "boolean") return val ? "1" : "0";
  return `'${String(val).replace(/\0/g, "").replace(/'/g, "''")}'`;
}

function bindSqlForCli(sql, params = []) {
  if (!params || params.length === 0) return sql;
  let out = "";
  let inSingle = false;
  let idx = 0;
  for (let i = 0; i < sql.length; i++) {
    const ch = sql[i];
    if (ch === "'") {
      out += ch;
      if (inSingle && sql[i + 1] === "'") {
        out += "'";
        i++;
      } else {
        inSingle = !inSingle;
      }
    } else if (ch === "?" && !inSingle && idx < params.length) {
      out += sqlLiteral(params[idx++]);
    } else {
      out += ch;
    }
  }
  return out;
}

function runSqliteJson(dbPath, sql, params = []) {
  const shmExists = fs.existsSync(`${dbPath}-shm`);
  if (!IS_WIN && fs.existsSync("/usr/bin/sqlite3")) {
    const mode = shmExists ? "mode=ro" : "mode=ro&immutable=1";
    const uri = `${pathToFileURL(path.resolve(dbPath)).href}?${mode}`;
    const boundSql = bindSqlForCli(sql, params);
    const raw = execFileSync("/usr/bin/sqlite3", ["-json", uri, boundSql], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
      timeout: 8000,
    }).trim();
    return raw ? JSON.parse(raw) : [];
  }
  const py = resolvePythonBin();
  const helper = `import json, pathlib, sqlite3, sys
p, q, params_json, shm_flag = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
mode = "mode=ro" if shm_flag == "1" else "mode=ro&immutable=1"
uri = f"{pathlib.Path(p).resolve().as_uri()}?{mode}"
conn = sqlite3.connect(uri, uri=True, timeout=5.0)
conn.row_factory = sqlite3.Row
params = json.loads(params_json)
rows = [dict(r) for r in conn.execute(q, params).fetchall()]
print(json.dumps(rows, ensure_ascii=False))`;
  const raw = execFileSync(
    py,
    ["-X", "utf8", "-c", helper, dbPath, sql, JSON.stringify(params || []), shmExists ? "1" : "0"],
    {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
      timeout: 8000,
      windowsHide: true,
    }
  ).trim();
  return raw ? JSON.parse(raw) : [];
}

// Same order as mesh_peer_policy.find_mesh_credential: this machine's scoped client key
// (PEER_MESH_KEY or client_key, mapped to scopes by each daemon's access.json), then the shared token.
export function findMeshCredential(env = process.env, meshDir = MESH_DIR) {
  for (const name of ["PEER_MESH_KEY", "PEER_MESH_TOKEN"]) {
    const val = String(env[name] || "").trim();
    if (val) return val;
  }
  for (const file of ["client_key", "token"]) {
    try {
      const val = fs.readFileSync(path.join(meshDir, file), "utf8").replace(/^\uFEFF/, "").trim();
      if (val) return val;
    } catch {
      // missing or unreadable: try the next source
    }
  }
  return "";
}

function hasMeshConfig() {
  return fs.existsSync(path.join(MESH_DIR, "peers.json")) && Boolean(findMeshCredential());
}

function isLocalOnlyFilePath(filePath) {
  if (!filePath || typeof filePath !== "string") return false;
  if (/^[A-Za-z]:[\\/]/.test(filePath) || filePath.startsWith("\\\\")) return true;
  if (!IS_MAC && (filePath.startsWith("/home/") || fs.existsSync(filePath))) return true;
  return false;
}

// Same policy as mesh_peer_policy.py in the Python plugins: the mesh bearer token only goes to a
// loopback daemon or to https:// on a *.ts.net name / Tailscale address, never to an Android peer.
// PEER_MESH_ALLOW_ANY_PEER_URL=1 lifts the https/Tailscale-host rule (not the Android rule).
function isLoopbackHost(host) {
  const h = String(host || "").replace(/^\[|\]$/g, "").toLowerCase();
  return h === "localhost" || h === "::1" || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h);
}

function isTailnetHost(host) {
  const h = String(host || "").replace(/^\[|\]$/g, "").toLowerCase().replace(/\.$/, "");
  if (h.endsWith(".ts.net") && h.length > ".ts.net".length) return true;
  const m = h.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
  if (m) {
    const octets = m.slice(1).map(Number);
    return octets.every((o) => o <= 255) && octets[0] === 100 && octets[1] >= 64 && octets[1] <= 127;
  }
  return h.startsWith("fd7a:115c:a1e0:");
}

export function meshPeerUrlError(url, meta) {
  if (meta && String(meta.os || "").trim().toLowerCase() === "android") {
    return "android peers do not run the mesh daemon and never receive the mesh token";
  }
  const raw = String(url || "").trim();
  if (!raw) return "no daemon url configured";
  let u;
  try {
    u = new URL(raw);
  } catch {
    return "malformed daemon url";
  }
  if ((u.protocol !== "http:" && u.protocol !== "https:") || !u.hostname) {
    return "daemon url must look like https://<host>[:port]";
  }
  if (isLoopbackHost(u.hostname)) return "";
  if (String(process.env.PEER_MESH_ALLOW_ANY_PEER_URL || "").trim() === "1") return "";
  if (u.protocol !== "https:") {
    return "remote daemon urls must use https:// (tailscale serve); set PEER_MESH_ALLOW_ANY_PEER_URL=1 to override";
  }
  if (!isTailnetHost(u.hostname)) {
    return "remote daemon host must be a *.ts.net name or a Tailscale address (100.64.0.0/10); set PEER_MESH_ALLOW_ANY_PEER_URL=1 to override";
  }
  return "";
}

function resolveBeeperPeer() {
  if (!hasMeshConfig()) return null;
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(path.join(MESH_DIR, "peers.json"), "utf8"));
  } catch {
    return null;
  }
  const peerMap = parsed && typeof parsed.peers === "object" && parsed.peers ? parsed.peers : {};
  const preferredName = (process.env.BEEPER_PEER || "").trim();
  if (preferredName) {
    const entry = peerMap[preferredName];
    const url = typeof entry?.url === "string" ? entry.url.trim().replace(/\/+$/, "") : "";
    return url ? { name: preferredName, url, meta: entry } : null;
  }
  const usable = ([, v]) => v && typeof v.url === "string" && v.url.trim() && !meshPeerUrlError(v.url, v);
  const entries = Object.entries(peerMap);
  const byFlag = entries.find((e) => usable(e) && e[1].beeper === true);
  if (byFlag) {
    return { name: byFlag[0], url: byFlag[1].url.trim().replace(/\/+$/, ""), meta: byFlag[1] };
  }
  const byDarwin = entries.find((e) => usable(e) && String(e[1].os || "").toLowerCase() === "darwin");
  if (byDarwin) {
    return { name: byDarwin[0], url: byDarwin[1].url.trim().replace(/\/+$/, ""), meta: byDarwin[1] };
  }
  return null;
}

async function proxyBeeperToPeer(toolName, toolArgs, peer = resolveBeeperPeer()) {
  if (!peer || !peer.url) {
    throw new Error(
      "No Peer Mesh target configured for Beeper proxy. Set BEEPER_PEER or configure a peer with " +
        '`beeper: true` (or `os: "darwin"`) and a `url` in ~/.config/antigravity-mesh/peers.json.'
    );
  }
  if (toolArgs?.filePath && isLocalOnlyFilePath(toolArgs.filePath)) {
    throw new Error(
      `Cannot proxy '${toolName}' to remote peer '${peer.name}' with local filePath '${toolArgs.filePath}': ` +
        `that file path does not exist on the remote host. Start local Beeper Desktop on this machine, ` +
        `or transfer the file to '${peer.name}' first and pass its remote path.`
    );
  }
  const urlErr = meshPeerUrlError(peer.url, peer.meta);
  if (urlErr) {
    throw new Error(`Refusing to send the mesh token to peer '${peer.name}': ${urlErr}`);
  }
  const token = findMeshCredential();
  if (!token) {
    throw new Error(`No Peer Mesh credential (client_key or token in ${MESH_DIR}, or PEER_MESH_KEY / PEER_MESH_TOKEN)`);
  }
  const reqPayload = JSON.stringify({
    jsonrpc: "2.0",
    id: 1,
    method: "tools/call",
    params: { name: toolName, arguments: toolArgs || {} },
  });
  const b64 = Buffer.from(reqPayload, "utf8").toString("base64");
  const cmd =
    `export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"; ` +
    `printf '%s\\n' "$(printf '%s' '${b64}' | base64 --decode)" | node "$HOME/.gemini/config/plugins/beeper-bridge/scripts/beeper_mcp.mjs"`;
  const res = await fetch(`${peer.url}/v1/exec`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ command: cmd, shell: "bash", timeout: 30 }),
    signal: AbortSignal.timeout(32000),
  });
  if (!res.ok) throw new Error(`Peer '${peer.name}' beeper proxy HTTP ${res.status}`);
  const execRes = await res.json();
  const lines = String(execRes.stdout || "").trim().split(/\r?\n/).filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i--) {
    try {
      const p = JSON.parse(lines[i]);
      if (p && p.result) return p.result;
    } catch {}
  }
  throw new Error(
    `Peer '${peer.name}' beeper proxy returned no JSON-RPC result: ${(execRes.stderr || execRes.stdout || "").slice(0, 250)}`
  );
}

function getBearerToken(forceRefresh = false) {
  const envTok = (process.env.BEEPER_ACCESS_TOKEN || "").trim();
  if (envTok) return { token: envTok, source: "env" };
  if (forceRefresh || cachedOpToken === undefined) {
    const tok = readOpSecret(OP_BEEPER_REF);
    cachedOpToken = tok && !tok.startsWith("PLACEHOLDER") ? tok : "";
  }
  if (cachedOpToken) return { token: cachedOpToken, source: "1password-bearer" };
  if (forceRefresh || !cachedDesktopToken) {
    try {
      const st = runBeeperCli(["status", "--read-only"], 8000);
      const t = st?.target?.auth?.accessToken;
      if (typeof t === "string" && t.length > 8 && t !== "<REDACTED>") {
        cachedDesktopToken = t;
      }
    } catch {
      // Fallback to CLI execution path below
    }
  }
  if (cachedDesktopToken) return { token: cachedDesktopToken, source: "cached-desktop-db-direct-http" };
  return { token: "", source: "beeper-cli-desktop-db" };
}

async function pingDesktopServer() {
  try {
    const res = await fetch(`${BASE_URL}/v1/info`, {
      signal: AbortSignal.timeout(1500),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

async function ensureDesktopServerRunning() {
  let info = await pingDesktopServer();
  if (info) return info;
  if (IS_MAC && fs.existsSync("/Applications/Beeper Desktop.app")) {
    try {
      // Zero-Hijack background launch (-g does not bring app to foreground, -j launches hidden)
      execFileSync("/usr/bin/open", ["-gj", "-a", "Beeper Desktop"], {
        stdio: "ignore",
        timeout: 4000,
      });
      for (let i = 0; i < 12; i++) {
        await new Promise((r) => setTimeout(r, 500));
        info = await pingDesktopServer();
        if (info) return info;
      }
    } catch {
      // Fall through
    }
  } else if (IS_WIN && WIN_BEEPER_EXE && fs.existsSync(WIN_BEEPER_EXE)) {
    try {
      const child = spawn(WIN_BEEPER_EXE, [], {
        detached: true,
        stdio: "ignore",
        windowsHide: true,
      });
      child.unref();
      for (let i = 0; i < 12; i++) {
        await new Promise((r) => setTimeout(r, 500));
        info = await pingDesktopServer();
        if (info) return info;
      }
    } catch {
      // Fall through
    }
  }
  return null;
}

function buildQuery(params = {}) {
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) {
      for (const item of v) {
        if (item !== undefined && item !== null && item !== "") {
          usp.append(k, String(item));
        }
      }
    } else {
      usp.set(k, String(v));
    }
  }
  const qs = usp.toString();
  return qs ? `?${qs}` : "";
}

function isTransportConnectError(err) {
  const code = err?.cause?.code || err?.code || "";
  if (["ECONNREFUSED", "EHOSTUNREACH", "ENETUNREACH", "ENOTFOUND"].includes(code)) return true;
  const msg = String(err?.message || "");
  return /ECONNREFUSED|fetch failed|network|socket|timeout|aborted/i.test(msg);
}

async function callBeeperApi(method, apiPath, { query, body, autoStart = true } = {}) {
  const upperMethod = method.toUpperCase();
  const fullPath = `${apiPath}${buildQuery(query)}`;
  if (autoStart) {
    await ensureDesktopServerRunning();
  }

  // Tier 1: Direct HTTP with cached 1Password op-bot or desktop-db Bearer token (~5-15ms)
  let { token } = getBearerToken(false);
  let tier1NetworkErr = null;
  for (let attempt = 0; attempt < 2 && token; attempt++) {
    const headers = {
      Authorization: `Bearer ${token}`,
      Accept: "application/json",
    };
    const init = {
      method: upperMethod,
      headers,
      signal: AbortSignal.timeout(15000),
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(`${BASE_URL}${fullPath}`, init);
    } catch (fetchErr) {
      // Fall back to Tier 2 CLI on transport errors for read operations or refused connections
      const code = fetchErr?.cause?.code || fetchErr?.code || "";
      if (upperMethod === "GET" || upperMethod === "HEAD" || code === "ECONNREFUSED") {
        tier1NetworkErr = fetchErr;
        break;
      }
      throw new Error(`Beeper HTTP ${upperMethod} ${fullPath} network error: ${fetchErr.message || String(fetchErr)}`);
    }
    if (res.status === 401 && attempt === 0) {
      cachedDesktopToken = "";
      token = getBearerToken(true).token;
      continue;
    }
    const text = await res.text();
    let parsed = null;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      parsed = { raw: text };
    }
    if (!res.ok) {
      throw new Error(`Beeper HTTP ${res.status} on ${upperMethod} ${fullPath}: ${text.slice(0, 400)}`);
    }
    return parsed;
  }

  // Tier 2: Official `beeper` CLI (`authSource: desktop-db`)
  const cliArgs = ["api", "request", upperMethod, fullPath, "--json", "-q"];
  if (body !== undefined) {
    cliArgs.push("--body", JSON.stringify(body));
  }
  let out;
  try {
    out = execBeeperRaw(cliArgs, 30000);
  } catch (err) {
    const stdout = (err.stdout && String(err.stdout)) || "";
    const stderr = (err.stderr && String(err.stderr)) || "";
    const prefix = tier1NetworkErr ? `HTTP failed (${tier1NetworkErr.message}); ` : "";
    throw new Error(
      `${prefix}Beeper CLI API ${upperMethod} ${fullPath} failed: ${(stdout || stderr || err.message).slice(0, 500)}`
    );
  }
  const envelope = JSON.parse(out);
  if (envelope && envelope.success === false) {
    throw new Error(`Beeper API error: ${JSON.stringify(envelope.error)}`);
  }
  return envelope && "data" in envelope ? envelope.data : envelope;
}

function runBeeperCli(args, timeout = 30000) {
  const fullArgs = [...args, "--json", "-q"];
  let out;
  try {
    out = execBeeperRaw(fullArgs, timeout);
  } catch (err) {
    const stdout = (err.stdout && String(err.stdout)) || "";
    const stderr = (err.stderr && String(err.stderr)) || "";
    throw new Error(`beeper ${args.join(" ")} failed: ${(stdout || stderr || err.message).slice(0, 500)}`);
  }
  const envelope = JSON.parse(out);
  if (envelope && envelope.success === false) {
    throw new Error(`beeper CLI error: ${JSON.stringify(envelope.error)}`);
  }
  return envelope && "data" in envelope ? envelope.data : envelope;
}

function queryOfflineSqliteFts({ query = "", limit = 25, protocol = "" } = {}) {
  if (!fs.existsSync(INDEX_DB_PATH)) {
    throw new Error(`Local Beeper index.db not found at ${INDEX_DB_PATH}`);
  }
  const safeLimit = Math.max(1, Math.min(200, Number(limit) || 25));
  const trimmedQuery = String(query || "").trim();
  const trimmedProto = String(protocol || "").trim();

  let sql;
  const params = [];
  if (trimmedQuery) {
    const ftsExpr = `"${trimmedQuery.replace(/"/g, '""')}"*`;
    params.push(ftsExpr);
    let protoClause = "";
    if (trimmedProto) {
      protoClause = "AND lower(coalesce(m.protocol, '')) LIKE ?";
      params.push(`%${trimmedProto.toLowerCase()}%`);
    }
    params.push(safeLimit);
    sql = `
      SELECT
        m.id AS row_id,
        m.roomID AS chatID,
        m.eventID AS messageID,
        m.senderContactID AS senderID,
        m.isSentByMe AS isSentByMe,
        m.protocol AS protocol,
        datetime(m.timestamp / 1000, 'unixepoch', 'localtime') AS localTime,
        m.timestamp AS timestampMs,
        coalesce(m.text_content, json_extract(m.message, '$.text'), f.text_content) AS text,
        (SELECT group_concat(d.text_content, ' | ') FROM message_derived_content d WHERE d.message_id = m.id) AS derivedTranscript
      FROM mx_room_messages_fts f
      JOIN mx_room_messages m ON f.rowid = m.id
      WHERE mx_room_messages_fts MATCH ?
        AND m.isDeleted = 0
        ${protoClause}
      ORDER BY m.timestamp DESC
      LIMIT ?;
    `;
  } else {
    let protoClause = "";
    if (trimmedProto) {
      protoClause = "AND lower(coalesce(m.protocol, '')) LIKE ?";
      params.push(`%${trimmedProto.toLowerCase()}%`);
    }
    params.push(safeLimit);
    sql = `
      SELECT
        m.id AS row_id,
        m.roomID AS chatID,
        m.eventID AS messageID,
        m.senderContactID AS senderID,
        m.isSentByMe AS isSentByMe,
        m.protocol AS protocol,
        datetime(m.timestamp / 1000, 'unixepoch', 'localtime') AS localTime,
        m.timestamp AS timestampMs,
        coalesce(m.text_content, json_extract(m.message, '$.text')) AS text,
        (SELECT group_concat(d.text_content, ' | ') FROM message_derived_content d WHERE d.message_id = m.id) AS derivedTranscript
      FROM mx_room_messages m
      WHERE m.isDeleted = 0
        AND coalesce(m.text_content, json_extract(m.message, '$.text'), '') != ''
        ${protoClause}
      ORDER BY m.timestamp DESC
      LIMIT ?;
    `;
  }

  return runSqliteJson(INDEX_DB_PATH, sql, params);
}

const TOOLS = [
  {
    name: "beeper_status",
    description:
      "Check Beeper Desktop API (:23373) status, active authentication tier (BEEPER_ACCESS_TOKEN env var, optional 1Password Bearer token, or official beeper CLI desktop-db session), connected chat accounts/bridges, E2EE status, and local SQLite index.db stats.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "beeper_configure_token",
    description:
      "Store an explicit Beeper Desktop API Bearer token into 1Password (`op://${OP_VAULT}/Beeper Desktop API/token`, default vault `Bot`) without echoing it and verify live connectivity.",
    inputSchema: {
      type: "object",
      properties: {
        token: { type: "string", description: "Beeper Desktop API Bearer token from Settings -> Integrations -> Approved connections." },
      },
      required: ["token"],
    },
  },
  {
    name: "beeper_list_accounts",
    description:
      "List all connected Beeper chat accounts (Matrix, Google Messages RCS/SMS, WhatsApp, Signal, Telegram, iMessage, etc.) with network, user identity, connection status, and bridge provider (`cloud`, `local`, `self-hosted`, `platform-sdk`).",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "beeper_search",
    description:
      "Unified instant search across Beeper chats, group participants (`in_groups`), and messages at once (`GET /v1/search`).",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Search keywords, contact name, phone, or phrase." },
      },
      required: ["query"],
    },
  },
  {
    name: "beeper_list_chats",
    description:
      "List recent Beeper chats across all or selected accounts with last-message preview and unread counts.",
    inputSchema: {
      type: "object",
      properties: {
        accountIDs: { type: "array", items: { type: "string" }, description: "Optional account IDs filter." },
        cursor: { type: "string" },
        direction: { type: "string", enum: ["before", "after"] },
      },
    },
  },
  {
    name: "beeper_search_chats",
    description:
      "Search or filter Beeper chats by title/participants, `inbox` (`primary`, `low-priority`, `archive`), `unreadOnly`, `type` (`single`, `group`, `any`), `accountIDs`, or activity timestamps.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string" },
        inbox: { type: "string", enum: ["primary", "low-priority", "archive"] },
        unreadOnly: { type: "boolean" },
        type: { type: "string", enum: ["single", "group", "any"] },
        scope: { type: "string", enum: ["titles", "participants"] },
        accountIDs: { type: "array", items: { type: "string" } },
        labelID: { type: "string" },
        includeMuted: { type: "boolean" },
        lastActivityAfter: { type: "string", description: "ISO-8601 timestamp." },
        lastActivityBefore: { type: "string", description: "ISO-8601 timestamp." },
        limit: { type: "integer", default: 25 },
        cursor: { type: "string" },
        direction: { type: "string", enum: ["before", "after"] },
      },
    },
  },
  {
    name: "beeper_get_chat",
    description:
      "Retrieve full metadata, capabilities, active draft, reminder, merge state, and participants for a specific `chatID`.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string", description: "Beeper chat ID (e.g. `!exampleRoomId:beeper.local`)." },
        maxParticipantCount: { type: "integer", default: 100 },
      },
      required: ["chatID"],
    },
  },
  {
    name: "beeper_list_messages",
    description:
      "Read chronological message thread history (including reactions, reply links, attachments, and voice-note transcriptions) in a Beeper chat.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string", description: "Beeper chat ID." },
        cursor: { type: "string" },
        direction: { type: "string", enum: ["before", "after"] },
      },
      required: ["chatID"],
    },
  },
  {
    name: "beeper_search_messages",
    description:
      "Search messages across all or specific Beeper chats/accounts with filters (`sender`, `dateAfter`, `dateBefore`, `mediaTypes`, `chatType`). Automatically falls back to local SQLite FTS5 if Beeper Desktop cannot be reached.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Literal word/phrase query (omit to list messages matching date/sender filters)." },
        chatIDs: { type: "array", items: { type: "string" } },
        accountIDs: { type: "array", items: { type: "string" } },
        chatType: { type: "string", enum: ["single", "group"] },
        sender: { type: "string", description: "`me`, `others`, or specific user ID." },
        mediaTypes: { type: "array", items: { type: "string" } },
        dateAfter: { type: "string", description: "ISO-8601 timestamp." },
        dateBefore: { type: "string", description: "ISO-8601 timestamp." },
        excludeLowPriority: { type: "boolean" },
        includeMuted: { type: "boolean" },
        limit: { type: "integer", default: 25 },
        cursor: { type: "string" },
        direction: { type: "string", enum: ["before", "after"] },
      },
    },
  },
  {
    name: "beeper_send_message",
    description:
      "Send a plain-text or Markdown message, reply (`replyToMessageID`), and/or local file/voice attachment to a Beeper chat.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string", description: "Target Beeper chat ID (or your Note-to-Self room ID / `BEEPER_SELF_CHAT_ID`)." },
        text: { type: "string", description: "Message body (Markdown supported)." },
        replyToMessageID: { type: "string", description: "Optional message ID to reply to." },
        filePath: {
          type: "string",
          description:
            "Optional absolute path of a file inside the Beeper outbox folder (`BEEPER_OUTBOX_DIR`, default `~/BeeperOutbox`) to send as an attachment.",
        },
        asVoiceNote: { type: "boolean", default: false, description: "Send audio `filePath` as a voice note." },
      },
      required: ["chatID"],
    },
  },
  {
    name: "beeper_stage_draft",
    description:
      "Zero-Hijack silent draft stager: writes or clears a draft in a Beeper chat composer (`PATCH /v1/chats/{chatID}`) without raising the Beeper window or stealing window focus. Preserves existing human-typed text unless `overwrite: true`.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string", description: "Target Beeper chat ID." },
        text: { type: "string", description: "Draft text to stage (omit with `clear: true` to clear draft)." },
        filePath: {
          type: "string",
          description:
            "Optional absolute path of a file inside the Beeper outbox folder (`BEEPER_OUTBOX_DIR`, default `~/BeeperOutbox`) to attach to the draft.",
        },
        clear: { type: "boolean", default: false, description: "Clear existing draft in this chat." },
        overwrite: { type: "boolean", default: false, description: "Clear any existing draft first before staging `text`." },
      },
      required: ["chatID"],
    },
  },
  {
    name: "beeper_start_chat",
    description:
      "Resolve a contact (`phoneNumber` E.164, `email`, `username`, or `id`) on a connected `accountID` and start or open a 1:1 direct chat, optionally sending `messageText`.",
    inputSchema: {
      type: "object",
      properties: {
        accountID: { type: "string", description: "Connected account ID from `beeper_list_accounts`." },
        phoneNumber: { type: "string", description: "Phone number (E.164 preferred, e.g. `+15551234567`)." },
        email: { type: "string" },
        username: { type: "string" },
        userID: { type: "string" },
        fullName: { type: "string" },
        messageText: { type: "string", description: "Optional initial message text." },
        allowInvite: { type: "boolean", default: true },
      },
      required: ["accountID"],
    },
  },
  {
    name: "beeper_edit_message",
    description: "Edit the text of a previously sent message in a Beeper chat.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string" },
        messageID: { type: "string" },
        text: { type: "string" },
      },
      required: ["chatID", "messageID", "text"],
    },
  },
  {
    name: "beeper_delete_message",
    description: "Delete a message from a Beeper chat (optionally `forEveryone` where supported by the network).",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string" },
        messageID: { type: "string" },
        forEveryone: { type: "boolean", default: false },
      },
      required: ["chatID", "messageID"],
    },
  },
  {
    name: "beeper_react",
    description: "Add or remove an emoji reaction on a message in a Beeper chat.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string" },
        messageID: { type: "string" },
        reactionKey: { type: "string", description: "Emoji or shortcode (e.g. `👍`, `❤️`)." },
        remove: { type: "boolean", default: false, description: "Set true to remove reaction instead of adding." },
      },
      required: ["chatID", "messageID", "reactionKey"],
    },
  },
  {
    name: "beeper_update_chat",
    description:
      "Update chat organization state: mark `read` or `unread`, `isArchived`, `isPinned`, `isMuted`, `isLowPriority`, `title`, or `messageExpirySeconds`.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string" },
        markRead: { type: "boolean", description: "Mark chat as read (`true`) or unread (`false`)." },
        isArchived: { type: "boolean" },
        isPinned: { type: "boolean" },
        isMuted: { type: "boolean" },
        isLowPriority: { type: "boolean" },
        title: { type: "string" },
        messageExpirySeconds: { type: "integer" },
      },
      required: ["chatID"],
    },
  },
  {
    name: "beeper_set_reminder",
    description: "Set or clear a follow-up reminder on a Beeper chat.",
    inputSchema: {
      type: "object",
      properties: {
        chatID: { type: "string" },
        remindAt: { type: "string", description: "ISO-8601 timestamp (omit with `clear: true` to remove reminder)." },
        dismissOnIncomingMessage: { type: "boolean", default: true },
        clear: { type: "boolean", default: false },
      },
      required: ["chatID"],
    },
  },
  {
    name: "beeper_search_contacts",
    description:
      "Search merged contacts and perform live network handle lookups (phone, email, `@username`) on a connected `accountID`.",
    inputSchema: {
      type: "object",
      properties: {
        accountID: { type: "string" },
        query: { type: "string" },
      },
      required: ["accountID", "query"],
    },
  },
  {
    name: "beeper_download_attachment",
    description:
      "Decrypt and download a Beeper attachment (`mxc://` or `localmxc://`) to local disk via `POST /v1/assets/download` and return its local path.",
    inputSchema: {
      type: "object",
      properties: {
        url: { type: "string", description: "`mxc://...` or `localmxc://...` URL from a message attachment." },
      },
      required: ["url"],
    },
  },
  {
    name: "beeper_offline_fts_search",
    description:
      "Sub-5ms direct SQLite FTS5 prefix search across `BeeperTexts/index.db` (`mx_room_messages_fts` + voice-note transcriptions in `message_derived_content`). Works even when Beeper Desktop is closed.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "FTS5 prefix query (leave empty to fetch latest decrypted messages)." },
        protocol: { type: "string", description: "Optional protocol substring filter (e.g. `gmessages`, `whatsapp`, `imessage`, `matrix`)." },
        limit: { type: "integer", default: 25 },
      },
    },
  },
];

async function handleToolCall(name, args = {}) {
  switch (name) {
    case "beeper_status": {
      const info = await ensureDesktopServerRunning();
      const authInfo = getBearerToken(true);
      let cliStatus = null;
      try {
        cliStatus = runBeeperCli(["status", "--read-only"], 8000);
        if (cliStatus?.target?.auth?.accessToken) {
          cliStatus.target.auth.accessToken = "<REDACTED>";
        }
      } catch (e) {
        cliStatus = { error: e.message };
      }
      let accountsSummary = null;
      try {
        const accts = await callBeeperApi("GET", "/v1/accounts", { autoStart: false });
        if (Array.isArray(accts)) {
          accountsSummary = accts.map((a) => ({
            accountID: a.accountID,
            network: a.network,
            provider: a.bridge?.provider,
            status: a.status,
          }));
        }
      } catch (e) {
        accountsSummary = { error: e.message };
      }
      let offlineStats = null;
      let stuckMessages = [];
      if (fs.existsSync(INDEX_DB_PATH)) {
        try {
          const rows = runSqliteJson(
            INDEX_DB_PATH,
            "SELECT count(*) AS totalMessages, max(datetime(timestamp/1000,'unixepoch','localtime')) AS latestMessageLocal FROM mx_room_messages WHERE isDeleted=0;"
          );
          offlineStats = rows[0] || null;
          stuckMessages = runSqliteJson(
            INDEX_DB_PATH,
            "SELECT id, roomID, datetime(timestamp/1000,'unixepoch','localtime') AS localTime, json_extract(message, '$.sendStatus') AS sendStatus FROM mx_room_messages WHERE isDeleted=0 AND json_extract(message, '$.sendStatus') IS NOT NULL AND json_extract(message, '$.sendStatus') NOT LIKE '%SUCCESS%' ORDER BY timestamp DESC LIMIT 10;"
          );
        } catch {
          offlineStats = { exists: true };
        }
      }
      return {
        desktopApiRunning: Boolean(info),
        serverInfo: info,
        authMode: authInfo.source,
        accounts: accountsSummary,
        stuckUnsentMessages: stuckMessages,
        cliReadiness: cliStatus,
        localSqliteIndex: offlineStats,
      };
    }

    case "beeper_configure_token": {
      const tok = String(args.token || "").trim();
      if (!tok) throw new Error("`token` must be non-empty.");
      await ensureDesktopServerRunning();
      const testRes = await fetch(`${BASE_URL}/v1/accounts`, {
        headers: { Authorization: `Bearer ${tok}`, Accept: "application/json" },
        signal: AbortSignal.timeout(15000),
      });
      if (!testRes.ok) {
        throw new Error(`Token verification failed with HTTP ${testRes.status} against ${BASE_URL}/v1/accounts`);
      }
      const accounts = await testRes.json();
      const opOpts = {
        encoding: "utf8",
        env: opBotEnv(),
        stdio: ["ignore", "ignore", "pipe"],
        timeout: 15000,
        windowsHide: true,
      };
      let itemExists = false;
      try {
        execFileSync(OP_BIN, ["item", "get", "Beeper Desktop API", "--vault", OP_VAULT, "--format", "json"], opOpts);
        itemExists = true;
      } catch {
        itemExists = false;
      }
      try {
        if (itemExists) {
          execFileSync(
            OP_BIN,
            ["item", "edit", "Beeper Desktop API", "--vault", OP_VAULT, `token[password]=${tok}`],
            opOpts
          );
        } else {
          execFileSync(
            OP_BIN,
            [
              "item",
              "create",
              "--vault",
              OP_VAULT,
              "--category",
              "API Credential",
              "--title",
              "Beeper Desktop API",
              `token[password]=${tok}`,
              `base_url[text]=${BASE_URL}`,
              `mcp_url[text]=${BASE_URL}/v0/mcp`,
            ],
            opOpts
          );
        }
      } catch (opErr) {
        const rawErr = (opErr?.stderr && String(opErr.stderr).trim()) || opErr?.message || "1Password CLI failed";
        throw new Error(
          `Failed to save Beeper Desktop API token to 1Password (${itemExists ? "item edit" : "item create"}): ${redactSecret(rawErr, tok).slice(0, 400)}`
        );
      }
      cachedOpToken = tok;
      return {
        configured: true,
        vaultRef: OP_BEEPER_REF,
        onepasswordAction: itemExists ? "updated" : "created",
        verifiedAccountCount: Array.isArray(accounts) ? accounts.length : 1,
      };
    }

    case "beeper_list_accounts": {
      const accounts = await callBeeperApi("GET", "/v1/accounts");
      return { accounts };
    }

    case "beeper_search": {
      return await callBeeperApi("GET", "/v1/search", { query: { query: args.query } });
    }

    case "beeper_list_chats": {
      return await callBeeperApi("GET", "/v1/chats", {
        query: {
          accountIDs: args.accountIDs,
          cursor: args.cursor,
          direction: args.direction,
        },
      });
    }

    case "beeper_search_chats": {
      return await callBeeperApi("GET", "/v1/chats/search", {
        query: {
          query: args.query,
          inbox: args.inbox,
          unreadOnly: args.unreadOnly,
          type: args.type,
          scope: args.scope,
          accountIDs: args.accountIDs,
          labelID: args.labelID,
          includeMuted: args.includeMuted,
          lastActivityAfter: args.lastActivityAfter,
          lastActivityBefore: args.lastActivityBefore,
          limit: args.limit ?? 25,
          cursor: args.cursor,
          direction: args.direction,
        },
      });
    }

    case "beeper_get_chat": {
      return await callBeeperApi("GET", `/v1/chats/${encodeURIComponent(args.chatID)}`, {
        query: { maxParticipantCount: args.maxParticipantCount ?? 100 },
      });
    }

    case "beeper_list_messages": {
      return await callBeeperApi("GET", `/v1/chats/${encodeURIComponent(args.chatID)}/messages`, {
        query: { cursor: args.cursor, direction: args.direction },
      });
    }

    case "beeper_search_messages": {
      try {
        return await callBeeperApi("GET", "/v1/messages/search", {
          query: {
            query: args.query,
            chatIDs: args.chatIDs,
            accountIDs: args.accountIDs,
            chatType: args.chatType,
            sender: args.sender,
            mediaTypes: args.mediaTypes,
            dateAfter: args.dateAfter,
            dateBefore: args.dateBefore,
            excludeLowPriority: args.excludeLowPriority,
            includeMuted: args.includeMuted,
            limit: args.limit ?? 25,
            cursor: args.cursor,
            direction: args.direction,
          },
        });
      } catch (apiErr) {
        const offlineRows = queryOfflineSqliteFts({
          query: args.query || "",
          limit: args.limit ?? 25,
        });
        return {
          mode: "offline-sqlite-fts5-fallback",
          apiError: apiErr.message,
          items: offlineRows,
        };
      }
    }

    case "beeper_send_message": {
      const attachment = args.filePath ? resolveOutboxFile(args.filePath) : "";
      await ensureDesktopServerRunning();
      if (attachment) {
        const sub = args.asVoiceNote ? "voice" : "file";
        const cliArgs = ["send", sub, "--chat", args.chatID, "--file", attachment, "-y"];
        if (args.text) cliArgs.push("--text", args.text);
        if (args.replyToMessageID) cliArgs.push("--reply-to", args.replyToMessageID);
        return runBeeperCli(cliArgs, 60000);
      }
      if (!args.text) {
        throw new Error("Either `text` or `filePath` is required to send a message.");
      }
      const body = { text: args.text };
      if (args.replyToMessageID) body.replyToMessageID = args.replyToMessageID;
      return await callBeeperApi("POST", `/v1/chats/${encodeURIComponent(args.chatID)}/messages`, { body });
    }

    case "beeper_stage_draft": {
      const attachment = args.filePath && !args.clear ? resolveOutboxFile(args.filePath) : "";
      await ensureDesktopServerRunning();
      const chatPath = `/v1/chats/${encodeURIComponent(args.chatID)}`;
      if (args.clear) {
        await callBeeperApi("PATCH", chatPath, { body: { draft: null } });
        return { cleared: true, chatID: args.chatID };
      }
      if (args.overwrite !== true) {
        const currentChat = await callBeeperApi("GET", chatPath, {
          query: { maxParticipantCount: 1 },
          autoStart: false,
        });
        const existingDraft = currentChat?.draft;
        const existingText = String(existingDraft?.text ?? currentChat?.draftText ?? "").trim();
        const hasAttachment = Boolean(existingDraft?.attachment || existingDraft?.file || existingDraft?.filePath);
        if (existingText || hasAttachment) {
          return {
            staged: false,
            skipped: true,
            chatID: args.chatID,
            reason: "Existing draft preserved; pass `overwrite: true` to replace it.",
            existingDraft: existingDraft || { text: existingText },
          };
        }
      } else {
        await callBeeperApi("PATCH", chatPath, { body: { draft: null } });
      }
      if (attachment) {
        const cliArgs = ["chats", "draft", "--chat", args.chatID, "--file", attachment, "-y"];
        if (args.text) cliArgs.push("--text", args.text);
        return runBeeperCli(cliArgs, 45000);
      }
      if (typeof args.text !== "string") {
        throw new Error("Provide `text` (or `filePath`) when staging a draft, or set `clear: true`.");
      }
      await callBeeperApi("PATCH", chatPath, { body: { draft: { text: args.text } } });
      return { staged: true, chatID: args.chatID, length: args.text.length, silentZeroFocus: true };
    }

    case "beeper_start_chat": {
      const user = {};
      if (args.userID) user.id = args.userID;
      if (args.phoneNumber) user.phoneNumber = args.phoneNumber;
      if (args.email) user.email = args.email;
      if (args.username) user.username = args.username;
      if (args.fullName) user.fullName = args.fullName;
      if (Object.keys(user).length === 0) {
        throw new Error("Provide at least one identifier (`phoneNumber`, `email`, `username`, or `userID`).");
      }
      const body = {
        accountID: args.accountID,
        user,
        allowInvite: args.allowInvite !== false,
      };
      if (args.messageText) body.messageText = args.messageText;
      return await callBeeperApi("POST", "/v1/chats/start", { body });
    }

    case "beeper_edit_message": {
      return await callBeeperApi(
        "PUT",
        `/v1/chats/${encodeURIComponent(args.chatID)}/messages/${encodeURIComponent(args.messageID)}`,
        { body: { text: args.text } }
      );
    }

    case "beeper_delete_message": {
      return await callBeeperApi(
        "DELETE",
        `/v1/chats/${encodeURIComponent(args.chatID)}/messages/${encodeURIComponent(args.messageID)}`,
        { query: { forEveryone: args.forEveryone ? true : undefined } }
      );
    }

    case "beeper_react": {
      const encChat = encodeURIComponent(args.chatID);
      const encMsg = encodeURIComponent(args.messageID);
      if (args.remove) {
        return await callBeeperApi(
          "DELETE",
          `/v1/chats/${encChat}/messages/${encMsg}/reactions/${encodeURIComponent(args.reactionKey)}`
        );
      }
      return await callBeeperApi("POST", `/v1/chats/${encChat}/messages/${encMsg}/reactions`, {
        body: { reactionKey: args.reactionKey },
      });
    }

    case "beeper_update_chat": {
      const encChat = encodeURIComponent(args.chatID);
      const results = {};
      if (args.markRead === true) {
        results.read = await callBeeperApi("POST", `/v1/chats/${encChat}/read`, { body: {} });
      } else if (args.markRead === false) {
        results.unread = await callBeeperApi("POST", `/v1/chats/${encChat}/unread`, { body: {} });
      }
      const patch = {};
      for (const k of ["isArchived", "isPinned", "isMuted", "isLowPriority", "title", "messageExpirySeconds"]) {
        if (args[k] !== undefined) patch[k] = args[k];
      }
      if (Object.keys(patch).length > 0) {
        results.updated = await callBeeperApi("PATCH", `/v1/chats/${encChat}`, { body: patch });
      }
      return { chatID: args.chatID, ...results };
    }

    case "beeper_set_reminder": {
      const encChat = encodeURIComponent(args.chatID);
      if (args.clear) {
        return await callBeeperApi("DELETE", `/v1/chats/${encChat}/reminders`);
      }
      if (!args.remindAt) throw new Error("Provide ISO-8601 `remindAt`, or set `clear: true`.");
      return await callBeeperApi("POST", `/v1/chats/${encChat}/reminders`, {
        body: {
          reminder: {
            remindAt: args.remindAt,
            dismissOnIncomingMessage: args.dismissOnIncomingMessage !== false,
          },
        },
      });
    }

    case "beeper_search_contacts": {
      return await callBeeperApi("GET", `/v1/accounts/${encodeURIComponent(args.accountID)}/contacts`, {
        query: { query: args.query },
      });
    }

    case "beeper_download_attachment": {
      return await callBeeperApi("POST", "/v1/assets/download", {
        body: { url: args.url },
      });
    }

    case "beeper_offline_fts_search": {
      const items = queryOfflineSqliteFts({
        query: args.query || "",
        protocol: args.protocol || "",
        limit: args.limit ?? 25,
      });
      return { count: items.length, items };
    }

    default:
      throw new Error(`Unknown Beeper tool: ${name}`);
  }
}

let framingMode = "ndjson";
let stdinBuf = Buffer.alloc(0);
let rpcQueue = Promise.resolve();

function sendJsonRpc(msg) {
  const body = JSON.stringify(msg);
  if (framingMode === "content-length") {
    const len = Buffer.byteLength(body, "utf8");
    process.stdout.write(`Content-Length: ${len}\r\n\r\n${body}`);
  } else {
    process.stdout.write(body + "\n");
  }
}

async function processPayload(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return;
  let req;
  try {
    req = JSON.parse(trimmed);
  } catch {
    return;
  }
  if (!req || typeof req !== "object" || req.id === undefined || req.id === null) {
    return;
  }

  try {
    if (req.method === "initialize") {
      const requested = req.params?.protocolVersion || "2025-03-26";
      const protocolVersion = SUPPORTED_PROTOCOLS.has(requested) ? requested : "2025-03-26";
      sendJsonRpc({
        jsonrpc: "2.0",
        id: req.id,
        result: {
          protocolVersion,
          capabilities: { tools: {} },
          serverInfo: { name: "beeper-bridge", version: "1.0.0" },
        },
      });
    } else if (req.method === "ping") {
      sendJsonRpc({ jsonrpc: "2.0", id: req.id, result: {} });
    } else if (req.method === "tools/list") {
      sendJsonRpc({ jsonrpc: "2.0", id: req.id, result: { tools: TOOLS } });
    } else if (req.method === "resources/list") {
      sendJsonRpc({ jsonrpc: "2.0", id: req.id, result: { resources: [] } });
    } else if (req.method === "prompts/list") {
      sendJsonRpc({ jsonrpc: "2.0", id: req.id, result: { prompts: [] } });
    } else if (req.method === "tools/call") {
      const toolName = req.params?.name;
      const toolArgs = req.params?.arguments || {};
      const beeperPeer =
        (!IS_MAC || Boolean((process.env.BEEPER_PEER || "").trim())) && toolName !== "beeper_configure_token"
          ? resolveBeeperPeer()
          : null;
      const canProxy = Boolean(beeperPeer);
      let localWasReachable = false;
      try {
        // On non-macOS hosts (or when BEEPER_PEER is set), if local Beeper Desktop (:23373) is not running/signed in,
        // seamlessly proxy to the configured remote peer over Tailscale Peer Mesh (unless running offline FTS on a populated local DB).
        if (canProxy) {
          const localInfo = await pingDesktopServer();
          localWasReachable = Boolean(localInfo);
          if (!localInfo) {
            let useLocalOffline = false;
            if (toolName === "beeper_offline_fts_search" && fs.existsSync(INDEX_DB_PATH)) {
              try {
                const c = runSqliteJson(INDEX_DB_PATH, "SELECT count(*) AS n FROM mx_room_messages WHERE isDeleted=0;");
                useLocalOffline = Boolean(c?.[0]?.n > 0);
              } catch {}
            }
            if (!useLocalOffline) {
              const proxied = await proxyBeeperToPeer(toolName, toolArgs, beeperPeer);
              sendJsonRpc({ jsonrpc: "2.0", id: req.id, result: proxied });
              return;
            }
          }
        }
        const result = await handleToolCall(toolName, toolArgs);
        sendJsonRpc({
          jsonrpc: "2.0",
          id: req.id,
          result: {
            content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
          },
        });
      } catch (toolErr) {
        // Never blindly retry mutating tools over Peer Mesh after an error when local Beeper was reachable
        // (prevents duplicate sends, edits, deletes, reactions, or reminders).
        const safeToFallbackProxy =
          canProxy &&
          !MUTATING_TOOLS.has(toolName) &&
          (!localWasReachable || (isTransportConnectError(toolErr) && !(await pingDesktopServer())));
        if (safeToFallbackProxy) {
          try {
            const proxied = await proxyBeeperToPeer(toolName, toolArgs, beeperPeer);
            sendJsonRpc({ jsonrpc: "2.0", id: req.id, result: proxied });
            return;
          } catch {}
        }
        sendJsonRpc({
          jsonrpc: "2.0",
          id: req.id,
          result: {
            isError: true,
            content: [{ type: "text", text: `Error: ${toolErr.message || String(toolErr)}` }],
          },
        });
      }
    } else {
      sendJsonRpc({
        jsonrpc: "2.0",
        id: req.id,
        error: { code: -32601, message: `Method not found: ${req.method}` },
      });
    }
  } catch (err) {
    sendJsonRpc({
      jsonrpc: "2.0",
      id: req.id,
      error: { code: -32603, message: err.message || String(err) },
    });
  }
}

function drainStdinBuffer() {
  while (stdinBuf.length > 0) {
    let start = 0;
    while (
      start < stdinBuf.length &&
      (stdinBuf[start] === 0x20 || stdinBuf[start] === 0x09 || stdinBuf[start] === 0x0d || stdinBuf[start] === 0x0a)
    ) {
      start++;
    }
    if (start > 0) stdinBuf = stdinBuf.subarray(start);
    if (stdinBuf.length === 0) break;

    const firstByte = stdinBuf[0];
    if (firstByte !== 0x7b && firstByte !== 0x5b) {
      const headPreview = stdinBuf.subarray(0, Math.min(stdinBuf.length, 64)).toString("ascii");
      if (/^[A-Za-z0-9-]+\s*:/.test(headPreview)) {
        let sepIdx = stdinBuf.indexOf("\r\n\r\n");
        let sepLen = 4;
        if (sepIdx === -1) {
          sepIdx = stdinBuf.indexOf("\n\n");
          sepLen = 2;
        }
        if (sepIdx === -1) break;
        const headerStr = stdinBuf.subarray(0, sepIdx).toString("ascii");
        const m = headerStr.match(/content-length\s*:\s*(\d+)/i);
        if (!m) {
          stdinBuf = stdinBuf.subarray(sepIdx + sepLen);
          continue;
        }
        const contentLen = parseInt(m[1], 10);
        const totalNeeded = sepIdx + sepLen + contentLen;
        if (stdinBuf.length < totalNeeded) break;
        const payload = stdinBuf.subarray(sepIdx + sepLen, totalNeeded).toString("utf8");
        stdinBuf = stdinBuf.subarray(totalNeeded);
        framingMode = "content-length";
        rpcQueue = rpcQueue.then(() => processPayload(payload)).catch(() => {});
        continue;
      }
    }

    const nlIdx = stdinBuf.indexOf(0x0a);
    if (nlIdx === -1) break;
    const line = stdinBuf.subarray(0, nlIdx).toString("utf8");
    stdinBuf = stdinBuf.subarray(nlIdx + 1);
    rpcQueue = rpcQueue.then(() => processPayload(line)).catch(() => {});
  }
}

process.stdin.on("data", (chunk) => {
  const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, "utf8");
  stdinBuf = stdinBuf.length === 0 ? buf : Buffer.concat([stdinBuf, buf]);
  drainStdinBuffer();
});

process.stdin.on("end", () => {
  if (stdinBuf.length > 0) {
    const tail = stdinBuf.toString("utf8").trim();
    stdinBuf = Buffer.alloc(0);
    if (tail && !/^content-length\s*:/i.test(tail)) {
      rpcQueue = rpcQueue.then(() => processPayload(tail)).catch(() => {});
    }
  }
});
