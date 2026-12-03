#!/usr/bin/env python3
"""
Life OS Multi-Source Full & Incremental Delta Ingestion Engine (v2.1.0).
100% Cross-Platform (macOS, Windows & Linux, Python 3.9+ stdlib only).

Sources:
  1. Fastmail JMAP (via FASTMAIL_API_TOKEN env var, falling back to optional op://${OP_VAULT}/Fastmail/jmap_token)
     - Full archive pagination (Inbox, Sent, Drafts, Archive) + fast incremental delta.
  2. Beeper SMS / RCS / Matrix (BeeperTexts/index.db read-only SQLite + optional Peer Mesh fallback).
  3. Google Keep (local keep-bridge state.json cache).
  4. Gmail (via Antigravity-managed `gmail` CLI when present in PATH).
     - Full sweep across INBOX, DRAFT, STARRED, non-promo years, plus optional extra queries from rules.json.
     - Fast incremental delta via timestamp watermark.
  5. Google Drive (via Antigravity-managed `gdrive` CLI when present in PATH).
     - Full catalog of recent/starred Docs/Sheets/Slides/PDFs/folders plus optional folders from rules.json
       + text preview indexing for key documents; fast `--modified-after` delta.
  6. Google Calendar (via Antigravity-managed `gcalendar` CLI when present in PATH).

User-defined category matchers, campaign-to-action linkers, Gmail label queries, and Drive folders
can be configured in ~/.config/life-os/rules.json (or $LIFE_OS_RULES_FILE). See rules.example.json.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import email.utils
import html
import json
import os
import re
import shlex
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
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

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import life_mcp as lm
from mesh_peer_policy import find_mesh_credential, pick_desktop_peer

IS_WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if IS_WIN else 0

OTP_PATTERNS = re.compile(
    r"\b(verification code|one-time passcode|one-time code|security code|login code|"
    r"amazon otp|2fa code|auth code|sign-in code|passkey created|unsubscribe request sent|"
    r"do not share (it|this code)|never ask you for this code)\b",
    re.I,
)
PROMO_PATTERNS = re.compile(
    r"\b(unsubscribe|newsletter|sale ends|% off|limited time|black friday|cyber monday|"
    r"promo code|weekly digest|top stories|recommended for you|view in browser)\b",
    re.I,
)

CATEGORY_RULES: List[Tuple[str, int, re.Pattern]] = [
    (
        "deadlines",
        84,
        re.compile(
            r"\b(deadline|due date|due by|final notice|expires|expiring|hearing|"
            r"appointment|scheduled|rsvp|cutoff|renewal date|respond by)\b",
            re.I,
        ),
    ),
    (
        "government_and_records",
        82,
        re.compile(
            r"\b(foia|public records|records request|dmv|driver'?s? license|passport|"
            r"irs|tax return|1099|w-2|unemployment|benefits|medicaid|medicare|snap|"
            r"social security|voter registration|login\.gov|identity verification)\b",
            re.I,
        ),
    ),
    (
        "legal_and_privacy",
        80,
        re.compile(
            r"\b(ccpa|cpra|gdpr|data deletion|data erasure|opt-out|opt out|suppression|"
            r"data subject|dsar|dpo@|privacy@|summons|subpoena|court|attorney|counsel|"
            r"settlement|fdcpa|debt collection|credit report|fraud alert|data breach|"
            r"unauthorized|two-factor authentication has been turned off|"
            r"security info was deleted|billing address has been changed|"
            r"password changed|suspicious|account locked)\b",
            re.I,
        ),
    ),
    (
        "billing_and_banking",
        76,
        re.compile(
            r"\b(autopay|past due|overdraft|insufficient funds|shortfall|chargeback|"
            r"refund|invoice|receipt|billing|renewal|statement is available|"
            r"direct deposit|wire transfer|payment failed|dispute|account balance)\b",
            re.I,
        ),
    ),
    (
        "travel_and_appointments",
        72,
        re.compile(
            r"\b(flight|itinerary|reservation|boarding pass|hotel|ferry|car rental|"
            r"auto insurance|insurance policy|bill of sale|release of liability|"
            r"doctor|clinic|dental|vision|medical|lab results|prescription|pharmacy)\b",
            re.I,
        ),
    ),
    (
        "deliveries",
        64,
        re.compile(
            r"\b(out for delivery|package delivered|shipment|tracking number|"
            r"usps|ups|fedex|dhl|informed delivery|card has shipped|order shipped)\b",
            re.I,
        ),
    ),
    (
        "projects",
        52,
        re.compile(
            r"\b(github|pull request|cloudflare|tailscale|colab|antigravity|"
            r"deployment|build failed|ci/cd)\b",
            re.I,
        ),
    ),
]

ACTION_URGENCY_RE = re.compile(
    r"\b(action required|urgent|deadline|due by|due date|expires|expiring|final notice|"
    r"past due|respond by|please confirm|needs attention|further information needed|"
    r"verify your|appeal|rfi|determination|hearing|appointment|scheduled)\b",
    re.I,
)

DEFAULT_RULES_FILE = Path(
    os.environ.get("LIFE_OS_RULES_FILE") or os.path.expanduser("~/.config/life-os/rules.json")
)
_RULES_CACHE: Dict[str, Any] = {"mtime": None, "path": "", "data": None}


def _compile_pattern_list(patterns: Any) -> Optional[re.Pattern]:
    if isinstance(patterns, str):
        patterns = [patterns]
    if not isinstance(patterns, list):
        return None
    parts = [str(p).strip() for p in patterns if str(p).strip()]
    if not parts:
        return None
    try:
        return re.compile("|".join(f"(?:{p})" for p in parts), re.I)
    except re.error:
        return None


def load_user_rules() -> Dict[str, Any]:
    """Load optional user-defined classification rules & campaigns from ~/.config/life-os/rules.json."""
    rules_path = lm._expand_path(os.environ.get("LIFE_OS_RULES_FILE") or str(DEFAULT_RULES_FILE))
    mtime: Optional[float] = None
    try:
        if rules_path.exists():
            mtime = rules_path.stat().st_mtime
    except Exception:
        mtime = None

    if _RULES_CACHE["data"] is not None and _RULES_CACHE["path"] == str(rules_path) and _RULES_CACHE["mtime"] == mtime:
        return _RULES_CACHE["data"]

    cat_rules: List[Tuple[str, int, re.Pattern]] = list(CATEGORY_RULES)
    campaigns: List[Tuple[str, re.Pattern]] = []
    gmail_extra: List[Tuple[str, str, int]] = []
    gdrive_folders: List[Tuple[str, str]] = []

    if mtime is not None:
        try:
            raw = json.loads(rules_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for entry in raw.get("categories") or []:
                    if not isinstance(entry, dict):
                        continue
                    cname = str(entry.get("name") or "").strip()
                    score = int(entry.get("score") or 70)
                    pat = _compile_pattern_list(entry.get("patterns") or entry.get("pattern"))
                    if cname and pat:
                        cat_rules.append((cname, max(0, min(score, 100)), pat))

                for camp in raw.get("campaigns") or []:
                    if not isinstance(camp, dict):
                        continue
                    slug = str(camp.get("slug") or "").strip()
                    pat = _compile_pattern_list(camp.get("patterns") or camp.get("pattern"))
                    if slug and pat:
                        campaigns.append((slug, pat))

                for gq in raw.get("gmail_extra_queries") or []:
                    if not isinstance(gq, dict):
                        continue
                    tag = str(gq.get("tag") or "").strip()
                    query = str(gq.get("query") or "").strip()
                    lim = max(1, min(int(gq.get("max") or 150), 500))
                    if tag and query:
                        gmail_extra.append((tag, query, lim))

                for gf in raw.get("gdrive_folders") or []:
                    if not isinstance(gf, dict):
                        continue
                    fid = str(gf.get("id") or "").strip()
                    fname = str(gf.get("name") or fid).strip()
                    if fid and not fid.upper().startswith("REPLACE_"):
                        gdrive_folders.append((fid, fname))
        except Exception:
            pass

    parsed = {
        "category_rules": cat_rules,
        "campaign_anchors": campaigns,
        "gmail_extra_queries": gmail_extra,
        "gdrive_folders": gdrive_folders,
    }
    _RULES_CACHE.update({"mtime": mtime, "path": str(rules_path), "data": parsed})
    return parsed


def strip_html(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[\u200b-\u200f\u034f\ufeff]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def parse_any_date(raw: str) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    if re.match(r"^\d{13}$", s):
        return datetime.fromtimestamp(int(s) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if re.match(r"^\d{10}$", s):
        return datetime.fromtimestamp(int(s), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        # Clamp bogus future dates like 2049-04-16 to reasonable display if needed? Keep raw ISO.
        return s[:20] + ("Z" if len(s) == 19 else "")
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return s[:32]


def classify_item(
    source: str,
    sender: str,
    title: str,
    body: str,
    labels: str = "",
    mime_type: str = "",
    is_sent_by_me: bool = False,
) -> Tuple[str, int]:
    hay = f"{sender} {title} {body[:1200]} {labels}"
    lbl_low = (labels or "").lower()
    snd_low = (sender or "").lower()

    # Noise suppression: OTPs & shortcodes & bulk media blobs
    if source == "beeper":
        if OTP_PATTERNS.search(hay) or (re.fullmatch(r"\d{4,6}", (sender or "").strip()) and not ACTION_URGENCY_RE.search(hay)):
            if not re.search(r"(billing address|two-step|lab results|appointment|parking|fraud|unauthorized)", hay, re.I):
                return ("noise", 10)
        if is_sent_by_me and len(body.strip()) < 25:
            return ("personal_chat", 35)

    if source == "gdrive":
        mt = (mime_type or "").lower()
        if any(mt.startswith(p) for p in ("audio/", "video/", "image/")) and not re.search(r"(insurance|license|passport|receipt|title|bill of sale)", title, re.I):
            return ("noise", 12)
        if re.match(r"^\+1\d{10}", title or "") or "/takeout" in lbl_low:
            return ("noise", 15)

    if "category_promotions" in lbl_low or "category_social" in lbl_low or "newsletter" in lbl_low or "spam" in lbl_low:
        if not ACTION_URGENCY_RE.search(title):
            return ("noise", 12)

    if OTP_PATTERNS.search(title) and not re.search(r"(turned off|deleted|unauthorized|address has been changed)", hay, re.I):
        return ("noise", 15)

    best_cat = "reference_doc"
    best_score = 32

    for cat, base_score, pat in load_user_rules()["category_rules"]:
        if pat.search(hay):
            if base_score > best_score:
                best_cat = cat
                best_score = base_score

    if source == "beeper" and best_cat == "reference_doc":
        if not re.fullmatch(r"\d{4,6}", (sender or "").strip()):
            best_cat = "personal_chat"
            best_score = 62
        else:
            best_cat = "noise"
            best_score = 18

    if source == "gcalendar":
        best_cat = "deadlines"
        best_score = 88

    if source == "keep":
        if "to-do" in title.lower() or "todo" in title.lower() or "master" in title.lower():
            best_cat = "action_required"
            best_score = 84
        else:
            best_score = max(best_score, 55)

    if "inbox" in lbl_low or "draft" in lbl_low or "starred" in lbl_low:
        best_score = min(98, best_score + 10)
    if "draft" in lbl_low:
        best_cat = "action_required" if best_score >= 60 else best_cat
        best_score = max(best_score, 78)
    if ACTION_URGENCY_RE.search(f"{title} {body[:500]}"):
        best_score = min(99, best_score + 12)
        if best_cat == "reference_doc":
            best_cat = "action_required"

    if PROMO_PATTERNS.search(hay) and best_score < 68 and "noreply" in snd_low:
        return ("noise", 14)

    return (best_cat, min(100, max(0, best_score)))


def detect_linked_action(hay: str) -> str:
    for slug, pat in load_user_rules()["campaign_anchors"]:
        if pat.search(hay):
            return slug
    return ""


def upsert_correspondence(
    conn: sqlite3.Connection,
    *,
    source: str,
    external_id: str,
    thread_id: str = "",
    timestamp: str = "",
    sender_or_owner: str = "",
    recipients: str = "",
    title_or_subject: str = "",
    snippet_or_body: str = "",
    labels_or_path: str = "",
    url: str = "",
    mime_type: str = "",
    raw_meta: Optional[Dict[str, Any]] = None,
    is_delta_run: bool = True,
    is_sent_by_me: bool = False,
) -> Tuple[str, str]:
    """Insert/update correspondence_index idempotently. Returns ('inserted'|'updated', linked_slug)."""
    ts = parse_any_date(timestamp)
    clean_body = lm.mask_otp_text(strip_html(snippet_or_body)[:4000])
    title_or_subject = lm.mask_otp_text(title_or_subject)
    raw_meta = lm.mask_otp_codes(raw_meta) if raw_meta else raw_meta
    cat, score = classify_item(source, sender_or_owner, title_or_subject, clean_body, labels_or_path, mime_type, is_sent_by_me)
    linked = detect_linked_action(f"{sender_or_owner} {title_or_subject} {clean_body[:1000]}")
    now_ts = lm.utc_now_iso()

    existing = conn.execute(
        "SELECT id, triage_status, linked_action_slug FROM correspondence_index WHERE source = ? AND external_id = ?",
        (source, external_id),
    ).fetchone()

    # Recent high-signal items from last 7 days or delta arrivals start as 'new' for triage
    recent_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if existing:
        triage = existing["triage_status"]
        linked_final = existing["linked_action_slug"] or linked
        conn.execute(
            """
            UPDATE correspondence_index
            SET thread_id = CASE WHEN ? != '' THEN ? ELSE thread_id END,
                timestamp = CASE WHEN ? != '' THEN ? ELSE timestamp END,
                sender_or_owner = CASE WHEN ? != '' THEN ? ELSE sender_or_owner END,
                recipients = CASE WHEN ? != '' THEN ? ELSE recipients END,
                title_or_subject = CASE WHEN ? != '' THEN ? ELSE title_or_subject END,
                snippet_or_body = CASE WHEN length(?) > length(snippet_or_body) THEN ? ELSE snippet_or_body END,
                labels_or_path = CASE WHEN ? != '' THEN ? ELSE labels_or_path END,
                url = CASE WHEN ? != '' THEN ? ELSE url END,
                mime_type = CASE WHEN ? != '' THEN ? ELSE mime_type END,
                importance_score = MAX(importance_score, ?),
                category = CASE WHEN category = 'reference_doc' THEN ? ELSE category END,
                linked_action_slug = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                thread_id, thread_id, ts, ts, sender_or_owner, sender_or_owner,
                recipients, recipients, title_or_subject, title_or_subject,
                clean_body, clean_body, labels_or_path, labels_or_path,
                url, url, mime_type, mime_type, score, cat, linked_final, now_ts, existing["id"],
            ),
        )
        return ("updated", linked_final)

    if cat == "noise":
        triage = "archived"
    elif "draft" in (labels_or_path or "").lower():
        triage = "new"
    elif (is_delta_run or (ts and ts >= recent_cutoff)) and score >= 55 and source != "gdrive":
        triage = "new"
    else:
        triage = "triaged"

    conn.execute(
        """
        INSERT INTO correspondence_index(
            source, external_id, thread_id, timestamp, sender_or_owner, recipients,
            title_or_subject, snippet_or_body, labels_or_path, url, mime_type,
            importance_score, category, triage_status, linked_action_slug,
            raw_meta_json, ingested_at, updated_at
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source, external_id, thread_id, ts, sender_or_owner, recipients,
            title_or_subject, clean_body, labels_or_path, url, mime_type,
            score, cat, triage, linked, json.dumps(raw_meta or {}, default=str), now_ts, now_ts,
        ),
    )

    # Auto-attach fresh delta updates onto matching open action items!
    if is_delta_run and linked and ts >= recent_cutoff and cat != "noise":
        act = conn.execute(
            "SELECT slug, status, source_refs FROM action_items WHERE slug = ? AND status NOT IN ('done','dismissed')",
            (linked,),
        ).fetchone()
        if act:
            try:
                refs = json.loads(act["source_refs"] or "[]")
            except Exception:
                refs = []
            ref_obj = {"source": source, "id": external_id, "url": url, "label": (title_or_subject or clean_body[:60])[:80]}
            if not any(r.get("source") == source and r.get("id") == external_id for r in refs):
                refs.append(ref_obj)
                conn.execute(
                    "UPDATE action_items SET source_refs = ?, updated_at = ? WHERE slug = ?",
                    (json.dumps(refs[-12:]), now_ts, linked),
                )
                conn.execute(
                    "INSERT INTO action_events(action_slug, event_type, detail, created_at) VALUES(?, 'signal_linked', ?, ?)",
                    (linked, f"[{source.upper()}] {sender_or_owner}: {(title_or_subject or clean_body[:100])[:140]}", now_ts),
                )
    return ("inserted", linked)


def record_sync_state(
    conn: sqlite3.Connection,
    source: str,
    status: str,
    delta_count: int = 0,
    cursor: Optional[str] = None,
    error: str = "",
) -> None:
    total = conn.execute("SELECT COUNT(*) FROM correspondence_index WHERE source = ?", (source,)).fetchone()[0]
    existing = conn.execute("SELECT cursor FROM sync_state WHERE source = ?", (source,)).fetchone()
    cur_val = cursor if cursor is not None else (existing["cursor"] if existing else "")
    conn.execute(
        """
        INSERT INTO sync_state(source, cursor, total_ingested, last_delta_count, last_status, last_error, last_sync_at, host)
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
            cursor=excluded.cursor, total_ingested=excluded.total_ingested,
            last_delta_count=excluded.last_delta_count, last_status=excluded.last_status,
            last_error=excluded.last_error, last_sync_at=excluded.last_sync_at, host=excluded.host
        """,
        (source, cur_val, total, delta_count, status, error[:400], lm.utc_now_iso(), lm.hostname_id()),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# 1. FASTMAIL JMAP INGESTOR (Cross-Platform macOS + Windows + Linux)
# ---------------------------------------------------------------------------
def _get_op_secret(ref: str) -> str:
    env = dict(os.environ)
    tok_file = Path.home() / ".config" / "op" / "bot-service-token"
    if not env.get("OP_SERVICE_ACCOUNT_TOKEN") and tok_file.exists():
        env["OP_SERVICE_ACCOUNT_TOKEN"] = tok_file.read_text(encoding="utf-8").strip()
    raw_candidates = (
        [
            shutil.which("op.exe"),
            shutil.which("op"),
            str(Path(env.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "op.exe") if env.get("LOCALAPPDATA") else "",
            r"C:\Program Files\1Password CLI\op.exe",
        ]
        if IS_WIN
        else [shutil.which("op"), "/opt/homebrew/bin/op", "/usr/local/bin/op"]
    )
    op_bin = next((c for c in raw_candidates if c and Path(c).is_file()), "")
    if not op_bin:
        return ""
    try:
        proc = subprocess.run(
            [op_bin, "read", ref],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, env=env, timeout=10, creationflags=NO_WIN,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def _jmap_post(token: str, api_url: str, calls: List[Any]) -> Dict[str, Any]:
    body = json.dumps({
        "using": ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"],
        "methodCalls": calls,
    }).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def ingest_fastmail(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    op_vault = (os.environ.get("OP_VAULT") or "Bot").strip() or "Bot"
    op_ref = f"op://{op_vault}/Fastmail/jmap_token"
    token = (os.environ.get("FASTMAIL_API_TOKEN") or "").strip() or _get_op_secret(op_ref)
    if not token:
        record_sync_state(conn, "fastmail", "skipped", 0, error=f"No Fastmail JMAP token in FASTMAIL_API_TOKEN or {op_ref}")
        return {"source": "fastmail", "status": "skipped", "reason": "No JMAP token"}

    try:
        sreq = urllib.request.Request(
            "https://api.fastmail.com/jmap/session",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with urllib.request.urlopen(sreq, timeout=20) as resp:
            sess = json.loads(resp.read().decode("utf-8", errors="replace"))
        api_url = sess["apiUrl"]
        acct_id = sess["primaryAccounts"]["urn:ietf:params:jmap:mail"]

        mb_resp = _jmap_post(token, api_url, [["Mailbox/get", {"accountId": acct_id}, "m1"]])
        mailboxes = {m["id"]: m for m in mb_resp["methodResponses"][0][1].get("list", [])}
        skip_ids = [mid for mid, m in mailboxes.items() if m.get("role") in ("junk", "trash")]

        existing_sync = conn.execute("SELECT cursor, last_sync_at FROM sync_state WHERE source = 'fastmail'").fetchone()
        filt: Dict[str, Any] = {}
        if skip_ids:
            filt["inMailboxOtherThan"] = skip_ids
        if not full and existing_sync and existing_sync["last_sync_at"]:
            try:
                dt = datetime.strptime(existing_sync["last_sync_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                filt["after"] = (dt - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass

        inserted = 0
        updated = 0
        scanned = 0
        position = 0
        batch_size = 150
        max_total = 6000 if full else 400
        newest_ts = existing_sync["cursor"] if existing_sync else ""

        while scanned < max_total:
            q_resp = _jmap_post(
                token,
                api_url,
                [
                    [
                        "Email/query",
                        {
                            "accountId": acct_id,
                            "filter": filt,
                            "sort": [{"property": "receivedAt", "isAscending": False}],
                            "position": position,
                            "limit": batch_size,
                            "calculateTotal": True,
                        },
                        "q1",
                    ],
                    [
                        "Email/get",
                        {
                            "accountId": acct_id,
                            "#ids": {"resultOf": "q1", "name": "Email/query", "path": "/ids"},
                            "properties": [
                                "id", "threadId", "mailboxIds", "keywords",
                                "from", "to", "subject", "receivedAt", "preview",
                            ],
                        },
                        "g1",
                    ],
                ],
            )
            q_meta = q_resp["methodResponses"][0][1]
            emails = q_resp["methodResponses"][1][1].get("list", [])
            if not emails:
                break

            for em in emails:
                scanned += 1
                frm_list = em.get("from") or []
                frm = ", ".join(
                    f"{x.get('name','')} <{x.get('email','')}>".strip() if x.get("name") else (x.get("email") or "")
                    for x in frm_list[:2]
                )
                to_list = em.get("to") or []
                to_str = ", ".join((x.get("email") or "") for x in to_list[:3])
                mb_names = [mailboxes.get(mid, {}).get("name", mid) for mid in (em.get("mailboxIds") or {}).keys()]
                kws = list((em.get("keywords") or {}).keys())
                labels = ",".join(mb_names + [k.lstrip("$") for k in kws if k in ("$draft", "$flagged")])
                ts = em.get("receivedAt") or ""
                if ts > newest_ts:
                    newest_ts = ts
                mid = em.get("id", "")
                tid = em.get("threadId", "")
                url = f"https://app.fastmail.com/mail/Inbox/{tid}.{mid}" if tid and mid else "https://app.fastmail.com/mail/"
                st, _ = upsert_correspondence(
                    conn,
                    source="fastmail",
                    external_id=mid,
                    thread_id=tid,
                    timestamp=ts,
                    sender_or_owner=frm,
                    recipients=to_str,
                    title_or_subject=em.get("subject") or "(No Subject)",
                    snippet_or_body=em.get("preview") or "",
                    labels_or_path=labels,
                    url=url,
                    mime_type="message/rfc822",
                    raw_meta={"mailboxes": mb_names, "keywords": kws},
                    is_delta_run=not full,
                    is_sent_by_me="Sent" in mb_names,
                )
                if st == "inserted":
                    inserted += 1
                else:
                    updated += 1
            conn.commit()
            position += len(emails)
            total_avail = int(q_meta.get("total") or 0)
            if len(emails) < batch_size or (total_avail and position >= total_avail):
                break

        record_sync_state(conn, "fastmail", "ok", inserted, cursor=newest_ts)
        return {"source": "fastmail", "status": "ok", "scanned": scanned, "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "fastmail", "error", 0, error=str(exc))
        return {"source": "fastmail", "status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# 2. BEEPER TEXTS / SMS / RCS / MATRIX INGESTOR (Local SQLite + Peer Mesh fallback)
# ---------------------------------------------------------------------------
def _local_beeper_db_path() -> Path:
    if IS_WIN:
        return Path.home() / "AppData" / "Roaming" / "BeeperTexts" / "index.db"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "BeeperTexts" / "index.db"
    return Path.home() / ".config" / "BeeperTexts" / "index.db"


def _query_beeper_sqlite(db_path: Path, limit: int = 1000, since_ms: int = 0) -> List[Dict[str, Any]]:
    shm = Path(str(db_path) + "-shm")
    uri_mode = "mode=ro" if shm.exists() else "immutable=1"
    uri = f"file:{db_path.as_posix()}?{uri_mode}"
    c = sqlite3.connect(uri, uri=True, timeout=8.0)
    c.row_factory = sqlite3.Row
    try:
        rows = c.execute(
            """
            SELECT
                m.id AS row_id,
                m.roomID AS chatID,
                m.eventID AS messageID,
                m.senderContactID AS senderID,
                m.isSentByMe AS isSentByMe,
                m.protocol AS protocol,
                m.timestamp AS timestampMs,
                coalesce(m.text_content, json_extract(m.message, '$.text'), '') AS text,
                coalesce(json_extract(t.thread, '$.title'), m.senderContactID, '') AS chatTitle
            FROM mx_room_messages m
            LEFT JOIN threads t ON t.threadID = m.roomID
            WHERE m.isDeleted = 0
              AND m.timestamp > ?
              AND coalesce(m.text_content, json_extract(m.message, '$.text'), '') != ''
            ORDER BY m.timestamp DESC
            LIMIT ?
            """,
            (since_ms, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def _select_mesh_peer(peers_cfg: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
    self_peer = (peers_cfg.get("self") or lm.hostname_id()).strip()
    preferred = (os.environ.get("LIFE_OS_PEER") or "").strip()
    try:
        # Exact peer names only; only darwin/windows/linux daemons, preferring `"beeper": true`.
        name, info = pick_desktop_peer(dict(peers_cfg, self=self_peer), preferred, role="beeper")
    except ValueError as exc:
        print(f"[life_ingest] LIFE_OS_PEER: {exc}", file=sys.stderr)
        return "", None
    return (name, dict(info)) if info is not None else ("", None)


def _query_beeper_via_mesh(limit: int = 300, since_ms: int = 0) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    mesh_dir = Path.home() / ".config" / "antigravity-mesh"
    peers_f = mesh_dir / "peers.json"
    tok_f = mesh_dir / "token"
    # This machine's scoped client key (client_key / PEER_MESH_KEY) or the shared mesh token.
    token, _source = find_mesh_credential(tok_f)
    if not peers_f.exists() or not token:
        return None, ""
    try:
        peers = json.loads(peers_f.read_text(encoding="utf-8"))
        peer_name, peer_info = _select_mesh_peer(peers)
        if not peer_info or not peer_info.get("url"):
            return None, ""
        peer_url = str(peer_info["url"]).rstrip("/")
        remote_os = (peer_info.get("os") or "").strip().lower()
        is_remote_win = remote_os == "windows"
        remote_py = (peer_info.get("python") or "").strip() or ("python" if is_remote_win else "python3")

        py_code = (
            "import json,os,sqlite3,sys\n"
            "if sys.platform=='win32': p=os.path.expanduser('~/AppData/Roaming/BeeperTexts/index.db')\n"
            "elif sys.platform=='darwin': p=os.path.expanduser('~/Library/Application Support/BeeperTexts/index.db')\n"
            "else: p=os.path.expanduser('~/.config/BeeperTexts/index.db')\n"
            "if not os.path.exists(p): print('null'); raise SystemExit(0)\n"
            "m='mode=ro' if os.path.exists(p+'-shm') else 'immutable=1'\n"
            "c=sqlite3.connect(f'file:{p.replace(chr(92), \"/\")}?{m}',uri=True);c.row_factory=sqlite3.Row\n"
            f"r=[dict(x) for x in c.execute(\"SELECT m.id row_id,m.roomID chatID,m.eventID messageID,m.senderContactID senderID,m.isSentByMe isSentByMe,m.protocol protocol,m.timestamp timestampMs,coalesce(m.text_content,json_extract(m.message,'$.text'),'') text,coalesce(json_extract(t.thread,'$.title'),m.senderContactID,'') chatTitle FROM mx_room_messages m LEFT JOIN threads t ON t.threadID=m.roomID WHERE m.isDeleted=0 AND m.timestamp>{int(since_ms)} AND coalesce(m.text_content,json_extract(m.message,'$.text'),'')!='' ORDER BY m.timestamp DESC LIMIT {int(limit)}\").fetchall()]\n"
            "print(json.dumps(r))\n"
        )
        b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
        runner_expr = f"import base64;exec(base64.b64decode('{b64}').decode('utf-8'))"
        if is_remote_win:
            ps_q = "'" + remote_py.replace("'", "''") + "'"
            cmd = f"& {ps_q} -X utf8 -c \"{runner_expr}\""
        else:
            cmd = f"{shlex.quote(remote_py)} -X utf8 -c {shlex.quote(runner_expr)}"
        payload = json.dumps({"command": cmd, "timeout": 15}).encode("utf-8")
        req = urllib.request.Request(
            f"{peer_url}/v1/exec",
            data=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
                "X-Mesh-Client": "life-os-ingest",
                "X-Mesh-From": peers.get("self") or lm.hostname_id(),
            },
            method="POST",
        )
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        stdout = (data.get("stdout") or "").strip()
        return (json.loads(stdout) if stdout.startswith("[") else None), peer_name
    except Exception:
        return None, ""


def ingest_beeper(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    db_path = _local_beeper_db_path()
    existing = conn.execute("SELECT cursor FROM sync_state WHERE source = 'beeper'").fetchone()
    since_ms = 0
    if not full and existing and (existing["cursor"] or "").isdigit():
        since_ms = max(0, int(existing["cursor"]) - 600_000)

    try:
        rows: Optional[List[Dict[str, Any]]] = None
        via = "local_sqlite"
        if db_path.exists():
            rows = _query_beeper_sqlite(db_path, limit=2500 if full else 400, since_ms=since_ms)
        else:
            rows, mesh_peer = _query_beeper_via_mesh(limit=1000 if full else 300, since_ms=since_ms)
            via = f"mesh:{mesh_peer}" if mesh_peer else "mesh"

        if rows is None:
            record_sync_state(conn, "beeper", "skipped", 0, error="Beeper index.db not found locally or via mesh")
            return {"source": "beeper", "status": "skipped"}

        inserted, updated = 0, 0
        max_ms = int(existing["cursor"]) if existing and (existing["cursor"] or "").isdigit() else 0
        for r in rows:
            ts_ms = int(r.get("timestampMs") or 0)
            if ts_ms > max_ms:
                max_ms = ts_ms
            txt = (r.get("text") or "").strip()
            if not txt:
                continue
            chat_title = (r.get("chatTitle") or r.get("senderID") or "Unknown").strip()
            is_me = bool(r.get("isSentByMe"))
            proto = (r.get("protocol") or "beeper").strip()
            ext_id = str(r.get("messageID") or r.get("row_id"))
            sender_disp = f"Me → {chat_title}" if is_me else chat_title
            st, _ = upsert_correspondence(
                conn,
                source="beeper",
                external_id=ext_id,
                thread_id=str(r.get("chatID") or ""),
                timestamp=str(ts_ms),
                sender_or_owner=sender_disp,
                recipients=chat_title,
                title_or_subject=f"[{proto}] {chat_title}",
                snippet_or_body=txt,
                labels_or_path=f"beeper,{proto}",
                url="",
                mime_type="text/plain",
                raw_meta={"protocol": proto, "isSentByMe": is_me, "chatID": r.get("chatID")},
                is_delta_run=not full,
                is_sent_by_me=is_me,
            )
            if st == "inserted":
                inserted += 1
            else:
                updated += 1
        conn.commit()
        record_sync_state(conn, "beeper", "ok", inserted, cursor=str(max_ms))
        return {"source": "beeper", "status": "ok", "via": via, "scanned": len(rows), "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "beeper", "error", 0, error=str(exc))
        return {"source": "beeper", "status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# 3. GOOGLE KEEP LOCAL CACHE INGESTOR
# ---------------------------------------------------------------------------
def ingest_keep(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    cache_path = Path.home() / ".cache" / "keep-bridge" / "state.json"
    if not cache_path.exists():
        record_sync_state(conn, "keep", "skipped", 0, error="No ~/.cache/keep-bridge/state.json")
        return {"source": "keep", "status": "skipped"}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
        nodes = raw.get("nodes") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not isinstance(nodes, list):
            nodes = []
        # Map children (list items) to parent note IDs
        children_by_parent: Dict[str, List[Dict[str, Any]]] = {}
        top_notes: List[Dict[str, Any]] = []
        for n in nodes:
            if not isinstance(n, dict) or n.get("timestamps", {}).get("trashed", "").startswith("20"):
                continue
            if n.get("type") == "LIST_ITEM":
                pid = n.get("parentId", "")
                children_by_parent.setdefault(pid, []).append(n)
            elif n.get("type") in ("NOTE", "LIST"):
                top_notes.append(n)

        inserted, updated = 0, 0
        for n in top_notes:
            nid = n.get("id") or ""
            if not nid:
                continue
            archived = bool(n.get("isArchived"))
            if not full and archived:
                continue
            title = (n.get("title") or "").strip()
            body = (n.get("text") or "").strip()
            items = children_by_parent.get(nid, [])
            if items:
                lines = []
                for it in items:
                    chk = "☑" if it.get("checked") else "☐"
                    t = (it.get("text") or "").strip()
                    if t:
                        lines.append(f"{chk} {t}")
                body = "\n".join(lines)
            if not title and not body:
                continue
            ts = (n.get("timestamps") or {}).get("updated") or ""
            labels = "keep," + ("archived" if archived else "active") + (",pinned" if n.get("isPinned") else "")
            st, _ = upsert_correspondence(
                conn,
                source="keep",
                external_id=nid,
                timestamp=ts,
                sender_or_owner="Google Keep",
                title_or_subject=title or body[:60],
                snippet_or_body=body,
                labels_or_path=labels,
                url=f"https://keep.google.com/#NOTE/{nid}",
                mime_type="text/plain",
                raw_meta={"archived": archived, "pinned": bool(n.get("isPinned")), "type": n.get("type")},
                is_delta_run=not full,
            )
            if st == "inserted":
                inserted += 1
            else:
                updated += 1
        conn.commit()
        record_sync_state(conn, "keep", "ok", inserted, cursor=lm.utc_now_iso())
        return {"source": "keep", "status": "ok", "scanned": len(top_notes), "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "keep", "error", 0, error=str(exc))
        return {"source": "keep", "status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# 4. GMAIL INGESTOR (via Antigravity-managed `gmail` CLI)
# ---------------------------------------------------------------------------
def _extract_gmail_body(payload: Dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        return ""
    mime = (payload.get("mimeType") or "").lower()
    body_data = (payload.get("body") or {}).get("data")
    if body_data and mime in ("text/plain", "text/html", ""):
        try:
            raw = base64.urlsafe_b64decode(body_data + "===").decode("utf-8", errors="replace")
            return strip_html(raw) if mime == "text/html" else raw
        except Exception:
            pass
    parts = payload.get("parts") or []
    plain_chunks, html_chunks = [], []
    for p in parts:
        pm = (p.get("mimeType") or "").lower()
        txt = _extract_gmail_body(p)
        if not txt:
            continue
        if pm == "text/plain":
            plain_chunks.append(txt)
        else:
            html_chunks.append(txt)
    return "\n".join(plain_chunks) if plain_chunks else "\n".join(html_chunks)


def _hydrate_gmail_msg(gmail_bin: str, mid: str) -> Optional[Dict[str, Any]]:
    try:
        proc = subprocess.run(
            [gmail_bin, "readonly", "get", mid, "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=NO_WIN,
        )
        if proc.returncode != 0:
            return None
        d = json.loads(proc.stdout or "{}")
        headers = {h["name"].lower(): h["value"] for h in (d.get("payload") or {}).get("headers", []) if "name" in h}
        body = _extract_gmail_body(d.get("payload") or {}) or d.get("snippet") or ""
        return {
            "id": d.get("id") or mid,
            "threadId": d.get("threadId") or "",
            "historyId": d.get("historyId") or "",
            "internalDate": d.get("internalDate") or "",
            "labels": d.get("labelIds") or [],
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", "(No Subject)"),
            "date": headers.get("date", ""),
            "body": body[:3500],
            "snippet": d.get("snippet") or "",
        }
    except Exception:
        return None


def ingest_gmail(conn: sqlite3.Connection, full: bool = False, max_hydrate: int = 350) -> Dict[str, Any]:
    gmail_bin = shutil.which("gmail")
    if not gmail_bin:
        record_sync_state(conn, "gmail", "cli_unavailable", 0, error="gmail CLI only available inside Antigravity agent/automation shell")
        return {"source": "gmail", "status": "cli_unavailable", "reason": "Run inside Antigravity shell/automation for managed OAuth"}

    try:
        if full:
            queries = [
                ("inbox", "in:inbox", 100),
                ("drafts", "in:drafts", 50),
                ("starred", "is:starred", 50),
                ("2026_real", "after:2026/01/01 -category:promotions -category:social -in:spam -in:trash", 500),
                ("2025_real", "after:2025/01/01 before:2026/01/01 -category:promotions -category:social -in:spam -in:trash", 400),
                ("2024_real", "after:2024/01/01 before:2025/01/01 -category:promotions -category:social -in:spam -in:trash", 300),
                ("pre2024_imp", "before:2024/01/01 (is:important OR is:starred OR in:sent) -category:promotions -category:social -in:spam -in:trash", 300),
            ]
            queries.extend(load_user_rules()["gmail_extra_queries"])
        else:
            queries = [
                ("delta_recent", "newer_than:5d -category:promotions -category:social -in:spam -in:trash", 120),
                ("inbox", "in:inbox", 60),
                ("drafts", "in:drafts", 30),
            ]

        ordered_ids: List[str] = []
        seen_ids = set()
        # Keep snippet fallback for all discovered threads/messages
        fallback_snippets: Dict[str, Dict[str, Any]] = {}
        for tag, q, lim in queries:
            proc = subprocess.run(
                [gmail_bin, "readonly", "search", q, "--max", str(lim), "--json"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40, creationflags=NO_WIN,
            )
            if proc.returncode != 0:
                continue
            raw = json.loads(proc.stdout or "[]")
            items = raw if isinstance(raw, list) else (raw.get("messages") or [])
            for m in items:
                mid = str(m.get("id") or "")
                if mid and mid not in seen_ids:
                    seen_ids.add(mid)
                    ordered_ids.append(mid)
                    fallback_snippets[mid] = {"threadId": m.get("threadId", ""), "tag": tag}

        # Skip already-indexed messages in delta mode (unless inbox/draft)
        already = {
            r["external_id"]
            for r in conn.execute("SELECT external_id FROM correspondence_index WHERE source = 'gmail'").fetchall()
        }
        to_hydrate = [
            mid for mid in ordered_ids
            if mid not in already or fallback_snippets[mid]["tag"] in ("inbox", "drafts", "delta_recent")
        ][: (max_hydrate if full else 120)]

        hydrated: List[Dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            for res in ex.map(lambda mid: _hydrate_gmail_msg(gmail_bin, mid), to_hydrate):
                if res:
                    hydrated.append(res)

        inserted, updated = 0, 0
        max_hist = ""
        for h in hydrated:
            hid = str(h.get("historyId") or "")
            if hid and (not max_hist or int(hid) > int(max_hist or "0")):
                max_hist = hid
            lbls = ",".join(h.get("labels") or [])
            ts = h.get("internalDate") or h.get("date") or ""
            tid = h.get("threadId") or ""
            url = f"https://mail.google.com/mail/u/0/#all/{tid}" if tid else "https://mail.google.com/mail/u/0/#inbox"
            st, _ = upsert_correspondence(
                conn,
                source="gmail",
                external_id=h["id"],
                thread_id=tid,
                timestamp=ts,
                sender_or_owner=h.get("from", ""),
                recipients=h.get("to", ""),
                title_or_subject=h.get("subject", "(No Subject)"),
                snippet_or_body=h.get("body") or h.get("snippet") or "",
                labels_or_path=lbls,
                url=url,
                mime_type="message/rfc822",
                raw_meta={"labels": h.get("labels") or [], "historyId": hid},
                is_delta_run=not full,
                is_sent_by_me="SENT" in (h.get("labels") or []),
            )
            if st == "inserted":
                inserted += 1
            else:
                updated += 1
        conn.commit()

        # In full mode, also index historical thread snippets year-by-year (ultra-low quota, broad archive coverage)
        archive_threads_added = 0
        if full:
            hydrated_tids = {h.get("threadId") for h in hydrated if h.get("threadId")}
            existing_tids = {
                r["thread_id"]
                for r in conn.execute("SELECT DISTINCT thread_id FROM correspondence_index WHERE source = 'gmail' AND thread_id != ''").fetchall()
            }
            seen_tids = hydrated_tids | existing_tids
            year_sweeps = [
                ("2026", "after:2026/01/01 -category:promotions -category:social -in:spam -in:trash", "2026-06-01T00:00:00Z"),
                ("2025", "after:2025/01/01 before:2026/01/01 -category:promotions -category:social -in:spam -in:trash", "2025-07-01T00:00:00Z"),
                ("2024", "after:2024/01/01 before:2025/01/01 -category:promotions -category:social -in:spam -in:trash", "2024-07-01T00:00:00Z"),
                ("2023", "after:2023/01/01 before:2024/01/01 -category:promotions -category:social -in:spam -in:trash", "2023-07-01T00:00:00Z"),
                ("2022", "after:2022/01/01 before:2023/01/01 -category:promotions -category:social -in:spam -in:trash", "2022-07-01T00:00:00Z"),
                ("2020-2021", "after:2020/01/01 before:2022/01/01 -category:promotions -category:social -in:spam -in:trash", "2021-01-01T00:00:00Z"),
                ("pre-2020", "before:2020/01/01 (is:important OR in:sent) -category:promotions -category:social -in:spam -in:trash", "2019-01-01T00:00:00Z"),
            ]
            for yr, yq, approx_ts in year_sweeps:
                proc = subprocess.run(
                    [gmail_bin, "readonly", "threads", yq, "--max", "500", "--json"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40, creationflags=NO_WIN,
                )
                if proc.returncode != 0:
                    continue
                try:
                    tlist = json.loads(proc.stdout or "[]")
                except Exception:
                    continue
                for th in (tlist if isinstance(tlist, list) else []):
                    tid = str(th.get("id") or "")
                    snip = strip_html(th.get("snippet") or "")
                    if not tid or tid in seen_tids or not snip:
                        continue
                    seen_tids.add(tid)
                    st, _ = upsert_correspondence(
                        conn,
                        source="gmail",
                        external_id=f"thread:{tid}",
                        thread_id=tid,
                        timestamp=approx_ts,
                        sender_or_owner=f"Gmail Archive ({yr})",
                        title_or_subject=snip[:90],
                        snippet_or_body=snip,
                        labels_or_path=f"ARCHIVE,{yr}",
                        url=f"https://mail.google.com/mail/u/0/#all/{tid}",
                        mime_type="message/rfc822",
                        raw_meta={"archive_year": yr, "historyId": th.get("historyId", "")},
                        is_delta_run=False,
                    )
                    if st == "inserted":
                        archive_threads_added += 1
            conn.commit()

        record_sync_state(conn, "gmail", "ok", inserted + archive_threads_added, cursor=max_hist or lm.utc_now_iso())
        return {
            "source": "gmail",
            "status": "ok",
            "discovered": len(ordered_ids),
            "hydrated": len(hydrated),
            "archive_threads_added": archive_threads_added,
            "inserted": inserted,
            "updated": updated,
        }
    except Exception as exc:
        record_sync_state(conn, "gmail", "error", 0, error=str(exc))
        return {"source": "gmail", "status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# 5. GOOGLE DRIVE INGESTOR (via Antigravity-managed `gdrive` CLI)
# ---------------------------------------------------------------------------
def ingest_gdrive(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    gdrive_bin = shutil.which("gdrive")
    if not gdrive_bin:
        record_sync_state(conn, "gdrive", "cli_unavailable", 0, error="gdrive CLI only available inside Antigravity agent/automation shell")
        return {"source": "gdrive", "status": "cli_unavailable"}

    try:
        files_by_id: Dict[str, Dict[str, Any]] = {}

        def _run_gdrive(args: List[str], tag: str) -> None:
            proc = subprocess.run(
                [gdrive_bin] + args,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, creationflags=NO_WIN,
            )
            if proc.returncode != 0:
                return
            try:
                data = json.loads(proc.stdout or "[]")
            except Exception:
                return
            items = data if isinstance(data, list) else (data.get("files") or [])
            for f in items:
                fid = f.get("id")
                if not fid:
                    continue
                if fid not in files_by_id:
                    f["_tag"] = tag
                    files_by_id[fid] = f
                elif tag not in files_by_id[fid].get("_tag", ""):
                    files_by_id[fid]["_tag"] += f",{tag}"

        existing = conn.execute("SELECT last_sync_at FROM sync_state WHERE source = 'gdrive'").fetchone()
        if full or not existing or not existing["last_sync_at"]:
            _run_gdrive(["readonly", "recent", "--max", "200", "--json"], "recent")
            _run_gdrive(["readonly", "starred", "--json"], "starred")
            for ftype in ("document", "spreadsheet", "presentation", "pdf", "folder"):
                _run_gdrive(["readonly", "search", "--type", ftype, "--max", "250", "--json"], f"type:{ftype}")
            # Optionally sweep user-configured Drive folders from ~/.config/life-os/rules.json
            for fid, fname in load_user_rules()["gdrive_folders"]:
                _run_gdrive(["readonly", "ls", fid, "--max", "200", "--json"], f"folder:{fname}")
        else:
            since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _run_gdrive(["readonly", "search", "--modified-after", since, "--max", "150", "--json"], "delta")
            _run_gdrive(["readonly", "recent", "--max", "40", "--json"], "recent")

        # Export text previews for top high-value Google Docs / Markdown files (fast, bounded)
        text_previews: Dict[str, str] = {}
        export_candidates = [
            f for f in files_by_id.values()
            if f.get("mimeType") == "application/vnd.google-apps.document"
            or (f.get("name", "").endswith(".md") and not f.get("name", "").startswith("PXL_"))
        ]
        export_candidates.sort(key=lambda x: x.get("modifiedTime") or "", reverse=True)
        with tempfile.TemporaryDirectory() as tmpd:
            for f in export_candidates[:25]:
                fid = f["id"]
                outp = Path(tmpd) / f"{fid}.txt"
                if f.get("mimeType") == "application/vnd.google-apps.document":
                    cmd = [gdrive_bin, "readonly", "export", fid, str(outp), "--format", "txt"]
                else:
                    cmd = [gdrive_bin, "readonly", "download", fid, "--out", str(outp)]
                try:
                    p = subprocess.run(cmd, capture_output=True, timeout=15, creationflags=NO_WIN)
                    if p.returncode == 0 and outp.exists() and outp.stat().st_size < 500_000:
                        text_previews[fid] = outp.read_text(encoding="utf-8", errors="replace")[:2400]
                except Exception:
                    pass

        inserted, updated = 0, 0
        for fid, f in files_by_id.items():
            name = (f.get("name") or fid).strip()
            mt = (f.get("mimeType") or "").strip()
            mod = (f.get("modifiedTime") or "").strip()
            tag = f.get("_tag") or "gdrive"
            is_folder = mt == "application/vnd.google-apps.folder"
            url = (
                f"https://drive.google.com/drive/folders/{fid}"
                if is_folder
                else f"https://drive.google.com/file/d/{fid}/view"
            )
            snippet = text_previews.get(fid) or f"{mt} ({tag})"
            st, _ = upsert_correspondence(
                conn,
                source="gdrive",
                external_id=fid,
                timestamp=mod,
                sender_or_owner="Google Drive",
                title_or_subject=name,
                snippet_or_body=snippet,
                labels_or_path=tag,
                url=url,
                mime_type=mt,
                raw_meta={"size": f.get("size"), "mimeType": mt, "tag": tag},
                is_delta_run=not full,
            )
            if st == "inserted":
                inserted += 1
            else:
                updated += 1
        conn.commit()
        record_sync_state(conn, "gdrive", "ok", inserted, cursor=lm.utc_now_iso())
        return {"source": "gdrive", "status": "ok", "scanned": len(files_by_id), "previews_extracted": len(text_previews), "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "gdrive", "error", 0, error=str(exc))
        return {"source": "gdrive", "status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# 6. GOOGLE CALENDAR INGESTOR (via Antigravity-managed `gcalendar` CLI)
# ---------------------------------------------------------------------------
def ingest_gcalendar(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    gcal_bin = shutil.which("gcalendar")
    if not gcal_bin:
        record_sync_state(conn, "gcalendar", "cli_unavailable", 0, error="gcalendar CLI only available inside Antigravity agent/automation shell")
        return {"source": "gcalendar", "status": "cli_unavailable"}
    try:
        start = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT00:00:00Z")
        end = (datetime.now(timezone.utc) + timedelta(days=120)).strftime("%Y-%m-%dT23:59:59Z")
        proc = subprocess.run(
            [gcal_bin, "readonly", "events", "--start", start, "--end", end, "--max", "100", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WIN,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip()[:200])
        events = json.loads(proc.stdout or "[]")
        inserted, updated = 0, 0
        for ev in events:
            eid = ev.get("id") or ""
            if not eid:
                continue
            start_obj = ev.get("start") or {}
            when = start_obj.get("dateTime") or start_obj.get("date") or ""
            loc = ev.get("location") or ""
            desc = ev.get("description") or ""
            body = f"Location: {loc}\n{desc}".strip() if loc else desc
            st, _ = upsert_correspondence(
                conn,
                source="gcalendar",
                external_id=eid,
                timestamp=when,
                sender_or_owner=loc or "Google Calendar",
                title_or_subject=ev.get("summary") or "(Untitled Event)",
                snippet_or_body=body,
                labels_or_path="calendar,upcoming",
                url=ev.get("htmlLink") or "",
                mime_type="text/calendar",
                raw_meta={"start": start_obj, "end": ev.get("end"), "location": loc},
                is_delta_run=False,
            )
            if st == "inserted":
                inserted += 1
            else:
                updated += 1
        conn.commit()
        record_sync_state(conn, "gcalendar", "ok", inserted, cursor=lm.utc_now_iso())
        return {"source": "gcalendar", "status": "ok", "scanned": len(events), "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "gcalendar", "error", 0, error=str(exc))
        return {"source": "gcalendar", "status": "error", "error": str(exc)}


RETENTION_ENV = "LIFE_OS_CORRESPONDENCE_RETENTION_DAYS"


def correspondence_retention_days() -> int:
    """Days of mail / message / file index rows to keep; 0 (the default) keeps everything."""
    try:
        return max(int((os.environ.get(RETENTION_ENV) or "0").strip()), 0)
    except ValueError:
        return 0


def prune_correspondence(conn: sqlite3.Connection, days: Optional[int] = None) -> int:
    """Delete correspondence rows older than the retention window, keeping rows linked to a to-do.

    Opt-in (LIFE_OS_CORRESPONDENCE_RETENTION_DAYS). Set the same value on every peer: life_sync would
    otherwise bring pruned rows back from a peer that still has them.
    """
    days = correspondence_retention_days() if days is None else days
    if days <= 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute(
        "DELETE FROM correspondence_index WHERE timestamp GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*' "
        "AND timestamp < ? AND COALESCE(linked_action_slug, '') = ''",
        (cutoff,),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def run_ingestion(
    data_dir: Path,
    full: bool = False,
    local_only: bool = False,
    sources: Optional[List[str]] = None,
    max_gmail: int = 350,
) -> Dict[str, Any]:
    conn = lm.init_db(data_dir)
    all_sources = ["fastmail", "beeper", "keep"] if local_only else ["fastmail", "beeper", "keep", "gmail", "gdrive", "gcalendar"]
    if sources:
        all_sources = [s.strip().lower() for s in sources if s.strip()]

    t0 = time.time()
    results: Dict[str, Any] = {}
    dispatch = {
        "fastmail": lambda: ingest_fastmail(conn, full=full),
        "beeper": lambda: ingest_beeper(conn, full=full),
        "keep": lambda: ingest_keep(conn, full=full),
        "gmail": lambda: ingest_gmail(conn, full=full, max_hydrate=max_gmail),
        "gdrive": lambda: ingest_gdrive(conn, full=full),
        "gcalendar": lambda: ingest_gcalendar(conn, full=full),
    }
    for s in all_sources:
        if s in dispatch:
            results[s] = dispatch[s]()
    pruned = prune_correspondence(conn)

    total_indexed = conn.execute("SELECT COUNT(*) FROM correspondence_index").fetchone()[0]
    new_signals = conn.execute(
        "SELECT COUNT(*) FROM correspondence_index WHERE triage_status = 'new' AND category != 'noise' AND importance_score >= 45"
    ).fetchone()[0]
    conn.close()
    return {
        "ok": True,
        "mode": "full" if full else "delta",
        "host": lm.hostname_id(),
        "elapsed_sec": round(time.time() - t0, 2),
        "total_indexed": total_indexed,
        "new_signals": new_signals,
        "retention_pruned": pruned,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Life OS Multi-Source Ingestor")
    parser.add_argument("--data-dir", default=str(lm.DEFAULT_DATA_DIR))
    parser.add_argument("--full", action="store_true", help="Full historical audit sweep")
    parser.add_argument("--delta", action="store_true", help="Incremental delta update (default)")
    parser.add_argument("--local-only", action="store_true", help="Only directly accessible sources (Fastmail, Beeper, Keep)")
    parser.add_argument("--sources", default="", help="Comma-separated subset: fastmail,beeper,keep,gmail,gdrive,gcalendar")
    parser.add_argument("--max-gmail", type=int, default=350, help="Max Gmail messages to hydrate in full mode")
    parser.add_argument("--json", action="store_true")
    ns = parser.parse_args()

    srcs = [s for s in ns.sources.split(",") if s.strip()] if ns.sources else None
    out = run_ingestion(
        lm._expand_path(ns.data_dir),
        full=ns.full,
        local_only=ns.local_only,
        sources=srcs,
        max_gmail=ns.max_gmail,
    )
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
