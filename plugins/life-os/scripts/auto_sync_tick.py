#!/usr/bin/env python3
"""
Life OS Zero-Token Deterministic Background Auto-Sync & Auto-Clean Tick (Linux systemd timer + macOS LaunchAgent + Windows Task Scheduler).
1. Runs fast incremental local ingestion (Fastmail JMAP, messages-mesh SMS/RCS, Google Keep).
2. Runs throttled 4h Google CLI delta sync (gmail, gdrive, gcalendar) when OAuth CLI binaries are available — 0 LLM tokens.
3. Runs throttled 4h Plaid financial sync + deterministic Two-Tier Receipt Reconciler.
4. Bidirectionally CRDT-syncs unified life_os.db across Peer Mesh workstations.
5. Runs deterministic 0-token Inbox Auto-Clean when enabled and interval has elapsed (never spawns background agy -p LLM runs).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_cleaner as lc
import life_finance as lf
import life_ingest as li
import life_mcp as lm
import life_sync as ls

GOOGLE_CLI_THROTTLE_MINUTES = 240


def _due_google_cli_sources(conn: sqlite3.Connection, min_interval_minutes: int = GOOGLE_CLI_THROTTLE_MINUTES) -> List[str]:
    now = datetime.now(timezone.utc)
    due: List[str] = []
    for src in ("gmail", "gdrive", "gcalendar"):
        if not li.find_google_cli_bin(src):
            continue
        row = conn.execute("SELECT last_sync_at, last_status FROM sync_state WHERE source = ?", (src,)).fetchone()
        if not row or not row["last_sync_at"]:
            due.append(src)
            continue
        dt = lm._parse_utc_iso(row["last_sync_at"])
        if dt is None or ((now - dt).total_seconds() / 60.0) >= min_interval_minutes:
            due.append(src)
    return due


def run_tick(data_dir: Path | None = None) -> dict:
    dd = data_dir or lm.DEFAULT_DATA_DIR
    ing = li.run_ingestion(dd, full=False, local_only=True)
    google_ing = None
    fin = None
    reconcile = None
    try:
        conn = lm.init_db(dd)
        due_g = _due_google_cli_sources(conn)
        conn.close()
        if due_g:
            google_ing = li.run_ingestion(dd, full=False, local_only=False, sources=due_g)
    except Exception as exc:
        google_ing = {"ok": False, "error": str(exc)}

    try:
        conn = lm.init_db(dd)
        fin = lf.run_auto_finance_tick(conn, min_interval_minutes=240)
        reconcile = lm.run_two_tier_reconciler(conn, dd)
        conn.close()
    except Exception as exc:
        fin = {"ok": False, "error": str(exc)}

    syn = ls.sync_with_peer(dd)
    cln = lc.run_auto_clean_tick(dd, force=False)
    syn2 = None
    if cln and not cln.get("skipped"):
        syn2 = ls.sync_with_peer(dd)
    return {
        "ok": True,
        "llm_runs_spawned": 0,
        "ingest": ing,
        "google_cli_delta": google_ing,
        "finance": fin,
        "reconcile": reconcile,
        "peer_sync": syn,
        "auto_clean": cln,
        "post_clean_sync": syn2,
    }


def main() -> None:
    print(json.dumps(run_tick(), default=str))


if __name__ == "__main__":
    main()
