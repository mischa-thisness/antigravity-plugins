#!/usr/bin/env python3
"""
Command Deck v3.0 — Transcript-Mined Auto-Routing Engine & Mechanical Regex Backtester.

Pure Python 3.9+ stdlib.
Scans recent Antigravity transcripts for 3 deterministic signals:
  1. missed_early_read  — User prompt had no `/skill` and no auto-route hit, yet agent read
                          `*/skills/<skill>/SKILL.md` within the first 2 tool calls.
  2. evicted_rescue     — User prompt triggered `atlas_find` or read an evicted/JIT SKILL.md.
  3. false_positive_hit — `auto_route_hits` fired with `followed_through = 0`.

Synthesizes candidate regex rules mechanically and runs a HARD backtest across the full
historical prompt corpus, rejecting any pattern with `historical_collisions > 1`.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402
import deck_files  # noqa: E402

_SKILL_PATH_RE = re.compile(r"[/\\]skills[/\\]([a-zA-Z0-9_-]+)[/\\]SKILL\.md\b")
_USER_REQ_RE = re.compile(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>")
_SLASH_RE = re.compile(r"(?:^|\s)/([a-z][a-z0-9_-]{1,32})\b")

_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "then", "have",
    "what", "your", "please", "just", "can", "you", "want", "need", "let", "about", "check",
    "make", "sure", "some", "more", "very", "also", "like", "know", "how", "why", "where",
    "would", "could", "should", "there", "their", "them", "they", "been", "being", "will",
    "does", "doing", "done", "really", "actually", "going", "look", "take", "give", "show",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_miner_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS route_mining_events (
            event_id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            signal_type TEXT NOT NULL,
            skill_name TEXT NOT NULL,
            utterance TEXT NOT NULL,
            conversation_id TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS route_proposals (
            proposal_id TEXT PRIMARY KEY,
            skill_name TEXT NOT NULL,
            patterns_json TEXT NOT NULL,
            examples_json TEXT NOT NULL,
            rationale TEXT NOT NULL,
            matched_positives INTEGER NOT NULL DEFAULT 0,
            historical_collisions INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )


def _extract_user_prompt(raw: str) -> str:
    m = _USER_REQ_RE.search(raw or "")
    txt = (m.group(1) if m else (raw or "")).strip()
    if len(txt) > 1200 or txt.startswith(("You are ", "# ", "## ", "```", "{")):
        return ""
    return agy_worker.scrub_pii(" ".join(txt.split()))[:280]


def _extract_bigrams(utterances: List[str]) -> List[Tuple[str, int]]:
    counts: Counter = Counter()
    for utt in utterances:
        toks = [t for t in re.findall(r"[a-z][a-z0-9_-]{2,}", utt.lower()) if t not in _STOP]
        seen_in_utt = set()
        for i in range(len(toks) - 1):
            bg = f"{toks[i]} {toks[i + 1]}"
            if bg not in seen_in_utt:
                seen_in_utt.add(bg)
                counts[bg] += 1
    return [(bg, c) for bg, c in counts.most_common(12) if c >= 2]


def backtest_pattern(
    pattern: str,
    positive_prompts: List[str],
    all_prompts: List[Tuple[str, str]],
    target_skill: str,
) -> Tuple[int, int]:
    """Backtest candidate regex against positive samples and all historical prompts (target_skill excluded from collisions)."""
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return 0, 999999
    pos_hits = sum(1 for p in positive_prompts if rx.search(p))
    collisions = 0
    for p_text, p_skill in all_prompts:
        if p_skill == target_skill:
            continue
        if rx.search(p_text):
            collisions += 1
    return pos_hits, collisions


def synthesize_backtested_patterns(
    skill_name: str,
    positive_prompts: List[str],
    all_prompts: List[Tuple[str, str]],
    *,
    max_collisions: int = 1,
) -> Tuple[List[str], int, int]:
    """Generate candidate patterns from missed utterances and keep ONLY patterns with historical_collisions <= max_collisions."""
    candidates: List[str] = []
    # 1. Explicit bigrams appearing >=2x in positive utterances
    for bg, _cnt in _extract_bigrams(positive_prompts):
        w1, w2 = bg.split(" ", 1)
        candidates.append(rf"\b{re.escape(w1)}\s+{re.escape(w2)}\b")
    # 2. Skill slug spaced phrase fallback
    spaced = skill_name.replace("-", r"[\s-]+")
    if len(skill_name) >= 5:
        candidates.append(rf"\b{spaced}\b")

    kept: List[str] = []
    best_pos = 0
    worst_coll = 0
    for pat in candidates:
        pos_hits, colls = backtest_pattern(pat, positive_prompts, all_prompts, skill_name)
        if pos_hits >= 2 and colls <= max_collisions:
            kept.append(pat)
            best_pos = max(best_pos, pos_hits)
            worst_coll = max(worst_coll, colls)
            if len(kept) >= 3:
                break
    return kept, best_pos, worst_coll


def run_deterministic_mining(
    *,
    db_path: Optional[Path] = None,
    brain_root: Optional[Path] = None,
    routes_cfg: Optional[dict] = None,
    max_files: int = 140,
    max_collisions: int = 1,
) -> Dict[str, Any]:
    """Scan local transcripts for the 3 routing signals and persist backtested proposals (collisions <= 1)."""
    dbp = db_path or analytics_mod.ANALYTICS_DB
    broot = brain_root or (analytics_mod.GEMINI_ROOT / "antigravity" / "brain")
    rcfg = routes_cfg if routes_cfg is not None else analytics_mod.load_auto_routes()

    routed_skills = {
        str(r.get("skill") or "").strip().lstrip("/").lower()
        for r in (rcfg.get("rules") or [])
        if r.get("enabled", True)
    }

    missed_by_skill: Dict[str, List[str]] = defaultdict(list)
    all_prompts: List[Tuple[str, str]] = []
    events_to_save: List[Tuple[str, str, str, str, str, str]] = []
    missed_count = 0
    evicted_count = 0

    tfiles: List[Tuple[float, Path]] = []
    if broot.is_dir():
        for fp in broot.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                tfiles.append((fp.stat().st_mtime, fp))
            except OSError:
                continue
    tfiles.sort(reverse=True)

    for _, fp in tfiles[:max_files]:
        cid = fp.parent.parent.parent.name
        try:
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        cur_prompt = ""
        cur_has_slash = False
        cur_matched_route = False
        tool_idx = 0
        saw_atlas_find = False

        for raw in lines:
            if '"USER_INPUT"' not in raw and '"tool_calls"' not in raw and '"TOOL_CALL"' not in raw:
                continue
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            otype = obj.get("type")
            if otype == "USER_INPUT" and obj.get("source") == "USER_EXPLICIT":
                txt = _extract_user_prompt(str(obj.get("content") or ""))
                cur_prompt = txt
                cur_has_slash = bool(_SLASH_RE.search(txt))
                cur_matched_route = bool(analytics_mod.match_auto_routes(txt, config=rcfg)) if txt else False
                tool_idx = 0
                saw_atlas_find = False
                if txt:
                    all_prompts.append((txt, ""))
                continue
            # Current transcripts nest calls in PLANNER_RESPONSE.tool_calls; older ones write one TOOL_CALL row each.
            for call in obj.get("tool_calls") or ([obj] if otype == "TOOL_CALL" else []):
                if not cur_prompt:
                    break
                if not isinstance(call, dict):
                    continue
                tool_idx += 1
                tname = str(call.get("name") or call.get("tool") or "")
                args_str = json.dumps(call.get("arguments") or call.get("args") or "", ensure_ascii=False)
                if "atlas_find" in tname:
                    saw_atlas_find = True
                m_sk = _SKILL_PATH_RE.search(args_str)
                if m_sk:
                    sk = m_sk.group(1).lower()
                    # Associate latest prompt in all_prompts with this skill so backtester doesn't count it as collision
                    if all_prompts and all_prompts[-1][0] == cur_prompt:
                        all_prompts[-1] = (cur_prompt, sk)
                    if not cur_has_slash and not cur_matched_route and tool_idx <= 2:
                        sig_type = "evicted_rescue" if saw_atlas_find else "missed_early_read"
                        if sig_type == "evicted_rescue":
                            evicted_count += 1
                        else:
                            missed_count += 1
                        missed_by_skill[sk].append(cur_prompt)
                        eid = hashlib.sha256(f"{cid}|{sig_type}|{sk}|{cur_prompt}".encode("utf-8")).hexdigest()[:16]
                        events_to_save.append((eid, _now_iso(), sig_type, sk, cur_prompt, cid))
                    cur_prompt = ""  # count once per turn

    deck_files.prepare_private_db(dbp)
    conn = sqlite3.connect(str(dbp))
    try:
        ensure_miner_tables(conn)
        for ev in events_to_save:
            conn.execute(
                "INSERT OR IGNORE INTO route_mining_events (event_id, ts, signal_type, skill_name, utterance, conversation_id) VALUES (?, ?, ?, ?, ?, ?)",
                ev,
            )

        # Signal 3: False-positive hits from auto_route_hits (followed_through = 0)
        false_positives = 0
        try:
            row = conn.execute("SELECT COUNT(*) FROM auto_route_hits WHERE followed_through = 0").fetchone()
            false_positives = int(row[0] or 0) if row else 0
        except sqlite3.OperationalError:
            false_positives = 0

        # Synthesize + mechanically backtest proposals for unrouted skills with >= 2 missed early reads
        now = _now_iso()
        for sk, pos_utts in sorted(missed_by_skill.items(), key=lambda kv: -len(kv[1])):
            if sk in routed_skills or len(pos_utts) < 2:
                continue
            pats, pos_hits, colls = synthesize_backtested_patterns(sk, pos_utts, all_prompts, max_collisions=max_collisions)
            if not pats or colls > max_collisions:
                continue
            pid = f"prop-{sk}"
            existing = conn.execute("SELECT status FROM route_proposals WHERE proposal_id = ?", (pid,)).fetchone()
            if existing and existing[0] in ("accepted", "dismissed"):
                continue
            examples = list(dict.fromkeys(pos_utts))[:3]
            rationale = f"Mined {len(pos_utts)} missed early SKILL.md read(s); backtested on {len(all_prompts)} historical prompts with {colls} collision(s)."
            conn.execute(
                """
                INSERT INTO route_proposals (proposal_id, skill_name, patterns_json, examples_json, rationale, matched_positives, historical_collisions, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                ON CONFLICT(proposal_id) DO UPDATE SET
                    patterns_json=excluded.patterns_json,
                    examples_json=excluded.examples_json,
                    rationale=excluded.rationale,
                    matched_positives=excluded.matched_positives,
                    historical_collisions=excluded.historical_collisions,
                    updated_at=excluded.updated_at
                """,
                (pid, sk, json.dumps(pats), json.dumps(examples), rationale, pos_hits, colls, now, now),
            )
        conn.commit()
    finally:
        conn.close()

    state = load_cached_miner_state(db_path=dbp)
    state["summary"]["promptsScanned"] = len(all_prompts)
    state["summary"]["missedEarlyReads"] = missed_count
    state["summary"]["evictedRescues"] = evicted_count
    state["summary"]["falsePositives"] = false_positives
    return state


def load_cached_miner_state(db_path: Optional[Path] = None) -> Dict[str, Any]:
    dbp = db_path or analytics_mod.ANALYTICS_DB
    if not dbp.is_file():
        return {"summary": {"missedEarlyReads": 0, "evictedRescues": 0, "falsePositives": 0, "promptsScanned": 0}, "proposals": []}
    try:
        conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
    except Exception:
        return {"summary": {"missedEarlyReads": 0, "evictedRescues": 0, "falsePositives": 0, "promptsScanned": 0}, "proposals": []}
    try:
        proposals: List[Dict[str, Any]] = []
        try:
            for row in conn.execute(
                "SELECT proposal_id, skill_name, patterns_json, examples_json, rationale, matched_positives, historical_collisions, status, updated_at "
                "FROM route_proposals WHERE status = 'pending' ORDER BY matched_positives DESC, skill_name ASC LIMIT 20"
            ).fetchall():
                proposals.append({
                    "proposal_id": row[0],
                    "skill_name": row[1],
                    "patterns": json.loads(row[2] or "[]"),
                    "examples": json.loads(row[3] or "[]"),
                    "rationale": row[4] or "",
                    "matched_positives": int(row[5] or 0),
                    "historical_collisions": int(row[6] or 0),
                    "status": row[7] or "pending",
                    "updated_at": row[8] or "",
                })
        except sqlite3.OperationalError:
            proposals = []

        counts = {"missed_early_read": 0, "evicted_rescue": 0}
        try:
            for sig, cnt in conn.execute("SELECT signal_type, COUNT(*) FROM route_mining_events GROUP BY signal_type").fetchall():
                counts[str(sig)] = int(cnt or 0)
        except sqlite3.OperationalError:
            pass

        fp_cnt = 0
        try:
            row = conn.execute("SELECT COUNT(*) FROM auto_route_hits WHERE followed_through = 0").fetchone()
            fp_cnt = int(row[0] or 0) if row else 0
        except sqlite3.OperationalError:
            pass

        return {
            "summary": {
                "missedEarlyReads": counts.get("missed_early_read", 0),
                "evictedRescues": counts.get("evicted_rescue", 0),
                "falsePositives": fp_cnt,
                "pendingProposals": len(proposals),
            },
            "proposals": proposals,
        }
    finally:
        conn.close()


def accept_proposal(proposal_id: str, *, db_path: Optional[Path] = None, routes_path: Optional[Path] = None) -> Dict[str, Any]:
    dbp = db_path or analytics_mod.ANALYTICS_DB
    pid = str(proposal_id or "").strip()
    if not pid or not dbp.is_file():
        return {"ok": False, "error": f"Proposal '{pid}' not found."}
    conn = sqlite3.connect(str(dbp))
    try:
        ensure_miner_tables(conn)
        row = conn.execute(
            "SELECT skill_name, patterns_json, examples_json, rationale FROM route_proposals WHERE proposal_id = ?",
            (pid,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"Proposal '{pid}' not found."}
        skill_name = str(row[0])
        patterns = json.loads(row[1] or "[]")
        examples = json.loads(row[2] or "[]")
        rationale = str(row[3] or "")

        cfg = analytics_mod.load_auto_routes()
        rules = cfg.setdefault("rules", [])
        rule_id = f"mined-{skill_name}"
        new_rule = {
            "id": rule_id,
            "skill": skill_name,
            "label": f"Mined Auto-Route -> /{skill_name}",
            "enabled": True,
            "max_prompt_chars": 360,
            "patterns": patterns,
            "examples": examples,
            "notes": rationale,
        }
        rules = [r for r in rules if r.get("id") != rule_id]
        rules.insert(0, new_rule)
        cfg["rules"] = rules
        if routes_path is None:
            analytics_mod.save_auto_routes(cfg)
        else:
            routes_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        conn.execute("UPDATE route_proposals SET status = 'accepted', updated_at = ? WHERE proposal_id = ?", (_now_iso(), pid))
        conn.commit()
        return {"ok": True, "proposal_id": pid, "rule": new_rule, "autoRoutes": cfg}
    finally:
        conn.close()


def dismiss_proposal(proposal_id: str, *, db_path: Optional[Path] = None) -> Dict[str, Any]:
    dbp = db_path or analytics_mod.ANALYTICS_DB
    pid = str(proposal_id or "").strip()
    if not pid or not dbp.is_file():
        return {"ok": False, "error": f"Proposal '{pid}' not found."}
    conn = sqlite3.connect(str(dbp))
    try:
        ensure_miner_tables(conn)
        cur = conn.execute("UPDATE route_proposals SET status = 'dismissed', updated_at = ? WHERE proposal_id = ?", (_now_iso(), pid))
        conn.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": f"Proposal '{pid}' not found."}
        return {"ok": True, "proposal_id": pid, "dismissed": True}
    finally:
        conn.close()
