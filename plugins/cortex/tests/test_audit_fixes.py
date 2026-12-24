#!/usr/bin/env python3
"""
Regression tests for the December 2026 audit of cortex: secret redaction, guard false alarms, hook
start-up cost, report mirror names, sync merge rules, sends that must not repeat, and the triage queue.

Everything runs in a temp HOME / CORTEX_DIR; the only network use is a throw-away server on 127.0.0.1.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

os.environ["CORTEX_NO_SYNC"] = "1"

import agency_mcp
import cortex_artifacts
import cortex_comms
import cortex_dream
import cortex_engine
import cortex_mcp
import cortex_runtime
import cortex_sync
import handoff_conversation
import safety_guard


class TempCortex(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cortex = self.root / "cortex"
        self.cortex.mkdir()

    def db(self, name: str = "cortex") -> sqlite3.Connection:
        conn = cortex_engine.init_cortex_db(self.root / name)
        self.addCleanup(conn.close)
        return conn

    def tool(self, conn: sqlite3.Connection, name: str, args: Dict[str, Any]) -> Any:
        res = cortex_mcp.handle_tool(name, args, self.cortex, conn)
        return json.loads(res["content"][0]["text"])


class RedactionTests(TempCortex):
    # Built from pieces so that secret scanners do not flag this file.
    SECRETS = [
        '{"password": "' + "hunter2" * 2 + '"}',
        '"clientSecret": "' + "Zx9" * 6 + '"',
        "xai-" + "A1b2C3d4" * 5,
        "hf_" + "AbCdEfGh" * 4,
        "GOCSPX-" + "aB3" * 9,
        "glpat-" + "aB3dE6gH9" * 2 + "kk",
        "npm_" + "aB3dE6gH9" * 4,
        "sk_live_" + "aB3dE6gH9" * 3,
        "123456789:" + "AAE" + "aB3dE6gH" * 4,
    ]

    def test_new_token_shapes_are_redacted_everywhere(self) -> None:
        for fn in (cortex_engine.redact_secrets, agency_mcp.redact_secrets, handoff_conversation.redact_secrets):
            for s in self.SECRETS:
                token = max(re.findall(r"[A-Za-z0-9_\-:]+", s), key=len)
                self.assertNotIn(token, fn(f"note {s} end"), f"{fn.__module__}: {s[:12]}")

    def test_ordinary_text_is_left_alone(self) -> None:
        for s in ("The password policy changed.", "see hf_ docs", '{"tokens": 1200, "max_tokens": 4096}', "ratio 12:30"):
            self.assertEqual(cortex_engine.redact_secrets(s), s)


class GuardTests(unittest.TestCase):
    def decide(self, cmd: str) -> str:
        return safety_guard.evaluate_payload({"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}})["decision"]

    def test_commands_that_only_mention_a_wipe_are_allowed(self) -> None:
        for cmd in (
            'git commit -m "docs: explain why mkfs.ext4 /dev/sda is blocked"',
            "grep -rn 'mkfs.ext4 /dev/sda' docs/",
            'gh pr create --title "Block mkfs.ext4 /dev/sda"',
            "man mkfs.ext4",
            "echo 'never run mkfs.ext4 /dev/sda'",
        ):
            self.assertEqual(self.decide(cmd), "allow", cmd)

    def test_real_wipes_are_still_denied(self) -> None:
        for cmd in (
            "mkfs.ext4 /dev/sda",
            "git status && mkfs.ext4 /dev/sda",
            'git commit -m "$(mkfs.ext4 /dev/sda)"',
            'git -c alias.x="!mkfs.ext4 /dev/sda" x',
            "git bisect run mkfs.ext4 /dev/sda",
            "echo 'mkfs.ext4 /dev/sda' | sh",
            "(echo select disk 0 & echo clean) | diskpart",
        ):
            self.assertEqual(self.decide(cmd), "deny", cmd)


class HookCostTests(TempCortex):
    def test_recall_hook_does_not_load_the_engine_inside_a_tool_loop(self) -> None:
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import active_recall_hook as h; h.main(); "
            "sys.stderr.write(' '.join(m for m in ('cortex_engine', 'numpy', 'ssl') if m in sys.modules))"
        )
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), CORTEX_DIR=str(self.cortex))
        proc = subprocess.run(
            [sys.executable, "-c", code, str(SCRIPTS_DIR)],
            input=json.dumps({"invocationNum": 3, "conversationId": "c1"}), capture_output=True, text=True, env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr.strip(), "")
        json.loads(proc.stdout)


class RuntimeTests(TempCortex):
    def test_lock_wait_ends_when_a_stale_lock_cannot_be_removed(self) -> None:
        lock = self.root / "x.lock"
        lock.write_text("999999999:1:dead", encoding="utf-8")
        os.utime(lock, (1, 1))
        result: List[bool] = []

        def attempt() -> None:
            with cortex_runtime.file_lock(lock, wait_sec=0.2) as got:
                result.append(got)

        with mock.patch.object(Path, "unlink", side_effect=PermissionError("in use")):
            th = threading.Thread(target=attempt, daemon=True)
            th.start()
            th.join(5)
        self.assertEqual(result, [False])

    def test_a_notice_is_cleared_only_by_its_own_source(self) -> None:
        cortex_runtime.write_worker_notice(self.cortex, "peer sync failed", source="dream")
        cortex_runtime.clear_worker_notice(self.cortex, source="capture")
        self.assertTrue(cortex_runtime.worker_notice_path(self.cortex).exists())
        cortex_runtime.clear_worker_notice(self.cortex, source="dream")
        self.assertFalse(cortex_runtime.worker_notice_path(self.cortex).exists())


class MirrorTests(TempCortex):
    def scan(self, brain: Path, mirror: Path) -> Dict[str, Any]:
        return cortex_artifacts.scan_local_brain(self.cortex, brain, mirror, host="box")

    def test_same_file_name_on_the_same_day_keeps_both_reports(self) -> None:
        brain, mirror = self.root / "brain", self.root / "mirror"
        for conv in ("aaa", "bbb"):
            (brain / conv).mkdir(parents=True)
            fp = brain / conv / "report.md"
            fp.write_text(f"# Report {conv}\n\nbody {conv}\n", encoding="utf-8")
            os.utime(fp, (1_750_000_000, 1_750_000_000))
        for _ in range(2):  # the second scan must not move anything
            res = self.scan(brain, mirror)
            paths = {m["mirror_path"] for m in res["manifest"]}
            self.assertEqual(len(paths), 2)
            conn = self.db()
            for row in conn.execute("SELECT conversation_id, mirror_path FROM artifacts").fetchall():
                self.assertIn(row["mirror_path"], paths)
                self.assertIn(f"body {row['conversation_id']}", (mirror / row["mirror_path"]).read_text(encoding="utf-8"))
        self.assertEqual(res["mirrored_written"], 0)
        self.assertEqual(res["updated"], 0)

    def test_databases_that_already_share_one_mirror_file_are_repaired(self) -> None:
        brain, mirror = self.root / "brain", self.root / "mirror"
        self.test_same_file_name_on_the_same_day_keeps_both_reports()
        conn = self.db()
        conn.execute("UPDATE artifacts SET mirror_path = (SELECT MIN(mirror_path) FROM artifacts WHERE mirror_path NOT LIKE '%--%')")
        conn.commit()
        self.scan(brain, mirror)
        rows = conn.execute("SELECT conversation_id, mirror_path FROM artifacts").fetchall()
        self.assertEqual(len({r["mirror_path"] for r in rows}), 2)
        for r in rows:
            self.assertIn(f"body {r['conversation_id']}", (mirror / r["mirror_path"]).read_text(encoding="utf-8"))

    def test_a_moved_mirror_name_reaches_the_peers(self) -> None:
        def snap(mp: str) -> Dict[str, Any]:
            return {"artifacts": [{"host": "box", "file_path": "/b/r.md", "title": "R", "sha256": "s", "mirror_path": mp,
                                   "created_at": "2026-01-01 00:00:00", "updated_at": "2026-01-01 00:00:00"}]}
        cortex_sync.merge_snapshot(snap("box/2026-01-01_r.md"), self.cortex)
        cortex_sync.merge_snapshot(snap("box/2026-01-01_r--0123abcd.md"), self.cortex)
        cortex_sync.merge_snapshot(snap("box/2026-01-01_r.md"), self.cortex)
        got = self.db().execute("SELECT mirror_path FROM artifacts").fetchone()[0]
        self.assertEqual(got, "box/2026-01-01_r--0123abcd.md")


class SyncTests(TempCortex):
    def both_ways(self, a: str, b: str) -> None:
        cortex_sync.merge_snapshot(cortex_sync.export_snapshot(self.root / a), self.root / b)
        cortex_sync.merge_snapshot(cortex_sync.export_snapshot(self.root / b), self.root / a)

    def test_a_failed_merge_leaves_nothing_behind(self) -> None:
        snap = {
            "memories": [{"title": "Half", "content": "merged", "updated_at": "2026-01-01 00:00:00"}],
            "routines": [{"slug": "r", "run_count": "not a number"}],
        }
        with self.assertRaises(ValueError):
            cortex_sync.merge_snapshot(snap, self.cortex)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)

    def test_a_reopened_link_stays_open_and_a_later_retirement_wins(self) -> None:
        a = self.db("a")
        edge = {"subject": "Box", "predicate": "runs", "object": "Service"}
        self.tool(a, "kg_upsert_relation", edge)
        self.both_ways("a", "b")
        a.execute("UPDATE relations SET valid_until = datetime('now', '-1 hour')")
        a.commit()
        self.both_ways("a", "b")
        self.tool(a, "kg_upsert_relation", edge)
        self.both_ways("a", "b")
        b = self.db("b")
        for conn in (a, b):
            self.assertIsNone(conn.execute("SELECT valid_until FROM relations").fetchone()[0])
        b.execute("UPDATE relations SET valid_until = datetime('now', '+1 hour')")
        b.commit()
        self.both_ways("a", "b")
        for conn in (a, b):
            self.assertIsNotNone(conn.execute("SELECT valid_until FROM relations").fetchone()[0])

    def test_a_renamed_memory_does_not_come_back_under_its_old_title(self) -> None:
        a = self.db("a")
        mid = self.tool(a, "memory_store", {"title": "Old title", "content": "the fact"})["stored_id"]
        self.both_ways("a", "b")
        res = self.tool(a, "cortex_ui_memory_mutate", {"action": "update", "memory_id": mid, "title": "New title"})
        self.assertTrue(res["ok"])
        self.both_ways("a", "b")
        for conn in (a, self.db("b")):
            titles = [r[0] for r in conn.execute("SELECT title FROM memories WHERE superseded_by IS NULL")]
            self.assertEqual(titles, ["New title"])

    def test_a_snapshot_refused_as_too_small_is_not_reported_as_a_good_sync(self) -> None:
        conn = self.db()
        for i in range(60):
            conn.execute("INSERT INTO memories(title, content) VALUES(?, 'x')", (f"m{i}",))
        conn.commit()

        def fake_http(meta: Any, token: str, method: str, path: str, payload: Any = None, timeout: float = 0) -> Dict[str, Any]:
            if path == "/v1/file/read":
                return {"ok": True, "content": json.dumps({"memories": []})}
            return {"ok": True, "returncode": 0, "stdout": "{}"}

        meta = {"cortex_dir": "/r/cortex", "plugins_dir": "/r/plugins", "url": "https://peer.invalid", "os": "linux"}
        with mock.patch.object(cortex_sync, "_http_call", fake_http):
            with self.assertRaises(RuntimeError):
                cortex_sync.sync_with_peer("peer", meta, "t", cortex_dir=self.cortex)
        self.assertFalse((self.cortex / "sync_state.json").exists())

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_snapshot_files_are_private(self) -> None:
        self.db().close()
        out = self.root / "snap.json"
        with mock.patch.object(sys, "argv", ["cortex_sync.py", "--cortex-dir", str(self.cortex), "--export", str(out)]):
            cortex_sync.main()
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)

    def test_mirror_sync_skips_a_sleeping_peer(self) -> None:
        cfg = {"self": "box", "peers": {"p": {"cortex_dir": "/c", "plugins_dir": "/p", "url": "https://p.example.ts.net"}}}
        mesh = self.root / "mesh"
        mesh.mkdir()
        (mesh / "peers.json").write_text(json.dumps(cfg), encoding="utf-8")
        (mesh / "token").write_text("t", encoding="utf-8")
        with mock.patch.object(cortex_artifacts, "_is_mirror_sync_allowed", return_value=(True, "")), \
                mock.patch.object(cortex_artifacts, "_mesh_paths", return_value=(mesh / "peers.json", mesh / "token")), \
                mock.patch.object(cortex_artifacts, "scan_local_brain", return_value={}), \
                mock.patch.object(cortex_sync, "_tailscale_peer_online_map", return_value={"p.example.ts.net": False}), \
                mock.patch.object(cortex_artifacts, "_http_call", side_effect=AssertionError("contacted")):
            res = cortex_artifacts.sync_mirrors_with_peers(self.cortex, self.root / "m")
        self.assertEqual(res["results"][0]["error"], "tailscale_offline")


class MemoryToolTests(TempCortex):
    def test_an_expiry_date_that_cannot_be_read_is_refused(self) -> None:
        conn = self.db()
        with self.assertRaises(ValueError):
            self.tool(conn, "memory_store", {"title": "t", "content": "c", "valid_until": "next friday"})
        mid = self.tool(conn, "memory_store", {"title": "t", "content": "c", "valid_until": "2099-12-31"})["stored_id"]
        with self.assertRaises(ValueError):
            self.tool(conn, "cortex_ui_memory_mutate", {"action": "update", "memory_id": mid, "valid_until": "12/31/2099"})

    def test_dream_keeps_entities_apart_that_differ_only_in_where_the_dots_are(self) -> None:
        conn = self.db()
        names = ["192.168.1.11", "192.168.11.1", "release v1.12", "release v11.2", "Cortex Memory", "cortex-memory"]
        for n in names:
            conn.execute("INSERT INTO entities(name) VALUES(?)", (n,))
        conn.commit()
        fn = next(f for n, f in vars(cortex_dream).items() if callable(f) and "normalized_collision_dedup" in _source(f))
        fn(conn)
        left = {r[0] for r in conn.execute("SELECT name FROM entities")}
        self.assertTrue(set(names[:4]) <= left, left)
        self.assertEqual(len(left & {"Cortex Memory", "cortex-memory"}), 1)


def _source(fn: Any) -> str:
    import inspect
    try:
        return inspect.getsource(fn) if getattr(fn, "__module__", "") == "cortex_dream" else ""
    except (OSError, TypeError):
        return ""


class SendOnceTests(unittest.TestCase):
    def server(self, status: int, delay: float) -> Any:
        hits: List[str] = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                hits.append(self.path)
                time.sleep(delay)
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", "11")
                    self.end_headers()
                    self.wfile.write(b'{"ok":true}')
                except OSError:
                    pass

            def log_message(self, *a: Any) -> None:
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}", hits

    def post(self, local: str, peer: str, timeout: float = 5.0) -> Any:
        cfg = {"_local_url": local, "_token": "", "peers": [{"name": "p", "url": peer}]}
        return cortex_comms._messages_http_json(cfg, "POST", "/v1/send", {"text": "hi"}, timeout=timeout, once=True)

    def test_a_slow_send_is_not_repeated_on_a_peer(self) -> None:
        local, local_hits = self.server(200, 1.0)
        peer, peer_hits = self.server(200, 0)
        res, err = self.post(local, peer, timeout=0.3)
        self.assertIsNone(res)
        self.assertIn("may already have gone through", err)
        self.assertEqual((len(local_hits), len(peer_hits)), (1, 0))

    def test_a_node_that_refused_the_send_hands_over_to_the_next(self) -> None:
        local, _ = self.server(503, 0)
        peer, peer_hits = self.server(200, 0)
        res, _err = self.post(local, peer)
        self.assertTrue(res["ok"])
        self.assertEqual(len(peer_hits), 1)


class HandoffTests(TempCortex):
    def test_two_drains_at_once_do_not_both_run(self) -> None:
        handoff_conversation.enqueue_triage_event(source="s", title="t", summary="x", cortex_dir=self.cortex)
        lock = handoff_conversation.get_triage_queue_dir(self.cortex) / ".drain.lock"
        with cortex_runtime.file_lock(lock) as got:
            self.assertTrue(got)
            with mock.patch.object(handoff_conversation, "execute_launch", side_effect=AssertionError("launched")):
                res = handoff_conversation.drain_triage_queue(cortex_dir=self.cortex)
        self.assertFalse(res["ok"])
        self.assertIn("already running", res["error"])

    def test_a_plain_string_in_packet_json_is_one_entry(self) -> None:
        self.assertEqual(handoff_conversation._packet_list({"next_steps": "run tests"}, "next_steps"), ["run tests"])
        self.assertEqual(handoff_conversation._packet_list({}, "next_steps"), [])

    def test_choosing_a_packet_path_creates_nothing(self) -> None:
        app = self.root / "app"
        handoff_conversation.choose_packet_path("wave", "t", source_conversation_id="c1", app_data_dir=app)
        self.assertFalse(app.exists())


class PageTests(unittest.TestCase):
    def test_messages_page_shows_a_failed_send_and_sends_once(self) -> None:
        page = (SCRIPTS_DIR / "messages_hub_ui.html").read_text(encoding="utf-8")
        for part in ("Not confirmed as sent", "|| sending) return", "ev.source !== window.parent"):
            self.assertTrue(part in page, part)

    def test_a_refresh_does_not_overwrite_the_result_message(self) -> None:
        page = (SCRIPTS_DIR / "cortex_hub_ui.html").read_text(encoding="utf-8")
        body = page[page.index("async function refreshAll()"):page.index("async function syncPeers()")]
        self.assertNotIn("toast(", body)
        self.assertTrue("if (q !== omniLastQuery) return;" in page)


if __name__ == "__main__":
    unittest.main()
