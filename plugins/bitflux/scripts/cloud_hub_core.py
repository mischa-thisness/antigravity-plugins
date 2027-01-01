#!/usr/bin/env python3
"""
Bitflux Core Engine (`bitflux` v2.3.0).

Pure Python 3.9+ stdlib cross-platform telemetry, live run progress parser,
Peer Mesh aggregator (with sleeping-peer fast-fail circuit breaker & wake-sync),
Idle-GPU Orphan Watchdog, 90-Day CU Expiration Radar, `colab.log` bloat guard,
and unified Tri-Ultra (U1/U2/U3) Colab GPU/CU + GCloud Credit Treasury engine.

Works identically on Windows 11 (`win-host`) and macOS (`mac-host`).
Also runnable directly as:
    python cloud_hub_core.py --local-snapshot
so peer machines can fetch a complete local telemetry payload in one silent
Peer Mesh HTTP call without stealing GUI focus or showing HUD banners.
"""
from __future__ import annotations

import calendar
import concurrent.futures
import copy
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    import cloud_quota_analytics as token_analytics
except Exception:
    token_analytics = None  # type: ignore

try:
    import claude_telemetry as claude_mod
except Exception:
    claude_mod = None  # type: ignore

VERSION = "2.4.0"

HOME = Path.home()
HUB_CONFIG_DIR = Path(
    os.environ.get("BITFLUX_DIR")
    or os.environ.get("COLAB_CLOUD_HUB_DIR")
    or str(HOME / ".config" / "bitflux")
)
LEGACY_HUB_CONFIG_DIR = HOME / ".config" / "colab-cloud-hub"
CREDITS_FILE = HUB_CONFIG_DIR / "credits.json"
EVENTS_FILE = HUB_CONFIG_DIR / "events.jsonl"
SURPLUS_BUDGET_FILE = HUB_CONFIG_DIR / "surplus_budget.json"
COLAB_ADC_DIR = HUB_CONFIG_DIR / "colab_adc"
GCLOUD_ADC_DIR = HUB_CONFIG_DIR / "gcloud_adc"

COLAB_CLI_DIR = HOME / ".config" / "colab-cli"
COLAB_LOG_FILE = COLAB_CLI_DIR / "colab.log"
COLAB_SESSIONS_FILE = COLAB_CLI_DIR / "sessions.json"
COLAB_HISTORY_DIR = COLAB_CLI_DIR / "history"


def _resolve_hub_file(filename: str) -> Path:
    primary = HUB_CONFIG_DIR / filename
    if primary.exists():
        return primary
    legacy = LEGACY_HUB_CONFIG_DIR / filename
    if legacy.exists():
        return legacy
    return primary


def colab_slot_adc_path(slot_key: str) -> Path:
    """Return isolated Google ADC JSON path for a specific Ultra slot (primary/secondary/tertiary)."""
    sk = (slot_key or "primary").strip().lower()
    direct = COLAB_ADC_DIR / f"{sk}.json"
    if direct.is_file():
        return direct
    gcloud_nested = GCLOUD_ADC_DIR / sk / "application_default_credentials.json"
    if gcloud_nested.is_file():
        return gcloud_nested
    legacy_direct = LEGACY_HUB_CONFIG_DIR / "colab_adc" / f"{sk}.json"
    if legacy_direct.is_file():
        return legacy_direct
    return direct


def colab_slot_sessions_path(slot_key: str) -> Path:
    """Return isolated Colab CLI session state path for a specific Ultra slot."""
    sk = (slot_key or "primary").strip().lower()
    return HUB_CONFIG_DIR / f"colab_sessions_{sk}.json"

MESH_CONFIG_DIR = HOME / ".config" / "antigravity-mesh"
MESH_PEERS_FILE = MESH_CONFIG_DIR / "peers.json"
MESH_TOKEN_FILE = MESH_CONFIG_DIR / "token"

IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")

# Standard Google Colab CU burn rates (observed + documented estimates)
DEFAULT_GPU_CU_RATES: Dict[str, float] = {
    "H100": 14.50,
    "A100": 11.77,
    "G4": 10.05,
    "V6E1": 6.50,
    "V5E1": 5.20,
    "L4": 2.33,
    "T4": 1.96,
    "CPU": 0.26,
    "CPU High-RAM": 0.26,
}

GPU_DISPLAY_LABELS: Dict[str, str] = {
    "G4": "G4 (RTX PRO 6000 96GB)",
    "L4": "L4 (24GB Ada RT)",
    "A100": "A100 (40/80GB)",
    "H100": "H100 (80GB)",
    "T4": "T4 (16GB)",
    "V6E1": "TPU v6e-1",
    "V5E1": "TPU v5e-1",
    "CPU": "CPU High-RAM",
}

GPU_SPEC_PROFILES: Dict[str, str] = {
    "G4": "NVIDIA RTX PRO 6000 Blackwell · 96 GB ECC GDDR7",
    "H100": "NVIDIA H100 SXM5 · 80 GB HBM3",
    "A100": "NVIDIA A100 Tensor Core · 40/80 GB HBM2e",
    "L4": "NVIDIA L4 Ada Lovelace · 24 GB GDDR6 + RT",
    "T4": "NVIDIA Tesla T4 Turing · 16 GB GDDR6",
    "V6E1": "Google Cloud TPU v6e-1 Trillium · 32 GB HBM",
    "V5E1": "Google Cloud TPU v5e-1 · 16 GB HBM",
    "CPU": "Multi-Core Xeon VM · ~51 GB High-RAM",
    "CPU_STD": "Multi-Core Xeon VM · ~13 GB Standard RAM",
}

CLOUD_REGION_LABELS: Dict[str, str] = {
    "us-east1": "South Carolina, US",
    "us-east4": "Northern Virginia, US",
    "us-east5": "Columbus, US",
    "us-central1": "Iowa, US",
    "us-south1": "Dallas, US",
    "us-west1": "Oregon, US",
    "us-west2": "Los Angeles, US",
    "us-west4": "Las Vegas, US",
    "europe-west1": "Belgium, EU",
    "europe-west2": "London, UK",
    "europe-west3": "Frankfurt, EU",
    "europe-west4": "Netherlands, EU",
    "asia-east1": "Taiwan, APAC",
    "asia-northeast1": "Tokyo, APAC",
    "asia-southeast1": "Singapore, APAC",
}

COLAB_REGION_RE = re.compile(r"-[a-z0-9]+\.([a-z0-9\-]+)\.prod\.r\.colab\.dev", re.IGNORECASE)

# Approximate GCP Compute Engine hourly USD pricing (us-central1) for live VM burn estimates
GCP_MACHINE_USD_HR: Dict[str, Tuple[float, float]] = {
    # prefix: (standard_usd_hr, spot_usd_hr)
    "g2-standard-4": (0.71, 0.22),
    "g2-standard-8": (0.85, 0.26),
    "g2-standard-12": (1.00, 0.31),
    "g2-standard-16": (1.16, 0.36),
    "g2-standard-24": (2.06, 0.64),
    "g2-standard-32": (2.37, 0.74),
    "g2-standard-48": (3.87, 1.20),
    "g2-standard-96": (7.74, 2.40),
    "a2-highgpu-1g": (3.67, 1.10),
    "a2-highgpu-2g": (7.35, 2.20),
    "a2-ultragpu-1g": (5.07, 1.52),
    "a3-highgpu-1g": (11.06, 3.32),
    "n1-standard-4": (0.19, 0.04),
    "n1-standard-8": (0.38, 0.08),
    "n2-standard-4": (0.19, 0.05),
    "n2-standard-8": (0.39, 0.10),
    "e2-micro": (0.008, 0.003),
    "e2-small": (0.017, 0.005),
    "e2-medium": (0.034, 0.010),
    "e2-standard-2": (0.067, 0.020),
    "e2-standard-4": (0.134, 0.040),
    "e2-standard-8": (0.268, 0.080),
    "c3-standard-4": (0.21, 0.06),
    "c3-standard-8": (0.42, 0.12),
}

DEFAULT_CREDITS_CONFIG: Dict[str, Any] = {
    "colab": {
        "plan_name": "Google AI Ultra",
        "cu_usd_rate": 0.10,
        "monthly_cu_grant": 2500.0,
        "cu_rollover_days": 90,
        "idle_gpu_warn_min": 30,
        "auto_stop_idle_gpu_min": 0,
        "colab_log_max_mb": 25.0,
        "colab_log_keep_mb": 2.0,
        "slot_schedules": {
            "primary": {"grant_day": 23, "monthly_cu_grant": 2500.0},
            "secondary": {"grant_day": 15, "monthly_cu_grant": 2500.0},
            "tertiary": {"grant_day": 16, "monthly_cu_grant": 2500.0},
        },
        "gpu_rates_cu_hr": copy.deepcopy(DEFAULT_GPU_CU_RATES),
    },
    "gcloud": {
        "currency": "USD",
        "monthly_ai_ultra_credit_usd": 0.0,
        "promo_trial_credit_usd": 0.0,
        "manual_mtd_spend_usd": 0.0,
        "billing_project_id": "",
        "billing_console_url": "https://console.cloud.google.com/billing",
        "notes": "Enable Recurring Monthly Accrual and/or BigQuery Cloud Billing Export below to auto-refresh your GCloud credit balance.",
        "auto_accrual": {
            "enabled": False,
            "label": "Google AI Ultra Monthly GCP Credit",
            "monthly_grant_usd": 100.0,
            "start_date": "2026-11-23",
            "grant_day_of_month": 23,
            "expiry_months": 12,
            "max_stacked_months": 12,
        },
        "bigquery_billing": {
            "enabled": False,
            "project_id": "",
            "dataset": "",
            "table": "",
            "lookback_months": 12,
            "refresh_interval_min": 15,
        },
        "console_verified": {
            "verified_at": "",
            "account_id": "",
            "total_remaining_usd": None,
            "credits": [],
        },
        "slot_ledgers": {},
    },
    "watch_dirs": [],
    "watched_logs": [],
}

# Short-lived in-memory caches so rapid UI polling stays snappy & gentle
_CACHE: Dict[str, Tuple[float, Any]] = {}
# Sleeping-peer TCP fast-fail circuit breaker (60s TTL avoids 16s hang when peer laptop sleeps)
_SLEEPING_PEERS: Dict[str, Tuple[float, str]] = {}
_PEER_ONLINE_STATE: Dict[str, bool] = {}
_PEER_SYNC_IN_FLIGHT: set[str] = set()
_WATCHDOG_HUD_SENT: Dict[str, float] = {}
_LOG_GUARD_LAST_MONO: float = 0.0
_COLAB_CLI_LOCK = threading.Lock()
PEER_SLEEP_CIRCUIT_TTL_SEC = 60.0
PEER_FAST_PROBE_TIMEOUT_SEC = 2.2
SHARED_CACHE_DIR = HUB_CONFIG_DIR / "cache"
# A peer answers each poll from a new process. It then reuses slow results this recent.
ONE_SHOT_CACHE_TTL_SEC = 60.0
BQ_ERROR_RETRY_SEC = 120.0
_ONE_SHOT = False


def _cache_get(key: str, ttl: float) -> Optional[Any]:
    item = _CACHE.get(key)
    if item and (time.monotonic() - item[0]) < ttl:
        return copy.deepcopy(item[1])
    return None


def _cache_set(key: str, val: Any) -> Any:
    _CACHE[key] = (time.monotonic(), copy.deepcopy(val))
    return val


def write_private_file(path: Path, data: bytes) -> None:
    """Replace a file in one step, readable only by its owner from the moment it exists."""
    real = Path(os.path.realpath(path))
    real.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(real.parent), prefix=f".{real.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        for attempt in range(5):
            try:
                os.replace(tmp, real)
                break
            except PermissionError:  # Windows: another process has the file open for a moment
                if attempt == 4:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _shared_cache_get(name: str, key: str, ttl: float) -> Optional[Any]:
    """Read a result that another Bitflux process on this machine saved less than ttl seconds ago."""
    try:
        doc = json.loads((SHARED_CACHE_DIR / f"{name}.json").read_text(encoding="utf-8"))
        if doc.get("key") == key and 0 <= time.time() - float(doc["saved_at"]) < ttl:
            return doc["value"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _shared_cache_set(name: str, key: str, value: Any) -> None:
    try:
        doc = {"key": key, "saved_at": time.time(), "value": value}
        write_private_file(SHARED_CACHE_DIR / f"{name}.json", json.dumps(doc, ensure_ascii=False).encode("utf-8"))
    except (OSError, TypeError, ValueError):
        pass


def _drop_bq_cache() -> None:
    for key in [k for k in _CACHE if k.startswith("bq_billing_live")]:
        _CACHE.pop(key, None)
    for path in [*SHARED_CACHE_DIR.glob("bq_billing-*.json"), SHARED_CACHE_DIR / "gcloud_local.json"]:
        try:
            path.unlink()
        except OSError:
            pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the bearer token on to whatever address a redirect names."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _open_no_redirect(req: urllib.request.Request, timeout: float, context: Optional[ssl.SSLContext] = None) -> Any:
    handlers: List[Any] = [_NoRedirect()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def iso_from_ts(ts: float) -> str:
    try:
        return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except Exception:
        return utc_now_iso()


def strip_ansi(text: str) -> str:
    if not text:
        return ""
    return ANSI_RE.sub("", text)


def redact(text: str) -> str:
    if not text:
        return ""
    out = str(text)
    patterns = [
        (r"(?i)(authorization['\"]?\s*[:=]\s*['\"]?bearer\s+)[A-Za-z0-9._\-+/=]{8,}", r"\1REDACTED"),
        (r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{16,}", r"\1REDACTED"),
        (r"(?i)(['\"]?(?:token|refresh_token|access_token|api_key|secret|password)['\"]?\s*[:=]\s*['\"]?)[A-Za-z0-9._\-+/=]{12,}", r"\1REDACTED"),
        (r"\b(?:AIza[0-9A-Za-z\-_]{25,}|ya29\.[0-9A-Za-z\-_]{20,}|ghp_[0-9A-Za-z]{20,}|crsr_[0-9A-Za-z\-_]{12,}|whsec_[0-9A-Za-z+/=]{12,}|ops_[0-9A-Za-z\-_]{20,})\b", "REDACTED"),
    ]
    for pat, repl in patterns:
        out = re.sub(pat, repl, out)
    return out


def self_host() -> str:
    try:
        if MESH_PEERS_FILE.exists():
            cfg = json.loads(MESH_PEERS_FILE.read_text(encoding="utf-8"))
            name = str(cfg.get("self") or "").strip()
            if name:
                return name
    except Exception:
        pass
    hn = socket.gethostname().split(".")[0].strip()
    return hn or ("win-host" if IS_WINDOWS else "mac-host")


def _enriched_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    sep = ";" if IS_WINDOWS else ":"
    extras = (
        [str(HOME / ".local" / "bin"), str(HOME / "AppData" / "Local" / "Google" / "Cloud SDK" / "google-cloud-sdk" / "bin")]
        if IS_WINDOWS
        else [str(HOME / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin", str(HOME / "google-cloud-sdk" / "bin")]
    )
    cur = env.get("PATH", "")
    prefix = sep.join(p for p in extras if os.path.isdir(p) and p not in cur)
    if prefix:
        env["PATH"] = f"{prefix}{sep}{cur}" if cur else prefix
    return env


def _find_colab_bin() -> Optional[str]:
    candidates: List[str] = []
    if IS_WINDOWS:
        candidates.extend([
            str(HOME / ".local" / "bin" / "colab.exe"),
            str(HOME / ".local" / "bin" / "colab"),
        ])
    else:
        candidates.extend([
            str(HOME / ".local" / "bin" / "colab"),
            "/opt/homebrew/bin/colab",
            "/usr/local/bin/colab",
        ])
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which("colab", path=_enriched_env().get("PATH"))


def _find_gcloud_bin() -> Optional[str]:
    env = _enriched_env()
    if IS_WINDOWS:
        candidates = [
            str(HOME / "AppData" / "Local" / "Google" / "Cloud SDK" / "google-cloud-sdk" / "bin" / "gcloud.cmd"),
            r"C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
            r"C:\Program Files\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd",
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
        found = shutil.which("gcloud.cmd", path=env.get("PATH")) or shutil.which("gcloud", path=env.get("PATH"))
        return found
    candidates = [
        "/opt/homebrew/bin/gcloud",
        str(HOME / "google-cloud-sdk" / "bin" / "gcloud"),
        "/usr/local/bin/gcloud",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which("gcloud", path=env.get("PATH"))


def _run_cmd(
    cmd: List[str],
    timeout: float = 12.0,
    cwd: Optional[str] = None,
    extra_env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    env = _enriched_env()
    if extra_env:
        env.update(extra_env)
    kwargs: Dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
        "timeout": timeout,
    }
    if cwd:
        kwargs["cwd"] = cwd
    if IS_WINDOWS:
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = subprocess.run(cmd, **kwargs)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout:.0f}s"
    except FileNotFoundError:
        return 127, "", f"Binary not found: {cmd[0]}"
    except Exception as exc:
        return 1, "", str(exc)


# ---------------------------------------------------------------------------
# Credits & Configuration Store (~/.config/colab-cloud-hub/credits.json)
# ---------------------------------------------------------------------------

def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read_credits_file() -> Tuple[Dict[str, Any], str]:
    """Return the saved settings and, if a file exists that can't be read, why."""
    src = CREDITS_FILE if CREDITS_FILE.exists() else _resolve_hub_file("credits.json")
    if not src.exists():
        return {}, ""
    try:
        raw = json.loads(src.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {}, f"{src} can't be read ({redact(str(exc))[:120]}). Repair the file, or move it away to start again with default settings."
    if not isinstance(raw, dict):
        return {}, f"{src} doesn't hold settings. Repair the file, or move it away to start again with default settings."
    return raw, ""


def load_credits_config() -> Dict[str, Any]:
    raw, _ = _read_credits_file()
    return _deep_merge(DEFAULT_CREDITS_CONFIG, raw)


def save_credits_config(patch: Dict[str, Any], sync_peer: bool = True) -> Dict[str, Any]:
    raw, problem = _read_credits_file()
    if problem:
        # Saving now would replace every setting here and on the peers with the defaults
        return {"ok": False, "error": problem, "path": str(CREDITS_FILE), "peer_synced": False, "peer_error": ""}
    updated = _deep_merge(_deep_merge(DEFAULT_CREDITS_CONFIG, raw), patch)
    updated["updated_at"] = utc_now_iso()
    updated["updated_by"] = self_host()
    write_private_file(CREDITS_FILE, (json.dumps(updated, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    _CACHE.pop("local_snapshot", None)
    _CACHE.pop("combined_snapshot", None)
    _CACHE.pop("gcloud_local", None)
    _drop_bq_cache()

    peer_synced = False
    peer_error = ""
    if sync_peer:
        peer_synced, peer_error = _sync_credits_to_peers(updated)

    return {
        "ok": True,
        "credits_config": updated,
        "path": str(CREDITS_FILE),
        "peer_synced": peer_synced,
        "peer_error": peer_error,
    }


def save_claude_config(patch: Dict[str, Any], sync_peer: bool = True) -> Dict[str, Any]:
    if claude_mod is None:
        return {"ok": False, "error": "claude_telemetry_unavailable"}
    res = claude_mod.save_claude_config(patch)
    _CACHE.pop("local_snapshot", None)
    _CACHE.pop("combined_snapshot", None)
    peer_synced = False
    peer_error = ""
    if sync_peer and res.get("ok"):
        peer_synced, peer_error = _sync_bitflux_json_to_peers("claude_config.json", res.get("config") or {}, "sync bitflux claude_config.json")
    return {**res, "peer_synced": peer_synced, "peer_error": peer_error}


def _sync_bitflux_json_to_peers(filename: str, cfg: Dict[str, Any], reason: str) -> Tuple[bool, str]:
    peers, self_name, token = _load_mesh_peers()
    if not peers or not token:
        return False, "mesh_not_configured"
    any_ok = False
    errs: List[str] = []
    payload_str = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    for pname, meta in peers.items():
        if pname == self_name:
            continue
        if (meta.get("os") or "").lower() not in ("windows", "darwin", "macos", "linux"):
            continue
        reachable, why = _is_peer_reachable(pname, meta)
        if not reachable:
            errs.append(f"{pname}: {why}")
            continue
        target_path = _peer_bitflux_target_path(meta, filename)
        try:
            res = _mesh_http(
                meta,
                token,
                "POST",
                "/v1/file/write",
                {"path": target_path, "content": payload_str},
                timeout=8,
                self_name=self_name,
                reason=reason,
            )
            if res.get("ok"):
                any_ok = True
            else:
                errs.append(f"{pname}: {res.get('error', 'write failed')}")
        except Exception as exc:
            errs.append(f"{pname}: {exc}")
    return any_ok, "; ".join(errs)


def _sync_credits_to_peers(cfg: Dict[str, Any]) -> Tuple[bool, str]:
    peers, self_name, token = _load_mesh_peers()
    if not peers or not token:
        return False, "mesh_not_configured"
    any_ok = False
    errs: List[str] = []
    payload_str = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    for pname, meta in peers.items():
        if pname == self_name:
            continue
        if (meta.get("os") or "").lower() not in ("windows", "darwin", "macos", "linux"):
            continue
        reachable, why = _is_peer_reachable(pname, meta)
        if not reachable:
            errs.append(f"{pname}: {why}")
            continue
        is_win_target = (meta.get("os") or "").lower() == "windows"
        peer_home = str(meta.get("home") or "").strip()
        if not peer_home:
            cdir = str(meta.get("cortex_dir") or "").strip()
            if cdir and ".gemini" in cdir:
                peer_home = cdir.split(".gemini", 1)[0].rstrip("/\\")
        if peer_home:
            sep = "\\" if is_win_target else "/"
            target_path = f"{peer_home}{sep}.config{sep}bitflux{sep}credits.json"
        else:
            target_path = "~/.config/bitflux/credits.json"
        try:
            res = _mesh_http(
                meta,
                token,
                "POST",
                "/v1/file/write",
                {"path": target_path, "content": payload_str},
                timeout=8,
                self_name=self_name,
                reason="sync bitflux credits.json",
            )
            if res.get("ok"):
                any_ok = True
            else:
                errs.append(f"{pname}: {res.get('error', 'write failed')}")
        except Exception as exc:
            errs.append(f"{pname}: {exc}")
    return any_ok, "; ".join(errs)


def _peer_bitflux_target_path(meta: Dict[str, Any], *parts: str) -> str:
    is_win_target = (meta.get("os") or "").lower() == "windows"
    sep = "\\" if is_win_target else "/"
    peer_home = str(meta.get("home") or "").strip()
    if not peer_home:
        cdir = str(meta.get("cortex_dir") or "").strip()
        if cdir and ".gemini" in cdir:
            peer_home = cdir.split(".gemini", 1)[0].rstrip("/\\")
    if peer_home:
        return sep.join([peer_home, ".config", "bitflux", *parts])
    return "/".join(["~", ".config", "bitflux", *parts])


def sync_tri_ultra_to_peer(
    peer_name: str = "",
    *,
    include_plugin_pull: bool = False,
    force_probe: bool = True,
) -> Dict[str, Any]:
    """Mirror Bitflux credits.json and isolated Tri-Ultra Colab ADC credentials to online Peer Mesh hosts.

    Never echoes token/secret file contents in return payloads — reports filenames & status only.
    """
    peers, self_name, token = _load_mesh_peers()
    if not peers or not token:
        return {"ok": False, "error": "mesh_not_configured", "peers": {}}

    targets = [
        (pname, meta)
        for pname, meta in peers.items()
        if pname != self_name
        and (meta.get("os") or "").lower() in ("windows", "darwin", "macos", "linux")
        and (not peer_name or pname.lower() == peer_name.strip().lower())
    ]
    if not targets:
        return {"ok": False, "error": f"Peer {peer_name!r} not found in peers.json", "peers": {}}

    _, cfg_problem = _read_credits_file()
    cfg_text = json.dumps(load_credits_config(), indent=2, ensure_ascii=False) + "\n"
    active_slot_path = HUB_CONFIG_DIR / "active_slot.json"
    active_slot_text = active_slot_path.read_text(encoding="utf-8") if active_slot_path.is_file() else ""
    ultra_script_path = Path.home() / ".local" / "bin" / "ultra-switch.py"
    ultra_script_text = ultra_script_path.read_text(encoding="utf-8") if ultra_script_path.is_file() else ""
    adc_files: List[Tuple[str, str]] = []
    for sk in ("primary", "secondary", "tertiary"):
        ap = colab_slot_adc_path(sk)
        if ap.is_file():
            try:
                adc_files.append((f"{sk}.json", ap.read_text(encoding="utf-8")))
            except Exception:
                pass

    results: Dict[str, Any] = {}
    any_ok = False
    for pname, meta in targets:
        reachable, why = _is_peer_reachable(pname, meta, timeout=2.5, force=force_probe)
        if not reachable:
            results[pname] = {"ok": False, "online": False, "error": why, "synced_files": []}
            continue

        synced_files: List[str] = []
        errors: List[str] = []
        is_win_target = (meta.get("os") or "").lower() == "windows"

        # 1. Mirror credits.json
        try:
            if cfg_problem:
                raise ValueError(cfg_problem)
            cr_path = _peer_bitflux_target_path(meta, "credits.json")
            res = _mesh_http(
                meta,
                token,
                "POST",
                "/v1/file/write",
                {"path": cr_path, "content": cfg_text},
                timeout=8,
                self_name=self_name,
                reason="sync bitflux credits.json",
            )
            if res.get("ok"):
                synced_files.append("credits.json")
            else:
                errors.append(f"credits.json: {res.get('error', 'write failed')}")
        except Exception as exc:
            errors.append(f"credits.json: {redact(str(exc))[:140]}")

        # 2. Mirror isolated Tri-Ultra Colab ADC credentials (never logged)
        written_unix_adc: List[str] = []
        for fname, raw_json in adc_files:
            try:
                dst = _peer_bitflux_target_path(meta, "colab_adc", fname)
                res = _mesh_http(
                    meta,
                    token,
                    "POST",
                    "/v1/file/write",
                    {"path": dst, "content": raw_json},
                    timeout=8,
                    self_name=self_name,
                    reason=f"sync bitflux isolated colab_adc/{fname}",
                )
                if res.get("ok"):
                    synced_files.append(f"colab_adc/{fname}")
                    if not is_win_target:
                        written_unix_adc.append(dst)
                else:
                    errors.append(f"colab_adc/{fname}: {res.get('error', 'write failed')}")
            except Exception as exc:
                errors.append(f"colab_adc/{fname}: {redact(str(exc))[:140]}")

        # 2b. Mirror active_slot.json and latest ultra-switch.py so peers stay in lockstep
        if active_slot_text:
            try:
                as_dst = _peer_bitflux_target_path(meta, "active_slot.json")
                res = _mesh_http(
                    meta,
                    token,
                    "POST",
                    "/v1/file/write",
                    {"path": as_dst, "content": active_slot_text},
                    timeout=8,
                    self_name=self_name,
                    reason="sync bitflux active_slot.json",
                )
                if res.get("ok"):
                    synced_files.append("active_slot.json")
            except Exception as exc:
                errors.append(f"active_slot.json: {redact(str(exc))[:120]}")

        if ultra_script_text:
            try:
                sep = "\\" if is_win_target else "/"
                peer_home = str(meta.get("home") or "").strip()
                if not peer_home:
                    cdir = str(meta.get("cortex_dir") or "").strip()
                    if cdir and ".gemini" in cdir:
                        peer_home = cdir.split(".gemini", 1)[0].rstrip("/\\")
                us_dst = sep.join([peer_home, ".local", "bin", "ultra-switch.py"]) if peer_home else "~/.local/bin/ultra-switch.py"
                res = _mesh_http(
                    meta,
                    token,
                    "POST",
                    "/v1/file/write",
                    {"path": us_dst, "content": ultra_script_text},
                    timeout=10,
                    self_name=self_name,
                    reason="sync ultra-switch.py",
                )
                if res.get("ok"):
                    synced_files.append("ultra-switch.py")
                    if not is_win_target:
                        _mesh_http(
                            meta,
                            token,
                            "POST",
                            "/v1/exec",
                            {"command": f"chmod 755 '{us_dst}'", "shell": "bash", "timeout": 6},
                            timeout=8,
                            self_name=self_name,
                            reason="chmod 755 ultra-switch.py",
                        )
            except Exception as exc:
                errors.append(f"ultra-switch.py: {redact(str(exc))[:120]}")

        # Harden 0600 permissions on macOS/Linux ADC files
        if written_unix_adc and not is_win_target:
            try:
                quoted = " ".join(f"'{p}'" for p in written_unix_adc)
                _mesh_http(
                    meta,
                    token,
                    "POST",
                    "/v1/exec",
                    {"command": f"chmod 600 {quoted}", "shell": "bash", "timeout": 8},
                    timeout=10,
                    self_name=self_name,
                    reason="chmod 600 bitflux colab_adc credentials",
                )
            except Exception:
                pass

        # 3. Optional plugin git pull + sync.py install on peer
        plugin_pulled = False
        if include_plugin_pull:
            try:
                if is_win_target:
                    pull_cmd = (
                        '$r = "$env:USERPROFILE\\Projects\\antigravity-sovereign-plugins"; '
                        'if (Test-Path $r) { Set-Location $r; git pull --ff-only; python sync.py install --plugins bitflux,command-deck }'
                    )
                else:
                    pull_cmd = (
                        'r="$HOME/Projects/antigravity-sovereign-plugins"; '
                        '[ -d "$r" ] && cd "$r" && git pull --ff-only && '
                        '(/opt/homebrew/bin/python3 sync.py install --plugins bitflux,command-deck || python3 sync.py install --plugins bitflux,command-deck)'
                    )
                pres = _mesh_http(
                    meta,
                    token,
                    "POST",
                    "/v1/exec",
                    {"command": pull_cmd, "shell": "auto", "timeout": 35},
                    timeout=40,
                    self_name=self_name,
                    reason="update bitflux plugin on peer",
                )
                plugin_pulled = bool(pres.get("ok") and int(pres.get("returncode", 1)) == 0)
                if not plugin_pulled:
                    errors.append(f"plugin_pull: {redact(str(pres.get('stderr') or pres.get('error') or 'failed'))[:160]}")
            except Exception as exc:
                errors.append(f"plugin_pull: {redact(str(exc))[:160]}")

        ok_peer = bool(synced_files) and not errors
        if ok_peer or synced_files:
            any_ok = True
        results[pname] = {
            "ok": ok_peer,
            "online": True,
            "synced_files": synced_files,
            "adc_count": sum(1 for f in synced_files if f.startswith("colab_adc/")),
            "plugin_pulled": plugin_pulled,
            "errors": errors,
        }

    return {"ok": any_ok, "synced_at": utc_now_iso(), "peers": results}


# ---------------------------------------------------------------------------
# Custom Project & Special Run Event Log (~/.config/colab-cloud-hub/events.jsonl)
# ---------------------------------------------------------------------------

def emit_event(
    project: str,
    title: str,
    status: str = "info",
    *,
    platform_name: str = "colab",
    session: str = "",
    gpu: str = "",
    stage: str = "",
    progress_pct: Optional[float] = None,
    detail: str = "",
    log_path: str = "",
    cost_cu: Optional[float] = None,
    cost_usd: Optional[float] = None,
) -> Dict[str, Any]:
    HUB_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    ev: Dict[str, Any] = {
        "id": f"ev-{uuid.uuid4().hex[:10]}",
        "timestamp": utc_now_iso(),
        "host": self_host(),
        "source": "custom_event",
        "platform": platform_name.strip().lower() or "colab",
        "project": (project or "general").strip(),
        "session": (session or "").strip(),
        "title": redact(title.strip())[:240],
        "status": (status or "info").strip().lower(),
        "gpu": (gpu or "").strip(),
        "stage": redact(stage.strip())[:160],
        "progress_pct": round(float(progress_pct), 1) if progress_pct is not None else None,
        "detail": redact(detail.strip())[:1200],
        "log_path": log_path.strip(),
        "cost_cu": cost_cu,
        "cost_usd": cost_usd,
    }
    with EVENTS_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    _CACHE.pop("local_snapshot", None)
    _CACHE.pop("combined_snapshot", None)
    return {"ok": True, "event": ev}


def _read_tail_bytes(path: Path, max_bytes: int = 96_000) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                raw = fh.read()
                nl = raw.find(b"\n")
                if nl != -1:
                    raw = raw[nl + 1:]
            else:
                raw = fh.read()
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def read_custom_events_local(limit: int = 60) -> List[Dict[str, Any]]:
    src = EVENTS_FILE if EVENTS_FILE.exists() else _resolve_hub_file("events.jsonl")
    if not src.exists():
        return []
    text = _read_tail_bytes(src, max_bytes=160_000)
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
        except Exception:
            continue
    rows.reverse()
    return rows[:limit]


# ---------------------------------------------------------------------------
# Colab Live Telemetry + Log Bloat Guard + State Map Discovery
# ---------------------------------------------------------------------------

def guard_colab_log_bloat(
    log_path: Optional[Path] = None,
    *,
    max_bytes: int = 25 * 1024 * 1024,
    keep_bytes: int = 2 * 1024 * 1024,
    force: bool = False,
) -> Dict[str, Any]:
    """Keep ~/.config/colab-cli/colab.log bounded (trim >25 MB down to newest 2 MB tail).

    Preserves the newest complete newline-aligned tail so latest eligibleGpus,
    eligibleTpus, and endpoint region telemetry remain intact.
    """
    global _LOG_GUARD_LAST_MONO
    target = log_path or COLAB_LOG_FILE
    now_mono = time.monotonic()
    info: Dict[str, Any] = {
        "exists": False,
        "size_mb": 0.0,
        "max_mb": round(max_bytes / (1024 * 1024), 1),
        "keep_mb": round(keep_bytes / (1024 * 1024), 1),
        "trimmed": False,
        "freed_mb": 0.0,
    }
    try:
        if not target.is_file():
            return info
        st_before = target.stat()
        info["exists"] = True
        info["size_mb"] = round(st_before.st_size / (1024 * 1024), 2)
        if st_before.st_size <= max_bytes:
            return info
        if log_path is None and not force and (now_mono - _LOG_GUARD_LAST_MONO) < 600.0:
            return info
        if log_path is None:
            _LOG_GUARD_LAST_MONO = now_mono

        keep = max(64 * 1024, min(int(keep_bytes), int(max_bytes // 2)))
        with target.open("rb") as fh:
            fh.seek(max(0, st_before.st_size - keep))
            tail = fh.read()
        nl = tail.find(b"\n")
        if nl != -1 and nl + 1 < len(tail):
            tail = tail[nl + 1:]

        tmp_path = target.with_name(f"{target.name}.trim.{os.getpid()}.tmp")
        try:
            tmp_path.write_bytes(tail)
            os.replace(tmp_path, target)
        except OSError:
            # Windows fallback if another process holds a shared read/write handle
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass
            with target.open("r+b") as fh:
                fh.seek(0)
                fh.write(tail)
                fh.truncate()

        st_after = target.stat()
        freed = max(0, st_before.st_size - st_after.st_size)
        info["size_mb"] = round(st_after.st_size / (1024 * 1024), 2)
        info["trimmed"] = freed > 0
        info["freed_mb"] = round(freed / (1024 * 1024), 2)
    except Exception as exc:
        info["error"] = redact(str(exc))[:160]
    return info


def _parse_colab_log_metadata() -> Dict[str, Any]:
    """Extract latest ccu-info (eligibleGpus/eligibleTpus/balance) and assignment regions from colab.log."""
    out: Dict[str, Any] = {
        "eligible_gpus": [],
        "eligible_tpus": [],
        "log_balance_cu": None,
        "log_rate_cu_hr": None,
        "log_assignments_count": None,
        "endpoint_regions": {},
    }
    if not COLAB_LOG_FILE.exists():
        return out
    text = _read_tail_bytes(COLAB_LOG_FILE, max_bytes=180_000)
    # Find latest JSON line with currentBalance / eligibleGpus
    for line in reversed(text.splitlines()):
        if '"currentBalance"' in line and '"eligibleGpus"' in line:
            idx = line.find("{")
            if idx != -1:
                try:
                    d = json.loads(line[idx:])
                    if not out["eligible_gpus"] and isinstance(d.get("eligibleGpus"), list):
                        out["eligible_gpus"] = [str(x) for x in d["eligibleGpus"]]
                    if not out["eligible_tpus"] and isinstance(d.get("eligibleTpus"), list):
                        out["eligible_tpus"] = [str(x) for x in d["eligibleTpus"]]
                    if out["log_balance_cu"] is None and d.get("currentBalance") is not None:
                        out["log_balance_cu"] = float(d["currentBalance"])
                    if out["log_rate_cu_hr"] is None and d.get("consumptionRateHourly") is not None:
                        out["log_rate_cu_hr"] = float(d["consumptionRateHourly"])
                    if out["log_assignments_count"] is None and d.get("assignmentsCount") is not None:
                        out["log_assignments_count"] = int(d["assignmentsCount"])
                    break
                except Exception:
                    pass
    for line in reversed(text.splitlines()):
        if '"assignments"' in line and '"endpoint"' in line:
            idx = line.find("{")
            if idx != -1:
                try:
                    d = json.loads(line[idx:])
                    for a in d.get("assignments") or []:
                        ep = str(a.get("endpoint") or "")
                        url = str((a.get("runtimeProxyInfo") or {}).get("url") or a.get("url") or "")
                        m = COLAB_REGION_RE.search(url)
                        if ep and m and ep not in out["endpoint_regions"]:
                            out["endpoint_regions"][ep] = m.group(1).lower()
                    if out["endpoint_regions"]:
                        break
                except Exception:
                    pass
    return out


def _watched_project_roots(credits_cfg: Dict[str, Any]) -> List[Path]:
    roots: List[Path] = []
    candidates = [HOME / "Projects", HOME / "projects", HOME / "Documents"]
    if IS_WINDOWS:
        candidates.extend([Path(r"V:\Projects"), HOME / "Claude"])
    for extra in credits_cfg.get("watch_dirs") or []:
        if extra:
            candidates.append(Path(os.path.expanduser(str(extra))))

    seen: set[str] = set()
    for c in candidates:
        try:
            if c.exists() and c.is_dir():
                key = str(c.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    roots.append(c)
        except Exception:
            continue
    return roots


def _infer_project_from_path(p: Path) -> str:
    parts = list(p.parts)
    for idx, part in enumerate(parts):
        if part.lower() in ("projects", "documents", "claude") and idx + 1 < len(parts):
            cand = parts[idx + 1]
            if cand and not cand.endswith((".log", ".json", ".jsonl")):
                return cand
    stem = p.stem.lower()
    if stem.startswith("pt-") or "nb0" in stem or "nb1" in stem or "phase6" in stem:
        return "example-project"
    if "physproof" in stem:
        return "PhysProof"
    if stem == "pnp":
        return "pnp"
    return p.parent.name or "general"


def _scan_colab_state_files(credits_cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Map Colab runtime endpoints back to human session names & isolated config paths (zero tokens)."""
    host = self_host()
    ep_map: Dict[str, Dict[str, Any]] = {}

    def ingest_state_file(sf: Path, project_hint: str) -> None:
        try:
            raw = json.loads(sf.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        # sessions.json can be {session_name: {endpoint: ...}} or {sessions: {...}}
        buckets = raw.get("sessions") if isinstance(raw.get("sessions"), dict) else raw
        if not isinstance(buckets, dict):
            return
        mtime = sf.stat().st_mtime
        for sname, sdata in buckets.items():
            if not isinstance(sdata, dict):
                continue
            ep = str(sdata.get("endpoint") or "").strip()
            if not ep:
                continue
            existing = ep_map.get(ep)
            if existing and existing.get("_mtime", 0) > mtime:
                continue
            url = str(sdata.get("url") or sdata.get("proxy_url") or (sdata.get("runtimeProxyInfo") or {}).get("url") or "")
            m_reg = COLAB_REGION_RE.search(url)
            last_exec = sdata.get("last_execution") if isinstance(sdata.get("last_execution"), list) else []
            runner_path = str(last_exec[0] or "") if len(last_exec) >= 1 and last_exec[0] else ""
            runner_script = Path(runner_path.replace("\\", "/")).name if runner_path else ""
            last_exec_at = str(last_exec[2] or "") if len(last_exec) >= 3 and last_exec[2] else ""
            tok_exp = str(sdata.get("token_expires_at") or "")
            lease_mins: Optional[int] = None
            if tok_exp:
                try:
                    exp_s = tok_exp[:-1] + "+00:00" if tok_exp.endswith("Z") else tok_exp
                    exp_dt = dt.datetime.fromisoformat(exp_s)
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=dt.timezone.utc)
                    lease_mins = max(0, int(round((exp_dt - dt.datetime.now(dt.timezone.utc)).total_seconds() / 60.0)))
                except Exception:
                    lease_mins = None
            inferred_proj = project_hint or (
                _infer_project_from_session(str(sname))
                if sf == COLAB_SESSIONS_FILE
                else _infer_project_from_path(sf)
            )
            ep_map[ep] = {
                "endpoint": ep,
                "name": str(sname),
                "project": inferred_proj,
                "host": host,
                "config_path": "" if sf == COLAB_SESSIONS_FILE else str(sf),
                "accelerator": str(sdata.get("accelerator") or sdata.get("gpu") or ""),
                "machine_shape": str(sdata.get("machine_shape") or ""),
                "variant": str(sdata.get("variant") or ""),
                "region": m_reg.group(1).lower() if m_reg else "",
                "kernel_id_short": str(sdata.get("kernel_id") or "")[:8],
                "session_id_short": str(sdata.get("session_id") or "")[:8],
                "token_expires_at": tok_exp,
                "lease_minutes_left": lease_mins,
                "runner_script": runner_script,
                "runner_path": runner_path,
                "last_exec_at": last_exec_at,
                "updated_at": iso_from_ts(mtime),
                "_mtime": mtime,
            }

    if COLAB_SESSIONS_FILE.exists():
        ingest_state_file(COLAB_SESSIONS_FILE, "")

    for slot_k in ("primary", "secondary", "tertiary"):
        for cand_sf in (
            colab_slot_sessions_path(slot_k),
            LEGACY_HUB_CONFIG_DIR / f"colab_sessions_{slot_k}.json",
        ):
            if cand_sf.is_file():
                ingest_state_file(cand_sf, "")
                for meta in ep_map.values():
                    if meta.get("config_path") == str(cand_sf):
                        meta["account_slot"] = slot_k

    skip_dirs = {
        ".git", ".venv", "venv", "node_modules", "__pycache__", ".lake", "dist", "build",
        "stage1_3d", "lidar_local", "obsidian_vault", "staged_notebooks", "Unreal", "Library",
    }
    for root in _watched_project_roots(credits_cfg):
        try:
            for proj_entry in os.scandir(root):
                if not proj_entry.is_dir() or proj_entry.name.startswith("."):
                    continue
                proj_path = Path(proj_entry.path)
                # Fast targeted check of known Colab log dirs first, plus shallow scan (depth <= 3)
                quick_dirs = [
                    proj_path / "data" / "colab_outputs" / "colab_logs",
                    proj_path / "data" / "colab_outputs" / "colab_3d_logs",
                    proj_path / "logs",
                    proj_path / ".colab",
                ]
                checked: set[str] = set()
                for qd in quick_dirs:
                    if qd.is_dir():
                        checked.add(str(qd))
                        for f in qd.glob("*colab*state*.json"):
                            ingest_state_file(f, proj_entry.name)
                # Also check direct children for *_colab_state.json
                for f in proj_path.glob("*colab*state*.json"):
                    ingest_state_file(f, proj_entry.name)
        except Exception:
            continue

    # Strip internal sort key
    for v in ep_map.values():
        v.pop("_mtime", None)
    return ep_map


def _parse_colab_sessions_output(
    out_s: str,
    state_map: Dict[str, Dict[str, Any]],
    log_meta: Dict[str, Any],
    *,
    slot_key: str = "primary",
    badge: str = "U1",
    account_email: str = "",
    auth_mode: str = "oauth2_keyring",
    adc_path: str = "",
    default_config_path: str = "",
) -> List[Dict[str, Any]]:
    sessions: List[Dict[str, Any]] = []
    for line in (out_s or "").splitlines():
        clean = strip_ansi(line).strip()
        if not clean or clean.lower().startswith("no active"):
            continue
        m = re.match(
            r"^\[([^\]]+)\]\s+(\S+)\s*\|\s*Hardware:\s*([^|]+)\|\s*Shape:\s*([^|]+)\|\s*Variant:\s*(.+)$",
            clean,
        )
        if m:
            alias = m.group(1).strip()
            ep = m.group(2).strip()
            hw = m.group(3).strip()
            shape = m.group(4).strip()
            variant = m.group(5).strip()
            mapped = state_map.get(ep) or {}
            resolved_name = alias if alias and alias != "?" else mapped.get("name") or ep[:24]
            gpu_key = hw.upper() if hw.upper() in DEFAULT_GPU_CU_RATES else ("CPU" if variant.upper() == "DEFAULT" else hw.upper())
            est_cu_hr = DEFAULT_GPU_CU_RATES.get(gpu_key, 2.0 if variant.upper() == "GPU" else 0.26)
            reg_code = (mapped.get("region") or (log_meta.get("endpoint_regions") or {}).get(ep, "")).lower()
            spec_key = (
                "CPU_STD"
                if (gpu_key == "CPU" and "high" not in shape.lower() and "high" not in str(mapped.get("machine_shape") or "").lower())
                else gpu_key
            )
            sessions.append({
                "endpoint": ep,
                "alias": alias,
                "name": resolved_name,
                "resolved": bool(alias != "?" or mapped.get("name")),
                "hardware": hw,
                "hardware_spec": GPU_SPEC_PROFILES.get(spec_key, f"{hw} ({shape})"),
                "shape": shape,
                "machine_shape": mapped.get("machine_shape") or shape,
                "variant": variant,
                "region": reg_code,
                "region_label": CLOUD_REGION_LABELS.get(reg_code, reg_code.upper() if reg_code else "Global Pool"),
                "project": mapped.get("project") or _infer_project_from_session(resolved_name),
                "host": mapped.get("host") or "",
                "config_path": mapped.get("config_path") or default_config_path,
                "account_slot": slot_key,
                "account_badge": badge,
                "account_email": account_email,
                "auth_mode": auth_mode,
                "adc_path": adc_path,
                "kernel_id_short": mapped.get("kernel_id_short") or "",
                "session_id_short": mapped.get("session_id_short") or "",
                "token_expires_at": mapped.get("token_expires_at") or "",
                "lease_minutes_left": mapped.get("lease_minutes_left"),
                "runner_script": mapped.get("runner_script") or "",
                "runner_path": mapped.get("runner_path") or "",
                "last_exec_at": mapped.get("last_exec_at") or "",
                "est_cu_hr": est_cu_hr,
            })
    return sessions


def _probe_colab_invocation(
    colab_bin: str,
    *,
    auth_mode: str = "oauth2",
    adc_path: Optional[Path] = None,
    sessions_config: Optional[Path] = None,
    cache_whoami_key: str = "colab_whoami",
) -> Dict[str, Any]:
    """Run usage/sessions/whoami against a single Colab CLI auth context (keyring oauth2 or isolated ADC)."""
    base_cmd = [colab_bin]
    extra_env: Optional[Dict[str, str]] = None
    if auth_mode == "adc" and adc_path is not None:
        base_cmd.extend(["--auth", "adc"])
        extra_env = {"GOOGLE_APPLICATION_CREDENTIALS": str(adc_path)}
    if sessions_config is not None:
        base_cmd.extend(["--config", str(sessions_config)])

    whoami_cached = _cache_get(cache_whoami_key, 300.0)

    def _run_colab_safe(subcmd: List[str], timeout: float) -> Tuple[int, str, str]:
        # On Windows, google-colab-cli locks ~/.config/colab-cli/settings.json.lock;
        # serialize within-process calls and retry once on transient lock contention.
        for attempt in range(2):
            if IS_WINDOWS:
                with _COLAB_CLI_LOCK:
                    rc, out, err = _run_cmd(base_cmd + subcmd, timeout=timeout, extra_env=extra_env)
            else:
                rc, out, err = _run_cmd(base_cmd + subcmd, timeout=timeout, extra_env=extra_env)
            if rc == 0 or ("settings.json.lock" not in err and "WinError 5" not in err and "WinError 32" not in err):
                return rc, out, err
            time.sleep(0.25 * (attempt + 1))
        return rc, out, err

    def _run_usage() -> Tuple[int, str, str]:
        return _run_colab_safe(["usage"], timeout=18.0)

    def _run_whoami() -> Tuple[int, str, str]:
        if whoami_cached is not None:
            return 0, str(whoami_cached), ""
        return _run_cmd(base_cmd + ["whoami"], timeout=15.0, extra_env=extra_env)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_usage = pool.submit(_run_usage)
        f_who = pool.submit(_run_whoami)
        rc_u, out_u, err_u = f_usage.result()
        rc_w, out_w, err_w = f_who.result()

    # Fast-path optimization: only call `colab sessions` if usage reports >0 active assignments
    # (or if usage failed), cutting idle slot CLI spawns in half.
    m_cnt_pre = re.search(r"Active assignments:\s*(\d+)", out_u or "", re.I) if rc_u == 0 else None
    if rc_u == 0 and m_cnt_pre and int(m_cnt_pre.group(1)) == 0:
        rc_s, out_s, err_s = 0, "", ""
    else:
        rc_s, out_s, err_s = _run_colab_safe(["sessions"], timeout=18.0)

    res: Dict[str, Any] = {
        "authenticated": False,
        "account": "",
        "balance_cu": None,
        "usage_rate_cu_hr": 0.0,
        "active_assignments_count": 0,
        "sessions_raw": out_s if rc_s == 0 else "",
        "source": "unavailable",
        "error": "",
    }
    if rc_w == 0 and out_w.strip():
        _cache_set(cache_whoami_key, out_w)
        m_email = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", out_w)
        if m_email:
            res["account"] = m_email.group(0)
            res["authenticated"] = True

    if rc_u == 0 and out_u.strip():
        res["authenticated"] = True
        res["source"] = "live_api"
        m_bal = re.search(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)", out_u, re.I)
        m_rate = re.search(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)", out_u, re.I)
        m_cnt = re.search(r"Active assignments:\s*(\d+)", out_u, re.I)
        if m_bal:
            res["balance_cu"] = round(float(m_bal.group(1)), 2)
        if m_rate:
            res["usage_rate_cu_hr"] = round(float(m_rate.group(1)), 2)
        if m_cnt:
            res["active_assignments_count"] = int(m_cnt.group(1))
    else:
        err_msg = redact((err_u or out_u or err_w or "").strip())
        if "not logged in" in err_msg.lower() or "credentials" in err_msg.lower():
            res["error"] = "Not authenticated (`bitflux-colab auth`)"
        elif err_msg:
            res["error"] = err_msg[-300:] if "Traceback" in err_msg else err_msg[:300]
    return res


def collect_colab_local(credits_cfg: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
    if not force:
        cached = _cache_get("colab_local", 5.0)
        if cached is not None:
            return cached

    colab_bin = _find_colab_bin()
    c_cfg = credits_cfg.get("colab") or {}
    log_health = guard_colab_log_bloat(
        max_bytes=int(float(c_cfg.get("colab_log_max_mb") or 25.0) * 1024 * 1024),
        keep_bytes=int(float(c_cfg.get("colab_log_keep_mb") or 2.0) * 1024 * 1024),
        force=force,
    )
    log_meta = _parse_colab_log_metadata()
    state_map = _scan_colab_state_files(credits_cfg)
    acct_def = token_analytics.load_accounts_definition() if token_analytics else {
        "slots": {
            "primary": {"slot": "primary", "badge": "U1", "label": "Primary Ultra", "email": ""},
            "secondary": {"slot": "secondary", "badge": "U2", "label": "Secondary Ultra", "email": ""},
            "tertiary": {"slot": "tertiary", "badge": "U3", "label": "Tertiary Ultra", "email": ""},
        }
    }
    configured_slots = (acct_def.get("slots") or {})
    per_slot_monthly_grant = float(c_cfg.get("monthly_cu_grant") or 2500.0)

    info: Dict[str, Any] = {
        "installed": bool(colab_bin),
        "binary": colab_bin or "",
        "authenticated": False,
        "account": "",
        "balance_cu": log_meta.get("log_balance_cu"),
        "usage_rate_cu_hr": log_meta.get("log_rate_cu_hr") or 0.0,
        "active_assignments_count": log_meta.get("log_assignments_count") or 0,
        "eligible_gpus": log_meta.get("eligible_gpus") or [],
        "eligible_tpus": log_meta.get("eligible_tpus") or [],
        "colab_log_health": log_health,
        "sessions": [],
        "by_slot": {},
        "authenticated_slots": [],
        "pending_auth_slots": [],
        "total_slots_configured": max(1, len(configured_slots)),
        "per_slot_monthly_cu_grant": per_slot_monthly_grant,
        "total_monthly_cu_grant": round(max(1, len(configured_slots)) * per_slot_monthly_grant, 1),
        "endpoint_map": state_map,
        "source": "unavailable",
        "error": "",
        "checked_at": utc_now_iso(),
    }

    if not colab_bin:
        info["error"] = "colab CLI not installed on this host"
        return _cache_set("colab_local", info)

    # Probe default keyring OAuth2 account + any isolated per-slot ADC credentials in parallel!
    slot_keys = [k for k in ("primary", "secondary", "tertiary") if k in configured_slots]
    for k in configured_slots:
        if k not in slot_keys:
            slot_keys.append(k)
    if not slot_keys:
        slot_keys = ["primary"]

    adc_probes: Dict[str, concurrent.futures.Future] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_default = pool.submit(
            _probe_colab_invocation,
            colab_bin,
            auth_mode="oauth2",
            cache_whoami_key="colab_whoami_default",
        )
        for sk in slot_keys:
            ap = colab_slot_adc_path(sk)
            if ap.is_file():
                adc_probes[sk] = pool.submit(
                    _probe_colab_invocation,
                    colab_bin,
                    auth_mode="adc",
                    adc_path=ap,
                    sessions_config=colab_slot_sessions_path(sk),
                    cache_whoami_key=f"colab_whoami_adc_{sk}",
                )
        default_res = f_default.result()
        adc_results: Dict[str, Dict[str, Any]] = {}
        for sk, fut in adc_probes.items():
            try:
                adc_results[sk] = fut.result()
            except Exception as exc:
                adc_results[sk] = {"authenticated": False, "error": redact(str(exc))[:200], "source": "error"}

    # Re-parse colab.log right after usage/sessions ran so eligibleGpus & regions are brand-fresh!
    log_meta = _parse_colab_log_metadata()
    if log_meta.get("eligible_gpus"):
        info["eligible_gpus"] = log_meta["eligible_gpus"]
    if log_meta.get("eligible_tpus"):
        info["eligible_tpus"] = log_meta["eligible_tpus"]

    def_email = str(default_res.get("account") or "").strip()
    def_slot = (
        token_analytics.resolve_slot_for_email(def_email, acct_def)
        if (token_analytics and def_email)
        else "primary"
    )
    if def_slot not in slot_keys:
        def_slot = "primary"

    by_slot: Dict[str, Dict[str, Any]] = {}
    all_sessions: List[Dict[str, Any]] = []
    seen_endpoints: set[str] = set()
    total_bal_cu = 0.0
    any_bal = False
    total_rate_cu_hr = 0.0
    total_assign = 0
    auth_slots: List[str] = []
    pending_slots: List[str] = []
    union_gpus: List[str] = list(info["eligible_gpus"])
    union_tpus: List[str] = list(info["eligible_tpus"])

    for sk in slot_keys:
        s_meta = configured_slots.get(sk) or {}
        badge = str(s_meta.get("badge") or {"primary": "U1", "secondary": "U2", "tertiary": "U3"}.get(sk, sk.upper()[:3]))
        label = str(s_meta.get("label") or f"Ultra {badge}")
        cfg_email = str(s_meta.get("email") or "").strip()
        ap = colab_slot_adc_path(sk)
        sp = colab_slot_sessions_path(sk)

        probe: Optional[Dict[str, Any]] = None
        auth_mode = "unlinked"
        use_cfg_path = ""
        use_adc_path = ""

        if sk in adc_results and adc_results[sk].get("authenticated"):
            probe = adc_results[sk]
            auth_mode = "adc_isolated"
            use_cfg_path = str(sp)
            use_adc_path = str(ap)
        elif sk == def_slot and default_res.get("authenticated"):
            probe = default_res
            auth_mode = "oauth2_keyring"
            use_cfg_path = ""
        elif sk in adc_results:
            probe = adc_results[sk]
            auth_mode = "adc_error"
            use_cfg_path = str(sp)
            use_adc_path = str(ap)

        if probe and probe.get("authenticated"):
            slot_email = str(probe.get("account") or cfg_email)
            slot_sessions = _parse_colab_sessions_output(
                str(probe.get("sessions_raw") or ""),
                state_map,
                log_meta,
                slot_key=sk,
                badge=badge,
                account_email=slot_email,
                auth_mode=auth_mode,
                adc_path=use_adc_path,
                default_config_path=use_cfg_path,
            )
            for ss in slot_sessions:
                ep = ss.get("endpoint") or ""
                if ep and ep in seen_endpoints:
                    continue
                if ep:
                    seen_endpoints.add(ep)
                all_sessions.append(ss)

            s_bal = probe.get("balance_cu")
            s_rate = float(probe.get("usage_rate_cu_hr") or 0.0)
            s_cnt = int(probe.get("active_assignments_count") or len(slot_sessions))
            if s_bal is not None:
                total_bal_cu += float(s_bal)
                any_bal = True
            total_rate_cu_hr += s_rate
            total_assign += s_cnt
            auth_slots.append(sk)
            slot_gpus = list(info["eligible_gpus"]) if sk == def_slot else (list(info["eligible_gpus"]) or ["H100", "G4", "A100", "L4", "T4"])
            slot_tpus = list(info["eligible_tpus"]) if sk == def_slot else (list(info["eligible_tpus"]) or ["V6E1", "V5E1"])
            for g in slot_gpus:
                if g not in union_gpus:
                    union_gpus.append(g)
            for tp in slot_tpus:
                if tp not in union_tpus:
                    union_tpus.append(tp)

            by_slot[sk] = {
                "slot": sk,
                "badge": badge,
                "label": label,
                "email": slot_email,
                "authenticated": True,
                "auth_mode": auth_mode,
                "adc_path": str(ap),
                "sessions_config_path": str(sp),
                "balance_cu": s_bal,
                "monthly_cu_grant": per_slot_monthly_grant,
                "usage_rate_cu_hr": round(s_rate, 2),
                "active_assignments_count": s_cnt,
                "eligible_gpus": slot_gpus,
                "eligible_tpus": slot_tpus,
                "sessions": slot_sessions,
                "source": str(probe.get("source") or "live_api"),
                "error": str(probe.get("error") or ""),
            }
        else:
            pending_slots.append(sk)
            by_slot[sk] = {
                "slot": sk,
                "badge": badge,
                "label": label,
                "email": cfg_email,
                "authenticated": False,
                "auth_mode": auth_mode,
                "adc_path": str(ap),
                "sessions_config_path": str(sp),
                "balance_cu": None,
                "monthly_cu_grant": per_slot_monthly_grant,
                "usage_rate_cu_hr": 0.0,
                "active_assignments_count": 0,
                "eligible_gpus": ["H100", "G4", "A100", "L4", "T4"],
                "eligible_tpus": ["V6E1", "V5E1"],
                "sessions": [],
                "source": "needs_colab_auth",
                "error": str((probe or {}).get("error") or "Run Connect Colab ADC in Bitflux or `bitflux-colab auth` to measure live CUs without signing out U1."),
            }

    info["by_slot"] = by_slot
    info["authenticated_slots"] = auth_slots
    info["pending_auth_slots"] = pending_slots
    info["authenticated"] = len(auth_slots) > 0
    info["account"] = def_email or next((by_slot[k]["email"] for k in auth_slots if by_slot[k].get("email")), "")
    info["balance_cu"] = round(total_bal_cu, 2) if any_bal else log_meta.get("log_balance_cu")
    info["usage_rate_cu_hr"] = round(total_rate_cu_hr, 2)
    info["active_assignments_count"] = max(total_assign, len(all_sessions))
    info["sessions"] = all_sessions
    info["eligible_gpus"] = union_gpus
    info["eligible_tpus"] = union_tpus
    info["source"] = (
        "live_api_tri_ultra"
        if len(auth_slots) >= 3
        else ("live_api_multi_ultra" if len(auth_slots) >= 2 else ("live_api" if auth_slots else "unavailable"))
    )
    if not auth_slots and default_res.get("error"):
        info["error"] = str(default_res["error"])

    return _cache_set("colab_local", info)


def _infer_project_from_session(session: str) -> str:
    s = (session or "").lower()
    if s.startswith("pt-") or "example-project" in s or "nb0" in s or "nb1" in s:
        return "example-project"
    if "physproof" in s:
        return "PhysProof"
    if s == "pnp" or s.startswith("pnp-"):
        return "pnp"
    return "general"


# ---------------------------------------------------------------------------
# Active OS Processes & Live Project Run / Log Progress Parser
# ---------------------------------------------------------------------------

def _detect_active_cloud_processes() -> List[Dict[str, Any]]:
    cached = _cache_get("active_procs", 4.0)
    if cached is not None:
        return cached

    procs: List[Dict[str, Any]] = []
    keywords = ("colab", "run_phase6_", "run_colab_", "physproof-colab", "gcloud", "pt_colab")
    exclude = (
        "cloud_hub_core.py",
        "cloud_hub_mcp.py",
        "grep ",
        "auth list --format=json",
        "config list --format=json",
        "billing accounts list --format=json",
        "print-access-token",
        "compute instances list",
        "run jobs list",
        "colab usage",
        "colab sessions",
        "colab whoami",
        "colab.exe usage",
        "colab.exe sessions",
        "colab.exe whoami",
    )

    if IS_WINDOWS:
        ps_cmd = (
            "Get-CimInstance Win32_Process -Filter \"Name='colab.exe' OR Name='python.exe' OR Name='gcloud.exe'\" "
            "| Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
        )
        rc, out, _ = _run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], timeout=6.0)
        if rc == 0 and out.strip():
            try:
                data = json.loads(out)
                if isinstance(data, dict):
                    data = [data]
                for item in data:
                    cmdline = str(item.get("CommandLine") or "")
                    low = cmdline.lower()
                    if any(ex in low for ex in exclude):
                        continue
                    if any(kw in low for kw in keywords):
                        procs.append({
                            "pid": int(item.get("ProcessId") or 0),
                            "name": str(item.get("Name") or ""),
                            "command": redact(cmdline)[:320],
                            "host": self_host(),
                        })
            except Exception:
                pass
    else:
        rc, out, _ = _run_cmd(["ps", "-eo", "pid=,etime=,command="], timeout=5.0)
        if rc == 0:
            for line in out.splitlines():
                line = line.strip()
                if not line:
                    continue
                low = line.lower()
                if any(ex in low for ex in exclude):
                    continue
                if any(kw in low for kw in keywords):
                    parts = line.split(None, 2)
                    if len(parts) == 3:
                        try:
                            pid = int(parts[0])
                        except ValueError:
                            pid = 0
                        procs.append({
                            "pid": pid,
                            "elapsed": parts[1],
                            "command": redact(parts[2])[:320],
                            "host": self_host(),
                        })

    return _cache_set("active_procs", procs)


def _parse_progress_from_lines(lines: List[str], *, mtime: float, live_pid: Optional[int] = None) -> Dict[str, Any]:
    """Parse structured cell/tile/render/build progress, GPU, status, and errors from log lines."""
    clean_lines = [strip_ansi(ln).rstrip() for ln in lines if strip_ansi(ln).strip()]
    now = time.time()
    age_sec = max(0.0, now - mtime)

    # Find last run start boundary (if a log was appended across multiple attempts)
    start_idx = 0
    for idx, ln in enumerate(clean_lines):
        if ln.lstrip().startswith(("│", "╭", "╰", "─")):
            continue
        if "[colab] Creating session" in ln or ("--jobs " in ln and "[EXEC]" in ln) or "Prepared non-mutating copy" in ln:
            start_idx = idx
    recent = clean_lines[max(0, start_idx - 2):] if clean_lines else []

    gpu = ""
    stage = ""
    substep = ""
    progress_pct: Optional[float] = None
    cell_cur: Optional[int] = None
    cell_tot: Optional[int] = None
    last_error = ""
    saw_terminal_ok = False
    saw_terminal_fail = False
    saw_provisioning = False
    upload_total_chunks = 0
    upload_done_chunks = 0
    dl_total_chunks = 0
    dl_done_chunks = 0

    for ln in recent:
        if ln.lstrip().startswith(("│", "╭", "╰", "─")):
            continue
        # GPU detection
        m_gpu = re.search(r"\b(?:Device\s*:\s*cuda\s*\(([^)]+)\)|--gpu(?:-type)?\s+(G4|L4|A100|H100|T4|V6E1|V5E1)|Hardware:\s*(G4|L4|A100|H100|T4|CPU))", ln)
        if m_gpu:
            gpu = (m_gpu.group(1) or m_gpu.group(2) or m_gpu.group(3) or "").strip()

        if "[colab] Creating session" in ln:
            saw_provisioning = True
            stage = "Provisioning Colab VM"
            substep = ln.split("]", 2)[-1].strip()[:120]

        if "Session READY" in ln:
            saw_provisioning = False
            stage = "Session READY"

        # Chunked upload progress
        m_up_tot = re.search(r"Uploading\s+\S+\s+\(([^)]+)\)\s+in\s+(\d+)\s*x", ln)
        if m_up_tot:
            upload_total_chunks = int(m_up_tot.group(2))
            upload_done_chunks = 0
            stage = f"Uploading inputs ({m_up_tot.group(1)})"
            substep = f"0/{upload_total_chunks} chunks"
            progress_pct = 2.0
        m_up_part = re.search(r"Uploaded\s+'.*\.part(\d+)'", ln)
        if m_up_part:
            upload_done_chunks = int(m_up_part.group(1)) + 1
            if upload_total_chunks > 0:
                stage = f"Uploading inputs ({upload_done_chunks}/{upload_total_chunks} chunks)"
                substep = f"Chunk {upload_done_chunks}/{upload_total_chunks} uploaded"
                progress_pct = round(min(15.0, (upload_done_chunks / upload_total_chunks) * 15.0), 1)

        # Chunked download progress
        m_dl_tot = re.search(r"Downloading\s+\S+\s+\(([^)]+)\)\s+in\s+(\d+)\s*x", ln)
        if m_dl_tot:
            dl_total_chunks = int(m_dl_tot.group(2))
            dl_done_chunks = 0
            stage = f"Downloading outputs ({m_dl_tot.group(1)})"
            substep = f"0/{dl_total_chunks} chunks"
            progress_pct = 92.0
        m_dl_part = re.search(r"Downloaded\s+'.*\.dlpart(\d+)'", ln)
        if m_dl_part and dl_total_chunks > 0:
            dl_done_chunks = int(m_dl_part.group(1)) + 1
            stage = f"Downloading outputs ({dl_done_chunks}/{dl_total_chunks} chunks)"
            substep = f"Chunk {dl_done_chunks}/{dl_total_chunks}"
            progress_pct = round(92.0 + (dl_done_chunks / dl_total_chunks) * 7.0, 1)

        # Notebook cell progress
        m_cell = re.search(r"Executing cell\s+(\d+)/(\d+)", ln)
        if m_cell:
            cell_cur = int(m_cell.group(1))
            cell_tot = int(m_cell.group(2))
            stage = f"Executing cell {cell_cur}/{cell_tot}"
            substep = ""
            if cell_tot > 0:
                progress_pct = round(((cell_cur - 1) / cell_tot) * 100.0, 1)

        # Substep: tile downloads
        m_tiles = re.search(r"Downloaded\s+(\d+)/(\d+)\s+tiles(?:\s+\(([^)]+)\))?", ln)
        if m_tiles:
            cur, tot = int(m_tiles.group(1)), int(m_tiles.group(2))
            extra = f" ({m_tiles.group(3)})" if m_tiles.group(3) else ""
            substep = f"Downloaded {cur}/{tot} tiles{extra}"
            if tot > 0:
                if cell_cur and cell_tot:
                    base = ((cell_cur - 1) / cell_tot) * 100.0
                    span = (1.0 / cell_tot) * 100.0
                    progress_pct = round(base + (cur / tot) * span, 1)
                else:
                    progress_pct = round((cur / tot) * 100.0, 1)

        # Substep: LiDAR / multi-pass processing (handles 'Pass 1 [80/80]' and 'Pass 2 Ladder Fuels [40/80]')
        m_pass = re.search(r"(Pass\s+\d+(?:\s+[A-Za-z0-9_\-]+){0,3})\s*\[(\d+)/(\d+)\](.*)", ln)
        if m_pass:
            pnum, cur, tot = m_pass.group(1).strip(), int(m_pass.group(2)), int(m_pass.group(3))
            tail_txt = m_pass.group(4).strip()[:50]
            substep = f"{pnum} [{cur}/{tot}] {tail_txt}".strip()
            if tot > 0:
                if cell_cur and cell_tot:
                    base = ((cell_cur - 1) / cell_tot) * 100.0
                    span = (1.0 / cell_tot) * 100.0
                    progress_pct = round(base + (cur / tot) * span, 1)
                else:
                    progress_pct = round((cur / tot) * 100.0, 1)

        # Substep: Blender / Cycles render progress
        m_ren = re.search(r"\[(?:RENDER|CAMERA|TURNTABLE)\]\s*\[(\d+)/(\d+)\]\s*(.*)", ln, re.I)
        if m_ren:
            cur, tot = int(m_ren.group(1)), int(m_ren.group(2))
            substep = f"Render {cur}/{tot} {m_ren.group(3).strip()[:50]}".strip()
            if tot > 0:
                if cell_cur and cell_tot:
                    base = ((cell_cur - 1) / cell_tot) * 100.0
                    span = (1.0 / cell_tot) * 100.0
                    progress_pct = round(base + (cur / tot) * span, 1)
                else:
                    progress_pct = round((cur / tot) * 100.0, 1)

        m_samp = re.search(r"(?:Sample|Path Tracing Tile|Rendered)\s+(\d+)/(\d+)", ln)
        if m_samp:
            cur, tot = int(m_samp.group(1)), int(m_samp.group(2))
            substep = f"Cycles sample {cur}/{tot}"

        # Substep: Lake / Lean 4 PhysProof builds `[18289/18297] Built ...`
        m_lake = re.search(r"\[(\d+)/(\d+)\]\s+(?:Built|Building|Ran)\s+([^\s(]+)", ln)
        if m_lake:
            cur, tot, target = int(m_lake.group(1)), int(m_lake.group(2)), m_lake.group(3)
            stage = f"Lake build [{cur}/{tot}]"
            substep = f"Built {target}"
            if tot > 0:
                progress_pct = round((cur / tot) * 100.0, 1)

        # Generic Step / Epoch / % progress
        m_step = re.search(r"\b(Step|Epoch|Iter|Iteration|Stage)\s+(\d+)\s*/\s*(\d+)", ln, re.I)
        if m_step:
            cur, tot = int(m_step.group(2)), int(m_step.group(3))
            substep = f"{m_step.group(1).title()} {cur}/{tot}"
            if tot > 0 and not cell_tot:
                progress_pct = round((cur / tot) * 100.0, 1)

        # Errors
        if re.search(r"\b(SyntaxError|RuntimeError|FileNotFoundError|ColabRequestError|Traceback \(most recent call last\)|ERROR:)\b", ln):
            if "WARN:" not in ln:
                last_error = redact(ln)[:220]
                if "Session terminated" not in ln:
                    saw_terminal_fail = True

        # Completion markers
        if re.search(r"(Session terminated|Extracted renders ->|All .* completed|exit=0\b|\"status\":\s*\"completed\"|Build completed successfully)", ln):
            if "exit=0" in ln or "Extracted renders ->" in ln or "Build completed successfully" in ln:
                saw_terminal_ok = True
                saw_terminal_fail = False
                progress_pct = 100.0
                if not stage:
                    stage = "Completed"
            elif "Session terminated" in ln and not saw_terminal_fail:
                saw_terminal_ok = True

    # Determine status cleanly
    if live_pid:
        if saw_provisioning and not stage.startswith("Executing") and not stage.startswith("Uploading"):
            status = "provisioning"
        else:
            status = "running"
    elif saw_terminal_ok and not saw_terminal_fail:
        status = "completed"
        if progress_pct is None:
            progress_pct = 100.0
    elif saw_terminal_fail:
        status = "failed"
    elif age_sec < 180:
        status = "running"
    else:
        status = "idle"

    last_line = redact(clean_lines[-1])[:220] if clean_lines else ""
    tail = [redact(x)[:280] for x in clean_lines[-16:]]
    return {
        "status": status,
        "gpu": gpu,
        "stage": stage or (status.title()),
        "substep": substep,
        "progress_pct": progress_pct,
        "cell_current": cell_cur,
        "cell_total": cell_tot,
        "last_line": last_line,
        "last_error": last_error,
        "tail": tail,
    }


def _collect_log_runs_local(
    credits_cfg: Dict[str, Any],
    active_procs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    host = self_host()
    runs: List[Dict[str, Any]] = []
    discovered: List[Tuple[Path, str]] = []
    seen_paths: set[str] = set()

    def add_log(p: Path, project: str) -> None:
        try:
            if not p.is_file() or p.stat().st_size == 0:
                return
            key = str(p.resolve()).lower()
            if key in seen_paths:
                return
            # Ignore very old logs (> 21 days)
            if (time.time() - p.stat().st_mtime) > 21 * 86400:
                return
            seen_paths.add(key)
            discovered.append((p, project))
        except Exception:
            pass

    for root in _watched_project_roots(credits_cfg):
        try:
            for proj_entry in os.scandir(root):
                if not proj_entry.is_dir() or proj_entry.name.startswith("."):
                    continue
                proj_path = Path(proj_entry.path)
                log_dirs = [
                    proj_path / "data" / "colab_outputs" / "colab_logs",
                    proj_path / "data" / "colab_outputs" / "colab_3d_logs",
                    proj_path / "logs",
                    proj_path / "outputs" / "colab_logs",
                ]
                for ld in log_dirs:
                    if ld.is_dir():
                        for lf in ld.glob("*.log"):
                            add_log(lf, proj_entry.name)
        except Exception:
            continue

    for extra_log in credits_cfg.get("watched_logs") or []:
        p = Path(os.path.expanduser(str(extra_log)))
        add_log(p, _infer_project_from_path(p))

    discovered.sort(key=lambda pair: pair[0].stat().st_mtime, reverse=True)

    # Deduplicate by (host, session): prefer newest per-session log over wrapper logs
    seen_log_sessions: set[str] = set()
    for lf, project in discovered[:24]:
        st = lf.stat()
        stem = lf.stem
        # Infer session name from filename (e.g., pt-nb07-lidar.log, pt-nb09-optix.log, launch_nb09_clean.log)
        session = stem
        m_pt = re.search(r"(pt-[a-z0-9\-]+)", stem, re.I)
        if m_pt:
            session = m_pt.group(1)
        elif "nb09" in stem.lower():
            session = "pt-nb09-optix"
        elif "nb10" in stem.lower():
            session = "pt-nb10-3dgs"
        elif "nb07" in stem.lower():
            session = "pt-nb07-lidar"
        elif "nb08" in stem.lower():
            session = "pt-nb08-ml"
        elif "phase6" in stem.lower():
            session = "pt-phase6-master"

        s_key = f"{project.lower()}::{session.lower()}"
        if s_key in seen_log_sessions:
            continue
        seen_log_sessions.add(s_key)

        # Match live process if any
        live_pid: Optional[int] = None
        for proc in active_procs:
            cmd = proc.get("command", "").lower()
            if session.lower() in cmd or stem.lower() in cmd:
                live_pid = proc.get("pid")
                break
            if session == "pt-phase6-master" and "run_phase6_colab_headless.py" in cmd:
                live_pid = proc.get("pid")
                break
            if session == "pt-nb09-optix" and "run_colab_3d_render_headless.py" in cmd and "nb09" in cmd:
                live_pid = proc.get("pid")
                break

        raw_tail = _read_tail_bytes(lf, max_bytes=48_000)
        parsed = _parse_progress_from_lines(raw_tail.splitlines(), mtime=st.st_mtime, live_pid=live_pid)
        runs.append({
            "id": f"log:{host}:{lf.name}",
            "title": lf.name,
            "session": session,
            "project": project,
            "host": host,
            "source": "log_file",
            "platform": "gcloud" if ("gcloud" in stem.lower() or "gcp" in stem.lower()) else "colab",
            "live": bool(live_pid) or parsed["status"] in ("running", "provisioning"),
            "pid": live_pid,
            "status": parsed["status"],
            "gpu": parsed["gpu"],
            "stage": parsed["stage"],
            "substep": parsed["substep"],
            "progress_pct": parsed["progress_pct"],
            "cell_current": parsed["cell_current"],
            "cell_total": parsed["cell_total"],
            "last_line": parsed["last_line"],
            "last_error": parsed["last_error"],
            "updated_at": iso_from_ts(st.st_mtime),
            "size_bytes": st.st_size,
            "log_path": str(lf),
            "tail": parsed["tail"],
        })

    return runs


def _collect_colab_history_local(active_procs: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Read tails of ~/.config/colab-cli/history/*.jsonl for cross-project runs & feed events."""
    host = self_host()
    hist_runs: List[Dict[str, Any]] = []
    hist_events: List[Dict[str, Any]] = []

    if not COLAB_HISTORY_DIR.is_dir():
        return hist_runs, hist_events

    files = sorted(COLAB_HISTORY_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for hf in files[:12]:
        try:
            st = hf.stat()
            if (time.time() - st.st_mtime) > 30 * 86400:
                continue
        except Exception:
            continue
        session = hf.stem
        project = _infer_project_from_session(session)
        raw = _read_tail_bytes(hf, max_bytes=96_000)
        entries: List[Dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    entries.append(obj)
            except Exception:
                continue
        if not entries:
            continue

        # Extract synthetic lines from outputs to reuse our progress parser!
        synth_lines: List[str] = []
        for ent in entries[-8:]:
            ts = str(ent.get("timestamp") or iso_from_ts(st.st_mtime))
            code_first = ""
            code_raw = str(ent.get("code") or "").strip()
            for cl in code_raw.splitlines():
                cl_s = cl.strip()
                if cl_s and not cl_s.startswith("#"):
                    code_first = cl_s[:100]
                    break
            out_texts: List[str] = []
            had_error = False
            for o in ent.get("outputs") or []:
                if not isinstance(o, dict):
                    continue
                otype = str(o.get("output_type") or "")
                if otype == "error":
                    had_error = True
                    ename = str(o.get("ename") or "Error")
                    evalue = str(o.get("evalue") or "")
                    out_texts.append(f"{ename}: {evalue}")
                else:
                    txt = str(o.get("text") or "")
                    if txt:
                        # Unwrap physproof POLL_JSON chunks cleanly!
                        if "POLL_JSON:" in txt:
                            m_pj = re.search(r"POLL_JSON:(\{.*\})", txt)
                            if m_pj:
                                try:
                                    pj = json.loads(m_pj.group(1))
                                    chunk = str(pj.get("chunk") or "")
                                    if chunk:
                                        out_texts.append(chunk)
                                    if pj.get("done"):
                                        out_texts.append(f"Build completed exit={pj.get('rc')}")
                                    continue
                                except Exception:
                                    pass
                        out_texts.append(txt)
            combined_out = "\n".join(out_texts)
            for ol in combined_out.splitlines()[-25:]:
                ol_clean = strip_ansi(ol).strip()
                if ol_clean:
                    synth_lines.append(ol_clean)

            # Build compact event item for the latest 3 executions per session
            if ent in entries[-3:]:
                summary_line = ""
                for ol in reversed(combined_out.splitlines()):
                    s_ol = strip_ansi(ol).strip()
                    if s_ol and not s_ol.startswith("warning:") and not s_ol.startswith("Note:") and not s_ol.startswith("Hint:"):
                        summary_line = s_ol[:180]
                        break
                hist_events.append({
                    "id": f"hist:{host}:{session}:{ts}",
                    "timestamp": ts,
                    "host": host,
                    "source": "colab_history",
                    "platform": "colab",
                    "project": project,
                    "session": session,
                    "title": f"[{session}] {summary_line or code_first or 'Colab cell execution'}",
                    "status": "failed" if had_error else "ok",
                    "stage": f"Cell {ent.get('cell_index')}" if ent.get("cell_index") is not None else "exec",
                    "detail": redact(summary_line or code_first)[:300],
                    "log_path": str(hf),
                })

        live_pid: Optional[int] = None
        for proc in active_procs:
            if session.lower() in proc.get("command", "").lower():
                live_pid = proc.get("pid")
                break

        parsed = _parse_progress_from_lines(synth_lines, mtime=st.st_mtime, live_pid=live_pid)
        last_ts = str(entries[-1].get("timestamp") or iso_from_ts(st.st_mtime))
        hist_runs.append({
            "id": f"hist:{host}:{session}",
            "title": f"{session} (colab history)",
            "session": session,
            "project": project,
            "host": host,
            "source": "colab_history",
            "platform": "colab",
            "live": bool(live_pid) or parsed["status"] in ("running", "provisioning"),
            "pid": live_pid,
            "status": parsed["status"],
            "gpu": parsed["gpu"] or ("CPU High-RAM" if session == "physproof" else ""),
            "stage": parsed["stage"],
            "substep": parsed["substep"],
            "progress_pct": parsed["progress_pct"],
            "cell_current": parsed["cell_current"],
            "cell_total": parsed["cell_total"],
            "last_line": parsed["last_line"],
            "last_error": parsed["last_error"],
            "updated_at": last_ts,
            "size_bytes": st.st_size,
            "log_path": str(hf),
            "tail": parsed["tail"],
        })

    return hist_runs, hist_events


# ---------------------------------------------------------------------------
# GCloud Live Telemetry Collector
# ---------------------------------------------------------------------------

def _estimate_vm_usd_hr(machine_type: str, provisioning: str, accelerators: List[Dict[str, Any]]) -> float:
    m_short = machine_type.rsplit("/", 1)[-1].lower()
    is_spot = provisioning.upper() in ("SPOT", "PREEMPTIBLE")
    base_std, base_spot = GCP_MACHINE_USD_HR.get(m_short, (0.20, 0.06))
    rate = base_spot if is_spot else base_std
    # Add extra attached GPUs (for n1/n2 where GPU isn't bundled in g2/a2/a3 machine type)
    if not m_short.startswith(("g2-", "a2-", "a3-")):
        for acc in accelerators or []:
            atype = str(acc.get("acceleratorType") or "").rsplit("/", 1)[-1].lower()
            cnt = int(acc.get("acceleratorCount") or 1)
            if "l4" in atype:
                rate += cnt * (0.22 if is_spot else 0.70)
            elif "t4" in atype:
                rate += cnt * (0.11 if is_spot else 0.35)
            elif "a100" in atype:
                rate += cnt * (1.10 if is_spot else 3.67)
            elif "h100" in atype:
                rate += cnt * (3.30 if is_spot else 11.00)
    return round(rate, 3)


def collect_gcloud_local(force: bool = False, credits_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not force:
        cached = _cache_get("gcloud_local", 25.0)
        if cached is None and _ONE_SHOT:
            cached = _shared_cache_get("gcloud_local", VERSION, ONE_SHOT_CACHE_TTL_SEC)
        if cached is not None:
            return cached

    if credits_cfg is None:
        credits_cfg = load_credits_config()

    gcloud_bin = _find_gcloud_bin()
    info: Dict[str, Any] = {
        "installed": bool(gcloud_bin),
        "binary": gcloud_bin or "",
        "authenticated": False,
        "account": "",
        "accounts": [],
        "project": "",
        "region": "",
        "zone": "",
        "billing_accounts": [],
        "vms": [],
        "running_vms_count": 0,
        "live_vm_burn_usd_hr": 0.0,
        "cloud_run_jobs": [],
        "bigquery_billing": {"status": "disabled", "enabled": False},
        "setup_hint": "gcloud auth login --no-launch-browser && gcloud config set project <PROJECT_ID>",
        "error": "",
        "checked_at": utc_now_iso(),
    }
    if not gcloud_bin:
        info["error"] = "gcloud CLI not installed on this host"
        return _cache_set("gcloud_local", info)

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        f_auth = pool.submit(_run_cmd, [gcloud_bin, "auth", "list", "--format=json"], 10.0)
        f_cfg = pool.submit(_run_cmd, [gcloud_bin, "config", "list", "--format=json"], 10.0)
        f_confs = pool.submit(_run_cmd, [gcloud_bin, "config", "configurations", "list", "--format=json"], 10.0)
        rc_a, out_a, err_a = f_auth.result()
        rc_c, out_c, _ = f_cfg.result()
        rc_cf, out_cf, _ = f_confs.result()

    authed_set: set[str] = set()
    if rc_a == 0 and out_a.strip():
        try:
            accts = json.loads(out_a)
            if isinstance(accts, list):
                info["accounts"] = [
                    {"account": str(a.get("account") or ""), "status": str(a.get("status") or "")}
                    for a in accts
                ]
                for a in accts:
                    acc_em = str(a.get("account") or "").strip()
                    if acc_em:
                        authed_set.add(acc_em.lower())
                    if str(a.get("status") or "").upper() == "ACTIVE":
                        info["account"] = acc_em
                        info["authenticated"] = True
        except Exception:
            pass
    elif err_a:
        info["error"] = redact(err_a.strip())[:240]

    acct_def = token_analytics.load_accounts_definition() if token_analytics else {"slots": {}}
    info["configurations"] = []
    if rc_cf == 0 and out_cf.strip():
        try:
            confs_raw = json.loads(out_cf)
            if isinstance(confs_raw, list):
                for c in confs_raw:
                    props = c.get("properties") or {}
                    c_core = props.get("core") or {}
                    c_comp = props.get("compute") or {}
                    cname = str(c.get("name") or "")
                    cacct = str(c_core.get("account") or "").strip()
                    cproj = str(c_core.get("project") or "").strip()
                    if cproj.lower() == "none":
                        cproj = ""
                    is_act = bool(c.get("is_active"))
                    slot_key = (
                        token_analytics.resolve_slot_for_email(cacct, acct_def)
                        if (token_analytics and cacct)
                        else ("primary" if cname == "default" else ("tertiary" if "tertiary" in cname.lower() else "secondary"))
                    )
                    if slot_key == "other":
                        slot_key = "primary" if cname == "default" else ("tertiary" if "tertiary" in cname.lower() else "secondary")
                    s_meta = ((acct_def.get("slots") or {}).get(slot_key)) or {}
                    def_badge = {"primary": "U1", "secondary": "U2", "tertiary": "U3"}.get(slot_key, "AGY")
                    def_label = {"primary": "Primary Ultra", "secondary": "Secondary Ultra", "tertiary": "Tertiary Ultra"}.get(slot_key, slot_key.title())
                    info["configurations"].append({
                        "name": cname,
                        "is_active": is_act,
                        "account": cacct,
                        "slot": slot_key,
                        "badge": str(s_meta.get("badge") or def_badge),
                        "label": str(s_meta.get("label") or def_label),
                        "project": cproj,
                        "region": str(c_comp.get("region") or ""),
                        "credentialed": bool(cacct and cacct.lower() in authed_set),
                    })
        except Exception:
            pass

    if rc_c == 0 and out_c.strip():
        try:
            cfg = json.loads(out_c)
            core = cfg.get("core") or {}
            comp = cfg.get("compute") or {}
            info["project"] = str(core.get("project") or "")
            if not info["account"] and core.get("account"):
                info["account"] = str(core.get("account"))
            info["region"] = str(comp.get("region") or "")
            info["zone"] = str(comp.get("zone") or "")
        except Exception:
            pass

    info["by_slot"] = {}
    slot_keys_gc = [k for k in ("primary", "secondary", "tertiary") if k in (acct_def.get("slots") or {})]
    if not slot_keys_gc:
        slot_keys_gc = ["primary", "secondary", "tertiary"]

    if info["authenticated"] or authed_set:
        # Probe billing accounts & projects across EVERY credentialed Ultra slot in parallel,
        # plus VMs/Cloud Run jobs for any slot that has a linked project (e.g. U1 my-gcp-project even if U2 is active!).
        conf_by_slot: Dict[str, Dict[str, Any]] = {}
        for cf in info["configurations"]:
            conf_by_slot[cf["slot"]] = cf
        for sk in slot_keys_gc:
            if sk not in conf_by_slot:
                sm = ((acct_def.get("slots") or {}).get(sk)) or {}
                em = str(sm.get("email") or "").strip()
                conf_by_slot[sk] = {
                    "name": str(sm.get("gcloud_config") or ("default" if sk == "primary" else f"ultra-{sk}")),
                    "is_active": False,
                    "account": em,
                    "slot": sk,
                    "badge": str(sm.get("badge") or {"primary": "U1", "secondary": "U2", "tertiary": "U3"}.get(sk, sk.upper()[:3])),
                    "label": str(sm.get("label") or f"Ultra {sk.title()}"),
                    "project": str(sm.get("gcloud_project") or ""),
                    "region": "",
                    "credentialed": bool(em and em.lower() in authed_set),
                }

        futs: Dict[str, concurrent.futures.Future] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for sk, cf in conf_by_slot.items():
                acct_em = str(cf.get("account") or "").strip()
                proj_id = str(cf.get("project") or "").strip()
                if not cf.get("credentialed") or not acct_em:
                    continue
                futs[f"billing:{sk}"] = pool.submit(
                    _run_cmd, [gcloud_bin, "billing", "accounts", "list", f"--account={acct_em}", "--format=json"], 10.0
                )
                futs[f"projects:{sk}"] = pool.submit(
                    _run_cmd, [gcloud_bin, "projects", "list", f"--account={acct_em}", "--format=json"], 10.0
                )
                if proj_id:
                    futs[f"vms:{sk}"] = pool.submit(
                        _run_cmd,
                        [gcloud_bin, "compute", "instances", "list", f"--account={acct_em}", "--project", proj_id, "--format=json"],
                        12.0,
                    )
                    futs[f"run:{sk}"] = pool.submit(
                        _run_cmd,
                        [gcloud_bin, "run", "jobs", "list", f"--account={acct_em}", "--project", proj_id, "--format=json"],
                        12.0,
                    )

            all_billing: List[Dict[str, Any]] = []
            all_vms: List[Dict[str, Any]] = []
            all_jobs: List[Dict[str, Any]] = []
            total_running = 0
            total_vm_burn = 0.0

            for sk in slot_keys_gc:
                cf = conf_by_slot.get(sk) or {}
                acct_em = str(cf.get("account") or "").strip()
                proj_id = str(cf.get("project") or "").strip()
                cred_ok = bool(cf.get("credentialed"))
                slot_billing: List[Dict[str, Any]] = []
                slot_projects: List[str] = []
                slot_vms: List[Dict[str, Any]] = []
                slot_jobs: List[Dict[str, Any]] = []
                slot_running = 0
                slot_burn = 0.0

                if f"billing:{sk}" in futs:
                    rc_b, out_b, _ = futs[f"billing:{sk}"].result()
                    if rc_b == 0 and out_b.strip():
                        try:
                            b_list = json.loads(out_b)
                            if isinstance(b_list, list):
                                for b in b_list:
                                    b_item = {
                                        "name": str(b.get("name") or ""),
                                        "displayName": str(b.get("displayName") or ""),
                                        "open": bool(b.get("open")),
                                        "slot": sk,
                                        "badge": cf.get("badge") or "",
                                    }
                                    slot_billing.append(b_item)
                                    all_billing.append(b_item)
                        except Exception:
                            pass

                if f"projects:{sk}" in futs:
                    rc_p, out_p, _ = futs[f"projects:{sk}"].result()
                    if rc_p == 0 and out_p.strip():
                        try:
                            p_list = json.loads(out_p)
                            if isinstance(p_list, list):
                                slot_projects = [str(p.get("projectId") or "") for p in p_list if p.get("projectId")]
                        except Exception:
                            pass

                if f"vms:{sk}" in futs:
                    rc_v, out_v, _ = futs[f"vms:{sk}"].result()
                    if rc_v == 0 and out_v.strip():
                        try:
                            vms_raw = json.loads(out_v)
                            for vm in vms_raw if isinstance(vms_raw, list) else []:
                                status = str(vm.get("status") or "UNKNOWN")
                                mtype = str(vm.get("machineType") or "").rsplit("/", 1)[-1]
                                zone = str(vm.get("zone") or "").rsplit("/", 1)[-1]
                                sched = vm.get("scheduling") or {}
                                prov = str(sched.get("provisioningModel") or ("PREEMPTIBLE" if sched.get("preemptible") else "STANDARD"))
                                accs = vm.get("guestAccelerators") or []
                                est_hr = _estimate_vm_usd_hr(mtype, prov, accs) if status == "RUNNING" else 0.0
                                if status == "RUNNING":
                                    slot_running += 1
                                    slot_burn += est_hr
                                vm_obj = {
                                    "name": str(vm.get("name") or ""),
                                    "zone": zone,
                                    "machine_type": mtype,
                                    "provisioning": prov,
                                    "status": status,
                                    "project": proj_id,
                                    "slot": sk,
                                    "badge": cf.get("badge") or "",
                                    "accelerators": [
                                        f"{a.get('acceleratorCount', 1)}x {str(a.get('acceleratorType', '')).rsplit('/', 1)[-1]}"
                                        for a in accs
                                    ],
                                    "est_usd_hr": est_hr,
                                    "created_at": str(vm.get("creationTimestamp") or ""),
                                }
                                slot_vms.append(vm_obj)
                                all_vms.append(vm_obj)
                        except Exception:
                            pass

                if f"run:{sk}" in futs:
                    rc_r, out_r, _ = futs[f"run:{sk}"].result()
                    if rc_r == 0 and out_r.strip():
                        try:
                            jobs_raw = json.loads(out_r)
                            for j in jobs_raw if isinstance(jobs_raw, list) else []:
                                meta = j.get("metadata") or {}
                                st = j.get("status") or {}
                                latest = st.get("latestCreatedExecution") or {}
                                j_obj = {
                                    "name": str(meta.get("name") or ""),
                                    "region": str((meta.get("labels") or {}).get("cloud.googleapis.com/location") or ""),
                                    "project": proj_id,
                                    "slot": sk,
                                    "badge": cf.get("badge") or "",
                                    "execution_count": int(st.get("executionCount") or 0),
                                    "latest_execution": str(latest.get("name") or ""),
                                    "latest_status": str(latest.get("completionStatus") or ""),
                                    "updated_at": str(latest.get("completionTimestamp") or latest.get("creationTimestamp") or ""),
                                }
                                slot_jobs.append(j_obj)
                                all_jobs.append(j_obj)
                        except Exception:
                            pass

                open_billing_cnt = sum(1 for b in slot_billing if b.get("open"))
                if not cred_ok:
                    claim_status = "needs_gcloud_login"
                elif open_billing_cnt > 0:
                    claim_status = "active_billing"
                else:
                    claim_status = "claimable_100_mo"

                total_running += slot_running
                total_vm_burn += slot_burn
                info["by_slot"][sk] = {
                    "slot": sk,
                    "badge": cf.get("badge") or sk.upper()[:3],
                    "label": cf.get("label") or sk.title(),
                    "config_name": cf.get("name") or "",
                    "is_active": bool(cf.get("is_active")),
                    "account": acct_em,
                    "credentialed": cred_ok,
                    "project": proj_id or (slot_projects[0] if slot_projects else ""),
                    "projects": slot_projects,
                    "billing_accounts": slot_billing,
                    "open_billing_accounts_count": open_billing_cnt,
                    "vms": slot_vms,
                    "running_vms_count": slot_running,
                    "live_vm_burn_usd_hr": round(slot_burn, 3),
                    "cloud_run_jobs": slot_jobs,
                    "credit_claim_status": claim_status,
                    "potential_monthly_grant_usd": 100.0,
                }

            info["billing_accounts"] = all_billing
            info["vms"] = all_vms
            info["running_vms_count"] = total_running
            info["live_vm_burn_usd_hr"] = round(total_vm_burn, 3)
            info["cloud_run_jobs"] = all_jobs

    # Live BigQuery Cloud Billing Export auto-poller (pure stdlib REST API v2, pinned to owning account!)
    info["bigquery_billing"] = _collect_bigquery_billing(gcloud_bin, info, credits_cfg, force=force)
    bq_by_slot: Dict[str, Dict[str, Any]] = {"primary": info["bigquery_billing"]}
    slot_ledgers = ((credits_cfg.get("gcloud") or {}).get("slot_ledgers")) or {}
    if isinstance(slot_ledgers, dict):
        for sk in ("secondary", "tertiary"):
            sl = slot_ledgers.get(sk)
            if not isinstance(sl, dict):
                continue
            sbq = sl.get("bigquery_billing")
            if isinstance(sbq, dict) and sbq.get("enabled"):
                sub_cfg = {"gcloud": {"billing_project_id": sl.get("project_id") or "", "bigquery_billing": sbq}}
                bq_by_slot[sk] = _collect_bigquery_billing(gcloud_bin, info, sub_cfg, force=force)
    info["bigquery_billing_by_slot"] = bq_by_slot
    if _ONE_SHOT:
        _shared_cache_set("gcloud_local", VERSION, info)
    return _cache_set("gcloud_local", info)


# ---------------------------------------------------------------------------
# Native BigQuery Cloud Billing Export Auto-Poller (Pure Python Stdlib REST)
# ---------------------------------------------------------------------------

_BQ_IDENT_RE = re.compile(r"^[A-Za-z0-9_.\-:]{1,160}$")


def _bq_http_json(
    token: str,
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 12,
) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = ssl.create_default_context()
    with _open_no_redirect(req, timeout=timeout, context=ctx) as resp:
        res = json.loads(resp.read().decode("utf-8", errors="replace"))
    if isinstance(res, dict) and res.get("jobComplete") is False:
        raise TimeoutError("BigQuery is still working on the query. Bitflux will try again.")
    return res


def _get_gcloud_access_token(gcloud_bin: str, force: bool = False, account: str = "") -> Optional[str]:
    acct = (account or "").strip()
    cache_key = f"gcloud_access_token:{acct.lower() if acct else 'active'}"
    if not force:
        cached = _cache_get(cache_key, 480.0)
        if cached:
            return str(cached)
    cmds: List[List[str]] = []
    if acct:
        cmds.append([gcloud_bin, "auth", "print-access-token", f"--account={acct}"])
    cmds.extend([
        [gcloud_bin, "auth", "print-access-token"],
        [gcloud_bin, "auth", "application-default", "print-access-token"],
    ])
    for cmd in cmds:
        rc, out, _ = _run_cmd(cmd, timeout=8.0)
        tok = (out or "").strip().splitlines()[0].strip() if (rc == 0 and out and out.strip()) else ""
        if tok and len(tok) > 20 and " " not in tok:
            _cache_set(cache_key, tok)
            return tok
    return None


def _discover_bq_billing_target(token: str, project_id: str, dataset: str, table: str) -> Tuple[str, str, str]:
    """Auto-discover billing dataset/table if omitted by user."""
    ds = dataset.strip()
    tb = table.strip()
    if not ds:
        url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{urllib.parse.quote(project_id)}/datasets?maxResults=50"
        res = _bq_http_json(token, "GET", url, timeout=10)
        for item in res.get("datasets") or []:
            ds_id = str((item.get("datasetReference") or {}).get("datasetId") or "")
            if "billing" in ds_id.lower() or "cost" in ds_id.lower():
                ds = ds_id
                break
    if ds and not tb:
        url = (
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{urllib.parse.quote(project_id)}"
            f"/datasets/{urllib.parse.quote(ds)}/tables?maxResults=50"
        )
        res = _bq_http_json(token, "GET", url, timeout=10)
        candidates: List[str] = []
        for item in res.get("tables") or []:
            tid = str((item.get("tableReference") or {}).get("tableId") or "")
            if tid.startswith("gcp_billing_export_v1_") or tid.startswith("gcp_billing_export_resource_v1_"):
                candidates.append(tid)
        # Prefer standard usage export table first (smaller & faster to query)
        candidates.sort(key=lambda t: (0 if t.startswith("gcp_billing_export_v1_") else 1, t))
        if candidates:
            tb = candidates[0]
    return project_id, ds, tb


def _bq_extract_rows(resp: Dict[str, Any]) -> List[Dict[str, Any]]:
    schema = [f.get("name") for f in ((resp.get("schema") or {}).get("fields") or [])]
    rows: List[Dict[str, Any]] = []
    for raw_row in resp.get("rows") or []:
        vals = [c.get("v") for c in (raw_row.get("f") or [])]
        row = {str(k): v for k, v in zip(schema, vals)}
        rows.append(row)
    return rows


def _collect_bigquery_billing(
    gcloud_bin: Optional[str],
    gcloud_info: Dict[str, Any],
    credits_cfg: Dict[str, Any],
    force: bool = False,
) -> Dict[str, Any]:
    g_cfg = credits_cfg.get("gcloud") or {}
    bq_cfg = g_cfg.get("bigquery_billing") or {}
    enabled = bool(bq_cfg.get("enabled"))
    project_id = str(bq_cfg.get("project_id") or g_cfg.get("billing_project_id") or gcloud_info.get("project") or "").strip()
    dataset = str(bq_cfg.get("dataset") or "").strip()
    table = str(bq_cfg.get("table") or "").strip()
    lookback_months = max(1, min(24, int(bq_cfg.get("lookback_months") or 12)))
    refresh_min = max(1, min(180, int(bq_cfg.get("refresh_interval_min") or 15)))

    base: Dict[str, Any] = {
        "enabled": enabled,
        "status": "disabled" if not enabled else "needs_auth",
        "project_id": project_id,
        "dataset": dataset,
        "table": table,
        "table_fqn": f"{project_id}.{dataset}.{table}" if (project_id and dataset and table) else "",
        "lookback_months": lookback_months,
        "refresh_interval_min": refresh_min,
        "mtd_gross_usd": 0.0,
        "mtd_credits_applied_usd": 0.0,
        "mtd_promo_credits_used_usd": 0.0,
        "mtd_net_usd": 0.0,
        "lookback_gross_usd": 0.0,
        "total_promo_credits_used_usd": 0.0,
        "latest_invoice_month": "",
        "credit_breakdown": [],
        "checked_at": utc_now_iso(),
        "error": "",
    }
    if not enabled:
        return base

    bq_cache_key = f"bq_billing_live:{project_id or 'default'}:{dataset}:{table}:{lookback_months}:{bq_cfg.get('account') or ''}"
    bq_cache_file = f"bq_billing-{hashlib.sha1(bq_cache_key.encode('utf-8')).hexdigest()[:12]}"
    if not force:
        ttl = float(refresh_min * 60)
        cached = _cache_get(bq_cache_key, ttl)
        if cached is None:
            # Queries cost money, so all Bitflux processes on this machine share one answer
            cached = _shared_cache_get(bq_cache_file, bq_cache_key, ttl)
        if cached is not None and (cached.get("status") != "error" or time.time() - (_parse_iso_ts(cached.get("checked_at") or "") or 0.0) < BQ_ERROR_RETRY_SEC):
            return cached

    if not gcloud_bin or not gcloud_info.get("authenticated"):
        base["status"] = "needs_auth"
        base["error"] = "Run `gcloud auth login --no-launch-browser` to enable live BigQuery Billing Export queries."
        return base

    if not project_id:
        base["status"] = "needs_config"
        base["error"] = "Set your GCP Billing Export Project ID in Credits & Runway."
        return base

    # Resolve which credentialed gcloud account owns the BigQuery billing export project
    # so switching active gcloud profile (e.g. U1 -> U2/U3) NEVER triggers HTTP 403 on U1's export!
    bq_account = str(bq_cfg.get("account") or "").strip()
    if not bq_account:
        confs = gcloud_info.get("configurations") or []
        by_slot_gc = gcloud_info.get("by_slot") or {}
        if project_id:
            for cf in confs:
                if cf.get("credentialed") and cf.get("account") and str(cf.get("project") or "") == project_id:
                    bq_account = str(cf["account"])
                    break
        if not bq_account and project_id:
            for sdata in by_slot_gc.values():
                if sdata.get("credentialed") and sdata.get("account") and project_id in (sdata.get("projects") or []):
                    bq_account = str(sdata["account"])
                    break
        if not bq_account:
            prim = by_slot_gc.get("primary") or {}
            if prim.get("credentialed") and prim.get("account"):
                bq_account = str(prim["account"])
        if not bq_account:
            bq_account = str(gcloud_info.get("account") or "")

    base["account"] = bq_account
    token = _get_gcloud_access_token(gcloud_bin, force=force, account=bq_account)
    if not token:
        base["status"] = "needs_auth"
        base["error"] = "Could not obtain gcloud OAuth access token."
        return base

    try:
        if not dataset or not table:
            project_id, dataset, table = _discover_bq_billing_target(token, project_id, dataset, table)
            base["dataset"] = dataset
            base["table"] = table

        if not dataset or not table:
            if dataset and not table:
                base["status"] = "awaiting_first_export"
                base["error"] = (
                    f"Dataset '{project_id}.{dataset}' is ready — enable Billing -> Billing export -> Standard usage cost "
                    f"in Cloud Console (if not already) and wait for Google's first export table (gcp_billing_export_v1_*)."
                )
            else:
                base["status"] = "needs_config"
                base["error"] = (
                    "No BigQuery billing export dataset found yet. Enable Billing -> Billing export -> BigQuery export "
                    "in Cloud Console, then enter the dataset name."
                )
            _shared_cache_set(bq_cache_file, bq_cache_key, base)
            return _cache_set(bq_cache_key, base)

        for part in (project_id, dataset, table):
            if not _BQ_IDENT_RE.match(part):
                raise ValueError(f"Invalid BigQuery identifier: {part!r}")

        fqn = f"{project_id}.{dataset}.{table}"
        base["table_fqn"] = fqn
        lookback_days = lookback_months * 31

        summary_sql = f"""
WITH base AS (
  SELECT invoice.month AS invoice_month, cost, credits
  FROM `{fqn}`
  WHERE usage_start_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {lookback_days} DAY)
),
cm AS (SELECT FORMAT_TIMESTAMP('%Y%m', CURRENT_TIMESTAMP(), 'UTC') AS ym)
SELECT
  IFNULL(ROUND(SUM(CASE WHEN b.invoice_month = cm.ym THEN b.cost ELSE 0 END), 2), 0) AS mtd_gross_usd,
  IFNULL(ROUND(SUM(CASE WHEN b.invoice_month = cm.ym THEN (SELECT IFNULL(SUM(c.amount), 0) FROM UNNEST(b.credits) c) ELSE 0 END), 2), 0) AS mtd_credits_signed,
  IFNULL(ROUND(SUM(CASE WHEN b.invoice_month = cm.ym THEN (SELECT IFNULL(SUM(c.amount), 0) FROM UNNEST(b.credits) c WHERE UPPER(IFNULL(c.type, '')) IN ('PROMOTION', 'DISCOUNT') OR LOWER(IFNULL(c.name, '')) LIKE '%credit%' OR LOWER(IFNULL(c.name, '')) LIKE '%promo%' OR LOWER(IFNULL(c.name, '')) LIKE '%ultra%' OR LOWER(IFNULL(c.name, '')) LIKE '%developer%') ELSE 0 END), 2), 0) AS mtd_promo_signed,
  IFNULL(ROUND(SUM(b.cost), 2), 0) AS lookback_gross_usd,
  IFNULL(ROUND(SUM((SELECT IFNULL(SUM(c.amount), 0) FROM UNNEST(b.credits) c WHERE UPPER(IFNULL(c.type, '')) = 'PROMOTION' OR LOWER(IFNULL(c.name, '')) LIKE '%credit%' OR LOWER(IFNULL(c.name, '')) LIKE '%promo%' OR LOWER(IFNULL(c.name, '')) LIKE '%ultra%' OR LOWER(IFNULL(c.name, '')) LIKE '%developer%')), 2), 0) AS total_promo_signed,
  MAX(b.invoice_month) AS latest_invoice_month
FROM base b CROSS JOIN cm
""".strip()

        breakdown_sql = f"""
SELECT
  IFNULL(c.name, 'Credit') AS credit_name,
  IFNULL(c.type, 'PROMOTION') AS credit_type,
  ROUND(ABS(SUM(c.amount)), 2) AS used_usd,
  MAX(invoice.month) AS last_month
FROM `{fqn}`, UNNEST(credits) AS c
WHERE usage_start_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {lookback_days} DAY)
GROUP BY credit_name, credit_type
ORDER BY used_usd DESC
LIMIT 12
""".strip()

        service_sql = f"""
SELECT
  IFNULL(service.description, 'Google Cloud Service') AS service_name,
  ROUND(SUM(cost), 2) AS gross_usd,
  ROUND(ABS(SUM((SELECT IFNULL(SUM(c.amount), 0) FROM UNNEST(credits) c))), 2) AS credits_usd,
  ROUND(GREATEST(0.0, SUM(cost) + SUM((SELECT IFNULL(SUM(c.amount), 0) FROM UNNEST(credits) c))), 2) AS net_usd,
  MAX(invoice.month) AS last_month
FROM `{fqn}`
WHERE usage_start_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {lookback_days} DAY)
GROUP BY service_name
HAVING gross_usd > 0 OR credits_usd > 0
ORDER BY gross_usd DESC
LIMIT 12
""".strip()

        q_url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{urllib.parse.quote(project_id)}/queries"
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_sum = pool.submit(
                _bq_http_json,
                token,
                "POST",
                q_url,
                {"query": summary_sql, "useLegacySql": False, "timeoutMs": 12000},
                14,
            )
            f_brk = pool.submit(
                _bq_http_json,
                token,
                "POST",
                q_url,
                {"query": breakdown_sql, "useLegacySql": False, "timeoutMs": 12000},
                14,
            )
            f_svc = pool.submit(
                _bq_http_json,
                token,
                "POST",
                q_url,
                {"query": service_sql, "useLegacySql": False, "timeoutMs": 12000},
                14,
            )
            r_sum = f_sum.result()
            r_brk = f_brk.result()
            try:
                r_svc = f_svc.result()
            except Exception:
                r_svc = {}

        s_rows = _bq_extract_rows(r_sum)
        if s_rows:
            r0 = s_rows[0]
            mtd_gross = float(r0.get("mtd_gross_usd") or 0.0)
            mtd_cred_signed = float(r0.get("mtd_credits_signed") or 0.0)
            mtd_promo_signed = float(r0.get("mtd_promo_signed") or 0.0)
            lb_gross = float(r0.get("lookback_gross_usd") or 0.0)
            tot_promo_signed = float(r0.get("total_promo_signed") or 0.0)

            base["mtd_gross_usd"] = round(mtd_gross, 2)
            base["mtd_credits_applied_usd"] = round(abs(mtd_cred_signed), 2)
            base["mtd_promo_credits_used_usd"] = round(abs(mtd_promo_signed), 2)
            base["mtd_net_usd"] = round(max(0.0, mtd_gross + mtd_cred_signed), 2)
            base["lookback_gross_usd"] = round(lb_gross, 2)
            base["total_promo_credits_used_usd"] = round(abs(tot_promo_signed), 2)
            base["latest_invoice_month"] = str(r0.get("latest_invoice_month") or "")
            base["status"] = "live" if base["latest_invoice_month"] else "empty"
        else:
            base["status"] = "empty"

        b_rows = _bq_extract_rows(r_brk)
        base["credit_breakdown"] = [
            {
                "name": str(br.get("credit_name") or "Credit"),
                "type": str(br.get("credit_type") or ""),
                "used_usd": round(float(br.get("used_usd") or 0.0), 2),
                "last_month": str(br.get("last_month") or ""),
            }
            for br in b_rows
        ]
        svc_rows = _bq_extract_rows(r_svc) if isinstance(r_svc, dict) else []
        base["service_breakdown"] = [
            {
                "service": str(sr.get("service_name") or "Service"),
                "gross_usd": round(float(sr.get("gross_usd") or 0.0), 2),
                "credits_usd": round(float(sr.get("credits_usd") or 0.0), 2),
                "net_usd": round(float(sr.get("net_usd") or 0.0), 2),
                "last_month": str(sr.get("last_month") or ""),
            }
            for sr in svc_rows
        ]
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        base["status"] = "error"
        base["error"] = redact(f"BigQuery HTTP {exc.code}: {body[:220]}")
    except Exception as exc:
        base["status"] = "error"
        base["error"] = redact(str(exc))[:240]

    _shared_cache_set(bq_cache_file, bq_cache_key, base)
    return _cache_set(bq_cache_key, base)


# ---------------------------------------------------------------------------
# Recurring Monthly Credit Auto-Accrual Engine (12-Month Stacking / Expiry)
# ---------------------------------------------------------------------------

def _add_months(d: dt.date, months: int, preferred_day: Optional[int] = None) -> dt.date:
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    target_day = preferred_day if preferred_day is not None else d.day
    last_day = calendar.monthrange(y, m)[1]
    return dt.date(y, m, min(max(1, target_day), last_day))


def _parse_iso_date(text: str) -> Optional[dt.date]:
    s = (text or "").strip()[:10]
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s)
    except Exception:
        return None


def compute_auto_accrual(accrual_cfg: Dict[str, Any], today: Optional[dt.date] = None) -> Dict[str, Any]:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    enabled = bool(accrual_cfg.get("enabled"))
    label = str(accrual_cfg.get("label") or "Google AI Ultra Monthly GCP Credit")
    monthly_usd = max(0.0, float(accrual_cfg.get("monthly_grant_usd") or 0.0))
    start_d = _parse_iso_date(str(accrual_cfg.get("start_date") or "")) or today
    grant_day = max(1, min(28, int(accrual_cfg.get("grant_day_of_month") or min(28, start_d.day))))
    expiry_months = max(1, min(36, int(accrual_cfg.get("expiry_months") or 12)))
    max_stacked = max(1, min(36, int(accrual_cfg.get("max_stacked_months") or expiry_months)))

    out: Dict[str, Any] = {
        "enabled": enabled,
        "label": label,
        "monthly_grant_usd": round(monthly_usd, 2),
        "start_date": start_d.isoformat(),
        "grant_day_of_month": grant_day,
        "expiry_months": expiry_months,
        "max_stacked_months": max_stacked,
        "active_tranches_count": 0,
        "accrued_active_usd": 0.0,
        "next_grant_date": "",
        "days_until_next_grant": None,
        "next_expiry_date": "",
        "tranches": [],
    }
    if not enabled or monthly_usd <= 0:
        return out

    # Generate all monthly grant dates from start_d up to today (plus next upcoming grant date)
    tranches: List[Dict[str, Any]] = []
    cur = start_d
    step = 0
    while cur <= today and step < 120:
        exp = _add_months(cur, expiry_months, preferred_day=grant_day)
        if exp > today:
            tranches.append({
                "granted_on": cur.isoformat(),
                "expires_on": exp.isoformat(),
                "amount_usd": round(monthly_usd, 2),
            })
        step += 1
        cur = _add_months(start_d, step, preferred_day=grant_day)

    if len(tranches) > max_stacked:
        tranches = tranches[-max_stacked:]

    next_grant = cur if cur > today else _add_months(start_d, step + 1, preferred_day=grant_day)
    out["active_tranches_count"] = len(tranches)
    out["accrued_active_usd"] = round(len(tranches) * monthly_usd, 2)
    out["next_grant_date"] = next_grant.isoformat()
    out["days_until_next_grant"] = max(0, (next_grant - today).days)
    out["next_expiry_date"] = tranches[0]["expires_on"] if tranches else ""
    out["tranches"] = tranches
    return out


# ---------------------------------------------------------------------------
# 90-Day "Use-It-or-Lose-It" Colab CU Expiration Radar & Surplus Budget Feed
# ---------------------------------------------------------------------------

def _most_recent_grant_date(today: dt.date, grant_day: int) -> dt.date:
    day = max(1, min(28, int(grant_day)))
    this_month_last = calendar.monthrange(today.year, today.month)[1]
    cand = dt.date(today.year, today.month, min(day, this_month_last))
    if cand <= today:
        return cand
    return _add_months(cand, -1, preferred_day=day)


def compute_colab_expiry_radar(
    colab_by_slot: Dict[str, Dict[str, Any]],
    credits_cfg: Dict[str, Any],
    *,
    today: Optional[dt.date] = None,
) -> Dict[str, Any]:
    """Model 90-day oldest-first Colab CU rollover per Ultra slot (U1/U2/U3).

    Allocates each slot's verified CU balance newest-tranche-first (because Google
    draws oldest CUs first) to identify exact tranches expiring within 21d / 30d / 45d
    and recommend which Ultra pool to burn first.
    """
    today = today or dt.datetime.now(dt.timezone.utc).date()
    c_cfg = credits_cfg.get("colab") or {}
    default_grant = float(c_cfg.get("monthly_cu_grant") or 2500.0)
    rollover_days = max(30, min(365, int(c_cfg.get("cu_rollover_days") or 90)))
    gpu_rates = copy.deepcopy(DEFAULT_GPU_CU_RATES)
    for k, v in (c_cfg.get("gpu_rates_cu_hr") or {}).items():
        try:
            gpu_rates[str(k)] = float(v)
        except Exception:
            pass

    default_days = {"primary": 23, "secondary": 15, "tertiary": 16}
    sched_cfg = c_cfg.get("slot_schedules") if isinstance(c_cfg.get("slot_schedules"), dict) else {}

    per_slot: Dict[str, Dict[str, Any]] = {}
    tot_exp_21 = 0.0
    tot_exp_30 = 0.0
    tot_exp_45 = 0.0
    tot_monthly_grant = 0.0
    next_exp_candidates: List[Tuple[int, float, str, str, str]] = []  # (days_left, -cu, slot, badge, date_iso)

    for sk in ("primary", "secondary", "tertiary"):
        sdata = colab_by_slot.get(sk)
        if not sdata:
            continue
        sc = sched_cfg.get(sk) if isinstance(sched_cfg.get(sk), dict) else {}
        grant_day = max(1, min(28, int(sc.get("grant_day") or default_days.get(sk, 15))))
        slot_grant = float(sc.get("monthly_cu_grant") or sdata.get("monthly_cu_grant") or default_grant)
        tot_monthly_grant += slot_grant
        badge = str(sdata.get("badge") or {"primary": "U1", "secondary": "U2", "tertiary": "U3"}.get(sk, sk.upper()[:3]))
        bal = sdata.get("balance_cu")
        bal_f = max(0.0, float(bal)) if bal is not None else 0.0

        latest_grant = _most_recent_grant_date(today, grant_day)
        next_grant = _add_months(latest_grant, 1, preferred_day=grant_day)
        days_to_next_grant = max(0, (next_grant - today).days)

        # Allocate verified balance newest-first across the 4 most recent grant dates
        tranches: List[Dict[str, Any]] = []
        rem = bal_f
        for back_m in range(4):
            if rem <= 0.01:
                break
            g_dt = _add_months(latest_grant, -back_m, preferred_day=grant_day)
            exp_dt = g_dt + dt.timedelta(days=rollover_days)
            if exp_dt <= today:
                continue
            alloc = min(rem, slot_grant) if back_m < 3 else rem
            rem = max(0.0, rem - alloc)
            d_left = max(0, (exp_dt - today).days)
            tranches.append({
                "granted_on": g_dt.isoformat(),
                "expires_on": exp_dt.isoformat(),
                "days_left": d_left,
                "remaining_cu": round(alloc, 2),
            })

        # Sort oldest-expiring first for human display
        tranches.sort(key=lambda t: t["expires_on"])
        exp_21 = round(sum(t["remaining_cu"] for t in tranches if t["days_left"] <= 21), 2)
        exp_30 = round(sum(t["remaining_cu"] for t in tranches if t["days_left"] <= 30), 2)
        exp_45 = round(sum(t["remaining_cu"] for t in tranches if t["days_left"] <= 45), 2)
        tot_exp_21 += exp_21
        tot_exp_30 += exp_30
        tot_exp_45 += exp_45

        earliest = tranches[0] if tranches else None
        if earliest and earliest["remaining_cu"] > 0:
            next_exp_candidates.append(
                (earliest["days_left"], -earliest["remaining_cu"], sk, badge, earliest["expires_on"])
            )

        per_slot[sk] = {
            "slot": sk,
            "badge": badge,
            "authenticated": bool(sdata.get("authenticated")),
            "balance_cu": round(bal_f, 2) if bal is not None else None,
            "monthly_cu_grant": round(slot_grant, 1),
            "grant_day": grant_day,
            "next_grant_date": next_grant.isoformat(),
            "days_until_next_grant": days_to_next_grant,
            "expiring_21d_cu": exp_21,
            "expiring_30d_cu": exp_30,
            "expiring_45d_cu": exp_45,
            "next_expiry_date": earliest["expires_on"] if earliest else "",
            "days_until_next_expiry": earliest["days_left"] if earliest else None,
            "next_expiry_cu": earliest["remaining_cu"] if earliest else 0.0,
            "tranches": tranches,
        }

    next_exp_candidates.sort()
    if next_exp_candidates:
        d_left, neg_cu, rec_slot, rec_badge, next_exp_date = next_exp_candidates[0]
        next_exp_cu = round(-neg_cu, 2)
    else:
        d_left, rec_slot, rec_badge, next_exp_date, next_exp_cu = None, "primary", "U1", "", 0.0

    def _equiv_hours(cu_val: float) -> Dict[str, float]:
        return {
            "g4_hours": round(cu_val / float(gpu_rates.get("G4") or 10.05), 1),
            "h100_hours": round(cu_val / float(gpu_rates.get("H100") or 14.50), 1),
            "a100_hours": round(cu_val / float(gpu_rates.get("A100") or 11.77), 1),
            "l4_hours": round(cu_val / float(gpu_rates.get("L4") or 2.33), 1),
        }

    daily_sustainable = round((tot_monthly_grant or (3 * default_grant)) / 30.0, 1)
    urgency = "high" if tot_exp_21 > 0 else ("medium" if tot_exp_30 > 0 else ("upcoming" if tot_exp_45 > 0 else "healthy"))
    return {
        "as_of": today.isoformat(),
        "rollover_days": rollover_days,
        "urgency": urgency,
        "daily_sustainable_cu": daily_sustainable,
        "daily_sustainable_gpu_hours": _equiv_hours(daily_sustainable),
        "expiring_21d_cu": round(tot_exp_21, 2),
        "expiring_30d_cu": round(tot_exp_30, 2),
        "expiring_45d_cu": round(tot_exp_45, 2),
        "next_expiry_slot": rec_slot,
        "next_expiry_badge": rec_badge,
        "next_expiry_date": next_exp_date,
        "days_until_next_expiry": d_left,
        "next_expiry_cu": next_exp_cu,
        "recommended_burn_slot": rec_slot,
        "recommended_burn_badge": rec_badge,
        "recommended_cli_flag": f"--slot {rec_badge.lower()}",
        "expiring_30d_gpu_hours": _equiv_hours(tot_exp_30),
        "next_expiry_gpu_hours": _equiv_hours(next_exp_cu),
        "by_slot": per_slot,
    }


def write_surplus_budget_file(
    treasury: Dict[str, Any],
    colab_info: Dict[str, Any],
    *,
    watchdog: Optional[Dict[str, Any]] = None,
    target_path: Optional[Path] = None,
) -> Optional[Path]:
    """Emit zero-PII machine-readable surplus budget feed (~/.config/bitflux/surplus_budget.json)
    for autonomous compute consumers (PhysProof Forge, Example Project, etc.).
    """
    dst = target_path or SURPLUS_BUDGET_FILE
    try:
        c_tr = treasury.get("colab") or {}
        radar = c_tr.get("expiry_radar") or {}
        by_slot_tr = c_tr.get("by_slot") or {}
        by_slot_rad = radar.get("by_slot") or {}

        pools_clean: Dict[str, Any] = {}
        idle_badges: List[str] = []
        for sk in ("primary", "secondary", "tertiary"):
            st = by_slot_tr.get(sk)
            if not st:
                continue
            badge = str(st.get("badge") or {"primary": "U1", "secondary": "U2", "tertiary": "U3"}[sk])
            active_cnt = int(st.get("active_sessions_count") or 0)
            if st.get("authenticated") and active_cnt == 0:
                idle_badges.append(badge)
            sr = by_slot_rad.get(sk) or {}
            pools_clean[badge] = {
                "slot": sk,
                "badge": badge,
                "authenticated": bool(st.get("authenticated")),
                "balance_cu": st.get("balance_cu"),
                "monthly_cu_grant": st.get("monthly_cu_grant"),
                "active_vms": active_cnt,
                "live_burn_cu_hr": st.get("live_burn_cu_hr", 0.0),
                "ready_for_gpu": bool(st.get("authenticated") and active_cnt == 0),
                "expiring_30d_cu": sr.get("expiring_30d_cu", 0.0),
                "next_expiry_date": sr.get("next_expiry_date", ""),
                "days_until_next_expiry": sr.get("days_until_next_expiry"),
                "next_expiry_cu": sr.get("next_expiry_cu", 0.0),
                "next_grant_date": sr.get("next_grant_date", ""),
                "days_until_next_grant": sr.get("days_until_next_grant"),
            }

        # Zero-PII GCP prepaid/monthly & free-trial credit expiry radar (no emails/billing IDs/projects).
        g_tr = treasury.get("gcloud") or {}
        g_by_slot = g_tr.get("by_slot") or {}
        g_pools: Dict[str, Any] = {}
        g_total_rem = 0.0
        for sk in ("primary", "secondary", "tertiary"):
            gst = g_by_slot.get(sk)
            if not gst:
                continue
            badge = str(gst.get("badge") or {"primary": "U1", "secondary": "U2", "tertiary": "U3"}[sk])
            rem = float(gst.get("remaining_usd") or 0.0)
            g_total_rem += max(0.0, rem)
            g_pools[badge] = {
                "badge": badge,
                "remaining_usd": round(rem, 2),
                "running_vms": int(gst.get("running_vms_count") or 0),
                "live_vm_burn_usd_hr": float(gst.get("live_vm_burn_usd_hr") or 0.0),
            }
        if g_total_rem <= 0.0 and g_tr.get("remaining_usd") is not None:
            g_total_rem = max(0.0, float(g_tr.get("remaining_usd") or 0.0))

        today_d = dt.datetime.now(dt.timezone.utc).date()
        exp90_usd = 0.0
        soonest_gcp: Optional[Tuple[int, str, float, str]] = None
        cv_credits = ((g_tr.get("console_verified") or {}).get("credits") or [])
        for cred in cv_credits:
            if not isinstance(cred, dict):
                continue
            rem_c = float(cred.get("remaining_usd") or 0.0)
            exp_s = str(cred.get("expires_at") or "").strip()[:10]
            if rem_c <= 0.0 or not exp_s:
                continue
            try:
                exp_d = dt.date.fromisoformat(exp_s)
            except ValueError:
                continue
            days_left = (exp_d - today_d).days
            if days_left < 0:
                continue
            if days_left <= 90:
                exp90_usd += rem_c
            cname = str(cred.get("name") or "").strip().upper()
            cbadge = "U2" if cname.startswith("U2") else ("U3" if cname.startswith("U3") else "U1")
            cand = (days_left, exp_s, round(rem_c, 2), cbadge)
            if soonest_gcp is None or cand[0] < soonest_gcp[0]:
                soonest_gcp = cand

        rec_spot = ""
        if (g_pools.get("U2") or {}).get("remaining_usd", 0.0) >= 10.0:
            rec_spot = "ultra-secondary"
        elif (g_pools.get("U3") or {}).get("remaining_usd", 0.0) >= 10.0:
            rec_spot = "ultra-tertiary"

        gcp_clean: Dict[str, Any] = {
            "total_remaining_usd": round(g_total_rem, 2),
            "expiring_90d_usd": round(exp90_usd, 2),
            "next_expiry_badge": soonest_gcp[3] if soonest_gcp else "",
            "next_expiry_date": soonest_gcp[1] if soonest_gcp else "",
            "days_until_next_expiry": soonest_gcp[0] if soonest_gcp else None,
            "next_expiry_usd": soonest_gcp[2] if soonest_gcp else 0.0,
            "recommended_spot_config": rec_spot,
            "pools": g_pools,
        }

        payload = {
            "schema_version": 1,
            "generated_at": utc_now_iso(),
            "zero_pii": True,
            "total_balance_cu": c_tr.get("balance_cu"),
            "total_equiv_usd": c_tr.get("equiv_usd"),
            "total_monthly_cu_grant": c_tr.get("total_monthly_cu_grant"),
            "live_pools_count": len(c_tr.get("authenticated_slots") or []),
            "total_pools_configured": c_tr.get("total_slots_configured", 3),
            "live_burn_cu_hr": c_tr.get("live_burn_cu_hr", 0.0),
            "daily_sustainable_cu": radar.get("daily_sustainable_cu", 250.0),
            "daily_sustainable_gpu_hours": radar.get("daily_sustainable_gpu_hours") or {},
            "urgency": radar.get("urgency", "healthy"),
            "expiring_21d_cu": radar.get("expiring_21d_cu", 0.0),
            "expiring_30d_cu": radar.get("expiring_30d_cu", 0.0),
            "expiring_45d_cu": radar.get("expiring_45d_cu", 0.0),
            "next_expiry_badge": radar.get("next_expiry_badge", "U1"),
            "next_expiry_date": radar.get("next_expiry_date", ""),
            "days_until_next_expiry": radar.get("days_until_next_expiry"),
            "next_expiry_cu": radar.get("next_expiry_cu", 0.0),
            "next_expiry_gpu_hours": radar.get("next_expiry_gpu_hours") or {},
            "recommended_burn_slot": radar.get("recommended_burn_slot", "primary"),
            "recommended_burn_badge": radar.get("recommended_burn_badge", "U1"),
            "recommended_cli_flag": radar.get("recommended_cli_flag", "--slot auto"),
            "idle_pools_ready_for_parallel_gpu": idle_badges,
            "active_idle_gpu_alerts": len((watchdog or {}).get("alerts") or []),
            "pools": pools_clean,
            "gcp_credits": gcp_clean,
        }
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f"{dst.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, dst)
        return dst
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Idle-GPU Orphan Watchdog (Protects G4/H100/A100/L4/TPU CUs; Ignores CPU VMs)
# ---------------------------------------------------------------------------

def _parse_iso_ts(text: str) -> Optional[float]:
    s = (text or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.timestamp()
    except Exception:
        return None


def _maybe_notify_idle_gpu_hud(alert: Dict[str, Any]) -> None:
    """Flash throttled non-activating Agent HUD warning for an idle high-burn GPU VM."""
    key = f"{alert.get('account_badge','U1')}::{alert.get('session','')}"
    now_m = time.monotonic()
    if (now_m - _WATCHDOG_HUD_SENT.get(key, 0.0)) < 1200.0:
        return
    title = f"Idle {alert.get('hardware','GPU')} VM: {alert.get('session','')} [{alert.get('account_badge','U1')}]"
    msg = f"Idle {alert.get('idle_minutes', 0):.0f}m @ {alert.get('est_cu_hr', 0):.2f} CU/hr — stop in Bitflux to save CUs"
    if IS_WINDOWS:
        hud_script = HOME / ".gemini" / "config" / "plugins" / "windows-bridge" / "scripts" / "agent_hud.py"
        if not hud_script.is_file():
            return
        _WATCHDOG_HUD_SENT[key] = now_m
        try:
            py = shutil.which("python") or sys.executable
            subprocess.Popen(
                [py, str(hud_script), "--title", title, "--message", msg, "--duration", "5.0", "--tone", "warn"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:
            pass
    elif sys.platform.startswith("linux") and shutil.which("notify-send"):
        _WATCHDOG_HUD_SENT[key] = now_m
        try:
            subprocess.Popen(
                ["notify-send", "-a", "Bitflux", "-u", "normal", title, msg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def evaluate_idle_gpu_watchdog(
    sessions: List[Dict[str, Any]],
    runs: List[Dict[str, Any]],
    active_procs: List[Dict[str, Any]],
    credits_cfg: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
    notify: bool = True,
    allow_auto_stop: bool = False,
) -> Dict[str, Any]:
    """Flag high-burn GPU/TPU sessions idle >= warn_min while ignoring low-burn CPU High-RAM builds."""
    c_cfg = credits_cfg.get("colab") or {}
    warn_min = max(5, int(c_cfg.get("idle_gpu_warn_min") or 30))
    auto_stop_min = max(0, int(c_cfg.get("auto_stop_idle_gpu_min") or 0))
    now_epoch = float(now_ts if now_ts is not None else time.time())

    gpu_hw_set = {"G4", "H100", "A100", "L4", "T4", "V6E1", "V5E1"}
    proc_cmds = [str(p.get("command") or "").lower() for p in (active_procs or [])]

    alerts: List[Dict[str, Any]] = []
    monitored_gpu_count = 0
    ignored_cpu_count = 0

    for s in sessions or []:
        hw = str(s.get("hardware") or "").upper()
        variant = str(s.get("variant") or "").upper()
        est_cu_hr = float(s.get("est_cu_hr") or 0.0)
        is_gpu_or_tpu = (variant in ("GPU", "TPU")) or (hw in gpu_hw_set) or (est_cu_hr >= 1.5)
        if not is_gpu_or_tpu:
            ignored_cpu_count += 1
            continue

        monitored_gpu_count += 1
        sname = str(s.get("name") or s.get("endpoint") or "").strip()
        sname_low = sname.lower()

        # Active local/peer runner PID => zero idle time
        if sname_low and any(sname_low in cmd for cmd in proc_cmds):
            continue

        activity_ts: List[float] = []
        ts_exec = _parse_iso_ts(str(s.get("last_exec_at") or ""))
        if ts_exec:
            activity_ts.append(ts_exec)

        for r in runs or []:
            if str(r.get("session") or "").lower() == sname_low:
                if r.get("pid"):
                    activity_ts.append(now_epoch)
                r_ts = _parse_iso_ts(str(r.get("updated_at") or ""))
                if r_ts:
                    activity_ts.append(r_ts)

        hist_f = COLAB_HISTORY_DIR / f"{sname}.jsonl"
        if hist_f.is_file():
            try:
                activity_ts.append(hist_f.stat().st_mtime)
            except Exception:
                pass

        if not activity_ts:
            continue
        last_act = max(activity_ts)
        idle_min = max(0.0, (now_epoch - last_act) / 60.0)
        if idle_min < float(warn_min):
            continue

        severity = "critical" if (idle_min >= max(60.0, warn_min * 2.0) or est_cu_hr >= 10.0) else "warning"
        alert: Dict[str, Any] = {
            "session": sname,
            "endpoint": str(s.get("endpoint") or ""),
            "hardware": str(s.get("hardware") or "GPU"),
            "account_slot": str(s.get("account_slot") or "primary"),
            "account_badge": str(s.get("account_badge") or "U1"),
            "host": str(s.get("host") or self_host()),
            "config_path": str(s.get("config_path") or ""),
            "est_cu_hr": round(est_cu_hr, 2),
            "est_usd_hr": round(float(s.get("est_usd_hr") or est_cu_hr * 0.10), 2),
            "idle_minutes": round(idle_min, 1),
            "wasted_cu_est": round((idle_min / 60.0) * est_cu_hr, 2),
            "last_activity_at": iso_from_ts(last_act),
            "severity": severity,
            "auto_stopped": False,
        }
        if allow_auto_stop and auto_stop_min > 0 and idle_min >= float(auto_stop_min):
            stop_res = stop_colab_session(
                sname,
                host=alert["host"],
                config_path=alert["config_path"],
                slot=alert["account_slot"],
            )
            alert["auto_stopped"] = bool(stop_res.get("ok"))
        if notify and not alert["auto_stopped"]:
            _maybe_notify_idle_gpu_hud(alert)
        alerts.append(alert)

    return {
        "warn_threshold_min": warn_min,
        "auto_stop_threshold_min": auto_stop_min,
        "monitored_gpu_sessions": monitored_gpu_count,
        "ignored_cpu_sessions": ignored_cpu_count,
        "alerts": alerts,
        "has_alerts": len(alerts) > 0,
        "total_idle_burn_cu_hr": round(sum(float(a.get("est_cu_hr") or 0.0) for a in alerts), 2),
        "checked_at": utc_now_iso(),
    }


# ---------------------------------------------------------------------------
# Unified Combined Credit Treasury (Colab CUs + GCloud Credits)
# ---------------------------------------------------------------------------

def compute_treasury(
    colab_info: Dict[str, Any],
    gcloud_info: Dict[str, Any],
    credits_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    c_cfg = credits_cfg.get("colab") or {}
    g_cfg = credits_cfg.get("gcloud") or {}

    cu_usd_rate = float(c_cfg.get("cu_usd_rate") or 0.10)
    monthly_cu_grant = float(c_cfg.get("monthly_cu_grant") or 2500.0)
    gpu_rates = copy.deepcopy(DEFAULT_GPU_CU_RATES)
    for k, v in (c_cfg.get("gpu_rates_cu_hr") or {}).items():
        try:
            gpu_rates[str(k)] = float(v)
        except Exception:
            pass

    bal_cu = colab_info.get("balance_cu")
    bal_cu_f = float(bal_cu) if bal_cu is not None else 0.0
    rate_cu_hr = float(colab_info.get("usage_rate_cu_hr") or 0.0)

    colab_equiv_usd = round(bal_cu_f * cu_usd_rate, 2)
    colab_burn_usd_hr = round(rate_cu_hr * cu_usd_rate, 3)
    colab_runway_at_current_hr = round(bal_cu_f / rate_cu_hr, 1) if rate_cu_hr > 0 else None

    # Auto-accrual + BigQuery Billing Export + Console-Verified Credit integration
    today = dt.datetime.now(dt.timezone.utc).date()
    accrual = compute_auto_accrual(g_cfg.get("auto_accrual") or {}, today=today)
    bq = gcloud_info.get("bigquery_billing") or {"enabled": bool((g_cfg.get("bigquery_billing") or {}).get("enabled")), "status": "disabled"}
    cv = g_cfg.get("console_verified") or {}
    cv_verified_at = str(cv.get("verified_at") or "").strip()
    cv_credits = cv.get("credits") if isinstance(cv.get("credits"), list) else []
    cv_total_rem = cv.get("total_remaining_usd")

    g_monthly_static = float(g_cfg.get("monthly_ai_ultra_credit_usd") or 0.0)
    g_promo = float(g_cfg.get("promo_trial_credit_usd") or 0.0)
    g_manual_spend = float(g_cfg.get("manual_mtd_spend_usd") or 0.0)

    bq_live = bq.get("status") == "live"
    bq_spend = float(bq.get("total_promo_credits_used_usd") or 0.0)
    if bq_live and bq_spend == 0.0 and float(bq.get("mtd_gross_usd") or 0.0) > 0.0:
        bq_spend = float(bq.get("mtd_gross_usd") or 0.0)

    # Determine authoritative credit pool, spend, and transparent formula
    sources: List[str] = []
    if cv_verified_at and (cv_total_rem is not None or cv_credits):
        # Sum unexpired console-verified credits + any new monthly tranches granted AFTER verified_at
        ver_date = _parse_iso_date(cv_verified_at) or today
        if cv_credits:
            base_verified = 0.0
            for item in cv_credits:
                exp_d = _parse_iso_date(str(item.get("expires_at") or ""))
                if exp_d and exp_d <= today:
                    continue
                base_verified += max(0.0, float(item.get("remaining_usd") or 0.0))
        else:
            base_verified = max(0.0, float(cv_total_rem or 0.0))

        post_verify_accrued = 0.0
        if accrual["enabled"]:
            for tr in accrual["tranches"]:
                td = _parse_iso_date(tr["granted_on"])
                if td and td > ver_date:
                    post_verify_accrued += float(tr["amount_usd"] or 0.0)
            sources.append("auto_accrual")

        sources.insert(0, "console_verified")
        effective_spend = bq_spend if bq_live else g_manual_spend
        if bq_live:
            sources.append("bigquery_live")
        g_total_granted = round(base_verified + post_verify_accrued + g_promo, 2)
        g_remaining_usd = round(max(0.0, g_total_granted - effective_spend), 2)
        formula = (
            f"Console verified (${base_verified:.2f} on {ver_date.isoformat()})"
            + (f" + ${post_verify_accrued:.2f} new monthly accrual" if post_verify_accrued > 0 else "")
            + (f" + ${g_promo:.2f} promo" if g_promo > 0 else "")
            + (f" - ${effective_spend:.2f} {'BigQuery live' if bq_live else 'tracked'} spend" if effective_spend > 0 else "")
        )
    else:
        recurring_pool = accrual["accrued_active_usd"] if accrual["enabled"] else g_monthly_static
        if accrual["enabled"]:
            sources.append("auto_accrual")
        elif g_monthly_static > 0 or g_promo > 0:
            sources.append("configured_ledger")
        effective_spend = bq_spend if bq_live else g_manual_spend
        if bq_live:
            sources.append("bigquery_live")
        g_total_granted = round(recurring_pool + g_promo, 2)
        g_remaining_usd = round(max(0.0, g_total_granted - effective_spend), 2)
        formula = (
            (f"Auto-accrued {accrual['active_tranches_count']}x ${accrual['monthly_grant_usd']:.0f}" if accrual["enabled"] else f"Monthly ${g_monthly_static:.2f}")
            + (f" + Promo ${g_promo:.2f}" if g_promo > 0 else "")
            + f" - ${effective_spend:.2f} {'BigQuery live' if bq_live else 'MTD'} spend"
        )

    if gcloud_info.get("authenticated"):
        sources.append("live_vms")
    source_tag = "+".join(sources) if sources else "unconfigured"

    g_live_burn_usd_hr = float(gcloud_info.get("live_vm_burn_usd_hr") or 0.0)
    g_runway_hr = round(g_remaining_usd / g_live_burn_usd_hr, 1) if (g_live_burn_usd_hr > 0 and g_remaining_usd > 0) else None

    combined_total_usd = round(colab_equiv_usd + g_remaining_usd, 2)
    combined_burn_usd_hr = round(colab_burn_usd_hr + g_live_burn_usd_hr, 3)
    combined_runway_hr = round(combined_total_usd / combined_burn_usd_hr, 1) if combined_burn_usd_hr > 0 else None

    # Per-GPU runway breakdown (combined verified balance across all authenticated Ultra slots)
    runway_by_gpu: List[Dict[str, Any]] = []
    order = ["G4", "L4", "A100", "H100", "T4", "V6E1", "CPU"]
    eligible = set(x.upper() for x in (colab_info.get("eligible_gpus") or []) + (colab_info.get("eligible_tpus") or []))
    for key in order:
        cu_hr = float(gpu_rates.get(key) or DEFAULT_GPU_CU_RATES.get(key, 1.0))
        hrs = round(bal_cu_f / cu_hr, 1) if cu_hr > 0 else 0.0
        runway_by_gpu.append({
            "key": key,
            "label": GPU_DISPLAY_LABELS.get(key, key),
            "cu_hr": round(cu_hr, 2),
            "usd_hr": round(cu_hr * cu_usd_rate, 2),
            "hours_remaining": hrs,
            "eligible": (key == "CPU") or (not eligible) or (key in eligible),
        })

    # Per-slot Colab breakdown (U1 / U2 / U3)
    colab_by_slot_out: Dict[str, Dict[str, Any]] = {}
    raw_colab_slots = colab_info.get("by_slot") if isinstance(colab_info.get("by_slot"), dict) else {}
    for sk, sdata in raw_colab_slots.items():
        s_bal = sdata.get("balance_cu")
        s_bal_f = float(s_bal) if s_bal is not None else 0.0
        s_rate = float(sdata.get("usage_rate_cu_hr") or 0.0)
        s_elig = set(x.upper() for x in (sdata.get("eligible_gpus") or []) + (sdata.get("eligible_tpus") or []))
        s_runway = []
        for gk in ("G4", "H100", "A100", "L4", "T4", "V6E1", "CPU"):
            g_rate = float(gpu_rates.get(gk) or DEFAULT_GPU_CU_RATES.get(gk, 1.0))
            s_runway.append({
                "key": gk,
                "label": GPU_DISPLAY_LABELS.get(gk, gk),
                "cu_hr": round(g_rate, 2),
                "hours_remaining": round(s_bal_f / g_rate, 1) if (s_bal is not None and g_rate > 0) else None,
                "eligible": (gk == "CPU") or (not s_elig) or (gk in s_elig),
            })
        colab_by_slot_out[sk] = {
            "slot": sk,
            "badge": sdata.get("badge") or sk.upper()[:3],
            "label": sdata.get("label") or sk.title(),
            "email": sdata.get("email") or "",
            "authenticated": bool(sdata.get("authenticated")),
            "auth_mode": sdata.get("auth_mode") or "unlinked",
            "source": sdata.get("source") or "needs_colab_auth",
            "balance_cu": s_bal,
            "equiv_usd": round(s_bal_f * cu_usd_rate, 2) if s_bal is not None else None,
            "monthly_cu_grant": float(sdata.get("monthly_cu_grant") or monthly_cu_grant),
            "live_burn_cu_hr": round(s_rate, 2),
            "live_burn_usd_hr": round(s_rate * cu_usd_rate, 3),
            "active_sessions_count": len(sdata.get("sessions") or []),
            "eligible_gpus": sdata.get("eligible_gpus") or [],
            "eligible_tpus": sdata.get("eligible_tpus") or [],
            "runway_by_gpu": s_runway,
            "error": sdata.get("error") or "",
        }

    total_slots_cfg = max(1, int(colab_info.get("total_slots_configured") or len(colab_by_slot_out) or 1))
    total_monthly_cu_grant = round(total_slots_cfg * monthly_cu_grant, 1)
    auth_colab_slots = list(colab_info.get("authenticated_slots") or [])
    pending_colab_slots = list(colab_info.get("pending_auth_slots") or [])
    expiry_radar = compute_colab_expiry_radar(colab_by_slot_out, credits_cfg, today=today)

    # Per-slot GCloud credit pool breakdown & multi-slot ledger aggregation (U1 / U2 / U3)
    slot_ledgers_cfg = g_cfg.get("slot_ledgers") if isinstance(g_cfg.get("slot_ledgers"), dict) else {}
    gcloud_by_slot_out: Dict[str, Dict[str, Any]] = {}
    raw_gc_slots = gcloud_info.get("by_slot") if isinstance(gcloud_info.get("by_slot"), dict) else {}
    claimed_gc_slots = 0
    claimable_gc_slots = 0
    extra_slots_rem = 0.0
    extra_slots_granted = 0.0
    extra_slots_spend = 0.0
    extra_cv_credits: List[Dict[str, Any]] = []
    extra_formula_parts: List[str] = []

    def _eval_extra_slot_ledger(sl_cfg: Dict[str, Any], slot_bq: Optional[Dict[str, Any]] = None) -> Tuple[float, float, float, List[Dict[str, Any]]]:
        sl_acc = compute_auto_accrual(sl_cfg.get("auto_accrual") or {}, today=today)
        sl_cv = sl_cfg.get("console_verified") or {}
        sl_cv_at = str(sl_cv.get("verified_at") or "").strip()
        sl_cv_items = sl_cv.get("credits") if isinstance(sl_cv.get("credits"), list) else []
        sl_cv_rem = sl_cv.get("total_remaining_usd")
        sl_promo = max(0.0, float(sl_cfg.get("promo_trial_credit_usd") or 0.0))
        sl_spend = max(0.0, float(sl_cfg.get("manual_mtd_spend_usd") or 0.0))
        if isinstance(slot_bq, dict) and slot_bq.get("status") == "live":
            bq_used = float(slot_bq.get("total_promo_credits_used_usd") or 0.0)
            if bq_used == 0.0 and float(slot_bq.get("mtd_gross_usd") or 0.0) > 0.0:
                bq_used = float(slot_bq.get("mtd_gross_usd") or 0.0)
            sl_spend = max(0.0, bq_used)
        if sl_cv_at and (sl_cv_rem is not None or sl_cv_items):
            v_dt = _parse_iso_date(sl_cv_at) or today
            if sl_cv_items:
                base_v = sum(
                    max(0.0, float(it.get("remaining_usd") or 0.0))
                    for it in sl_cv_items
                    if not (_parse_iso_date(str(it.get("expires_at") or "")) and _parse_iso_date(str(it.get("expires_at") or "")) <= today)  # type: ignore[operator]
                )
            else:
                base_v = max(0.0, float(sl_cv_rem or 0.0))
            post_v = 0.0
            if sl_acc["enabled"]:
                for tr_i in sl_acc["tranches"]:
                    td = _parse_iso_date(tr_i["granted_on"])
                    if td and td > v_dt:
                        post_v += float(tr_i["amount_usd"] or 0.0)
            granted = round(base_v + post_v + sl_promo, 2)
        else:
            rec_p = sl_acc["accrued_active_usd"] if sl_acc["enabled"] else max(0.0, float(sl_cfg.get("monthly_ai_ultra_credit_usd") or 0.0))
            granted = round(rec_p + sl_promo, 2)
        rem = round(max(0.0, granted - sl_spend), 2)
        return rem, granted, round(sl_spend, 2), sl_cv_items

    for sk, gdata in raw_gc_slots.items():
        st = str(gdata.get("credit_claim_status") or "needs_gcloud_login")
        is_primary_ledger = (sk == "primary")
        sl_cfg = slot_ledgers_cfg.get(sk) if isinstance(slot_ledgers_cfg.get(sk), dict) else None
        if is_primary_ledger:
            if bq_live or g_remaining_usd > 0 or g_total_granted > 0:
                st = "active_billing"
            slot_rem = g_remaining_usd
            slot_granted = g_total_granted
            slot_spend = round(effective_spend, 2)
        elif sl_cfg:
            slot_bq = ((gcloud_info.get("bigquery_billing_by_slot") or {}).get(sk)) if isinstance(gcloud_info.get("bigquery_billing_by_slot"), dict) else None
            slot_rem, slot_granted, slot_spend, sl_items = _eval_extra_slot_ledger(sl_cfg, slot_bq)
            if slot_rem > 0 or slot_granted > 0 or int(gdata.get("open_billing_accounts_count") or 0) > 0:
                st = "active_billing"
            extra_slots_rem += slot_rem
            extra_slots_granted += slot_granted
            extra_slots_spend += slot_spend
            extra_cv_credits.extend(sl_items)
            if slot_rem > 0:
                extra_formula_parts.append(f"+ {gdata.get('badge') or sk.upper()} ${slot_rem:.2f}")
        else:
            slot_rem = 0.0
            slot_granted = 0.0
            slot_spend = 0.0
        if st == "active_billing":
            claimed_gc_slots += 1
        else:
            claimable_gc_slots += 1
        gcloud_by_slot_out[sk] = {
            "slot": sk,
            "badge": gdata.get("badge") or sk.upper()[:3],
            "label": gdata.get("label") or sk.title(),
            "config_name": gdata.get("config_name") or "",
            "is_active": bool(gdata.get("is_active")),
            "account": gdata.get("account") or "",
            "credentialed": bool(gdata.get("credentialed")),
            "project": gdata.get("project") or (str(sl_cfg.get("project_id") or "") if sl_cfg else ""),
            "projects": gdata.get("projects") or [],
            "billing_account_id": str(sl_cfg.get("billing_account_id") or "") if sl_cfg else "",
            "cache_bucket": str((sl_cfg.get("cache_bucket") if sl_cfg else g_cfg.get("cache_bucket")) or "") if (sl_cfg or is_primary_ledger) else "",
            "open_billing_accounts_count": int(gdata.get("open_billing_accounts_count") or 0),
            "credit_claim_status": st,
            "remaining_usd": slot_rem,
            "total_granted_usd": slot_granted,
            "effective_spend_usd": slot_spend,
            "potential_monthly_grant_usd": float(gdata.get("potential_monthly_grant_usd") or 100.0),
            "running_vms_count": int(gdata.get("running_vms_count") or 0),
            "live_vm_burn_usd_hr": float(gdata.get("live_vm_burn_usd_hr") or 0.0),
        }

    # Combine U1 + any verified U2/U3 slot ledgers into unified GCloud & Combined totals
    if extra_slots_granted > 0 or extra_slots_rem > 0:
        g_total_granted = round(g_total_granted + extra_slots_granted, 2)
        g_remaining_usd = round(g_remaining_usd + extra_slots_rem, 2)
        effective_spend = round(effective_spend + extra_slots_spend, 2)
        combined_total_usd = round(colab_equiv_usd + g_remaining_usd, 2)
        combined_runway_hr = round(combined_total_usd / combined_burn_usd_hr, 1) if combined_burn_usd_hr > 0 else None
        g_runway_hr = round(g_remaining_usd / g_live_burn_usd_hr, 1) if (g_live_burn_usd_hr > 0 and g_remaining_usd > 0) else None
        if extra_formula_parts:
            formula = f"U1 ({formula}) " + " ".join(extra_formula_parts)
        if extra_cv_credits:
            cv_credits = list(cv_credits) + extra_cv_credits

    potential_monthly_gcp_usd = round(max(1, len(gcloud_by_slot_out) or total_slots_cfg) * 100.0, 2)

    return {
        "currency": str(g_cfg.get("currency") or "USD"),
        "combined": {
            "total_usd_equiv": combined_total_usd,
            "live_burn_usd_hr": combined_burn_usd_hr,
            "runway_hours_at_current_burn": combined_runway_hr,
            "colab_share_pct": round((colab_equiv_usd / combined_total_usd) * 100.0, 1) if combined_total_usd > 0 else 100.0,
            "gcloud_share_pct": round((g_remaining_usd / combined_total_usd) * 100.0, 1) if combined_total_usd > 0 else 0.0,
        },
        "colab": {
            "plan_name": str(c_cfg.get("plan_name") or "Google AI Ultra"),
            "balance_cu": bal_cu,
            "monthly_cu_grant": monthly_cu_grant,
            "total_monthly_cu_grant": total_monthly_cu_grant,
            "total_slots_configured": total_slots_cfg,
            "authenticated_slots": auth_colab_slots,
            "pending_auth_slots": pending_colab_slots,
            "cu_usd_rate": cu_usd_rate,
            "equiv_usd": colab_equiv_usd,
            "live_burn_cu_hr": round(rate_cu_hr, 2),
            "live_burn_usd_hr": colab_burn_usd_hr,
            "runway_hours_at_current_burn": colab_runway_at_current_hr,
            "source": colab_info.get("source") or "unavailable",
            "account": colab_info.get("account") or "",
            "eligible_gpus": colab_info.get("eligible_gpus") or [],
            "eligible_tpus": colab_info.get("eligible_tpus") or [],
            "runway_by_gpu": runway_by_gpu,
            "by_slot": colab_by_slot_out,
            "expiry_radar": expiry_radar,
            "colab_log_health": colab_info.get("colab_log_health") or {},
        },
        "gcloud": {
            "monthly_ai_ultra_credit_usd": g_monthly_static,
            "promo_trial_credit_usd": g_promo,
            "total_granted_usd": g_total_granted,
            "manual_mtd_spend_usd": g_manual_spend,
            "effective_spend_usd": round(effective_spend, 2),
            "remaining_usd": g_remaining_usd,
            "live_vm_burn_usd_hr": g_live_burn_usd_hr,
            "runway_hours_at_current_burn": g_runway_hr,
            "configured": bool(g_total_granted > 0 or effective_spend > 0 or accrual["enabled"] or bq.get("enabled") or cv_verified_at),
            "authenticated": bool(gcloud_info.get("authenticated")),
            "account": gcloud_info.get("account") or "",
            "project": gcloud_info.get("project") or str(g_cfg.get("billing_project_id") or ""),
            "billing_console_url": str(g_cfg.get("billing_console_url") or "https://console.cloud.google.com/billing"),
            "notes": str(g_cfg.get("notes") or ""),
            "source": source_tag,
            "balance_formula": formula,
            "auto_accrual": accrual,
            "bigquery_billing": bq,
            "by_slot": gcloud_by_slot_out,
            "claimed_slots_count": claimed_gc_slots,
            "claimable_slots_count": claimable_gc_slots,
            "potential_tri_ultra_monthly_usd": potential_monthly_gcp_usd,
            "console_verified": {
                "verified_at": cv_verified_at,
                "account_id": str(cv.get("account_id") or ""),
                "total_remaining_usd": cv_total_rem,
                "credits": cv_credits,
            },
        },
    }


# ---------------------------------------------------------------------------
# Peer Mesh Silent Telemetry Aggregator
# ---------------------------------------------------------------------------

def _load_mesh_peers() -> Tuple[Dict[str, Any], str, str]:
    try:
        if not MESH_PEERS_FILE.exists():
            return {}, self_host(), ""
        cfg = json.loads(MESH_PEERS_FILE.read_text(encoding="utf-8"))
        token = os.environ.get("PEER_MESH_TOKEN", "").strip()
        if not token and MESH_TOKEN_FILE.exists():
            token = MESH_TOKEN_FILE.read_text(encoding="utf-8").strip()
        return cfg.get("peers") or {}, str(cfg.get("self") or self_host()), token
    except Exception:
        return {}, self_host(), ""


def _mesh_http(
    peer_meta: Dict[str, Any],
    token: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    timeout: int = 12,
    self_name: str = "",
    reason: str = "bitflux telemetry",
) -> Dict[str, Any]:
    url = str(peer_meta.get("url") or "").rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-Mesh-Client": "bitflux",
        "X-Mesh-Silent": "1",
        "X-Mesh-Reason": reason[:180],
    }
    if self_name:
        headers["X-Mesh-From"] = self_name
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = ssl.create_default_context() if url.startswith("https://") else None
    with _open_no_redirect(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _collect_claude(force: bool) -> Dict[str, Any]:
    if _ONE_SHOT and not force:
        cached = _shared_cache_get("claude_local", VERSION, ONE_SHOT_CACHE_TTL_SEC)
        if cached is not None:
            return cached
    info = claude_mod.collect_claude_local(force)
    if _ONE_SHOT:
        _shared_cache_set("claude_local", VERSION, info)
    return info


def collect_local_snapshot(force: bool = False, include_colab_api: bool = True) -> Dict[str, Any]:
    cache_key = "local_snapshot" if include_colab_api else "local_snapshot_light"
    if not force:
        cached = _cache_get(cache_key, 4.0)
        if cached is not None:
            return cached

    credits_cfg = load_credits_config()
    host = self_host()

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        f_procs = pool.submit(_detect_active_cloud_processes)
        f_gcloud = pool.submit(collect_gcloud_local, force, credits_cfg)
        f_colab = pool.submit(collect_colab_local, credits_cfg, force) if include_colab_api else None
        f_state = None if include_colab_api else pool.submit(_scan_colab_state_files, credits_cfg)
        f_claude = pool.submit(_collect_claude, force) if claude_mod is not None else None

        active_procs = f_procs.result()
        gcloud_info = f_gcloud.result()
        colab_info = f_colab.result() if f_colab else {
            "installed": bool(_find_colab_bin()),
            "endpoint_map": f_state.result() if f_state else {},
            "sessions": [],
        }
        try:
            claude_info = f_claude.result() if f_claude is not None else {}
        except Exception as exc:
            claude_info = {"ok": False, "error": redact(str(exc))[:180]}

    log_runs = _collect_log_runs_local(credits_cfg, active_procs)
    hist_runs, hist_events = _collect_colab_history_local(active_procs)
    custom_events = read_custom_events_local(limit=60)

    snap = {
        "ok": True,
        "host": host,
        "os": platform.system().lower(),
        "generated_at": utc_now_iso(),
        "colab": colab_info,
        "gcloud": gcloud_info,
        "claude": claude_info,
        "active_processes": active_procs,
        "log_runs": log_runs,
        "history_runs": hist_runs,
        "events": custom_events + hist_events,
    }
    return _cache_set(cache_key, snap)


def _peer_script_command(peer_meta: Dict[str, Any], extra_args: str) -> str:
    peer_os = (peer_meta.get("os") or "").lower()
    is_win_target = peer_os == "windows"
    default_py = "python" if is_win_target else ("/usr/bin/python3" if peer_os == "linux" else "/opt/homebrew/bin/python3")
    py = str(peer_meta.get("python") or default_py).strip()
    pdir = str(peer_meta.get("plugins_dir") or "").rstrip("/\\")
    if is_win_target:
        base_p = pdir if pdir else "$env:USERPROFILE\\.gemini\\config\\plugins"
        return (
            f'$s="{base_p}\\bitflux\\scripts\\cloud_hub_core.py"; '
            f'if (-not (Test-Path $s)) {{ $s="{base_p}\\colab-cloud-hub\\scripts\\cloud_hub_core.py" }}; '
            f'& "{py}" $s {extra_args}'
        )
    base_p = pdir if pdir else "$HOME/.gemini/config/plugins"
    return (
        f's="{base_p}/bitflux/scripts/cloud_hub_core.py"; '
        f'[ -f "$s" ] || s="{base_p}/colab-cloud-hub/scripts/cloud_hub_core.py"; '
        f'"{py}" "$s" {extra_args}'
    )


def _peer_quote(peer_meta: Dict[str, Any], value: str) -> str:
    """Quote one argument for the peer's shell, so that it stays plain text there."""
    if (peer_meta.get("os") or "").lower() == "windows":
        # PowerShell also ends a string at typographic single quotes
        return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", value) + "'"
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _is_peer_reachable(
    peer_name: str,
    peer_meta: Dict[str, Any],
    *,
    timeout: float = PEER_FAST_PROBE_TIMEOUT_SEC,
    force: bool = False,
) -> Tuple[bool, str]:
    """Fast-fail TCP reachability check with 60s sleeping-peer circuit breaker."""
    now_m = time.monotonic()
    if not force:
        cached = _SLEEPING_PEERS.get(peer_name)
        if cached and (now_m - cached[0]) < PEER_SLEEP_CIRCUIT_TTL_SEC:
            return False, f"sleeping peer (circuit-breaker cached: {cached[1]})"

    url = str(peer_meta.get("url") or "").strip()
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host:
        return False, "invalid peer url"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
        _SLEEPING_PEERS.pop(peer_name, None)
        return True, ""
    except OSError as exc:
        reason = redact(str(exc))[:100]
        _SLEEPING_PEERS[peer_name] = (now_m, reason)
        return False, f"peer sleeping/unreachable ({reason})"


def _fetch_peer_snapshot(
    peer_name: str,
    peer_meta: Dict[str, Any],
    token: str,
    self_name: str,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    reachable, why = _is_peer_reachable(peer_name, peer_meta, force=force)
    if not reachable:
        return {"ok": False, "host": peer_name, "sleeping": True, "error": why}
    cmd = _peer_script_command(peer_meta, "--local-snapshot --skip-colab-api" + (" --fresh" if force else ""))
    try:
        res = _mesh_http(
            peer_meta,
            token,
            "POST",
            "/v1/exec",
            {"command": cmd, "shell": "auto", "timeout": 12},
            timeout=14,
            self_name=self_name,
            reason="poll peer bitflux telemetry",
        )
        if not res.get("ok") or int(res.get("returncode", 1)) != 0:
            return {"ok": False, "host": peer_name, "error": redact(str(res.get("stderr") or res.get("error") or "peer exec failed"))[:200]}
        parsed = json.loads(res.get("stdout") or "{}")
        parsed["ok"] = True
        return parsed
    except json.JSONDecodeError as exc:
        # Never blacklist a live peer in _SLEEPING_PEERS on JSON truncation/parse errors
        return {"ok": False, "host": peer_name, "error": f"peer JSON parse error: {redact(str(exc))[:160]}"}
    except Exception as exc:
        _SLEEPING_PEERS[peer_name] = (time.monotonic(), redact(str(exc))[:100])
        return {"ok": False, "host": peer_name, "error": redact(str(exc))[:200]}


def _maybe_trigger_wake_sync(peer_name: str, is_online: bool) -> None:
    """Automatically mirror Tri-Ultra ADC & credits.json when a sleeping peer comes back online."""
    prev = _PEER_ONLINE_STATE.get(peer_name)
    _PEER_ONLINE_STATE[peer_name] = is_online
    if prev is False and is_online and peer_name not in _PEER_SYNC_IN_FLIGHT:
        _PEER_SYNC_IN_FLIGHT.add(peer_name)

        def _bg() -> None:
            try:
                sync_tri_ultra_to_peer(peer_name, include_plugin_pull=False, force_probe=False)
            except Exception:
                pass
            finally:
                _PEER_SYNC_IN_FLIGHT.discard(peer_name)

        threading.Thread(target=_bg, name=f"bitflux-wakesync-{peer_name}", daemon=True).start()


def build_combined_snapshot(force: bool = False, include_peers: bool = True) -> Dict[str, Any]:
    if not force:
        cached = _cache_get("combined_snapshot", 4.0)
        if cached is not None:
            return cached

    credits_cfg = load_credits_config()
    peers, self_name, token = _load_mesh_peers()

    peer_snapshots: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_local = pool.submit(collect_local_snapshot, force, True)
        f_fleet = (
            pool.submit(token_analytics._probe_fleet_quotas, token_analytics.load_accounts_definition(), force)
            if token_analytics is not None
            else None
        )
        f_peers: Dict[str, concurrent.futures.Future] = {}
        if include_peers and peers and token:
            for pname, meta in peers.items():
                if pname == self_name:
                    continue
                if (meta.get("os") or "").lower() not in ("windows", "darwin", "macos", "linux"):
                    continue
                f_peers[pname] = pool.submit(_fetch_peer_snapshot, pname, meta, token, self_name, force=False)

        local_snap = f_local.result()
        if f_fleet is not None:
            try:
                f_fleet.result(timeout=15)
            except Exception:
                pass
        for pname, fut in f_peers.items():
            try:
                ps_res = fut.result(timeout=16)
                peer_snapshots[pname] = ps_res
                _maybe_trigger_wake_sync(pname, bool(ps_res.get("ok")))
            except Exception as exc:
                peer_snapshots[pname] = {"ok": False, "host": pname, "error": str(exc)[:200]}
                _maybe_trigger_wake_sync(pname, False)

    # Merge endpoint -> session name/host/config_path across ALL peers
    merged_ep_map: Dict[str, Dict[str, Any]] = {}
    all_snaps = [local_snap] + [s for s in peer_snapshots.values() if s.get("ok")]
    for snap in all_snaps:
        ep_map = (snap.get("colab") or {}).get("endpoint_map") or {}
        for ep, meta in ep_map.items():
            prev = merged_ep_map.get(ep)
            if not prev or str(meta.get("updated_at") or "") >= str(prev.get("updated_at") or ""):
                merged_ep_map[ep] = meta

    # Merge runs (prefer project log_file over colab_history when same session on same host)
    merged_runs: List[Dict[str, Any]] = []
    seen_session_host: set[Tuple[str, str]] = set()
    for snap in all_snaps:
        for r in snap.get("log_runs") or []:
            merged_runs.append(r)
            seen_session_host.add((str(r.get("host") or ""), str(r.get("session") or "").lower()))
    for snap in all_snaps:
        for hr in snap.get("history_runs") or []:
            key = (str(hr.get("host") or ""), str(hr.get("session") or "").lower())
            if key not in seen_session_host:
                merged_runs.append(hr)
                seen_session_host.add(key)

    # Enrich active Colab sessions with merged endpoint map + live run progress
    colab_info = copy.deepcopy(local_snap.get("colab") or {})
    # If local colab wasn't authenticated/installed, check if a peer had colab data
    if not colab_info.get("authenticated"):
        for ps in peer_snapshots.values():
            if ps.get("ok") and (ps.get("colab") or {}).get("authenticated"):
                colab_info = copy.deepcopy(ps["colab"])
                break

    acct_def = token_analytics.load_accounts_definition() if token_analytics else {"slots": {}}
    colab_acct_email = str(colab_info.get("account") or "").strip()
    colab_slot = token_analytics.resolve_slot_for_email(colab_acct_email, acct_def) if (token_analytics and colab_acct_email) else "primary"
    if colab_slot == "other":
        colab_slot = "primary"
    colab_slot_meta = ((acct_def.get("slots") or {}).get(colab_slot)) or {}
    colab_badge = str(colab_slot_meta.get("badge") or {"primary": "U1", "secondary": "U2", "tertiary": "U3"}.get(colab_slot, "U1"))
    if not colab_acct_email and colab_slot_meta.get("email"):
        colab_acct_email = str(colab_slot_meta["email"])
        colab_info["account"] = colab_acct_email
    colab_info["account_slot"] = colab_slot
    colab_info["account_badge"] = colab_badge

    enriched_sessions: List[Dict[str, Any]] = []
    active_session_names: set[str] = set()
    for sess in colab_info.get("sessions") or []:
        s = copy.deepcopy(sess)
        ep = s.get("endpoint", "")
        mapped = merged_ep_map.get(ep)
        if mapped:
            if not s.get("resolved") or s.get("alias") == "?":
                s["name"] = mapped.get("name") or s["name"]
                s["resolved"] = True
            s["host"] = mapped.get("host") or s.get("host") or self_name
            s["project"] = mapped.get("project") or s.get("project") or _infer_project_from_session(s["name"])
            s["config_path"] = mapped.get("config_path") or s.get("config_path") or ""
            if mapped.get("region") and not s.get("region"):
                s["region"] = mapped["region"]
            for extra_k in ("machine_shape", "kernel_id_short", "session_id_short", "token_expires_at", "lease_minutes_left", "runner_script", "runner_path", "last_exec_at"):
                if mapped.get(extra_k) and not s.get(extra_k):
                    s[extra_k] = mapped[extra_k]
        else:
            s["host"] = s.get("host") or self_name
            s["project"] = s.get("project") or _infer_project_from_session(s["name"])
        reg_c = str(s.get("region") or "").lower()
        s["region_label"] = CLOUD_REGION_LABELS.get(reg_c, reg_c.upper() if reg_c else "Global Pool")
        s["account_slot"] = s.get("account_slot") or colab_slot
        s["account_badge"] = s.get("account_badge") or colab_badge
        s["account_email"] = s.get("account_email") or colab_acct_email

        active_session_names.add(str(s["name"]).lower())

        # Attach matching run's live stage/progress onto session card
        matching_run = None
        for r in merged_runs:
            if str(r.get("session") or "").lower() == str(s["name"]).lower():
                if not matching_run or str(r.get("updated_at") or "") > str(matching_run.get("updated_at") or ""):
                    matching_run = r
        if matching_run:
            s["stage"] = matching_run.get("stage") or ""
            s["substep"] = matching_run.get("substep") or ""
            s["progress_pct"] = matching_run.get("progress_pct")
            s["log_path"] = matching_run.get("log_path") or ""
            s["last_line"] = matching_run.get("last_line") or ""
            matching_run["active_endpoint"] = ep
            if not matching_run.get("gpu"):
                matching_run["gpu"] = s.get("hardware") or ""
            if matching_run.get("status") == "idle":
                matching_run["status"] = "running"
                matching_run["live"] = True

        cu_usd_rate = float((credits_cfg.get("colab") or {}).get("cu_usd_rate") or 0.10)
        s["est_usd_hr"] = round(float(s.get("est_cu_hr") or 0.0) * cu_usd_rate, 2)
        enriched_sessions.append(s)

    colab_info["sessions"] = enriched_sessions
    colab_info.pop("endpoint_map", None)

    # Sort runs: live/running first, then most recently updated
    def _run_sort_key(r: Dict[str, Any]) -> Tuple[int, str]:
        st = str(r.get("status") or "")
        prio = 0 if (r.get("live") or st in ("running", "provisioning")) else (1 if st == "failed" else 2)
        return (prio, "")

    merged_runs.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    merged_runs.sort(key=_run_sort_key)

    # Merge GCloud info: prefer whichever host is authenticated (local first, else peer)
    gcloud_info = copy.deepcopy(local_snap.get("gcloud") or {})
    gcloud_host = self_name
    if not gcloud_info.get("authenticated"):
        for pname, ps in peer_snapshots.items():
            if ps.get("ok") and (ps.get("gcloud") or {}).get("authenticated"):
                gcloud_info = copy.deepcopy(ps["gcloud"])
                gcloud_host = pname
                break
    gcloud_info["host"] = gcloud_host

    # Merge chronological events across hosts (dedupe by id)
    all_events: List[Dict[str, Any]] = []
    seen_ev_ids: set[str] = set()
    for snap in all_snaps:
        for ev in snap.get("events") or []:
            eid = str(ev.get("id") or "")
            if eid and eid in seen_ev_ids:
                continue
            if eid:
                seen_ev_ids.add(eid)
            all_events.append(ev)
    all_events.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)

    # Merge active processes
    all_procs: List[Dict[str, Any]] = []
    for snap in all_snaps:
        all_procs.extend(snap.get("active_processes") or [])

    treasury = compute_treasury(colab_info, gcloud_info, credits_cfg)
    watchdog = evaluate_idle_gpu_watchdog(
        enriched_sessions,
        merged_runs,
        all_procs,
        credits_cfg,
        notify=True,
        allow_auto_stop=bool((credits_cfg.get("colab") or {}).get("auto_stop_idle_gpu_min") or 0),
    )
    surplus_path = write_surplus_budget_file(treasury, colab_info, watchdog=watchdog)

    analytics_payload: Dict[str, Any] = {}
    if token_analytics is not None:
        try:
            analytics_payload = token_analytics.collect_token_and_account_analytics(
                colab_info, gcloud_info, treasury, merged_runs, force=force
            )
        except Exception as exc:
            analytics_payload = {"error": redact(str(exc))[:240], "accounts": [], "tokens": {}, "suggestions": []}

    claude_payload: Dict[str, Any] = {}
    if claude_mod is not None:
        try:
            peer_claudes = [
                ps["claude"]
                for ps in peer_snapshots.values()
                if ps.get("ok") and isinstance(ps.get("claude"), dict)
            ]
            claude_payload = claude_mod.merge_claude_fleet(
                local_snap.get("claude") or {},
                peer_claudes,
                credits_cfg=credits_cfg,
                analytics_accounts=analytics_payload.get("accounts") or [],
            )
        except Exception as exc:
            claude_payload = {"ok": False, "error": redact(str(exc))[:240]}

    local_claude_rt = ((local_snap.get("claude") or {}).get("runtime")) or {}
    hosts_summary: List[Dict[str, Any]] = [
        {
            "host": self_name,
            "os": local_snap.get("os"),
            "online": True,
            "is_self": True,
            "colab_installed": bool((local_snap.get("colab") or {}).get("installed")),
            "gcloud_installed": bool((local_snap.get("gcloud") or {}).get("installed")),
            "gcloud_authenticated": bool((local_snap.get("gcloud") or {}).get("authenticated")),
            "claude_desktop_installed": bool(local_claude_rt.get("desktop_installed")),
            "claude_cli_installed": bool(local_claude_rt.get("cli_installed")),
            "active_processes": len(local_snap.get("active_processes") or []),
            "runs_count": len(local_snap.get("log_runs") or []) + len(local_snap.get("history_runs") or []),
        }
    ]
    for pname, ps in peer_snapshots.items():
        p_claude_rt = ((ps.get("claude") or {}).get("runtime")) or {} if ps.get("ok") else {}
        hosts_summary.append({
            "host": pname,
            "os": ps.get("os") or ((peers.get(pname) or {}).get("os") or ""),
            "online": bool(ps.get("ok")),
            "is_self": False,
            "colab_installed": bool((ps.get("colab") or {}).get("installed")) if ps.get("ok") else False,
            "gcloud_installed": bool((ps.get("gcloud") or {}).get("installed")) if ps.get("ok") else False,
            "gcloud_authenticated": bool((ps.get("gcloud") or {}).get("authenticated")) if ps.get("ok") else False,
            "claude_desktop_installed": bool(p_claude_rt.get("desktop_installed")),
            "claude_cli_installed": bool(p_claude_rt.get("cli_installed")),
            "active_processes": len(ps.get("active_processes") or []) if ps.get("ok") else 0,
            "runs_count": (len(ps.get("log_runs") or []) + len(ps.get("history_runs") or [])) if ps.get("ok") else 0,
            "error": ps.get("error") or "",
        })

    result = {
        "ok": True,
        "version": VERSION,
        "self_host": self_name,
        "generated_at": utc_now_iso(),
        "hosts": hosts_summary,
        "treasury": treasury,
        "watchdog": watchdog,
        "surplus_budget_path": str(surplus_path) if surplus_path else "",
        "analytics": analytics_payload,
        "claude": claude_payload,
        "colab": colab_info,
        "gcloud": gcloud_info,
        "runs": merged_runs[:30],
        "events": all_events[:80],
        "active_processes": all_procs[:30],
        "credits_config": credits_cfg,
    }
    return _cache_set("combined_snapshot", result)


# ---------------------------------------------------------------------------
# Safe Interactive Controls: Log Tail Viewer & Stop Colab Session
# ---------------------------------------------------------------------------

_LOG_FORBIDDEN_RE = re.compile(r"token|secret|credential|\.ssh|id_ed25519|password", re.I)


def _is_safe_log_path(path_str: str) -> bool:
    """Check the look of a path. The machine that has the file also calls _resolve_log_path."""
    if not path_str:
        return False
    low = path_str.replace("\\", "/").lower()
    allowed_ext = low.endswith((".log", ".jsonl", ".txt", ".md"))
    allowed_dir = any(
        marker in low
        for marker in ("/projects/", "/documents/", "/.config/colab-cli/", "/.config/bitflux/", "/.config/colab-cloud-hub/", "/claude/")
    )
    return allowed_ext and allowed_dir and not _LOG_FORBIDDEN_RE.search(low)


def _resolve_log_path(path_str: str) -> Optional[Path]:
    """Follow links and '..', and return the file only if it really is a log in a watched place."""
    credits_cfg = load_credits_config()
    try:
        real = Path(os.path.realpath(path_str))
        watched = {os.path.normcase(os.path.realpath(os.path.expanduser(str(p)))) for p in credits_cfg.get("watched_logs") or [] if p}
        roots = [*_watched_project_roots(credits_cfg), HOME / "Claude", COLAB_CLI_DIR, HUB_CONFIG_DIR, LEGACY_HUB_CONFIG_DIR]
        in_root = any(
            os.path.normcase(str(real)).startswith(os.path.normcase(os.path.realpath(r)).rstrip("/\\") + os.sep) for r in roots
        )
        if not in_root and os.path.normcase(str(real)) not in watched:
            return None
        # The real name must pass too, and a second hard link can hide what a file really is
        if not real.name.lower().endswith((".log", ".jsonl", ".txt", ".md")) or _LOG_FORBIDDEN_RE.search(str(real)):
            return None
        if real.is_file() and real.stat().st_nlink > 1:
            return None
        return real
    except (OSError, ValueError):
        return None


def get_run_log(host: str, path_str: str, lines: int = 120) -> Dict[str, Any]:
    lines = max(10, min(400, int(lines or 120)))
    if not _is_safe_log_path(path_str):
        return {"ok": False, "error": "Log path is outside allowed project/colab log directories."}

    local_name = self_host()
    if not host or host.lower() == local_name.lower():
        p = _resolve_log_path(path_str)
        if p is None:
            return {"ok": False, "error": "Log path is outside allowed project/colab log directories. To allow its folder, add it to watch_dirs."}
        if not p.is_file():
            return {"ok": False, "error": f"Log file not found: {path_str}"}
        raw = _read_tail_bytes(p, max_bytes=160_000)
        clean = [redact(strip_ansi(ln)) for ln in raw.splitlines()[-lines:]]
        st = p.stat()
        return {
            "ok": True,
            "host": local_name,
            "path": str(p),
            "size_bytes": st.st_size,
            "updated_at": iso_from_ts(st.st_mtime),
            "lines": clean,
        }

    peers, self_name, token = _load_mesh_peers()
    if host not in peers or not token:
        return {"ok": False, "error": f"Peer '{host}' unavailable in Peer Mesh."}
    cmd = _peer_script_command(peers[host], f"--read-log {_peer_quote(peers[host], path_str)} --lines {lines}")
    try:
        res = _mesh_http(
            peers[host],
            token,
            "POST",
            "/v1/exec",
            {"command": cmd, "shell": "auto", "timeout": 15},
            timeout=16,
            self_name=self_name,
            reason=f"tail run log on {host}",
        )
        if res.get("ok") and int(res.get("returncode", 1)) == 0:
            return json.loads(res.get("stdout") or "{}")
        return {"ok": False, "error": redact(str(res.get("stderr") or res.get("error") or "peer read failed"))[:300]}
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))[:300]}


def stop_colab_session(
    session: str,
    *,
    host: str = "",
    config_path: str = "",
    slot: str = "",
) -> Dict[str, Any]:
    session = (session or "").strip()
    if not session or not re.match(r"^[A-Za-z0-9._\-]{1,80}$", session):
        return {"ok": False, "error": f"Invalid Colab session name: {session!r}"}

    local_name = self_host()
    target_host = (host or local_name).strip()

    if target_host.lower() == local_name.lower():
        colab_bin = _find_colab_bin()
        if not colab_bin:
            return {"ok": False, "error": "colab CLI not found on this host"}
        cmd = [colab_bin]
        extra_env: Optional[Dict[str, str]] = None
        slot_k = (slot or "").strip().lower()
        if slot_k in ("primary", "secondary", "tertiary"):
            ap = colab_slot_adc_path(slot_k)
            if ap.is_file():
                cmd.extend(["--auth", "adc"])
                extra_env = {"GOOGLE_APPLICATION_CREDENTIALS": str(ap)}
                if not config_path:
                    sp = colab_slot_sessions_path(slot_k)
                    if sp.is_file():
                        config_path = str(sp)
        if config_path and os.path.isfile(config_path):
            cmd.extend(["--config", config_path])
        cmd.extend(["stop", "-s", session])
        rc, out, err = _run_cmd(cmd, timeout=20.0, extra_env=extra_env)
        _CACHE.clear()
        ok = rc == 0
        emit_event(
            project=_infer_project_from_session(session),
            title=f"Stopped Colab session '{session}'" if ok else f"Failed to stop '{session}'",
            status="completed" if ok else "failed",
            platform_name="colab",
            session=session,
            detail=redact((out or err or "").strip())[:400],
        )
        return {
            "ok": ok,
            "host": local_name,
            "session": session,
            "stdout": redact(out.strip())[:500],
            "stderr": redact(err.strip())[:500],
            "returncode": rc,
        }

    peers, self_name, token = _load_mesh_peers()
    if target_host not in peers or not token:
        return {"ok": False, "error": f"Peer '{target_host}' unavailable in Peer Mesh."}

    peer = peers[target_host]
    stop_args = f"--stop-session {_peer_quote(peer, session)}"
    if config_path:
        stop_args += f" --config-path {_peer_quote(peer, config_path)}"
    if (slot or "").strip():
        stop_args += f" --slot {_peer_quote(peer, slot.strip().lower())}"
    cmd = _peer_script_command(peer, stop_args)

    try:
        res = _mesh_http(
            peers[target_host],
            token,
            "POST",
            "/v1/exec",
            {"command": cmd, "shell": "auto", "timeout": 25},
            timeout=26,
            self_name=self_name,
            reason=f"stop Colab session {session} on {target_host}",
        )
        _CACHE.clear()
        if res.get("ok") and int(res.get("returncode", 1)) == 0:
            return json.loads(res.get("stdout") or "{}")
        return {"ok": False, "error": redact(str(res.get("stderr") or res.get("stdout") or res.get("error") or "stop failed"))[:300]}
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))[:300]}


# ---------------------------------------------------------------------------
# CLI Entrypoint (used by Peer Mesh cross-host collector & diagnostics)
# ---------------------------------------------------------------------------

def _cli_main(argv: List[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    if "--local-snapshot" in argv:
        global _ONE_SHOT
        _ONE_SHOT = True
        skip_colab = "--skip-colab-api" in argv
        snap = collect_local_snapshot(force="--fresh" in argv, include_colab_api=not skip_colab)
        print(json.dumps(snap, ensure_ascii=False))
        return 0

    if "--combined-snapshot" in argv:
        snap = build_combined_snapshot(force=True, include_peers="--no-peers" not in argv)
        print(json.dumps(snap, ensure_ascii=False))
        return 0

    if "--read-log" in argv:
        idx = argv.index("--read-log")
        path_str = argv[idx + 1] if idx + 1 < len(argv) else ""
        lines = 120
        if "--lines" in argv:
            lidx = argv.index("--lines")
            if lidx + 1 < len(argv):
                lines = int(argv[lidx + 1])
        res = get_run_log(self_host(), path_str, lines=lines)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if "--stop-session" in argv:
        idx = argv.index("--stop-session")
        session = argv[idx + 1] if idx + 1 < len(argv) else ""
        cfg_path = ""
        if "--config-path" in argv:
            cidx = argv.index("--config-path")
            if cidx + 1 < len(argv):
                cfg_path = argv[cidx + 1]
        slot = ""
        if "--slot" in argv:
            sidx = argv.index("--slot")
            if sidx + 1 < len(argv):
                slot = argv[sidx + 1]
        res = stop_colab_session(session, host=self_host(), config_path=cfg_path, slot=slot)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    print(json.dumps(build_combined_snapshot(force=True), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main(sys.argv[1:]))
