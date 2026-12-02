#!/usr/bin/env node
/**
 * Fastmail JMAP (RFC 8620 / RFC 8621) MCP Server (macOS / Windows / Linux).
 * Reads `op://Bot/Fastmail/jmap_token` in-memory via 1Password `op` (never logs or stores tokens on disk).
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const IS_WIN = process.platform === "win32";
const SUPPORTED = new Set(["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"]);
const SESSION_URL = (process.env.FASTMAIL_SESSION_URL || "https://api.fastmail.com/jmap/session").trim();
const OP_TOKEN_FILE = path.join(os.homedir(), ".config", "op", "bot-service-token");
const BOT_VAULT_ID = (process.env.OP_BOT_VAULT_ID || "").trim();
const LOCAL_TOKEN_FILE = path.join(os.homedir(), ".config", "fastmail-bridge", "jmap_token");
const FETCH_TIMEOUT_MS = 20000;
const OP_TIMEOUT_MS = 15000;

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
        // ignore broken entries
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

const OP_BIN = resolveOpBin();

let explicitTokenOverride = "";
let cachedToken = "";
let cachedSession = null;
let opCooldownUntilMs = 0;
let lastOpError = "";

function readLocalToken() {
  try {
    if (fs.existsSync(LOCAL_TOKEN_FILE)) {
      return fs.readFileSync(LOCAL_TOKEN_FILE, "utf8").trim();
    }
  } catch {
    // ignore unreadable local cache
  }
  return "";
}

function writeLocalToken(tok) {
  const clean = String(tok || "").trim();
  if (!clean) return;
  try {
    const dir = path.dirname(LOCAL_TOKEN_FILE);
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    const tmp = `${LOCAL_TOKEN_FILE}.tmp`;
    fs.writeFileSync(tmp, `${clean}\n`, { encoding: "utf8", mode: 0o600 });
    fs.renameSync(tmp, LOCAL_TOKEN_FILE);
    if (IS_WIN) {
      const user = (process.env.USERNAME || "").trim();
      if (user) {
        try {
          execFileSync("icacls", [LOCAL_TOKEN_FILE, "/inheritance:r", "/grant:r", `${user}:(R,W)`], {
            windowsHide: true,
            stdio: "ignore",
            timeout: 8000,
          });
        } catch {
          // best effort ACL tightening
        }
      }
    } else {
      try {
        fs.chmodSync(LOCAL_TOKEN_FILE, 0o600);
      } catch {
        // ignore chmod error
      }
    }
  } catch {
    // non-fatal cache write error
  }
}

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
  out = out.replace(/jmap_token\[password\]=[^\s"'`]+/gi, "jmap_token[password]=<REDACTED>");
  out = out.replace(/fmu1-[A-Za-z0-9_-]+/g, "fmu1-<REDACTED>");
  return out;
}

function readOpSecret(ref) {
  if (Date.now() < opCooldownUntilMs) {
    return "";
  }
  try {
    const out = execFileSync(OP_BIN, ["read", ref], {
      encoding: "utf8",
      env: opBotEnv(),
      timeout: OP_TIMEOUT_MS,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    }).trim();
    lastOpError = "";
    return out;
  } catch (err) {
    const msg = `${err?.stderr || ""} ${err?.message || ""}`.trim();
    const low = msg.toLowerCase();
    if (low.includes("429") || low.includes("too many requests") || low.includes("rate limit") || low.includes("maximum number")) {
      opCooldownUntilMs = Date.now() + 3600 * 1000;
      lastOpError = "1Password Service Account rate-limited (HTTP 429 / daily 1,000-request cap)";
    } else if (msg) {
      lastOpError = redactSecret(msg, "").slice(0, 240);
    }
    return "";
  }
}

function getToken(forceRefresh = false) {
  if (explicitTokenOverride && !forceRefresh) {
    return explicitTokenOverride;
  }
  if (!forceRefresh && cachedToken) {
    return cachedToken;
  }
  const envTok = (process.env.FASTMAIL_API_TOKEN || "").trim();
  if (envTok && !explicitTokenOverride && !forceRefresh) {
    cachedToken = envTok;
    return envTok;
  }
  if (!forceRefresh) {
    const localTok = readLocalToken();
    if (localTok) {
      cachedToken = localTok;
      return localTok;
    }
  }
  const opTok = readOpSecret(`op://${BOT_VAULT_ID}/Fastmail/jmap_token`);
  if (opTok) {
    cachedToken = opTok;
    writeLocalToken(opTok);
    return opTok;
  }
  if (explicitTokenOverride) {
    cachedToken = explicitTokenOverride;
    return explicitTokenOverride;
  }
  return "";
}

async function fetchJmapSession(token) {
  const res = await fetch(SESSION_URL, {
    headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
    signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
  });
  if (!res.ok) {
    const err = new Error(`Fastmail JMAP session HTTP ${res.status}: verify your fmu1- token has Mail scopes.`);
    err.httpStatus = res.status;
    throw err;
  }
  const data = await res.json();
  const accountId =
    (data.primaryAccounts && data.primaryAccounts["urn:ietf:params:jmap:mail"]) ||
    Object.keys(data.accounts || {})[0];
  if (!data.apiUrl || !accountId) {
    throw new Error("Fastmail JMAP session response missing apiUrl or mail accountId.");
  }
  return {
    token,
    apiUrl: data.apiUrl,
    accountId,
    username: data.username,
    capabilities: Object.keys(data.capabilities || {}),
  };
}

async function getJmapSession(forceRefresh = false) {
  if (!forceRefresh && cachedSession && cachedSession.token) {
    return cachedSession;
  }
  let token = getToken(forceRefresh);
  if (!token) {
    if (Date.now() < opCooldownUntilMs || /429|rate.?limit/i.test(lastOpError)) {
      throw new Error(
        `Fastmail local token cache (${LOCAL_TOKEN_FILE}) is missing and 1Password Service Account is currently rate-limited (HTTP 429). ` +
          "Populate the local token cache (via `op-desktop read op://Bot/Fastmail/jmap_token` or `fastmail_configure_token`) or retry once the 1Password 24h quota resets."
      );
    }
    throw new Error(
      "Fastmail JMAP API token (`jmap_token` starting with `fmu1-`) is not yet stored in 1Password Bot vault item 'Fastmail'. " +
        "Generate a Mail-scoped API token in Fastmail (Settings -> Privacy & Security -> Integrations -> API tokens -> New API token) " +
        "and call `fastmail_configure_token` (or store as `jmap_token` on item `Fastmail` in vault `Bot`)."
    );
  }
  try {
    cachedSession = await fetchJmapSession(token);
    return cachedSession;
  } catch (err) {
    if (err.httpStatus === 401 && !forceRefresh) {
      cachedSession = null;
      cachedToken = "";
      explicitTokenOverride = "";
      const freshToken = getToken(true);
      if (freshToken && freshToken !== token) {
        cachedSession = await fetchJmapSession(freshToken);
        return cachedSession;
      }
    }
    throw err;
  }
}

function assertJmapResponsesOk(data) {
  const responses = data?.methodResponses;
  if (!Array.isArray(responses)) {
    throw new Error("Invalid JMAP response: missing methodResponses array.");
  }
  for (const entry of responses) {
    if (Array.isArray(entry) && entry[0] === "error") {
      const details = entry[1] || {};
      const type = details.type || "unknownError";
      const desc = details.description ? `: ${details.description}` : "";
      throw new Error(`JMAP method error (${entry[2] || "?"}) [${type}]${desc}`);
    }
  }
  return data;
}

async function jmapCall(methodCalls, using = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]) {
  let sess = await getJmapSession(false);
  for (let attempt = 0; attempt < 2; attempt++) {
    const res = await fetch(sess.apiUrl, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${sess.token}`,
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ using, methodCalls }),
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });
    if (res.status === 401 && attempt === 0) {
      cachedSession = null;
      cachedToken = "";
      sess = await getJmapSession(true);
      continue;
    }
    if (!res.ok) {
      throw new Error(`JMAP call failed: HTTP ${res.status}`);
    }
    const payload = await res.json();
    return assertJmapResponsesOk(payload);
  }
  throw new Error("JMAP call failed after token refresh retry.");
}

function decodeHtmlEntities(text) {
  const named = {
    "&nbsp;": " ",
    "&amp;": "&",
    "&lt;": "<",
    "&gt;": ">",
    "&quot;": '"',
    "&#39;": "'",
    "&apos;": "'",
    "&mdash;": "—",
    "&ndash;": "–",
    "&hellip;": "...",
    "&copy;": "©",
  };
  return text
    .replace(/&(?:nbsp|amp|lt|gt|quot|apos|mdash|ndash|hellip|copy|#39);/gi, (m) => named[m.toLowerCase()] ?? m)
    .replace(/&#x([0-9a-f]+);/gi, (_, hex) => {
      const cp = parseInt(hex, 16);
      return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
    })
    .replace(/&#(\d+);/g, (_, dec) => {
      const cp = parseInt(dec, 10);
      return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
    });
}

function htmlToText(html) {
  if (!html) return "";
  let s = String(html);
  s = s.replace(/<!--[\s\S]*?-->/g, " ");
  s = s.replace(/<(script|style|head|noscript|template)\b[^>]*>[\s\S]*?<\/\1>/gi, " ");
  s = s.replace(/<br\s*\/?>/gi, "\n");
  s = s.replace(/<hr\s*\/?>/gi, "\n---\n");
  s = s.replace(/<li\b[^>]*>/gi, "\n- ");
  s = s.replace(/<\/(p|div|tr|li|h[1-6]|blockquote|section|article|header|footer|table)>/gi, "\n");
  s = s.replace(/<td\b[^>]*>/gi, " ");
  s = s.replace(/<[^>]+>/g, "");
  s = decodeHtmlEntities(s);
  s = s.replace(/\r\n/g, "\n").replace(/[ \t]+\n/g, "\n").replace(/\n[ \t]+/g, "\n");
  s = s.replace(/[ \t]{2,}/g, " ");
  s = s.replace(/\n{3,}/g, "\n\n");
  return s.trim();
}

function formatAddressList(arr) {
  return (arr || [])
    .map((entry) => {
      if (typeof entry === "string") {
        const trimmed = entry.trim();
        return trimmed ? { email: trimmed } : null;
      }
      if (entry && typeof entry === "object" && entry.email) {
        return entry.name ? { name: String(entry.name), email: String(entry.email).trim() } : { email: String(entry.email).trim() };
      }
      return null;
    })
    .filter(Boolean);
}

const TOOLS = [
  {
    name: "fastmail_status",
    description: "Check Fastmail JMAP connection status, primary account ID, username (you@example.com), and active JMAP capabilities.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "fastmail_configure_token",
    description: "Verify a Fastmail JMAP API token (fmu1-...) against Fastmail first, then save it into 1Password Bot vault (`op://Bot/Fastmail/jmap_token`) without echoing the secret.",
    inputSchema: {
      type: "object",
      properties: {
        token: { type: "string", description: "Fastmail API token starting with fmu1-..." },
      },
      required: ["token"],
    },
  },
  {
    name: "fastmail_list_mailboxes",
    description: "List all Fastmail folders/mailboxes with unread and total email counts.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "fastmail_search",
    description: "Search Fastmail messages via JMAP Email/query (text, from, to, subject, mailbox_id, unread_only).",
    inputSchema: {
      type: "object",
      properties: {
        text: { type: "string", description: "Full-text search across Fastmail." },
        from: { type: "string" },
        to: { type: "string" },
        subject: { type: "string" },
        mailbox_id: { type: "string", description: "Optional JMAP mailbox ID." },
        unread_only: { type: "boolean", default: false },
        limit: { type: "integer", default: 15 },
      },
    },
  },
  {
    name: "fastmail_read_thread",
    description: "Read full message bodies (plain text, or cleanly stripped HTML for HTML-only emails) of an email or entire thread in Fastmail by email_id or thread_id.",
    inputSchema: {
      type: "object",
      properties: {
        email_id: { type: "string" },
        thread_id: { type: "string" },
      },
    },
  },
  {
    name: "fastmail_create_draft",
    description: "Safely stage an email draft in Fastmail's Drafts mailbox using your Fastmail Identity (does not send externally).",
    inputSchema: {
      type: "object",
      properties: {
        to: { type: "array", items: { type: "string" }, description: "Recipient email addresses." },
        subject: { type: "string" },
        body_text: { type: "string" },
        from: { type: "string", description: "Optional sender email address (defaults to primary Fastmail Identity)." },
        cc: { type: "array", items: { type: "string" }, description: "Optional CC email addresses." },
        bcc: { type: "array", items: { type: "string" }, description: "Optional BCC email addresses." },
        in_reply_to: { type: "string", description: "Optional RFC Message-ID header when replying." },
        references: { type: "array", items: { type: "string" }, description: "Optional RFC References Message-ID list for threading." },
      },
      required: ["to", "subject", "body_text"],
    },
  },
  {
    name: "fastmail_triage",
    description: "Triage one or more Fastmail messages: mark read/unread, flag/unflag, archive, trash, or move to a target mailbox.",
    inputSchema: {
      type: "object",
      properties: {
        email_ids: {
          type: "array",
          items: { type: "string" },
          description: "List of JMAP email IDs to update.",
        },
        action: {
          type: "string",
          enum: ["read", "unread", "flag", "unflag", "archive", "trash", "move"],
          description: "Triage operation to apply.",
        },
        mailbox_id: {
          type: "string",
          description: "Destination mailbox ID when action is 'move'.",
        },
        mailbox_name: {
          type: "string",
          description: "Optional destination mailbox name (case-insensitive) when action is 'move' and mailbox_id is omitted.",
        },
      },
      required: ["email_ids", "action"],
    },
  },
];

async function handleTool(name, args) {
  if (name === "fastmail_configure_token") {
    const tok = String(args.token || "").trim();
    if (!tok.startsWith("fmu1-")) {
      throw new Error("Expected a Fastmail JMAP API token starting with 'fmu1-'.");
    }
    // Verify live JMAP session FIRST before writing anything to 1Password
    const verifiedSession = await fetchJmapSession(tok);

    const opOpts = {
      encoding: "utf8",
      env: opBotEnv(),
      timeout: OP_TIMEOUT_MS,
      windowsHide: true,
      stdio: ["ignore", "ignore", "pipe"],
    };
    let itemExists = false;
    try {
      execFileSync(OP_BIN, ["item", "get", "Fastmail", "--vault", BOT_VAULT_ID, "--format", "json"], opOpts);
      itemExists = true;
    } catch {
      itemExists = false;
    }
    try {
      if (itemExists) {
        execFileSync(
          OP_BIN,
          ["item", "edit", "Fastmail", "--vault", BOT_VAULT_ID, `jmap_token[password]=${tok}`],
          opOpts
        );
      } else {
        execFileSync(
          OP_BIN,
          [
            "item",
            "create",
            "--vault",
            BOT_VAULT_ID,
            "--category",
            "API Credential",
            "--title",
            "Fastmail",
            `jmap_token[password]=${tok}`,
            `username[text]=${verifiedSession.username || ""}`,
          ],
          opOpts
        );
      }
    } catch (opErr) {
      const rawErr = (opErr?.stderr && String(opErr.stderr).trim()) || opErr?.message || "1Password CLI error";
      throw new Error(
        `Failed to store Fastmail token in 1Password (${itemExists ? "item edit" : "item create"}): ${redactSecret(rawErr, tok).slice(0, 400)}`
      );
    }

    // Persist owner-only local token cache so background syncs (LifeOS-AutoSync) make 0 1Password calls
    writeLocalToken(tok);

    // Update in-memory token/session override so stale FASTMAIL_API_TOKEN env var does not mask the new token
    explicitTokenOverride = tok;
    cachedToken = tok;
    cachedSession = verifiedSession;
    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              configured: true,
              onepasswordAction: itemExists ? "updated" : "created",
              vaultRef: "op://Bot/Fastmail/jmap_token",
              username: verifiedSession.username,
              accountId: verifiedSession.accountId,
            },
            null,
            2
          ),
        },
      ],
    };
  }

  if (name === "fastmail_status") {
    const sess = await getJmapSession(false);
    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              connected: true,
              username: sess.username,
              accountId: sess.accountId,
              capabilities: sess.capabilities,
            },
            null,
            2
          ),
        },
      ],
    };
  }

  if (name === "fastmail_list_mailboxes") {
    const sess = await getJmapSession(false);
    const out = await jmapCall([["Mailbox/get", { accountId: sess.accountId }, "m0"]]);
    const list = (out.methodResponses?.[0]?.[1]?.list || []).map((m) => ({
      id: m.id,
      name: m.name,
      role: m.role,
      unreadEmails: m.unreadEmails,
      totalEmails: m.totalEmails,
    }));
    return { content: [{ type: "text", text: JSON.stringify(list, null, 2) }] };
  }

  if (name === "fastmail_search") {
    const sess = await getJmapSession(false);
    const filter = {};
    if (args.text) filter.text = args.text;
    if (args.from) filter.from = args.from;
    if (args.to) filter.to = args.to;
    if (args.subject) filter.subject = args.subject;
    if (args.mailbox_id) filter.inMailbox = args.mailbox_id;
    if (args.unread_only) filter.notKeyword = "$seen";
    const parsedLimit = Number(args.limit);
    const limit = Math.max(1, Math.min(Number.isFinite(parsedLimit) ? Math.trunc(parsedLimit) : 15, 50));

    const out = await jmapCall([
      ["Email/query", { accountId: sess.accountId, filter, sort: [{ property: "receivedAt", isAscending: false }], limit }, "q0"],
      [
        "Email/get",
        {
          accountId: sess.accountId,
          "#ids": { resultOf: "q0", name: "Email/query", path: "/ids" },
          properties: ["id", "threadId", "subject", "from", "to", "cc", "receivedAt", "preview", "keywords", "mailboxIds"],
        },
        "g0",
      ],
    ]);
    const emails = out.methodResponses?.[1]?.[1]?.list || [];
    return { content: [{ type: "text", text: JSON.stringify(emails, null, 2) }] };
  }

  if (name === "fastmail_read_thread") {
    const sess = await getJmapSession(false);
    let emailIds = args.email_id ? [args.email_id] : [];
    if (args.thread_id) {
      const th = await jmapCall([["Thread/get", { accountId: sess.accountId, ids: [args.thread_id] }, "t0"]]);
      emailIds = th.methodResponses?.[0]?.[1]?.list?.[0]?.emailIds || [];
      if (!emailIds.length) {
        throw new Error(`Thread not found or empty: ${args.thread_id}`);
      }
    }
    if (!emailIds.length) throw new Error("Provide email_id or thread_id.");
    const out = await jmapCall([
      [
        "Email/get",
        {
          accountId: sess.accountId,
          ids: emailIds,
          properties: [
            "id",
            "threadId",
            "messageId",
            "subject",
            "from",
            "to",
            "cc",
            "receivedAt",
            "keywords",
            "textBody",
            "htmlBody",
            "bodyValues",
          ],
          fetchTextBodyValues: true,
          fetchHTMLBodyValues: true,
        },
        "e0",
      ],
    ]);
    const list = (out.methodResponses?.[0]?.[1]?.list || []).map((e) => {
      const textParts = (e.textBody || [])
        .map((p) => e.bodyValues?.[p.partId]?.value || "")
        .join("\n\n")
        .trim();
      let body = textParts;
      let bodySource = "text";
      if (!body) {
        const htmlRaw = (e.htmlBody || [])
          .map((p) => e.bodyValues?.[p.partId]?.value || "")
          .join("\n\n");
        body = htmlToText(htmlRaw);
        bodySource = body ? "html-stripped" : "empty";
      }
      return {
        id: e.id,
        threadId: e.threadId,
        messageId: e.messageId,
        subject: e.subject,
        from: e.from,
        to: e.to,
        cc: e.cc || [],
        receivedAt: e.receivedAt,
        keywords: e.keywords || {},
        bodySource,
        body: body.slice(0, 12000),
      };
    });
    return { content: [{ type: "text", text: JSON.stringify(list, null, 2) }] };
  }

  if (name === "fastmail_create_draft") {
    const sess = await getJmapSession(false);
    const hasSubmission = sess.capabilities.includes("urn:ietf:params:jmap:submission");
    const calls = [["Mailbox/get", { accountId: sess.accountId }, "m0"]];
    const using = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"];
    if (hasSubmission) {
      using.push("urn:ietf:params:jmap:submission");
      calls.push(["Identity/get", { accountId: sess.accountId }, "i0"]);
    }
    const metaOut = await jmapCall(calls, using);
    const mailboxes = metaOut.methodResponses?.[0]?.[1]?.list || [];
    const draftsMb = mailboxes.find((m) => m.role === "drafts");
    if (!draftsMb) throw new Error("Could not find Drafts mailbox in Fastmail.");

    const identities = hasSubmission ? metaOut.methodResponses?.[1]?.[1]?.list || [] : [];
    let fromAddr;
    if (args.from && String(args.from).trim()) {
      const reqFrom = String(args.from).trim();
      const matchId = identities.find((id) => (id.email || "").toLowerCase() === reqFrom.toLowerCase());
      fromAddr = matchId && matchId.name ? [{ name: matchId.name, email: matchId.email }] : [{ email: reqFrom }];
    } else {
      const primaryId =
        identities.find((id) => (id.email || "").toLowerCase() === (sess.username || "").toLowerCase()) ||
        identities[0];
      if (primaryId && primaryId.email) {
        fromAddr = primaryId.name ? [{ name: primaryId.name, email: primaryId.email }] : [{ email: primaryId.email }];
      } else {
        fromAddr = [{ email: sess.username }];
      }
    }

    const toList = formatAddressList(args.to);
    if (!toList.length) throw new Error("Provide at least one recipient in `to`.");

    const draftObj = {
      mailboxIds: { [draftsMb.id]: true },
      keywords: { $draft: true, $seen: true },
      from: fromAddr,
      to: toList,
      subject: args.subject,
      bodyStructure: { type: "text/plain", partId: "p1" },
      bodyValues: { p1: { value: args.body_text } },
    };
    const ccList = formatAddressList(args.cc);
    if (ccList.length) draftObj.cc = ccList;
    const bccList = formatAddressList(args.bcc);
    if (bccList.length) draftObj.bcc = bccList;
    if (args.in_reply_to) draftObj.inReplyTo = [args.in_reply_to];
    if (args.references) {
      const refs = Array.isArray(args.references) ? args.references.filter(Boolean) : [String(args.references)];
      if (refs.length) draftObj.references = refs;
    }

    const createOut = await jmapCall([["Email/set", { accountId: sess.accountId, create: { d1: draftObj } }, "c0"]]);
    const setRes = createOut.methodResponses?.[0]?.[1] || {};
    if (setRes.notCreated && setRes.notCreated.d1) {
      const nc = setRes.notCreated.d1;
      throw new Error(`Fastmail failed to create draft [${nc.type || "error"}]: ${nc.description || JSON.stringify(nc)}`);
    }
    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              created: true,
              from: fromAddr,
              draftId: setRes.created?.d1?.id || null,
              threadId: setRes.created?.d1?.threadId || null,
              raw: setRes,
            },
            null,
            2
          ),
        },
      ],
    };
  }

  if (name === "fastmail_triage") {
    const sess = await getJmapSession(false);
    const emailIds = (Array.isArray(args.email_ids) ? args.email_ids : [])
      .map((id) => String(id || "").trim())
      .filter(Boolean);
    if (!emailIds.length) {
      throw new Error("Provide a non-empty array of `email_ids`.");
    }
    const rawAction = String(args.action || "").trim().toLowerCase();
    const actionMap = {
      mark_read: "read",
      mark_unread: "unread",
    };
    const action = actionMap[rawAction] || rawAction;
    if (!["read", "unread", "flag", "unflag", "archive", "trash", "move"].includes(action)) {
      throw new Error(`Invalid triage action '${args.action}'. Expected: read, unread, flag, unflag, archive, trash, move.`);
    }

    let patch;
    let targetMailbox = null;
    if (action === "read") {
      patch = { "keywords/$seen": true };
    } else if (action === "unread") {
      patch = { "keywords/$seen": null };
    } else if (action === "flag") {
      patch = { "keywords/$flagged": true };
    } else if (action === "unflag") {
      patch = { "keywords/$flagged": null };
    } else {
      const mbOut = await jmapCall([["Mailbox/get", { accountId: sess.accountId }, "m0"]]);
      const mailboxes = mbOut.methodResponses?.[0]?.[1]?.list || [];
      if (action === "archive" || action === "trash") {
        targetMailbox = mailboxes.find((m) => m.role === action);
        if (!targetMailbox) {
          throw new Error(`Could not find '${action}' mailbox in Fastmail.`);
        }
      } else {
        const reqId = String(args.mailbox_id || "").trim();
        const reqName = String(args.mailbox_name || "").trim();
        if (!reqId && !reqName) {
          throw new Error("Provide `mailbox_id` or `mailbox_name` when action is 'move'.");
        }
        targetMailbox = reqId
          ? mailboxes.find((m) => m.id === reqId)
          : mailboxes.find((m) => (m.name || "").toLowerCase() === reqName.toLowerCase());
        if (!targetMailbox) {
          throw new Error(`Destination mailbox not found: ${reqId || reqName}`);
        }
      }
      patch = { mailboxIds: { [targetMailbox.id]: true } };
    }

    const update = {};
    for (const id of emailIds) {
      update[id] = patch;
    }
    const setOut = await jmapCall([["Email/set", { accountId: sess.accountId, update }, "u0"]]);
    const setRes = setOut.methodResponses?.[0]?.[1] || {};
    const updatedIds = Object.keys(setRes.updated || {});
    const notUpdated = setRes.notUpdated || {};
    if (updatedIds.length === 0 && Object.keys(notUpdated).length > 0) {
      throw new Error(`Fastmail triage failed for all messages: ${JSON.stringify(notUpdated)}`);
    }
    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              ok: Object.keys(notUpdated).length === 0,
              action,
              updatedCount: updatedIds.length,
              updatedIds,
              notUpdated,
              targetMailbox: targetMailbox ? { id: targetMailbox.id, name: targetMailbox.name, role: targetMailbox.role } : null,
            },
            null,
            2
          ),
        },
      ],
    };
  }

  throw new Error(`Unknown tool: ${name}`);
}

let framingMode = "ndjson";
let stdinBuf = Buffer.alloc(0);
let queue = Promise.resolve();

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
  let msg;
  try {
    msg = JSON.parse(trimmed);
  } catch {
    return;
  }
  if (!msg || typeof msg !== "object" || msg.id === undefined || msg.id === null) return;
  const reply = (result) => sendJsonRpc({ jsonrpc: "2.0", id: msg.id, result });
  const replyErr = (code, message) => sendJsonRpc({ jsonrpc: "2.0", id: msg.id, error: { code, message } });

  try {
    if (msg.method === "initialize") {
      const cp = msg.params?.protocolVersion || "2025-03-26";
      reply({
        protocolVersion: SUPPORTED.has(cp) ? cp : "2025-03-26",
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "fastmail-jmap", version: "1.0.0" },
        instructions: "Fastmail JMAP server for you@example.com (search, read threads, list mailboxes, triage, stage drafts).",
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
        queue = queue.then(() => processPayload(payload)).catch(() => {});
        continue;
      }
    }

    const nlIdx = stdinBuf.indexOf(0x0a);
    if (nlIdx === -1) break;
    const line = stdinBuf.subarray(0, nlIdx).toString("utf8");
    stdinBuf = stdinBuf.subarray(nlIdx + 1);
    queue = queue.then(() => processPayload(line)).catch(() => {});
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
      queue = queue.then(() => processPayload(tail)).catch(() => {});
    }
  }
});
