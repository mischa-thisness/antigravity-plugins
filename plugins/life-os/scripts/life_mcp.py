#!/usr/bin/env python3
"""
Life OS — Real-Life, Money & Privacy Command Center MCP Server & Interactive SEP-1865 MCP App (v3.0.0).

100% Cross-Platform (macOS + Windows, Python 3.9+ stdlib only, zero external dependencies):
- Canonical SQLite FTS5 ledger at ~/.gemini/cortex/life_os.db + Privacy Command Center ledger at ~/.gemini/cortex/privacy_cases.db (or $LIFE_OS_DATA_DIR).
- Serves unified interactive sidebar & side-pane MCP App at ui://life-os/app.html via open_life_hub (including full 7-subview Privacy Command Center).
- Calls life_ingest.py (Fastmail JMAP, Beeper SMS/RCS/Matrix, Keep) & life_sync.py (Mac <-> Win CRDT across both life_os.db and privacy_cases.db)
  directly from inside the MCP server or dashboard buttons.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
SERVER_VERSION = "3.0.0"
SCHEMA_VERSION = 1
APP_URI = "ui://life-os/app.html"

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import life_agent_runner as lar  # noqa: E402
import life_cleaner as lc  # noqa: E402
import life_finance as lf  # noqa: E402
import life_plaid_link as lpl  # noqa: E402
import privacy_mcp as pm  # noqa: E402
from private_files import private_file  # noqa: E402

PLUGIN_ROOT = SCRIPT_DIR.parent
DEFAULT_DATA_DIR = Path(
    os.environ.get("LIFE_OS_DATA_DIR") or os.path.expanduser("~/.gemini/cortex")
)

DOMAINS = [
    "unemployment",
    "benefits_id",
    "legal_debt",
    "finance_billing",
    "foia_records",
    "privacy_security",
    "health_biometrics",
    "housing_auto",
    "work_projects",
    "comms_people",
    "system_infra",
]

PRIORITIES = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def local_today() -> date:
    return datetime.now().astimezone().date()


def local_now_iso() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc_iso(ts: Optional[str]) -> Optional[datetime]:
    raw = (ts or "").strip()
    if not raw:
        return None
    norm = raw.replace(" ", "T")
    if norm.endswith("Z") or norm.endswith("z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def normalize_utc_iso(ts: Optional[str]) -> str:
    """Normalize any ISO/SQLite UTC timestamp to fixed-width YYYY-MM-DDTHH:MM:SSZ."""
    dt = _parse_utc_iso(ts)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


def monotonic_utc_iso(prev_ts: Optional[str] = None) -> str:
    """Return fixed-width UTC timestamp strictly >= max(now, prev_ts + 1s) for safe LWW."""
    now_dt = datetime.now(timezone.utc).replace(microsecond=0)
    prev_dt = _parse_utc_iso(prev_ts)
    if prev_dt is not None:
        prev_s = prev_dt.replace(microsecond=0)
        if prev_s >= now_dt:
            now_dt = prev_s + timedelta(seconds=1)
    return now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def derive_idempotent_id(prefix: str, idempotency_key: str = "") -> str:
    key = (idempotency_key or "").strip()
    if key:
        digest = hashlib.sha256(f"{prefix}:{key}".encode("utf-8")).hexdigest()[:24]
        return f"{prefix}-{digest}"
    return f"{prefix}-{uuid.uuid4().hex[:24]}"


def hostname_id() -> str:
    try:
        pf = Path.home() / ".config" / "antigravity-mesh" / "peers.json"
        if pf.is_file():
            self_id = str(json.loads(pf.read_text(encoding="utf-8")).get("self") or "").strip()
            if self_id:
                return self_id
    except Exception:
        pass
    raw = socket.gethostname().split(".")[0].lower()
    if raw in ("linux-x86-host", "linux-x86-host", "legion-omarchy"):
        return "linux-x86-host"
    if raw in ("linux-arm-host", "linux-arm-host"):
        return "linux-arm-host"
    if "legion" in raw:
        return "linux-x86-host" if sys.platform.startswith("linux") else "win-host"
    if "mac-host" in raw or "macbook" in raw or sys.platform == "darwin":
        return "linux-arm-host" if sys.platform.startswith("linux") else "mac-host"
    return raw


def slugify(text: str, prefix: str = "") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:64]
    if not s:
        s = hashlib.sha1((text or local_now_iso()).encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{s}" if prefix else s


def init_db(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "life_os.db"
    conn = sqlite3.connect(private_file(db_path), timeout=25.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 25000")
    conn.execute("PRAGMA foreign_keys = ON")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS action_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            domain TEXT NOT NULL DEFAULT 'work_projects',
            priority TEXT NOT NULL DEFAULT 'P1',
            status TEXT NOT NULL DEFAULT 'open',
            due_date TEXT NOT NULL DEFAULT '',
            amount_usd REAL DEFAULT NULL,
            summary TEXT NOT NULL DEFAULT '',
            next_step TEXT NOT NULL DEFAULT '',
            source_refs TEXT NOT NULL DEFAULT '[]',
            owner TEXT NOT NULL DEFAULT 'mischa',
            tags TEXT NOT NULL DEFAULT '',
            auto_detected INTEGER NOT NULL DEFAULT 0,
            snooze_until TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            completed_at TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_actions_status_prio ON action_items(status, priority, due_date);
        CREATE INDEX IF NOT EXISTS idx_actions_domain ON action_items(domain, status);

        CREATE VIRTUAL TABLE IF NOT EXISTS action_items_fts USING fts5(
            slug, title, domain, summary, next_step, tags,
            content='action_items', content_rowid='id'
        );

        CREATE TRIGGER IF NOT EXISTS actions_ai AFTER INSERT ON action_items BEGIN
            INSERT INTO action_items_fts(rowid, slug, title, domain, summary, next_step, tags)
            VALUES (new.id, new.slug, new.title, new.domain, new.summary, new.next_step, new.tags);
        END;
        CREATE TRIGGER IF NOT EXISTS actions_ad AFTER DELETE ON action_items BEGIN
            INSERT INTO action_items_fts(action_items_fts, rowid, slug, title, domain, summary, next_step, tags)
            VALUES ('delete', old.id, old.slug, old.title, old.domain, old.summary, old.next_step, old.tags);
        END;
        CREATE TRIGGER IF NOT EXISTS actions_au AFTER UPDATE ON action_items BEGIN
            INSERT INTO action_items_fts(action_items_fts, rowid, slug, title, domain, summary, next_step, tags)
            VALUES ('delete', old.id, old.slug, old.title, old.domain, old.summary, old.next_step, old.tags);
            INSERT INTO action_items_fts(rowid, slug, title, domain, summary, next_step, tags)
            VALUES (new.id, new.slug, new.title, new.domain, new.summary, new.next_step, new.tags);
        END;

        CREATE TABLE IF NOT EXISTS correspondence_index (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            thread_id TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL DEFAULT '',
            sender_or_owner TEXT NOT NULL DEFAULT '',
            recipients TEXT NOT NULL DEFAULT '',
            title_or_subject TEXT NOT NULL DEFAULT '',
            snippet_or_body TEXT NOT NULL DEFAULT '',
            labels_or_path TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            mime_type TEXT NOT NULL DEFAULT '',
            importance_score INTEGER NOT NULL DEFAULT 0,
            category TEXT NOT NULL DEFAULT 'reference_doc',
            triage_status TEXT NOT NULL DEFAULT 'triaged',
            linked_action_slug TEXT NOT NULL DEFAULT '',
            raw_meta_json TEXT NOT NULL DEFAULT '{}',
            ingested_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            UNIQUE(source, external_id)
        );

        CREATE INDEX IF NOT EXISTS idx_corr_source_ts ON correspondence_index(source, timestamp DESC);
        CREATE INDEX IF NOT EXISTS idx_corr_triage ON correspondence_index(triage_status, importance_score DESC, timestamp DESC);
        CREATE INDEX IF NOT EXISTS idx_corr_category ON correspondence_index(category, timestamp DESC);

        CREATE VIRTUAL TABLE IF NOT EXISTS correspondence_fts USING fts5(
            source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category,
            content='correspondence_index', content_rowid='id'
        );

        CREATE TRIGGER IF NOT EXISTS corr_ai AFTER INSERT ON correspondence_index BEGIN
            INSERT INTO correspondence_fts(rowid, source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category)
            VALUES (new.id, new.source, new.sender_or_owner, new.title_or_subject, new.snippet_or_body, new.labels_or_path, new.category);
        END;
        CREATE TRIGGER IF NOT EXISTS corr_ad AFTER DELETE ON correspondence_index BEGIN
            INSERT INTO correspondence_fts(correspondence_fts, rowid, source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category)
            VALUES ('delete', old.id, old.source, old.sender_or_owner, old.title_or_subject, old.snippet_or_body, old.labels_or_path, old.category);
        END;
        CREATE TRIGGER IF NOT EXISTS corr_au AFTER UPDATE ON correspondence_index BEGIN
            INSERT INTO correspondence_fts(correspondence_fts, rowid, source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category)
            VALUES ('delete', old.id, old.source, old.sender_or_owner, old.title_or_subject, old.snippet_or_body, old.labels_or_path, old.category);
            INSERT INTO correspondence_fts(rowid, source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category)
            VALUES (new.id, new.source, new.sender_or_owner, new.title_or_subject, new.snippet_or_body, new.labels_or_path, new.category);
        END;

        CREATE TABLE IF NOT EXISTS obligations_and_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL DEFAULT 'account',
            name TEXT NOT NULL,
            identifier TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            key_date TEXT NOT NULL DEFAULT '',
            portal_url TEXT NOT NULL DEFAULT '',
            drive_file_id TEXT NOT NULL DEFAULT '',
            contact_info TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        CREATE TABLE IF NOT EXISTS sync_state (
            source TEXT PRIMARY KEY,
            cursor TEXT NOT NULL DEFAULT '',
            total_ingested INTEGER NOT NULL DEFAULT 0,
            last_delta_count INTEGER NOT NULL DEFAULT 0,
            last_status TEXT NOT NULL DEFAULT 'never',
            last_error TEXT NOT NULL DEFAULT '',
            last_sync_at TEXT NOT NULL DEFAULT '',
            host TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS action_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT,
            action_slug TEXT NOT NULL,
            event_type TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT 'antigravity',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX IF NOT EXISTS idx_action_events_slug ON action_events(action_slug, created_at DESC);

        CREATE TABLE IF NOT EXISTS briefing_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generated_at TEXT NOT NULL,
            host TEXT NOT NULL DEFAULT '',
            summary_md TEXT NOT NULL DEFAULT '',
            metrics_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS sync_tombstones (
            entity_type TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            deleted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY(entity_type, entity_key)
        );
        """
    )
    conn.commit()
    lar.ensure_agent_schema(conn)
    lc.ensure_cleaner_schema(conn)
    lf.ensure_finance_schema(conn)
    migrate_db(conn)
    try:
        pconn = pm.init_db(data_dir)
        pconn.close()
    except Exception:
        pass
    return conn


def migrate_db(conn: sqlite3.Connection) -> int:
    """Idempotent schema migrations gated by PRAGMA user_version (0 -> 1)."""
    cur_ver = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(action_events)").fetchall()}

    if cur_ver < 1 or "event_id" not in cols or "actor" not in cols:
        if "event_id" not in cols:
            conn.execute("ALTER TABLE action_events ADD COLUMN event_id TEXT")
        if "actor" not in cols:
            conn.execute("ALTER TABLE action_events ADD COLUMN actor TEXT NOT NULL DEFAULT 'antigravity'")

        # Backfill deterministic SHA-256 event_id for legacy rows (includes host + id so same-second rows stay unique)
        host = hostname_id()
        missing = conn.execute(
            "SELECT id, action_slug, event_type, detail, created_at FROM action_events WHERE event_id IS NULL OR event_id = ''"
        ).fetchall()
        for r in missing:
            raw = f"{host}|{r['id']}|{r['action_slug']}|{r['event_type']}|{r['detail']}|{r['created_at']}"
            eid = "ev-legacy-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
            conn.execute("UPDATE action_events SET event_id = ? WHERE id = ?", (eid, r["id"]))

        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_action_events_event_id ON action_events(event_id)"
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return SCHEMA_VERSION

    # Ensure unique index exists even if already at SCHEMA_VERSION
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_action_events_event_id ON action_events(event_id)"
    )
    conn.commit()
    return cur_ver


def log_action_event(
    conn: sqlite3.Connection,
    action_slug: str,
    event_type: str,
    detail: str = "",
    *,
    actor: str = "antigravity",
    event_id: str = "",
    idempotency_key: str = "",
    created_at: str = "",
) -> Dict[str, Any]:
    """Insert an idempotent audit event into action_events with UUID/derived event_id and actor."""
    eid = (event_id or "").strip() or derive_idempotent_id("ev", idempotency_key)
    ts = normalize_utc_iso(created_at) or utc_now_iso()
    actor_val = (actor or "antigravity").strip() or "antigravity"
    cur = conn.execute(
        """
        INSERT INTO action_events(event_id, action_slug, event_type, detail, actor, created_at)
        VALUES(?, ?, ?, ?, ?, ?)
        ON CONFLICT(event_id) DO NOTHING
        """,
        (eid, action_slug, event_type, detail, actor_val, ts),
    )
    return {"event_id": eid, "inserted": cur.rowcount > 0, "actor": actor_val, "created_at": ts}


def _read_sibling_ledgers(data_dir: Path) -> Dict[str, Any]:
    """Read Privacy Command Center summary (privacy_cases.db) and Cortex Standing Intents (cortex.db)."""
    out: Dict[str, Any] = {
        "privacy": {
            "available": False,
            "open_ccpa": 0,
            "debt_cases": [],
            "urgent_ccpa": [],
            "rotate_p0": 0,
            "rotate_p1": 0,
            "needs_rotation_total": 0,
            "total_in_1password": 0,
            "has_passkey": 0,
            "passkey_available": 0,
            "brokers_cleared": 0,
            "total_brokers": 0,
            "accounts_deleted": 0,
            "accounts_unreviewed": 0,
            "active_leaks": 0,
            "osint_reappeared": 0,
            "spam_violations": 0,
            "last_op_sync": "",
        },
        "cortex": {"available": False, "standing_intents": []},
    }
    priv_db = data_dir / "life_os.db"
    if not priv_db.exists():
        priv_db = data_dir / "privacy_cases.db"
    if priv_db.exists():
        try:
            pc = sqlite3.connect(f"file:{priv_db}?mode=ro", uri=True, timeout=5.0)
            pc.row_factory = sqlite3.Row
            has_ccpa = pc.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ccpa_cases'").fetchone()
            if not has_ccpa and (data_dir / "privacy_cases.db").exists():
                pc.close()
                pc = sqlite3.connect(f"file:{data_dir / 'privacy_cases.db'}?mode=ro", uri=True, timeout=5.0)
                pc.row_factory = sqlite3.Row
                has_ccpa = pc.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ccpa_cases'").fetchone()
            if not has_ccpa:
                pc.close()
            else:
                out["privacy"]["available"] = True
                out["privacy"]["open_ccpa"] = pc.execute(
                    "SELECT COUNT(*) FROM ccpa_cases WHERE status NOT IN ('completed','verified_removed')"
                ).fetchone()[0]
                out["privacy"]["urgent_ccpa"] = [
                    dict(r)
                    for r in pc.execute(
                        "SELECT broker, status, sent_date, deadline_45d, ticket_ref, optout_url, next_action FROM ccpa_cases "
                        "WHERE status NOT IN ('completed','verified_removed') "
                        "ORDER BY CASE status WHEN 'action_required' THEN 1 WHEN 'needs_reply' THEN 2 "
                        "WHEN 'escalated' THEN 3 WHEN 'blocked_captcha' THEN 4 WHEN 'portal_required' THEN 5 ELSE 6 END, "
                        "deadline_45d ASC LIMIT 25"
                    ).fetchall()
                ]
                out["privacy"]["debt_cases"] = [
                    dict(r)
                    for r in pc.execute(
                        "SELECT collector_name, original_creditor, claimed_balance, status, is_time_barred, "
                        "cra_dispute_deadline_30d, fdcpa_sol_1yr_cutoff, next_action FROM debt_collector_cases ORDER BY is_time_barred ASC, id ASC"
                    ).fetchall()
                ]
                try:
                    psum = pm.build_summary(pc, local_today().strftime("%Y-%m-%d"))
                    p2 = psum.get("pillar_2_email_spam_hygiene") or {}
                    p3 = psum.get("pillar_3_selective_account_removal") or {}
                    p4 = psum.get("pillar_4_broker_umbrella_coverage") or {}
                    p5 = psum.get("pillar_5_data_sharing_and_osint") or {}
                    p7 = psum.get("pillar_7_password_and_1p_hygiene") or {}
                    del_by = p3.get("by_deletion_status") or {}
                    dec_by = p3.get("by_user_decision") or {}
                    out["privacy"].update(
                        {
                            "rotate_p0": int(p7.get("rotate_p0") or 0),
                            "rotate_p1": int(p7.get("rotate_p1") or 0),
                            "needs_rotation_total": int(p7.get("needs_rotation_total") or 0),
                            "total_in_1password": int(p7.get("total_in_1password") or 0),
                            "has_passkey": int(p7.get("has_passkey") or 0),
                            "passkey_available": int(p7.get("passkey_available") or 0),
                            "brokers_cleared": int(p4.get("suppressed_or_removed") or 0),
                            "total_brokers": int(p4.get("total_brokers") or 0),
                            "accounts_deleted": int(del_by.get("deleted") or 0) + int(del_by.get("archived_in_1p") or 0),
                            "accounts_unreviewed": int(dec_by.get("unreviewed") or 0),
                            "active_leaks": int(p5.get("active_sharing_edges") or 0),
                            "osint_reappeared": int(p5.get("osint_reappeared_alerts") or 0),
                            "spam_violations": int(p2.get("can_spam_violation_senders") or 0),
                            "last_op_sync": str(p7.get("last_op_sync") or ""),
                        }
                    )
                except Exception:
                    pass
                pc.close()
        except Exception as exc:
            out["privacy"]["error"] = str(exc)

    cort_db = data_dir / "cortex.db"
    if cort_db.exists():
        try:
            cc = sqlite3.connect(f"file:{cort_db}?mode=ro", uri=True, timeout=5.0)
            cc.row_factory = sqlite3.Row
            out["cortex"]["available"] = True
            out["cortex"]["standing_intents"] = [
                dict(r)
                for r in cc.execute(
                    "SELECT id, title, directive, cadence_hint, status, priority, last_checked_at "
                    "FROM standing_intents WHERE status = 'active' ORDER BY priority ASC, id DESC LIMIT 20"
                ).fetchall()
            ]
            cc.close()
        except Exception as exc:
            out["cortex"]["error"] = str(exc)
    return out


def upsert_action_item(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    title = (data.get("title") or "").strip()
    slug = (data.get("slug") or "").strip() or slugify(title)
    if not slug:
        raise ValueError("title or slug is required")

    actor = (data.get("actor") or "antigravity").strip() or "antigravity"
    idempotency_key = (data.get("idempotency_key") or "").strip()
    explicit_event_id = (data.get("event_id") or "").strip()
    ev_id = explicit_event_id or (derive_idempotent_id("ev-act", idempotency_key) if idempotency_key else "")

    if ev_id:
        prior_ev = conn.execute(
            "SELECT event_id, action_slug FROM action_events WHERE event_id = ?",
            (ev_id,),
        ).fetchone()
        if prior_ev:
            prior_row = conn.execute(
                "SELECT * FROM action_items WHERE slug = ?",
                (prior_ev["action_slug"],),
            ).fetchone()
            if prior_row:
                out = dict(prior_row)
                out["event_id"] = ev_id
                out["actor"] = actor
                out["idempotent_replay"] = True
                return out

    existing = conn.execute("SELECT * FROM action_items WHERE slug = ?", (slug,)).fetchone()
    if not title and existing:
        title = existing["title"]
    if not title:
        raise ValueError("title is required for new action item")

    def pick(key: str, default: str = "") -> str:
        if key in data and data[key] is not None:
            v = str(data[key]).strip()
            if v != "" or key in ("due_date", "snooze_until", "tags"):
                return v
        return existing[key] if existing else default

    domain = pick("domain", "work_projects")
    priority = pick("priority", "P1").upper()
    if priority not in PRIORITIES:
        priority = "P1"
    status = pick("status", "open").lower()
    due_date = pick("due_date", "")
    summary = pick("summary", "")
    next_step = pick("next_step", "")
    owner = pick("owner", "mischa")
    tags = pick("tags", "")
    snooze_until = pick("snooze_until", "")

    if "amount_usd" in data and data["amount_usd"] not in (None, ""):
        try:
            amount_usd = float(data["amount_usd"])
        except Exception:
            amount_usd = existing["amount_usd"] if existing else None
    else:
        amount_usd = existing["amount_usd"] if existing else None

    if "source_refs" in data and data["source_refs"] is not None:
        raw_refs = data["source_refs"]
        if isinstance(raw_refs, str):
            try:
                raw_refs = json.loads(raw_refs)
            except Exception:
                raw_refs = [raw_refs] if raw_refs.strip() else []
        if existing and data.get("merge_refs", True):
            try:
                old_refs = json.loads(existing["source_refs"] or "[]")
            except Exception:
                old_refs = []
            seen = {json.dumps(x, sort_keys=True) for x in old_refs}
            for item in raw_refs:
                key = json.dumps(item, sort_keys=True)
                if key not in seen:
                    old_refs.append(item)
                    seen.add(key)
            source_refs = json.dumps(old_refs)
        else:
            source_refs = json.dumps(raw_refs)
    else:
        source_refs = existing["source_refs"] if existing else "[]"

    auto_detected = int(bool(data["auto_detected"])) if "auto_detected" in data else (existing["auto_detected"] if existing else 0)
    now_ts = monotonic_utc_iso(existing["updated_at"] if existing else None)
    completed_at = existing["completed_at"] if existing else ""
    if status in ("done", "dismissed") and not completed_at:
        completed_at = now_ts
    elif status not in ("done", "dismissed"):
        completed_at = ""

    created_ts = (normalize_utc_iso(existing["created_at"]) or existing["created_at"]) if existing else now_ts

    conn.execute(
        """
        INSERT INTO action_items(
            slug, title, domain, priority, status, due_date, amount_usd,
            summary, next_step, source_refs, owner, tags, auto_detected,
            snooze_until, created_at, updated_at, completed_at
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(slug) DO UPDATE SET
            title=excluded.title, domain=excluded.domain, priority=excluded.priority,
            status=excluded.status, due_date=excluded.due_date, amount_usd=excluded.amount_usd,
            summary=excluded.summary, next_step=excluded.next_step, source_refs=excluded.source_refs,
            owner=excluded.owner, tags=excluded.tags, auto_detected=excluded.auto_detected,
            snooze_until=excluded.snooze_until, updated_at=excluded.updated_at,
            completed_at=excluded.completed_at
        """,
        (
            slug, title, domain, priority, status, due_date, amount_usd,
            summary, next_step, source_refs, owner, tags, auto_detected,
            snooze_until, created_ts, now_ts, completed_at,
        ),
    )
    event_note = (data.get("event_note") or "").strip()
    ev_type = "updated" if existing else "created"
    if existing and existing["status"] != status:
        ev_type = f"status:{status}"
    ev_res = log_action_event(
        conn,
        slug,
        ev_type,
        event_note or f"{priority} {status} — {title[:120]}",
        actor=actor,
        event_id=ev_id,
        created_at=now_ts,
    )
    conn.commit()
    out = dict(conn.execute("SELECT * FROM action_items WHERE slug = ?", (slug,)).fetchone())
    out["event_id"] = ev_res["event_id"]
    out["actor"] = actor
    out["idempotent_replay"] = False
    return out


def upsert_obligation(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    name = (data.get("name") or "").strip()
    slug = (data.get("slug") or "").strip() or slugify(name, "vault")

    actor = (data.get("actor") or "antigravity").strip() or "antigravity"
    idempotency_key = (data.get("idempotency_key") or "").strip()
    explicit_event_id = (data.get("event_id") or "").strip()
    ev_id = explicit_event_id or (derive_idempotent_id("ev-obl", idempotency_key) if idempotency_key else "")

    if ev_id:
        prior_ev = conn.execute(
            "SELECT event_id, action_slug FROM action_events WHERE event_id = ?",
            (ev_id,),
        ).fetchone()
        if prior_ev:
            prior_row = conn.execute(
                "SELECT * FROM obligations_and_accounts WHERE slug = ?",
                (prior_ev["action_slug"],),
            ).fetchone()
            if prior_row:
                out = dict(prior_row)
                out["event_id"] = ev_id
                out["actor"] = actor
                out["idempotent_replay"] = True
                return out

    existing = conn.execute("SELECT * FROM obligations_and_accounts WHERE slug = ?", (slug,)).fetchone()
    if not name and existing:
        name = existing["name"]
    if not name:
        raise ValueError("name or slug is required")

    def pick(key: str, default: str = "") -> str:
        if key in data and data[key] is not None:
            v = str(data[key]).strip()
            if v != "" or key in ("key_date", "portal_url", "drive_file_id"):
                return v
        return existing[key] if existing else default

    now_ts = monotonic_utc_iso(existing["updated_at"] if existing else None)
    category = pick("category", "account")
    status = pick("status", "active")
    conn.execute(
        """
        INSERT INTO obligations_and_accounts(
            slug, category, name, identifier, status, key_date,
            portal_url, drive_file_id, contact_info, details, updated_at
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(slug) DO UPDATE SET
            category=excluded.category, name=excluded.name, identifier=excluded.identifier,
            status=excluded.status, key_date=excluded.key_date, portal_url=excluded.portal_url,
            drive_file_id=excluded.drive_file_id, contact_info=excluded.contact_info,
            details=excluded.details, updated_at=excluded.updated_at
        """,
        (
            slug, category, name, pick("identifier"),
            status, pick("key_date"), pick("portal_url"),
            pick("drive_file_id"), pick("contact_info"), pick("details"), now_ts,
        ),
    )
    event_note = (data.get("event_note") or "").strip()
    ev_type = "obligation_updated" if existing else "obligation_created"
    ev_res = log_action_event(
        conn,
        slug,
        ev_type,
        event_note or f"{category} {status} — {name[:120]}",
        actor=actor,
        event_id=ev_id,
        created_at=now_ts,
    )
    conn.commit()
    out = dict(conn.execute("SELECT * FROM obligations_and_accounts WHERE slug = ?", (slug,)).fetchone())
    out["event_id"] = ev_res["event_id"]
    out["actor"] = actor
    out["idempotent_replay"] = False
    return out


def log_agent_run(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    """Record a completed external/chat agent_runs trace (e.g. Grok Bot) + idempotent action_events row."""
    lar.ensure_agent_schema(conn)
    action_slug = (data.get("action_slug") or data.get("slug") or "").strip()
    if not action_slug:
        raise ValueError("action_slug is required")
    note = (data.get("result_md") if "result_md" in data else data.get("note") or "").strip()
    if not note:
        raise ValueError("note / result_md is required")

    host = (data.get("host") or "grok-bot").strip() or "grok-bot"
    playbook = (data.get("playbook") or "grok").strip() or "grok"
    execution_mode = (data.get("execution_mode") or "chat").strip() or "chat"
    status = (data.get("status") or "completed").strip().lower()
    if status not in ("completed", "needs_input", "failed"):
        status = "completed"

    idempotency_key = (data.get("idempotency_key") or "").strip()
    run_id = (data.get("run_id") or "").strip() or derive_idempotent_id("lrun-grok", idempotency_key)
    ev_id = derive_idempotent_id("ev-run", idempotency_key) if idempotency_key else derive_idempotent_id("ev-run")

    existing_run = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
    if existing_run:
        out = dict(existing_run)
        out["event_id"] = ev_id
        out["idempotent_replay"] = True
        return out

    action_title = (data.get("action_title") or data.get("title") or "").strip()
    if not action_title:
        arow = conn.execute("SELECT title FROM action_items WHERE slug = ?", (action_slug,)).fetchone()
        if arow:
            action_title = arow["title"]
        else:
            vrow = conn.execute("SELECT name FROM obligations_and_accounts WHERE slug = ?", (action_slug,)).fetchone()
            action_title = vrow["name"] if vrow else action_slug

    now_ts = utc_now_iso()
    handoff_md = (data.get("handoff_md") or "").strip()
    conv_id = (data.get("conversation_id") or "").strip()
    error_txt = (data.get("error") or "").strip()
    duration_ms = data.get("duration_ms")
    if duration_ms is not None and duration_ms != "":
        try:
            duration_ms = int(duration_ms)
        except Exception:
            duration_ms = None
    else:
        duration_ms = None

    steps = [{"ts": now_ts, "kind": "done", "label": f"Logged via {host} ({playbook}/{execution_mode})", "state": "DONE"}]
    current_step = (data.get("current_step") or f"Completed via {host}").strip()

    conn.execute(
        """
        INSERT INTO agent_runs(
            run_id, action_slug, action_title, playbook, execution_mode, host,
            status, pid, conversation_id, prompt, current_step, steps_json,
            result_md, handoff_md, error, duration_ms, tokens_total,
            started_at, updated_at, finished_at
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, NULL, ?, '', ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
        """,
        (
            run_id,
            action_slug,
            action_title,
            playbook,
            execution_mode,
            host,
            status,
            conv_id,
            current_step,
            json.dumps(steps),
            note[:48000],
            handoff_md[:3000],
            error_txt[:1500],
            duration_ms,
            now_ts,
            now_ts,
            now_ts,
        ),
    )
    ev_res = log_action_event(
        conn,
        action_slug,
        "agent_logged",
        f"Run {run_id} ({host}/{playbook}/{execution_mode}): {note[:240]}",
        actor=host,
        event_id=ev_id,
        created_at=now_ts,
    )
    conn.commit()
    out = dict(conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone())
    out["event_id"] = ev_res["event_id"]
    out["idempotent_replay"] = False
    return out


def _safe_fts_query(raw: str) -> str:
    parts = re.findall(r"OR|AND|[A-Za-z0-9_@.-]+", raw or "")
    out: List[str] = []
    for tok in parts[:16]:
        if tok in ("OR", "AND"):
            if out and out[-1] not in ("OR", "AND"):
                out.append(tok)
        elif len(tok) >= 2:
            if out and out[-1] not in ("OR", "AND"):
                out.append("AND")
            out.append(f'"{tok}"*')
    while out and out[-1] in ("OR", "AND"):
        out.pop()
    return " ".join(out) if out else '""'


def search_all(
    conn: sqlite3.Connection,
    query: str,
    source_filter: str = "",
    limit: int = 40,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    q = (query or "").strip()
    limit = max(1, min(int(limit or 40), 120))
    if not q:
        return {"query": "", "actions": [], "correspondence": [], "vault": [], "transactions": [], "privacy": {}}

    fts_q = _safe_fts_query(q)
    like_q = f"%{q}%"

    try:
        actions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT a.* FROM action_items_fts f
                JOIN action_items a ON a.id = f.rowid
                WHERE action_items_fts MATCH ?
                ORDER BY bm25(action_items_fts), a.priority ASC LIMIT ?
                """,
                (fts_q, min(limit, 30)),
            ).fetchall()
        ]
    except Exception:
        actions = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM action_items WHERE title LIKE ? OR summary LIKE ? OR next_step LIKE ? OR tags LIKE ? LIMIT ?",
                (like_q, like_q, like_q, like_q, min(limit, 30)),
            ).fetchall()
        ]

    src_clause = ""
    params: List[Any] = [fts_q]
    if source_filter and source_filter != "all":
        src_clause = " AND c.source = ?"
        params.append(source_filter)
    params.append(limit)

    try:
        corr = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT c.id, c.source, c.external_id, c.thread_id, c.timestamp,
                       c.sender_or_owner, c.title_or_subject,
                       substr(c.snippet_or_body, 1, 360) AS snippet_or_body,
                       c.labels_or_path, c.url, c.mime_type, c.importance_score,
                       c.category, c.triage_status, c.linked_action_slug
                FROM correspondence_fts f
                JOIN correspondence_index c ON c.id = f.rowid
                WHERE correspondence_fts MATCH ?{src_clause}
                ORDER BY bm25(correspondence_fts), c.timestamp DESC LIMIT ?
                """,
                params,
            ).fetchall()
        ]
    except Exception:
        l_params: List[Any] = [like_q, like_q, like_q, like_q]
        l_src = ""
        if source_filter and source_filter != "all":
            l_src = " AND source = ?"
            l_params.append(source_filter)
        l_params.append(limit)
        corr = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT id, source, external_id, thread_id, timestamp, sender_or_owner,
                       title_or_subject, substr(snippet_or_body, 1, 360) AS snippet_or_body,
                       labels_or_path, url, mime_type, importance_score, category,
                       triage_status, linked_action_slug
                FROM correspondence_index
                WHERE (title_or_subject LIKE ? OR snippet_or_body LIKE ? OR sender_or_owner LIKE ? OR labels_or_path LIKE ?){l_src}
                ORDER BY timestamp DESC LIMIT ?
                """,
                l_params,
            ).fetchall()
        ]

    vault = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM obligations_and_accounts
            WHERE name LIKE ? OR identifier LIKE ? OR details LIKE ? OR contact_info LIKE ?
            ORDER BY updated_at DESC LIMIT 25
            """,
            (like_q, like_q, like_q, like_q),
        ).fetchall()
    ]
    fin_txns = lf.query_transactions(conn, query=q, limit=min(limit, 30)) if (not source_filter or source_filter in ("all", "plaid", "money")) else []
    priv_hits: Dict[str, Any] = {}
    if not source_filter or source_filter in ("all", "privacy"):
        try:
            dd = data_dir or DEFAULT_DATA_DIR
            pconn = pm.init_db(dd)
            priv_hits = pm.search_privacy(pconn, q, limit=min(limit, 25))
            pconn.close()
        except Exception:
            priv_hits = {}
    if source_filter == "privacy":
        return {"query": q, "actions": [a for a in actions if a.get("domain") in ("privacy_security", "legal_debt")], "correspondence": [], "vault": [], "transactions": [], "privacy": priv_hits}
    return {"query": q, "actions": actions, "correspondence": corr, "vault": vault, "transactions": fin_txns, "privacy": priv_hits}


def _strip_yaml_frontmatter(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("---"):
        # Handle both multi-line YAML frontmatter and single-line flattened frontmatter
        m = re.match(r"^---\s*\n[\s\S]*?\n---\s*(?:\n|$)", s)
        if m:
            return s[m.end():].strip()
        m2 = re.match(r"^---\s+generated_by:.*?---\s*", s)
        if m2:
            return s[m2.end():].strip()
    return s


def _extract_md_heading(text: str, filename: str = "") -> str:
    stem = Path(filename).stem.lower() if filename else ""
    for line in (text or "").splitlines()[:8]:
        m = re.match(r"^#{1,3}\s+(.+)$", line.strip())
        if m:
            h = re.split(r"\s+(?:##|---|>)\s+", m.group(1).strip())[0].strip()[:90]
            if h and h.lower() != stem:
                return h
    m_inline = re.search(r"(?:^|\s)#\s+([^#\n>]{3,90})", (text or "")[:220])
    if m_inline:
        h = re.split(r"\s+(?:##|---|>)\s+", m_inline.group(1).strip())[0].strip().rstrip("#").strip()[:90]
        if h and h.lower() != stem:
            return h
    return ""


def _parse_yaml_frontmatter(text: str) -> Dict[str, str]:
    s = (text or "").strip()
    meta: Dict[str, str] = {}
    if not s.startswith("---"):
        return meta
    m = re.match(r"^---\s*\n([\s\S]*?)\n---", s)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip().strip('"').strip("'")
    else:
        m2 = re.match(r"^---\s+(.*?)---", s)
        if m2:
            for k, v in re.findall(r'([a-zA-Z0-9_]+):\s*("[^"]*"|\S+)', m2.group(1)):
                meta[k] = v.strip('"').strip("'")
    return meta


def _preview_drive_doc(
    conn: sqlite3.Connection,
    *,
    doc_id: int = 0,
    external_id: str = "",
    fetch_live: bool = False,
) -> Dict[str, Any]:
    row = None
    if doc_id:
        row = conn.execute("SELECT * FROM correspondence_index WHERE id = ? AND source = 'gdrive'", (doc_id,)).fetchone()
    elif external_id:
        row = conn.execute("SELECT * FROM correspondence_index WHERE external_id = ? AND source = 'gdrive' LIMIT 1", (external_id,)).fetchone()
    if not row:
        raise ValueError("Drive document not found in Life OS index")
    d = dict(row)
    raw = str(d.get("snippet_or_body") or "")
    title = str(d.get("title_or_subject") or "")
    mt = str(d.get("mime_type") or "")
    ext_id = str(d.get("external_id") or "")
    source_of_body = "sqlite"

    # If it's a Cortex Vault markdown file, read full crisp local file if available (for complete body + unflattened newlines!)
    is_cortex = ("generated_by: cortex-dream" in raw) or ("Cortex Sovereign Knowledge Vault" in raw) or ("Antigravity Reports & Audits Archive" in raw)
    vault_root = Path.home() / "Documents" / "Cortex-Vault"
    if is_cortex and vault_root.is_dir() and title.endswith(".md"):
        try:
            candidates = list(vault_root.rglob(title))
            if candidates:
                best = candidates[0]
                if len(candidates) > 1:
                    # Disambiguate e.g. README.md at root vs Reports/README.md using snippet overlap
                    for c in candidates:
                        txt_c = c.read_text(encoding="utf-8", errors="replace")[:500]
                        if ("Reports & Audits Archive" in raw and "Reports & Audits Archive" in txt_c) or (
                            "Cortex Sovereign Knowledge Vault" in raw and "Cortex Sovereign Knowledge Vault" in txt_c
                        ):
                            best = c
                            break
                full_local = best.read_text(encoding="utf-8", errors="replace")
                if len(full_local) > 20:
                    raw = full_local[:32000]
                    source_of_body = f"local_cortex_vault:{best.relative_to(vault_root)}"
        except Exception:
            pass

    # Optional live fetch from Google Drive via gdrive CLI if requested or stub snippet
    is_stub = (len(raw.strip()) < 90) and ("(" in raw and ")" in raw)
    if (fetch_live or is_stub) and source_of_body == "sqlite" and ext_id:
        gdrive_bin = shutil.which("gdrive")
        if not gdrive_bin:
            cand = Path.home() / ".gemini" / "antigravity" / "bin" / ("gdrive.cmd" if sys.platform == "win32" else "gdrive")
            if cand.is_file():
                gdrive_bin = str(cand)
        if gdrive_bin and (
            mt in ("application/vnd.google-apps.document", "application/vnd.google-apps.spreadsheet", "text/markdown", "text/plain", "text/csv", "application/json", "text/html")
            or title.lower().endswith((".md", ".txt", ".csv", ".json", ".html", ".log"))
        ):
            try:
                with tempfile.TemporaryDirectory() as tmpd:
                    outp = Path(tmpd) / "preview.txt"
                    if mt == "application/vnd.google-apps.document":
                        cmd = [gdrive_bin, "readonly", "export", ext_id, str(outp), "--format", "txt"]
                    elif mt == "application/vnd.google-apps.spreadsheet":
                        cmd = [gdrive_bin, "readonly", "export", ext_id, str(outp), "--format", "csv"]
                    else:
                        cmd = [gdrive_bin, "readonly", "download", ext_id, str(outp)]
                    p = subprocess.run(
                        cmd,
                        capture_output=True,
                        timeout=18,
                        creationflags=0x08000000 if sys.platform == "win32" else 0,
                    )
                    if p.returncode == 0 and outp.exists() and outp.stat().st_size < 500_000:
                        fetched = outp.read_text(encoding="utf-8", errors="replace")[:24000]
                        if fetched.strip():
                            raw = fetched
                            source_of_body = "gdrive_live"
                            # Cache preview back into SQLite for instant subsequent opens
                            conn.execute(
                                "UPDATE correspondence_index SET snippet_or_body = ?, updated_at = ? WHERE id = ?",
                                (fetched[:8000], utc_now_iso(), d["id"]),
                            )
                            conn.commit()
            except Exception:
                pass

    fm = _parse_yaml_frontmatter(raw)
    body_clean = _strip_yaml_frontmatter(raw)
    heading = _extract_md_heading(body_clean)
    return {
        "ok": True,
        "id": d["id"],
        "external_id": ext_id,
        "title": title,
        "heading": heading,
        "mime_type": mt,
        "category": d.get("category") or "",
        "labels_or_path": d.get("labels_or_path") or "",
        "timestamp": d.get("timestamp") or "",
        "url": d.get("url") or "",
        "is_cortex": is_cortex or bool(fm.get("generated_by")),
        "frontmatter": fm,
        "body": body_clean[:24000],
        "body_len": len(body_clean),
        "source_of_body": source_of_body,
    }


def _try_create_antigravity_conversation(title: str, prompt: str, tags: Optional[List[str]] = None) -> Dict[str, Any]:
    """Best-effort call to Antigravity's local ConversationService/CreateConversation if LS env vars are present."""
    addr = (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf:
        return {"ok": False, "available": False, "reason": "ConversationService env not injected into MCP process"}
    payload: Dict[str, Any] = {
        "title": title[:80],
        "tags": tags or ["life-os"],
        "prompt": [{"text": prompt}],
    }
    proj = (os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    if proj:
        payload["projectId"] = proj
    try:
        req = urllib.request.Request(
            f"http://{addr}/product.v1.ConversationService/CreateConversation",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw.strip() else {}
        conv = data.get("conversation") or data
        cid = str(conv.get("id") or "")
        return {"ok": bool(cid), "available": True, "conversation_id": cid, "title": title[:80]}
    except Exception as exc:
        return {"ok": False, "available": True, "reason": f"{type(exc).__name__}: {exc}"}


def _clean_preview_line(md: str, limit: int = 125) -> str:
    for raw in (md or "").splitlines():
        s = re.sub(r"^[#>*\-\d.)\s]+", "", raw).strip()
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        s = re.sub(r"`([^`]+)`", r"\1", s)
        if len(s) >= 8:
            return s[:limit] + ("…" if len(s) > limit else "")
    return ""


def _format_run_row(r: Any, *, full: bool = False, compact: bool = False) -> Dict[str, Any]:
    d = dict(r)
    try:
        steps = json.loads(d.pop("steps_json", "[]") or "[]")
    except Exception:
        steps = []
    d["is_system"] = d.get("action_slug") in lar.SYSTEM_SLUGS
    d["step_count"] = len(steps)
    st = d.get("status") or ""
    raw_err = str(d.get("error") or "")
    raw_err_low = raw_err.lower()
    d["is_missing_session"] = ("conversation" in raw_err_low and "not found" in raw_err_low)
    d["is_timeout"] = ("timed out" in (d.get("current_step") or "").lower()) or ("minute limit" in raw_err_low) or ("time limit" in raw_err_low) or ("paused at" in (d.get("current_step") or "").lower())
    last_good = next((str(s.get("label") or "") for s in reversed(steps) if s.get("kind") != "error" and s.get("label")), "")
    if st == "failed":
        err_line = _clean_preview_line(raw_err, 115)
        cs = d.get("current_step") or ""
        if d["is_missing_session"]:
            d["status_detail"] = "Prior session not found on this host (created on peer or pruned) — click Retry Fresh"
        elif "Last:" in cs:
            d["status_detail"] = cs
        elif last_good and ("Timed out" in cs or "Paused at" in cs):
            d["status_detail"] = f"{cs} · Last: {last_good[:70]}"
        elif err_line:
            d["status_detail"] = err_line
        else:
            d["status_detail"] = cs or "Failed"
    elif st == "needs_input":
        d["status_detail"] = _clean_preview_line(d.get("handoff_md") or "", 125) or d.get("current_step") or "Handoff ready"
    elif st in ("running", "queued"):
        cs = d.get("current_step") or ""
        res_lines = [l for l in (d.get("result_md") or "").splitlines() if len(l.strip()) >= 12]
        narr = _clean_preview_line(res_lines[-1], 95) if res_lines else ""
        if narr and narr[:28] not in cs:
            d["status_detail"] = f"{cs} — {narr}" if cs else narr
        else:
            d["status_detail"] = cs
    else:
        d["status_detail"] = d.get("current_step") or ""
    if compact:
        d["steps"] = steps[-6:] if st in ("queued", "running") else []
        d.pop("prompt", None)
        res_md = d.get("result_md") or ""
        d["has_more_output"] = len(res_md) > 900
        d["result_md"] = res_md[:900] + ("\n\n*(click Load Full Output to read more)*" if len(res_md) > 900 else "")
        d["handoff_md"] = (d.get("handoff_md") or "")[:900]
        return d
    d["steps"] = steps
    if not full:
        d.pop("prompt", None)
        res_md = d.get("result_md") or ""
        d["has_more_output"] = len(res_md) > 4000
        if len(res_md) > 4000:
            d["result_md"] = res_md[:4000] + "\n\n*(truncated — click Load Full Output to inspect)*"
    else:
        d["has_more_output"] = False
    return d


def _auto_unsnooze(conn: sqlite3.Connection, today_iso: str) -> int:
    cur = conn.execute(
        """
        UPDATE action_items
        SET status = 'open', snooze_until = '', updated_at = ?
        WHERE status = 'snoozed' AND snooze_until != '' AND snooze_until <= ?
        """,
        (utc_now_iso(), today_iso),
    )
    if cur.rowcount > 0:
        conn.commit()
    return cur.rowcount


def _record_and_diff_briefing(conn: sqlite3.Connection, today_iso: str, kpis: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Record 1 daily metrics snapshot and compute delta vs previous day's snapshot."""
    try:
        metrics = {
            "day": today_iso,
            "open_actions": kpis.get("open_actions", 0),
            "done_actions": kpis.get("done_actions", 0),
            "p0_critical": kpis.get("p0_critical", 0),
            "overdue": kpis.get("overdue", 0),
            "new_signals": kpis.get("new_signals", 0),
            "net_worth": kpis.get("net_worth", 0.0),
            "archived_7d": kpis.get("archived_7d", 0),
        }
        today_row = conn.execute(
            "SELECT id FROM briefing_snapshots WHERE substr(generated_at, 1, 10) = ? ORDER BY id DESC LIMIT 1",
            (today_iso,),
        ).fetchone()
        if not today_row:
            conn.execute(
                "INSERT INTO briefing_snapshots(generated_at, host, summary_md, metrics_json) VALUES(?, ?, '', ?)",
                (f"{today_iso}T{datetime.now(timezone.utc).strftime('%H:%M:%SZ')}", hostname_id(), json.dumps(metrics)),
            )
            conn.commit()
        prev_row = conn.execute(
            "SELECT generated_at, metrics_json FROM briefing_snapshots WHERE substr(generated_at, 1, 10) < ? ORDER BY id DESC LIMIT 1",
            (today_iso,),
        ).fetchone()
        if not prev_row:
            return None
        prev_m = json.loads(prev_row["metrics_json"] or "{}")
        return {
            "since_date": (prev_row["generated_at"] or "")[:10],
            "done_delta": metrics["done_actions"] - int(prev_m.get("done_actions") or 0),
            "open_delta": metrics["open_actions"] - int(prev_m.get("open_actions") or 0),
            "p0_delta": metrics["p0_critical"] - int(prev_m.get("p0_critical") or 0),
            "signals_delta": metrics["new_signals"] - int(prev_m.get("new_signals") or 0),
            "prev_done": int(prev_m.get("done_actions") or 0),
            "cur_done": int(metrics["done_actions"]),
            "prev_signals": int(prev_m.get("new_signals") or 0),
            "cur_signals": int(metrics["new_signals"]),
            "net_worth_delta": round(float(metrics["net_worth"]) - float(prev_m.get("net_worth") or 0.0), 2),
        }
    except Exception:
        return None


def _group_beeper_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse individual Beeper messages sharing a thread_id into a single conversation card."""
    out: List[Dict[str, Any]] = []
    by_tid: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if row.get("source") != "beeper" or not row.get("thread_id"):
            out.append(row)
            continue
        tid = str(row["thread_id"])
        msg_entry = {
            "id": row["id"],
            "sender": row.get("sender_or_owner") or "",
            "timestamp": row.get("timestamp") or "",
            "body": row.get("snippet_or_body") or "",
            "triage_status": row.get("triage_status") or "",
        }
        if tid not in by_tid:
            card = dict(row)
            card["thread_count"] = 1
            card["thread_ids"] = [row["id"]]
            card["thread_messages"] = [msg_entry]
            by_tid[tid] = card
            out.append(card)
        else:
            card = by_tid[tid]
            card["thread_count"] += 1
            card["thread_ids"].append(row["id"])
            if int(row.get("importance_score") or 0) > int(card.get("importance_score") or 0):
                card["importance_score"] = row["importance_score"]
            if (row.get("timestamp") or "") > (card.get("timestamp") or ""):
                card["timestamp"] = row["timestamp"]
                card["snippet_or_body"] = row.get("snippet_or_body") or card["snippet_or_body"]
                card["sender_or_owner"] = row.get("sender_or_owner") or card["sender_or_owner"]
            if row.get("triage_status") == "new":
                card["triage_status"] = "new"
            if len(card["thread_messages"]) < 6:
                card["thread_messages"].append(msg_entry)
    return out


def build_dashboard_snapshot(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    tab: str = "all",
) -> Dict[str, Any]:
    """
    Build either the full snapshot (tab='all') or a fast, lean per-tab slice
    ('briefing', 'actions', 'calendar', 'money', 'agents', 'cleaner', 'inbox', 'drive', 'vault', 'runs_poll').
    Keeping initial open_life_hub payloads well under 150 KB avoids Antigravity's 1 MiB trajectory cap.
    """
    lar.reconcile_runs(conn)
    today = local_today()
    today_iso = today.strftime("%Y-%m-%d")
    _auto_unsnooze(conn, today_iso)
    in_3d = (today + timedelta(days=3)).strftime("%Y-%m-%d")
    in_7d = (today + timedelta(days=7)).strftime("%Y-%m-%d")
    in_14d = (today + timedelta(days=14)).strftime("%Y-%m-%d")

    want = (tab or "all").strip().lower()

    # Fast lightweight poll mode: only active + most recent runs & agent KPIs (<10 KB!)
    if want == "runs_poll":
        recent_runs = [
            _format_run_row(r, compact=True)
            for r in conn.execute(
                """
                SELECT run_id, action_slug, action_title, playbook, execution_mode, host,
                       status, pid, conversation_id, current_step, steps_json,
                       result_md, handoff_md, error, duration_ms, tokens_total,
                       started_at, updated_at, finished_at
                FROM agent_runs
                ORDER BY CASE WHEN status IN ('running', 'queued') THEN 0 ELSE 1 END,
                         started_at DESC
                LIMIT 20
                """
            ).fetchall()
        ]
        running_cnt = sum(1 for r in recent_runs if r["status"] in ("queued", "running"))
        needs_in_cnt = conn.execute(
            """
            SELECT COUNT(*) FROM agent_runs r
            WHERE r.status = 'needs_input'
              AND r.action_slug NOT IN ('__full_sync__', '__inbox_clean__')
              AND r.action_slug IN (SELECT slug FROM action_items WHERE status IN ('open', 'in_progress', 'blocked', 'waiting'))
              AND r.started_at = (SELECT MAX(r2.started_at) FROM agent_runs r2 WHERE r2.action_slug = r.action_slug)
            """
        ).fetchone()[0]
        comp_cnt = conn.execute(
            "SELECT COUNT(*) FROM agent_runs WHERE status = 'completed' AND action_slug NOT IN ('__full_sync__', '__inbox_clean__')"
        ).fetchone()[0]
        return {
            "poll_only": True,
            "as_of_local": local_now_iso(),
            "host": hostname_id(),
            "max_concurrent_agents": lar.MAX_CONCURRENT_RUNS,
            "running_agents": running_cnt,
            "needs_input_agents": needs_in_cnt,
            "completed_agents": comp_cnt,
            "runs": recent_runs,
        }

    # Fetch runs ordered by active-first, then newest started_at DESC (fixes old needs_input shadowing newer completed!)
    raw_run_rows = conn.execute(
        """
        SELECT run_id, action_slug, action_title, playbook, execution_mode, host,
               status, pid, conversation_id, current_step, steps_json,
               result_md, handoff_md, error, duration_ms, tokens_total,
               started_at, updated_at, finished_at
        FROM agent_runs
        ORDER BY CASE WHEN status IN ('running', 'queued') THEN 0 ELSE 1 END,
                 started_at DESC
        LIMIT 50
        """
    ).fetchall()

    include_full_runs = want in ("all", "agents")
    agent_runs = [_format_run_row(r, compact=not include_full_runs) for r in raw_run_rows]

    # Map slug -> most recent run (active run always wins, else strictly newest started_at DESC)
    latest_run_by_slug: Dict[str, Dict[str, Any]] = {}
    for run in agent_runs:
        s = run["action_slug"]
        if s not in latest_run_by_slug:
            latest_run_by_slug[s] = {
                "run_id": run["run_id"],
                "action_slug": s,
                "action_title": run.get("action_title", ""),
                "playbook": run.get("playbook", "autopilot"),
                "host": run.get("host", ""),
                "status": run["status"],
                "conversation_id": run.get("conversation_id", ""),
                "current_step": run.get("current_step", ""),
                "status_detail": run.get("status_detail", ""),
                "step_count": run.get("step_count", 0),
                "steps": (run.get("steps") or [])[-5:] if run["status"] in ("queued", "running") else [],
                "handoff_md": (run.get("handoff_md") or "")[:800],
                "error": (run.get("error") or "")[:400],
                "duration_ms": run.get("duration_ms"),
                "started_at": run.get("started_at", ""),
                "finished_at": run.get("finished_at", ""),
                "is_timeout": bool(run.get("is_timeout")),
                "is_missing_session": bool(run.get("is_missing_session")),
                "has_more_output": True,
            }

    # Sort active actions by Priority (P0->P3) -> Due Date (overdue/soonest first) -> Status!
    actions = []
    for r in conn.execute(
        """
        SELECT * FROM action_items
        ORDER BY
            CASE WHEN status IN ('open', 'in_progress', 'blocked', 'waiting') THEN 0
                 WHEN status = 'snoozed' THEN 1
                 WHEN status = 'done' THEN 2
                 ELSE 3 END,
            CASE priority WHEN 'P0' THEN 1 WHEN 'P1' THEN 2 WHEN 'P2' THEN 3 ELSE 4 END,
            CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC,
            CASE status WHEN 'in_progress' THEN 1 WHEN 'open' THEN 2 WHEN 'blocked' THEN 3 WHEN 'waiting' THEN 4 ELSE 5 END,
            updated_at DESC
        LIMIT 300
        """
    ).fetchall():
        item = dict(r)
        item["automation"] = lar.classify_action_automation(item)
        item["latest_run"] = latest_run_by_slug.get(item["slug"])
        actions.append(item)

    open_actions = [a for a in actions if a["status"] in ("open", "in_progress", "blocked", "waiting")]
    human_only_actions = [a for a in open_actions if (a.get("automation") or {}).get("bucket") == "human_only"]
    agent_queue_actions = [a for a in open_actions if (a.get("automation") or {}).get("bucket") != "human_only"]
    p0_open = [a for a in open_actions if a["priority"] == "P0"]
    overdue = [a for a in open_actions if a["due_date"] and a["due_date"] < today_iso]
    due_soon = [a for a in open_actions if a["due_date"] and today_iso <= a["due_date"] <= in_3d]
    due_14d = [a for a in open_actions if a["due_date"] and today_iso <= a["due_date"] <= in_14d]
    done_count = sum(1 for a in actions if a["status"] == "done")
    snoozed_count = sum(1 for a in actions if a["status"] == "snoozed")
    agent_ready_count = len(agent_queue_actions)

    # Real user-task agent counts: count ONLY active/latest unacknowledged handoffs on still-open tasks!
    open_slugs = {a["slug"] for a in open_actions}
    task_runs = [r for r in agent_runs if not r.get("is_system")]
    running_agents = sum(1 for r in agent_runs if r["status"] in ("queued", "running"))
    needs_input_agents = sum(
        1 for slug, r in latest_run_by_slug.items()
        if slug not in lar.SYSTEM_SLUGS and slug in open_slugs and r.get("status") == "needs_input"
    )
    completed_agents = sum(1 for r in task_runs if r["status"] == "completed")

    # Exact total untriaged count (grouped by Beeper thread so badge matches thread cards!)
    new_signals_total = conn.execute(
        """
        SELECT COUNT(DISTINCT CASE
            WHEN source = 'beeper' AND thread_id != '' THEN 'beeper:' || thread_id
            ELSE CAST(id AS TEXT)
        END)
        FROM correspondence_index
        WHERE triage_status = 'new' AND category != 'noise' AND importance_score >= 45
        """
    ).fetchone()[0]

    upcoming_cal_count = conn.execute(
        "SELECT COUNT(*) FROM correspondence_index WHERE source = 'gcalendar' AND substr(timestamp, 1, 10) >= ?",
        (today_iso,),
    ).fetchone()[0]

    sync_rows = [dict(r) for r in conn.execute("SELECT * FROM sync_state ORDER BY source ASC").fetchall()]
    source_counts = {
        r["source"]: r["cnt"]
        for r in conn.execute(
            "SELECT source, COUNT(*) AS cnt FROM correspondence_index GROUP BY source"
        ).fetchall()
    }
    total_indexed = sum(source_counts.values())
    vault_count = conn.execute("SELECT COUNT(*) FROM obligations_and_accounts").fetchone()[0]

    siblings = _read_sibling_ledgers(data_dir)
    cleaner_cfg = lc.get_cleaner_config(conn)
    archived_7d = conn.execute(
        "SELECT COUNT(*) FROM cleanup_items WHERE status = 'archived' AND actioned_at >= ?",
        ((datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),),
    ).fetchone()[0]

    # Build lightweight or full finance depending on requested tab
    if want in ("all", "money"):
        finance_state = lf.build_finance_dashboard(conn, tx_limit=100)
        fk = finance_state.get("kpis") or {}
    else:
        # Fast KPI + Calendar recurring projection slice for shell/calendar/briefing tabs (keeps payload lean!)
        fin_full_lite = lf.build_finance_dashboard(conn, tx_limit=1)
        fk = fin_full_lite.get("kpis") or {}
        finance_state = {
            "partial": True,
            "config": fin_full_lite.get("config") or {},
            "kpis": fk,
            "upcoming_bills": (fin_full_lite.get("upcoming_bills") or [])[:25],
            "calendar_recurring": fin_full_lite.get("calendar_recurring") or [] if want in ("calendar", "briefing") else [],
            "recurring": fin_full_lite.get("recurring") or [] if want == "calendar" else [],
        }

    upcoming_bills_7d = [
        b for b in (finance_state.get("upcoming_bills") or [])
        if (b.get("due_date") or "") and today_iso <= str(b["due_date"])[:10] <= in_7d
    ]

    by_domain: Dict[str, int] = {}
    for a in open_actions:
        by_domain[a["domain"]] = by_domain.get(a["domain"], 0) + 1

    kpis = {
        "open_actions": len(open_actions),
        "human_only_actions": len(human_only_actions),
        "agent_queue_actions": len(agent_queue_actions),
        "p0_critical": len(p0_open),
        "overdue": len(overdue),
        "due_72h": len(due_soon),
        "due_14d": len(due_14d),
        "done_actions": done_count,
        "snoozed_actions": snoozed_count,
        "new_signals": new_signals_total,
        "upcoming_calendar_count": upcoming_cal_count,
        "total_indexed": total_indexed,
        "source_counts": source_counts,
        "vault_count": vault_count,
        "open_ccpa": siblings["privacy"]["open_ccpa"],
        "debt_cases": len(siblings["privacy"]["debt_cases"]),
        "priv_rotate_p0": siblings["privacy"].get("rotate_p0", 0),
        "priv_rotate_p1": siblings["privacy"].get("rotate_p1", 0),
        "priv_needs_rotation": siblings["privacy"].get("needs_rotation_total", 0),
        "priv_in_1p": siblings["privacy"].get("total_in_1password", 0),
        "priv_brokers_cleared": siblings["privacy"].get("brokers_cleared", 0),
        "priv_total_brokers": siblings["privacy"].get("total_brokers", 0),
        "priv_accounts_deleted": siblings["privacy"].get("accounts_deleted", 0),
        "priv_unreviewed": siblings["privacy"].get("accounts_unreviewed", 0),
        "priv_active_leaks": siblings["privacy"].get("active_leaks", 0),
        "priv_osint_reappeared": siblings["privacy"].get("osint_reappeared", 0),
        "priv_last_op_sync": siblings["privacy"].get("last_op_sync", ""),
        "priv_attention_count": (
            int(siblings["privacy"].get("rotate_p0", 0))
            + int(siblings["privacy"]["open_ccpa"] or 0)
            + int(siblings["privacy"].get("osint_reappeared", 0))
            + len(siblings["privacy"]["debt_cases"])
        ),
        "standing_intents": len(siblings["cortex"]["standing_intents"]),
        "agent_ready_actions": agent_ready_count,
        "max_concurrent_agents": lar.MAX_CONCURRENT_RUNS,
        "running_agents": running_agents,
        "needs_input_agents": needs_input_agents,
        "completed_agents": completed_agents,
        "auto_clean_enabled": bool(cleaner_cfg.get("auto_clean_enabled")),
        "archived_7d": int(archived_7d or 0),
        "plaid_configured": bool((finance_state.get("config") or {}).get("configured")),
        "net_worth": fk.get("net_worth", 0.0),
        "total_cash": fk.get("total_cash", 0.0),
        "total_investments": fk.get("total_investments", 0.0),
        "fin_account_count": fk.get("account_count", 0),
    }
    daily_delta = _record_and_diff_briefing(conn, today_iso, kpis)

    payload: Dict[str, Any] = {
        "loaded_tab": want,
        "as_of_local": local_now_iso(),
        "today": today_iso,
        "in_7d": in_7d,
        "host": hostname_id(),
        "platform": sys.platform,
        "kpis": kpis,
        "daily_delta": daily_delta,
        "by_domain": by_domain,
        "sync_state": sync_rows,
        "siblings": siblings,
        "finance": finance_state,
        "upcoming_bills_7d": upcoming_bills_7d,
    }

    if want in ("all", "briefing", "actions", "calendar"):
        payload["actions"] = actions
    if want in ("all", "agents"):
        payload["agent_runs"] = agent_runs
    else:
        # Include active runs only so header/polling always sees live activity
        payload["agent_runs"] = [r for r in agent_runs if r["status"] in ("queued", "running")]

    if want in ("all", "briefing", "inbox"):
        raw_sig_lim = 120 if want in ("all", "inbox") else 50
        raw_sigs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, source, external_id, thread_id, timestamp, sender_or_owner,
                       title_or_subject, substr(snippet_or_body, 1, 320) AS snippet_or_body,
                       labels_or_path, url, mime_type, importance_score, category, triage_status, linked_action_slug
                FROM correspondence_index
                WHERE triage_status = 'new' AND category != 'noise' AND importance_score >= 45
                ORDER BY importance_score DESC, timestamp DESC
                LIMIT ?
                """,
                (raw_sig_lim,),
            ).fetchall()
        ]
        grouped_sigs = _group_beeper_rows(raw_sigs)
        payload["new_signals"] = grouped_sigs[: (60 if want in ("all", "inbox") else 25)]

    if want in ("all", "inbox"):
        # Exclude gcalendar from Inbox chronological feed and collapse Beeper threads!
        raw_feed = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, source, external_id, thread_id, timestamp, sender_or_owner,
                       title_or_subject, substr(snippet_or_body, 1, 320) AS snippet_or_body,
                       labels_or_path, url, mime_type, importance_score, category, triage_status, linked_action_slug
                FROM correspondence_index
                WHERE source IN ('gmail', 'fastmail', 'beeper', 'keep')
                  AND triage_status != 'ignored'
                  AND category != 'noise'
                ORDER BY timestamp DESC
                LIMIT 220
                """
            ).fetchall()
        ]
        payload["inbox_feed"] = _group_beeper_rows(raw_feed)[:150]

    if want in ("all", "briefing", "calendar"):
        # Calendar events from 45 days ago onward so full monthly calendar grid shows current month + upcoming year
        cal_since = (today - timedelta(days=45)).strftime("%Y-%m-%d")
        all_cal = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, external_id, timestamp, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, url, raw_meta_json
                FROM correspondence_index
                WHERE source = 'gcalendar' AND substr(timestamp, 1, 10) >= ?
                ORDER BY timestamp ASC
                LIMIT 120
                """,
                (cal_since,),
            ).fetchall()
        ]
        payload["calendar_events"] = all_cal
        payload["calendar_events_7d"] = [
            ev for ev in all_cal if today_iso <= str(ev.get("timestamp") or "")[:10] <= in_7d
        ]

    if want in ("all", "cleaner", "inbox"):
        payload["cleaner"] = lc.get_cleaner_dashboard_state(conn)

    if want in ("all", "drive"):
        raw_drv = conn.execute(
            """
            SELECT id, source, external_id, timestamp, sender_or_owner,
                   title_or_subject, substr(snippet_or_body, 1, 900) AS raw_snip,
                   length(snippet_or_body) AS body_len,
                   labels_or_path, url, mime_type, importance_score, category, triage_status
            FROM correspondence_index
            WHERE source = 'gdrive' AND category != 'noise'
            ORDER BY CASE WHEN substr(timestamp, 1, 4) > '2035' THEN '1970-01-01' ELSE timestamp END DESC,
                     importance_score DESC
            LIMIT 260
            """
        ).fetchall()
        _git_junk = {"HEAD", "MERGE_RR", "COMMIT_EDITMSG", "FETCH_HEAD", "ORIG_HEAD", "index", "packed-refs", "main", "master"}
        _git_hex = re.compile(r"^[0-9a-f]{38,40}$")
        drive_out: List[Dict[str, Any]] = []
        for r in raw_drv:
            d = dict(r)
            nm = (d.get("title_or_subject") or "").strip()
            mt = (d.get("mime_type") or "").strip()
            if mt == "application/octet-stream" and (nm in _git_junk or _git_hex.match(nm)):
                continue
            raw_s = d.pop("raw_snip", "") or ""
            is_cortex = ("generated_by: cortex-dream" in raw_s) or ("Cortex Sovereign Knowledge Vault" in raw_s) or ("Antigravity Reports & Audits Archive" in raw_s)
            body_clean = _strip_yaml_frontmatter(raw_s)
            heading = _extract_md_heading(body_clean, nm)
            d["is_cortex"] = is_cortex
            d["heading"] = heading
            d["snippet_or_body"] = body_clean[:320]
            d["has_preview"] = int(d.get("body_len") or 0) > 45 or mt in (
                "text/markdown", "text/plain", "text/html", "application/vnd.google-apps.document",
            )
            drive_out.append(d)
            if len(drive_out) >= 180:
                break
        payload["drive_docs"] = drive_out

    if want in ("all", "vault"):
        payload["vault"] = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM obligations_and_accounts
                ORDER BY CASE status WHEN 'urgent' THEN 1 WHEN 'active' THEN 2 WHEN 'pending' THEN 3 ELSE 4 END,
                         category ASC, name ASC
                LIMIT 150
                """
            ).fetchall()
        ]

    if want in ("all", "privacy"):
        pconn = pm.init_db(data_dir)
        try:
            payload["privacy_hub"] = pm.build_privacy_snapshot(pconn, today_iso)
        finally:
            pconn.close()

    return payload


def _run_helper_script(script_name: str, extra_args: List[str], timeout: int = 90) -> Dict[str, Any]:
    script_path = SCRIPT_DIR / script_name
    if not script_path.exists():
        return {"ok": False, "error": f"{script_name} not found"}
    cmd = [sys.executable, "-X", "utf8", str(script_path)] + extra_args
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        try:
            parsed = json.loads(out) if out.startswith("{") else {"raw_output": out[-2000:]}
        except Exception:
            parsed = {"raw_output": out[-2000:]}
        parsed["ok"] = proc.returncode == 0
        if err:
            parsed["stderr"] = err[-600:]
        return parsed
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def load_hub_html() -> str:
    override = (os.environ.get("LIFE_OS_APP_HTML") or "").strip()
    candidates = [Path(override)] if override else []
    candidates.append(SCRIPT_DIR / "life_hub_ui.html")
    for p in candidates:
        if p.exists():
            return p.read_text(encoding="utf-8")
    return "<html><body><h2>Life OS UI file missing</h2></body></html>"


def _text_result(obj: Any) -> Dict[str, Any]:
    res: Dict[str, Any] = {"content": [{"type": "text", "text": json.dumps(obj, indent=2, default=str)}]}
    if isinstance(obj, dict):
        res["structuredContent"] = obj
    return res


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_life_hub",
        "title": "Life",
        "description": (
            "Open your interactive Life MCP App (Real-Life, Money & Privacy Command Center) in the side pane or sidebar: "
            "live briefing, P0 deadlines, master to-do ledger, Money Manager & Plaid Robinhood/Chime/Venmo/PayPal portfolio dashboard, "
            "7-pillar Sovereign Privacy Command Center (155+ broker umbrellas, CCPA/DROP, 1Password & Passkey hygiene, account deletions, leaks/spam, OSINT diff, debt defense), "
            "unified Gmail/Fastmail/Beeper SMS feed, Google Drive key docs, Life Vault cases/IDs/accounts, and universal FTS5 search."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": {"type": "string", "description": "Optional initial tab: briefing, actions, calendar, inbox, cleaner, money, privacy, agents, drive, vault, search."},
                "subtab": {"type": "string", "description": "Optional initial subtab (e.g. for privacy: overview, passwords, accounts, brokers, sharing, osint, debt; for money: overview, portfolio, transactions, recurring, connect)."},
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Life"},
                    {"type": "global", "title": "Life"},
                ]
            },
        },
    },
    {
        "name": "life_briefing",
        "description": "Return a concise real-life executive briefing: overdue & P0 critical items, due within 14 days, newly arrived untriaged emails/texts, calendar events, sync freshness, Money Manager summary, and Privacy Command Center / Cortex rollups.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "life_action_upsert",
        "description": "Create or update a real-life action item / to-do in life_os.db (idempotent by slug). Logs audit history automatically.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Stable kebab-case key (auto-generated from title if omitted)."},
                "title": {"type": "string"},
                "domain": {"type": "string", "enum": DOMAINS},
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                "status": {"type": "string", "enum": ["open", "in_progress", "waiting", "blocked", "snoozed", "done", "dismissed"]},
                "due_date": {"type": "string", "description": "ISO date YYYY-MM-DD or empty."},
                "amount_usd": {"type": "number"},
                "summary": {"type": "string"},
                "next_step": {"type": "string"},
                "owner": {"type": "string", "enum": ["human", "agent", "mischa", "external"]},
                "tags": {"type": "string"},
                "source_refs": {"type": "array", "items": {"type": "object"}},
                "event_note": {"type": "string"},
            },
            "required": ["title"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_action_complete",
        "description": "Update an action item's status (done, open, in_progress, waiting, blocked, snoozed, dismissed) and log an audit note.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "status": {"type": "string", "enum": ["done", "open", "in_progress", "waiting", "blocked", "snoozed", "dismissed"]},
                "snooze_until": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_action_list",
        "description": "List real-life action items filtered by status, domain, priority, or owner.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "domain": {"type": "string"},
                "priority": {"type": "string"},
                "owner": {"type": "string"},
                "include_done": {"type": "boolean"},
            },
        },
    },
    {
        "name": "life_obligation_upsert",
        "description": "Create or update a Life Vault card (ID/EDL, benefits, insurance policy, FOIA/IPRA case, legal case, bank/account, key Drive doc).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "category": {"type": "string"},
                "name": {"type": "string"},
                "identifier": {"type": "string"},
                "status": {"type": "string"},
                "key_date": {"type": "string"},
                "portal_url": {"type": "string"},
                "drive_file_id": {"type": "string"},
                "contact_info": {"type": "string"},
                "details": {"type": "string"},
            },
            "required": ["name"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_search",
        "description": "Sub-10ms universal FTS5 full-text search across ALL ingested Gmail, Fastmail, Google Drive, Beeper SMS/RCS/Matrix texts, Keep notes, Money transactions, Action Items, Life Vault, and Privacy Command Center accounts/brokers/cases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "source": {"type": "string", "description": "Optional source filter: all, gmail, fastmail, gdrive, beeper, keep, gcalendar, money, privacy."},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_correspondence_triage",
        "description": "List newly arrived untriaged high-signal emails/texts/docs, bulk-triage, or update triage status (triaged, archived, ignored, linked).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "set_status", "bulk_set_status", "promote"]},
                "id": {"type": "integer"},
                "ids": {"type": "array", "items": {"type": "integer"}},
                "max_score": {"type": "integer"},
                "triage_status": {"type": "string", "enum": ["new", "triaged", "linked", "archived", "ignored"]},
                "linked_action_slug": {"type": "string"},
                "min_score": {"type": "integer"},
                "source": {"type": "string"},
                "limit": {"type": "integer"},
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                "domain": {"type": "string"},
                "run_agent": {"type": "boolean", "description": "For promote: also immediately spawn an autonomous agent on the created to-do."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_agent_run",
        "description": (
            "Spawn or continue an autonomous Antigravity background agent (`agy -p --output-format stream-json`) "
            "to automate a Life OS to-do item (or '__full_sync__' for full Gmail/Drive/Calendar delta sync) "
            "as far as safely possible, streaming live progress into life_os.db and pausing cleanly at irreversible/OTP/CAPTCHA gates."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Action item slug (or '__full_sync__' for full AI delta sync, '__inbox_clean__' for AI Deep Inbox Zero)."},
                "playbook": {
                    "type": "string",
                    "enum": ["autopilot", "grok_call", "verify_links", "research_check", "draft_comms", "browser_copilot", "call_prep", "full_sync", "inbox_clean", "chat", "custom"],
                },
                "instruction": {"type": "string", "description": "Optional custom directive or follow-up reply/OTP/authorization."},
                "continue_run_id": {"type": "string", "description": "Optional prior run_id to resume in the same Antigravity conversation."},
                "model": {"type": "string", "description": "Optional model override."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh"]},
                "timeout_sec": {"type": "integer", "description": "Max run seconds (60-1800, default 900)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_agent_status",
        "description": "Inspect live progress, tool calls, final summary, handoff checklist, and conversation ID for one or all Life OS autonomous agent runs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "Specific run_id for full detail."},
                "slug": {"type": "string", "description": "Filter runs by action item slug."},
                "active_only": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_agent_cancel",
        "description": "Stop and cancel an active Life OS autonomous agent run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
            },
            "required": ["run_id"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_agent_batch",
        "description": "Launch up to 8 parallel Life OS autonomous agents (swarm batch) for a list of action slugs or a preset ('all_queue', 'agent_ready', 'p0', 'due_72h', 'waiting_check').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slugs": {"type": "array", "items": {"type": "string"}},
                "preset": {"type": "string", "enum": ["all_queue", "p0", "agent_ready", "due_72h", "waiting_check"]},
                "playbook": {"type": "string", "enum": ["autopilot", "grok_call", "research_check", "draft_comms", "browser_copilot"]},
                "max_agents": {"type": "integer", "description": "Max agents to spawn (1-8, default 8)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_agent_dismiss",
        "description": "Dismiss/acknowledge finished needs_input or failed agent runs (single run_id or dismiss_all_old=true) to clear stale handoff badges.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "dismiss_all_old": {"type": "boolean"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_grok_dispatch",
        "description": "Dispatch an outbound phone-call task directly to Grok Bot via grokbot-bridge's configured webhook routine, including phone numbers, case IDs, and Life OS write-back instructions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Action item slug to dispatch to Grok Bot."},
                "instruction": {"type": "string", "description": "Optional specific call note or directive."},
            },
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_agent_prompt",
        "description": "App-only: build full enriched Life OS dossier prompt for sending an action item into Antigravity chat.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "playbook": {"type": "string"},
                "instruction": {"type": "string"},
            },
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_cleaner_scan",
        "description": (
            "Dry-run scan across Gmail, Fastmail, and Beeper text messages to classify every Inbox item into "
            "non-actionable Archive candidates (OTPs, shortcodes, promos, receipts, statements, auto-acks, resolved notices) "
            "vs Action-Needed / Human Keep items. Zero mutations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "channels": {"type": "array", "items": {"type": "string", "enum": ["gmail", "fastmail", "beeper"]}},
                "mode": {"type": "string", "enum": ["conservative", "action_only", "aggressive"]},
                "limit_per_channel": {"type": "integer"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_cleaner_execute",
        "description": (
            "Losslessly archive non-actionable items across Fastmail (Inbox->Archive), Beeper Texts (archive chat), "
            "and Gmail (remove INBOX label — never deletes/trashes). Pass explicit `items` list OR `channels` to archive "
            "all classified candidates. Logs every item in cleanup_items for 1-click Undo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
                "channels": {"type": "array", "items": {"type": "string", "enum": ["gmail", "fastmail", "beeper"]}},
                "mode": {"type": "string", "enum": ["conservative", "action_only", "aggressive"]},
                "min_confidence": {"type": "integer"},
                "trigger": {"type": "string"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_cleaner_undo",
        "description": "Restore a previously archived email or text chat back into Inbox (1-click Undo), optionally adding its sender to the VIP Never-Archive whitelist.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "integer"},
                "whitelist_sender": {"type": "boolean"},
            },
            "required": ["item_id"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_cleaner_config",
        "description": "Read or update Auto-Clean settings (auto_clean_enabled, mode, channels, mark_read_on_archive, interval_minutes, min_age_minutes) or add/delete VIP never_archive / always_archive sender rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "update", "add_rule", "delete_rule"]},
                "auto_clean_enabled": {"type": "boolean"},
                "mode": {"type": "string", "enum": ["conservative", "action_only", "aggressive"]},
                "channels": {"type": "object"},
                "mark_read_on_archive": {"type": "boolean"},
                "interval_minutes": {"type": "integer"},
                "min_age_minutes": {"type": "integer"},
                "rule_type": {"type": "string", "enum": ["never_archive", "always_archive"]},
                "channel": {"type": "string", "enum": ["all", "gmail", "fastmail", "beeper"]},
                "pattern": {"type": "string"},
                "note": {"type": "string"},
                "rule_id": {"type": "integer"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_cleaner_record_external",
        "description": "Record Gmail/multi-channel items archived by an autonomous inbox_clean agent into cleanup_runs & cleanup_items so they appear in the UI Undo log.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
                "trigger": {"type": "string"},
                "mode": {"type": "string"},
                "scanned_count": {"type": "integer"},
                "kept_count": {"type": "integer"},
            },
            "required": ["items"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_summary",
        "description": "Return your live Money Manager executive snapshot: Net Worth, Cash (Robinhood Banking, Chime, Venmo, PayPal), Investments & Robinhood Portfolio P&L, Credit Debt & Utilization, 30d Cashflow, Recurring Subscriptions, Budgets, Upcoming Card Due Dates, and Plaid Trial slot status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tx_limit": {"type": "integer", "description": "Number of recent transactions to include (default 80)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_configure",
        "description": "Securely save & live-verify Plaid API credentials (client_id, production_secret, optional sandbox_secret, env, redirect_uri) strictly to local ~/.config/life-os/plaid_secrets.json (never stored in life_os.db or git; optional 1Password Bot vault backup).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "client_id": {"type": "string"},
                "production_secret": {"type": "string"},
                "sandbox_secret": {"type": "string"},
                "env": {"type": "string", "enum": ["production", "sandbox", "development"]},
                "redirect_uri": {"type": "string"},
                "validate": {"type": "boolean"},
                "backup_1password": {"type": "boolean"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_search_institutions",
        "description": "Free pre-flight Plaid institution search (/institutions/search, 0 Trial slots consumed) to verify OAuth & supported products (investments, transactions, liabilities, balance, auth) for Robinhood, Chime, Venmo, PayPal, or any US bank before linking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "env": {"type": "string", "enum": ["production", "sandbox"]},
            },
            "required": ["query"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_link_start",
        "description": "Start the localhost (127.0.0.1) Plaid Link & OAuth companion session so the user can authenticate Robinhood, Chime, Venmo, PayPal, or any bank in their real Chrome browser (with 1Password/passkeys & Update Mode re-auth support that uses 0 new Trial slots).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "preset": {
                    "type": "string",
                    "enum": ["robinhood_investing", "bank_wallet_card", "investments_only", "transactions_only", "liabilities_card", "all_products", "update_item"],
                    "description": "Institution product preset (default bank_wallet_card; use robinhood_investing for Robinhood Investing).",
                },
                "item_id": {"type": "string", "description": "For Update Mode re-auth without consuming a Trial slot."},
                "env": {"type": "string", "enum": ["production", "sandbox"]},
                "setup_only": {"type": "boolean", "description": "Open local browser setup/connect dashboard without auto-launching Plaid Link yet."},
                "open_browser": {"type": "boolean", "description": "Optionally open the localhost URL directly in the default browser."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_sync",
        "description": "Sync connected Plaid institutions (balances, incremental transactions, recurring subscriptions, credit card liabilities/due dates, and full Robinhood holdings + 24-month investment transactions), optionally refreshing live Yahoo Finance market quotes and recording a daily Net Worth snapshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "Optional single item_id to sync (omit for all)."},
                "refresh_quotes": {"type": "boolean", "description": "Also fetch live equity/ETF/crypto prices for intraday P&L."},
                "inv_days": {"type": "integer", "description": "Historical days of investment transactions to sync (default 730)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_transactions",
        "description": "Search/filter bank, card, and wallet transactions OR update a transaction's user_category, notes, or is_transfer flag.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["query", "update"]},
                "query": {"type": "string"},
                "account_id": {"type": "string"},
                "category": {"type": "string"},
                "direction": {"type": "string", "enum": ["all", "outflow", "inflow"]},
                "pending_only": {"type": "boolean"},
                "start_date": {"type": "string"},
                "end_date": {"type": "string"},
                "limit": {"type": "integer"},
                "transaction_id": {"type": "string"},
                "user_category": {"type": "string"},
                "notes": {"type": "string"},
                "is_transfer": {"type": "boolean"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_portfolio",
        "description": "Return full Robinhood & brokerage investing analytics: every equity/ETF/crypto/option holding with quantity, avg cost, cost basis, live/close price, market value, unrealized P&L ($ & %), day P&L, portfolio weight %, asset class & sector allocations, YTD/12M dividends, and recent trades/dividends.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh_quotes": {"type": "boolean", "description": "Fetch live intraday market quotes before computing report."},
                "inv_tx_limit": {"type": "integer", "description": "Number of investment transactions to return (default 120)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_finance_manage",
        "description": "Manage manual/wallet accounts, hide/rename accounts, mute recurring streams, CSV transaction imports, monthly category budgets, force Plaid refresh, or disconnect items.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "upsert_account",
                        "delete_account",
                        "toggle_hide_account",
                        "rename_account",
                        "mute_recurring",
                        "recategorize",
                        "import_csv",
                        "upsert_budget",
                        "delete_budget",
                        "force_refresh_item",
                        "disconnect_item",
                        "sandbox_demo",
                    ],
                },
                "account_id": {"type": "string"},
                "institution_name": {"type": "string"},
                "name": {"type": "string"},
                "custom_name": {"type": "string"},
                "is_hidden": {"type": "boolean"},
                "stream_id": {"type": "string"},
                "stream_ids": {"type": "array", "items": {"type": "string"}},
                "is_muted": {"type": "boolean"},
                "mask": {"type": "string"},
                "type": {"type": "string", "enum": ["depository", "investment", "credit", "loan", "other"]},
                "subtype": {"type": "string"},
                "current_balance": {"type": "number"},
                "available_balance": {"type": "number"},
                "credit_limit": {"type": "number"},
                "apr_pct": {"type": "number"},
                "min_payment": {"type": "number"},
                "next_due_date": {"type": "string"},
                "notes": {"type": "string"},
                "csv_text": {"type": "string"},
                "category": {"type": "string"},
                "monthly_limit_usd": {"type": "number"},
                "item_id": {"type": "string"},
                "confirm_remove_at_plaid": {"type": "boolean"},
                "institution_id": {"type": "string"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_sync_local",
        "description": "Run an immediate cross-platform incremental delta sync of directly accessible local sources (Fastmail JMAP, Beeper SMS/RCS/Matrix, Google Keep, and optional Gmail/Drive if CLIs are in PATH).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_google_cli": {"type": "boolean", "description": "Attempt gmail/gdrive/gcalendar CLI delta if present in PATH."},
                "sources": {"type": "string", "description": "Optional comma-separated subset of sources (e.g. 'gcalendar' or 'fastmail,beeper,keep')."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_sync_peers",
        "description": "Bidirectionally CRDT-merge BOTH life_os.db and privacy_cases.db between mac-host (macOS) and win-host (Windows) over Tailscale Peer Mesh HTTPS (:8443).",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "life_app_dashboard_data",
        "description": "App-only: hydrate Life OS dashboard state (supports lazy per-tab fetching & lightweight runs_poll).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": {"type": "string", "description": "briefing, actions, calendar, money, privacy, agents, cleaner, inbox, drive, vault, runs_poll, or all."},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_action_events",
        "description": "App-only: return audit history events for a specific Life OS action slug.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_action_delete",
        "description": "App-only: permanently delete an action item and record a CRDT tombstone.",
        "inputSchema": {
            "type": "object",
            "properties": {"slug": {"type": "string"}},
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_obligation_delete",
        "description": "App-only: permanently delete a Life Vault card and record a CRDT tombstone.",
        "inputSchema": {
            "type": "object",
            "properties": {"slug": {"type": "string"}},
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_drive_preview",
        "description": "App-only: fetch full body preview & frontmatter for an indexed Google Drive / Cortex Vault document (optionally pulling fresh text from gdrive CLI).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "external_id": {"type": "string"},
                "fetch_live": {"type": "boolean"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_chat_history",
        "description": "App-only: list chronological chat & agent turns for a Life OS task, thread, Drive doc, or Vault record slug.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "life_open_conversation",
        "description": "App-only: create an Antigravity Desktop sidebar conversation seeded with full Life OS task/thread/doc/record context (falls back gracefully when LS env is unavailable).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "instruction": {"type": "string"},
                "playbook": {"type": "string"},
            },
            "required": ["slug"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
] + pm.TOOLS


def handle_tool(name: str, args: Dict[str, Any], conn: sqlite3.Connection, data_dir: Path) -> Dict[str, Any]:
    if name in ("open_life_hub", "open_privacy_hub"):
        init_tab = "privacy" if name == "open_privacy_hub" else str(args.get("tab") or "briefing").strip().lower()
        if init_tab not in ("briefing", "actions", "calendar", "money", "privacy", "agents", "cleaner", "inbox", "drive", "vault", "search"):
            init_tab = "briefing"
        init_subtab = str(args.get("subtab") or "").strip().lower()
        # Keep trajectory CallToolResult ultra-lean (<70 KB); heavy tabs ('privacy', 'money') lazy-hydrate via app-only life_app_dashboard_data
        eager_tab = "briefing" if init_tab in ("search", "privacy", "money") else init_tab
        snap = build_dashboard_snapshot(conn, data_dir, tab=eager_tab)
        snap["initial_tab"] = init_tab
        if init_subtab:
            snap["initial_subtab"] = init_subtab
        k = snap["kpis"]
        summary_text = (
            f"Life OS v{SERVER_VERSION} opened ({snap['host']}, tab={init_tab}, as of {snap['as_of_local']}): "
            f"{k['open_actions']} open actions ({k['p0_critical']} P0 critical, {k['overdue']} overdue, {k['due_72h']} due <=72h), "
            f"{k['new_signals']} untriaged signals, {k['total_indexed']} total indexed items, "
            f"Privacy Command Center ({k['open_ccpa']} open CCPA, {k['priv_brokers_cleared']}/{k['priv_total_brokers']} brokers cleared, "
            f"{k['priv_in_1p']} 1P logins, {k['priv_rotate_p0']} P0 / {k['priv_rotate_p1']} P1 rotations, {k['debt_cases']} debt cases), "
            f"{k['vault_count']} Life Vault cards."
        )
        return {"content": [{"type": "text", "text": summary_text}], "structuredContent": snap}

    if name == "life_app_dashboard_data":
        req_tab = str(args.get("tab") or "briefing").strip().lower()
        snap = build_dashboard_snapshot(conn, data_dir, tab=req_tab)
        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": snap}

    if name == "life_briefing":
        snap = build_dashboard_snapshot(conn, data_dir, tab="briefing")
        today_iso = snap["today"]
        in_14d = (local_today() + timedelta(days=14)).strftime("%Y-%m-%d")
        open_a = [a for a in snap["actions"] if a["status"] in ("open", "in_progress", "blocked", "waiting")]
        brief = {
            "as_of_local": snap["as_of_local"],
            "host": snap["host"],
            "kpis": snap["kpis"],
            "p0_and_overdue": [
                {k: a[k] for k in ("slug", "title", "domain", "priority", "status", "due_date", "amount_usd", "next_step", "owner")}
                for a in open_a
                if a["priority"] == "P0" or (a["due_date"] and a["due_date"] <= today_iso)
            ],
            "due_next_14d": [
                {k: a[k] for k in ("slug", "title", "domain", "priority", "status", "due_date", "next_step")}
                for a in open_a
                if a["due_date"] and today_iso < a["due_date"] <= in_14d
            ],
            "new_signals_top15": snap["new_signals"][:15],
            "upcoming_calendar": snap["calendar_events"][:10],
            "sync_state": snap["sync_state"],
            "privacy_open_ccpa": snap["siblings"]["privacy"]["open_ccpa"],
            "debt_cases_count": len(snap["siblings"]["privacy"]["debt_cases"]),
            "privacy_summary": snap["siblings"]["privacy"],
            "standing_intents": [i["title"] for i in snap["siblings"]["cortex"]["standing_intents"]],
            "finance": {
                "configured": (snap.get("finance") or {}).get("config", {}).get("configured", False),
                "kpis": (snap.get("finance") or {}).get("kpis", {}),
                "upcoming_bills": ((snap.get("finance") or {}).get("upcoming_bills") or [])[:8],
            },
        }
        return _text_result(brief)

    if name == "life_action_upsert":
        return _text_result(upsert_action_item(conn, args))

    if name == "life_action_complete":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        status = (args.get("status") or "done").strip().lower()
        row = upsert_action_item(
            conn,
            {
                "slug": slug,
                "status": status,
                "snooze_until": args.get("snooze_until", ""),
                "event_note": args.get("note") or f"Marked {status}",
            },
        )
        return _text_result(row)

    if name == "life_action_list":
        clauses, params = [], []
        if args.get("status"):
            clauses.append("status = ?")
            params.append(args["status"])
        elif not args.get("include_done"):
            clauses.append("status NOT IN ('done', 'dismissed')")
        if args.get("domain"):
            clauses.append("domain = ?")
            params.append(args["domain"])
        if args.get("priority"):
            clauses.append("priority = ?")
            params.append(args["priority"].upper())
        if args.get("owner"):
            clauses.append("owner = ?")
            params.append(args["owner"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT * FROM action_items {where}
                ORDER BY CASE priority WHEN 'P0' THEN 1 WHEN 'P1' THEN 2 WHEN 'P2' THEN 3 ELSE 4 END,
                         CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC
                """,
                params,
            ).fetchall()
        ]
        return _text_result(rows)

    if name == "life_obligation_upsert":
        return _text_result(upsert_obligation(conn, args))

    if name == "life_action_events":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        lim = max(1, min(int(args.get("limit") or 25), 100))
        evs = [
            dict(r)
            for r in conn.execute(
                "SELECT event_id, action_slug, event_type, detail, actor, created_at FROM action_events WHERE action_slug = ? ORDER BY created_at DESC LIMIT ?",
                (slug, lim),
            ).fetchall()
        ]
        return _text_result({"ok": True, "slug": slug, "events": evs})

    if name == "life_action_delete":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        conn.execute("DELETE FROM action_items WHERE slug = ?", (slug,))
        lf.record_tombstone(conn, "action_item", slug)
        conn.commit()
        return _text_result({"ok": True, "deleted_slug": slug})

    if name == "life_obligation_delete":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        conn.execute("DELETE FROM obligations_and_accounts WHERE slug = ?", (slug,))
        lf.record_tombstone(conn, "obligation", slug)
        conn.commit()
        return _text_result({"ok": True, "deleted_slug": slug})

    if name == "life_drive_preview":
        res_dp = _preview_drive_doc(
            conn,
            doc_id=int(args.get("id") or 0),
            external_id=str(args.get("external_id") or "").strip(),
            fetch_live=bool(args.get("fetch_live")),
        )
        return {"content": [{"type": "text", "text": json.dumps(res_dp, indent=2, default=str)}], "structuredContent": res_dp}

    if name == "life_chat_history":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        lim = max(1, min(int(args.get("limit") or 12), 40))
        rows = [
            _format_run_row(r, full=True)
            for r in conn.execute(
                """
                SELECT run_id, action_slug, action_title, playbook, execution_mode, host,
                       status, pid, conversation_id, prompt, current_step, steps_json,
                       result_md, handoff_md, error, duration_ms, tokens_total,
                       started_at, updated_at, finished_at
                FROM agent_runs
                WHERE action_slug = ?
                ORDER BY started_at ASC
                LIMIT ?
                """,
                (slug, lim),
            ).fetchall()
        ]
        # Extract concise user turn text when prompt came from interactive chat/follow-up
        turns = []
        for r in rows:
            pr = str(r.get("prompt") or "")
            user_msg = ""
            for marker in ("### your Message\n", "### your Explicit Instruction\n", "User says:\n", "your Follow-Up Instruction / Input:\n"):
                if marker in pr:
                    tail = pr.split(marker, 1)[1]
                    user_msg = tail.split("\n### ", 1)[0].split("\nRules:", 1)[0].split("\nReply concisely", 1)[0].strip()
                    break
            r["user_message"] = user_msg[:1200]
            r.pop("prompt", None)
            turns.append(r)
        out_ch = {"ok": True, "slug": slug, "turns": turns}
        return {"content": [{"type": "text", "text": json.dumps(out_ch, indent=2, default=str)}], "structuredContent": out_ch}

    if name == "life_open_conversation":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        pb = (args.get("playbook") or "chat").strip()
        inst = (args.get("instruction") or "").strip()
        title, prompt = lar.build_agent_prompt(conn, data_dir, slug, playbook=pb, instruction=inst, is_followup=False)
        conv_title = f"Life OS: {title}" if not title.startswith("Life OS:") else title
        cs_res = _try_create_antigravity_conversation(conv_title, prompt, tags=["life-os"])
        out_oc = {
            "ok": True,
            "mode": "sidebar_conversation" if cs_res.get("ok") else "inline_fallback",
            "conversation_id": cs_res.get("conversation_id") or "",
            "title": conv_title,
            "prompt": prompt,
            "reason": cs_res.get("reason") or "",
        }
        return {"content": [{"type": "text", "text": json.dumps(out_oc, indent=2, default=str)}], "structuredContent": out_oc}

    if name == "life_search":
        res = search_all(conn, args.get("query", ""), args.get("source", ""), int(args.get("limit") or 40), data_dir=data_dir)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_correspondence_triage":
        act = (args.get("action") or "list").strip().lower()
        if act == "list":
            min_score = int(args.get("min_score") or 45)
            limit = max(1, min(int(args.get("limit") or 40), 100))
            clauses = ["triage_status = 'new'", "importance_score >= ?"]
            params: List[Any] = [min_score]
            if args.get("source"):
                clauses.append("source = ?")
                params.append(args["source"])
            params.append(limit)
            rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT id, source, external_id, thread_id, timestamp, sender_or_owner,
                           title_or_subject, substr(snippet_or_body, 1, 360) AS snippet_or_body,
                           labels_or_path, url, importance_score, category, triage_status
                    FROM correspondence_index
                    WHERE {' AND '.join(clauses)}
                    ORDER BY importance_score DESC, timestamp DESC LIMIT ?
                    """,
                    params,
                ).fetchall()
            ]
            return _text_result(rows)

        if act == "bulk_set_status":
            st = (args.get("triage_status") or "triaged").strip()
            now_ts = utc_now_iso()
            ids = [int(x) for x in (args.get("ids") or []) if str(x).isdigit()]
            if ids:
                qmarks = ",".join("?" for _ in ids)
                cur = conn.execute(
                    f"UPDATE correspondence_index SET triage_status = ?, updated_at = ? WHERE id IN ({qmarks})",
                    [st, now_ts] + ids,
                )
            else:
                max_sc = int(args.get("max_score") or 75)
                src = (args.get("source") or "").strip()
                if src:
                    cur = conn.execute(
                        "UPDATE correspondence_index SET triage_status = ?, updated_at = ? WHERE triage_status = 'new' AND importance_score <= ? AND source = ?",
                        (st, now_ts, max_sc, src),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE correspondence_index SET triage_status = ?, updated_at = ? WHERE triage_status = 'new' AND importance_score <= ?",
                        (st, now_ts, max_sc),
                    )
            conn.commit()
            return _text_result({"ok": True, "updated_count": cur.rowcount, "triage_status": st})

        cid = int(args.get("id") or 0)
        if not cid:
            raise ValueError("id is required for set_status/promote")
        row = conn.execute("SELECT * FROM correspondence_index WHERE id = ?", (cid,)).fetchone()
        if not row:
            raise ValueError(f"correspondence_index id={cid} not found")

        if act == "set_status":
            st = (args.get("triage_status") or "triaged").strip()
            linked = (args.get("linked_action_slug") or row["linked_action_slug"] or "").strip()
            conn.execute(
                "UPDATE correspondence_index SET triage_status = ?, linked_action_slug = ?, updated_at = ? WHERE id = ?",
                (st, linked, monotonic_utc_iso(row["updated_at"]), cid),
            )
            conn.commit()
            return _text_result({"ok": True, "id": cid, "triage_status": st, "linked_action_slug": linked})

        if act == "promote":
            cat_to_domain = {
                "legal_gov": "legal_debt",
                "financial": "finance_billing",
                "foia_records": "foia_records",
                "health": "health_biometrics",
                "privacy_dsar": "privacy_security",
                "security_alert": "privacy_security",
                "travel_auto": "housing_auto",
                "personal_chat": "comms_people",
            }
            dom = (args.get("domain") or cat_to_domain.get(row["category"], "comms_people")).strip()
            prio = (args.get("priority") or ("P0" if row["importance_score"] >= 85 else "P1")).upper()
            title = (row["title_or_subject"] or row["snippet_or_body"][:80] or f"Follow up: {row['sender_or_owner']}").strip()
            created = upsert_action_item(
                conn,
                {
                    "title": title[:140],
                    "domain": dom,
                    "priority": prio,
                    "status": "open",
                    "summary": f"[{row['source'].upper()} {row['timestamp'][:10]}] From {row['sender_or_owner']}: {(row['snippet_or_body'] or '')[:320]}",
                    "next_step": "Review message and respond or complete required action.",
                    "source_refs": [{"source": row["source"], "id": row["external_id"], "url": row["url"], "label": title[:80]}],
                    "auto_detected": 1,
                    "event_note": f"Promoted from {row['source']} signal #{cid}",
                },
            )
            conn.execute(
                "UPDATE correspondence_index SET triage_status = 'linked', linked_action_slug = ?, updated_at = ? WHERE id = ?",
                (created["slug"], monotonic_utc_iso(row["updated_at"]), cid),
            )
            conn.commit()
            res_payload: Dict[str, Any] = {"ok": True, "action_item": created}
            if args.get("run_agent"):
                res_payload["agent_run"] = lar.spawn_run(
                    conn, data_dir, slug=created["slug"], playbook="autopilot", origin="ingestion"
                )
            return _text_result(res_payload)

        raise ValueError(f"Unknown triage action: {act}")

    if name == "life_agent_run":
        res = lar.spawn_run(
            conn,
            data_dir,
            slug=(args.get("slug") or "").strip(),
            playbook=(args.get("playbook") or "autopilot").strip(),
            instruction=(args.get("instruction") or "").strip(),
            continue_run_id=(args.get("continue_run_id") or "").strip(),
            model=(args.get("model") or "").strip(),
            effort=(args.get("effort") or "medium").strip(),
            timeout_sec=int(args.get("timeout_sec") or lar.DEFAULT_TIMEOUT_SEC),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_agent_status":
        lar.reconcile_runs(conn)
        rid = (args.get("run_id") or "").strip()
        if rid:
            row = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (rid,)).fetchone()
            if not row:
                raise ValueError(f"Run not found: {rid}")
            out = _format_run_row(row, full=True)
            return {"content": [{"type": "text", "text": json.dumps(out, indent=2, default=str)}], "structuredContent": out}
        clauses: List[str] = []
        params_r: List[Any] = []
        if args.get("slug"):
            clauses.append("action_slug = ?")
            params_r.append(args["slug"])
        if args.get("active_only"):
            clauses.append("status IN ('queued', 'running')")
        where_r = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(args.get("limit") or 25), 80))
        params_r.append(lim)
        rows = [
            _format_run_row(r, full=False)
            for r in conn.execute(
                f"""
                SELECT run_id, action_slug, action_title, playbook, execution_mode, host,
                       status, pid, conversation_id, current_step, steps_json,
                       result_md, handoff_md, error, duration_ms, tokens_total,
                       started_at, updated_at, finished_at
                FROM agent_runs {where_r}
                ORDER BY started_at DESC LIMIT ?
                """,
                params_r,
            ).fetchall()
        ]
        out_list = {"runs": rows, "active_count": sum(1 for r in rows if r["status"] in ("queued", "running"))}
        return {"content": [{"type": "text", "text": json.dumps(out_list, indent=2, default=str)}], "structuredContent": out_list}

    if name == "life_agent_cancel":
        rid = (args.get("run_id") or "").strip()
        if not rid:
            raise ValueError("run_id is required")
        res = lar.cancel_run(conn, rid)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_agent_dismiss":
        res = lar.dismiss_runs(
            conn,
            run_id=(args.get("run_id") or "").strip(),
            dismiss_all_old=bool(args.get("dismiss_all_old")),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_grok_dispatch":
        slug = (args.get("slug") or "").strip()
        if not slug:
            raise ValueError("slug is required")
        res = lar.dispatch_call_to_grok(conn, data_dir, slug=slug, instruction=(args.get("instruction") or "").strip())
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_agent_batch":
        lar.reconcile_runs(conn)
        max_agents = max(1, min(int(args.get("max_agents") or lar.MAX_CONCURRENT_RUNS), lar.MAX_CONCURRENT_RUNS))
        active_now = conn.execute(
            "SELECT action_slug FROM agent_runs WHERE status IN ('queued', 'running')"
        ).fetchall()
        active_slugs = {r["action_slug"] for r in active_now}
        slots = max(0, lar.MAX_CONCURRENT_RUNS - len(active_now))
        slots = min(slots, max_agents)
        if slots <= 0:
            raise ValueError(f"All {lar.MAX_CONCURRENT_RUNS} concurrent agent slots are currently busy.")

        req_slugs = [str(s).strip() for s in (args.get("slugs") or []) if str(s).strip()]
        preset = (args.get("preset") or "").strip().lower()
        pb_override = (args.get("playbook") or "").strip()

        chosen: List[Tuple[str, str]] = []
        if req_slugs:
            for s in req_slugs:
                if s not in active_slugs and len(chosen) < slots:
                    row = conn.execute("SELECT * FROM action_items WHERE slug = ?", (s,)).fetchone()
                    if row:
                        pb = pb_override or lar.classify_action_automation(dict(row))["primary_playbook"]
                        chosen.append((s, pb))
        else:
            today_iso = local_today().strftime("%Y-%m-%d")
            in_3d = (local_today() + timedelta(days=3)).strftime("%Y-%m-%d")
            open_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM action_items
                    WHERE status IN ('open', 'in_progress', 'blocked', 'waiting')
                    ORDER BY CASE priority WHEN 'P0' THEN 1 WHEN 'P1' THEN 2 WHEN 'P2' THEN 3 ELSE 4 END,
                             CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC
                    """
                ).fetchall()
            ]
            for item in open_rows:
                if item["slug"] in active_slugs:
                    continue
                cls = lar.classify_action_automation(item)
                match = False
                if preset == "p0":
                    # Sweep P0 focuses on Agent Queue P0s (doesn't unexpectedly fire human-interview-only tasks)
                    match = item["priority"] == "P0" and cls.get("bucket") == "agent_queue"
                elif preset == "p0_all":
                    match = item["priority"] == "P0"
                elif preset == "due_72h":
                    match = bool(item["due_date"] and item["due_date"] <= in_3d and cls.get("bucket") == "agent_queue")
                elif preset == "waiting_check":
                    match = item["status"] == "waiting" and cls.get("bucket") == "agent_queue"
                elif preset == "all_queue":
                    match = cls.get("bucket") == "agent_queue"
                else:
                    # default 'agent_ready'
                    match = cls.get("bucket") == "agent_queue" or cls["score"] >= 82
                if match:
                    pb = pb_override or ("research_check" if preset == "waiting_check" else cls["primary_playbook"])
                    chosen.append((item["slug"], pb))
                if len(chosen) >= slots:
                    break

        launched = []
        for s, pb in chosen:
            launched.append(lar.spawn_run(conn, data_dir, slug=s, playbook=pb))
        out_b: Dict[str, Any] = {"ok": True, "launched_count": len(launched), "runs": launched}
        if not launched and preset == "p0":
            out_b["note"] = "No idle Agent Queue P0s (remaining P0s are in Only You Can Do — use Automate on a card to run manually)."
        return {"content": [{"type": "text", "text": json.dumps(out_b, indent=2, default=str)}], "structuredContent": out_b}

    if name == "life_agent_prompt":
        slug = (args.get("slug") or "").strip()
        pb = (args.get("playbook") or "autopilot").strip()
        inst = (args.get("instruction") or "").strip()
        title, prompt = lar.build_agent_prompt(conn, data_dir, slug, playbook=pb, instruction=inst)
        out_p = {"ok": True, "slug": slug, "title": title, "playbook": pb, "prompt": prompt}
        return {"content": [{"type": "text", "text": "ok"}], "structuredContent": out_p}

    if name == "life_cleaner_scan":
        res = lc.scan_inboxes(
            conn,
            channels=args.get("channels"),
            mode=args.get("mode"),
            limit_per_channel=int(args.get("limit_per_channel") or 60),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_cleaner_execute":
        res = lc.execute_clean(
            conn,
            data_dir,
            items=args.get("items"),
            channels=args.get("channels"),
            mode=args.get("mode"),
            min_confidence=int(args.get("min_confidence") or 0),
            trigger=(args.get("trigger") or "manual_sweep").strip(),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_cleaner_undo":
        res = lc.undo_cleanup_item(
            conn,
            data_dir,
            item_id=int(args.get("item_id") or 0),
            whitelist_sender=bool(args.get("whitelist_sender")),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_cleaner_config":
        act = (args.get("action") or "get").strip().lower()
        if act == "update":
            cfg = lc.save_cleaner_config(conn, args)
            out_c = {"ok": True, "config": cfg, "rules": lc.list_cleaner_rules(conn)}
        elif act == "add_rule":
            out_c = lc.add_cleaner_rule(
                conn,
                args.get("rule_type") or "never_archive",
                args.get("pattern") or "",
                channel=args.get("channel") or "all",
                note=args.get("note") or "",
            )
        elif act == "delete_rule":
            out_c = lc.delete_cleaner_rule(conn, int(args.get("rule_id") or 0))
        else:
            out_c = lc.get_cleaner_dashboard_state(conn)
        return {"content": [{"type": "text", "text": json.dumps(out_c, indent=2, default=str)}], "structuredContent": out_c}

    if name == "life_cleaner_record_external":
        res = lc.record_external_clean(
            conn,
            items=args.get("items") or [],
            trigger=(args.get("trigger") or "ai_deep_clean").strip(),
            mode=(args.get("mode") or "action_only").strip(),
            scanned_count=int(args.get("scanned_count") or 0),
            kept_count=int(args.get("kept_count") or 0),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_finance_summary":
        res = lf.build_finance_dashboard(conn, tx_limit=int(args.get("tx_limit") or 80))
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_finance_configure":
        res = lf.configure_plaid(
            client_id=str(args.get("client_id") or ""),
            production_secret=str(args.get("production_secret") or ""),
            sandbox_secret=str(args.get("sandbox_secret") or ""),
            env=str(args.get("env") or ""),
            redirect_uri=args.get("redirect_uri") if "redirect_uri" in args else None,
            validate=bool(args.get("validate", True)),
            backup_1password=bool(args.get("backup_1password", False)),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_finance_search_institutions":
        q = str(args.get("query") or "").strip()
        if not q:
            raise ValueError("query is required")
        client = lf.get_client(env=str(args.get("env") or "") or None)
        rows = client.search_institutions(q)
        out_i = {"ok": True, "query": q, "count": len(rows), "institutions": rows}
        return {"content": [{"type": "text", "text": json.dumps(out_i, indent=2, default=str)}], "structuredContent": out_i}

    if name == "life_finance_link_start":
        res = lpl.start_link_session(
            data_dir,
            preset=str(args.get("preset") or "bank_wallet_card"),
            item_id=str(args.get("item_id") or ""),
            env=str(args.get("env") or ""),
            setup_only=bool(args.get("setup_only", False)),
            open_browser=bool(args.get("open_browser", False)),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_finance_sync":
        res = lf.sync_all_items(
            conn,
            item_id=str(args.get("item_id") or ""),
            refresh_quotes=bool(args.get("refresh_quotes", False)),
            inv_days=int(args.get("inv_days") or 730),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}], "structuredContent": res}

    if name == "life_finance_transactions":
        act = str(args.get("action") or "query").strip().lower()
        if act == "update":
            tid = str(args.get("transaction_id") or "").strip()
            if not tid:
                raise ValueError("transaction_id is required for update")
            sets, params_u = ["updated_at = ?"], [utc_now_iso()]
            if "user_category" in args and args["user_category"] is not None:
                sets.append("user_category = ?")
                params_u.append(str(args["user_category"]).strip().upper())
            if "notes" in args and args["notes"] is not None:
                sets.append("notes = ?")
                params_u.append(str(args["notes"]).strip())
            if "is_transfer" in args and args["is_transfer"] is not None:
                sets.append("is_transfer = ?")
                params_u.append(1 if args["is_transfer"] else 0)
            params_u.append(tid)
            conn.execute(f"UPDATE fin_transactions SET {', '.join(sets)} WHERE transaction_id = ?", params_u)
            conn.commit()
            row = conn.execute("SELECT * FROM fin_transactions WHERE transaction_id = ?", (tid,)).fetchone()
            out_u = {"ok": True, "transaction": dict(row) if row else None}
            return {"content": [{"type": "text", "text": json.dumps(out_u, indent=2, default=str)}], "structuredContent": out_u}
        txs = lf.query_transactions(
            conn,
            query=str(args.get("query") or ""),
            account_id=str(args.get("account_id") or ""),
            category=str(args.get("category") or ""),
            direction=str(args.get("direction") or ""),
            pending_only=bool(args.get("pending_only", False)),
            start_date=str(args.get("start_date") or ""),
            end_date=str(args.get("end_date") or ""),
            limit=int(args.get("limit") or 120),
        )
        out_t = {"ok": True, "count": len(txs), "transactions": txs}
        return {"content": [{"type": "text", "text": json.dumps(out_t, indent=2, default=str)}], "structuredContent": out_t}

    if name == "life_finance_portfolio":
        q_res = lf.refresh_live_quotes(conn) if args.get("refresh_quotes") else None
        rep = lf.build_portfolio_report(conn, inv_tx_limit=int(args.get("inv_tx_limit") or 120))
        if q_res is not None:
            rep["quote_refresh"] = q_res
        return {"content": [{"type": "text", "text": json.dumps(rep, indent=2, default=str)}], "structuredContent": rep}

    if name == "life_finance_manage":
        act = str(args.get("action") or "").strip().lower()
        if act == "upsert_account":
            res_m = {"ok": True, "account": lf.upsert_manual_account(conn, args)}
        elif act == "delete_account":
            aid = str(args.get("account_id") or "").strip()
            if not aid:
                raise ValueError("account_id is required")
            conn.execute("DELETE FROM fin_accounts WHERE account_id = ? AND is_manual = 1", (aid,))
            lf.record_tombstone(conn, "fin_account", aid)
            conn.commit()
            lf.record_net_worth_snapshot(conn)
            res_m = {"ok": True, "deleted_account_id": aid}
        elif act == "toggle_hide_account":
            aid = str(args.get("account_id") or "").strip()
            if not aid:
                raise ValueError("account_id is required")
            row_a = conn.execute("SELECT is_hidden FROM fin_accounts WHERE account_id = ?", (aid,)).fetchone()
            if not row_a:
                raise ValueError(f"Account not found: {aid}")
            new_h = int(bool(args["is_hidden"])) if "is_hidden" in args and args["is_hidden"] is not None else (0 if row_a["is_hidden"] else 1)
            conn.execute("UPDATE fin_accounts SET is_hidden = ?, updated_at = ? WHERE account_id = ?", (new_h, utc_now_iso(), aid))
            conn.commit()
            lf.record_net_worth_snapshot(conn)
            res_m = {"ok": True, "account_id": aid, "is_hidden": bool(new_h)}
        elif act == "rename_account":
            aid = str(args.get("account_id") or "").strip()
            if not aid:
                raise ValueError("account_id is required")
            cname = str(args.get("custom_name") or "").strip()[:80]
            conn.execute("UPDATE fin_accounts SET custom_name = ?, updated_at = ? WHERE account_id = ?", (cname, utc_now_iso(), aid))
            conn.commit()
            res_m = {"ok": True, "account_id": aid, "custom_name": cname}
        elif act == "mute_recurring":
            sids = [str(s).strip() for s in (args.get("stream_ids") or []) if str(s).strip()]
            if args.get("stream_id"):
                sids.append(str(args["stream_id"]).strip())
            if not sids:
                raise ValueError("stream_id or stream_ids is required")
            muted = 1 if args.get("is_muted", True) else 0
            qmarks = ",".join("?" for _ in sids)
            conn.execute(f"UPDATE fin_recurring SET is_muted = ?, updated_at = ? WHERE stream_id IN ({qmarks})", [muted, utc_now_iso()] + sids)
            conn.commit()
            res_m = {"ok": True, "stream_ids": sids, "is_muted": bool(muted)}
        elif act == "recategorize":
            res_m = lf.recategorize_auto_transactions(conn)
        elif act == "import_csv":
            res_m = lf.import_csv_transactions(
                conn,
                account_id=str(args.get("account_id") or ""),
                csv_text=str(args.get("csv_text") or ""),
            )
        elif act == "upsert_budget":
            cat = str(args.get("category") or "").strip().upper()
            lim_u = float(args.get("monthly_limit_usd") or 0.0)
            if not cat or lim_u <= 0:
                raise ValueError("category and positive monthly_limit_usd are required")
            conn.execute(
                """
                INSERT INTO fin_budgets(category, monthly_limit_usd, notes, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(category) DO UPDATE SET monthly_limit_usd=excluded.monthly_limit_usd, notes=excluded.notes, updated_at=excluded.updated_at
                """,
                (cat, round(lim_u, 2), str(args.get("notes") or ""), utc_now_iso()),
            )
            conn.commit()
            res_m = {"ok": True, "category": cat, "monthly_limit_usd": round(lim_u, 2)}
        elif act == "delete_budget":
            cat = str(args.get("category") or "").strip().upper()
            conn.execute("DELETE FROM fin_budgets WHERE category = ?", (cat,))
            lf.record_tombstone(conn, "fin_budget", cat)
            conn.commit()
            res_m = {"ok": True, "deleted_category": cat}
        elif act == "force_refresh_item":
            iid = str(args.get("item_id") or "").strip()
            cfg = lf.load_secrets()
            it_sec = (cfg.get("items") or {}).get(iid) or {}
            tok = it_sec.get("access_token") or ""
            if not tok:
                raise ValueError(f"No local access_token for item {iid}")
            cl = lf.get_client(env=it_sec.get("env") or None)
            ref_out: Dict[str, Any] = {"ok": True, "item_id": iid, "refreshed": []}
            for fn_name, fn in (("investments", cl.refresh_investments), ("transactions", cl.refresh_transactions)):
                try:
                    fn(tok)
                    ref_out["refreshed"].append(fn_name)
                except Exception as exc:
                    ref_out.setdefault("notes", []).append(f"{fn_name}: {exc}")
            ref_out["sync"] = lf.sync_item(conn, iid)
            res_m = ref_out
        elif act == "disconnect_item":
            iid = str(args.get("item_id") or "").strip()
            if not iid:
                raise ValueError("item_id is required")
            cfg = lf.load_secrets()
            it_sec = (cfg.get("items") or {}).get(iid)
            removed_remote = False
            if it_sec and args.get("confirm_remove_at_plaid"):
                try:
                    cl = lf.get_client(env=it_sec.get("env") or None)
                    cl.remove_item(it_sec["access_token"])
                    removed_remote = True
                except Exception:
                    pass
            if iid in (cfg.get("items") or {}):
                cfg["items"].pop(iid, None)
                lf.save_secrets(cfg)
            conn.execute("DELETE FROM fin_holdings WHERE item_id = ?", (iid,))
            conn.execute("DELETE FROM fin_investment_txns WHERE item_id = ?", (iid,))
            conn.execute("DELETE FROM fin_recurring WHERE item_id = ?", (iid,))
            conn.execute("DELETE FROM fin_transactions WHERE item_id = ?", (iid,))
            conn.execute("DELETE FROM fin_accounts WHERE item_id = ?", (iid,))
            conn.execute("DELETE FROM fin_items WHERE item_id = ?", (iid,))
            conn.commit()
            lf.record_net_worth_snapshot(conn)
            res_m = {"ok": True, "disconnected_item_id": iid, "removed_at_plaid": removed_remote}
        elif act == "sandbox_demo":
            cl = lf.get_client(env="sandbox")
            pt = cl.sandbox_create_public_token(str(args.get("institution_id") or "ins_109508"))
            res_m = lf.register_linked_item(conn, public_token=pt, env="sandbox", institution_id=str(args.get("institution_id") or "ins_109508"), auto_sync=True)
        else:
            raise ValueError(f"Unknown finance manage action: {act}")
        return {"content": [{"type": "text", "text": json.dumps(res_m, indent=2, default=str)}], "structuredContent": res_m}

    if name == "life_sync_local":
        extra = ["--delta", "--json", "--data-dir", str(data_dir)]
        src_subset = str(args.get("sources") or "").strip()
        if src_subset:
            extra.extend(["--sources", src_subset])
        elif not args.get("include_google_cli"):
            extra.append("--local-only")
        return _text_result(_run_helper_script("life_ingest.py", extra, timeout=75))

    if name == "life_sync_peers":
        return _text_result(_run_helper_script("life_sync.py", ["--data-dir", str(data_dir), "--timeout", "18", "--json"], timeout=45))

    if name in pm.PRIVACY_TOOL_NAMES:
        pconn = pm.init_db(data_dir)
        try:
            return pm.handle_tool(name, args, pconn)
        finally:
            pconn.close()

    raise ValueError(f"Unknown tool: {name}")


_WRITE_LOCK = threading.Lock()


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    with _WRITE_LOCK:
        if use_cl:
            sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
        else:
            sys.stdout.buffer.write(encoded + b"\n")
        sys.stdout.buffer.flush()


def _open_worker_conn(data_dir: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(data_dir / "life_os.db"), timeout=25.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 25000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def serve_stdio(data_dir: Path) -> None:
    # Run one-time schema initialization on startup
    boot_conn = init_db(data_dir)
    boot_conn.close()

    def _dispatch_tool_call(req_id: Any, params: Dict[str, Any], use_cl: bool) -> None:
        wconn = _open_worker_conn(data_dir)
        try:
            try:
                result = handle_tool(params.get("name", ""), params.get("arguments") or {}, wconn, data_dir)
            except Exception as exc:
                result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)
        finally:
            try:
                wconn.close()
            except Exception:
                pass

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="life-mcp")
    try:
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                break
            raw = line.strip()
            if not raw:
                continue
            use_cl = False
            if raw.lower().startswith(b"content-length:"):
                use_cl = True
                length = int(raw.split(b":", 1)[1].strip())
                while True:
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                body = pm._read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
            method = msg.get("method")
            req_id = msg.get("id")
            if req_id is None:
                continue
            try:
                if method == "initialize":
                    cp = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                    proto = cp if cp in SUPPORTED_PROTOCOLS else "2025-03-26"
                    result: Dict[str, Any] = {
                        "protocolVersion": proto,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"listChanged": False, "subscribe": False},
                        },
                        "serverInfo": {"name": "life-os-hub", "version": SERVER_VERSION},
                        "instructions": (
                            "your Cross-Platform Life OS SQLite FTS5 ledger, Money Manager & Sovereign Privacy Command Center: "
                            "real-life action items, deadlines, Life Vault cases/IDs/policies, Money Manager & Portfolio, "
                            "7-pillar Privacy Command Center (155+ broker umbrellas, CCPA/DROP, 1Password & Passkey hygiene, account deletions, OSINT diff, spam & debt defense), "
                            "unified Gmail/Fastmail/Drive/Beeper SMS/Keep/Calendar index, incremental delta auto-sync, and Mac <-> Windows CRDT sync."
                        ),
                    }
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
                elif method == "ping":
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {}}, use_cl)
                elif method == "tools/list":
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}, use_cl)
                elif method == "tools/call":
                    params = msg.get("params") or {}
                    executor.submit(_dispatch_tool_call, req_id, params, use_cl)
                elif method == "resources/list":
                    result = {
                        "resources": [
                            {
                                "uri": APP_URI,
                                "name": "Life",
                                "description": "Interactive Life OS Command Center for action items, deadlines, Money Manager, 7-pillar Privacy Command Center, Inbox Zero & Triage, Drive docs, Life Vault, and universal search",
                                "mimeType": "text/html;profile=mcp-app",
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
                elif method == "resources/read":
                    uri = (msg.get("params") or {}).get("uri", "")
                    if uri == APP_URI:
                        result = {
                            "contents": [
                                {
                                    "uri": APP_URI,
                                    "mimeType": "text/html;profile=mcp-app",
                                    "text": load_hub_html(),
                                    "_meta": {"ui": {"prefersBorder": False}},
                                }
                            ]
                        }
                        _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
                    else:
                        raise ValueError(f"Unknown resource URI: {uri}")
                elif method == "prompts/list":
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}, use_cl)
                else:
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
            except Exception as exc:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)
    finally:
        executor.shutdown(wait=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    ns = parser.parse_args()
    serve_stdio(Path(ns.data_dir))
