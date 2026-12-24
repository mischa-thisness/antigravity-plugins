#!/usr/bin/env python3
"""
Cortex 2.0 Non-Blocking Stop Hook (Local Incremental Transcript Indexer & Continuity Recorder).

Because Antigravity lifecycle hooks are synchronous, this hook:
1. Reads stdin without blocking on Windows pipe EOF.
2. Skips subagents or disabled capture configs.
3. Writes an atomic job file under ~/.gemini/cortex/.capture_pending/<uuid>.json.
4. Spawns capture_worker.py completely detached (CREATE_NO_WINDOW on Windows) so turn-end latency is <20ms.
   Set CORTEX_CAPTURE_SYNC=1 in tests to run synchronously.
5. Immediately outputs {"decision": ""} so the agent stops normally.
"""
from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime

ALLOW_STOP = {"decision": ""}


def main() -> int:
    cortex_runtime.configure_utf8_stdio()
    try:
        if os.environ.get("CORTEX_SKIP_TRANSCRIPT_INDEX", "").strip().lower() in ("1", "true", "yes"):
            cortex_runtime.write_hook_json(ALLOW_STOP)
            return 0
        payload = cortex_runtime.read_hook_stdin(timeout_sec=2.5)
        if not payload or cortex_runtime.is_subagent(payload):
            cortex_runtime.write_hook_json(ALLOW_STOP)
            return 0

        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
        transcript_path = cortex_runtime.decode_path_candidate(
            str(payload.get("transcriptPath") or payload.get("transcript_path") or "")
        )
        if not conv_id or not transcript_path:
            cortex_runtime.write_hook_json(ALLOW_STOP)
            return 0

        cortex_dir = cortex_runtime.get_cortex_dir()
        ws_info = cortex_runtime.resolve_workspace(payload, plugin_dir=SCRIPT_DIR.parent)
        anchor = ws_info.git_root or ws_info.path
        settings = cortex_runtime.load_settings(cortex_dir, anchor)
        if not settings.get("stop_capture", True):
            cortex_runtime.write_hook_json(ALLOW_STOP)
            return 0

        if settings.get("isolate_worktrees"):
            ws_info = cortex_runtime.resolve_workspace(payload, isolate_worktrees=True, plugin_dir=SCRIPT_DIR.parent)

        pending_dir = cortex_dir / ".capture_pending"
        pending_dir.mkdir(parents=True, exist_ok=True)
        job_path = pending_dir / f"{uuid.uuid4().hex}.json"
        job = {
            "conversation_id": conv_id,
            "transcript_path": transcript_path,
            "workspace_name": ws_info.name,
            "repo_id": ws_info.repo_id,
            "workspace_path": str(ws_info.git_root or ws_info.path or ""),
            "termination_reason": str(payload.get("terminationReason") or ""),
            "cortex_dir": str(cortex_dir),
            "queued_at": time.time(),
        }
        cortex_runtime.atomic_write_json(job_path, job)

        if os.environ.get("CORTEX_CAPTURE_SYNC", "").strip().lower() in ("1", "true", "yes"):
            import capture_worker
            capture_worker.process_job(job_path, settle_ms=0)
        else:
            env = dict(os.environ)
            env["CORTEX_DIR"] = str(cortex_dir)
            cortex_runtime.spawn_detached_python(
                SCRIPT_DIR / "capture_worker.py",
                ["--job", str(job_path)],
                env=env,
            )

        cortex_runtime.write_hook_json(ALLOW_STOP)
        return 0
    except Exception:
        cortex_runtime.write_hook_json(ALLOW_STOP)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
