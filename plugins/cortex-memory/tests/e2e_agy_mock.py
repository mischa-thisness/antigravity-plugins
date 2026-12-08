#!/usr/bin/env python3
"""
Zero-credential real-`agy` End-to-End Test Harness for cortex-memory (pure Python 3.9+ stdlib).

Starts a local 127.0.0.1 mock Gemini HTTP/SSE server, installs cortex-memory into an isolated
temp HOME/USERPROFILE, and drives the real `agy` CLI (`--settings '{"modelProvider":"gemini"}'
--output-format stream-json`) to verify:
  1. `agy plugin validate --strict` passes with 0 errors and 0 warnings.
  2. `SessionStart` + `PreInvocation` inject cleanly once; zero-token user notices NEVER leak into model text.
  3. Eager MCP tools (`cortex_recall`, `memory_search`) are declared natively.
  4. `PreToolUse` `auto_approve` executes read-only `cortex_recall` without `--dangerously-skip-permissions`.
  5. Second model call in the tool loop does NOT duplicate `<cortex_active_recall>`.
  6. `Stop` hook indexes the conversation into isolated `cortex.db` (`transcripts_index`) + `last_sessions/`.

Usage:
  python3 plugins/cortex-memory/tests/e2e_agy_mock.py
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cortex_engine
import cortex_mcp
import cortex_runtime


class MockGeminiState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: List[Dict[str, Any]] = []
        self.script: List[Dict[str, Any]] = []
        self.unexpected_agent_calls: int = 0

    def next_turn(self, body: Dict[str, Any], path: str) -> Dict[str, Any]:
        is_agent = bool(body.get("tools"))
        sys_parts = ((body.get("systemInstruction") or {}).get("parts")) or []
        sys_text = "\n".join(str(p.get("text") or "") for p in sys_parts if isinstance(p, dict))
        with self.lock:
            self.requests.append({"path": path, "is_agent": is_agent, "system": sys_text, "body": body})
            if not is_agent:
                return {"text": "Mock title"}
            if self.script:
                return self.script.pop(0)
            self.unexpected_agent_calls += 1
            return {"text": "Done."}


def _start_mock_gemini(state: MockGeminiState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                body = {}
            turn = state.next_turn(body, self.path)
            part = {"functionCall": turn["functionCall"]} if "functionCall" in turn else {"text": turn.get("text", "OK")}
            payload = {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [part]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 10, "totalTokenCount": 30},
            }
            encoded = json.dumps(payload).encode("utf-8")
            if "streamGenerateContent" in self.path:
                sse = b"data: " + encoded + b"\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(sse)))
                self.end_headers()
                self.wfile.write(sse)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

    class ReusableTCP(socketserver.ThreadingTCPServer):
        allow_reuse_address = True

    srv = ReusableTCP(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}"


def _model_texts(req_body: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for c in req_body.get("contents") or []:
        for p in c.get("parts") or []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                out.append(p["text"])
    return out


def _tool_names(req_body: Dict[str, Any]) -> List[str]:
    names: List[str] = []
    for t in req_body.get("tools") or []:
        for fd in t.get("functionDeclarations") or []:
            if isinstance(fd, dict) and fd.get("name"):
                names.append(str(fd["name"]))
    return names


def _prepare_portable_plugin_copy(dest: Path) -> None:
    """Copy plugin into a temp dir with host-resolved Python in hooks.json and mcp_config.json."""
    shutil.copytree(
        PLUGIN_ROOT,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
    )
    py = sys.executable
    py_cmd = f'"{py}" -X utf8 ' if os.name == "nt" else f'"{py}" '

    def _rewrite_cmd(cmd: str) -> str:
        for pref in ("/opt/homebrew/bin/python3 ", "/usr/bin/python3 ", "python3 "):
            if cmd.startswith(pref):
                return py_cmd + cmd[len(pref):]
        return cmd

    hooks_p = dest / "hooks.json"
    hobj = json.loads(hooks_p.read_text(encoding="utf-8"))
    for grp in hobj.values():
        if not isinstance(grp, dict):
            continue
        for ev_list in grp.values():
            if not isinstance(ev_list, list):
                continue
            for ent in ev_list:
                if isinstance(ent.get("command"), str):
                    ent["command"] = _rewrite_cmd(ent["command"])
                for sub in ent.get("hooks") or []:
                    if isinstance(sub, dict) and isinstance(sub.get("command"), str):
                        sub["command"] = _rewrite_cmd(sub["command"])
    hooks_p.write_text(json.dumps(hobj, indent=2) + "\n", encoding="utf-8")

    mcp_p = dest / "mcp_config.json"
    mobj = json.loads(mcp_p.read_text(encoding="utf-8"))
    mobj["mcpServers"]["vault"]["command"] = py
    mcp_p.write_text(json.dumps(mobj, indent=2) + "\n", encoding="utf-8")


def run_e2e() -> int:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        print("SKIP: `agy` CLI not found on PATH")
        return 0

    with tempfile.TemporaryDirectory(prefix="cortex-agy-e2e-") as td:
        root = Path(os.path.realpath(td))
        home = root / "home"
        cdir = home / ".gemini" / "cortex"
        plugin_copy = root / "cortex-memory"
        workspace = root / "e2e-project"
        home.mkdir(parents=True)
        cdir.mkdir(parents=True)
        workspace.mkdir(parents=True)
        # Hard-isolate test process & child processes from live Peer Mesh sync
        os.environ["CORTEX_NO_SYNC"] = "1"
        os.environ["ANTIGRAVITY_MESH_DIR"] = str(root / "mesh-disabled")

        _prepare_portable_plugin_copy(plugin_copy)

        # 1. Strict plugin validation on isolated host-ready plugin copy
        val = subprocess.run(
            [agy_bin, "plugin", "validate", "--strict", str(plugin_copy)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        print("[1/5] agy plugin validate --strict:", val.stdout.strip())
        if val.returncode != 0:
            print("FAIL validate:", val.stderr)
            return 1

        # Seed isolated repo & Cortex DB
        subprocess.run(["git", "init", "-q"], cwd=str(workspace), check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(workspace), check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(workspace), check=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/example/e2e-project.git"], cwd=str(workspace), check=True)
        (workspace / "README.md").write_text("# E2E Project\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(workspace), check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(workspace), check=True)

        (cdir / "SOUL.md").write_text("# SOUL\nVerify everything live.\n", encoding="utf-8")
        (cdir / "USER.md").write_text("# USER\nFirst-name-only.\n", encoding="utf-8")
        conn = cortex_engine.init_cortex_db(cdir)
        try:
            cortex_mcp.handle_tool(
                "memory_store",
                {
                    "title": "E2E release pipeline runs canary_release.sh",
                    "content": "Deploys for e2e-project run scripts/canary_release.sh after passing all checks.",
                    "category": "architecture",
                    "memory_tier": "project",
                    "tags": "e2e-project,canary_release,deploy",
                    "importance": 5,
                    "workspace_hint": "e2e-project",
                },
                cdir,
                conn,
            )
            cortex_mcp.handle_tool(
                "memory_store",
                {
                    "title": "Quasar telemetry circuit breaker",
                    "content": "Quasar telemetry uses exponential jitter backoff with circuit breaker threshold 7.",
                    "category": "lesson",
                    "memory_tier": "project",
                    "tags": "quasar,telemetry,backoff",
                    "importance": 4,
                },
                cdir,
                conn,
            )
        finally:
            conn.close()

        state = MockGeminiState()
        srv, base_url = _start_mock_gemini(state)
        env = dict(os.environ)
        env.update(
            {
                "HOME": str(home),
                "USERPROFILE": str(home),
                "CORTEX_DIR": str(cdir),
                "CORTEX_NO_SYNC": "1",
                "ANTIGRAVITY_MESH_DIR": str(root / "mesh-disabled"),
                "PYTHONUTF8": "1",
                "GEMINI_API_KEY": "mock-gemini-key",
                "GOOGLE_GEMINI_BASE_URL": base_url,
                "CORTEX_CAPTURE_SYNC": "1",
            }
        )

        try:
            # 2. Install plugin via real `agy plugin install`
            inst = subprocess.run(
                [agy_bin, "plugin", "install", str(plugin_copy)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if inst.returncode != 0:
                print("FAIL agy plugin install:", inst.stdout, inst.stderr)
                return 1
            print("[2/5] agy plugin install OK")

            # 3. Script a 2-step turn: read-only cortex_recall (must auto_approve!) + final reply
            state.script.extend(
                [
                    {
                        "functionCall": {
                            "name": "mcp_cortex-memory_vault_cortex_recall",
                            "args": {"query": "canary_release deploy", "toolSummary": "Check release process"},
                        }
                    },
                    {
                        "text": "The e2e-project release pipeline uses scripts/canary_release.sh after verification passes."
                    },
                ]
            )

            run = subprocess.run(
                [
                    agy_bin,
                    "--settings",
                    '{"modelProvider":"gemini"}',
                    "-p",
                    "How does canary_release deployment work alongside quasar telemetry backoff in e2e-project?",
                    "--output-format",
                    "stream-json",
                ],
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
            )
            events: List[Dict[str, Any]] = []
            for line in run.stdout.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    try:
                        events.append(json.loads(line))
                    except Exception:
                        pass

            agent_reqs = [r for r in state.requests if r["is_agent"]]
            assert len(agent_reqs) >= 2, f"Expected >=2 agent model calls, got {len(agent_reqs)}\nstdout={run.stdout[:1200]}\nstderr={run.stderr[:600]}"
            first_texts = _model_texts(agent_reqs[0]["body"])
            second_texts = _model_texts(agent_reqs[1]["body"])
            tools = _tool_names(agent_reqs[0]["body"])

            # Assert SessionStart snapshot injected once
            snap_count = sum(t.count("<cortex_memory_snapshot>") for t in first_texts)
            assert snap_count == 1, f"Expected 1 snapshot, got {snap_count}"
            # Assert user-only notice did NOT leak into model prompt text
            assert not any("mandates +" in t for t in first_texts), "User-only notice leaked into model prompt!"
            # Assert eager tools loaded and lazy artifact_read stays deferred from Turn-0 schema
            assert "mcp_cortex-memory_vault_cortex_recall" in tools, f"Missing eager cortex_recall in {tools}"
            assert "mcp_cortex-memory_vault_memory_search" in tools, f"Missing eager memory_search in {tools}"
            assert "mcp_cortex-memory_vault_artifact_read" not in tools, "Lazy artifact_read leaked into Turn-0 eager tools!"
            # Assert strict single-serve mock-script consumption (no leftover turns, zero unexpected agent turns)
            assert len(state.script) == 0, f"Unconsumed mock script steps remaining: {state.script}"
            assert state.unexpected_agent_calls == 0, f"Unexpected extra agent calls: {state.unexpected_agent_calls}"
            # Assert active recall injected quasar telemetry once and tool loop didn't duplicate it
            rec_count_1 = sum(t.count("<cortex_active_recall>") for t in first_texts)
            rec_count_2 = sum(t.count("<cortex_active_recall>") for t in second_texts)
            assert rec_count_1 == 1, f"Expected 1 active recall block on turn 1, got {rec_count_1}"
            assert rec_count_2 == 1, f"Recall duplicated in tool loop: {rec_count_1} -> {rec_count_2}"
            assert not any("recalled 1 memory" in t for t in first_texts), "Recall user notice leaked into model prompt!"
            print(f"[3/5] SessionStart + PreInvocation + eager tools + zero-token notice isolation OK (recall blocks: {rec_count_1})")

            # 4. Assert read-only cortex_recall executed (auto_approve!) without --dangerously-skip-permissions
            tool_steps = [e.get("step_update") for e in events if (e.get("step_update") or {}).get("step_type") == "tool"]
            assert tool_steps and tool_steps[-1].get("state") == "DONE", f"Expected auto_approve DONE tool step, got {tool_steps}"
            print("[4/5] PreToolUse auto_approve on read-only cortex_recall OK")

            # 5. Assert Stop hook indexed transcript + wrote last_sessions/
            conv_id = next((e.get("conversation_id") for e in events if e.get("conversation_id")), "")
            assert conv_id, f"Missing conversation_id in stream-json events"
            deadline = time.time() + 8.0
            indexed_row = None
            while time.time() < deadline:
                conn = cortex_engine.init_cortex_db(cdir, readonly=True)
                try:
                    indexed_row = conn.execute(
                        "SELECT title, user_text, assistant_text FROM transcripts_index WHERE conversation_id = ?",
                        (conv_id,),
                    ).fetchone()
                finally:
                    conn.close()
                if indexed_row:
                    break
                time.sleep(0.25)
            assert indexed_row is not None, f"Stop hook did not index conversation {conv_id} into transcripts_index"
            assert "canary_release" in indexed_row["user_text"]
            assert "<cortex_memory_snapshot>" not in indexed_row["user_text"]
            ws_info = cortex_runtime.resolve_workspace({"workspacePaths": [str(workspace)]})
            ls = cortex_runtime.read_last_session(cdir, ws_info.repo_id)
            assert ls.get("conversation_id") == conv_id, f"Expected last_session for {conv_id}, got {ls}"
            print(f"[5/5] Stop hook incremental index + last_sessions continuity OK (conv={conv_id[:12]}...)")
            return 0
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    raise SystemExit(run_e2e())
