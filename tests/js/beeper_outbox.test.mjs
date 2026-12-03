// node --test tests/js/  — outbox policy for Beeper file attachments (beeper-bridge).
// Works on temp folders only; nothing is sent and Beeper is never contacted.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { outboxDir, resolveOutboxFile } from "../../plugins/beeper-bridge/scripts/beeper_outbox.mjs";

function makeHome() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "beeper-outbox-"));
  const outbox = path.join(home, "BeeperOutbox");
  fs.mkdirSync(outbox);
  fs.mkdirSync(path.join(home, ".ssh"));
  fs.writeFileSync(path.join(home, ".ssh", "id_test"), "not a real key\n");
  fs.writeFileSync(path.join(outbox, "report.txt"), "hello\n");
  return { home, outbox, env: {} };
}

test("outboxDir defaults to ~/BeeperOutbox and honours BEEPER_OUTBOX_DIR", () => {
  const home = path.resolve("/home/example");
  assert.equal(outboxDir({}, home), path.join(home, "BeeperOutbox"));
  assert.equal(outboxDir({ BEEPER_OUTBOX_DIR: "~/Share" }, home), path.join(home, "Share"));
  assert.equal(outboxDir({ BEEPER_OUTBOX_DIR: path.resolve("/srv/out") }, home), path.resolve("/srv/out"));
});

test("a regular file inside the outbox is accepted", () => {
  const { home, outbox, env } = makeHome();
  const got = resolveOutboxFile(path.join(outbox, "report.txt"), { env, home });
  assert.equal(got, fs.realpathSync(path.join(outbox, "report.txt")));
});

test("files outside the outbox, traversal and relative paths are refused", () => {
  const { home, outbox, env } = makeHome();
  for (const bad of [
    path.join(home, ".ssh", "id_test"),
    path.join(outbox, "..", ".ssh", "id_test"),
    "report.txt",
    "",
  ]) {
    assert.throws(() => resolveOutboxFile(bad, { env, home }), Error, `accepted ${bad}`);
  }
  assert.throws(() => resolveOutboxFile(outbox, { env, home }), /outbox|regular file/);
});

test("a missing outbox folder refuses every attachment", () => {
  const { home, outbox } = makeHome();
  const env = { BEEPER_OUTBOX_DIR: path.join(home, "missing") };
  assert.throws(() => resolveOutboxFile(path.join(outbox, "report.txt"), { env, home }), /does not exist/);
});

test("a symlink inside the outbox that points outside it is refused", (t) => {
  const { home, outbox, env } = makeHome();
  const link = path.join(outbox, "innocent.txt");
  try {
    fs.symlinkSync(path.join(home, ".ssh", "id_test"), link, "file");
  } catch {
    t.skip("symlinks need extra privileges on this system");
    return;
  }
  assert.throws(() => resolveOutboxFile(link, { env, home }), /outbox/);
});
