#!/usr/bin/env python3
"""
Bidirectional, lossless CRDT-style Life OS Sync across Antigravity peers.
Merges action_items, obligations_and_accounts, correspondence_index (recent/high-signal +
manual triage states), agent_runs, cleaner config/rules/runs/items and ingestion sync_state
(timestamp winner), plus the append-only action_events and briefing_snapshots histories
(deduplicated on their content), over authenticated Tailscale Peer Mesh HTTPS (:8443).
Incremental: only rows changed since the last exchange with a peer travel (see export_bundle).
100% Python 3 stdlib; idempotent & timestamp-winner safe.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import gzip
import http.client
import json
import os
import shlex
import sqlite3
import ssl
import sys
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_mcp as lm
from mesh_peer_policy import find_mesh_credential, mesh_peer_url_error, pick_desktop_peer
from private_files import write_private_bytes, write_private_text

MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"


SYNC_PROTO = 2  # 1 = legacy full JSON bundle; 2 = per-table deltas, gzip transport, remote self-cleanup
DAEMON_MAX_FILE_BYTES = 5 * 1024 * 1024  # peer_daemon.MAX_FILE_BYTES: larger writes/reads are refused
DELTA_OVERLAP_S = 120  # re-send rows this close to the mark (writes committing while the export ran)
STALE_TEMP_S = 15 * 60  # proto-2 peers delete leftover sync temp files older than this
LEGACY_REPROBE_S = 24 * 3600  # how long to remember that a peer only speaks the legacy protocol


def _full_resync_seconds() -> float:
    """A full (non-delta) exchange still runs periodically as a safety net for rows a delta can miss
    (for example rows relayed from a third peer with old timestamps). LIFE_OS_PEER_FULL_SYNC_HOURS, default 24."""
    try:
        return max(float(os.environ.get("LIFE_OS_PEER_FULL_SYNC_HOURS", "24")), 0.0) * 3600
    except ValueError:
        return 24 * 3600.0


def _n(col: str) -> str:
    """SQL expression normalising an ISO or SQLite timestamp column to 'YYYY-MM-DD HH:MM:SS' so marks compare
    correctly across both formats ('T' sorts after ' ', so raw strings of mixed format do not compare)."""
    return f"replace(substr(COALESCE({col}, ''), 1, 19), 'T', ' ')"


def _norm_ts(val: Any) -> str:
    return str(val or "").strip()[:19].replace("T", " ")


def _ts_minus(mark: str, seconds: float) -> Optional[str]:
    """Lower bound for a delta query, or None (meaning: export that table in full) when the mark is unusable."""
    try:
        dt = datetime.strptime(_norm_ts(mark), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return (dt - timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


# key -> (select list, FROM table, base filter, change expression, full-export tail, row cap)
# The change expression is what the per-table high-water mark tracks. Full exports keep the historic
# ordering and caps; delta exports take the oldest changes first so a capped delta resumes where it stopped.
_EXPORT_SPECS: Dict[str, Any] = {
    "action_items": ("*", "action_items", "", _n("updated_at"), "", -1),
    "obligations_and_accounts": ("*", "obligations_and_accounts", "", _n("updated_at"), "", -1),
    "correspondence_index": (
        """source, external_id, thread_id, timestamp, sender_or_owner, recipients,
           title_or_subject, substr(snippet_or_body, 1, 1800) AS snippet_or_body,
           labels_or_path, url, mime_type, importance_score, category,
           triage_status, linked_action_slug,
           CASE WHEN length(raw_meta_json) > 16000 THEN '{}' ELSE raw_meta_json END AS raw_meta_json,
           ingested_at, updated_at""",
        "correspondence_index",
        "category != 'noise' OR triage_status IN ('new', 'linked', 'ignored')",
        _n("updated_at"),
        "ORDER BY timestamp DESC",
        2500,
    ),
    "action_events": ("action_slug, event_type, detail, created_at", "action_events", "", _n("created_at"), "ORDER BY id DESC", 400),
    "agent_runs": (
        """run_id, action_slug, action_title, playbook, execution_mode, host,
           status, conversation_id, current_step, steps_json,
           substr(result_md, 1, 16000) AS result_md,
           substr(handoff_md, 1, 3000) AS handoff_md,
           error, duration_ms, tokens_total, started_at, updated_at, finished_at""",
        "agent_runs",
        "",
        _n("updated_at"),
        "ORDER BY started_at DESC",
        60,
    ),
    "briefing_snapshots": ("generated_at, host, summary_md, metrics_json", "briefing_snapshots", "", _n("generated_at"), "ORDER BY id DESC", 10),
    "cleaner_config": ("*", "cleaner_config", "", _n("updated_at"), "", -1),
    "cleaner_rules": ("rule_type, channel, pattern, note, created_at", "cleaner_rules", "", _n("created_at"), "", -1),
    "cleanup_runs": ("*", "cleanup_runs", "", f"MAX({_n('started_at')}, {_n('finished_at')})", "ORDER BY started_at DESC", 40),
    "cleanup_items": (
        "clean_id, channel, external_id, thread_id, sender, subject, preview, timestamp, url, verdict, bucket, confidence, reason, status, actioned_at",
        "cleanup_items",
        "",
        # Items are often written before they are actioned, so they also travel with their (changed) run.
        f"MAX({_n('actioned_at')}, COALESCE((SELECT MAX({_n('r.started_at')}, {_n('r.finished_at')}) FROM cleanup_runs r WHERE r.clean_id = cleanup_items.clean_id), ''))",
        "ORDER BY id DESC",
        250,
    ),
    # The peer_sync row describes this host's own exchange; receivers skip it, so it is not shipped.
    "sync_state": ("*", "sync_state", "source != 'peer_sync'", _n("last_sync_at"), "", -1),
}


SYNC_EXCLUDE_ENV = "LIFE_OS_SYNC_EXCLUDE"


def sync_excluded_tables() -> set:
    """Tables this machine keeps to itself: neither exported to peers nor accepted from them.

    LIFE_OS_SYNC_EXCLUDE is a comma list of _EXPORT_SPECS keys, e.g. "correspondence_index,obligations_and_accounts"
    to replicate only to-dos and agent state. Default: nothing excluded (the historic behaviour).
    """
    raw = os.environ.get(SYNC_EXCLUDE_ENV, "")
    return {t.strip() for t in raw.split(",") if t.strip() in _EXPORT_SPECS}


def bundle_row_count(bundle: Dict[str, Any]) -> int:
    return sum(len(bundle.get(k) or []) for k in _EXPORT_SPECS)


def export_bundle(conn: sqlite3.Connection, since: Optional[Dict[str, str]] = None, overlap_s: Optional[float] = None) -> Dict[str, Any]:
    """Export the syncable tables.

    since=None exports everything (the legacy bundle). With a {table: high-water mark} dict, a table that has a
    mark only exports rows changed after (mark - overlap_s); a table without a mark is exported in full.
    "high_water" carries the per-table mark the receiver stores and hands back for the next delta. Old peers
    ignore the extra keys and merge the lists as before.
    """
    overlap_s = DELTA_OVERLAP_S if overlap_s is None else overlap_s
    exported_at = lm.utc_now_iso()
    # Marks are this exporter's clock at export time, the same clock that stamps its own writes, so a row
    # written later always sorts after the mark. Only a delta cut short by its row cap marks the newest row
    # it actually included, so the next delta resumes there.
    now_mark = _norm_ts(exported_at)
    bundle: Dict[str, Any] = {"host": lm.hostname_id(), "exported_at": exported_at, "proto": SYNC_PROTO, "delta": since is not None}
    high_water: Dict[str, str] = {}
    truncated: List[str] = []
    excluded = sync_excluded_tables()
    for key, (cols, table, where, chg, full_tail, cap) in _EXPORT_SPECS.items():
        if key in excluded:
            bundle[key] = []
            high_water[key] = now_mark
            continue
        bound = _ts_minus(since[key], overlap_s) if since and since.get(key) else None
        if bound is None:
            sql = f"SELECT {cols}, {chg} AS _chg FROM {table}" + (f" WHERE {where}" if where else "") + f" {full_tail} LIMIT {cap}"
            params: tuple = ()
        else:
            sql = f"SELECT {cols}, {chg} AS _chg FROM {table} WHERE {chg} > ?" + (f" AND ({where})" if where else "") + f" ORDER BY _chg ASC LIMIT {cap}"
            params = (bound,)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        marks = [str(r.pop("_chg") or "") for r in rows]
        bundle[key] = rows
        if bound is not None and cap > 0 and len(rows) >= cap:
            truncated.append(key)
            high_water[key] = max(marks)
        else:
            high_water[key] = now_mark
    bundle["high_water"] = high_water
    if truncated:
        bundle["truncated"] = truncated
    return bundle


def _masked_meta_json(raw: Any) -> str:
    """A peer's raw_meta_json with one-time codes masked (peers on older versions send them unmasked)."""
    if not isinstance(raw, str):
        raw = json.dumps(raw if raw is not None else {}, default=str)
    try:
        return json.dumps(lm.mask_otp_codes(json.loads(raw)), ensure_ascii=False, default=str)
    except ValueError:
        return lm.mask_otp_text(raw)


def merge_bundle(conn: sqlite3.Connection, remote: Dict[str, Any]) -> Dict[str, int]:
    counts = {"actions_merged": 0, "vault_merged": 0, "corr_merged": 0, "events_merged": 0, "briefings_merged": 0, "runs_merged": 0, "cleaner_merged": 0}
    excluded = sync_excluded_tables()
    if excluded:
        remote = {k: v for k, v in remote.items() if k not in excluded}

    for a in remote.get("action_items") or []:
        slug = a.get("slug")
        if not slug:
            continue
        loc = conn.execute("SELECT updated_at FROM action_items WHERE slug = ?", (slug,)).fetchone()
        if not loc or (a.get("updated_at") or "") > (loc["updated_at"] or ""):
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
                    slug, a.get("title", ""), a.get("domain", "work_projects"), a.get("priority", "P1"),
                    a.get("status", "open"), a.get("due_date", ""), a.get("amount_usd"),
                    a.get("summary", ""), a.get("next_step", ""), a.get("source_refs", "[]"),
                    a.get("owner", "user"), a.get("tags", ""), int(a.get("auto_detected") or 0),
                    a.get("snooze_until", ""), a.get("created_at") or lm.utc_now_iso(),
                    a.get("updated_at") or lm.utc_now_iso(), a.get("completed_at", ""),
                ),
            )
            counts["actions_merged"] += 1

    for v in remote.get("obligations_and_accounts") or []:
        slug = v.get("slug")
        if not slug:
            continue
        loc = conn.execute("SELECT updated_at FROM obligations_and_accounts WHERE slug = ?", (slug,)).fetchone()
        if not loc or (v.get("updated_at") or "") > (loc["updated_at"] or ""):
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
                    lm.mask_otp_text(c.get("title_or_subject", "")), lm.mask_otp_text(c.get("snippet_or_body", "")),
                    c.get("labels_or_path", ""), c.get("url", ""), c.get("mime_type", ""),
                    int(c.get("importance_score") or 0), c.get("category", "reference_doc"),
                    c.get("triage_status", "triaged"), c.get("linked_action_slug", ""),
                    _masked_meta_json(c.get("raw_meta_json", "{}")), c.get("ingested_at") or lm.utc_now_iso(),
                    c.get("updated_at") or lm.utc_now_iso(),
                ),
            )
            counts["corr_merged"] += 1

    # Append-only history: a row is the same event on every peer when all of its fields match.
    for ev in remote.get("action_events") or []:
        slug, etype, created = ev.get("action_slug"), ev.get("event_type"), ev.get("created_at")
        if not slug or not etype or not created:
            continue
        detail = ev.get("detail") or ""
        if conn.execute(
            "SELECT 1 FROM action_events WHERE action_slug = ? AND event_type = ? AND created_at = ? AND detail = ? LIMIT 1",
            (slug, etype, created, detail),
        ).fetchone():
            continue
        conn.execute(
            "INSERT INTO action_events(action_slug, event_type, detail, created_at) VALUES(?, ?, ?, ?)",
            (slug, etype, detail, created),
        )
        counts["events_merged"] += 1

    for b in remote.get("briefing_snapshots") or []:
        generated = b.get("generated_at")
        if not generated:
            continue
        host = b.get("host") or ""
        if conn.execute(
            "SELECT 1 FROM briefing_snapshots WHERE generated_at = ? AND host = ? LIMIT 1", (generated, host)
        ).fetchone():
            continue
        conn.execute(
            "INSERT INTO briefing_snapshots(generated_at, host, summary_md, metrics_json) VALUES(?, ?, ?, ?)",
            (generated, host, b.get("summary_md") or "", b.get("metrics_json") or "{}"),
        )
        counts["briefings_merged"] += 1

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
        if not loc or (r.get("updated_at") or "") > (loc["updated_at"] or ""):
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

    conn.commit()
    return counts


_CONN_POOL: Dict[str, http.client.HTTPConnection] = {}
_IDEMPOTENT_ENDPOINTS = ("/v1/file/read", "/v1/file/write")


def _close_mesh_connections() -> None:
    for c in list(_CONN_POOL.values()):
        try:
            c.close()
        except Exception:
            pass
    _CONN_POOL.clear()


def _mesh_call(peer_url: str, token: str, endpoint: str, payload: Dict[str, Any], self_peer: str = "", timeout: int = 45) -> Dict[str, Any]:
    """POST one mesh-daemon call. Calls of one sync share a keep-alive connection (one TLS handshake per sync);
    _close_mesh_connections() ends it. With a proxy configured for the peer, urllib is used as before."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "X-Mesh-Client": "life-os-sync",
    }
    if self_peer:
        headers["X-Mesh-From"] = self_peer
    url_err = mesh_peer_url_error(peer_url)
    if url_err:
        raise ValueError(f"Refusing to send the mesh token to {peer_url}: {url_err}")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    parts = urllib.parse.urlsplit(peer_url.rstrip("/"))
    host = parts.hostname or ""
    proxied = bool(urllib.request.getproxies().get(parts.scheme)) and not urllib.request.proxy_bypass(host)
    if proxied or parts.scheme not in ("http", "https"):
        req = urllib.request.Request(f"{peer_url.rstrip('/')}{endpoint}", data=body, headers=headers, method="POST")
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    pool_key = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/") + endpoint
    for attempt in (0, 1):
        conn = _CONN_POOL.get(pool_key)
        reused = conn is not None
        if conn is None:
            if parts.scheme == "https":
                conn = http.client.HTTPSConnection(host, parts.port, timeout=timeout, context=ssl.create_default_context())
            else:
                conn = http.client.HTTPConnection(host, parts.port, timeout=timeout)
            _CONN_POOL[pool_key] = conn
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        try:
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        except (http.client.HTTPException, OSError):
            _CONN_POOL.pop(pool_key, None)
            conn.close()
            # A kept-alive connection the server already closed fails on first use. Only file reads/writes
            # are retried on a fresh connection: an exec may have run, so it is never replayed.
            if reused and attempt == 0 and endpoint in _IDEMPOTENT_ENDPOINTS:
                continue
            raise
        if resp.will_close:
            _CONN_POOL.pop(pool_key, None)
            conn.close()
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status} from {endpoint}: {raw[:300].decode('utf-8', errors='replace')}")
        return json.loads(raw.decode("utf-8", errors="replace"))
    raise RuntimeError(f"mesh call to {endpoint} failed")


def _encode_payload(bundle: Dict[str, Any]) -> bytes:
    return gzip.compress(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), compresslevel=6)


def _decode_payload(data: bytes) -> Dict[str, Any]:
    """Accepts gzip (proto 2) as well as the plain JSON bundles legacy peers write."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    obj = json.loads(data.decode("utf-8"))
    return obj if isinstance(obj, dict) else {}


def _encode_marks(marks: Dict[str, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(marks, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")


def _decode_marks(raw: str) -> Optional[Dict[str, str]]:
    try:
        obj = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    return {str(k): str(v) for k, v in obj.items() if k in _EXPORT_SPECS and isinstance(v, str)}


def _merge_marks(old: Dict[str, str], new: Dict[str, Any]) -> Dict[str, str]:
    out = dict(old)
    for k, v in (new or {}).items():
        if k in _EXPORT_SPECS and isinstance(v, str) and v > out.get(k, ""):
            out[k] = v
    return out


def _ensure_marks_table(conn: sqlite3.Connection) -> None:
    """Per-peer sync bookkeeping. Local only: this table is never exported to peers."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS peer_sync_marks (
            peer TEXT PRIMARY KEY,
            proto INTEGER NOT NULL DEFAULT 0,
            sent_json TEXT NOT NULL DEFAULT '{}',
            recv_json TEXT NOT NULL DEFAULT '{}',
            last_full_epoch REAL NOT NULL DEFAULT 0,
            proto_checked_epoch REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.commit()


def _load_marks(conn: sqlite3.Connection, peer: str) -> Dict[str, Any]:
    _ensure_marks_table(conn)
    row = conn.execute("SELECT * FROM peer_sync_marks WHERE peer = ?", (peer,)).fetchone()
    out: Dict[str, Any] = {"proto": 0, "sent": {}, "recv": {}, "last_full": 0.0, "proto_checked": 0.0}
    if row:
        out["proto"] = int(row["proto"] or 0)
        out["last_full"] = float(row["last_full_epoch"] or 0)
        out["proto_checked"] = float(row["proto_checked_epoch"] or 0)
        for k, col in (("sent", "sent_json"), ("recv", "recv_json")):
            try:
                val = json.loads(row[col] or "{}")
                out[k] = _merge_marks({}, val if isinstance(val, dict) else {})
            except ValueError:
                pass
    return out


def _save_marks(conn: sqlite3.Connection, peer: str, m: Dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO peer_sync_marks(peer, proto, sent_json, recv_json, last_full_epoch, proto_checked_epoch, updated_at)
        VALUES(?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(peer) DO UPDATE SET
            proto=excluded.proto, sent_json=excluded.sent_json, recv_json=excluded.recv_json,
            last_full_epoch=excluded.last_full_epoch, proto_checked_epoch=excluded.proto_checked_epoch,
            updated_at=excluded.updated_at
        """,
        (peer, int(m["proto"]), json.dumps(m["sent"]), json.dumps(m["recv"]), float(m["last_full"]), float(m["proto_checked"]), lm.utc_now_iso()),
    )
    conn.commit()


def _sweep_stale_temp(dirs: List[Path]) -> None:
    """Remove sync temp files an initiator left behind (for example when its cleanup call failed)."""
    cutoff = time.time() - STALE_TEMP_S
    for d in {p.resolve() for p in dirs if p}:
        try:
            for f in list(d.glob(".life_sync_in_*.json")) + list(d.glob(".life_sync_out_*.json")):
                try:
                    if f.stat().st_mtime < cutoff:
                        f.unlink()
                except OSError:
                    pass
        except OSError:
            pass


def _last_json_line(text: str) -> Dict[str, Any]:
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                return obj if isinstance(obj, dict) else {}
            except ValueError:
                continue
    return {}


def _is_legacy_rejection(exec_res: Dict[str, Any]) -> bool:
    """An old life_sync.py rejects the proto-2 flags through argparse (exit 2, 'unrecognized arguments')."""
    return int(exec_res.get("returncode", 0) or 0) == 2 and "unrecognized arguments" in str(exec_res.get("stderr") or "")


def _require_ok(res: Any, what: str) -> Dict[str, Any]:
    """The mesh daemon answers HTTP 200 with {"ok": false} for refused file operations (for example a
    payload over its 5 MiB cap), so a 200 status alone never means the operation happened."""
    if not isinstance(res, dict) or not res.get("ok"):
        detail = res.get("error") if isinstance(res, dict) else res
        raise RuntimeError(f"{what} failed: {str(detail or res)[:300]}")
    return res


def _record_peer_sync(conn: sqlite3.Connection, peer: str, self_peer: str, merged: int, error: str = "") -> None:
    """Persist the outcome in sync_state so the dashboard shows failures instead of the last success."""
    conn.execute(
        """
        INSERT INTO sync_state(source, cursor, total_ingested, last_delta_count, last_status, last_error, last_sync_at, host)
        VALUES('peer_sync', ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
            cursor=excluded.cursor, total_ingested=excluded.total_ingested,
            last_delta_count=excluded.last_delta_count, last_status=excluded.last_status,
            last_error=excluded.last_error, last_sync_at=excluded.last_sync_at, host=excluded.host
        """,
        (peer, merged, merged, "error" if error else "ok", error[:400], lm.utc_now_iso(), self_peer),
    )
    conn.commit()


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _remote_home_dir(peer_info: Dict[str, Any], remote_os: str) -> str:
    remote_user = (peer_info.get("user") or "").strip() or getpass.getuser()
    if remote_os == "windows":
        return rf"C:\Users\{remote_user}"
    if remote_os == "darwin":
        return f"/Users/{remote_user}"
    return f"/home/{remote_user}"


def sync_with_peer(data_dir: Path, target_peer: Optional[str] = None, full: bool = False) -> Dict[str, Any]:
    conn = lm.init_db(data_dir)
    # This machine's scoped client key (client_key / PEER_MESH_KEY) or the shared mesh token.
    token, _source = find_mesh_credential(TOKEN_FILE)
    if not PEERS_FILE.exists() or not token:
        conn.close()
        return {"ok": False, "error": "Tailscale Peer Mesh not configured (~/.config/antigravity-mesh)"}

    peers_cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    self_peer = (peers_cfg.get("self") or lm.hostname_id()).strip()
    preferred = (target_peer or os.environ.get("LIFE_OS_PEER") or "").strip()
    try:
        # Exact peer names only; only darwin/windows/linux daemons, preferring `"life_os": true`.
        target_name, peer_info = pick_desktop_peer(dict(peers_cfg, self=self_peer), preferred, role="life_os")
    except ValueError as exc:
        conn.close()
        return {"ok": False, "error": f"Cannot sync: {exc}"}
    if not peer_info:
        conn.close()
        return {"ok": False, "error": f"No remote desktop peer with an https Tailscale url configured in {PEERS_FILE}"}

    peer_url = str(peer_info["url"]).rstrip("/")
    remote_os = (peer_info.get("os") or "").strip().lower()
    is_remote_win = remote_os == "windows"
    sep = "\\" if is_remote_win else "/"
    remote_home = _remote_home_dir(peer_info, remote_os)
    remote_cortex = (peer_info.get("cortex_dir") or f"{remote_home}{sep}.gemini{sep}cortex").rstrip("/\\")
    remote_plugins = (peer_info.get("plugins_dir") or f"{remote_home}{sep}.gemini{sep}config{sep}plugins").rstrip("/\\")
    remote_py = (peer_info.get("python") or "").strip() or ("python" if is_remote_win else "python3")
    remote_script = f"{remote_plugins}{sep}life-os{sep}scripts{sep}life_sync.py"

    tag = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
    remote_tmp = f"{remote_cortex}{sep}.life_sync_in_{tag}.json"
    remote_out = f"{remote_cortex}{sep}.life_sync_out_{tag}.json"

    def _remote_cmd(args: List[str]) -> str:
        if is_remote_win:
            return " ".join([f"& {_ps_quote(remote_py)}", "-X", "utf8", _ps_quote(remote_script)] + [_ps_quote(a) for a in args])
        return " ".join([shlex.quote(remote_py), "-X", "utf8", shlex.quote(remote_script)] + [shlex.quote(a) for a in args])

    def _call(endpoint: str, payload: Dict[str, Any], timeout: int) -> Dict[str, Any]:
        return _mesh_call(peer_url, token, endpoint, payload, self_peer=self_peer, timeout=timeout)

    def _stage(data: Dict[str, Any], what: str) -> None:
        _require_ok(_call("/v1/file/write", dict(data, path=remote_tmp), 45), f"Staging the local {what} on {target_name}")

    now = time.time()
    marks = _load_marks(conn, target_name)
    do_full = full or marks["last_full"] <= 0 or (now - marks["last_full"]) >= _full_resync_seconds()
    use_legacy = marks["proto"] == 1 and (now - marks["proto_checked"]) < LEGACY_REPROBE_S
    probed = not use_legacy  # this run offers proto 2 and learns what the peer speaks
    need_cleanup = True

    try:
        # 1. Only rows changed since the last exchange with this peer travel (everything on a full resync).
        local_bundle = export_bundle(conn, since=None if do_full else marks["sent"])
        local_rows = bundle_row_count(local_bundle)
        exec_res: Dict[str, Any] = {}
        remote_bundle: Dict[str, Any] = {}
        proto_used = SYNC_PROTO

        if not use_legacy:
            # Proto 2: gzip bundle via the write endpoint's base64 field (skipped when nothing changed), then one
            # exec that merges, deletes its input and exports the peer's own delta (no file when it is empty).
            staged = False
            if local_rows:
                payload = _encode_payload(local_bundle)
                if len(payload) > DAEMON_MAX_FILE_BYTES:
                    raise RuntimeError(f"Compressed bundle is {len(payload)} bytes, over the peer daemon's {DAEMON_MAX_FILE_BYTES}-byte file limit")
                _stage({"base64": base64.b64encode(payload).decode("ascii")}, "bundle")
                staged = True
            args = ["--data-dir", remote_cortex, "--sync-proto", str(SYNC_PROTO), "--export-to", remote_out]
            if staged:
                args += ["--merge-from", remote_tmp]
            if not do_full:
                args += ["--since", _encode_marks(marks["recv"])]
            exec_res = _call("/v1/exec", {"command": _remote_cmd(args), "timeout": 40}, 50)
            if _is_legacy_rejection(exec_res):
                use_legacy = True
            else:
                if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
                    raise RuntimeError(f"Remote merge failed on {target_name}: {(exec_res.get('stderr') or exec_res.get('stdout') or str(exec_res))[:400]}")
                info = _last_json_line(exec_res.get("stdout") or "")
                if info.get("exported"):
                    read_res = _require_ok(
                        _call("/v1/file/read", {"path": remote_out, "base64": True}, 45),
                        f"Reading the merged bundle from {target_name}",
                    )
                    remote_bundle = _decode_payload(base64.b64decode(read_res.get("base64") or ""))
                # The peer already removed its input; only an exported output file still needs the cleanup call.
                need_cleanup = bool(info.get("exported"))

        if use_legacy:
            # Peer still runs the legacy script: plain JSON in, full plain JSON bundle back, explicit cleanup.
            proto_used = 1
            args = ["--data-dir", remote_cortex, "--export-to", remote_out]
            if local_rows:
                _stage({"content": json.dumps(local_bundle, ensure_ascii=False)}, "bundle")
                args += ["--merge-from", remote_tmp]
            exec_res = _call("/v1/exec", {"command": _remote_cmd(args), "timeout": 40}, 50)
            if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
                raise RuntimeError(f"Remote merge failed on {target_name}: {(exec_res.get('stderr') or exec_res.get('stdout') or str(exec_res))[:400]}")
            read_res = _require_ok(
                _call("/v1/file/read", {"path": remote_out}, 45),
                f"Reading the merged bundle from {target_name}",
            )
            remote_bundle = json.loads(read_res.get("content") or "{}")

        # 2. Merge what came back, then advance the per-peer marks only after both directions succeeded.
        local_counts = merge_bundle(conn, remote_bundle)
        marks["sent"] = _merge_marks(marks["sent"], local_bundle.get("high_water") or {})
        marks["recv"] = _merge_marks(marks["recv"], remote_bundle.get("high_water") or {})
        if probed:
            marks["proto_checked"] = now
        marks["proto"] = proto_used
        if do_full:
            marks["last_full"] = now
        _save_marks(conn, target_name, marks)

        _record_peer_sync(conn, target_name, self_peer, sum(local_counts.values()))
        return {
            "ok": True,
            "local_host": self_peer,
            "peer": target_name,
            "mode": "full" if do_full else "delta",
            "proto": proto_used,
            "sent_rows": local_rows,
            "received_rows": bundle_row_count(remote_bundle),
            "local_merged": local_counts,
            "peer_stdout": (exec_res.get("stdout") or "").strip()[:300],
        }
    except Exception as exc:
        try:
            conn.rollback()
            _record_peer_sync(conn, target_name, self_peer, 0, error=str(exc) or exc.__class__.__name__)
        except Exception:
            pass
        return {"ok": False, "peer": target_name, "error": str(exc)}
    finally:
        # Best-effort cleanup of remote temporary bundle files (legacy peers and failed exchanges)
        if need_cleanup:
            try:
                clean_code = "import pathlib,sys;[pathlib.Path(p).unlink(missing_ok=True) for p in sys.argv[1:]]"
                if is_remote_win:
                    clean_cmd = f"& {_ps_quote(remote_py)} -c {_ps_quote(clean_code)} {_ps_quote(remote_tmp)} {_ps_quote(remote_out)}"
                else:
                    clean_cmd = f"{shlex.quote(remote_py)} -c {shlex.quote(clean_code)} {shlex.quote(remote_tmp)} {shlex.quote(remote_out)}"
                _mesh_call(peer_url, token, "/v1/exec", {"command": clean_cmd, "timeout": 10}, self_peer=self_peer, timeout=12)
            except Exception:
                pass
        _close_mesh_connections()
        conn.close()


def _serve_peer_request(data_dir: Path, merge_from: str, export_to: str, since_raw: str) -> int:
    """Peer side of a proto-2 exchange: export our own delta, then merge the initiator's (gzip) delta and delete it.

    Exporting first keeps the initiator's just-merged rows from being echoed straight back to it; rows that
    conflict are still resolved identically on both sides by the per-row timestamp rules in merge_bundle.
    """
    conn = lm.init_db(data_dir)
    res: Dict[str, Any] = {"ok": True, "proto": SYNC_PROTO}
    try:
        _sweep_stale_temp([Path(p).parent for p in (merge_from, export_to) if p])
        in_p = Path(merge_from) if merge_from else None
        if in_p is not None and not in_p.is_file():
            print(json.dumps({"ok": False, "proto": SYNC_PROTO, "error": f"merge bundle not found: {merge_from}"}))
            return 1
        out_data = b""
        if export_to:
            since = _decode_marks(since_raw) if since_raw else None
            bundle = export_bundle(conn, since=since)
            rows = bundle_row_count(bundle)
            res.update({"mode": "full" if since is None else "delta", "rows": rows, "high_water": bundle.get("high_water") or {}, "exported": None})
            if rows:
                out_data = _encode_payload(bundle)
                if len(out_data) > DAEMON_MAX_FILE_BYTES:
                    print(json.dumps({"ok": False, "proto": SYNC_PROTO, "error": f"compressed bundle is {len(out_data)} bytes, over the {DAEMON_MAX_FILE_BYTES}-byte daemon file limit"}))
                    return 1
        if in_p is not None:
            res["merged"] = merge_bundle(conn, _decode_payload(in_p.read_bytes()))
            try:
                in_p.unlink()
            except OSError:
                pass
        if out_data:
            outp = Path(export_to)
            outp.parent.mkdir(parents=True, exist_ok=True)
            write_private_bytes(outp, out_data)  # staged snapshot of personal rows: owner-only
            res.update({"exported": str(outp), "bytes": len(out_data)})
    finally:
        conn.close()
    print(json.dumps(res))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Life OS Bidirectional Peer Sync")
    parser.add_argument("--data-dir", default=str(lm.DEFAULT_DATA_DIR))
    parser.add_argument("--peer", default="", help="Optional target peer name from peers.json")
    parser.add_argument("--merge-from", default="", help="Internal: merge JSON bundle from path")
    parser.add_argument("--export-to", default="", help="Internal: export JSON bundle to path")
    parser.add_argument("--sync-proto", type=int, default=1, help="Internal: sync protocol spoken by the initiating peer")
    parser.add_argument("--since", default="", help="Internal: base64url JSON {table: mark}; export only rows changed after them")
    parser.add_argument("--full", action="store_true", help="Force a full exchange instead of a delta")
    parser.add_argument("--json", action="store_true")
    ns = parser.parse_args()

    data_dir = lm._expand_path(ns.data_dir)
    if (ns.merge_from or ns.export_to) and ns.sync_proto >= 2:
        return _serve_peer_request(data_dir, ns.merge_from, ns.export_to, ns.since)
    if ns.merge_from or ns.export_to:
        conn = lm.init_db(data_dir)
        res: Dict[str, Any] = {"ok": True}
        try:
            if ns.merge_from:
                # A missing bundle means the initiator's upload was refused or lost: fail loudly so
                # the initiator does not record a one-way exchange as a successful sync.
                if not Path(ns.merge_from).is_file():
                    print(json.dumps({"ok": False, "error": f"merge bundle not found: {ns.merge_from}"}))
                    return 1
                remote = _decode_payload(Path(ns.merge_from).read_bytes())
                res["merged"] = merge_bundle(conn, remote)
            if ns.export_to:
                outp = Path(ns.export_to)
                outp.parent.mkdir(parents=True, exist_ok=True)
                write_private_text(outp, json.dumps(export_bundle(conn), ensure_ascii=False))
                res["exported"] = str(outp)
        finally:
            conn.close()
        print(json.dumps(res))
        return 0

    result = sync_with_peer(data_dir, target_peer=ns.peer or None, full=ns.full)
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
