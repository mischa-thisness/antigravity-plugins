"""Behaviour of the Life page's own script, run in Node against a small stand-in for the browser."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "scripts" / "life_hub_ui.html"

BROWSER = r"""
const listeners = {}, byId = {}, nodes = {};
function el(extra) {
  const cls = new Set();
  return Object.assign({
    style: { setProperty() {} }, dataset: {}, value: "", defaultValue: "", textContent: "", innerHTML: "", disabled: false, checked: false, isConnected: true,
    classList: { add: c => cls.add(c), remove: c => cls.delete(c), contains: c => cls.has(c), toggle: (c, on) => (on ?? !cls.has(c)) ? (cls.add(c), true) : (cls.delete(c), false) },
    addEventListener() {}, setAttribute() {}, focus() {}, scrollIntoView() {}, closest: () => null, contains: () => false,
    querySelector: () => null, querySelectorAll: () => [], getClientRects: () => [1],
  }, extra);
}
const parent = { postMessage() {} };
globalThis.window = globalThis;
Object.assign(globalThis, {
  parent, localStorage: { getItem: () => null, setItem() {} }, MutationObserver: class { observe() {} },
  addEventListener: (type, fn) => { listeners["window " + type] = fn; },
  document: {
    body: el(), documentElement: el(), activeElement: null,
    getElementById: id => (byId[id] ||= el({ id })),
    querySelector: sel => nodes[sel]?.[0] || null, querySelectorAll: sel => nodes[sel] || [],
    addEventListener: (type, fn) => { listeners[type] = fn; }, createElement: () => el(),
  },
});
const wait = () => new Promise(r => setImmediate(r));
"""


def script() -> str:
    return re.findall(r"<script>(.*?)</script>", PAGE.read_text(encoding="utf-8"), re.S)[-1]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class LifeHubPage(unittest.TestCase):
    def run_js(self, body: str, tz: str = "America/Los_Angeles"):
        code = BROWSER + script() + "\n(async () => {" + body + "})().then(v => { console.log(JSON.stringify(v)); process.exit(0); }, e => { console.error(e); process.exit(1); });"
        # Set in the script, not the environment: Windows ignores TZ there.
        code = f"process.env.TZ = {json.dumps(tz)};\n" + code
        res = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        return json.loads(res.stdout.strip().splitlines()[-1])

    CARDS = """
        const cards = %s.map(slug => el({ dataset: { slug } }));
        nodes[".panel.active"] = [el({ querySelectorAll: () => cards })];
        const marked = () => cards.findIndex(c => c.classList.contains("kbd-focus"));
        nodes[".task-card.kbd-focus"] = cards;
        const calls = []; rpcSend = async (m, p) => { calls.push(p.name); return {}; };
        const press = (key, more) => listeners.keydown({ key, preventDefault() {}, ...more });
    """

    def test_messages_from_other_frames_are_ignored(self) -> None:
        out = self.run_js("""
            mergeHydrate = d => { got.push(d.who); }; const got = [];
            const say = (who, source) => listeners["window message"]({ source, data: { method: "ui/notifications/tool-result", params: { structuredContent: { who } } } });
            say("stranger", {}); say("self", window); say("host", parent);
            return got;""")
        self.assertEqual(out, ["host"])

    def test_j_walks_past_a_task_shown_twice(self) -> None:
        out = self.run_js(self.CARDS % '["a","b","a","c"]' + """
            const seen = []; for (let i = 0; i < 5; i++) { press("j"); seen.push(marked()); } return seen;""")
        self.assertEqual(out, [0, 1, 2, 3, 3])

    def test_x_never_finishes_a_task_nobody_chose(self) -> None:
        out = self.run_js(self.CARDS % '["a","b"]' + """
            press("x"); await wait(); const first = calls.length, at = marked();
            press("x", { repeat: true }); await wait(); const held = calls.length;
            press("x"); await wait(); return [first, at, held, calls[0]];""")
        self.assertEqual(out, [0, 0, 0, "life_action_complete"])

    def test_escape_ends_the_chat(self) -> None:
        out = self.run_js("""
            chatState.open = true; nodes[".modal-bg.open"] = [document.getElementById("chatModal")];
            listeners.keydown({ key: "Escape" }); return chatState.open;""")
        self.assertFalse(out)

    def test_refused_save_keeps_the_form_and_says_so(self) -> None:
        out = self.run_js("""
            rpcSend = async () => ({ isError: true, content: [{ text: "disk full" }] });
            const modal = document.getElementById("actionModal"); modal.classList.add("open");
            document.getElementById("qaTitle").value = "Typed";
            await submitActionModal(false); const kept = modal.classList.contains("open"), said = [byId.toast.textContent];
            await setActionStatus("a", "done"); said.push(byId.toast.textContent);
            selectedSlugs.add("a"); selectedSlugs.add("b"); await batchMarkStatus("done"); said.push(byId.toast.textContent);
            return { kept, said, selected: [...selectedSlugs] };""")
        self.assertTrue(out["kept"])
        for text in out["said"]:
            self.assertIn("disk full", text)
        self.assertEqual(out["selected"], ["a", "b"])

    def test_unsent_messages_are_not_lost(self) -> None:
        out = self.run_js("""
            rpcSend = async () => ({ isError: true, content: [{ text: "no" }] });
            chatState.slug = "t"; byId.chatInput = el({ value: "a long question" }); await sendChatMessage();
            followupDrafts.set("r1", "code"); await continueAgentRun("r1", "t", el({ value: "code" }));
            return [byId.chatInput.value, followupDrafts.get("r1")];""")
        self.assertEqual(out, ["a long question", "code"])

    def test_untouched_copy_does_not_wipe_a_typed_reply(self) -> None:
        out = self.run_js("""
            nodes["[data-followup-run]"] = [el({ dataset: { followupRun: "r" }, value: "typed" }), el({ dataset: { followupRun: "r" } })];
            snapshotFollowupInputs(); return followupDrafts.get("r");""")
        self.assertEqual(out, "typed")

    def test_dates_east_and_west_of_utc(self) -> None:
        for tz in ("Asia/Tokyo", "UTC", "America/Los_Angeles"):
            with self.subTest(tz=tz):
                self.assertEqual(self.run_js('state.today = "2026-03-01"; return [addDaysIso(1), addDaysIso(-1)];', tz), ["2026-03-02", "2026-02-28"])

    def test_times_with_a_negative_offset(self) -> None:
        out = self.run_js("""
            const at = new Date(Date.now() - 10 * 3600e3 + 60e3).toISOString().slice(0, 19);  // two hours ago, written in UTC-8
            return relTime(at + "-08:00");""")
        self.assertEqual(out, "1h ago")

    def test_links_are_not_nested(self) -> None:
        out = self.run_js("return renderMiniMd('[see https://a.com/x](https://b.com/y) and `https://c.com`');")
        self.assertEqual(out.count("<a "), 1)
        self.assertIn("<code>https://c.com</code>", out)

    def test_cleaner_error_text_is_escaped(self) -> None:
        out = self.run_js("""
            cleanerScanData = { channel_status: { gmail: { ok: false, error: "<img src=x onerror=boom()>" } } };
            renderCleanerScanResults(); return byId.clnScanArea.innerHTML;""")
        self.assertNotIn("<img", out)

    def test_failed_preview_forgets_the_document_before_it(self) -> None:
        out = self.run_js("""
            currentDrivePreview = { title: "Old" }; rpcSend = async () => ({ isError: true });
            await openDrivePreview(2, ""); return currentDrivePreview;""")
        self.assertIsNone(out)


class LifeHubMarkup(unittest.TestCase):
    def test_respects_reduced_motion_and_wraps_tabs(self) -> None:
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("@media (prefers-reduced-motion: reduce)", text)
        self.assertRegex(text, r"@container life_shell \(max-width: 580px\) \{\s*\.tabs \{ flex-wrap: wrap; \}")


if __name__ == "__main__":
    unittest.main()
