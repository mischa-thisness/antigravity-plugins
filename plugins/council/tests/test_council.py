#!/usr/bin/env python3
"""
Isolated unit, SQLite FTS5, workflow-engine, UI-contract, and MCP JSON-RPC 2.0
test suite for the `council` plugin (pure Python 3.9+ stdlib).

Runs strictly in temporary directories — never touches live ~/.config/council/ledger.db.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
WORKFLOW_SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "council" / "scripts"

for p in (SCRIPTS_DIR, WORKFLOW_SCRIPTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import council_db  # noqa: E402
import council_lib  # noqa: E402
import council_mcp  # noqa: E402


class TestStaticInvariants(unittest.TestCase):
    def test_plugin_manifest_and_assets(self) -> None:
        pj = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(pj["name"], "council")
        self.assertEqual(pj["license"], "MIT")
        self.assertFalse(re.match(r"^(?:Antigravity|Gemini|Claude|Cursor)\b", pj["displayName"]))
        self.assertLessEqual(len(pj.get("suggestedPrompts") or []), 3)
        self.assertTrue((PLUGIN_ROOT / pj["logo"]).is_file())

    def test_mcp_config_portable(self) -> None:
        raw = (PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8")
        cfg = json.loads(raw)
        srv = cfg["mcpServers"]["ledger"]
        self.assertEqual(srv["command"], "python3")
        self.assertEqual(srv["args"], ["${PLUGIN_ROOT}/scripts/council_mcp.py"])
        self.assertEqual(srv["env"]["PYTHONUTF8"], "1")
        self.assertNotRegex(raw, r"(?:/Users/|C:\\\\?Users\\\\?|/opt/homebrew/|/usr/bin/python3)")

    def test_agents_enforce_model_inherit(self) -> None:
        # Persona references live under skills/council/references/personas/ so Turn-1 <subagents> stays lean
        agents_dir = PLUGIN_ROOT / "agents"
        if agents_dir.is_dir():
            self.assertEqual(list(agents_dir.glob("*.md")), [], "Keep council agents archived out of Turn-1 <subagents>")
        personas_dir = PLUGIN_ROOT / "skills" / "council" / "references" / "personas"
        files = sorted(personas_dir.glob("council-*.md"))
        self.assertEqual(len(files), 6)
        for fp in files:
            txt = fp.read_text(encoding="utf-8")
            self.assertIn("model: inherit", txt, f"{fp.name} must enforce model: inherit")
            self.assertIn("subagent: true", txt)

    def test_ui_html_csp_and_js_syntax(self) -> None:
        html = (SCRIPTS_DIR / "council_ui.html").read_text(encoding="utf-8")
        self.assertLess(len(html.encode("utf-8")), 10 * 1024 * 1024)
        self.assertIn("ui/initialize", html)
        self.assertIn("ui/notifications/initialized", html)
        self.assertIn("ui/notifications/tool-result", html)
        self.assertIn("ui/notifications/host-context-changed", html)
        self.assertIn("com.google.antigravity/toggle-aux-pane", html)
        # Zero inline event handlers (CSP hygiene)
        self.assertNotRegex(html, r"\son(?:click|change|input|submit|keydown)\s*=")
        # Honest local-ledger wording + sanitized ui/message + 1-click snooze controls
        self.assertNotIn("LEDGER SYNCED", html)
        self.assertIn("LOCAL LEDGER", html)
        self.assertIn("sanitizePromptField", html)
        self.assertIn("snooze-revisit", html)
        self.assertIn("mark-reviewed", html)
        # Validate inline <script> syntax via node --check when available
        m = re.search(r"<script>([\s\S]*?)</script>", html)
        self.assertIsNotNone(m)
        if shutil.which("node"):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
                tf.write(m.group(1))
                js_path = tf.name
            try:
                proc = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"JS syntax error: {proc.stderr}")
            finally:
                os.unlink(js_path)


    def test_zero_network_and_zero_mesh_token_boundary(self) -> None:
        """Enforce CNL-20261206-8228 Go-Gate: plugins/council stays strictly local, zero-network, zero-mesh-token."""
        forbidden = [
            "antigravity-mesh/token",
            "PEER_MESH_TOKEN",
            "/v1/exec",
            "urllib.request",
        ]
        for fp in sorted((PLUGIN_ROOT / "scripts").glob("*.py")):
            txt = fp.read_text(encoding="utf-8")
            for pat in forbidden:
                self.assertNotIn(pat, txt, f"{fp.name} must not contain {pat!r}")
        for fp in sorted((PLUGIN_ROOT / "skills" / "council" / "scripts").glob("*.py")):
            txt = fp.read_text(encoding="utf-8")
            for pat in forbidden:
                self.assertNotIn(pat, txt, f"{fp.name} must not contain {pat!r}")

    def test_revisit_due_query_and_uid_hygiene(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = council_db.connect_db(Path(tmp) / "ledger.db")
            try:
                b = council_db.upsert_session(conn, title="Overdue Test Decision", tier="deep")
                sid = b["session"]["id"]
                self.assertTrue(bool(b["session"]["origin_host"]))
                b2 = council_db.record_verdict(
                    conn,
                    session_id=sid,
                    verdict_headline="Proceed carefully.",
                    verdict_stance="APPROVE_WITH_GATES",
                    confidence=85,
                    review_date="2020-01-01",
                    kill_criteria=[
                        {
                            "kind": "go_gate",
                            "owner_seat": "security",
                            "condition_text": "Path traversal test passes.",
                            "mitigation_text": "Enforce safe_artifact_path().",
                            "status": "armed",
                        }
                    ],
                )
                gate_uid = b2["kill_criteria"][0]["uid"]
                self.assertTrue(gate_uid.startswith("KC-"))

                # query_sessions(status='revisit_due') MUST find overdue 'decided' rows (matching stats)
                due = council_db.query_sessions(conn, status="revisit_due")
                self.assertEqual(due["total"], 1)
                self.assertEqual(due["items"][0]["id"], sid)
                self.assertEqual(council_db.get_calibration_stats(conn)["revisit_due"], 1)

                # Update gate by stable uid + record cortex_memory_uuid
                b3 = council_db.update_decision(
                    conn,
                    session_id=sid,
                    gate_uid=gate_uid,
                    gate_status="passed",
                    cortex_memory_uuid="aaeee08a-a4d5-5e6e-a173-c3f8864b9f81",
                )
                self.assertEqual(b3["kill_criteria"][0]["status"], "passed")
                self.assertEqual(b3["session"]["cortex_memory_uuid"], "aaeee08a-a4d5-5e6e-a173-c3f8864b9f81")
                self.assertTrue(b3["session"]["cortex_logged"])
            finally:
                conn.close()

    def test_artifact_reader_rejects_traversal_and_outside_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            allowed_dir = tpath / "allowed"
            outside_dir = tpath / "outside"
            allowed_dir.mkdir()
            outside_dir.mkdir()
            good_md = allowed_dir / "ok.md"
            good_md.write_text("# Safe Artifact\n", encoding="utf-8")
            secret_md = outside_dir / "USER.md"
            secret_md.write_text("# Private Profile\n", encoding="utf-8")

            conn = council_db.connect_db(allowed_dir / "ledger.db")
            try:
                b = council_db.upsert_session(conn, title="Confinement Test")
                sid = b["session"]["id"]

                # 1. Explicit outside path -> rejected
                council_db.record_verdict(
                    conn, session_id=sid, verdict_headline="Test", verdict_stance="APPROVE", confidence=90,
                    artifact_path=str(secret_md),
                )
                r1 = council_mcp.handle_tool("council_ui_read_artifact", {"session_id": sid}, conn, extra_artifact_roots=[allowed_dir])
                self.assertFalse(r1["structuredContent"]["exists"])
                self.assertTrue(r1["structuredContent"].get("rejected"))

                # 2. Relative .. traversal -> rejected
                trav = str(allowed_dir / ".." / "outside" / "USER.md")
                council_db.update_decision(conn, session_id=sid, artifact_path=trav)
                r2 = council_mcp.handle_tool("council_ui_read_artifact", {"session_id": sid}, conn, extra_artifact_roots=[allowed_dir])
                self.assertFalse(r2["structuredContent"]["exists"])
                self.assertTrue(r2["structuredContent"].get("rejected"))

                # 3. Legitimate file inside allowed root -> succeeds
                council_db.update_decision(conn, session_id=sid, artifact_path=str(good_md))
                r3 = council_mcp.handle_tool("council_ui_read_artifact", {"session_id": sid}, conn, extra_artifact_roots=[allowed_dir])
                self.assertTrue(r3["structuredContent"]["exists"])
                self.assertIn("Safe Artifact", r3["structuredContent"]["content"])
            finally:
                conn.close()


class TestCouncilLedgerDB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "ledger.db"
        self.conn = council_db.connect_db(self.db_path)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_full_deliberation_lifecycle_and_calibration(self) -> None:
        b0 = council_db.upsert_session(
            self.conn,
            title="Adopt WAL SQLite for Telemetry",
            question="Should we move local state to WAL SQLite with FTS5?",
            workspace="demo-repo",
            tier="deep",
            phase="phase0_evidence",
            door_type="type2_reversible",
            seats=[{"seat_key": k, "status": "pending"} for k in ("architect", "operator", "contrarian", "auditor", "advocate")],
            evidence=[
                {
                    "source_kind": "local_code",
                    "title": "Cold Boot Trace",
                    "claim": "Current JSON parse takes 40ms at 1500 rows.",
                    "verification": "verified",
                    "citation": "bench/trace.log",
                }
            ],
        )
        sid = b0["session"]["id"]
        self.assertTrue(sid.startswith("CNL-"))
        self.assertEqual(b0["telemetry"]["seat_count"], 5)
        self.assertEqual(b0["telemetry"]["evidence_count"], 1)

        art_file = Path(self.tmp.name) / "council_wal_sqlite.md"
        art_file.write_text("# Decision Record\nApproved with gates.\n", encoding="utf-8")

        b1 = council_db.record_verdict(
            self.conn,
            session_id=sid,
            verdict_headline="Approve WAL SQLite + FTS5 gated on concurrency benchmark.",
            verdict_stance="APPROVE_WITH_GATES",
            confidence=88,
            consensus_ratio="5/5",
            door_type="type2_reversible",
            runner_up_steelman="Flat JSON is simpler to diff in Git, but fails O(1) cold-boot latency.",
            execution_plan_md="1. Ship schema\n2. Run concurrent WAL stress test",
            artifact_path=str(art_file),
            review_date="2027-01-15",
            tags="sqlite,architecture,latency",
            seats=[
                {
                    "seat_key": "architect",
                    "r1_stance": "APPROVE",
                    "r1_confidence": 82,
                    "r1_thesis": "O(log N) indexing wins at scale.",
                    "r1_assumptions": ["Read-heavy access"],
                    "r1_premortem": "Schema migration drift.",
                    "r2_stance": "APPROVE_WITH_GATES",
                    "r2_confidence": 90,
                    "r2_strongest_attack": "Flat JSON degrades linearly.",
                    "r2_concession": "Added concurrency gate per Auditor.",
                    "r2_flip_condition": "Startup > 15ms.",
                },
                {
                    "seat_key": "contrarian",
                    "r1_stance": "REJECT",
                    "r1_confidence": 74,
                    "r1_thesis": "Binary DB inside Git causes conflicts.",
                    "r1_premortem": "Accidental commit of ledger.db.",
                    "r2_stance": "APPROVE_WITH_GATES",
                    "r2_confidence": 84,
                    "r2_strongest_attack": "Unredacted secrets in FTS5.",
                    "r2_concession": "Shifted once stored in ~/.config/ outside Git.",
                    "r2_flip_condition": "Any secret leakage.",
                },
            ],
            fault_lines=[
                {
                    "topic": "Git Diffability vs Query Latency",
                    "side_a_seats": "Architect, Operator",
                    "side_a_position": "WAL SQLite under ~/.config/",
                    "side_b_seats": "Contrarian",
                    "side_b_position": "Plain Markdown files only",
                    "arbiter_ruling": "Dual-emit SQLite telemetry + Markdown Decision Artifact.",
                    "severity": "high",
                    "resolved": True,
                }
            ],
            kill_criteria=[
                {
                    "kind": "go_gate",
                    "owner_seat": "auditor",
                    "condition_text": "Zero SQLITE_BUSY under 10 concurrent workers.",
                    "mitigation_text": "WAL mode + busy_timeout=10000.",
                    "status": "armed",
                }
            ],
        )
        self.assertEqual(b1["session"]["phase"], "decided")
        self.assertEqual(b1["session"]["verdict_stance"], "APPROVE_WITH_GATES")
        self.assertFalse(b1["session"]["cortex_logged"])
        self.assertEqual(b1["telemetry"]["belief_shifts"], 2)
        self.assertEqual(b1["telemetry"]["fault_count"], 1)
        self.assertEqual(b1["telemetry"]["gate_count"], 1)

        # Toggle gate + mark Cortex logged
        gate_id = b1["kill_criteria"][0]["id"]
        b2 = council_db.update_decision(
            self.conn,
            session_id=sid,
            gate_id=gate_id,
            gate_status="passed",
            cortex_logged=True,
            cortex_memory_id=12345,
            outcome_notes="Passed 10-worker WAL test in 0.14s.",
        )
        self.assertTrue(b2["session"]["cortex_logged"])
        self.assertEqual(b2["session"]["cortex_memory_id"], 12345)
        self.assertEqual(b2["kill_criteria"][0]["status"], "passed")

        # FTS5 query + calibration stats
        found = council_db.query_sessions(self.conn, query="SQLite latency")
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["items"][0]["id"], sid)

        stats = council_db.get_calibration_stats(self.conn)
        self.assertEqual(stats["total_sessions"], 1)
        self.assertEqual(stats["decided_sessions"], 1)
        self.assertEqual(stats["cortex_logged"], 1)
        self.assertEqual(stats["uncommitted_cortex"], 0)
        self.assertEqual(stats["belief_shift_pct"], 100.0)

        # Delete cascade
        self.assertTrue(council_db.delete_session(self.conn, sid))
        self.assertEqual(council_db.query_sessions(self.conn, query="SQLite")["total"], 0)

    def test_secret_and_private_redaction(self) -> None:
        fake_gh = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2M3"
        b = council_db.upsert_session(
            self.conn,
            title="Check token hygiene",
            question=f"Using {fake_gh} and <private>secret salary 123</private>",
        )
        q = b["session"]["question"]
        self.assertNotIn(fake_gh, q)
        self.assertNotIn("secret salary", q)
        self.assertIn("[REDACTED_SECRET]", q)
        self.assertIn("[REDACTED_PRIVATE]", q)


class TestCouncilMCPServerStdio(unittest.TestCase):
    def test_stdio_jsonrpc_handshake_tools_and_resources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.db"
            art_path = Path(tmp) / "council_demo.md"
            art_path.write_text("# Sample Decision Artifact\nRuling verified.\n", encoding="utf-8")

            iso_env = {
                "PATH": os.environ.get("PATH", ""),
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                "TEMP": tmp,
                "TMP": tmp,
                "HOME": tmp,
                "USERPROFILE": tmp,
                "COUNCIL_DIR": tmp,
                "PYTHONUTF8": "1",
            }
            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / "council_mcp.py"), "--db", str(db_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=iso_env,
            )
            assert proc.stdin and proc.stdout

            def send(obj: Dict[str, Any]) -> None:
                proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
                proc.stdin.flush()

            def recv() -> Dict[str, Any]:
                line = proc.stdout.readline()
                if not line:
                    err = proc.stderr.read().decode("utf-8", "replace")
                    self.fail(f"EOF from server; stderr={err}")
                return json.loads(line.decode("utf-8"))

            try:
                send({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2026-01-26", "capabilities": {"roots": {"listChanged": True}}},
                })
                r_init = recv()
                self.assertEqual(r_init["result"]["serverInfo"]["name"], "council-ledger")

                send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                # Server requests roots/list
                r_roots_req = recv()
                self.assertEqual(r_roots_req["method"], "roots/list")
                send({
                    "jsonrpc": "2.0",
                    "id": r_roots_req["id"],
                    "result": {"roots": [{"uri": Path(tmp).as_uri()}]},
                })

                # tools/list
                send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                tools = recv()["result"]["tools"]
                by_name = {t["name"]: t for t in tools}
                self.assertIn("open_council_hub", by_name)
                hub_meta = by_name["open_council_hub"]["_meta"]
                self.assertEqual(hub_meta["ui"]["resourceUri"], council_mcp.APP_URI)
                ep_types = {ep["type"] for ep in hub_meta["com.google.antigravity/ui"]["entrypoints"]}
                self.assertEqual(ep_types, {"aux_pane", "global"})
                self.assertEqual(by_name["council_ui_bootstrap"]["_meta"]["ui"]["visibility"], ["app"])

                # resources/list & resources/read
                send({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
                res_list = recv()["result"]["resources"]
                self.assertEqual(res_list[0]["mimeType"], "text/html;profile=mcp-app")
                send({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": council_mcp.APP_URI}})
                res_read = recv()["result"]["contents"][0]
                self.assertIn("Executive Council", res_read["text"])

                # Convene + record verdict + open hub + read artifact
                send({
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "council_session_upsert", "arguments": {"title": "Test Decision", "tier": "deep"}},
                })
                sid = recv()["result"]["structuredContent"]["session_id"]

                send({
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "council_record_verdict",
                        "arguments": {
                            "session_id": sid,
                            "verdict_headline": "Proceed with pilot.",
                            "verdict_stance": "APPROVE_WITH_GATES",
                            "confidence": 87,
                            "consensus_ratio": "5/5",
                            "artifact_path": str(art_path),
                        },
                    },
                })
                r_verdict = recv()["result"]["structuredContent"]
                self.assertEqual(r_verdict["confidence"], 87)

                send({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "open_council_hub", "arguments": {}}})
                r_hub = recv()["result"]
                self.assertEqual(r_hub["structuredContent"]["active_bundle"]["session"]["id"], sid)

                send({
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "council_ui_read_artifact", "arguments": {"session_id": sid}},
                })
                r_art = recv()["result"]["structuredContent"]
                self.assertTrue(r_art["exists"])
                self.assertIn("Ruling verified", r_art["content"])
            finally:
                proc.stdin.close()
                proc.wait(timeout=5)
                proc.stdout.close()
                proc.stderr.close()


class TestCouncilWorkflowEngine(unittest.TestCase):
    def test_deep_council_stateful_r1_tiebreaker_r2_arbiter_inherit_model(self) -> None:
        observed_models: List[Any] = []
        observed_phases: List[str] = []
        r2_prompts: List[str] = []

        class MockAgent:
            def __init__(self, prompt: str, *, schema=None, role=None, type_name="self", model=None) -> None:
                self.standing = prompt
                self.schema = schema
                self.role = role
                self.type_name = type_name
                self.model = model
                self.turn_count = 0
                observed_models.append((role, model))

            def __await__(self):
                return self._run_single().__await__()

            async def _run_single(self):
                if self.role == "Empirical Tie-Breaker":
                    return {
                        "resolved_facts": [
                            {
                                "title": "Stdlib SQLite FTS5",
                                "claim": "FTS5 is compiled in on all 3 platforms.",
                                "verification": "verified",
                                "citation": "python3 stdlib",
                            }
                        ],
                        "summary_markdown": "- FTS5 confirmed on Win/Mac/Linux.",
                    }
                if self.role == "Lead Arbiter":
                    return {
                        "title": "Adopt Dedicated Council Plugin",
                        "verdict_headline": "Approve dedicated plugin with WAL SQLite HUD.",
                        "verdict_stance": "APPROVE_WITH_GATES",
                        "confidence": 91,
                        "consensus_ratio": "6/6",
                        "door_type": "type2_reversible",
                        "runner_up_steelman": "Keeping in cortex-memory avoids extra manifest.",
                        "fault_lines": [
                            {
                                "topic": "Standalone Plugin vs Bundled Skill",
                                "side_a_seats": "Architect, Advocate",
                                "side_a_position": "Dedicated plugin with MCP App HUD",
                                "side_b_seats": "Operator",
                                "side_b_position": "Keep inside cortex-memory",
                                "arbiter_ruling": "Dedicated plugin wins for independent lifecycle & HUD.",
                                "severity": "high",
                                "resolved": True,
                            }
                        ],
                        "kill_criteria": [
                            {
                                "kind": "go_gate",
                                "owner_seat": "auditor",
                                "condition_text": "agy plugin validate --strict passes with 0 errors.",
                                "mitigation_text": "Run in local verification & CI.",
                                "status": "armed",
                            }
                        ],
                        "execution_plan_md": "1. Build MCP + HUD\n2. Run strict validate",
                        "review_date": "2027-01-10",
                        "suggested_tags": "council,mcp-app,decision-ledger",
                        "decision_artifact_md": "# Executive Council Decision Record\nApproved.",
                    }
                raise AssertionError(f"Unexpected single-shot agent role: {self.role}")

            def __call__(self, prompt: str, schema=None):
                async def _turn():
                    self.turn_count += 1
                    if self.turn_count == 1:
                        return {
                            "stance": "APPROVE" if self.role != "Red-Team Contrarian" else "REJECT",
                            "confidence": 75,
                            "door_type": "type2_reversible",
                            "thesis": f"R1 thesis from {self.role}",
                            "key_assumptions": ["Stdlib FTS5 available"],
                            "evidence_cited": ["Phase 0 pack"],
                            "premortem_failure_mode": "Hidden drift",
                            "empirical_claims_to_verify": ["Does Python stdlib ship FTS5?"],
                            "brief_markdown": f"## {self.role}\nBlind round 1 analysis.",
                        }
                    r2_prompts.append(prompt)
                    return {
                        "updated_stance": "APPROVE_WITH_GATES",
                        "updated_confidence": 88,
                        "strongest_attack_against_peer": "Peer A ignored rollback cost.",
                        "concession_or_update": "Shifted after Tie-Breaker confirmed FTS5.",
                        "flip_condition": "If strict plugin validate fails.",
                        "rebuttal_markdown": "Updated after anonymized cross-exam.",
                    }

                return _turn()

        async def mock_parallel(items, fn):
            return await asyncio.gather(*(fn(x) for x in items))

        res = asyncio.run(
            council_lib.execute_council(
                {
                    "question": "Promote council to a dedicated plugin?",
                    "context": "Existing 21-line skill in cortex-memory.",
                    "tier": "deep",
                    "seats": ["architect", "operator", "contrarian", "auditor", "advocate", "security"],
                },
                agent=MockAgent,
                parallel=mock_parallel,
                phase=lambda p: observed_phases.append(p),
                log=lambda *a: None,
            )
        )

        self.assertEqual(len(res["seats"]), 6)
        self.assertEqual(res["model_policy"], "inherit")
        # Every single agent (6 counselors + tie-breaker + arbiter) MUST use model="inherit"
        self.assertEqual(len(observed_models), 8)
        for role, model in observed_models:
            self.assertEqual(model, "inherit", f"Role {role} did not enforce model='inherit'")
        # Anonymized peer labels in R2 prompts (must NOT leak real peer seat titles as headings)
        self.assertEqual(len(r2_prompts), 6)
        for p in r2_prompts:
            self.assertIn("### Peer A", p)
            self.assertNotIn("### Red-Team Contrarian", p)
        self.assertEqual(
            observed_phases,
            [
                "Round 1: Blind Independent Briefs",
                "Mid-Debate Empirical Tie-Breaker",
                "Round 2: Anonymized Cross-Examination",
                "Lead Arbiter: Arbitration & Decision Record",
            ],
        )
        self.assertEqual(res["verdict"]["verdict_stance"], "APPROVE_WITH_GATES")
        self.assertEqual(len(res["tie_breaker_evidence"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
