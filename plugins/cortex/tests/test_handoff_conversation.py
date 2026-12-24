#!/usr/bin/env python3
"""
Isolated unit tests for Cortex `/handoff` (`handoff_conversation.py`),
`session_boot.fetch_triage_queue_pulse`, and `command-deck` auto-route merging.

All tests run strictly against temporary directories and a local mock HTTP server —
zero live Antigravity conversations or host state are mutated.
"""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

CORTEX_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
COMMAND_DECK_SCRIPTS = Path(__file__).resolve().parent.parent.parent / "command-deck" / "scripts"
for _p in (CORTEX_SCRIPTS, COMMAND_DECK_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import handoff_conversation as hc  # noqa: E402
import publish_session_docs as psd  # noqa: E402
import session_boot as sb  # noqa: E402
import command_deck_analytics as cda  # noqa: E402


class _MockConversationServer:
    """In-process mock ConversationService HTTP+JSON server for isolated tests."""

    def __init__(
        self,
        expected_csrf: str = "test-csrf-token",
        reject_models: Dict[str, str] | None = None,
        list_conversations: List[Dict[str, Any]] | None = None,
    ):
        self.expected_csrf = expected_csrf
        self.reject_models = reject_models or {}
        self.list_conversations = list_conversations or []
        self.requests: List[Tuple[str, Dict[str, Any]]] = []
        self._counter = 0
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> str:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                csrf = self.headers.get("x-antigravity-csrf-token", "")
                if csrf != parent.expected_csrf:
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b'{"code":"permission_denied","message":"bad csrf"}')
                    return
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                body = json.loads(raw) if raw.strip() else {}
                method = self.path.rsplit("/", 1)[-1]
                parent.requests.append((method, body))

                if method == "CreateConversation":
                    model = str(body.get("model") or "")
                    if model in parent.reject_models:
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(parent.reject_models[model].encode("utf-8"))
                        return
                    parent._counter += 1
                    new_id = f"00000000-0000-4000-8000-{parent._counter:012d}"
                    resp = {
                        "conversation": {
                            "id": new_id,
                            "metadata": {
                                "projectId": body.get("projectId", ""),
                                "tags": body.get("tags", []),
                            },
                            "annotations": {"title": body.get("title", "")},
                            "state": {"runState": "RUN_STATE_RUNNING" if body.get("prompt") else "RUN_STATE_IDLE"},
                        }
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode("utf-8"))
                    return

                if method == "UpdateConversation":
                    resp = {
                        "id": body.get("conversationId", ""),
                        "annotations": body.get("annotations", {}),
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode("utf-8"))
                    return

                if method == "ListConversations":
                    resp = {"conversations": parent.list_conversations, "nextPageToken": ""}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode("utf-8"))
                    return

                self.send_response(404)
                self.end_headers()

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return f"127.0.0.1:{port}"

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


class TestHandoffConversation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.app_data = self.root / "antigravity"
        self.config_dir = self.root / "config"
        self.cortex_dir = self.root / "cortex"
        self.projects_dir = self.config_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.cortex_dir.mkdir(parents=True, exist_ok=True)

        # Create two fake git repos for snapshot tests
        self.repo_a = self.root / "Projects" / "m-om"
        self.repo_b = self.root / "Projects" / "PhysProof"
        for repo, msg in ((self.repo_a, "init m-om"), (self.repo_b, "init physproof")):
            repo.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Mischa"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "mischa@example.invalid"], cwd=repo, check=True)
            (repo / "README.md").write_text(f"# {repo.name}\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, check=True)

        # Register both projects + a sidecar project
        self.pid_a = "11111111-1111-4111-8111-111111111111"
        self.pid_b = "22222222-2222-4222-8222-222222222222"
        (self.projects_dir / f"{self.pid_a}.json").write_text(
            json.dumps(
                {
                    "id": self.pid_a,
                    "name": "m-om",
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": self.repo_a.as_uri()}}]},
                }
            ),
            encoding="utf-8",
        )
        (self.projects_dir / f"{self.pid_b}.json").write_text(
            json.dumps(
                {
                    "id": self.pid_b,
                    "name": "PhysProof",
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": self.repo_b.as_uri()}}]},
                }
            ),
            encoding="utf-8",
        )
        (self.projects_dir / "sidecar-1.json").write_text(
            json.dumps({"id": "sidecar-1", "name": "swarm/swarm_board", "sidecar": {"sidecarId": "swarm/swarm_board"}}),
            encoding="utf-8",
        )

        # Save env to restore cleanly
        self._orig_env = dict(os.environ)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)
        self._tmp.cleanup()

    def _write_transcript(self, conv_id: str, lines: List[Dict[str, Any]]) -> Path:
        tx = self.app_data / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        tx.parent.mkdir(parents=True, exist_ok=True)
        tx.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return tx

    # --- Model Detection & Preservation Tests ---

    def test_detect_exact_neon_xhigh_from_transcript(self) -> None:
        cid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        self._write_transcript(
            cid,
            [
                {"step_index": 0, "type": "USER_INPUT", "content": "Hello"},
                {"step_index": 5, "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-xhigh"},
            ],
        )
        model, info = hc.resolve_target_model("same", conversation_id=cid, app_data_dir=self.app_data)
        self.assertEqual(model, "gemini-4-neon-xhigh")
        self.assertEqual(info["source"], "transcript_planner_response")

    def test_detect_exact_carbon_from_transcript(self) -> None:
        cid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        self._write_transcript(
            cid,
            [
                {"step_index": 3, "type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high"},
            ],
        )
        model, _ = hc.resolve_target_model(None, conversation_id=cid, app_data_dir=self.app_data)
        self.assertEqual(model, "gemini-4-carbon-high")

    def test_detect_user_settings_change_fallback(self) -> None:
        cid = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
        self._write_transcript(
            cid,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "content": "The user changed setting `Model Selection` from None to Gemini Neon (XHigh).",
                }
            ],
        )
        model, info = hc.resolve_target_model("same", conversation_id=cid, app_data_dir=self.app_data)
        self.assertEqual(model, "gemini-4-neon-xhigh")
        self.assertEqual(info["source"], "transcript_user_settings_change")

    def test_never_silently_defaults_to_flash_when_undetectable(self) -> None:
        model, info = hc.resolve_target_model(
            "same", conversation_id="dddddddd-dddd-4ddd-8ddd-dddddddddddd", app_data_dir=self.app_data
        )
        self.assertIsNone(model)
        self.assertIn("refusing to silently default to flash", info["error"])

    def test_human_model_aliases(self) -> None:
        self.assertEqual(hc.normalize_model_name("Gemini Neon (XHigh)"), "gemini-4-neon-xhigh")
        self.assertEqual(hc.normalize_model_name("Neon Extra High"), "gemini-4-neon-xhigh")
        self.assertEqual(hc.normalize_model_name("Carbon"), "gemini-4-carbon-high")
        self.assertEqual(hc.normalize_model_name("Gemini Carbon (Medium)"), "gemini-4-carbon-medium")
        self.assertEqual(hc.normalize_model_name("Claude Opus 5.5 (High)"), "claude-opus-5-5-high")

    def test_same_family_fallback_never_downgrades_to_flash(self) -> None:
        err = (
            '{"code":"invalid_argument","message":"unknown model \\"gemini-helium-tiered-xhigh\\"; '
            'available models: gemini-3.8-flash-tiered, gemini-4-neon-xhigh, gemini-helium-high, '
            'gemini-helium-low, gemini-helium-medium, gemini-helium-tiered-high"}'
        )
        self.assertEqual(hc.pick_same_family_fallback("gemini-helium-tiered-xhigh", err), "gemini-helium-tiered-high")
        # Unknown family returns None (fails closed, never picks flash)
        self.assertIsNone(hc.pick_same_family_fallback("totally-unknown-model-v9", err))

    # --- Project Resolution Tests ---

    def test_project_resolution_by_name_folder_and_uuid(self) -> None:
        p1, err1 = hc.resolve_project("PhysProof", config_dir=self.config_dir)
        self.assertIsNone(err1)
        self.assertEqual(p1["id"], self.pid_b)

        p2, err2 = hc.resolve_project("physproof", config_dir=self.config_dir)
        self.assertIsNone(err2)
        self.assertEqual(p2["id"], self.pid_b)

        p3, err3 = hc.resolve_project(str(self.repo_a), config_dir=self.config_dir)
        self.assertIsNone(err3)
        self.assertEqual(p3["id"], self.pid_a)

        p4, err4 = hc.resolve_project("nonexistent-repo-xyz", config_dir=self.config_dir)
        self.assertIsNone(p4)
        self.assertIn("not found", err4)

        # Sidecars excluded by default from list_projects
        listed = hc.list_projects(config_dir=self.config_dir)
        self.assertEqual([p["name"] for p in listed], ["m-om", "PhysProof"])

    # --- End-to-End Mock RPC Launch Tests ---

    def test_wave_handoff_preserves_model_writes_packet_and_archives(self) -> None:
        src_cid = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        self._write_transcript(
            src_cid,
            [{"step_index": 2, "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-xhigh"}],
        )
        srv = _MockConversationServer()
        addr = srv.start()
        fake_gh_token = "ghp_" + ("a" * 36)
        try:
            os.environ["ANTIGRAVITY_LS_ADDRESS"] = addr
            os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf-token"
            os.environ["ANTIGRAVITY_CONVERSATION_ID"] = src_cid
            os.environ["ANTIGRAVITY_PROJECT_ID"] = self.pid_a

            # 1) Mechanical gate: --archive without --wrap-completed or --skip-wrap-reason MUST fail closed
            blocked = hc.execute_launch(
                mode="wave",
                title="Wave 2: Should Fail Without Wrap",
                archive_source=True,
                cwd=self.repo_a,
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )
            self.assertFalse(blocked["ok"])
            self.assertTrue(blocked.get("requires_wrap"))
            self.assertEqual(len(srv.requests), 0)

            # 2) With --wrap-completed, launch + archive succeeds and records wrap summary in packet
            res = hc.execute_launch(
                mode="wave",
                title="Wave 2: Finalize Sync",
                goal="Complete Wave 2 sync with zero drift",
                verify_gate="python3 -m unittest discover -s tests -v",
                verified_state=[f"Secret should be redacted: {fake_gh_token}"],
                dead_ends=["Do not use --force on dirty local checkout"],
                next_steps=["Run tests", "Push commit"],
                key_files=[str(self.repo_a / "README.md")],
                wave_label="wave-2",
                cwd=self.repo_a,
                autonomous_loop=True,
                pin_new=True,
                archive_source=True,
                wrap_completed=True,
                wrap_summary="Committed abc1234, distilled 2 memories, synced linux-arm-host",
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )

            # 3) Explicit user opt-out via --skip-wrap-reason also succeeds cleanly
            opt_out = hc.execute_launch(
                mode="wave",
                title="Wave 2: Explicit Skip Wrap",
                archive_source=True,
                skip_wrap_reason="user requested quick archive without wrap",
                no_git_snapshot=True,
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )
        finally:
            srv.stop()

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["model"], "gemini-4-neon-xhigh")
        self.assertEqual(res["project_id"], self.pid_a)
        self.assertTrue(res["archived_source"])
        self.assertTrue(res["wrap_completed"])
        self.assertTrue(res["pinned"])
        self.assertIn("conversation://", res["conversation_link"])
        self.assertTrue(opt_out["ok"], opt_out)
        self.assertTrue(opt_out["archived_source"])
        self.assertEqual(opt_out["skip_wrap_reason"], "user requested quick archive without wrap")

        pkt = Path(res["packet_path"])
        self.assertTrue(pkt.is_file())
        pkt_text = pkt.read_text(encoding="utf-8")
        self.assertIn("Dead Ends / Do Not Repeat", pkt_text)
        self.assertIn("Do not use --force on dirty local checkout", pkt_text)
        self.assertIn("Committed abc1234, distilled 2 memories, synced linux-arm-host", pkt_text)
        self.assertNotIn(fake_gh_token, pkt_text)
        self.assertIn("<REDACTED>", pkt_text)
        self.assertIn("m-om", pkt_text)

        # Verify exact RPC sequence: (res: Create -> Pin -> Archive) + (opt_out: Create -> Archive)
        methods = [m for m, _ in srv.requests]
        self.assertEqual(
            methods,
            ["CreateConversation", "UpdateConversation", "UpdateConversation", "CreateConversation", "UpdateConversation"],
        )
        create_body = srv.requests[0][1]
        self.assertEqual(create_body["model"], "gemini-4-neon-xhigh")
        self.assertEqual(create_body["projectId"], self.pid_a)
        self.assertIn("wave-2", create_body["tags"])
        self.assertIn("autonomous", create_body["prompt"][0]["text"].lower())

        archive_body = srv.requests[2][1]
        self.assertEqual(archive_body["conversationId"], src_cid)
        self.assertTrue(archive_body["annotations"]["archived"])

    def test_side_quest_does_not_clobber_or_archive_and_cross_project_captures_both_repos(self) -> None:
        src_cid = "ffffffff-ffff-4fff-8fff-ffffffffffff"
        self._write_transcript(
            src_cid,
            [{"step_index": 1, "type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high"}],
        )
        srv = _MockConversationServer()
        addr = srv.start()
        try:
            os.environ["ANTIGRAVITY_LS_ADDRESS"] = addr
            os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf-token"
            os.environ["ANTIGRAVITY_CONVERSATION_ID"] = src_cid
            os.environ["ANTIGRAVITY_PROJECT_ID"] = self.pid_a

            sq = hc.execute_launch(
                mode="side-quest",
                title="Fix PipeWire Glitch",
                goal="Audit Bluetooth A2DP fallback",
                cwd=self.repo_a,
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )
            xp = hc.execute_launch(
                mode="cross-project",
                title="Integrate Downstream Proof",
                project_arg="PhysProof",
                goal="Wire new theorem checker into PhysProof",
                cwd=self.repo_a,
                stage_only=True,
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )
        finally:
            srv.stop()

        self.assertTrue(sq["ok"])
        self.assertEqual(sq["model"], "gemini-4-carbon-high")
        self.assertFalse(sq["archived_source"])
        self.assertTrue(xp["ok"])
        self.assertEqual(xp["model"], "gemini-4-carbon-high")
        self.assertEqual(xp["project_id"], self.pid_b)
        self.assertTrue(xp["staged_only"])
        self.assertNotEqual(sq["packet_path"], xp["packet_path"])
        # Stage-only sends NO prompt
        self.assertNotIn("prompt", srv.requests[1][1])
        xp_text = Path(xp["packet_path"]).read_text(encoding="utf-8")
        self.assertIn("Source Repo (`m-om`)", xp_text)
        self.assertIn("Target Repo (`PhysProof`)", xp_text)

    def test_same_family_http_400_retry_succeeds(self) -> None:
        src_cid = "12121212-1212-4121-8121-121212121212"
        self._write_transcript(
            src_cid,
            [{"step_index": 1, "type": "PLANNER_RESPONSE", "model": "gemini-helium-tiered-xhigh"}],
        )
        err_msg = (
            '{"code":"invalid_argument","message":"unknown model \\"gemini-helium-tiered-xhigh\\"; '
            'available models: gemini-3.8-flash-tiered, gemini-helium-high, gemini-helium-tiered-high"}'
        )
        srv = _MockConversationServer(reject_models={"gemini-helium-tiered-xhigh": err_msg})
        addr = srv.start()
        try:
            os.environ["ANTIGRAVITY_LS_ADDRESS"] = addr
            os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf-token"
            os.environ["ANTIGRAVITY_CONVERSATION_ID"] = src_cid
            os.environ["ANTIGRAVITY_PROJECT_ID"] = self.pid_a

            res = hc.execute_launch(
                mode="wave",
                title="Helium Fallback Check",
                no_git_snapshot=True,
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )
        finally:
            srv.stop()

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["model"], "gemini-helium-tiered-high")
        self.assertIn("same-family", res["model_fallback_reason"])

    # --- Event-Driven Triage Queue + SessionStart Pulse + Sidecar Tests ---

    def test_triage_enqueue_dedupe_pulse_and_drain(self) -> None:
        # Empty queue -> SessionStart pulse emits zero tokens
        cnt0, blk0, notice0 = sb.fetch_triage_queue_pulse(self.cortex_dir)
        self.assertEqual(cnt0, 0)
        self.assertEqual(blk0, "")
        self.assertEqual(notice0, "")

        # Create sample log containing a synthetic bearer token to verify redaction
        fake_jwt = "eyJ" + ("a" * 32) + "." + ("b" * 16)
        log_file = self.root / "overnight.log"
        log_file.write_text(f"line 1 ok\nERROR Bearer {fake_jwt}\n", encoding="utf-8")

        # Enqueue works with ZERO Antigravity LS env vars
        os.environ.pop("ANTIGRAVITY_LS_ADDRESS", None)
        os.environ.pop("ANTIGRAVITY_CSRF_TOKEN", None)
        e1 = hc.enqueue_triage_event(
            source="physproof-overnight-purity",
            severity="critical",
            title="RingTheory failed",
            summary="2 lemmas failed",
            project="PhysProof",
            model="Gemini Neon (XHigh)",
            log_paths=[str(log_file)],
            dedupe_key="ringtheory-fail",
            cortex_dir=self.cortex_dir,
        )
        self.assertTrue(e1["ok"])
        self.assertFalse(e1["deduped"])

        # Duplicate key increments occurrences instead of spamming queue
        e2 = hc.enqueue_triage_event(
            source="physproof-overnight-purity",
            severity="critical",
            title="RingTheory failed",
            summary="2 lemmas failed (retry 2)",
            project="PhysProof",
            dedupe_key="ringtheory-fail",
            cortex_dir=self.cortex_dir,
        )
        self.assertTrue(e2["deduped"])
        self.assertEqual(e2["occurrences"], 2)

        # SessionStart pulse now surfaces compact 1-item notice
        cnt1, blk1, notice1 = sb.fetch_triage_queue_pulse(self.cortex_dir)
        self.assertEqual(cnt1, 1)
        self.assertIn("Pending Triage Queue (1 item", blk1)
        self.assertIn("[CRITICAL]", blk1)
        self.assertIn("1 pending triage alert", notice1)

        # Drain against mock ConversationService
        srv = _MockConversationServer()
        addr = srv.start()
        try:
            os.environ["ANTIGRAVITY_LS_ADDRESS"] = addr
            os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf-token"
            dr = hc.drain_triage_queue(
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
            )
        finally:
            srv.stop()

        self.assertTrue(dr["ok"], dr)
        self.assertEqual(dr["drained"], 1)
        self.assertEqual(dr["remaining_pending"], 0)
        res0 = dr["results"][0]
        self.assertEqual(res0["model"], "gemini-4-neon-xhigh")
        self.assertEqual(res0["project_id"], self.pid_b)
        self.assertTrue(res0["pinned"])  # critical alerts pin automatically
        pkt_text = Path(res0["packet_path"]).read_text(encoding="utf-8")
        self.assertNotIn(fake_jwt, pkt_text)
        self.assertIn("Bearer <REDACTED>", pkt_text)

        # Queue is now empty again and done/ has 1 record
        q_after = hc.list_triage_queue(cortex_dir=self.cortex_dir)
        self.assertEqual(q_after["pending_count"], 0)
        self.assertEqual(q_after["recent_done_count"], 1)

    def test_scaffold_sidecar_schema_compliance(self) -> None:
        cfg = hc.build_triage_sidecar_config(
            cron="CRON_TZ=UTC 45 7 * * *",
            model="gemini-4-neon-xhigh",
        )
        self.assertEqual(cfg["builtin"], "schedule")
        self.assertEqual(cfg["restart_policy"], "always")
        self.assertEqual(cfg["args"][0], "CRON_TZ=UTC 45 7 * * *")
        self.assertEqual(cfg["args"][1:4], ["agentapi", "new-conversation", "--model=gemini-4-neon-xhigh"])
        self.assertEqual(cfg["args"][4], "--")
        grants = cfg["agent_permissions"]["access_grants"]
        self.assertTrue(all("(*)" not in g for g in grants))

    def test_command_deck_auto_routes_merge_adds_handoff(self) -> None:
        orig_data_dir = cda.DATA_DIR
        orig_routes_file = cda.AUTO_ROUTES_FILE
        try:
            cda.DATA_DIR = self.root / "cmd-deck"
            cda.AUTO_ROUTES_FILE = cda.DATA_DIR / "auto_routes.json"
            cda.DATA_DIR.mkdir(parents=True, exist_ok=True)
            # Simulate an older persisted auto_routes.json missing handoff-session
            cda.AUTO_ROUTES_FILE.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "enabled": True,
                        "rules": [
                            {
                                "id": "wrap-session",
                                "skill": "wrap",
                                "label": "Custom Label",
                                "enabled": False,
                                "patterns": [r"\bwrap up\b"],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            loaded = cda.load_auto_routes()
            by_id = {r["id"]: r for r in loaded["rules"]}
            # User customization preserved (not overwritten or re-enabled)
            self.assertFalse(by_id["wrap-session"]["enabled"])
            self.assertEqual(by_id["wrap-session"]["label"], "Custom Label")
            # Newly added handoff-session and catch-up-thread merged automatically
            self.assertIn("handoff-session", by_id)
            self.assertEqual(by_id["handoff-session"]["skill"], "handoff")
            self.assertIn("catch-up-thread", by_id)
            self.assertEqual(by_id["catch-up-thread"]["skill"], "catch-up")

            # Precision check on catch-up-thread regex (matches thread catch-ups, ignores email catch-ups)
            import re as _re
            pats = [_re.compile(p, _re.IGNORECASE) for p in by_id["catch-up-thread"]["patterns"]]
            self.assertTrue(any(p.search("catch me up") for p in pats))
            self.assertTrue(any(p.search("catch up on this branch") for p in pats))
            self.assertTrue(any(p.search("where did we leave off") for p in pats))
            self.assertFalse(any(p.search("catch me up on my emails") for p in pats))
            self.assertFalse(any(p.search("catch up on my texts") for p in pats))
        finally:
            cda.DATA_DIR = orig_data_dir
            cda.AUTO_ROUTES_FILE = orig_routes_file

    def test_catchup_probe_idle_time_git_drift_and_newer_siblings(self) -> None:
        from datetime import datetime, timezone

        cid = "77777777-7777-4777-8777-777777777777"
        # Build a transcript whose prior turns ended 4 days earlier, plus a fresh "catch me up" turn now
        steps: List[Dict[str, Any]] = [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-16T10:00:00Z", "content": "Start feature"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-16T10:05:00Z", "model": "gemini-4-neon-xhigh"},
        ]
        # Pad step count past 40 so rehandoff_recommended triggers alongside 4d idle
        for i in range(2, 42):
            steps.append({"step_index": i, "type": "GENERIC", "created_at": "2026-12-16T10:10:00Z", "content": "work"})
        steps.append({"step_index": 42, "type": "USER_INPUT", "created_at": "2026-12-20T22:00:00Z", "content": "catch me up"})
        self._write_transcript(cid, steps)

        # Create a feature branch in repo_a, then add a newer commit on main after idle_since_utc
        default_branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo_a, capture_output=True, text=True, check=True
        ).stdout.strip()
        subprocess.run(["git", "checkout", "-q", "-b", "feat/old-idea"], cwd=self.repo_a, check=True)
        (self.repo_a / "feat.txt").write_text("feature work\n", encoding="utf-8")
        subprocess.run(["git", "add", "feat.txt"], cwd=self.repo_a, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "feat: wip"], cwd=self.repo_a, check=True)
        subprocess.run(["git", "checkout", "-q", default_branch], cwd=self.repo_a, check=True)
        (self.repo_a / "base_update.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "base_update.py"], cwd=self.repo_a, check=True)
        env_commit = dict(os.environ, GIT_AUTHOR_DATE="2026-12-19T12:00:00Z", GIT_COMMITTER_DATE="2026-12-19T12:00:00Z")
        subprocess.run(["git", "commit", "-q", "-m", "refactor: newer base change"], cwd=self.repo_a, env=env_commit, check=True)
        subprocess.run(["git", "checkout", "-q", "feat/old-idea"], cwd=self.repo_a, check=True)

        mock_siblings = [
            {
                "id": cid,
                "annotations": {"title": "Self Thread"},
                "state": {"updateTime": "2026-12-20T22:00:00Z", "runState": "RUN_STATE_RUNNING", "summary": "self"},
            },
            {
                "id": "88888888-8888-4888-8888-888888888888",
                "annotations": {"title": "Newer Wrapped Fix", "archived": True},
                "state": {"updateTime": "2026-12-19T15:00:00Z", "runState": "RUN_STATE_IDLE", "summary": "Shipped the fix"},
            },
            {
                "id": "88888888-8888-4888-8888-999999999999",
                "annotations": {"title": "Older Thread", "archived": False},
                "state": {"updateTime": "2026-12-15T01:00:00Z", "runState": "RUN_STATE_IDLE", "summary": "ancient"},
            },
        ]
        srv = _MockConversationServer(list_conversations=mock_siblings)
        addr = srv.start()
        try:
            os.environ["ANTIGRAVITY_LS_ADDRESS"] = addr
            os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf-token"
            res = hc.run_catchup_probe(
                conversation_id=cid,
                project_id=self.pid_a,
                cwd=self.repo_a,
                do_fetch=False,
                skip_gh=True,
                app_data_dir=self.app_data,
                config_dir=self.config_dir,
                cortex_dir=self.cortex_dir,
                now_utc=datetime(2026, 12, 20, 22, 0, 0, tzinfo=timezone.utc),
            )
        finally:
            srv.stop()

        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "gemini-4-neon-xhigh")
        # Anchored to 2026-12-16T10:10:00Z (before current turn's USER_INPUT) -> ~107.8h idle
        self.assertEqual(res["activity"]["idle_since_utc"], "2026-12-16T10:10:00Z")
        self.assertGreater(res["activity"]["idle_hours"], 100.0)
        self.assertEqual(res["activity"]["context_bloat_level"], "high")
        self.assertTrue(res["activity"]["rehandoff_recommended"])

        # Git drift saw base_update.py landed after idle and feature branch behind by 1 / ahead by 1
        self.assertTrue(res["git"]["on_feature_branch"])
        self.assertEqual(res["git"]["ahead_behind_default"], {"behind": 1, "ahead": 1})
        self.assertIn("base_update.py", res["git"]["touched_files_since_idle"])
        self.assertTrue(any("newer base change" in c for c in res["git"]["commits_since_idle"]))

        # Siblings filter caught the newer ARCHIVED thread and excluded self & older thread
        self.assertTrue(res["siblings"]["available"])
        self.assertEqual(res["siblings"]["updated_since_idle_count"], 1)
        self.assertEqual(res["siblings"]["updated_since_idle"][0]["title"], "Newer Wrapped Fix")
        self.assertTrue(res["siblings"]["updated_since_idle"][0]["archived"])

        # Triage hints summarize posture cleanly
        self.assertTrue(res["triage_hints"]["has_newer_siblings"])
        self.assertTrue(res["triage_hints"]["default_branch_moved"])
        self.assertTrue(res["triage_hints"]["rehandoff_recommended"])
        self.assertFalse(res["triage_hints"]["gh_available"])

    def test_publish_session_docs_skips_handoff_and_triage_packets(self) -> None:
        cid = "99999999-9999-4999-8999-999999999999"
        cdir = self.app_data / "brain" / cid
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / "handoff.md").write_text("# Handoff Packet\n", encoding="utf-8")
        (cdir / "handoff-side-quest-audio.md").write_text("# Handoff Packet\n", encoding="utf-8")
        (cdir / "triage-alert-1.md").write_text("# Triage Packet\n", encoding="utf-8")
        (cdir / "architecture_audit.md").write_text("# Real Architecture Audit\n", encoding="utf-8")
        docs = psd.discover_session_docs(self.app_data / "brain", cid)
        self.assertEqual([d["filename"] for d in docs], ["architecture_audit.md"])


if __name__ == "__main__":
    unittest.main()
