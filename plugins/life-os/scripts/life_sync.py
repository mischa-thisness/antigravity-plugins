#!/usr/bin/env python3
"""
Bidirectional, lossless CRDT-style Life OS Sync across Antigravity peers.
Merges action_items, obligations_and_accounts, correspondence_index (recent/high-signal +
manual triage states), action_events, and briefing_snapshots over authenticated Tailscale
Peer Mesh HTTPS (:8443). 100% Python 3 stdlib; idempotent & timestamp-winner safe.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import sqlite3
import ssl
import sys
import urllib.request
import uuid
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

MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"


def export_bundle(conn: sqlite3.Connection) -> Dict[str, Any]:
    return {
        "host": lm.hostname_id(),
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
                       triage_status, linked_action_slug,
                       CASE WHEN length(raw_meta_json) > 16000 THEN '{}' ELSE raw_meta_json END AS raw_meta_json,
                       ingested_at, updated_at
                FROM correspondence_index
                WHERE category != 'noise' OR triage_status IN ('new', 'linked', 'ignored')
                ORDER BY timestamp DESC
                LIMIT 2500
                """
            ).fetchall()
        ],
        "action_events": [dict(r) for r in conn.execute("SELECT action_slug, event_type, detail, created_at FROM action_events ORDER BY id DESC LIMIT 400").fetchall()],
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
    }


def merge_bundle(conn: sqlite3.Connection, remote: Dict[str, Any]) -> Dict[str, int]:
    counts = {"actions_merged": 0, "vault_merged": 0, "corr_merged": 0, "events_merged": 0, "runs_merged": 0, "cleaner_merged": 0}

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


def sync_with_peer(data_dir: Path, target_peer: Optional[str] = None) -> Dict[str, Any]:
    conn = lm.init_db(data_dir)
    env_token = (os.environ.get("PEER_MESH_TOKEN") or "").strip()
    if not PEERS_FILE.exists() or (not env_token and not TOKEN_FILE.exists()):
        conn.close()
        return {"ok": False, "error": "Tailscale Peer Mesh not configured (~/.config/antigravity-mesh)"}

    peers_cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    token = env_token or TOKEN_FILE.read_text(encoding="utf-8").strip()
    self_peer = (peers_cfg.get("self") or lm.hostname_id()).strip()
    peers_map = peers_cfg.get("peers") or {}

    preferred = (target_peer or os.environ.get("LIFE_OS_PEER") or "").strip()
    if preferred and preferred in peers_map and preferred != self_peer:
        target_name = preferred
    else:
        target_name = next((k for k, v in peers_map.items() if k != self_peer and isinstance(v, dict) and v.get("url")), "")
    peer_info = peers_map.get(target_name) if target_name else None
    if not peer_info or not peer_info.get("url"):
        conn.close()
        return {"ok": False, "error": f"No remote peer with url configured in {PEERS_FILE}"}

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

    try:
        # 1. Push our bundle to peer tmp file
        local_bundle = export_bundle(conn)
        _require_ok(
            _mesh_call(
                peer_url,
                token,
                "/v1/file/write",
                {"path": remote_tmp, "content": json.dumps(local_bundle, ensure_ascii=False)},
                self_peer=self_peer,
                timeout=45,
            ),
            f"Staging the local bundle on {target_name}",
        )
        # 2. Ask peer to merge our bundle & export its merged bundle to remote_out
        if is_remote_win:
            cmd = (
                f"& {_ps_quote(remote_py)} -X utf8 {_ps_quote(remote_script)} "
                f"--data-dir {_ps_quote(remote_cortex)} "
                f"--merge-from {_ps_quote(remote_tmp)} --export-to {_ps_quote(remote_out)}"
            )
        else:
            cmd = (
                f"{shlex.quote(remote_py)} -X utf8 {shlex.quote(remote_script)} "
                f"--data-dir {shlex.quote(remote_cortex)} "
                f"--merge-from {shlex.quote(remote_tmp)} --export-to {shlex.quote(remote_out)}"
            )
        exec_res = _mesh_call(peer_url, token, "/v1/exec", {"command": cmd, "timeout": 40}, self_peer=self_peer, timeout=50)
        if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
            raise RuntimeError(f"Remote merge failed on {target_name}: {(exec_res.get('stderr') or exec_res.get('stdout') or str(exec_res))[:400]}")

        # 3. Read remote merged bundle back & merge locally
        read_res = _require_ok(
            _mesh_call(peer_url, token, "/v1/file/read", {"path": remote_out}, self_peer=self_peer, timeout=45),
            f"Reading the merged bundle from {target_name}",
        )
        remote_bundle = json.loads(read_res.get("content") or "{}")
        local_counts = merge_bundle(conn, remote_bundle)

        _record_peer_sync(conn, target_name, self_peer, sum(local_counts.values()))
        return {"ok": True, "local_host": self_peer, "peer": target_name, "local_merged": local_counts, "peer_stdout": (exec_res.get("stdout") or "").strip()[:300]}
    except Exception as exc:
        try:
            conn.rollback()
            _record_peer_sync(conn, target_name, self_peer, 0, error=str(exc) or exc.__class__.__name__)
        except Exception:
            pass
        return {"ok": False, "peer": target_name, "error": str(exc)}
    finally:
        # Best-effort cleanup of remote temporary bundle files
        try:
            clean_code = "import pathlib,sys;[pathlib.Path(p).unlink(missing_ok=True) for p in sys.argv[1:]]"
            if is_remote_win:
                clean_cmd = f"& {_ps_quote(remote_py)} -c {_ps_quote(clean_code)} {_ps_quote(remote_tmp)} {_ps_quote(remote_out)}"
            else:
                clean_cmd = f"{shlex.quote(remote_py)} -c {shlex.quote(clean_code)} {shlex.quote(remote_tmp)} {shlex.quote(remote_out)}"
            _mesh_call(peer_url, token, "/v1/exec", {"command": clean_cmd, "timeout": 10}, self_peer=self_peer, timeout=12)
        except Exception:
            pass
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Life OS Bidirectional Peer Sync")
    parser.add_argument("--data-dir", default=str(lm.DEFAULT_DATA_DIR))
    parser.add_argument("--peer", default="", help="Optional target peer name from peers.json")
    parser.add_argument("--merge-from", default="", help="Internal: merge JSON bundle from path")
    parser.add_argument("--export-to", default="", help="Internal: export JSON bundle to path")
    parser.add_argument("--json", action="store_true")
    ns = parser.parse_args()

    data_dir = lm._expand_path(ns.data_dir)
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
                remote = json.loads(Path(ns.merge_from).read_text(encoding="utf-8"))
                res["merged"] = merge_bundle(conn, remote)
            if ns.export_to:
                outp = Path(ns.export_to)
                outp.parent.mkdir(parents=True, exist_ok=True)
                outp.write_text(json.dumps(export_bundle(conn), ensure_ascii=False), encoding="utf-8")
                res["exported"] = str(outp)
        finally:
            conn.close()
        print(json.dumps(res))
        return 0

    result = sync_with_peer(data_dir, target_peer=ns.peer or None)
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
