#!/usr/bin/env python3
"""
Cortex 2.0 PreInvocation Active Recall Hook (High-Precision Hybrid RRF + HippoRAG PPR).

- Short-circuits immediately on subagents, recall_mode == "off", or mid-turn tool loops (invocationNum > 0).
- Non-blocking Windows-safe JSON stdin reader + transcript fallback when lastUserInput is omitted.
- Opens cortex.db READ-ONLY via WAL snapshot (?mode=ro, short timeout) so it NEVER blocks on writers.
- Uses per-conversation atomic state files (~/.gemini/cortex/.recall_state/<hash>.json) with turnKey +
  prompt-hash dedup so parallel subagents/swarms NEVER race or repeat injected items.
- Emits a zero-token user-only notice on recall hits and tracks settled counts for opt-in CLI statusline.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Set

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime

cortex_runtime.configure_utf8_stdio()

_TRIVIAL_RE = re.compile(
    r"^\s*(?:(?:ok|okay|k|yes|yep|yup|yeah|no|nope|nah|sure|thanks|thank\s+you|thx|ty|cool|nice|great|awesome|"
    r"sounds\s+good|looks\s+good|lgtm|go\s+ahead|proceed|continue|do\s+it|ship\s+it|run\s+it|agreed|done|"
    r"perfect|got\s+it|understood|hi|hello|hey|good\s+morning|cheers|and|please)[\s,!.\-]*)+$",
    re.IGNORECASE,
)
_SYS_BLOCK_RE = re.compile(r"<SYSTEM_MESSAGE>[\s\S]*?</SYSTEM_MESSAGE>", re.IGNORECASE)
_META_BLOCK_RE = re.compile(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", re.IGNORECASE)
_SENTENCE_END_RE = re.compile(r"[.!?](?=\s|$)")

# Generic engineering/conversation words that frequently cause false-positive BM25/artifact hits
_GENERIC_PROMPT_WORDS: Set[str] = {
    "actually", "add", "agent", "agents", "anything", "app", "around", "audit", "audited", "auditing",
    "auto", "basically", "better", "bit", "bug", "build", "call", "change", "changes", "changing",
    "check", "checked", "checking", "clean", "cleanup", "code", "coherent", "command", "commands",
    "comprehensive", "concerned", "config", "configure", "context", "council", "course", "create",
    "current", "data", "debug", "deep", "default", "delete", "deploy", "design", "detail", "detailed",
    "diff", "dir", "doc", "docs", "document", "documents", "doing", "edit", "eight", "enable", "disable",
    "error", "errors", "everything", "execute", "executing", "file", "files", "find", "fits", "five",
    "fix", "folder", "four", "full", "general", "goal", "goals", "grill", "help", "hidden", "hook",
    "hooks", "however", "improve", "info", "injected", "injecting", "inspect", "install", "intelligent",
    "issue", "issues", "item", "items", "job", "jobs", "keep", "latest", "less", "line", "lines", "list",
    "little", "load", "local", "log", "logs", "looking", "make", "making", "manage", "maybe", "mode",
    "modify", "more", "mostly", "move", "new", "nine", "note", "notes", "old", "ones", "open", "optimize",
    "optimized", "optimizing", "option", "options", "output", "overall", "page", "parts", "path", "plan",
    "post", "pre", "pre-hooks", "pre-session", "pretty", "print", "problem", "project", "projects",
    "prompt", "prompting", "prompts", "pull", "push", "query", "quick", "quite", "read", "really",
    "recent", "refactor", "refresh", "remove", "rename", "replace", "repo", "repos", "report", "reports",
    "reset", "restart", "review", "rule", "rules", "run", "running", "safety", "save", "scan", "script",
    "scripts", "search", "send", "server", "service", "session", "sessions", "set", "setting", "settings",
    "setup", "seven", "should", "show", "simple", "since", "six", "sole", "something", "sparse",
    "specific", "start", "startup", "state", "status", "step", "steps", "stop", "stuff", "summary",
    "sure", "switch", "sync", "system", "take", "task", "tasks", "ten", "test", "tests", "text", "three",
    "time", "today", "tool", "tools", "trim", "turn", "two", "update", "updated", "upgrade", "useful",
    "user", "using", "verify", "version", "view", "want", "watch", "whatever", "which", "wondering",
    "workflow", "workspace", "would", "write", "yeah", "zero",
}

# Explicit technical short acronyms allowed to pass the <=3-char noise floor
_ALLOWED_SHORT_TERMS: Set[str] = {
    "mcp", "adb", "ble", "gpu", "cpu", "dns", "vpn", "pra", "kvm", "ssh", "api", "rpc", "sql",
    "fts", "ppr", "stt", "tts", "ram", "ssd", "usb", "lan", "wan", "acl", "jit", "cli", "gui",
    "tui", "ue5", "pve", "ios", "mac", "win", "git", "r2", "d1", "kv", "s3", "k2", "op", "pt",
    "os", "3d", "4d", "soc", "gis", "sdm", "hdr", "edid", "i2c", "spi", "pwm", "n150", "rtx",
}


def clean_snippet(text: str, max_chars: int) -> str:
    s = " ".join((text or "").split()).strip()
    if len(s) <= max_chars:
        return s
    window = s[: max_chars + 1]
    min_sent = int(max_chars * 0.45)
    best_end = -1
    for m in _SENTENCE_END_RE.finditer(window):
        if min_sent <= m.end() <= max_chars:
            best_end = m.end()
    if best_end != -1:
        return s[:best_end].strip()
    cut = s[:max_chars].rsplit(" ", 1)[0] if " " in s[:max_chars] else s[:max_chars]
    return cut.rstrip(" ,;:-–—(/") + "…"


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


def _count_term_hits(terms: List[str], haystack: str) -> int:
    low = haystack.lower()
    hits = 0
    for t in terms:
        # Hyphen-safe word boundary: stops e.g. "bit" from matching "24-bit" or "pre" matching "pre-hooks"
        if re.search(rf"(?<![a-z0-9-]){re.escape(t)}(?![a-z0-9-])", low):
            hits += 1
    return hits


def _infer_prompt_workspace(clean_prompt: str, settings: Dict[str, Any]) -> str:
    """When opened in parent Projects/ (ws_name == ''), infer workspace_hint if prompt names a known repo slug/alias."""
    low = clean_prompt.lower()
    aliases = settings.get("workspace_aliases") or {}
    hints = settings.get("workspace_entity_hints") or {}
    candidates = sorted(set(list(hints.keys()) + list(aliases.keys())), key=len, reverse=True)
    for slug in candidates:
        if len(slug) < 4:
            continue
        if re.search(rf"(?<![a-z0-9-]){re.escape(slug)}(?![a-z0-9-])", low):
            return cortex_runtime.normalize_workspace_name(slug, aliases)
    return ""


def main() -> int:
    try:
        payload = cortex_runtime.read_hook_stdin(timeout_sec=2.5)
        if not payload:
            cortex_runtime.write_hook_json({})
            return 0

        # Skip subagents and mid-turn tool-loop calls (invocationNum > 0)
        if cortex_runtime.is_subagent(payload):
            cortex_runtime.write_hook_json({})
            return 0

        inv_num = payload.get("invocationNum")
        if inv_num is None:
            inv_num = payload.get("invocation_num")
        if isinstance(inv_num, int) and not isinstance(inv_num, bool) and inv_num > 0:
            cortex_runtime.write_hook_json({})
            return 0

        # Imported only once a real recall is due: this hook runs before every model call, and the
        # engine takes longer to load than everything above.
        import cortex_engine

        cortex_dir = cortex_runtime.get_cortex_dir()
        ws_info = cortex_runtime.resolve_workspace(payload, plugin_dir=SCRIPT_DIR.parent)
        anchor = ws_info.git_root or ws_info.path
        settings = cortex_runtime.load_settings(cortex_dir, anchor, ws_info=ws_info)
        if str(settings.get("recall_mode") or "direct").lower() == "off":
            cortex_runtime.write_hook_json({})
            return 0

        raw_ws_name = str(settings.get("workspace_name") or "").strip() or ws_info.name
        ws_name = cortex_runtime.normalize_workspace_name(raw_ws_name, settings.get("workspace_aliases"))
        visibility = str(settings.get("visibility") or "restricted")
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()

        raw_input = str(payload.get("lastUserInput") or payload.get("last_user_input") or "")
        if not raw_input.strip():
            tpath = str(payload.get("transcriptPath") or payload.get("transcript_path") or "")
            raw_input = cortex_runtime.extract_latest_user_prompt_from_transcript(tpath)

        clean = extract_clean_user_prompt(raw_input)
        if not clean or len(clean) < 12 or _TRIVIAL_RE.match(clean):
            cortex_runtime.write_hook_json({})
            return 0

        if not ws_name:
            ws_name = _infer_prompt_workspace(clean, settings)

        terms = cortex_engine.extract_terms(clean)
        if not terms:
            cortex_runtime.write_hook_json({})
            return 0

        spec_terms = [
            t for t in terms
            if t.lower() not in _GENERIC_PROMPT_WORDS and (len(t) >= 4 or t.lower() in _ALLOWED_SHORT_TERMS)
        ]
        if not spec_terms:
            cortex_runtime.write_hook_json({})
            return 0

        init_steps = payload.get("initialNumSteps")
        if init_steps is None:
            init_steps = payload.get("initial_num_steps")
        prompt_hash = hashlib.sha256(clean.encode("utf-8", errors="ignore")).hexdigest()[:16]
        turn_key = hashlib.sha256(f"{conv_id}:{init_steps}:{clean}".encode("utf-8", errors="ignore")).hexdigest()[:20]

        entry = cortex_runtime.load_conv_state(cortex_dir, conv_id)
        if conv_id and (entry.get("last_prompt_hash") == prompt_hash or entry.get("last_turn_key") == turn_key):
            cortex_runtime.write_hook_json({})
            return 0
        entry["last_prompt_hash"] = prompt_hash
        entry["last_turn_key"] = turn_key

        already_mems = _safe_int_set(entry.get("injected_mem_ids"))
        already_arts = _safe_int_set(entry.get("injected_art_ids"))
        already_edges = _safe_int_set(entry.get("injected_edge_ids"))

        db_path = cortex_dir / "cortex.db"
        if not db_path.exists():
            cortex_runtime.write_hook_json({})
            return 0

        mem_cap = max(0, int(settings.get("recall_memories_cap", 3)))
        art_cap = max(0, int(settings.get("recall_artifacts_cap", 1)))
        edge_cap = max(0, int(settings.get("recall_edges_cap", 3)))

        query_str = " ".join(spec_terms[:16])[:350]
        skipped_already = 0

        conn = cortex_engine.init_cortex_db(cortex_dir, readonly=True, timeout=1.5)
        try:
            res = cortex_engine.unified_recall(
                conn,
                query_str,
                limit_memories=8,
                limit_artifacts=3,
                limit_edges=6,
                limit_transcripts=0,
                workspace_hint=ws_name,
                record_recall=False,
            )

            picked_mems: List[Dict[str, Any]] = []
            ws_aliases = settings.get("workspace_aliases") or {}
            ws_root_family = ws_name.split("-", 1)[0] if ws_name else ""
            for m in res.get("memories") or []:
                mid = int(m["id"])
                if not cortex_runtime.is_memory_allowed_for_visibility(m, visibility, ws_name):
                    continue
                if mid in already_mems:
                    skipped_already += 1
                    continue
                if len(picked_mems) >= mem_cap:
                    break
                score = float(m.get("hybrid_score") or 0.0)
                sigs = m.get("match_signals") or {}
                bm_raw = sigs.get("bm25_raw")
                sem_cos = sigs.get("semantic_cos") or 0.0
                g_boost = sigs.get("graph_boost") or 0.0
                m_hay = f"{m.get('title', '')} {m.get('tags', '')} {m.get('content', '')}"
                spec_hits = _count_term_hits(spec_terms, m_hay)
                title_hits = _count_term_hits(spec_terms, f"{m.get('title', '')} {m.get('tags', '')}")

                # Prevent unrelated cross-repo memories (e.g. Life OS during a PhysProof session)
                # from firing on weak lexical overlap unless the prompt explicitly matches title/tags strongly.
                m_ws = cortex_runtime.normalize_workspace_name(str(m.get("workspace_hint") or ""), ws_aliases)
                m_family = m_ws.split("-", 1)[0] if m_ws else ""
                is_cross_domain = bool(
                    ws_name
                    and m_ws
                    and m_ws != ws_name
                    and not (ws_root_family and len(ws_root_family) >= 4 and ws_root_family == m_family)
                )
                if is_cross_domain:
                    if title_hits < 1 or spec_hits < 2:
                        continue
                    if (bm_raw is None or bm_raw > -8.5) and sem_cos < 0.44:
                        continue

                if spec_hits == 0 and sem_cos < 0.38 and g_boost < 0.045:
                    continue
                if len(spec_terms) >= 3 and spec_hits < 2 and title_hits == 0 and sem_cos < 0.36 and g_boost < 0.045:
                    continue
                if len(spec_terms) <= 2 and title_hits == 0 and (bm_raw is None or bm_raw > -7.0) and sem_cos < 0.36:
                    continue

                has_strong_signal = (
                    (bm_raw is not None and bm_raw <= -6.2 and score >= 0.055 and spec_hits >= 1)
                    or (sem_cos >= 0.34 and score >= 0.052 and (spec_hits >= 1 or sem_cos >= 0.42))
                    or (g_boost >= 0.04 and score >= 0.052 and spec_hits >= 1)
                    or (score >= 0.085 and spec_hits >= 2)
                )
                if has_strong_signal:
                    picked_mems.append(m)

            picked_arts: List[Dict[str, Any]] = []
            for a in res.get("artifacts") or []:
                aid = int(a["id"])
                if not cortex_runtime.is_memory_allowed_for_visibility(a, visibility, ws_name):
                    continue
                if aid in already_arts:
                    continue
                if len(picked_arts) >= art_cap:
                    break
                rank = float(a.get("rank") or 0.0)
                ahay = f"{a.get('title', '')} {a.get('headings', '')} {a.get('tags', '')}"
                a_spec_hits = _count_term_hits(spec_terms, ahay)
                req_hits = 2 if len(spec_terms) >= 2 else 1
                if a_spec_hits < req_hits:
                    continue
                if rank <= -6.5:
                    picked_arts.append(a)

            picked_edges: List[Dict[str, Any]] = []
            for e in res.get("relations") or []:
                eid = int(e["id"])
                if not cortex_runtime.is_memory_allowed_for_visibility(e, visibility, ws_name):
                    continue
                if eid in already_edges:
                    continue
                if len(picked_edges) >= edge_cap:
                    break
                ppr = float(e.get("ppr_score") or 0.0)
                if ppr < 0.45:
                    continue
                ehay = f"{e.get('subject', '')} {e.get('object', '')} {e.get('notes', '')}"
                ent_hay = f"{e.get('subject', '')} {e.get('object', '')}"
                edge_hits = _count_term_hits(spec_terms, ehay)
                ent_hits = _count_term_hits(spec_terms, ent_hay)
                if (edge_hits >= 2) or (ppr >= 0.65 and ent_hits >= 1):
                    picked_edges.append(e)
        finally:
            conn.close()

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
            entry["recalled_memories"] = int(entry.get("recalled_memories") or 0) + len(picked_mems)
            entry["recalled_reports"] = int(entry.get("recalled_reports") or 0) + len(picked_arts)
            entry["recalled_edges"] = int(entry.get("recalled_edges") or 0) + len(picked_edges)
            cortex_runtime.save_conv_state(cortex_dir, conv_id, entry)

        if not picked_mems and not picked_arts and not picked_edges:
            cortex_runtime.write_hook_json({})
            return 0

        lines: List[str] = ["<cortex_active_recall>"]
        if picked_mems:
            lines.append("Auto-recalled Cortex memories relevant to this prompt (`cortex_recall` for deeper search):")
            for m in picked_mems:
                stitle = cortex_runtime.sanitize_injected_label(str(m["title"]))
                scontent = cortex_runtime.sanitize_injected_text(clean_snippet(m["content"], 240))
                lines.append(
                    f"- [M#{m['id']} {m['category']}/{m.get('memory_tier', 'project')}] **{stitle}**: "
                    f"{scontent}"
                )
        if picked_arts:
            lines.append("Relevant indexed report:")
            for a in picked_arts:
                loc = cortex_runtime.sanitize_injected_label(str(a.get("mirror_path") or a.get("file_path") or ""))
                stitle = cortex_runtime.sanitize_injected_label(str(a["title"]))
                lines.append(f"- [{a['doc_type']} @ {a['host']}] **{stitle}** (`{loc}`)")
        if picked_edges:
            lines.append("Relevant Knowledge Graph links:")
            for e in picked_edges:
                ssub = cortex_runtime.sanitize_injected_label(str(e["subject"]))
                spred = cortex_runtime.sanitize_injected_label(str(e["predicate"]))
                sobj = cortex_runtime.sanitize_injected_label(str(e["object"]))
                note = f" — {cortex_runtime.sanitize_injected_text(clean_snippet(e['notes'], 90))}" if e.get("notes") else ""
                lines.append(f"- `{ssub}` —[{spred}]→ `{sobj}`{note}")
        lines.append("</cortex_active_recall>")

        recall_text = "\n".join(lines)
        steps: List[Dict[str, Any]] = [
            {
                "systemMessage": {
                    "systemMessage": recall_text,
                }
            }
        ]

        if settings.get("emit_notices", True):
            est_tok = max(1, len(recall_text) // 4)
            counts: List[str] = []
            if picked_mems:
                counts.append(f"{len(picked_mems)} {'memory' if len(picked_mems) == 1 else 'memories'}")
            if picked_arts:
                counts.append(f"{len(picked_arts)} {'report' if len(picked_arts) == 1 else 'reports'}")
            if picked_edges:
                counts.append(f"{len(picked_edges)} KG {'link' if len(picked_edges) == 1 else 'links'}")
            notice_msg = f"recalled {', '.join(counts)} (~{est_tok} tok)"
            if skipped_already > 0:
                notice_msg += f" · {skipped_already} already in context"
            nstep = cortex_runtime.notice_step(
                notice_msg,
                title="◈ cortex",
                fmt=str(settings.get("notice_format") or "both"),
            )
            if nstep:
                steps.append(nstep)

        cortex_runtime.debug_log(
            settings,
            cortex_dir,
            "PreInvocationRecall",
            {"mems": len(picked_mems), "arts": len(picked_arts), "edges": len(picked_edges)},
        )
        cortex_runtime.write_hook_json({"injectSteps": steps})
        return 0
    except Exception:
        cortex_runtime.write_hook_json({})
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
