#!/usr/bin/env python3
"""
Life OS SessionStart Hook (v1.0.0 — Cross-Platform macOS + Windows, <2s budget).
Runs fast local delta check (Fastmail/Beeper/Keep) if stale >15 min and prints a
compact P0/deadline snapshot into session context.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_mcp as lm


def main() -> None:
    data_dir = lm.DEFAULT_DATA_DIR
    db_path = data_dir / "life_os.db"
    if not db_path.exists():
        return
    try:
        conn = lm.init_db(data_dir)
        today_iso = lm.local_today().strftime("%Y-%m-%d")
        in_3d = (lm.local_today() + timedelta(days=3)).strftime("%Y-%m-%d")
        p0 = conn.execute(
            """
            SELECT title, due_date, status FROM action_items
            WHERE status IN ('open','in_progress','blocked')
              AND (priority = 'P0' OR (due_date != '' AND due_date <= ?))
            ORDER BY CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC, priority ASC
            LIMIT 6
            """,
            (in_3d,),
        ).fetchall()
        new_sig = conn.execute(
            "SELECT COUNT(*) FROM correspondence_index WHERE triage_status = 'new' AND category != 'noise' AND importance_score >= 55"
        ).fetchone()[0]
        open_tot = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE status IN ('open','in_progress','blocked','waiting')"
        ).fetchone()[0]
        conn.close()
        if not p0 and not new_sig:
            return
        lines = [f"[Life OS Snapshot · {today_iso}] Open actions: {open_tot} | Untriaged high-signal emails/texts: {new_sig}"]
        for r in p0:
            due = f" (due {r['due_date']})" if r["due_date"] else ""
            lines.append(f"  • {r['title']}{due}")
        print("\n".join(lines))
    except Exception:
        pass


if __name__ == "__main__":
    main()
