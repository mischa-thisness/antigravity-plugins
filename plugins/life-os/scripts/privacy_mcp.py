#!/usr/bin/env python3
"""
Sovereign Privacy Sweep, Spam Hygiene, Account Erasure, OSINT Diff, Data-Sharing,
Debt-Collector Statutory Enforcement & 1Password Credential Hygiene Engine (v3.1.0),
integrated into Life OS (`life-os_hub`).

100% Portable & Shareable (Python 3.9+ stdlib only, zero external dependencies):
- Data directory defaults to $LIFE_OS_DATA_DIR or $PRIVACY_COUNSEL_DATA_DIR or ~/.gemini/cortex.
- Non-destructive migrations preserve all v1/v2/v3 privacy rows in unified life_os.db.
- Auto-seeds 155+ data broker & umbrella rows from datasets/broker_umbrellas.json.
- Tracks 1Password logins, accounts without passwords, rotation queues (P0/P1/weak/breached), and passkey readiness (ZERO plaintext secrets stored).
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
SERVER_VERSION = "3.1.0"
APP_URI = "ui://life-os/app.html"

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from private_files import private_file  # noqa: E402
PLUGIN_ROOT = SCRIPT_DIR.parent
DEFAULT_DATA_DIR = Path(
    os.environ.get("LIFE_OS_DATA_DIR")
    or os.environ.get("PRIVACY_COUNSEL_DATA_DIR")
    or os.path.expanduser("~/.gemini/cortex")
)


def local_today() -> date:
    return datetime.now().astimezone().date()


def local_now_iso() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def utc_stamp() -> str:
    """Timestamp for stored rows: sync compares them between machines as UTC (SQLite's own format)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_to_local(stamp: str) -> str:
    """A stored utc_stamp() as local time, for display."""
    try:
        return datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return stamp


def parse_iso_date(value: Optional[str]) -> date:
    if value:
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").date()
        except Exception:
            pass
    return local_today()


def is_iso_date(value: Any) -> bool:
    try:
        datetime.strptime(str(value or "")[:10], "%Y-%m-%d")
        return True
    except ValueError:
        return False


def date_arg(args: Dict[str, Any], field: str) -> str:
    """A date argument as YYYY-MM-DD or "". Anything else is refused: guessing would give a wrong legal deadline."""
    raw = str(args.get(field) or "").strip()
    if raw and not is_iso_date(raw):
        raise ValueError(f"{field} must be YYYY-MM-DD, got {raw!r}")
    return raw[:10]


def add_calendar_days(start_iso: str, days: int) -> str:
    if start_iso and not is_iso_date(start_iso):
        return ""
    return (parse_iso_date(start_iso) + timedelta(days=days)).strftime("%Y-%m-%d")


def add_business_days(start_iso: str, business_days: int) -> str:
    if start_iso and not is_iso_date(start_iso):
        return ""
    cur = parse_iso_date(start_iso)
    added = 0
    while added < business_days:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            added += 1
    return cur.strftime("%Y-%m-%d")


def add_months(start_iso: str, months: int) -> str:
    start = parse_iso_date(start_iso)
    y, m0 = divmod(start.year * 12 + start.month - 1 + months, 12)
    return date(y, m0 + 1, min(start.day, calendar.monthrange(y, m0 + 1)[1])).strftime("%Y-%m-%d")


def request_deadlines(sent: str, jurisdiction: str) -> Dict[str, str]:
    """Receipt-confirmation, response and extended deadlines for a request sent on `sent`."""
    law = (jurisdiction or "").upper()
    if "GDPR" in law and "CCPA" not in law:  # Art. 12(3): one month, extendable by two more; no 10-day receipt rule
        return {"ack": "", "respond": add_months(sent, 1), "extended": add_months(sent, 3)}
    if law.startswith("FCRA"):  # 15 U.S.C. 1681i(a)(1): 30 days, 45 when extended
        return {"ack": "", "respond": add_calendar_days(sent, 30), "extended": add_calendar_days(sent, 45)}
    return {"ack": add_business_days(sent, 10), "respond": add_calendar_days(sent, 45), "extended": add_calendar_days(sent, 90)}


def debt_clocks(row: Dict[str, Any], today: str) -> Dict[str, Any]:
    """Add the dates that matter to the consumer to a debt_collector_cases row.

    FDCPA suits run one year from each violation (15 U.S.C. 1692k(d)), so the cutoff shown is the earliest one
    still ahead: a later contact never extends the time to sue over an earlier one.
    """
    first, latest = str(row.get("first_contact_date") or ""), str(row.get("latest_contact_date") or "")
    cutoffs = sorted({add_calendar_days(d, 365) for d in (first, latest) if is_iso_date(d)})
    if cutoffs:
        ahead = [c for c in cutoffs if c >= today]
        row["fdcpa_sol_1yr_cutoff"] = ahead[0] if ahead else cutoffs[-1]
    if is_iso_date(first):
        row["fdcpa_first_contact_cutoff"] = add_calendar_days(first, 365)
        if not row.get("validation_notice_sent"):
            # 15 U.S.C. 1692g(b): a written dispute within 30 days of the notice stops collection until it is verified
            row["validation_dispute_deadline_30d"] = add_calendar_days(first, 30)
    return row


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: Dict[str, str]) -> None:
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for col, col_def in columns.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def _seed_broker_registry(conn: sqlite3.Connection) -> int:
    dataset_path = PLUGIN_ROOT / "datasets" / "broker_umbrellas.json"
    if not dataset_path.exists():
        return 0
    try:
        payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    except Exception:
        return 0
    brokers = payload.get("brokers") or []
    now_ts = utc_stamp()
    inserted = 0
    for b in brokers:
        name = (b.get("name") or "").strip()
        if not name:
            continue
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO broker_registry(
                name, domain, parent_umbrella, category, priority, optout_url, dpo_email,
                requires_captcha, requires_id, requires_phone, paid_barrier,
                status, notes, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'not_checked', ?, ?)
            """,
            (
                name,
                (b.get("domain") or "").strip().lower(),
                (b.get("parent_umbrella") or "Independent").strip(),
                (b.get("category") or "people_search").strip(),
                (b.get("priority") or "medium").strip(),
                (b.get("optout_url") or "").strip(),
                (b.get("dpo_email") or "").strip(),
                1 if b.get("requires_captcha") else 0,
                1 if b.get("requires_id") else 0,
                1 if b.get("requires_phone") else 0,
                1 if b.get("paid_barrier") else 0,
                (b.get("notes") or "").strip(),
                now_ts,
            ),
        )
        if cur.rowcount > 0:
            inserted += 1
    return inserted


_PRIVACY_TABLES = (
    "ccpa_cases",
    "case_events",
    "spam_senders",
    "account_inventory",
    "broker_registry",
    "data_sharing_edges",
    "osint_snapshots",
    "debt_collector_cases",
)


def _migrate_legacy_privacy_db(conn: sqlite3.Connection, data_dir: Path) -> int:
    """One-time lossless migration from legacy privacy_cases.db into unified life_os.db."""
    legacy_db = data_dir / "privacy_cases.db"
    if not legacy_db.exists():
        return 0
    migrated = 0
    try:
        src = sqlite3.connect(f"file:{legacy_db}?mode=ro", uri=True, timeout=10.0)
        src.row_factory = sqlite3.Row
        try:
            src_tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for tbl in _PRIVACY_TABLES:
                if tbl not in src_tables:
                    continue
                dst_cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall() if r["name"] != "id"]
                src_cols = {r["name"] for r in src.execute(f"PRAGMA table_info({tbl})").fetchall()}
                common = [c for c in dst_cols if c in src_cols]
                if not common:
                    continue
                col_list = ", ".join(common)
                ph = ", ".join("?" for _ in common)
                rows = src.execute(f"SELECT {col_list} FROM {tbl}").fetchall()
                for row in rows:
                    cur = conn.execute(f"INSERT OR IGNORE INTO {tbl}({col_list}) VALUES({ph})", tuple(row[c] for c in common))
                    if cur.rowcount > 0:
                        migrated += 1
            conn.commit()
        finally:
            src.close()
        # Rename legacy DB (and any stale WAL/SHM) out of active path once safely unified
        done_path = data_dir / "privacy_cases.db.migrated"
        try:
            if done_path.exists():
                done_path.unlink()
            legacy_db.rename(done_path)
            for suf in ("-wal", "-shm"):
                aux = data_dir / f"privacy_cases.db{suf}"
                if aux.exists():
                    aux.unlink()
        except Exception:
            pass
    except Exception:
        pass
    return migrated


PRIVACY_TABLE_KEYS: Dict[str, tuple] = {
    "ccpa_cases": (("broker",), "updated_at"),
    "spam_senders": (("sender_domain",), "updated_at"),
    "account_inventory": (("service_name",), "updated_at"),
    "broker_registry": (("name",), "updated_at"),
    "data_sharing_edges": (("source_service", "target_entity", "edge_type"), "updated_at"),
    "osint_snapshots": (("source_tool", "finding_key"), "last_seen"),
    "debt_collector_cases": (("collector_name",), "updated_at"),
}


def ensure_privacy_schema(conn: sqlite3.Connection, data_dir: Optional[Path] = None) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sync_tombstones (
            entity_type TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            deleted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY(entity_type, entity_key)
        );
        """
    )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ccpa_cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            broker TEXT NOT NULL UNIQUE,
            target_email TEXT NOT NULL DEFAULT '',
            optout_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'sent',
            ticket_ref TEXT NOT NULL DEFAULT '',
            sent_date TEXT NOT NULL,
            deadline_45d TEXT NOT NULL,
            gmail_thread_id TEXT NOT NULL DEFAULT '',
            next_action TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS case_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_broker TEXT NOT NULL,
            event_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_case_events_broker ON case_events(case_broker, created_at);

        CREATE TABLE IF NOT EXISTS spam_senders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_domain TEXT NOT NULL UNIQUE,
            sender_address TEXT NOT NULL DEFAULT '',
            inbox TEXT NOT NULL DEFAULT 'gmail',
            classification TEXT NOT NULL DEFAULT 'marketing_bulk',
            message_count INTEGER NOT NULL DEFAULT 1,
            dkim_aligned INTEGER NOT NULL DEFAULT 0,
            has_rfc8058 INTEGER NOT NULL DEFAULT 0,
            list_unsubscribe_url TEXT NOT NULL DEFAULT '',
            masked_email_alias TEXT NOT NULL DEFAULT '',
            action_taken TEXT NOT NULL DEFAULT 'pending',
            action_date TEXT NOT NULL DEFAULT '',
            can_spam_deadline_10bd TEXT NOT NULL DEFAULT '',
            post_unsub_violations INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS account_inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            service_name TEXT NOT NULL UNIQUE,
            domain TEXT NOT NULL DEFAULT '',
            account_email TEXT NOT NULL DEFAULT '',
            username TEXT NOT NULL DEFAULT '',
            discovery_sources TEXT NOT NULL DEFAULT '',
            oauth_provider TEXT NOT NULL DEFAULT 'none',
            sso_dependents TEXT NOT NULL DEFAULT '',
            has_financial_or_tax_data INTEGER NOT NULL DEFAULT 0,
            jdm_difficulty TEXT NOT NULL DEFAULT 'unknown',
            jdm_delete_url TEXT NOT NULL DEFAULT '',
            jgmd_export_url TEXT NOT NULL DEFAULT '',
            dpo_email TEXT NOT NULL DEFAULT '',
            user_decision TEXT NOT NULL DEFAULT 'unreviewed',
            deletion_status TEXT NOT NULL DEFAULT 'not_started',
            grace_period_end TEXT NOT NULL DEFAULT '',
            deadline_45d TEXT NOT NULL DEFAULT '',
            alias_to_burn TEXT NOT NULL DEFAULT '',
            thread_id TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS broker_registry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            domain TEXT NOT NULL DEFAULT '',
            parent_umbrella TEXT NOT NULL DEFAULT 'Independent',
            category TEXT NOT NULL DEFAULT 'people_search',
            priority TEXT NOT NULL DEFAULT 'medium',
            optout_url TEXT NOT NULL DEFAULT '',
            dpo_email TEXT NOT NULL DEFAULT '',
            requires_captcha INTEGER NOT NULL DEFAULT 0,
            requires_id INTEGER NOT NULL DEFAULT 0,
            requires_phone INTEGER NOT NULL DEFAULT 0,
            paid_barrier INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'not_checked',
            last_checked TEXT NOT NULL DEFAULT '',
            next_recheck TEXT NOT NULL DEFAULT '',
            evidence_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_broker_umbrella ON broker_registry(parent_umbrella, status);

        CREATE TABLE IF NOT EXISTS data_sharing_edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_service TEXT NOT NULL,
            target_entity TEXT NOT NULL,
            edge_type TEXT NOT NULL,
            risk_level TEXT NOT NULL DEFAULT 'medium',
            tosdr_grade TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            remediation_url TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            discovered_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source_service, target_entity, edge_type)
        );

        CREATE TABLE IF NOT EXISTS osint_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date TEXT NOT NULL,
            source_tool TEXT NOT NULL,
            query_target TEXT NOT NULL,
            finding_key TEXT NOT NULL,
            finding_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            severity TEXT NOT NULL DEFAULT 'medium',
            details_json TEXT NOT NULL DEFAULT '{}',
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            UNIQUE(source_tool, finding_key)
        );

        CREATE TABLE IF NOT EXISTS debt_collector_cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collector_name TEXT NOT NULL UNIQUE,
            original_creditor TEXT NOT NULL DEFAULT '',
            account_last4 TEXT NOT NULL DEFAULT '',
            claimed_balance TEXT NOT NULL DEFAULT '',
            file_reference TEXT NOT NULL DEFAULT '',
            first_contact_date TEXT NOT NULL DEFAULT '',
            latest_contact_date TEXT NOT NULL DEFAULT '',
            contact_count INTEGER NOT NULL DEFAULT 1,
            is_time_barred INTEGER NOT NULL DEFAULT 0,
            validation_notice_sent INTEGER NOT NULL DEFAULT 0,
            cra_dispute_sent_date TEXT NOT NULL DEFAULT '',
            cra_dispute_deadline_30d TEXT NOT NULL DEFAULT '',
            fdcpa_sol_1yr_cutoff TEXT NOT NULL DEFAULT '',
            suspected_violations TEXT NOT NULL DEFAULT '',
            applicable_statutes TEXT NOT NULL DEFAULT '',
            evidence_refs TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'evidence_gathering',
            next_action TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        """
    )

    _ensure_columns(
        conn,
        "ccpa_cases",
        {
            "category": "TEXT NOT NULL DEFAULT 'people_search'",
            "jurisdiction": "TEXT NOT NULL DEFAULT 'CCPA_CPRA'",
            "ack_deadline_10bd": "TEXT NOT NULL DEFAULT ''",
            "deadline_90d": "TEXT NOT NULL DEFAULT ''",
            "recheck_date": "TEXT NOT NULL DEFAULT ''",
            "affiliate_network": "TEXT NOT NULL DEFAULT ''",
            "fastmail_thread_id": "TEXT NOT NULL DEFAULT ''",
            "evidence_path": "TEXT NOT NULL DEFAULT ''",
            "masked_email_used": "TEXT NOT NULL DEFAULT ''",
        },
    )

    _ensure_columns(
        conn,
        "account_inventory",
        {
            "tosdr_grade": "TEXT NOT NULL DEFAULT ''",
            "last_verified_at": "TEXT NOT NULL DEFAULT ''",
            "in_1password": "INTEGER NOT NULL DEFAULT 0",
            "op_item_id": "TEXT NOT NULL DEFAULT ''",
            "op_vault": "TEXT NOT NULL DEFAULT ''",
            "op_title": "TEXT NOT NULL DEFAULT ''",
            "op_url": "TEXT NOT NULL DEFAULT ''",
            "has_password": "INTEGER NOT NULL DEFAULT 0",
            "auth_method": "TEXT NOT NULL DEFAULT 'unknown'",
            "password_strength": "TEXT NOT NULL DEFAULT ''",
            "is_reused_password": "INTEGER NOT NULL DEFAULT 0",
            "has_totp": "INTEGER NOT NULL DEFAULT 0",
            "has_passkey": "INTEGER NOT NULL DEFAULT 0",
            "passkey_supported": "TEXT NOT NULL DEFAULT 'unknown'",
            "passkey_setup_url": "TEXT NOT NULL DEFAULT ''",
            "rotation_status": "TEXT NOT NULL DEFAULT 'none'",
            "rotation_reason": "TEXT NOT NULL DEFAULT ''",
            "rotated_at": "TEXT NOT NULL DEFAULT ''",
            "hibp_breached": "INTEGER NOT NULL DEFAULT 0",
            "op_tags": "TEXT NOT NULL DEFAULT ''",
            "op_synced_at": "TEXT NOT NULL DEFAULT ''",
            "op_item_updated_at": "TEXT NOT NULL DEFAULT ''",
        },
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_account_op_item_id ON account_inventory(op_item_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_account_hygiene ON account_inventory(in_1password, rotation_status, auth_method)")

    if data_dir is not None:
        _migrate_legacy_privacy_db(conn, data_dir)

    legacy_rows = conn.execute(
        "SELECT id, sent_date FROM ccpa_cases WHERE ack_deadline_10bd = '' AND sent_date != '' "
        "AND upper(jurisdiction) NOT LIKE '%GDPR%' AND upper(jurisdiction) NOT LIKE 'FCRA%'"
    ).fetchall()
    for row in legacy_rows:
        ack_dl = add_business_days(row["sent_date"], 10)
        conn.execute("UPDATE ccpa_cases SET ack_deadline_10bd = ? WHERE id = ?", (ack_dl, row["id"]))

    conn.execute(
        "UPDATE ccpa_cases SET deadline_90d = date(sent_date, '+90 days') "
        "WHERE status = 'drop_submitted' AND deadline_90d = '' AND date(sent_date) IS NOT NULL"
    )

    if conn.execute("SELECT COUNT(*) FROM broker_registry").fetchone()[0] == 0:
        _seed_broker_registry(conn)

    conn.commit()


def delete_privacy_row(conn: sqlite3.Connection, table: str, key_vals: tuple, deleted_at: str = "") -> int:
    if table not in PRIVACY_TABLE_KEYS:
        raise ValueError(f"Unsupported privacy table for tombstone delete: {table}")
    key_cols, _ = PRIVACY_TABLE_KEYS[table]
    if len(key_cols) != len(key_vals):
        raise ValueError(f"Expected {len(key_cols)} key values for {table}")
    where_sql = " AND ".join(f"{c} = ?" for c in key_cols)
    cur = conn.execute(f"DELETE FROM {table} WHERE {where_sql}", tuple(str(v) for v in key_vals))
    ts = deleted_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ekey = "|".join(str(v) for v in key_vals)
    conn.execute(
        """
        INSERT INTO sync_tombstones(entity_type, entity_key, deleted_at) VALUES(?, ?, ?)
        ON CONFLICT(entity_type, entity_key) DO UPDATE SET
            deleted_at = CASE WHEN excluded.deleted_at > sync_tombstones.deleted_at THEN excluded.deleted_at ELSE sync_tombstones.deleted_at END
        """,
        (f"privacy:{table}", ekey, ts),
    )
    conn.commit()
    return cur.rowcount


def init_db(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(private_file(data_dir / "life_os.db"), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_privacy_schema(conn, data_dir)
    return conn


CCPA_STATUSES = [
    "sent", "acknowledged", "bounced", "portal_required", "blocked_captcha",
    "needs_reply", "extended_90d", "drop_submitted", "completed",
    "verified_removed", "relisted", "escalated_cppa", "action_required", "escalated",
]

CCPA_CATEGORIES = [
    "people_search", "data_broker", "drop_registry", "credit_bureau",
    "facial_rec", "search_engine", "company_dsar", "broker", "account",
]

SPAM_CLASSIFICATIONS = [
    "newsletter", "marketing_bulk", "cold_b2b", "true_spam",
    "phishing", "transactional", "leaked_alias",
]

SPAM_ACTIONS = [
    "pending", "rfc8058_unsubscribed", "reported_spam", "filter_blocked",
    "alias_burned", "kept_transactional", "can_spam_escalated",
]

ACCOUNT_DECISIONS = ["unreviewed", "keep", "delete_selected", "export_first", "deferred"]

ACCOUNT_DELETION_STATUSES = [
    "not_started", "export_pending", "export_done", "oauth_revoked",
    "requested_email", "requested_portal", "awaiting_grace_period",
    "deleted", "archived_in_1p", "blocked",
]

BROKER_STATUSES = [
    "not_checked", "listed", "not_listed", "requested", "portal_required",
    "blocked_captcha", "suppressed", "verified_removed", "relisted",
    "defunct", "not_applicable",
]

# Only genuine corporate umbrellas with a single shared opt-out portal may bulk-cascade.
# Category groupings (FCRA_CRA, FCRA_Specialty, Carrier_CPNI, Facial_Rec,
# Financial_Aggregator, FastPeopleSearch_Network, etc.) require individual submissions.
UNIFIED_CASCADE_UMBRELLAS = frozenset({
    "PeopleConnect",
    "LTVCO",
    "CA_DROP",
    "InfoPay",
    "PeopleFinders_Enformion",
    "Whitepages",
    "Spokeo",
    "Radaris_Centeda",
    "Acxiom_LiveRamp",
    "LexisNexis_RELX",
})

SHARING_EDGE_TYPES = [
    "oauth_grant", "plaid_bank_link", "whois_leak", "tosdr_grade",
    "handle_reuse", "breach_exposure", "broker_feed", "adtech_tracker",
    "telematics", "cpni_carrier", "public_record", "other",
]

OSINT_STATUSES = ["active", "removed", "new", "reappeared", "false_positive", "resolved"]

DEBT_STATUSES = [
    "evidence_gathering", "validation_sent", "cra_disputed",
    "cfpb_filed", "attorney_review", "resolved", "monitoring",
]

AUTH_METHODS = [
    "password", "passkey", "passkey+password", "sso",
    "missing_password", "not_in_1p", "archived_1p", "unknown",
]

ROTATION_STATUSES = [
    "rotate_p0", "rotate_p1", "weak", "breached", "rotated", "ok", "none",
]

PASSKEY_SUPPORT_STATUSES = [
    "saved", "available", "mfa_only", "sso_inherited", "no", "unknown",
]


def load_hub_html() -> str:
    ui_path = SCRIPT_DIR / "privacy_hub_ui.html"
    if ui_path.exists():
        return ui_path.read_text(encoding="utf-8")
    return "<html><body><h2>Privacy Hub UI file missing.</h2></body></html>"


# A deadline day is still on time. A bounced request never started the clock, and DROP brokers have up to
# 45 days to fetch a request plus 45 to act on it, so those cases are tracked by deadline_90d instead.
_OVERDUE_SQL = (
    "status NOT IN ('completed','verified_removed','extended_90d','drop_submitted','bounced') "
    "AND deadline_45d != '' AND deadline_45d < ?"
)


def build_summary(conn: sqlite3.Connection, today: str) -> Dict[str, Any]:
    def group_counts(sql: str) -> Dict[str, int]:
        return {row[0]: row[1] for row in conn.execute(sql).fetchall()}

    return {
        "as_of_local": today,
        "pillar_1_internet_erasure": {
            "total_cases": conn.execute("SELECT COUNT(*) FROM ccpa_cases").fetchone()[0],
            "by_status": group_counts("SELECT status, COUNT(*) FROM ccpa_cases GROUP BY status"),
            "by_category": group_counts("SELECT category, COUNT(*) FROM ccpa_cases GROUP BY category"),
            "overdue_10bd_ack": conn.execute(
                "SELECT COUNT(*) FROM ccpa_cases WHERE status = 'sent' AND ack_deadline_10bd != '' AND ack_deadline_10bd < ?",
                (today,),
            ).fetchone()[0],
            "overdue_45d": conn.execute(
                f"SELECT COUNT(*) FROM ccpa_cases WHERE {_OVERDUE_SQL}",
                (today,),
            ).fetchone()[0],
            "rechecks_due": conn.execute(
                "SELECT COUNT(*) FROM ccpa_cases WHERE status IN ('completed','verified_removed') AND recheck_date != '' AND recheck_date <= ?",
                (today,),
            ).fetchone()[0],
        },
        "pillar_2_email_spam_hygiene": {
            "total_senders_tracked": conn.execute("SELECT COUNT(*) FROM spam_senders").fetchone()[0],
            "by_action": group_counts("SELECT action_taken, COUNT(*) FROM spam_senders GROUP BY action_taken"),
            "by_classification": group_counts("SELECT classification, COUNT(*) FROM spam_senders GROUP BY classification"),
            "can_spam_violation_senders": conn.execute(
                "SELECT COUNT(*) FROM spam_senders WHERE post_unsub_violations > 0"
            ).fetchone()[0],
        },
        "pillar_3_selective_account_removal": {
            "total_discovered": conn.execute("SELECT COUNT(*) FROM account_inventory").fetchone()[0],
            "by_user_decision": group_counts("SELECT user_decision, COUNT(*) FROM account_inventory GROUP BY user_decision"),
            "by_deletion_status": group_counts("SELECT deletion_status, COUNT(*) FROM account_inventory GROUP BY deletion_status"),
            "selected_with_blast_radius_flags": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE user_decision IN ('delete_selected','export_first') AND (sso_dependents != '' OR has_financial_or_tax_data = 1)"
            ).fetchone()[0],
        },
        "pillar_4_broker_umbrella_coverage": {
            "total_brokers": conn.execute("SELECT COUNT(*) FROM broker_registry").fetchone()[0],
            "umbrella_count": conn.execute(
                "SELECT COUNT(DISTINCT parent_umbrella) FROM broker_registry WHERE parent_umbrella != 'Independent'"
            ).fetchone()[0],
            "by_status": group_counts("SELECT status, COUNT(*) FROM broker_registry GROUP BY status"),
            "by_category": group_counts("SELECT category, COUNT(*) FROM broker_registry GROUP BY category"),
            "suppressed_or_removed": conn.execute(
                "SELECT COUNT(*) FROM broker_registry WHERE status IN ('suppressed','verified_removed','not_listed','defunct')"
            ).fetchone()[0],
            "rechecks_due": conn.execute(
                "SELECT COUNT(*) FROM broker_registry WHERE next_recheck != '' AND next_recheck <= ?",
                (today,),
            ).fetchone()[0],
        },
        "pillar_5_data_sharing_and_osint": {
            "active_sharing_edges": conn.execute(
                "SELECT COUNT(*) FROM data_sharing_edges WHERE status = 'active'"
            ).fetchone()[0],
            "critical_or_high_risks": conn.execute(
                "SELECT COUNT(*) FROM data_sharing_edges WHERE status = 'active' AND risk_level IN ('critical','high')"
            ).fetchone()[0],
            "osint_total_findings": conn.execute("SELECT COUNT(*) FROM osint_snapshots").fetchone()[0],
            "osint_active_findings": conn.execute(
                "SELECT COUNT(*) FROM osint_snapshots WHERE status IN ('active','new','reappeared')"
            ).fetchone()[0],
            "osint_reappeared_alerts": conn.execute(
                "SELECT COUNT(*) FROM osint_snapshots WHERE status = 'reappeared'"
            ).fetchone()[0],
        },
        "pillar_6_debt_collector_enforcement": {
            "total_cases": conn.execute("SELECT COUNT(*) FROM debt_collector_cases").fetchone()[0],
            "time_barred_cases": conn.execute(
                "SELECT COUNT(*) FROM debt_collector_cases WHERE is_time_barred = 1"
            ).fetchone()[0],
            "by_status": group_counts("SELECT status, COUNT(*) FROM debt_collector_cases GROUP BY status"),
        },
        "pillar_7_password_and_1p_hygiene": {
            "total_in_1password": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1"
            ).fetchone()[0],
            "with_password": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND has_password = 1"
            ).fetchone()[0],
            "passwordless_passkey_or_sso": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND auth_method IN ('passkey','sso')"
            ).fetchone()[0],
            "in_1p_missing_password": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND auth_method = 'missing_password'"
            ).fetchone()[0],
            "not_in_1password_active": conn.execute(
                """
                SELECT COUNT(*) FROM account_inventory
                WHERE in_1password = 0 AND auth_method = 'not_in_1p'
                  AND deletion_status NOT IN ('deleted','archived_in_1p')
                  AND domain != '' AND domain != '.' AND instr(domain, '.') > 0
                """
            ).fetchone()[0],
            "not_in_1password_email_noise": conn.execute(
                """
                SELECT COUNT(*) FROM account_inventory
                WHERE in_1password = 0 AND auth_method = 'not_in_1p'
                  AND deletion_status NOT IN ('deleted','archived_in_1p')
                  AND (domain = '' OR domain = '.' OR instr(domain, '.') = 0)
                """
            ).fetchone()[0],
            "archived_or_removed_1p": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE auth_method = 'archived_1p'"
            ).fetchone()[0],
            "needs_rotation_total": conn.execute(
                """
                SELECT COUNT(*) FROM account_inventory
                WHERE rotation_status IN ('rotate_p0','rotate_p1','weak','breached')
                  AND deletion_status NOT IN ('deleted','archived_in_1p')
                """
            ).fetchone()[0],
            "rotate_p0": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE rotation_status = 'rotate_p0' AND deletion_status NOT IN ('deleted','archived_in_1p')"
            ).fetchone()[0],
            "rotate_p1": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE rotation_status = 'rotate_p1' AND deletion_status NOT IN ('deleted','archived_in_1p')"
            ).fetchone()[0],
            "weak_or_breached": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE rotation_status IN ('weak','breached') AND deletion_status NOT IN ('deleted','archived_in_1p')"
            ).fetchone()[0],
            "reused_passwords": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND is_reused_password = 1"
            ).fetchone()[0],
            "rotated_done": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE rotation_status = 'rotated'"
            ).fetchone()[0],
            "has_passkey": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND has_passkey = 1"
            ).fetchone()[0],
            "passkey_available": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND has_passkey = 0 AND passkey_supported IN ('available','mfa_only')"
            ).fetchone()[0],
            "has_totp": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND has_totp = 1"
            ).fetchone()[0],
            "hibp_breached_active": conn.execute(
                "SELECT COUNT(*) FROM account_inventory WHERE hibp_breached = 1 AND deletion_status NOT IN ('deleted','archived_in_1p')"
            ).fetchone()[0],
            "by_auth_method": group_counts("SELECT auth_method, COUNT(*) FROM account_inventory GROUP BY auth_method"),
            "by_rotation_status": group_counts("SELECT rotation_status, COUNT(*) FROM account_inventory GROUP BY rotation_status"),
            "last_op_sync": utc_to_local(conn.execute("SELECT COALESCE(MAX(op_synced_at), '') FROM account_inventory").fetchone()[0] or ""),
        },
    }


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "ccpa_upsert_case",
        "description": (
            "Create or update a CCPA/CPRA/DROP/FCRA/GDPR deletion or opt-out case in the SQLite ledger. "
            "Auto-computes 10-business-day receipt confirmation deadline (11 CCR § 7021(a)), 45-day fulfillment "
            "deadline (Cal. Civ. Code § 1798.130(a)(2)(A); one month for GDPR, 30 days for FCRA), optional 90-day "
            "extension (also the outer limit for DROP), and 90-day re-listing recheck "
            "upon completion, and appends an immutable audit entry to case_events."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "broker": {"type": "string"},
                "status": {"type": "string", "enum": CCPA_STATUSES},
                "target_email": {"type": "string", "default": ""},
                "optout_url": {"type": "string", "default": ""},
                "ticket_ref": {"type": "string", "default": ""},
                "sent_date": {"type": "string"},
                "gmail_thread_id": {"type": "string", "default": ""},
                "fastmail_thread_id": {"type": "string", "default": ""},
                "next_action": {"type": "string", "default": ""},
                "notes": {"type": "string", "default": ""},
                "category": {"type": "string", "enum": CCPA_CATEGORIES, "default": "people_search"},
                "jurisdiction": {"type": "string", "default": "CCPA_CPRA"},
                "affiliate_network": {"type": "string", "default": ""},
                "masked_email_used": {"type": "string", "default": ""},
                "evidence_path": {"type": "string", "default": ""},
                "recheck_date": {"type": "string", "default": ""},
            },
            "required": ["broker", "status"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "ccpa_list_cases",
        "description": "List tracked privacy deletion/opt-out cases with optional filters by status, category, or jurisdiction.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "category": {"type": "string"},
                "jurisdiction": {"type": "string"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "ccpa_action_queue",
        "description": (
            "Return prioritized action items using local timezone date: bounces/portals/CAPTCHAs, "
            "replies needing 11 CCR § 7060 pushback, missed 10-business-day receipt confirmations, "
            "overdue 45/90-day statutory windows, 90-day re-listing rechecks due, plus cross-pillar counts."
        ),
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "privacy_case_history",
        "description": "Return the immutable chronological audit trail (case_events) for a broker/company case.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "broker": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "spam_upsert_sender",
        "description": "Track a spam, marketing, newsletter, or leaked-alias sender with RFC 8058 & CAN-SPAM 10bd deadline tracking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sender_domain": {"type": "string"},
                "sender_address": {"type": "string", "default": ""},
                "inbox": {"type": "string", "enum": ["gmail", "fastmail", "both"], "default": "gmail"},
                "classification": {"type": "string", "enum": SPAM_CLASSIFICATIONS, "default": "marketing_bulk"},
                "message_count": {"type": "integer", "default": 1},
                "dkim_aligned": {"type": "boolean", "default": False},
                "has_rfc8058": {"type": "boolean", "default": False},
                "list_unsubscribe_url": {"type": "string", "default": ""},
                "masked_email_alias": {"type": "string", "default": ""},
                "action_taken": {"type": "string", "enum": SPAM_ACTIONS, "default": "pending"},
                "action_date": {"type": "string", "default": ""},
                "post_unsub_violations": {"type": "integer", "default": 0},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["sender_domain"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "spam_list_senders",
        "description": "List tracked spam/newsletter senders filtered by classification, action_taken, inbox, or CAN-SPAM violations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "classification": {"type": "string"},
                "action_taken": {"type": "string"},
                "inbox": {"type": "string"},
                "violations_only": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "account_upsert",
        "description": "Add or update a discovered online account in account_inventory with JDM/JGMD/ToS;DR, 1Password login, rotation, and passkey metadata (ZERO secrets).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "service_name": {"type": "string"},
                "domain": {"type": "string", "default": ""},
                "account_email": {"type": "string", "default": ""},
                "username": {"type": "string", "default": ""},
                "discovery_sources": {"type": "string", "default": ""},
                "oauth_provider": {"type": "string", "enum": ["none", "google", "apple", "github", "microsoft", "other"], "default": "none"},
                "sso_dependents": {"type": "string", "default": ""},
                "has_financial_or_tax_data": {"type": "boolean", "default": False},
                "jdm_difficulty": {"type": "string", "enum": ["easy", "medium", "hard", "limited", "impossible", "unknown"], "default": "unknown"},
                "jdm_delete_url": {"type": "string", "default": ""},
                "jgmd_export_url": {"type": "string", "default": ""},
                "dpo_email": {"type": "string", "default": ""},
                "tosdr_grade": {"type": "string", "default": ""},
                "user_decision": {"type": "string", "enum": ACCOUNT_DECISIONS, "default": "unreviewed"},
                "deletion_status": {"type": "string", "enum": ACCOUNT_DELETION_STATUSES, "default": "not_started"},
                "grace_period_end": {"type": "string", "default": ""},
                "deadline_45d": {"type": "string", "default": ""},
                "alias_to_burn": {"type": "string", "default": ""},
                "thread_id": {"type": "string", "default": ""},
                "notes": {"type": "string", "default": ""},
                "in_1password": {"type": "boolean"},
                "has_password": {"type": "boolean"},
                "auth_method": {"type": "string", "enum": AUTH_METHODS},
                "has_passkey": {"type": "boolean"},
                "passkey_supported": {"type": "string", "enum": PASSKEY_SUPPORT_STATUSES},
                "rotation_status": {"type": "string", "enum": ROTATION_STATUSES},
                "rotation_reason": {"type": "string"},
                "hibp_breached": {"type": "boolean"},
            },
            "required": ["service_name"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "account_list",
        "description": "List discovered accounts filtered by user_decision, deletion_status, jdm_difficulty, 1Password presence, password presence, auth_method, rotation_status ('needs_rotation' for all P0/P1/weak/breached), passkey status, or substring query.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_decision": {"type": "string"},
                "deletion_status": {"type": "string"},
                "jdm_difficulty": {"type": "string"},
                "in_1password": {"type": "boolean"},
                "has_password": {"type": "boolean"},
                "auth_method": {"type": "string"},
                "rotation_status": {"type": "string", "description": "One of rotate_p0, rotate_p1, weak, breached, rotated, ok, none, or 'needs_rotation'."},
                "passkey_supported": {"type": "string"},
                "has_passkey": {"type": "boolean"},
                "exclude_deleted": {"type": "boolean", "default": False},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 200},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "account_select_for_deletion",
        "description": "Batch-apply explicit human selection ('delete_selected', 'keep', 'export_first', 'deferred') to named services with blast-radius warnings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "services": {"type": "array", "items": {"type": "string"}},
                "decision": {"type": "string", "enum": ACCOUNT_DECISIONS},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["services", "decision"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "account_update_security",
        "description": "Update password rotation status (flag rotate_p0/rotate_p1/weak, mark rotated or ok), rotation reason, passkey enrollment, or password presence for one or more accounts (ZERO secrets stored).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "service_name": {"type": "string", "description": "Single service_name to update (alternative to services list)."},
                "services": {"type": "array", "items": {"type": "string"}, "description": "One or more service_name values to update."},
                "rotation_status": {"type": "string", "enum": ROTATION_STATUSES},
                "rotation_reason": {"type": "string"},
                "has_passkey": {"type": "boolean"},
                "passkey_supported": {"type": "string", "enum": PASSKEY_SUPPORT_STATUSES},
                "has_password": {"type": "boolean"},
                "auth_method": {"type": "string", "enum": AUTH_METHODS},
                "notes": {"type": "string", "description": "Optional note to append."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "sync_1password_audit",
        "description": "Run a live metadata-only 1Password audit sync into account_inventory (tracks every 1P login, accounts without passwords, reused/weak/P0/P1 rotation flags, TOTP, SSO, and Passkey readiness — ZERO plaintext secrets stored). Defaults to quota-safe 'incremental' mode (1 op item list call + deep-inspect only new/modified items); supports auth_mode='desktop' to use 1Password Desktop App Integration (Windows Hello / Touch ID) and bypass Service Account daily limits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vault": {"type": "string", "default": "Bot"},
                "mode": {
                    "type": "string",
                    "enum": ["incremental", "fast", "full"],
                    "default": "incremental",
                    "description": "incremental (default, 1 list call + deep-inspect changed/new items only), fast (1 list call only), or full (deep-inspect all items; quota-guarded on Service Account, unlimited in desktop mode).",
                },
                "auth_mode": {
                    "type": "string",
                    "enum": ["service_account", "desktop"],
                    "default": "service_account",
                    "description": "service_account (headless Bot token) or desktop (Option A: local 1Password Desktop App Integration via Windows Hello / Touch ID, zero Service Account quota used).",
                },
                "op_bin": {"type": "string", "default": ""},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "privacy_dashboard_summary",
        "description": "Executive 7-pillar telemetry across CCPA/DROP, Spam/CAN-SPAM, Accounts, 140+ Broker Umbrellas, Data-Sharing/OSINT, Debt Collectors, and 1Password / Credential Hygiene.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "broker_registry_query",
        "description": "Query the 140+ people-search, B2B, ad-tech, specialty CRA, facial-rec, telematics, and carrier CPNI broker umbrella registry.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "parent_umbrella": {"type": "string", "description": "e.g. PeopleConnect, LTVCO, InfoPay, Whitepages, Spokeo, PeopleFinders_Enformion, FastPeopleSearch_Network."},
                "category": {"type": "string", "description": "e.g. people_search, b2b_broker, adtech_broker, credit_bureau, specialty_cra, facial_rec, telecom_cpni, connected_car."},
                "priority": {"type": "string", "enum": ["crucial", "high", "medium", "low"]},
                "status": {"type": "string", "enum": BROKER_STATUSES},
                "query": {"type": "string", "description": "Substring search on name, domain, or notes."},
                "limit": {"type": "integer", "default": 100},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "broker_registry_update",
        "description": (
            "Update a broker's opt-out status in the 140+ registry. Set cascade_umbrella=true to propagate "
            "suppression across all sibling sites in the same corporate umbrella (e.g. PeopleConnect or LTVCO) in one step."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Broker name in broker_registry (or parent_umbrella name if cascade_umbrella=true)."},
                "status": {"type": "string", "enum": BROKER_STATUSES},
                "cascade_umbrella": {"type": "boolean", "default": False},
                "evidence_note": {"type": "string", "default": ""},
                "next_recheck": {"type": "string", "default": "", "description": "YYYY-MM-DD (defaults to +90d on suppressed/verified_removed)."},
            },
            "required": ["name", "status"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "data_sharing_upsert",
        "description": "Record or update a data-sharing exposure edge (WHOIS leak, OAuth grant, Plaid bank link, ToS;DR grade, handle reuse, connected-car telematics, carrier CPNI, public record).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_service": {"type": "string"},
                "target_entity": {"type": "string"},
                "edge_type": {"type": "string", "enum": SHARING_EDGE_TYPES},
                "risk_level": {"type": "string", "enum": ["critical", "high", "medium", "low", "info"], "default": "medium"},
                "tosdr_grade": {"type": "string", "default": ""},
                "status": {"type": "string", "enum": ["active", "mitigated", "revoked", "accepted", "monitoring"], "default": "active"},
                "remediation_url": {"type": "string", "default": ""},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["source_service", "target_entity", "edge_type"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "data_sharing_audit",
        "description": "List mapped data-sharing risks and public-record exposures filtered by edge_type, risk_level, or status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_type": {"type": "string"},
                "risk_level": {"type": "string"},
                "status": {"type": "string"},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "osint_record_finding",
        "description": "Record or update a finding from weekly OSINT sweeps (maigret, user_scanner, whois_rdap, serper_dork, hibp, leakcheck, profile_liveness). Automatically flags 'reappeared' if a previously removed finding returns.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_tool": {"type": "string"},
                "query_target": {"type": "string"},
                "finding_key": {"type": "string"},
                "finding_url": {"type": "string", "default": ""},
                "status": {"type": "string", "enum": OSINT_STATUSES, "default": "active"},
                "severity": {"type": "string", "enum": ["critical", "high", "medium", "low", "info"], "default": "medium"},
                "details": {"type": "object", "default": {}},
            },
            "required": ["source_tool", "query_target", "finding_key"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "osint_weekly_diff",
        "description": "Summarize weekly OSINT changes: newly discovered exposures, reappeared listings, verified removals, and active critical/high findings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "default": 7},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "debt_case_upsert",
        "description": (
            "Create or update a credit debt collector evidence & statutory enforcement case (FDCPA 15 U.S.C. § 1692, "
            "Reg F 12 CFR Part 1006, FCRA § 1681s-2(b)/§ 1681n, NM UPA NMSA 57-12, CA Rosenthal/CCRAA). "
            "Auto-computes the 30-day FCRA CRA dispute deadline, the earliest 1-year FDCPA SOL cutoff still ahead, and the "
            "30-day window to dispute the debt in writing (15 U.S.C. § 1692g(b), counted from first_contact_date)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "collector_name": {"type": "string"},
                "original_creditor": {"type": "string", "default": ""},
                "account_last4": {"type": "string", "default": ""},
                "claimed_balance": {"type": "string", "default": ""},
                "file_reference": {"type": "string", "default": ""},
                "first_contact_date": {"type": "string", "default": ""},
                "latest_contact_date": {"type": "string", "default": ""},
                "contact_count": {"type": "integer", "default": 1},
                "is_time_barred": {"type": "boolean", "default": False},
                "validation_notice_sent": {"type": "boolean", "default": False},
                "cra_dispute_sent_date": {"type": "string", "default": ""},
                "suspected_violations": {"type": "string", "default": ""},
                "applicable_statutes": {"type": "string", "default": ""},
                "evidence_refs": {"type": "string", "default": ""},
                "status": {"type": "string", "enum": DEBT_STATUSES, "default": "evidence_gathering"},
                "next_action": {"type": "string", "default": ""},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["collector_name"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "debt_case_list",
        "description": "List tracked debt collector enforcement cases with time-barred alerts, suspected violations, and FDCPA/FCRA statutory deadlines.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "time_barred_only": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "open_privacy_hub",
        "description": "Alias for open_life_hub(tab='privacy'): opens the Life OS Privacy Command Center tab showing live CCPA cases, 155+ broker umbrellas, account inventory, 1Password login/rotation/passkey hygiene, data-sharing risks, spam senders, OSINT diffs, and debt-collector cases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subtab": {
                    "type": "string",
                    "description": "Optional Privacy sub-view: overview, passwords, accounts, brokers, sharing, osint, debt.",
                },
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
        },
    },
]

PRIVACY_TOOL_NAMES = {t["name"] for t in TOOLS if t["name"] != "open_privacy_hub"}


def _text_result(payload: Any) -> Dict[str, Any]:
    res: Dict[str, Any] = {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}
    if isinstance(payload, dict):
        res["structuredContent"] = payload
    elif isinstance(payload, list):
        res["structuredContent"] = {"items": payload}
    return res


def build_privacy_snapshot(conn: sqlite3.Connection, today: Optional[str] = None) -> Dict[str, Any]:
    today_iso = today or local_today().strftime("%Y-%m-%d")
    summary = build_summary(conn, today_iso)

    def _compact(row: sqlite3.Row, keep_keys: tuple = ()) -> Dict[str, Any]:
        d = dict(row)
        return {
            k: v
            for k, v in d.items()
            if k in keep_keys or (v is not None and v != "" and v != 0 and v != "none" and v != "unknown")
        }

    raw_accounts = [
        _compact(r, ("id", "service_name", "user_decision", "deletion_status", "auth_method", "rotation_status"))
        for r in conn.execute(
            """
            SELECT
                id, service_name, domain, account_email, username, discovery_sources,
                oauth_provider, sso_dependents, has_financial_or_tax_data,
                jdm_difficulty, jdm_delete_url, jgmd_export_url, dpo_email,
                user_decision, deletion_status, grace_period_end, deadline_45d,
                alias_to_burn, tosdr_grade,
                in_1password, op_item_id, op_vault, op_title, op_url,
                has_password, auth_method, password_strength, is_reused_password,
                has_totp, has_passkey, passkey_supported, passkey_setup_url,
                rotation_status, rotation_reason, rotated_at, hibp_breached,
                op_tags,
                CASE WHEN length(notes) > 220 THEN substr(notes, 1, 217) || '...' ELSE notes END AS notes
            FROM account_inventory
            ORDER BY
                CASE rotation_status WHEN 'rotate_p0' THEN 1 WHEN 'breached' THEN 2 WHEN 'rotate_p1' THEN 3 WHEN 'weak' THEN 4 ELSE 5 END,
                CASE user_decision WHEN 'delete_selected' THEN 1 WHEN 'export_first' THEN 2 WHEN 'unreviewed' THEN 3 ELSE 4 END,
                service_name ASC
            LIMIT 1500
            """
        ).fetchall()
    ]
    return {
        "summary": summary,
        "unified_cascade_umbrellas": sorted(UNIFIED_CASCADE_UMBRELLAS),
        "urgent_cases": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM ccpa_cases WHERE status NOT IN ('completed','verified_removed') ORDER BY deadline_45d ASC LIMIT 60"
            ).fetchall()
        ],
        "brokers": [
            _compact(r, ("id", "name", "status", "priority", "parent_umbrella"))
            for r in conn.execute(
                "SELECT * FROM broker_registry ORDER BY CASE priority WHEN 'crucial' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, parent_umbrella ASC, name ASC"
            ).fetchall()
        ],
        "accounts": raw_accounts,
        "sharing": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM data_sharing_edges ORDER BY CASE risk_level WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, updated_at DESC LIMIT 150"
            ).fetchall()
        ],
        "spam_senders": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM spam_senders ORDER BY post_unsub_violations DESC, message_count DESC, sender_domain ASC LIMIT 150"
            ).fetchall()
        ],
        "osint": [
            dict(r)
            for r in conn.execute("SELECT * FROM osint_snapshots ORDER BY last_seen DESC LIMIT 150").fetchall()
        ],
        "debt_cases": [
            debt_clocks(dict(r), today_iso)
            for r in conn.execute(
                "SELECT * FROM debt_collector_cases ORDER BY is_time_barred DESC, latest_contact_date DESC"
            ).fetchall()
        ],
    }


def search_privacy(conn: sqlite3.Connection, query: str, limit: int = 25) -> Dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return {"accounts": [], "brokers": [], "ccpa_cases": [], "debt_cases": [], "osint": []}
    like = f"%{q}%"
    lim = max(1, min(int(limit or 25), 50))
    accounts = [
        dict(r)
        for r in conn.execute(
            """
            SELECT service_name, domain, account_email, username, user_decision, deletion_status,
                   in_1password, auth_method, rotation_status, rotation_reason, has_passkey, tosdr_grade, jdm_delete_url
            FROM account_inventory
            WHERE service_name LIKE ? OR domain LIKE ? OR op_title LIKE ? OR account_email LIKE ? OR notes LIKE ?
            ORDER BY in_1password DESC, service_name ASC LIMIT ?
            """,
            (like, like, like, like, like, lim),
        ).fetchall()
    ]
    brokers = [
        dict(r)
        for r in conn.execute(
            """
            SELECT name, domain, parent_umbrella, category, priority, status, optout_url, dpo_email
            FROM broker_registry
            WHERE name LIKE ? OR domain LIKE ? OR parent_umbrella LIKE ? OR notes LIKE ?
            ORDER BY CASE priority WHEN 'crucial' THEN 1 WHEN 'high' THEN 2 ELSE 3 END, name ASC LIMIT ?
            """,
            (like, like, like, like, lim),
        ).fetchall()
    ]
    ccpa = [
        dict(r)
        for r in conn.execute(
            """
            SELECT broker, status, sent_date, deadline_45d, ticket_ref, next_action, optout_url
            FROM ccpa_cases
            WHERE broker LIKE ? OR ticket_ref LIKE ? OR next_action LIKE ? OR notes LIKE ?
            ORDER BY deadline_45d ASC LIMIT ?
            """,
            (like, like, like, like, lim),
        ).fetchall()
    ]
    debts = [
        dict(r)
        for r in conn.execute(
            """
            SELECT collector_name, original_creditor, claimed_balance, status, is_time_barred, next_action, suspected_violations
            FROM debt_collector_cases
            WHERE collector_name LIKE ? OR original_creditor LIKE ? OR suspected_violations LIKE ? OR notes LIKE ?
            LIMIT ?
            """,
            (like, like, like, like, lim),
        ).fetchall()
    ]
    osint = [
        dict(r)
        for r in conn.execute(
            """
            SELECT source_tool, query_target, finding_key, finding_url, status, severity, last_seen
            FROM osint_snapshots
            WHERE finding_key LIKE ? OR query_target LIKE ? OR source_tool LIKE ?
            ORDER BY last_seen DESC LIMIT ?
            """,
            (like, like, like, lim),
        ).fetchall()
    ]
    return {
        "accounts": accounts,
        "brokers": brokers,
        "ccpa_cases": ccpa,
        "debt_cases": debts,
        "osint": osint,
    }


def handle_tool(name: str, args: Dict[str, Any], conn: sqlite3.Connection) -> Dict[str, Any]:
    today = local_today().strftime("%Y-%m-%d")
    now_ts = utc_stamp()

    if name == "ccpa_upsert_case":
        broker = args["broker"].strip()
        status = args["status"]
        existing = conn.execute("SELECT * FROM ccpa_cases WHERE broker = ?", (broker,)).fetchone()
        explicit_sent = date_arg(args, "sent_date")
        # A new request after a bounce, a blocked portal or a re-listing starts a new statutory clock today
        resent = bool(existing) and status in ("sent", "drop_submitted") and existing["status"] in (
            "bounced", "portal_required", "blocked_captcha", "relisted", "completed", "verified_removed"
        )
        sent = explicit_sent or (existing["sent_date"] if existing and not resent else today)
        recheck = date_arg(args, "recheck_date")
        if not recheck and status in ("completed", "verified_removed"):
            recheck = add_calendar_days(today, 90)
        elif not recheck and existing:
            recheck = existing["recheck_date"]
        category = args.get("category") or (existing["category"] if existing else "people_search")
        jurisdiction = args.get("jurisdiction") or (existing["jurisdiction"] if existing else "CCPA_CPRA")
        dl = request_deadlines(sent, jurisdiction)
        ack_dl, dl_45 = dl["ack"], dl["respond"]
        if status in ("extended_90d", "drop_submitted"):
            dl_90 = dl["extended"]
        else:
            dl_90 = existing["deadline_90d"] if existing and not resent else ""

        def pick(field: str) -> str:
            val = (args.get(field) or "").strip()
            return val if val else (existing[field] if existing else "")

        conn.execute(
            """
            INSERT INTO ccpa_cases(
                broker, target_email, optout_url, status, ticket_ref,
                sent_date, deadline_45d, gmail_thread_id, next_action, notes,
                updated_at, category, jurisdiction, ack_deadline_10bd, deadline_90d,
                recheck_date, affiliate_network, fastmail_thread_id, evidence_path, masked_email_used
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(broker) DO UPDATE SET
                target_email=excluded.target_email, optout_url=excluded.optout_url,
                status=excluded.status, ticket_ref=excluded.ticket_ref,
                sent_date=excluded.sent_date, deadline_45d=excluded.deadline_45d,
                gmail_thread_id=excluded.gmail_thread_id, next_action=excluded.next_action,
                notes=excluded.notes, updated_at=excluded.updated_at,
                category=excluded.category, jurisdiction=excluded.jurisdiction,
                ack_deadline_10bd=excluded.ack_deadline_10bd, deadline_90d=excluded.deadline_90d,
                recheck_date=excluded.recheck_date, affiliate_network=excluded.affiliate_network,
                fastmail_thread_id=excluded.fastmail_thread_id, evidence_path=excluded.evidence_path,
                masked_email_used=excluded.masked_email_used
            """,
            (
                broker, pick("target_email"), pick("optout_url"), status, pick("ticket_ref"),
                sent, dl_45, pick("gmail_thread_id"), pick("next_action"), pick("notes"),
                now_ts, category, jurisdiction, ack_dl, dl_90, recheck,
                pick("affiliate_network"), pick("fastmail_thread_id"), pick("evidence_path"), pick("masked_email_used"),
            ),
        )
        event_type = "updated" if existing else "created"
        if existing and existing["status"] != status:
            event_type = f"status:{existing['status']}->{status}"
        detail = "; ".join(
            p for p in [
                f"ticket={args.get('ticket_ref')}" if args.get("ticket_ref") else "",
                f"sent={sent}" if explicit_sent or resent else "",
                (args.get("notes") or "").strip(),
            ] if p
        )
        conn.execute(
            "INSERT INTO case_events(case_broker, event_type, status, detail, created_at) VALUES(?, ?, ?, ?, ?)",
            (broker, event_type, status, detail, now_ts),
        )
        conn.commit()
        return _text_result(dict(conn.execute("SELECT * FROM ccpa_cases WHERE broker = ?", (broker,)).fetchone()))

    if name == "ccpa_list_cases":
        clauses: List[str] = []
        params: List[Any] = []
        for col in ("status", "category", "jurisdiction"):
            val = (args.get(col) or "").strip()
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM ccpa_cases {where} ORDER BY status ASC, deadline_45d ASC", params).fetchall()]
        return _text_result(rows)

    if name == "ccpa_action_queue":
        bounced = [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases WHERE status IN ('bounced','portal_required','blocked_captcha','relisted','action_required') ORDER BY broker").fetchall()]
        needs_reply = [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases WHERE status = 'needs_reply' ORDER BY broker").fetchall()]
        missed_ack_10bd = [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases WHERE status = 'sent' AND ack_deadline_10bd != '' AND ack_deadline_10bd < ? ORDER BY ack_deadline_10bd ASC", (today,)).fetchall()]
        overdue = [dict(r) for r in conn.execute(f"SELECT * FROM ccpa_cases WHERE {_OVERDUE_SQL} ORDER BY deadline_45d ASC", (today,)).fetchall()]
        overdue_90d = [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases WHERE status IN ('extended_90d','drop_submitted') AND deadline_90d != '' AND deadline_90d < ? ORDER BY deadline_90d ASC", (today,)).fetchall()]
        rechecks_due = [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases WHERE status IN ('completed','verified_removed') AND recheck_date != '' AND recheck_date <= ? ORDER BY recheck_date ASC", (today,)).fetchall()]
        pending = [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases WHERE status IN ('sent','acknowledged','drop_submitted','extended_90d') ORDER BY deadline_45d ASC").fetchall()]
        return _text_result(
            {
                "as_of_local": today,
                "immediate_bounces_portals_or_relisted": bounced,
                "broker_replies_needing_response": needs_reply,
                "missed_10_business_day_ack_11_ccr_7021a": missed_ack_10bd,
                "past_45_day_statutory_window": overdue,
                "past_90_day_extended_window": overdue_90d,
                "relisting_rechecks_due_90d": rechecks_due,
                "awaiting_statutory_clock": pending,
                "cross_pillar_alerts": {
                    "spam_pending_triage": conn.execute("SELECT COUNT(*) FROM spam_senders WHERE action_taken = 'pending'").fetchone()[0],
                    "can_spam_post_unsub_violations": conn.execute("SELECT COUNT(*) FROM spam_senders WHERE post_unsub_violations > 0").fetchone()[0],
                    "accounts_unreviewed": conn.execute("SELECT COUNT(*) FROM account_inventory WHERE user_decision = 'unreviewed'").fetchone()[0],
                    "accounts_selected_for_deletion_open": conn.execute("SELECT COUNT(*) FROM account_inventory WHERE user_decision IN ('delete_selected','export_first') AND deletion_status NOT IN ('deleted','archived_in_1p')").fetchone()[0],
                    "brokers_not_checked_crucial": conn.execute("SELECT COUNT(*) FROM broker_registry WHERE priority = 'crucial' AND status = 'not_checked'").fetchone()[0],
                    "critical_sharing_leaks": conn.execute("SELECT COUNT(*) FROM data_sharing_edges WHERE status = 'active' AND risk_level = 'critical'").fetchone()[0],
                    "osint_reappeared_alerts": conn.execute("SELECT COUNT(*) FROM osint_snapshots WHERE status = 'reappeared'").fetchone()[0],
                    "debt_cases_open": conn.execute("SELECT COUNT(*) FROM debt_collector_cases WHERE status != 'resolved'").fetchone()[0],
                    "passwords_rotate_p0": conn.execute("SELECT COUNT(*) FROM account_inventory WHERE rotation_status = 'rotate_p0' AND deletion_status NOT IN ('deleted','archived_in_1p')").fetchone()[0],
                    "passwords_rotate_p1": conn.execute("SELECT COUNT(*) FROM account_inventory WHERE rotation_status = 'rotate_p1' AND deletion_status NOT IN ('deleted','archived_in_1p')").fetchone()[0],
                    "in_1p_missing_password": conn.execute("SELECT COUNT(*) FROM account_inventory WHERE in_1password = 1 AND auth_method = 'missing_password'").fetchone()[0],
                    "accounts_not_in_1password_active": conn.execute("SELECT COUNT(*) FROM account_inventory WHERE in_1password = 0 AND auth_method = 'not_in_1p' AND deletion_status NOT IN ('deleted','archived_in_1p') AND domain != '' AND domain != '.' AND instr(domain, '.') > 0").fetchone()[0],
                },
            }
        )

    if name == "privacy_case_history":
        broker = (args.get("broker") or "").strip()
        limit = max(1, min(int(args.get("limit") or 50), 200))
        if broker:
            rows = [dict(r) for r in conn.execute("SELECT * FROM case_events WHERE case_broker = ? ORDER BY id DESC LIMIT ?", (broker, limit)).fetchall()]
        else:
            rows = [dict(r) for r in conn.execute("SELECT * FROM case_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
        return _text_result(rows)

    if name == "spam_upsert_sender":
        domain = args["sender_domain"].strip().lower()
        existing = conn.execute("SELECT * FROM spam_senders WHERE sender_domain = ?", (domain,)).fetchone()
        action = args.get("action_taken") or (existing["action_taken"] if existing else "pending")
        explicit_ad = date_arg(args, "action_date")
        if explicit_ad:
            action_date = explicit_ad
        elif action != "pending":
            action_date = existing["action_date"] if (existing and existing["action_date"]) else today
        else:
            action_date = ""
        can_spam_dl = add_business_days(action_date, 10) if (action == "rfc8058_unsubscribed" and action_date) else (existing["can_spam_deadline_10bd"] if existing else "")

        def pick_s(field: str, default: str = "") -> str:
            val = (args.get(field) or "").strip()
            return val if val else (existing[field] if existing else default)

        conn.execute(
            """
            INSERT INTO spam_senders(
                sender_domain, sender_address, inbox, classification, message_count,
                dkim_aligned, has_rfc8058, list_unsubscribe_url, masked_email_alias,
                action_taken, action_date, can_spam_deadline_10bd, post_unsub_violations,
                notes, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sender_domain) DO UPDATE SET
                sender_address=excluded.sender_address, inbox=excluded.inbox,
                classification=excluded.classification, message_count=excluded.message_count,
                dkim_aligned=excluded.dkim_aligned, has_rfc8058=excluded.has_rfc8058,
                list_unsubscribe_url=excluded.list_unsubscribe_url, masked_email_alias=excluded.masked_email_alias,
                action_taken=excluded.action_taken, action_date=excluded.action_date,
                can_spam_deadline_10bd=excluded.can_spam_deadline_10bd, post_unsub_violations=excluded.post_unsub_violations,
                notes=excluded.notes, updated_at=excluded.updated_at
            """,
            (
                domain, pick_s("sender_address"), pick_s("inbox", "gmail"), pick_s("classification", "marketing_bulk"),
                int(args["message_count"]) if "message_count" in args else (existing["message_count"] if existing else 1),
                int(bool(args["dkim_aligned"])) if "dkim_aligned" in args else (existing["dkim_aligned"] if existing else 0),
                int(bool(args["has_rfc8058"])) if "has_rfc8058" in args else (existing["has_rfc8058"] if existing else 0),
                pick_s("list_unsubscribe_url"), pick_s("masked_email_alias"), action, action_date, can_spam_dl,
                int(args["post_unsub_violations"]) if "post_unsub_violations" in args else (existing["post_unsub_violations"] if existing else 0),
                pick_s("notes"), now_ts,
            ),
        )
        conn.commit()
        return _text_result(dict(conn.execute("SELECT * FROM spam_senders WHERE sender_domain = ?", (domain,)).fetchone()))

    if name == "spam_list_senders":
        clauses, params = [], []
        for col in ("classification", "action_taken", "inbox"):
            val = (args.get(col) or "").strip()
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        if args.get("violations_only"):
            clauses.append("post_unsub_violations > 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM spam_senders {where} ORDER BY post_unsub_violations DESC, message_count DESC, sender_domain ASC", params).fetchall()]
        return _text_result(rows)

    if name == "account_upsert":
        service = args["service_name"].strip()
        existing = conn.execute("SELECT * FROM account_inventory WHERE service_name = ?", (service,)).fetchone()

        def pick_a(field: str, default: str = "") -> str:
            val = (args.get(field) or "").strip()
            return val if val else (existing[field] if existing else default)

        old_src = [s.strip() for s in (existing["discovery_sources"] if existing else "").split(",") if s.strip()]
        new_src = [s.strip() for s in (args.get("discovery_sources") or "").split(",") if s.strip()]
        merged_sources = ",".join(sorted(set(old_src + new_src)))
        fin_flag = int(bool(args["has_financial_or_tax_data"])) if "has_financial_or_tax_data" in args else (existing["has_financial_or_tax_data"] if existing else 0)
        del_status = args.get("deletion_status") or (existing["deletion_status"] if existing else "not_started")
        dl_45 = date_arg(args, "deadline_45d")
        date_arg(args, "grace_period_end")
        if not dl_45 and del_status == "requested_email":
            dl_45 = existing["deadline_45d"] if (existing and existing["deadline_45d"]) else add_calendar_days(today, 45)
        elif not dl_45 and existing:
            dl_45 = existing["deadline_45d"]

        in_1p = int(bool(args["in_1password"])) if "in_1password" in args else (existing["in_1password"] if existing else 0)
        has_pw = int(bool(args["has_password"])) if "has_password" in args else (existing["has_password"] if existing else 0)
        has_pk = int(bool(args["has_passkey"])) if "has_passkey" in args else (existing["has_passkey"] if existing else 0)
        hibp_b = int(bool(args["hibp_breached"])) if "hibp_breached" in args else (existing["hibp_breached"] if existing else 0)
        auth_m = pick_a("auth_method", "not_in_1p" if not in_1p else ("password" if has_pw else "unknown"))
        pk_sup = pick_a("passkey_supported", "saved" if has_pk else "unknown")
        rot_st = pick_a("rotation_status", "none")
        rot_rs = pick_a("rotation_reason")
        rot_at = (today if rot_st == "rotated" and (not existing or existing["rotation_status"] != "rotated") else (existing["rotated_at"] if existing else ""))

        conn.execute(
            """
            INSERT INTO account_inventory(
                service_name, domain, account_email, username, discovery_sources,
                oauth_provider, sso_dependents, has_financial_or_tax_data,
                jdm_difficulty, jdm_delete_url, jgmd_export_url, dpo_email,
                user_decision, deletion_status, grace_period_end, deadline_45d,
                alias_to_burn, thread_id, notes, updated_at, tosdr_grade,
                in_1password, has_password, auth_method, has_passkey, passkey_supported,
                rotation_status, rotation_reason, rotated_at, hibp_breached
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(service_name) DO UPDATE SET
                domain=excluded.domain, account_email=excluded.account_email,
                username=excluded.username, discovery_sources=excluded.discovery_sources,
                oauth_provider=excluded.oauth_provider, sso_dependents=excluded.sso_dependents,
                has_financial_or_tax_data=excluded.has_financial_or_tax_data,
                jdm_difficulty=excluded.jdm_difficulty, jdm_delete_url=excluded.jdm_delete_url,
                jgmd_export_url=excluded.jgmd_export_url, dpo_email=excluded.dpo_email,
                user_decision=excluded.user_decision, deletion_status=excluded.deletion_status,
                grace_period_end=excluded.grace_period_end, deadline_45d=excluded.deadline_45d,
                alias_to_burn=excluded.alias_to_burn, thread_id=excluded.thread_id,
                notes=excluded.notes, updated_at=excluded.updated_at, tosdr_grade=excluded.tosdr_grade,
                in_1password=excluded.in_1password, has_password=excluded.has_password,
                auth_method=excluded.auth_method, has_passkey=excluded.has_passkey,
                passkey_supported=excluded.passkey_supported, rotation_status=excluded.rotation_status,
                rotation_reason=excluded.rotation_reason, rotated_at=excluded.rotated_at,
                hibp_breached=excluded.hibp_breached
            """,
            (
                service, pick_a("domain").lower(), pick_a("account_email"), pick_a("username"),
                merged_sources, pick_a("oauth_provider", "none"), pick_a("sso_dependents"), fin_flag,
                pick_a("jdm_difficulty", "unknown"), pick_a("jdm_delete_url"), pick_a("jgmd_export_url"),
                pick_a("dpo_email"), pick_a("user_decision", "unreviewed"), del_status,
                pick_a("grace_period_end"), dl_45, pick_a("alias_to_burn"), pick_a("thread_id"),
                pick_a("notes"), now_ts, pick_a("tosdr_grade"),
                in_1p, has_pw, auth_m, has_pk, pk_sup, rot_st, rot_rs, rot_at, hibp_b,
            ),
        )
        conn.commit()
        return _text_result(dict(conn.execute("SELECT * FROM account_inventory WHERE service_name = ?", (service,)).fetchone()))

    if name == "account_list":
        clauses, params = [], []
        for col in ("user_decision", "deletion_status", "jdm_difficulty", "auth_method", "passkey_supported"):
            val = (args.get(col) or "").strip()
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        rot = (args.get("rotation_status") or "").strip()
        if rot == "needs_rotation":
            clauses.append("rotation_status IN ('rotate_p0','rotate_p1','weak','breached')")
        elif rot:
            clauses.append("rotation_status = ?")
            params.append(rot)
        for bcol in ("in_1password", "has_password", "has_passkey"):
            if bcol in args and args[bcol] is not None:
                clauses.append(f"{bcol} = ?")
                params.append(1 if args[bcol] else 0)
        if args.get("exclude_deleted"):
            clauses.append("deletion_status NOT IN ('deleted','archived_in_1p')")
        q = (args.get("query") or "").strip()
        if q:
            like = f"%{q}%"
            clauses.append("(service_name LIKE ? OR domain LIKE ? OR op_title LIKE ? OR account_email LIKE ? OR rotation_reason LIKE ? OR notes LIKE ?)")
            params.extend([like, like, like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(args.get("limit") or 200), 1000))
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT * FROM account_inventory {where}
                ORDER BY
                    CASE rotation_status WHEN 'rotate_p0' THEN 1 WHEN 'breached' THEN 2 WHEN 'rotate_p1' THEN 3 WHEN 'weak' THEN 4 ELSE 5 END,
                    in_1password DESC,
                    service_name ASC
                LIMIT ?
                """,
                params + [limit],
            ).fetchall()
        ]
        return _text_result({"count": len(rows), "accounts": rows})

    if name == "account_select_for_deletion":
        services = [str(s).strip() for s in (args.get("services") or []) if str(s).strip()]
        decision = args["decision"]
        extra_notes = (args.get("notes") or "").strip()
        updated, not_found, warnings = [], [], []
        for svc in services:
            row = conn.execute("SELECT * FROM account_inventory WHERE service_name = ?", (svc,)).fetchone()
            if not row:
                not_found.append(svc)
                continue
            if decision == "delete_selected":
                if row["sso_dependents"]:
                    warnings.append({"service": svc, "warning": f"SSO dependents flagged: {row['sso_dependents']}"})
                if row["has_financial_or_tax_data"]:
                    warnings.append({"service": svc, "warning": "Has financial/tax/medical data — export before deletion!"})
            new_notes = f"{row['notes']}; {extra_notes}".strip("; ") if extra_notes else row["notes"]
            conn.execute("UPDATE account_inventory SET user_decision = ?, notes = ?, updated_at = ? WHERE service_name = ?", (decision, new_notes, now_ts, svc))
            updated.append(svc)
        conn.commit()
        return _text_result({"decision_applied": decision, "updated_services": updated, "not_found": not_found, "blast_radius_warnings": warnings})

    if name == "account_update_security":
        raw_services = list(args.get("services") or [])
        if args.get("service_name"):
            raw_services.append(args["service_name"])
        services = [str(s).strip() for s in raw_services if str(s).strip()]
        if not services:
            raise ValueError("Provide service_name or services array.")
        extra_notes = (args.get("notes") or "").strip()
        updated_rows, not_found = [], []
        for svc in services:
            row = conn.execute(
                "SELECT * FROM account_inventory WHERE service_name = ? OR op_title = ?",
                (svc, svc),
            ).fetchone()
            if not row:
                not_found.append(svc)
                continue
            rot_status = args.get("rotation_status") if args.get("rotation_status") is not None else row["rotation_status"]
            rot_reason = args.get("rotation_reason") if args.get("rotation_reason") is not None else row["rotation_reason"]
            rot_at = today if args.get("rotation_status") == "rotated" else row["rotated_at"]
            has_pk = int(bool(args["has_passkey"])) if "has_passkey" in args and args["has_passkey"] is not None else row["has_passkey"]
            has_pw = int(bool(args["has_password"])) if "has_password" in args and args["has_password"] is not None else row["has_password"]
            pk_sup = args.get("passkey_supported") if args.get("passkey_supported") is not None else ("saved" if has_pk else row["passkey_supported"])
            auth_m = args.get("auth_method") if args.get("auth_method") is not None else row["auth_method"]
            if has_pk and auth_m in ("password", "missing_password", "unknown"):
                auth_m = "passkey+password" if has_pw else "passkey"
            new_notes = f"{row['notes']} | {extra_notes}".strip(" |") if extra_notes else row["notes"]
            conn.execute(
                """
                UPDATE account_inventory
                SET rotation_status = ?, rotation_reason = ?, rotated_at = ?,
                    has_passkey = ?, passkey_supported = ?, has_password = ?,
                    auth_method = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (rot_status, rot_reason, rot_at, has_pk, pk_sup, has_pw, auth_m, new_notes, now_ts, row["id"]),
            )
            updated_rows.append(dict(conn.execute("SELECT * FROM account_inventory WHERE id = ?", (row["id"],)).fetchone()))
        conn.commit()
        return _text_result({
            "updated_count": len(updated_rows),
            "not_found": not_found,
            "updated": updated_rows,
            "hygiene_summary": build_summary(conn, today)["pillar_7_password_and_1p_hygiene"],
        })

    if name == "sync_1password_audit":
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import privacy_importer  # type: ignore

        vault = (args.get("vault") or "Bot").strip() or None
        op_bin = (args.get("op_bin") or "").strip() or None
        mode = (args.get("mode") or "incremental").strip().lower()
        if mode not in ("incremental", "fast", "full"):
            mode = "incremental"
        auth_mode = (args.get("auth_mode") or "service_account").strip().lower()
        if auth_mode not in ("service_account", "desktop"):
            auth_mode = "service_account"
        sync_res = privacy_importer.import_1password(
            conn,
            op_bin=op_bin,
            vault=vault,
            mode=mode,
            auth_mode=auth_mode,
        )
        return _text_result({
            "sync_result": sync_res,
            "hygiene_summary": build_summary(conn, today)["pillar_7_password_and_1p_hygiene"],
        })

    if name == "privacy_dashboard_summary":
        return _text_result(build_summary(conn, today))

    if name == "broker_registry_query":
        clauses, params = [], []
        for col in ("parent_umbrella", "category", "priority", "status"):
            val = (args.get(col) or "").strip()
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        q = (args.get("query") or "").strip()
        if q:
            like = f"%{q}%"
            clauses.append("(name LIKE ? OR domain LIKE ? OR parent_umbrella LIKE ? OR notes LIKE ?)")
            params.extend([like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(args.get("limit") or 100), 250))
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT * FROM broker_registry {where}
                ORDER BY CASE priority WHEN 'crucial' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END,
                         parent_umbrella ASC, name ASC
                LIMIT ?
                """,
                params + [limit],
            ).fetchall()
        ]
        by_umbrella = {r[0]: r[1] for r in conn.execute("SELECT parent_umbrella, COUNT(*) FROM broker_registry GROUP BY parent_umbrella ORDER BY COUNT(*) DESC").fetchall()}
        return _text_result({"count": len(rows), "umbrellas": by_umbrella, "brokers": rows})

    if name == "broker_registry_update":
        target = args["name"].strip()
        status = args["status"]
        cascade = bool(args.get("cascade_umbrella", False))
        ev_note = (args.get("evidence_note") or "").strip()
        recheck = (args.get("next_recheck") or "").strip()[:10]
        if not recheck and status in ("suppressed", "verified_removed"):
            recheck = add_calendar_days(today, 90)

        row = conn.execute(
            "SELECT * FROM broker_registry WHERE name = ? OR lower(domain) = lower(?)",
            (target, target),
        ).fetchone()
        if cascade:
            umbrella = None
            if target in UNIFIED_CASCADE_UMBRELLAS:
                umbrella = target
            elif row and row["parent_umbrella"] in UNIFIED_CASCADE_UMBRELLAS:
                umbrella = row["parent_umbrella"]

            if umbrella:
                cur = conn.execute(
                    """
                    UPDATE broker_registry
                    SET status = ?, last_checked = ?, next_recheck = CASE WHEN ? != '' THEN ? ELSE next_recheck END,
                        evidence_note = CASE WHEN ? != '' THEN ? ELSE evidence_note END, updated_at = ?
                    WHERE parent_umbrella = ?
                    """,
                    (status, today, recheck, recheck, ev_note, ev_note, now_ts, umbrella),
                )
                conn.commit()
                return _text_result({
                    "cascaded_umbrella": umbrella,
                    "rows_updated": cur.rowcount,
                    "status": status,
                    "next_recheck": recheck,
                })

            if not row:
                non_unified = conn.execute(
                    "SELECT COUNT(*) FROM broker_registry WHERE parent_umbrella = ?",
                    (target,),
                ).fetchone()[0]
                if non_unified > 0:
                    raise ValueError(
                        f"'{target}' is a category grouping (not a unified opt-out portal) and cannot be bulk-cascaded; update individual brokers instead."
                    )
                raise ValueError(f"Broker '{target}' not found in broker_registry")

            # Independent or category-grouped broker with cascade_umbrella=True:
            # update ONLY this individual broker instead of cascading or updating 0 rows.
            conn.execute(
                """
                UPDATE broker_registry
                SET status = ?, last_checked = ?, next_recheck = CASE WHEN ? != '' THEN ? ELSE next_recheck END,
                    evidence_note = CASE WHEN ? != '' THEN ? ELSE evidence_note END, updated_at = ?
                WHERE id = ?
                """,
                (status, today, recheck, recheck, ev_note, ev_note, now_ts, row["id"]),
            )
            conn.commit()
            updated_row = dict(conn.execute("SELECT * FROM broker_registry WHERE id = ?", (row["id"],)).fetchone())
            updated_row["cascaded_umbrella"] = None
            updated_row["rows_updated"] = 1
            updated_row["cascade_skipped_reason"] = (
                f"'{row['parent_umbrella']}' does not have a single unified opt-out portal; updated only '{row['name']}'."
            )
            return _text_result(updated_row)

        if not row:
            raise ValueError(f"Broker '{target}' not found in broker_registry")
        conn.execute(
            """
            UPDATE broker_registry
            SET status = ?, last_checked = ?, next_recheck = CASE WHEN ? != '' THEN ? ELSE next_recheck END,
                evidence_note = CASE WHEN ? != '' THEN ? ELSE evidence_note END, updated_at = ?
            WHERE id = ?
            """,
            (status, today, recheck, recheck, ev_note, ev_note, now_ts, row["id"]),
        )
        conn.commit()
        return _text_result(dict(conn.execute("SELECT * FROM broker_registry WHERE id = ?", (row["id"],)).fetchone()))

    if name == "data_sharing_upsert":
        src = args["source_service"].strip()
        tgt = args["target_entity"].strip()
        etype = args["edge_type"]
        existing = conn.execute(
            "SELECT * FROM data_sharing_edges WHERE source_service = ? AND target_entity = ? AND edge_type = ?",
            (src, tgt, etype),
        ).fetchone()

        def pick_e(field: str, default: str = "") -> str:
            val = (args.get(field) or "").strip()
            return val if val else (existing[field] if existing else default)

        conn.execute(
            """
            INSERT INTO data_sharing_edges(
                source_service, target_entity, edge_type, risk_level, tosdr_grade,
                status, remediation_url, notes, discovered_at, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_service, target_entity, edge_type) DO UPDATE SET
                risk_level=excluded.risk_level, tosdr_grade=excluded.tosdr_grade,
                status=excluded.status, remediation_url=excluded.remediation_url,
                notes=excluded.notes, updated_at=excluded.updated_at
            """,
            (
                src, tgt, etype, pick_e("risk_level", "medium"), pick_e("tosdr_grade"),
                pick_e("status", "active"), pick_e("remediation_url"), pick_e("notes"),
                existing["discovered_at"] if existing else today, now_ts,
            ),
        )
        conn.commit()
        return _text_result(
            dict(
                conn.execute(
                    "SELECT * FROM data_sharing_edges WHERE source_service = ? AND target_entity = ? AND edge_type = ?",
                    (src, tgt, etype),
                ).fetchone()
            )
        )

    if name == "data_sharing_audit":
        clauses, params = [], []
        for col in ("edge_type", "risk_level", "status"):
            val = (args.get(col) or "").strip()
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT * FROM data_sharing_edges {where}
                ORDER BY CASE risk_level WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 WHEN 'low' THEN 4 ELSE 5 END,
                         updated_at DESC
                """,
                params,
            ).fetchall()
        ]
        return _text_result(rows)

    if name == "osint_record_finding":
        tool = args["source_tool"].strip()
        q_target = args["query_target"].strip()
        fkey = args["finding_key"].strip()
        furl = (args.get("finding_url") or "").strip()
        req_status = args.get("status") or "active"
        severity = args.get("severity") or "medium"
        details_json = json.dumps(args.get("details") or {})
        existing = conn.execute(
            "SELECT * FROM osint_snapshots WHERE source_tool = ? AND finding_key = ?",
            (tool, fkey),
        ).fetchone()
        final_status = req_status
        if existing and req_status in ("active", "new") and (
            existing["status"] == "false_positive"
            or (existing["status"] == "resolved" and tool in ("xposedornot", "hibp", "leakcheck"))
        ):
            # The weekly sweep reports the same page or past breach every time; the user's verdict stands
            final_status = existing["status"]
        elif existing and existing["status"] in ("removed", "resolved") and req_status in ("active", "new"):
            final_status = "reappeared"
        elif not existing and req_status == "active":
            final_status = "new"

        conn.execute(
            """
            INSERT INTO osint_snapshots(
                run_date, source_tool, query_target, finding_key, finding_url,
                status, severity, details_json, first_seen, last_seen
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_tool, finding_key) DO UPDATE SET
                run_date=excluded.run_date, query_target=excluded.query_target,
                finding_url=CASE WHEN excluded.finding_url != '' THEN excluded.finding_url ELSE osint_snapshots.finding_url END,
                status=excluded.status, severity=excluded.severity,
                details_json=excluded.details_json, last_seen=excluded.last_seen
            """,
            (today, tool, q_target, fkey, furl, final_status, severity, details_json, existing["first_seen"] if existing else today, today),
        )
        conn.commit()
        return _text_result(dict(conn.execute("SELECT * FROM osint_snapshots WHERE source_tool = ? AND finding_key = ?", (tool, fkey)).fetchone()))

    if name == "osint_weekly_diff":
        days = max(1, min(int(args.get("days") or 7), 90))
        cutoff = add_calendar_days(today, -days)
        return _text_result(
            {
                "as_of_local": today,
                "window_since": cutoff,
                "newly_discovered": [dict(r) for r in conn.execute("SELECT * FROM osint_snapshots WHERE first_seen >= ? AND status IN ('new','active') ORDER BY first_seen DESC", (cutoff,)).fetchall()],
                "reappeared_alerts": [dict(r) for r in conn.execute("SELECT * FROM osint_snapshots WHERE status = 'reappeared' ORDER BY last_seen DESC").fetchall()],
                "verified_removals": [dict(r) for r in conn.execute("SELECT * FROM osint_snapshots WHERE status IN ('removed','resolved') AND last_seen >= ? ORDER BY last_seen DESC", (cutoff,)).fetchall()],
                "active_critical_or_high": [dict(r) for r in conn.execute("SELECT * FROM osint_snapshots WHERE status IN ('active','new','reappeared') AND severity IN ('critical','high') ORDER BY last_seen DESC").fetchall()],
            }
        )

    if name == "debt_case_upsert":
        collector = args["collector_name"].strip()
        existing = conn.execute("SELECT * FROM debt_collector_cases WHERE collector_name = ?", (collector,)).fetchone()

        def pick_d(field: str, default: str = "") -> str:
            val = (args.get(field) or "").strip()
            return val if val else (existing[field] if existing else default)

        for f in ("first_contact_date", "latest_contact_date", "cra_dispute_sent_date"):
            date_arg(args, f)
        first_contact, latest_contact = pick_d("first_contact_date"), pick_d("latest_contact_date")
        fdcpa_sol = debt_clocks({"first_contact_date": first_contact, "latest_contact_date": latest_contact}, today).get(
            "fdcpa_sol_1yr_cutoff", existing["fdcpa_sol_1yr_cutoff"] if existing else ""
        )
        cra_sent = pick_d("cra_dispute_sent_date")
        cra_dl = add_calendar_days(cra_sent, 30) if cra_sent else (existing["cra_dispute_deadline_30d"] if existing else "")

        conn.execute(
            """
            INSERT INTO debt_collector_cases(
                collector_name, original_creditor, account_last4, claimed_balance, file_reference,
                first_contact_date, latest_contact_date, contact_count, is_time_barred,
                validation_notice_sent, cra_dispute_sent_date, cra_dispute_deadline_30d,
                fdcpa_sol_1yr_cutoff, suspected_violations, applicable_statutes, evidence_refs,
                status, next_action, notes, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(collector_name) DO UPDATE SET
                original_creditor=excluded.original_creditor, account_last4=excluded.account_last4,
                claimed_balance=excluded.claimed_balance, file_reference=excluded.file_reference,
                first_contact_date=excluded.first_contact_date, latest_contact_date=excluded.latest_contact_date,
                contact_count=excluded.contact_count, is_time_barred=excluded.is_time_barred,
                validation_notice_sent=excluded.validation_notice_sent, cra_dispute_sent_date=excluded.cra_dispute_sent_date,
                cra_dispute_deadline_30d=excluded.cra_dispute_deadline_30d, fdcpa_sol_1yr_cutoff=excluded.fdcpa_sol_1yr_cutoff,
                suspected_violations=excluded.suspected_violations, applicable_statutes=excluded.applicable_statutes,
                evidence_refs=excluded.evidence_refs, status=excluded.status,
                next_action=excluded.next_action, notes=excluded.notes, updated_at=excluded.updated_at
            """,
            (
                collector, pick_d("original_creditor"), pick_d("account_last4"), pick_d("claimed_balance"),
                pick_d("file_reference"), first_contact, latest_contact,
                int(args["contact_count"]) if "contact_count" in args else (existing["contact_count"] if existing else 1),
                int(bool(args["is_time_barred"])) if "is_time_barred" in args else (existing["is_time_barred"] if existing else 0),
                int(bool(args["validation_notice_sent"])) if "validation_notice_sent" in args else (existing["validation_notice_sent"] if existing else 0),
                cra_sent, cra_dl, fdcpa_sol, pick_d("suspected_violations"), pick_d("applicable_statutes"),
                pick_d("evidence_refs"), pick_d("status", "evidence_gathering"), pick_d("next_action"),
                pick_d("notes"), now_ts,
            ),
        )
        conn.commit()
        saved = conn.execute("SELECT * FROM debt_collector_cases WHERE collector_name = ?", (collector,)).fetchone()
        return _text_result(debt_clocks(dict(saved), today))

    if name == "debt_case_list":
        clauses, params = [], []
        st = (args.get("status") or "").strip()
        if st:
            clauses.append("status = ?")
            params.append(st)
        if args.get("time_barred_only"):
            clauses.append("is_time_barred = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = [debt_clocks(dict(r), today) for r in conn.execute(f"SELECT * FROM debt_collector_cases {where} ORDER BY is_time_barred DESC, latest_contact_date DESC", params).fetchall()]
        return _text_result(rows)

    if name == "open_privacy_hub":
        snap = build_privacy_snapshot(conn, today)
        summary = snap["summary"]
        p4 = summary["pillar_4_broker_umbrella_coverage"]
        p3 = summary["pillar_3_selective_account_removal"]
        p6 = summary["pillar_6_debt_collector_enforcement"]
        p7 = summary["pillar_7_password_and_1p_hygiene"]
        text = (
            f"Life OS Privacy Command Center v{SERVER_VERSION} opened: {summary['pillar_1_internet_erasure']['total_cases']} CCPA cases, "
            f"{p4['total_brokers']} brokers ({p4['suppressed_or_removed']} cleared), "
            f"{p3['total_discovered']} accounts ({p7['total_in_1password']} in 1Password, "
            f"{p7['not_in_1password_active'] + p7['in_1p_missing_password']} without saved password, "
            f"{p7['needs_rotation_total']} needing rotation [{p7['rotate_p0']} P0 / {p7['rotate_p1']} P1], "
            f"{p7['has_passkey']} passkeys saved / {p7['passkey_available']} ready), "
            f"{len(snap['sharing'])} data-sharing edges, {len(snap['osint'])} OSINT findings, "
            f"and {p6['total_cases']} debt-collector cases."
        )
        return {"content": [{"type": "text", "text": text}], "structuredContent": snap}

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream: Any, length: int) -> bytes:
    """Read exactly `length` bytes from a binary stream, looping over short pipe reads."""
    buf = bytearray()
    while len(buf) < length:
        chunk = stream.read(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def serve_stdio(data_dir: Path) -> None:
    conn = init_db(data_dir)
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if raw.lower().startswith(b"content-length:") or (
                not raw.startswith(b"{") and not raw.startswith(b"[") and b":" in raw
            ):
                use_cl = True
                headers: Dict[str, str] = {}
                cur = raw
                while cur:
                    if b":" in cur:
                        k, v = cur.split(b":", 1)
                        headers[k.decode("ascii", errors="replace").strip().lower()] = (
                            v.decode("ascii", errors="replace").strip()
                        )
                    sep = sys.stdin.buffer.readline()
                    if not sep or sep in (b"\r\n", b"\n"):
                        break
                    cur = sep.strip()
                if "content-length" not in headers:
                    _write_msg(
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Missing Content-Length header"}},
                        use_cl,
                    )
                    continue
                length = int(headers["content-length"])
                if length < 0:
                    raise ValueError("Negative Content-Length")
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                use_cl,
            )
            continue

        if not isinstance(msg, dict):
            _write_msg(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}},
                use_cl,
            )
            continue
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
                    "serverInfo": {"name": "life-os-privacy-engine", "version": SERVER_VERSION},
                    "instructions": (
                        "Sovereign Privacy Suite v3.1 SQLite ledger & Interactive Command Center covering "
                        "(1) CCPA/CPRA/DROP/GDPR cases, (2) Spam/CAN-SPAM hygiene, (3) Account inventory, "
                        "(4) 140+ Broker Umbrella Registry, (5) Data-Sharing & Weekly OSINT diffs, "
                        "(6) FDCPA/FCRA/NM-UPA/CA-Rosenthal Debt Collector evidence & deadlines, and "
                        "(7) 1Password Login Audit, Missing-Password Tracking, Rotation Queue & Passkey Readiness (ZERO secrets stored)."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    result = handle_tool(params.get("name", ""), params.get("arguments") or {}, conn)
                except Exception as exc:
                    result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Sovereign Privacy Command Center",
                            "description": "Interactive 6-pillar Privacy Sweep, 140+ Broker Umbrella, Account Inventory, OSINT Diff & Debt Collector Hub",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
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
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    ns = parser.parse_args()
    serve_stdio(Path(ns.data_dir))
