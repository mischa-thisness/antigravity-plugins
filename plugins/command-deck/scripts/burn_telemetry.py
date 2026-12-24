#!/usr/bin/env python3
"""
Command Deck Token Burn Telemetry & Cross-Host Peer Mesh Sync Engine.

- Incrementally indexes exact per-LLM-call token counters (`input_tokens`,
  `cache_read_tokens`, `output_tokens`, `model`, `tool_calls`, `created_at`)
  from Antigravity JSONL transcripts across all surfaces (`app`, `cli`, `ide`).
- Tracks both `PLANNER_RESPONSE` agent turns and `CHECKPOINT` context-compaction
  calls using a dedicated byte-offset watermark table (`token_indexed_files`)
  inside `~/.config/command-deck/analytics.db` (~0.35s cold backfill, <10ms warm).
- Enriches sessions with titles, clean project/workspace slugs, parent/subagent
  trees, agent types, workload categories, Turn-1 cold-start context overhead,
  and Peak Context Depth.
- Supports lossless bidirectional Peer Mesh sync (gzip + base64 over Tailscale
  HTTPS `:8443`) deduplicating by `(conversation_id, step_index, step_type)`.

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import re
import socket
import sqlite3
import ssl
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import deck_files

GEMINI_ROOT = Path(os.path.expanduser("~/.gemini"))
DATA_DIR = Path(os.environ.get("COMMAND_DECK_DATA_DIR", os.path.expanduser("~/.config/command-deck")))
ANALYTICS_DB = DATA_DIR / "analytics.db"

MESH_DIR = Path(os.environ.get("ANTIGRAVITY_MESH_DIR", os.path.expanduser("~/.config/antigravity-mesh")))
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"

SURFACE_ROOTS: List[Tuple[str, Path]] = [
    ("app", GEMINI_ROOT / "antigravity"),
    ("cli", GEMINI_ROOT / "antigravity-cli"),
    ("ide", GEMINI_ROOT / "antigravity-ide"),
]

# Reference public API pricing ($ per 1M tokens) strictly for informational
# "subscription value equivalent" estimates. Actual usage is covered by plan quota.
MODEL_PRICE_PER_1M: Dict[str, Tuple[float, float, float]] = {
    # (fresh_input, cache_read, output)
    "neon": (2.50, 0.25, 15.00),
    "helium": (1.00, 0.10, 6.00),
    "carbon": (2.00, 0.20, 12.00),
    "hydrogen": (0.50, 0.05, 3.00),
    "flash": (0.30, 0.03, 2.50),
    "pro": (1.25, 0.125, 10.00),
    "claude": (3.00, 0.30, 15.00),
    "gpt": (2.50, 0.25, 10.00),
    "checkpoint": (0.50, 0.05, 3.00),
    "default": (1.25, 0.125, 10.00),
}

HOST_ALIASES: Dict[str, str] = {
    "linux-arm-host": "linux-arm-host",
    "linux-x86-host": "linux-x86-host",
}


def canonicalize_host(host: str) -> str:
    h = (host or "").strip()
    if not h:
        return ""
    return HOST_ALIASES.get(h.lower(), h)


def _host_filter_variants(host: str) -> List[str]:
    canon = canonicalize_host(host)
    variants = [canon]
    for alias, target in HOST_ALIASES.items():
        if target == canon and alias not in variants:
            variants.append(alias)
    return variants

_USER_REQ_RE = re.compile(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>")
_CLEAN_WS_RE = re.compile(r"\s+")

CONTEXT_BUCKETS: List[Tuple[str, int, int]] = [
    ("<32K", 0, 32_000),
    ("32K-64K", 32_000, 64_000),
    ("64K-128K", 64_000, 128_000),
    ("128K-256K", 128_000, 256_000),
    ("256K-512K", 256_000, 512_000),
    ("512K+", 512_000, 10**12),
]

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def get_host_name() -> str:
    try:
        if PEERS_FILE.is_file():
            data = json.loads(PEERS_FILE.read_text(encoding="utf-8", errors="replace"))
            self_name = str(data.get("self") or "").strip()
            if self_name:
                return canonicalize_host(self_name)
    except Exception:
        pass
    return canonicalize_host(socket.gethostname().split(".")[0].lower())


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _to_local_dt(ts: str) -> Optional[datetime]:
    dt = _parse_iso_utc(ts)
    if dt is None:
        return None
    try:
        return dt.astimezone()
    except Exception:
        return dt


def format_model_label(model_id: str) -> str:
    m = (model_id or "").strip()
    if not m or m.lower() in ("unknown", "checkpoint"):
        return "Compaction Checkpoint"
    low = m.lower()
    if low == "gemini-4-neon-xhigh":
        return "Gemini 4 Neon (XHigh)"
    if low == "gemini-4-neon-high":
        return "Gemini 4 Neon (High)"
    if low == "gemini-4-neon-medium":
        return "Gemini 4 Neon (Medium)"
    if low == "gemini-4-neon-low":
        return "Gemini 4 Neon (Low)"
    if low == "gemini-4-carbon-high":
        return "Gemini 4 Carbon (High)"
    if low == "gemini-4-hydrogen-tiered-high":
        return "Gemini 4 Hydrogen (Tiered High)"
    if low.startswith("gemini-"):
        parts = m.split("-")
        # Pretty-print e.g. gemini-3.8-flash-low -> Gemini 3.8 Flash (Low)
        tiers = {"xhigh": "XHigh", "high": "High", "medium": "Medium", "low": "Low", "max": "Max"}
        suffix = ""
        if len(parts) >= 3 and parts[-1].lower() in tiers:
            suffix = f" ({tiers[parts[-1].lower()]})"
            parts = parts[:-1]
        base = " ".join(p.capitalize() if not p[0].isdigit() else p for p in parts if p)
        return f"{base}{suffix}"
    return m


def _estimate_api_usd(model_id: str, inp: int, cache: int, out: int) -> float:
    low = (model_id or "").lower()
    rates = MODEL_PRICE_PER_1M["default"]
    for key in ("neon", "helium", "carbon", "hydrogen", "flash", "pro", "claude", "gpt", "checkpoint"):
        if key in low:
            rates = MODEL_PRICE_PER_1M[key]
            break
    r_in, r_cache, r_out = rates
    return (inp * r_in + cache * r_cache + out * r_out) / 1_000_000.0


def _percentile(sorted_vals: List[int], p: float) -> int:
    if not sorted_vals:
        return 0
    if len(sorted_vals) == 1:
        return int(sorted_vals[0])
    idx = min(len(sorted_vals) - 1, max(0, int(round((len(sorted_vals) - 1) * p))))
    return int(sorted_vals[idx])


def _extract_workspace_slug(raw_uris: str) -> str:
    if not raw_uris:
        return ""
    uri = ""
    try:
        parsed = json.loads(raw_uris)
        if isinstance(parsed, list) and parsed:
            uri = str(parsed[0] or "")
        elif isinstance(parsed, str):
            uri = parsed
    except Exception:
        uri = str(raw_uris)
    if not uri:
        return ""
    u = urllib.parse.unquote(uri).replace("\\", "/").strip()
    if u.startswith("file:///"):
        u = u[8:]
    elif u.startswith("file://"):
        u = u[7:]
    u = u.rstrip("/")
    if not u:
        return ""
    # Strip drive prefix e.g. C:/
    parts = [p for p in u.split("/") if p and not re.match(r"^[A-Za-z]:$", p)]
    if not parts:
        return ""
    # Normalize home directory (/Users/<user>, /home/<user>) cleanly to "~"
    if len(parts) == 2 and parts[0].lower() in ("users", "home"):
        return "~"
    # If inside .../worktrees/<repo>/<worktree>, attribute to <repo>
    low_parts = [p.lower() for p in parts]
    if "worktrees" in low_parts:
        wi = low_parts.index("worktrees")
        if wi + 1 < len(parts):
            return parts[wi + 1]
    # Unify generic container folders (e.g. macOS ~/projects vs Windows ~/Projects)
    leaf = parts[-1]
    if leaf.lower() == "projects":
        return "~/Projects"
    if leaf.lower() in ("repos", "code", "workspace", "scratch"):
        return f"~/{leaf.lower()}"
    return leaf


def _clean_prompt_preview(raw_content: Any) -> str:
    if isinstance(raw_content, str):
        txt = raw_content
    else:
        try:
            txt = json.dumps(raw_content, ensure_ascii=False)
        except Exception:
            txt = str(raw_content or "")
    m = _USER_REQ_RE.search(txt)
    if m:
        txt = m.group(1)
    # Strip injected metadata / system headers
    txt = re.sub(r"<[A-Z_]+>[\s\S]*?</[A-Z_]+>", " ", txt)
    txt = _CLEAN_WS_RE.sub(" ", txt).strip()
    return txt[:220]


def _classify_session(
    cid: str,
    first_prompt: str,
    title: str,
    surface: str,
    agent_name: str,
    life_runs: Dict[str, dict],
    bridge_jobs: Dict[str, dict],
) -> str:
    fp = (first_prompt or "").lower()
    tl = (title or "").lower()
    if cid in life_runs:
        slug = str(life_runs[cid].get("action_slug") or "")
        if slug == "__inbox_clean__":
            return "Inbox Cleaner"
        if slug == "__full_sync__":
            return "Scheduled Automation"
        return "Life OS Autopilot"
    if cid in bridge_jobs:
        return "Grok Bot Bridge"
    if any(k in fp for k in ("scheduled auto-clean pass", "ai deep inbox zero", "inbox zero sweep", "life_cleaner")):
        return "Inbox Cleaner"
    if any(k in fp or k in tl for k in ("nightly cortex digest", "cortex_digest_scan", "scheduled automation", "weekly audit", "weekly evolve", "weekly privacy", "home network audit", "morning sovereign brief", "pulse_delta_brief", "weekly windows", "weekly macos")):
        return "Scheduled Automation"
    if any(k in fp for k in ("life os action item", "continuing work on life os", "life_action_complete")):
        return "Life OS Autopilot"
    if surface == "cli":
        return "Headless CLI"
    return "Interactive Chat"


def ensure_token_db(db_path: Path = ANALYTICS_DB) -> sqlite3.Connection:
    deck_files.prepare_private_db(db_path)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS token_indexed_files (
            file_path TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            host TEXT NOT NULL,
            surface TEXT NOT NULL DEFAULT 'app',
            mtime_ns INTEGER NOT NULL DEFAULT 0,
            file_size INTEGER NOT NULL DEFAULT 0,
            byte_offset INTEGER NOT NULL DEFAULT 0,
            first_prompt TEXT NOT NULL DEFAULT '',
            turn1_tokens INTEGER NOT NULL DEFAULT 0,
            peak_context_tokens INTEGER NOT NULL DEFAULT 0,
            first_ts TEXT NOT NULL DEFAULT '',
            last_ts TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS token_events (
            conversation_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            step_type TEXT NOT NULL DEFAULT 'PLANNER_RESPONSE',
            host TEXT NOT NULL DEFAULT '',
            surface TEXT NOT NULL DEFAULT 'app',
            model TEXT NOT NULL DEFAULT 'unknown',
            input_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            tool_calls_count INTEGER NOT NULL DEFAULT 0,
            ts TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (conversation_id, step_index, step_type)
        );

        CREATE INDEX IF NOT EXISTS idx_tok_ts ON token_events(ts);
        CREATE INDEX IF NOT EXISTS idx_tok_host ON token_events(host);
        CREATE INDEX IF NOT EXISTS idx_tok_model ON token_events(model);
        CREATE INDEX IF NOT EXISTS idx_tok_conv ON token_events(conversation_id);

        CREATE TABLE IF NOT EXISTS token_sessions (
            conversation_id TEXT PRIMARY KEY,
            host TEXT NOT NULL DEFAULT '',
            surface TEXT NOT NULL DEFAULT 'app',
            title TEXT NOT NULL DEFAULT '',
            workspace TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'Interactive Chat',
            parent_conversation_id TEXT NOT NULL DEFAULT '',
            nesting_depth INTEGER NOT NULL DEFAULT 0,
            agent_name TEXT NOT NULL DEFAULT '',
            turn1_tokens INTEGER NOT NULL DEFAULT 0,
            peak_context_tokens INTEGER NOT NULL DEFAULT 0,
            first_ts TEXT NOT NULL DEFAULT '',
            last_ts TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_toksess_host ON token_sessions(host);
        CREATE INDEX IF NOT EXISTS idx_toksess_parent ON token_sessions(parent_conversation_id);

        CREATE TABLE IF NOT EXISTS token_peer_sync_meta (
            peer TEXT PRIMARY KEY,
            last_sync_at TEXT NOT NULL DEFAULT '',
            imported_events INTEGER NOT NULL DEFAULT 0,
            exported_events INTEGER NOT NULL DEFAULT 0,
            imported_sessions INTEGER NOT NULL DEFAULT 0,
            last_remote_ts TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ok',
            error TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    return conn


def _load_external_session_meta() -> Tuple[Dict[str, dict], Dict[str, dict], Dict[str, dict]]:
    """Load local conversation_summaries, Life OS agent_runs, and bridge jobs (read-only, best-effort)."""
    cs_map: Dict[str, dict] = {}
    for surface, root in SURFACE_ROOTS:
        cs_db = root / "conversation_summaries.db"
        if not cs_db.is_file():
            continue
        try:
            con = sqlite3.connect(f"file:{cs_db}?mode=ro", uri=True, timeout=3.0)
            con.row_factory = sqlite3.Row
            cols = {r[1] for r in con.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
            sel_cols = [
                "conversation_id",
                "title" if "title" in cols else "'' AS title",
                "workspace_uris" if "workspace_uris" in cols else "'' AS workspace_uris",
                "parent_conversation_id" if "parent_conversation_id" in cols else "'' AS parent_conversation_id",
                "nesting_depth" if "nesting_depth" in cols else "0 AS nesting_depth",
                "agent_name" if "agent_name" in cols else "'' AS agent_name",
            ]
            for r in con.execute(f"SELECT {', '.join(sel_cols)} FROM conversation_summaries"):
                cid = str(r["conversation_id"] or "")
                if not cid:
                    continue
                cur = cs_map.get(cid)
                entry = {
                    "title": str(r["title"] or "").strip(),
                    "workspace": _extract_workspace_slug(str(r["workspace_uris"] or "")),
                    "parent": str(r["parent_conversation_id"] or "").strip(),
                    "depth": int(r["nesting_depth"] or 0),
                    "agent_name": str(r["agent_name"] or "").strip(),
                }
                if cur is None:
                    cs_map[cid] = entry
                else:
                    # Merge non-empty fields
                    for k in ("title", "workspace", "parent", "agent_name"):
                        if not cur[k] and entry[k]:
                            cur[k] = entry[k]
                    if entry["depth"] > cur["depth"]:
                        cur["depth"] = entry["depth"]
            con.close()
        except Exception:
            pass

    life_runs: Dict[str, dict] = {}
    life_db = GEMINI_ROOT / "cortex" / "life_os.db"
    if life_db.is_file():
        try:
            con = sqlite3.connect(f"file:{life_db}?mode=ro", uri=True, timeout=2.0)
            con.row_factory = sqlite3.Row
            for r in con.execute("SELECT conversation_id, action_slug, action_title FROM agent_runs WHERE conversation_id != ''"):
                life_runs[str(r["conversation_id"])] = dict(r)
            con.close()
        except Exception:
            pass

    bridge_jobs: Dict[str, dict] = {}
    b_db = Path(os.path.expanduser("~/.config/antigravity-bridge/jobs.db"))
    if b_db.is_file():
        try:
            con = sqlite3.connect(f"file:{b_db}?mode=ro", uri=True, timeout=2.0)
            con.row_factory = sqlite3.Row
            for r in con.execute("SELECT conversation_id, kind, skill FROM jobs WHERE conversation_id != ''"):
                bridge_jobs[str(r["conversation_id"])] = dict(r)
            con.close()
        except Exception:
            pass

    return cs_map, life_runs, bridge_jobs


def index_local_token_usage(db_path: Path = ANALYTICS_DB, force_reindex: bool = False) -> dict:
    """Incrementally scan local Antigravity JSONL transcripts into token_events + token_sessions."""
    t0 = time.perf_counter()
    host = get_host_name()
    conn = ensure_token_db(db_path)

    if force_reindex:
        conn.execute("DELETE FROM token_indexed_files WHERE host = ?", (host,))
        conn.commit()

    existing_rows = {
        r["file_path"]: dict(r)
        for r in conn.execute("SELECT * FROM token_indexed_files WHERE host = ?", (host,)).fetchall()
    }

    files_checked = 0
    files_updated = 0
    events_added = 0
    now_iso = _utc_now_iso()
    touched_cids: Dict[str, dict] = {}
    cs_map: Optional[Dict[str, dict]] = None
    life_runs: Dict[str, dict] = {}
    bridge_jobs: Dict[str, dict] = {}

    for surface, root in SURFACE_ROOTS:
        brain_dir = root / "brain"
        if not brain_dir.is_dir():
            continue
        for tf in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
            files_checked += 1
            try:
                st = tf.stat()
            except OSError:
                continue
            fpath = str(tf)
            fsize = st.st_size
            fmtime = st.st_mtime_ns
            conv_id = tf.parent.parent.parent.name

            prev = existing_rows.get(fpath)
            if prev and prev["file_size"] == fsize and prev["mtime_ns"] == fmtime:
                continue

            if prev and fsize >= prev["file_size"] and prev["byte_offset"] <= fsize:
                offset = int(prev["byte_offset"])
                first_prompt = str(prev["first_prompt"] or "")
                turn1_tok = int(prev["turn1_tokens"] or 0)
                peak_ctx = int(prev["peak_context_tokens"] or 0)
                first_ts = str(prev["first_ts"] or "")
                last_ts = str(prev["last_ts"] or "")
            else:
                offset = 0
                first_prompt = ""
                turn1_tok = 0
                peak_ctx = 0
                first_ts = ""
                last_ts = ""
                if prev:
                    conn.execute(
                        "DELETE FROM token_events WHERE conversation_id = ? AND host = ? AND surface = ?",
                        (conv_id, host, surface),
                    )

            batch: List[Tuple[str, int, str, str, str, str, int, int, int, int, str]] = []
            new_offset = offset

            try:
                with tf.open("rb") as f:
                    if offset:
                        f.seek(offset)
                    while True:
                        raw = f.readline()
                        if not raw:
                            break
                        if not raw.endswith(b"\n"):
                            break
                        new_offset += len(raw)

                        has_planner = b'"PLANNER_RESPONSE"' in raw
                        has_cp = (not has_planner) and (b'"CHECKPOINT"' in raw)
                        need_prompt = (not first_prompt) and (not has_planner) and (not has_cp) and (b'"USER_INPUT"' in raw)

                        if not (has_planner or has_cp or need_prompt):
                            continue

                        try:
                            obj = json.loads(raw)
                        except Exception:
                            continue

                        tp = str(obj.get("type") or "")
                        ts = str(obj.get("created_at") or "")
                        if ts:
                            if not first_ts:
                                first_ts = ts
                            last_ts = ts

                        if tp == "USER_INPUT" and not first_prompt:
                            first_prompt = _clean_prompt_preview(obj.get("content"))
                            continue

                        if tp in ("PLANNER_RESPONSE", "CHECKPOINT"):
                            inp = int(obj.get("input_tokens") or 0)
                            cache = int(obj.get("cache_read_tokens") or 0)
                            out = int(obj.get("output_tokens") or 0)
                            if inp == 0 and cache == 0 and out == 0:
                                continue
                            step_idx = int(obj.get("step_index", 0) or 0)
                            raw_model = str(obj.get("model") or "").strip()
                            if not raw_model:
                                raw_model = "checkpoint" if tp == "CHECKPOINT" else "unknown"
                            tcs = obj.get("tool_calls")
                            tc_cnt = len(tcs) if isinstance(tcs, list) else 0
                            ctx = inp + cache
                            if turn1_tok == 0 and tp == "PLANNER_RESPONSE" and ctx > 0:
                                turn1_tok = ctx
                            if ctx > peak_ctx:
                                peak_ctx = ctx
                            batch.append((conv_id, step_idx, tp, host, surface, raw_model, inp, cache, out, tc_cnt, ts))
            except OSError:
                continue

            if batch:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO token_events
                        (conversation_id, step_index, step_type, host, surface, model,
                         input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch,
                )
                events_added += len(batch)

            conn.execute(
                """
                INSERT INTO token_indexed_files
                    (file_path, conversation_id, host, surface, mtime_ns, file_size, byte_offset,
                     first_prompt, turn1_tokens, peak_context_tokens, first_ts, last_ts, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    mtime_ns = excluded.mtime_ns,
                    file_size = excluded.file_size,
                    byte_offset = excluded.byte_offset,
                    first_prompt = CASE WHEN token_indexed_files.first_prompt = '' THEN excluded.first_prompt ELSE token_indexed_files.first_prompt END,
                    turn1_tokens = CASE WHEN token_indexed_files.turn1_tokens = 0 THEN excluded.turn1_tokens ELSE token_indexed_files.turn1_tokens END,
                    peak_context_tokens = MAX(token_indexed_files.peak_context_tokens, excluded.peak_context_tokens),
                    first_ts = CASE WHEN token_indexed_files.first_ts = '' THEN excluded.first_ts ELSE token_indexed_files.first_ts END,
                    last_ts = CASE WHEN excluded.last_ts != '' THEN excluded.last_ts ELSE token_indexed_files.last_ts END,
                    updated_at = excluded.updated_at
                """,
                (
                    fpath,
                    conv_id,
                    host,
                    surface,
                    fmtime,
                    fsize,
                    new_offset,
                    first_prompt,
                    turn1_tok,
                    peak_ctx,
                    first_ts,
                    last_ts,
                    now_iso,
                ),
            )
            touched_cids[conv_id] = {
                "surface": surface,
                "first_prompt": first_prompt,
                "turn1_tokens": turn1_tok,
                "peak_context_tokens": peak_ctx,
                "first_ts": first_ts,
                "last_ts": last_ts,
            }
            files_updated += 1

    # Refresh session metadata only when files changed, force_reindex, or unindexed sessions exist
    session_upserts = []
    if touched_cids or force_reindex:
        cs_map, life_runs, bridge_jobs = _load_external_session_meta()
        existing_sessions = {
            r["conversation_id"]: dict(r)
            for r in conn.execute("SELECT * FROM token_sessions WHERE host = ?", (host,)).fetchall()
        }
        all_local_idx = {
            r["conversation_id"]: dict(r)
            for r in conn.execute("SELECT * FROM token_indexed_files WHERE host = ?", (host,)).fetchall()
        }

        for cid, idx_row in all_local_idx.items():
            cs = cs_map.get(cid, {})
            prev_s = existing_sessions.get(cid)
            needs_update = (
                cid in touched_cids
                or prev_s is None
                or (not prev_s.get("title") and cs.get("title"))
                or (not prev_s.get("workspace") and cs.get("workspace"))
                or (not prev_s.get("parent_conversation_id") and cs.get("parent"))
                or (not prev_s.get("agent_name") and cs.get("agent_name"))
            )
            if not needs_update:
                continue

            fp = str(idx_row.get("first_prompt") or "")
            title = cs.get("title") or (prev_s.get("title") if prev_s else "") or ""
            if not title and cid in life_runs and life_runs[cid].get("action_title"):
                title = str(life_runs[cid]["action_title"])
            if not title and fp:
                title = fp[:84]
            prev_ws = (prev_s.get("workspace") if prev_s else "") or ""
            if prev_ws == "file:":
                prev_ws = ""
            workspace = cs.get("workspace") or prev_ws
            parent = cs.get("parent") or (prev_s.get("parent_conversation_id") if prev_s else "") or ""
            depth = max(int(cs.get("depth") or 0), int(prev_s.get("nesting_depth") or 0) if prev_s else 0)
            if parent and depth == 0:
                depth = 1
            agent_name = cs.get("agent_name") or (prev_s.get("agent_name") if prev_s else "") or ""
            surface = str(idx_row.get("surface") or "app")

            cat = _classify_session(cid, fp, title, surface, agent_name, life_runs, bridge_jobs)
            if parent or depth > 0 or agent_name:
                cat = "Subagent Delegation"

            session_upserts.append(
                (
                    cid,
                    host,
                    surface,
                    title[:180],
                    workspace[:120],
                    cat,
                    parent,
                    depth,
                    agent_name[:80],
                    int(idx_row.get("turn1_tokens") or 0),
                    int(idx_row.get("peak_context_tokens") or 0),
                    str(idx_row.get("first_ts") or ""),
                    str(idx_row.get("last_ts") or ""),
                    now_iso,
                )
            )

    if session_upserts:
        conn.executemany(
            """
            INSERT INTO token_sessions
                (conversation_id, host, surface, title, workspace, category,
                 parent_conversation_id, nesting_depth, agent_name,
                 turn1_tokens, peak_context_tokens, first_ts, last_ts, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                host = CASE WHEN token_sessions.host = '' THEN excluded.host ELSE token_sessions.host END,
                surface = excluded.surface,
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE token_sessions.title END,
                workspace = CASE WHEN excluded.workspace != '' OR token_sessions.workspace = 'file:' THEN excluded.workspace ELSE token_sessions.workspace END,
                category = excluded.category,
                parent_conversation_id = CASE WHEN excluded.parent_conversation_id != '' THEN excluded.parent_conversation_id ELSE token_sessions.parent_conversation_id END,
                nesting_depth = MAX(token_sessions.nesting_depth, excluded.nesting_depth),
                agent_name = CASE WHEN excluded.agent_name != '' THEN excluded.agent_name ELSE token_sessions.agent_name END,
                turn1_tokens = CASE WHEN token_sessions.turn1_tokens = 0 THEN excluded.turn1_tokens ELSE token_sessions.turn1_tokens END,
                peak_context_tokens = MAX(token_sessions.peak_context_tokens, excluded.peak_context_tokens),
                first_ts = CASE WHEN token_sessions.first_ts = '' OR (excluded.first_ts != '' AND excluded.first_ts < token_sessions.first_ts) THEN excluded.first_ts ELSE token_sessions.first_ts END,
                last_ts = CASE WHEN excluded.last_ts > token_sessions.last_ts THEN excluded.last_ts ELSE token_sessions.last_ts END,
                updated_at = excluded.updated_at
            """,
            session_upserts,
        )

    conn.commit()
    conn.close()
    return {
        "host": host,
        "filesChecked": files_checked,
        "filesUpdated": files_updated,
        "eventsAdded": events_added,
        "sessionsUpdated": len(session_upserts),
        "durationMs": round((time.perf_counter() - t0) * 1000, 1),
    }


def _cutoff_iso(days: int = 0, hours: int = 0) -> str:
    if hours > 0:
        return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if days > 0:
        return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ""


def query_token_burn(
    days: int = 0,
    hours: int = 0,
    host_filter: str = "all",
    surface_filter: str = "all",
    top_n: int = 35,
    refresh: bool = True,
    db_path: Path = ANALYTICS_DB,
) -> dict:
    """Compute comprehensive lifetime, windowed, daily, hourly, model, workspace, category, and session token burn analytics."""
    scan_info = index_local_token_usage(db_path=db_path) if refresh else None
    conn = ensure_token_db(db_path)
    local_host = get_host_name()

    # Load all session metadata into memory (~700-2000 rows, <1ms)
    sess_meta: Dict[str, dict] = {
        r["conversation_id"]: dict(r)
        for r in conn.execute("SELECT * FROM token_sessions").fetchall()
    }

    # Global multi-host & peer sync info (unfiltered by days so user always sees all available hosts)
    host_all_rows = conn.execute(
        """
        SELECT host,
               COUNT(DISTINCT conversation_id) AS convs,
               COUNT(*) AS calls,
               SUM(input_tokens) AS inp,
               SUM(cache_read_tokens) AS cache,
               SUM(output_tokens) AS out,
               SUM(CASE WHEN step_type = 'CHECKPOINT' THEN 1 ELSE 0 END) AS compactions,
               MIN(ts) AS first_ts,
               MAX(ts) AS last_ts
        FROM token_events
        GROUP BY host
        ORDER BY (SUM(input_tokens) + SUM(cache_read_tokens) + SUM(output_tokens)) DESC
        """
    ).fetchall()

    peer_sync_rows = conn.execute("SELECT * FROM token_peer_sync_meta ORDER BY peer ASC").fetchall()

    # Fixed rolling windows summary (respecting host & surface filter so clicking a host updates the window strip too!)
    now_utc = datetime.now(timezone.utc)
    win_defs = [
        ("5h", (now_utc - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("24h", (now_utc - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("7d", (now_utc - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("30d", (now_utc - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("all", ""),
    ]

    base_where = []
    base_params: List[Any] = []
    if host_filter and host_filter.lower() != "all":
        hv = _host_filter_variants(host_filter)
        if len(hv) == 1:
            base_where.append("host = ?")
            base_params.append(hv[0])
        else:
            placeholders = ",".join("?" for _ in hv)
            base_where.append(f"host IN ({placeholders})")
            base_params.extend(hv)
    if surface_filter and surface_filter.lower() != "all":
        base_where.append("surface = ?")
        base_params.append(surface_filter.lower())

    windows_out: Dict[str, dict] = {}
    for wkey, wcut in win_defs:
        ww = list(base_where)
        wp = list(base_params)
        if wcut:
            ww.append("ts >= ?")
            wp.append(wcut)
        wsql = (" WHERE " + " AND ".join(ww)) if ww else ""
        r = conn.execute(
            f"""
            SELECT COUNT(DISTINCT conversation_id) AS convs,
                   COUNT(*) AS calls,
                   COALESCE(SUM(input_tokens), 0) AS inp,
                   COALESCE(SUM(cache_read_tokens), 0) AS cache,
                   COALESCE(SUM(output_tokens), 0) AS out,
                   COALESCE(SUM(tool_calls_count), 0) AS tool_calls,
                   COALESCE(SUM(CASE WHEN step_type = 'CHECKPOINT' THEN 1 ELSE 0 END), 0) AS compactions
            FROM token_events{wsql}
            """,
            wp,
        ).fetchone()
        w_in = int(r["inp"] or 0)
        w_ca = int(r["cache"] or 0)
        w_ou = int(r["out"] or 0)
        w_tot = w_in + w_ca + w_ou
        w_nc = w_in + w_ou
        w_hr = round(100.0 * w_ca / (w_in + w_ca), 1) if (w_in + w_ca) > 0 else 0.0
        windows_out[wkey] = {
            "sessions": int(r["convs"] or 0),
            "calls": int(r["calls"] or 0),
            "input": w_in,
            "cache": w_ca,
            "output": w_ou,
            "nonCached": w_nc,
            "total": w_tot,
            "cacheHitPct": w_hr,
            "toolCalls": int(r["tool_calls"] or 0),
            "compactions": int(r["compactions"] or 0),
        }

    # Fetch filtered event rows for high-fidelity aggregation
    cutoff = _cutoff_iso(days=days, hours=hours)
    f_where = list(base_where)
    f_params = list(base_params)
    if cutoff:
        f_where.append("ts >= ?")
        f_params.append(cutoff)
    f_sql = (" WHERE " + " AND ".join(f_where)) if f_where else ""

    rows = conn.execute(
        f"""
        SELECT conversation_id, step_index, step_type, host, surface, model,
               input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts
        FROM token_events{f_sql}
        """,
        f_params,
    ).fetchall()
    conn.close()

    # Core accumulators
    tot_in = 0
    tot_cache = 0
    tot_out = 0
    tot_calls = 0
    tot_planner = 0
    tot_compactions = 0
    tot_tool_calls = 0
    tot_est_usd = 0.0
    min_ts = ""
    max_ts = ""

    by_model: Dict[str, dict] = {}
    by_surface: Dict[str, dict] = {}
    by_host: Dict[str, dict] = {}
    by_category: Dict[str, dict] = {}
    by_subagent: Dict[str, dict] = {}
    by_workspace: Dict[str, dict] = {}
    by_day: Dict[str, dict] = {}
    by_hour: List[dict] = [{"hour": h, "calls": 0, "input": 0, "cache": 0, "output": 0, "total": 0} for h in range(24)]
    by_weekday: List[dict] = [{"day": WEEKDAY_NAMES[i], "calls": 0, "input": 0, "cache": 0, "output": 0, "total": 0} for i in range(7)]
    ctx_hist: List[dict] = [{"label": lbl, "min": lo, "max": hi, "calls": 0, "total": 0, "input": 0, "cache": 0, "output": 0} for lbl, lo, hi in CONTEXT_BUCKETS]
    by_conv: Dict[str, dict] = {}
    turn1_by_day: Dict[str, List[int]] = defaultdict(list)

    def _new_agg() -> dict:
        return {
            "calls": 0,
            "compactions": 0,
            "toolCalls": 0,
            "input": 0,
            "cache": 0,
            "output": 0,
            "estUsd": 0.0,
            "convs": set(),
            "ctxSum": 0,
            "maxCtx": 0,
            "lastTs": "",
        }

    def _bump(bucket: Dict[str, dict], key: str, cid: str, stype: str, inp: int, ca: int, ou: int, tc: int, usd: float, ts: str) -> None:
        e = bucket.get(key)
        if e is None:
            e = _new_agg()
            bucket[key] = e
        e["calls"] += 1
        if stype == "CHECKPOINT":
            e["compactions"] += 1
        e["toolCalls"] += tc
        e["input"] += inp
        e["cache"] += ca
        e["output"] += ou
        e["estUsd"] += usd
        e["convs"].add(cid)
        ctx = inp + ca
        e["ctxSum"] += ctx
        if ctx > e["maxCtx"]:
            e["maxCtx"] = ctx
        if ts and ts > e["lastTs"]:
            e["lastTs"] = ts

    for r in rows:
        cid = r["conversation_id"]
        stype = r["step_type"]
        hst = canonicalize_host(r["host"] or local_host)
        surf = r["surface"] or "app"
        mod = r["model"] or ("checkpoint" if stype == "CHECKPOINT" else "unknown")
        inp = int(r["input_tokens"] or 0)
        ca = int(r["cache_read_tokens"] or 0)
        ou = int(r["output_tokens"] or 0)
        tc = int(r["tool_calls_count"] or 0)
        ts = r["ts"] or ""
        tot = inp + ca + ou
        ctx = inp + ca
        usd = _estimate_api_usd(mod, inp, ca, ou)

        tot_in += inp
        tot_cache += ca
        tot_out += ou
        tot_calls += 1
        if stype == "CHECKPOINT":
            tot_compactions += 1
        else:
            tot_planner += 1
        tot_tool_calls += tc
        tot_est_usd += usd

        if ts:
            if not min_ts or ts < min_ts:
                min_ts = ts
            if not max_ts or ts > max_ts:
                max_ts = ts

        sm = sess_meta.get(cid) or {}
        cat = sm.get("category") or ("Headless CLI" if surf == "cli" else "Interactive Chat")
        ws = sm.get("workspace") or "(No Workspace)"
        ag = sm.get("agent_name") or ""

        _bump(by_model, mod, cid, stype, inp, ca, ou, tc, usd, ts)
        _bump(by_surface, surf, cid, stype, inp, ca, ou, tc, usd, ts)
        _bump(by_host, hst, cid, stype, inp, ca, ou, tc, usd, ts)
        _bump(by_category, cat, cid, stype, inp, ca, ou, tc, usd, ts)
        _bump(by_workspace, ws, cid, stype, inp, ca, ou, tc, usd, ts)
        if ag or sm.get("parent_conversation_id"):
            sub_key = ag if ag else "subagent (unnamed)"
            _bump(by_subagent, sub_key, cid, stype, inp, ca, ou, tc, usd, ts)

        # Context depth histogram
        for b in ctx_hist:
            if b["min"] <= ctx < b["max"]:
                b["calls"] += 1
                b["total"] += tot
                b["input"] += inp
                b["cache"] += ca
                b["output"] += ou
                break

        # Local-time daily / hourly / weekday buckets
        ldt = _to_local_dt(ts)
        if ldt is not None:
            dkey = ldt.strftime("%Y-%m-%d")
            de = by_day.get(dkey)
            if de is None:
                de = {"date": dkey, "calls": 0, "compactions": 0, "toolCalls": 0, "input": 0, "cache": 0, "output": 0, "estUsd": 0.0, "convs": set()}
                by_day[dkey] = de
            de["calls"] += 1
            if stype == "CHECKPOINT":
                de["compactions"] += 1
            de["toolCalls"] += tc
            de["input"] += inp
            de["cache"] += ca
            de["output"] += ou
            de["estUsd"] += usd
            de["convs"].add(cid)

            hb = by_hour[ldt.hour]
            hb["calls"] += 1
            hb["input"] += inp
            hb["cache"] += ca
            hb["output"] += ou
            hb["total"] += tot

            wb = by_weekday[ldt.weekday()]
            wb["calls"] += 1
            wb["input"] += inp
            wb["cache"] += ca
            wb["output"] += ou
            wb["total"] += tot

        # Per-conversation rollup
        ce = by_conv.get(cid)
        if ce is None:
            ce = {
                "cid": cid,
                "host": hst,
                "surface": surf,
                "calls": 0,
                "compactions": 0,
                "toolCalls": 0,
                "input": 0,
                "cache": 0,
                "output": 0,
                "estUsd": 0.0,
                "peakCtx": 0,
                "turn1": 0,
                "firstTs": ts,
                "lastTs": ts,
                "models": defaultdict(int),
            }
            by_conv[cid] = ce
        ce["calls"] += 1
        if stype == "CHECKPOINT":
            ce["compactions"] += 1
        ce["toolCalls"] += tc
        ce["input"] += inp
        ce["cache"] += ca
        ce["output"] += ou
        ce["estUsd"] += usd
        if ctx > ce["peakCtx"]:
            ce["peakCtx"] = ctx
        if ce["turn1"] == 0 and stype == "PLANNER_RESPONSE" and ctx > 0:
            ce["turn1"] = ctx
        ce["models"][mod] += tot
        if ts:
            if not ce["firstTs"] or ts < ce["firstTs"]:
                ce["firstTs"] = ts
            if not ce["lastTs"] or ts > ce["lastTs"]:
                ce["lastTs"] = ts

    grand_total = tot_in + tot_cache + tot_out
    non_cached = tot_in + tot_out
    cache_hit_pct = round(100.0 * tot_cache / (tot_in + tot_cache), 1) if (tot_in + tot_cache) > 0 else 0.0
    cache_reuse_mult = round((tot_in + tot_cache) / max(1, tot_in), 1) if tot_in > 0 else 0.0

    # Turn-1 & Peak Context distributions across sessions
    root_turn1_vals: List[int] = []
    peak_ctx_vals: List[int] = []
    root_sessions_cnt = 0
    sub_sessions_cnt = 0

    for cid, ce in by_conv.items():
        sm = sess_meta.get(cid) or {}
        is_sub = bool(sm.get("parent_conversation_id") or int(sm.get("nesting_depth") or 0) > 0 or sm.get("agent_name"))
        if is_sub:
            sub_sessions_cnt += 1
        else:
            root_sessions_cnt += 1
            t1 = int(sm.get("turn1_tokens") or ce["turn1"] or 0)
            if t1 > 0:
                root_turn1_vals.append(t1)
                ldt = _to_local_dt(ce["firstTs"])
                if ldt is not None:
                    turn1_by_day[ldt.strftime("%Y-%m-%d")].append(t1)
        pk = max(int(sm.get("peak_context_tokens") or 0), ce["peakCtx"])
        if pk > 0:
            peak_ctx_vals.append(pk)

    root_turn1_vals.sort()
    peak_ctx_vals.sort()

    # Finalize breakdown tables
    def _fin_rows(bucket: Dict[str, dict], label_fn=None) -> List[dict]:
        out = []
        for k, v in bucket.items():
            t = v["input"] + v["cache"] + v["output"]
            nc = v["input"] + v["output"]
            hr = round(100.0 * v["cache"] / (v["input"] + v["cache"]), 1) if (v["input"] + v["cache"]) > 0 else 0.0
            out.append(
                {
                    "key": k,
                    "label": label_fn(k) if label_fn else k,
                    "sessions": len(v["convs"]),
                    "calls": v["calls"],
                    "compactions": v["compactions"],
                    "toolCalls": v["toolCalls"],
                    "input": v["input"],
                    "cache": v["cache"],
                    "output": v["output"],
                    "nonCached": nc,
                    "total": t,
                    "sharePct": round(100.0 * t / max(1, grand_total), 1) if grand_total else 0.0,
                    "nonCachedSharePct": round(100.0 * nc / max(1, non_cached), 1) if non_cached else 0.0,
                    "cacheHitPct": hr,
                    "avgCtx": round(v["ctxSum"] / max(1, v["calls"])),
                    "maxCtx": v["maxCtx"],
                    "avgOut": round(v["output"] / max(1, v["calls"])),
                    "estUsd": round(v["estUsd"], 2),
                    "lastTs": v["lastTs"],
                }
            )
        out.sort(key=lambda x: x["total"], reverse=True)
        return out

    # Daily series (fill calendar gaps when <= 60 days span so chart spacing is true-to-time)
    daily_series: List[dict] = []
    if by_day:
        sorted_days = sorted(by_day.keys())
        d_start = datetime.strptime(sorted_days[0], "%Y-%m-%d").date()
        d_end = datetime.strptime(sorted_days[-1], "%Y-%m-%d").date()
        span_days = (d_end - d_start).days + 1
        if span_days <= 90:
            iter_dates = [(d_start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(span_days)]
        else:
            iter_dates = sorted_days
        for dk in iter_dates:
            de = by_day.get(dk)
            t1_list = sorted(turn1_by_day.get(dk, []))
            if de:
                tot_d = de["input"] + de["cache"] + de["output"]
                nc_d = de["input"] + de["output"]
                hr_d = round(100.0 * de["cache"] / (de["input"] + de["cache"]), 1) if (de["input"] + de["cache"]) > 0 else 0.0
                daily_series.append(
                    {
                        "date": dk,
                        "sessions": len(de["convs"]),
                        "calls": de["calls"],
                        "compactions": de["compactions"],
                        "toolCalls": de["toolCalls"],
                        "input": de["input"],
                        "cache": de["cache"],
                        "output": de["output"],
                        "nonCached": nc_d,
                        "total": tot_d,
                        "cacheHitPct": hr_d,
                        "estUsd": round(de["estUsd"], 2),
                        "medianTurn1": _percentile(t1_list, 0.5),
                    }
                )
            else:
                daily_series.append(
                    {
                        "date": dk,
                        "sessions": 0,
                        "calls": 0,
                        "compactions": 0,
                        "toolCalls": 0,
                        "input": 0,
                        "cache": 0,
                        "output": 0,
                        "nonCached": 0,
                        "total": 0,
                        "cacheHitPct": 0.0,
                        "estUsd": 0.0,
                        "medianTurn1": 0,
                    }
                )

    active_days = len(by_day)
    peak_day = max(daily_series, key=lambda d: d["total"]) if daily_series else None

    # Build individual top sessions + rolled-up root session trees (parent + all child subagents)
    def _build_session_item(cid: str, ce: dict) -> dict:
        sm = sess_meta.get(cid) or {}
        parent_id = str(sm.get("parent_conversation_id") or "")
        parent_title = (sess_meta.get(parent_id) or {}).get("title", "") if parent_id else ""
        ag = str(sm.get("agent_name") or "")
        is_sub = bool(parent_id or int(sm.get("nesting_depth") or 0) > 0 or ag)
        raw_title = str(sm.get("title") or "").strip()
        if not raw_title and is_sub:
            tag = f"[{ag}]" if ag else "[subagent]"
            raw_title = f"{tag} → {parent_title}" if parent_title else f"{tag} ({cid[:8]})"
        if not raw_title:
            raw_title = f"Session {cid[:8]}"

        tot_s = ce["input"] + ce["cache"] + ce["output"]
        nc_s = ce["input"] + ce["output"]
        hr_s = round(100.0 * ce["cache"] / (ce["input"] + ce["cache"]), 1) if (ce["input"] + ce["cache"]) > 0 else 0.0
        top_mod = max(ce["models"].items(), key=lambda kv: kv[1])[0] if ce["models"] else "unknown"
        dt1 = _parse_iso_utc(ce["firstTs"])
        dt2 = _parse_iso_utc(ce["lastTs"])
        dur_sec = max(0, int((dt2 - dt1).total_seconds())) if (dt1 and dt2) else 0

        return {
            "cid": cid,
            "title": raw_title,
            "workspace": sm.get("workspace") or "",
            "category": sm.get("category") or ("Subagent Delegation" if is_sub else "Interactive Chat"),
            "host": ce["host"],
            "surface": ce["surface"],
            "isSubagent": is_sub,
            "agentName": ag,
            "parentCid": parent_id,
            "parentTitle": parent_title,
            "primaryModel": top_mod,
            "primaryModelLabel": format_model_label(top_mod),
            "modelCount": len(ce["models"]),
            "calls": ce["calls"],
            "compactions": ce["compactions"],
            "toolCalls": ce["toolCalls"],
            "input": ce["input"],
            "cache": ce["cache"],
            "output": ce["output"],
            "nonCached": nc_s,
            "total": tot_s,
            "cacheHitPct": hr_s,
            "turn1": int(sm.get("turn1_tokens") or ce["turn1"] or 0),
            "peakCtx": max(int(sm.get("peak_context_tokens") or 0), ce["peakCtx"]),
            "estUsd": round(ce["estUsd"], 2),
            "durationSec": dur_sec,
            "firstTs": ce["firstTs"],
            "lastTs": ce["lastTs"],
        }

    all_sessions = [_build_session_item(cid, ce) for cid, ce in by_conv.items()]
    all_sessions.sort(key=lambda x: x["total"], reverse=True)

    # Root-tree rollup (group child subagents under their ancestor root session)
    def _find_root(cid: str) -> str:
        cur = cid
        seen = {cid}
        while True:
            p = (sess_meta.get(cur) or {}).get("parent_conversation_id") or ""
            if not p or p in seen:
                return cur
            seen.add(p)
            cur = p

    tree_map: Dict[str, dict] = {}
    for s in all_sessions:
        rid = _find_root(s["cid"])
        te = tree_map.get(rid)
        if te is None:
            rsm = sess_meta.get(rid) or {}
            te = {
                "cid": rid,
                "title": rsm.get("title") or s["parentTitle"] or s["title"],
                "workspace": rsm.get("workspace") or s["workspace"],
                "category": rsm.get("category") or (s["category"] if not s["isSubagent"] else "Interactive Chat"),
                "host": s["host"],
                "surface": s["surface"],
                "childCount": 0,
                "childAgents": set(),
                "calls": 0,
                "compactions": 0,
                "toolCalls": 0,
                "input": 0,
                "cache": 0,
                "output": 0,
                "subagentTotal": 0,
                "estUsd": 0.0,
                "peakCtx": 0,
                "turn1": int(rsm.get("turn1_tokens") or 0),
                "primaryModelLabel": s["primaryModelLabel"],
                "firstTs": s["firstTs"],
                "lastTs": s["lastTs"],
            }
            tree_map[rid] = te
        if s["cid"] != rid:
            te["childCount"] += 1
            te["subagentTotal"] += s["total"]
            if s["agentName"]:
                te["childAgents"].add(s["agentName"])
        else:
            te["primaryModelLabel"] = s["primaryModelLabel"]
            if s["turn1"]:
                te["turn1"] = s["turn1"]
        te["calls"] += s["calls"]
        te["compactions"] += s["compactions"]
        te["toolCalls"] += s["toolCalls"]
        te["input"] += s["input"]
        te["cache"] += s["cache"]
        te["output"] += s["output"]
        te["estUsd"] += s["estUsd"]
        if s["peakCtx"] > te["peakCtx"]:
            te["peakCtx"] = s["peakCtx"]
        if s["firstTs"] and (not te["firstTs"] or s["firstTs"] < te["firstTs"]):
            te["firstTs"] = s["firstTs"]
        if s["lastTs"] and s["lastTs"] > te["lastTs"]:
            te["lastTs"] = s["lastTs"]

    top_trees = []
    for te in tree_map.values():
        t_tot = te["input"] + te["cache"] + te["output"]
        t_nc = te["input"] + te["output"]
        t_hr = round(100.0 * te["cache"] / (te["input"] + te["cache"]), 1) if (te["input"] + te["cache"]) > 0 else 0.0
        top_trees.append(
            {
                "cid": te["cid"],
                "title": te["title"],
                "workspace": te["workspace"],
                "category": te["category"],
                "host": te["host"],
                "surface": te["surface"],
                "childCount": te["childCount"],
                "childAgents": sorted(te["childAgents"]),
                "primaryModelLabel": te["primaryModelLabel"],
                "calls": te["calls"],
                "compactions": te["compactions"],
                "toolCalls": te["toolCalls"],
                "input": te["input"],
                "cache": te["cache"],
                "output": te["output"],
                "nonCached": t_nc,
                "total": t_tot,
                "subagentTotal": te["subagentTotal"],
                "cacheHitPct": t_hr,
                "turn1": te["turn1"],
                "peakCtx": te["peakCtx"],
                "estUsd": round(te["estUsd"], 2),
                "firstTs": te["firstTs"],
                "lastTs": te["lastTs"],
            }
        )
    top_trees.sort(key=lambda x: x["total"], reverse=True)

    # Automated efficiency diagnostics
    insights: List[dict] = []
    deep_256_tot = sum(b["total"] for b in ctx_hist if b["min"] >= 256_000)
    deep_256_calls = sum(b["calls"] for b in ctx_hist if b["min"] >= 256_000)
    if grand_total > 0:
        deep_pct = round(100.0 * deep_256_tot / grand_total, 1)
        insights.append(
            {
                "severity": "warn" if deep_pct >= 45 else "ok",
                "title": f"Deep-Context Share (>256K): {deep_pct}% of Total Burn",
                "detail": f"{deep_256_calls:,} turns ({round(100.0 * deep_256_calls / max(1, tot_calls), 1)}% of calls) ran above 256K context. Using /compact or starting fresh threads after milestones cuts KV-read volume sharply.",
            }
        )
    if root_turn1_vals:
        med_t1 = _percentile(root_turn1_vals, 0.5)
        p90_t1 = _percentile(root_turn1_vals, 0.9)
        insights.append(
            {
                "severity": "warn" if med_t1 > 40_000 else "ok",
                "title": f"Turn-1 Cold-Start Overhead: {med_t1:,} median (p90 {p90_t1:,})",
                "detail": f"Measured across {len(root_turn1_vals)} root sessions. Reflects system instructions, always-on rules, and eager MCP schemas loaded on Turn 1.",
            }
        )
    auto_cats = {"Inbox Cleaner", "Scheduled Automation", "Life OS Autopilot", "Grok Bot Bridge"}
    auto_tot = sum(v["input"] + v["cache"] + v["output"] for k, v in by_category.items() if k in auto_cats)
    if grand_total > 0:
        auto_pct = round(100.0 * auto_tot / grand_total, 1)
        insights.append(
            {
                "severity": "warn" if auto_pct >= 20 else "ok",
                "title": f"Background & Automation Share: {auto_pct}%",
                "detail": f"{auto_tot:,} tokens from Scheduled Automations, Inbox Cleaner, Life OS Autopilot & Bridge vs {grand_total - auto_tot:,} from Interactive Chat & Subagents.",
            }
        )
    low_cache = [s for s in all_sessions if s["calls"] >= 10 and s["cacheHitPct"] < 75.0]
    if low_cache:
        insights.append(
            {
                "severity": "info",
                "title": f"{len(low_cache)} Session(s) with <75% Cache Hit Rate (>=10 calls)",
                "detail": f"Lowest: \"{low_cache[0]['title'][:48]}\" ({low_cache[0]['cacheHitPct']}% across {low_cache[0]['calls']} calls). Prompt prefix churn or long idle gaps >5m invalidate KV cache.",
            }
        )

    hosts_merged: Dict[str, dict] = {}
    for r in host_all_rows:
        ch = canonicalize_host(r["host"] or local_host)
        hi = int(r["inp"] or 0)
        hc = int(r["cache"] or 0)
        ho = int(r["out"] or 0)
        e = hosts_merged.get(ch)
        if e is None:
            hosts_merged[ch] = {
                "host": ch,
                "sessions": int(r["convs"] or 0),
                "calls": int(r["calls"] or 0),
                "input": hi,
                "cache": hc,
                "output": ho,
                "compactions": int(r["compactions"] or 0),
                "firstTs": r["first_ts"] or "",
                "lastTs": r["last_ts"] or "",
            }
        else:
            e["sessions"] += int(r["convs"] or 0)
            e["calls"] += int(r["calls"] or 0)
            e["input"] += hi
            e["cache"] += hc
            e["output"] += ho
            e["compactions"] += int(r["compactions"] or 0)
            if r["first_ts"] and (not e["firstTs"] or r["first_ts"] < e["firstTs"]):
                e["firstTs"] = r["first_ts"]
            if r["last_ts"] and r["last_ts"] > e["lastTs"]:
                e["lastTs"] = r["last_ts"]
    hosts_all_out = []
    for e in hosts_merged.values():
        hi, hc, ho = e["input"], e["cache"], e["output"]
        e["nonCached"] = hi + ho
        e["total"] = hi + hc + ho
        e["cacheHitPct"] = round(100.0 * hc / (hi + hc), 1) if (hi + hc) > 0 else 0.0
        hosts_all_out.append(e)
    hosts_all_out.sort(key=lambda x: x["total"], reverse=True)

    return {
        "localHost": local_host,
        "generatedAt": _utc_now_iso(),
        "filter": {"days": days, "hours": hours, "host": host_filter or "all", "surface": surface_filter or "all"},
        "scanInfo": scan_info,
        "windows": windows_out,
        "summary": {
            "sessions": len(by_conv),
            "rootSessions": root_sessions_cnt,
            "subagentSessions": sub_sessions_cnt,
            "calls": tot_calls,
            "plannerCalls": tot_planner,
            "compactions": tot_compactions,
            "toolCalls": tot_tool_calls,
            "input": tot_in,
            "cache": tot_cache,
            "output": tot_out,
            "nonCached": non_cached,
            "total": grand_total,
            "cacheHitPct": cache_hit_pct,
            "cacheReuseMultiplier": cache_reuse_mult,
            "avgTokensPerCall": round(grand_total / max(1, tot_calls)),
            "avgFreshPerCall": round(tot_in / max(1, tot_calls)),
            "avgOutputPerCall": round(tot_out / max(1, tot_calls)),
            "avgTokensPerSession": round(grand_total / max(1, len(by_conv))),
            "avgCallsPerSession": round(tot_calls / max(1, len(by_conv)), 1),
            "avgTokensPerToolCall": round(grand_total / max(1, tot_tool_calls)) if tot_tool_calls else 0,
            "outputToFreshRatio": round(100.0 * tot_out / max(1, tot_in), 1) if tot_in else 0.0,
            "activeDays": active_days,
            "avgDailyTotal": round(grand_total / max(1, active_days)) if active_days else 0,
            "avgDailyNonCached": round(non_cached / max(1, active_days)) if active_days else 0,
            "peakDayDate": peak_day["date"] if peak_day else "",
            "peakDayTotal": peak_day["total"] if peak_day else 0,
            "turn1Min": root_turn1_vals[0] if root_turn1_vals else 0,
            "turn1Median": _percentile(root_turn1_vals, 0.5),
            "turn1P90": _percentile(root_turn1_vals, 0.9),
            "turn1Max": root_turn1_vals[-1] if root_turn1_vals else 0,
            "peakCtxMedian": _percentile(peak_ctx_vals, 0.5),
            "peakCtxP90": _percentile(peak_ctx_vals, 0.9),
            "peakCtxMax": peak_ctx_vals[-1] if peak_ctx_vals else 0,
            "estApiUsd": round(tot_est_usd, 2),
            "firstTs": min_ts,
            "lastTs": max_ts,
        },
        "hostsAll": hosts_all_out,
        "peerSync": [dict(r) for r in peer_sync_rows],
        "byModel": _fin_rows(by_model, label_fn=format_model_label),
        "bySurface": _fin_rows(by_surface, label_fn=lambda s: {"app": "Desktop App", "cli": "Antigravity CLI (agy)", "ide": "Antigravity IDE"}.get(s, s)),
        "byHost": _fin_rows(by_host),
        "byCategory": _fin_rows(by_category),
        "bySubagent": _fin_rows(by_subagent),
        "byWorkspace": _fin_rows(by_workspace)[:20],
        "daily": daily_series,
        "hourly": by_hour,
        "weekday": by_weekday,
        "contextBuckets": [
            {
                "label": b["label"],
                "calls": b["calls"],
                "callPct": round(100.0 * b["calls"] / max(1, tot_calls), 1) if tot_calls else 0.0,
                "total": b["total"],
                "totalPct": round(100.0 * b["total"] / max(1, grand_total), 1) if grand_total else 0.0,
                "input": b["input"],
                "cache": b["cache"],
                "output": b["output"],
            }
            for b in ctx_hist
        ],
        "topSessions": all_sessions[:top_n],
        "topTrees": top_trees[:top_n],
        "insights": insights,
    }


def query_session_detail(conversation_id: str, db_path: Path = ANALYTICS_DB) -> dict:
    """Return high-fidelity turn-by-turn breakdown, compactions, and child subagent tree for one conversation."""
    cid = (conversation_id or "").strip()
    if not cid:
        raise ValueError("conversation_id is required")
    conn = ensure_token_db(db_path)

    # Support short prefix lookup too (e.g. 8-char prefix)
    sm = conn.execute("SELECT * FROM token_sessions WHERE conversation_id = ?", (cid,)).fetchone()
    if sm is None and len(cid) >= 6:
        sm = conn.execute("SELECT * FROM token_sessions WHERE conversation_id LIKE ? LIMIT 1", (f"{cid}%",)).fetchone()
        if sm is not None:
            cid = sm["conversation_id"]

    ev_rows = conn.execute(
        """
        SELECT step_index, step_type, host, surface, model,
               input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts
        FROM token_events
        WHERE conversation_id = ?
        ORDER BY step_index ASC, step_type ASC
        """,
        (cid,),
    ).fetchall()

    child_rows = conn.execute(
        """
        SELECT s.conversation_id, s.title, s.agent_name, s.category,
               COUNT(e.step_index) AS calls,
               COALESCE(SUM(e.input_tokens), 0) AS inp,
               COALESCE(SUM(e.cache_read_tokens), 0) AS cache,
               COALESCE(SUM(e.output_tokens), 0) AS out
        FROM token_sessions s
        LEFT JOIN token_events e ON e.conversation_id = s.conversation_id
        WHERE s.parent_conversation_id = ?
        GROUP BY s.conversation_id
        ORDER BY (COALESCE(SUM(e.input_tokens), 0) + COALESCE(SUM(e.cache_read_tokens), 0) + COALESCE(SUM(e.output_tokens), 0)) DESC
        """,
        (cid,),
    ).fetchall()
    conn.close()

    if not ev_rows and sm is None:
        raise ValueError(f"No token telemetry found for conversation: {conversation_id}")

    steps = []
    tot_in = tot_ca = tot_ou = tot_tc = compactions = peak_ctx = 0
    est_usd = 0.0
    by_mod: Dict[str, dict] = defaultdict(lambda: {"calls": 0, "input": 0, "cache": 0, "output": 0, "total": 0})
    cum_total = 0

    for r in ev_rows:
        inp = int(r["input_tokens"] or 0)
        ca = int(r["cache_read_tokens"] or 0)
        ou = int(r["output_tokens"] or 0)
        tc = int(r["tool_calls_count"] or 0)
        ctx = inp + ca
        tot = inp + ca + ou
        cum_total += tot
        mod = r["model"] or "unknown"
        tot_in += inp
        tot_ca += ca
        tot_ou += ou
        tot_tc += tc
        if r["step_type"] == "CHECKPOINT":
            compactions += 1
        if ctx > peak_ctx:
            peak_ctx = ctx
        est_usd += _estimate_api_usd(mod, inp, ca, ou)
        m = by_mod[mod]
        m["calls"] += 1
        m["input"] += inp
        m["cache"] += ca
        m["output"] += ou
        m["total"] += tot
        steps.append(
            {
                "step": r["step_index"],
                "type": r["step_type"],
                "model": mod,
                "modelLabel": format_model_label(mod),
                "input": inp,
                "cache": ca,
                "output": ou,
                "ctx": ctx,
                "total": tot,
                "cumTotal": cum_total,
                "toolCalls": tc,
                "ts": r["ts"] or "",
            }
        )

    children = []
    child_sum = 0
    for c in child_rows:
        ci, cc, co = int(c["inp"] or 0), int(c["cache"] or 0), int(c["out"] or 0)
        ct = ci + cc + co
        child_sum += ct
        children.append(
            {
                "cid": c["conversation_id"],
                "title": c["title"] or f"[{c['agent_name'] or 'subagent'}] {c['conversation_id'][:8]}",
                "agentName": c["agent_name"] or "",
                "calls": int(c["calls"] or 0),
                "input": ci,
                "cache": cc,
                "output": co,
                "total": ct,
            }
        )

    hr = round(100.0 * tot_ca / (tot_in + tot_ca), 1) if (tot_in + tot_ca) > 0 else 0.0
    sm_dict = dict(sm) if sm else {}
    parent_id = str(sm_dict.get("parent_conversation_id") or "")
    parent_title = ""
    if parent_id:
        try:
            c2 = ensure_token_db(db_path)
            pr = c2.execute("SELECT title FROM token_sessions WHERE conversation_id = ?", (parent_id,)).fetchone()
            if pr and pr["title"]:
                parent_title = str(pr["title"])
            c2.close()
        except Exception:
            pass
    ag_name = str(sm_dict.get("agent_name") or "")
    resolved_title = str(sm_dict.get("title") or "").strip()
    if not resolved_title and (parent_id or ag_name):
        tag = f"[{ag_name}]" if ag_name else "[subagent]"
        resolved_title = f"{tag} → {parent_title}" if parent_title else f"{tag} ({cid[:8]})"
    if not resolved_title:
        resolved_title = f"Session {cid[:8]}"

    return {
        "conversationId": cid,
        "title": resolved_title,
        "workspace": sm_dict.get("workspace") or "",
        "category": sm_dict.get("category") or "Interactive Chat",
        "host": sm_dict.get("host") or (ev_rows[0]["host"] if ev_rows else ""),
        "surface": sm_dict.get("surface") or (ev_rows[0]["surface"] if ev_rows else ""),
        "parentConversationId": parent_id,
        "parentTitle": parent_title,
        "agentName": ag_name,
        "summary": {
            "calls": len(steps),
            "compactions": compactions,
            "toolCalls": tot_tc,
            "input": tot_in,
            "cache": tot_ca,
            "output": tot_ou,
            "nonCached": tot_in + tot_ou,
            "total": tot_in + tot_ca + tot_ou,
            "treeTotalWithChildren": tot_in + tot_ca + tot_ou + child_sum,
            "cacheHitPct": hr,
            "turn1": sm_dict.get("turn1_tokens") or (steps[0]["ctx"] if steps else 0),
            "peakCtx": peak_ctx,
            "estUsd": round(est_usd, 2),
        },
        "models": [{"model": k, "label": format_model_label(k), **v} for k, v in sorted(by_mod.items(), key=lambda kv: kv[1]["total"], reverse=True)],
        "children": children,
        "steps": steps,
    }


# ---------------------------------------------------------------------------
# Lossless Bidirectional Peer Mesh Sync (gzip+b64 over Tailscale :8443)
# ---------------------------------------------------------------------------

def export_token_bundle(since_ts: str = "", compress: bool = True, db_path: Path = ANALYTICS_DB) -> dict:
    """Export token_events & token_sessions cleanly for Peer Mesh replication."""
    index_local_token_usage(db_path=db_path)
    conn = ensure_token_db(db_path)

    if since_ts:
        ev_rows = conn.execute(
            """
            SELECT conversation_id, step_index, step_type, host, surface, model,
                   input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts
            FROM token_events WHERE ts >= ? ORDER BY ts ASC
            """,
            (since_ts,),
        ).fetchall()
        sess_rows = conn.execute(
            """
            SELECT conversation_id, host, surface, title, workspace, category,
                   parent_conversation_id, nesting_depth, agent_name,
                   turn1_tokens, peak_context_tokens, first_ts, last_ts, updated_at
            FROM token_sessions WHERE last_ts >= ? OR updated_at >= ?
            """,
            (since_ts, since_ts),
        ).fetchall()
    else:
        ev_rows = conn.execute(
            """
            SELECT conversation_id, step_index, step_type, host, surface, model,
                   input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts
            FROM token_events ORDER BY ts ASC
            """
        ).fetchall()
        sess_rows = conn.execute(
            """
            SELECT conversation_id, host, surface, title, workspace, category,
                   parent_conversation_id, nesting_depth, agent_name,
                   turn1_tokens, peak_context_tokens, first_ts, last_ts, updated_at
            FROM token_sessions
            """
        ).fetchall()
    conn.close()

    inner = {
        "host": get_host_name(),
        "exportedAt": _utc_now_iso(),
        "events": [list(r) for r in ev_rows],
        "sessions": [list(r) for r in sess_rows],
    }

    if compress:
        raw_bytes = json.dumps(inner, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        gz_b64 = base64.b64encode(gzip.compress(raw_bytes, compresslevel=6)).decode("ascii")
        return {
            "format": "gzip-b64-v1",
            "host": inner["host"],
            "exportedAt": inner["exportedAt"],
            "eventCount": len(ev_rows),
            "sessionCount": len(sess_rows),
            "data": gz_b64,
        }
    return {
        "format": "plain-v1",
        "eventCount": len(ev_rows),
        "sessionCount": len(sess_rows),
        **inner,
    }


def _decode_token_bundle(payload: dict) -> Tuple[List[list], List[list]]:
    if not isinstance(payload, dict):
        return [], []
    if payload.get("format") == "gzip-b64-v1" and payload.get("data"):
        raw = gzip.decompress(base64.b64decode(payload["data"]))
        inner = json.loads(raw.decode("utf-8", errors="replace"))
        return inner.get("events") or [], inner.get("sessions") or []
    return payload.get("events") or [], payload.get("sessions") or []


def import_token_bundle(payload: dict, db_path: Path = ANALYTICS_DB) -> dict:
    """Merge exported token_events & token_sessions losslessly into local analytics.db."""
    events, sessions = _decode_token_bundle(payload)
    conn = ensure_token_db(db_path)

    before_ev = conn.execute("SELECT COUNT(*) FROM token_events").fetchone()[0]
    before_se = conn.execute("SELECT COUNT(*) FROM token_sessions").fetchone()[0]

    clean_ev = [tuple(e[:11]) for e in events if isinstance(e, (list, tuple)) and len(e) >= 11]
    if clean_ev:
        conn.executemany(
            """
            INSERT OR IGNORE INTO token_events
                (conversation_id, step_index, step_type, host, surface, model,
                 input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            clean_ev,
        )

    clean_se = [tuple(s[:14]) for s in sessions if isinstance(s, (list, tuple)) and len(s) >= 14]
    if clean_se:
        conn.executemany(
            """
            INSERT INTO token_sessions
                (conversation_id, host, surface, title, workspace, category,
                 parent_conversation_id, nesting_depth, agent_name,
                 turn1_tokens, peak_context_tokens, first_ts, last_ts, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                title = CASE WHEN token_sessions.title = '' THEN excluded.title ELSE token_sessions.title END,
                workspace = CASE WHEN token_sessions.workspace = '' OR token_sessions.workspace = 'file:' THEN excluded.workspace ELSE token_sessions.workspace END,
                parent_conversation_id = CASE WHEN token_sessions.parent_conversation_id = '' THEN excluded.parent_conversation_id ELSE token_sessions.parent_conversation_id END,
                nesting_depth = MAX(token_sessions.nesting_depth, excluded.nesting_depth),
                agent_name = CASE WHEN token_sessions.agent_name = '' THEN excluded.agent_name ELSE token_sessions.agent_name END,
                turn1_tokens = CASE WHEN token_sessions.turn1_tokens = 0 THEN excluded.turn1_tokens ELSE token_sessions.turn1_tokens END,
                peak_context_tokens = MAX(token_sessions.peak_context_tokens, excluded.peak_context_tokens),
                first_ts = CASE WHEN token_sessions.first_ts = '' OR (excluded.first_ts != '' AND excluded.first_ts < token_sessions.first_ts) THEN excluded.first_ts ELSE token_sessions.first_ts END,
                last_ts = CASE WHEN excluded.last_ts > token_sessions.last_ts THEN excluded.last_ts ELSE token_sessions.last_ts END
            """,
            clean_se,
        )

    conn.commit()
    after_ev = conn.execute("SELECT COUNT(*) FROM token_events").fetchone()[0]
    after_se = conn.execute("SELECT COUNT(*) FROM token_sessions").fetchone()[0]
    conn.close()

    return {
        "newEvents": int(after_ev - before_ev),
        "newSessions": int(after_se - before_se),
        "receivedEvents": len(clean_ev),
        "receivedSessions": len(clean_se),
    }


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would send the mesh bearer token to the new address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _mesh_http(peer_cfg: dict, token: str, path: str, payload: dict, self_name: str = "", timeout: int = 45) -> dict:
    url = str(peer_cfg.get("url") or "").rstrip("/") + path
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "X-Mesh-Client": "command-deck-token-burn",
    }
    if self_name:
        headers["X-Mesh-From"] = self_name
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ctx))
    with opener.open(req, timeout=timeout + 5) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def sync_token_peers(bidirectional: bool = True, db_path: Path = ANALYTICS_DB) -> dict:
    """Bidirectionally sync token_events & token_sessions across reachable Tailscale desktop peers."""
    index_local_token_usage(db_path=db_path)
    if not PEERS_FILE.is_file() or not TOKEN_FILE.is_file():
        return {"ok": False, "error": "Peer Mesh config not found (~/.config/antigravity-mesh).", "peers": []}

    try:
        peers_cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8", errors="replace"))
        token = TOKEN_FILE.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "peers": []}

    self_name = str(peers_cfg.get("self") or get_host_name())
    peers = peers_cfg.get("peers") or {}
    results = []

    conn = ensure_token_db(db_path)
    for pname, pcfg in peers.items():
        if pname == self_name or str(pcfg.get("os") or "").lower() == "android":
            continue
        url = str(pcfg.get("url") or "")
        if not url.startswith("https://"):
            continue

        py = str(pcfg.get("python") or "python3")
        pdir = str(pcfg.get("plugins_dir") or "~/.gemini/config/plugins").rstrip("/\\")
        cdir = str(pcfg.get("cortex_dir") or "~/.gemini/cortex").rstrip("/\\")
        is_win_peer = str(pcfg.get("os") or "").lower() == "windows"
        sep = "\\" if is_win_peer else "/"
        tag = f"{os.getpid()}_{int(time.time())}"
        remote_pull_path = f"{cdir}{sep}.command_deck_tokens_pull_{tag}.json"
        remote_push_path = f"{cdir}{sep}.command_deck_tokens_push_{tag}.json"

        # Check watermark for incremental pull (only if we already synced events from this peer before)
        prev_meta = conn.execute("SELECT last_remote_ts FROM token_peer_sync_meta WHERE peer = ?", (pname,)).fetchone()
        since_arg = ""
        if prev_meta and prev_meta["last_remote_ts"]:
            # Subtract 10 minutes overlap to catch any in-flight conversation steps safely
            dt_prev = _parse_iso_utc(prev_meta["last_remote_ts"])
            if dt_prev:
                since_arg = (dt_prev - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")

        if is_win_peer:
            script_path = f"{pdir}\\command-deck\\scripts\\burn_telemetry.py"
            since_flag = f" --since {_ps_quote(since_arg)}" if since_arg else ""
            pull_cmd = f"& {_ps_quote(py)} -X utf8 {_ps_quote(script_path)} --export-tokens --out {_ps_quote(remote_pull_path)}{since_flag}"
            push_cmd = f"& {_ps_quote(py)} -X utf8 {_ps_quote(script_path)} --import-tokens {_ps_quote(remote_push_path)}"
            cleanup_pull = f"& {_ps_quote(py)} -c 'import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)' {_ps_quote(remote_pull_path)}"
            cleanup_push = f"& {_ps_quote(py)} -c 'import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)' {_ps_quote(remote_push_path)}"
        else:
            script_path = f"{pdir}/command-deck/scripts/burn_telemetry.py"
            since_flag = f' --since "{since_arg}"' if since_arg else ""
            pull_cmd = f'"{py}" -X utf8 "{script_path}" --export-tokens --out "{remote_pull_path}"{since_flag}'
            push_cmd = f'"{py}" -X utf8 "{script_path}" --import-tokens "{remote_push_path}"'
            cleanup_pull = f'"{py}" -c "import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)" "{remote_pull_path}"'
            cleanup_push = f'"{py}" -c "import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)" "{remote_push_path}"'

        try:
            import socket as _sock, urllib.parse as _uparse
            _pu = _uparse.urlparse(str(pcfg.get("url") or ""))
            if _pu.hostname:
                try:
                    with _sock.create_connection((_pu.hostname, _pu.port or 443), timeout=2.0):
                        pass
                except OSError as _tcp_err:
                    results.append({"peer": pname, "ok": False, "sleeping": True, "error": f"peer sleeping/unreachable ({_tcp_err})"})
                    continue
            # 1) PULL remote -> local
            res = _mesh_http(pcfg, token, "/v1/exec", {"command": pull_cmd, "timeout": 60}, self_name=self_name, timeout=60)
            if not res.get("ok") or int(res.get("returncode", 1)) != 0:
                err_msg = (res.get("stderr") or res.get("error") or "Remote burn_telemetry.py returned error").strip()[:220]
                if "can't open file" in err_msg.lower() or "no such file" in err_msg.lower():
                    err_msg = f"burn_telemetry.py not yet deployed on {pname} — run sync.py install --plugins command-deck on {pname}"
                conn.execute(
                    """
                    INSERT INTO token_peer_sync_meta (peer, last_sync_at, status, error)
                    VALUES (?, ?, 'error', ?)
                    ON CONFLICT(peer) DO UPDATE SET last_sync_at=excluded.last_sync_at, status='error', error=excluded.error
                    """,
                    (pname, _utc_now_iso(), err_msg),
                )
                conn.commit()
                results.append({"peer": pname, "ok": False, "error": err_msg})
                continue

            read_res = _mesh_http(pcfg, token, "/v1/file/read", {"path": remote_pull_path}, self_name=self_name, timeout=45)
            try:
                _mesh_http(pcfg, token, "/v1/exec", {"command": cleanup_pull, "timeout": 10}, self_name=self_name, timeout=10)
            except Exception:
                pass
            if not read_res.get("ok"):
                raise RuntimeError(f"Failed reading token export from {pname}: {read_res}")

            remote_payload = json.loads(read_res.get("content") or "{}")
            imp = import_token_bundle(remote_payload, db_path=db_path)

            # Compute newest remote ts seen from this peer
            max_ts_row = conn.execute("SELECT MAX(ts) AS mts FROM token_events WHERE host = ?", (pname,)).fetchone()
            newest_remote_ts = str((max_ts_row["mts"] if max_ts_row else "") or _utc_now_iso())

            # 2) Optional PUSH local -> remote so both machines stay 100% converged
            pushed_events = 0
            if bidirectional:
                try:
                    local_bundle = export_token_bundle(since_ts=since_arg, compress=True, db_path=db_path)
                    if local_bundle.get("eventCount", 0) > 0:
                        raw_push = json.dumps(local_bundle, separators=(",", ":"), ensure_ascii=False)
                        wres = _mesh_http(
                            pcfg,
                            token,
                            "/v1/file/write",
                            {"path": remote_push_path, "content": raw_push},
                            self_name=self_name,
                            timeout=45,
                        )
                        if wres.get("ok"):
                            pres = _mesh_http(pcfg, token, "/v1/exec", {"command": push_cmd, "timeout": 45}, self_name=self_name, timeout=45)
                            if pres.get("ok") and int(pres.get("returncode", 1)) == 0:
                                try:
                                    pout = json.loads(pres.get("stdout") or "{}")
                                    pushed_events = int(pout.get("newEvents") or 0)
                                except Exception:
                                    pass
                        try:
                            _mesh_http(pcfg, token, "/v1/exec", {"command": cleanup_push, "timeout": 10}, self_name=self_name, timeout=10)
                        except Exception:
                            pass
                except Exception:
                    # Push failure is non-fatal when pull already succeeded
                    pass

            conn.execute(
                """
                INSERT INTO token_peer_sync_meta
                    (peer, last_sync_at, imported_events, exported_events, imported_sessions, last_remote_ts, status, error)
                VALUES (?, ?, ?, ?, ?, ?, 'ok', '')
                ON CONFLICT(peer) DO UPDATE SET
                    last_sync_at = excluded.last_sync_at,
                    imported_events = excluded.imported_events,
                    exported_events = excluded.exported_events,
                    imported_sessions = excluded.imported_sessions,
                    last_remote_ts = excluded.last_remote_ts,
                    status = 'ok',
                    error = ''
                """,
                (pname, _utc_now_iso(), imp["newEvents"], pushed_events, imp["newSessions"], newest_remote_ts),
            )
            conn.commit()
            results.append(
                {
                    "peer": pname,
                    "ok": True,
                    "receivedEvents": imp["receivedEvents"],
                    "newEvents": imp["newEvents"],
                    "newSessions": imp["newSessions"],
                    "pushedEvents": pushed_events,
                    "incremental": bool(since_arg),
                }
            )
        except Exception as exc:
            err_msg = str(exc)[:220]
            conn.execute(
                """
                INSERT INTO token_peer_sync_meta (peer, last_sync_at, status, error)
                VALUES (?, ?, 'offline', ?)
                ON CONFLICT(peer) DO UPDATE SET last_sync_at=excluded.last_sync_at, status='offline', error=excluded.error
                """,
                (pname, _utc_now_iso(), err_msg),
            )
            conn.commit()
            results.append({"peer": pname, "ok": False, "error": err_msg})

    conn.close()
    return {"ok": any(r.get("ok") for r in results) or not results, "self": self_name, "peers": results}


def _db_signature(db_path: Path) -> str:
    parts = []
    for p in (db_path, Path(str(db_path) + "-wal")):
        try:
            st = p.stat()
            parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append("0:0")
    return "|".join(parts)


def _has_token_events(db_path: Path) -> bool:
    """False until the first token scan: other features create the same database without the token tables."""
    if not db_path.is_file():
        return False
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'token_events'").fetchone() is not None
    finally:
        conn.close()


def query_pulse_burn_rollup(db_path: Path = ANALYTICS_DB) -> Dict[str, Any]:
    """Ultra-fast (<2ms cached / <90ms cold) SQLite rollup for Command Pulse gauges & 14d Tufte sparkline.

    Avoids the ~3.1s full Python session-tree scan on cold open; full breakdown is hydrated
    on demand when switching to the Analytics pillar (`atlas_token_burn`).
    """
    local_host = get_host_name()
    if not _has_token_events(db_path):
        return {
            "isPulseStub": True,
            "localHost": local_host,
            "windows": {},
            "summary": {"total": 0, "input": 0, "cache": 0, "output": 0, "cacheHitPct": 0.0, "calls": 0, "sessions": 0, "turn1Median": 0, "zeroCacheBusts": 0},
            "daily14d": [],
        }

    # mtime_ns + WAL-keyed cache (also bounded to 60s TTL so rolling 5h/24h windows stay fresh)
    sig = _db_signature(db_path)
    cache_fp = db_path.parent / ".pulse_burn_cache.json"
    if cache_fp.is_file():
        try:
            cached = json.loads(cache_fp.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("sig") == sig
                and (time.time() - float(cached.get("ts") or 0.0)) < 120.0
                and isinstance(cached.get("data"), dict)
            ):
                return cached["data"]
        except Exception:
            pass

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    now_utc = datetime.now(timezone.utc)
    c_5h = (now_utc - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    c_24h = (now_utc - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    c_7d = (now_utc - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    c_14d = (now_utc - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        r_all = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(input_tokens),0) AS i, COALESCE(SUM(cache_read_tokens),0) AS ca, COALESCE(SUM(output_tokens),0) AS o FROM token_events"
        ).fetchone()
        r_5h = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(input_tokens),0) AS i, COALESCE(SUM(cache_read_tokens),0) AS ca, COALESCE(SUM(output_tokens),0) AS o FROM token_events WHERE ts >= ?",
            (c_5h,),
        ).fetchone()
        r_24h = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(input_tokens),0) AS i, COALESCE(SUM(cache_read_tokens),0) AS ca, COALESCE(SUM(output_tokens),0) AS o FROM token_events WHERE ts >= ?",
            (c_24h,),
        ).fetchone()
        r_7d = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(input_tokens),0) AS i, COALESCE(SUM(cache_read_tokens),0) AS ca, COALESCE(SUM(output_tokens),0) AS o FROM token_events WHERE ts >= ?",
            (c_7d,),
        ).fetchone()
        r_bust = conn.execute(
            "SELECT COUNT(*) AS b FROM token_events WHERE ts >= ? AND step_index > 5 AND input_tokens > 50000 AND cache_read_tokens = 0",
            (c_14d,),
        ).fetchone()
        srow = conn.execute(
            "SELECT COUNT(*) AS tot, SUM(CASE WHEN COALESCE(nesting_depth,0)=0 AND COALESCE(parent_conversation_id,'')='' THEN 1 ELSE 0 END) AS roots FROM token_sessions"
        ).fetchone()
        t1_rows = conn.execute(
            "SELECT turn1_tokens FROM token_sessions WHERE turn1_tokens > 0 AND COALESCE(nesting_depth,0)=0 AND COALESCE(parent_conversation_id,'')='' ORDER BY turn1_tokens"
        ).fetchall()
        day_rows = conn.execute(
            """
            SELECT substr(ts, 1, 10) AS d,
                   COUNT(*) AS calls,
                   COALESCE(SUM(input_tokens), 0) AS inp,
                   COALESCE(SUM(cache_read_tokens), 0) AS ca,
                   COALESCE(SUM(output_tokens), 0) AS ou
            FROM token_events
            WHERE ts >= ?
            GROUP BY d
            ORDER BY d ASC
            """,
            (c_14d,),
        ).fetchall()
    finally:
        conn.close()

    def _win(r) -> dict:
        inp, ca, ou = int(r["i"] or 0), int(r["ca"] or 0), int(r["o"] or 0)
        tot = inp + ca + ou
        hr = round(100.0 * ca / (inp + ca), 1) if (inp + ca) > 0 else 0.0
        return {"calls": int(r["c"] or 0), "input": inp, "cache": ca, "output": ou, "nonCached": inp + ou, "total": tot, "cacheHitPct": hr}

    w_all = _win(r_all)
    w_5h = _win(r_5h)
    w_24h = _win(r_24h)
    w_7d = _win(r_7d)
    busts_14d = int(r_bust["b"] or 0)

    t1_vals = [int(r["turn1_tokens"]) for r in t1_rows]
    day_map = {
        r["d"]: {
            "date": r["d"],
            "calls": int(r["calls"] or 0),
            "input": int(r["inp"] or 0),
            "cache": int(r["ca"] or 0),
            "output": int(r["ou"] or 0),
            "total": int(r["inp"] or 0) + int(r["ca"] or 0) + int(r["ou"] or 0),
            "cacheHitPct": round(100.0 * int(r["ca"] or 0) / max(1, int(r["inp"] or 0) + int(r["ca"] or 0)), 1),
        }
        for r in day_rows
    }
    daily14d = []
    for i in range(13, -1, -1):
        dk = (now_utc - timedelta(days=i)).strftime("%Y-%m-%d")
        daily14d.append(day_map.get(dk, {"date": dk, "calls": 0, "input": 0, "cache": 0, "output": 0, "total": 0, "cacheHitPct": 0.0}))

    result = {
        "isPulseStub": True,
        "localHost": local_host,
        "generatedAt": _utc_now_iso(),
        "filter": {"days": 0, "hours": 0, "host": "all", "surface": "all"},
        "windows": {"5h": w_5h, "24h": w_24h, "7d": w_7d, "all": w_all},
        "summary": {
            **w_all,
            "sessions": int(srow["tot"] or 0),
            "rootSessions": int(srow["roots"] or 0),
            "subagentSessions": max(0, int(srow["tot"] or 0) - int(srow["roots"] or 0)),
            "turn1Median": _percentile(t1_vals, 0.5),
            "turn1P90": _percentile(t1_vals, 0.9),
            "zeroCacheBusts": busts_14d,
        },
        "daily14d": daily14d,
    }
    try:
        tmp = cache_fp.with_name(f".pulse_burn_cache.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"sig": sig, "ts": time.time(), "data": result}, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, cache_fp)
    except Exception:
        pass
    return result


def main() -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    p = argparse.ArgumentParser(description="Command Deck Token Burn Telemetry & Peer Sync CLI")
    p.add_argument("--index", action="store_true", help="Incrementally index local Antigravity transcripts")
    p.add_argument("--force-reindex", action="store_true", help="Force full reindex of local transcripts")
    p.add_argument("--summary", action="store_true", help="Print JSON token burn summary")
    p.add_argument("--days", type=int, default=0, help="Filter window in days (0 = all time)")
    p.add_argument("--hours", type=int, default=0, help="Filter window in hours (e.g. 5 for 5h quota window)")
    p.add_argument("--host", default="all", help="Filter by host name")
    p.add_argument("--surface", default="all", help="Filter by surface (all|app|cli|ide)")
    p.add_argument("--session", default="", help="Inspect turn-by-turn breakdown for a conversation ID")
    p.add_argument("--export-tokens", action="store_true", help="Export compressed token bundle JSON for peer sync")
    p.add_argument("--import-tokens", default="", help="Import token bundle JSON from path")
    p.add_argument("--out", default="", help="Output file path for --export-tokens")
    p.add_argument("--since", default="", help="Optional UTC ISO timestamp filter for --export-tokens")
    p.add_argument("--sync-peers", action="store_true", help="Bidirectionally sync token telemetry across Peer Mesh")
    ns = p.parse_args()

    if ns.export_tokens:
        bundle = export_token_bundle(since_ts=ns.since, compress=True)
        raw = json.dumps(bundle, separators=(",", ":"), ensure_ascii=False)
        if ns.out:
            out_fp = Path(os.path.expanduser(ns.out))
            out_fp.parent.mkdir(parents=True, exist_ok=True)
            out_fp.write_text(raw, encoding="utf-8")
            print(json.dumps({"ok": True, "eventCount": bundle["eventCount"], "sessionCount": bundle["sessionCount"], "out": str(out_fp)}))
        else:
            print(raw)
        return 0

    if ns.import_tokens:
        in_fp = Path(os.path.expanduser(ns.import_tokens))
        payload = json.loads(in_fp.read_text(encoding="utf-8", errors="replace"))
        res = import_token_bundle(payload)
        print(json.dumps({"ok": True, **res}, ensure_ascii=False))
        return 0

    if ns.sync_peers:
        print(json.dumps(sync_token_peers(), indent=2, ensure_ascii=False))
        return 0

    if ns.session:
        print(json.dumps(query_session_detail(ns.session), indent=2, ensure_ascii=False))
        return 0

    if ns.index or ns.force_reindex:
        print(json.dumps(index_local_token_usage(force_reindex=ns.force_reindex), indent=2, ensure_ascii=False))
        return 0

    print(
        json.dumps(
            query_token_burn(days=ns.days, hours=ns.hours, host_filter=ns.host, surface_filter=ns.surface),
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
