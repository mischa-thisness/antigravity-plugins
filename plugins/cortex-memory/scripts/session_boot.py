#!/usr/bin/env python3
"""
Cortex 2.0 SessionStart Hook:
1. Injects full SOUL.md (<=2,200 chars) and full USER.md (<=5,000 chars — fixes 73% silent truncation!).
2. Injects Tier-0 Core Guardrails & Hard Directives (all core/pinned preferences in compact 1-line format
   so recent situational memories can NEVER crowd out permanent hard stops!).
3. Injects Active Standing Intents ('Dots').
4. Reads workspacePaths / cwd from stdin to inject Workspace-Aware Project Context (memories + reports).
5. Injects Recent Situational Context (non-core active, non-expired memories).
6. Seeds per-conversation atomic dedup state under ~/.gemini/cortex/.recall_state/ so concurrent sessions
   never race or repeat boot items during PreInvocation active recall.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Set

try:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_engine

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
RECALL_STATE_DIR = CORTEX_DIR / ".recall_state"


def read_capped(path: Path, max_chars: int) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rsplit("\n", 1)[0] + "\n...[truncated; read full file if needed]"


def detect_workspace_name(payload: Dict[str, Any]) -> str:
    cands: List[str] = []
    ws_paths = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    if isinstance(ws_paths, list):
        cands.extend(str(p) for p in ws_paths if p)
    cwd = str(payload.get("cwd") or "").strip()
    if cwd:
        cands.append(cwd)
    for raw in cands:
        p = Path(raw.replace("\\", "/"))
        name = p.name.strip()
        if name and name.lower() not in {"mischa", "users", "projects", "home", "desktop", "documents"}:
            return name
    return ""


def _safe_int_set(vals: Any) -> Set[int]:
    out: Set[int] = set()
    if isinstance(vals, list):
        for v in vals:
            try:
                if isinstance(v, bool):
                    continue
                out.add(int(v))
            except Exception:
                continue
    return out


def record_boot_injected(conv_id: str, mem_ids: Set[int], art_ids: Set[int]) -> None:
    if not conv_id:
        return
    try:
        RECALL_STATE_DIR.mkdir(parents=True, exist_ok=True)
        fname = hashlib.sha256(conv_id.encode("utf-8", errors="ignore")).hexdigest()[:20] + ".json"
        target = RECALL_STATE_DIR / fname
        entry: Dict[str, Any] = {}
        if target.is_file():
            try:
                data = json.loads(target.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    entry = data
            except Exception:
                entry = {}
        entry["injected_mem_ids"] = sorted(_safe_int_set(entry.get("injected_mem_ids")) | mem_ids)
        entry["injected_art_ids"] = sorted(_safe_int_set(entry.get("injected_art_ids")) | art_ids)
        entry["updated_at"] = time.time()
        tmp = RECALL_STATE_DIR / f".{fname}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        tmp.write_text(json.dumps(entry, separators=(",", ":")), encoding="utf-8")
        tmp.replace(target)
        # Lightweight opportunistic pruning of dedup files older than 7 days
        cutoff = time.time() - 7 * 86400
        for old in list(RECALL_STATE_DIR.glob("*.json"))[:60]:
            try:
                if old != target and old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def main() -> None:
    try:
        raw_in = sys.stdin.read()
        payload: Dict[str, Any] = {}
        if raw_in.strip():
            try:
                parsed = json.loads(raw_in)
                if isinstance(parsed, dict):
                    payload = parsed
            except Exception:
                pass

        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
        ws_name = detect_workspace_name(payload)

        db_path = CORTEX_DIR / "cortex.db"
        conn = cortex_engine.init_cortex_db(CORTEX_DIR, readonly=db_path.exists(), timeout=2.5)
        try:
            soul = read_capped(CORTEX_DIR / "SOUL.md", 2200)
            user = read_capped(CORTEX_DIR / "USER.md", 5000)

            intents = conn.execute(
                "SELECT id, title, directive, priority FROM standing_intents WHERE status = 'active' "
                "ORDER BY priority DESC, id ASC LIMIT 8"
            ).fetchall()

            expiry_sql = "AND (valid_until IS NULL OR valid_until = '' OR date(valid_until) >= date('now'))"

            # 1. Tier-0 Core Guardrails & Hard Directives (NEVER evicted by recent episodes!)
            core_rows = conn.execute(
                f"""SELECT id, category, title, content, importance
                   FROM memories
                   WHERE superseded_by IS NULL {expiry_sql}
                     AND (memory_tier = 'core' OR (pinned = 1 AND category = 'preference'))
                   ORDER BY importance DESC, pinned DESC, updated_at DESC
                   LIMIT 18"""
            ).fetchall()

            injected_mem_ids: Set[int] = {int(r["id"]) for r in core_rows}
            injected_art_ids: Set[int] = set()

            # 2. Workspace-Aware Project Context
            ws_mems: List[Dict[str, Any]] = []
            ws_arts: List[Dict[str, Any]] = []
            if ws_name:
                ws_query = ws_name.replace("-", " ").replace("_", " ")
                ws_hints = cortex_engine.WORKSPACE_ENTITY_HINTS.get(ws_name.lower(), [])
                if ws_hints:
                    ws_query = f"{ws_query} {' '.join(ws_hints[:3])}"
                ws_rec = cortex_engine.unified_recall(
                    conn, ws_query, limit_memories=6, limit_artifacts=3, limit_edges=4, limit_transcripts=0, workspace_hint=ws_name
                )
                for m in ws_rec.get("memories") or []:
                    mid = int(m["id"])
                    if mid not in injected_mem_ids and float(m.get("hybrid_score") or 0) >= 0.035:
                        ws_mems.append(m)
                        injected_mem_ids.add(mid)
                        if len(ws_mems) >= 4:
                            break
                for a in (ws_rec.get("artifacts") or [])[:2]:
                    ws_arts.append(a)
                    injected_art_ids.add(int(a["id"]))

            # 3. Recent Active Situational Context (non-core, non-expired, excluding already injected)
            recent_rows = conn.execute(
                f"""SELECT id, category, title, content, importance
                   FROM memories
                   WHERE superseded_by IS NULL {expiry_sql}
                     AND memory_tier != 'core'
                   ORDER BY updated_at DESC, importance DESC
                   LIMIT 14"""
            ).fetchall()
            recent_mems = []
            for r in recent_rows:
                mid = int(r["id"])
                if mid not in injected_mem_ids:
                    recent_mems.append(r)
                    injected_mem_ids.add(mid)
                    if len(recent_mems) >= 5:
                        break

            active_mem_cnt = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
            art_cnt = conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
            rel_cnt = conn.execute("SELECT COUNT(*) FROM relations WHERE valid_until IS NULL OR valid_until = ''").fetchone()[0]
            tx_cnt = 0
            try:
                tx_cnt = conn.execute("SELECT COUNT(*) FROM transcripts_index").fetchone()[0]
            except Exception:
                pass
        finally:
            conn.close()

        record_boot_injected(conv_id, injected_mem_ids, injected_art_ids)

        sections: List[str] = ["<cortex_memory_snapshot>"]
        if soul:
            sections.append(soul)
        if user:
            sections.append(user)

        if intents:
            lines = ["## Active Standing Intents (Always-On 'Dots')"]
            for r in intents:
                lines.append(f"- [#{r['id']} P{r['priority']}] **{r['title']}**: {r['directive']}")
            sections.append("\n".join(lines))

        if core_rows:
            lines = ["## Tier-0 Core Guardrails & Standing Preferences (Always Active)"]
            for m in core_rows:
                snippet = " ".join(m["content"].split())[:140]
                lines.append(f"- [M#{m['id']} {m['category']}] **{m['title']}**: {snippet}")
            sections.append("\n".join(lines))

        if ws_mems or ws_arts:
            lines = [f"## Workspace Context (`{ws_name}`)"]
            for m in ws_mems:
                snippet = " ".join(m["content"].split())[:170]
                lines.append(f"- [M#{m['id']} {m['category']}] **{m['title']}**: {snippet}")
            for a in ws_arts:
                lines.append(f"- [Report `{a['doc_type']}` @ `{a['host']}`] **{a['title']}** (`{a.get('mirror_path') or a['file_path']}`)")
            sections.append("\n".join(lines))

        if recent_mems:
            lines = [
                f"## Recent Active Context (Vault totals: {active_mem_cnt} memories · {rel_cnt} KG links · "
                f"{art_cnt} reports · {tx_cnt} indexed chats · Active Recall auto-searches per prompt, or call `cortex_recall`)"
            ]
            for m in recent_mems:
                snippet = " ".join(m["content"].split())[:175]
                lines.append(f"- [M#{m['id']} {m['category']}] **{m['title']}**: {snippet}")
            sections.append("\n".join(lines))

        sections.append("</cortex_memory_snapshot>")

        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": "\n\n".join(sections),
                    }
                }
            ]
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:
        sys.stdout.write("{}\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
