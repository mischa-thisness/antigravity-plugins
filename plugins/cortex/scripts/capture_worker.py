#!/usr/bin/env python3
"""
Cortex 2.0 Detached Incremental Transcript Capture Worker.

Features:
- 250ms settle window so Antigravity finishes flushing the final reply to transcript_full.jsonl.
- Per-conversation O_EXCL lock with dead-PID and 60s stale recovery.
- Incremental step_index cursor with created_at compaction fallback.
- Strict USER_EXPLICIT filter (never re-ingests hook-injected system messages), trailing unanswered
  user-turn holdback, 100-char delta floor, secret & <private> redaction, signal-keyword tagging.
- Commits cursor ONLY after SQLite upsert succeeds; persists error notices on failure for SessionStart.
- Records workspace-scoped last-session continuity + settled statusline turn counts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_artifacts
import cortex_engine
import cortex_runtime

SETTLE_MS = 250
MAX_TRANSCRIPT_BYTES = 20 * 1024 * 1024
MIN_DELTA_CHARS = 100


def _tracker_paths(cortex_dir: Path, conv_id: str) -> Tuple[Path, Path]:
    h = hashlib.sha256(conv_id.encode("utf-8", errors="ignore")).hexdigest()[:24]
    tdir = cortex_dir / ".capture_trackers"
    return tdir / f"{h}.json", tdir / f"{h}.lock"


def _load_cursor(cursor_path: Path) -> Dict[str, Any]:
    if not cursor_path.is_file():
        return {}
    try:
        data = json.loads(cursor_path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def parse_transcript_entries(transcript_path: Path) -> List[Dict[str, Any]]:
    """Parse transcript_full.jsonl or transcript.jsonl into normalized, sorted completed entries."""
    if not transcript_path.is_file():
        return []
    try:
        st = transcript_path.stat()
        if st.st_size <= 0:
            return []
        with transcript_path.open("rb") as fh:
            if st.st_size > MAX_TRANSCRIPT_BYTES:
                fh.seek(st.st_size - MAX_TRANSCRIPT_BYTES)
                fh.readline()  # discard partial first line after seek
            raw_bytes = fh.read()
    except Exception:
        return []

    entries: List[Dict[str, Any]] = []
    for line_no, raw_line in enumerate(raw_bytes.decode("utf-8", errors="replace").split("\n")):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue

        step_idx = obj.get("step_index")
        if not isinstance(step_idx, int) or isinstance(step_idx, bool):
            step_idx = line_no

        status = str(obj.get("status") or "")
        if re.search(r"PENDING|RUNNING|ACTIVE|GENERATING|CANCEL", status, re.IGNORECASE):
            continue

        stype = str(obj.get("type") or "").replace("CORTEX_STEP_TYPE_", "")
        if stype in ("SYSTEM_MESSAGE", "EPHEMERAL_MESSAGE", "CHECKPOINT", "ERROR_MESSAGE"):
            continue
        src = str(obj.get("source") or "").replace("CORTEX_STEP_SOURCE_", "")
        created_at = str(obj.get("created_at") or "").strip()
        content = str(obj.get("content") or "").strip()

        if stype == "USER_INPUT":
            if src and src != "USER_EXPLICIT":
                continue
            clean = cortex_engine.clean_transcript_user_text(content)
            if clean:
                entries.append(
                    {
                        "role": "user",
                        "step_index": step_idx,
                        "created_at": created_at,
                        "text": clean,
                    }
                )
        elif stype == "PLANNER_RESPONSE" and not obj.get("tool_calls"):
            clean = cortex_engine.clean_transcript_assistant_text(content)
            if clean:
                entries.append(
                    {
                        "role": "assistant",
                        "step_index": step_idx,
                        "created_at": created_at,
                        "text": clean,
                    }
                )

    entries.sort(key=lambda e: (int(e["step_index"]), str(e.get("created_at") or "")))
    return entries


def select_incremental_delta(
    entries: List[Dict[str, Any]],
    cursor: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Optional[int], str]:
    """
    Select entries newer than cursor with compaction fallback:
    - Primary: step_index > cursor.last_step_index
    - Compaction fallback: if max step_index < cursor.last_step_index, filter by created_at > last_created_at
    - Hold back unanswered trailing user entry so incomplete turns wait for the assistant reply.
    """
    if not entries:
        return [], None, ""

    last_idx = cursor.get("last_step_index")
    last_ts = str(cursor.get("last_created_at") or "")

    if isinstance(last_idx, int) and not isinstance(last_idx, bool):
        max_idx = max(int(e["step_index"]) for e in entries)
        if max_idx < last_idx and last_ts:
            delta = [e for e in entries if str(e.get("created_at") or "") > last_ts]
        else:
            delta = [e for e in entries if int(e["step_index"]) > last_idx]
    else:
        delta = list(entries)

    # Hold back trailing unanswered user prompt until assistant reply flushes
    while delta and delta[-1]["role"] == "user":
        delta.pop()

    if not delta:
        return [], None, ""

    new_last_idx = int(delta[-1]["step_index"])
    new_last_ts = str(delta[-1].get("created_at") or last_ts)
    return delta, new_last_idx, new_last_ts


def _detect_signal_hits(delta: List[Dict[str, Any]], keywords: List[str]) -> List[str]:
    blob = "\n".join(e["text"] for e in delta).lower()
    hits: List[str] = []
    for kw in keywords:
        k = (kw or "").strip().lower()
        if k and re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", blob):
            hits.append(k)
    return hits[:8]


def _append_capped(existing: str, additions: List[str], sep: str, max_chars: int) -> str:
    parts = [p for p in (existing or "").split(sep) if p.strip()]
    for add in additions:
        s = (add or "").strip()
        if s and (not parts or parts[-1] != s):
            parts.append(s)
    joined = sep.join(parts)
    if len(joined) > max_chars:
        joined = joined[-max_chars:]
        # Avoid starting mid-separator
        if sep in joined:
            joined = joined.split(sep, 1)[1]
    return joined


def process_job(job_path: Path, settle_ms: int = SETTLE_MS) -> Dict[str, Any]:
    if not job_path.is_file():
        return {"ok": False, "error": "job_missing"}

    if os.environ.get("CORTEX_SKIP_TRANSCRIPT_INDEX", "").strip().lower() in ("1", "true", "yes"):
        job_path.unlink(missing_ok=True)
        return {"ok": True, "skipped": "env_skip_transcript_index"}

    try:
        job = json.loads(job_path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        job_path.unlink(missing_ok=True)
        return {"ok": False, "error": f"bad_job: {exc}"}

    if job.get("skip_transcript_index"):
        job_path.unlink(missing_ok=True)
        return {"ok": True, "skipped": "job_skip_transcript_index"}

    cortex_dir = Path(str(job.get("cortex_dir") or cortex_runtime.get_cortex_dir()))
    conv_id = str(job.get("conversation_id") or "").strip()
    tp_raw = str(job.get("transcript_path") or "").strip()
    ws_name = str(job.get("workspace_name") or "").strip()
    repo_id = str(job.get("repo_id") or "").strip()
    ws_path_str = str(job.get("workspace_path") or "").strip()

    try:
        if settle_ms > 0:
            time.sleep(settle_ms / 1000.0)

        tp = Path(tp_raw)
        # Prefer transcript_full.jsonl in the same log directory if transcript.jsonl was passed
        if tp.name == "transcript.jsonl":
            full_cand = tp.with_name("transcript_full.jsonl")
            if full_cand.is_file():
                tp = full_cand

        if not conv_id or not tp.is_file():
            return {"ok": True, "skipped": "no_transcript"}

        anchor = Path(ws_path_str) if ws_path_str and Path(ws_path_str).is_dir() else None
        settings = cortex_runtime.load_settings(cortex_dir, anchor)
        cursor_path, lock_path = _tracker_paths(cortex_dir, conv_id)

        with cortex_runtime.file_lock(lock_path, wait_sec=25.0, stale_sec=60.0) as locked:
            if not locked:
                cortex_runtime.write_worker_notice(cortex_dir, "capture lock timeout", source="capture")
                return {"ok": False, "error": "lock_timeout"}

            cursor = _load_cursor(cursor_path)
            entries = parse_transcript_entries(tp)
            delta, new_idx, new_ts = select_incremental_delta(entries, cursor)
            if not delta:
                return {"ok": True, "skipped": "no_new_completed_turns"}

            delta_chars = sum(len(e["text"]) for e in delta)
            if delta_chars < MIN_DELTA_CHARS:
                return {"ok": True, "skipped": "below_min_chars", "chars": delta_chars}

            new_users = [e["text"][:600] for e in delta if e["role"] == "user"]
            new_replies = [e["text"][:700] for e in delta if e["role"] == "assistant"]
            signal_hits = _detect_signal_hits(delta, settings.get("signal_keywords") or [])

            conv_dir = tp.parent.parent.parent if tp.parent.name == "logs" else tp.parent
            md_names = [f.name for f in sorted(conv_dir.glob("*.md")) if f.is_file()] if conv_dir.is_dir() else []

            st = tp.stat()
            host_name = cortex_artifacts.detect_host()
            upd_str = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            first_ts = str(entries[0].get("created_at") or "")[:19].replace("T", " ") or upd_str

            conn = cortex_engine.init_cortex_db(cortex_dir, readonly=False, timeout=10.0)
            try:
                prev = conn.execute(
                    "SELECT title, user_text, assistant_text, created_at FROM transcripts_index WHERE conversation_id = ?",
                    (conv_id,),
                ).fetchone()
                prev_title = str(prev["title"]) if prev and prev["title"] else ""
                prev_user = str(prev["user_text"]) if prev and prev["user_text"] else ""
                prev_reply = str(prev["assistant_text"]) if prev and prev["assistant_text"] else ""
                created_str = str(prev["created_at"]) if prev and prev["created_at"] else first_ts

                title = prev_title or (new_users[0].splitlines()[0][:120] if new_users else (md_names[0] if md_names else conv_id[:12]))
                user_blob = _append_capped(prev_user, new_users, "\n---\n", 24000)
                reply_blob = _append_capped(prev_reply, new_replies, "\n---\n", 16000)
                artifacts_str = ", ".join(md_names)

                conn.execute(
                    """INSERT INTO transcripts_index
                       (conversation_id, host, title, user_text, assistant_text, artifacts_list, step_count, size_bytes, mtime, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(conversation_id) DO UPDATE SET
                           host=excluded.host,
                           title=excluded.title,
                           user_text=excluded.user_text,
                           assistant_text=excluded.assistant_text,
                           artifacts_list=excluded.artifacts_list,
                           step_count=excluded.step_count,
                           size_bytes=excluded.size_bytes,
                           mtime=excluded.mtime,
                           updated_at=excluded.updated_at""",
                    (
                        conv_id,
                        host_name,
                        cortex_engine.redact_secrets(title),
                        user_blob,
                        reply_blob,
                        artifacts_str,
                        len(entries),
                        st.st_size,
                        st.st_mtime,
                        created_str,
                        upd_str,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            # Commit cursor ONLY after SQLite commit succeeds
            cortex_runtime.atomic_write_json(
                cursor_path,
                {
                    "conversation_id": conv_id,
                    "last_step_index": new_idx,
                    "last_created_at": new_ts,
                    "signal_hits": signal_hits,
                    "surface": cortex_runtime.detect_agent_surface(str(tp)),
                    "updated_at": time.time(),
                },
            )

            # Update per-conversation settled state for opt-in CLI statusline
            state = cortex_runtime.load_conv_state(cortex_dir, conv_id)
            state["saved_turns"] = int(state.get("saved_turns") or 0) + max(1, len(new_users))
            state["last_capture_ok"] = True
            state["last_error"] = ""
            cortex_runtime.save_conv_state(cortex_dir, conv_id, state)

            # Update workspace-scoped last-session continuity
            if repo_id:
                last_goal = (new_users[-1].splitlines()[0] if new_users else title)[:160]
                last_reply = (new_replies[-1].splitlines()[0] if new_replies else "")[:160]
                cortex_runtime.write_last_session(
                    cortex_dir,
                    repo_id,
                    {
                        "conversation_id": conv_id,
                        "workspace": ws_name,
                        "repo_id": repo_id,
                        "ended_at": time.time(),
                        "last_goal": cortex_engine.redact_secrets(last_goal),
                        "last_outcome": cortex_engine.redact_secrets(last_reply),
                        "artifacts_touched": md_names[:5],
                        "signal_hits": signal_hits,
                        "surface": cortex_runtime.detect_agent_surface(str(tp)),
                    },
                )

            cortex_runtime.clear_worker_notice(cortex_dir, source="capture")
            cortex_runtime.debug_log(
                settings,
                cortex_dir,
                "StopCaptureOK",
                {
                    "conv_id": conv_id[:16],
                    "delta_entries": len(delta),
                    "new_step_index": new_idx,
                    "signals": signal_hits,
                },
            )
            return {
                "ok": True,
                "conversation_id": conv_id,
                "delta_entries": len(delta),
                "last_step_index": new_idx,
                "signal_hits": signal_hits,
            }
    except Exception as exc:
        safe_msg = cortex_engine.redact_secrets(str(exc))
        cortex_runtime.write_worker_notice(cortex_dir, f"transcript index error: {safe_msg}", source="capture")
        if conv_id:
            state = cortex_runtime.load_conv_state(cortex_dir, conv_id)
            state["last_capture_ok"] = False
            state["last_error"] = safe_msg[:180]
            cortex_runtime.save_conv_state(cortex_dir, conv_id, state)
        return {"ok": False, "error": safe_msg}
    finally:
        try:
            job_path.unlink(missing_ok=True)
            # Jobs whose worker was killed (sleep, shutdown) are superseded by the next Stop event.
            cutoff = time.time() - 86400
            for old in job_path.parent.glob("*.json"):
                if old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Cortex 2.0 Detached Transcript Capture Worker")
    parser.add_argument("--job", required=True, help="Path to pending job JSON file")
    parser.add_argument("--no-settle", action="store_true", help="Skip 250ms settle sleep")
    args = parser.parse_args()
    process_job(Path(args.job), settle_ms=0 if args.no_settle else SETTLE_MS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
