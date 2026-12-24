#!/usr/bin/env python3
"""
Portable Sovereign Privacy Importer (v3.1.0 — Python 3.9+ stdlib only).

Safely imports non-secret metadata into unified life_os.db:
  --sync-brokers      Sync 140+ broker umbrellas & reconcile statuses with ccpa_cases
  --import-1password  Deep metadata-only 1Password LOGIN audit via op / op-bot (ZERO secrets stored!)
  --import-csv PATH   Metadata-only CSV import (Bitwarden/1Password/Browser export; ignores password cols)
  --import-gmail      Discover signup/verification accounts from Gmail (gmail readonly)
  --import-fastmail   Discover signup/verification accounts from Fastmail (JMAP)
  --import-tosdr      Enrich account_inventory & data_sharing_edges with live ToS;DR A-E grades
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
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
    s = re.sub(r"^(www|mail|email|noreply|no-reply|info|support|accounts|account|auth|login|signin|m)\.(?=[^.]+\.)", "", s)
    return s


def root_domain(dom: str) -> str:
    if not dom:
        return ""
    if re.fullmatch(r"\d+(?:\.\d+){3}", dom):
        return dom
    parts = [p for p in dom.split(".") if p]
    if len(parts) >= 3 and parts[-2] in {"co", "com", "org", "net", "gov", "edu", "ac"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return dom


def _load_passkey_dataset() -> Dict[str, Any]:
    ds_path = PLUGIN_ROOT / "datasets" / "passkey_support.json"
    if not ds_path.exists():
        return {"verified_saved_passkeys": [], "verified_sso_providers": {}, "passkey_domains": {}}
    try:
        return json.loads(ds_path.read_text(encoding="utf-8"))
    except Exception:
        return {"verified_saved_passkeys": [], "verified_sso_providers": {}, "passkey_domains": {}}


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """urllib repeats the Authorization header on redirects: never follow one to another host or to http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlparse(req.full_url), urllib.parse.urlparse(newurl)
        if (new.scheme, new.netloc) != (old.scheme, old.netloc):
            raise urllib.error.URLError(f"Refused redirect to {new.scheme}://{new.netloc} with a mail token")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_TOKEN_OPENER = urllib.request.build_opener(_SameHostRedirect())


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

    now_ts = pm.utc_stamp()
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
    now_ts = pm.utc_stamp()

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


def _parse_iso_utc(ts: str) -> Optional[datetime]:
    s = (ts or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
        dt = datetime.fromisoformat(s.replace(" ", "T"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)  # stored stamps are UTC (privacy_mcp.utc_stamp)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _build_fast_item_info(
    item: Dict[str, Any],
    existing: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build metadata-only Login info from `op item list` (0 extra API calls), carrying forward prior deep-audit fields when unchanged."""
    iid = str(item.get("id") or "")
    vault_obj = item.get("vault") or {}
    vname = str(vault_obj.get("name") or "")
    title = str(item.get("title") or "").strip()
    tags = sorted({str(t).strip().lower() for t in (item.get("tags") or []) if str(t).strip()})
    urls = item.get("urls") or []
    href = next(
        (str(u["href"]).strip() for u in urls if u.get("primary") and u.get("href")),
        str(urls[0].get("href") or "").strip() if urls else "",
    )
    additional = str(item.get("additional_information") or "").strip()
    full_dom = norm_domain(href)
    rdom = root_domain(full_dom)
    item_upd = str(item.get("updated_at") or "").strip()

    has_prior_audit = bool(
        existing
        and int(existing.get("in_1password") or 0) == 1
        and str(existing.get("auth_method") or "") not in ("", "unknown", "not_in_1p", "archived_1p")
    )
    if has_prior_audit and existing is not None:
        return {
            "id": iid,
            "title": title,
            "vault": vname or str(existing.get("op_vault") or ""),
            "tags": tags,
            "primary_url": href or str(existing.get("op_url") or ""),
            "domain": rdom or full_dom,
            "full_domain": full_dom,
            "email": (additional.lower() if "@" in additional else "") or str(existing.get("account_email") or ""),
            "username": ("" if "@" in additional else additional) or str(existing.get("username") or ""),
            "has_password": bool(existing.get("has_password")),
            "pw_len": 0,
            "pw_classes": 0,
            "pw_strength": str(existing.get("password_strength") or ""),
            "pw_hash": "",
            "has_totp": bool(existing.get("has_totp")),
            "has_native_sso": str(existing.get("auth_method") or "") == "sso",
            "sso_in_notes": False,
            "hibp_in_notes": bool(existing.get("hibp_breached")),
            "item_updated_at": item_upd or str(existing.get("op_item_updated_at") or ""),
            "cached_audit": True,
            "cached_reused": bool(existing.get("is_reused_password")),
            "cached_rot_status": str(existing.get("rotation_status") or "none"),
            "cached_rot_reason": str(existing.get("rotation_reason") or ""),
            "rate_limited": False,
        }

    return {
        "id": iid,
        "title": title,
        "vault": vname,
        "tags": tags,
        "primary_url": href,
        "domain": rdom or full_dom,
        "full_domain": full_dom,
        "email": additional.lower() if "@" in additional else "",
        "username": "" if "@" in additional else additional,
        "has_password": False,
        "pw_len": 0,
        "pw_classes": 0,
        "pw_strength": "",
        "pw_hash": "",
        "has_totp": False,
        "has_native_sso": False,
        "sso_in_notes": False,
        "hibp_in_notes": False,
        "item_updated_at": item_upd,
        "cached_audit": False,
        "cached_reused": False,
        "cached_rot_status": "none",
        "cached_rot_reason": "",
        "rate_limited": False,
    }


def _inspect_op_login_item(
    item: Dict[str, Any],
    chosen_bin: str,
    ephemeral_salt: bytes,
    *,
    auth_mode: str = "service_account",
    rate_limit_event: Optional[threading.Event] = None,
    existing: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetch ONE LOGIN item's non-secret credential hygiene metadata. NEVER retains or logs secrets."""
    if rate_limit_event is not None and rate_limit_event.is_set():
        fallback = _build_fast_item_info(item, existing=existing)
        fallback["rate_limited"] = True
        return fallback

    iid = str(item.get("id") or "")
    vault_obj = item.get("vault") or {}
    vid = str(vault_obj.get("id") or vault_obj.get("name") or "")
    vname = str(vault_obj.get("name") or "")
    title = str(item.get("title") or "").strip()
    tags = sorted({str(t).strip().lower() for t in (item.get("tags") or []) if str(t).strip()})
    item_upd = str(item.get("updated_at") or "").strip()

    urls = item.get("urls") or []
    primary_url = ""
    for u in urls:
        if u.get("primary") and u.get("href"):
            primary_url = str(u["href"]).strip()
            break
    if not primary_url and urls:
        primary_url = str(urls[0].get("href") or "").strip()

    additional = str(item.get("additional_information") or "").strip()
    email = additional.lower() if "@" in additional else ""
    username = "" if "@" in additional else additional

    has_password = False
    pw_len = 0
    pw_classes = 0
    pw_strength = ""
    pw_hash = ""
    has_totp = False
    has_native_sso = False
    hibp_in_notes = False
    sso_in_notes = False

    get_args = ["item", "get", iid, "--format", "json"]
    if vid:
        get_args.extend(["--vault", vid])
    _, proc, err = _op_helper.run_op(get_args, op_bin=chosen_bin, timeout=20, auth_mode=auth_mode)
    if proc is not None and proc.returncode != 0 and _op_helper.is_rate_limit_error(proc.stderr or proc.stdout or ""):
        if rate_limit_event is not None:
            rate_limit_event.set()
        fallback = _build_fast_item_info(item, existing=existing)
        fallback["rate_limited"] = True
        return fallback
    if err is None and proc is not None and proc.returncode == 0 and proc.stdout:
        try:
            detail = json.loads(proc.stdout)
            title = str(detail.get("title") or title).strip()
            item_upd = str(detail.get("updated_at") or item_upd).strip()
            tags = sorted({str(t).strip().lower() for t in (detail.get("tags") or tags) if str(t).strip()})
            d_urls = detail.get("urls") or []
            for u in d_urls:
                if u.get("primary") and u.get("href"):
                    primary_url = str(u["href"]).strip()
                    break
            if not primary_url and d_urls:
                primary_url = str(d_urls[0].get("href") or "").strip()

            notes_text = ""
            for f in (detail.get("fields") or []):
                fid = str(f.get("id") or "").lower()
                ftype = str(f.get("type") or "").upper()
                fpurp = str(f.get("purpose") or "").upper()
                flabel = str(f.get("label") or "").lower()
                val = str(f.get("value") or "")
                if fpurp == "PASSWORD" or fid == "password" or (ftype == "CONCEALED" and "password" in flabel):
                    if val and not has_password:
                        has_password = True
                        pw_len = len(val)
                        pw_classes = sum(
                            [
                                any(c.islower() for c in val),
                                any(c.isupper() for c in val),
                                any(c.isdigit() for c in val),
                                any(not c.isalnum() for c in val),
                            ]
                        )
                        # Ephemeral per-run salted hash solely to detect reuse; never persisted or logged
                        pw_hash = hashlib.sha256(ephemeral_salt + val.encode("utf-8", errors="ignore")).hexdigest()[:16]
                        pd = f.get("password_details") or {}
                        pw_strength = str(pd.get("strength") or "").strip().lower()
                elif ftype == "OTP":
                    if val:
                        has_totp = True
                elif ftype == "UNKNOWN" and flabel == "sign in with":
                    has_native_sso = True
                elif fpurp == "USERNAME" or fid == "username":
                    if val:
                        username = val.strip()
                        if "@" in username and not email:
                            email = username.lower()
                elif ftype == "EMAIL" or ("email" in flabel and "@" in val):
                    if "@" in val and not email:
                        email = val.strip().lower()
                elif fpurp == "NOTES" or fid == "notesplain":
                    notes_text = val
                del val  # explicitly drop reference

            nl = notes_text.lower()
            hibp_in_notes = bool(
                re.search(
                    r"\bbreached\s+\d{4}\b|\b[1-9]\d*\s+hibp\s+breach|\bpwned\b|\bcompromised\s+(?:in|password|account)\b",
                    nl,
                )
            )
            sso_in_notes = any(
                k in nl
                for k in (
                    "sign in with google",
                    "sign in with github",
                    "sign in with microsoft",
                    "sign in with apple",
                    "google sso",
                    "github sso",
                    "linked to google",
                    "linked to github",
                    "linked to microsoft",
                )
            )
            del detail
        except Exception:
            pass

    if has_password and not pw_strength:
        if pw_len < 8:
            pw_strength = "terrible"
        elif pw_len < 12 or (pw_len < 14 and pw_classes <= 2):
            pw_strength = "weak"
        elif pw_len < 16 and pw_classes <= 2:
            pw_strength = "fair"
        elif pw_len >= 18 and pw_classes >= 3:
            pw_strength = "strong"
        else:
            pw_strength = "good"

    full_dom = norm_domain(primary_url)
    rdom = root_domain(full_dom)
    return {
        "id": iid,
        "title": title,
        "vault": vname,
        "tags": tags,
        "primary_url": primary_url,
        "domain": rdom or full_dom,
        "full_domain": full_dom,
        "email": email,
        "username": username,
        "has_password": has_password,
        "pw_len": pw_len,
        "pw_classes": pw_classes,
        "pw_strength": pw_strength,
        "pw_hash": pw_hash,
        "has_totp": has_totp,
        "has_native_sso": has_native_sso,
        "sso_in_notes": sso_in_notes,
        "hibp_in_notes": hibp_in_notes,
        "item_updated_at": item_upd,
        "cached_audit": False,
        "cached_reused": False,
        "cached_rot_status": "none",
        "cached_rot_reason": "",
        "rate_limited": False,
    }


def _map_oauth_provider(label: str) -> str:
    low = (label or "").lower()
    if "google" in low:
        return "google"
    if "github" in low:
        return "github"
    if "microsoft" in low:
        return "microsoft"
    if "apple" in low:
        return "apple"
    if low:
        return "other"
    return "none"


def import_1password(
    conn: sqlite3.Connection,
    op_bin: Optional[str] = None,
    vault: Optional[str] = None,
    deep: bool = True,
    mode: Optional[str] = None,
    auth_mode: str = "service_account",
) -> Dict[str, Any]:
    """Quota-safe metadata-only 1Password LOGIN audit sync. ZERO plaintext passwords/OTPs/secrets are stored or logged.

    Modes:
      - 'incremental' (default): 1 `op item list` call + `op item get` ONLY for new or modified items.
      - 'fast': 1 `op item list` call only (0 `op item get` calls).
      - 'full': deep-inspect all active logins (quota-guarded on Service Account; unlimited in auth_mode='desktop').
    """
    # Ensure schema supports incremental timestamp tracking even when called outside privacy_mcp
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(account_inventory)").fetchall()}
        if "op_item_updated_at" not in cols:
            conn.execute("ALTER TABLE account_inventory ADD COLUMN op_item_updated_at TEXT NOT NULL DEFAULT ''")
            conn.commit()
    except Exception:
        pass

    eff_mode = (mode or ("incremental" if deep else "fast")).strip().lower()
    if eff_mode not in ("incremental", "fast", "full"):
        eff_mode = "incremental"
    eff_auth = (auth_mode or "service_account").strip().lower()
    if eff_auth not in ("service_account", "desktop"):
        eff_auth = "service_account"

    resolved_vault = _op_helper.resolve_vault_arg(vault)
    op_args = ["item", "list", "--categories", "Login", "--format", "json"]
    if resolved_vault:
        op_args.extend(["--vault", resolved_vault])

    chosen_bin, proc, err = _op_helper.run_op(op_args, op_bin=op_bin, timeout=25, auth_mode=eff_auth)
    if chosen_bin is None:
        return {"status": "skipped", "reason": err or "1Password CLI not found.", "auth_mode": eff_auth}
    if err is not None or proc is None:
        return {"status": "error", "bin": chosen_bin, "auth_mode": eff_auth, "error": err or "1Password CLI execution failed."}
    if proc.returncode != 0:
        stderr_txt = (proc.stderr or proc.stdout or "").strip()[:400]
        rl = _op_helper.is_rate_limit_error(stderr_txt)
        return {
            "status": "error",
            "bin": chosen_bin,
            "auth_mode": eff_auth,
            "rate_limited": rl,
            "stderr": stderr_txt,
            "hint": (
                "1Password Service Account daily quota (1,000/24h) is exhausted. "
                "Re-run with auth_mode='desktop' (Option A: Windows Hello / Touch ID) or wait for reset."
                if rl
                else ""
            ),
        }

    try:
        raw_items = json.loads(proc.stdout or "[]")
    except Exception as exc:
        return {"status": "error", "auth_mode": eff_auth, "error": f"Failed parsing JSON from {chosen_bin}: {exc}"}

    active_items: List[Dict[str, Any]] = []
    skipped = 0
    for item in raw_items:
        cat = str(item.get("category") or "").upper()
        if cat in SENSITIVE_OP_CATEGORIES or cat != "LOGIN":
            skipped += 1
            continue
        title = (item.get("title") or "").strip()
        tags = [str(t).lower() for t in (item.get("tags") or [])]
        if not title or title.startswith("[DELETED") or "deleted" in tags:
            skipped += 1
            continue
        active_items.append(item)

    if not active_items and conn.execute("SELECT 1 FROM account_inventory WHERE in_1password = 1 LIMIT 1").fetchone():
        # A renamed vault or a revoked grant also lists nothing: do not archive the whole inventory over it
        return {"status": "error", "auth_mode": eff_auth, "error": f"1Password returned no logins for vault '{vault or 'all'}'; nothing was changed."}

    fast_infos = [_build_fast_item_info(it) for it in active_items]
    domain_op_counts = collections.Counter(x["domain"] for x in fast_infos if x["domain"])

    now_ts = pm.utc_stamp()
    all_db_rows = [dict(r) for r in conn.execute("SELECT * FROM account_inventory").fetchall()]
    by_id = {r["id"]: r for r in all_db_rows}
    by_op_id = {r["op_item_id"]: r for r in all_db_rows if r.get("op_item_id")}
    by_svc_lower = {r["service_name"].lower(): r for r in all_db_rows}
    by_op_title_lower = {r["op_title"].lower(): r for r in all_db_rows if r.get("op_title")}
    by_rdom: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_db_rows:
        rd = root_domain(norm_domain(r.get("domain") or ""))
        if rd and rd != ".":
            by_rdom.setdefault(rd, []).append(r)

    claimed_row_ids: set = set()
    used_service_names: set = {r["service_name"].lower() for r in all_db_rows}
    inserted = updated = reconciled_titles = 0

    # Two-pass matching BEFORE deep fetch so incremental sync knows which items are unchanged.
    matched_pairs: Dict[int, Optional[Dict[str, Any]]] = {}
    for idx, info in enumerate(fast_infos):
        iid = info["id"]
        t_low = info["title"].lower()
        cand = by_op_id.get(iid)
        if cand and cand["id"] not in claimed_row_ids:
            matched_pairs[idx] = cand
            claimed_row_ids.add(cand["id"])
            continue
        cand = by_svc_lower.get(t_low)
        if cand and cand["id"] not in claimed_row_ids and (not cand.get("op_item_id") or cand.get("op_item_id") == iid):
            matched_pairs[idx] = cand
            claimed_row_ids.add(cand["id"])
            continue
        cand = by_op_title_lower.get(t_low)
        if cand and cand["id"] not in claimed_row_ids and (not cand.get("op_item_id") or cand.get("op_item_id") == iid):
            matched_pairs[idx] = cand
            claimed_row_ids.add(cand["id"])
            continue
        matched_pairs[idx] = None

    for idx, info in enumerate(fast_infos):
        if matched_pairs[idx] is not None:
            continue
        rdom = info["domain"]
        full_dom = info["full_domain"]
        email = info["email"]
        user = info["username"].lower()
        chosen = None
        if rdom and rdom in by_rdom:
            pool_1p = [
                c for c in by_rdom[rdom]
                if c["id"] not in claimed_row_ids
                and "1password" in (c.get("discovery_sources") or "").lower()
                and not c.get("op_item_id")
            ]
            if pool_1p:
                if domain_op_counts.get(rdom, 0) == 1:
                    for c in pool_1p:
                        if email and (c.get("account_email") or "").lower() == email:
                            chosen = c
                            break
                        if user and (c.get("username") or "").lower() == user:
                            chosen = c
                            break
                    if chosen is None:
                        chosen = pool_1p[0]
                else:
                    for c in pool_1p:
                        sn = c["service_name"].strip().lower()
                        if " " not in sn and "." in sn and full_dom and sn.endswith(full_dom):
                            chosen = c
                            break
            if chosen is None and domain_op_counts.get(rdom, 0) == 1:
                pool_non = [
                    c for c in by_rdom[rdom]
                    if c["id"] not in claimed_row_ids
                    and not c.get("op_item_id")
                    and (c.get("deletion_status") or "") not in ("deleted", "archived_in_1p")
                ]
                if pool_non:
                    for c in pool_non:
                        if email and (c.get("account_email") or "").lower() == email:
                            chosen = c
                            break
                    if chosen is None:
                        chosen = pool_non[0]
        if chosen is not None:
            matched_pairs[idx] = chosen
            claimed_row_ids.add(chosen["id"])

    # Decide which Login items actually require a deep `op item get` call
    deep_indices: List[int] = []
    if eff_mode == "full":
        deep_indices = list(range(len(active_items)))
    elif eff_mode == "incremental":
        for idx, it in enumerate(active_items):
            ex = matched_pairs[idx]
            already_audited = bool(
                ex
                and int(ex.get("in_1password") or 0) == 1
                and str(ex.get("auth_method") or "") not in ("", "unknown", "not_in_1p", "archived_1p")
            )
            if not already_audited or ex is None:
                deep_indices.append(idx)
                continue
            item_upd = str(it.get("updated_at") or "").strip()
            prev_upd = str(ex.get("op_item_updated_at") or "").strip()
            if prev_upd and item_upd:
                if prev_upd != item_upd:
                    deep_indices.append(idx)
            elif item_upd and ex.get("op_synced_at"):
                dt_item = _parse_iso_utc(item_upd)
                dt_sync = _parse_iso_utc(str(ex.get("op_synced_at") or ""))
                if dt_item is None or dt_sync is None or dt_item > dt_sync:
                    deep_indices.append(idx)
            else:
                deep_indices.append(idx)

    # Pre-flight Service Account quota guard (never burn through the 1,000/day account cap!)
    quota_guard_triggered = False
    quota_note = ""
    if eff_auth != "desktop" and len(deep_indices) > 15:
        rl_info = _op_helper.get_service_account_ratelimit(op_bin=chosen_bin)
        if rl_info is not None:
            reserve = 150
            budget_items = max(0, (rl_info["remaining"] - reserve) // 2)
            if len(deep_indices) > budget_items:
                orig_need = len(deep_indices)
                deep_indices = deep_indices[:budget_items]
                quota_guard_triggered = True
                quota_note = (
                    f"Quota guard capped deep fetches to {len(deep_indices)}/{orig_need} "
                    f"(SA remaining: {rl_info['remaining']}/{rl_info['limit']}; reserve={reserve}). "
                    f"Use auth_mode='desktop' for unlimited full sweeps."
                )

    ephemeral_salt = os.urandom(16)
    rate_limit_event = threading.Event()
    inspected: List[Dict[str, Any]] = [
        _build_fast_item_info(active_items[idx], existing=matched_pairs[idx])
        for idx in range(len(active_items))
    ]
    deep_set = set(deep_indices)
    if deep_indices:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex_pool:
            futs = {
                idx: ex_pool.submit(
                    _inspect_op_login_item,
                    active_items[idx],
                    chosen_bin,
                    ephemeral_salt,
                    auth_mode=eff_auth,
                    rate_limit_event=rate_limit_event,
                    existing=matched_pairs[idx],
                )
                for idx in deep_indices
            }
            for idx, fut in futs.items():
                inspected[idx] = fut.result()

    deep_fetched = sum(1 for idx in deep_set if not inspected[idx].get("rate_limited"))
    cached_unchanged = len(inspected) - deep_fetched
    mid_run_rate_limited = rate_limit_event.is_set()

    # Compute live password reuse cluster sizes in memory (ephemeral salted hashes only!)
    hash_counts = collections.Counter(x["pw_hash"] for x in inspected if x["pw_hash"])

    pk_ds = _load_passkey_dataset()
    verified_saved_pk = {
        str(x.get("title") or "").strip().lower()
        for x in (pk_ds.get("verified_saved_passkeys") or [])
        if x.get("title")
    }
    verified_sso_map = {
        str(k).strip().lower(): str(v).strip()
        for k, v in (pk_ds.get("verified_sso_providers") or {}).items()
    }
    passkey_domains: Dict[str, Dict[str, Any]] = {
        str(k).strip().lower(): v
        for k, v in (pk_ds.get("passkey_domains") or {}).items()
        if isinstance(v, dict)
    }

    for idx, info in enumerate(inspected):
        existing = matched_pairs[idx]
        t_low = info["title"].lower()
        tags = info["tags"]
        tag_set = set(tags)
        rdom = info["domain"]
        if info.get("cached_audit"):
            cluster_sz = 2 if info.get("cached_reused") else 0
            is_reused = 1 if info.get("cached_reused") else 0
        else:
            cluster_sz = hash_counts.get(info["pw_hash"], 0) if info["pw_hash"] else 0
            is_reused = 1 if cluster_sz > 1 else 0

        # Passkey status (preserve any prior manual has_passkey=1 because CLI v2 hides PASSKEY fields!)
        prev_has_pk = int(existing.get("has_passkey") or 0) if existing else 0
        has_pk = 1 if (t_low in verified_saved_pk or prev_has_pk == 1) else 0

        sso_label = verified_sso_map.get(t_low, "")
        is_sso = bool(info["has_native_sso"] or info["sso_in_notes"] or sso_label)
        has_pw = 1 if info["has_password"] else 0

        if has_pk and has_pw:
            auth_method = "passkey+password"
        elif has_pk:
            auth_method = "passkey"
        elif has_pw:
            auth_method = "password"
        elif is_sso:
            auth_method = "sso"
        else:
            auth_method = "missing_password"

        # Passkey readiness
        pk_entry = passkey_domains.get(rdom) or passkey_domains.get(info["full_domain"])
        pk_setup_url = str((pk_entry or {}).get("setup_url") or "")
        if has_pk:
            pk_supported = "saved"
        elif pk_entry:
            pk_supported = str(pk_entry.get("status") or "unknown")
        elif auth_method == "sso" and sso_label in ("Google", "GitHub", "Microsoft"):
            pk_supported = "sso_inherited"
        else:
            pk_supported = "unknown"

        # HIBP breach detection (strict: never false-positive on "0 HIBP breaches")
        prev_notes = (existing.get("notes") or "") if existing else ""
        prev_srcs = (existing.get("discovery_sources") or "") if existing else ""
        hibp_breached = 1 if (
            "hibp" in prev_srcs.lower()
            or bool(re.search(r"\bbreached\s+\d{4}\b", prev_notes.lower()))
            or info["hibp_in_notes"]
        ) else 0

        # Rotation status & reason
        prev_rot = (existing.get("rotation_status") or "none") if existing else "none"
        prev_rot_at = (existing.get("rotated_at") or "") if existing else ""
        is_weak = bool(has_pw and (info["pw_strength"] in ("terrible", "weak") or (0 < info["pw_len"] < 12)))

        reasons: List[str] = []
        if "rotate-p0" in tag_set:
            reasons.append("1P tag: rotate-p0 (Critical/Financial)")
        if "rotate-p1-reused" in tag_set:
            reasons.append("1P tag: rotate-p1-reused")
        if is_reused:
            reasons.append(
                "Reused password (cached from prior deep audit)"
                if info.get("cached_audit")
                else f"Reused password (shared across {cluster_sz} 1P logins)"
            )
        if is_weak:
            reasons.append(
                f"Weak/short password ({info['pw_strength']})"
                if info.get("cached_audit")
                else f"Weak/short password ({info['pw_len']} chars, {info['pw_strength']})"
            )
        if hibp_breached:
            reasons.append("HIBP breach exposure")
        if "migrate-authy-to-1p" in tag_set:
            reasons.append("Migrate 2FA from Authy to 1Password")

        if prev_rot == "rotated" and prev_rot_at:
            rot_status = "rotated"
            rot_reason = f"Marked rotated on {prev_rot_at}" + (f" (note: {'; '.join(reasons)})" if reasons else "")
        elif has_pw:
            if "rotate-p0" in tag_set:
                rot_status = "rotate_p0"
            elif hibp_breached and "verified-ok" not in tag_set:
                rot_status = "breached"
            elif "rotate-p1-reused" in tag_set or is_reused:
                rot_status = "rotate_p1"
            elif is_weak:
                rot_status = "weak"
            elif "verified-ok" in tag_set or info["pw_strength"] in ("fantastic", "excellent", "very_good", "strong"):
                rot_status = "ok"
            elif info.get("cached_audit"):
                rot_status = info.get("cached_rot_status") or "none"
            else:
                rot_status = "ok" if info["pw_len"] >= 14 else "none"
            rot_reason = " · ".join(reasons) if reasons else (
                (info.get("cached_rot_reason") if info.get("cached_audit") else "")
                or ("Verified strong & unique" if rot_status == "ok" else "")
            )
        else:
            if auth_method == "missing_password":
                rot_status = "none"
                rot_reason = "No password saved in 1Password" + (" · Migrate from Authy" if "migrate-authy-to-1p" in tag_set else "")
            else:
                rot_status = "ok"
                rot_reason = f"Passwordless ({'Passkey saved' if has_pk else ('SSO: ' + (sso_label or 'Linked'))})"

        oauth_prov = existing["oauth_provider"] if (existing and existing.get("oauth_provider") not in ("", "none")) else _map_oauth_provider(sso_label)
        if not oauth_prov:
            oauth_prov = "none"
        tags_str = ",".join(tags)
        item_upd_val = str(info.get("item_updated_at") or "")

        if existing:
            claimed_row_ids.add(existing["id"])
            old_src = [s.strip() for s in prev_srcs.split(",") if s.strip()]
            merged_src = ",".join(sorted(set(old_src + ["1password"])))
            new_dom = rdom or existing.get("domain") or ""
            new_email = info["email"] or existing.get("account_email") or ""
            new_user = info["username"] or existing.get("username") or ""

            # Cleanly upgrade raw pre-audit URL-style service_name (e.g., cde.211connectingpoint.org -> 211 Connecting Point)
            new_svc = existing["service_name"]
            old_svc_l = new_svc.lower()
            if (
                old_svc_l != t_low
                and t_low not in used_service_names
                and ("." in new_svc or old_svc_l in ("firefox", "battle.net / blizzard", "axiommath", "bitdefender central", "apple account / itunes"))
            ):
                used_service_names.discard(old_svc_l)
                used_service_names.add(t_low)
                new_svc = info["title"]
                reconciled_titles += 1

            fields = {
                "service_name": new_svc, "domain": new_dom, "account_email": new_email, "username": new_user,
                "discovery_sources": merged_src, "oauth_provider": oauth_prov, "in_1password": 1,
                "op_item_id": info["id"], "op_vault": info["vault"], "op_title": info["title"], "op_url": info["primary_url"],
                "has_password": has_pw, "auth_method": auth_method, "password_strength": info["pw_strength"],
                "is_reused_password": is_reused, "has_totp": 1 if info["has_totp"] else 0, "has_passkey": has_pk,
                "passkey_supported": pk_supported, "passkey_setup_url": pk_setup_url, "rotation_status": rot_status,
                "rotation_reason": rot_reason, "hibp_breached": hibp_breached, "op_tags": tags_str,
                "op_item_updated_at": item_upd_val,
            }
            # Peers keep the newest row: only touch updated_at on a real change, or this audit would
            # overwrite a keep/delete decision made on another machine since the last sync.
            changed = any(existing.get(k) != v for k, v in fields.items())
            fields["op_synced_at"] = now_ts
            if changed:
                fields["updated_at"] = now_ts
            conn.execute(
                f"UPDATE account_inventory SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                (*fields.values(), existing["id"]),
            )
            updated += 1
        else:
            svc_name = info["title"]
            if svc_name.lower() in used_service_names:
                svc_name = f"{info['title']} [{info['id'][:6]}]"
            used_service_names.add(svc_name.lower())
            conn.execute(
                """
                INSERT INTO account_inventory(
                    service_name, domain, account_email, username, discovery_sources,
                    oauth_provider, sso_dependents, has_financial_or_tax_data,
                    jdm_difficulty, jdm_delete_url, jgmd_export_url, dpo_email,
                    user_decision, deletion_status, grace_period_end, deadline_45d,
                    alias_to_burn, thread_id, notes, updated_at,
                    in_1password, op_item_id, op_vault, op_title, op_url,
                    has_password, auth_method, password_strength, is_reused_password,
                    has_totp, has_passkey, passkey_supported, passkey_setup_url,
                    rotation_status, rotation_reason, hibp_breached, op_tags, op_synced_at, op_item_updated_at
                )
                VALUES(?, ?, ?, ?, '1password', ?, '', 0, 'unknown', '', '', '', 'unreviewed', 'not_started', '', '', '', '', ?, ?,
                       1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    svc_name, rdom, info["email"], info["username"],
                    oauth_prov, f"1P vault={info['vault']} id={info['id']}", now_ts,
                    info["id"], info["vault"], info["title"], info["primary_url"],
                    has_pw, auth_method, info["pw_strength"], is_reused,
                    1 if info["has_totp"] else 0, has_pk, pk_supported, pk_setup_url,
                    rot_status, rot_reason, hibp_breached, tags_str, now_ts, item_upd_val,
                ),
            )
            inserted += 1

    # Reconcile all remaining rows NOT matched to an active 1Password LOGIN item
    active_1p_domains = {info["domain"] for info in inspected if info["domain"]}
    scanned_vaults = {info["vault"].lower() for info in inspected if info["vault"]}
    archived_1p_count = 0
    not_in_1p_count = 0
    for row_id, r in by_id.items():
        if row_id in claimed_row_ids:
            continue
        if vault and r.get("in_1password") and (r.get("op_vault") or "").lower() not in scanned_vaults | {""}:
            continue  # lives in a vault this run did not list
        srcs = [s.strip().lower() for s in (r.get("discovery_sources") or "").split(",") if s.strip()]
        rdom = root_domain(norm_domain(r.get("domain") or ""))
        is_1p_only = (srcs == ["1password"])
        is_superseded_1p = ("1password" in srcs and bool(rdom) and rdom in active_1p_domains)
        auth_m = "archived_1p" if (is_1p_only or is_superseded_1p) else "not_in_1p"
        if auth_m == "archived_1p":
            archived_1p_count += 1
        else:
            not_in_1p_count += 1

        notes_l = (r.get("notes") or "").lower()
        hibp_b = 1 if ("hibp" in srcs or bool(re.search(r"\bbreached\s+\d{4}\b", notes_l))) else 0
        pk_entry = passkey_domains.get(rdom) if rdom else None
        pk_sup = str(pk_entry.get("status") or "unknown") if pk_entry else (r.get("passkey_supported") or "unknown")
        pk_url = str(pk_entry.get("setup_url") or "") if pk_entry else (r.get("passkey_setup_url") or "")

        cur_rot = r.get("rotation_status") or "none"
        cur_reason = r.get("rotation_reason") or ""
        del_st = r.get("deletion_status") or "not_started"
        if auth_m == "archived_1p":
            if cur_rot in ("rotate_p0", "rotate_p1", "weak", "breached"):
                cur_rot = "none"
            cur_reason = (
                "Consolidated/superseded by active 1Password login on same domain"
                if is_superseded_1p
                else "Archived or removed from active 1Password Bot vault"
            )
        elif hibp_b and del_st not in ("deleted", "archived_in_1p") and cur_rot in ("none", ""):
            cur_rot = "breached"
            cur_reason = "HIBP breach exposure (no password saved in 1Password — delete or reset)"
        elif cur_rot == "breached" and not hibp_b:
            cur_rot = "none"
            cur_reason = ""

        conn.execute(
            """
            UPDATE account_inventory
            SET in_1password = 0, has_password = 0, is_reused_password = 0,
                auth_method = ?, hibp_breached = ?, passkey_supported = ?,
                passkey_setup_url = ?, rotation_status = ?, rotation_reason = ?,
                op_synced_at = ?
            WHERE id = ?
            """,
            (auth_m, hibp_b, pk_sup, pk_url, cur_rot, cur_reason, now_ts, row_id),
        )

    conn.commit()
    return {
        "status": "ok",
        "bin": chosen_bin,
        "vault": vault or "all",
        "mode": eff_mode,
        "auth_mode": eff_auth,
        "deep_audit": deep_fetched > 0,
        "live_1p_logins": len(inspected),
        "deep_fetched": deep_fetched,
        "cached_unchanged": cached_unchanged,
        "quota_guard_triggered": quota_guard_triggered,
        "quota_note": quota_note,
        "rate_limited": mid_run_rate_limited,
        "inserted": inserted,
        "updated": updated,
        "reconciled_titles": reconciled_titles,
        "skipped_non_login_or_deleted": skipped,
        "not_in_1p_accounts": not_in_1p_count,
        "archived_or_consolidated_1p_rows": archived_1p_count,
        "synced_at": now_ts,
    }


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


def _get_fastmail_token(token_env: str = "FASTMAIL_API_TOKEN", op_bin: Optional[str] = None) -> str:
    env_name = (token_env or "FASTMAIL_API_TOKEN").strip()
    env_tok = (os.environ.get(env_name) or os.environ.get("FASTMAIL_API_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    local_tok_file = Path.home() / ".config" / "fastmail-bridge" / "jmap_token"
    try:
        if local_tok_file.is_file():
            tok = local_tok_file.read_text(encoding="utf-8", errors="replace").strip()
            if tok:
                return tok
    except OSError:
        pass
    _, proc, err = _op_helper.run_op(["read", f"op://{_op_helper.BOT_VAULT_ID}/Fastmail/jmap_token"], op_bin=op_bin, timeout=20)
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
    with _TOKEN_OPENER.open(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def import_fastmail(
    conn: sqlite3.Connection,
    limit: int = 80,
    token_env: str = "FASTMAIL_API_TOKEN",
    op_bin: Optional[str] = None,
) -> Dict[str, Any]:
    token = _get_fastmail_token(token_env=token_env, op_bin=op_bin)
    if not token:
        return {"status": "skipped", "reason": f"No {token_env} or 1Password Fastmail jmap_token available."}
    try:
        sess_req = urllib.request.Request(
            "https://api.fastmail.com/jmap/session",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with _TOKEN_OPENER.open(sess_req, timeout=15) as resp:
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
    now_ts = pm.utc_stamp()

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
    parser.add_argument("--mode", choices=["incremental", "fast", "full"], default="incremental")
    parser.add_argument("--auth-mode", choices=["service_account", "desktop"], default="service_account")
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
            conn,
            op_bin=args.op_bin or op_cfg.get("cli_command"),
            vault=args.vault or op_cfg.get("vault"),
            mode=args.mode,
            auth_mode=args.auth_mode,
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
