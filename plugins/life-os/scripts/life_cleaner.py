#!/usr/bin/env python3
"""
Life OS Inbox Zero & Auto-Clean Engine (v3.5.0) — Cross-Platform (Linux + macOS + Windows, stdlib-only).

Lossless, 100%-undoable Inbox Auto-Cleaner across:
  1. Fastmail (pure-Python JMAP Inbox -> Archive)
  2. Text Messages (`messages-mesh` local `messagesd` HTTP daemon on 127.0.0.1:18793)
  3. Gmail (authenticated via `gmail` OAuth CLI shim when available,
     or dispatched via an explicit user-triggered bounded micro-playbook)

Safety Invariants:
  - ARCHIVE ONLY — never deletes or trashes any email or text message.
  - 0-token background cron: `run_auto_clean_tick` never spawns `agy -p` LLM sessions.
  - 10-minute grace window (`min_age_minutes`) so fresh 2FA/OTP codes never vanish before use.
  - Protects real human text conversations, pinned chats, Note to self, starred/flagged emails,
    drafts, active action-required messages, and user-defined VIP whitelist rules.
  - Full per-item audit log (`cleanup_items`) with 1-click Undo (`restore_item`) & Whitelist.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WIN = 0x08000000 if IS_WINDOWS else 0

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"

# Older versions shipped Auto-Clean switched on and stored that default in every database, so a stored
# auto_clean_enabled=true is no evidence of a choice. Only this key, written when the user flips the
# switch, turns scheduled cleaning on.
AUTO_CLEAN_OPT_IN_KEY = "auto_clean_opt_in"

# Kept in a row of their own: the settings row syncs as a whole, so saving a sweep time there could bring
# back a switch that was turned off on another machine in the meantime.
LAST_RUN_KEYS = ("last_auto_clean_at", "last_gmail_clean_at")

DEFAULT_CONFIG: Dict[str, Any] = {
    "auto_clean_enabled": False,  # opt-in: see AUTO_CLEAN_OPT_IN_KEY
    "mode": "action_only",  # conservative | action_only | aggressive
    "channels": {"gmail": True, "fastmail": True, "messages": True},
    "mark_read_on_archive": True,
    "interval_minutes": 720,  # Twice daily (every 12h) for Fastmail, Messages & Gmail
    "gmail_ai_interval_minutes": 720,
    "min_age_minutes": 10,
    "last_auto_clean_at": "",
    "last_gmail_clean_at": "",
}

DEFAULT_WHITELIST: List[Tuple[str, str, str]] = [
    ("messages", "Note to self", "Personal scratch chat"),
]


def _norm_channel(ch: str) -> str:
    c = (ch or "").strip().lower()
    if c in ("messages", "sms", "texts") or c.startswith("beep"):
        return "messages"
    return c

# ---------- Actionability Classification Patterns ----------

STRONG_KEEP_RE = re.compile(
    r"\b("
    r"action required|needs? your attention|needs? attention|further information needed|"
    r"haven['’]t heard back|will auto-?close|auto-?close in \d+|"
    r"verify your (email|request|identity|opt-out)|verification link|confirm your (email|opt-out|request)|"
    r"you must (fill out|complete|respond|verify|submit)|please (complete|fill out|reply|respond|sign|return)|"
    r"final notice|past due|overdue|payment failed|insufficient funds|shortfall|"
    r"new message from bbb|rfi|determination|appeal deadline|hearing notice|summons|"
    r"two-factor authentication has been turned off|2fa has been disabled|"
    r"unrecognized device|suspicious sign-?in|unauthorized access|"
    r"new lab results are ready|declaration of commercial purpose|"
    r"your records are ready|ready for download"
    r")\b",
    re.I,
)

OTP_RE = re.compile(
    r"\b("
    r"verification code|one-?time (passcode|code|password)|security code|login code|"
    r"passkey code|sudo email verification|auth(entication)? code|sign-?in code|"
    r"will never ask you for this code|do not share (it|this code)|"
    r"your [a-z0-9 ]{2,20} code is"
    r")\b",
    re.I,
)

PROMO_SURVEY_RE = re.compile(
    r"\b("
    r"how would you rate|take a minute to leave|provide feedback|share your feedback|"
    r"save and share on|weekly digest|daily digest|top stories|recommended for you|"
    r"limited time|% off|promo code|black friday|cyber monday|sale ends|"
    r"special offer|newsletter|we appreciate your business|unsubscribe request sent|"
    r"you['’]re on t-satellite|thanks for visiting|leave us a review|g\.page/r/"
    r")\b",
    re.I,
)

RECEIPT_SHIPPING_RE = re.compile(
    r"\b("
    r"thank you for your .*purchase|order confirmed|order confirmation|"
    r"shipped \d+ item|has shipped|out for delivery|item delivered|package delivered|"
    r"your parking session .* ended|thanks for parking|reservation .* is confirmed|"
    r"statement is (now )?available|your daily futures and event contract|"
    r"your .* statement is ready|e-?statement|monthly statement|"
    r"payment received|receipt for your|invoice paid|card ending in \d{4} is ready"
    r")\b",
    re.I,
)

AUTO_ACK_RESOLVED_RE = re.compile(
    r"\b("
    r"we['’]ve received your (message|complaint|request|inquiry)|"
    r"we received your (request|message|complaint|inquiry)|"
    r"thank you for (reaching out|contacting|submitting|filing)|"
    r"report has been submitted|complaint submitted|inquiry has been processed|"
    r"we have deleted your .*account|your data has been deleted|deletion request .* complete|"
    r"there['’]s no separate .* account to delete|haven['’]t touched your active account|"
    r"a passkey was added|password for your .* has been changed|"
    r"two-step verification has been enabled|2-factor authentication method was updated|"
    r"was granted access to your linked google account|"
    r"your subscription has changed|please download your two-factor|please set your password|"
    r"you will no longer be able to use|new case\b|informal dispute resolution web form"
    r")\b",
    re.I,
)

AUTOMATED_SENDER_RE = re.compile(
    r"(no-?reply|noreply|donotreply|auto-?reply|notifications?@|alerts?@|updates?@|"
    r"shipment-tracking@|newsletter@|marketing@|promo@|digest@|mailer@|billing@|"
    r"feedback@|survey@|team@mobbin\.com|hello@1password\.com)",
    re.I,
)

TOLL_FREE_RE = re.compile(r"^\+?1?\s*\(?(800|833|844|855|866|877|888)\)?[-.\s]?\d{3}[-.\s]?\d{4}$")
GMAIL_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
SHORTCODE_RE = re.compile(r"^\d{3,6}$")
RAW_PHONE_RE = re.compile(r"^\+?1?\s*\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hostname_id() -> str:
    import socket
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
    if "mac-host" in raw or "macbook" in raw or IS_MAC:
        return "linux-arm-host" if sys.platform.startswith("linux") else "mac-host"
    return raw


# ---------- Schema & Config Persistence ----------

def ensure_cleaner_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cleaner_config (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS cleaner_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_type TEXT NOT NULL DEFAULT 'never_archive',
            channel TEXT NOT NULL DEFAULT 'all',
            pattern TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(rule_type, channel, pattern)
        );

        CREATE TABLE IF NOT EXISTS cleanup_runs (
            clean_id TEXT PRIMARY KEY,
            trigger TEXT NOT NULL DEFAULT 'manual_sweep',
            mode TEXT NOT NULL DEFAULT 'action_only',
            channels_json TEXT NOT NULL DEFAULT '[]',
            dry_run INTEGER NOT NULL DEFAULT 0,
            scanned_count INTEGER NOT NULL DEFAULT 0,
            archived_count INTEGER NOT NULL DEFAULT 0,
            kept_count INTEGER NOT NULL DEFAULT 0,
            errors_json TEXT NOT NULL DEFAULT '[]',
            host TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL DEFAULT '',
            finished_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_cleanup_runs_started ON cleanup_runs(started_at DESC);

        CREATE TABLE IF NOT EXISTS cleanup_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            clean_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            external_id TEXT NOT NULL,
            thread_id TEXT NOT NULL DEFAULT '',
            sender TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL DEFAULT '',
            preview TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            verdict TEXT NOT NULL DEFAULT 'archive',
            bucket TEXT NOT NULL DEFAULT '',
            confidence INTEGER NOT NULL DEFAULT 80,
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'archived',
            actioned_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_cleanup_items_clean ON cleanup_items(clean_id, status);
        CREATE INDEX IF NOT EXISTS idx_cleanup_items_chan ON cleanup_items(channel, external_id);
        """
    )
    # Seed default config if empty
    if not conn.execute("SELECT 1 FROM cleaner_config WHERE key = 'settings'").fetchone():
        conn.execute(
            "INSERT INTO cleaner_config(key, value_json, updated_at) VALUES('settings', ?, ?)",
            (json.dumps(DEFAULT_CONFIG), utc_now_iso()),
        )
    # Seed default whitelist rules once
    if conn.execute("SELECT COUNT(*) FROM cleaner_rules").fetchone()[0] == 0:
        now = utc_now_iso()
        for ch, pat, note in DEFAULT_WHITELIST:
            conn.execute(
                "INSERT OR IGNORE INTO cleaner_rules(rule_type, channel, pattern, note, created_at) VALUES('never_archive', ?, ?, ?, ?)",
                (ch, pat, note, now),
            )
    conn.commit()


def get_cleaner_config(conn: sqlite3.Connection) -> Dict[str, Any]:
    ensure_cleaner_schema(conn)
    row = conn.execute("SELECT value_json FROM cleaner_config WHERE key = 'settings'").fetchone()
    cfg = dict(DEFAULT_CONFIG)
    if row and row["value_json"]:
        try:
            loaded = json.loads(row["value_json"])
            if isinstance(loaded, dict):
                cfg.update(loaded)
                if isinstance(loaded.get("channels"), dict):
                    merged_ch = dict(DEFAULT_CONFIG["channels"])
                    for raw_k, raw_v in loaded["channels"].items():
                        nk = _norm_channel(raw_k)
                        if nk in merged_ch:
                            merged_ch[nk] = bool(raw_v)
                    cfg["channels"] = merged_ch
        except Exception:
            pass
    # Both must be true: an older version on another machine can only switch the first one off.
    opted_in = cfg.get(AUTO_CLEAN_OPT_IN_KEY) is True and cfg.get("auto_clean_enabled") is True
    cfg["auto_clean_enabled"] = cfg[AUTO_CLEAN_OPT_IN_KEY] = opted_in
    runs = conn.execute("SELECT value_json FROM cleaner_config WHERE key = 'last_runs'").fetchone()
    if runs:
        try:
            for k, v in json.loads(runs["value_json"]).items():
                if k in LAST_RUN_KEYS:
                    cfg[k] = max(str(v or ""), str(cfg.get(k) or ""))
        except Exception:
            pass
    return cfg


def save_cleaner_config(conn: sqlite3.Connection, patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = get_cleaner_config(conn)
    if patch.get("auto_clean_enabled") is not None:
        cfg["auto_clean_enabled"] = cfg[AUTO_CLEAN_OPT_IN_KEY] = patch["auto_clean_enabled"] is True
    runs = {k: patch[k] for k in LAST_RUN_KEYS if patch.get(k) is not None}
    if runs:
        cfg.update(runs)
        conn.execute(
            "INSERT INTO cleaner_config(key, value_json, updated_at) VALUES('last_runs', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (json.dumps({k: cfg.get(k) or "" for k in LAST_RUN_KEYS}), utc_now_iso()),
        )
        if not set(patch) - set(LAST_RUN_KEYS):
            conn.commit()
            return cfg
    for k in ("mode", "mark_read_on_archive", "interval_minutes", "gmail_ai_interval_minutes", "min_age_minutes"):
        if k in patch and patch[k] is not None:
            cfg[k] = patch[k]
    if isinstance(patch.get("channels"), dict):
        ch = dict(cfg.get("channels") or DEFAULT_CONFIG["channels"])
        for raw_k, raw_v in patch["channels"].items():
            nk = _norm_channel(raw_k)
            if nk in ("gmail", "fastmail", "messages"):
                ch[nk] = bool(raw_v)
        cfg["channels"] = ch
    if cfg.get("mode") not in ("conservative", "action_only", "aggressive"):
        cfg["mode"] = "action_only"
    cfg["interval_minutes"] = max(15, min(int(cfg.get("interval_minutes") or 720), 1440))
    cfg["gmail_ai_interval_minutes"] = max(60, min(int(cfg.get("gmail_ai_interval_minutes") or 720), 1440))
    cfg["min_age_minutes"] = max(0, min(int(cfg.get("min_age_minutes") or 10), 1440))
    conn.execute(
        "INSERT INTO cleaner_config(key, value_json, updated_at) VALUES('settings', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (json.dumps(cfg), utc_now_iso()),
    )
    conn.commit()
    return cfg


def list_cleaner_rules(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    ensure_cleaner_schema(conn)
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM cleaner_rules ORDER BY rule_type ASC, channel ASC, pattern ASC"
        ).fetchall()
    ]


def add_cleaner_rule(conn: sqlite3.Connection, rule_type: str, pattern: str, channel: str = "all", note: str = "") -> Dict[str, Any]:
    ensure_cleaner_schema(conn)
    rt = "always_archive" if rule_type == "always_archive" else "never_archive"
    nk = _norm_channel(channel)
    ch = nk if nk in ("all", "gmail", "fastmail", "messages") else "all"
    pat = (pattern or "").strip()
    if not pat:
        raise ValueError("pattern is required")
    conn.execute(
        "INSERT OR REPLACE INTO cleaner_rules(rule_type, channel, pattern, note, created_at) VALUES(?, ?, ?, ?, ?)",
        (rt, ch, pat, (note or "").strip(), utc_now_iso()),
    )
    conn.commit()
    return {"ok": True, "rule_type": rt, "channel": ch, "pattern": pat, "rules": list_cleaner_rules(conn)}


def delete_cleaner_rule(conn: sqlite3.Connection, rule_id: int) -> Dict[str, Any]:
    ensure_cleaner_schema(conn)
    row = conn.execute(
        "SELECT rule_type, channel, pattern FROM cleaner_rules WHERE id = ?",
        (int(rule_id),),
    ).fetchone()
    conn.execute("DELETE FROM cleaner_rules WHERE id = ?", (int(rule_id),))
    if row:
        try:
            conn.execute(
                "INSERT INTO sync_tombstones(entity_type, entity_key, deleted_at) VALUES('cleaner_rule', ?, ?) "
                "ON CONFLICT(entity_type, entity_key) DO UPDATE SET deleted_at=excluded.deleted_at",
                (f"{row['rule_type']}|{row['channel']}|{row['pattern']}", utc_now_iso()),
            )
        except Exception:
            pass
    conn.commit()
    return {"ok": True, "deleted_id": int(rule_id), "rules": list_cleaner_rules(conn)}


# ---------- Fastmail JMAP Helpers ----------

OP_BOT_VAULT_ID = (os.environ.get("OP_BOT_VAULT_ID") or "").strip()
FASTMAIL_LOCAL_TOKEN_FILE = Path.home() / ".config" / "fastmail-bridge" / "jmap_token"
OP_COOLDOWN_FILE = Path.home() / ".cache" / "life-os" / "op_ratelimit_until.txt"


def _op_in_cooldown() -> float:
    try:
        if OP_COOLDOWN_FILE.is_file():
            until = float(OP_COOLDOWN_FILE.read_text(encoding="utf-8").strip())
            rem = until - datetime.now(timezone.utc).timestamp()
            if rem > 0:
                return rem
    except Exception:
        pass
    return 0.0


def _set_op_cooldown(seconds: int = 3600) -> None:
    try:
        OP_COOLDOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        OP_COOLDOWN_FILE.write_text(str(datetime.now(timezone.utc).timestamp() + max(60, int(seconds))), encoding="utf-8")
    except Exception:
        pass


def _read_local_fastmail_token() -> str:
    try:
        if FASTMAIL_LOCAL_TOKEN_FILE.is_file():
            return FASTMAIL_LOCAL_TOKEN_FILE.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return ""


def _write_local_fastmail_token(token: str) -> None:
    tok = (token or "").strip()
    if not tok:
        return
    try:
        FASTMAIL_LOCAL_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        if not IS_WINDOWS:
            try:
                os.chmod(FASTMAIL_LOCAL_TOKEN_FILE.parent, 0o700)
            except OSError:
                pass
        tmp = FASTMAIL_LOCAL_TOKEN_FILE.with_suffix(".tmp")
        tmp.write_text(tok + "\n", encoding="utf-8")
        if IS_WINDOWS:
            user = (os.environ.get("USERNAME") or "").strip()
            if user:
                subprocess.run(
                    ["icacls", str(tmp), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=8, creationflags=NO_WIN,
                )
        else:
            os.chmod(tmp, 0o600)
        os.replace(tmp, FASTMAIL_LOCAL_TOKEN_FILE)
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
        if IS_WINDOWS
        else [shutil.which("op"), "/opt/homebrew/bin/op", "/usr/local/bin/op"]
    )
    op_bin = next((c for c in raw_candidates if c and Path(c).is_file()), "")
    if not op_bin:
        return ""
    try:
        proc = subprocess.run(
            [op_bin, "read", ref],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            creationflags=NO_WIN,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
        err_low = (proc.stderr or proc.stdout or "").lower()
        if "429" in err_low or "too many requests" in err_low or "rate limit" in err_low or "maximum number" in err_low:
            _set_op_cooldown(3600)
        return ""
    except Exception:
        return ""


def _get_fastmail_jmap_token() -> str:
    env_tok = (os.environ.get("FASTMAIL_API_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    local_tok = _read_local_fastmail_token()
    if local_tok:
        return local_tok
    op_tok = _get_op_secret(f"op://{OP_BOT_VAULT_ID}/Fastmail/jmap_token")
    if op_tok:
        _write_local_fastmail_token(op_tok)
        return op_tok
    return ""


def _fastmail_session() -> Tuple[str, str, str, Dict[str, Dict[str, Any]]]:
    token = _get_fastmail_jmap_token()
    if not token:
        raise RuntimeError("Fastmail JMAP token unavailable (~/.config/fastmail-bridge/jmap_token or 1Password Bot/Fastmail)")
    req = urllib.request.Request(
        "https://api.fastmail.com/jmap/session",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        sess = json.loads(resp.read().decode("utf-8", errors="replace"))
    api_url = sess["apiUrl"]
    acct_id = sess["primaryAccounts"]["urn:ietf:params:jmap:mail"]
    mb_resp = _jmap_post(token, api_url, [["Mailbox/get", {"accountId": acct_id}, "m0"]])
    mailboxes = {m["id"]: m for m in mb_resp["methodResponses"][0][1].get("list", [])}
    return token, api_url, acct_id, mailboxes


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


def fetch_fastmail_inbox(limit: int = 80) -> List[Dict[str, Any]]:
    token, api_url, acct_id, mailboxes = _fastmail_session()
    inbox_id = next((mid for mid, m in mailboxes.items() if m.get("role") == "inbox"), "")
    if not inbox_id:
        return []
    res = _jmap_post(
        token,
        api_url,
        [
            [
                "Email/query",
                {
                    "accountId": acct_id,
                    "filter": {"inMailbox": inbox_id},
                    "sort": [{"property": "receivedAt", "isAscending": False}],
                    "limit": min(max(int(limit), 1), 150),
                },
                "q0",
            ],
            [
                "Email/get",
                {
                    "accountId": acct_id,
                    "#ids": {"resultOf": "q0", "name": "Email/query", "path": "/ids"},
                    "properties": ["id", "threadId", "from", "to", "subject", "receivedAt", "preview", "keywords", "mailboxIds"],
                },
                "g0",
            ],
        ],
    )
    emails = res["methodResponses"][1][1].get("list", [])
    out: List[Dict[str, Any]] = []
    for em in emails:
        frm_list = em.get("from") or []
        frm = ", ".join(
            f"{x.get('name', '')} <{x.get('email', '')}>".strip() if x.get("name") else (x.get("email") or "")
            for x in frm_list[:2]
        )
        kws = set((em.get("keywords") or {}).keys())
        eid = em.get("id", "")
        tid = em.get("threadId", "")
        out.append({
            "channel": "fastmail",
            "external_id": eid,
            "thread_id": tid,
            "sender": frm,
            "subject": em.get("subject") or "(No Subject)",
            "preview": em.get("preview") or "",
            "timestamp": em.get("receivedAt") or "",
            "url": f"https://app.fastmail.com/mail/Inbox/{tid}.{eid}" if tid and eid else "https://app.fastmail.com/mail/",
            "is_starred": "$flagged" in kws,
            "is_draft": "$draft" in kws,
            "is_unread": "$seen" not in kws,
            "live": True,
        })
    return out


def archive_fastmail_ids(ids: List[str], mark_read: bool = True) -> Dict[str, Any]:
    if not ids:
        return {"ok": True, "archived": [], "failed": {}}
    token, api_url, acct_id, mailboxes = _fastmail_session()
    inbox_id = next((mid for mid, m in mailboxes.items() if m.get("role") == "inbox"), "")
    archive_id = next((mid for mid, m in mailboxes.items() if m.get("role") == "archive"), "")
    if not inbox_id or not archive_id:
        raise RuntimeError(f"Fastmail Inbox ({inbox_id}) or Archive ({archive_id}) mailbox not found")
    updates: Dict[str, Any] = {}
    for eid in ids:
        patch: Dict[str, Any] = {
            f"mailboxIds/{inbox_id}": None,
            f"mailboxIds/{archive_id}": True,
        }
        if mark_read:
            patch["keywords/$seen"] = True
        updates[eid] = patch
    res = _jmap_post(token, api_url, [["Email/set", {"accountId": acct_id, "update": updates}, "a0"]])
    resp_obj = res["methodResponses"][0][1]
    updated = list((resp_obj.get("updated") or {}).keys())
    not_updated = resp_obj.get("notUpdated") or {}
    return {"ok": True, "archived": updated, "failed": not_updated}


def restore_fastmail_ids(ids: List[str]) -> Dict[str, Any]:
    if not ids:
        return {"ok": True, "restored": [], "failed": {}}
    token, api_url, acct_id, mailboxes = _fastmail_session()
    inbox_id = next((mid for mid, m in mailboxes.items() if m.get("role") == "inbox"), "")
    archive_id = next((mid for mid, m in mailboxes.items() if m.get("role") == "archive"), "")
    updates: Dict[str, Any] = {}
    for eid in ids:
        updates[eid] = {
            f"mailboxIds/{inbox_id}": True,
            f"mailboxIds/{archive_id}": None,
        }
    res = _jmap_post(token, api_url, [["Email/set", {"accountId": acct_id, "update": updates}, "r0"]])
    resp_obj = res["methodResponses"][0][1]
    return {"ok": True, "restored": list((resp_obj.get("updated") or {}).keys()), "failed": resp_obj.get("notUpdated") or {}}


# ---------- Messages Mesh Helpers (self-hosted messagesd on 127.0.0.1:18793) ----------

def _messagesd_req(method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Optional[Dict[str, Any]]:
    url = "http://127.0.0.1:18793" + path
    raw = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    if raw is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=raw, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def fetch_messages_unarchived(limit: int = 60) -> List[Dict[str, Any]]:
    lim = min(max(int(limit), 1), 100)
    md = _messagesd_req("GET", f"/v1/threads?bucket=all&limit={lim}")
    if not md or not md.get("ok"):
        return []
    out_m: List[Dict[str, Any]] = []
    for t in md.get("threads") or []:
        if t.get("bucket") == "archived":
            continue
        tk = t.get("thread_key") or ""
        if not tk:
            continue
        title = (t.get("display_name") or tk).strip()
        parts = t.get("participants") or []
        phone = parts[0] if parts else ""
        proto = (t.get("protocol_hint") or "sms").upper()
        out_m.append({
            "channel": "messages",
            "external_id": tk,
            "thread_id": tk,
            "sender": title or phone or tk,
            "phone": phone,
            "network": f"Messages ({proto})",
            "subject": f"[{proto}] {title or phone}",
            "preview": t.get("last_preview") or "",
            "timestamp": str(t.get("last_msg_ts_ms") or ""),
            "url": "",
            "is_pinned": bool(t.get("pinned")),
            "is_unread": int(t.get("unread_count") or 0) > 0,
            "unread_count": int(t.get("unread_count") or 0),
            "is_group": bool(t.get("is_group")),
            "is_bot": t.get("bucket") == "codes_bots",
            "is_self_chat": title.lower() == "note to self",
            "live": True,
        })
    return out_m


def archive_messages_ids(ids: List[str], mark_read: bool = True) -> Dict[str, Any]:
    if not ids:
        return {"ok": True, "archived": [], "failed": {}}
    if not _messagesd_req("GET", "/healthz"):
        return {"ok": False, "archived": [], "failed": {tid: "messagesd_unavailable" for tid in ids}}
    ok, fail = [], {}
    for tid in ids:
        res = _messagesd_req("PATCH", f"/v1/threads/{urllib.parse.quote(tid, safe='')}", {"archived": True, "mark_read": bool(mark_read)})
        if res and res.get("ok"):
            ok.append(tid)
        else:
            fail[tid] = str((res or {}).get("error") or "messagesd_archive_failed")
    return {"ok": len(fail) == 0, "archived": ok, "failed": fail}


def restore_messages_ids(ids: List[str]) -> Dict[str, Any]:
    if not ids:
        return {"ok": True, "restored": [], "failed": {}}
    if not _messagesd_req("GET", "/healthz"):
        return {"ok": False, "restored": [], "failed": {tid: "messagesd_unavailable" for tid in ids}}
    ok, fail = [], {}
    for tid in ids:
        res = _messagesd_req("PATCH", f"/v1/threads/{urllib.parse.quote(tid, safe='')}", {"archived": False})
        if res and res.get("ok"):
            ok.append(tid)
        else:
            fail[tid] = str((res or {}).get("error") or "messagesd_restore_failed")
    return {"ok": len(fail) == 0, "restored": ok, "failed": fail}


# ---------- Gmail Helpers (Direct CLI shim when available, Cached Index fallback otherwise) ----------

def _gmail_cli_path() -> Optional[str]:
    found = shutil.which("gmail")
    if found:
        return found
    ext = ".cmd" if IS_WINDOWS else ""
    home = Path.home()
    for cand in (
        home / ".gemini" / "antigravity" / "bin" / f"gmail{ext}",
        home / ".gemini" / "config" / "plugins" / "gmail" / "skills" / "gmail" / "scripts" / f"gmail{ext}",
    ):
        if cand.is_file():
            return str(cand)
    return None


def fetch_gmail_inbox(conn: sqlite3.Connection, limit: int = 50) -> Tuple[List[Dict[str, Any]], bool]:
    """Returns (items, is_live). Uses live `gmail` CLI when available, else cached INBOX index."""
    gbin = _gmail_cli_path()
    if gbin:
        try:
            proc = subprocess.run(
                [gbin, "readonly", "search", "in:inbox", "--max", str(min(max(int(limit), 1), 80)), "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=NO_WIN,
            )
            if proc.returncode == 0 and proc.stdout.strip().startswith("["):
                id_rows = json.loads(proc.stdout)
                # Also get readable table headers in one call (fast)
                tbl = subprocess.run(
                    [gbin, "readonly", "search", "in:inbox", "--max", str(min(max(int(limit), 1), 80))],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                    creationflags=NO_WIN,
                )
                # Map cached metadata from correspondence_index where available for rich previews
                mids = [r.get("id") for r in id_rows if r.get("id")]
                cached: Dict[str, Dict[str, Any]] = {}
                if mids:
                    qs = ",".join("?" for _ in mids)
                    for cr in conn.execute(
                        f"SELECT external_id, sender_or_owner, title_or_subject, snippet_or_body, timestamp, labels_or_path, url FROM correspondence_index WHERE source='gmail' AND external_id IN ({qs})",
                        mids,
                    ).fetchall():
                        cached[cr["external_id"]] = dict(cr)
                # Parse table lines as fallback for brand-new messages not yet ingested
                tbl_map: Dict[str, Tuple[str, str, str]] = {}
                for line in (tbl.stdout or "").splitlines():
                    parts = re.split(r"\s{2,}", line.strip())
                    if len(parts) >= 4 and re.fullmatch(r"[0-9a-f]{12,20}", parts[0]):
                        tbl_map[parts[0]] = (parts[1], parts[2], parts[3])
                out: List[Dict[str, Any]] = []
                for r in id_rows:
                    mid = r.get("id", "")
                    tid = r.get("threadId", "") or mid
                    c = cached.get(mid)
                    trow = tbl_map.get(mid)
                    lbls = (c["labels_or_path"] if c else "INBOX").upper()
                    out.append({
                        "channel": "gmail",
                        "external_id": mid,
                        "thread_id": tid,
                        "sender": (c["sender_or_owner"] if c else (trow[0] if trow else "")),
                        "subject": (c["title_or_subject"] if c else (trow[1] if trow else "(Gmail message)")),
                        "preview": (c["snippet_or_body"][:300] if c else ""),
                        "timestamp": (c["timestamp"] if c else (trow[2] if trow else "")),
                        "url": (c["url"] if c else f"https://mail.google.com/mail/u/0/#all/{tid}"),
                        "is_starred": "STARRED" in lbls,
                        "is_draft": "DRAFT" in lbls,
                        "is_unread": "UNREAD" in lbls,
                        "live": True,
                    })
                return out, True
        except Exception:
            pass

    # Fallback: read INBOX-labeled messages from correspondence_index (excluding already archived by cleaner)
    already_archived = {
        r[0]
        for r in conn.execute(
            "SELECT external_id FROM cleanup_items WHERE channel = 'gmail' AND status = 'archived'"
        ).fetchall()
    }
    rows = conn.execute(
        """
        SELECT external_id, thread_id, sender_or_owner, title_or_subject,
               substr(snippet_or_body, 1, 320) AS snippet_or_body, timestamp, labels_or_path, url
        FROM correspondence_index
        WHERE source = 'gmail' AND upper(labels_or_path) LIKE '%INBOX%'
        ORDER BY timestamp DESC LIMIT ?
        """,
        (min(max(int(limit), 1), 100),),
    ).fetchall()
    out = []
    for r in rows:
        if r["external_id"] in already_archived:
            continue
        lbls = (r["labels_or_path"] or "").upper()
        out.append({
            "channel": "gmail",
            "external_id": r["external_id"],
            "thread_id": r["thread_id"] or r["external_id"],
            "sender": r["sender_or_owner"] or "",
            "subject": r["title_or_subject"] or "(No Subject)",
            "preview": r["snippet_or_body"] or "",
            "timestamp": r["timestamp"] or "",
            "url": r["url"] or f"https://mail.google.com/mail/u/0/#all/{r['thread_id'] or r['external_id']}",
            "is_starred": "STARRED" in lbls,
            "is_draft": "DRAFT" in lbls,
            "is_unread": "UNREAD" in lbls,
            "live": False,
        })
    return out, False


def archive_gmail_direct(ids: List[str], mark_read: bool = True) -> Optional[Dict[str, Any]]:
    gbin = _gmail_cli_path()
    if not gbin or not ids:
        return None
    remove_lbls = "INBOX,UNREAD" if mark_read else "INBOX"
    # Batch in chunks of 40
    archived: List[str] = []
    failed: Dict[str, str] = {i: "not a Gmail message id" for i in ids if not GMAIL_ID_RE.fullmatch(str(i))}
    ids = [i for i in ids if i not in failed]
    for i in range(0, len(ids), 40):
        chunk = ids[i : i + 40]
        proc = subprocess.run(
            [gbin, "mutate", "batch-modify", ",".join(chunk), "--remove-labels", remove_lbls],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=NO_WIN,
        )
        if proc.returncode == 0:
            archived.extend(chunk)
        else:
            for mid in chunk:
                failed[mid] = (proc.stderr or proc.stdout or f"rc={proc.returncode}")[:200]
    return {"ok": len(failed) == 0, "archived": archived, "failed": failed}


def restore_gmail_direct(ids: List[str]) -> Optional[Dict[str, Any]]:
    gbin = _gmail_cli_path()
    if not gbin or not ids:
        return None
    if not all(GMAIL_ID_RE.fullmatch(str(i)) for i in ids):
        return {"ok": False, "restored": [], "failed": {"gmail": "not a Gmail message id"}}
    proc = subprocess.run(
        [gbin, "mutate", "batch-modify", ",".join(ids), "--add-labels", "INBOX"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        creationflags=NO_WIN,
    )
    if proc.returncode == 0:
        return {"ok": True, "restored": ids, "failed": {}}
    return {"ok": False, "restored": [], "failed": {"gmail": (proc.stderr or proc.stdout)[:250]}}


# ---------- Core Actionability Classifier ----------

def _age_minutes(ts: str) -> Optional[float]:
    if not ts:
        return None
    try:
        s = ts.strip()
        if re.fullmatch(r"\d{13}", s):  # messagesd reports milliseconds
            dt = datetime.fromtimestamp(int(s) / 1000.0, tz=timezone.utc)
        elif s.endswith("Z"):
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        elif re.match(r"^\d{4}-\d{2}-\d{2}T", s):
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        else:
            import email.utils
            dt = email.utils.parsedate_to_datetime(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds() / 60.0
    except Exception:
        return None


def classify_inbox_item(
    item: Dict[str, Any],
    *,
    mode: str,
    min_age_minutes: int,
    rules: List[Dict[str, Any]],
) -> Dict[str, Any]:
    ch = item["channel"]
    sender = (item.get("sender") or "").strip()
    subject = (item.get("subject") or "").strip()
    preview = (item.get("preview") or "").strip()
    phone = (item.get("phone") or "").strip()
    hay = f"{sender} {phone} {subject} {preview}"
    hay_low = hay.lower()

    def result(verdict: str, bucket: str, confidence: int, reason: str) -> Dict[str, Any]:
        return {
            **item,
            "verdict": verdict,
            "bucket": bucket,
            "confidence": confidence,
            "reason": reason,
        }

    # 1. Hard Safety Shields (always keep)
    if item.get("is_draft"):
        return result("keep", "protected_rule", 100, "Draft message — never auto-archived")
    if item.get("is_starred"):
        return result("keep", "protected_rule", 100, "Starred / flagged — protected")
    if item.get("is_pinned") or item.get("is_self_chat"):
        return result("keep", "protected_rule", 100, "Pinned or Note to self — protected")

    # 2. User-defined VIP Whitelist / Always-Archive rules
    norm_ch = _norm_channel(ch)
    for r in sorted(rules, key=lambda x: x["rule_type"] != "never_archive"):  # protection wins when both match
        if _norm_channel(r["channel"]) not in ("all", norm_ch):
            continue
        pat = (r["pattern"] or "").strip().lower()
        if pat and pat in hay_low:
            if r["rule_type"] == "never_archive":
                return result("keep", "protected_rule", 100, f"Protected by whitelist rule '{r['pattern']}'")
            if r["rule_type"] == "always_archive":
                return result("archive", "promo_newsletter", 99, f"Matched always-archive rule '{r['pattern']}'")

    # 3. Grace window for brand-new messages (prevents hiding live OTPs/active replies)
    age = _age_minutes(item.get("timestamp") or "")
    if age is not None and min_age_minutes > 0 and age < min_age_minutes:
        return result("keep", "protected_rule", 95, f"Arrived {int(max(0, age))}m ago (< {min_age_minutes}m OTP/freshness grace window)")

    # 4. Strong Action-Required Shield
    if STRONG_KEEP_RE.search(hay):
        # Exception: explicitly confirmed completed deletion or authorized Antigravity OAuth alert
        if not re.search(r"(we have deleted your|no separate .* account to delete|antigravity for google drive was granted)", hay, re.I):
            return result("keep", "action_needed", 95, "Contains active action/reply/verification/security requirement")

    # 5. Text Messages (messages-mesh) — strict human-conversation protection!
    if norm_ch == "messages":
        # Check if sender is a short code (3-6 digits)
        is_short = bool(SHORTCODE_RE.fullmatch(sender) or (phone and SHORTCODE_RE.fullmatch(phone)))
        is_toll_free = bool(TOLL_FREE_RE.fullmatch(sender) or (phone and TOLL_FREE_RE.fullmatch(phone)))
        is_raw_phone = bool(RAW_PHONE_RE.fullmatch(sender))
        has_named_human = bool(sender) and not is_short and not is_raw_phone and not item.get("is_bot")

        if has_named_human or item.get("is_group"):
            return result("keep", "human_chat", 98, f"Named human/group conversation ({sender})")

        if is_short:
            if OTP_RE.search(preview) or not preview:
                return result("archive", "otp_2fa", 96, f"Automated SMS shortcode ({sender}) — OTP / one-way alert")
            if PROMO_SURVEY_RE.search(preview) or RECEIPT_SHIPPING_RE.search(preview) or AUTO_ACK_RESOLVED_RE.search(preview):
                return result("archive", "shortcode_sms", 95, f"Automated SMS shortcode ({sender}) — completed notification/promo")
            if mode in ("action_only", "aggressive"):
                return result("archive", "shortcode_sms", 88, f"Automated 3–6 digit SMS shortcode ({sender}) — no action needed")
            return result("keep", "action_needed", 65, f"Shortcode ({sender}) — kept in conservative mode")

        if is_toll_free or item.get("is_bot"):
            if OTP_RE.search(preview) or PROMO_SURVEY_RE.search(preview) or RECEIPT_SHIPPING_RE.search(preview) or AUTO_ACK_RESOLVED_RE.search(preview) or not preview:
                return result("archive", "shortcode_sms", 92, f"Automated toll-free/bot SMS ({sender}) — non-actionable")
            return result("keep", "action_needed", 72, f"Toll-free message ({sender}) — review before archiving")

        # Raw 10-digit non-contact phone number: ONLY archive if blatantly automated bot/review/marketing!
        if is_raw_phone:
            if OTP_RE.search(preview):
                return result("archive", "otp_2fa", 94, "Automated OTP / security code SMS")
            if PROMO_SURVEY_RE.search(preview) or re.search(r"\b(g\.page/r/|aura alerts|alamo:|cashforcars|besthoteldeals)\b", preview, re.I):
                return result("archive", "promo_newsletter", 91, "Automated commercial/review/marketing SMS")
            if AUTO_ACK_RESOLVED_RE.search(preview) and mode in ("action_only", "aggressive"):
                return result("archive", "auto_ack_resolved", 86, "Automated confirmation alert — no action needed")
            return result("keep", "human_chat", 88, "Unsaved 10-digit phone number — could be a real person")

        return result("keep", "human_chat", 85, "Text conversation — kept by default")

    # 6. Email Classification (Gmail & Fastmail)
    is_human_reply = bool(re.match(r"^(re|fwd):\s*", subject, re.I)) and not AUTOMATED_SENDER_RE.search(sender)

    if OTP_RE.search(f"{subject} {preview}"):
        return result("archive", "otp_2fa", 97, "Expired OTP / login verification code")

    if PROMO_SURVEY_RE.search(f"{subject} {preview}") and not is_human_reply:
        return result("archive", "promo_newsletter", 95, "Marketing / promo / newsletter / feedback survey")

    if RECEIPT_SHIPPING_RE.search(f"{subject} {preview}") and not is_human_reply:
        if mode == "conservative":
            return result("keep", "action_needed", 68, "Receipt/statement/shipping notice — kept in conservative mode")
        return result("archive", "receipt_shipping", 90, "Purchase receipt, shipment notice, or routine statement")

    if AUTO_ACK_RESOLVED_RE.search(f"{subject} {preview}"):
        if mode == "conservative" and not re.search(r"(passkey|password|received your|submitted)", hay, re.I):
            return result("keep", "action_needed", 65, "Resolved/confirmation notice — kept in conservative mode")
        return result("archive", "auto_ack_resolved", 92, "Automated acknowledgment or already-completed confirmation")

    if mode == "aggressive" and AUTOMATED_SENDER_RE.search(sender):
        return result("archive", "statement_digest", 82, "Automated no-reply notification (aggressive action-only mode)")

    return result("keep", "action_needed", 85, "Potential human or actionable email — keeping in Inbox")


# ---------- High-Level Scan, Execute, Undo & Auto-Clean Tick ----------

def scan_inboxes(
    conn: sqlite3.Connection,
    *,
    channels: Optional[List[str]] = None,
    mode: Optional[str] = None,
    limit_per_channel: int = 60,
) -> Dict[str, Any]:
    ensure_cleaner_schema(conn)
    cfg = get_cleaner_config(conn)
    rules = list_cleaner_rules(conn)
    eff_mode = mode or cfg["mode"]
    min_age = int(cfg.get("min_age_minutes") or 10)
    ch_cfg = cfg.get("channels") or DEFAULT_CONFIG["channels"]
    raw_req = channels or [c for c in ("gmail", "fastmail", "messages") if ch_cfg.get(c, True)]
    req_channels = list(dict.fromkeys(_norm_channel(c) for c in raw_req if _norm_channel(c) in ("gmail", "fastmail", "messages")))

    archive_candidates: List[Dict[str, Any]] = []
    keep_items: List[Dict[str, Any]] = []
    channel_status: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []
    # The user put these back in the Inbox; a text thread stays protected until its next message.
    restored = {
        (_norm_channel(r[0]), r[1]): r[2]
        for r in conn.execute("SELECT channel, external_id, timestamp FROM cleanup_items WHERE status IN ('restored', 'restoring') ORDER BY id")
    }

    for ch in req_channels:
        try:
            if ch == "fastmail":
                raw_items = fetch_fastmail_inbox(limit=limit_per_channel)
                is_live = True
            elif ch == "messages":
                raw_items = fetch_messages_unarchived(limit=limit_per_channel)
                is_live = True
            elif ch == "gmail":
                raw_items, is_live = fetch_gmail_inbox(conn, limit=limit_per_channel)
            else:
                continue

            ch_arch = 0
            ch_keep = 0
            for item in raw_items:
                c = classify_inbox_item(item, mode=eff_mode, min_age_minutes=min_age, rules=rules)
                back_ts = restored.get((ch, item["external_id"]))
                if c["verdict"] == "archive" and back_ts is not None and (ch != "messages" or back_ts == item.get("timestamp")):
                    c.update(verdict="keep", bucket="protected_rule", confidence=100, reason="You restored this to the Inbox")
                if c["verdict"] == "archive":
                    archive_candidates.append(c)
                    ch_arch += 1
                else:
                    keep_items.append(c)
                    ch_keep += 1
            channel_status[ch] = {
                "ok": True,
                "live": is_live,
                "scanned": len(raw_items),
                "archive_candidates": ch_arch,
                "keep": ch_keep,
                "note": "" if is_live else "Preview from synced Gmail index — Sweep/AI Clean executes live via Gmail OAuth CLI",
            }
        except Exception as exc:
            errors.append(f"{ch}: {exc}")
            channel_status[ch] = {"ok": False, "live": False, "scanned": 0, "archive_candidates": 0, "keep": 0, "error": str(exc)}

    archive_candidates.sort(key=lambda x: (-int(x.get("confidence") or 0), x.get("channel") or "", x.get("timestamp") or ""))
    return {
        "ok": True,
        "as_of": utc_now_iso(),
        "mode": eff_mode,
        "min_age_minutes": min_age,
        "channel_status": channel_status,
        "archive_candidates": archive_candidates,
        "keep_items": keep_items,
        "summary": {
            "total_scanned": len(archive_candidates) + len(keep_items),
            "total_archive_candidates": len(archive_candidates),
            "total_keep": len(keep_items),
        },
        "errors": errors,
    }


def _record_cleanup_run(
    conn: sqlite3.Connection,
    *,
    trigger: str,
    mode: str,
    channels: List[str],
    scanned_count: int,
    archived_items: List[Dict[str, Any]],
    kept_count: int,
    errors: List[str],
) -> str:
    clean_id = f"cln-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    conn.execute(
        """
        INSERT INTO cleanup_runs(
            clean_id, trigger, mode, channels_json, dry_run,
            scanned_count, archived_count, kept_count, errors_json,
            host, started_at, finished_at
        )
        VALUES(?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            clean_id, trigger, mode, json.dumps(channels),
            scanned_count, len(archived_items), kept_count,
            json.dumps(errors), hostname_id(), now_iso, now_iso,
        ),
    )
    for it in archived_items:
        conn.execute(
            """
            INSERT INTO cleanup_items(
                clean_id, channel, external_id, thread_id, sender, subject, preview,
                timestamp, url, verdict, bucket, confidence, reason, status, actioned_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'archive', ?, ?, ?, 'archived', ?)
            """,
            (
                clean_id,
                it.get("channel", ""),
                it.get("external_id", ""),
                it.get("thread_id", ""),
                (it.get("sender") or "")[:200],
                (it.get("subject") or "")[:260],
                (it.get("preview") or "")[:400],
                it.get("timestamp") or "",
                it.get("url") or "",
                it.get("bucket") or "non_actionable",
                int(it.get("confidence") or 90),
                (it.get("reason") or "Archived as non-actionable")[:260],
                now_iso,
            ),
        )
        # Also mark correspondence_index triage_status = 'archived' so it clears Life OS untriaged queue!
        conn.execute(
            """
            UPDATE correspondence_index
            SET triage_status = 'archived', updated_at = ?
            WHERE source = ? AND (external_id = ? OR thread_id = ?) AND triage_status = 'new'
            """,
            (now_iso, it.get("channel", ""), it.get("external_id", ""), it.get("thread_id") or it.get("external_id", "")),
        )
    conn.commit()
    return clean_id


def execute_clean(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    items: Optional[List[Dict[str, Any]]] = None,
    channels: Optional[List[str]] = None,
    mode: Optional[str] = None,
    min_confidence: int = 0,
    trigger: str = "manual_sweep",
) -> Dict[str, Any]:
    """
    Archive either an explicit list of `{channel, external_id, ...}` items OR all current scan
    candidates above `min_confidence`. Fastmail & Messages-mesh execute immediately; Gmail executes
    directly when `gmail` CLI is in PATH or stages safely when unavailable.
    """
    ensure_cleaner_schema(conn)
    cfg = get_cleaner_config(conn)
    eff_mode = mode or cfg["mode"]
    mark_read = bool(cfg.get("mark_read_on_archive", True))

    scanned_count = 0
    kept_count = 0
    if items is None:
        scan = scan_inboxes(conn, channels=channels, mode=eff_mode)
        targets = [x for x in scan["archive_candidates"] if int(x.get("confidence") or 0) >= int(min_confidence or 0)]
        scanned_count = scan["summary"]["total_scanned"]
        kept_count = scan["summary"]["total_keep"] + (len(scan["archive_candidates"]) - len(targets))
    else:
        targets = list(items)
        scanned_count = len(targets)

    by_ch: Dict[str, List[Dict[str, Any]]] = {"fastmail": [], "messages": [], "gmail": []}
    for it in targets:
        ch = _norm_channel(it.get("channel") or "")
        if ch in by_ch and it.get("external_id"):
            it_copy = dict(it)
            it_copy["channel"] = ch
            by_ch[ch].append(it_copy)

    archived_records: List[Dict[str, Any]] = []
    errors: List[str] = []
    gmail_agent_run: Optional[Dict[str, Any]] = None

    # 1. Fastmail direct JMAP archive
    if by_ch["fastmail"]:
        try:
            fm_ids = [x["external_id"] for x in by_ch["fastmail"]]
            fm_res = archive_fastmail_ids(fm_ids, mark_read=mark_read)
            done_set = set(fm_res.get("archived") or [])
            for x in by_ch["fastmail"]:
                if x["external_id"] in done_set:
                    archived_records.append(x)
            if fm_res.get("failed"):
                errors.append(f"fastmail partial errors: {str(fm_res['failed'])[:200]}")
        except Exception as exc:
            errors.append(f"fastmail: {exc}")

    # 2. Messages-mesh direct archive via local messagesd
    if by_ch["messages"]:
        try:
            msg_ids = [x["external_id"] for x in by_ch["messages"]]
            msg_res = archive_messages_ids(msg_ids, mark_read=mark_read)
            done_set = set(msg_res.get("archived") or [])
            for x in by_ch["messages"]:
                if x["external_id"] in done_set:
                    archived_records.append(x)
            if msg_res.get("failed") and "messagesd_unavailable" not in str(msg_res.get("failed")):
                errors.append(f"messages partial errors: {str(msg_res['failed'])[:200]}")
        except Exception as exc:
            errors.append(f"messages: {exc}")

    # 3. Gmail: direct CLI if available, else dispatch fast background agy archive job!
    if by_ch["gmail"]:
        gm_ids = [x["external_id"] for x in by_ch["gmail"]]
        direct = archive_gmail_direct(gm_ids, mark_read=mark_read)
        if direct is not None:
            done_set = set(direct.get("archived") or [])
            for x in by_ch["gmail"]:
                if x["external_id"] in done_set:
                    archived_records.append(x)
            if direct.get("failed"):
                errors.append(f"gmail partial errors: {str(direct['failed'])[:200]}")
            save_cleaner_config(conn, {"last_gmail_clean_at": utc_now_iso()})
        else:
            # Spawn fast background agent to run `gmail mutate batch-modify` cleanly with managed OAuth!
            import life_agent_runner as lar
            gmail_agent_run = lar.spawn_run(
                conn,
                data_dir,
                slug="__inbox_clean__",
                playbook="inbox_clean",
                gmail_job={
                    "op": "archive",
                    "ids": [x["external_id"] for x in by_ch["gmail"][:60]],
                    "mark_read": mark_read,
                    "trigger": trigger,
                    "mode": eff_mode,
                },
                effort="low",
                timeout_sec=180,
            )

    used_channels = [c for c, lst in by_ch.items() if lst]
    clean_id = ""
    if archived_records or errors:
        clean_id = _record_cleanup_run(
            conn,
            trigger=trigger,
            mode=eff_mode,
            channels=used_channels or (channels or []),
            scanned_count=scanned_count,
            archived_items=archived_records,
            kept_count=kept_count,
            errors=errors,
        )

    return {
        "ok": len(errors) == 0,
        "clean_id": clean_id,
        "archived_count": len(archived_records),
        "archived_by_channel": {
            "fastmail": sum(1 for x in archived_records if x["channel"] == "fastmail"),
            "messages": sum(1 for x in archived_records if x["channel"] == "messages"),
            "gmail": sum(1 for x in archived_records if x["channel"] == "gmail"),
        },
        "gmail_agent_run": gmail_agent_run,
        "errors": errors,
    }


def record_external_clean(
    conn: sqlite3.Connection,
    *,
    items: List[Dict[str, Any]],
    trigger: str = "ai_deep_clean",
    mode: str = "action_only",
    scanned_count: int = 0,
    kept_count: int = 0,
) -> Dict[str, Any]:
    """Called by an autonomous inbox_clean agent to log archived Gmail/multi-channel items for 1-click Undo."""
    ensure_cleaner_schema(conn)
    norm_items: List[Dict[str, Any]] = []
    chans: set[str] = set()
    for it in items or []:
        ch = (it.get("channel") or "gmail").lower()
        eid = str(it.get("external_id") or it.get("id") or "").strip()
        if not eid:
            continue
        chans.add(ch)
        if not it.get("subject") and not it.get("sender"):
            # The Gmail archive job is given ids only; fill in the display fields from the local index.
            known = conn.execute(
                "SELECT sender_or_owner, title_or_subject, thread_id FROM correspondence_index WHERE source = ? AND external_id = ? LIMIT 1",
                (ch, eid),
            ).fetchone()
            if known:
                it = {**it, "sender": known[0], "subject": known[1], "thread_id": it.get("thread_id") or known[2]}
        norm_items.append({
            "channel": ch,
            "external_id": eid,
            "thread_id": str(it.get("thread_id") or eid),
            "sender": str(it.get("sender") or ""),
            "subject": str(it.get("subject") or ""),
            "preview": str(it.get("preview") or ""),
            "timestamp": str(it.get("timestamp") or utc_now_iso()),
            "url": str(it.get("url") or (f"https://mail.google.com/mail/u/0/#all/{eid}" if ch == "gmail" else "")),
            "bucket": str(it.get("bucket") or "non_actionable"),
            "confidence": int(it.get("confidence") or 92),
            "reason": str(it.get("reason") or "Archived by AI Inbox Zero agent"),
        })
    clean_id = _record_cleanup_run(
        conn,
        trigger=trigger,
        mode=mode,
        channels=sorted(chans) or ["gmail"],
        scanned_count=max(int(scanned_count or 0), len(norm_items) + int(kept_count or 0)),
        archived_items=norm_items,
        kept_count=int(kept_count or 0),
        errors=[],
    )
    if "gmail" in chans or trigger in ("ai_deep_clean", "auto_clean"):
        save_cleaner_config(conn, {"last_gmail_clean_at": utc_now_iso(), "last_auto_clean_at": utc_now_iso()})
    return {"ok": True, "clean_id": clean_id, "recorded_count": len(norm_items)}


def undo_cleanup_item(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    item_id: int,
    whitelist_sender: bool = False,
) -> Dict[str, Any]:
    ensure_cleaner_schema(conn)
    row = conn.execute("SELECT * FROM cleanup_items WHERE id = ?", (int(item_id),)).fetchone()
    if not row:
        raise ValueError(f"Cleanup item #{item_id} not found")
    ch = row["channel"]
    eid = row["external_id"]
    sender = row["sender"]
    agent_run = None

    next_status = "restored"
    norm_ch = _norm_channel(ch)
    direct: Optional[Dict[str, Any]] = None
    if norm_ch == "fastmail":
        direct = restore_fastmail_ids([eid])
    elif norm_ch == "messages":
        direct = restore_messages_ids([eid])
    elif norm_ch == "gmail":
        direct = restore_gmail_direct([eid])
        if direct is None:
            import life_agent_runner as lar
            agent_run = lar.spawn_run(
                conn,
                data_dir,
                slug="__inbox_clean__",
                playbook="inbox_clean",
                gmail_job={"op": "restore", "ids": [eid]},
                effort="low",
                timeout_sec=120,
            )
            next_status = "restoring"
    if direct and direct.get("failed"):
        raise RuntimeError(f"Could not restore this {norm_ch} item: {str(direct['failed'])[:200]}")

    conn.execute(
        "UPDATE cleanup_items SET status = ?, actioned_at = ? WHERE id = ?",
        (next_status, utc_now_iso(), int(item_id)),
    )
    conn.commit()

    rule_added = None
    if whitelist_sender and sender:
        # Extract email address if angle-bracketed, else full sender name
        m = re.search(r"<([^>]+)>", sender)
        pat = m.group(1).strip() if m else sender.strip()
        if pat:
            rule_added = add_cleaner_rule(conn, "never_archive", pat, channel=ch, note="Whitelisted on Undo")

    return {
        "ok": True,
        "item_id": int(item_id),
        "channel": ch,
        "external_id": eid,
        "status": next_status,
        "gmail_agent_run": agent_run,
        "whitelisted": bool(rule_added),
    }


def get_cleaner_dashboard_state(conn: sqlite3.Connection) -> Dict[str, Any]:
    ensure_cleaner_schema(conn)
    cfg = get_cleaner_config(conn)
    rules = list_cleaner_rules(conn)
    recent_runs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM cleanup_runs ORDER BY started_at DESC LIMIT 20"
        ).fetchall()
    ]
    recent_items = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM cleanup_items ORDER BY id DESC LIMIT 80"
        ).fetchall()
    ]
    total_archived_7d = conn.execute(
        "SELECT COUNT(*) FROM cleanup_items WHERE status = 'archived' AND actioned_at >= ?",
        ((datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),),
    ).fetchone()[0]
    return {
        "config": cfg,
        "rules": rules,
        "recent_runs": recent_runs,
        "recent_items": recent_items,
        "total_archived_7d": total_archived_7d,
    }


def run_auto_clean_tick(data_dir: Path, force: bool = False) -> Dict[str, Any]:
    """
    0-Token deterministic auto-clean tick called periodically by `auto_sync_tick.py`.
    Respects `auto_clean_enabled` and `interval_minutes`.
    - Archives high-confidence (>=88) non-actionable Fastmail, Messages-mesh, and Gmail (via direct CLI shim) items.
    - NEVER spawns background `agy -p` LLM runs (`llm_runs_spawned = 0`).
    """
    import life_mcp as lm
    conn = lm.init_db(data_dir)
    try:
        ensure_cleaner_schema(conn)
        cfg = get_cleaner_config(conn)
        if not force and not cfg.get("auto_clean_enabled"):
            return {"ok": True, "skipped": True, "llm_runs_spawned": 0, "reason": "auto_clean_enabled is false"}

        interval = int(cfg.get("interval_minutes") or 720)
        last_ts = cfg.get("last_auto_clean_at") or ""
        if not force and last_ts:
            age = _age_minutes(last_ts)
            if age is not None and age < interval:
                return {"ok": True, "skipped": True, "llm_runs_spawned": 0, "reason": f"Next auto-clean in {int(interval - age)}m"}

        ch_cfg = cfg.get("channels") or {}
        local_channels: List[str] = []
        if ch_cfg.get("fastmail", True):
            local_channels.append("fastmail")
        if ch_cfg.get("messages", True) and _messagesd_req("GET", "/healthz"):
            local_channels.append("messages")
        if ch_cfg.get("gmail", True) and _gmail_cli_path():
            try:
                _, gm_live = fetch_gmail_inbox(conn, limit=1)
                if gm_live:
                    local_channels.append("gmail")
            except Exception:
                pass

        res: Dict[str, Any] = {"ok": True, "llm_runs_spawned": 0, "local_clean": None}
        if local_channels:
            res["local_clean"] = execute_clean(
                conn,
                data_dir,
                channels=local_channels,
                mode=cfg.get("mode", "action_only"),
                min_confidence=88,
                trigger="auto_clean",
            )

        save_cleaner_config(conn, {"last_auto_clean_at": utc_now_iso()})
        return res
    finally:
        conn.close()
