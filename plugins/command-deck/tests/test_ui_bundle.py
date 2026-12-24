#!/usr/bin/env python3
"""Wave 1 tests: UI bundle assembly, cold-open latency & payload budgets, agy_worker guards, auto_route_hook hardening."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_worker  # noqa: E402
import auto_route_hook as arh  # noqa: E402
import command_deck_icons as icons_mod  # noqa: E402
import command_deck_mcp as mcp_mod  # noqa: E402
import ui_bundle  # noqa: E402


class TestWave1Foundation(unittest.TestCase):
    def test_ui_bundle_and_per_file_node_check(self) -> None:
        js_files = ui_bundle.list_js_files()
        self.assertGreaterEqual(len(js_files), 7)
        html = ui_bundle.get_atlas_html()
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn('data-tab="pulse"', html)
        self.assertIn('data-tab="omni"', html)
        self.assertIn('data-tab="input"', html)
        self.assertIn('data-tab="hex"', html)
        self.assertIn('data-tab="capabilities"', html)
        self.assertIn('data-tab="system"', html)
        self.assertIn('data-tab="analytics"', html)

        # Ensure no </script> literal breaks inline script assembly
        m = re.search(r"<script>([\s\S]*?)</script>", html)
        self.assertIsNotNone(m)
        js_body = m.group(1)
        self.assertNotIn("</script>", js_body.lower())

        node = shutil.which("node")
        if node:
            for jf in js_files:
                proc = subprocess.run([node, "--check", str(jf)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"JS syntax error in {jf.name}:\n{proc.stderr}")

    def test_cold_open_latency_and_json_budget(self) -> None:
        t0 = time.perf_counter()
        res = mcp_mod.handle_tool("open_command_deck", {})
        dt_ms = (time.perf_counter() - t0) * 1000
        atlas = res["structuredContent"]
        raw = json.dumps(atlas, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertLess(dt_ms, 300.0, f"Cold open exceeded 300ms gate: {dt_ms:.1f}ms")
        self.assertLessEqual(len(raw), 260 * 1024, f"Initial JSON exceeded 260KB gate: {len(raw):,} B")
        # Verify deduplicated icon registry (zero src==fallback duplicates)
        for k, entry in (atlas.get("icons") or {}).items():
            self.assertNotEqual(entry.get("fallback"), entry.get("src"), f"Duplicate src==fallback in icon {k}")

    def test_hooks_json_portable_python3(self) -> None:
        hooks_path = TESTS_DIR.parent / "hooks.json"
        raw = hooks_path.read_text(encoding="utf-8")
        self.assertNotIn("/opt/homebrew/bin/python3", raw)
        self.assertIn("python3 ./scripts/auto_route_hook.py", raw)

    def test_auto_route_hook_blocks_json_code_and_subagents(self) -> None:
        self.assertTrue(arh._is_subagent({"parentConversationId": "parent-123"}))
        self.assertTrue(arh._is_subagent({"isSubagent": True}))
        self.assertTrue(arh._is_subagent({"nestingDepth": 1}))
        self.assertTrue(arh.should_skip_prompt('{"task":"hex-annotate","contact_sheet":"contact-sheet.png"}'))
        self.assertTrue(arh.should_skip_prompt("You are an auditor. Inspect .hexannotation json_schema."))
        self.assertTrue(arh.should_skip_prompt("x" * 2600))
        # Code block mention of hex-annotate must NOT trigger route
        stripped = arh.strip_non_prose_blocks('Check ```json\n{"file": "123.hexannotation"}\n``` in `contact-sheet.png`')
        self.assertNotIn("hexannotation", stripped)
        self.assertNotIn("contact-sheet.png", stripped)

    def test_agy_worker_flock_cache_env_and_pii_scrub(self) -> None:
        env = agy_worker.build_worker_env()
        self.assertEqual(env.get("AGENT_BRIDGE_DEPTH"), "1")
        self.assertNotIn("GEMINI_API_KEY", env)
        self.assertNotIn("GOOGLE_API_KEY", env)

        fake_key = "-".join(("sk", "ant", "1234567890abcdef"))  # built here so secret scanners do not flag this file
        scrubbed = agy_worker.scrub_pii(f"Contact test@example.com at 100.64.0.9 with {fake_key} and <private>secret</private>")
        self.assertNotIn("test@example.com", scrubbed)
        self.assertNotIn("100.64.0.9", scrubbed)
        self.assertNotIn(fake_key, scrubbed)
        self.assertNotIn("secret", scrubbed)

        with tempfile.TemporaryDirectory() as td:
            lock_p = Path(td) / "worker.lock"
            cache_p = Path(td) / "cache.json"
            l1 = agy_worker.SingleFlightLock(lock_path=lock_p)
            l2 = agy_worker.SingleFlightLock(lock_path=lock_p)
            self.assertTrue(l1.acquire())
            self.assertFalse(l2.acquire(), "Second concurrent lock should fail non-blocking flock")
            l1.release()
            self.assertTrue(l2.acquire())
            l2.release()

            # SHA-256 cache hit returns 0-token cached result without calling agy
            payload = {"a": 1}
            p_str = agy_worker.compact_json_payload(payload)
            dig = agy_worker.compute_digest("unit_test", p_str, "gemini-helium-high", "high")
            agy_worker.store_cached_result(dig, "unit_test", {"headline": "cached!"}, cache_path=cache_p)
            res = agy_worker.run_structured_worker(
                task_kind="unit_test",
                instructions="Test",
                payload=payload,
                json_schema={"type": "object"},
                cache_path=cache_p,
                lock_path=lock_p,
                agy_bin="/nonexistent/agy",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["cached"])
            self.assertEqual(res["result"]["headline"], "cached!")

    def test_icons_cover_omarchy_mcp_servers_and_app_icons(self) -> None:
        for srv in ("homelab_netops", "omarchy-bridge_omarchy", "council_ledger", "deep-research_ledger", "pixel-bridge_desk_presence"):
            self.assertIn(srv, icons_mod.MCP_SERVER_META)
        for app_k in ("antigravity", "claude", "chrome_web", "terminal", "code_editor", "media_youtube", "voice_capture"):
            uri = icons_mod.resolve_app_group_icon(app_k)
            self.assertTrue(uri.startswith("data:image/"))
            # Base64 overhead <= 11 KB confirms raw <= 8 KB raster / <= 14 KB SVG gate
            self.assertLessEqual(len(uri), 12000, f"App icon {app_k} too large: {len(uri)} bytes")


if __name__ == "__main__":
    unittest.main()
