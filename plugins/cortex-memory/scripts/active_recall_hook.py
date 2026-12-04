#!/usr/bin/env python3
"""
Cortex 2.0 PreInvocation Active Recall Hook (Meta Muse Active Memory + Instinct Grep + HippoRAG PPR).

- Opens cortex.db READ-ONLY via WAL snapshot (?mode=ro, short timeout) so it NEVER blocks on concurrent writers!
- Uses per-conversation atomic state files (~/.gemini/cortex/.recall_state/<hash>.json) so parallel
  subagents/swarms NEVER race or corrupt each other's dedup state.
- Runs ONCE per unique user prompt (SHA-256 dedup), stays whisper-quiet on trivial/unrelated prompts,
  and injects a compact <cortex_active_recall> block ONLY when relevance clears calibrated precision gates.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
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

_TRIVIAL_RE = re.compile(
    r"^\s*(?:(?:ok|okay|k|yes|yep|yup|yeah|no|nope|nah|sure|thanks|thank\s+you|thx|ty|cool|nice|great|awesome|"
    r"sounds\s+good|looks\s+good|lgtm|go\s+ahead|proceed|continue|do\s+it|ship\s+it|run\s+it|agreed|done|"
    r"perfect|got\s+it|understood|hi|hello|hey|good\s+morning|cheers|and|please)[\s,!.\-]*)+$",
    re.IGNORECASE,
)
_SYS_BLOCK_RE = re.compile(r"<SYSTEM_MESSAGE>[\s\S]*?</SYSTEM_MESSAGE>", re.IGNORECASE)
_META_BLOCK_RE = re.compile(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", re.IGNORECASE)


def extract_clean_user_prompt(raw: str) -> str:
    s = (raw or "").strip()
    if "<USER_REQUEST>" in s and "</USER_REQUEST>" in s:
        s = s.split("<USER_REQUEST>", 1)[1].split("</USER_REQUEST>", 1)[0]
    s = _SYS_BLOCK_RE.sub(" ", s)
    s = _META_BLOCK_RE.sub(" ", s)
    if "<ADDITIONAL_METADATA>" in s:
        s = s.split("<ADDITIONAL_METADATA>", 1)[0]
    return " ".join(s.split()).strip()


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


def _state_path(conv_id: str) -> Path:
    h = hashlib.sha256(conv_id.encode("utf-8", errors="ignore")).hexdigest()[:20]
    return RECALL_STATE_DIR / f"{h}.json"


def load_conv_state(conv_id: str) -> Dict[str, Any]:
    if not conv_id:
        return {}
    try:
        p = _state_path(conv_id)
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_conv_state(conv_id: str, entry: Dict[str, Any]) -> None:
    if not conv_id:
        return
    try:
        RECALL_STATE_DIR.mkdir(parents=True, exist_ok=True)
        p = _state_path(conv_id)
        entry["updated_at"] = time.time()
        tmp = RECALL_STATE_DIR / f".{p.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        tmp.write_text(json.dumps(entry, separators=(",", ":")), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass


def detect_workspace_name(payload: Dict[str, Any]) -> str:
    cands: List[str] = []
    ws_paths = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    if isinstance(ws_paths, list):
        cands.extend(str(p) for p in ws_paths if p)
    cwd = str(payload.get("cwd") or "").strip()
    if cwd:
        cands.append(cwd)
    for raw in cands:
        name = Path(raw.replace("\\", "/")).name.strip()
        if name and name.lower() not in {"mischa", "users", "projects", "home", "desktop", "documents"}:
            return name
    return ""


def main() -> int:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            sys.stdout.write("{}\n")
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            sys.stdout.write("{}\n")
            return 0

        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
        raw_input = str(payload.get("lastUserInput") or payload.get("last_user_input") or "")
        clean = extract_clean_user_prompt(raw_input)
        if not clean or len(clean) < 10 or _TRIVIAL_RE.match(clean):
            sys.stdout.write("{}\n")
            return 0

        terms = cortex_engine.extract_terms(clean)
        if not terms:
            sys.stdout.write("{}\n")
            return 0

        prompt_hash = hashlib.sha256(clean.encode("utf-8", errors="ignore")).hexdigest()[:16]
        entry = load_conv_state(conv_id)
        if conv_id and entry.get("last_prompt_hash") == prompt_hash:
            # Already evaluated this user message (step 2..N of same turn)
            sys.stdout.write("{}\n")
            return 0
        entry["last_prompt_hash"] = prompt_hash

        already_mems = _safe_int_set(entry.get("injected_mem_ids"))
        already_arts = _safe_int_set(entry.get("injected_art_ids"))
        already_edges = _safe_int_set(entry.get("injected_edge_ids"))

        ws_name = detect_workspace_name(payload)
        db_path = CORTEX_DIR / "cortex.db"
        if not db_path.exists():
            sys.stdout.write("{}\n")
            return 0

        # Strictly READ-ONLY WAL snapshot — zero write locks, <2s timeout, never stalls the 5s hook budget!
        conn = cortex_engine.init_cortex_db(CORTEX_DIR, readonly=True, timeout=1.5)
        try:
            res = cortex_engine.unified_recall(
                conn,
                clean[:450],
                limit_memories=10,
                limit_artifacts=4,
                limit_edges=8,
                limit_transcripts=0,
                workspace_hint=ws_name,
                record_recall=False,
            )

            picked_mems: List[Dict[str, Any]] = []
            for m in res.get("memories") or []:
                mid = int(m["id"])
                score = float(m.get("hybrid_score") or 0.0)
                if mid in already_mems:
                    continue
                sigs = m.get("match_signals") or {}
                bm_raw = sigs.get("bm25_raw")
                sem_cos = sigs.get("semantic_cos") or 0.0
                g_boost = sigs.get("graph_boost") or 0.0
                m_terms = int(sigs.get("matched_terms") or 0)
                # Require genuine multi-term / semantic / KG overlap (also guard vague 1-2 term prompts)
                if len(terms) >= 3 and m_terms < 2 and sem_cos < 0.28 and g_boost < 0.025:
                    continue
                if len(terms) <= 2 and (bm_raw is None or bm_raw > -6.0) and sem_cos < 0.30 and g_boost < 0.03:
                    continue
                has_strong_signal = (
                    (bm_raw is not None and bm_raw <= -5.0 and score >= 0.048)
                    or (sem_cos >= 0.26 and score >= 0.045)
                    or (g_boost >= 0.025 and score >= 0.045)
                    or (score >= 0.070 and m_terms >= 2)
                )
                if has_strong_signal:
                    picked_mems.append(m)
                    if len(picked_mems) >= 4:
                        break

            picked_arts: List[Dict[str, Any]] = []
            for a in res.get("artifacts") or []:
                aid = int(a["id"])
                if aid in already_arts:
                    continue
                rank = float(a.get("rank") or 0.0)
                ahay = f"{a.get('title','')} {a.get('summary','')} {a.get('headings','')} {a.get('tags','')}".lower()
                a_matches = sum(1 for t in terms if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", ahay))
                if len(terms) >= 3 and a_matches < 2:
                    continue
                if len(terms) <= 2 and a_matches < len(terms):
                    continue
                if rank <= -5.2:
                    picked_arts.append(a)
                    if len(picked_arts) >= 2:
                        break

            picked_edges: List[Dict[str, Any]] = []
            for e in res.get("relations") or []:
                eid = int(e["id"])
                if eid in already_edges:
                    continue
                if float(e.get("ppr_score") or 0.0) >= 0.22:
                    picked_edges.append(e)
                    if len(picked_edges) >= 4:
                        break
        finally:
            conn.close()

        # Best-effort short-timeout recall counter increment (never delays hook if DB is busy)
        if picked_mems:
            try:
                wconn = sqlite3.connect(str(db_path), timeout=0.4)
                wconn.execute("PRAGMA busy_timeout=350")
                wconn.executemany(
                    "UPDATE memories SET recall_count = COALESCE(recall_count, 0) + 1, "
                    "last_recalled_at = datetime('now') WHERE id = ?",
                    [(int(m["id"]),) for m in picked_mems],
                )
                wconn.commit()
                wconn.close()
            except Exception:
                pass

        if conv_id:
            entry["injected_mem_ids"] = sorted(already_mems | {int(m["id"]) for m in picked_mems})
            entry["injected_art_ids"] = sorted(already_arts | {int(a["id"]) for a in picked_arts})
            entry["injected_edge_ids"] = sorted(already_edges | {int(e["id"]) for e in picked_edges})
            save_conv_state(conv_id, entry)

        if not picked_mems and not picked_arts and not picked_edges:
            sys.stdout.write("{}\n")
            return 0

        lines: List[str] = ["<cortex_active_recall>"]
        if picked_mems:
            lines.append("Auto-recalled Cortex memories relevant to this prompt (use `cortex_recall` for deeper search):")
            for m in picked_mems:
                snip = " ".join(m["content"].split())[:230]
                lines.append(f"- [M#{m['id']} {m['category']}/{m.get('memory_tier','project')}] **{m['title']}**: {snip}")
        if picked_arts:
            lines.append("Relevant indexed Markdown reports:")
            for a in picked_arts:
                loc = a.get("mirror_path") or a.get("file_path")
                lines.append(f"- [{a['doc_type']} @ {a['host']}] **{a['title']}** (`{loc}`)")
        if picked_edges:
            lines.append("Relevant Knowledge Graph links:")
            for e in picked_edges:
                note = f" — {e['notes'][:90]}" if e.get("notes") else ""
                lines.append(f"- `{e['subject']}` —[{e['predicate']}]→ `{e['object']}`{note}")
        lines.append("</cortex_active_recall>")

        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": "\n".join(lines),
                    }
                }
            ]
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        return 0
    except Exception:
        sys.stdout.write("{}\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
