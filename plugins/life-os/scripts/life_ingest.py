#!/usr/bin/env python3
"""
Life OS Multi-Source Full & Incremental Delta Ingestion Engine (v1.0.0).
100% Cross-Platform (macOS + Windows, Python 3.9+ stdlib only).

Sources:
  1. Fastmail JMAP (you@example.com + *@example.com via op://Bot/Fastmail/jmap_token)
     - Full archive pagination (Inbox, Sent, Drafts, Archive) + fast incremental delta.
  2. Beeper SMS / RCS / Matrix (BeeperTexts/index.db read-only SQLite + Peer Mesh fallback on Windows).
  3. Google Keep (local keep-bridge state.json cache).
  4. Gmail (via Antigravity-managed `gmail` CLI when present in PATH).
     - Full sweep across INBOX, DRAFT, STARRED, Vallecitos, Privacy-Sweep, SENT, & non-promo years.
     - Fast incremental delta via timestamp watermark.
  5. Google Drive (via Antigravity-managed `gdrive` CLI when present in PATH).
     - Full catalog of personal/project/Vallecitos/Inbox folders + Docs/Sheets/Slides/PDFs/Markdown
       + text preview indexing for key personal documents; fast `--modified-after` delta.
  6. Google Calendar (via Antigravity-managed `gcalendar` CLI when present in PATH).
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

IS_WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if IS_WIN else 0

OTP_PATTERNS = re.compile(
    r"\b(verification code|one-?time passcode|one-?time code|security code|login code|"
    r"amazon otp|2fa code|auth code|sign-?in code|passkey created|unsubscribe request sent|"
    r"do not share (it|this code|your code)|don['’]t share (it|this code|your code)|"
    r"never share this code|never ask you for this code|is your code for login|"
    r"your [a-z0-9 ._-]{0,24}code is\s+\d{4,8}|code is\s+\d{4,8}\b.*expires)\b",
    re.I,
)
BEEPER_BOT_NOISE_RE = re.compile(
    r"(@[a-z0-9_.-]*bot:beeper\.local|\bwas removed from the chat\b|\bleft the chat\b|\bjoined the chat\b)",
    re.I,
)
PROMO_PATTERNS = re.compile(
    r"\b(unsubscribe|newsletter|sale ends|% off|limited time|black friday|cyber monday|"
    r"promo code|weekly digest|top stories|recommended for you|view in browser)\b",
    re.I,
)

# Generic defaults kept clean in repo; user-specific rules/anchors/folders load from ~/.config/life-os/ingest_rules.json
USER_INGEST_RULES_PATH = Path.home() / ".config" / "life-os" / "ingest_rules.json"


def _load_user_ingest_rules() -> Dict[str, Any]:
    try:
        if USER_INGEST_RULES_PATH.is_file():
            data = json.loads(USER_INGEST_RULES_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


_USER_RULES = _load_user_ingest_rules()

CATEGORY_RULES: List[Tuple[str, int, re.Pattern]] = [
    (
        "legal_gov",
        86,
        re.compile(
            r"\b(unemployment|dws\.nm\.gov|login\.gov|idverify|consumer law|fdcpa|rosenthal|summons|"
            r"default judgment|writ of execution|settlement communication|wahealthplanfinder|"
            r"washingtonconnection|apple health|dshs|basic food|snap|medi-cal|benefitscal|"
            r"dol\.wa\.gov|enhanced driver|dmv\.|irs\.gov|1099-nec|"
            r"worksourcewa|votewa|chexsystems|experian|equifax|transunion|annualcreditreport)\b",
            re.I,
        ),
    ),
    (
        "foia_records",
        82,
        re.compile(
            r"\b(ipra|foia|govqa|justfoia|nextrequest|public records|pra request|records request|"
            r"4506-b|6104\(d\)|disclosure request)\b",
            re.I,
        ),
    ),
    (
        "financial",
        74,
        re.compile(
            r"\b(autopay|past due|overdraft|insufficient funds|shortfall|chargeback|refund|"
            r"venmo|robinhood|chime|paypal|paychex|"
            r"invoice|receipt|billing|renewal|statement is available|direct deposit|wire transfer)\b",
            re.I,
        ),
    ),
    (
        "health",
        72,
        re.compile(
            r"\b(function health|quest diagnostics|lab results|biomarker|healthcare|"
            r"coordinated care|prescription|pharmacy|doctor|clinic|dental|vision|medical)\b",
            re.I,
        ),
    ),
    (
        "travel_auto",
        70,
        re.compile(
            r"\b(auto insurance|aaa|insurance policy|bill of sale|release of liability|"
            r"flight|itinerary|reservation|ferry|hotel)\b",
            re.I,
        ),
    ),
    (
        "security_alert",
        68,
        re.compile(
            r"\b(unauthorized|two-factor authentication has been turned off|security info was deleted|"
            r"billing address has been changed|password changed|suspicious|account locked|"
            r"fraud alert|data breach|waiting for you to confirm|confirm .* 1password)\b",
            re.I,
        ),
    ),
    (
        "privacy_dsar",
        58,
        re.compile(
            r"\b(ccpa|cpra|gdpr|data deletion|data erasure|opt-out|opt out|suppression|"
            r"data subject|dsar|dpo@|privacy@|drop registry)\b",
            re.I,
        ),
    ),
    (
        "project",
        52,
        re.compile(
            r"\b(physproof|colab|antigravity|cloudflare|tailscale|mullvad|github|lean 4|mathlib)\b",
            re.I,
        ),
    ),
]

for _rc in _USER_RULES.get("category_rules") or []:
    try:
        if isinstance(_rc, dict) and _rc.get("category") and _rc.get("pattern"):
            CATEGORY_RULES.append((str(_rc["category"]), int(_rc.get("score") or 70), re.compile(str(_rc["pattern"]), re.I)))
    except Exception:
        pass

ACTION_URGENCY_RE = re.compile(
    r"\b(action required|urgent|deadline|due by|due date|expires|expiring|final notice|"
    r"past due|respond by|please confirm|waiting for you to (confirm|approve|accept|verify)|"
    r"confirm .* account|needs attention|further information needed|"
    r"verify your|appeal|rfi|determination|hearing|appointment|scheduled)\b",
    re.I,
)

CASE_ANCHORS: List[Tuple[str, re.Pattern]] = []
for _ca in _USER_RULES.get("case_anchors") or []:
    try:
        if isinstance(_ca, dict) and _ca.get("slug") and _ca.get("pattern"):
            CASE_ANCHORS.append((str(_ca["slug"]), re.compile(str(_ca["pattern"]), re.I)))
    except Exception:
        pass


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
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]", s):
        try:
            iso = s.replace(" ", "T")
            if iso.endswith("Z"):
                iso = iso[:-1] + "+00:00"
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            return s[:25]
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

    # Noise suppression: OTPs & shortcodes & bridge bot chatter & bulk media blobs
    if source == "beeper":
        if BEEPER_BOT_NOISE_RE.search(hay):
            return ("noise", 10)
        if OTP_PATTERNS.search(hay) or (re.fullmatch(r"\d{4,6}", (sender or "").strip()) and not ACTION_URGENCY_RE.search(hay)):
            if not re.search(r"(billing address|two-step|lab results|appointment|parking|fraud|unauthorized)", hay, re.I):
                return ("noise", 10)
        if is_sent_by_me and len(body.strip()) < 25:
            return ("personal_chat", 35)

    if source == "gdrive":
        mt = (mime_type or "").lower()
        if any(mt.startswith(p) for p in ("audio/", "video/", "image/")) and not re.search(r"(insurance|license|passport|receipt|title|bill of sale)", title, re.I):
            return ("noise", 12)
        if re.match(r"^\+1\d{10}", title or "") or "photos_backup_v0.2" in lbl_low or "/takeout" in lbl_low:
            return ("noise", 15)

    if "category_promotions" in lbl_low or "category_social" in lbl_low or "newsletter" in lbl_low or "spam" in lbl_low:
        if not ACTION_URGENCY_RE.search(title):
            return ("noise", 12)

    if OTP_PATTERNS.search(hay) and not re.search(r"(turned off|deleted|unauthorized|address has been changed)", hay, re.I):
        return ("noise", 15)

    best_cat = "reference_doc"
    best_score = 32

    for cat, base_score, pat in CATEGORY_RULES:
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
        best_cat = "deadline"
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
    for slug, pat in CASE_ANCHORS:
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
    clean_body = strip_html(snippet_or_body)[:4000]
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
        if cat == "noise" and triage == "new":
            triage = "archived"
        elif is_sent_by_me and triage == "new":
            triage = "triaged"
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
                importance_score = CASE WHEN ? = 'noise' THEN ? ELSE MAX(importance_score, ?) END,
                category = CASE WHEN ? = 'noise' OR category = 'reference_doc' THEN ? ELSE category END,
                triage_status = ?,
                linked_action_slug = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                thread_id, thread_id, ts, ts, sender_or_owner, sender_or_owner,
                recipients, recipients, title_or_subject, title_or_subject,
                clean_body, clean_body, labels_or_path, labels_or_path,
                url, url, mime_type, mime_type, cat, score, score, cat, cat, triage, linked_final, now_ts, existing["id"],
            ),
        )
        return ("updated", linked_final)

    if cat == "noise":
        triage = "archived"
    elif is_sent_by_me:
        triage = "triaged"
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
            "SELECT slug, status, source_refs, updated_at FROM action_items WHERE slug = ? AND status NOT IN ('done','dismissed')",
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
                upd_ts = lm.monotonic_utc_iso(act["updated_at"])
                conn.execute(
                    "UPDATE action_items SET source_refs = ?, updated_at = ? WHERE slug = ?",
                    (json.dumps(refs[-12:]), upd_ts, linked),
                )
                lm.log_action_event(
                    conn,
                    linked,
                    "signal_linked",
                    f"[{source.upper()}] {sender_or_owner}: {(title_or_subject or clean_body[:100])[:140]}",
                    actor="life-ingest",
                    created_at=upd_ts,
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
    existing = conn.execute("SELECT cursor, last_status, last_sync_at FROM sync_state WHERE source = ?", (source,)).fetchone()
    # Don't clobber an existing healthy sync status when running a local-only sweep where Google OAuth CLIs aren't in PATH
    if status == "cli_unavailable" and existing and existing["last_status"] == "ok" and existing["last_sync_at"]:
        return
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
# 1. FASTMAIL JMAP INGESTOR (Cross-Platform macOS + Windows)
# ---------------------------------------------------------------------------
OP_BOT_VAULT_ID = (os.environ.get("OP_BOT_VAULT_ID") or "").strip()
FASTMAIL_LOCAL_TOKEN_FILE = Path.home() / ".config" / "fastmail-bridge" / "jmap_token"
OP_COOLDOWN_FILE = Path.home() / ".cache" / "life-os" / "op_ratelimit_until.txt"


def _restrict_owner_only(path: Path) -> None:
    try:
        if IS_WIN:
            user = (os.environ.get("USERNAME") or "").strip()
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=8,
                    creationflags=NO_WIN,
                )
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def _write_local_fastmail_token(token: str) -> None:
    tok = (token or "").strip()
    if not tok:
        return
    try:
        FASTMAIL_LOCAL_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        if not IS_WIN:
            try:
                os.chmod(FASTMAIL_LOCAL_TOKEN_FILE.parent, 0o700)
            except OSError:
                pass
        tmp = FASTMAIL_LOCAL_TOKEN_FILE.with_suffix(".tmp")
        tmp.write_text(tok + "\n", encoding="utf-8")
        _restrict_owner_only(tmp)
        os.replace(tmp, FASTMAIL_LOCAL_TOKEN_FILE)
        _restrict_owner_only(FASTMAIL_LOCAL_TOKEN_FILE)
    except Exception:
        pass


def _read_local_fastmail_token() -> str:
    try:
        if FASTMAIL_LOCAL_TOKEN_FILE.is_file():
            return FASTMAIL_LOCAL_TOKEN_FILE.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return ""


def _op_in_cooldown() -> float:
    """Return remaining cooldown seconds if 1Password SA recently returned 429, else 0."""
    try:
        if OP_COOLDOWN_FILE.is_file():
            until = float(OP_COOLDOWN_FILE.read_text(encoding="utf-8").strip())
            rem = until - time.time()
            if rem > 0:
                return rem
    except Exception:
        pass
    return 0.0


def _set_op_cooldown(seconds: int = 3600) -> None:
    try:
        OP_COOLDOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        OP_COOLDOWN_FILE.write_text(str(time.time() + max(60, int(seconds))), encoding="utf-8")
    except Exception:
        pass


def _get_op_secret(ref: str) -> str:
    if _op_in_cooldown() > 0:
        return ""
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
        if proc.returncode == 0:
            return proc.stdout.strip()
        err_low = (proc.stderr or proc.stdout or "").lower()
        if "429" in err_low or "too many requests" in err_low or "rate limit" in err_low or "maximum number" in err_low:
            _set_op_cooldown(3600)
        return ""
    except Exception:
        return ""


def _get_fastmail_jmap_token(force_refresh: bool = False) -> Tuple[str, str]:
    """Return (token, source). Prefers env & ACL-restricted local cache to avoid burning 1P SA quota."""
    env_tok = (os.environ.get("FASTMAIL_API_TOKEN") or "").strip()
    if env_tok and not force_refresh:
        return env_tok, "env"
    if not force_refresh:
        local_tok = _read_local_fastmail_token()
        if local_tok:
            return local_tok, "local_cache"
    if _op_in_cooldown() > 0:
        return "", "op_cooldown"
    op_tok = _get_op_secret(f"op://{OP_BOT_VAULT_ID}/Fastmail/jmap_token")
    if op_tok:
        _write_local_fastmail_token(op_tok)
        return op_tok, "1password_cached"
    return "", "missing"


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
    token, tok_src = _get_fastmail_jmap_token(force_refresh=False)
    if not token:
        msg = (
            "1Password SA rate-limited (cooldown active) and ~/.config/fastmail-bridge/jmap_token not cached yet"
            if tok_src == "op_cooldown"
            else "No Fastmail JMAP token in ~/.config/fastmail-bridge/jmap_token or 1Password Bot/Fastmail"
        )
        record_sync_state(conn, "fastmail", "skipped", 0, error=msg)
        return {"source": "fastmail", "status": "skipped", "reason": msg}

    try:
        def _open_session(tok: str) -> Dict[str, Any]:
            sreq = urllib.request.Request(
                "https://api.fastmail.com/jmap/session",
                headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"},
            )
            with urllib.request.urlopen(sreq, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))

        try:
            sess = _open_session(token)
        except urllib.error.HTTPError as http_err:
            if http_err.code == 401 and tok_src == "local_cache":
                fresh_tok, _ = _get_fastmail_jmap_token(force_refresh=True)
                if fresh_tok and fresh_tok != token:
                    token = fresh_tok
                    sess = _open_session(token)
                else:
                    raise
            else:
                raise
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
# 2. BEEPER TEXTS / SMS / RCS / MATRIX INGESTOR (Mac local + Win Mesh fallback)
# ---------------------------------------------------------------------------
def _beeper_db_path() -> Path:
    return (
        Path.home() / "AppData" / "Roaming" / "BeeperTexts" / "index.db"
        if IS_WIN
        else Path.home() / "Library" / "Application Support" / "BeeperTexts" / "index.db"
    )


def _format_beeper_phone(raw: str) -> str:
    s = (raw or "").strip()
    digits = re.sub(r"[\s().-]", "", s)
    m = re.fullmatch(r"\+?1?(\d{3})(\d{3})(\d{4})", digits)
    if m:
        return f"({m.group(1)}) {m.group(2)}-{m.group(3)}"
    return s


def _beeper_proto_label(raw_proto: str, account_id: str = "") -> str:
    hay = f"{raw_proto or ''} {account_id or ''}".lower()
    if "gmessages" in hay or "sms" in hay or "rcs" in hay:
        return "SMS"
    if "whatsapp" in hay:
        return "WhatsApp"
    if "signal" in hay:
        return "Signal"
    if "imessage" in hay:
        return "iMessage"
    if "telegram" in hay:
        return "Telegram"
    if "instagram" in hay:
        return "Instagram"
    if "messenger" in hay or "facebook" in hay:
        return "Messenger"
    if "discord" in hay:
        return "Discord"
    return (raw_proto or "Beeper").strip() or "Beeper"


def _is_raw_matrix_id(s: str) -> bool:
    t = (s or "").strip()
    return bool(t.startswith("@") and (":beeper." in t or ":matrix." in t or ":messages." in t))


def _load_beeper_maps(c: sqlite3.Connection) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    """Return (room_title_map, room_proto_map, sender_name_map) from BeeperTexts index.db."""
    ident_by_key: Dict[Tuple[str, str], str] = {}
    ident_by_pid: Dict[str, str] = {}
    try:
        for r in c.execute("SELECT account_id, participant_id, identifier, identifier_type FROM participant_identifiers"):
            pid = (r["participant_id"] or "").strip()
            aid = (r["account_id"] or "").strip()
            ident = _format_beeper_phone(r["identifier"] or "")
            if pid and ident:
                if (aid, pid) not in ident_by_key or r["identifier_type"] == "phone":
                    ident_by_key[(aid, pid)] = ident
                if pid not in ident_by_pid or r["identifier_type"] == "phone":
                    ident_by_pid[pid] = ident
    except Exception:
        pass

    sender_name_map: Dict[str, str] = {}
    room_members: Dict[str, List[str]] = {}
    try:
        for r in c.execute(
            "SELECT account_id, room_id, id, full_name, nickname, is_self, is_network_bot FROM participants"
        ):
            pid = (r["id"] or "").strip()
            aid = (r["account_id"] or "").strip()
            rid = (r["room_id"] or "").strip()
            is_self = bool(r["is_self"])
            is_bot = bool(r["is_network_bot"])
            disp = (r["full_name"] or "").strip() or (r["nickname"] or "").strip()
            if not disp or _is_raw_matrix_id(disp):
                disp = ident_by_key.get((aid, pid)) or ident_by_pid.get(pid) or ""
            if pid and disp and not is_bot:
                if pid not in sender_name_map or (r["full_name"] or "").strip():
                    sender_name_map[pid] = disp
            if rid and not is_self and not is_bot and disp:
                lst = room_members.setdefault(rid, [])
                if disp not in lst:
                    lst.append(disp)
    except Exception:
        pass

    room_title_map: Dict[str, str] = {
        "!<note-to-self-room-id>": "Note to self",
    }
    room_proto_map: Dict[str, str] = {}
    try:
        for r in c.execute("SELECT threadID, accountID, thread FROM threads"):
            tid = (r["threadID"] or "").strip()
            aid = (r["accountID"] or "").strip()
            if not tid:
                continue
            room_proto_map[tid] = _beeper_proto_label("", aid)
            if tid in room_title_map:
                continue
            t_obj: Dict[str, Any] = {}
            try:
                t_obj = json.loads(r["thread"] or "{}")
            except Exception:
                t_obj = {}
            cand = (
                (t_obj.get("title") or "").strip()
                or (t_obj.get("name") or "").strip()
                or (t_obj.get("displayName") or "").strip()
            )
            if cand and not _is_raw_matrix_id(cand):
                room_title_map[tid] = cand
                continue
            members = room_members.get(tid) or []
            if members:
                room_title_map[tid] = ", ".join(members[:3]) + (f" +{len(members) - 3}" if len(members) > 3 else "")
                continue
            ch_disp = ((((t_obj.get("extra") or {}).get("bridge") or {}).get("channel") or {}).get("displayname") or "").strip()
            if ch_disp and not _is_raw_matrix_id(ch_disp):
                room_title_map[tid] = ch_disp
    except Exception:
        pass

    return room_title_map, room_proto_map, sender_name_map


def _query_beeper_sqlite(db_path: Path, limit: int = 1000, since_ms: int = 0) -> List[Dict[str, Any]]:
    shm = Path(str(db_path) + "-shm")
    uri_mode = "mode=ro" if shm.exists() else "immutable=1"
    uri = f"file:{db_path.as_posix()}?{uri_mode}"
    c = sqlite3.connect(uri, uri=True, timeout=8.0)
    c.row_factory = sqlite3.Row
    try:
        room_titles, room_protos, sender_names = _load_beeper_maps(c)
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
                coalesce(m.text_content, json_extract(m.message, '$.text'), '') AS text
            FROM mx_room_messages m
            WHERE m.isDeleted = 0
              AND m.timestamp > ?
              AND coalesce(m.text_content, json_extract(m.message, '$.text'), '') != ''
            ORDER BY m.timestamp DESC
            LIMIT ?
            """,
            (since_ms, limit),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            cid = str(d.get("chatID") or "")
            sid = str(d.get("senderID") or "")
            d["chatTitle"] = room_titles.get(cid) or sender_names.get(sid) or sid or "Unknown"
            d["senderName"] = sender_names.get(sid) or d["chatTitle"]
            d["protocol"] = _beeper_proto_label(str(d.get("protocol") or ""), room_protos.get(cid, ""))
            out.append(d)
        return out
    finally:
        c.close()


def _query_beeper_via_mesh(limit: int = 300, since_ms: int = 0) -> Optional[List[Dict[str, Any]]]:
    mesh_dir = Path.home() / ".config" / "antigravity-mesh"
    peers_f = mesh_dir / "peers.json"
    tok_f = mesh_dir / "token"
    if not peers_f.exists() or not tok_f.exists():
        return None
    try:
        peers = json.loads(peers_f.read_text(encoding="utf-8"))
        token = tok_f.read_text(encoding="utf-8").strip()
        mac_url = (peers.get("peers", {}).get("mac-host", {}).get("url") or "https://mac-host.your-tailnet.ts.net:8443").rstrip("/")
        py_code = (
            "import json,os,sqlite3;p=os.path.expanduser('~/Library/Application Support/BeeperTexts/index.db');"
            "m='mode=ro' if os.path.exists(p+'-shm') else 'immutable=1';"
            "c=sqlite3.connect(f'file:{p}?{m}',uri=True);c.row_factory=sqlite3.Row;"
            "ids={r['participant_id']:r['identifier'] for r in c.execute('SELECT participant_id,identifier FROM participant_identifiers') if r['participant_id'] and r['identifier']};"
            "pm={};rm={};"
            "\nfor r in c.execute('SELECT room_id,id,full_name,nickname,is_self,is_network_bot FROM participants'):\n"
            " d=(r['full_name'] or r['nickname'] or ids.get(r['id']) or '').strip()\n"
            " if r['id'] and d and not r['is_network_bot']: pm[r['id']]=d\n"
            " if r['room_id'] and not r['is_self'] and not r['is_network_bot'] and d: rm.setdefault(r['room_id'],[]).append(d)\n"
            "rt={};rp={}\n"
            "for r in c.execute('SELECT threadID,accountID,thread FROM threads'):\n"
            " tid=r['threadID'];rp[tid]=r['accountID'] or ''\n"
            " try: o=json.loads(r['thread'] or '{}')\n"
            " except Exception: o={}\n"
            " cand=(o.get('title') or o.get('name') or '').strip()\n"
            " if cand and not cand.startswith('@'): rt[tid]=cand\n"
            " elif rm.get(tid): rt[tid]=', '.join(dict.fromkeys(rm[tid][:3]))\n"
            " else: rt[tid]=((((o.get('extra') or {}).get('bridge') or {}).get('channel') or {}).get('displayname') or '').strip()\n"
            f"out=[]\nfor x in c.execute(\"SELECT m.id row_id,m.roomID chatID,m.eventID messageID,m.senderContactID senderID,m.isSentByMe isSentByMe,m.protocol protocol,m.timestamp timestampMs,coalesce(m.text_content,json_extract(m.message,'$.text'),'') text FROM mx_room_messages m WHERE m.isDeleted=0 AND m.timestamp>{int(since_ms)} AND coalesce(m.text_content,json_extract(m.message,'$.text'),'')!='' ORDER BY m.timestamp DESC LIMIT {int(limit)}\").fetchall():\n"
            " d=dict(x);cid=d['chatID'] or '';sid=d['senderID'] or ''\n"
            " d['chatTitle']=rt.get(cid) or pm.get(sid) or sid;d['senderName']=pm.get(sid) or d['chatTitle'];d['protocol']=d['protocol'] or rp.get(cid,'');out.append(d)\n"
            "print(json.dumps(out))"
        )
        payload = json.dumps({"command": f"/opt/homebrew/bin/python3 -c {json.dumps(py_code)}", "timeout": 15}).encode("utf-8")
        req = urllib.request.Request(
            f"{mac_url}/v1/exec",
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
        return json.loads(stdout) if stdout.startswith("[") else None
    except Exception:
        return None


def _messages_mesh_db_path() -> Path:
    env = os.environ.get("MESSAGES_MESH_DATA_DIR", "").strip()
    if env:
        return Path(env).expanduser() / "messages.db"
    if IS_WIN:
        la = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(la) / "messages-mesh" / "messages.db"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "messages-mesh" / "messages.db"
    if Path("/mnt/data/messages/messages.db").exists():
        return Path("/mnt/data/messages/messages.db")
    return Path.home() / ".local" / "share" / "messages-mesh" / "messages.db"


def _query_messages_mesh_sqlite(db_path: Path, limit: int = 1000, since_ms: int = 0) -> List[Dict[str, Any]]:
    shm = Path(str(db_path) + "-shm")
    uri_mode = "mode=ro" if shm.exists() else "mode=ro&immutable=1"
    c = sqlite3.connect(f"file:{db_path.as_posix()}?{uri_mode}", uri=True, timeout=8.0)
    c.row_factory = sqlite3.Row
    try:
        rows = c.execute(
            """
            SELECT m.id AS messageID, m.thread_key AS chatID, m.sender_e164 AS senderID,
                   m.sender_name AS senderName, m.direction AS direction, m.protocol AS protocol,
                   m.ts_ms AS timestampMs, m.body AS text, coalesce(t.display_name, m.sender_name, m.thread_key) AS chatTitle
            FROM messages m
            LEFT JOIN threads t ON m.thread_key = t.thread_key
            WHERE m.is_deleted = 0 AND m.ts_ms > ? AND trim(m.body) != ''
            ORDER BY m.ts_ms DESC LIMIT ?
            """,
            (since_ms, limit),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["isSentByMe"] = d.get("direction") == "out"
            out.append(d)
        return out
    finally:
        c.close()


def ingest_beeper(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    mesh_db = _messages_mesh_db_path()
    db_path = _beeper_db_path()
    existing = conn.execute("SELECT cursor FROM sync_state WHERE source IN ('messages','beeper') ORDER BY CASE WHEN source='messages' THEN 0 ELSE 1 END LIMIT 1").fetchone()
    since_ms = 0
    if not full and existing and (existing["cursor"] or "").isdigit():
        since_ms = max(0, int(existing["cursor"]) - 600_000)

    try:
        rows: Optional[List[Dict[str, Any]]] = None
        via = "messages_mesh_sqlite"
        out_source = "messages"
        if mesh_db.exists():
            rows = _query_messages_mesh_sqlite(mesh_db, limit=2500 if full else 500, since_ms=since_ms)
        elif db_path.exists():
            via = "local_beeper_sqlite"
            out_source = "beeper"
            rows = _query_beeper_sqlite(db_path, limit=2500 if full else 400, since_ms=since_ms)
        elif IS_WIN:
            via = "mesh_m-book"
            out_source = "beeper"
            rows = _query_beeper_via_mesh(limit=1000 if full else 300, since_ms=since_ms)

        if rows is None:
            record_sync_state(conn, out_source, "skipped", 0, error="messages.db not found locally")
            return {"source": out_source, "status": "skipped"}

        inserted, updated = 0, 0
        max_ms = int(existing["cursor"]) if existing and (existing["cursor"] or "").isdigit() else 0
        for r in rows:
            ts_ms = int(r.get("timestampMs") or 0)
            if ts_ms > max_ms:
                max_ms = ts_ms
            txt = (r.get("text") or "").strip()
            if not txt:
                continue
            chat_title = (r.get("chatTitle") or r.get("senderName") or r.get("senderID") or "Unknown").strip()
            sender_name = (r.get("senderName") or chat_title).strip()
            is_me = bool(r.get("isSentByMe"))
            proto = _beeper_proto_label(str(r.get("protocol") or ""), "")
            ext_id = str(r.get("messageID") or r.get("row_id"))
            sender_disp = f"Me → {chat_title}" if is_me else sender_name
            st, _ = upsert_correspondence(
                conn,
                source=out_source,
                external_id=ext_id,
                thread_id=str(r.get("chatID") or ""),
                timestamp=str(ts_ms),
                sender_or_owner=sender_disp,
                recipients=chat_title,
                title_or_subject=f"{chat_title} ({proto})" if proto and proto.lower() not in ("beeper", "messages") else chat_title,
                snippet_or_body=txt,
                labels_or_path=f"{out_source},{proto.lower()}",
                url="",
                mime_type="text/plain",
                raw_meta={"protocol": proto, "isSentByMe": is_me, "chatID": r.get("chatID"), "senderID": r.get("senderID"), "chatTitle": chat_title},
                is_delta_run=not full,
                is_sent_by_me=is_me,
            )
            if st == "inserted":
                inserted += 1
            else:
                updated += 1
        conn.commit()
        record_sync_state(conn, out_source, "ok", inserted, cursor=str(max_ms))
        return {"source": out_source, "status": "ok", "via": via, "scanned": len(rows), "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "messages", "error", 0, error=str(exc))
        return {"source": "messages", "status": "error", "error": str(exc)}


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
                ("vallecitos", "label:Vallecitos", 250),
                ("privacy", "label:Privacy-Sweep", 200),
            ]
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
            # Sweep any user-configured top-level folders from ~/.config/life-os/ingest_rules.json
            key_folders = [
                (str(f["id"]), str(f["name"]))
                for f in (_USER_RULES.get("gdrive_folders") or [])
                if isinstance(f, dict) and f.get("id") and f.get("name")
            ]
            for fid, fname in key_folders:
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
                        text_previews[fid] = outp.read_text(encoding="utf-8", errors="replace")[:8000]
                except Exception:
                    pass

        _git_junk_names = {"HEAD", "MERGE_RR", "COMMIT_EDITMSG", "FETCH_HEAD", "ORIG_HEAD", "index", "packed-refs", "main", "master"}
        _git_hex_re = re.compile(r"^[0-9a-f]{38,40}$")
        inserted, updated = 0, 0
        for fid, f in files_by_id.items():
            name = (f.get("name") or fid).strip()
            mt = (f.get("mimeType") or "").strip()
            if mt == "application/octet-stream" and (name in _git_junk_names or _git_hex_re.match(name)):
                continue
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
def _find_gcalendar_bin() -> Optional[str]:
    found = shutil.which("gcalendar")
    if found:
        return found
    cand = (
        Path.home() / ".gemini" / "antigravity" / "bin" / ("gcalendar.cmd" if IS_WIN else "gcalendar")
    )
    return str(cand) if cand.is_file() else None


def ingest_gcalendar(conn: sqlite3.Connection, full: bool = False) -> Dict[str, Any]:
    gcal_bin = _find_gcalendar_bin()
    if not gcal_bin:
        record_sync_state(conn, "gcalendar", "cli_unavailable", 0, error="gcalendar CLI only available inside Antigravity agent/automation shell")
        return {"source": "gcalendar", "status": "cli_unavailable"}
    try:
        start = (datetime.now(timezone.utc) - timedelta(days=45)).strftime("%Y-%m-%dT00:00:00Z")
        end = (datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%dT23:59:59Z")

        # Discover selected non-holiday calendars (Life, Family, etc.); fallback to primary
        calendars: List[Dict[str, Any]] = []
        cal_proc = subprocess.run(
            [gcal_bin, "readonly", "calendars", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=NO_WIN,
        )
        if cal_proc.returncode == 0 and (cal_proc.stdout or "").strip().startswith("["):
            try:
                for cal in json.loads(cal_proc.stdout):
                    cid = str(cal.get("id") or "")
                    if not cid or "#holiday@" in cid:
                        continue
                    if cal.get("selected") or cal.get("primary") or cal.get("accessRole") in ("owner", "writer"):
                        calendars.append({
                            "id": cid,
                            "name": cal.get("summary") or ("Primary" if cal.get("primary") else cid),
                            "color": cal.get("backgroundColor") or "",
                        })
            except Exception:
                calendars = []
        if not calendars:
            calendars = [{"id": "primary", "name": "Primary", "color": ""}]

        inserted, updated, scanned = 0, 0, 0
        for cal in calendars:
            cmd = [gcal_bin, "readonly", "events", "--start", start, "--end", end, "--max", "100", "--json"]
            if cal["id"] != "primary":
                cmd += ["--cal", cal["id"]]
            proc = subprocess.run(
                cmd,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WIN,
            )
            if proc.returncode != 0:
                if cal["id"] == calendars[0]["id"]:
                    raise RuntimeError((proc.stderr or proc.stdout or "gcalendar failed").strip()[:220])
                continue
            events = json.loads(proc.stdout or "[]")
            if not isinstance(events, list):
                continue
            scanned += len(events)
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
                    sender_or_owner=loc or cal["name"] or "Google Calendar",
                    title_or_subject=ev.get("summary") or "(Untitled Event)",
                    snippet_or_body=body,
                    labels_or_path=f"calendar,upcoming,{cal['name']}",
                    url=ev.get("htmlLink") or "",
                    mime_type="text/calendar",
                    raw_meta={
                        "start": start_obj,
                        "end": ev.get("end"),
                        "location": loc,
                        "calendar_name": cal["name"],
                        "calendar_color": cal["color"],
                        "event_type": ev.get("eventType") or "default",
                    },
                    is_delta_run=False,
                )
                if st == "inserted":
                    inserted += 1
                else:
                    updated += 1
        conn.commit()
        record_sync_state(conn, "gcalendar", "ok", inserted, cursor=lm.utc_now_iso())
        return {"source": "gcalendar", "status": "ok", "calendars": len(calendars), "scanned": scanned, "inserted": inserted, "updated": updated}
    except Exception as exc:
        record_sync_state(conn, "gcalendar", "error", 0, error=str(exc))
        return {"source": "gcalendar", "status": "error", "error": str(exc)}


def rescore_and_repair_correspondence(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Backfill Beeper contact names, fix Calendar ISO timestamps, suppress SENT/OTP noise, and surface newly urgent Inbox items."""
    now_ts = lm.utc_now_iso()
    recent_cutoff = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stats = {"beeper_renamed": 0, "noise_archived": 0, "sent_triaged": 0, "urgent_promoted": 0, "cal_fixed": 0}

    # 1. Backfill Beeper contact display names directly from BeeperTexts/index.db
    bp = _beeper_db_path()
    room_titles: Dict[str, str] = {}
    room_protos: Dict[str, str] = {}
    sender_names: Dict[str, str] = {}
    if bp.exists():
        shm = Path(str(bp) + "-shm")
        mode = "mode=ro" if shm.exists() else "immutable=1"
        bc = sqlite3.connect(f"file:{bp.as_posix()}?{mode}", uri=True, timeout=8.0)
        bc.row_factory = sqlite3.Row
        try:
            room_titles, room_protos, sender_names = _load_beeper_maps(bc)
        finally:
            bc.close()

    rows = conn.execute(
        """
        SELECT id, source, external_id, thread_id, timestamp, sender_or_owner, recipients,
               title_or_subject, snippet_or_body, labels_or_path, mime_type,
               importance_score, category, triage_status, raw_meta_json
        FROM correspondence_index
        """
    ).fetchall()

    for r in rows:
        src = r["source"]
        sender = r["sender_or_owner"] or ""
        title = r["title_or_subject"] or ""
        body = r["snippet_or_body"] or ""
        lbls = r["labels_or_path"] or ""
        ts = r["timestamp"] or ""
        triage = r["triage_status"] or "triaged"
        score = int(r["importance_score"] or 0)
        cat = r["category"] or "reference_doc"
        meta: Dict[str, Any] = {}
        try:
            meta = json.loads(r["raw_meta_json"] or "{}")
        except Exception:
            meta = {}

        new_sender, new_title, new_ts, new_lbls = sender, title, ts, lbls
        is_sent = False

        if src == "beeper":
            is_sent = bool(meta.get("isSentByMe")) or sender.startswith("Me →")
            cid = str(r["thread_id"] or meta.get("chatID") or "")
            raw_sid = str(meta.get("senderID") or "")
            if not raw_sid and sender.startswith("@"):
                raw_sid = sender
            chat_t = room_titles.get(cid) or sender_names.get(raw_sid) or ""
            snd_n = sender_names.get(raw_sid) or chat_t
            proto = _beeper_proto_label(str(meta.get("protocol") or ""), room_protos.get(cid, ""))
            if chat_t:
                cand_sender = f"Me → {chat_t}" if is_sent else (snd_n or chat_t)
                cand_title = f"{chat_t} ({proto})" if proto and proto.lower() != "beeper" else chat_t
                if cand_sender != sender or cand_title != title:
                    new_sender = cand_sender
                    new_title = cand_title
                    new_lbls = f"beeper,{proto.lower()}"
                    stats["beeper_renamed"] += 1
        elif src == "gmail":
            lbl_parts = {p.strip().upper() for p in lbls.split(",") if p.strip()}
            is_sent = "SENT" in lbl_parts and "INBOX" not in lbl_parts
        elif src == "fastmail":
            lbl_parts = {p.strip().lower() for p in lbls.split(",") if p.strip()}
            is_sent = "sent" in lbl_parts and "inbox" not in lbl_parts
        elif src == "gcalendar":
            st_obj = meta.get("start") or {}
            raw_when = st_obj.get("dateTime") or st_obj.get("date") or ts
            fixed_ts = parse_any_date(raw_when)
            if fixed_ts and fixed_ts != ts:
                new_ts = fixed_ts
                stats["cal_fixed"] += 1

        new_cat, new_score = classify_item(src, new_sender, new_title, body, new_lbls, r["mime_type"] or "", is_sent)
        new_triage = triage

        if new_cat == "noise" and triage == "new":
            new_triage = "archived"
            stats["noise_archived"] += 1
        elif is_sent and triage == "new":
            new_triage = "triaged"
            stats["sent_triaged"] += 1
        elif (
            src in ("gmail", "fastmail")
            and not is_sent
            and "inbox" in new_lbls.lower()
            and new_ts >= recent_cutoff
            and new_score >= 78
            and score < 60
            and triage == "triaged"
        ):
            new_triage = "new"
            stats["urgent_promoted"] += 1

        final_score = new_score if new_cat == "noise" else max(score, new_score)
        final_cat = new_cat if (new_cat == "noise" or cat == "reference_doc" or new_score > score) else cat

        if (
            new_sender != sender
            or new_title != title
            or new_ts != ts
            or new_lbls != lbls
            or final_score != score
            or final_cat != cat
            or new_triage != triage
        ):
            conn.execute(
                """
                UPDATE correspondence_index
                SET sender_or_owner = ?, title_or_subject = ?, timestamp = ?, labels_or_path = ?,
                    importance_score = ?, category = ?, triage_status = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_sender, new_title, new_ts, new_lbls, final_score, final_cat, new_triage, now_ts, r["id"]),
            )
    conn.commit()
    return stats


def run_ingestion(
    data_dir: Path,
    full: bool = False,
    local_only: bool = False,
    sources: Optional[List[str]] = None,
    max_gmail: int = 350,
    rescore: bool = False,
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
    if rescore:
        results["rescore"] = rescore_and_repair_correspondence(conn)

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
    parser.add_argument("--rescore", action="store_true", help="Backfill Beeper contact names and re-score existing correspondence")
    parser.add_argument("--json", action="store_true")
    ns = parser.parse_args()

    srcs = [s for s in ns.sources.split(",") if s.strip()] if ns.sources else None
    out = run_ingestion(
        Path(ns.data_dir),
        full=ns.full,
        local_only=ns.local_only,
        sources=srcs,
        max_gmail=ns.max_gmail,
        rescore=ns.rescore,
    )
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
