#!/usr/bin/env python3
"""
Bidirectional, lossless CRDT-style Life OS Sync (mac-host <-> win-host).
Merges action_items, obligations_and_accounts, correspondence_index (recent/high-signal +
manual triage states), action_events, and briefing_snapshots over authenticated Tailscale
Peer Mesh HTTPS (:8443). 100% Python 3 stdlib; idempotent & timestamp-winner safe.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sqlite3
import ssl
import sys
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_mcp as lm
import privacy_mcp as pm

MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"


def _resolve_data_dir(conn: sqlite3.Connection, data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return data_dir
    try:
        db_list = conn.execute("PRAGMA database_list").fetchall()
        for row in db_list:
            if row[1] == "main" and row[2]:
                return Path(row[2]).resolve().parent
    except Exception:
        pass
    return lm.DEFAULT_DATA_DIR


def _priv_ts_norm(ts: Optional[str]) -> str:
    return str(ts or "").strip().replace("T", " ").rstrip("Z")[:19]


def _export_privacy_bundle(data_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    pconn = pm.init_db(data_dir)
    try:
        return {
            "ccpa_cases": [dict(r) for r in pconn.execute("SELECT * FROM ccpa_cases").fetchall()],
            "case_events": [dict(r) for r in pconn.execute("SELECT case_broker, event_type, status, detail, created_at FROM case_events ORDER BY id ASC").fetchall()],
            "spam_senders": [dict(r) for r in pconn.execute("SELECT * FROM spam_senders").fetchall()],
            "account_inventory": [dict(r) for r in pconn.execute("SELECT * FROM account_inventory").fetchall()],
            "broker_registry": [dict(r) for r in pconn.execute("SELECT * FROM broker_registry").fetchall()],
            "data_sharing_edges": [dict(r) for r in pconn.execute("SELECT * FROM data_sharing_edges").fetchall()],
            "osint_snapshots": [dict(r) for r in pconn.execute("SELECT * FROM osint_snapshots").fetchall()],
            "debt_collector_cases": [dict(r) for r in pconn.execute("SELECT * FROM debt_collector_cases").fetchall()],
        }
    finally:
        pconn.close()


def _merge_privacy_table_lww(
    pconn: sqlite3.Connection,
    table: str,
    key_cols: Tuple[str, ...],
    ts_col: str,
    rows: List[Dict[str, Any]],
    *,
    protect_broker_checked: bool = False,
) -> int:
    if not rows:
        return 0
    col_info = pconn.execute(f"PRAGMA table_info({table})").fetchall()
    cols = [r["name"] for r in col_info if r["name"] != "id"]
    col_defaults = {r["name"]: ("" if "TEXT" in (r["type"] or "").upper() else 0) for r in col_info if r["name"] != "id"}
    where_sql = " AND ".join(f"{k} = ?" for k in key_cols)
    conflict_sql = ", ".join(key_cols)
    update_cols = [c for c in cols if c not in key_cols]
    update_sql = ", ".join(f"{c}=excluded.{c}" for c in update_cols)
    placeholders = ", ".join("?" for _ in cols)
    insert_sql = (
        f"INSERT INTO {table}({', '.join(cols)}) VALUES({placeholders}) "
        f"ON CONFLICT({conflict_sql}) DO UPDATE SET {update_sql}"
    )
    merged = 0
    for row in rows:
        if any(not str(row.get(k) or "").strip() for k in key_cols):
            continue
        key_vals = tuple(row[k] for k in key_cols)
        select_cols = f"{ts_col}, status" if protect_broker_checked else ts_col
        loc = pconn.execute(f"SELECT {select_cols} FROM {table} WHERE {where_sql}", key_vals).fetchone()
        if loc:
            if protect_broker_checked and loc["status"] != "not_checked" and row.get("status") == "not_checked":
                continue
            if _priv_ts_norm(row.get(ts_col)) <= _priv_ts_norm(loc[ts_col]):
                continue
        vals = [row[c] if c in row and row[c] is not None else col_defaults[c] for c in cols]
        pconn.execute(insert_sql, vals)
        merged += 1
    return merged


def _merge_privacy_bundle(data_dir: Path, priv: Dict[str, Any]) -> int:
    if not priv or not isinstance(priv, dict):
        return 0
    pconn = pm.init_db(data_dir)
    total = 0
    try:
        total += _merge_privacy_table_lww(pconn, "ccpa_cases", ("broker",), "updated_at", priv.get("ccpa_cases") or [])
        total += _merge_privacy_table_lww(pconn, "spam_senders", ("sender_domain",), "updated_at", priv.get("spam_senders") or [])
        total += _merge_privacy_table_lww(pconn, "account_inventory", ("service_name",), "updated_at", priv.get("account_inventory") or [])
        total += _merge_privacy_table_lww(
            pconn, "broker_registry", ("name",), "updated_at", priv.get("broker_registry") or [], protect_broker_checked=True
        )
        total += _merge_privacy_table_lww(
            pconn, "data_sharing_edges", ("source_service", "target_entity", "edge_type"), "updated_at", priv.get("data_sharing_edges") or []
        )
        total += _merge_privacy_table_lww(
            pconn, "osint_snapshots", ("source_tool", "finding_key"), "last_seen", priv.get("osint_snapshots") or []
        )
        total += _merge_privacy_table_lww(
            pconn, "debt_collector_cases", ("collector_name",), "updated_at", priv.get("debt_collector_cases") or []
        )
        existing_evs = {
            (r["case_broker"], r["event_type"], r["status"], r["detail"], r["created_at"])
            for r in pconn.execute("SELECT case_broker, event_type, status, detail, created_at FROM case_events").fetchall()
        }
        for ev in priv.get("case_events") or []:
            key = (
                ev.get("case_broker") or "",
                ev.get("event_type") or "",
                ev.get("status") or "",
                ev.get("detail") or "",
                ev.get("created_at") or "",
            )
            if key[0] and key[1] and key not in existing_evs:
                pconn.execute(
                    "INSERT INTO case_events(case_broker, event_type, status, detail, created_at) VALUES(?, ?, ?, ?, ?)",
                    key,
                )
                existing_evs.add(key)
                total += 1
        pconn.commit()
        return total
    finally:
        pconn.close()


def _ts_gt(remote_ts: Optional[str], local_ts: Optional[str]) -> bool:
    """Compare UTC timestamps using normalized YYYY-MM-DDTHH:MM:SSZ to avoid space-vs-T lexical bugs."""
    r = lm.normalize_utc_iso(remote_ts) or (remote_ts or "")
    l = lm.normalize_utc_iso(local_ts) or (local_ts or "")
    return r > l


def export_bundle(conn: sqlite3.Connection, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    lm.migrate_db(conn)
    dd = _resolve_data_dir(conn, data_dir)
    schema_ver = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
    return {
        "host": lm.hostname_id(),
        "schema_version": schema_ver,
        "exported_at": lm.utc_now_iso(),
        "action_items": [dict(r) for r in conn.execute("SELECT * FROM action_items").fetchall()],
        "obligations_and_accounts": [dict(r) for r in conn.execute("SELECT * FROM obligations_and_accounts").fetchall()],
        "correspondence_index": [
            dict(r)
            for r in conn.execute(
                """
                SELECT source, external_id, thread_id, timestamp, sender_or_owner, recipients,
                       title_or_subject, substr(snippet_or_body, 1, 1800) AS snippet_or_body,
                       labels_or_path, url, mime_type, importance_score, category,
                       triage_status, linked_action_slug, raw_meta_json, ingested_at, updated_at
                FROM correspondence_index
                WHERE category != 'noise' OR triage_status IN ('new', 'linked', 'ignored')
                ORDER BY timestamp DESC
                LIMIT 2500
                """
            ).fetchall()
        ],
        "action_events": [
            dict(r)
            for r in conn.execute(
                "SELECT event_id, action_slug, event_type, detail, actor, created_at FROM action_events ORDER BY id DESC LIMIT 400"
            ).fetchall()
        ],
        "agent_runs": [
            dict(r)
            for r in conn.execute(
                """
                SELECT run_id, action_slug, action_title, playbook, execution_mode, host,
                       status, conversation_id, current_step, steps_json,
                       substr(result_md, 1, 16000) AS result_md,
                       substr(handoff_md, 1, 3000) AS handoff_md,
                       error, duration_ms, tokens_total, started_at, updated_at, finished_at
                FROM agent_runs
                ORDER BY started_at DESC LIMIT 60
                """
            ).fetchall()
        ],
        "briefing_snapshots": [dict(r) for r in conn.execute("SELECT generated_at, host, summary_md, metrics_json FROM briefing_snapshots ORDER BY id DESC LIMIT 10").fetchall()],
        "cleaner_config": [dict(r) for r in conn.execute("SELECT * FROM cleaner_config").fetchall()],
        "cleaner_rules": [dict(r) for r in conn.execute("SELECT rule_type, channel, pattern, note, created_at FROM cleaner_rules").fetchall()],
        "cleanup_runs": [dict(r) for r in conn.execute("SELECT * FROM cleanup_runs ORDER BY started_at DESC LIMIT 40").fetchall()],
        "cleanup_items": [dict(r) for r in conn.execute("SELECT clean_id, channel, external_id, thread_id, sender, subject, preview, timestamp, url, verdict, bucket, confidence, reason, status, actioned_at FROM cleanup_items ORDER BY id DESC LIMIT 250").fetchall()],
        "sync_state": [dict(r) for r in conn.execute("SELECT * FROM sync_state").fetchall()],
        "fin_items": [dict(r) for r in conn.execute("SELECT * FROM fin_items").fetchall()],
        "fin_accounts": [dict(r) for r in conn.execute("SELECT * FROM fin_accounts").fetchall()],
        "fin_transactions": [dict(r) for r in conn.execute("SELECT * FROM fin_transactions ORDER BY date DESC LIMIT 2500").fetchall()],
        "fin_securities": [dict(r) for r in conn.execute("SELECT * FROM fin_securities").fetchall()],
        "fin_holdings": [dict(r) for r in conn.execute("SELECT * FROM fin_holdings").fetchall()],
        "fin_investment_txns": [dict(r) for r in conn.execute("SELECT * FROM fin_investment_txns ORDER BY date DESC LIMIT 1500").fetchall()],
        "fin_recurring": [dict(r) for r in conn.execute("SELECT * FROM fin_recurring").fetchall()],
        "fin_net_worth_snapshots": [dict(r) for r in conn.execute("SELECT * FROM fin_net_worth_snapshots ORDER BY snap_date DESC LIMIT 365").fetchall()],
        "fin_budgets": [dict(r) for r in conn.execute("SELECT * FROM fin_budgets").fetchall()],
        "sync_tombstones": [dict(r) for r in conn.execute("SELECT entity_type, entity_key, deleted_at FROM sync_tombstones ORDER BY deleted_at DESC LIMIT 2000").fetchall()],
        "privacy": _export_privacy_bundle(dd),
    }


def _ensure_tombstones(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_tombstones (
            entity_type TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            deleted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY(entity_type, entity_key)
        )
        """
    )


def merge_bundle(conn: sqlite3.Connection, remote: Dict[str, Any], data_dir: Optional[Path] = None) -> Dict[str, int]:
    lm.migrate_db(conn)
    _ensure_tombstones(conn)
    dd = _resolve_data_dir(conn, data_dir)
    counts = {"actions_merged": 0, "vault_merged": 0, "corr_merged": 0, "events_merged": 0, "runs_merged": 0, "cleaner_merged": 0, "finance_merged": 0, "privacy_merged": 0, "tombstones_applied": 0}
    remote_host = (remote.get("host") or "remote").strip() or "remote"

    # Merge incoming tombstones first so deleted rows don't resurrect
    for tb in remote.get("sync_tombstones") or []:
        et, ek, dat = tb.get("entity_type"), tb.get("entity_key"), tb.get("deleted_at") or ""
        if not et or not ek:
            continue
        conn.execute(
            """
            INSERT INTO sync_tombstones(entity_type, entity_key, deleted_at) VALUES(?, ?, ?)
            ON CONFLICT(entity_type, entity_key) DO UPDATE SET
                deleted_at = CASE WHEN excluded.deleted_at > sync_tombstones.deleted_at THEN excluded.deleted_at ELSE sync_tombstones.deleted_at END
            """,
            (et, ek, dat or lm.utc_now_iso()),
        )

    tomb_map: Dict[Tuple[str, str], str] = {
        (r["entity_type"], r["entity_key"]): r["deleted_at"]
        for r in conn.execute("SELECT entity_type, entity_key, deleted_at FROM sync_tombstones").fetchall()
    }

    def _is_tombstoned(etype: str, ekey: str, item_ts: Optional[str]) -> bool:
        dt = tomb_map.get((etype, ekey))
        if not dt:
            return False
        return not _ts_gt(item_ts, dt)

    for a in remote.get("action_items") or []:
        slug = a.get("slug")
        if not slug or _is_tombstoned("action_item", slug, a.get("updated_at")):
            continue
        loc = conn.execute("SELECT updated_at FROM action_items WHERE slug = ?", (slug,)).fetchone()
        if not loc or _ts_gt(a.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO action_items(
                    slug, title, domain, priority, status, due_date, amount_usd,
                    summary, next_step, source_refs, owner, tags, auto_detected,
                    snooze_until, automation_hint, created_at, updated_at, completed_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    title=excluded.title, domain=excluded.domain, priority=excluded.priority,
                    status=excluded.status, due_date=excluded.due_date, amount_usd=excluded.amount_usd,
                    summary=excluded.summary, next_step=excluded.next_step, source_refs=excluded.source_refs,
                    owner=excluded.owner, tags=excluded.tags, auto_detected=excluded.auto_detected,
                    snooze_until=excluded.snooze_until,
                    automation_hint=CASE WHEN excluded.automation_hint != '' THEN excluded.automation_hint ELSE action_items.automation_hint END,
                    updated_at=excluded.updated_at,
                    completed_at=excluded.completed_at
                """,
                (
                    slug, a.get("title", ""), a.get("domain", "work_projects"), a.get("priority", "P1"),
                    a.get("status", "open"), a.get("due_date", ""), a.get("amount_usd"),
                    a.get("summary", ""), a.get("next_step", ""), a.get("source_refs", "[]"),
                    a.get("owner", "mischa"), a.get("tags", ""), int(a.get("auto_detected") or 0),
                    a.get("snooze_until", ""), a.get("automation_hint", ""), a.get("created_at") or lm.utc_now_iso(),
                    a.get("updated_at") or lm.utc_now_iso(), a.get("completed_at", ""),
                ),
            )
            counts["actions_merged"] += 1

    for v in remote.get("obligations_and_accounts") or []:
        slug = v.get("slug")
        if not slug or _is_tombstoned("obligation", slug, v.get("updated_at")):
            continue
        loc = conn.execute("SELECT updated_at FROM obligations_and_accounts WHERE slug = ?", (slug,)).fetchone()
        if not loc or _ts_gt(v.get("updated_at"), loc["updated_at"]):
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
                    slug, v.get("category", "account"), v.get("name", ""), v.get("identifier", ""),
                    v.get("status", "active"), v.get("key_date", ""), v.get("portal_url", ""),
                    v.get("drive_file_id", ""), v.get("contact_info", ""), v.get("details", ""),
                    v.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["vault_merged"] += 1

    for c in remote.get("correspondence_index") or []:
        src, eid = c.get("source"), c.get("external_id")
        if not src or not eid:
            continue
        loc = conn.execute(
            "SELECT updated_at FROM correspondence_index WHERE source = ? AND external_id = ?",
            (src, eid),
        ).fetchone()
        if not loc or (c.get("updated_at") or "") > (loc["updated_at"] or ""):
            conn.execute(
                """
                INSERT INTO correspondence_index(
                    source, external_id, thread_id, timestamp, sender_or_owner, recipients,
                    title_or_subject, snippet_or_body, labels_or_path, url, mime_type,
                    importance_score, category, triage_status, linked_action_slug,
                    raw_meta_json, ingested_at, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, external_id) DO UPDATE SET
                    thread_id=excluded.thread_id, timestamp=excluded.timestamp,
                    sender_or_owner=excluded.sender_or_owner, recipients=excluded.recipients,
                    title_or_subject=excluded.title_or_subject,
                    snippet_or_body=CASE WHEN length(excluded.snippet_or_body) >= length(correspondence_index.snippet_or_body) THEN excluded.snippet_or_body ELSE correspondence_index.snippet_or_body END,
                    labels_or_path=excluded.labels_or_path, url=excluded.url, mime_type=excluded.mime_type,
                    importance_score=MAX(correspondence_index.importance_score, excluded.importance_score),
                    category=excluded.category, triage_status=excluded.triage_status,
                    linked_action_slug=excluded.linked_action_slug, updated_at=excluded.updated_at
                """,
                (
                    src, eid, c.get("thread_id", ""), c.get("timestamp", ""),
                    c.get("sender_or_owner", ""), c.get("recipients", ""),
                    c.get("title_or_subject", ""), c.get("snippet_or_body", ""),
                    c.get("labels_or_path", ""), c.get("url", ""), c.get("mime_type", ""),
                    int(c.get("importance_score") or 0), c.get("category", "reference_doc"),
                    c.get("triage_status", "triaged"), c.get("linked_action_slug", ""),
                    c.get("raw_meta_json", "{}"), c.get("ingested_at") or lm.utc_now_iso(),
                    c.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["corr_merged"] += 1

    for s in remote.get("sync_state") or []:
        src = s.get("source")
        if not src or src == "peer_sync":
            continue
        loc = conn.execute("SELECT last_sync_at FROM sync_state WHERE source = ?", (src,)).fetchone()
        if not loc or (s.get("last_sync_at") or "") > (loc["last_sync_at"] or ""):
            conn.execute(
                """
                INSERT INTO sync_state(source, cursor, total_ingested, last_delta_count, last_status, last_error, last_sync_at, host)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    cursor=excluded.cursor, total_ingested=excluded.total_ingested,
                    last_delta_count=excluded.last_delta_count, last_status=excluded.last_status,
                    last_error=excluded.last_error, last_sync_at=excluded.last_sync_at, host=excluded.host
                """,
                (
                    src, s.get("cursor", ""), int(s.get("total_ingested") or 0),
                    int(s.get("last_delta_count") or 0), s.get("last_status", "ok"),
                    s.get("last_error", ""), s.get("last_sync_at", ""), s.get("host", ""),
                ),
            )

    for r in remote.get("agent_runs") or []:
        rid = r.get("run_id")
        if not rid:
            continue
        loc = conn.execute("SELECT updated_at FROM agent_runs WHERE run_id = ?", (rid,)).fetchone()
        if not loc or _ts_gt(r.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO agent_runs(
                    run_id, action_slug, action_title, playbook, execution_mode, host,
                    status, pid, conversation_id, prompt, current_step, steps_json,
                    result_md, handoff_md, error, duration_ms, tokens_total,
                    started_at, updated_at, finished_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, NULL, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    action_title=excluded.action_title, playbook=excluded.playbook,
                    host=excluded.host, status=excluded.status,
                    conversation_id=CASE WHEN excluded.conversation_id != '' THEN excluded.conversation_id ELSE agent_runs.conversation_id END,
                    current_step=excluded.current_step, steps_json=excluded.steps_json,
                    result_md=excluded.result_md, handoff_md=excluded.handoff_md,
                    error=excluded.error, duration_ms=excluded.duration_ms,
                    tokens_total=excluded.tokens_total, updated_at=excluded.updated_at,
                    finished_at=excluded.finished_at
                """,
                (
                    rid, r.get("action_slug", ""), r.get("action_title", ""), r.get("playbook", "autopilot"),
                    r.get("execution_mode", "background"), r.get("host", ""), r.get("status", "completed"),
                    r.get("conversation_id", ""), r.get("current_step", ""), r.get("steps_json", "[]"),
                    r.get("result_md", ""), r.get("handoff_md", ""), r.get("error", ""),
                    r.get("duration_ms"), r.get("tokens_total"),
                    r.get("started_at") or lm.utc_now_iso(), r.get("updated_at") or lm.utc_now_iso(),
                    r.get("finished_at", ""),
                ),
            )
            counts["runs_merged"] += 1

    # Merge action_events idempotently by event_id (ON CONFLICT DO NOTHING)
    for ev in remote.get("action_events") or []:
        slug = (ev.get("action_slug") or "").strip()
        etype = (ev.get("event_type") or "").strip()
        if not slug or not etype:
            continue
        detail = ev.get("detail") or ""
        created_at = lm.normalize_utc_iso(ev.get("created_at")) or (ev.get("created_at") or lm.utc_now_iso())
        actor = (ev.get("actor") or "antigravity").strip() or "antigravity"
        eid = (ev.get("event_id") or "").strip()
        if not eid:
            raw = f"{remote_host}|{slug}|{etype}|{detail}|{created_at}"
            eid = "ev-remote-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
        cur = conn.execute(
            """
            INSERT INTO action_events(event_id, action_slug, event_type, detail, actor, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO NOTHING
            """,
            (eid, slug, etype, detail, actor, created_at),
        )
        if cur.rowcount > 0:
            counts["events_merged"] += 1

    for cc in remote.get("cleaner_config") or []:
        k = cc.get("key")
        if not k:
            continue
        loc = conn.execute("SELECT updated_at FROM cleaner_config WHERE key = ?", (k,)).fetchone()
        if not loc or (cc.get("updated_at") or "") > (loc["updated_at"] or ""):
            conn.execute(
                "INSERT INTO cleaner_config(key, value_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (k, cc.get("value_json", "{}"), cc.get("updated_at") or lm.utc_now_iso()),
            )
            counts["cleaner_merged"] += 1

    for cr in remote.get("cleaner_rules") or []:
        if not cr.get("pattern"):
            continue
        rkey = f"{cr.get('rule_type', 'never_archive')}|{cr.get('channel', 'all')}|{cr['pattern']}"
        if _is_tombstoned("cleaner_rule", rkey, cr.get("created_at")):
            continue
        conn.execute(
            "INSERT OR IGNORE INTO cleaner_rules(rule_type, channel, pattern, note, created_at) VALUES(?, ?, ?, ?, ?)",
            (cr.get("rule_type", "never_archive"), cr.get("channel", "all"), cr["pattern"], cr.get("note", ""), cr.get("created_at") or lm.utc_now_iso()),
        )

    for run in remote.get("cleanup_runs") or []:
        cid = run.get("clean_id")
        if not cid:
            continue
        conn.execute(
            """
            INSERT OR IGNORE INTO cleanup_runs(
                clean_id, trigger, mode, channels_json, dry_run, scanned_count,
                archived_count, kept_count, errors_json, host, started_at, finished_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid, run.get("trigger", "manual_sweep"), run.get("mode", "action_only"),
                run.get("channels_json", "[]"), int(run.get("dry_run") or 0),
                int(run.get("scanned_count") or 0), int(run.get("archived_count") or 0),
                int(run.get("kept_count") or 0), run.get("errors_json", "[]"),
                run.get("host", ""), run.get("started_at", ""), run.get("finished_at", ""),
            ),
        )

    for it in remote.get("cleanup_items") or []:
        cid, ch, eid = it.get("clean_id"), it.get("channel"), it.get("external_id")
        if not cid or not ch or not eid:
            continue
        loc = conn.execute(
            "SELECT id, actioned_at FROM cleanup_items WHERE clean_id = ? AND channel = ? AND external_id = ?",
            (cid, ch, eid),
        ).fetchone()
        if not loc:
            conn.execute(
                """
                INSERT INTO cleanup_items(
                    clean_id, channel, external_id, thread_id, sender, subject, preview,
                    timestamp, url, verdict, bucket, confidence, reason, status, actioned_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid, ch, eid, it.get("thread_id", ""), it.get("sender", ""), it.get("subject", ""),
                    it.get("preview", ""), it.get("timestamp", ""), it.get("url", ""),
                    it.get("verdict", "archive"), it.get("bucket", ""), int(it.get("confidence") or 90),
                    it.get("reason", ""), it.get("status", "archived"), it.get("actioned_at", ""),
                ),
            )
            counts["cleaner_merged"] += 1
        elif (it.get("actioned_at") or "") > (loc["actioned_at"] or ""):
            conn.execute(
                "UPDATE cleanup_items SET status = ?, actioned_at = ? WHERE id = ?",
                (it.get("status", "archived"), it.get("actioned_at", ""), loc["id"]),
            )
            counts["cleaner_merged"] += 1

    # Non-secret Life OS Money Manager tables (Plaid access_tokens NEVER leave plaid_secrets.json)
    for fi in remote.get("fin_items") or []:
        iid = fi.get("item_id")
        if not iid:
            continue
        loc = conn.execute("SELECT updated_at FROM fin_items WHERE item_id = ?", (iid,)).fetchone()
        if not loc or (fi.get("updated_at") or "") > (loc["updated_at"] or ""):
            conn.execute(
                """
                INSERT INTO fin_items(item_id, env, institution_id, institution_name, institution_color, products_json, status, error_code, error_message, tx_cursor, last_sync_at, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    env=excluded.env, institution_id=excluded.institution_id, institution_name=excluded.institution_name,
                    institution_color=excluded.institution_color, products_json=excluded.products_json,
                    status=excluded.status, error_code=excluded.error_code, error_message=excluded.error_message,
                    tx_cursor=excluded.tx_cursor, last_sync_at=excluded.last_sync_at, updated_at=excluded.updated_at
                """,
                (
                    iid, fi.get("env", "production"), fi.get("institution_id", ""), fi.get("institution_name", ""),
                    fi.get("institution_color", ""), fi.get("products_json", "[]"), fi.get("status", "active"),
                    fi.get("error_code", ""), fi.get("error_message", ""), fi.get("tx_cursor", ""),
                    fi.get("last_sync_at", ""), fi.get("created_at") or lm.utc_now_iso(), fi.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fa in remote.get("fin_accounts") or []:
        aid = fa.get("account_id")
        if not aid or _is_tombstoned("fin_account", aid, fa.get("updated_at")):
            continue
        loc = conn.execute("SELECT updated_at FROM fin_accounts WHERE account_id = ?", (aid,)).fetchone()
        if not loc or _ts_gt(fa.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO fin_accounts(account_id, item_id, institution_name, name, custom_name, official_name, mask, type, subtype, current_balance, available_balance, credit_limit, iso_currency, apr_pct, min_payment, next_due_date, last_statement_balance, is_manual, is_hidden, notes, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    item_id=excluded.item_id, institution_name=excluded.institution_name, name=excluded.name,
                    custom_name=CASE WHEN excluded.custom_name != '' THEN excluded.custom_name ELSE fin_accounts.custom_name END,
                    official_name=excluded.official_name, mask=excluded.mask, type=excluded.type, subtype=excluded.subtype,
                    current_balance=excluded.current_balance, available_balance=excluded.available_balance,
                    credit_limit=excluded.credit_limit, apr_pct=excluded.apr_pct, min_payment=excluded.min_payment,
                    next_due_date=excluded.next_due_date, last_statement_balance=excluded.last_statement_balance,
                    is_manual=excluded.is_manual, is_hidden=excluded.is_hidden, notes=excluded.notes, updated_at=excluded.updated_at
                """,
                (
                    aid, fa.get("item_id", ""), fa.get("institution_name", ""), fa.get("name", ""), fa.get("custom_name", ""),
                    fa.get("official_name", ""), fa.get("mask", ""), fa.get("type", "depository"), fa.get("subtype", ""),
                    fa.get("current_balance", 0.0), fa.get("available_balance"), fa.get("credit_limit"),
                    fa.get("iso_currency", "USD"), fa.get("apr_pct"), fa.get("min_payment"),
                    fa.get("next_due_date", ""), fa.get("last_statement_balance"),
                    int(fa.get("is_manual") or 0), int(fa.get("is_hidden") or 0),
                    fa.get("notes", ""), fa.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for ft in remote.get("fin_transactions") or []:
        tid = ft.get("transaction_id")
        if not tid or _is_tombstoned("fin_transaction", tid, ft.get("updated_at")):
            continue
        loc = conn.execute("SELECT updated_at FROM fin_transactions WHERE transaction_id = ?", (tid,)).fetchone()
        if not loc or _ts_gt(ft.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO fin_transactions(transaction_id, account_id, item_id, date, authorized_date, name, merchant_name, amount, iso_currency, category_primary, category_detailed, user_category, pending, payment_channel, location_city, location_region, logo_url, is_transfer, notes, source, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(transaction_id) DO UPDATE SET
                    date=excluded.date, name=excluded.name, merchant_name=excluded.merchant_name, amount=excluded.amount,
                    category_primary=excluded.category_primary, category_detailed=excluded.category_detailed,
                    user_category=CASE WHEN excluded.user_category != '' THEN excluded.user_category ELSE fin_transactions.user_category END,
                    pending=excluded.pending, is_transfer=excluded.is_transfer,
                    notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE fin_transactions.notes END,
                    updated_at=excluded.updated_at
                """,
                (
                    tid, ft.get("account_id", ""), ft.get("item_id", ""), ft.get("date", ""),
                    ft.get("authorized_date", ""), ft.get("name", ""), ft.get("merchant_name", ""),
                    ft.get("amount", 0.0), ft.get("iso_currency", "USD"), ft.get("category_primary", "UNCATEGORIZED"),
                    ft.get("category_detailed", ""), ft.get("user_category", ""), int(ft.get("pending") or 0),
                    ft.get("payment_channel", ""), ft.get("location_city", ""), ft.get("location_region", ""),
                    ft.get("logo_url", ""), int(ft.get("is_transfer") or 0), ft.get("notes", ""),
                    ft.get("source", "plaid"), ft.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fs in remote.get("fin_securities") or []:
        sid = fs.get("security_id")
        if not sid:
            continue
        loc = conn.execute("SELECT updated_at FROM fin_securities WHERE security_id = ?", (sid,)).fetchone()
        if not loc or (fs.get("updated_at") or "") > (loc["updated_at"] or ""):
            conn.execute(
                """
                INSERT INTO fin_securities(security_id, ticker, name, sec_type, subtype, sector, industry, close_price, close_price_as_of, live_price, live_change_pct, live_updated_at, iso_currency, option_json, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(security_id) DO UPDATE SET
                    ticker=excluded.ticker, name=excluded.name, sec_type=excluded.sec_type, subtype=excluded.subtype,
                    sector=excluded.sector, industry=excluded.industry, close_price=excluded.close_price,
                    close_price_as_of=excluded.close_price_as_of, live_price=excluded.live_price,
                    live_change_pct=excluded.live_change_pct, live_updated_at=excluded.live_updated_at,
                    option_json=excluded.option_json, updated_at=excluded.updated_at
                """,
                (
                    sid, fs.get("ticker", ""), fs.get("name", ""), fs.get("sec_type", ""), fs.get("subtype", ""),
                    fs.get("sector", ""), fs.get("industry", ""), fs.get("close_price"), fs.get("close_price_as_of", ""),
                    fs.get("live_price"), fs.get("live_change_pct"), fs.get("live_updated_at", ""),
                    fs.get("iso_currency", "USD"), fs.get("option_json", "{}"), fs.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fh in remote.get("fin_holdings") or []:
        hk = fh.get("holding_key")
        if not hk or _is_tombstoned("fin_holding", hk, fh.get("updated_at")):
            continue
        loc = conn.execute("SELECT updated_at FROM fin_holdings WHERE holding_key = ?", (hk,)).fetchone()
        if not loc or _ts_gt(fh.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO fin_holdings(holding_key, account_id, item_id, security_id, quantity, institution_price, institution_value, cost_basis, vested_quantity, vested_value, institution_price_as_of, iso_currency, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(holding_key) DO UPDATE SET
                    quantity=excluded.quantity, institution_price=excluded.institution_price,
                    institution_value=excluded.institution_value, cost_basis=excluded.cost_basis,
                    vested_quantity=excluded.vested_quantity, vested_value=excluded.vested_value,
                    institution_price_as_of=excluded.institution_price_as_of, updated_at=excluded.updated_at
                """,
                (
                    hk, fh.get("account_id", ""), fh.get("item_id", ""), fh.get("security_id", ""),
                    fh.get("quantity", 0.0), fh.get("institution_price", 0.0), fh.get("institution_value", 0.0),
                    fh.get("cost_basis"), fh.get("vested_quantity"), fh.get("vested_value"),
                    fh.get("institution_price_as_of", ""), fh.get("iso_currency", "USD"), fh.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fit in remote.get("fin_investment_txns") or []:
        itid = fit.get("inv_tx_id")
        if not itid:
            continue
        loc = conn.execute("SELECT updated_at FROM fin_investment_txns WHERE inv_tx_id = ?", (itid,)).fetchone()
        if not loc or (fit.get("updated_at") or "") > (loc["updated_at"] or ""):
            conn.execute(
                """
                INSERT INTO fin_investment_txns(inv_tx_id, account_id, item_id, security_id, date, name, tx_type, subtype, quantity, price, fees, amount, iso_currency, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(inv_tx_id) DO UPDATE SET
                    date=excluded.date, name=excluded.name, tx_type=excluded.tx_type, subtype=excluded.subtype,
                    quantity=excluded.quantity, price=excluded.price, fees=excluded.fees, amount=excluded.amount, updated_at=excluded.updated_at
                """,
                (
                    itid, fit.get("account_id", ""), fit.get("item_id", ""), fit.get("security_id", ""),
                    fit.get("date", ""), fit.get("name", ""), fit.get("tx_type", ""), fit.get("subtype", ""),
                    fit.get("quantity", 0.0), fit.get("price", 0.0), fit.get("fees", 0.0), fit.get("amount", 0.0),
                    fit.get("iso_currency", "USD"), fit.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fr in remote.get("fin_recurring") or []:
        stid = fr.get("stream_id")
        if not stid:
            continue
        loc = conn.execute("SELECT updated_at FROM fin_recurring WHERE stream_id = ?", (stid,)).fetchone()
        if not loc or _ts_gt(fr.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO fin_recurring(stream_id, account_id, item_id, direction, merchant_name, description, category, frequency, average_amount, last_amount, last_date, next_expected_date, is_active, is_muted, status, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(stream_id) DO UPDATE SET
                    merchant_name=excluded.merchant_name, description=excluded.description, category=excluded.category,
                    frequency=excluded.frequency, average_amount=excluded.average_amount, last_amount=excluded.last_amount,
                    last_date=excluded.last_date, next_expected_date=excluded.next_expected_date,
                    is_active=excluded.is_active, is_muted=excluded.is_muted, status=excluded.status, updated_at=excluded.updated_at
                """,
                (
                    stid, fr.get("account_id", ""), fr.get("item_id", ""), fr.get("direction", "outflow"),
                    fr.get("merchant_name", ""), fr.get("description", ""), fr.get("category", ""),
                    fr.get("frequency", "MONTHLY"), fr.get("average_amount", 0.0), fr.get("last_amount", 0.0),
                    fr.get("last_date", ""), fr.get("next_expected_date", ""), int(fr.get("is_active", 1)),
                    int(fr.get("is_muted") or 0), fr.get("status", "MATURE"), fr.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fnw in remote.get("fin_net_worth_snapshots") or []:
        sd = fnw.get("snap_date")
        if not sd:
            continue
        loc = conn.execute("SELECT updated_at FROM fin_net_worth_snapshots WHERE snap_date = ?", (sd,)).fetchone()
        if not loc or _ts_gt(fnw.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO fin_net_worth_snapshots(snap_date, cash_usd, investments_usd, credit_debt_usd, loan_debt_usd, other_assets_usd, net_worth_usd, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snap_date) DO UPDATE SET
                    cash_usd=excluded.cash_usd, investments_usd=excluded.investments_usd, credit_debt_usd=excluded.credit_debt_usd,
                    loan_debt_usd=excluded.loan_debt_usd, other_assets_usd=excluded.other_assets_usd,
                    net_worth_usd=excluded.net_worth_usd, updated_at=excluded.updated_at
                """,
                (
                    sd, fnw.get("cash_usd", 0.0), fnw.get("investments_usd", 0.0), fnw.get("credit_debt_usd", 0.0),
                    fnw.get("loan_debt_usd", 0.0), fnw.get("other_assets_usd", 0.0), fnw.get("net_worth_usd", 0.0),
                    fnw.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["finance_merged"] += 1

    for fb in remote.get("fin_budgets") or []:
        cat = fb.get("category")
        if not cat or _is_tombstoned("fin_budget", cat, fb.get("updated_at")):
            continue
        loc = conn.execute("SELECT updated_at FROM fin_budgets WHERE category = ?", (cat,)).fetchone()
        if not loc or _ts_gt(fb.get("updated_at"), loc["updated_at"]):
            conn.execute(
                """
                INSERT INTO fin_budgets(category, monthly_limit_usd, notes, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(category) DO UPDATE SET monthly_limit_usd=excluded.monthly_limit_usd, notes=excluded.notes, updated_at=excluded.updated_at
                """,
                (cat, fb.get("monthly_limit_usd", 0.0), fb.get("notes", ""), fb.get("updated_at") or lm.utc_now_iso()),
            )
            counts["finance_merged"] += 1

    # Apply tombstones locally to purge rows deleted on the peer
    for (et, ek), dat in tomb_map.items():
        cur_del = None
        if et == "fin_account":
            cur_del = conn.execute("DELETE FROM fin_accounts WHERE account_id = ? AND updated_at <= ?", (ek, dat))
        elif et == "fin_budget":
            cur_del = conn.execute("DELETE FROM fin_budgets WHERE category = ? AND updated_at <= ?", (ek, dat))
        elif et == "fin_holding":
            cur_del = conn.execute("DELETE FROM fin_holdings WHERE holding_key = ? AND updated_at <= ?", (ek, dat))
        elif et == "fin_transaction":
            cur_del = conn.execute("DELETE FROM fin_transactions WHERE transaction_id = ? AND updated_at <= ?", (ek, dat))
        elif et == "action_item":
            cur_del = conn.execute("DELETE FROM action_items WHERE slug = ? AND updated_at <= ?", (ek, dat))
        elif et == "obligation":
            cur_del = conn.execute("DELETE FROM obligations_and_accounts WHERE slug = ? AND updated_at <= ?", (ek, dat))
        elif et == "cleaner_rule":
            parts = ek.split("|", 2)
            if len(parts) == 3:
                cur_del = conn.execute(
                    "DELETE FROM cleaner_rules WHERE rule_type = ? AND channel = ? AND pattern = ? AND created_at <= ?",
                    (parts[0], parts[1], parts[2], dat),
                )
        if cur_del is not None and cur_del.rowcount > 0:
            counts["tombstones_applied"] += cur_del.rowcount

    conn.commit()
    if remote.get("privacy"):
        counts["privacy_merged"] = _merge_privacy_bundle(dd, remote["privacy"])
    return counts


def _pack_wire_bundle(bundle: Dict[str, Any]) -> str:
    raw = json.dumps(bundle, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    comp = zlib.compress(raw, level=6)
    return json.dumps({"_zlib_b64": base64.b64encode(comp).decode("ascii")}, separators=(",", ":"))


def _unpack_wire_bundle(raw_txt: str) -> Dict[str, Any]:
    obj = json.loads(raw_txt or "{}")
    if isinstance(obj, dict) and "_zlib_b64" in obj:
        decomp = zlib.decompress(base64.b64decode(obj["_zlib_b64"]))
        return json.loads(decomp.decode("utf-8"))
    return obj if isinstance(obj, dict) else {}


def _probe_peer_reachable(peer_url: str, timeout: float = 4.0) -> Tuple[bool, str]:
    """Fast TCP pre-check so sleeping/offline peers fail in <=4s instead of blocking 45-75s."""
    import socket
    from urllib.parse import urlparse
    try:
        u = urlparse(peer_url)
        host = u.hostname or ""
        port = u.port or (443 if u.scheme == "https" else 80)
        if not host:
            return False, f"Invalid peer URL: {peer_url}"
        with socket.create_connection((host, port), timeout=timeout):
            return True, ""
    except Exception as exc:
        return False, f"Peer unreachable/asleep after {timeout:.0f}s pre-check ({exc})"


def _mesh_call(peer_url: str, token: str, endpoint: str, payload: Dict[str, Any], self_peer: str = "", timeout: int = 45) -> Dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "X-Mesh-Client": "life-os-sync",
    }
    if self_peer:
        headers["X-Mesh-From"] = self_peer
    req = urllib.request.Request(
        f"{peer_url.rstrip('/')}{endpoint}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def sync_with_peer(data_dir: Path, timeout: int = 45) -> Dict[str, Any]:
    conn = lm.init_db(data_dir)
    if not PEERS_FILE.exists() or not TOKEN_FILE.exists():
        conn.close()
        return {"ok": False, "error": "Tailscale Peer Mesh not configured (~/.config/antigravity-mesh)"}

    peers_cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    token = (os.environ.get("PEER_MESH_TOKEN") or "").strip() or TOKEN_FILE.read_text(encoding="utf-8").strip()
    self_peer = (peers_cfg.get("self") or lm.hostname_id()).strip()
    peers_dict = peers_cfg.get("peers") or {}
    # Collect all non-self desktop/hub peers (skip mobile/Android peers without Python)
    candidate_peers = [
        (k, info)
        for k, info in peers_dict.items()
        if k != self_peer
        and isinstance(info, dict)
        and info.get("url")
        and (info.get("os") or "").lower() not in ("android", "ios", "mobile")
        and info.get("python") not in (None, "", False)
    ]
    if not candidate_peers:
        candidate_peers = [
            (k, info)
            for k, info in peers_dict.items()
            if k != self_peer and isinstance(info, dict) and info.get("url") and (info.get("os") or "").lower() not in ("android", "ios", "mobile")
        ]
    if not candidate_peers:
        conn.close()
        return {"ok": False, "error": "No desktop/hub peers found in peers.json"}

    # Prefer always-on hub (homelab-host) and same-OS Linux peers first when iterating
    candidate_peers.sort(key=lambda kv: (0 if kv[0] == "homelab-host" else (1 if (kv[1].get("os") or "").lower() == "linux" else 2), kv[0]))

    req_timeout = max(2, int(timeout or 45))
    exec_timeout = min(40, max(2, req_timeout))
    per_peer_results: List[Dict[str, Any]] = []
    synced_peers: List[str] = []
    merged_totals: Dict[str, int] = {}

    try:
        for target_name, peer_info in candidate_peers:
            peer_url = peer_info["url"]
            peer_os = (peer_info.get("os") or "").lower()
            is_remote_win = peer_os == "windows" or target_name == "win-host"
            is_remote_linux = peer_os == "linux"
            sep = "\\" if is_remote_win else "/"
            default_home = r"C:\Users\<user>" if is_remote_win else ("/home/<user>" if is_remote_linux else "/Users/<user>")
            remote_cortex = (peer_info.get("cortex_dir") or f"{default_home}{sep}.gemini{sep}cortex").rstrip("/\\")
            remote_plugins = (peer_info.get("plugins_dir") or f"{default_home}{sep}.gemini{sep}config{sep}plugins").rstrip("/\\")
            remote_py = peer_info.get("python") or ("python" if is_remote_win else ("/usr/bin/python3" if is_remote_linux else "/opt/homebrew/bin/python3"))
            remote_script = f"{remote_plugins}{sep}life-os{sep}scripts{sep}life_sync.py"
            remote_tmp = f"{remote_cortex}{sep}.life_sync_in.json"
            remote_out = f"{remote_cortex}{sep}.life_sync_out.json"

            alive, probe_err = _probe_peer_reachable(peer_url, timeout=3.0)
            if not alive:
                per_peer_results.append({"ok": False, "peer": target_name, "sleeping": True, "error": f"{target_name}: {probe_err}"})
                continue

            try:
                local_bundle = export_bundle(conn, data_dir)
                _mesh_call(
                    peer_url,
                    token,
                    "/v1/file/write",
                    {"path": remote_tmp, "content": _pack_wire_bundle(local_bundle)},
                    self_peer=self_peer,
                    timeout=req_timeout,
                )
                if is_remote_win:
                    cmd = f'& "{remote_py}" -X utf8 "{remote_script}" --merge-from "{remote_tmp}" --export-to "{remote_out}"'
                else:
                    cmd = f'"{remote_py}" -X utf8 "{remote_script}" --merge-from "{remote_tmp}" --export-to "{remote_out}"'
                exec_res = _mesh_call(peer_url, token, "/v1/exec", {"command": cmd, "timeout": exec_timeout}, self_peer=self_peer, timeout=req_timeout + 5)
                if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
                    per_peer_results.append({"ok": False, "peer": target_name, "error": (exec_res.get("stderr") or exec_res.get("stdout") or str(exec_res))[:400]})
                    continue

                read_res = _mesh_call(peer_url, token, "/v1/file/read", {"path": remote_out}, self_peer=self_peer, timeout=req_timeout)
                if not read_res.get("ok"):
                    per_peer_results.append({"ok": False, "peer": target_name, "error": f"Failed reading remote bundle: {read_res}"})
                    continue
                remote_bundle = _unpack_wire_bundle(read_res.get("content") or "{}")
                local_counts = merge_bundle(conn, remote_bundle, data_dir)
                synced_peers.append(target_name)
                for ck, cv in local_counts.items():
                    merged_totals[ck] = merged_totals.get(ck, 0) + int(cv)
                per_peer_results.append({
                    "ok": True,
                    "peer": target_name,
                    "local_merged": local_counts,
                    "peer_stdout": (exec_res.get("stdout") or "").strip()[:300],
                })
            except Exception as exc:
                per_peer_results.append({"ok": False, "peer": target_name, "error": str(exc)[:300]})
            finally:
                try:
                    if is_remote_win:
                        rm_cmd = (
                            f'foreach ($p in @("{remote_tmp}","{remote_out}")) {{ '
                            f'if (Test-Path -LiteralPath $p) {{ Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }} }}; exit 0'
                        )
                    else:
                        rm_cmd = f'rm -f "{remote_tmp}" "{remote_out}"'
                    _mesh_call(peer_url, token, "/v1/exec", {"command": rm_cmd, "timeout": 10}, self_peer=self_peer, timeout=10)
                except Exception:
                    pass

        if synced_peers:
            peers_label = ",".join(synced_peers)
            conn.execute(
                """
                INSERT INTO sync_state(source, cursor, total_ingested, last_delta_count, last_status, last_error, last_sync_at, host)
                VALUES('peer_sync', ?, ?, ?, 'ok', '', ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    cursor=excluded.cursor, total_ingested=excluded.total_ingested,
                    last_delta_count=excluded.last_delta_count, last_status='ok',
                    last_error='', last_sync_at=excluded.last_sync_at, host=excluded.host
                """,
                (peers_label, sum(merged_totals.values()), sum(merged_totals.values()), lm.utc_now_iso(), self_peer),
            )
            conn.commit()
            return {
                "ok": True,
                "local_host": self_peer,
                "peer": synced_peers[0],
                "peers_synced": synced_peers,
                "local_merged": merged_totals,
                "results": per_peer_results,
            }
        err_summary = "; ".join(f"{r.get('peer')}: {r.get('error')}" for r in per_peer_results)[:300]
        conn.execute(
            """
            INSERT INTO sync_state(source, cursor, total_ingested, last_delta_count, last_status, last_error, last_sync_at, host)
            VALUES('peer_sync', ?, 0, 0, 'error', ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                cursor=excluded.cursor, last_status='error',
                last_error=excluded.last_error, last_sync_at=excluded.last_sync_at, host=excluded.host
            """,
            (candidate_peers[0][0], err_summary, lm.utc_now_iso(), self_peer),
        )
        conn.commit()
        return {"ok": False, "local_host": self_peer, "peer": candidate_peers[0][0], "error": err_summary, "results": per_peer_results}
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Life OS Bidirectional Peer Sync")
    parser.add_argument("--data-dir", default=str(lm.DEFAULT_DATA_DIR))
    parser.add_argument("--merge-from", default="", help="Internal: merge JSON bundle from path")
    parser.add_argument("--export-to", default="", help="Internal: export JSON bundle to path")
    parser.add_argument("--timeout", type=int, default=45, help="Per-call peer sync HTTP timeout seconds")
    parser.add_argument("--json", action="store_true")
    ns = parser.parse_args()

    data_dir = Path(ns.data_dir)
    if ns.merge_from or ns.export_to:
        conn = lm.init_db(data_dir)
        res: Dict[str, Any] = {"ok": True}
        if ns.merge_from and Path(ns.merge_from).exists():
            in_path = Path(ns.merge_from)
            try:
                remote = _unpack_wire_bundle(in_path.read_text(encoding="utf-8"))
                res["merged"] = merge_bundle(conn, remote, data_dir)
            finally:
                try:
                    in_path.unlink()
                except Exception:
                    pass
        if ns.export_to:
            outp = Path(ns.export_to)
            outp.parent.mkdir(parents=True, exist_ok=True)
            payload_txt = _pack_wire_bundle(export_bundle(conn, data_dir))
            if os.name != "nt":
                fd = os.open(str(outp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload_txt)
                try:
                    outp.chmod(0o600)
                except Exception:
                    pass
            else:
                outp.write_text(payload_txt, encoding="utf-8")
            res["exported"] = str(outp)
        conn.close()
        print(json.dumps(res))
        return

    print(json.dumps(sync_with_peer(data_dir, timeout=ns.timeout), indent=2))


if __name__ == "__main__":
    main()
