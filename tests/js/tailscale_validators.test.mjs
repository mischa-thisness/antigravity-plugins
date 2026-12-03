// node --test tests/js/  — pure validators exported by the tailscale-admin MCP server.
// Importing the module does not start the stdio server and makes no network or CLI calls.
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  validateApiPath,
  matchDeviceFromList,
  isAclValidationSuccess,
  clampHoursBack,
  scrubSensitivePrefs,
  validateCliTarget,
  validateCliFiles,
  privilegedActionError,
  PRIVILEGED_ENV,
} from "../../plugins/tailscale-admin/scripts/tailscale_mcp.mjs";

const TAILNET = "example.com";

test("validateApiPath keeps requests under https://api.tailscale.com/api/v2/", () => {
  const ok = validateApiPath("/tailnet/{tailnet}/devices", TAILNET);
  assert.equal(ok.normalizedPath, "/tailnet/example.com/devices");
  assert.equal(ok.url, "https://api.tailscale.com/api/v2/tailnet/example.com/devices");

  const encoded = validateApiPath("/tailnet/{tailnet}/acl", "a/b?c");
  assert.equal(encoded.normalizedPath, "/tailnet/a%2Fb%3Fc/acl");
});

test("validateApiPath rejects absolute, scheme-relative, escaping and control-character paths", () => {
  for (const bad of [
    "https://evil.example/api/v2/x",
    "//evil.example/api/v2/x",
    "/\\evil.example",
    "tailnet/x",
    "",
    "/device/1\r\nX-Injected: 1",
    "/device/1\u0000",
    "/../../other",
  ]) {
    assert.throws(() => validateApiPath(bad, TAILNET), Error, `accepted ${JSON.stringify(bad)}`);
  }
});

const DEVICES = [
  { id: "101", nodeId: "nA", hostname: "laptop", name: "laptop.example.ts", addresses: ["100.64.0.1"] },
  { id: "102", nodeId: "nB", hostname: "desktop", name: "desktop.example.ts", addresses: ["100.64.0.2"] },
  { id: "103", nodeId: "nC", hostname: "build", name: "build.example.ts", addresses: ["100.64.0.3"] },
  { id: "104", nodeId: "nD", hostname: "build", name: "build-2.example.ts", addresses: ["100.64.0.4"] },
];

test("matchDeviceFromList resolves exact ids, node ids, IPs and unique names", () => {
  assert.equal(matchDeviceFromList(DEVICES, "101").id, "101");
  assert.equal(matchDeviceFromList(DEVICES, "NB").id, "102");
  assert.equal(matchDeviceFromList(DEVICES, "100.64.0.3").id, "103");
  assert.equal(matchDeviceFromList(DEVICES, "Laptop").id, "101");
  assert.equal(matchDeviceFromList(DEVICES, "desktop.example.ts").id, "102");
  assert.equal(matchDeviceFromList(DEVICES, "build-2").id, "104");
});

test("matchDeviceFromList refuses ambiguous, partial, empty and unknown identifiers", () => {
  assert.throws(() => matchDeviceFromList(DEVICES, "build"), /Ambiguous/);
  assert.throws(() => matchDeviceFromList(DEVICES, "lap"), /No Tailscale device matched/);
  assert.throws(() => matchDeviceFromList(DEVICES, ""), /Provide a device identifier/);
  assert.throws(() => matchDeviceFromList([], "laptop"), /Available devices: none/);
});

test("isAclValidationSuccess only accepts an empty validation result", () => {
  assert.equal(isAclValidationSuccess({ data: {} }), true);
  assert.equal(isAclValidationSuccess({ text: "{}" }), true);
  assert.equal(isAclValidationSuccess({ text: "" }), true);
  assert.equal(isAclValidationSuccess({ data: { message: "bad rule" } }), false);
  assert.equal(isAclValidationSuccess({ data: { errors: ["x"] } }), false);
  assert.equal(isAclValidationSuccess({ data: { data: [{ user: "a" }] } }), false);
  assert.equal(isAclValidationSuccess({ text: "line 3: syntax error" }), false);
});

test("clampHoursBack defaults to 24 and clamps to [1, 720]", () => {
  assert.equal(clampHoursBack(undefined), 24);
  assert.equal(clampHoursBack(null), 24);
  assert.equal(clampHoursBack(""), 24);
  assert.equal(clampHoursBack("abc"), 24);
  assert.equal(clampHoursBack(Infinity), 24);
  assert.equal(clampHoursBack(0), 1);
  assert.equal(clampHoursBack(-5), 1);
  assert.equal(clampHoursBack("48"), 48);
  assert.equal(clampHoursBack(100000), 720);
});

test("scrubSensitivePrefs removes private keys at every level and keeps the rest", () => {
  const prefs = {
    PrivateNodeKey: "k1",
    OldPrivateNodeKey: "k2",
    Hostname: "laptop",
    Config: { PrivateMachineKey: "k3", NetworkLockKey: "k4", UserProfile: { LoginName: "user@example.com" } },
    Persist: { PrivateNodeKey: "k5", Provider: "x" },
  };
  const out = scrubSensitivePrefs(prefs);
  assert.equal(JSON.stringify(out).match(/"k[0-9]"/), null);
  assert.equal(out.Hostname, "laptop");
  assert.equal(out.Persist.Provider, "x");
  assert.equal(scrubSensitivePrefs(null), null);
  assert.equal(scrubSensitivePrefs("text"), "text");
});

test("validateCliTarget rejects option injection, ports and whitespace", () => {
  assert.equal(validateCliTarget("  laptop  ", "ping"), "laptop");
  assert.equal(validateCliTarget("100.64.0.1", "ping"), "100.64.0.1");
  for (const bad of ["", "   ", "--exit-node=x", "-c", "host:22", "a b", "a\nb", "fd7a::1"]) {
    assert.throws(() => validateCliTarget(bad, "ping"), Error, `accepted ${JSON.stringify(bad)}`);
  }
});

test("validateCliFiles rejects empty names and option-looking paths", () => {
  assert.deepEqual(validateCliFiles([" a.txt ", "dir/b.bin"]), ["a.txt", "dir/b.bin"]);
  for (const bad of [[""], ["-rf"], ["--targets"], ["ok.txt", "bad\nname"], [null]]) {
    assert.throws(() => validateCliFiles(bad), Error, `accepted ${JSON.stringify(bad)}`);
  }
});

test("privileged tailnet actions need TAILSCALE_ADMIN_ALLOW_PRIVILEGED", () => {
  const gated = [
    ["ts_keys_manage", { action: "create_auth_key" }],
    ["ts_acl_validate_or_set", { policy: "{}", validate_only: false }],
    ["ts_tailnet_settings", { action: "update_settings", patch: {} }],
    ["ts_api_raw", { method: "post", path: "/tailnet/{tailnet}/keys" }],
    ["ts_api_raw", { method: "DELETE", path: "/device/n1" }],
  ];
  for (const [name, args] of gated) {
    assert.match(privilegedActionError(name, args, {}), new RegExp(PRIVILEGED_ENV), `${name} ungated`);
    assert.match(privilegedActionError(name, args, { [PRIVILEGED_ENV]: "0" }), new RegExp(PRIVILEGED_ENV));
    assert.equal(privilegedActionError(name, args, { [PRIVILEGED_ENV]: "1" }), "");
  }
  const open = [
    ["ts_keys_manage", { action: "list" }],
    ["ts_keys_manage", { action: "delete", key_id: "k1" }],
    ["ts_acl_validate_or_set", { policy: "{}" }],
    ["ts_tailnet_settings", { action: "get_settings" }],
    ["ts_api_raw", { path: "/tailnet/{tailnet}/devices" }],
    ["ts_devices_list", {}],
  ];
  for (const [name, args] of open) {
    assert.equal(privilegedActionError(name, args, {}), "", `${name} should not be gated`);
  }
});
