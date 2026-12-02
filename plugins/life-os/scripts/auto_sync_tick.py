#!/usr/bin/env python3
"""
Life OS Background Auto-Sync & Auto-Clean Tick (macOS LaunchAgent + Windows Task Scheduler).
1. Runs fast incremental local ingestion (Fastmail JMAP, Beeper SMS/RCS/Matrix, Google Keep).
2. Bidirectionally CRDT-syncs life_os.db with the peer workstation (so cleaner timestamps/rules stay in sync).
3. If Inbox Auto-Clean is enabled and interval has elapsed, archives high-confidence non-actionable
   clutter losslessly (and triggers lightweight AI Gmail pass when due), then pushes results to peer.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_cleaner as lc
import life_finance as lf
import life_ingest as li
import life_mcp as lm
import life_sync as ls


def main() -> None:
    data_dir = lm.DEFAULT_DATA_DIR
    ing = li.run_ingestion(data_dir, full=False, local_only=True)
    fin = None
    try:
        conn = lm.init_db(data_dir)
        fin = lf.run_auto_finance_tick(conn, min_interval_minutes=240)
        conn.close()
    except Exception as exc:
        fin = {"ok": False, "error": str(exc)}
    syn = ls.sync_with_peer(data_dir)
    cln = lc.run_auto_clean_tick(data_dir, force=False)
    syn2 = None
    if cln and not cln.get("skipped"):
        syn2 = ls.sync_with_peer(data_dir)
    print(json.dumps({"ok": True, "ingest": ing, "finance": fin, "peer_sync": syn, "auto_clean": cln, "post_clean_sync": syn2}, default=str))


if __name__ == "__main__":
    main()
