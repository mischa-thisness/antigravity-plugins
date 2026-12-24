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
import http.client
import json
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import urllib.parse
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
FIN_ITEM_TABLES = ("fin_items", "fin_accounts", "fin_transactions", "fin_holdings", "fin_investment_txns", "fin_recurring")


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


def _ts_gt(remote_ts: Optional[str], local_ts: Optional[str]) -> bool:
    """Compare UTC timestamps using normalized YYYY-MM-DDTHH:MM:SSZ to avoid space-vs-T lexical bugs."""
    r = lm.normalize_utc_iso(remote_ts) or (remote_ts or "")
    l = lm.normalize_utc_iso(local_ts) or (local_ts or "")
    return r > l


def _export_privacy_bundle(conn: sqlite3.Connection, data_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    pm.ensure_privacy_schema(conn, data_dir)
    return {
        "ccpa_cases": [dict(r) for r in conn.execute("SELECT * FROM ccpa_cases").fetchall()],
        "case_events": [dict(r) for r in conn.execute("SELECT case_broker, event_type, status, detail, created_at FROM case_events ORDER BY id ASC").fetchall()],
        "spam_senders": [dict(r) for r in conn.execute("SELECT * FROM spam_senders").fetchall()],
        "account_inventory": [dict(r) for r in conn.execute("SELECT * FROM account_inventory").fetchall()],
        "broker_registry": [dict(r) for r in conn.execute("SELECT * FROM broker_registry").fetchall()],
        "data_sharing_edges": [dict(r) for r in conn.execute("SELECT * FROM data_sharing_edges").fetchall()],
        "osint_snapshots": [dict(r) for r in conn.execute("SELECT * FROM osint_snapshots").fetchall()],
        "debt_collector_cases": [dict(r) for r in conn.execute("SELECT * FROM debt_collector_cases").fetchall()],
    }


def _merge_privacy_table_lww(
    pconn: sqlite3.Connection,
    table: str,
    key_cols: Tuple[str, ...],
    ts_col: str,
    rows: List[Dict[str, Any]],
    *,
    tomb_map: Optional[Dict[Tuple[str, str], str]] = None,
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
    tmap = tomb_map or {}
    tomb_type = f"privacy:{table}"
    merged = 0
    for row in rows:
        if any(not str(row.get(k) or "").strip() for k in key_cols):
            continue
        key_vals = tuple(str(row[k]) for k in key_cols)
        ekey = "|".join(key_vals)
        tomb_dt = tmap.get((tomb_type, ekey))
        if tomb_dt and not _ts_gt(row.get(ts_col), tomb_dt):
            continue
        loc = pconn.execute(f"SELECT * FROM {table} WHERE {where_sql}", key_vals).fetchone()
        if loc:
            if protect_broker_checked and loc["status"] != "not_checked" and row.get("status") == "not_checked":
                continue
            if not _ts_gt(row.get(ts_col), loc[ts_col]):
                continue
        vals = [
            row[c] if (c in row and row[c] is not None) else (loc[c] if (loc and c in loc.keys()) else col_defaults[c])
            for c in cols
        ]
        pconn.execute(insert_sql, vals)
        merged += 1
    return merged


def _merge_privacy_bundle(
    conn: sqlite3.Connection,
    data_dir: Path,
    priv: Dict[str, Any],
    tomb_map: Optional[Dict[Tuple[str, str], str]] = None,
) -> int:
    if not priv or not isinstance(priv, dict):
        return 0
    pm.ensure_privacy_schema(conn, data_dir)
    total = 0
    total += _merge_privacy_table_lww(conn, "ccpa_cases", ("broker",), "updated_at", priv.get("ccpa_cases") or [], tomb_map=tomb_map)
    total += _merge_privacy_table_lww(conn, "spam_senders", ("sender_domain",), "updated_at", priv.get("spam_senders") or [], tomb_map=tomb_map)
    total += _merge_privacy_table_lww(conn, "account_inventory", ("service_name",), "updated_at", priv.get("account_inventory") or [], tomb_map=tomb_map)
    total += _merge_privacy_table_lww(
        conn, "broker_registry", ("name",), "updated_at", priv.get("broker_registry") or [], tomb_map=tomb_map, protect_broker_checked=True
    )
    total += _merge_privacy_table_lww(
        conn, "data_sharing_edges", ("source_service", "target_entity", "edge_type"), "updated_at", priv.get("data_sharing_edges") or [], tomb_map=tomb_map
    )
    total += _merge_privacy_table_lww(
        conn, "osint_snapshots", ("source_tool", "finding_key"), "last_seen", priv.get("osint_snapshots") or [], tomb_map=tomb_map
    )
    total += _merge_privacy_table_lww(
        conn, "debt_collector_cases", ("collector_name",), "updated_at", priv.get("debt_collector_cases") or [], tomb_map=tomb_map
    )
    existing_evs = {
        (r["case_broker"], r["event_type"], r["status"], r["detail"], r["created_at"])
        for r in conn.execute("SELECT case_broker, event_type, status, detail, created_at FROM case_events").fetchall()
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
            conn.execute(
                "INSERT INTO case_events(case_broker, event_type, status, detail, created_at) VALUES(?, ?, ?, ?, ?)",
                key,
            )
            existing_evs.add(key)
            total += 1
    conn.commit()
    return total


def _unpack_row_with_extras(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    raw_extra = d.pop("_extra_cols_json", "") or ""
    if raw_extra and raw_extra != "{}":
        try:
            extra = json.loads(raw_extra)
            if isinstance(extra, dict):
                for ek, ev in extra.items():
                    if ek not in d:
                        d[ek] = ev
        except Exception:
            pass
    return d


def export_bundle(conn: sqlite3.Connection, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    dd = _resolve_data_dir(conn, data_dir)
    lm.migrate_db(conn, dd)
    schema_ver = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
    return {
        "host": lm.hostname_id(),
        "schema_version": schema_ver,
        "exported_at": lm.utc_now_iso(),
        "action_items": [_unpack_row_with_extras(r) for r in conn.execute("SELECT * FROM action_items").fetchall()],
        "obligations_and_accounts": [_unpack_row_with_extras(r) for r in conn.execute("SELECT * FROM obligations_and_accounts").fetchall()],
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
                       error, duration_ms, tokens_total, started_at, updated_at, finished_at, origin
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
        "privacy": _export_privacy_bundle(conn, dd),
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


def _table_col_meta(conn: sqlite3.Connection, table: str) -> Tuple[List[str], Dict[str, Any]]:
    info = conn.execute(f"PRAGMA table_info({table})").fetchall()
    cols: List[str] = []
    defaults: Dict[str, Any] = {}
    for r in info:
        cname = r[1]
        if cname == "id":
            continue
        cols.append(cname)
        dflt = r[4]
        ctype = (r[2] or "").upper()
        if dflt is not None:
            s = str(dflt).strip()
            if s.upper() == "NULL":
                defaults[cname] = None
            elif s.startswith("'") and s.endswith("'"):
                defaults[cname] = s[1:-1]
            elif "strftime" in s.lower() or "datetime" in s.lower():
                defaults[cname] = lm.utc_now_iso()
            elif "INT" in ctype:
                try:
                    defaults[cname] = int(s)
                except Exception:
                    defaults[cname] = 0
            elif "REAL" in ctype:
                try:
                    defaults[cname] = float(s)
                except Exception:
                    defaults[cname] = 0.0
            else:
                defaults[cname] = s
        else:
            defaults[cname] = "" if "TEXT" in ctype else (0 if "INT" in ctype else None)
    return cols, defaults


def _merge_dynamic_entity_row(
    conn: sqlite3.Connection,
    table: str,
    local_cols: List[str],
    col_defaults: Dict[str, Any],
    incoming: Dict[str, Any],
    loc_row: Optional[sqlite3.Row],
    *,
    is_action_item: bool = False,
) -> bool:
    """
    Version-tolerant LWW row merge using dynamic PRAGMA table_info intersection:
    - Preserves local columns missing from an older (v1) peer's dict.
    - Stores unknown future (v3+) keys in `_extra_cols_json` so round-trips never drop fields.
    - Merges `substeps_json` element-wise via LWW-Element-Set even when top-level timestamps tie or interleave.
    """
    loc = dict(loc_row) if loc_row is not None else None
    remote_wins = (loc is None) or _ts_gt(incoming.get("updated_at"), loc.get("updated_at"))

    # Even if remote doesn't win top-level row LWW, merge substeps_json element-wise if remote carries newer substep toggles
    if not remote_wins:
        if is_action_item and incoming.get("auto_detected") and not loc.get("auto_detected"):
            conn.execute("UPDATE action_items SET auto_detected = 1 WHERE slug = ?", (incoming["slug"],))
        if is_action_item and loc is not None and "substeps_json" in incoming and "substeps_json" in local_cols:
            merged_subs = lm.merge_substeps_lww(loc.get("substeps_json") or "[]", incoming.get("substeps_json") or "[]")
            if merged_subs != (loc.get("substeps_json") or "[]"):
                conn.execute("UPDATE action_items SET substeps_json = ? WHERE slug = ?", (merged_subs, incoming["slug"]))
                return True
        return False

    known_set = set(local_cols) | {"id"}
    extra_obj: Dict[str, Any] = {}
    if loc and loc.get("_extra_cols_json"):
        try:
            extra_obj.update(json.loads(loc["_extra_cols_json"]))
        except Exception:
            pass
    for k, v in incoming.items():
        if k not in known_set and not k.startswith("_"):
            extra_obj[k] = v

    vals: List[Any] = []
    for c in local_cols:
        if c == "_extra_cols_json":
            vals.append(json.dumps(extra_obj, sort_keys=True) if extra_obj else "{}")
            continue
        if is_action_item and c == "substeps_json":
            if "substeps_json" in incoming and incoming["substeps_json"] is not None:
                vals.append(
                    lm.merge_substeps_lww(loc.get("substeps_json") or "[]", incoming["substeps_json"])
                    if loc else json.dumps(lm.normalize_substeps(incoming["substeps_json"]))
                )
            else:
                vals.append(loc["substeps_json"] if (loc and "substeps_json" in loc) else "[]")
            continue
        if is_action_item and c == "owner":
            inc_owner = str(incoming.get("owner") or "").strip()
            if "execution_lane" not in incoming and inc_owner.lower() == "mischa":
                vals.append(loc["owner"] if (loc and loc.get("owner")) else "auto")
                continue
        if is_action_item and c == "automation_hint":
            inc_h = str(incoming.get("automation_hint") or "").strip()
            if not inc_h and loc and loc.get("automation_hint"):
                vals.append(loc["automation_hint"])
                continue
        if is_action_item and c == "auto_detected":
            # A row that holds a sender's words on one machine holds them everywhere.
            vals.append(1 if incoming.get(c) or (loc and loc.get(c)) else 0)
            continue
        if c in incoming and (incoming[c] is not None or c == "amount_usd"):
            vals.append(incoming[c])
        elif loc is not None and c in loc:
            vals.append(loc[c])
        else:
            vals.append(col_defaults.get(c))

    placeholders = ", ".join("?" for _ in local_cols)
    update_cols = [c for c in local_cols if c not in ("slug", "created_at")]
    update_sql = ", ".join(f"{c}=excluded.{c}" for c in update_cols)
    conn.execute(
        f"INSERT INTO {table}({', '.join(local_cols)}) VALUES({placeholders}) "
        f"ON CONFLICT(slug) DO UPDATE SET {update_sql}",
        vals,
    )
    return True


def merge_bundle(conn: sqlite3.Connection, remote: Dict[str, Any], data_dir: Optional[Path] = None) -> Dict[str, int]:
    dd = _resolve_data_dir(conn, data_dir)
    lm.migrate_db(conn, dd)
    _ensure_tombstones(conn)
    pm.ensure_privacy_schema(conn, dd)
    counts = {"actions_merged": 0, "vault_merged": 0, "corr_merged": 0, "events_merged": 0, "runs_merged": 0, "cleaner_merged": 0, "finance_merged": 0, "privacy_merged": 0, "tombstones_applied": 0}
    remote_host = (remote.get("host") or "remote").strip() or "remote"

    # Merge incoming tombstones first (with normalized ISO timestamps so space-vs-T never breaks comparison)
    for tb in remote.get("sync_tombstones") or []:
        et, ek = tb.get("entity_type"), tb.get("entity_key")
        dat = lm.normalize_utc_iso(tb.get("deleted_at")) or (tb.get("deleted_at") or lm.utc_now_iso())
        if not et or not ek:
            continue
        loc_tb = conn.execute(
            "SELECT deleted_at FROM sync_tombstones WHERE entity_type = ? AND entity_key = ?",
            (et, ek),
        ).fetchone()
        if not loc_tb or _ts_gt(dat, loc_tb["deleted_at"]):
            conn.execute(
                """
                INSERT INTO sync_tombstones(entity_type, entity_key, deleted_at) VALUES(?, ?, ?)
                ON CONFLICT(entity_type, entity_key) DO UPDATE SET deleted_at = excluded.deleted_at
                """,
                (et, ek, dat),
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

    act_cols, act_defaults = _table_col_meta(conn, "action_items")
    for a in remote.get("action_items") or []:
        slug = a.get("slug")
        if not slug or _is_tombstoned("action_item", slug, a.get("updated_at")):
            continue
        loc = conn.execute("SELECT * FROM action_items WHERE slug = ?", (slug,)).fetchone()
        if _merge_dynamic_entity_row(conn, "action_items", act_cols, act_defaults, a, loc, is_action_item=True):
            counts["actions_merged"] += 1

    obl_cols, obl_defaults = _table_col_meta(conn, "obligations_and_accounts")
    for v in remote.get("obligations_and_accounts") or []:
        slug = v.get("slug")
        if not slug or _is_tombstoned("obligation", slug, v.get("updated_at")):
            continue
        loc = conn.execute("SELECT * FROM obligations_and_accounts WHERE slug = ?", (slug,)).fetchone()
        if _merge_dynamic_entity_row(conn, "obligations_and_accounts", obl_cols, obl_defaults, v, loc, is_action_item=False):
            counts["vault_merged"] += 1

    for c in remote.get("correspondence_index") or []:
        src, eid = c.get("source"), c.get("external_id")
        if not src or not eid:
            continue
        loc = conn.execute(
            "SELECT updated_at FROM correspondence_index WHERE source = ? AND external_id = ?",
            (src, eid),
        ).fetchone()
        if not loc or _ts_gt(c.get("updated_at"), loc["updated_at"]):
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
        if not loc or _ts_gt(s.get("last_sync_at"), loc["last_sync_at"]):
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
                    started_at, updated_at, finished_at, origin
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, NULL, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    action_title=excluded.action_title, playbook=excluded.playbook,
                    host=excluded.host, status=excluded.status,
                    conversation_id=CASE WHEN excluded.conversation_id != '' THEN excluded.conversation_id ELSE agent_runs.conversation_id END,
                    current_step=excluded.current_step, steps_json=excluded.steps_json,
                    result_md=CASE WHEN length(excluded.result_md) = 16000 AND substr(agent_runs.result_md, 1, 16000) = excluded.result_md
                        THEN agent_runs.result_md ELSE excluded.result_md END,
                    handoff_md=excluded.handoff_md,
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
                    r.get("origin") or "peer",  # older peers do not say who started the run, so do not claim the user did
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
        if not loc or _ts_gt(cc.get("updated_at"), loc["updated_at"]):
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
        elif _ts_gt(it.get("actioned_at"), loc["actioned_at"]):
            conn.execute(
                "UPDATE cleanup_items SET status = ?, actioned_at = ? WHERE id = ?",
                (it.get("status", "archived"), it.get("actioned_at", ""), loc["id"]),
            )
            counts["cleaner_merged"] += 1

    # Non-secret Life OS Money Manager tables (Plaid access_tokens NEVER leave plaid_secrets.json)
    # Disconnecting a bank removes all its rows; a tombstoned item_id keeps a peer from sending them back.
    gone_items = {ek for (et, ek) in tomb_map if et == "fin_item"}
    if gone_items:
        for table in FIN_ITEM_TABLES:
            for iid in gone_items:
                conn.execute(f"DELETE FROM {table} WHERE item_id = ?", (iid,))
            remote[table] = [r for r in remote.get(table) or [] if r.get("item_id") not in gone_items]

    for fi in remote.get("fin_items") or []:
        iid = fi.get("item_id")
        if not iid:
            continue
        loc = conn.execute("SELECT updated_at FROM fin_items WHERE item_id = ?", (iid,)).fetchone()
        if not loc or _ts_gt(fi.get("updated_at"), loc["updated_at"]):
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
        if not loc or _ts_gt(fs.get("updated_at"), loc["updated_at"]):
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
        if not loc or _ts_gt(fit.get("updated_at"), loc["updated_at"]):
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

    if remote.get("privacy"):
        counts["privacy_merged"] = _merge_privacy_bundle(conn, dd, remote["privacy"], tomb_map=tomb_map)

    # Apply tombstones locally using normalized _ts_gt checks (immune to space-vs-T lexical drift)
    def _delete_if_not_newer(table: str, key_cols: Tuple[str, ...], key_vals: Tuple[str, ...], ts_col: str, deleted_at: str) -> int:
        where_sql = " AND ".join(f"{k} = ?" for k in key_cols)
        row = conn.execute(f"SELECT {ts_col} FROM {table} WHERE {where_sql}", key_vals).fetchone()
        if not row or _ts_gt(row[ts_col], deleted_at):
            return 0
        cur_d = conn.execute(f"DELETE FROM {table} WHERE {where_sql}", key_vals)
        return cur_d.rowcount if cur_d.rowcount > 0 else 0

    for (et, ek), dat in tomb_map.items():
        deleted_n = 0
        if et == "fin_account":
            deleted_n = _delete_if_not_newer("fin_accounts", ("account_id",), (ek,), "updated_at", dat)
        elif et == "fin_budget":
            deleted_n = _delete_if_not_newer("fin_budgets", ("category",), (ek,), "updated_at", dat)
        elif et == "fin_holding":
            deleted_n = _delete_if_not_newer("fin_holdings", ("holding_key",), (ek,), "updated_at", dat)
        elif et == "fin_transaction":
            deleted_n = _delete_if_not_newer("fin_transactions", ("transaction_id",), (ek,), "updated_at", dat)
        elif et == "action_item":
            deleted_n = _delete_if_not_newer("action_items", ("slug",), (ek,), "updated_at", dat)
        elif et == "obligation":
            deleted_n = _delete_if_not_newer("obligations_and_accounts", ("slug",), (ek,), "updated_at", dat)
        elif et == "cleaner_rule":
            parts = ek.split("|", 2)
            if len(parts) == 3:
                deleted_n = _delete_if_not_newer("cleaner_rules", ("rule_type", "channel", "pattern"), (parts[0], parts[1], parts[2]), "created_at", dat)
        elif et.startswith("privacy:"):
            ptable = et.split(":", 1)[1]
            pmeta = pm.PRIVACY_TABLE_KEYS.get(ptable)
            if pmeta:
                p_keys, p_ts = pmeta
                parts = ek.split("|", len(p_keys) - 1) if len(p_keys) > 1 else [ek]
                if len(parts) == len(p_keys):
                    deleted_n = _delete_if_not_newer(ptable, p_keys, tuple(parts), p_ts, dat)
        if deleted_n > 0:
            counts["tombstones_applied"] += deleted_n

    conn.commit()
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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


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
    # No redirects: urllib would re-send the mesh token to the new host
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _tailscale_peer_online_map() -> Dict[str, bool]:
    """Return {host_or_ip_lower: online_bool} from local tailscaled with zero network packets.
    Fails open ({}) if tailscaled is unavailable."""
    raw = ""
    sock_path = "/run/tailscale/tailscaled.sock"
    if os.path.exists(sock_path):
        try:
            class _UnixHTTP(http.client.HTTPConnection):
                def connect(self) -> None:
                    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.sock.settimeout(1.0)
                    self.sock.connect(sock_path)
            conn = _UnixHTTP("local-tailscaled.sock", timeout=1.0)
            conn.request("GET", "/localapi/v0/status")
            resp = conn.getresponse()
            if resp.status == 200:
                raw = resp.read().decode("utf-8", errors="ignore")
            conn.close()
        except Exception:
            raw = ""
    if not raw:
        try:
            p = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=2.0)
            if p.returncode == 0:
                raw = p.stdout
        except Exception:
            return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    out: Dict[str, bool] = {}
    for peer in (data.get("Peer") or {}).values():
        if not isinstance(peer, dict):
            continue
        online = bool(peer.get("Online", False))
        dn = str(peer.get("DNSName") or "").strip().rstrip(".").lower()
        hn = str(peer.get("HostName") or "").strip().lower()
        if dn:
            out[dn] = online
        if hn:
            out[hn] = online
        for ip in peer.get("TailscaleIPs") or []:
            ips = str(ip).strip().lower()
            if ips:
                out[ips] = online
    return out


def _is_peer_offline_in_tailscale(ts_map: Dict[str, bool], peer_url: str, peer_info: Dict[str, Any]) -> bool:
    if not ts_map:
        return False
    checks: List[str] = []
    try:
        host = (urllib.parse.urlparse(peer_url).hostname or "").strip().rstrip(".").lower()
        if host:
            checks.append(host)
    except Exception:
        pass
    for k in ("tailscale_dns", "tailscale_ip"):
        v = str(peer_info.get(k) or "").strip().rstrip(".").lower()
        if v:
            checks.append(v)
    for key in checks:
        if key in ts_map:
            return not ts_map[key]
    return False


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
    ts_online_map = _tailscale_peer_online_map()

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
            remote_py = peer_info.get("python") or ("python" if is_remote_win else "python3")
            remote_script = f"{remote_plugins}{sep}life-os{sep}scripts{sep}life_sync.py"
            # Named after this machine, so two machines syncing with the same hub do not take each other's files.
            me = re.sub(r"[^A-Za-z0-9_-]+", "-", self_peer)
            remote_tmp = f"{remote_cortex}{sep}.life_sync_in-{me}.json"
            remote_out = f"{remote_cortex}{sep}.life_sync_out-{me}.json"

            if _is_peer_offline_in_tailscale(ts_online_map, peer_url, peer_info):
                per_peer_results.append({"ok": False, "peer": target_name, "sleeping": True, "error": f"{target_name}: tailscale_offline"})
                continue

            alive, probe_err = _probe_peer_reachable(peer_url, timeout=3.0)
            if not alive:
                per_peer_results.append({"ok": False, "peer": target_name, "sleeping": True, "error": f"{target_name}: {probe_err}"})
                continue

            try:
                local_bundle = export_bundle(conn, data_dir)
                write_res = _mesh_call(
                    peer_url,
                    token,
                    "/v1/file/write",
                    {"path": remote_tmp, "content": _pack_wire_bundle(local_bundle)},
                    self_peer=self_peer,
                    timeout=req_timeout,
                )
                if not write_res.get("ok"):
                    per_peer_results.append({"ok": False, "peer": target_name, "error": f"Peer refused the bundle: {write_res.get('error') or write_res}"[:400]})
                    continue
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
        if ns.merge_from and not Path(ns.merge_from).exists():
            print(json.dumps({"ok": False, "error": f"No bundle to merge at {ns.merge_from}"}))
            sys.exit(1)
        conn = lm.init_db(data_dir)
        res: Dict[str, Any] = {"ok": True}
        if ns.merge_from:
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
