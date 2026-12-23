#!/usr/bin/env python3
"""The optional Cloudflare Worker relays the bridge endpoints to the configured upstream and nothing else."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WORKER = Path(__file__).resolve().parents[1] / "cloudflare" / "agy-mcp-proxy-worker.js"
SCRIPT = r"""
import assert from "node:assert/strict";
import worker, { buildUpstreamUrl } from "./worker.mjs";

const HOST = "https://agy-mcp.example.com";
const env = { UPSTREAM_URL: "https://primary.example.ts.net", BRIDGE_TOKEN: "t" };
let sent = [];
globalThis.fetch = async (url) => { sent.push(String(url)); return new Response("{}"); };
const call = (path, method = "POST", auth = "Bearer t") => {
  sent = [];
  return worker.fetch(new Request(HOST + path, { method, headers: { authorization: auth }, body: method === "GET" ? undefined : "{}" }), env);
};

for (const path of ["//evil.example/x", "//evil.example/mcp", "/", "/admin", "/mcp/../x", "/v1/exec"]) {
  assert.equal((await call(path)).status, 404, path);
  assert.deepEqual(sent, [], path);
}
assert.equal((await call("/mcp", "PUT")).status, 405);
assert.equal((await call("/mcp", "POST", "Bearer wrong")).status, 401);
assert.equal((await call("/mcp?x=1")).status, 200);
assert.deepEqual(sent, ["https://primary.example.ts.net/mcp?x=1"]);
assert.equal((await call("/health", "GET", "")).status, 200);
assert.equal(buildUpstreamUrl(env.UPSTREAM_URL, { pathname: "//evil.example/x", search: "" }).origin, env.UPSTREAM_URL);
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class WorkerProxyTests(unittest.TestCase):
    def test_relays_only_bridge_endpoints_to_the_configured_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "worker.mjs").write_text(WORKER.read_text(encoding="utf-8"), encoding="utf-8")
            (Path(tmp) / "check.mjs").write_text(SCRIPT, encoding="utf-8")
            res = subprocess.run(["node", "check.mjs"], cwd=tmp, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
