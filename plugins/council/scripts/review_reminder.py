#!/usr/bin/env python3
"""
Council SessionStart hook: at most once every 7 days, mention that past decisions are ready to be scored.

Stays silent when nothing is due, never runs a verify_cmd, and passes only a count to the model because ledger text can
arrive by sync from other machines. Any failure prints `{}` so a session always starts normally.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import council_db  # noqa: E402

REMIND_EVERY = timedelta(days=7)
META_KEY = "last_review_reminder"


def read_hook_input(timeout_sec: float = 1.5) -> Dict[str, Any]:
    """Read one JSON object from stdin without waiting for EOF, which Windows hosts may never send."""
    box: Dict[str, Any] = {}

    def _reader() -> None:
        buf = b""
        try:
            while True:
                chunk = os.read(sys.stdin.fileno(), 65536)
                if not chunk:
                    return
                buf += chunk
                try:
                    parsed = json.loads(buf.decode("utf-8"))
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    box.update(parsed)
                return
        except Exception:
            return

    worker = threading.Thread(target=_reader, daemon=True)
    worker.start()
    worker.join(timeout_sec)
    return dict(box)


def build_reminder(conn: sqlite3.Connection, now: Optional[datetime] = None) -> str:
    """Return the reminder text and start a new 7-day quiet period, or return '' when there is nothing to say."""
    now = now or datetime.now(timezone.utc)
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (META_KEY,)).fetchone()
    last = council_db._parse_utc_ts(row["value"]) if row else None
    if last is not None and now - last < REMIND_EVERY:
        return ""
    due = council_db.count_reviews_due(conn)
    if due == 0:
        return ""
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (META_KEY, now.strftime("%Y-%m-%d %H:%M:%S"))
    )
    conn.commit()
    noun = "decision is" if due == 1 else "decisions are"
    return (
        f"Council weekly review: {due} past {noun} ready to be scored. Finish what the user asks for first, then mention "
        "this once in one sentence and offer to go through them. If they agree, follow 'Score Past Decisions' in the "
        "council skill. Do not run any verify_cmd or record any outcome without their approval."
    )


def main() -> int:
    out: Dict[str, Any] = {}
    try:
        payload = read_hook_input()
        is_subagent = bool(payload.get("parentConversationId") or payload.get("parent_conversation_id"))
        db_path = council_db.default_db_path()
        if not is_subagent and db_path.is_file():
            conn = council_db.connect_db(db_path)
            try:
                text = build_reminder(conn)
            finally:
                conn.close()
            if text:
                out = {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    except Exception:
        out = {}
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
