// node --test tests/js/  — which arguments may pass through a cmd.exe batch shim (beeper-bridge).
import { test } from "node:test";
import assert from "node:assert/strict";

import { cmdShimArgError } from "../../plugins/beeper-bridge/scripts/beeper_cmdshim.mjs";

test("ordinary Beeper CLI arguments pass", () => {
  const args = ["send", "file", "--chat", "!room-id:beeper.local", "--text", "Tom & Jerry <3 | ok ^_^", "-y"];
  assert.equal(cmdShimArgError(args), "");
});

test("arguments that break out of batch-file quoting are refused", () => {
  for (const bad of ['say "hi"', "100%", "%PATH%", "line\r\nnext", "nul\0byte"]) {
    assert.match(cmdShimArgError(["--text", bad]), /cmd\.exe/, `accepted ${JSON.stringify(bad)}`);
  }
});
