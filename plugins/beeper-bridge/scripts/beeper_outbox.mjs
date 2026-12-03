/**
 * Outbox policy for Beeper file attachments.
 *
 * `beeper_send_message` and `beeper_stage_draft` only attach files that live inside one folder, the
 * outbox: `BEEPER_OUTBOX_DIR` when set, else `~/BeeperOutbox`. Copy a file there before asking the
 * agent to send it. Symlinks are resolved first, so a link inside the outbox that points at
 * `~/.ssh` or a token file is refused like the target itself.
 *
 * Importing this module has no side effects (tests/js/beeper_outbox.test.mjs imports it directly).
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export function outboxDir(env = process.env, home = os.homedir()) {
  const raw = String(env.BEEPER_OUTBOX_DIR || "").trim();
  if (!raw) return path.join(home, "BeeperOutbox");
  const expanded = raw === "~" ? home : raw.replace(/^~(?=[\\/])/, home);
  return path.resolve(expanded);
}

function isInside(parent, child) {
  const rel = path.relative(parent, child);
  return rel !== "" && !rel.startsWith("..") && !path.isAbsolute(rel);
}

/**
 * Real path of `filePath` when it is a regular file inside the outbox; throws otherwise.
 */
export function resolveOutboxFile(filePath, { env = process.env, home = os.homedir() } = {}) {
  const dir = outboxDir(env, home);
  const raw = String(filePath || "").trim();
  if (!raw) throw new Error("filePath is empty.");
  if (!path.isAbsolute(raw)) {
    throw new Error(`filePath must be an absolute path inside the Beeper outbox (${dir}).`);
  }
  let realDir;
  try {
    realDir = fs.realpathSync(dir);
  } catch {
    throw new Error(
      `The Beeper outbox folder ${dir} does not exist. Create it and copy the file there ` +
        "(or point BEEPER_OUTBOX_DIR at another folder) before sending attachments."
    );
  }
  let realFile;
  try {
    realFile = fs.realpathSync(raw);
  } catch {
    throw new Error(`Attachment not found: ${raw}`);
  }
  if (!isInside(realDir, realFile)) {
    throw new Error(
      `Refusing to attach ${raw}: Beeper attachments must be inside the outbox folder ${dir} ` +
        "(set BEEPER_OUTBOX_DIR to change it). Copy the file there first."
    );
  }
  if (!fs.statSync(realFile).isFile()) {
    throw new Error(`Attachment is not a regular file: ${raw}`);
  }
  return realFile;
}
