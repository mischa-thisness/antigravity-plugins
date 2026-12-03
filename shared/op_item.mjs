// CANONICAL COPY: shared/op_item.mjs, vendored byte-for-byte into the plugins listed in shared/vendor.py.
// Edit only this file, then run `python3 shared/vendor.py`.
//
// Store a secret in a 1Password item without putting it on the `op` command line. Assignment statements
// (`token[password]=...`) are visible to other processes through the process list, so the item JSON is
// piped to `op item edit <item>` / `op item create -` on stdin instead (1Password CLI 2.x).
import { execFileSync } from "node:child_process";

// Set `field` to a concealed `value` in an item JSON object (as printed by `op item get --format json`).
export function applyConcealedField(item, field, value) {
  const out = item && typeof item === "object" ? item : {};
  if (!Array.isArray(out.fields)) out.fields = [];
  const existing = out.fields.find((f) => f && (f.label === field || f.id === field));
  if (existing) {
    existing.value = value;
  } else {
    out.fields.push({ id: field, label: field, type: "CONCEALED", value });
  }
  return out;
}

// A new API Credential item template holding the concealed field plus plain-text extras ({label: value}).
export function newApiCredentialTemplate(title, field, value, extraText = {}) {
  const fields = [{ id: field, label: field, type: "CONCEALED", value }];
  for (const [label, v] of Object.entries(extraText)) {
    fields.push({ id: label, label, type: "STRING", value: String(v ?? "") });
  }
  return { title, category: "API_CREDENTIAL", fields };
}

// Update (or create) item `title` in `vault` so `field` holds `value`. Returns "updated" or "created".
// `run` defaults to execFileSync and is injectable for tests. The secret only ever travels on stdin.
export function upsertConcealedField({ opBin, vault, title, field, value, extraText = {}, env, timeout = 15000, run = execFileSync }) {
  const opts = { encoding: "utf8", env, timeout, windowsHide: true, stdio: ["pipe", "pipe", "pipe"] };
  let item = null;
  try {
    const raw = run(opBin, ["item", "get", title, "--vault", vault, "--format", "json", "--reveal"], { ...opts, stdio: ["ignore", "pipe", "pipe"] });
    item = JSON.parse(String(raw || ""));
  } catch {
    item = null;
  }
  if (item) {
    const updated = applyConcealedField(item, field, value);
    run(opBin, ["item", "edit", String(updated.id || title), "--vault", vault], { ...opts, input: JSON.stringify(updated) });
    return "updated";
  }
  const template = newApiCredentialTemplate(title, field, value, extraText);
  run(opBin, ["item", "create", "--vault", vault, "-"], { ...opts, input: JSON.stringify(template) });
  return "created";
}
