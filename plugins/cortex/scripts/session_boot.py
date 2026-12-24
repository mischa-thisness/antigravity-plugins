#!/usr/bin/env python3
"""
Cortex 2.0 Consolidated Context-Adaptive SessionStart Hook:
1. Skips subagent conversations cleanly (parentConversationId or empty lastUserInput + non-user transcript).
2. Always injects sharp SOUL.md, slim USER.md, and Tier-0 Core Guardrails (configurable via layered
   ~/.gemini/cortex/settings.json + <repo>/.agents/cortex.json).
3. Adapts dynamically by git-root / worktree / remote-normalized workspace:
   - Project repo workspace: injects repo-matched memories, reports, and compact Last-Session Continuity.
   - General / non-repo workspace: injects compact read-only Life OS P0/due-48h pulse + Active Standing Intents.
4. Emits a zero-token user-only notice (boot summary, welcome-back >=6h, or prior capture/sync error) and
   seeds per-conversation atomic dedup & settled statusline state under ~/.gemini/cortex/.recall_state/.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime

cortex_runtime.configure_utf8_stdio()

_SENTENCE_END_RE = re.compile(r"[.!?](?=\s|$)")


def read_capped(path: Path, max_chars: int) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    trimmed_text, _, _ = cortex_runtime.trim_head_tail_75_25(text, max_chars, doc_name=path.name)
    return trimmed_text


def clean_snippet(text: str, max_chars: int) -> str:
    """Collapse whitespace and trim cleanly on a sentence or word boundary (never mid-word)."""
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
    cut = cut.rstrip(" ,;:-–—(/")
    return cut + "…"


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


def fetch_life_os_pulse(cortex_dir: Path) -> Tuple[str, List[str]]:
    """Fast (<5ms) strictly read-only Life OS P0 / due-48h pulse for general sessions."""
    db_path = cortex_dir / "life_os.db"
    if not db_path.is_file():
        return "", []
    conn = None
    try:
        uri = f"file:{db_path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.6)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=500")
        now_local = datetime.now().astimezone()
        today_iso = now_local.strftime("%Y-%m-%d")
        in_2d = (now_local + timedelta(days=2)).strftime("%Y-%m-%d")
        p0_rows = conn.execute(
            """
            SELECT title, due_date, priority, status FROM action_items
            WHERE status IN ('open', 'in_progress', 'blocked')
              AND (priority = 'P0' OR (due_date != '' AND due_date <= ?))
            ORDER BY
              CASE WHEN due_date != '' AND due_date < ? THEN 0
                   WHEN due_date != '' AND due_date <= ? THEN 1
                   ELSE 2 END ASC,
              CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC,
              priority ASC
            LIMIT 4
            """,
            (in_2d, today_iso, in_2d),
        ).fetchall()
        open_tot = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE status IN ('open', 'in_progress', 'blocked', 'waiting')"
        ).fetchone()[0]
        new_sig = conn.execute(
            "SELECT COUNT(*) FROM correspondence_index WHERE triage_status = 'new' AND category != 'noise' AND importance_score >= 55"
        ).fetchone()[0]
        if not p0_rows and not new_sig:
            return "", []
        header = (
            f"## Life OS Pulse ({today_iso} · {open_tot} open actions · "
            f"{new_sig} untriaged high-signal · call `life_briefing` for full view)"
        )
        items: List[str] = []
        for r in p0_rows:
            due = (r["due_date"] or "").strip()
            if due and due < today_iso:
                tag = f" [OVERDUE {due}]"
            elif due == today_iso:
                tag = " [DUE TODAY]"
            elif due:
                tag = f" (due {due})"
            else:
                tag = f" [{r['priority']}]" if r["priority"] else ""
            safe_title = cortex_runtime.sanitize_injected_text(clean_snippet(r["title"], 135))
            items.append(f"- {safe_title}{tag}")
        return header, items
    except Exception:
        return "", []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def fetch_triage_queue_pulse(cortex_dir: Path) -> Tuple[int, str, str]:
    """Ultra-fast (<0.5ms) zero-token-when-empty check for pending event-driven triage alerts."""
    pending_dir = cortex_dir / "triage_queue" / "pending"
    if not pending_dir.is_dir():
        return 0, "", ""
    items: List[Tuple[int, str, str, str]] = []
    sev_rank = {"critical": 0, "warn": 1, "warning": 1, "info": 2}
    try:
        for entry in os.scandir(pending_dir):
            if not entry.is_file() or not entry.name.endswith(".json"):
                continue
            try:
                ev = json.loads(Path(entry.path).read_text(encoding="utf-8", errors="replace"))
                sev = str(ev.get("severity") or "warn").lower()
                src = cortex_runtime.sanitize_injected_label(str(ev.get("source") or "event"))
                title = cortex_runtime.sanitize_injected_label(clean_snippet(str(ev.get("title") or entry.name), 90))
                items.append((sev_rank.get(sev, 2), sev.upper(), src, title))
            except Exception:
                items.append((2, "INFO", "event", entry.name))
    except OSError:
        return 0, "", ""
    if not items:
        return 0, "", ""
    items.sort(key=lambda t: (t[0], t[2], t[3]))
    lines = [
        f"## Pending Triage Queue ({len(items)} item{'s' if len(items) != 1 else ''} · run `/handoff` `drain` to spawn sidebar chats)"
    ]
    for _, sev, src, title in items[:3]:
        lines.append(f"- `[{sev}]` **{src}**: {title}")
    if len(items) > 3:
        lines.append(f"- _(+{len(items) - 3} more pending in `~/.gemini/cortex/triage_queue/pending/`)_")
    notice = f"⚠ {len(items)} pending triage alert{'s' if len(items) != 1 else ''} (`/handoff` drain)"
    return len(items), "\n".join(lines), notice


def main() -> None:
    try:
        payload = cortex_runtime.read_hook_stdin(timeout_sec=2.5)
        if cortex_runtime.is_subagent(payload):
            cortex_runtime.write_hook_json({})
            return

        import cortex_engine  # after the subagent check, which does not need it

        cortex_dir = cortex_runtime.get_cortex_dir()
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
        ws_info = cortex_runtime.resolve_workspace(payload, plugin_dir=SCRIPT_DIR.parent)
        anchor = ws_info.git_root or ws_info.path
        settings = cortex_runtime.load_settings(cortex_dir, anchor, ws_info=ws_info)

        if settings.get("isolate_worktrees"):
            ws_info = cortex_runtime.resolve_workspace(payload, isolate_worktrees=True, plugin_dir=SCRIPT_DIR.parent)
            settings = cortex_runtime.load_settings(cortex_dir, ws_info.git_root or ws_info.path, ws_info=ws_info)
        raw_ws_name = str(settings.get("workspace_name") or "").strip() or ws_info.name
        ws_name = cortex_runtime.normalize_workspace_name(raw_ws_name, settings.get("workspace_aliases"))
        visibility = str(settings.get("visibility") or "restricted")

        soul_cap = max(200, int(settings.get("inject_soul_chars", 1800)))
        user_cap = max(200, int(settings.get("inject_user_chars", 2500)))
        min_soul = max(120, int(settings.get("min_soul_chars", 600)))
        min_user = max(120, int(settings.get("min_user_chars", 800)))
        boot_max_chars = max(500, int(settings.get("session_boot_max_chars", 12000)))
        tier0_cap = max(0, int(settings.get("tier0_cap", 5)))
        ws_mems_cap = max(0, int(settings.get("ws_memories_cap", 4)))
        ws_arts_cap = max(0, int(settings.get("ws_artifacts_cap", 2)))

        db_path = cortex_dir / "cortex.db"
        conn = cortex_engine.init_cortex_db(cortex_dir, readonly=db_path.exists(), timeout=2.5)
        try:
            soul_p = cortex_dir / "SOUL.md"
            user_p = cortex_dir / "USER.md"
            soul_raw = cortex_runtime.sanitize_envelope_tags(soul_p.read_text(encoding="utf-8", errors="replace").strip()) if soul_p.exists() else ""
            user_raw = cortex_runtime.sanitize_envelope_tags(user_p.read_text(encoding="utf-8", errors="replace").strip()) if user_p.exists() else ""

            expiry_sql = "AND (valid_until IS NULL OR valid_until = '' OR date(valid_until) >= date('now'))"

            core_rows = []
            if tier0_cap > 0:
                core_rows = conn.execute(
                    f"""SELECT id, category, title, content, importance
                       FROM memories
                       WHERE superseded_by IS NULL {expiry_sql}
                         AND memory_tier = 'core'
                       ORDER BY importance DESC, pinned DESC, updated_at DESC
                       LIMIT ?""",
                    (tier0_cap,),
                ).fetchall()

            injected_mem_ids: Set[int] = {int(r["id"]) for r in core_rows}
            injected_art_ids: Set[int] = set()

            ws_mems: List[Dict[str, Any]] = []
            ws_arts: List[Dict[str, Any]] = []
            intents = []
            life_header, life_items = "", []

            if ws_name:
                if ws_mems_cap > 0:
                    pinned_ws_rows = conn.execute(
                        f"""SELECT id, category, memory_tier, title, content, tags, importance, pinned, workspace_hint
                            FROM memories
                            WHERE superseded_by IS NULL {expiry_sql}
                              AND memory_tier != 'core' AND pinned = 1 AND workspace_hint != ''
                            ORDER BY importance DESC, updated_at DESC""",
                    ).fetchall()
                    ws_aliases = settings.get("workspace_aliases")
                    for pm in pinned_ws_rows:
                        if len(ws_mems) >= ws_mems_cap:
                            break
                        pmd = dict(pm)
                        pm_ws = cortex_runtime.normalize_workspace_name(str(pmd.get("workspace_hint") or ""), ws_aliases)
                        pmid = int(pmd["id"])
                        if pm_ws == ws_name and pmid not in injected_mem_ids:
                            if cortex_runtime.is_memory_allowed_for_visibility(pmd, visibility, ws_name):
                                ws_mems.append(pmd)
                                injected_mem_ids.add(pmid)
                ws_query = ws_name.replace("-", " ").replace("_", " ")
                merged_hints = dict(cortex_engine.WORKSPACE_ENTITY_HINTS)
                merged_hints.update(settings.get("workspace_entity_hints") or {})
                ws_hints = merged_hints.get(ws_name.lower(), [])
                if ws_hints:
                    ws_query = f"{ws_query} {' '.join(ws_hints[:3])}"
                ws_rec = cortex_engine.unified_recall(
                    conn,
                    ws_query,
                    limit_memories=max(6, ws_mems_cap + 2),
                    limit_artifacts=max(3, ws_arts_cap + 1),
                    limit_edges=4,
                    limit_transcripts=0,
                    workspace_hint=ws_name,
                )
                for m in ws_rec.get("memories") or []:
                    mid = int(m["id"])
                    if not cortex_runtime.is_memory_allowed_for_visibility(m, visibility, ws_name):
                        continue
                    if mid not in injected_mem_ids and float(m.get("hybrid_score") or 0) >= 0.045:
                        ws_mems.append(m)
                        injected_mem_ids.add(mid)
                        if len(ws_mems) >= ws_mems_cap:
                            break
                for a in ws_rec.get("artifacts") or []:
                    if len(ws_arts) >= ws_arts_cap:
                        break
                    if not cortex_runtime.is_memory_allowed_for_visibility(a, visibility, ws_name):
                        continue
                    if float(a.get("rank") or 0.0) <= -5.5:
                        ws_arts.append(a)
                        injected_art_ids.add(int(a["id"]))
            elif visibility == "private":
                intents = conn.execute(
                    "SELECT id, title, directive, priority FROM standing_intents WHERE status = 'active' "
                    "ORDER BY priority DESC, id ASC LIMIT 5"
                ).fetchall()
                life_header, life_items = fetch_life_os_pulse(cortex_dir)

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

        # Last-Session Continuity for this workspace (if from a previous conversation)
        last_sess: Dict[str, Any] = {}
        welcome_back_msg = ""
        if ws_info.repo_id and settings.get("inject_last_session", True):
            cand = cortex_runtime.read_last_session(cortex_dir, ws_info.repo_id)
            if cand and cand.get("conversation_id") and cand.get("conversation_id") != conv_id and cand.get("ended_at"):
                last_sess = cand
                wb_hours = float(settings.get("welcome_back_hours", 6.0))
                if time.time() - float(cand["ended_at"]) >= wb_hours * 3600.0:
                    welcome_back_msg = f"welcome back — last session here {cortex_runtime.format_relative_age(float(cand['ended_at']))}"

        # Persist per-conversation atomic state (dedup + settled statusline counts)
        if conv_id:
            entry = cortex_runtime.load_conv_state(cortex_dir, conv_id)
            entry["injected_mem_ids"] = sorted(_safe_int_set(entry.get("injected_mem_ids")) | injected_mem_ids)
            entry["injected_art_ids"] = sorted(_safe_int_set(entry.get("injected_art_ids")) | injected_art_ids)
            entry["boot_loaded"] = len(core_rows) + len(ws_mems)
            entry["vault_memories"] = int(active_mem_cnt)
            entry["workspace"] = ws_name
            entry["visibility"] = visibility
            entry["status"] = "ready"
            cortex_runtime.save_conv_state(cortex_dir, conv_id, entry, prune=True)

        blocks: List[Dict[str, Any]] = []
        if soul_raw:
            blocks.append(
                {
                    "id": "SOUL.md",
                    "text": soul_raw,
                    "priority": 100,
                    "constitutional": True,
                    "max_chars": soul_cap,
                    "min_floor": min_soul,
                }
            )
        if user_raw:
            blocks.append(
                {
                    "id": "USER.md",
                    "text": user_raw,
                    "priority": 95,
                    "constitutional": True,
                    "max_chars": user_cap,
                    "min_floor": min_user,
                }
            )

        if core_rows:
            lines = ["## Tier-0 Cross-Cutting Mandates"]
            for m in core_rows:
                stitle = cortex_runtime.sanitize_injected_label(str(m["title"]))
                scontent = cortex_runtime.sanitize_injected_text(clean_snippet(m["content"], 340))
                lines.append(f"- [M#{m['id']}] **{stitle}**: {scontent}")
            blocks.append(
                {
                    "id": "tier0",
                    "text": "\n".join(lines),
                    "priority": 90,
                    "constitutional": True,
                    "max_chars": 0,
                    "min_floor": 240,
                }
            )

        if ws_name and (ws_mems or ws_arts or last_sess):
            safe_ws = cortex_runtime.sanitize_injected_label(ws_name)
            vis_tag = f" · visibility: {visibility}" if visibility == "public_repo" else ""
            lines = [f"## Workspace Context (`{safe_ws}`{vis_tag})"]
            if last_sess:
                age = cortex_runtime.format_relative_age(float(last_sess["ended_at"]))
                goal = cortex_runtime.sanitize_injected_text(clean_snippet(str(last_sess.get("last_goal") or ""), 150))
                arts = [cortex_runtime.sanitize_injected_label(str(x)) for x in (last_sess.get("artifacts_touched") or [])[:3]]
                art_tail = f" · Artifacts: {', '.join(arts)}" if arts else ""
                lines.append(f"- **Last Session ({age})**: {goal}{art_tail}")
            for m in ws_mems:
                stitle = cortex_runtime.sanitize_injected_label(str(m["title"]))
                scontent = cortex_runtime.sanitize_injected_text(clean_snippet(m["content"], 230))
                lines.append(f"- [M#{m['id']} {m['category']}] **{stitle}**: {scontent}")
            for a in ws_arts:
                stitle = cortex_runtime.sanitize_injected_label(str(a["title"]))
                sloc = cortex_runtime.sanitize_injected_label(str(a.get("mirror_path") or a["file_path"]))
                lines.append(f"- [Report `{a['doc_type']}` @ `{a['host']}`] **{stitle}** (`{sloc}`)")
            blocks.append({"id": "workspace", "text": "\n".join(lines), "priority": 60, "constitutional": False})

        if not ws_name and visibility == "private":
            if life_header:
                blocks.append(
                    {
                        "id": "life_os",
                        "text": "\n".join([cortex_runtime.sanitize_injected_text(life_header)] + life_items),
                        "priority": 50,
                        "constitutional": False,
                    }
                )
            if intents:
                lines = ["## Active Standing Intents ('Dots')"]
                for r in intents:
                    stitle = cortex_runtime.sanitize_injected_label(str(r["title"]))
                    sdir = cortex_runtime.sanitize_injected_text(clean_snippet(r["directive"], 280))
                    lines.append(f"- [#{r['id']} P{r['priority']}] **{stitle}**: {sdir}")
                blocks.append({"id": "intents", "text": "\n".join(lines), "priority": 40, "constitutional": False})
            if settings.get("show_recent_repos", True):
                rcap = max(0, int(settings.get("recent_repos_cap", 5)))
                recent_repos = cortex_runtime.list_recent_sessions(cortex_dir, limit=rcap, exclude_conv_id=conv_id)
                if recent_repos:
                    rlines = ["## Recently Active Repos"]
                    for rs in recent_repos:
                        rage = cortex_runtime.format_relative_age(float(rs["ended_at"]))
                        rws = cortex_runtime.sanitize_injected_label(str(rs["workspace"]))
                        rgoal = cortex_runtime.sanitize_injected_text(clean_snippet(str(rs.get("last_goal") or ""), 90))
                        rlines.append(f"- `{rws}` ({rage}): {rgoal}")
                    blocks.append({"id": "recent_repos", "text": "\n".join(rlines), "priority": 30, "constitutional": False})

        triage_cnt, triage_block, triage_notice = fetch_triage_queue_pulse(cortex_dir)
        if triage_cnt > 0 and triage_block:
            blocks.append(
                {
                    "id": "triage_queue",
                    "text": triage_block,
                    "priority": 55,
                    "constitutional": False,
                }
            )

        blocks.append(
            {
                "id": "footer",
                "text": (
                    f"_Cortex Vault: {active_mem_cnt} memories · {rel_cnt} KG links · {art_cnt} reports · {tx_cnt} indexed chats "
                    f"(call `cortex_recall` for deeper search)._"
                ),
                "priority": 10,
                "constitutional": False,
            }
        )

        budget_res = cortex_runtime.budget_session_context(blocks, global_max_chars=boot_max_chars)
        sections: List[str] = ["<cortex_memory_snapshot>"]
        for blk in budget_res["blocks"]:
            sections.append(blk["text"])
        sections.append("</cortex_memory_snapshot>")

        snapshot_text = "\n\n".join(sections)
        steps: List[Dict[str, Any]] = [
            {
                "systemMessage": {
                    "systemMessage": snapshot_text,
                }
            }
        ]

        if settings.get("emit_notices", True):
            est_tok = max(1, len(snapshot_text) // 4)
            parts: List[str] = []
            if ws_name:
                vis_note = f" [{visibility}]" if visibility == "public_repo" else ""
                parts.append(
                    f"{len(core_rows)} mandates + {len(ws_mems)} repo memories for **{ws_name}**{vis_note} (~{est_tok} tok)"
                )
            else:
                parts.append(f"{len(core_rows)} mandates loaded (~{est_tok} tok)")
            if welcome_back_msg:
                parts.append(welcome_back_msg)
            for warn in budget_res.get("warnings") or []:
                parts.append(f"⚠ {warn}")
            if budget_res.get("dropped_ids"):
                parts.append(f"⚠ budget dropped: {', '.join(budget_res['dropped_ids'])}")
            worker_err = cortex_runtime.read_worker_notice(cortex_dir, consume=True)
            if worker_err:
                parts.append(f"⚠ {worker_err}")
            if triage_notice:
                parts.append(triage_notice)
            nstep = cortex_runtime.notice_step(
                " · ".join(parts),
                title="◈ cortex",
                fmt=str(settings.get("notice_format") or "both"),
            )
            if nstep:
                steps.append(nstep)

        cortex_runtime.debug_log(
            settings,
            cortex_dir,
            "SessionStart",
            {
                "ws": ws_name,
                "repo_id": ws_info.repo_id,
                "visibility": visibility,
                "core": len(core_rows),
                "ws_mems": len(ws_mems),
                "trimmed": budget_res.get("trimmed_ids") or [],
                "dropped": budget_res.get("dropped_ids") or [],
                "est_tok": len(snapshot_text) // 4,
            },
        )
        cortex_runtime.write_hook_json({"injectSteps": steps})
    except Exception:
        cortex_runtime.write_hook_json({})


if __name__ == "__main__":
    main()
