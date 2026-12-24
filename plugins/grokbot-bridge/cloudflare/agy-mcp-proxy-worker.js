// Cloudflare Worker custom-domain reverse proxy for antigravity-mcp with automatic primary -> fallback failover.
// Configure environment variables (plain_text bindings or wrangler.toml):
//   UPSTREAM_URL          = "https://<primary-host>.<your-tailnet>.ts.net"
//   FALLBACK_UPSTREAM_URL = "https://<backup-host>.<your-tailnet>.ts.net"  (optional 24/7 backup)
//   HEALTH_TIMEOUT_MS     = "2500"                                         (optional probe timeout)
//
// Only the antigravity-mcp endpoints below are relayed, and only to the configured upstream origin.

const GATEWAY_FAIL_STATUSES = new Set([502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 530]);
// The primary got the request but its answer was lost, so the work may be running or already done.
const MAYBE_DONE_STATUSES = new Set([504, 520, 524]);
const HEALTH_CACHE_TTL_MS = 5000;
const ALLOWED_PATHS = new Set(["/mcp", "/sse", "/messages", "/health", "/healthz"]);
const ALLOWED_METHODS = new Set(["GET", "HEAD", "POST", "DELETE", "OPTIONS"]);

let primaryHealthCache = { ts: 0, healthy: true };

function timingSafeEqualStr(a, b) {
  const enc = new TextEncoder();
  const ba = enc.encode(String(a || ""));
  const bb = enc.encode(String(b || ""));
  if (ba.length === 0 || ba.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ba.length; i++) diff |= ba[i] ^ bb[i];
  return diff === 0;
}

function isAuthorizedEdge(request, env) {
  const expected = (env.BRIDGE_TOKEN || "").trim();
  if (!expected) return true; // Only if BRIDGE_TOKEN secret not yet provisioned
  const auth = request.headers.get("authorization") || "";
  const apiKey = request.headers.get("x-api-key") || "";
  const got = auth.startsWith("Bearer ") ? auth.slice(7).trim() : apiKey.trim();
  return timingSafeEqualStr(got, expected);
}

// Anything that is not a relayed endpoint, including a scheme-relative "//host" path, is refused.
export function requestError(method, pathname) {
  if (!ALLOWED_METHODS.has(method)) return { status: 405, error: "Method not allowed" };
  if (!ALLOWED_PATHS.has(pathname)) return { status: 404, error: "Not found" };
  return null;
}

// `new URL("//evil.example/x", base)` leaves the base host, so copy only the path and query onto it.
export function buildUpstreamUrl(baseUrl, srcUrl) {
  const base = new URL(baseUrl);
  const upstream = new URL(base);
  upstream.pathname = srcUrl.pathname;
  upstream.search = srcUrl.search;
  if (upstream.origin !== base.origin) throw new Error("upstream origin mismatch");
  return upstream;
}

async function probeHealth(baseUrl, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort("health_timeout"), timeoutMs);
  try {
    const resp = await fetch(new URL("/health", baseUrl).toString(), {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    return resp.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function withBridgeHeaders(resp, upstreamLabel, failoverUsed) {
  const headers = new Headers(resp.headers);
  headers.set("X-Bridge-Upstream", upstreamLabel);
  if (failoverUsed) {
    headers.set("X-Bridge-Failover", "true");
  }
  return new Response(resp.body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
}

async function forwardTo(baseUrl, srcUrl, method, srcHeaders, bodyBuf, timeoutMs) {
  const upstream = buildUpstreamUrl(baseUrl, srcUrl);
  const headers = new Headers(srcHeaders);
  headers.delete("host");
  const init = {
    method,
    headers,
    redirect: "manual",
  };
  if (bodyBuf !== undefined) {
    init.body = bodyBuf.slice(0);
  }
  if (timeoutMs > 0) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort("upstream_timeout"), timeoutMs);
    init.signal = controller.signal;
    try {
      return await fetch(upstream.toString(), init);
    } finally {
      clearTimeout(timer);
    }
  }
  return fetch(upstream.toString(), init);
}

export default {
  async fetch(request, env) {
    const primaryBase = (env.UPSTREAM_URL || "").trim();
    const fallbackBase = (env.FALLBACK_UPSTREAM_URL || "").trim();
    if (!primaryBase) {
      return new Response(
        JSON.stringify({ ok: false, error: "UPSTREAM_URL env var is not configured" }),
        { status: 500, headers: { "Content-Type": "application/json" } }
      );
    }

    const srcUrl = new URL(request.url);
    const refused = requestError(request.method, srcUrl.pathname);
    if (refused) {
      return new Response(
        JSON.stringify({ ok: false, error: refused.error }),
        { status: refused.status, headers: { "Content-Type": "application/json" } }
      );
    }
    const healthTimeoutMs = Math.max(800, Number(env.HEALTH_TIMEOUT_MS || 2500) || 2500);
    const method = request.method;
    const isHealth = method === "GET" && (srcUrl.pathname === "/health" || srcUrl.pathname === "/healthz");

    // P1.5 Edge Auth: Reject unauthenticated non-health traffic at Cloudflare Edge before touching workstation Funnel!
    const authed = isAuthorizedEdge(request, env);
    if (!isHealth && !authed) {
      return new Response(
        JSON.stringify({ ok: false, error: "Unauthorized" }),
        { status: 401, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } }
      );
    }

    const bodyBuf = method !== "GET" && method !== "HEAD" ? await request.arrayBuffer() : undefined;

    // Only honor X-Bridge-Prefer on authenticated requests (prevent unauthenticated failover forcing)
    const prefer = authed ? (request.headers.get("x-bridge-prefer") || "").trim().toLowerCase() : "";
    const hasFallback = Boolean(fallbackBase && fallbackBase !== primaryBase);

    // Optional explicit fallback header for deterministic health/failover testing
    if (hasFallback && prefer === "fallback") {
      try {
        const resp = await forwardTo(fallbackBase, srcUrl, method, request.headers, bodyBuf, 0);
        return withBridgeHeaders(resp, "fallback", false);
      } catch (err) {
        return new Response(
          JSON.stringify({ ok: false, error: "Fallback upstream unreachable", detail: String(err) }),
          { status: 502, headers: { "Content-Type": "application/json", "X-Bridge-Upstream": "fallback" } }
        );
      }
    }

    // Fast primary liveness check (cached 5s for MCP/SSE calls; /health itself acts as live probe)
    let tryPrimaryFirst = true;
    const now = Date.now();
    if (hasFallback && srcUrl.pathname !== "/health") {
      if (now - primaryHealthCache.ts > HEALTH_CACHE_TTL_MS) {
        const ok = await probeHealth(primaryBase, healthTimeoutMs);
        primaryHealthCache = { ts: now, healthy: ok };
      }
      tryPrimaryFirst = primaryHealthCache.healthy;
    }

    // Sending a tool call to the backup after that would launch the same agent twice.
    const isToolCall = bodyBuf !== undefined && new TextDecoder().decode(bodyBuf).includes('"tools/call"');

    let primaryErr = "";
    let connectionLost = false;
    if (tryPrimaryFirst) {
      try {
        const fwdTimeout = srcUrl.pathname === "/health" ? healthTimeoutMs : 0;
        const resp = await forwardTo(primaryBase, srcUrl, method, request.headers, bodyBuf, fwdTimeout);
        if (isToolCall && MAYBE_DONE_STATUSES.has(resp.status)) {
          return withBridgeHeaders(resp, "primary", false);
        }
        if (!hasFallback || !GATEWAY_FAIL_STATUSES.has(resp.status)) {
          primaryHealthCache = { ts: Date.now(), healthy: true };
          return withBridgeHeaders(resp, "primary", false);
        }
        primaryErr = `HTTP ${resp.status}`;
        primaryHealthCache = { ts: Date.now(), healthy: false };
      } catch (err) {
        primaryErr = String(err);
        connectionLost = true;
        primaryHealthCache = { ts: Date.now(), healthy: false };
      }
    } else {
      primaryErr = "primary health probe failed";
    }

    if (hasFallback && !(isToolCall && connectionLost)) {
      try {
        const fbResp = await forwardTo(fallbackBase, srcUrl, method, request.headers, bodyBuf, 0);
        return withBridgeHeaders(fbResp, "fallback", true);
      } catch (fbErr) {
        return new Response(
          JSON.stringify({
            ok: false,
            error: "Both primary and fallback upstreams failed",
            primary_error: primaryErr,
            fallback_error: String(fbErr),
          }),
          { status: 502, headers: { "Content-Type": "application/json" } }
        );
      }
    }

    return new Response(
      JSON.stringify({ ok: false, error: "Primary upstream failed", primary_error: primaryErr }),
      { status: 502, headers: { "Content-Type": "application/json" } }
    );
  },
};
