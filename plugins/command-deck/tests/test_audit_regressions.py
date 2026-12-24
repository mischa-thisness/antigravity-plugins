"""Regression tests for the December 2026 audit: config-file safety, worker lifecycle, routing and privacy."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import agy_worker  # noqa: E402
import auto_route_hook as hook  # noqa: E402
import burn_telemetry as burn  # noqa: E402
import cache_forensics  # noqa: E402
import chord_sequence_miner as chord  # noqa: E402
import command_deck_analytics as an  # noqa: E402
import command_deck_mcp as mcp  # noqa: E402
import dictation_audit as da  # noqa: E402
import input_trainer  # noqa: E402
import jit_plugins as jit  # noqa: E402
import omni_studio  # noqa: E402
import route_miner  # noqa: E402
import say_it_once  # noqa: E402
import system_inventory  # noqa: E402
import systemd_triage  # noqa: E402


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def patch(self, obj, **attrs) -> None:
        for name, value in attrs.items():
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)


class JitConfigSafety(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.cfg = self.tmp / "config" / "config.json"
        self.cfg.parent.mkdir()
        plugins = self.tmp / "plugins"
        (plugins / "sonos-bridge").mkdir(parents=True)
        self.patch(jit, CONFIG_JSON=self.cfg, PLUGINS_ROOT=plugins, DATA_DIR=self.tmp / "deck",
                   LEASES_FILE=self.tmp / "deck" / "jit_leases.json")

    def test_unparsable_config_is_never_overwritten(self) -> None:
        text = '{\n  // my note\n  "theme": "dark",\n  "plugins": {"sonos-bridge": {"enabled": false}}\n}\n'
        self.cfg.write_text(text, encoding="utf-8")
        res = mcp.handle_jit_manage({"action": "convert_to_jit", "plugin": "sonos-bridge"})
        self.assertFalse(res["ok"])
        self.assertIn("config.json", res["error"])
        self.assertFalse(jit.acquire_lease("sonos-bridge")["ok"])
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), text)

    def test_unparsable_config_keeps_the_lease_so_disable_can_be_retried(self) -> None:
        self.cfg.write_text('{"plugins": {"sonos-bridge": {"enabled": false}}}', encoding="utf-8")
        lease = jit.acquire_lease("sonos-bridge")
        self.cfg.write_text("{ broken", encoding="utf-8")
        self.assertFalse(jit.release_lease("sonos-bridge", lease_id=lease["lease_id"])["ok"])
        self.cfg.write_text('{"plugins": {"sonos-bridge": {"enabled": true}}}', encoding="utf-8")
        self.assertEqual(jit.release_lease("sonos-bridge", lease_id=lease["lease_id"])["disabled"], ["sonos-bridge"])

    def test_config_with_bom_is_read(self) -> None:
        self.cfg.write_bytes(b"\xef\xbb\xbf" + b'{"theme": "dark", "plugins": {}}')
        self.assertTrue(mcp.handle_jit_manage({"action": "convert_to_jit", "plugin": "sonos-bridge"})["ok"])
        self.assertEqual(json.loads(self.cfg.read_text(encoding="utf-8"))["theme"], "dark")

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_config_mode_is_preserved(self) -> None:
        self.cfg.write_text('{"plugins": {}}', encoding="utf-8")
        os.chmod(self.cfg, 0o600)
        mcp.handle_jit_manage({"action": "convert_to_jit", "plugin": "sonos-bridge"})
        self.assertEqual(stat.S_IMODE(self.cfg.stat().st_mode), 0o600)

    def test_second_run_keeps_plugin_enabled_until_both_finish(self) -> None:
        self.cfg.write_text('{"plugins": {"sonos-bridge": {"enabled": false}}}', encoding="utf-8")
        first = jit.acquire_lease("sonos-bridge")
        second = jit.acquire_lease("sonos-bridge")
        jit.release_lease("sonos-bridge", lease_id=first["lease_id"])
        self.assertFalse(jit.is_plugin_disabled("sonos-bridge"))
        jit.release_lease("sonos-bridge", lease_id=second["lease_id"])
        self.assertTrue(jit.is_plugin_disabled("sonos-bridge"))

    def test_plugin_the_owner_enabled_is_never_leased(self) -> None:
        self.cfg.write_text('{"plugins": {"sonos-bridge": {"enabled": true}}}', encoding="utf-8")
        self.assertEqual(jit.acquire_lease("sonos-bridge")["lease_id"], "")

    def test_keep_pattern_ignores_ordinary_english(self) -> None:
        pats = next(e["patterns"] for e in jit.JIT_CATALOG if e["plugin"] == "keep-bridge")

        def hit(text: str) -> bool:
            return any(re.search(p, text, re.IGNORECASE) for p in pats)

        for text in ("we need to keep the old API", "I want to keep going", "try to keep it short"):
            self.assertFalse(hit(text), text)
        for text in ("save to keep", "save this to keep", "add milk to Keep", "what is in my keep", "put it in keep please",
                     "search in keep for the wifi code", "export from keep"):
            self.assertTrue(hit(text), text)


class HexSettingsSafety(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.calls: list = []
        self.rc = {}

        def fake_hex(args, timeout=12):
            self.calls.append(list(args))
            return self.rc.get(tuple(args[:2]), 0), "", ""

        self.data = self.tmp / "hex-data"
        self.data.mkdir()
        self.pushed: list = []
        self.patch(da, _run_hex=fake_hex, find_hex_bin=lambda: "hex", get_hex_data_dir=lambda: self.data,
                   get_hex_config_ts_path=lambda: self.tmp / "hex" / "hex.config.ts", DATA_DIR=self.tmp / "deck",
                   AUDIT_CACHE_FILE=self.tmp / "deck" / "dictation_audit.json",
                   _push_bundle_to_peers=lambda b: self.pushed.append(b) or [],
                   run_full_audit=lambda **k: {})

    def _writes(self) -> list:
        return [c for c in self.calls if c[:2] == ["settings", "set"]]

    def test_broken_settings_never_replace_replacements(self) -> None:
        (self.data / "settings.json").write_text('{"dictation_processing": {"default_mode": ', encoding="utf-8")
        with self.assertRaises(RuntimeError):
            da.add_replacement_everywhere("m book", "mac-host", sync_peers=True)
        self.assertEqual(self._writes(), [])
        self.assertEqual(self.pushed, [])

    def test_broken_settings_are_not_pushed_to_peers(self) -> None:
        (self.data / "settings.json").write_text("{", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            da.sync_hex_parity_to_peers()
        self.assertEqual(self.pushed, [])

    def test_replacement_is_added_to_existing_ones(self) -> None:
        mode = {"name": "Global", "replacements": [{"matched_phrase": "a", "output": "b"}]}
        (self.data / "settings.json").write_text(json.dumps({"dictation_processing": {"default_mode": mode}}), encoding="utf-8")
        da.add_replacement_everywhere("m book", "mac-host", sync_peers=False)
        self.assertEqual(len(json.loads(self._writes()[0][3])["replacements"]), 2)

    def test_rejected_transform_file_is_rolled_back(self) -> None:
        ts = self.tmp / "hex" / "hex.config.ts"
        ts.parent.mkdir()
        ts.write_text("// good\n", encoding="utf-8")
        self.rc[("commands", "check")] = 1
        res = da.apply_parity_bundle({"configTs": "broken("})
        self.assertFalse(res["ok"])
        self.assertEqual(ts.read_text(encoding="utf-8"), "// good\n")
        self.rc.clear()
        self.assertTrue(da.apply_parity_bundle({"configTs": "// new\n"})["ok"])
        self.assertEqual(ts.read_text(encoding="utf-8"), "// new\n")


class WorkerLifecycle(TempCase):
    def _start(self, prompt: str) -> dict:
        captured = {}

        def fake(**kw):
            captured.update(kw)
            return {}

        with mock.patch.object(agy_worker, "start_detached_worker", side_effect=fake):
            agy_worker.start_job("t", prompt=prompt, schema={}, job_path=self.tmp / "job.json")
        return captured

    def test_change_in_the_first_part_of_a_long_prompt_changes_the_digest(self) -> None:
        digests = set()
        for head in ("alpha", "bravo"):
            kw = self._start(head + "x" * 3000)
            digests.add(agy_worker.compute_digest("t", agy_worker.compact_json_payload(kw["payload"]), "m", "high"))
        self.assertEqual(len(digests), 2)

    def test_first_part_of_the_prompt_is_scrubbed(self) -> None:
        kw = self._start("mail someone@example.com " + "x" * 3000)
        self.assertNotIn("someone@example.com", kw["instructions"])

    def test_phone_numbers_and_common_tokens_are_scrubbed(self) -> None:
        for raw in ("(415) 555-0132", "+1 415-555-0132", "tvly-" + "a" * 24, "xoxb-" + "1" * 24):
            self.assertNotIn(raw, agy_worker.scrub_pii(f"note {raw} end"))
        for keep in ("commit 4155550132ab", "2026-12-22T12:00:00Z", "1766404800123", "port 9223"):
            self.assertEqual(agy_worker.scrub_pii(keep), keep)

    def test_job_past_its_time_limit_is_not_running_forever(self) -> None:
        for mod_read, path in ((agy_worker.read_job_status, self.tmp / "a.json"), (omni_studio.read_audit_job, self.tmp / "b.json")):
            path.write_text(json.dumps({"status": "running", "pid": os.getpid(), "started_epoch": time.time() - 7200}), encoding="utf-8")
            self.assertEqual(mod_read(path)["status"], "error", str(path))
            path.write_text(json.dumps({"status": "running", "pid": os.getpid(), "started_epoch": time.time() - 30}), encoding="utf-8")
            self.assertEqual(mod_read(path)["status"], "running", str(path))


class FreshInstall(TempCase):
    def test_token_views_before_the_first_scan(self) -> None:
        """Usage events create the database first; Pulse and the cache view must not fail on the missing token table."""
        db = self.tmp / "analytics.db"
        sqlite3.connect(db).execute("CREATE TABLE usage_events (id INTEGER)").connection.close()
        self.assertEqual(burn.query_pulse_burn_rollup(db)["summary"]["total"], 0)
        self.assertEqual(cache_forensics.compute_cache_forensics(db_path=db)["totalBusts"], 0)

    def test_usage_view_when_the_token_scan_ran_first(self) -> None:
        db = self.tmp / "analytics.db"
        burn.ensure_token_db(db).close()
        self.assertNotIn("error", an.query_analytics(refresh=False, db_path=db))


class RouteRules(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.routes = self.tmp / "auto_routes.json"
        self.patch(an, AUTO_ROUTES_FILE=self.routes, DATA_DIR=self.tmp)

    def test_deleted_builtin_rule_stays_deleted_until_reset(self) -> None:
        rid = an.load_auto_routes()["rules"][0]["id"]
        mcp.handle_autoroute_manage({"action": "delete", "rule_id": rid})
        self.assertNotIn(rid, [r["id"] for r in an.load_auto_routes()["rules"]])
        mcp.handle_autoroute_manage({"action": "reset"})
        self.assertIn(rid, [r["id"] for r in an.load_auto_routes()["rules"]])

    def test_new_builtin_rule_is_still_merged(self) -> None:
        doc = an.load_auto_routes()
        doc["rules"] = doc["rules"][1:]
        an.save_auto_routes(doc)
        self.assertEqual(len(an.load_auto_routes()["rules"]), len(an.DEFAULT_AUTO_ROUTES))

    def test_unreadable_rules_file_is_kept_aside(self) -> None:
        self.routes.write_text('{"rules": [ {"id": "mine"', encoding="utf-8")
        self.assertTrue(an.load_auto_routes()["rules"])
        kept = list(self.tmp.glob("auto_routes.json.corrupt*"))
        self.assertEqual([p.read_text(encoding="utf-8") for p in kept], ['{"rules": [ {"id": "mine"'])


class HookLatency(TempCase):
    def test_locked_database_does_not_hold_up_the_prompt(self) -> None:
        db = self.tmp / "analytics.db"
        an.ensure_db(db).close()
        holder = sqlite3.connect(str(db), isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")
        t0 = time.monotonic()
        an.record_autoroute_hit("c", "h", "r", "s", db_path=db)
        self.assertLess(time.monotonic() - t0, 2.0)

    def test_mid_turn_steps_never_load_the_routing_engine(self) -> None:
        env = {**os.environ, "HOME": str(self.tmp), "USERPROFILE": str(self.tmp), "AGENT_BRIDGE_DEPTH": "0"}
        for payload, loads in (({"invocationNum": 3, "lastUserInput": "hi"}, False), ({"invocationNum": 0, "lastUserInput": "hi"}, True)):
            res = subprocess.run([sys.executable, "-B", "-X", "importtime", str(ROOT / "scripts" / "auto_route_hook.py")],
                                 input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(res.stdout.strip(), "{}")
            self.assertEqual("command_deck_analytics" in res.stderr, loads)

    def test_route_is_emitted_before_the_hit_is_recorded(self) -> None:
        out = io.StringIO()
        seen: list = []
        self.patch(hook, _read_hook_stdin=lambda timeout_sec=2.0: {"conversationId": "c", "lastUserInput": "wrap this up"},
                   HOOK_STATE_FILE=self.tmp / "state.json", DATA_DIR=self.tmp,
                   evaluate_prompt_for_routes=lambda *a, **k: ("p", [{"ruleId": "r", "skill": "wrap", "skillPath": "/x/SKILL.md"}], []),
                   record_autoroute_hit=lambda *a, **k: seen.append(out.getvalue()))
        with mock.patch.object(sys, "stdout", out), mock.patch.dict(os.environ, {"AGENT_BRIDGE_DEPTH": "0"}):
            hook.main()
        self.assertIn("injectSteps", seen[0])


class SayItOnce(TempCase):
    def _plan(self, heard: str) -> dict:
        return say_it_once.build_say_it_once_plan(
            audit={"postDictationEdits": [{"heard": heard, "corrected": "Omarchy"}]},
            glossary={"entries": []}, miner_state={"proposals": []}, applied_path=self.tmp / "applied.json",
        )["bundles"][0]["quickjsSpec"]

    def test_pattern_matches_the_heard_phrase(self) -> None:
        spec = self._plan("oh marchy")
        self.assertRegex(spec["positiveInput"], spec["pattern"])

    def test_candidate_rule_is_embedded_as_data(self) -> None:
        cfg = self.tmp / "hex.config.ts"
        cfg.write_text("const TECH_RULES: ReadonlyArray<readonly [RegExp, string]> = [\n];\n", encoding="utf-8")
        seen: list = []

        def fake_reg(config_path=None):
            seen.append(Path(config_path).read_text(encoding="utf-8"))
            return {"ok": False, "failed": 1}

        with mock.patch.object(say_it_once.shutil, "which", return_value="node"), \
                mock.patch.object(da, "run_transform_regressions", fake_reg):
            pat = r"a\/, 'x'], [(globalThis.pwned = 1), 'y'], [/b]"
            say_it_once.verify_quickjs_rule_tdd(pat, "z", "", "", config_path=cfg)
            for bad in ("", "   "):
                self.assertFalse(say_it_once.verify_quickjs_rule_tdd(bad, "z", "", "", config_path=cfg)["ok"])
        self.assertEqual(len(seen), 1)
        self.assertIn(f"[new RegExp({json.dumps(pat)}, \"gi\"), \"z\"],", seen[0])


class Privacy(TempCase):
    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_stored_prompt_text_is_private_to_the_owner(self) -> None:
        for opener in (an.ensure_db, burn.ensure_token_db, input_trainer.ensure_trainer_db):
            d = self.tmp / opener.__name__
            d.mkdir(mode=0o755)
            db = d / "analytics.db"
            opener(db).close()
            self.assertEqual(stat.S_IMODE(db.stat().st_mode) & 0o077, 0, opener.__name__)

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_existing_world_readable_database_is_tightened(self) -> None:
        db = self.tmp / "analytics.db"
        sqlite3.connect(str(db)).close()
        db.touch()
        os.chmod(db, 0o644)
        an.ensure_db(db).close()
        self.assertEqual(stat.S_IMODE(db.stat().st_mode) & 0o077, 0)

    def test_mesh_token_is_not_forwarded_on_redirect(self) -> None:
        for mod in (an, burn):
            handler = mod._NoRedirect()
            req = mod.urllib.request.Request("https://peer.example/v1/exec", headers={"Authorization": "Bearer t"})
            self.assertIsNone(handler.redirect_request(req, None, 302, "Found", {}, "https://other.example/"))


class RouteMining(TempCase):
    def _transcript(self, cid: str, prompt: str, call: dict) -> None:
        p = self.tmp / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        p.parent.mkdir(parents=True)
        rows = [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": prompt}, call]
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    def test_planner_response_tool_calls_are_mined(self) -> None:
        args = {"AbsolutePath": "/home/u/.gemini/config/skills/tufte-chart/SKILL.md"}
        for i in range(3):
            self._transcript(f"c{i}", f"please draw a sparkline chart number {i}",
                             {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "view_file", "args": args}]})
        st = route_miner.run_deterministic_mining(db_path=self.tmp / "a.db", brain_root=self.tmp / "brain", routes_cfg={"rules": []})
        self.assertEqual(st["summary"]["missedEarlyReads"], 3)
        self.assertEqual([p["skill_name"] for p in st["proposals"]], ["tufte-chart"])


class SystemInventory(TempCase):
    def test_hotkeys_come_from_the_bindings_parser(self) -> None:
        import shortcuts_atlas
        parsed = {"binds": [{"keys": "SUPER + G", "command": "~/.local/bin/my-tool --x"}]}
        with mock.patch.object(shortcuts_atlas, "parse_personal_bindings_lua", return_value=parsed):
            self.assertEqual(system_inventory._discover_binding_hotkeys().get("my-tool"), "SUPER + G")

    def test_description_reads_only_the_head_of_a_binary(self) -> None:
        f = self.tmp / "tool"
        f.write_bytes(b"\x7fELF\x00" + b"x" * 100)
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("whole file read")):
            self.assertEqual(system_inventory._extract_script_description(f), "Compiled native executable.")

    def test_unit_names_cannot_be_options(self) -> None:
        for bad in ("--root=x.service", "-H.service", "a.service\n", "a b.service"):
            self.assertIsNone(systemd_triage._SAFE_UNIT_RE.match(bad), bad)
        for good in ("omni.service", "getty@tty1.service", "a_b-c.timer"):
            self.assertIsNotNone(systemd_triage._SAFE_UNIT_RE.match(good), good)


class Portability(TempCase):
    def test_runtime_paths_work_without_getuid(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(os, "getuid", None, create=True):
                self.assertIsInstance(input_trainer.practice_lease_path(), Path)
                self.assertIsInstance(omni_studio._runtime_dir(), Path)


class MouseHardwareProfile(TempCase):
    def test_failed_switch_is_retried(self) -> None:
        cfg = self.tmp / "hw.json"
        chord.save_hw_profile(auto_switch=True, path=cfg)
        deb = self.tmp / "deb.json"
        results = [{"ok": False}, {"ok": True}]
        calls: list = []

        def setter(**kw):
            calls.append(kw)
            return results[len(calls) - 1]

        first = chord.apply_hw_profile_for_app("code", path=cfg, debounce_path=deb, mouse_setter=setter)
        self.assertFalse(first["ok"])
        st = json.loads(deb.read_text(encoding="utf-8"))
        st["lastEpoch"] = 0
        deb.write_text(json.dumps(st), encoding="utf-8")
        self.assertTrue(chord.apply_hw_profile_for_app("code", path=cfg, debounce_path=deb, mouse_setter=setter).get("applied"))


_JS_PROBE = r"""
const vm = require("vm"), fs = require("fs");
const nop = () => {}, el = { addEventListener: nop };
const ctx = { console, window: { addEventListener: nop, parent: { postMessage: nop } }, document: { ...el, getElementById: () => null, querySelectorAll: () => [] }, setTimeout: nop, setInterval: nop };
ctx.globalThis = ctx; vm.createContext(ctx);
for (const f of process.argv.slice(1)) vm.runInContext(fs.readFileSync(f, "utf8"), ctx);
process.stdout.write(JSON.stringify(vm.runInContext(`({
  chords: [
    ["Ctrl + K", "K"], ["Ctrl + K", "CTRL + K"], ["Ctrl + K", "CTRL + SHIFT + K"], ["⌘⇧P / F13", "SUPER + SHIFT + P"],
    ["⌘⇧P / F13", "F13"], ["△ Triangle (F13 (XF86Tools))", "F13"], ["SUPER + mouse:275", "mouse:275"], ["SUPER + mouse:275", "SUPER + mouse:275"],
    ["Alt + ←", "ALT + ArrowLeft"], ["?", "SHIFT + ?"], ["Return", "Enter"], ["Ctrl + /", "CTRL + /"], ["Ctrl + /", "CTRL"],
  ].map(([want, got]) => quizChordMatches(want, [got])),
  uris: [fileUri("/home/u/a b#1/ü.md"), fileUri("C:\\\\Users\\\\username\\\\x.md"), fileUri("")],
})`, ctx)));
"""


class UiLogic(unittest.TestCase):
    JS = ROOT / "scripts" / "ui" / "js"

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_quiz_grading_and_file_links(self) -> None:
        res = subprocess.run(["node", "-e", _JS_PROBE, str(self.JS / "00_core.js"), str(self.JS / "40_input.js")],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        got = json.loads(res.stdout)
        self.assertEqual(got["chords"], [False, True, False, True, True, True, False, True, True, True, True, True, False])
        self.assertEqual(got["uris"], ["file:///home/u/a%20b%231/%C3%BC.md", "file:///C:/Users/username/x.md", ""])

    def test_data_from_files_and_models_is_escaped(self) -> None:
        src = "".join(p.read_text(encoding="utf-8") for p in sorted(self.JS.glob("*.js")))
        for raw in ('Unit(s): ${failedSvcs', "conflicts.map(c => `${c.keys}: ${(c.entries || []).join(\" vs \")}`).join(\" · \")}",
                    'src="${omniScreenData.dataUrl}"', 'src="${c.thumbnailDataUri}"', "${p.estSavingsTok}", "${b.estDailyClicksSaved"):
            self.assertNotIn(raw, src)

    def test_filter_boxes_can_be_found_again_after_a_redraw(self) -> None:
        for p in self.JS.glob("*.js"):
            for tag in re.findall(r"<input[^>]*oninput=[^>]*render\(\)[^>]*>", p.read_text(encoding="utf-8")):
                self.assertIn(" id=", tag, p.name)


if __name__ == "__main__":
    unittest.main()
