#!/usr/bin/env python3
"""
Life OS Standalone SessionStart Hook (Disabled by default — consolidated into cortex-memory/scripts/session_boot.py
so general sessions emit one unified context-adaptive snapshot without a second Python process).
Kept valid-JSON and UTF-8 safe in case Life OS is ever run without cortex-memory.
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_mcp as lm


def main() -> None:
    data_dir = lm.DEFAULT_DATA_DIR
    db_path = data_dir / "life_os.db"
    if not db_path.exists():
        sys.stdout.write("{}\n")
        return
    try:
        conn = lm.init_db(data_dir)
        today_iso = lm.local_today().strftime("%Y-%m-%d")
        in_2d = (lm.local_today() + timedelta(days=2)).strftime("%Y-%m-%d")
        p0 = conn.execute(
            """
            SELECT title, due_date, status FROM action_items
            WHERE status IN ('open','in_progress','blocked')
              AND (priority = 'P0' OR (due_date != '' AND due_date <= ?))
            ORDER BY CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC, priority ASC
            LIMIT 4
            """,
            (in_2d,),
        ).fetchall()
        new_sig = conn.execute(
            "SELECT COUNT(*) FROM correspondence_index WHERE triage_status = 'new' AND category != 'noise' AND importance_score >= 55"
        ).fetchone()[0]
        open_tot = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE status IN ('open','in_progress','blocked','waiting')"
        ).fetchone()[0]
        conn.close()
        if not p0 and not new_sig:
            sys.stdout.write("{}\n")
            return
        lines = [f"[Life OS Pulse · {today_iso}] Open: {open_tot} | Untriaged high-signal: {new_sig}"]
        for r in p0:
            due = f" (due {r['due_date']})" if r["due_date"] else ""
            lines.append(f"- {r['title']}{due}")
        out = {"injectSteps": [{"systemMessage": {"systemMessage": "\n".join(lines)}}]}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    except Exception:
        sys.stdout.write("{}\n")


if __name__ == "__main__":
    main()
