#!/usr/bin/env python3
"""
Portable Sovereign Privacy Importer (v3.0.0 — Python 3.9+ stdlib only).

Safely imports non-secret metadata into privacy_cases.db:
  --sync-brokers      Sync 140+ broker umbrellas & reconcile statuses with ccpa_cases
  --import-1password  Metadata-only LOGIN import via op / op-bot (NEVER reads secrets!)
  --import-csv PATH   Metadata-only CSV import (Bitwarden/1Password/Browser export; ignores password cols)
  --import-gmail      Discover signup/verification accounts from Gmail (gmail readonly)
  --import-fastmail   Discover signup/verification accounts from Fastmail (JMAP)
  --import-tosdr      Enrich account_inventory & data_sharing_edges with live ToS;DR A-E grades
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import _op_helper
import privacy_mcp as pm

UA = "Antigravity-PrivacyCounsel/3.0 (+portable-local)"

SKIP_DOMAINS = {
    "gmail.com", "googlemail.com", "fastmail.com", "icloud.com", "me.com",
    "outlook.com", "hotmail.com", "yahoo.com", "proton.me", "protonmail.com",
    "mail.google.com", "accounts.google.com", "localhost", "127.0.0.1",
}

SENSITIVE_OP_CATEGORIES = {
    "SOCIAL_SECURITY_NUMBER", "DRIVER_LICENSE", "CREDIT_CARD",
    "PASSPORT", "BANK_ACCOUNT", "MEDICAL_RECORD", "IDENTITY", "CRYPTO_WALLET",
}


def norm_domain(raw: str) -> str:
    s = (raw or "").strip().lower()
    if "@" in s and "://" not in s:
        s = s.split("@", 1)[1]
    s = re.sub(r"^https?://", "", s)
    s = s.split("/")[0].split("?")[0].split(":")[0]
    s = re.sub(r"^(www|mail|email|noreply|no-reply|info|support|accounts|account|auth|login|signin|m)\.", "", s)
    return s


def root_domain(dom: str) -> str:
    parts = [p for p in dom.split(".") if p]
    if len(parts) >= 3 and parts[-2] in {"co", "com", "org", "net", "gov", "edu"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return dom


def load_profile(data_dir: Path, profile_arg: Optional[str]) -> Dict[str, Any]:
    candidates = []
    if profile_arg:
        candidates.append(Path(profile_arg))
    candidates.append(data_dir / "privacy_profile.json")
    candidates.append(PLUGIN_ROOT / "privacy_profile.json")
    for p in candidates:
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def upsert_account_non_destructive(
    conn: sqlite3.Connection,
    service_name: str,
    domain: str,
    account_email: str,
    username: str,
    source_tag: str,
    notes_hint: str = "",
) -> str:
    """Insert or enrich account_inventory without overwriting existing user decisions or statuses."""
    svc = service_name.strip()
    dom = norm_domain(domain)
    if not svc and dom:
        svc = dom.split(".")[0].capitalize()
    if not svc or (dom and dom in SKIP_DOMAINS):
        return "skipped"

    existing = None
    if dom:
        existing = conn.execute(
            "SELECT * FROM account_inventory WHERE lower(domain) = ? OR lower(service_name) = ?",
            (dom, svc.lower()),
        ).fetchone()
    if not existing:
        existing = conn.execute(
            "SELECT * FROM account_inventory WHERE lower(service_name) = ?",
            (svc.lower(),),
        ).fetchone()

    now_ts = pm.local_now_iso()
    if existing:
        old_src = [s.strip() for s in (existing["discovery_sources"] or "").split(",") if s.strip()]
        merged_src = ",".join(sorted(set(old_src + [source_tag])))
        new_dom = existing["domain"] or dom
        new_email = existing["account_email"] or account_email
        new_user = existing["username"] or username
        conn.execute(
            """
            UPDATE account_inventory
            SET domain = ?, account_email = ?, username = ?, discovery_sources = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_dom, new_email, new_user, merged_src, now_ts, existing["id"]),
        )
        return "updated"

    conn.execute(
        """
        INSERT INTO account_inventory(
            service_name, domain, account_email, username, discovery_sources,
            oauth_provider, sso_dependents, has_financial_or_tax_data,
            jdm_difficulty, jdm_delete_url, jgmd_export_url, dpo_email,
            user_decision, deletion_status, grace_period_end, deadline_45d,
            alias_to_burn, thread_id, notes, updated_at
        )
        VALUES(?, ?, ?, ?, ?, 'none', '', 0, 'unknown', '', '', '', 'unreviewed', 'not_started', '', '', '', '', ?, ?)
        """,
        (svc, dom, account_email, username, source_tag, notes_hint, now_ts),
    )
    return "inserted"


def sync_brokers(conn: sqlite3.Connection) -> Dict[str, Any]:
    inserted = pm._seed_broker_registry(conn)
    today = pm.local_today().strftime("%Y-%m-%d")
    now_ts = pm.local_now_iso()

    # Reconcile existing ccpa_cases rows into broker_registry cleanly (single preload, no N+1)
    status_map = {
        "completed": "suppressed",
        "verified_removed": "verified_removed",
        "sent": "requested",
        "acknowledged": "requested",
        "portal_required": "portal_required",
        "blocked_captcha": "blocked_captcha",
        "relisted": "relisted",
        "action_required": "listed",
        "bounced": "listed",
    }
    candidates = [
        dict(r)
        for r in conn.execute(
            "SELECT id, name, domain, parent_umbrella, status FROM broker_registry"
        ).fetchall()
    ]
    by_umbrella: Dict[str, List[Dict[str, Any]]] = {}
    for br in candidates:
        by_umbrella.setdefault(br["parent_umbrella"], []).append(br)

    ccpa_rows = conn.execute(
        "SELECT broker, status, optout_url, ticket_ref, affiliate_network, recheck_date FROM ccpa_cases"
    ).fetchall()
    reconciled = 0
    for c in ccpa_rows:
        mapped = status_map.get(c["status"])
        if not mapped:
            continue
        b_name = c["broker"].lower()
        aff = (c["affiliate_network"] or "").strip()
        ev = f"Synced from ccpa_cases ({c['status']}; {c['ticket_ref'] or 'no ticket'})"
        recheck = c["recheck_date"] or (
            pm.add_calendar_days(today, 90) if mapped in ("suppressed", "verified_removed") else ""
        )

        # Match by genuine unified umbrella only (never cascade category groupings)
        if aff and aff in pm.UNIFIED_CASCADE_UMBRELLAS:
            cur = conn.execute(
                """
                UPDATE broker_registry
                SET status = ?, last_checked = ?, next_recheck = CASE WHEN ? != '' THEN ? ELSE next_recheck END,
                    evidence_note = ?, updated_at = ?
                WHERE parent_umbrella = ? AND status = 'not_checked'
                """,
                (mapped, today, recheck, recheck, ev, now_ts, aff),
            )
            reconciled += cur.rowcount
            for member in by_umbrella.get(aff, []):
                if member["status"] == "not_checked":
                    member["status"] = mapped
            continue

        # Exact or domain match using preloaded in-memory broker list
        dom_hint = norm_domain(c["optout_url"]) if c["optout_url"] else ""
        for br in candidates:
            br_l = br["name"].lower()
            br_d = br["domain"].lower()
            if (
                br_l == b_name
                or (br_d and (br_d in b_name or (dom_hint and br_d == dom_hint)))
                or (len(br_l) >= 5 and br_l in b_name)
            ):
                if br["status"] == "not_checked" or mapped in ("suppressed", "verified_removed", "relisted"):
                    conn.execute(
                        """
                        UPDATE broker_registry
                        SET status = ?, last_checked = ?, next_recheck = CASE WHEN ? != '' THEN ? ELSE next_recheck END,
                            evidence_note = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (mapped, today, recheck, recheck, ev, now_ts, br["id"]),
                    )
                    br["status"] = mapped
                    reconciled += 1
                    umb = br["parent_umbrella"]
                    if umb in pm.UNIFIED_CASCADE_UMBRELLAS and mapped in ("suppressed", "verified_removed"):
                        cur = conn.execute(
                            "UPDATE broker_registry SET status = ?, last_checked = ?, next_recheck = ?, evidence_note = ?, updated_at = ? WHERE parent_umbrella = ? AND status = 'not_checked'",
                            (mapped, today, recheck, f"{ev} ({umb} unified umbrella cascade)", now_ts, umb),
                        )
                        reconciled += cur.rowcount
                        for sibling in by_umbrella.get(umb, []):
                            if sibling["status"] == "not_checked":
                                sibling["status"] = mapped
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM broker_registry").fetchone()[0]
    return {"inserted_new": inserted, "reconciled_from_ccpa_cases": reconciled, "total_brokers": total}


def import_1password(conn: sqlite3.Connection, op_bin: Optional[str] = None, vault: Optional[str] = None) -> Dict[str, Any]:
    """Metadata-only LOGIN import via op item list --format json. NEVER reads passwords or sensitive items."""
    op_args = ["item", "list", "--categories", "Login", "--format", "json"]
    if vault:
        op_args.extend(["--vault", vault])

    chosen_bin, proc, err = _op_helper.run_op(op_args, op_bin=op_bin, timeout=20)
    if chosen_bin is None:
        return {"status": "skipped", "reason": err or "1Password CLI not found."}
    if err is not None or proc is None:
        return {"status": "error", "bin": chosen_bin, "error": err or "1Password CLI execution failed."}
    if proc.returncode != 0:
        return {"status": "error", "bin": chosen_bin, "stderr": (proc.stderr or "").strip()[:300]}

    try:
        items = json.loads(proc.stdout or "[]")
    except Exception as exc:
        return {"status": "error", "error": f"Failed parsing JSON from {chosen_bin}: {exc}"}

    inserted = updated = skipped = 0
    for item in items:
        cat = str(item.get("category") or "").upper()
        if cat in SENSITIVE_OP_CATEGORIES or cat != "LOGIN":
            skipped += 1
            continue
        title = (item.get("title") or "").strip()
        tags = [str(t).lower() for t in (item.get("tags") or [])]
        if title.startswith("[DELETED") or "deleted" in tags:
            skipped += 1
            continue
        urls = item.get("urls") or []
        href = ""
        for u in urls:
            if u.get("primary") and u.get("href"):
                href = u["href"]
                break
        if not href and urls:
            href = urls[0].get("href", "")
        dom = norm_domain(href)
        additional = (item.get("additional_information") or "").strip()
        email = additional if "@" in additional else ""
        username = "" if "@" in additional else additional
        res = upsert_account_non_destructive(
            conn,
            service_name=title,
            domain=dom,
            account_email=email,
            username=username,
            source_tag="1password",
            notes_hint=f"1P vault={(item.get('vault') or {}).get('name', '')} id={item.get('id', '')}",
        )
        if res == "inserted":
            inserted += 1
        elif res == "updated":
            updated += 1
        else:
            skipped += 1

    conn.commit()
    return {"status": "ok", "bin": chosen_bin, "scanned": len(items), "inserted": inserted, "updated": updated, "skipped": skipped}


def import_csv(conn: sqlite3.Connection, csv_path: Path) -> Dict[str, Any]:
    """Metadata-only CSV import (Bitwarden / 1Password / Chrome / Safari exports). Ignores passwords & TOTP."""
    if not csv_path.exists():
        return {"status": "error", "error": f"CSV not found: {csv_path}"}
    inserted = updated = skipped = 0
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            lower = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            title = lower.get("name") or lower.get("title") or lower.get("service") or ""
            url = lower.get("login_uri") or lower.get("url") or lower.get("website") or lower.get("uri") or ""
            user = lower.get("login_username") or lower.get("username") or lower.get("email") or ""
            dom = norm_domain(url)
            res = upsert_account_non_destructive(
                conn,
                service_name=title or dom,
                domain=dom,
                account_email=user if "@" in user else "",
                username="" if "@" in user else user,
                source_tag="csv_import",
            )
            if res == "inserted":
                inserted += 1
            elif res == "updated":
                updated += 1
            else:
                skipped += 1
    conn.commit()
    return {"status": "ok", "file": str(csv_path), "inserted": inserted, "updated": updated, "skipped": skipped}


def _resolve_cli(preferred: Optional[str], default_name: str) -> Optional[str]:
    cand = (preferred or "").strip() or default_name
    if Path(cand).is_file():
        return str(Path(cand))
    return shutil.which(cand)


def _hydrate_gmail_message(gmail_bin: str, msg_id: str) -> Optional[Dict[str, str]]:
    try:
        p = subprocess.run(
            [gmail_bin, "readonly", "get", msg_id, "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **_op_helper.subprocess_kwargs(),
        )
        if p.returncode != 0:
            return None
        obj = json.loads(p.stdout or "{}")
        headers = {
            (h.get("name") or "").lower(): (h.get("value") or "")
            for h in ((obj.get("payload") or {}).get("headers") or [])
        }
        return {
            "id": obj.get("id") or msg_id,
            "threadId": obj.get("threadId") or "",
            "date": headers.get("date", ""),
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", ""),
            "snippet": (obj.get("snippet") or "")[:300],
        }
    except (subprocess.TimeoutExpired, OSError, Exception):
        return None


def import_gmail(conn: sqlite3.Connection, max_results: int = 50, gmail_bin: Optional[str] = None) -> Dict[str, Any]:
    chosen = _resolve_cli(gmail_bin, "gmail")
    if not chosen:
        return {"status": "skipped", "reason": f"gmail CLI ('{gmail_bin or 'gmail'}') not found in PATH."}

    query = '("welcome to" OR "verify your email" OR "confirm your account" OR "account created") -in:spam -in:trash'
    try:
        proc = subprocess.run(
            [chosen, "readonly", "search", query, "--max", str(max_results), "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            **_op_helper.subprocess_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "gmail CLI search timed out after 45s."}
    except OSError as exc:
        return {"status": "error", "error": f"Failed running gmail CLI ({chosen}): {exc}"}
    if proc.returncode != 0:
        return {"status": "error", "stderr": (proc.stderr or "").strip()[:300]}

    try:
        data = json.loads(proc.stdout or "{}")
    except Exception as exc:
        return {"status": "error", "error": f"Failed parsing gmail JSON: {exc}"}

    raw_items = data if isinstance(data, list) else (data.get("messages") or data.get("threads") or [])
    ids = [str(m.get("id")) for m in raw_items if m.get("id")][:max_results]
    hydrated: List[Dict[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(lambda mid: _hydrate_gmail_message(chosen, mid), ids):
            if res:
                hydrated.append(res)

    inserted = updated = skipped = 0
    for m in hydrated:
        frm = str(m.get("from") or "")
        to_addr = str(m.get("to") or "")
        match_email = re.search(r"[\w.+-]+@([\w.-]+)", frm)
        if not match_email:
            skipped += 1
            continue
        dom = root_domain(norm_domain(match_email.group(1)))
        if not dom or dom in SKIP_DOMAINS:
            skipped += 1
            continue
        disp = re.sub(r"<.*?>", "", frm).strip().strip('"').strip("'")
        svc = disp if (disp and "@" not in disp and len(disp) < 42) else dom.split(".")[0].capitalize()
        acct_m = re.search(r"[\w.+-]+@[\w.-]+", to_addr)
        res = upsert_account_non_destructive(
            conn,
            service_name=svc,
            domain=dom,
            account_email=acct_m.group(0).lower() if acct_m else "",
            username="",
            source_tag="gmail",
        )
        if res == "inserted":
            inserted += 1
        elif res == "updated":
            updated += 1
        else:
            skipped += 1
    conn.commit()
    return {"status": "ok", "scanned": len(hydrated), "inserted": inserted, "updated": updated, "skipped": skipped}


def _get_fastmail_token(
    token_env: str = "FASTMAIL_API_TOKEN",
    op_bin: Optional[str] = None,
    vault: Optional[str] = None,
) -> str:
    env_tok = (os.environ.get("FASTMAIL_API_TOKEN") or "").strip()
    if not env_tok and token_env and token_env.strip() != "FASTMAIL_API_TOKEN":
        env_tok = (os.environ.get(token_env.strip()) or "").strip()
    if env_tok:
        return env_tok
    resolved_vault = (vault or os.environ.get("OP_VAULT") or "Bot").strip() or "Bot"
    _, proc, err = _op_helper.run_op(
        ["read", f"op://{resolved_vault}/Fastmail/jmap_token"], op_bin=op_bin, timeout=20
    )
    if err is None and proc is not None and proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return ""


def _jmap_request(token: str, api_url: str, method_calls: List[Any]) -> Dict[str, Any]:
    req = urllib.request.Request(
        api_url,
        data=json.dumps({"using": ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"], "methodCalls": method_calls}).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def import_fastmail(
    conn: sqlite3.Connection,
    limit: int = 80,
    token_env: str = "FASTMAIL_API_TOKEN",
    op_bin: Optional[str] = None,
    vault: Optional[str] = None,
) -> Dict[str, Any]:
    token = _get_fastmail_token(token_env=token_env, op_bin=op_bin, vault=vault)
    if not token:
        return {"status": "skipped", "reason": f"No {token_env} or 1Password Fastmail jmap_token available."}
    try:
        sess_req = urllib.request.Request(
            "https://api.fastmail.com/jmap/session",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with urllib.request.urlopen(sess_req, timeout=15) as resp:
            sess = json.loads(resp.read().decode("utf-8", errors="replace"))
        api_url = sess["apiUrl"]
        acct_id = sess["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        q_resp = _jmap_request(
            token,
            api_url,
            [
                ["Email/query", {"accountId": acct_id, "filter": {"text": "verify your email"}, "limit": limit, "sort": [{"property": "receivedAt", "isAscending": False}]}, "q1"],
                ["Email/get", {"accountId": acct_id, "#ids": {"resultOf": "q1", "name": "Email/query", "path": "/ids"}, "properties": ["from", "to", "subject", "receivedAt"]}, "g1"],
            ],
        )
        emails = q_resp["methodResponses"][1][1].get("list", [])
    except Exception as exc:
        return {"status": "error", "error": str(exc)}

    inserted = updated = skipped = 0
    for em in emails:
        frm_list = em.get("from") or []
        to_list = em.get("to") or []
        if not frm_list:
            skipped += 1
            continue
        frm_email = (frm_list[0].get("email") or "").lower()
        frm_name = (frm_list[0].get("name") or "").strip()
        if "@" not in frm_email:
            skipped += 1
            continue
        dom = root_domain(norm_domain(frm_email.split("@", 1)[1]))
        if not dom or dom in SKIP_DOMAINS:
            skipped += 1
            continue
        to_addr = (to_list[0].get("email") or "").lower() if to_list else ""
        svc = frm_name if (frm_name and "@" not in frm_name and len(frm_name) < 42) else dom.split(".")[0].capitalize()
        res = upsert_account_non_destructive(conn, svc, dom, to_addr, "", "fastmail")
        if res == "inserted":
            inserted += 1
        elif res == "updated":
            updated += 1
        else:
            skipped += 1
    conn.commit()
    return {"status": "ok", "scanned": len(emails), "inserted": inserted, "updated": updated, "skipped": skipped}


def _fetch_tosdr_one(row: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], str, str, str]]:
    dom = root_domain(norm_domain(row["domain"]))
    if not dom:
        return None
    url = f"https://api.tosdr.org/search/v4/?query={urllib.parse.quote(dom)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    services = (data.get("parameters") or {}).get("services") or []
    best = None
    for s in services:
        urls = [root_domain(norm_domain(u)) for u in (s.get("urls") or [])]
        if dom in urls or (s.get("name") or "").lower() == row["service_name"].lower():
            best = s
            break
    if not best:
        return None
    rating = best.get("rating")
    grade = ""
    if isinstance(rating, dict):
        grade = str(rating.get("letter") or rating.get("human") or "").strip().upper()
    elif isinstance(rating, str):
        grade = rating.strip().upper()
    if grade not in {"A", "B", "C", "D", "E"}:
        return None
    return (row, dom, grade, str(best.get("id") or ""))


def import_tosdr(conn: sqlite3.Connection, limit: int = 120) -> Dict[str, Any]:
    """Concurrently query live ToS;DR v4 API for accounts lacking a privacy grade and flag D/E services."""
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, service_name, domain, user_decision, deletion_status
            FROM account_inventory
            WHERE domain != '' AND (tosdr_grade IS NULL OR tosdr_grade = '')
              AND deletion_status NOT IN ('deleted', 'archived_in_1p')
            ORDER BY CASE user_decision WHEN 'keep' THEN 1 WHEN 'unreviewed' THEN 2 ELSE 3 END, id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    ]

    graded = 0
    flagged_edges = 0
    samples: List[Dict[str, Any]] = []
    today = pm.local_today().strftime("%Y-%m-%d")
    now_ts = pm.local_now_iso()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for hit in ex.map(_fetch_tosdr_one, rows):
            if not hit:
                continue
            r, dom, grade, tosdr_id = hit
            conn.execute(
                "UPDATE account_inventory SET tosdr_grade = ?, updated_at = ? WHERE id = ?",
                (grade, now_ts, r["id"]),
            )
            graded += 1
            samples.append({"service": r["service_name"], "domain": dom, "grade": grade})
            if grade in {"D", "E"}:
                risk = "high" if grade == "E" else "medium"
                conn.execute(
                    """
                    INSERT INTO data_sharing_edges(
                        source_service, target_entity, edge_type, risk_level, tosdr_grade,
                        status, remediation_url, notes, discovered_at, updated_at
                    )
                    VALUES(?, 'Third-Party Ad/Data Ecosystem (ToS;DR)', 'tosdr_grade', ?, ?, 'active', ?, ?, ?, ?)
                    ON CONFLICT(source_service, target_entity, edge_type) DO UPDATE SET
                        risk_level=excluded.risk_level, tosdr_grade=excluded.tosdr_grade,
                        remediation_url=excluded.remediation_url, notes=excluded.notes, updated_at=excluded.updated_at
                    """,
                    (
                        r["service_name"],
                        risk,
                        grade,
                        f"https://tosdr.org/en/service/{tosdr_id}" if tosdr_id else "https://tosdr.org/",
                        f"ToS;DR Grade {grade} ({dom}); user_decision={r['user_decision']}. Audit data-sharing & ad-targeting toggles or consider deleting.",
                        today,
                        now_ts,
                    ),
                )
                flagged_edges += 1

    conn.commit()
    return {"status": "ok", "checked": len(rows), "graded": graded, "d_or_e_flagged": flagged_edges, "samples": samples[:25]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Portable Sovereign Privacy Importer v3.0.0")
    parser.add_argument("--data-dir", default=str(pm.DEFAULT_DATA_DIR))
    parser.add_argument("--profile", default=None)
    parser.add_argument("--sync-brokers", action="store_true")
    parser.add_argument("--import-1password", action="store_true")
    parser.add_argument("--op-bin", default=None)
    parser.add_argument("--vault", default=None)
    parser.add_argument("--import-csv", default=None)
    parser.add_argument("--import-gmail", action="store_true")
    parser.add_argument("--import-fastmail", action="store_true")
    parser.add_argument("--import-tosdr", action="store_true")
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    profile = load_profile(data_dir, args.profile)
    conn = pm.init_db(data_dir)
    report: Dict[str, Any] = {"data_dir": str(data_dir), "ran_at": pm.local_now_iso(), "results": {}}

    op_cfg = profile.get("onepassword") or {}
    email_cfg = profile.get("email_sources") or {}

    if args.sync_brokers:
        report["results"]["sync_brokers"] = sync_brokers(conn)
    if args.import_1password:
        report["results"]["import_1password"] = import_1password(
            conn, op_bin=args.op_bin or op_cfg.get("cli_command"), vault=args.vault or op_cfg.get("vault")
        )
    if args.import_csv:
        report["results"]["import_csv"] = import_csv(conn, Path(args.import_csv))
    if args.import_gmail:
        report["results"]["import_gmail"] = import_gmail(
            conn, max_results=args.limit, gmail_bin=email_cfg.get("gmail_cli")
        )
    if args.import_fastmail:
        report["results"]["import_fastmail"] = import_fastmail(
            conn,
            limit=args.limit,
            token_env=email_cfg.get("fastmail_jmap_env") or "FASTMAIL_API_TOKEN",
            op_bin=args.op_bin or op_cfg.get("cli_command"),
            vault=args.vault or op_cfg.get("vault"),
        )
    if args.import_tosdr:
        report["results"]["import_tosdr"] = import_tosdr(conn, limit=args.limit)

    if not report["results"]:
        parser.print_help()
        return 1

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
