#!/usr/bin/env node
/**
 * Tailscale Sovereign Control MCP Server (`tailscale-admin`).
 *
 * Unifies:
 *  1) Tailscale Control Plane REST API v2 via environment variables (`TAILSCALE_OAUTH_CLIENT_ID` +
 *     `TAILSCALE_OAUTH_CLIENT_SECRET`, or `TAILSCALE_API_KEY`, plus optional `TAILSCALE_TAILNET`)
 *     or optional 1Password CLI (`op://${OP_VAULT}/Tailscale OAuth/client_id` & `client_secret`).
 *  2) Local Tailscale CLI (macOS `/Applications/Tailscale.app/Contents/MacOS/Tailscale`, Linux `tailscale`, or Windows `tailscale.exe`)
 *     for local node status, up/down, Mullvad/custom exit nodes, ping, netcheck, and Taildrop.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const IS_WIN = process.platform === "win32";
const SUPPORTED = new Set(["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"]);
const API_BASE = "https://api.tailscale.com/api/v2";
const API_ORIGIN = "https://api.tailscale.com";
const OP_VAULT = String(process.env.OP_VAULT || "Bot").trim() || "Bot";
const OP_TOKEN_FILE = path.join(os.homedir(), ".config", "op", "bot-service-token");

function findFirstExisting(candidates, fallback) {
  for (const cand of candidates) {
    if (!cand) continue;
    try {
      if (fs.existsSync(cand) && fs.statSync(cand).isFile()) return cand;
    } catch {
      // ignore stat errors
    }
  }
  return fallback;
}

const OP_BIN = IS_WIN
  ? findFirstExisting(
      [
        process.env.LOCALAPPDATA
          ? path.join(process.env.LOCALAPPDATA, "Microsoft", "WinGet", "Links", "op.exe")
          : "",
        process.env.ProgramFiles
          ? path.join(process.env.ProgramFiles, "1Password CLI", "op.exe")
          : "",
        "C:\\Program Files\\1Password CLI\\op.exe",
      ],
      "op.exe"
    )
  : findFirstExisting(["/opt/homebrew/bin/op", "/usr/local/bin/op"], "op");

const TS_BIN = IS_WIN
  ? findFirstExisting(
      [
        process.env.ProgramFiles ? path.join(process.env.ProgramFiles, "Tailscale", "tailscale.exe") : "",
        "C:\\Program Files\\Tailscale\\tailscale.exe",
      ],
      "tailscale.exe"
    )
  : findFirstExisting(
      [
        path.join(os.homedir(), ".local", "bin", "tailscale"),
        "/opt/homebrew/bin/tailscale",
        "/usr/local/bin/tailscale",
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
      ],
      "tailscale"
    );

let tokenCache = null; // { accessToken, expiresAt }
let tokenPromise = null;
let cachedTailnet = null;
let lastOpError = "";

function sanitizeOpStderr(raw) {
  return String(raw || "")
    .replace(/ops_[A-Za-z0-9._-]+/g, "[REDACTED_TOKEN]")
    .replace(/tskey-[A-Za-z0-9._-]+/g, "[REDACTED_KEY]")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 260);
}

function readOpSecret(ref) {
  try {
    const env = { ...process.env };
    if (!env.OP_SERVICE_ACCOUNT_TOKEN && fs.existsSync(OP_TOKEN_FILE)) {
      env.OP_SERVICE_ACCOUNT_TOKEN = fs.readFileSync(OP_TOKEN_FILE, "utf8").trim();
    }
    const out = execFileSync(OP_BIN, ["read", ref], {
      encoding: "utf8",
      env,
      timeout: 15_000,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    }).trim();
    lastOpError = "";
    return out;
  } catch (e) {
    const stderr = sanitizeOpStderr(e?.stderr || e?.message || "");
    lastOpError = stderr ? `1Password CLI (${OP_BIN}) error: ${stderr}` : `1Password CLI (${OP_BIN}) failed`;
    return "";
  }
}

function getTailnet() {
  if (cachedTailnet) return cachedTailnet;
  const envTn = (process.env.TAILSCALE_TAILNET || "").trim();
  if (envTn) {
    cachedTailnet = envTn;
    return cachedTailnet;
  }
  const opTn = readOpSecret(`op://${OP_VAULT}/Tailscale OAuth/tailnet`);
  cachedTailnet = opTn || "-";
  return cachedTailnet;
}

function getOAuthCredentials() {
  const envId = (process.env.TAILSCALE_OAUTH_CLIENT_ID || "").trim();
  const envSecret = (process.env.TAILSCALE_OAUTH_CLIENT_SECRET || "").trim();
  const clientId = envId || readOpSecret(`op://${OP_VAULT}/Tailscale OAuth/client_id`);
  const clientSecret = envSecret || readOpSecret(`op://${OP_VAULT}/Tailscale OAuth/client_secret`);
  if (!clientId || !clientSecret) {
    const detail = lastOpError ? ` (${lastOpError})` : "";
    throw new Error(
      `Tailscale credentials not found. Set TAILSCALE_OAUTH_CLIENT_ID & TAILSCALE_OAUTH_CLIENT_SECRET (or TAILSCALE_API_KEY), or store them in 1Password op://${OP_VAULT}/Tailscale OAuth.${detail}`
    );
  }
  return { clientId, clientSecret };
}

async function getAccessToken(forceRefresh = false) {
  const hasEnvOAuth = Boolean(
    (process.env.TAILSCALE_OAUTH_CLIENT_ID || "").trim() &&
      (process.env.TAILSCALE_OAUTH_CLIENT_SECRET || "").trim()
  );
  const envApiKey = (process.env.TAILSCALE_API_KEY || "").trim();
  if (!hasEnvOAuth && envApiKey) {
    return envApiKey;
  }

  const now = Date.now();
  if (!forceRefresh && tokenCache && tokenCache.expiresAt - now > 120_000) {
    return tokenCache.accessToken;
  }
  if (forceRefresh) {
    tokenCache = null;
  }
  if (tokenPromise) {
    return tokenPromise;
  }

  const inFlight = (async () => {
    const { clientId, clientSecret } = getOAuthCredentials();
    const body = new URLSearchParams({
      client_id: clientId,
      client_secret: clientSecret,
      grant_type: "client_credentials",
    });
    const res = await fetch(`${API_BASE}/oauth/token`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
      body,
      signal: AbortSignal.timeout(20_000),
    });
    if (!res.ok) {
      const errText = await res.text().catch(() => "");
      throw new Error(`Tailscale OAuth token exchange failed (HTTP ${res.status}): ${errText.slice(0, 300)}`);
    }
    const data = await res.json();
    if (!data.access_token) {
      throw new Error("Tailscale OAuth token endpoint did not return access_token.");
    }
    const expiresInSec = Number(data.expires_in || 3600);
    tokenCache = {
      accessToken: data.access_token,
      expiresAt: Date.now() + expiresInSec * 1000,
    };
    return tokenCache.accessToken;
  })();

  tokenPromise = inFlight;
  try {
    return await inFlight;
  } finally {
    if (tokenPromise === inFlight) {
      tokenPromise = null;
    }
  }
}

export function validateApiPath(rawPath, tailnetOverride = null) {
  const p = String(rawPath || "").trim();
  if (!p.startsWith("/") || p.startsWith("//") || /^\/\\/.test(p)) {
    throw new Error(
      "Tailscale API path must start with a single '/' (absolute URLs and scheme-relative '//' paths are forbidden)."
    );
  }
  if (/[\r\n\0]/.test(p)) {
    throw new Error("Tailscale API path contains forbidden control characters.");
  }
  const tn = encodeURIComponent(tailnetOverride !== null ? tailnetOverride : getTailnet());
  const normalizedPath = p.replaceAll("{tailnet}", tn);
  let parsed;
  try {
    parsed = new URL(`${API_BASE}${normalizedPath}`);
  } catch {
    throw new Error(`Invalid Tailscale API path: '${p}'`);
  }
  if (parsed.origin !== API_ORIGIN || !parsed.pathname.startsWith("/api/v2/")) {
    throw new Error("Tailscale API path must resolve strictly under https://api.tailscale.com/api/v2/.");
  }
  return { normalizedPath, url: parsed.toString() };
}

async function tsApi(method, apiPath, { body = undefined, headers = {}, rawText = false } = {}) {
  const { normalizedPath, url } = validateApiPath(apiPath);

  const doFetch = async (forceRefresh) => {
    const token = await getAccessToken(forceRefresh);
    const reqHeaders = {
      Authorization: `Bearer ${token}`,
      Accept: rawText ? "application/hujson, application/json, text/plain" : "application/json",
      ...headers,
    };
    let reqBody;
    if (body !== undefined && body !== null) {
      if (typeof body === "string") {
        reqBody = body;
        if (!reqHeaders["Content-Type"]) reqHeaders["Content-Type"] = "application/hujson";
      } else {
        reqBody = JSON.stringify(body);
        if (!reqHeaders["Content-Type"]) reqHeaders["Content-Type"] = "application/json";
      }
    }
    return fetch(url, {
      method,
      headers: reqHeaders,
      body: reqBody,
      signal: AbortSignal.timeout(20_000),
    });
  };

  let res = await doFetch(false);
  if (res.status === 401) {
    res = await doFetch(true);
  }

  const etag = res.headers.get("etag");
  const contentType = res.headers.get("content-type") || "";
  const text = await res.text();

  if (!res.ok) {
    throw new Error(`Tailscale API ${method} ${normalizedPath} failed (HTTP ${res.status}): ${text.slice(0, 800)}`);
  }

  if (rawText) {
    return { status: res.status, etag, contentType, text };
  }
  if (!text) return { status: res.status, etag, data: {} };
  try {
    return { status: res.status, etag, data: JSON.parse(text) };
  } catch {
    return { status: res.status, etag, text };
  }
}

function summarizeDevice(d) {
  const advertised = d.advertisedRoutes || [];
  const enabled = d.enabledRoutes || [];
  const isExitNode =
    advertised.includes("0.0.0.0/0") ||
    advertised.includes("::/0") ||
    enabled.includes("0.0.0.0/0") ||
    enabled.includes("::/0");
  const expired = d.expires ? (!d.keyExpiryDisabled && new Date(d.expires).getTime() < Date.now()) : false;
  return {
    id: d.id,
    nodeId: d.nodeId,
    hostname: d.hostname,
    name: d.name,
    os: d.os,
    clientVersion: d.clientVersion,
    addresses: d.addresses || [],
    user: d.user,
    connectedToControl: Boolean(d.connectedToControl),
    lastSeen: d.lastSeen,
    created: d.created,
    authorized: d.authorized,
    keyExpiryDisabled: Boolean(d.keyExpiryDisabled),
    expires: d.expires,
    expired,
    tags: d.tags || [],
    isExternal: Boolean(d.isExternal),
    isExitNode,
    advertisedRoutes: advertised,
    enabledRoutes: enabled,
    updateAvailable: Boolean(d.updateAvailable),
  };
}

export function matchDeviceFromList(devices, identifier) {
  const needle = String(identifier || "").trim().toLowerCase();
  if (!needle) throw new Error("Provide a device identifier (hostname, Tailscale IP, nodeId, or numeric id).");

  // 1) Exact unique identifiers (numeric id, nodeId, or exact Tailscale IP)
  const uniqueMatches = devices.filter(
    (d) =>
      String(d.id || "").toLowerCase() === needle ||
      String(d.nodeId || "").toLowerCase() === needle ||
      (d.addresses || []).some((ip) => String(ip).toLowerCase() === needle)
  );
  if (uniqueMatches.length === 1) return uniqueMatches[0];
  if (uniqueMatches.length > 1) {
    const list = uniqueMatches.map((d) => `${d.hostname} (id=${d.id}, nodeId=${d.nodeId || ""})`).join(", ");
    throw new Error(`Ambiguous device identifier '${identifier}' matched multiple devices: ${list}. Specify an exact numeric device id.`);
  }

  // 2) Hostname / FQDN / short-name matches (reject ambiguity so destructive actions can never hit the wrong machine)
  const nameMatches = devices.filter((d) => {
    const shortName = String(d.name || "").split(".")[0].toLowerCase();
    return (
      String(d.hostname || "").toLowerCase() === needle ||
      String(d.name || "").toLowerCase() === needle ||
      shortName === needle
    );
  });
  if (nameMatches.length === 1) return nameMatches[0];
  if (nameMatches.length > 1) {
    const list = nameMatches
      .map((d) => `${d.hostname} [name=${d.name || ""}, id=${d.id}, ip=${(d.addresses || [])[0] || ""}]`)
      .join("; ");
    throw new Error(
      `Ambiguous device '${identifier}' matched ${nameMatches.length} devices: ${list}. Re-run with the exact numeric device id, nodeId, or Tailscale IP.`
    );
  }

  const avail = devices.map((d) => `${d.hostname} (${d.id}, ${(d.addresses || [])[0] || ""})`).join(", ");
  throw new Error(`No Tailscale device matched '${identifier}'. Available devices: ${avail || "none"}`);
}

async function resolveDevice(identifier) {
  const { data } = await tsApi("GET", "/tailnet/{tailnet}/devices?fields=all");
  return matchDeviceFromList(data.devices || [], identifier);
}

function runLocalTs(args, timeoutMs = 15_000) {
  try {
    return execFileSync(TS_BIN, args, {
      encoding: "utf8",
      timeout: timeoutMs,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    }).trim();
  } catch (e) {
    const stderr = (e.stderr || "").toString().trim();
    const stdout = (e.stdout || "").toString().trim();
    throw new Error(`tailscale ${args.join(" ")} failed: ${stderr || stdout || e.message}`);
  }
}

function textResult(obj) {
  return {
    content: [{ type: "text", text: typeof obj === "string" ? obj : JSON.stringify(obj, null, 2) }],
  };
}

const TOOLS = [
  {
    name: "ts_devices_list",
    description:
      "List all devices in your Tailscale tailnet via Control Plane API v2 with optional filters (query, os, online_only, expired_only).",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Optional case-insensitive filter matching hostname, name, IP, user, or tag." },
        os: { type: "string", description: "Optional OS filter (e.g. macOS, windows, android, linux, iOS)." },
        online_only: { type: "boolean", default: false },
        expired_only: { type: "boolean", default: false },
      },
    },
  },
  {
    name: "ts_device_get",
    description:
      "Get full control-plane details and advertised/enabled routes for a single Tailscale device by hostname (e.g. 'mac-workstation', 'win-workstation', 'linux-server'), IP, nodeId, or numeric id.",
    inputSchema: {
      type: "object",
      properties: {
        device: { type: "string", description: "Hostname, Tailscale IP, nodeId, or numeric device ID." },
      },
      required: ["device"],
    },
  },
  {
    name: "ts_device_update",
    description:
      "Update a Tailscale device via Control Plane API v2: rename, authorize/deauthorize, toggle key expiry, set ACL tags, approve subnet/exit-node routes, set custom IPv4, or expire node key.",
    inputSchema: {
      type: "object",
      properties: {
        device: { type: "string", description: "Hostname, Tailscale IP, nodeId, or numeric device ID." },
        action: {
          type: "string",
          enum: ["rename", "authorize", "key_expiry", "set_tags", "set_routes", "set_ip", "expire_key"],
        },
        name: { type: "string", description: "For action='rename': new hostname or FQDN (empty string resets to OS hostname)." },
        authorized: { type: "boolean", description: "For action='authorize'." },
        key_expiry_disabled: { type: "boolean", description: "For action='key_expiry'." },
        tags: { type: "array", items: { type: "string" }, description: "For action='set_tags' (e.g. ['tag:server'])." },
        routes: { type: "array", items: { type: "string" }, description: "For action='set_routes' (enabled CIDRs, e.g. ['0.0.0.0/0', '::/0'])." },
        ipv4: { type: "string", description: "For action='set_ip' (Tailscale CGNAT IPv4 address)." },
      },
      required: ["device", "action"],
    },
  },
  {
    name: "ts_device_delete",
    description:
      "Permanently delete/remove a device from the Tailscale tailnet (DELETE /device/{id}). Requires confirm_hostname matching the target device's hostname as a safety guard.",
    inputSchema: {
      type: "object",
      properties: {
        device: { type: "string", description: "Hostname, Tailscale IP, nodeId, or numeric device ID." },
        confirm_hostname: { type: "string", description: "Must match the target device's exact hostname (case-insensitive) to confirm deletion." },
      },
      required: ["device", "confirm_hostname"],
    },
  },
  {
    name: "ts_dns_get",
    description:
      "Inspect the complete Tailscale tailnet DNS configuration (MagicDNS, global nameservers, overrideLocalDns, search paths, Split DNS).",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "ts_dns_update",
    description:
      "Update Tailscale tailnet DNS settings: MagicDNS preference, global nameservers, search paths, Split DNS entries (pass null for a domain to delete it), or full DNS configuration.",
    inputSchema: {
      type: "object",
      properties: {
        action: {
          type: "string",
          enum: ["set_preferences", "set_nameservers", "set_searchpaths", "patch_split_dns", "replace_split_dns", "set_configuration"],
        },
        magic_dns: { type: "boolean", description: "For action='set_preferences'." },
        dns: { type: "array", items: { type: "string" }, description: "For action='set_nameservers'." },
        search_paths: { type: "array", items: { type: "string" }, description: "For action='set_searchpaths'." },
        split_dns: {
          type: "object",
          description: "For 'patch_split_dns' or 'replace_split_dns': map of domain -> array of nameserver IPs (or null to remove domain in patch).",
        },
        configuration: {
          type: "object",
          description: "For action='set_configuration': payload for POST /tailnet/{tailnet}/dns/configuration.",
        },
      },
      required: ["action"],
    },
  },
  {
    name: "ts_acl_get",
    description: "Read the tailnet ACL / grants policy file (HuJSON text + ETag).",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "ts_acl_validate_or_set",
    description:
      "Validate or apply a Tailscale ACL / grants policy update. Defaults to validate_only=true; when applying, enforces ETag optimistic locking. Applying requires TAILSCALE_ADMIN_ALLOW_PRIVILEGED=1.",
    inputSchema: {
      type: "object",
      properties: {
        policy: { type: "string", description: "Full HuJSON or JSON policy document string." },
        validate_only: { type: "boolean", default: true, description: "If true (default), only validates via /acl/validate without applying." },
        etag: { type: "string", description: "Optional ETag from ts_acl_get (auto-fetched if omitted when applying)." },
      },
      required: ["policy"],
    },
  },
  {
    name: "ts_keys_manage",
    description:
      "List tailnet auth/API keys, inspect a key, create a new pre-auth key (requires TAILSCALE_ADMIN_ALLOW_PRIVILEGED=1), or delete a key.",
    inputSchema: {
      type: "object",
      properties: {
        action: { type: "string", enum: ["list", "get", "create_auth_key", "delete"] },
        key_id: { type: "string", description: "Key ID for 'get' or 'delete'." },
        description: { type: "string", description: "For 'create_auth_key'." },
        reusable: { type: "boolean", default: false, description: "For 'create_auth_key'." },
        ephemeral: { type: "boolean", default: false, description: "For 'create_auth_key'." },
        preauthorized: { type: "boolean", default: true, description: "For 'create_auth_key'." },
        tags: { type: "array", items: { type: "string" }, description: "Optional tags for 'create_auth_key' (e.g. ['tag:server'])." },
        expiry_seconds: { type: "integer", default: 86400, description: "TTL in seconds (max 7776000 = 90 days)." },
      },
      required: ["action"],
    },
  },
  {
    name: "ts_tailnet_settings",
    description:
      "Read or update tailnet-wide settings (device approval, key expiry, flow logs, posture, regional routing; updating requires TAILSCALE_ADMIN_ALLOW_PRIVILEGED=1) or inspect recent configuration audit logs.",
    inputSchema: {
      type: "object",
      properties: {
        action: { type: "string", enum: ["get_settings", "update_settings", "get_audit_logs"] },
        patch: { type: "object", description: "For 'update_settings': JSON fields to PATCH on /tailnet/{tailnet}/settings." },
        hours_back: { type: "number", default: 24, description: "For 'get_audit_logs': lookback window in hours (default 24)." },
      },
      required: ["action"],
    },
  },
  {
    name: "ts_api_raw",
    description:
      "Authenticated escape-hatch call to any Tailscale REST API v2 endpoint (e.g. '/tailnet/{tailnet}/users', '/tailnet/{tailnet}/services', '/tailnet/{tailnet}/webhooks'). '{tailnet}' is substituted automatically. Methods other than GET require TAILSCALE_ADMIN_ALLOW_PRIVILEGED=1.",
    inputSchema: {
      type: "object",
      properties: {
        method: { type: "string", enum: ["GET", "POST", "PUT", "PATCH", "DELETE"], default: "GET" },
        path: { type: "string", description: "API v2 path starting with '/', e.g. '/tailnet/{tailnet}/users'." },
        body: { description: "Optional JSON object or string request body." },
      },
      required: ["path"],
    },
  },
  {
    name: "ts_local_status",
    description:
      "Inspect the local Tailscale node (macOS/Windows): backend state, self/peers status, active exit node, Tailnet Lock status, optional exit-node list (including Mullvad), and optional netcheck.",
    inputSchema: {
      type: "object",
      properties: {
        include_exit_nodes: { type: "boolean", default: false, description: "Include `tailscale exit-node list` (shows Mullvad & tailnet exit nodes)." },
        include_netcheck: { type: "boolean", default: false, description: "Include `tailscale netcheck` DERP/NAT diagnostics." },
        include_prefs: { type: "boolean", default: false, description: "Include local `tailscale debug prefs`." },
      },
    },
  },
  {
    name: "ts_local_control",
    description:
      "Control the local Tailscale daemon (macOS/Windows): connect (`up`), disconnect (`down`), set/clear exit node (including Mullvad), suggest exit node, update local flags (`set_prefs`), ping a peer, send files via Taildrop, or inspect serve/funnel status.",
    inputSchema: {
      type: "object",
      properties: {
        action: {
          type: "string",
          enum: ["up", "down", "set_exit_node", "suggest_exit_node", "set_prefs", "ping", "file_send", "serve_status", "funnel_status"],
        },
        exit_node: { type: "string", description: "For 'set_exit_node': exit node hostname/IP, or empty string '' to disable exit node." },
        allow_lan_access: { type: "boolean", description: "Optional for 'set_exit_node': allow local LAN access while using exit node." },
        accept_dns: { type: "boolean", description: "Optional for 'set_prefs'." },
        accept_routes: { type: "boolean", description: "Optional for 'set_prefs'." },
        shields_up: { type: "boolean", description: "Optional for 'set_prefs'." },
        ssh: { type: "boolean", description: "Optional for 'set_prefs'." },
        target: { type: "string", description: "Peer hostname or IP for 'ping' or 'file_send'." },
        files: { type: "array", items: { type: "string" }, description: "Absolute local file paths for 'file_send' (Taildrop)." },
      },
      required: ["action"],
    },
  },
];

// Actions that can let a new device or person into the tailnet, or rewrite who may reach what.
// They run only when the user has set TAILSCALE_ADMIN_ALLOW_PRIVILEGED=1 in the server's environment
// (the PreToolUse guards also ask before each one). Returns "" when the call may proceed.
export const PRIVILEGED_ENV = "TAILSCALE_ADMIN_ALLOW_PRIVILEGED";

export function privilegedActionError(name, args = {}, env = process.env) {
  const a = args || {};
  let what = "";
  if (name === "ts_keys_manage" && a.action === "create_auth_key") what = "Creating a Tailscale auth key";
  else if (name === "ts_acl_validate_or_set" && a.validate_only === false) what = "Applying a Tailscale ACL policy";
  else if (name === "ts_tailnet_settings" && a.action === "update_settings") what = "Changing tailnet settings";
  else if (name === "ts_api_raw" && String(a.method || "GET").toUpperCase() !== "GET") what = "A non-GET ts_api_raw call";
  if (!what) return "";
  if (/^(?:1|true|yes)$/i.test(String(env[PRIVILEGED_ENV] || "").trim())) return "";
  return (
    `${what} is disabled. To allow it, set ${PRIVILEGED_ENV}=1 in the env of the tailscale-admin MCP ` +
    "server (mcp_config.json) and restart it; each call still asks for confirmation."
  );
}

async function handleTool(name, args) {
  const privilegedError = privilegedActionError(name, args);
  if (privilegedError) throw new Error(privilegedError);
  if (name === "ts_devices_list") {
    const { data } = await tsApi("GET", "/tailnet/{tailnet}/devices?fields=all");
    let list = (data.devices || []).map(summarizeDevice);
    if (args.query) {
      const q = String(args.query).toLowerCase();
      list = list.filter((d) =>
        [d.hostname, d.name, d.user, d.os, ...(d.addresses || []), ...(d.tags || [])]
          .filter(Boolean)
          .some((v) => String(v).toLowerCase().includes(q))
      );
    }
    if (args.os) {
      const osq = String(args.os).toLowerCase();
      list = list.filter((d) => String(d.os || "").toLowerCase().includes(osq));
    }
    if (args.online_only) list = list.filter((d) => d.connectedToControl);
    if (args.expired_only) list = list.filter((d) => d.expired);
    return textResult({ tailnet: getTailnet(), count: list.length, devices: list });
  }

  if (name === "ts_device_get") {
    const dev = await resolveDevice(args.device);
    const [detail, routes] = await Promise.all([
      tsApi("GET", `/device/${encodeURIComponent(dev.id)}?fields=all`),
      tsApi("GET", `/device/${encodeURIComponent(dev.id)}/routes`).catch(() => ({ data: null })),
    ]);
    return textResult({
      summary: summarizeDevice(detail.data || dev),
      routes: routes.data,
      raw: detail.data,
    });
  }

  if (name === "ts_device_update") {
    const dev = await resolveDevice(args.device);
    const id = encodeURIComponent(dev.id);
    const action = args.action;
    let out;
    if (action === "rename") {
      if (args.name === undefined) throw new Error("Provide 'name' for action='rename'.");
      out = await tsApi("POST", `/device/${id}/name`, { body: { name: String(args.name) } });
    } else if (action === "authorize") {
      if (typeof args.authorized !== "boolean") throw new Error("Provide boolean 'authorized' for action='authorize'.");
      out = await tsApi("POST", `/device/${id}/authorized`, { body: { authorized: args.authorized } });
    } else if (action === "key_expiry") {
      if (typeof args.key_expiry_disabled !== "boolean") throw new Error("Provide boolean 'key_expiry_disabled'.");
      out = await tsApi("POST", `/device/${id}/key`, { body: { keyExpiryDisabled: args.key_expiry_disabled } });
    } else if (action === "set_tags") {
      if (!Array.isArray(args.tags)) throw new Error("Provide array 'tags' (e.g. ['tag:server']).");
      out = await tsApi("POST", `/device/${id}/tags`, { body: { tags: args.tags } });
    } else if (action === "set_routes") {
      if (!Array.isArray(args.routes)) throw new Error("Provide array 'routes'.");
      out = await tsApi("POST", `/device/${id}/routes`, { body: { routes: args.routes } });
    } else if (action === "set_ip") {
      if (!args.ipv4) throw new Error("Provide 'ipv4' for action='set_ip'.");
      out = await tsApi("POST", `/device/${id}/ip`, { body: { ipv4: String(args.ipv4) } });
    } else if (action === "expire_key") {
      out = await tsApi("POST", `/device/${id}/expire`);
    } else {
      throw new Error(`Unsupported action: ${action}`);
    }
    return textResult({ updated: true, device: dev.hostname, id: dev.id, action, result: out.data ?? out.text ?? "ok" });
  }

  if (name === "ts_device_delete") {
    const dev = await resolveDevice(args.device);
    const expected = String(dev.hostname || "").toLowerCase();
    const confirm = String(args.confirm_hostname || "").trim().toLowerCase();
    if (!confirm || confirm !== expected) {
      throw new Error(
        `Safety check failed: confirm_hostname ('${args.confirm_hostname}') must match resolved device hostname ('${dev.hostname}').`
      );
    }
    await tsApi("DELETE", `/device/${encodeURIComponent(dev.id)}`);
    return textResult({ deleted: true, hostname: dev.hostname, id: dev.id, addresses: dev.addresses });
  }

  if (name === "ts_dns_get") {
    const [nameservers, preferences, searchpaths, splitDns, config] = await Promise.all([
      tsApi("GET", "/tailnet/{tailnet}/dns/nameservers").catch((e) => ({ error: e.message })),
      tsApi("GET", "/tailnet/{tailnet}/dns/preferences").catch((e) => ({ error: e.message })),
      tsApi("GET", "/tailnet/{tailnet}/dns/searchpaths").catch((e) => ({ error: e.message })),
      tsApi("GET", "/tailnet/{tailnet}/dns/split-dns").catch((e) => ({ error: e.message })),
      tsApi("GET", "/tailnet/{tailnet}/dns/configuration").catch((e) => ({ error: e.message })),
    ]);
    return textResult({
      tailnet: getTailnet(),
      preferences: preferences.data ?? preferences,
      nameservers: nameservers.data ?? nameservers,
      searchpaths: searchpaths.data ?? searchpaths,
      splitDns: splitDns.data ?? splitDns,
      configuration: config.data ?? config,
    });
  }

  if (name === "ts_dns_update") {
    const action = args.action;
    let out;
    if (action === "set_preferences") {
      if (typeof args.magic_dns !== "boolean") throw new Error("Provide boolean 'magic_dns'.");
      out = await tsApi("POST", "/tailnet/{tailnet}/dns/preferences", { body: { magicDNS: args.magic_dns } });
    } else if (action === "set_nameservers") {
      if (!Array.isArray(args.dns)) throw new Error("Provide array 'dns'.");
      out = await tsApi("POST", "/tailnet/{tailnet}/dns/nameservers", { body: { dns: args.dns } });
    } else if (action === "set_searchpaths") {
      if (!Array.isArray(args.search_paths)) throw new Error("Provide array 'search_paths'.");
      out = await tsApi("POST", "/tailnet/{tailnet}/dns/searchpaths", { body: { searchPaths: args.search_paths } });
    } else if (action === "patch_split_dns") {
      if (!args.split_dns || typeof args.split_dns !== "object") throw new Error("Provide object 'split_dns'.");
      out = await tsApi("PATCH", "/tailnet/{tailnet}/dns/split-dns", { body: args.split_dns });
    } else if (action === "replace_split_dns") {
      if (!args.split_dns || typeof args.split_dns !== "object") throw new Error("Provide object 'split_dns'.");
      out = await tsApi("PUT", "/tailnet/{tailnet}/dns/split-dns", { body: args.split_dns });
    } else if (action === "set_configuration") {
      if (!args.configuration || typeof args.configuration !== "object") throw new Error("Provide object 'configuration'.");
      out = await tsApi("POST", "/tailnet/{tailnet}/dns/configuration", { body: args.configuration });
    } else {
      throw new Error(`Unsupported DNS action: ${action}`);
    }
    return textResult({ updated: true, action, result: out.data ?? out.text });
  }

  if (name === "ts_acl_get") {
    const out = await tsApi("GET", "/tailnet/{tailnet}/acl", { rawText: true });
    return textResult({ tailnet: getTailnet(), etag: out.etag, policy: out.text });
  }

  if (name === "ts_acl_validate_or_set") {
    const policy = typeof args.policy === "string" ? args.policy : JSON.stringify(args.policy, null, 2);
    const validateOnly = args.validate_only !== false;
    if (validateOnly) {
      const out = await tsApi("POST", "/tailnet/{tailnet}/acl/validate", {
        body: policy,
        headers: { "Content-Type": "application/hujson" },
      });
      const validated = isAclValidationSuccess(out);
      return textResult({ validated, applied: false, result: out.data ?? out.text ?? "valid" });
    }
    let etag = args.etag;
    if (!etag) {
      const cur = await tsApi("GET", "/tailnet/{tailnet}/acl", { rawText: true });
      etag = cur.etag;
    }
    const headers = { "Content-Type": "application/hujson" };
    if (etag) headers["If-Match"] = etag;
    const out = await tsApi("POST", "/tailnet/{tailnet}/acl", { body: policy, headers, rawText: true });
    return textResult({ validated: true, applied: true, newEtag: out.etag, policy: out.text });
  }

  if (name === "ts_keys_manage") {
    const action = args.action;
    if (action === "list") {
      const out = await tsApi("GET", "/tailnet/{tailnet}/keys?all=true");
      return textResult(out.data);
    }
    if (action === "get") {
      if (!args.key_id) throw new Error("Provide 'key_id'.");
      const out = await tsApi("GET", `/tailnet/{tailnet}/keys/${encodeURIComponent(args.key_id)}`);
      return textResult(out.data);
    }
    if (action === "create_auth_key") {
      const createPayload = {
        reusable: Boolean(args.reusable),
        ephemeral: Boolean(args.ephemeral),
        preauthorized: args.preauthorized !== false,
      };
      if (Array.isArray(args.tags) && args.tags.length > 0) createPayload.tags = args.tags;
      const body = {
        capabilities: { devices: { create: createPayload } },
        expirySeconds: Number(args.expiry_seconds || 86400),
        description: args.description || "Created via Antigravity tailscale-admin MCP",
      };
      const out = await tsApi("POST", "/tailnet/{tailnet}/keys", { body });
      return textResult({
        created: true,
        warning: "Handle the returned auth key securely; do not commit or log it.",
        ...out.data,
      });
    }
    if (action === "delete") {
      if (!args.key_id) throw new Error("Provide 'key_id'.");
      await tsApi("DELETE", `/tailnet/{tailnet}/keys/${encodeURIComponent(args.key_id)}`);
      return textResult({ deleted: true, key_id: args.key_id });
    }
    throw new Error(`Unsupported keys action: ${action}`);
  }

  if (name === "ts_tailnet_settings") {
    const action = args.action;
    if (action === "get_settings") {
      const out = await tsApi("GET", "/tailnet/{tailnet}/settings");
      return textResult(out.data);
    }
    if (action === "update_settings") {
      if (!args.patch || typeof args.patch !== "object") throw new Error("Provide object 'patch'.");
      const out = await tsApi("PATCH", "/tailnet/{tailnet}/settings", { body: args.patch });
      return textResult({ updated: true, settings: out.data });
    }
    if (action === "get_audit_logs") {
      const hours = clampHoursBack(args.hours_back);
      const end = new Date();
      const start = new Date(end.getTime() - hours * 3600_000);
      const qs = new URLSearchParams({ start: start.toISOString(), end: end.toISOString() });
      const out = await tsApi("GET", `/tailnet/{tailnet}/logging/configuration?${qs.toString()}`);
      return textResult(out.data);
    }
    throw new Error(`Unsupported settings action: ${action}`);
  }

  if (name === "ts_api_raw") {
    const method = (args.method || "GET").toUpperCase();
    validateApiPath(args.path);
    const out = await tsApi(method, String(args.path), { body: args.body });
    return textResult(out);
  }

  if (name === "ts_local_status") {
    const statusRaw = runLocalTs(["status", "--json"]);
    const st = JSON.parse(statusRaw);
    const peers = Object.values(st.Peer || {}).map((p) => ({
      hostname: p.HostName,
      dnsName: p.DNSName,
      os: p.OS,
      tailscaleIPs: p.TailscaleIPs,
      online: p.Online,
      active: p.Active,
      exitNode: p.ExitNode,
      exitNodeOption: p.ExitNodeOption,
      relay: p.Relay,
      curAddr: p.CurAddr,
      lastSeen: p.LastSeen,
    }));
    const result = {
      version: st.Version,
      backendState: st.BackendState,
      health: st.Health || [],
      tailnet: st.CurrentTailnet,
      self: st.Self
        ? {
            id: st.Self.ID,
            hostname: st.Self.HostName,
            dnsName: st.Self.DNSName,
            os: st.Self.OS,
            tailscaleIPs: st.Self.TailscaleIPs,
            online: st.Self.Online,
            relay: st.Self.Relay,
            keyExpiry: st.Self.KeyExpiry,
          }
        : null,
      exitNodeStatus: st.ExitNodeStatus || null,
      peers,
    };
    try {
      result.tailnetLock = runLocalTs(["lock", "status"]);
    } catch (e) {
      result.tailnetLock = `unavailable: ${e.message}`;
    }
    if (args.include_exit_nodes) {
      try {
        result.exitNodeList = runLocalTs(["exit-node", "list"]);
      } catch (e) {
        result.exitNodeList = `error: ${e.message}`;
      }
    }
    if (args.include_netcheck) {
      try {
        result.netcheck = runLocalTs(["netcheck"]);
      } catch (e) {
        result.netcheck = `error: ${e.message}`;
      }
    }
    if (args.include_prefs) {
      try {
        const prefs = scrubSensitivePrefs(JSON.parse(runLocalTs(["debug", "prefs"])));
        result.prefs = prefs;
      } catch (e) {
        result.prefs = `error: ${e.message}`;
      }
    }
    return textResult(result);
  }

  if (name === "ts_local_control") {
    const action = args.action;
    if (action === "up") {
      const out = runLocalTs(["up"]);
      return textResult({ action: "up", output: out || "Tailscale is up." });
    }
    if (action === "down") {
      const out = runLocalTs(["down"]);
      return textResult({ action: "down", output: out || "Tailscale is down." });
    }
    if (action === "set_exit_node") {
      if (args.exit_node === undefined) throw new Error("Provide 'exit_node' (hostname/IP, or '' to clear).");
      const cliArgs = ["set", `--exit-node=${String(args.exit_node)}`];
      if (typeof args.allow_lan_access === "boolean") {
        cliArgs.push(`--exit-node-allow-lan-access=${args.allow_lan_access}`);
      }
      const out = runLocalTs(cliArgs);
      return textResult({ action: "set_exit_node", exit_node: args.exit_node, output: out || "Exit node updated." });
    }
    if (action === "suggest_exit_node") {
      const out = runLocalTs(["exit-node", "suggest"]);
      return textResult({ action: "suggest_exit_node", output: out });
    }
    if (action === "set_prefs") {
      if (args.ssh === true && IS_WIN) {
        throw new Error(
          "Tailscale SSH server (--ssh=true) is unsupported on Windows. You can initiate outbound SSH from Windows, but enabling the Tailscale SSH server requires a Linux or macOS host."
        );
      }
      const cliArgs = ["set"];
      if (typeof args.accept_dns === "boolean") cliArgs.push(`--accept-dns=${args.accept_dns}`);
      if (typeof args.accept_routes === "boolean") cliArgs.push(`--accept-routes=${args.accept_routes}`);
      if (typeof args.shields_up === "boolean") cliArgs.push(`--shields-up=${args.shields_up}`);
      if (typeof args.ssh === "boolean") cliArgs.push(`--ssh=${args.ssh}`);
      if (cliArgs.length === 1) throw new Error("Provide at least one pref flag (accept_dns, accept_routes, shields_up, ssh).");
      const out = runLocalTs(cliArgs);
      return textResult({ action: "set_prefs", flags: cliArgs.slice(1), output: out || "Preferences updated." });
    }
    if (action === "ping") {
      const target = validateCliTarget(args.target, "ping");
      const out = runLocalTs(["ping", "--c=3", target], 20_000);
      return textResult({ action: "ping", target, output: out });
    }
    if (action === "file_send") {
      const target = validateCliTarget(args.target, "file_send");
      if (!Array.isArray(args.files) || args.files.length === 0) {
        throw new Error("Provide non-empty 'files' array for Taildrop.");
      }
      const safeFiles = validateCliFiles(args.files);
      const out = runLocalTs(["file", "cp", ...safeFiles, `${target}:`], 60_000);
      return textResult({ action: "file_send", target, files: safeFiles, output: out || "Sent." });
    }
    if (action === "serve_status") {
      return textResult({ action: "serve_status", output: runLocalTs(["serve", "status"]) });
    }
    if (action === "funnel_status") {
      return textResult({ action: "funnel_status", output: runLocalTs(["funnel", "status"]) });
    }
    throw new Error(`Unsupported local action: ${action}`);
  }

  throw new Error(`Unknown tool: ${name}`);
}

export function isAclValidationSuccess(out) {
  const data = out?.data;
  if (data && typeof data === "object") {
    if (typeof data.message === "string" && data.message.trim().length > 0) return false;
    if (Array.isArray(data.errors) && data.errors.length > 0) return false;
    if (Array.isArray(data.data) && data.data.length > 0) return false;
  }
  if (typeof out?.text === "string" && out.text.trim().length > 0 && out.text.trim() !== "{}") {
    return false;
  }
  return true;
}

export function clampHoursBack(rawVal) {
  const parsed = Number(rawVal);
  const effective = rawVal === undefined || rawVal === null || rawVal === "" || !Number.isFinite(parsed) ? 24 : parsed;
  return Math.min(Math.max(effective, 1), 720);
}

export function scrubSensitivePrefs(prefs) {
  if (!prefs || typeof prefs !== "object") return prefs;
  const secretKeys = ["PrivateNodeKey", "OldPrivateNodeKey", "NetworkLockKey", "PrivateMachineKey"];
  for (const container of [prefs, prefs.Config, prefs.Persist]) {
    if (container && typeof container === "object") {
      for (const k of secretKeys) {
        delete container[k];
      }
    }
  }
  return prefs;
}

export function validateCliTarget(rawTarget, actionName) {
  const target = String(rawTarget || "").trim();
  if (!target) {
    throw new Error(`Provide 'target' hostname or IP for ${actionName}.`);
  }
  if (target.startsWith("-") || target.includes(":") || /[\r\n\0\s]/.test(target)) {
    throw new Error(
      `Invalid target '${target}' for ${actionName}: target must not start with '-', contain ':', or include whitespace/control characters.`
    );
  }
  return target;
}

export function validateCliFiles(files) {
  return files.map((f) => {
    const s = String(f || "").trim();
    if (!s || s.startsWith("-") || /[\r\n\0]/.test(s)) {
      throw new Error(`Invalid file path '${s}': file paths must be non-empty and must not start with '-'.`);
    }
    return s;
  });
}

function writeMsg(payload, useCl) {
  const encoded = JSON.stringify(payload);
  if (useCl) {
    const byteLen = Buffer.byteLength(encoded, "utf8");
    process.stdout.write(`Content-Length: ${byteLen}\r\n\r\n${encoded}`);
  } else {
    process.stdout.write(`${encoded}\n`);
  }
}

async function handleRpcMessage(msg, useCl) {
  if (!msg || typeof msg !== "object" || Array.isArray(msg)) {
    writeMsg({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Invalid Request: expected JSON object" } }, useCl);
    return;
  }
  if (msg.id === undefined || msg.id === null) return;

  const reply = (result) => writeMsg({ jsonrpc: "2.0", id: msg.id, result }, useCl);
  const replyErr = (code, message) => writeMsg({ jsonrpc: "2.0", id: msg.id, error: { code, message } }, useCl);

  try {
    if (msg.method === "initialize") {
      const cp = msg.params?.protocolVersion || "2025-03-26";
      reply({
        protocolVersion: SUPPORTED.has(cp) ? cp : "2025-03-26",
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "tailscale-admin-control", version: "1.0.0" },
        instructions:
          "Tailscale Sovereign Control MCP server unifying Control Plane API v2 (OAuth/API key env vars or optional 1Password CLI) and local Tailscale CLI (macOS/Linux/Windows).",
      });
    } else if (msg.method === "ping") {
      reply({});
    } else if (msg.method === "tools/list") {
      reply({ tools: TOOLS });
    } else if (msg.method === "tools/call") {
      try {
        reply(await handleTool(msg.params?.name, msg.params?.arguments || {}));
      } catch (e) {
        reply({ content: [{ type: "text", text: `Error: ${e.message}` }], isError: true });
      }
    } else if (msg.method === "resources/list") {
      reply({ resources: [] });
    } else if (msg.method === "prompts/list") {
      reply({ prompts: [] });
    } else {
      replyErr(-32601, `Method not found: ${msg.method}`);
    }
  } catch (e) {
    replyErr(-32603, e.message);
  }
}

function startStdioServer() {
  let rxBuf = Buffer.alloc(0);
  let queue = Promise.resolve();

  const enqueue = (fn) => {
    queue = queue.then(fn).catch(() => {});
  };

  const drainBuffer = (isEof) => {
    while (rxBuf.length > 0) {
      // Skip leading blank CR/LF lines
      let lead = 0;
      while (lead < rxBuf.length && (rxBuf[lead] === 0x0d || rxBuf[lead] === 0x0a)) {
        lead += 1;
      }
      if (lead > 0) {
        rxBuf = rxBuf.subarray(lead);
        if (rxBuf.length === 0) break;
      }

      const firstByte = rxBuf[0];
      const firstNl = rxBuf.indexOf(0x0a);
      const firstLinePreview = rxBuf.subarray(0, firstNl === -1 ? rxBuf.length : firstNl).toString("utf8");
      const looksLikeHeader =
        firstByte !== 0x7b &&
        firstByte !== 0x5b &&
        /^[A-Za-z0-9-]+\s*:/.test(firstLinePreview.trim());

      // NDJSON framing (or malformed non-header line)
      if (!looksLikeHeader) {
        if (firstNl === -1 && !isEof) break;
        const lineEnd = firstNl === -1 ? rxBuf.length : firstNl;
        const rawLine = rxBuf.subarray(0, lineEnd).toString("utf8").trim();
        rxBuf = firstNl === -1 ? Buffer.alloc(0) : rxBuf.subarray(firstNl + 1);
        if (!rawLine) continue;
        enqueue(async () => {
          let msg;
          try {
            msg = JSON.parse(rawLine);
          } catch (e) {
            writeMsg({ jsonrpc: "2.0", id: null, error: { code: -32700, message: `Parse error: ${e.message}` } }, false);
            return;
          }
          await handleRpcMessage(msg, false);
        });
        continue;
      }

      // Content-Length header framing
      let headerEnd = rxBuf.indexOf("\r\n\r\n");
      let sepLen = 4;
      if (headerEnd === -1) {
        headerEnd = rxBuf.indexOf("\n\n");
        sepLen = 2;
      }
      if (headerEnd === -1) {
        if (!isEof) break;
        const leftover = rxBuf.toString("utf8").trim();
        rxBuf = Buffer.alloc(0);
        if (leftover) {
          enqueue(async () => {
            writeMsg({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Malformed input before EOF" } }, false);
          });
        }
        break;
      }

      const headerBlock = rxBuf.subarray(0, headerEnd).toString("ascii");
      const headers = {};
      for (const hLine of headerBlock.split(/\r?\n/)) {
        const idx = hLine.indexOf(":");
        if (idx > 0) {
          headers[hLine.slice(0, idx).trim().toLowerCase()] = hLine.slice(idx + 1).trim();
        }
      }
      const contentLen = Number.parseInt(headers["content-length"] || "", 10);
      if (!Number.isInteger(contentLen) || contentLen < 0) {
        rxBuf = rxBuf.subarray(headerEnd + sepLen);
        enqueue(async () => {
          writeMsg({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Invalid or missing Content-Length header" } }, true);
        });
        continue;
      }

      const bodyStart = headerEnd + sepLen;
      if (rxBuf.length < bodyStart + contentLen) {
        if (isEof) rxBuf = Buffer.alloc(0);
        break;
      }

      const bodyStr = rxBuf.subarray(bodyStart, bodyStart + contentLen).toString("utf8");
      rxBuf = rxBuf.subarray(bodyStart + contentLen);
      enqueue(async () => {
        let msg;
        try {
          msg = JSON.parse(bodyStr);
        } catch (e) {
          writeMsg({ jsonrpc: "2.0", id: null, error: { code: -32700, message: `Parse error: ${e.message}` } }, true);
          return;
        }
        await handleRpcMessage(msg, true);
      });
    }
  };

  process.stdin.on("data", (chunk) => {
    rxBuf = Buffer.concat([rxBuf, Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, "utf8")]);
    drainBuffer(false);
  });
  process.stdin.on("end", () => {
    drainBuffer(true);
  });
}

function isMainModule() {
  if (!process.argv[1]) return false;
  try {
    if (import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) return true;
    return import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (isMainModule()) {
  startStdioServer();
}
