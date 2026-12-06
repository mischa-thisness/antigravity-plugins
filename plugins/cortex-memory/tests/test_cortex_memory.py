#!/usr/bin/env python3
"""
Comprehensive cross-platform unit, hook-contract, MCP JSON-RPC, redaction, concurrency,
and opt-in statusline test suite for cortex-memory (pure Python 3.9+ stdlib).

Runs strictly in isolated temp HOME / USERPROFILE / CORTEX_DIR — never mutates live ~/.gemini/cortex.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import capture_worker
import cortex_artifacts
import cortex_dream
import cortex_engine
import cortex_mcp
import cortex_runtime
import cortex_sync
import active_recall_hook
import safety_guard
import statusline

# Hard-isolate the entire unit-test process from production Peer Mesh sync
os.environ["CORTEX_NO_SYNC"] = "1"


def _isolated_env(home_dir: Path, cortex_dir: Path, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    env["CORTEX_DIR"] = str(cortex_dir)
    env["CORTEX_NO_SYNC"] = "1"
    env["ANTIGRAVITY_MESH_DIR"] = str(home_dir / ".config" / "antigravity-mesh-disabled")
    env["PYTHONUTF8"] = "1"
    env.pop("CORTEX_RECALL_MODE", None)
    env.pop("CORTEX_STOP_CAPTURE", None)
    env.pop("CORTEX_EMIT_NOTICES", None)
    env.pop("CORTEX_DEBUG", None)
    if extra:
        env.update(extra)
    return env


def _run_hook(script_name: str, payload: Any, env: Dict[str, str], raw_stdin: Optional[str] = None) -> Dict[str, Any]:
    stdin_text = raw_stdin if raw_stdin is not None else json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / script_name)],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(PLUGIN_ROOT),
        timeout=15,
    )
    if proc.returncode != 0:
        raise AssertionError(f"{script_name} failed rc={proc.returncode} stderr={proc.stderr!r}")
    out = proc.stdout.strip()
    assert out, f"{script_name} emitted empty stdout (stderr={proc.stderr!r})"
    parsed = json.loads(out)
    assert isinstance(parsed, dict), f"Expected JSON object from {script_name}, got {type(parsed)}"
    return parsed


def _make_git_repo(parent: Path, name: str = "demo-repo", remote: str = "https://github.com/example/demo-repo.git") -> Path:
    repo = parent / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "remote", "add", "origin", remote], cwd=str(repo), check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)
    return repo


def _write_transcript(path: Path, steps: List[Dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(s, ensure_ascii=False) for s in steps]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class TestManifestAndStaticInvariants(unittest.TestCase):
    def test_plugin_manifest_strict_invariants(self) -> None:
        pj = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertRegex(pj["name"], r"^[a-z0-9][a-z0-9-]*$")
        self.assertLessEqual(len(pj.get("suggestedPrompts") or []), 3)
        self.assertTrue((PLUGIN_ROOT / pj["logo"]).is_file())
        self.assertFalse(re.match(r"^(?:Antigravity|Gemini|Claude|Cursor)\b", pj["displayName"]))

    def test_hooks_exist_and_no_shell_metacharacters(self) -> None:
        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        commands: List[str] = []
        for gbody in hooks.values():
            if not isinstance(gbody, dict):
                continue
            for ev, entries in gbody.items():
                if not isinstance(entries, list):
                    continue
                for ent in entries:
                    if isinstance(ent.get("command"), str):
                        commands.append(ent["command"])
                    for sub in ent.get("hooks") or []:
                        if isinstance(sub, dict) and isinstance(sub.get("command"), str):
                            commands.append(sub["command"])
        self.assertGreaterEqual(len(commands), 4)
        for cmd in commands:
            self.assertIsNone(re.search(r"[|&;$`]", cmd), f"Shell metacharacter in hook command: {cmd}")
            m = re.search(r"\./scripts/([a-zA-Z0-9_.-]+\.py)", cmd)
            self.assertIsNotNone(m, f"Expected ./scripts/*.py in hook command: {cmd}")
            self.assertTrue((SCRIPTS_DIR / m.group(1)).is_file(), f"Missing hook script: {m.group(1)}")

    def test_mcp_config_has_no_undeclared_home_var(self) -> None:
        raw = (PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8")
        self.assertNotIn("${HOME}", raw)
        cfg = json.loads(raw)
        vault = cfg["mcpServers"]["vault"]
        self.assertTrue(any("${PLUGIN_ROOT}" in str(a) for a in vault.get("args") or []))

    def test_skills_and_gatherer_agent_hygiene(self) -> None:
        for skill_md in (PLUGIN_ROOT / "skills").glob("*/SKILL.md"):
            txt = skill_md.read_text(encoding="utf-8")
            self.assertNotIn("agency-engine_routines", txt, f"Stale agency-engine ref in {skill_md}")
            m = re.search(r"(?m)^name:\s*(\S+)", txt)
            self.assertIsNotNone(m)
            self.assertEqual(m.group(1).strip(), skill_md.parent.name)

        gatherer = (PLUGIN_ROOT / "agents" / "cortex-gatherer.md").read_text(encoding="utf-8")
        self.assertIn("model: flash", gatherer)
        self.assertIn('commandExecutionPolicy: "off"', gatherer)
        self.assertIn("inheritMcp: true", gatherer)
        self.assertNotIn("cortex_recall\n", gatherer.split("---", 2)[1])


class TestRedactionAndWritePaths(unittest.TestCase):
    def test_redaction_patterns_and_placeholders(self) -> None:
        pem_open = "-----BEGIN " + "PRIVATE KEY-----"
        pem_close = "-----END " + "PRIVATE KEY-----"
        tok_ops = "ops_" + "eyJ" + "012345678901234567890"
        tok_ts = "tskey-" + "auth-abcdef1234567890"
        tok_sk = "sk-" + "proj-" + "012345678901234567890123"
        raw = (
            f"PEM: {pem_open}\nABCDEF123456\n{pem_close}\n"
            "URL: https://alice:superSecret99@db.example.com/app\n"
            "KV: MY_API_KEY=live_secret_token_987654\n"
            "PLACEHOLDER: API_KEY=<your-api-key> TOKEN=${ENV_TOKEN} PASSWORD=changeme\n"
            "PRIV: keep <private>secret ssn 123-45-6789</private> ok <private>unclosed tail secret\n"
            f"TOKENS: {tok_ops} {tok_ts} {tok_sk}"
        )
        red = cortex_engine.redact_secrets(raw)
        self.assertNotIn("ABCDEF123456", red)
        self.assertNotIn("superSecret99", red)
        self.assertNotIn("live_secret_token_987654", red)
        self.assertNotIn("123-45-6789", red)
        self.assertNotIn("unclosed tail secret", red)
        self.assertNotIn(tok_ops, red)
        self.assertNotIn(tok_ts, red)
        self.assertNotIn(tok_sk, red)
        # Placeholders preserved
        self.assertIn("API_KEY=<your-api-key>", red)
        self.assertIn("TOKEN=${ENV_TOKEN}", red)
        self.assertIn("PASSWORD=changeme", red)
        self.assertIn("[REDACTED_PRIVATE_KEY]", red)
        self.assertIn("[REDACTED_URL_CREDENTIALS]", red)
        self.assertIn("[REDACTED_CREDENTIAL]", red)
        # No false positive on hyphenated words containing `sk-`
        safe_cmd = "Run desk" + "-displays-off-all-monitors.sh"
        self.assertEqual(cortex_engine.redact_secrets(safe_cmd), safe_cmd)
        # Strict idempotency: second redaction pass must be a no-op
        self.assertEqual(cortex_engine.redact_secrets(red), red)

    def test_all_mcp_writes_and_exports_redact_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(os.path.realpath(td))
            cdir = root / "cortex"
            vault = root / "vault"
            brain = root / "brain"
            mirror = root / "mirror"
            conn = cortex_engine.init_cortex_db(cdir)
            try:
                sec = "sk-" + "proj-" + "TestSecretTokenValue1234567890"
                # 1. memory_store
                res = cortex_mcp.handle_tool(
                    "memory_store",
                    {
                        "title": f"Deploy key {sec}",
                        "content": f"Use https://bob:MyPass1234@host/x and <private>hidden</private> {sec}",
                        "category": "decision",
                    },
                    cdir,
                    conn,
                )
                mid = json.loads(res["content"][0]["text"])["stored_id"]
                row = conn.execute("SELECT title, content FROM memories WHERE id = ?", (mid,)).fetchone()
                self.assertNotIn(sec, row["title"])
                self.assertNotIn(sec, row["content"])
                self.assertNotIn("MyPass1234", row["content"])
                self.assertNotIn("hidden", row["content"])

                # 2. cortex_ui_memory_mutate (update + supersede)
                cortex_mcp.handle_tool(
                    "cortex_ui_memory_mutate",
                    {"action": "update", "memory_id": mid, "content": f"Updated DB_PASSWORD=realPassword99 {sec}"},
                    cdir,
                    conn,
                )
                row2 = conn.execute("SELECT content FROM memories WHERE id = ?", (mid,)).fetchone()
                self.assertNotIn("realPassword99", row2["content"])
                self.assertNotIn(sec, row2["content"])

                # 3. kg_upsert_relation
                cortex_mcp.handle_tool(
                    "kg_upsert_relation",
                    {"subject": "ServiceA", "predicate": "uses", "object": "ServiceB", "notes": f"token={sec}"},
                    cdir,
                    conn,
                )
                rel = conn.execute("SELECT notes FROM relations WHERE subject = 'ServiceA'").fetchone()
                self.assertNotIn(sec, rel["notes"])

                # 4. profile_doc write + append
                cortex_mcp.handle_tool("profile_doc", {"doc_name": "USER.md", "action": "write", "content": f"# User\n{sec}\n"}, cdir, conn)
                cortex_mcp.handle_tool("profile_doc", {"doc_name": "USER.md", "action": "append", "content": "AUTH_TOKEN=superSecretToken88\n"}, cdir, conn)
                user_txt = (cdir / "USER.md").read_text(encoding="utf-8")
                self.assertNotIn(sec, user_txt)
                self.assertNotIn("superSecretToken88", user_txt)

                # 5. export_obsidian_vault (inject raw secret into SQLite directly to verify export-time redaction)
                conn.execute(
                    "INSERT INTO memories(uuid, category, memory_tier, title, content) VALUES('u-raw', 'fact', 'project', 'RawCheck', ?)",
                    (f"leaked {sec}",),
                )
                conn.commit()
                cortex_dream.export_obsidian_vault(cdir, conn, vault_dir=vault, git_commit=False)
                exported_md = list((vault / "Memories").rglob("*rawcheck*.md"))
                self.assertEqual(len(exported_md), 1)
                self.assertNotIn(sec, exported_md[0].read_text(encoding="utf-8"))

                # 6. cortex_artifacts.scan_local_brain mirror copy redaction
                art_dir = brain / "conv-art-1"
                art_dir.mkdir(parents=True, exist_ok=True)
                (art_dir / "audit.md").write_text(f"# Audit Report\n\nLeaked key: {sec}\n", encoding="utf-8")
                cortex_artifacts.scan_local_brain(cortex_dir=cdir, brain_dir=brain, mirror_dir=mirror, host="testhost")
                mirrored_files = list(mirror.rglob("*.md"))
                self.assertTrue(mirrored_files)
                for mf in mirrored_files:
                    self.assertNotIn(sec, mf.read_text(encoding="utf-8"))

                # 7. status CLI diagnostic detects the intentionally raw DB row
                st = cortex_engine.get_cortex_status(cdir, conn)
                self.assertEqual(st["db_integrity"], "ok")
                self.assertEqual(st["unredacted_active_memories"], 1)
            finally:
                conn.close()


class TestWorkspaceScopingAndConfig(unittest.TestCase):
    def test_git_root_worktree_and_remote_equivalence(self) -> None:
        self.assertEqual(
            cortex_runtime.normalize_git_remote("git@github.com:Example/My-Repo.git"),
            cortex_runtime.normalize_git_remote("https://github.com/example/my-repo"),
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(os.path.realpath(td))
            repo = _make_git_repo(root, "alpha-service", "git@github.com:org/alpha-service.git")
            sub = repo / "src" / "deep"
            sub.mkdir(parents=True)
            wt = root / "alpha-wt"
            subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/wt", str(wt)], cwd=str(repo), check=True)

            info_root = cortex_runtime.resolve_workspace({"workspacePaths": [repo.as_uri()]})
            info_sub = cortex_runtime.resolve_workspace({"workspacePaths": [str(sub)]})
            info_wt = cortex_runtime.resolve_workspace({"workspacePaths": [str(wt)]})
            info_wt_iso = cortex_runtime.resolve_workspace({"workspacePaths": [str(wt)]}, isolate_worktrees=True)

            self.assertEqual(info_root.name, "alpha-service")
            self.assertEqual(info_root.repo_id, info_sub.repo_id)
            self.assertEqual(info_root.repo_id, info_wt.repo_id)
            self.assertNotEqual(info_root.repo_id, info_wt_iso.repo_id)

    def test_layered_settings_merge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(os.path.realpath(td))
            cdir = root / "cortex"
            repo = root / "my-proj"
            (repo / ".agents").mkdir(parents=True)
            cdir.mkdir(parents=True)
            (cdir / "settings.json").write_text(
                json.dumps({"tier0_cap": 6, "signal_keywords": ["custom_global"], "emit_notices": False}),
                encoding="utf-8",
            )
            (repo / ".agents" / "cortex.json").write_text(
                json.dumps({"tier0_cap": 4, "signal_keywords": ["custom_proj"], "workspace_entity_hints": {"my-proj": ["Alpha"]}}),
                encoding="utf-8",
            )
            cfg = cortex_runtime.load_settings(cdir, repo)
            self.assertEqual(cfg["tier0_cap"], 4)
            self.assertFalse(cfg["emit_notices"])
            self.assertIn("custom_global", cfg["signal_keywords"])
            self.assertIn("custom_proj", cfg["signal_keywords"])
            self.assertEqual(cfg["workspace_entity_hints"]["my-proj"], ["Alpha"])


class TestHooksLifecycleAndContracts(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._td.name))
        self.home = self.root / "home"
        self.cdir = self.home / ".gemini" / "cortex"
        self.home.mkdir(parents=True)
        self.cdir.mkdir(parents=True)
        self.repo = _make_git_repo(self.root, "nebula-engine", "https://github.com/org/nebula-engine.git")
        self.env = _isolated_env(self.home, self.cdir, {"CORTEX_CAPTURE_SYNC": "1"})

        (self.cdir / "SOUL.md").write_text("# SOUL\nBe direct.\n", encoding="utf-8")
        (self.cdir / "USER.md").write_text("# USER\nFirst-name-only.\n", encoding="utf-8")
        conn = cortex_engine.init_cortex_db(self.cdir)
        try:
            cortex_mcp.handle_tool(
                "memory_store",
                {
                    "title": "Nebula deployment pipeline uses bluegreen scripts",
                    "content": "Nebula engine deploys to staging via scripts/bluegreen_deploy.sh after unit verification.",
                    "category": "architecture",
                    "memory_tier": "project",
                    "tags": "nebula-engine,deploy,bluegreen",
                    "importance": 5,
                    "workspace_hint": "nebula-engine",
                },
                self.cdir,
                conn,
            )
            cortex_mcp.handle_tool(
                "memory_store",
                {
                    "title": "Global Tier-0 Mandate",
                    "content": "Always verify commands live before claiming completion.",
                    "category": "preference",
                    "memory_tier": "core",
                    "importance": 5,
                    "pinned": True,
                },
                self.cdir,
                conn,
            )
        finally:
            conn.close()

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_session_start_subagent_silence_and_continuity(self) -> None:
        # 1. Subagent via parentConversationId -> silent
        sub1 = _run_hook(
            "session_boot.py",
            {"conversationId": "c-sub1", "parentConversationId": "c-parent", "workspacePaths": [str(self.repo)]},
            self.env,
        )
        self.assertEqual(sub1, {})

        # 2. Unlabeled subagent (empty lastUserInput + SYSTEM transcript) -> silent
        sub_tx = _write_transcript(
            self.root / "sub.jsonl",
            [{"step_index": 0, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "[Message] subagent brief"}],
        )
        sub2 = _run_hook(
            "session_boot.py",
            {
                "conversationId": "c-sub2",
                "workspacePaths": [str(self.repo)],
                "lastUserInput": "",
                "transcriptPath": str(sub_tx),
            },
            self.env,
        )
        self.assertEqual(sub2, {})

        # 3. Seed prior session >8h ago + prior worker error notice -> surfaced in SessionStart
        ws_info = cortex_runtime.resolve_workspace({"workspacePaths": [str(self.repo)]})
        cortex_runtime.write_last_session(
            self.cdir,
            ws_info.repo_id,
            {
                "conversation_id": "prev-conv",
                "workspace": "nebula-engine",
                "repo_id": ws_info.repo_id,
                "ended_at": time.time() - 9 * 3600,
                "last_goal": "Refactor bluegreen deploy script",
                "artifacts_touched": ["deploy_plan.md"],
            },
        )
        cortex_runtime.write_worker_notice(self.cdir, "prior sync timeout", source="capture")

        boot = _run_hook(
            "session_boot.py",
            {
                "conversationId": "main-conv-1",
                "workspacePaths": [self.repo.as_uri()],
                "lastUserInput": "Check nebula deploy status",
            },
            self.env,
        )
        steps = boot.get("injectSteps") or []
        self.assertEqual(len(steps), 2)
        ctx = steps[0]["systemMessage"]["systemMessage"]
        notice = steps[1]["systemMessage"]
        self.assertIn("<cortex_memory_snapshot>", ctx)
        self.assertIn("Last Session", ctx)
        self.assertIn("Refactor bluegreen deploy script", ctx)
        self.assertEqual(notice["systemMessage"], "")  # Zero model tokens!
        self.assertIn("welcome back", notice["renderInfo"]["markdown"])
        self.assertIn("prior sync timeout", notice["renderInfo"]["markdown"])
        # Worker notice consumed once
        self.assertIsNone(cortex_runtime.read_worker_notice(self.cdir))

    def test_pre_invocation_guards_recall_and_transcript_fallback(self) -> None:
        # 1. invocationNum > 0 skipped
        mid = _run_hook(
            "active_recall_hook.py",
            {
                "conversationId": "rec-1",
                "invocationNum": 1,
                "workspacePaths": [str(self.repo)],
                "lastUserInput": "How does bluegreen_deploy work in nebula-engine?",
            },
            self.env,
        )
        self.assertEqual(mid, {})

        # 2. Generic meta-prompt stays silent (zero false positive)
        gen = _run_hook(
            "active_recall_hook.py",
            {
                "conversationId": "rec-gen",
                "invocationNum": 0,
                "workspacePaths": [str(self.repo)],
                "lastUserInput": "Do a quick audit and cleanup of our config",
            },
            self.env,
        )
        self.assertEqual(gen, {})

        # 3. Real prompt with transcript fallback (lastUserInput omitted) recalls once, then dedupes
        tx = _write_transcript(
            self.root / "rec.jsonl",
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "content": "<USER_REQUEST>Explain nebula bluegreen deployment pipeline</USER_REQUEST>",
                }
            ],
        )
        first = _run_hook(
            "active_recall_hook.py",
            {
                "conversationId": "rec-2",
                "invocationNum": 0,
                "initialNumSteps": 1,
                "workspacePaths": [str(self.repo)],
                "transcriptPath": str(tx),
            },
            self.env,
        )
        steps = first.get("injectSteps") or []
        self.assertEqual(len(steps), 2)
        self.assertIn("<cortex_active_recall>", steps[0]["systemMessage"]["systemMessage"])
        self.assertIn("bluegreen_deploy.sh", steps[0]["systemMessage"]["systemMessage"])
        self.assertEqual(steps[1]["systemMessage"]["systemMessage"], "")

        second = _run_hook(
            "active_recall_hook.py",
            {
                "conversationId": "rec-2",
                "invocationNum": 0,
                "initialNumSteps": 1,
                "workspacePaths": [str(self.repo)],
                "transcriptPath": str(tx),
            },
            self.env,
        )
        self.assertEqual(second, {})

    def test_pre_tool_use_safety_and_cortex_auto_approve(self) -> None:
        # 1. Catastrophic command denied
        r_deny = _run_hook(
            "safety_guard.py",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}}},
            self.env,
        )
        self.assertEqual(r_deny["decision"], "deny")

        # 2. Malformed stdin fails closed (force_ask)
        r_bad = _run_hook("safety_guard.py", None, self.env, raw_stdin="{not-valid-json")
        self.assertEqual(r_bad["decision"], "force_ask")

        # 3. Eager Cortex read-only -> auto_approve
        r_eager = _run_hook(
            "safety_guard.py",
            {"toolCall": {"name": "mcp_cortex-memory_vault_cortex_recall", "args": {"query": "deploy"}}},
            self.env,
        )
        self.assertEqual(r_eager["decision"], "auto_approve")

        # 4. Lazy Cortex read-only -> auto_approve
        r_lazy = _run_hook(
            "safety_guard.py",
            {
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {"ServerName": "cortex-memory_vault", "ToolName": "artifact_search", "Arguments": '{"query":"audit"}'},
                }
            },
            self.env,
        )
        self.assertEqual(r_lazy["decision"], "auto_approve")

        # 5. Mutating Cortex tool -> allow (defer to policy)
        r_write = _run_hook(
            "safety_guard.py",
            {
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {"ServerName": "cortex-memory_vault", "ToolName": "memory_store", "Arguments": {"title": "x", "content": "y"}},
                }
            },
            self.env,
        )
        self.assertEqual(r_write["decision"], "allow")

        # 6. cortex_ui_entity_dossier get -> auto_approve; update_entity -> allow
        r_get = _run_hook(
            "safety_guard.py",
            {
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {"ServerName": "cortex-memory_vault", "ToolName": "cortex_ui_entity_dossier", "Arguments": {"entity": "X"}},
                }
            },
            self.env,
        )
        self.assertEqual(r_get["decision"], "auto_approve")
        r_upd = _run_hook(
            "safety_guard.py",
            {
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ServerName": "cortex-memory_vault",
                        "ToolName": "cortex_ui_entity_dossier",
                        "Arguments": {"entity": "X", "action": "update_entity"},
                    },
                }
            },
            self.env,
        )
        self.assertEqual(r_upd["decision"], "allow")

    def test_stop_capture_incremental_compaction_and_redaction(self) -> None:
        conv_dir = self.root / "brain" / "conv-cap-1"
        tx = conv_dir / ".system_generated" / "logs" / "transcript_full.jsonl"
        (conv_dir / "summary.md").parent.mkdir(parents=True, exist_ok=True)
        (conv_dir / "summary.md").write_text("# Summary\n", encoding="utf-8")

        leak_tok = "sk-" + "proj-" + "LeakToken9876543210987654"
        steps_t1 = [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "source": "SYSTEM",
                "created_at": "2026-12-05T10:00:00Z",
                "content": "<cortex_memory_snapshot>should not be captured</cortex_memory_snapshot>",
            },
            {
                "step_index": 1,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2026-12-05T10:00:01Z",
                "content": f"<USER_REQUEST>We decided the architecture for nebula deploy uses bluegreen scripts with secret {leak_tok} <private>hide me</private></USER_REQUEST>",
            },
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-05T10:00:05Z",
                "content": "Recorded the nebula bluegreen architecture decision and verified scripts/bluegreen_deploy.sh cleanly.",
            },
            # Trailing unanswered user prompt should be held back!
            {
                "step_index": 3,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2026-12-05T10:01:00Z",
                "content": "<USER_REQUEST>Unanswered follow up question waiting for assistant reply</USER_REQUEST>",
            },
        ]
        _write_transcript(tx, steps_t1)

        out = _run_hook(
            "capture_hook.py",
            {
                "conversationId": "conv-cap-1",
                "transcriptPath": str(tx),
                "workspacePaths": [str(self.repo)],
                "terminationReason": "completed",
            },
            self.env,
        )
        self.assertEqual(out, {"decision": ""})

        conn = cortex_engine.init_cortex_db(self.cdir, readonly=True)
        try:
            row = conn.execute("SELECT * FROM transcripts_index WHERE conversation_id = 'conv-cap-1'").fetchone()
            self.assertIsNotNone(row)
            self.assertIn("bluegreen scripts", row["user_text"])
            self.assertNotIn("should not be captured", row["user_text"])
            self.assertNotIn("LeakToken9876543210987654", row["user_text"])
            self.assertNotIn("hide me", row["user_text"])
            self.assertNotIn("Unanswered follow up", row["user_text"])
        finally:
            conn.close()

        # Compaction fallback: step_index resets to 0/1 with newer created_at
        steps_compacted = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2026-12-05T10:05:00Z",
                "content": "<USER_REQUEST>Post-compaction question about rollback verification invariant</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-05T10:05:05Z",
                "content": "Rollback verification runs scripts/rollback_check.sh and validates health endpoints.",
            },
        ]
        _write_transcript(tx, steps_compacted)
        _run_hook(
            "capture_hook.py",
            {
                "conversationId": "conv-cap-1",
                "transcriptPath": str(tx),
                "workspacePaths": [str(self.repo)],
            },
            self.env,
        )
        conn = cortex_engine.init_cortex_db(self.cdir, readonly=True)
        try:
            row = conn.execute("SELECT * FROM transcripts_index WHERE conversation_id = 'conv-cap-1'").fetchone()
            self.assertIn("Post-compaction question", row["user_text"])
            self.assertIn("rollback_check.sh", row["assistant_text"])
        finally:
            conn.close()


class TestConcurrencyAndStatusline(unittest.TestCase):
    def test_file_lock_contention_and_stale_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_p = Path(td) / "conv.lock"
            # Dead-PID stale lock should be reclaimed immediately
            lock_p.write_text("99999999:1000.0:deadbeef", encoding="utf-8")
            with cortex_runtime.file_lock(lock_p, wait_sec=2.0, stale_sec=60.0) as ok:
                self.assertTrue(ok)
                self.assertTrue(lock_p.is_file())
            self.assertFalse(lock_p.exists())

            # Concurrent thread contention serializes cleanly
            order: List[str] = []

            def worker(tag: str) -> None:
                with cortex_runtime.file_lock(lock_p, wait_sec=3.0) as acquired:
                    if acquired:
                        order.append(f"{tag}-start")
                        time.sleep(0.08)
                        order.append(f"{tag}-end")

            t1 = threading.Thread(target=worker, args=("a",))
            t2 = threading.Thread(target=worker, args=("b",))
            t1.start()
            t2.start()
            t1.join()
            t2.join()
            self.assertEqual(len(order), 4)
            # Must never interleave start/start
            self.assertEqual(order[0][0], order[1][0])
            self.assertEqual(order[2][0], order[3][0])

    def test_opt_in_statusline_lifecycle_and_custom_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(os.path.realpath(td))
            home = root / "home"
            cdir = home / ".gemini" / "cortex"
            cli_dir = home / ".gemini" / "antigravity-cli"
            cli_dir.mkdir(parents=True)
            cdir.mkdir(parents=True)

            orig_home = Path.home
            old_env_home = os.environ.get("HOME")
            old_env_up = os.environ.get("USERPROFILE")
            try:
                os.environ["HOME"] = str(home)
                os.environ["USERPROFILE"] = str(home)
                # 1. Default state is strictly off
                self.assertEqual(statusline.statusline_state(cdir), "off")

                # 2. Foreign custom statusLine is never clobbered
                (cli_dir / "settings.json").write_text(
                    json.dumps({"statusLine": {"type": "command", "command": "echo custom-bar"}}),
                    encoding="utf-8",
                )
                self.assertEqual(statusline.statusline_state(cdir), "custom")
                res_custom = statusline.install_statusline(cdir)
                self.assertFalse(res_custom["ok"])
                self.assertEqual(res_custom["custom"], "echo custom-bar")

                # 3. Clean install -> on -> renders settled counts -> uninstall -> off
                (cli_dir / "settings.json").write_text("{}\n", encoding="utf-8")
                res_ins = statusline.install_statusline(cdir)
                self.assertTrue(res_ins["ok"])
                self.assertEqual(statusline.statusline_state(cdir), "on")
                cfg = json.loads((cli_dir / "settings.json").read_text(encoding="utf-8"))
                self.assertTrue(cfg["statusLine"]["stack_with_default"])
                self.assertTrue(statusline.launcher_file(cdir).is_file())

                cortex_runtime.save_conv_state(
                    cdir,
                    "conv-sl",
                    {"vault_memories": 42, "boot_loaded": 6, "recalled_memories": 2, "saved_turns": 3, "status": "ready"},
                )
                rendered = statusline.render_statusline("conv-sl", cortex_dir=cdir, no_color=True)
                self.assertIn("42 mem", rendered)
                self.assertIn("6 boot", rendered)
                self.assertIn("2 recalled", rendered)
                self.assertIn("3 indexed", rendered)

                res_un = statusline.uninstall_statusline(cdir)
                self.assertTrue(res_un["removed"])
                self.assertEqual(statusline.statusline_state(cdir), "off")
            finally:
                if old_env_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_env_home
                if old_env_up is None:
                    os.environ.pop("USERPROFILE", None)
                else:
                    os.environ["USERPROFILE"] = old_env_up


class TestMcpStdioRootsAndAlwaysLoad(unittest.TestCase):
    def test_mcp_roots_auto_scoping_and_always_load_meta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(os.path.realpath(td))
            home = root / "home"
            cdir = home / ".gemini" / "cortex"
            repo = _make_git_repo(root, "pulsar-core", "https://github.com/org/pulsar-core.git")
            env = _isolated_env(home, cdir)

            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / "cortex_mcp.py")],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert proc.stdin is not None and proc.stdout is not None

            def send(obj: Dict[str, Any]) -> None:
                proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
                proc.stdin.flush()

            def recv() -> Dict[str, Any]:
                line = proc.stdout.readline()
                assert line, f"MCP EOF; stderr={proc.stderr.read().decode('utf-8', errors='replace') if proc.stderr else ''}"
                return json.loads(line.decode("utf-8"))

            try:
                # 1. initialize with roots capability
                send({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {"roots": {"listChanged": True}}},
                })
                init_resp = recv()
                self.assertEqual(init_resp["id"], 1)
                self.assertEqual(init_resp["result"]["serverInfo"]["version"], "2.2.0")

                # 2. notifications/initialized -> server immediately requests roots/list
                send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                roots_req = recv()
                self.assertEqual(roots_req["method"], "roots/list")
                send({
                    "jsonrpc": "2.0",
                    "id": roots_req["id"],
                    "result": {"roots": [{"uri": repo.as_uri(), "name": "pulsar-core"}]},
                })

                # 3. tools/list checks _meta["antigravity/alwaysLoad"]
                send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                tl = recv()["result"]["tools"]
                by_name = {t["name"]: t for t in tl}
                self.assertTrue(by_name["cortex_recall"]["_meta"].get("antigravity/alwaysLoad"))
                self.assertTrue(by_name["memory_search"]["_meta"].get("antigravity/alwaysLoad"))
                self.assertFalse(by_name["memory_store"]["_meta"].get("antigravity/alwaysLoad", False))

                # 4. memory_store omits workspace_hint -> auto-scoped to pulsar-core + redacts secret
                mcp_sec = "sk-" + "proj-" + "SecretValue998877665544332211"
                send({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_store",
                        "arguments": {
                            "title": "Pulsar queue invariant",
                            "content": f"Always drain ringbuffer before shutdown; key={mcp_sec}",
                            "category": "architecture",
                        },
                    },
                })
                st_resp = recv()
                stored_id = json.loads(st_resp["result"]["content"][0]["text"])["stored_id"]

                conn = cortex_engine.init_cortex_db(cdir, readonly=True)
                try:
                    row = conn.execute("SELECT workspace_hint, content FROM memories WHERE id = ?", (stored_id,)).fetchone()
                    self.assertEqual(row["workspace_hint"], "pulsar-core")
                    self.assertNotIn("SecretValue998877665544332211", row["content"])
                finally:
                    conn.close()

                # 5. Unknown method returns -32601
                send({"jsonrpc": "2.0", "id": 4, "method": "server/discover"})
                err_resp = recv()
                self.assertEqual(err_resp["error"]["code"], -32601)
            finally:
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                proc.wait(timeout=5)


class TestSyncHardeningAndRecallPrecision(unittest.TestCase):
    def test_background_sync_blocked_for_tempdir_and_no_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(os.path.realpath(td)) / "cortex"
            cdir.mkdir(parents=True)
            old_no_sync = os.environ.pop("CORTEX_NO_SYNC", None)
            try:
                # Even without CORTEX_NO_SYNC, a non-canonical tempdir must NEVER trigger background Peer Mesh sync
                self.assertFalse(cortex_mcp._is_background_sync_allowed(cdir))
                os.environ["CORTEX_NO_SYNC"] = "1"
                self.assertFalse(cortex_mcp._is_background_sync_allowed(Path.home() / ".gemini" / "cortex"))
                res = cortex_sync.sync_with_peers(cortex_dir=cdir)
                self.assertTrue(res.get("ok"))
                self.assertEqual(res.get("skipped"), "CORTEX_NO_SYNC")
            finally:
                if old_no_sync is not None:
                    os.environ["CORTEX_NO_SYNC"] = old_no_sync

    def test_sync_shrink_guard_tiny_peer_guard_and_settings_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(os.path.realpath(td)) / "cortex"
            cdir.mkdir(parents=True)
            good_soul = "# SOUL.md\n" + ("Verify everything live with rigorous engineering discipline.\n" * 16)
            (cdir / "SOUL.md").write_text(good_soul, encoding="utf-8", newline="\n")
            conn = cortex_engine.init_cortex_db(cdir)
            try:
                for i in range(55):
                    conn.execute(
                        "INSERT INTO memories(uuid, category, memory_tier, title, content, tags, importance) VALUES(?, 'fact', 'project', ?, ?, 'prod', 3)",
                        (f"u-{i}", f"Prod memory {i}", f"Verified production memory payload number {i}."),
                    )
                conn.commit()
            finally:
                conn.close()

            # 1. Tiny-peer circuit breaker rejects 2-memory mock DB against 55-memory prod DB
            tiny_snap = {
                "memories": [
                    {"title": "Mock E2E 1", "content": "fake", "superseded_by": None},
                    {"title": "Mock E2E 2", "content": "fake", "superseded_by": None},
                ],
                "docs": {"SOUL.md": {"content": "# SOUL\nVerify everything live.\n", "mtime": time.time() + 100}},
            }
            st_tiny = cortex_sync.merge_snapshot(tiny_snap, cdir)
            self.assertEqual(st_tiny.get("rejected"), "tiny_peer_guard")
            self.assertEqual((cdir / "SOUL.md").read_text(encoding="utf-8"), good_soul)

            # 2. Shrink guard rejects 31-byte SOUL wipe even when allow_tiny_peer=True, while syncing valid settings.json
            wipe_snap = {
                "memories": [],
                "docs": {"SOUL.md": {"content": "# SOUL\nVerify everything live.\n", "mtime": time.time() + 100}},
                "config_docs": {
                    "settings.json": {
                        "content": json.dumps({"tier0_cap": 5, "workspace_aliases": {"phys-proof": "physproof"}}),
                        "mtime": time.time() + 100,
                    }
                },
            }
            st_wipe = cortex_sync.merge_snapshot(wipe_snap, cdir, allow_tiny_peer=True)
            self.assertEqual(len(st_wipe.get("docs_rejected") or []), 1)
            self.assertEqual((cdir / "SOUL.md").read_text(encoding="utf-8"), good_soul)
            self.assertIn("settings.json", st_wipe.get("config_docs_updated") or [])
            self.assertTrue((cdir / "settings.json").is_file())

    def test_recall_hyphen_boundary_and_safety_guard_constitution(self) -> None:
        # "bit" must NOT match "24-bit" across hyphen boundary
        self.assertEqual(active_recall_hook._count_term_hits(["bit"], "24-bit Cubic Hermite DSP"), 0)
        self.assertEqual(active_recall_hook._count_term_hits(["24-bit"], "24-bit Cubic Hermite DSP"), 1)
        # Prompt workspace inference from settings
        ws = active_recall_hook._infer_prompt_workspace(
            "check phys-proof build status",
            {"workspace_aliases": {"phys-proof": "physproof"}, "workspace_entity_hints": {"physproof": ["Lean"]}},
        )
        self.assertEqual(ws, "physproof")
        # safety_guard blocks disabling active security plugins & catastrophic SOUL shrink
        self.assertEqual(safety_guard.evaluate_command("python jit_plugins.py disable cortex-memory")["decision"], "force_ask")
        self.assertEqual(safety_guard.evaluate_command("python jit_plugins.py disable homelab-hub")["decision"], "force_ask")
        self.assertEqual(
            safety_guard.evaluate_path(
                "/tmp/example/.gemini/cortex/SOUL.md",
                content="# SOUL\nTiny.\n",
                overwrite=True,
            )["decision"],
            "force_ask",
        )
        self.assertEqual(
            safety_guard.evaluate_path(
                "/tmp/example/.gemini/cortex/SOUL.md",
                content="# SOUL\n" + ("Rich operating charter rule.\n" * 20),
                overwrite=True,
            )["decision"],
            "allow",
        )


class TestArtifactMirrorSyncHardening(unittest.TestCase):
    def test_workspace_artifact_mirror_normalization_and_size_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            cdir = tpath / "cortex"
            bdir = tpath / "brain"
            mdir = tpath / "mirrors"
            wdir = tpath / "workspace"
            wdir.mkdir(parents=True, exist_ok=True)

            fake_tok = "ghp_" + "1234567890abcdef1234567890abcdef"
            ws_md = wdir / "architecture_decision.md"
            ws_md.write_text(f"# Workspace Decision\nToken {fake_tok}.\n", encoding="utf-8")
            big_md = wdir / "oversize_dump.md"
            big_md.write_text("# Huge\n" + ("x" * (cortex_artifacts.MAX_MIRROR_TRANSFER_BYTES + 1024)), encoding="utf-8")

            conn = cortex_artifacts.ensure_artifacts_db(cdir)
            try:
                # Seed a workspace artifact with a broken legacy absolute mirror_path + an oversized one
                meta_ws = cortex_artifacts.parse_markdown_metadata(ws_md, host="test-host", source="workspace")
                meta_ws["mirror_path"] = r"C:\Users\username\Documents\Antigravity-Reports\test-host\architecture_decision.md"
                cortex_artifacts.upsert_artifact_row(conn, meta_ws)

                meta_big = cortex_artifacts.parse_markdown_metadata(big_md, host="test-host", source="workspace")
                cortex_artifacts.upsert_artifact_row(conn, meta_big)
                conn.commit()
            finally:
                conn.close()

            res = cortex_artifacts.scan_local_brain(cortex_dir=cdir, brain_dir=bdir, mirror_dir=mdir, host="test-host")
            manifest_paths = {m["mirror_path"] for m in res["manifest"]}
            self.assertEqual(len(manifest_paths), 1)
            only_mp = next(iter(manifest_paths))
            self.assertTrue(only_mp.startswith("test-host/") and only_mp.endswith("architecture_decision.md"))
            mirrored_text = (mdir / only_mp).read_text(encoding="utf-8")
            self.assertNotIn(fake_tok[:14], mirrored_text)
            self.assertIn("[REDACTED", mirrored_text)

            # Confirm DB mirror_path was repaired to clean POSIX relative path
            conn = cortex_artifacts.ensure_artifacts_db(cdir)
            try:
                row = conn.execute("SELECT mirror_path FROM artifacts WHERE file_path = ?", (str(ws_md),)).fetchone()
                self.assertEqual(row["mirror_path"], only_mp)
            finally:
                conn.close()

            # Confirm CORTEX_NO_SYNC=1 isolates sync_mirrors_with_peers()
            sync_res = cortex_artifacts.sync_mirrors_with_peers(cortex_dir=cdir, mirror_dir=mdir)
            self.assertTrue(sync_res.get("ok"))
            self.assertTrue(sync_res.get("skipped"))


if __name__ == "__main__":
    unittest.main()
