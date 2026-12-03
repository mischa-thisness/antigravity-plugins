// node --test tests/js/  — 1Password writes keep secrets off the `op` command line (shared/op_item.mjs).
// `op` is never run: a stub records each argv and the stdin it would have received.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

import { applyConcealedField, upsertConcealedField } from "../../shared/op_item.mjs";

const SECRET = "placeholder-value-0123456789";

function stub(existing) {
  const calls = [];
  const run = (bin, argv, opts) => {
    calls.push({ bin, argv, input: opts.input });
    if (argv[1] === "get") {
      if (!existing) throw new Error("item not found");
      return JSON.stringify(existing);
    }
    return "";
  };
  return { calls, run };
}

test("editing an existing item sends the secret only on stdin", () => {
  const item = { id: "abc123", title: "Fastmail", fields: [{ id: "jmap_token", label: "jmap_token", type: "CONCEALED", value: "old" }, { label: "username", type: "STRING", value: "me" }] };
  const { calls, run } = stub(item);
  const action = upsertConcealedField({ opBin: "op", vault: "Bot", title: "Fastmail", field: "jmap_token", value: SECRET, run });
  assert.equal(action, "updated");
  assert.deepEqual(calls.map((c) => c.argv.slice(0, 2)), [["item", "get"], ["item", "edit"]]);
  for (const c of calls) assert.ok(!c.argv.join(" ").includes(SECRET), `secret on argv: ${c.argv.join(" ")}`);
  assert.equal(calls[1].argv[2], "abc123");
  const sent = JSON.parse(calls[1].input);
  assert.equal(sent.fields.find((f) => f.label === "jmap_token").value, SECRET);
  assert.equal(sent.fields.find((f) => f.label === "username").value, "me");
});

test("a missing item is created from a piped template", () => {
  const { calls, run } = stub(null);
  const action = upsertConcealedField({ opBin: "op", vault: "Bot", title: "Beeper Desktop API", field: "token", value: SECRET, extraText: { base_url: "http://127.0.0.1:23373" }, run });
  assert.equal(action, "created");
  const create = calls[1];
  assert.deepEqual(create.argv, ["item", "create", "--vault", "Bot", "-"]);
  const tmpl = JSON.parse(create.input);
  assert.equal(tmpl.category, "API_CREDENTIAL");
  assert.deepEqual(tmpl.fields[0], { id: "token", label: "token", type: "CONCEALED", value: SECRET });
  assert.equal(tmpl.fields[1].label, "base_url");
});

test("applyConcealedField adds the field when the item lacks it", () => {
  const out = applyConcealedField({ id: "x" }, "token", SECRET);
  assert.deepEqual(out.fields, [{ id: "token", label: "token", type: "CONCEALED", value: SECRET }]);
});

test("the bridges no longer build op assignment statements for secrets", () => {
  for (const file of ["plugins/beeper-bridge/scripts/beeper_mcp.mjs", "plugins/fastmail-bridge/scripts/fastmail_mcp.mjs"]) {
    const src = fs.readFileSync(new URL(`../../${file}`, import.meta.url), "utf8");
    assert.ok(!/\[password\]=\$\{/.test(src), `${file} still passes a secret as an op assignment`);
    assert.ok(src.includes("upsertConcealedField("), file);
  }
});
