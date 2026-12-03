// node --test tests/js/  — the optional Cloudflare Worker proxy for antigravity-mcp.
// fetch is replaced by a recorder, so nothing leaves the machine.
import { test } from "node:test";
import assert from "node:assert/strict";

import worker, { buildUpstreamUrl, requestError } from "../../plugins/grokbot-bridge/cloudflare/agy-mcp-proxy-worker.js";

const ENV = { UPSTREAM_URL: "https://primary.example.ts.net", FALLBACK_UPSTREAM_URL: "https://backup.example.ts.net" };

async function run(url, init = {}, env = ENV) {
  const sent = [];
  const saved = globalThis.fetch;
  globalThis.fetch = async (target, opts = {}) => {
    sent.push({ url: String(target), headers: new Headers(opts.headers || {}) });
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  };
  try {
    const resp = await worker.fetch(new Request(url, init), env);
    return { resp, sent };
  } finally {
    globalThis.fetch = saved;
  }
}

test("scheme-relative and unknown paths are refused without any upstream request", async () => {
  for (const path of ["//evil.example/x", "//evil.example/mcp", "/admin", "/", "/mcp/../../x", "/v1/snapshot"]) {
    const { resp, sent } = await run("https://agy-mcp.example.com" + path, { method: "POST", body: "{}" });
    assert.equal(resp.status, 404, path);
    assert.deepEqual(sent, [], path);
  }
  const { resp } = await run("https://agy-mcp.example.com/mcp", { method: "PUT", body: "{}" });
  assert.equal(resp.status, 405);
});

test("allowed endpoints are relayed only to the configured upstream origin", async () => {
  const { resp, sent } = await run("https://agy-mcp.example.com/mcp?x=1", { method: "POST", body: "{}" });
  assert.equal(resp.status, 200);
  assert.ok(sent.length >= 1);
  for (const req of sent) {
    assert.equal(new URL(req.url).origin, "https://primary.example.ts.net");
  }
  assert.equal(sent[sent.length - 1].url, "https://primary.example.ts.net/mcp?x=1");
});

test("buildUpstreamUrl keeps the base origin whatever the path says", () => {
  const src = new URL("https://agy-mcp.example.com/messages?sessionId=abc");
  assert.equal(buildUpstreamUrl("https://primary.example.ts.net", src).toString(), "https://primary.example.ts.net/messages?sessionId=abc");
  const tricky = { pathname: "//evil.example/x", search: "" };
  assert.equal(buildUpstreamUrl("https://primary.example.ts.net", tricky).origin, "https://primary.example.ts.net");
  assert.equal(requestError("GET", "//evil.example/x").status, 404);
  assert.equal(requestError("GET", "/health"), null);
});

test("x-bridge-prefer is ignored unless ALLOW_PREFER_HEADER is set", async () => {
  const hdrs = { "x-bridge-prefer": "fallback" };
  const off = await run("https://agy-mcp.example.com/health", { headers: hdrs });
  assert.equal(off.resp.headers.get("X-Bridge-Upstream"), "primary");
  const on = await run("https://agy-mcp.example.com/health", { headers: hdrs }, { ...ENV, ALLOW_PREFER_HEADER: "1" });
  assert.equal(on.resp.headers.get("X-Bridge-Upstream"), "fallback");
});
