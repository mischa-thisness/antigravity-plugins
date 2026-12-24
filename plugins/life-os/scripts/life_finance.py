#!/usr/bin/env python3
"""
Life OS Money Manager & Plaid Financial Engine (v1.0.0).

100% Cross-Platform (macOS + Windows, Python 3.9+ stdlib only, zero external pip deps):
- Secure local secret store at ~/.config/life-os/plaid_secrets.json (0600/ACL-restricted, NEVER in life_os.db or git)
  with optional best-effort 1Password `Bot` vault backup/restore.
- Full Plaid API client (Production / Trial 10-Item cap protection & Sandbox):
  - /institutions/search (free pre-flight check, 0 Trial items used)
  - /link/token/create (smart multi-product presets + Update Mode re-auth without burning slots)
  - /item/public_token/exchange, /item/get, /item/remove
  - /accounts/balance/get, /accounts/get
  - /transactions/sync (cursor-based incremental with mutation retry), /transactions/refresh, /transactions/recurring/get
  - /investments/holdings/get, /investments/transactions/get (24-month paginated), /investments/refresh
  - /liabilities/get (credit card APRs, due dates, min payments, loans)
  - /sandbox/public_token/create (for instant Sandbox verification)
- Optional live market quotes enrichment (Yahoo Finance chart JSON, stdlib urllib, zero API key) for intraday P&L.
- Smart CSV importer (Robinhood, Chime, Venmo, PayPal, generic) & Manual accounts/budgets + Google Wallet email signals.
- All non-secret financial data stored in `life_os.db` (`fin_*` tables) for Mac <-> Windows CRDT sync & FTS5 search.
"""
from __future__ import annotations

import argparse
import calendar
import concurrent.futures
import csv
import hashlib
import http.client
import io
import json
import math
import os
import re
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from private_files import private_file  # noqa: E402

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

IS_WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if IS_WIN else 0

PLAID_API_VERSION = "2020-09-14"
PLAID_HOSTS = {
    "production": "https://production.plaid.com",
    "sandbox": "https://sandbox.plaid.com",
    "development": "https://development.plaid.com",
}
TRIAL_ITEM_CAP = 10

SECRETS_DIR = Path(os.environ.get("LIFE_OS_CONFIG_DIR") or (Path.home() / ".config" / "life-os"))
SECRETS_FILE = SECRETS_DIR / "plaid_secrets.json"

CRYPTO_TICKERS = {
    "BTC", "ETH", "SOL", "DOGE", "LTC", "BCH", "ETC", "AVAX", "LINK", "UNI",
    "XLM", "XRP", "ADA", "SHIB", "PEPE", "MATIC", "POL", "DOT", "ATOM", "AAVE",
    "COMP", "XTZ", "USDC", "USDT", "SUI", "BONK", "WIF", "ARB", "OP",
}

PRESET_SPECS: Dict[str, Dict[str, Any]] = {
    "robinhood_investing": {
        "label": "Robinhood / Brokerage (Investing + Cash + Card)",
        "products": ["investments"],
        "optional_products": ["transactions", "liabilities"],
        "days_requested": 730,
    },
    "bank_wallet_card": {
        "label": "Bank, Neobank, Wallet & Credit Card (Chime, Venmo, PayPal, RH Banking)",
        "products": ["transactions"],
        "optional_products": ["investments", "liabilities"],
        "days_requested": 730,
    },
    "investments_only": {
        "label": "Brokerage Investments Only",
        "products": ["investments"],
        "optional_products": [],
        "days_requested": 730,
    },
    "transactions_only": {
        "label": "Checking / Savings / Wallet Transactions Only",
        "products": ["transactions"],
        "optional_products": [],
        "days_requested": 730,
    },
    "liabilities_card": {
        "label": "Credit Card & Loans (Liabilities + Transactions)",
        "products": ["liabilities"],
        "optional_products": ["transactions"],
        "days_requested": 730,
    },
    "all_products": {
        "label": "Universal Auto-Detect (Transactions + Optional Investments & Liabilities)",
        "products": ["transactions"],
        "optional_products": ["investments", "liabilities"],
        "days_requested": 730,
    },
}


def _host_label() -> str:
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
    if "mac-host" in raw or "macbook" in raw or sys.platform == "darwin":
        return "linux-arm-host" if sys.platform.startswith("linux") else "mac-host"
    return raw


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_today_iso() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d")


def mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "••••"
    return f"{s[:4]}••••{s[-4:]}"


def _safe_float(v: Any, default: Optional[float] = None) -> Optional[float]:
    if v is None or v == "":
        return default
    try:
        if isinstance(v, str):
            # Venmo writes outflows as "- $25.00"; some banks use the Unicode minus sign
            cleaned = re.sub(r"[\s$,+]", "", v).replace("\u2212", "-")
            if cleaned.startswith("(") and cleaned.endswith(")"):
                cleaned = "-" + cleaned[1:-1]
            v = cleaned
        out = float(v)
        return out if math.isfinite(out) else default
    except Exception:
        return default


# ==============================================================================
# 1. SQLite Schema (Zero Secrets in DB — Safe for Mac <-> Windows CRDT Sync)
# ==============================================================================


def ensure_finance_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS fin_items (
            item_id TEXT PRIMARY KEY,
            env TEXT NOT NULL DEFAULT 'production',
            institution_id TEXT NOT NULL DEFAULT '',
            institution_name TEXT NOT NULL DEFAULT '',
            institution_color TEXT NOT NULL DEFAULT '',
            products_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'active',
            error_code TEXT NOT NULL DEFAULT '',
            error_message TEXT NOT NULL DEFAULT '',
            tx_cursor TEXT NOT NULL DEFAULT '',
            last_sync_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS fin_accounts (
            account_id TEXT PRIMARY KEY,
            item_id TEXT NOT NULL DEFAULT '',
            institution_name TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            official_name TEXT NOT NULL DEFAULT '',
            mask TEXT NOT NULL DEFAULT '',
            type TEXT NOT NULL DEFAULT 'depository',
            subtype TEXT NOT NULL DEFAULT '',
            current_balance REAL NOT NULL DEFAULT 0.0,
            available_balance REAL DEFAULT NULL,
            credit_limit REAL DEFAULT NULL,
            iso_currency TEXT NOT NULL DEFAULT 'USD',
            apr_pct REAL DEFAULT NULL,
            min_payment REAL DEFAULT NULL,
            next_due_date TEXT NOT NULL DEFAULT '',
            last_statement_balance REAL DEFAULT NULL,
            is_manual INTEGER NOT NULL DEFAULT 0,
            is_hidden INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_fin_accounts_item ON fin_accounts(item_id, type);

        CREATE TABLE IF NOT EXISTS fin_transactions (
            transaction_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            item_id TEXT NOT NULL DEFAULT '',
            date TEXT NOT NULL,
            authorized_date TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            merchant_name TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL DEFAULT 0.0,
            iso_currency TEXT NOT NULL DEFAULT 'USD',
            category_primary TEXT NOT NULL DEFAULT 'UNCATEGORIZED',
            category_detailed TEXT NOT NULL DEFAULT '',
            user_category TEXT NOT NULL DEFAULT '',
            pending INTEGER NOT NULL DEFAULT 0,
            payment_channel TEXT NOT NULL DEFAULT '',
            location_city TEXT NOT NULL DEFAULT '',
            location_region TEXT NOT NULL DEFAULT '',
            logo_url TEXT NOT NULL DEFAULT '',
            is_transfer INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'plaid',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_fin_tx_date ON fin_transactions(date DESC, account_id);
        CREATE INDEX IF NOT EXISTS idx_fin_tx_acct ON fin_transactions(account_id, date DESC);
        CREATE INDEX IF NOT EXISTS idx_fin_tx_cat ON fin_transactions(category_primary, date DESC);

        CREATE VIRTUAL TABLE IF NOT EXISTS fin_transactions_fts USING fts5(
            transaction_id, name, merchant_name, category_primary, user_category, notes,
            content='fin_transactions', content_rowid='rowid'
        );

        CREATE TRIGGER IF NOT EXISTS fin_tx_ai AFTER INSERT ON fin_transactions BEGIN
            INSERT INTO fin_transactions_fts(rowid, transaction_id, name, merchant_name, category_primary, user_category, notes)
            VALUES (new.rowid, new.transaction_id, new.name, new.merchant_name, new.category_primary, new.user_category, new.notes);
        END;
        CREATE TRIGGER IF NOT EXISTS fin_tx_ad AFTER DELETE ON fin_transactions BEGIN
            INSERT INTO fin_transactions_fts(fin_transactions_fts, rowid, transaction_id, name, merchant_name, category_primary, user_category, notes)
            VALUES ('delete', old.rowid, old.transaction_id, old.name, old.merchant_name, old.category_primary, old.user_category, old.notes);
        END;
        CREATE TRIGGER IF NOT EXISTS fin_tx_au AFTER UPDATE ON fin_transactions BEGIN
            INSERT INTO fin_transactions_fts(fin_transactions_fts, rowid, transaction_id, name, merchant_name, category_primary, user_category, notes)
            VALUES ('delete', old.rowid, old.transaction_id, old.name, old.merchant_name, old.category_primary, old.user_category, old.notes);
            INSERT INTO fin_transactions_fts(rowid, transaction_id, name, merchant_name, category_primary, user_category, notes)
            VALUES (new.rowid, new.transaction_id, new.name, new.merchant_name, new.category_primary, new.user_category, new.notes);
        END;

        CREATE TABLE IF NOT EXISTS fin_securities (
            security_id TEXT PRIMARY KEY,
            ticker TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            sec_type TEXT NOT NULL DEFAULT '',
            subtype TEXT NOT NULL DEFAULT '',
            sector TEXT NOT NULL DEFAULT '',
            industry TEXT NOT NULL DEFAULT '',
            close_price REAL DEFAULT NULL,
            close_price_as_of TEXT NOT NULL DEFAULT '',
            live_price REAL DEFAULT NULL,
            live_change_pct REAL DEFAULT NULL,
            live_updated_at TEXT NOT NULL DEFAULT '',
            iso_currency TEXT NOT NULL DEFAULT 'USD',
            option_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS fin_holdings (
            holding_key TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            item_id TEXT NOT NULL DEFAULT '',
            security_id TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0.0,
            institution_price REAL NOT NULL DEFAULT 0.0,
            institution_value REAL NOT NULL DEFAULT 0.0,
            cost_basis REAL DEFAULT NULL,
            vested_quantity REAL DEFAULT NULL,
            vested_value REAL DEFAULT NULL,
            institution_price_as_of TEXT NOT NULL DEFAULT '',
            iso_currency TEXT NOT NULL DEFAULT 'USD',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_fin_holdings_acct ON fin_holdings(account_id);

        CREATE TABLE IF NOT EXISTS fin_investment_txns (
            inv_tx_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            item_id TEXT NOT NULL DEFAULT '',
            security_id TEXT NOT NULL DEFAULT '',
            date TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            tx_type TEXT NOT NULL DEFAULT '',
            subtype TEXT NOT NULL DEFAULT '',
            quantity REAL NOT NULL DEFAULT 0.0,
            price REAL NOT NULL DEFAULT 0.0,
            fees REAL NOT NULL DEFAULT 0.0,
            amount REAL NOT NULL DEFAULT 0.0,
            iso_currency TEXT NOT NULL DEFAULT 'USD',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_fin_inv_tx_date ON fin_investment_txns(date DESC, account_id);

        CREATE TABLE IF NOT EXISTS fin_recurring (
            stream_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL DEFAULT '',
            item_id TEXT NOT NULL DEFAULT '',
            direction TEXT NOT NULL DEFAULT 'outflow',
            merchant_name TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            frequency TEXT NOT NULL DEFAULT 'MONTHLY',
            average_amount REAL NOT NULL DEFAULT 0.0,
            last_amount REAL NOT NULL DEFAULT 0.0,
            last_date TEXT NOT NULL DEFAULT '',
            next_expected_date TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'MATURE',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS fin_net_worth_snapshots (
            snap_date TEXT PRIMARY KEY,
            cash_usd REAL NOT NULL DEFAULT 0.0,
            investments_usd REAL NOT NULL DEFAULT 0.0,
            credit_debt_usd REAL NOT NULL DEFAULT 0.0,
            loan_debt_usd REAL NOT NULL DEFAULT 0.0,
            other_assets_usd REAL NOT NULL DEFAULT 0.0,
            net_worth_usd REAL NOT NULL DEFAULT 0.0,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS fin_budgets (
            category TEXT PRIMARY KEY,
            monthly_limit_usd REAL NOT NULL DEFAULT 0.0,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sync_tombstones (
            entity_type TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            deleted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY(entity_type, entity_key)
        );
        """
    )
    # Non-breaking column additions for account renaming & recurring muting
    try:
        acols = {r[1] for r in conn.execute("PRAGMA table_info(fin_accounts)").fetchall()}
        if acols and "custom_name" not in acols:
            conn.execute("ALTER TABLE fin_accounts ADD COLUMN custom_name TEXT NOT NULL DEFAULT ''")
        rcols = {r[1] for r in conn.execute("PRAGMA table_info(fin_recurring)").fetchall()}
        if rcols and "is_muted" not in rcols:
            conn.execute("ALTER TABLE fin_recurring ADD COLUMN is_muted INTEGER NOT NULL DEFAULT 0")
    except Exception:
        pass
    conn.commit()


def record_tombstone(conn: sqlite3.Connection, entity_type: str, entity_key: str) -> None:
    if not entity_type or not entity_key:
        return
    try:
        conn.execute(
            "INSERT INTO sync_tombstones(entity_type, entity_key, deleted_at) VALUES(?, ?, ?) "
            "ON CONFLICT(entity_type, entity_key) DO UPDATE SET deleted_at=excluded.deleted_at",
            (entity_type, entity_key, utc_now_iso()),
        )
    except Exception:
        pass


def clean_account_display(inst: str, name: str, custom_name: str = "", mask: str = "") -> str:
    """Return a clean human-friendly account label without duplicated institution or mask."""
    if (custom_name or "").strip():
        return custom_name.strip()
    n = (name or "Account").strip()
    i = (inst or "").strip()
    if mask:
        # Remove trailing **7197 or ••7197 already baked into Plaid name
        n = re.sub(rf"\s*(\*\*|••|x+)?{re.escape(mask)}\s*$", "", n, flags=re.I).strip()
    if i and n.lower().startswith(i.lower() + " ") and len(n) > len(i) + 2:
        n = n[len(i):].strip()
    return n or name or "Account"


# ==============================================================================
# 2. Local Restricted Secrets Store (+ Optional 1Password Bot Vault Sync)
# ==============================================================================


def _restrict_file_permissions(path: Path) -> None:
    try:
        if not IS_WIN:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        else:
            user = os.environ.get("USERNAME") or ""
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5,
                    creationflags=NO_WIN,
                )
    except Exception:
        pass


def load_secrets() -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "env": "production",
        "client_id": "",
        "production_secret": "",
        "sandbox_secret": "",
        "development_secret": "",
        "redirect_uri": "",
        "trial_items_created": 0,
        "items": {},
    }
    if SECRETS_FILE.exists():
        try:
            raw = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update(raw)
                if not isinstance(data.get("items"), dict):
                    data["items"] = {}
            else:
                data["_load_failed"] = True
        except Exception:
            data["_load_failed"] = True  # save_secrets keeps a copy instead of overwriting the tokens

    # Env var fallbacks (non-destructive)
    if not data["client_id"] and os.environ.get("PLAID_CLIENT_ID"):
        data["client_id"] = os.environ["PLAID_CLIENT_ID"].strip()
    if not data["production_secret"] and (os.environ.get("PLAID_PRODUCTION_SECRET") or os.environ.get("PLAID_SECRET")):
        data["production_secret"] = (os.environ.get("PLAID_PRODUCTION_SECRET") or os.environ.get("PLAID_SECRET") or "").strip()
    if not data["sandbox_secret"] and os.environ.get("PLAID_SANDBOX_SECRET"):
        data["sandbox_secret"] = os.environ["PLAID_SANDBOX_SECRET"].strip()
    if os.environ.get("PLAID_ENV") in PLAID_HOSTS and not SECRETS_FILE.exists():
        data["env"] = os.environ["PLAID_ENV"]
    return data


def save_secrets(data: Dict[str, Any]) -> None:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    if not IS_WIN:
        try:
            os.chmod(SECRETS_DIR, stat.S_IRWXU)
        except Exception:
            pass
    data = dict(data)
    if data.pop("_load_failed", False) and SECRETS_FILE.exists():
        # The file could not be parsed or read: saving now would drop every access token (and Trial slot) in it.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(SECRETS_FILE, SECRETS_FILE.with_name(f"{SECRETS_FILE.name}.unreadable-{stamp}"))
    tmp = SECRETS_FILE.with_name(f"{SECRETS_FILE.name}.{os.getpid()}.tmp")
    private_file(tmp)
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _restrict_file_permissions(tmp)
    tmp.replace(SECRETS_FILE)
    _restrict_file_permissions(SECRETS_FILE)


def get_active_secret(cfg: Dict[str, Any], env: Optional[str] = None) -> Tuple[str, str, str]:
    target_env = (env or cfg.get("env") or "production").strip().lower()
    if target_env not in PLAID_HOSTS:
        target_env = "production"
    cid = (cfg.get("client_id") or "").strip()
    sec = (cfg.get(f"{target_env}_secret") or "").strip()
    return target_env, cid, sec


def get_public_config_status(conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    cfg = load_secrets()
    env, cid, sec = get_active_secret(cfg)
    prod_items_in_secrets = sum(
        1 for it in (cfg.get("items") or {}).values()
        if isinstance(it, dict) and (it.get("env") or "production") == "production"
    )
    trial_used = max(int(cfg.get("trial_items_created") or 0), prod_items_in_secrets)
    last_sync_at = ""
    if conn is not None:
        row = conn.execute("SELECT MAX(last_sync_at) AS ts FROM fin_items WHERE last_sync_at != ''").fetchone()
        if row and row["ts"]:
            last_sync_at = row["ts"]
    return {
        "configured": bool(cid and sec),
        "env": env,
        "client_id_masked": mask_secret(cid),
        "has_client_id": bool(cid),
        "has_production_secret": bool(cfg.get("production_secret")),
        "has_sandbox_secret": bool(cfg.get("sandbox_secret")),
        "redirect_uri": cfg.get("redirect_uri") or "",
        "trial_slots_used": trial_used,
        "trial_slots_cap": TRIAL_ITEM_CAP,
        "trial_slots_remaining": max(0, TRIAL_ITEM_CAP - trial_used),
        "secrets_path": str(SECRETS_FILE),
        "last_sync_at": last_sync_at,
    }


def backup_plaid_keys_to_1password(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Best-effort backup of Plaid API keys to 1Password Bot vault (`Life OS Plaid`). Never prints secrets."""
    cid = (cfg.get("client_id") or "").strip()
    psec = (cfg.get("production_secret") or "").strip()
    ssec = (cfg.get("sandbox_secret") or "").strip()
    if not cid:
        return {"ok": False, "error": "client_id missing"}
    try:
        op_env = os.environ.copy()
        if not op_env.get("OP_SERVICE_ACCOUNT_TOKEN"):
            tok_file = Path.home() / ".config" / "op" / "bot-service-token"
            if tok_file.exists():
                try:
                    tok = tok_file.read_text(encoding="utf-8").strip()
                    if tok:
                        op_env["OP_SERVICE_ACCOUNT_TOKEN"] = tok
                except Exception:
                    pass
        if IS_WIN and not op_env.get("OP_SERVICE_ACCOUNT_TOKEN"):
            # Fallback: Read User env var if file absent
            p_env = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetEnvironmentVariable('OP_SERVICE_ACCOUNT_TOKEN','User')"],
                stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=5, creationflags=NO_WIN,
            )
            tok = (p_env.stdout or "").strip()
            if tok:
                op_env["OP_SERVICE_ACCOUNT_TOKEN"] = tok

        def run_op(cmd_str: str, stdin_text: Optional[str] = None) -> subprocess.CompletedProcess:
            import shlex as _shlex
            if IS_WIN and stdin_text is None:
                return subprocess.run(
                    ["cmd", "/c", f"{cmd_str} < NUL"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, env=op_env, timeout=15, creationflags=NO_WIN,
                )
            parts = _shlex.split(cmd_str)
            if parts and parts[0] == "op" and not IS_WIN:
                local_op = Path.home() / ".local" / "bin" / "op"
                if local_op.is_file():
                    parts[0] = str(local_op)
            return subprocess.run(
                parts, input=stdin_text, capture_output=True, text=True, env=op_env, timeout=15, creationflags=NO_WIN,
            )

        check = run_op('op item get "Life OS Plaid" --vault Bot --format json')
        if check.returncode == 0:
            # Update existing fields via JSON stdin? Use op item edit with stdin or safe temp file
            fields = [f"username={cid}"]
            if psec:
                fields.append(f"credential={psec}")
            if ssec:
                fields.append(f"sandbox_secret[password]={ssec}")
            tpl_res = subprocess.run(
                ["op", "item", "edit", "Life OS Plaid", "--vault", "Bot"] + fields,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, env=op_env, timeout=15, creationflags=NO_WIN,
            )
            if tpl_res.returncode == 0:
                return {"ok": True, "action": "updated", "item": "op://Bot/Life OS Plaid"}
            return {"ok": False, "error": (tpl_res.stderr or tpl_res.stdout or "op edit failed")[:220]}

        tpl = {
            "title": "Life OS Plaid",
            "category": "API_CREDENTIAL",
            "tags": ["life-os", "plaid", "finance"],
            "fields": [
                {"id": "username", "label": "client_id", "type": "STRING", "value": cid},
                {"id": "credential", "label": "production_secret", "type": "CONCEALED", "value": psec},
                {"id": "sandbox_secret", "label": "sandbox_secret", "type": "CONCEALED", "value": ssec},
                {"id": "hostname", "label": "dashboard", "type": "URL", "value": "https://dashboard.plaid.com"},
            ],
        }
        cr = subprocess.run(
            ["op", "item", "create", "--vault", "Bot", "-"],
            input=json.dumps(tpl), capture_output=True, text=True, env=op_env, timeout=15, creationflags=NO_WIN,
        )
        if cr.returncode == 0:
            return {"ok": True, "action": "created", "item": "op://Bot/Life OS Plaid"}
        return {"ok": False, "error": (cr.stderr or cr.stdout or "op create failed")[:220]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:220]}


# ==============================================================================
# 3. Plaid REST API Client (Stdlib urllib only)
# ==============================================================================


class PlaidAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        error_type: str = "",
        error_code: str = "",
        display_message: str = "",
        request_id: str = "",
        http_status: int = 0,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.error_code = error_code
        self.display_message = display_message
        self.request_id = request_id
        self.http_status = http_status

    def to_dict(self) -> Dict[str, Any]:
        return {
            "error": str(self),
            "error_type": self.error_type,
            "error_code": self.error_code,
            "display_message": self.display_message,
            "request_id": self.request_id,
            "http_status": self.http_status,
        }


class PlaidClient:
    def __init__(self, client_id: str, secret: str, env: str = "production") -> None:
        self.client_id = (client_id or "").strip()
        self.secret = (secret or "").strip()
        self.env = (env or "production").strip().lower()
        if self.env not in PLAID_HOSTS:
            raise ValueError(f"Unsupported Plaid env: {self.env}")
        if not self.client_id or not self.secret:
            raise ValueError(f"Plaid client_id and {self.env} secret are required. Configure them first.")
        self.base_url = PLAID_HOSTS[self.env]
        self._ssl_ctx = ssl.create_default_context()

    def post(self, path: str, payload: Dict[str, Any], timeout: int = 35) -> Dict[str, Any]:
        body = dict(payload)
        body["client_id"] = self.client_id
        body["secret"] = self.secret
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Plaid-Version": PLAID_API_VERSION,
                "User-Agent": "LifeOS-Finance/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self._ssl_ctx) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as he:
            raw = he.read().decode("utf-8", errors="replace")
            try:
                err = json.loads(raw)
            except Exception:
                err = {"error_message": raw[:400]}
            raise PlaidAPIError(
                err.get("error_message") or f"Plaid HTTP {he.code}",
                error_type=err.get("error_type") or "",
                error_code=err.get("error_code") or "",
                display_message=err.get("display_message") or "",
                request_id=err.get("request_id") or "",
                http_status=he.code,
            ) from he
        except urllib.error.URLError as ue:
            raise PlaidAPIError(f"Network error contacting Plaid ({self.env}): {ue.reason}") from ue
        except (OSError, http.client.HTTPException, ValueError) as exc:
            # A timeout or a dropped connection while reading the body is not a URLError
            raise PlaidAPIError(f"Network error contacting Plaid ({self.env}): {exc or type(exc).__name__}") from exc

    def validate_credentials(self) -> Dict[str, Any]:
        """Free zero-item check via /institutions/get count=1."""
        res = self.post("/institutions/get", {"count": 1, "offset": 0, "country_codes": ["US"]})
        return {
            "ok": True,
            "env": self.env,
            "total_us_institutions": res.get("total", 0),
            "request_id": res.get("request_id", ""),
        }

    def search_institutions(self, query: str, products: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {
            "query": query.strip(),
            "country_codes": ["US"],
            "options": {"include_optional_metadata": True},
        }
        if products:
            payload["products"] = products
        res = self.post("/institutions/search", payload)
        out: List[Dict[str, Any]] = []
        for inst in res.get("institutions") or []:
            out.append({
                "institution_id": inst.get("institution_id", ""),
                "name": inst.get("name", ""),
                "url": inst.get("url") or "",
                "oauth": bool(inst.get("oauth")),
                "products": inst.get("products") or [],
                "primary_color": inst.get("primary_color") or "",
                "routing_numbers": (inst.get("routing_numbers") or [])[:4],
            })
        return out

    def get_institution(self, institution_id: str) -> Dict[str, Any]:
        if not institution_id:
            return {}
        try:
            res = self.post(
                "/institutions/get_by_id",
                {"institution_id": institution_id, "country_codes": ["US"], "options": {"include_optional_metadata": True}},
            )
            return res.get("institution") or {}
        except Exception:
            return {}

    def create_link_token(
        self,
        *,
        client_user_id: str = "life-os-user",
        preset: str = "bank_wallet_card",
        access_token: str = "",
        redirect_uri: str = "",
        additional_products: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "user": {"client_user_id": client_user_id},
            "client_name": "Life OS Money Manager",
            "country_codes": ["US"],
            "language": "en",
        }
        r_uri = (redirect_uri or "").strip()
        if r_uri:
            if self.env == "production" and not r_uri.startswith("https://"):
                # Never send http:// redirect_uri to Production — Plaid rejects it; popup OAuth works without it.
                r_uri = ""
            if r_uri:
                payload["redirect_uri"] = r_uri

        if access_token:
            # Update mode: re-auth or add products WITHOUT burning a Trial Item slot!
            payload["access_token"] = access_token
            payload["update"] = {"account_selection_enabled": True}
            if additional_products:
                payload["additional_consented_products"] = additional_products
            return self.post("/link/token/create", payload)

        spec = PRESET_SPECS.get(preset) or PRESET_SPECS["bank_wallet_card"]
        products = list(spec["products"])
        opt_products = [p for p in (spec.get("optional_products") or []) if p not in products]
        payload["products"] = products
        if opt_products:
            payload["optional_products"] = opt_products
        if "transactions" in products or "transactions" in opt_products:
            payload["transactions"] = {"days_requested": int(spec.get("days_requested") or 730)}

        try:
            return self.post("/link/token/create", payload)
        except PlaidAPIError as exc:
            # Graceful fallback if Trial plan / team doesn't have one of the optional products enabled
            if exc.error_code in ("INVALID_PRODUCT", "UNAUTHORIZED_ENVIRONMENT", "INVALID_FIELD") and "optional_products" in payload:
                payload.pop("optional_products", None)
                if "transactions" not in products:
                    payload.pop("transactions", None)
                return self.post("/link/token/create", payload)
            raise

    def exchange_public_token(self, public_token: str) -> Dict[str, Any]:
        return self.post("/item/public_token/exchange", {"public_token": public_token})

    def get_item(self, access_token: str) -> Dict[str, Any]:
        return self.post("/item/get", {"access_token": access_token})

    def remove_item(self, access_token: str) -> Dict[str, Any]:
        return self.post("/item/remove", {"access_token": access_token})

    def get_accounts_balance(self, access_token: str) -> Dict[str, Any]:
        try:
            return self.post("/accounts/balance/get", {"access_token": access_token}, timeout=45)
        except PlaidAPIError as exc:
            if exc.error_code in ("RATE_LIMIT_EXCEEDED", "INSTITUTION_NOT_RESPONDING"):
                return self.post("/accounts/get", {"access_token": access_token}, timeout=35)
            raise

    def sync_transactions_all(self, access_token: str, cursor: str = "") -> Dict[str, Any]:
        orig_cursor = cursor or ""
        cur = orig_cursor
        added: List[Dict[str, Any]] = []
        modified: List[Dict[str, Any]] = []
        removed: List[Dict[str, Any]] = []
        accounts: List[Dict[str, Any]] = []
        retries = 0
        pages = 0
        while True:
            pages += 1
            if pages > 40:
                break
            req_body: Dict[str, Any] = {
                "access_token": access_token,
                "count": 500,
                "options": {"include_personal_finance_category": True},
            }
            if cur:
                req_body["cursor"] = cur
            try:
                res = self.post("/transactions/sync", req_body, timeout=45)
            except PlaidAPIError as exc:
                if exc.error_code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION" and retries < 2:
                    retries += 1
                    cur = orig_cursor
                    added, modified, removed = [], [], []
                    continue
                raise
            added.extend(res.get("added") or [])
            modified.extend(res.get("modified") or [])
            removed.extend(res.get("removed") or [])
            if res.get("accounts"):
                accounts = res["accounts"]
            cur = res.get("next_cursor") or cur
            if not res.get("has_more"):
                break
        return {"added": added, "modified": modified, "removed": removed, "next_cursor": cur, "accounts": accounts}

    def get_recurring_transactions(self, access_token: str) -> Dict[str, Any]:
        return self.post("/transactions/recurring/get", {"access_token": access_token}, timeout=40)

    def get_investments_holdings(self, access_token: str) -> Dict[str, Any]:
        return self.post("/investments/holdings/get", {"access_token": access_token}, timeout=45)

    def get_investments_transactions_all(
        self, access_token: str, start_date: str, end_date: str
    ) -> Dict[str, Any]:
        all_txns: List[Dict[str, Any]] = []
        sec_map: Dict[str, Dict[str, Any]] = {}
        accounts: List[Dict[str, Any]] = []
        offset = 0
        for _ in range(25):
            res = self.post(
                "/investments/transactions/get",
                {
                    "access_token": access_token,
                    "start_date": start_date,
                    "end_date": end_date,
                    "options": {"count": 500, "offset": offset},
                },
                timeout=45,
            )
            batch = res.get("investment_transactions") or []
            all_txns.extend(batch)
            for s in res.get("securities") or []:
                if s.get("security_id"):
                    sec_map[s["security_id"]] = s
            if res.get("accounts"):
                accounts = res["accounts"]
            total = int(res.get("total_investment_transactions") or len(all_txns))
            offset += len(batch)
            if not batch or offset >= total:
                break
        return {"investment_transactions": all_txns, "securities": list(sec_map.values()), "accounts": accounts}

    def get_liabilities(self, access_token: str) -> Dict[str, Any]:
        return self.post("/liabilities/get", {"access_token": access_token}, timeout=40)

    def refresh_investments(self, access_token: str) -> Dict[str, Any]:
        return self.post("/investments/refresh", {"access_token": access_token}, timeout=35)

    def refresh_transactions(self, access_token: str) -> Dict[str, Any]:
        return self.post("/transactions/refresh", {"access_token": access_token}, timeout=35)

    def sandbox_create_public_token(
        self, institution_id: str = "ins_109508", initial_products: Optional[List[str]] = None
    ) -> str:
        if self.env != "sandbox":
            raise ValueError("sandbox_create_public_token only works in sandbox env")
        res = self.post(
            "/sandbox/public_token/create",
            {
                "institution_id": institution_id,
                "initial_products": initial_products or ["transactions", "investments", "liabilities"],
            },
        )
        return res["public_token"]


def get_client(env: Optional[str] = None) -> PlaidClient:
    cfg = load_secrets()
    active_env, cid, sec = get_active_secret(cfg, env=env)
    return PlaidClient(cid, sec, env=active_env)


# ==============================================================================
# 4. Configuration, Token Exchange, & Live Sync Into life_os.db
# ==============================================================================


def configure_plaid(
    *,
    client_id: str = "",
    production_secret: str = "",
    sandbox_secret: str = "",
    env: str = "",
    redirect_uri: Optional[str] = None,
    validate: bool = True,
    backup_1password: bool = False,
) -> Dict[str, Any]:
    cfg = load_secrets()
    if client_id.strip():
        cfg["client_id"] = client_id.strip()
    if production_secret.strip():
        cfg["production_secret"] = production_secret.strip()
    if sandbox_secret.strip():
        cfg["sandbox_secret"] = sandbox_secret.strip()
    if env.strip().lower() in PLAID_HOSTS:
        cfg["env"] = env.strip().lower()
    if redirect_uri is not None:
        cfg["redirect_uri"] = redirect_uri.strip()
    save_secrets(cfg)

    out: Dict[str, Any] = {"ok": True, "config": get_public_config_status()}
    if validate and out["config"]["configured"]:
        try:
            client = get_client()
            out["validation"] = client.validate_credentials()
        except Exception as exc:
            out["ok"] = False
            out["validation"] = {"ok": False, "error": str(exc)}
    if backup_1password:
        out["onepassword_backup"] = backup_plaid_keys_to_1password(cfg)
    return out


def register_linked_item(
    conn: sqlite3.Connection,
    *,
    public_token: str,
    env: Optional[str] = None,
    institution_id: str = "",
    institution_name: str = "",
    auto_sync: bool = True,
) -> Dict[str, Any]:
    """Exchange public_token -> access_token, store token ONLY in plaid_secrets.json, sync into life_os.db."""
    ensure_finance_schema(conn)
    cfg = load_secrets()
    target_env, cid, sec = get_active_secret(cfg, env=env)
    client = PlaidClient(cid, sec, env=target_env)
    ex = client.exchange_public_token(public_token)
    access_token = ex["access_token"]
    item_id = ex["item_id"]

    # Fetch institution metadata if missing
    inst_color = ""
    products: List[str] = []
    try:
        it_info = client.get_item(access_token).get("item") or {}
        if not institution_id:
            institution_id = it_info.get("institution_id") or ""
        products = list(set((it_info.get("billed_products") or []) + (it_info.get("available_products") or []) + (it_info.get("consented_products") or [])))
    except Exception:
        pass
    if institution_id:
        inst = client.get_institution(institution_id)
        if not institution_name:
            institution_name = inst.get("name") or institution_id
        inst_color = inst.get("primary_color") or ""

    now = utc_now_iso()
    cfg = load_secrets()  # re-read: another process may have saved a token during the network calls above
    is_new_prod = target_env == "production" and item_id not in (cfg.get("items") or {})
    cfg.setdefault("items", {})[item_id] = {
        "access_token": access_token,
        "env": target_env,
        "institution_id": institution_id,
        "institution_name": institution_name or "Connected Institution",
        "added_at": now,
    }
    if is_new_prod:
        cfg["trial_items_created"] = int(cfg.get("trial_items_created") or 0) + 1
    save_secrets(cfg)

    conn.execute(
        """
        INSERT INTO fin_items(item_id, env, institution_id, institution_name, institution_color,
                              products_json, status, error_code, error_message, created_at, updated_at)
        VALUES(?, ?, ?, ?, ?, ?, 'active', '', '', ?, ?)
        ON CONFLICT(item_id) DO UPDATE SET
            env=excluded.env, institution_id=excluded.institution_id,
            institution_name=CASE WHEN excluded.institution_name != '' THEN excluded.institution_name ELSE fin_items.institution_name END,
            institution_color=CASE WHEN excluded.institution_color != '' THEN excluded.institution_color ELSE fin_items.institution_color END,
            products_json=excluded.products_json, status='active', error_code='', error_message='',
            updated_at=excluded.updated_at
        """,
        (item_id, target_env, institution_id, institution_name or "Connected Institution", inst_color, json.dumps(sorted(products)), now, now),
    )
    conn.commit()

    sync_res = sync_item(conn, item_id) if auto_sync else {"skipped": True}
    return {
        "ok": True,
        "item_id": item_id,
        "env": target_env,
        "institution_id": institution_id,
        "institution_name": institution_name or "Connected Institution",
        "products": sorted(products),
        "sync": sync_res,
        "config": get_public_config_status(conn),
    }


def _upsert_accounts(
    conn: sqlite3.Connection,
    item_id: str,
    institution_name: str,
    accounts: List[Dict[str, Any]],
) -> int:
    now = utc_now_iso()
    n = 0
    for a in accounts:
        aid = a.get("account_id")
        if not aid:
            continue
        bal = a.get("balances") or {}
        cur = _safe_float(bal.get("current"), 0.0) or 0.0
        avail = _safe_float(bal.get("available"), None)
        lim = _safe_float(bal.get("limit"), None)
        iso = bal.get("iso_currency_code") or bal.get("unofficial_currency_code") or "USD"
        conn.execute(
            """
            INSERT INTO fin_accounts(
                account_id, item_id, institution_name, name, official_name, mask,
                type, subtype, current_balance, available_balance, credit_limit,
                iso_currency, is_manual, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                item_id=excluded.item_id,
                institution_name=CASE WHEN excluded.institution_name != '' THEN excluded.institution_name ELSE fin_accounts.institution_name END,
                name=excluded.name, official_name=excluded.official_name, mask=excluded.mask,
                type=excluded.type, subtype=excluded.subtype,
                current_balance=excluded.current_balance,
                available_balance=excluded.available_balance,
                credit_limit=excluded.credit_limit,
                iso_currency=excluded.iso_currency,
                updated_at=excluded.updated_at
            """,
            (
                aid, item_id, institution_name, a.get("name") or "Account",
                a.get("official_name") or "", a.get("mask") or "",
                (a.get("type") or "depository").lower(), (a.get("subtype") or "").lower(),
                cur, avail, lim, iso, now,
            ),
        )
        n += 1
    return n


_GENERIC_BANK_TOKENS = {
    "bank", "banking", "card", "credit", "debit", "checking", "savings", "account",
    "gold", "platinum", "silver", "rewards", "cash", "visa", "mastercard", "payment",
    "payments", "autopay", "online", "transfer", "ach", "loan", "financial", "services",
}

STALE_CYCLE_DAYS: Dict[str, int] = {
    "WEEKLY": 12,
    "BIWEEKLY": 22,
    "SEMI_MONTHLY": 23,
    "MONTHLY": 46,
    "QUARTERLY": 137,
    "ANNUALLY": 548,
}


# Real instalment loans: money that leaves, even when the lender also issued a linked credit card.
_INSTALMENT_LOAN_RE = re.compile(r"\b(mortgage|(auto|car|student|personal) (loan|payment))", re.I)


def _extract_brand_tokens(text: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]{4,}", (text or "").lower())
        if t not in _GENERIC_BANK_TOKENS
    }


def _get_linked_credit_tokens(conn: sqlite3.Connection) -> Tuple[set[str], set[str]]:
    """Return (linked_credit_account_ids, linked_credit_brand_tokens) from fin_accounts."""
    acct_ids: set[str] = set()
    brands: set[str] = set()
    try:
        rows = conn.execute(
            "SELECT account_id, institution_name, name, official_name FROM fin_accounts WHERE lower(type) = 'credit'"
        ).fetchall()
        for r in rows:
            aid = (r["account_id"] or "").strip()
            if aid:
                acct_ids.add(aid)
            brands |= _extract_brand_tokens(f"{r['institution_name'] or ''} {r['name'] or ''} {r['official_name'] or ''}")
    except Exception:
        pass
    return acct_ids, brands


def _has_paired_transfer_leg(
    conn: sqlite3.Connection,
    account_id: str,
    tx_date: str,
    signed_amt: float,
) -> bool:
    """True if an opposite-sign transaction of equal magnitude (±$0.05) exists on another linked account within ±5 days."""
    d_str = (tx_date or "").strip()[:10]
    if not account_id or len(d_str) < 10 or abs(signed_amt) < 0.01:
        return False
    try:
        d = date.fromisoformat(d_str)
    except Exception:
        return False
    d_min = (d - timedelta(days=5)).isoformat()
    d_max = (d + timedelta(days=5)).isoformat()
    row = conn.execute(
        """
        SELECT 1 FROM fin_transactions
        WHERE account_id != ?
          AND date >= ? AND date <= ?
          AND ((? < 0 AND amount > 0) OR (? > 0 AND amount < 0))
          AND ABS(amount + ?) <= 0.05
        LIMIT 1
        """,
        (account_id, d_min, d_max, signed_amt, signed_amt, signed_amt),
    ).fetchone()
    return row is not None


def _is_transfer_category(
    cat_primary: str,
    cat_detailed: str,
    name: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
    account_id: str = "",
    tx_date: str = "",
    signed_amt: float = 0.0,
    merchant: str = "",
    credit_account_ids: Optional[set[str]] = None,
    credit_brand_tokens: Optional[set[str]] = None,
) -> int:
    """
    Classify internal transfers & linked credit-card paydowns while keeping external
    auto/student/mortgage loans and unlinked credit-card payments as real cash outflows.
    """
    cp = (cat_primary or "").upper()
    cd = (cat_detailed or "").upper()
    low = f"{name or ''} {merchant or ''}".lower()
    if cp in ("TRANSFER_IN", "TRANSFER_OUT") or "ACCOUNT_TRANSFER" in cd:
        return 1
    if any(k in low for k in ("internal transfer", "instant transfer", "account transfer")):
        return 1

    is_cc_or_loan_pay = (
        cp == "LOAN_PAYMENTS"
        or "CREDIT_CARD_PAYMENT" in cd
        or any(k in low for k in ("autopay payment", "credit card payment", "card payment", "robinhood credit"))
    )
    if not is_cc_or_loan_pay:
        return 0

    if conn is None and credit_account_ids is None and credit_brand_tokens is None:
        # Without DB context (e.g. standalone CSV row fallback), only flag explicit internal transfer wording
        return 1 if "credit card payment" in low else 0

    c_ids = credit_account_ids
    c_brands = credit_brand_tokens
    if (c_ids is None or c_brands is None) and conn is not None:
        c_ids, c_brands = _get_linked_credit_tokens(conn)
    c_ids = c_ids or set()
    c_brands = c_brands or set()

    # 1. Payment credit leg landing directly on a linked credit card account
    if account_id and account_id in c_ids and signed_amt > 0:
        return 1
    # 2. Outflow from checking/depository naming a linked credit institution (e.g. Chime -> Robinhood Gold Card)
    tx_tokens = _extract_brand_tokens(low)
    is_loan = bool(_INSTALMENT_LOAN_RE.search(f"{low} {cd.replace('_', ' ')}"))
    if c_brands and not is_loan and (tx_tokens & c_brands):
        return 1
    # 3. Paired opposite-sign leg (±5d, ±$0.05) across any two linked accounts
    if conn is not None and _has_paired_transfer_leg(conn, account_id, tx_date, signed_amt):
        return 1
    return 0


def repair_transfer_flags(conn: sqlite3.Connection) -> int:
    """Re-evaluate is_transfer on loan/card-payment rows (except rows the user categorised) using linked-account scoping."""
    ensure_finance_schema(conn)
    c_ids, c_brands = _get_linked_credit_tokens(conn)
    rows = conn.execute(
        """
        SELECT transaction_id, account_id, date, amount, name, merchant_name,
               category_primary, category_detailed, is_transfer
        FROM fin_transactions
        WHERE user_category = '' AND (
           category_primary IN ('LOAN_PAYMENTS', 'TRANSFER_IN', 'TRANSFER_OUT')
           OR category_detailed LIKE '%CREDIT_CARD_PAYMENT%'
           OR category_detailed LIKE '%ACCOUNT_TRANSFER%'
           OR lower(name) LIKE '%credit%'
           OR lower(name) LIKE '%autopay%'
           OR lower(name) LIKE '%transfer%')
        """
    ).fetchall()
    updated = 0
    now = utc_now_iso()
    for r in rows:
        expected = _is_transfer_category(
            r["category_primary"] or "",
            r["category_detailed"] or "",
            r["name"] or "",
            conn=conn,
            account_id=r["account_id"] or "",
            tx_date=r["date"] or "",
            signed_amt=float(r["amount"] or 0.0),
            merchant=r["merchant_name"] or "",
            credit_account_ids=c_ids,
            credit_brand_tokens=c_brands,
        )
        if int(r["is_transfer"] or 0) != expected:
            conn.execute(
                "UPDATE fin_transactions SET is_transfer = ?, updated_at = ? WHERE transaction_id = ?",
                (expected, now, r["transaction_id"]),
            )
            updated += 1
    if updated:
        conn.commit()
    return updated


def _is_recurring_transfer(
    rc: Dict[str, Any],
    credit_account_ids: set[str],
    credit_brand_tokens: set[str],
) -> bool:
    cat = (rc.get("category") or "").upper()
    blob = f"{rc.get('merchant_name') or ''} {rc.get('description') or ''}".lower()
    if cat in ("TRANSFER_IN", "TRANSFER_OUT") or "ACCOUNT_TRANSFER" in cat:
        return True
    if any(k in blob for k in ("internal transfer", "instant transfer", "account transfer")):
        return True
    aid = (rc.get("account_id") or "").strip()
    if aid and aid in credit_account_ids and (rc.get("direction") or "").lower() == "inflow":
        return True
    is_cc_or_loan = (
        cat == "LOAN_PAYMENTS"
        or any(k in blob for k in ("credit card", "card payment", "robinhood credit", "autopay payment"))
    )
    if is_cc_or_loan and credit_brand_tokens and not _INSTALMENT_LOAN_RE.search(blob) and (_extract_brand_tokens(blob) & credit_brand_tokens):
        return True
    return False


def _is_recurring_stream_stale(
    rc: Dict[str, Any],
    *,
    today: date,
    item_sync_dates: Optional[Dict[str, date]] = None,
) -> bool:
    """Sync-anchored 1.5x cycle staleness check so ended payroll/subscriptions never project indefinitely."""
    st = (rc.get("status") or "").upper()
    if st in ("TOMBSTONED", "INACTIVE", "CANCELLED"):
        return True
    ld_str = (rc.get("last_date") or "").strip()[:10]
    if len(ld_str) < 10:
        return False
    try:
        ld = date.fromisoformat(ld_str)
    except Exception:
        return False
    anchor = today
    iid = (rc.get("item_id") or "").strip()
    if item_sync_dates and iid in item_sync_dates:
        anchor = min(today, item_sync_dates[iid])
    freq = (rc.get("frequency") or "MONTHLY").upper()
    max_gap = STALE_CYCLE_DAYS.get(freq, 46)
    return (anchor - ld).days > max_gap


_GAMING_RE = re.compile(
    r"\b(steam|steamgames|valve|playstation|xbox|nintendo|epic games|humble bundle|"
    r"gog\.com|blizzard|battle\.net|riot games|discord|itch\.io|twitch|google play|"
    r"ubisoft|ea app|green man gaming)\b",
    re.I,
)
_AI_CLOUD_RE = re.compile(
    r"\b(anthropic|claude|openai|chatgpt|xai|grok|cloudflare|cursor|google\s*\*?\s*one|"
    r"github|vercel|fastmail|1password|raycast|mullvad|tailscale|obscura|"
    r"dataforseo|paddle\.net|notion|linear|figma|namecheap|porkbun|"
    r"hetzner|digitalocean|autosync|gold annual subscription|x corp\. paid|"
    r"brilliant\.org|peak finder|apple\.com/bill|icloud)\b",
    re.I,
)
_STREAMING_RE = re.compile(
    r"\b(youtube|you tube|spotify|netflix|hulu|disney\+|prime video|audible|"
    r"amc|cinema|cinemas|theater|theatre|apple tv|peacock|paramount|substack|kindle)\b",
    re.I,
)
_AUTO_TRANSIT_RE = re.compile(
    r"\b(fuel|speedway|shell|chevron|valero|pilot flying|exxon|mobil|sinclair|"
    r"ferries|wsferries|parking|autozone|o'reilly|napa auto|bmw|tesla|towing|"
    r"bimmer|jiffy lube|discount tire|uber|lyft|monorail|transit|port of kingston)\b",
    re.I,
)
_GROCERY_RE = re.compile(
    r"\b(smith's food|supermarket|sprouts|trader joe|whole foods|safeway|qfc|"
    r"albertsons|kroger|aldi|food co-op|food market|"
    r"natural grocers|costco)\b",
    re.I,
)
_TECH_HW_RE = re.compile(
    r"\b(best buy|zimaboard|keychron|newegg|micro center|b&h photo|apple store|"
    r"framework computer|lenovo|ubiquiti|sipeed|gl\.inet|sonos)\b",
    re.I,
)
_OUTDOORS_RE = re.compile(
    r"\b(rei|hoka|patagonia|arc'teryx|north face|joe's jeans|columbia sportswear|"
    r"salomon|backcountry|darn tough)\b",
    re.I,
)
_SHOPPING_RE = re.compile(
    r"\b(amazon prime|amazon\.com|\bamazon\b|walmart|sam's club|sams club|target|"
    r"daiso|maverik|7-eleven|five & dime|sunnyside outpost|dino mart)\b",
    re.I,
)

# Parent budget rollups so legacy broad budgets (Food & Drink, General Merchandise)
# automatically capture granular subcategories without zeroing out.
BUDGET_CATEGORY_GROUPS: Dict[str, Tuple[str, ...]] = {
    "FOOD_AND_DRINK": ("FOOD_AND_DRINK", "GROCERIES", "DINING_AND_COFFEE"),
    "GENERAL_MERCHANDISE": ("GENERAL_MERCHANDISE", "SHOPPING", "TECH_AND_HARDWARE", "OUTDOORS_AND_APPAREL"),
    "ENTERTAINMENT": ("ENTERTAINMENT", "GAMING", "STREAMING_AND_MEDIA"),
}


def _auto_category_override(cat_primary: str, name: str, merchant: str, cat_detailed: str = "") -> str:
    cp = (cat_primary or "UNCATEGORIZED").upper()
    cd = (cat_detailed or "").upper()
    if cp in ("TRANSFER_IN", "TRANSFER_OUT", "INCOME", "LOAN_PAYMENTS"):
        return cp
    blob = f"{name or ''} {merchant or ''}".strip()
    if cd == "ENTERTAINMENT_VIDEO_GAMES" or _GAMING_RE.search(blob):
        return "GAMING"
    if _AI_CLOUD_RE.search(blob):
        return "SOFTWARE_AND_AI"
    if cd in ("ENTERTAINMENT_TV_AND_MOVIES", "ENTERTAINMENT_MUSIC_AND_AUDIO") or _STREAMING_RE.search(blob):
        return "STREAMING_AND_MEDIA"
    if cd in (
        "GENERAL_SERVICES_AUTOMOTIVE",
        "TRANSPORTATION_GAS",
        "TRANSPORTATION_PARKING",
        "TRANSPORTATION_PUBLIC_TRANSIT",
        "TRANSPORTATION_TAXIS_AND_RIDE_SHARES",
        "TRANSPORTATION_TOLLS",
    ) or _AUTO_TRANSIT_RE.search(blob):
        return "TRANSPORTATION"
    if cd == "FOOD_AND_DRINK_GROCERIES" or _GROCERY_RE.search(blob):
        return "GROCERIES"
    if cp == "FOOD_AND_DRINK" or cd.startswith("FOOD_AND_DRINK_"):
        return "DINING_AND_COFFEE"
    if cd == "GENERAL_MERCHANDISE_ELECTRONICS" or _TECH_HW_RE.search(blob):
        return "TECH_AND_HARDWARE"
    if cd in ("GENERAL_MERCHANDISE_SPORTING_GOODS", "GENERAL_MERCHANDISE_CLOTHING_AND_ACCESSORIES") or _OUTDOORS_RE.search(blob):
        return "OUTDOORS_AND_APPAREL"
    if cd in (
        "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES",
        "GENERAL_MERCHANDISE_SUPERSTORES",
        "GENERAL_MERCHANDISE_DISCOUNT_STORES",
        "GENERAL_MERCHANDISE_CONVENIENCE_STORES",
        "GENERAL_MERCHANDISE_DEPARTMENT_STORES",
    ) or _SHOPPING_RE.search(blob):
        return "SHOPPING"
    return cp


def recategorize_auto_transactions(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Re-apply merchant-aware smart categories to existing transactions & recurring streams (preserves user_category)."""
    ensure_finance_schema(conn)
    now = utc_now_iso()
    tx_rows = conn.execute(
        "SELECT transaction_id, name, merchant_name, category_primary, category_detailed FROM fin_transactions"
    ).fetchall()
    tx_updated = 0
    for r in tx_rows:
        old_cat = (r["category_primary"] or "UNCATEGORIZED").upper()
        new_cat = _auto_category_override(old_cat, r["name"] or "", r["merchant_name"] or "", r["category_detailed"] or "")
        if new_cat != old_cat:
            conn.execute(
                "UPDATE fin_transactions SET category_primary = ?, updated_at = ? WHERE transaction_id = ?",
                (new_cat, now, r["transaction_id"]),
            )
            tx_updated += 1

    rec_rows = conn.execute(
        "SELECT stream_id, direction, merchant_name, description, category FROM fin_recurring"
    ).fetchall()
    rec_updated = 0
    for r in rec_rows:
        if (r["direction"] or "").lower() == "inflow":
            continue
        old_cat = (r["category"] or "UNCATEGORIZED").upper()
        new_cat = _auto_category_override(old_cat, r["description"] or "", r["merchant_name"] or "")
        if new_cat != old_cat:
            conn.execute(
                "UPDATE fin_recurring SET category = ?, updated_at = ? WHERE stream_id = ?",
                (new_cat, now, r["stream_id"]),
            )
            rec_updated += 1
    if tx_updated or rec_updated:
        conn.commit()
    return {"ok": True, "transactions_updated": tx_updated, "recurring_updated": rec_updated}


def _add_months_safe(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) + months
    y, m0 = divmod(total, 12)
    m = m0 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return date(y, m, day)


def _step_recurring_date(d: date, freq: str, bill_day: int = 0) -> date:
    """Next occurrence. bill_day keeps a bill due on the 29th-31st from sticking at the 28th after February."""
    f = (freq or "MONTHLY").upper()
    if f == "WEEKLY":
        return d + timedelta(days=7)
    if f == "BIWEEKLY":
        return d + timedelta(days=14)
    if f == "SEMI_MONTHLY":
        if d.day < 15:
            return date(d.year, d.month, min(d.day + 15, calendar.monthrange(d.year, d.month)[1]))
        nm = _add_months_safe(date(d.year, d.month, 1), 1)
        return date(nm.year, nm.month, max(1, min(d.day - 15, 14)))
    nxt = _add_months_safe(d, {"ANNUALLY": 12, "QUARTERLY": 3}.get(f, 1))
    return nxt.replace(day=min(max(bill_day, d.day), calendar.monthrange(nxt.year, nxt.month)[1]))


def project_recurring_occurrences(
    rc: Dict[str, Any],
    *,
    today: date,
    window_start: date,
    window_end: date,
    item_sync_dates: Optional[Dict[str, date]] = None,
) -> Tuple[str, List[str]]:
    """
    Compute the next upcoming occurrence date (>= today) and all occurrence dates
    inside [window_start, window_end] for a recurring stream, halting projection
    whenever the stream has exceeded its sync-anchored 1.5x cycle staleness window.
    """
    if _is_recurring_stream_stale(rc, today=today, item_sync_dates=item_sync_dates):
        return "", []
    freq = (rc.get("frequency") or "MONTHLY").upper()
    anchor_str = (rc.get("next_expected_date") or "").strip()[:10] or (rc.get("last_date") or "").strip()[:10]
    if not anchor_str or len(anchor_str) < 10:
        return "", []
    try:
        anchor = date.fromisoformat(anchor_str)
    except Exception:
        return "", []

    # If we only had last_date, step once forward to get the first expected occurrence
    used_last_only = not bool((rc.get("next_expected_date") or "").strip())
    bill_day = anchor.day
    cur = _step_recurring_date(anchor, freq, bill_day) if used_last_only else anchor

    # Roll forward until cur >= window_start (guard against infinite loops)
    guard = 0
    while cur < window_start and guard < 200:
        nxt = _step_recurring_date(cur, freq, bill_day)
        if nxt <= cur:
            break
        cur = nxt
        guard += 1

    # Also walk backwards slightly if anchor was in the future beyond window_start? Only needed for last_date inside window
    occurrences: List[str] = []
    if not used_last_only:
        ld_str = (rc.get("last_date") or "").strip()[:10]
        if ld_str:
            try:
                ld = date.fromisoformat(ld_str)
                if window_start <= ld < cur:
                    occurrences.append(ld.isoformat())
            except Exception:
                pass

    next_upcoming = ""
    scan = cur
    guard = 0
    while scan <= window_end and guard < 120:
        iso = scan.isoformat()
        if scan >= window_start and iso not in occurrences:
            occurrences.append(iso)
        if not next_upcoming and scan >= today:
            next_upcoming = iso
        nxt = _step_recurring_date(scan, freq, bill_day)
        if nxt <= scan:
            break
        scan = nxt
        guard += 1

    if not next_upcoming:
        # e.g., annual stream > 12 months out or anchor > window_end
        while scan < today and guard < 200:
            nxt = _step_recurring_date(scan, freq, bill_day)
            if nxt <= scan:
                break
            scan = nxt
            guard += 1
        next_upcoming = scan.isoformat()
    occurrences.sort()
    return next_upcoming, occurrences


def _upsert_plaid_transactions(
    conn: sqlite3.Connection,
    item_id: str,
    txns: List[Dict[str, Any]],
) -> int:
    now = utc_now_iso()
    count = 0
    for t in txns:
        tid = t.get("transaction_id")
        aid = t.get("account_id")
        if not tid or not aid:
            continue
        # Normalize sign: negative = outflow/spend, positive = inflow/income (Plaid raw is opposite!)
        raw_amt = _safe_float(t.get("amount"), 0.0) or 0.0
        signed_amt = round(-raw_amt, 2)
        pfc = t.get("personal_finance_category") or {}
        cat_p = (pfc.get("primary") or ((t.get("category") or ["UNCATEGORIZED"])[0] if t.get("category") else "UNCATEGORIZED")).upper()
        cat_d = (pfc.get("detailed") or "").upper()
        loc = t.get("location") or {}
        merchant = t.get("merchant_name") or ""
        if not merchant and t.get("counterparties"):
            merchant = (t["counterparties"][0] or {}).get("name") or ""
        name = t.get("name") or merchant or "Transaction"
        cat_p = _auto_category_override(cat_p, name, merchant, cat_d)
        tx_dt = t.get("date") or local_today_iso()
        is_xfer = _is_transfer_category(
            cat_p,
            cat_d,
            name,
            conn=conn,
            account_id=aid,
            tx_date=tx_dt,
            signed_amt=signed_amt,
            merchant=merchant,
        )
        conn.execute(
            """
            INSERT INTO fin_transactions(
                transaction_id, account_id, item_id, date, authorized_date, name, merchant_name,
                amount, iso_currency, category_primary, category_detailed, pending,
                payment_channel, location_city, location_region, logo_url, is_transfer, source, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'plaid', ?)
            ON CONFLICT(transaction_id) DO UPDATE SET
                date=excluded.date, authorized_date=excluded.authorized_date,
                name=excluded.name, merchant_name=excluded.merchant_name,
                amount=excluded.amount, category_primary=excluded.category_primary,
                category_detailed=excluded.category_detailed, pending=excluded.pending,
                payment_channel=excluded.payment_channel, location_city=excluded.location_city,
                location_region=excluded.location_region, logo_url=excluded.logo_url,
                is_transfer=CASE WHEN fin_transactions.user_category != '' THEN fin_transactions.is_transfer ELSE excluded.is_transfer END,
                updated_at=excluded.updated_at
            """,
            (
                tid, aid, item_id, t.get("date") or local_today_iso(),
                t.get("authorized_date") or "", name, merchant, signed_amt,
                t.get("iso_currency_code") or "USD", cat_p, cat_d,
                1 if t.get("pending") else 0, t.get("payment_channel") or "",
                loc.get("city") or "", loc.get("region") or "",
                t.get("logo_url") or "", is_xfer, now,
            ),
        )
        # A posted charge gets a new id and its pending row is removed: carry the user's own edits over
        old = conn.execute(
            "SELECT user_category, notes, is_transfer FROM fin_transactions WHERE transaction_id = ? AND (user_category != '' OR notes != '')",
            (t.get("pending_transaction_id") or "",),
        ).fetchone()
        if old:
            conn.execute(
                "UPDATE fin_transactions SET user_category = ?, notes = ?, is_transfer = CASE WHEN ? != '' THEN ? ELSE is_transfer END "
                "WHERE transaction_id = ? AND user_category = '' AND notes = ''",
                (old["user_category"], old["notes"], old["user_category"], old["is_transfer"], tid),
            )
        count += 1
    return count


def _upsert_securities(conn: sqlite3.Connection, securities: List[Dict[str, Any]]) -> int:
    now = utc_now_iso()
    n = 0
    for s in securities:
        sid = s.get("security_id")
        if not sid:
            continue
        opt = s.get("option_contract") or {}
        conn.execute(
            """
            INSERT INTO fin_securities(
                security_id, ticker, name, sec_type, subtype, sector, industry,
                close_price, close_price_as_of, iso_currency, option_json, updated_at
            )
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(security_id) DO UPDATE SET
                ticker=CASE WHEN excluded.ticker != '' THEN excluded.ticker ELSE fin_securities.ticker END,
                name=CASE WHEN excluded.name != '' THEN excluded.name ELSE fin_securities.name END,
                sec_type=CASE WHEN excluded.sec_type != '' THEN excluded.sec_type ELSE fin_securities.sec_type END,
                subtype=excluded.subtype,
                sector=CASE WHEN excluded.sector != '' THEN excluded.sector ELSE fin_securities.sector END,
                industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE fin_securities.industry END,
                close_price=COALESCE(excluded.close_price, fin_securities.close_price),
                close_price_as_of=CASE WHEN excluded.close_price_as_of != '' THEN excluded.close_price_as_of ELSE fin_securities.close_price_as_of END,
                iso_currency=excluded.iso_currency,
                option_json=CASE WHEN excluded.option_json != '{}' THEN excluded.option_json ELSE fin_securities.option_json END,
                updated_at=excluded.updated_at
            """,
            (
                sid, (s.get("ticker_symbol") or "").upper(), s.get("name") or "",
                (s.get("type") or "").lower(), (s.get("subtype") or "").lower(),
                s.get("sector") or "", s.get("industry") or "",
                _safe_float(s.get("close_price"), None), s.get("close_price_as_of") or "",
                s.get("iso_currency_code") or "USD", json.dumps(opt), now,
            ),
        )
        n += 1
    return n


def _amount_owed(balance: float, is_manual: Any) -> float:
    """Plaid: positive = owed, negative = the lender owes you (overpaid card). Hand-entered debts may use either sign."""
    return abs(balance) if is_manual else balance


# A stored live quote only counts while it is at least as recent as the price the brokerage reported.
_HOLDING_VALUE_SQL = """
    CASE WHEN s.live_price > 0 AND h.quantity > 0
              AND substr(s.live_updated_at, 1, 10) >= substr(h.institution_price_as_of, 1, 10)
         THEN h.quantity * s.live_price ELSE h.institution_value END
"""


def _linked_investment_value(conn: sqlite3.Connection) -> float:
    """Visible linked investment accounts: priced holdings where an account has them, else its reported balance."""
    row = conn.execute(
        f"""
        SELECT COALESCE(SUM(CASE WHEN v.val > 0 THEN v.val ELSE a.current_balance END), 0.0)
        FROM fin_accounts a
        LEFT JOIN (
            SELECT h.account_id, SUM({_HOLDING_VALUE_SQL}) AS val
            FROM fin_holdings h JOIN fin_securities s ON s.security_id = h.security_id
            GROUP BY h.account_id
        ) v ON v.account_id = a.account_id
        WHERE lower(a.type) = 'investment' AND a.is_manual = 0 AND a.is_hidden = 0
        """
    ).fetchone()
    return float(row[0] or 0.0)


def record_net_worth_snapshot(conn: sqlite3.Connection) -> Dict[str, Any]:
    today = local_today_iso()
    now = utc_now_iso()
    rows = conn.execute("SELECT type, subtype, current_balance, is_manual, is_hidden FROM fin_accounts WHERE is_hidden = 0").fetchall()
    cash = 0.0
    manual_inv = 0.0
    cc = 0.0
    loans = 0.0
    other = 0.0
    for r in rows:
        t = (r["type"] or "").lower()
        bal = float(r["current_balance"] or 0.0)
        if t == "depository":
            cash += bal
        elif t == "investment":
            if r["is_manual"]:
                manual_inv += bal
        elif t == "credit":
            cc += _amount_owed(bal, r["is_manual"])
        elif t == "loan":
            loans += _amount_owed(bal, r["is_manual"])
        else:
            other += bal
    # Align snapshot investment total with live holdings + manual investment accounts
    inv = _linked_investment_value(conn) + manual_inv
    nw = round(cash + inv + other - cc - loans, 2)
    conn.execute(
        """
        INSERT INTO fin_net_worth_snapshots(
            snap_date, cash_usd, investments_usd, credit_debt_usd, loan_debt_usd, other_assets_usd, net_worth_usd, updated_at
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(snap_date) DO UPDATE SET
            cash_usd=excluded.cash_usd, investments_usd=excluded.investments_usd,
            credit_debt_usd=excluded.credit_debt_usd, loan_debt_usd=excluded.loan_debt_usd,
            other_assets_usd=excluded.other_assets_usd, net_worth_usd=excluded.net_worth_usd,
            updated_at=excluded.updated_at
        """,
        (today, round(cash, 2), round(inv, 2), round(cc, 2), round(loans, 2), round(other, 2), nw, now),
    )
    conn.commit()
    return {"snap_date": today, "cash_usd": round(cash, 2), "investments_usd": round(inv, 2), "credit_debt_usd": round(cc, 2), "loan_debt_usd": round(loans, 2), "net_worth_usd": nw}


def sync_item(conn: sqlite3.Connection, item_id: str, inv_days: int = 730) -> Dict[str, Any]:
    ensure_finance_schema(conn)
    cfg = load_secrets()
    sec_entry = (cfg.get("items") or {}).get(item_id)
    if not sec_entry or not sec_entry.get("access_token"):
        return {"ok": False, "item_id": item_id, "error": "No local access_token found for this item on this machine"}

    item_env = sec_entry.get("env") or cfg.get("env") or "production"
    _, cid, sec = get_active_secret(cfg, env=item_env)
    client = PlaidClient(cid, sec, env=item_env)
    access_token = sec_entry["access_token"]

    row = conn.execute("SELECT * FROM fin_items WHERE item_id = ?", (item_id,)).fetchone()
    inst_name = (row["institution_name"] if row else "") or sec_entry.get("institution_name") or "Institution"
    tx_cursor = (row["tx_cursor"] if row else "") or ""

    stats: Dict[str, Any] = {
        "ok": True,
        "item_id": item_id,
        "institution_name": inst_name,
        "accounts": 0,
        "tx_added": 0,
        "tx_modified": 0,
        "tx_removed": 0,
        "holdings": 0,
        "inv_txns": 0,
        "recurring": 0,
        "liabilities_updated": 0,
        "warnings": [],
    }
    now = utc_now_iso()

    # 1. Item status + products
    products: List[str] = []
    try:
        it_resp = client.get_item(access_token)
        it_obj = it_resp.get("item") or {}
        products = sorted(set((it_obj.get("billed_products") or []) + (it_obj.get("available_products") or []) + (it_obj.get("consented_products") or [])))
        it_err = it_obj.get("error")
        if it_err:
            err_code = it_err.get("error_code") or "ITEM_ERROR"
            err_msg = it_err.get("display_message") or it_err.get("error_message") or err_code
            st = "needs_reauth" if err_code == "ITEM_LOGIN_REQUIRED" else "error"
            conn.execute(
                "UPDATE fin_items SET status = ?, error_code = ?, error_message = ?, products_json = ?, updated_at = ? WHERE item_id = ?",
                (st, err_code, err_msg, json.dumps(products), now, item_id),
            )
            conn.commit()
            stats["ok"] = False
            stats["error_code"] = err_code
            stats["error"] = err_msg
            return stats
    except PlaidAPIError as exc:
        st = "needs_reauth" if exc.error_code == "ITEM_LOGIN_REQUIRED" else "error"
        conn.execute(
            "UPDATE fin_items SET status = ?, error_code = ?, error_message = ?, updated_at = ? WHERE item_id = ?",
            (st, exc.error_code, str(exc)[:300], now, item_id),
        )
        conn.commit()
        stats["ok"] = False
        stats["error_code"] = exc.error_code
        stats["error"] = str(exc)
        return stats

    # 2. Live Balances & Accounts
    try:
        bal_res = client.get_accounts_balance(access_token)
        stats["accounts"] = _upsert_accounts(conn, item_id, inst_name, bal_res.get("accounts") or [])
    except PlaidAPIError as exc:
        if exc.error_code == "ITEM_LOGIN_REQUIRED":
            conn.execute(
                "UPDATE fin_items SET status='needs_reauth', error_code=?, error_message=?, updated_at=? WHERE item_id=?",
                (exc.error_code, str(exc)[:300], now, item_id),
            )
            conn.commit()
            return {"ok": False, "item_id": item_id, "error_code": exc.error_code, "error": str(exc)}
        stats["warnings"].append(f"balance: {exc.error_code or exc}")

    conn.commit()  # here and below: never hold the database write lock during the next network call

    # 3. Incremental Transactions Sync (/transactions/sync)
    if not products or "transactions" in products:
        try:
            tx_res = client.sync_transactions_all(access_token, cursor=tx_cursor)
            if tx_res.get("accounts") and stats["accounts"] == 0:
                stats["accounts"] = _upsert_accounts(conn, item_id, inst_name, tx_res["accounts"])
            stats["tx_added"] = _upsert_plaid_transactions(conn, item_id, tx_res["added"])
            stats["tx_modified"] = _upsert_plaid_transactions(conn, item_id, tx_res["modified"])
            for rem in tx_res["removed"]:
                rtid = rem.get("transaction_id")
                if rtid:
                    conn.execute("DELETE FROM fin_transactions WHERE transaction_id = ?", (rtid,))
                    record_tombstone(conn, "fin_transaction", rtid)
                    stats["tx_removed"] += 1
            tx_cursor = tx_res["next_cursor"] or tx_cursor
        except PlaidAPIError as exc:
            if exc.error_code not in ("PRODUCTS_NOT_SUPPORTED", "INVALID_PRODUCT", "PRODUCT_NOT_READY", "NO_ACCOUNTS"):
                stats["warnings"].append(f"transactions: {exc.error_code or exc}")
            elif exc.error_code == "PRODUCT_NOT_READY":
                stats["warnings"].append("transactions: initial history still syncing at Plaid — click Sync again in ~30s")

    conn.commit()

    # 4. Recurring Streams (/transactions/recurring/get)
    if not products or "transactions" in products:
        try:
            rec_res = client.get_recurring_transactions(access_token)
            seen_streams: List[str] = []
            for direction, key in (("outflow", "outflow_streams"), ("inflow", "inflow_streams")):
                for st_obj in rec_res.get(key) or []:
                    sid = st_obj.get("stream_id")
                    if not sid:
                        continue
                    seen_streams.append(sid)
                    avg_a = _safe_float((st_obj.get("average_amount") or {}).get("amount"), 0.0) or 0.0
                    last_a = _safe_float((st_obj.get("last_amount") or {}).get("amount"), 0.0) or 0.0
                    pfc = st_obj.get("personal_finance_category") or {}
                    cat = pfc.get("primary") or ((st_obj.get("category") or [""])[0] if st_obj.get("category") else "")
                    cat_det = pfc.get("detailed") or ""
                    if direction == "outflow":
                        cat = _auto_category_override(cat, st_obj.get("description") or "", st_obj.get("merchant_name") or "", cat_det)
                    conn.execute(
                        """
                        INSERT INTO fin_recurring(
                            stream_id, account_id, item_id, direction, merchant_name, description,
                            category, frequency, average_amount, last_amount, last_date,
                            next_expected_date, is_active, status, updated_at
                        )
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(stream_id) DO UPDATE SET
                            merchant_name=excluded.merchant_name, description=excluded.description,
                            category=excluded.category, frequency=excluded.frequency,
                            average_amount=excluded.average_amount, last_amount=excluded.last_amount,
                            last_date=excluded.last_date, next_expected_date=excluded.next_expected_date,
                            is_active=excluded.is_active, status=excluded.status, updated_at=excluded.updated_at
                        """,
                        (
                            sid, st_obj.get("account_id") or "", item_id, direction,
                            st_obj.get("merchant_name") or "", st_obj.get("description") or "",
                            cat, st_obj.get("frequency") or "MONTHLY",
                            abs(avg_a), abs(last_a), st_obj.get("last_date") or "",
                            st_obj.get("predicted_next_date") or "",
                            1 if st_obj.get("is_active", True) else 0,
                            st_obj.get("status") or "MATURE", now,
                        ),
                    )
                    stats["recurring"] += 1
            if seen_streams:
                qmarks = ",".join("?" for _ in seen_streams)
                conn.execute(
                    f"UPDATE fin_recurring SET is_active = 0, updated_at = ? "
                    f"WHERE item_id = ? AND stream_id NOT LIKE 'local-%' AND stream_id NOT IN ({qmarks})",
                    [now, item_id] + seen_streams,
                )
            else:
                conn.execute(
                    "UPDATE fin_recurring SET is_active = 0, updated_at = ? WHERE item_id = ? AND stream_id NOT LIKE 'local-%'",
                    (now, item_id),
                )
        except PlaidAPIError as exc:
            if exc.error_code not in ("PRODUCTS_NOT_SUPPORTED", "INVALID_PRODUCT", "PRODUCT_NOT_READY", "NO_ACCOUNTS"):
                stats["warnings"].append(f"recurring: {exc.error_code or exc}")

    conn.commit()

    # 5. Investments Holdings & 24-Month Investment Transactions (Robinhood / Brokerage!)
    if not products or "investments" in products:
        try:
            hold_res = client.get_investments_holdings(access_token)
            if hold_res.get("accounts"):
                _upsert_accounts(conn, item_id, inst_name, hold_res["accounts"])
                stats["accounts"] = max(stats["accounts"], len(hold_res["accounts"]))
            _upsert_securities(conn, hold_res.get("securities") or [])
            # Replace current holdings for this item and record tombstones for closed positions so CRDT won't resurrect them
            prev_keys = {
                r[0]
                for r in conn.execute("SELECT holding_key FROM fin_holdings WHERE item_id = ?", (item_id,)).fetchall()
            }
            new_keys: set[str] = set()
            conn.execute("DELETE FROM fin_holdings WHERE item_id = ?", (item_id,))
            for h in hold_res.get("holdings") or []:
                aid = h.get("account_id") or ""
                sid = h.get("security_id") or ""
                if not aid or not sid:
                    continue
                hkey = f"{aid}::{sid}"
                new_keys.add(hkey)
                conn.execute(
                    """
                    INSERT INTO fin_holdings(
                        holding_key, account_id, item_id, security_id, quantity,
                        institution_price, institution_value, cost_basis,
                        vested_quantity, vested_value, institution_price_as_of,
                        iso_currency, updated_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(holding_key) DO UPDATE SET
                        quantity=excluded.quantity, institution_price=excluded.institution_price,
                        institution_value=excluded.institution_value, cost_basis=excluded.cost_basis,
                        vested_quantity=excluded.vested_quantity, vested_value=excluded.vested_value,
                        institution_price_as_of=excluded.institution_price_as_of, updated_at=excluded.updated_at
                    """,
                    (
                        hkey, aid, item_id, sid,
                        _safe_float(h.get("quantity"), 0.0) or 0.0,
                        _safe_float(h.get("institution_price"), 0.0) or 0.0,
                        _safe_float(h.get("institution_value"), 0.0) or 0.0,
                        _safe_float(h.get("cost_basis"), None),
                        _safe_float(h.get("vested_quantity"), None),
                        _safe_float(h.get("vested_value"), None),
                        h.get("institution_price_as_of") or "",
                        h.get("iso_currency_code") or "USD", now,
                    ),
                )
                stats["holdings"] += 1
            for closed_key in prev_keys - new_keys:
                record_tombstone(conn, "fin_holding", closed_key)
        except PlaidAPIError as exc:
            if exc.error_code not in ("PRODUCTS_NOT_SUPPORTED", "INVALID_PRODUCT", "PRODUCT_NOT_READY", "NO_INVESTMENT_ACCOUNTS", "NO_ACCOUNTS"):
                stats["warnings"].append(f"holdings: {exc.error_code or exc}")

        conn.commit()
        try:
            end_d = local_today_iso()
            start_d = (datetime.now().astimezone().date() - timedelta(days=max(30, min(inv_days, 730)))).strftime("%Y-%m-%d")
            itx_res = client.get_investments_transactions_all(access_token, start_d, end_d)
            _upsert_securities(conn, itx_res.get("securities") or [])
            for tx in itx_res.get("investment_transactions") or []:
                itid = tx.get("investment_transaction_id")
                if not itid:
                    continue
                conn.execute(
                    """
                    INSERT INTO fin_investment_txns(
                        inv_tx_id, account_id, item_id, security_id, date, name,
                        tx_type, subtype, quantity, price, fees, amount, iso_currency, updated_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(inv_tx_id) DO UPDATE SET
                        date=excluded.date, name=excluded.name, tx_type=excluded.tx_type,
                        subtype=excluded.subtype, quantity=excluded.quantity, price=excluded.price,
                        fees=excluded.fees, amount=excluded.amount, updated_at=excluded.updated_at
                    """,
                    (
                        itid, tx.get("account_id") or "", item_id, tx.get("security_id") or "",
                        tx.get("date") or end_d, tx.get("name") or "",
                        (tx.get("type") or "").lower(), (tx.get("subtype") or "").lower(),
                        _safe_float(tx.get("quantity"), 0.0) or 0.0,
                        _safe_float(tx.get("price"), 0.0) or 0.0,
                        _safe_float(tx.get("fees"), 0.0) or 0.0,
                        _safe_float(tx.get("amount"), 0.0) or 0.0,
                        tx.get("iso_currency_code") or "USD", now,
                    ),
                )
                stats["inv_txns"] += 1
        except PlaidAPIError as exc:
            if exc.error_code not in ("PRODUCTS_NOT_SUPPORTED", "INVALID_PRODUCT", "PRODUCT_NOT_READY", "NO_INVESTMENT_ACCOUNTS", "NO_ACCOUNTS"):
                stats["warnings"].append(f"inv_txns: {exc.error_code or exc}")

    conn.commit()

    # 6. Liabilities (Credit Card APRs, Next Due Dates, Min Payments — e.g., Robinhood Gold Card)
    if not products or "liabilities" in products:
        try:
            liab_res = client.get_liabilities(access_token)
            liab = liab_res.get("liabilities") or {}
            for cc in liab.get("credit") or []:
                aid = cc.get("account_id")
                if not aid:
                    continue
                apr = None
                for a_obj in cc.get("aprs") or []:
                    if a_obj.get("apr_type") == "purchase_apr":
                        apr = _safe_float(a_obj.get("apr_percentage"), None)
                        break
                if apr is None and cc.get("aprs"):
                    apr = _safe_float((cc["aprs"][0] or {}).get("apr_percentage"), None)
                conn.execute(
                    """
                    UPDATE fin_accounts
                    SET apr_pct = COALESCE(?, apr_pct),
                        min_payment = COALESCE(?, min_payment),
                        next_due_date = CASE WHEN ? != '' THEN ? ELSE next_due_date END,
                        last_statement_balance = COALESCE(?, last_statement_balance),
                        updated_at = ?
                    WHERE account_id = ?
                    """,
                    (
                        apr,
                        _safe_float(cc.get("minimum_payment_amount"), None),
                        cc.get("next_payment_due_date") or "",
                        cc.get("next_payment_due_date") or "",
                        _safe_float(cc.get("last_statement_balance"), None),
                        now,
                        aid,
                    ),
                )
                stats["liabilities_updated"] += 1
        except PlaidAPIError as exc:
            if exc.error_code not in ("PRODUCTS_NOT_SUPPORTED", "INVALID_PRODUCT", "PRODUCT_NOT_READY", "NO_LIABILITY_ACCOUNTS", "NO_ACCOUNTS"):
                stats["warnings"].append(f"liabilities: {exc.error_code or exc}")

    # Update item record
    conn.execute(
        """
        UPDATE fin_items
        SET products_json = ?, status = 'active', error_code = '', error_message = '',
            tx_cursor = ?, last_sync_at = ?, updated_at = ?
        WHERE item_id = ?
        """,
        (json.dumps(products), tx_cursor, now, now, item_id),
    )
    conn.commit()
    return stats


def _fetch_yahoo_quote(ticker: str, sec_type: str = "") -> Optional[Tuple[float, Optional[float]]]:
    sym = (ticker or "").strip().upper()
    if not sym or len(sym) > 12 or " " in sym or sym.startswith("CUR:"):
        return None
    if sec_type in ("cash", "derivative") or re.match(r"^[A-Z]{1,6}\d{6}[CP]\d+", sym):
        return None
    # BTC, ETH, LTC, COMP... are also stock/ETF tickers: only guess crypto when the brokerage gives no real type
    is_crypto = sec_type == "cryptocurrency" or (sym in CRYPTO_TICKERS and sec_type in ("", "other"))
    y_sym = f"{sym}-USD" if is_crypto else sym.replace(".", "-")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(y_sym)}?range=1d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 LifeOS/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        meta = (((payload.get("chart") or {}).get("result") or [{}])[0] or {}).get("meta") or {}
        price = _safe_float(meta.get("regularMarketPrice"), None)
        prev = _safe_float(meta.get("previousClose") or meta.get("chartPreviousClose"), None)
        if price is None or price <= 0:
            return None
        chg_pct = round(((price - prev) / prev) * 100.0, 3) if (prev and prev > 0) else None
        return (round(price, 6), chg_pct)
    except Exception:
        return None


def refresh_live_quotes(conn: sqlite3.Connection) -> Dict[str, Any]:
    ensure_finance_schema(conn)
    rows = conn.execute(
        """
        SELECT DISTINCT s.security_id, s.ticker, s.sec_type
        FROM fin_holdings h
        JOIN fin_securities s ON s.security_id = h.security_id
        WHERE h.quantity > 0 AND s.ticker != ''
        """
    ).fetchall()
    if not rows:
        return {"ok": True, "updated": 0, "tickers": []}

    results: Dict[str, Tuple[float, Optional[float]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        fut_map = {ex.submit(_fetch_yahoo_quote, r["ticker"], r["sec_type"]): (r["security_id"], r["ticker"]) for r in rows}
        for fut in concurrent.futures.as_completed(fut_map):
            sid, tkr = fut_map[fut]
            q = fut.result()
            if q is not None:
                results[sid] = q

    now = utc_now_iso()
    updated_tickers: List[str] = []
    for r in rows:
        sid = r["security_id"]
        if sid in results:
            price, chg = results[sid]
            conn.execute(
                "UPDATE fin_securities SET live_price = ?, live_change_pct = ?, live_updated_at = ?, updated_at = ? WHERE security_id = ?",
                (price, chg, now, now, sid),
            )
            updated_tickers.append(r["ticker"])
    conn.commit()
    return {"ok": True, "updated": len(updated_tickers), "tickers": sorted(updated_tickers)}


def sync_all_items(
    conn: sqlite3.Connection,
    *,
    item_id: str = "",
    refresh_quotes: bool = False,
    inv_days: int = 730,
) -> Dict[str, Any]:
    ensure_finance_schema(conn)
    cfg = load_secrets()
    sec_items = cfg.get("items") or {}
    target_ids = [item_id] if item_id else list(sec_items.keys())

    item_results: List[Dict[str, Any]] = []
    for iid in target_ids:
        try:
            item_results.append(sync_item(conn, iid, inv_days=inv_days))
        except Exception as exc:  # one bank must not stop the others
            conn.rollback()
            item_results.append({"ok": False, "item_id": iid, "error": str(exc)[:300]})

    quote_res = refresh_live_quotes(conn) if refresh_quotes else None
    snap = record_net_worth_snapshot(conn)

    # Record into Life OS sync_state ribbon
    ok_cnt = sum(1 for r in item_results if r.get("ok"))
    err_msgs = [f"{r.get('institution_name', r.get('item_id'))}: {r.get('error')}" for r in item_results if not r.get("ok")]
    status_str = "ok" if (item_results and ok_cnt == len(item_results)) else ("skipped" if not item_results else ("warn" if ok_cnt > 0 else "error"))
    total_tx = conn.execute("SELECT COUNT(*) FROM fin_transactions").fetchone()[0]
    total_delta = sum(int(r.get("tx_added", 0)) + int(r.get("inv_txns", 0)) for r in item_results)
    conn.execute(
        """
        INSERT INTO sync_state(source, cursor, total_ingested, last_delta_count, last_status, last_error, last_sync_at, host)
        VALUES('plaid', ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
            cursor=excluded.cursor, total_ingested=excluded.total_ingested,
            last_delta_count=excluded.last_delta_count, last_status=excluded.last_status,
            last_error=excluded.last_error, last_sync_at=excluded.last_sync_at, host=excluded.host
        """,
        (f"{ok_cnt}/{len(item_results)} items", total_tx, total_delta, status_str, "; ".join(err_msgs)[:300], utc_now_iso(), _host_label()),
    )
    conn.commit()
    return {
        "ok": len(err_msgs) == 0,
        "synced_items": len(item_results),
        "items": item_results,
        "quotes": quote_res,
        "snapshot": snap,
    }


def run_auto_finance_tick(conn: sqlite3.Connection, min_interval_minutes: int = 240) -> Dict[str, Any]:
    """Gentle scheduled Plaid refresh (default every 4h) — skips cleanly if unconfigured or fresh."""
    ensure_finance_schema(conn)
    cfg = load_secrets()
    if not (cfg.get("items") or {}):
        return {"skipped": True, "reason": "no_plaid_items"}
    row = conn.execute("SELECT last_sync_at FROM sync_state WHERE source = 'plaid'").fetchone()
    if row and row["last_sync_at"]:
        try:
            prev = datetime.strptime(row["last_sync_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - prev) < timedelta(minutes=min_interval_minutes):
                return {"skipped": True, "reason": "fresh"}
        except Exception:
            pass
    return sync_all_items(conn, refresh_quotes=True)


# ==============================================================================
# 5. Manual Accounts, Budgets, CSV Importer, & Email Wallet Signals
# ==============================================================================


def _manual_account_id(data: Dict[str, Any]) -> str:
    inst = (data.get("institution_name") or "Manual").strip()
    name = (data.get("name") or "").strip()
    return (data.get("account_id") or "").strip() or (
        "manual-" + re.sub(r"[^a-z0-9]+", "-", f"{inst}-{name}".lower()).strip("-")[:48]
    )


def upsert_manual_account(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    ensure_finance_schema(conn)
    data = {k: v for k, v in data.items() if v is not None}
    row = conn.execute("SELECT * FROM fin_accounts WHERE account_id = ?", (_manual_account_id(data),)).fetchone()
    if row:
        # Updating one field (usually the balance) must not reset the type, APR or due date
        keep = ("account_id", "name", "institution_name", "official_name", "mask", "type", "subtype", "current_balance",
                "credit_limit", "apr_pct", "min_payment", "next_due_date", "notes")
        data = {**{k: row[k] for k in keep}, **data}
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    inst = (data.get("institution_name") or "Manual").strip()
    aid = _manual_account_id(data)
    acct_type = (data.get("type") or "depository").strip().lower()
    if acct_type not in ("depository", "investment", "credit", "loan", "other"):
        acct_type = "depository"
    bal = _safe_float(data.get("current_balance"), 0.0) or 0.0
    avail = _safe_float(data.get("available_balance"), bal if acct_type == "depository" else None)
    lim = _safe_float(data.get("credit_limit"), None)
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO fin_accounts(
            account_id, item_id, institution_name, name, official_name, mask,
            type, subtype, current_balance, available_balance, credit_limit,
            iso_currency, apr_pct, min_payment, next_due_date, is_manual, notes, updated_at
        )
        VALUES(?, 'manual', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'USD', ?, ?, ?, 1, ?, ?)
        ON CONFLICT(account_id) DO UPDATE SET
            institution_name=excluded.institution_name, name=excluded.name,
            mask=excluded.mask, type=excluded.type, subtype=excluded.subtype,
            current_balance=excluded.current_balance, available_balance=excluded.available_balance,
            credit_limit=excluded.credit_limit, apr_pct=excluded.apr_pct,
            min_payment=excluded.min_payment, next_due_date=excluded.next_due_date,
            notes=excluded.notes, updated_at=excluded.updated_at
        """,
        (
            aid, inst, name, data.get("official_name") or name, (data.get("mask") or "")[:4],
            acct_type, (data.get("subtype") or acct_type).lower(), bal, avail, lim,
            _safe_float(data.get("apr_pct"), None), _safe_float(data.get("min_payment"), None),
            data.get("next_due_date") or "", data.get("notes") or "", now,
        ),
    )
    conn.commit()
    record_net_worth_snapshot(conn)
    return dict(conn.execute("SELECT * FROM fin_accounts WHERE account_id = ?", (aid,)).fetchone())


def _parse_date_any(raw: str) -> str:
    """ISO date for a bank-export date cell, or "" when it is not a date (never guess today)."""
    words = (raw or "").strip().split()
    if not words:
        return ""
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y", "%b %d, %Y", "%B %d, %Y"):
        text = " ".join(words[:3]) if " " in fmt else words[0].split("T")[0]
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


# Robinhood "Trans Code" values that move or invest money rather than spend it
_ROBINHOOD_NON_SPEND_CODES = {"BUY", "SELL", "BTO", "BTC", "STO", "STC", "ACH", "RTP"}


def import_csv_transactions(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    csv_text: str,
    default_category: str = "UNCATEGORIZED",
) -> Dict[str, Any]:
    """Auto-detecting CSV importer for Robinhood, Chime, Venmo, PayPal, & generic bank exports."""
    ensure_finance_schema(conn)
    if not account_id or not csv_text.strip():
        raise ValueError("account_id and csv_text are required")

    # Skip Venmo-style preamble rows before actual CSV header
    lines = csv_text.splitlines()
    start_idx = 0
    for i, ln in enumerate(lines[:10]):
        low = ln.lower()
        if any(h in low for h in ("date", "datetime", "activity date")) and "," in ln:
            start_idx = i
            break
    reader = csv.DictReader(io.StringIO("\n".join(lines[start_idx:])))
    if not reader.fieldnames:
        raise ValueError("Could not detect CSV column headers")

    norm_cols = {c.strip().lower(): c for c in reader.fieldnames if c}

    def pick_col(*cands: str) -> Optional[str]:
        for c in cands:
            if c in norm_cols:
                return norm_cols[c]
        for k, orig in norm_cols.items():
            for c in cands:
                if c in k:
                    return orig
        return None

    c_date = pick_col("activity date", "datetime", "date", "posted date", "transaction date")
    c_name = pick_col("description", "name", "merchant", "note", "instrument", "counterparty", "to")
    c_amt = pick_col("amount (total)", "net amount", "net", "amount", "gross")
    c_debit = pick_col("debit", "outflow")
    c_credit = pick_col("credit", "inflow")
    c_cat = pick_col("category", "type", "trans code")
    c_from = pick_col("from")
    c_to = pick_col("to")

    now = utc_now_iso()
    imported = 0
    skipped = 0
    duplicates = 0
    # The n-th identical row (date, name, amount) is new only if fewer than n are already stored, so importing
    # overlapping exports never doubles spending and two equal coffees on one day are both kept.
    seen: Dict[Tuple[str, str, float], int] = {}
    stored: Dict[Tuple[str, str, float], int] = {}
    for row in reader:
        raw_date = (row.get(c_date) or "").strip() if c_date else ""
        if not raw_date:
            skipped += 1
            continue
        dt = _parse_date_any(raw_date)
        if not dt:
            skipped += 1
            continue
        name = (row.get(c_name) or "").strip() if c_name else ""
        if c_from and c_to and (row.get(c_from) or row.get(c_to)):
            peer = f"{(row.get(c_from) or '').strip()} -> {(row.get(c_to) or '').strip()}".strip(" ->")
            name = f"{peer}: {name}".strip(": ") if name else peer
        if not name:
            name = "CSV Transaction"
        amt = _safe_float(row.get(c_amt), None) if c_amt else None
        if amt is None and (c_debit or c_credit):
            d_v = abs(_safe_float(row.get(c_debit), 0.0) or 0.0) if c_debit else 0.0
            c_v = abs(_safe_float(row.get(c_credit), 0.0) or 0.0) if c_credit else 0.0
            amt = round(c_v - d_v, 2)
        if amt is None:
            skipped += 1
            continue
        cat = ((row.get(c_cat) or default_category).strip() if c_cat else default_category).upper() or "UNCATEGORIZED"
        cat_detail = ""
        is_xfer = _is_transfer_category(cat, "", name)
        if "trans code" in norm_cols and cat in _ROBINHOOD_NON_SPEND_CODES:
            cat_detail, cat, is_xfer = cat, ("TRANSFER_IN" if amt > 0 else "TRANSFER_OUT"), 1
        key = (dt, name[:180], round(amt, 2))
        if key not in stored:
            stored[key] = conn.execute(
                "SELECT COUNT(*) FROM fin_transactions WHERE account_id = ? AND source = 'csv' AND date = ? AND name = ? AND amount = ?",
                (account_id, *key),
            ).fetchone()[0]
        seen[key] = seen.get(key, 0) + 1
        if seen[key] <= stored[key]:
            duplicates += 1
            continue
        sig = hashlib.sha1(f"{account_id}|{dt}|{name}|{amt:.2f}|#{seen[key]}".encode("utf-8")).hexdigest()[:16]
        tid = f"csv-{sig}"
        conn.execute(
            """
            INSERT INTO fin_transactions(
                transaction_id, account_id, item_id, date, name, merchant_name,
                amount, iso_currency, category_primary, category_detailed, pending, is_transfer, source, updated_at
            )
            VALUES(?, ?, 'manual', ?, ?, ?, ?, 'USD', ?, ?, 0, ?, 'csv', ?)
            ON CONFLICT(transaction_id) DO NOTHING
            """,
            (tid, account_id, dt, name[:180], name[:90], round(amt, 2), cat[:60], cat_detail, is_xfer, now),
        )
        imported += 1
    conn.commit()
    return {"ok": True, "account_id": account_id, "imported": imported, "duplicates": duplicates, "skipped": skipped}


def scan_email_wallet_signals(conn: sqlite3.Connection, limit: int = 25) -> List[Dict[str, Any]]:
    """Surface recent Robinhood, Chime, Venmo, PayPal, and Google Wallet/Pay notices from Life OS correspondence."""
    try:
        rows = conn.execute(
            """
            SELECT id, source, timestamp, sender_or_owner, title_or_subject,
                   substr(snippet_or_body, 1, 220) AS snippet, url
            FROM correspondence_index
            WHERE (
                lower(sender_or_owner) LIKE '%robinhood%' OR lower(title_or_subject) LIKE '%robinhood%' OR
                lower(sender_or_owner) LIKE '%chime%' OR lower(title_or_subject) LIKE '%chime%' OR
                lower(sender_or_owner) LIKE '%venmo%' OR lower(title_or_subject) LIKE '%venmo%' OR
                lower(sender_or_owner) LIKE '%paypal%' OR lower(title_or_subject) LIKE '%paypal%' OR
                lower(sender_or_owner) LIKE '%google pay%' OR lower(title_or_subject) LIKE '%google wallet%' OR
                lower(title_or_subject) LIKE '%google pay%'
            )
              AND lower(title_or_subject) NOT LIKE '%verification code%'
              AND lower(title_or_subject) NOT LIKE '%security code%'
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            txt = f"{d.get('title_or_subject','')} {d.get('snippet','')}"
            m = re.search(r"\$([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{2})?|[0-9]+(?:\.[0-9]{2})?)", txt)
            d["detected_amount"] = _safe_float(m.group(1), None) if m else None
            low = (d.get("sender_or_owner", "") + " " + d.get("title_or_subject", "")).lower()
            d["provider"] = (
                "Robinhood" if "robinhood" in low else
                "Chime" if "chime" in low else
                "Venmo" if "venmo" in low else
                "PayPal" if "paypal" in low else
                "Google Wallet"
            )
            out.append(d)
        return out
    except Exception:
        return []


# ==============================================================================
# 6. Portfolio Analytics & Complete Financial Dashboard Snapshot
# ==============================================================================


def build_portfolio_report(conn: sqlite3.Connection, inv_tx_limit: int = 120) -> Dict[str, Any]:
    ensure_finance_schema(conn)
    rows = conn.execute(
        """
        SELECT h.*, s.ticker, s.name AS security_name, s.sec_type, s.subtype AS sec_subtype,
               s.sector, s.industry, s.close_price, s.close_price_as_of,
               s.live_price, s.live_change_pct, s.live_updated_at, s.option_json,
               a.name AS account_name, a.institution_name, a.mask AS account_mask, a.subtype AS account_subtype
        FROM fin_holdings h
        JOIN fin_securities s ON s.security_id = h.security_id
        LEFT JOIN fin_accounts a ON a.account_id = h.account_id
        WHERE (h.quantity != 0 OR h.institution_value != 0) AND COALESCE(a.is_hidden, 0) = 0
        """
    ).fetchall()

    holdings: List[Dict[str, Any]] = []
    total_val = 0.0
    total_cost = 0.0
    cost_covered_val = 0.0
    total_day_gain = 0.0
    by_type: Dict[str, float] = {}
    by_sector: Dict[str, float] = {}

    for r in rows:
        qty = float(r["quantity"] or 0.0)
        inst_price = float(r["institution_price"] or 0.0)
        live_price = _safe_float(r["live_price"], None)
        if (r["live_updated_at"] or "")[:10] < (r["institution_price_as_of"] or "")[:10]:
            live_price = None  # the brokerage has reported a newer price since the last quote refresh
        eff_price = live_price if (live_price is not None and live_price > 0) else (inst_price or _safe_float(r["close_price"], 0.0) or 0.0)
        mkt_val = round(qty * eff_price, 2) if (live_price is not None and live_price > 0 and qty > 0) else round(float(r["institution_value"] or (qty * eff_price)), 2)
        cost = _safe_float(r["cost_basis"], None)
        avg_cost = round(cost / qty, 4) if (cost is not None and qty > 0) else None
        ugain = round(mkt_val - cost, 2) if cost is not None else None
        ugain_pct = round((ugain / cost) * 100.0, 2) if (ugain is not None and cost and cost > 0) else None
        chg_pct = _safe_float(r["live_change_pct"], None) if live_price is not None else None
        day_gain = round(mkt_val - (mkt_val / (1.0 + chg_pct / 100.0)), 2) if (chg_pct is not None and chg_pct != -100.0) else None

        total_val += mkt_val
        if cost is not None:
            total_cost += cost
            cost_covered_val += mkt_val
        if day_gain is not None:
            total_day_gain += day_gain

        sec_type = (r["sec_type"] or "other").lower()
        t_label = (
            "Crypto" if sec_type == "cryptocurrency" else
            "Options" if sec_type == "derivative" else
            "Cash / Sweep" if sec_type == "cash" else
            "ETFs" if sec_type == "etf" else
            "Mutual Funds" if sec_type == "mutual fund" else
            "Fixed Income" if sec_type == "fixed income" else
            "Equities" if sec_type == "equity" else "Other"
        )
        by_type[t_label] = round(by_type.get(t_label, 0.0) + mkt_val, 2)
        sec_lbl = r["sector"] or ("Cryptocurrency" if sec_type == "cryptocurrency" else ("Cash" if sec_type == "cash" else t_label))
        by_sector[sec_lbl] = round(by_sector.get(sec_lbl, 0.0) + mkt_val, 2)

        try:
            opt_c = json.loads(r["option_json"] or "{}")
        except Exception:
            opt_c = {}

        holdings.append({
            "holding_key": r["holding_key"],
            "account_id": r["account_id"],
            "account_name": r["account_name"] or "Brokerage",
            "institution_name": r["institution_name"] or "",
            "account_mask": r["account_mask"] or "",
            "security_id": r["security_id"],
            "ticker": r["ticker"] or (r["security_name"] or "")[:10],
            "security_name": r["security_name"] or r["ticker"] or "Security",
            "sec_type": sec_type,
            "type_label": t_label,
            "sector": sec_lbl,
            "quantity": round(qty, 6),
            "institution_price": round(inst_price, 4),
            "live_price": live_price,
            "effective_price": round(eff_price, 4),
            "live_change_pct": chg_pct,
            "market_value": mkt_val,
            "cost_basis": round(cost, 2) if cost is not None else None,
            "avg_cost": avg_cost,
            "unrealized_gain": ugain,
            "unrealized_gain_pct": ugain_pct,
            "day_gain": day_gain,
            "option_contract": opt_c if opt_c else None,
            "price_as_of": r["live_updated_at"] or r["institution_price_as_of"] or r["close_price_as_of"] or "",
        })

    holdings.sort(key=lambda x: x["market_value"], reverse=True)
    for h in holdings:
        h["weight_pct"] = round((h["market_value"] / total_val) * 100.0, 2) if total_val > 0 else 0.0

    # Investment transactions + dividend analytics
    inv_txns = [
        dict(r)
        for r in conn.execute(
            """
            SELECT t.*, s.ticker, s.name AS security_name, a.name AS account_name, a.institution_name
            FROM fin_investment_txns t
            LEFT JOIN fin_securities s ON s.security_id = t.security_id
            LEFT JOIN fin_accounts a ON a.account_id = t.account_id
            ORDER BY t.date DESC, t.inv_tx_id DESC
            LIMIT ?
            """,
            (inv_tx_limit,),
        ).fetchall()
    ]

    today = datetime.now().astimezone().date()
    ytd_start = f"{today.year}-01-01"
    d12m_start = (today - timedelta(days=365)).strftime("%Y-%m-%d")
    div_rows = conn.execute(
        """
        SELECT date, amount, subtype, tx_type FROM fin_investment_txns
        WHERE lower(tx_type) NOT IN ('buy', 'sell', 'transfer', 'cancel')
          AND lower(subtype) NOT LIKE '%reinvest%'
          AND ((lower(tx_type) = 'cash' AND lower(subtype) LIKE '%interest%')
               OR lower(subtype) LIKE '%dividend%' OR lower(name) LIKE '%dividend%')
        """
    ).fetchall()
    div_ytd = 0.0
    div_12m = 0.0
    div_by_month: Dict[str, float] = {}
    for dr in div_rows:
        amt = abs(float(dr["amount"] or 0.0))
        dt = (dr["date"] or "")[:10]
        if dt >= ytd_start:
            div_ytd += amt
        if dt >= d12m_start:
            div_12m += amt
            ym = dt[:7]
            div_by_month[ym] = round(div_by_month.get(ym, 0.0) + amt, 2)

    total_ugain = round(cost_covered_val - total_cost, 2) if total_cost > 0 else None
    total_ugain_pct = round((total_ugain / total_cost) * 100.0, 2) if (total_ugain is not None and total_cost > 0) else None
    brokerage_cash = round(sum(h["market_value"] for h in holdings if h["sec_type"] == "cash"), 2)
    invested_val = round(max(0.0, total_val - brokerage_cash), 2)
    day_base = invested_val - total_day_gain if invested_val > 0 else (total_val - total_day_gain)
    day_gain_pct = round((total_day_gain / day_base) * 100.0, 2) if day_base > 0 else 0.0

    alloc_type = [
        {"label": k, "value": v, "pct": round((v / total_val) * 100.0, 1) if total_val > 0 else 0.0}
        for k, v in sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)
    ]
    alloc_sector = [
        {"label": k, "value": v, "pct": round((v / total_val) * 100.0, 1) if total_val > 0 else 0.0}
        for k, v in sorted(by_sector.items(), key=lambda kv: kv[1], reverse=True)
    ]

    return {
        "total_value": round(total_val, 2),
        "invested_value": invested_val,
        "brokerage_cash": brokerage_cash,
        "cost_covered_value": round(cost_covered_val, 2),
        "total_cost_basis": round(total_cost, 2) if total_cost > 0 else None,
        "unrealized_gain": total_ugain,
        "unrealized_gain_pct": total_ugain_pct,
        "day_gain": round(total_day_gain, 2),
        "day_gain_pct": day_gain_pct,
        "dividends_ytd": round(div_ytd, 2),
        "dividends_12m": round(div_12m, 2),
        "dividends_by_month": [{"month": k, "amount": v} for k, v in sorted(div_by_month.items())[-12:]],
        "holding_count": len(holdings),
        "holdings": holdings,
        "allocation": {"by_type": alloc_type, "by_sector": alloc_sector},
        "investment_txns": inv_txns,
    }


def _safe_fin_fts(raw: str) -> str:
    toks = [t for t in re.findall(r"[A-Za-z0-9_@.-]+", raw or "") if len(t) >= 2]
    return " AND ".join(f'"{t}"*' for t in toks[:10]) if toks else ""


def query_transactions(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    account_id: str = "",
    category: str = "",
    direction: str = "",
    pending_only: bool = False,
    start_date: str = "",
    end_date: str = "",
    limit: int = 120,
) -> List[Dict[str, Any]]:
    ensure_finance_schema(conn)
    lim = max(1, min(int(limit or 120), 500))
    clauses: List[str] = []
    params: List[Any] = []
    fts_join = ""
    q_str = query.strip()
    use_fts = False
    if q_str:
        fts_expr = _safe_fin_fts(q_str)
        if fts_expr:
            use_fts = True
            fts_join = "JOIN fin_transactions_fts f ON f.rowid = t.rowid"
            clauses.append("fin_transactions_fts MATCH ?")
            params.append(fts_expr)
    if account_id.strip():
        clauses.append("t.account_id = ?")
        params.append(account_id.strip())
    if category.strip():
        cat_u = category.strip().upper()
        grp = BUDGET_CATEGORY_GROUPS.get(cat_u)
        if grp:
            qmarks = ",".join("?" for _ in grp)
            clauses.append(f"(COALESCE(NULLIF(t.user_category, ''), t.category_primary) IN ({qmarks}))")
            params.extend(grp)
        else:
            clauses.append("(COALESCE(NULLIF(t.user_category, ''), t.category_primary) = ?)")
            params.append(cat_u)
    if direction == "outflow":
        clauses.append("t.amount < 0")
    elif direction == "inflow":
        clauses.append("t.amount > 0")
    if pending_only:
        clauses.append("t.pending = 1")
    if start_date.strip():
        clauses.append("t.date >= ?")
        params.append(start_date.strip()[:10])
    if end_date.strip():
        clauses.append("t.date <= ?")
        params.append(end_date.strip()[:10])

    def _run(join_sql: str, cl: List[str], prms: List[Any]) -> List[Dict[str, Any]]:
        where = f"WHERE {' AND '.join(cl)}" if cl else ""
        return [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT t.*, COALESCE(NULLIF(t.user_category, ''), t.category_primary) AS effective_category,
                       a.name AS account_name, a.custom_name AS account_custom_name,
                       a.institution_name, a.mask AS account_mask, a.type AS account_type
                FROM fin_transactions t
                {join_sql}
                LEFT JOIN fin_accounts a ON a.account_id = t.account_id
                {where}
                ORDER BY t.date DESC, t.pending DESC, t.transaction_id DESC
                LIMIT ?
                """,
                prms + [lim],
            ).fetchall()
        ]

    if use_fts:
        try:
            res = _run(fts_join, clauses, params)
            if res:
                return res
        except Exception:
            pass
        # Fallback to LIKE for partial substring/symbol queries
        q_like = f"%{q_str}%"
        like_clauses = ["(t.name LIKE ? OR t.merchant_name LIKE ? OR t.category_primary LIKE ? OR t.user_category LIKE ? OR t.notes LIKE ?)"] + clauses[1:]
        like_params = [q_like, q_like, q_like, q_like, q_like] + params[1:]
        return _run("", like_clauses, like_params)

    return _run("", clauses, params)


_INCOME_CATS = {"INCOME", "PAYROLL", "DIVIDEND", "INTEREST", "UNEMPLOYMENT", "TAX_REFUND"}
_EARNED_INCOME_RE = re.compile(
    r"\b(payroll|direct\s*dep|salary|wages|dividend|interest\s+payment|interest\s+earned|"
    r"unemployment|dws|tax\s*refund|irs\s*treas)\b",
    re.I,
)
_EXPLICIT_REFUND_RE = re.compile(
    r"\b(refund|return|reversal|chargeback|merchandise\s+credit|rebate)\b",
    re.I,
)

_SUBSCRIPTION_FAMILY_RULES: List[Tuple[re.Pattern, str, str]] = [
    (re.compile(r"google\s*\*?\s*one", re.I), "google_one", "Google One"),
    (re.compile(r"\b(anthropic|claude)\b", re.I), "anthropic", "Anthropic"),
    (re.compile(r"\b(openai|chatgpt)\b", re.I), "openai", "OpenAI"),
    (re.compile(r"\b(xai|grok|x\s+corp\.?\s+paid)\b", re.I), "xai_grok", "xAI / X"),
    (re.compile(r"\bcursor\b", re.I), "cursor", "Cursor"),
    (re.compile(r"\bcloudflare\b", re.I), "cloudflare", "Cloudflare"),
    (re.compile(r"\bgithub\b", re.I), "github", "GitHub"),
    (re.compile(r"\bfastmail\b", re.I), "fastmail", "Fastmail"),
    (re.compile(r"\b1password\b", re.I), "1password", "1Password"),
    (re.compile(r"\bmullvad\b", re.I), "mullvad", "Mullvad"),
    (re.compile(r"\btailscale\b", re.I), "tailscale", "Tailscale"),
    (re.compile(r"\b(youtube|you\s+tube)\b", re.I), "youtube", "YouTube"),
    (re.compile(r"\bspotify\b", re.I), "spotify", "Spotify"),
    (re.compile(r"\bnetflix\b", re.I), "netflix", "Netflix"),
    (re.compile(r"\b(apple\.com/bill|icloud)\b", re.I), "apple_icloud", "Apple / iCloud"),
]


def _normalize_subscription_family(name: str, merchant: str = "") -> Tuple[str, str]:
    blob = f"{merchant or ''} {name or ''}".strip()
    for pat, fkey, disp in _SUBSCRIPTION_FAMILY_RULES:
        if pat.search(blob):
            return fkey, disp
    raw = (merchant or name or "subscription").strip()
    cleaned = re.sub(r"\b\d{2}\s*m\b", "", raw, flags=re.I)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned.lower()).strip("_")[:24] or "subscription"
    return cleaned, raw


def _norm_merchant_match_key(name: str, merchant: str = "") -> str:
    blob = f"{merchant or ''} {name or ''}".lower()
    if "amazon" in blob or "amzn" in blob:
        return "amazon"
    fkey, _ = _normalize_subscription_family(name, merchant)
    if fkey and fkey != "subscription":
        return fkey[:18]
    return re.sub(r"[^a-z0-9]+", "", (merchant or name or "").lower())[:18]


def detect_local_recurring_streams(
    conn: sqlite3.Connection,
    *,
    today: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """
    Detect recurring software/AI/streaming subscriptions and concurrent multi-seat
    plans (e.g. 3 Google*One AI Ultra seats) directly from fin_transactions.
    """
    ref_today = today or datetime.now().astimezone().date()
    since_iso = (ref_today - timedelta(days=105)).isoformat()
    recent_45_iso = (ref_today - timedelta(days=45)).isoformat()
    known_ids = {
        r["stream_id"]: int(r["is_muted"] or 0)
        for r in conn.execute("SELECT stream_id, is_muted FROM fin_recurring WHERE stream_id LIKE 'local-%'").fetchall()
    }
    rows = conn.execute(
        """
        SELECT transaction_id, account_id, item_id, date, name, merchant_name, amount,
               COALESCE(NULLIF(user_category, ''), category_primary) AS cat
        FROM fin_transactions
        WHERE date >= ?
          AND amount < 0
          AND COALESCE(is_transfer, 0) = 0
        ORDER BY date ASC, transaction_id ASC
        """,
        (since_iso,),
    ).fetchall()

    # Cluster subscription-eligible outflows by (family_key, ±12% price tier)
    clusters: List[Dict[str, Any]] = []
    for r in rows:
        amt = abs(float(r["amount"] or 0.0))
        if amt < 1.0:
            continue
        nm = r["name"] or ""
        merch = r["merchant_name"] or ""
        cat = (r["cat"] or "").upper()
        blob = f"{merch} {nm}"
        is_sub_eligible = (
            cat in ("SOFTWARE_AND_AI", "STREAMING_AND_MEDIA")
            or bool(_AI_CLOUD_RE.search(blob))
            or bool(_STREAMING_RE.search(blob))
            or bool(re.search(r"\b(subscription|membership|monthly)\b", blob, re.I))
        )
        if not is_sub_eligible:
            continue
        fkey, disp = _normalize_subscription_family(nm, merch)
        matched_cluster = None
        for cl in clusters:
            if cl["family_key"] == fkey and abs(amt - cl["mean_amt"]) <= max(1.50, cl["mean_amt"] * 0.12):
                matched_cluster = cl
                break
        tx_entry = {
            "transaction_id": r["transaction_id"],
            "account_id": r["account_id"] or "",
            "item_id": r["item_id"] or "",
            "date": (r["date"] or "")[:10],
            "amount": round(amt, 2),
            "cat": _auto_category_override(cat, nm, merch),
            "name": nm,
            "merchant": merch,
        }
        if matched_cluster is None:
            clusters.append({
                "family_key": fkey,
                "display_name": disp,
                "mean_amt": amt,
                "txns": [tx_entry],
            })
        else:
            matched_cluster["txns"].append(tx_entry)
            matched_cluster["mean_amt"] = sum(x["amount"] for x in matched_cluster["txns"]) / len(matched_cluster["txns"])

    synthesized: List[Dict[str, Any]] = []
    for cl in clusters:
        txns = cl["txns"]
        if len(txns) < 2:
            continue
        latest_dt_str = txns[-1]["date"]
        if latest_dt_str < recent_45_iso:
            continue
        try:
            latest_dt = date.fromisoformat(latest_dt_str)
            first_dt = date.fromisoformat(txns[0]["date"])
        except Exception:
            continue

        # Charges within [latest_dt - 24 days, latest_dt] represent distinct concurrent seats in the current cycle
        cycle_floor = (latest_dt - timedelta(days=24)).isoformat()
        current_cycle_txns = [t for t in txns if t["date"] >= cycle_floor]
        seat_count = len(current_cycle_txns)
        span_days = (latest_dt - first_dt).days

        # Require either multi-month recurrence (span >= 25d) OR multi-seat known subscription family (seat_count >= 2)
        known_family = any(pat.search(f"{txns[-1]['merchant']} {txns[-1]['name']}") for pat, _, _ in _SUBSCRIPTION_FAMILY_RULES)
        if span_days < 25 and not (known_family and seat_count >= 2):
            continue

        tier_bucket = int(round(cl["mean_amt"] / 5.0) * 5) if cl["mean_amt"] >= 20 else int(round(cl["mean_amt"]))
        for idx, stx in enumerate(current_cycle_txns, start=1):
            sid = f"local-{cl['family_key']}-t{tier_bucket}-s{idx}"
            if known_ids.get(sid):
                continue
            try:
                nxt_dt = _add_months_safe(date.fromisoformat(stx["date"]), 1).isoformat()
            except Exception:
                nxt_dt = ""
            disp_lbl = f"{cl['display_name']} (Seat {idx}/{seat_count})" if seat_count > 1 else cl["display_name"]
            synthesized.append({
                "stream_id": sid,
                "account_id": stx["account_id"],
                "item_id": stx["item_id"],
                "direction": "outflow",
                "merchant_name": disp_lbl,
                "description": stx["name"],
                "category": stx["cat"] or "SOFTWARE_AND_AI",
                "frequency": "MONTHLY",
                "average_amount": round(stx["amount"], 2),
                "last_amount": round(stx["amount"], 2),
                "last_date": stx["date"],
                "next_expected_date": nxt_dt,
                "is_active": 1,
                "is_muted": 0,
                "status": "MATURE",
                "family_key": cl["family_key"],
                "price_bucket": tier_bucket,
                "seat_index": idx,
                "seat_count": seat_count,
                "source": "local_detector",
            })
    # Keep an inactive row per detected stream: the mute button updates fin_recurring by stream_id
    new_rows = [s for s in synthesized if s["stream_id"] not in known_ids]
    if new_rows:
        now = utc_now_iso()
        conn.executemany(
            "INSERT OR IGNORE INTO fin_recurring(stream_id, account_id, item_id, direction, merchant_name, description, "
            "category, frequency, average_amount, last_amount, last_date, is_active, updated_at) "
            "VALUES(?, ?, ?, 'outflow', ?, ?, ?, 'MONTHLY', ?, ?, ?, 0, ?)",
            [
                (s["stream_id"], s["account_id"], s["item_id"], s["merchant_name"], s["description"],
                 s["category"], s["average_amount"], s["last_amount"], s["last_date"], now)
                for s in new_rows
            ],
        )
        conn.commit()
    return synthesized


def build_finance_dashboard(conn: sqlite3.Connection, tx_limit: int = 100) -> Dict[str, Any]:
    ensure_finance_schema(conn)
    repair_transfer_flags(conn)
    cfg_status = get_public_config_status(conn)
    items = [dict(r) for r in conn.execute("SELECT * FROM fin_items ORDER BY institution_name ASC").fetchall()]
    item_sync_dates: Dict[str, date] = {}
    for it in items:
        try:
            it["products"] = json.loads(it.get("products_json") or "[]")
        except Exception:
            it["products"] = []
        ls_raw = (it.get("last_sync_at") or "")[:10]
        if len(ls_raw) == 10:
            try:
                item_sync_dates[it["item_id"]] = date.fromisoformat(ls_raw)
            except Exception:
                pass

    all_accts_raw = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM fin_accounts
            ORDER BY is_hidden ASC,
                     CASE type WHEN 'depository' THEN 1 WHEN 'investment' THEN 2 WHEN 'credit' THEN 3 WHEN 'loan' THEN 4 ELSE 5 END,
                     institution_name ASC, current_balance DESC
            """
        ).fetchall()
    ]
    accounts: List[Dict[str, Any]] = []
    hidden_accounts: List[Dict[str, Any]] = []
    for a in all_accts_raw:
        a["display_name"] = clean_account_display(
            a.get("institution_name", ""),
            a.get("name", ""),
            a.get("custom_name", ""),
            a.get("mask", ""),
        )
        if a.get("is_hidden"):
            hidden_accounts.append(a)
        else:
            accounts.append(a)

    total_cash = 0.0
    manual_inv_bal = 0.0
    total_cc = 0.0
    total_cc_lim = 0.0
    total_loans = 0.0
    other_assets = 0.0
    upcoming_bills: List[Dict[str, Any]] = []
    today = datetime.now().astimezone().date()
    today_iso = today.strftime("%Y-%m-%d")
    in_21d = (today + timedelta(days=21)).strftime("%Y-%m-%d")

    for a in accounts:
        t = (a["type"] or "").lower()
        bal = float(a["current_balance"] or 0.0)
        if t == "depository":
            total_cash += bal
        elif t == "investment":
            if a.get("is_manual"):
                manual_inv_bal += bal
        elif t == "credit":
            cur_cc = _amount_owed(bal, a.get("is_manual"))
            total_cc += cur_cc
            if a.get("credit_limit"):
                total_cc_lim += float(a["credit_limit"])
                a["utilization_pct"] = round((max(0.0, cur_cc) / float(a["credit_limit"])) * 100.0, 1) if float(a["credit_limit"]) > 0 else 0.0
            if a.get("next_due_date") and a["next_due_date"] >= today_iso and cur_cc > 0.01:
                stmt_bal = _safe_float(a.get("last_statement_balance"), None)
                min_pay = _safe_float(a.get("min_payment"), None)
                # Don't alarm with an already-paid stale statement balance higher than current balance
                eff_due = min_pay if (min_pay is not None and min_pay > 0) else (min(cur_cc, stmt_bal) if (stmt_bal is not None and stmt_bal > 0) else cur_cc)
                inst_lbl = (a.get("institution_name") or "").strip()
                disp = a["display_name"]
                bill_label = f"{inst_lbl} {disp}".strip() if (inst_lbl and not disp.lower().startswith(inst_lbl.lower())) else disp
                if a.get("mask"):
                    bill_label += f" ••{a['mask']}"
                upcoming_bills.append({
                    "kind": "credit_card",
                    "name": f"{bill_label} Payment Due",
                    "due_date": a["next_due_date"],
                    "amount": round(float(eff_due), 2),
                    "current_balance": round(cur_cc, 2),
                    "statement_balance": round(stmt_bal, 2) if stmt_bal is not None else None,
                })
        elif t == "loan":
            total_loans += _amount_owed(bal, a.get("is_manual"))
        else:
            other_assets += bal

    portfolio = build_portfolio_report(conn, inv_tx_limit=80)
    # Include manual investment/crypto accounts alongside live Plaid holdings!
    effective_inv = round(_linked_investment_value(conn) + manual_inv_bal, 2)
    net_worth = round(total_cash + effective_inv + other_assets - total_cc - total_loans, 2)

    # Most recent 90 days of Net Worth snapshots (never frozen on oldest 90!)
    nw_hist = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM (SELECT * FROM fin_net_worth_snapshots ORDER BY snap_date DESC LIMIT 90) ORDER BY snap_date ASC"
        ).fetchall()
    ]
    nw_delta = None
    nw_delta_pct = None
    earlier = [s for s in nw_hist if s["snap_date"] < today_iso]  # today's snapshot may not exist yet
    if earlier:
        prev_nw = float(earlier[-1]["net_worth_usd"] or 0.0)
        nw_delta = round(net_worth - prev_nw, 2)
        if abs(prev_nw) > 0.01:
            nw_delta_pct = round((nw_delta / abs(prev_nw)) * 100.0, 2)

    # 30-day Cashflow & 6-month Cashflow & Category Spending (netting refunds against spend!)
    d30 = (today - timedelta(days=30)).strftime("%Y-%m-%d")
    mtd_start = today.strftime("%Y-%m-01")
    d6m = (today - timedelta(days=185)).strftime("%Y-%m-%d")

    tx_6m = conn.execute(
        """
        SELECT t.date, t.amount, t.is_transfer, t.name, t.merchant_name, t.category_detailed,
               COALESCE(NULLIF(t.merchant_name, ''), t.name) AS merch,
               COALESCE(NULLIF(t.user_category, ''), t.category_primary) AS cat,
               COALESCE(a.type, 'depository') AS acct_type
        FROM fin_transactions t
        LEFT JOIN fin_accounts a ON a.account_id = t.account_id
        WHERE t.date >= ?
        ORDER BY t.date ASC, t.transaction_id ASC
        """,
        (d6m,),
    ).fetchall()

    # Build 90-day prior-purchase lookup by normalized merchant so depository refunds (e.g. Amazon RTS)
    # offset spending instead of inflating earned income, without sweeping unrelated P2P/income credits.
    prior_purchases_by_merch: Dict[str, List[Tuple[date, float, str]]] = {}
    for tr in tx_6m:
        if tr["is_transfer"]:
            continue
        amt_v = float(tr["amount"] or 0.0)
        if amt_v < 0:
            dt_s = (tr["date"] or "")[:10]
            try:
                dt_o = date.fromisoformat(dt_s)
            except Exception:
                continue
            mkey = _norm_merchant_match_key(tr["name"] or "", tr["merchant_name"] or "")
            if mkey:
                prior_purchases_by_merch.setdefault(mkey, []).append(
                    (dt_o, abs(amt_v), (tr["cat"] or "SHOPPING").upper())
                )

    inc_30d = 0.0
    other_inflows_30d = 0.0
    refunds_30d = 0.0
    spend_30d = 0.0
    cat_30d: Dict[str, float] = {}
    cat_mtd: Dict[str, float] = {}
    cat_30d_merch: Dict[str, Dict[str, List[Any]]] = {}
    cat_mtd_merch: Dict[str, Dict[str, List[Any]]] = {}
    by_month: Dict[str, Dict[str, float]] = {}

    for tr in tx_6m:
        if tr["is_transfer"]:
            continue
        amt = float(tr["amount"] or 0.0)
        dt = (tr["date"] or "")[:10]
        ym = dt[:7]
        cat = (tr["cat"] or "UNCATEGORIZED").upper()
        merch = (tr["merch"] or "Other").strip()[:42]
        acct_type = (tr["acct_type"] or "depository").lower()
        raw_blob = f"{tr['name'] or ''} {tr['merchant_name'] or ''} {tr['category_detailed'] or ''}"
        if ym not in by_month:
            by_month[ym] = {"income": 0.0, "spend": 0.0}
        if amt > 0:
            explicit_refund = bool(_EXPLICIT_REFUND_RE.search(raw_blob))
            is_earned = (cat in _INCOME_CATS or bool(_EARNED_INCOME_RE.search(raw_blob))) and not explicit_refund
            matched_purchase_cat = ""
            if not is_earned:
                mkey = _norm_merchant_match_key(tr["name"] or "", tr["merchant_name"] or "")
                try:
                    cur_d = date.fromisoformat(dt)
                except Exception:
                    cur_d = None
                if mkey and cur_d and mkey in prior_purchases_by_merch:
                    recent_out = [
                        (pd, pamt, pcat)
                        for (pd, pamt, pcat) in prior_purchases_by_merch[mkey]
                        if 0 <= (cur_d - pd).days <= 90
                    ]
                    if recent_out and amt <= sum(x[1] for x in recent_out) * 1.15:
                        matched_purchase_cat = recent_out[-1][2]
            is_refund = (
                not is_earned
                and (
                    acct_type == "credit"
                    or explicit_refund
                    or bool(matched_purchase_cat)
                    or (cat not in _INCOME_CATS and cat != "UNCATEGORIZED" and acct_type != "depository")
                )
            )
            if is_refund:
                eff_ref_cat = matched_purchase_cat or (cat if cat != "UNCATEGORIZED" else "SHOPPING")
                by_month[ym]["spend"] = max(0.0, by_month[ym]["spend"] - amt)
                if dt >= d30:
                    refunds_30d = round(refunds_30d + amt, 2)
                    spend_30d = max(0.0, spend_30d - amt)
                    cat_30d[eff_ref_cat] = round(max(0.0, cat_30d.get(eff_ref_cat, 0.0) - amt), 2)
                if dt >= mtd_start:
                    cat_mtd[eff_ref_cat] = round(max(0.0, cat_mtd.get(eff_ref_cat, 0.0) - amt), 2)
            elif is_earned:
                by_month[ym]["income"] += amt
                if dt >= d30:
                    inc_30d += amt
            else:
                if dt >= d30:
                    other_inflows_30d = round(other_inflows_30d + amt, 2)
        elif amt < 0:
            out_abs = abs(amt)
            by_month[ym]["spend"] += out_abs
            if dt >= d30:
                spend_30d += out_abs
                cat_30d[cat] = round(cat_30d.get(cat, 0.0) + out_abs, 2)
                m_map = cat_30d_merch.setdefault(cat, {})
                entry = m_map.get(merch)
                if entry:
                    entry[0] = round(entry[0] + out_abs, 2)
                    entry[1] += 1
                else:
                    m_map[merch] = [round(out_abs, 2), 1]
            if dt >= mtd_start:
                cat_mtd[cat] = round(cat_mtd.get(cat, 0.0) + out_abs, 2)
                m_map2 = cat_mtd_merch.setdefault(cat, {})
                entry2 = m_map2.get(merch)
                if entry2:
                    entry2[0] = round(entry2[0] + out_abs, 2)
                    entry2[1] += 1
                else:
                    m_map2[merch] = [round(out_abs, 2), 1]

    # All-time category & top-merchant rollup (fast indexed aggregate for drilldown tooltips & gaming/Steam totals!)
    all_time_by_cat: Dict[str, float] = {}
    all_time_top_merch: Dict[str, List[Dict[str, Any]]] = {}
    for ar in conn.execute(
        """
        SELECT COALESCE(NULLIF(user_category, ''), category_primary) AS cat,
               COALESCE(NULLIF(merchant_name, ''), name) AS merch,
               COUNT(*) AS cnt, ROUND(SUM(ABS(amount)), 2) AS total
        FROM fin_transactions
        WHERE amount < 0 AND COALESCE(is_transfer, 0) = 0
        GROUP BY cat, merch
        ORDER BY total DESC
        """
    ).fetchall():
        c_key = (ar["cat"] or "UNCATEGORIZED").upper()
        tot_v = float(ar["total"] or 0.0)
        all_time_by_cat[c_key] = round(all_time_by_cat.get(c_key, 0.0) + tot_v, 2)
        lst = all_time_top_merch.setdefault(c_key, [])
        if len(lst) < 5:
            lst.append({"merchant": (ar["merch"] or "Other")[:38], "total": round(tot_v, 2), "count": int(ar["cnt"] or 0)})

    def _top_merch_list(m_dict: Dict[str, List[Any]], limit_n: int = 3) -> List[Dict[str, Any]]:
        return [
            {"merchant": k, "total": round(v[0], 2), "count": v[1]}
            for k, v in sorted(m_dict.items(), key=lambda kv: kv[1][0], reverse=True)[:limit_n]
        ]

    cashflow_by_month = [
        {"month": ym, "income": round(v["income"], 2), "spend": round(v["spend"], 2), "net": round(v["income"] - v["spend"], 2)}
        for ym, v in sorted(by_month.items())[-6:]
    ]
    net_30d = round((inc_30d + other_inflows_30d) - spend_30d, 2)
    if inc_30d >= 500.0:
        savings_rate_30d: Optional[float] = round(((inc_30d - spend_30d) / inc_30d) * 100.0, 1)
        savings_rate_note = ""
    else:
        savings_rate_30d = None
        savings_rate_note = "Earned income < $500 in last 30d; showing net operating cashflow instead of % savings rate."

    # Budgets + MTD progress (respecting parent rollups like FOOD_AND_DRINK -> GROCERIES + DINING_AND_COFFEE)
    budget_rows = [dict(r) for r in conn.execute("SELECT * FROM fin_budgets ORDER BY category ASC").fetchall()]
    budget_map = {b["category"].upper(): b for b in budget_rows}
    budgets_out = []
    for b in budget_rows:
        cat = b["category"].upper()
        lim_u = float(b["monthly_limit_usd"] or 0.0)
        sub_cats = BUDGET_CATEGORY_GROUPS.get(cat, (cat,))
        sp_u = round(sum(cat_mtd.get(sc, 0.0) for sc in sub_cats), 2)
        sp_30 = round(sum(cat_30d.get(sc, 0.0) for sc in sub_cats), 2)
        sp_all = round(sum(all_time_by_cat.get(sc, 0.0) for sc in sub_cats), 2)
        merged_mtd_m: Dict[str, List[Any]] = {}
        for sc in sub_cats:
            for mk, mv in (cat_mtd_merch.get(sc) or {}).items():
                cur_m = merged_mtd_m.get(mk)
                if cur_m:
                    cur_m[0] = round(cur_m[0] + mv[0], 2)
                    cur_m[1] += mv[1]
                else:
                    merged_mtd_m[mk] = [mv[0], mv[1]]
        budgets_out.append({
            "category": cat,
            "monthly_limit_usd": lim_u,
            "spent_mtd_usd": sp_u,
            "spent_30d_usd": sp_30,
            "spent_all_time_usd": sp_all,
            "pct_used": round((sp_u / lim_u) * 100.0, 1) if lim_u > 0 else 0.0,
            "top_merchants_mtd": _top_merch_list(merged_mtd_m, 3),
            "notes": b.get("notes") or "",
        })

    spending_by_cat = [
        {
            "category": k,
            "spent_30d": round(v, 2),
            "spent_mtd": round(cat_mtd.get(k, 0.0), 2),
            "spent_all_time": round(all_time_by_cat.get(k, 0.0), 2),
            "pct_of_spend": round((v / spend_30d) * 100.0, 1) if spend_30d > 0 else 0.0,
            "budget_limit": budget_map[k]["monthly_limit_usd"] if k in budget_map else None,
            "top_merchants": _top_merch_list(cat_30d_merch.get(k) or {}, 3),
            "top_merchants_all_time": (all_time_top_merch.get(k) or [])[:3],
        }
        for k, v in sorted(cat_30d.items(), key=lambda kv: kv[1], reverse=True)[:15]
        if v > 0
    ]

    # Recurring streams — filter linked CC paydowns & stale streams, and merge local multi-seat subscriptions!
    credit_acct_ids, credit_brand_tokens = _get_linked_credit_tokens(conn)
    plaid_recurring = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM fin_recurring WHERE is_active = 1 AND COALESCE(is_muted, 0) = 0 "
            "ORDER BY direction DESC, last_date DESC, average_amount DESC LIMIT 100"
        ).fetchall()
    ]
    local_recurring = detect_local_recurring_streams(conn, today=today)
    # Local multi-seat streams lead for seat-counted families so seat_index 1..N is preserved cleanly
    raw_recurring = local_recurring + plaid_recurring
    freq_mult = {"WEEKLY": 4.333, "BIWEEKLY": 2.167, "SEMI_MONTHLY": 2.0, "MONTHLY": 1.0, "QUARTERLY": 1.0 / 3.0, "ANNUALLY": 1.0 / 12.0}
    dedup_rec: Dict[Tuple[str, str, str, int, int], Dict[str, Any]] = {}
    stale_recurring_count = 0
    transfer_recurring_filtered = 0
    for rc in raw_recurring:
        if _is_recurring_transfer(rc, credit_acct_ids, credit_brand_tokens):
            transfer_recurring_filtered += 1
            continue
        if _is_recurring_stream_stale(rc, today=today, item_sync_dates=item_sync_dates):
            stale_recurring_count += 1
            continue
        rc["average_amount"] = round(float(rc.get("average_amount") or 0.0), 2)
        rc["last_amount"] = round(float(rc.get("last_amount") or 0.0), 2)
        raw_name = (rc.get("merchant_name") or rc.get("description") or "Subscription").strip()
        fkey = rc.get("family_key") or _normalize_subscription_family(rc.get("description") or "", raw_name)[0]
        amt_ref = rc["average_amount"] or rc["last_amount"]
        pbucket = int(rc.get("price_bucket") if rc.get("price_bucket") is not None else (round(amt_ref / 5.0) * 5 if amt_ref >= 20 else round(amt_ref)))
        seat_idx = int(rc.get("seat_index") or 1)
        dkey = (fkey, (rc.get("direction") or "outflow").lower(), (rc.get("frequency") or "MONTHLY").upper(), pbucket, seat_idx)
        if dkey in dedup_rec:
            dedup_rec[dkey].setdefault("merged_stream_ids", [dedup_rec[dkey]["stream_id"]]).append(rc["stream_id"])
            dedup_rec[dkey]["merged_count"] = len(dedup_rec[dkey]["merged_stream_ids"])
            continue
        rc["merged_stream_ids"] = [rc["stream_id"]]
        rc["merged_count"] = 1
        dedup_rec[dkey] = rc

    recurring_rows = sorted(dedup_rec.values(), key=lambda x: (0 if x["direction"] == "outflow" else 1, -x["average_amount"], int(x.get("seat_index") or 1)))
    rec_out_mo = 0.0
    rec_in_mo = 0.0
    cal_win_start = today - timedelta(days=35)
    cal_win_end = today + timedelta(days=365)
    in_45d = (today + timedelta(days=45)).strftime("%Y-%m-%d")
    calendar_recurring: List[Dict[str, Any]] = []

    for rc in recurring_rows:
        mult = freq_mult.get((rc.get("frequency") or "MONTHLY").upper(), 1.0)
        mo_est = round(float(rc["average_amount"] or 0.0) * mult, 2)
        rc["monthly_estimate"] = mo_est
        proj_next, occ_dates = project_recurring_occurrences(
            rc, today=today, window_start=cal_win_start, window_end=cal_win_end, item_sync_dates=item_sync_dates
        )
        rc["projected_next_date"] = proj_next
        rc["effective_next_date"] = proj_next or (rc.get("next_expected_date") or "")
        rc["is_projected_date"] = bool(proj_next and proj_next != (rc.get("next_expected_date") or ""))
        disp_name = rc.get("merchant_name") or rc.get("description") or "Subscription"
        amt_est = round(float(rc.get("average_amount") or rc.get("last_amount") or 0.0), 2)
        for occ in occ_dates:
            calendar_recurring.append({
                "stream_id": rc["stream_id"],
                "kind": "recurring_inflow" if rc["direction"] == "inflow" else "recurring",
                "direction": rc["direction"],
                "name": disp_name,
                "due_date": occ,
                "amount": amt_est,
                "frequency": rc.get("frequency") or "MONTHLY",
                "category": rc.get("category") or "",
                "projected": occ != (rc.get("next_expected_date") or "") and occ != (rc.get("last_date") or ""),
            })
        if rc["direction"] == "outflow":
            rec_out_mo += mo_est
            nd = rc["effective_next_date"]
            if nd and today_iso <= nd <= in_45d:
                upcoming_bills.append({
                    "kind": "recurring",
                    "direction": "outflow",
                    "name": disp_name,
                    "due_date": nd,
                    "amount": amt_est,
                    "frequency": rc.get("frequency") or "MONTHLY",
                    "projected": rc["is_projected_date"],
                })
        else:
            rec_in_mo += mo_est
            nd = rc["effective_next_date"]
            if nd and today_iso <= nd <= in_45d:
                upcoming_bills.append({
                    "kind": "recurring_inflow",
                    "direction": "inflow",
                    "name": disp_name,
                    "due_date": nd,
                    "amount": amt_est,
                    "frequency": rc.get("frequency") or "MONTHLY",
                    "projected": rc["is_projected_date"],
                })

    calendar_recurring.sort(key=lambda x: (x.get("due_date") or "9999-99-99", x.get("name") or ""))
    upcoming_bills.sort(key=lambda x: x.get("due_date") or "9999-99-99")
    recent_txns = query_transactions(conn, limit=tx_limit)
    wallet_signals = scan_email_wallet_signals(conn, limit=20)
    monthly_burn_ref = spend_30d if spend_30d > 50 else rec_out_mo
    liquid_cash = round(total_cash + float(portfolio.get("brokerage_cash") or 0.0), 2)
    cash_runway_months = round(liquid_cash / monthly_burn_ref, 1) if (monthly_burn_ref > 0 and liquid_cash > 0) else None
    depository_runway_months = round(total_cash / monthly_burn_ref, 1) if (monthly_burn_ref > 0 and total_cash > 0) else None

    return {
        "config": cfg_status,
        "kpis": {
            "net_worth": net_worth,
            "net_worth_delta": nw_delta,
            "net_worth_delta_pct": nw_delta_pct,
            "total_cash": round(total_cash, 2),
            "liquid_cash": liquid_cash,
            "total_investments": round(effective_inv, 2),
            "brokerage_cash": portfolio["brokerage_cash"],
            "invested_value": portfolio["invested_value"],
            "total_cost_basis": portfolio["total_cost_basis"],
            "unrealized_gain": portfolio["unrealized_gain"],
            "unrealized_gain_pct": portfolio["unrealized_gain_pct"],
            "day_gain": portfolio["day_gain"],
            "day_gain_pct": portfolio["day_gain_pct"],
            "total_credit_debt": round(total_cc, 2),
            "total_credit_limit": round(total_cc_lim, 2),
            "credit_utilization_pct": round((max(0.0, total_cc) / total_cc_lim) * 100.0, 1) if total_cc_lim > 0 else 0.0,
            "total_loan_debt": round(total_loans, 2),
            "other_assets": round(other_assets, 2),
            "income_30d": round(inc_30d, 2),
            "earned_income_30d": round(inc_30d, 2),
            "other_inflows_30d": round(other_inflows_30d, 2),
            "refunds_netted_30d": round(refunds_30d, 2),
            "spend_30d": round(spend_30d, 2),
            "net_cashflow_30d": net_30d,
            "net_operating_cashflow_30d": net_30d,
            "savings_rate_30d": savings_rate_30d,
            "savings_rate_note": savings_rate_note,
            "cash_runway_months": cash_runway_months,
            "depository_runway_months": depository_runway_months,
            "recurring_monthly_outflow": round(rec_out_mo, 2),
            "recurring_monthly_inflow": round(rec_in_mo, 2),
            "stale_recurring_halted": stale_recurring_count,
            "transfer_recurring_filtered": transfer_recurring_filtered,
            "dividends_ytd": portfolio["dividends_ytd"],
            "dividends_12m": portfolio["dividends_12m"],
            "account_count": len(accounts),
            "hidden_account_count": len(hidden_accounts),
            "item_count": len(items),
            "holding_count": portfolio["holding_count"],
        },
        "items": items,
        "accounts": accounts,
        "hidden_accounts": hidden_accounts,
        "portfolio": portfolio,
        "recent_transactions": recent_txns,
        "spending_by_category_30d": spending_by_cat,
        "all_time_by_category": [
            {"category": k, "total": round(v, 2), "top_merchants": (all_time_top_merch.get(k) or [])[:4]}
            for k, v in sorted(all_time_by_cat.items(), key=lambda kv: kv[1], reverse=True)[:18]
            if v > 0
        ],
        "cashflow_by_month": cashflow_by_month,
        "net_worth_history": nw_hist,
        "recurring": recurring_rows,
        "calendar_recurring": calendar_recurring,
        "budgets": budgets_out,
        "upcoming_bills": upcoming_bills[:25],
        "wallet_signals": wallet_signals,
    }


# ==============================================================================
# 7. CLI Entrypoint (Interactive Key Setup, Institution Search, Sync, Sandbox)
# ==============================================================================


def main() -> int:
    parser = argparse.ArgumentParser(description="Life OS Money Manager & Plaid CLI")
    parser.add_argument("--data-dir", default=os.environ.get("LIFE_OS_DATA_DIR") or os.path.expanduser("~/.gemini/cortex"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_cfg = sub.add_parser("configure", help="Save & verify Plaid credentials locally (~/.config/life-os/plaid_secrets.json)")
    p_cfg.add_argument("--client-id", default="")
    p_cfg.add_argument("--production-secret", default="")
    p_cfg.add_argument("--sandbox-secret", default="")
    p_cfg.add_argument("--env", default="production", choices=["production", "sandbox", "development"])
    p_cfg.add_argument("--redirect-uri", default=None)
    p_cfg.add_argument("--backup-1password", action="store_true")
    p_cfg.add_argument("--no-validate", action="store_true")

    p_srch = sub.add_parser("search", help="Free pre-flight Plaid institution search (0 Trial slots used)")
    p_srch.add_argument("query")
    p_srch.add_argument("--env", default="")

    p_sync = sub.add_parser("sync", help="Sync all connected Plaid accounts, transactions & Robinhood holdings")
    p_sync.add_argument("--item-id", default="")
    p_sync.add_argument("--quotes", action="store_true")

    sub.add_parser("status", help="Show masked Plaid configuration and Net Worth summary")

    p_sb = sub.add_parser("sandbox-demo", help="Connect Plaid Sandbox demo institution (0 Production slots used)")
    p_sb.add_argument("--institution-id", default="ins_109508")

    ns = parser.parse_args()
    data_dir = Path(ns.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(private_file(data_dir / "life_os.db"), timeout=25.0)
    conn.row_factory = sqlite3.Row
    ensure_finance_schema(conn)

    try:
        if ns.cmd == "configure":
            cid = ns.client_id or input("Plaid client_id: ").strip()
            psec = ns.production_secret
            if not psec and ns.env == "production":
                import getpass
                psec = getpass.getpass("Plaid production secret (hidden): ").strip()
            res = configure_plaid(
                client_id=cid,
                production_secret=psec,
                sandbox_secret=ns.sandbox_secret,
                env=ns.env,
                redirect_uri=ns.redirect_uri,
                validate=not ns.no_validate,
                backup_1password=ns.backup_1password,
            )
            print(json.dumps(res, indent=2))
            return 0 if res.get("ok") else 1
        if ns.cmd == "search":
            client = get_client(env=ns.env or None)
            print(json.dumps(client.search_institutions(ns.query), indent=2))
            return 0
        if ns.cmd == "sync":
            print(json.dumps(sync_all_items(conn, item_id=ns.item_id, refresh_quotes=ns.quotes), indent=2))
            return 0
        if ns.cmd == "status":
            dash = build_finance_dashboard(conn, tx_limit=10)
            print(json.dumps({"config": dash["config"], "kpis": dash["kpis"], "items": dash["items"]}, indent=2))
            return 0
        if ns.cmd == "sandbox-demo":
            client = get_client(env="sandbox")
            pt = client.sandbox_create_public_token(ns.institution_id)
            res = register_linked_item(conn, public_token=pt, env="sandbox", institution_id=ns.institution_id, auto_sync=True)
            print(json.dumps(res, indent=2))
            return 0
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
