#!/usr/bin/env python3
"""
Bitflux Claude Module — Desktop, CLI, OAuth Quota & Token Analytics (`bitflux` v2.4.0).

Pure Python 3.9+ stdlib cross-platform telemetry engine for Anthropic Claude:
  - Detects Claude Desktop (`claude-desktop` / `Claude.app` / `AnthropicClaude`) and
    Claude Code CLI (`claude`), running state, app version, and non-secret MCP server names.
  - Probes live 5-hour burst, 7-day weekly, Opus/Sonnet model sub-limits, and Extra Usage
    overdraft guard via Anthropic's OAuth usage endpoint (`api.anthropic.com/api/oauth/usage`)
    with strict 5-minute TTL caching, 429 backoff, and deterministic post-reset 100% rollover.
  - Parses local Claude Code JSONL transcripts (`~/.claude/projects/*/*.jsonl`) with streaming
    chunk deduplication by `(session_id, message.id)` and `~/.claude/stats-cache.json` across
    `5h`, `24h`, `7d`, and `30d` windows (fresh input, prompt cache writes, cache reads, output,
    API-equivalent USD, per-project & per-model tables, context depth histogram, 14d/24h charts).
  - Aggregates Claude telemetry across Peer Mesh hosts and generates Subscription ROI +
    Smart Optimization recommendations alongside Tri-Ultra (U1/U2/U3) renewal timelines.

Strictly Zero-PII & Zero-Secret: OAuth tokens are read strictly in-memory and never returned,
logged, or cached to disk; personal paths/emails are never hardcoded in source.
"""
from __future__ import annotations

import calendar
import copy
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HOME = Path.home()
IS_WINDOWS = os.name == "nt"
IS_MAC = platform.system() == "Darwin"
IS_LINUX = platform.system() == "Linux"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

HUB_CONFIG_DIR = Path(
    os.environ.get("BITFLUX_DIR")
    or os.environ.get("COLAB_CLOUD_HUB_DIR")
    or str(HOME / ".config" / "bitflux")
)
CLAUDE_CONFIG_FILE = HUB_CONFIG_DIR / "claude_config.json"
CLAUDE_USAGE_CACHE_FILE = HUB_CONFIG_DIR / "claude_usage_cache.json"
CLAUDE_CODE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or str(HOME / ".claude"))

if IS_MAC:
    CLAUDE_DESKTOP_DIR = HOME / "Library" / "Application Support" / "Claude"
elif IS_WINDOWS:
    CLAUDE_DESKTOP_DIR = Path(os.environ.get("APPDATA") or str(HOME / "AppData" / "Roaming")) / "Claude"
else:
    CLAUDE_DESKTOP_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or str(HOME / ".config")) / "Claude"

CLAUDE_OAUTH_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
CLAUDE_OAUTH_BETA_HEADER = "oauth-2025-04-20"

CLAUDE_PLAN_CATALOG: Dict[str, Dict[str, Any]] = {
    "evaluating": {"label": "Claude (Evaluating)", "monthly_usd": 0.0, "badge": "EVAL"},
    "free": {"label": "Claude Free", "monthly_usd": 0.0, "badge": "FREE"},
    "pro": {"label": "Claude Pro", "monthly_usd": 20.0, "badge": "PRO"},
    "max_5x": {"label": "Claude Max 5×", "monthly_usd": 100.0, "badge": "MAX 5×"},
    "max_20x": {"label": "Claude Max 20×", "monthly_usd": 200.0, "badge": "MAX 20×"},
    "team": {"label": "Claude Team", "monthly_usd": 30.0, "badge": "TEAM"},
    "api": {"label": "Anthropic API (PAYG)", "monthly_usd": 0.0, "badge": "API"},
}

DEFAULT_CLAUDE_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "plan_tier": "evaluating",
    "plan_label": "Claude (Evaluating)",
    "monthly_cost_usd": 0.0,
    "billing_day": None,
    "subscription_status": "evaluating",  # evaluating | active | canceled | paused
    "extra_usage_guard": True,
    "oauth_poll_ttl_sec": 300,
    "notes": "",
    "manual_quota": {
        "five_h_used_pct": None,
        "seven_d_used_pct": None,
        "recorded_at": "",
    },
}

# Reference Anthropic API $/1M token pricing: (fresh_in, cache_write, cache_read, output, quota_weight)
ANTHROPIC_PRICE_PER_1M: Dict[str, Tuple[float, float, float, float, float]] = {
    "fable-5-2": (8.00, 10.00, 0.20, 40.00, 1.00),
    "fable-5": (10.00, 12.50, 0.25, 50.00, 1.00),
    "opus-5-6": (4.00, 5.00, 0.20, 20.00, 0.95),
    "opus-5-5": (4.00, 5.00, 0.20, 20.00, 0.95),
    "opus-5": (5.00, 6.25, 0.50, 25.00, 0.95),
    "opus-4-6": (5.00, 6.25, 0.50, 25.00, 0.90),
    "opus-4-5": (5.00, 6.25, 0.50, 25.00, 0.90),
    "opus-4": (15.00, 18.75, 1.50, 75.00, 1.00),
    "opus": (10.00, 12.50, 1.00, 50.00, 0.95),
    "sonnet-5-6": (2.00, 2.50, 0.10, 10.00, 0.35),
    "sonnet-5-5": (2.00, 2.50, 0.10, 10.00, 0.35),
    "sonnet-5": (2.00, 2.50, 0.20, 10.00, 0.35),
    "sonnet": (3.00, 3.75, 0.30, 15.00, 0.35),
    "haiku-5-5": (0.10, 0.125, 0.01, 0.50, 0.10),
    "haiku": (1.00, 1.25, 0.10, 5.00, 0.12),
    "default": (3.00, 3.75, 0.30, 15.00, 0.35),
}

CONTEXT_BUCKETS: List[Tuple[str, int, int]] = [
    ("<32K", 0, 32_000),
    ("32K–64K", 32_000, 64_000),
    ("64K–128K", 64_000, 128_000),
    ("128K–256K", 128_000, 256_000),
    ("256K+", 256_000, 10**12),
]

_MEM_CACHE: Dict[str, Tuple[float, Any]] = {}
# Parsed transcripts by path, with the file's (mtime, size) and project. Only changed files are read again.
_PARSED_FILES: Dict[Path, Tuple[Tuple[int, int, str], List[Dict[str, Any]]]] = {}
USAGE_ERROR_RETRY_SEC = 120.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the OAuth token on to whatever address a redirect names."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> Optional[dt.datetime]:
    if not ts:
        return None
    try:
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except Exception:
        return None


def _fmt_countdown(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    if seconds <= 0:
        return "Reset ready"
    s = int(seconds)
    days, rem = divmod(s, 86400)
    hrs, rem = divmod(rem, 3600)
    mins = rem // 60
    if days > 0:
        return f"{days}d {hrs:02d}h"
    if hrs > 0:
        return f"{hrs}h {mins:02d}m"
    return f"{max(1, mins)}m"


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            raw = path.read_text(encoding="utf-8-sig", errors="replace").strip()
            if raw:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    return obj
    except Exception:
        pass
    return {}


def _write_json(path: Path, payload: Dict[str, Any], chmod_private: bool = False) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if chmod_private and not IS_WINDOWS:
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _self_host() -> str:
    peers_cfg = _read_json(HOME / ".config" / "antigravity-mesh" / "peers.json")
    if peers_cfg.get("self"):
        return str(peers_cfg["self"]).strip()
    return socket.gethostname().split(".")[0].strip().lower() or "localhost"


def _next_monthly_date(day_of_month: int, today: Optional[dt.date] = None) -> Tuple[str, int]:
    today = today or dt.date.today()
    day = max(1, min(31, int(day_of_month)))
    last_this = calendar.monthrange(today.year, today.month)[1]
    cand = dt.date(today.year, today.month, min(day, last_this))
    if cand < today:
        ny, nm = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        last_next = calendar.monthrange(ny, nm)[1]
        cand = dt.date(ny, nm, min(day, last_next))
    return cand.isoformat(), (cand - today).days


# ---------------------------------------------------------------------------
# Configuration Persistence
# ---------------------------------------------------------------------------

def load_claude_config() -> Dict[str, Any]:
    raw = _read_json(CLAUDE_CONFIG_FILE)
    cfg = _deep_merge(DEFAULT_CLAUDE_CONFIG, raw)
    tier = str(cfg.get("plan_tier") or "evaluating").strip().lower()
    if tier not in CLAUDE_PLAN_CATALOG:
        tier = "evaluating"
    cfg["plan_tier"] = tier
    if not cfg.get("plan_label") or cfg["plan_label"] == DEFAULT_CLAUDE_CONFIG["plan_label"]:
        cfg["plan_label"] = CLAUDE_PLAN_CATALOG[tier]["label"]
    return cfg


def save_claude_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cur = load_claude_config()
    merged = _deep_merge(cur, patch or {})
    tier = str(merged.get("plan_tier") or "evaluating").strip().lower()
    if tier not in CLAUDE_PLAN_CATALOG:
        tier = "evaluating"
    merged["plan_tier"] = tier
    if "plan_tier" in (patch or {}) and "plan_label" not in (patch or {}):
        merged["plan_label"] = CLAUDE_PLAN_CATALOG[tier]["label"]
    if "plan_tier" in (patch or {}) and "monthly_cost_usd" not in (patch or {}):
        merged["monthly_cost_usd"] = CLAUDE_PLAN_CATALOG[tier]["monthly_usd"]
    bday = merged.get("billing_day")
    if bday is not None and str(bday).strip() != "":
        try:
            merged["billing_day"] = max(1, min(31, int(bday)))
        except Exception:
            merged["billing_day"] = None
    else:
        merged["billing_day"] = None
    merged["updated_at"] = _utc_now_iso()
    merged["updated_by"] = _self_host()
    saved = _write_json(CLAUDE_CONFIG_FILE, merged, chmod_private=True)
    _MEM_CACHE.clear()
    if not saved:
        return {"ok": False, "error": f"Could not write {CLAUDE_CONFIG_FILE}", "path": str(CLAUDE_CONFIG_FILE)}
    return {"ok": True, "config": merged, "path": str(CLAUDE_CONFIG_FILE)}


# ---------------------------------------------------------------------------
# Pricing & Label Normalization
# ---------------------------------------------------------------------------

def format_claude_model_label(model_id: str) -> str:
    m = (model_id or "").strip()
    if not m:
        return "Claude (Unknown)"
    low = m.lower()
    # Strip trailing YYYYMMDD release stamp (e.g. claude-sonnet-4-5-20250929 -> Claude Sonnet 4.5)
    cleaned = re.sub(r"-20\d{6}$", "", low)
    m_fam = re.match(r"^claude-(opus|sonnet|haiku)-(\d+)(?:-(\d+))?", cleaned)
    if m_fam:
        fam = m_fam.group(1).capitalize()
        maj = m_fam.group(2)
        mn = m_fam.group(3)
        ver = f"{maj}.{mn}" if mn else maj
        return f"Claude {fam} {ver}"
    m_old = re.match(r"^claude-(\d+)(?:-(\d+))?-(opus|sonnet|haiku)", cleaned)
    if m_old:
        maj, mn, fam = m_old.group(1), m_old.group(2), m_old.group(3).capitalize()
        ver = f"{maj}.{mn}" if mn else maj
        return f"Claude {ver} {fam}"
    return m


def _claude_user_json_path() -> Path:
    """Resolve the active account's non-secret ~/.claude.json metadata file."""
    cfg_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if cfg_dir:
        cand = Path(cfg_dir) / ".claude.json"
        if cand.is_file():
            return cand
    return HOME / ".claude.json"


def _read_claude_account_profile_meta(claude_json_path: Optional[Path] = None) -> Dict[str, Any]:
    """Read strictly non-PII plan tier, billing day, Extra Usage, and model cost metadata from ~/.claude.json."""
    path = claude_json_path or _claude_user_json_path()
    data = _read_json(path)
    if not data:
        return {}
    oa = data.get("oauthAccount") if isinstance(data.get("oauthAccount"), dict) else {}
    sub_created = str(oa.get("subscriptionCreatedAt") or "").strip()
    inferred_billing_day = None
    if sub_created:
        dt_sub = _parse_iso(sub_created)
        if dt_sub is not None:
            inferred_billing_day = dt_sub.day
    costs_raw = data.get("additionalModelCostsCache") if isinstance(data.get("additionalModelCostsCache"), dict) else {}
    model_costs: Dict[str, Tuple[float, float, float, float]] = {}
    for k, v in costs_raw.items():
        if not isinstance(v, dict):
            continue
        try:
            r_in = float(v.get("inputTokens"))
            r_cw = float(v.get("promptCacheWriteTokens", r_in * 1.25))
            r_cr = float(v.get("promptCacheReadTokens", r_in * 0.1))
            r_out = float(v.get("outputTokens"))
            model_costs[str(k).strip().lower()] = (r_in, r_cw, r_cr, r_out)
        except Exception:
            continue
    return {
        "billing_type": str(oa.get("billingType") or "").strip(),
        "organization_type": str(oa.get("organizationType") or "").strip(),
        "rate_limit_tier": str(oa.get("organizationRateLimitTier") or oa.get("userRateLimitTier") or "").strip(),
        "has_extra_usage_enabled": bool(oa.get("hasExtraUsageEnabled")) if "hasExtraUsageEnabled" in oa else None,
        "extra_usage_disabled_reason": str(data.get("cachedExtraUsageDisabledReason") or "").strip(),
        "subscription_created_at": sub_created,
        "inferred_billing_day": inferred_billing_day,
        "model_costs": model_costs,
    }


def _claude_model_rates(model_id: str) -> Tuple[float, float, float, float, float]:
    low = (model_id or "").lower().strip()
    cleaned = re.sub(r"-20\d{6}$", "", low)
    # Check cached live model pricing from ~/.claude.json (zero-secret, 5m mem cache)
    cached_costs = _MEM_CACHE.get("claude_model_costs")
    if not cached_costs or (time.monotonic() - cached_costs[0]) > 300.0:
        meta = _read_claude_account_profile_meta()
        cached_costs = (time.monotonic(), meta.get("model_costs") or {})
        _MEM_CACHE["claude_model_costs"] = cached_costs
    live_costs: Dict[str, Tuple[float, float, float, float]] = cached_costs[1]
    base_weight = 0.35
    for key in (
        "fable-5-2", "fable-5",
        "opus-5-6", "opus-5-5", "opus-5", "opus-4-6", "opus-4-5", "opus-4", "opus",
        "sonnet-5-6", "sonnet-5-5", "sonnet-5", "sonnet",
        "haiku-5-5", "haiku",
    ):
        if key in low:
            base_weight = ANTHROPIC_PRICE_PER_1M[key][4]
            if low in live_costs:
                return (*live_costs[low], base_weight)
            if cleaned in live_costs:
                return (*live_costs[cleaned], base_weight)
            return ANTHROPIC_PRICE_PER_1M[key]
    if low in live_costs:
        return (*live_costs[low], base_weight)
    return ANTHROPIC_PRICE_PER_1M["default"]


def estimate_claude_api_usd(
    model_id: str,
    fresh_in: int,
    cache_write: int,
    cache_read: int,
    output: int,
) -> float:
    r_in, r_cw, r_cr, r_out, _ = _claude_model_rates(model_id)
    return (
        fresh_in * r_in
        + cache_write * r_cw
        + cache_read * r_cr
        + output * r_out
    ) / 1_000_000.0


def decode_claude_project_name(encoded_dir_name: str) -> str:
    """Turn Claude Code's encoded project dir name into a clean, zero-PII repo/project label."""
    raw = (encoded_dir_name or "").strip()
    if not raw:
        return "(General)"
    # Claude Desktop Cowork ephemeral scratch workspaces
    if re.search(r"claude[-_/\\]scratch[-_/\\]workspaces", raw, re.IGNORECASE):
        return "Claude Cowork Scratch"
    # Common Claude Code encodings:
    #   -home-user-Projects-antigravity-sovereign-plugins
    #   -Users-user-Projects-PhysProof
    #   C--Users-user-Projects-verified-metal
    m_proj = re.search(r"(?:^|[-_/\\])projects[-_/\\](.+)$", raw, re.IGNORECASE)
    if m_proj:
        slug = m_proj.group(1).strip("-_/\\")
        if slug:
            return slug
    # Fallback: strip drive/home/user prefix cleanly
    stripped = re.sub(r"^(?:[A-Za-z]--Users-[^-]+|-Users-[^-]+|-home-[^-]+)[-_]*", "", raw).strip("-_/\\")
    return stripped or raw


# ---------------------------------------------------------------------------
# Runtime & Installation Detection (Claude Desktop + Claude Code CLI)
# ---------------------------------------------------------------------------

def _find_claude_desktop_bin() -> Optional[str]:
    if IS_MAC:
        app_bin = Path("/Applications/Claude.app/Contents/MacOS/Claude")
        if app_bin.is_file():
            return str(app_bin)
        user_app = HOME / "Applications" / "Claude.app" / "Contents" / "MacOS" / "Claude"
        if user_app.is_file():
            return str(user_app)
        return None
    if IS_WINDOWS:
        local_app = Path(os.environ.get("LOCALAPPDATA") or str(HOME / "AppData" / "Local"))
        for cand in (
            local_app / "AnthropicClaude" / "claude.exe",
            local_app / "Programs" / "claude-desktop" / "Claude.exe",
        ):
            if cand.is_file():
                return str(cand)
        return shutil.which("claude-desktop")
    for cand in (
        shutil.which("claude-desktop"),
        "/usr/bin/claude-desktop",
        "/usr/local/bin/claude-desktop",
    ):
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def _find_claude_cli_bin() -> Optional[str]:
    found = shutil.which("claude")
    if found:
        return found
    for cand in (
        HOME / ".local" / "bin" / ("claude.exe" if IS_WINDOWS else "claude"),
        HOME / ".npm-global" / "bin" / "claude",
        Path("/usr/bin/claude"),
        Path("/opt/homebrew/bin/claude"),
    ):
        if cand.is_file():
            return str(cand)
    # Also detect Claude Code bundled inside Claude Desktop (~/.config/Claude/claude-code/<ver>/<hash>/claude)
    bundled_root = CLAUDE_DESKTOP_DIR / "claude-code"
    if bundled_root.is_dir():
        exe_name = "claude.exe" if IS_WINDOWS else "claude"
        try:
            cands = sorted(bundled_root.rglob(exe_name), key=lambda p: p.stat().st_mtime, reverse=True)
            for c in cands:
                if c.is_file():
                    return str(c)
        except OSError:
            pass
    return None


def _detect_running_claude_procs() -> Tuple[bool, bool, int]:
    """Return (desktop_running, cli_running, cli_count) with zero GUI disruption."""
    desktop_running = False
    cli_running = False
    cli_count = 0
    try:
        if IS_WINDOWS:
            p = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW,
            )
            for ln in (p.stdout or "").splitlines():
                low = ln.lower()
                if '"claude.exe"' in low or "claude-desktop" in low:
                    desktop_running = True
                elif '"claude-code.exe"' in low:
                    cli_running = True
                    cli_count += 1
        else:
            p = subprocess.run(
                ["ps", "-eo", "pid=,comm=,args="],
                capture_output=True, text=True, timeout=4,
            )
            for ln in (p.stdout or "").splitlines():
                low = ln.lower()
                if "claude_telemetry" in low or "cloud_hub" in low:
                    continue
                if "claude-desktop" in low or "/claude.app/contents/macos/claude" in low:
                    if "--type=" not in low:
                        desktop_running = True
                else:
                    parts = ln.strip().split(None, 2)
                    comm = parts[1].lower() if len(parts) >= 2 else ""
                    if comm in ("claude", "claude-code"):
                        cli_running = True
                        cli_count += 1
    except Exception:
        pass
    return desktop_running, cli_running, cli_count


def _read_claude_desktop_version() -> str:
    cfg = _read_json(CLAUDE_DESKTOP_DIR / "config.json")
    for k in ("updaterLastSeenVersion", "version"):
        v = cfg.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    vfl = cfg.get("version_first_launch")
    if isinstance(vfl, dict) and isinstance(vfl.get("version"), str):
        return vfl["version"].strip()
    if IS_MAC:
        plist = Path("/Applications/Claude.app/Contents/Info.plist")
        if plist.is_file():
            try:
                import plistlib
                with plist.open("rb") as fh:
                    pl = plistlib.load(fh)
                return str(pl.get("CFBundleShortVersionString") or "")
            except Exception:
                pass
    return ""


def _read_claude_cli_version(cli_bin: Optional[str]) -> str:
    if not cli_bin:
        return ""
    cached = _MEM_CACHE.get("cli_version")
    if cached and (time.monotonic() - cached[0]) < 300.0:
        return str(cached[1])
    ver = ""
    try:
        p = subprocess.run(
            [cli_bin, "--version"],
            capture_output=True, text=True, timeout=4, creationflags=CREATE_NO_WINDOW,
        )
        txt = (p.stdout or p.stderr or "").strip()
        m = re.search(r"(\d+\.\d+\.\d+)", txt)
        ver = m.group(1) if m else txt[:32]
    except Exception:
        pass
    _MEM_CACHE["cli_version"] = (time.monotonic(), ver)
    return ver


def detect_claude_runtime() -> Dict[str, Any]:
    desktop_bin = _find_claude_desktop_bin()
    cli_bin = _find_claude_cli_bin()
    desktop_running, cli_running, cli_count = _detect_running_claude_procs()

    # Non-secret Claude Desktop config metadata (MCP server names only, zero env/secrets)
    d_cfg = _read_json(CLAUDE_DESKTOP_DIR / "claude_desktop_config.json")
    mcp_servers_raw = d_cfg.get("mcpServers") if isinstance(d_cfg.get("mcpServers"), dict) else {}
    mcp_server_names = sorted(str(k) for k in mcp_servers_raw.keys())[:30]
    prefs = d_cfg.get("preferences") if isinstance(d_cfg.get("preferences"), dict) else {}
    desktop_state = _read_json(CLAUDE_DESKTOP_DIR / "config.json")

    return {
        "host": _self_host(),
        "os": platform.system().lower(),
        "desktop_installed": bool(desktop_bin),
        "desktop_running": desktop_running,
        "desktop_version": _read_claude_desktop_version() if desktop_bin else "",
        "desktop_signed_in_hint": bool(desktop_state.get("windowSizeWasSignedIn")),
        "desktop_mcp_servers_count": len(mcp_server_names),
        "desktop_mcp_servers": mcp_server_names,
        "cowork_scheduled_enabled": bool(prefs.get("coworkScheduledTasksEnabled")),
        "cli_installed": bool(cli_bin),
        "cli_running": cli_running,
        "cli_active_count": cli_count,
        "cli_version": _read_claude_cli_version(cli_bin),
        "claude_dir_exists": CLAUDE_CODE_DIR.is_dir(),
        "stats_cache_exists": (CLAUDE_CODE_DIR / "stats-cache.json").is_file(),
        "projects_dir_exists": (CLAUDE_CODE_DIR / "projects").is_dir(),
    }


def launch_claude_desktop() -> Dict[str, Any]:
    """Launch Claude Desktop non-blocking without stealing shell control."""
    desktop_bin = _find_claude_desktop_bin()
    if not desktop_bin:
        return {
            "ok": False,
            "error": "claude_desktop_not_installed",
            "hint": "Install via `omarchy install ai claude` (Linux) or https://claude.ai/download",
        }
    try:
        if IS_LINUX and shutil.which("systemd-run"):
            unit = f"app-claude-desktop-{int(time.time())}"
            subprocess.run(
                [
                    "systemd-run", "--user", "--collect", "--no-block",
                    f"--unit={unit}", "--slice=app-graphical.slice",
                    "--", desktop_bin,
                ],
                capture_output=True, text=True, timeout=6,
            )
            return {"ok": True, "launched": True, "method": "systemd-run", "unit": unit}
        if IS_MAC:
            subprocess.Popen(["open", "-a", "Claude"])
            return {"ok": True, "launched": True, "method": "open"}
        if IS_WINDOWS:
            os.startfile(desktop_bin)  # type: ignore[attr-defined]
            return {"ok": True, "launched": True, "method": "startfile"}
        subprocess.Popen(
            [desktop_bin],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "launched": True, "method": "popen"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


# ---------------------------------------------------------------------------
# OAuth Live Subscription Quota Probing (Zero-Secret, Rate-Limit Safe)
# ---------------------------------------------------------------------------

def _load_claude_oauth_credential_record() -> Dict[str, Any]:
    """Read Claude Code OAuth credentials strictly in-memory across OSes."""
    # 1. File-backed credentials (~/.claude/.credentials.json)
    cred_file = CLAUDE_CODE_DIR / ".credentials.json"
    if cred_file.is_file():
        data = _read_json(cred_file)
        oauth = data.get("claudeAiOauth")
        if isinstance(oauth, dict) and oauth.get("accessToken"):
            return oauth

    # 2. macOS Keychain fallback
    if IS_MAC and shutil.which("security"):
        try:
            p = subprocess.run(
                ["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                capture_output=True, text=True, timeout=4,
            )
            raw = (p.stdout or "").strip()
            if p.returncode == 0 and raw.startswith("{"):
                data = json.loads(raw)
                oauth = data.get("claudeAiOauth")
                if isinstance(oauth, dict) and oauth.get("accessToken"):
                    return oauth
        except Exception:
            pass

    # 3. Linux GNOME Keyring / libsecret fallback
    if IS_LINUX and shutil.which("secret-tool"):
        try:
            p = subprocess.run(
                ["secret-tool", "lookup", "service", "Claude Code-credentials"],
                capture_output=True, text=True, timeout=3,
            )
            raw = (p.stdout or "").strip()
            if p.returncode == 0 and raw.startswith("{"):
                data = json.loads(raw)
                oauth = data.get("claudeAiOauth")
                if isinstance(oauth, dict) and oauth.get("accessToken"):
                    return oauth
        except Exception:
            pass

    return {}


def _normalize_quota_window(
    raw_win: Any,
    *,
    cycle_hours: float,
    now: Optional[dt.datetime] = None,
) -> Optional[Dict[str, Any]]:
    if not isinstance(raw_win, dict):
        return None
    util = raw_win.get("utilization")
    resets_at = str(raw_win.get("resets_at") or "").strip()
    if util is None and not resets_at:
        return None

    now = now or _utc_now()
    rst_dt = _parse_iso(resets_at)
    sec_left = (rst_dt - now).total_seconds() if rst_dt else None
    auto_reset = False
    if sec_left is not None and sec_left <= 0:
        used_pct = 0.0
        rem_pct = 100.0
        auto_reset = True
    else:
        used_pct = round(max(0.0, min(100.0, float(util or 0.0))), 1)
        rem_pct = round(max(0.0, 100.0 - used_pct), 1)

    elapsed_pct = None
    pacing_label = "Ready"
    pacing_tone = "ok"
    if sec_left is not None and sec_left > 0 and cycle_hours > 0:
        hrs_left = sec_left / 3600.0
        hrs_elapsed = max(0.1, cycle_hours - hrs_left)
        elapsed_pct = round(min(100.0, (hrs_elapsed / cycle_hours) * 100.0), 1)
        if used_pct <= 2.0:
            pacing_label = "Full Tank Ready"
            pacing_tone = "ok"
        elif used_pct <= elapsed_pct * 1.10:
            pacing_label = "Sustainable Through Reset"
            pacing_tone = "ok"
        elif used_pct <= elapsed_pct * 1.55 or rem_pct >= 20.0:
            pacing_label = "Elevated Burn · Pace Opus Turns"
            pacing_tone = "warn"
        else:
            pacing_label = "High Burn · Near Cap"
            pacing_tone = "err"
    elif auto_reset:
        pacing_label = "Auto-Refilled 100%"
        pacing_tone = "ok"

    return {
        "used_pct": used_pct,
        "remaining_pct": rem_pct,
        "resets_at": resets_at,
        "resets_human": _fmt_countdown(sec_left),
        "resets_local": rst_dt.astimezone().strftime("%a %b %d · %I:%M %p") if rst_dt else "",
        "auto_reset": auto_reset,
        "elapsed_pct": elapsed_pct,
        "pacing_label": pacing_label,
        "pacing_tone": pacing_tone,
    }


def _normalize_oauth_usage_payload(
    raw: Dict[str, Any],
    *,
    status: str,
    fetched_at: str,
    subscription_type: str = "",
    rate_limit_tier: str = "",
    error: str = "",
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    now = now or _utc_now()
    ex_raw = raw.get("extra_usage") if isinstance(raw.get("extra_usage"), dict) else {}
    return {
        "status": status,
        "fetched_at": fetched_at,
        "subscription_type": subscription_type,
        "rate_limit_tier": rate_limit_tier,
        "five_hour": _normalize_quota_window(raw.get("five_hour"), cycle_hours=5.0, now=now),
        "seven_day": _normalize_quota_window(raw.get("seven_day"), cycle_hours=168.0, now=now),
        "seven_day_opus": _normalize_quota_window(raw.get("seven_day_opus"), cycle_hours=168.0, now=now),
        "seven_day_sonnet": _normalize_quota_window(raw.get("seven_day_sonnet"), cycle_hours=168.0, now=now),
        "extra_usage": {
            "is_enabled": bool(ex_raw.get("is_enabled", False)),
            "monthly_limit": ex_raw.get("monthly_limit"),
            "used_credits": ex_raw.get("used_credits"),
            "utilization_pct": ex_raw.get("utilization"),
        },
        "error": error,
    }


def probe_claude_oauth_usage(
    cfg: Dict[str, Any],
    *,
    cli_version: str = "",
    force: bool = False,
) -> Dict[str, Any]:
    """Rate-limit-safe probe of Anthropic OAuth 5H/7D usage quotas (zero tokens leaked)."""
    now_ts = time.time()
    ttl_sec = max(60, int(cfg.get("oauth_poll_ttl_sec") or 300))
    disk_cache = _read_json(CLAUDE_USAGE_CACHE_FILE)
    cached_ts = float(disk_cache.get("fetched_epoch") or 0.0)
    backoff_until = float(disk_cache.get("backoff_until_epoch") or 0.0)
    cached_raw = disk_cache.get("raw") if isinstance(disk_cache.get("raw"), dict) else {}

    cred = _load_claude_oauth_credential_record()
    profile_meta = _read_claude_account_profile_meta()
    sub_type = str(
        cred.get("subscriptionType")
        or disk_cache.get("subscription_type")
        or profile_meta.get("organization_type")
        or ""
    ).strip()
    rate_tier = str(
        cred.get("rateLimitTier")
        or disk_cache.get("rate_limit_tier")
        or profile_meta.get("rate_limit_tier")
        or ""
    ).strip()

    def _enrich_with_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
        if profile_meta.get("inferred_billing_day") is not None:
            payload["inferred_billing_day"] = profile_meta["inferred_billing_day"]
        if profile_meta.get("billing_type"):
            payload["billing_type"] = profile_meta["billing_type"]
        ex = payload.get("extra_usage")
        if isinstance(ex, dict) and not ex.get("is_enabled") and profile_meta.get("has_extra_usage_enabled") is True:
            ex["is_enabled"] = True
            if profile_meta.get("extra_usage_disabled_reason"):
                ex["disabled_reason"] = profile_meta["extra_usage_disabled_reason"]
        return payload

    if not cred.get("accessToken"):
        if cached_raw:
            return _enrich_with_profile(_normalize_oauth_usage_payload(
                cached_raw,
                status="cached",
                fetched_at=str(disk_cache.get("fetched_at") or ""),
                subscription_type=sub_type,
                rate_limit_tier=rate_tier,
            ))
        # Apply optional manual quota snapshot if user configured one
        mq = cfg.get("manual_quota") if isinstance(cfg.get("manual_quota"), dict) else {}
        if mq.get("five_h_used_pct") is not None or mq.get("seven_d_used_pct") is not None:
            man_raw = {
                "five_hour": {"utilization": mq.get("five_h_used_pct"), "resets_at": ""} if mq.get("five_h_used_pct") is not None else None,
                "seven_day": {"utilization": mq.get("seven_d_used_pct"), "resets_at": ""} if mq.get("seven_d_used_pct") is not None else None,
            }
            return _enrich_with_profile(_normalize_oauth_usage_payload(
                man_raw,
                status="manual_snapshot",
                fetched_at=str(mq.get("recorded_at") or ""),
                subscription_type=sub_type,
                rate_limit_tier=rate_tier,
            ))
        return _enrich_with_profile(_normalize_oauth_usage_payload(
            {},
            status="no_oauth_credentials",
            fetched_at="",
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
        ))

    # Check token expiry (ms epoch)
    expires_at = cred.get("expiresAt")
    if isinstance(expires_at, (int, float)) and expires_at > 1e12 and (expires_at / 1000.0) < now_ts:
        return _normalize_oauth_usage_payload(
            cached_raw,
            status="token_expired",
            fetched_at=str(disk_cache.get("fetched_at") or ""),
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
            error="OAuth token expired — open Claude Code or run `claude` to refresh.",
        )

    # Respect 429 backoff ALWAYS, and normal TTL when not forced (min 45s even on force)
    min_gap = 45.0 if force else float(ttl_sec)
    if now_ts < backoff_until or (cached_raw and (now_ts - cached_ts) < min_gap):
        return _enrich_with_profile(_normalize_oauth_usage_payload(
            cached_raw,
            status="rate_limited" if now_ts < backoff_until else "cached",
            fetched_at=str(disk_cache.get("fetched_at") or ""),
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
        ))

    token = str(cred.get("accessToken") or "").strip()
    # After an error, wait before the same token is tried again. A renewed token is tried at once.
    token_mark = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    failure = disk_cache.get("failure") if isinstance(disk_cache.get("failure"), dict) else {}
    if not force and failure.get("token_mark") == token_mark and 0 <= now_ts - float(failure.get("at") or 0.0) < USAGE_ERROR_RETRY_SEC:
        return _normalize_oauth_usage_payload(
            cached_raw,
            status=str(failure.get("status") or "error"),
            fetched_at=str(disk_cache.get("fetched_at") or ""),
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
            error=str(failure.get("error") or ""),
        )

    def _remember_failure(status: str, error: str) -> None:
        _write_json(
            CLAUDE_USAGE_CACHE_FILE,
            {**disk_cache, "failure": {"at": now_ts, "token_mark": token_mark, "status": status, "error": error}},
            chmod_private=True,
        )

    ua_ver = cli_version or "2.1.0"
    req = urllib.request.Request(
        CLAUDE_OAUTH_USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": CLAUDE_OAUTH_BETA_HEADER,
            "User-Agent": f"claude-code/{ua_ver}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        if not isinstance(body, dict):
            body = {}
        fetched_iso = _utc_now_iso()
        _write_json(
            CLAUDE_USAGE_CACHE_FILE,
            {
                "fetched_epoch": now_ts,
                "fetched_at": fetched_iso,
                "backoff_until_epoch": 0.0,
                "subscription_type": sub_type,
                "rate_limit_tier": rate_tier,
                "raw": body,
            },
            chmod_private=True,
        )
        return _enrich_with_profile(_normalize_oauth_usage_payload(
            body,
            status="live",
            fetched_at=fetched_iso,
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
        ))
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        if code == 429:
            _write_json(
                CLAUDE_USAGE_CACHE_FILE,
                {
                    **disk_cache,
                    "backoff_until_epoch": now_ts + 300.0,
                    "subscription_type": sub_type,
                    "rate_limit_tier": rate_tier,
                },
                chmod_private=True,
            )
            return _normalize_oauth_usage_payload(
                cached_raw,
                status="rate_limited",
                fetched_at=str(disk_cache.get("fetched_at") or ""),
                subscription_type=sub_type,
                rate_limit_tier=rate_tier,
                error="HTTP 429 rate-limited (backing off 5m).",
            )
        _remember_failure("token_expired" if code == 401 else "error", f"HTTP {code}")
        return _normalize_oauth_usage_payload(
            cached_raw,
            status="token_expired" if code == 401 else "error",
            fetched_at=str(disk_cache.get("fetched_at") or ""),
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
            error=f"HTTP {code}",
        )
    except Exception as exc:
        _remember_failure("cached" if cached_raw else "error", str(exc)[:140])
        return _normalize_oauth_usage_payload(
            cached_raw,
            status="cached" if cached_raw else "error",
            fetched_at=str(disk_cache.get("fetched_at") or ""),
            subscription_type=sub_type,
            rate_limit_tier=rate_tier,
            error=str(exc)[:140],
        )


# ---------------------------------------------------------------------------
# Local JSONL & stats-cache.json Transcript Analytics
# ---------------------------------------------------------------------------

def _empty_token_bucket() -> Dict[str, Any]:
    return {
        "calls": 0,
        "input": 0,
        "cache_write": 0,
        "cache_read": 0,
        "output": 0,
        "non_cached": 0,
        "total": 0,
        "est_usd": 0.0,
        "peak_ctx": 0,
        "sessions_set": set(),
    }


def _iter_claude_jsonl_files(claude_dir: Path, cutoff_epoch: float) -> List[Tuple[str, Path]]:
    out: List[Tuple[str, Path]] = []
    seen_paths: set[Path] = set()
    projects_dir = claude_dir / "projects"
    if projects_dir.is_dir():
        try:
            for proj_entry in projects_dir.iterdir():
                if not proj_entry.is_dir():
                    continue
                proj_name = decode_claude_project_name(proj_entry.name)
                try:
                    for f in proj_entry.rglob("*.jsonl"):
                        try:
                            st = f.stat()
                            if st.st_mtime >= cutoff_epoch and st.st_size > 0 and f not in seen_paths:
                                seen_paths.add(f)
                                out.append((proj_name, f))
                        except OSError:
                            continue
                except OSError:
                    continue
        except OSError:
            pass

    # Also scan Claude Desktop bundled claude-code-sessions when scanning the default user dir
    if claude_dir == CLAUDE_CODE_DIR:
        desk_sessions = CLAUDE_DESKTOP_DIR / "claude-code-sessions"
        if desk_sessions.is_dir():
            try:
                for f in desk_sessions.rglob("*.jsonl"):
                    try:
                        st = f.stat()
                        if st.st_mtime >= cutoff_epoch and st.st_size > 0 and f not in seen_paths:
                            seen_paths.add(f)
                            out.append(("Claude Desktop", f))
                    except OSError:
                        continue
            except OSError:
                pass
    return out


def _parse_claude_jsonl_file(project: str, path: Path) -> List[Dict[str, Any]]:
    """Parse one Claude Code JSONL transcript, deduplicating streaming chunks by message ID."""
    deduped: Dict[str, Dict[str, Any]] = {}
    fallback_seq = 0
    default_sid = path.stem

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                msg = obj.get("message")
                if not isinstance(msg, dict):
                    continue
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue

                inp = int(usage.get("input_tokens") or 0)
                cw = int(usage.get("cache_creation_input_tokens") or 0)
                cr = int(usage.get("cache_read_input_tokens") or 0)
                out_t = int(usage.get("output_tokens") or 0)
                if (inp + cw + cr + out_t) <= 0:
                    continue

                sid = str(obj.get("sessionId") or default_sid)
                mid = str(msg.get("id") or obj.get("requestId") or obj.get("uuid") or "")
                if not mid:
                    fallback_seq += 1
                    mid = f"anon-{fallback_seq}"
                key = f"{sid}:{mid}"

                ts = str(obj.get("timestamp") or "")
                model = str(msg.get("model") or obj.get("model") or "claude-sonnet")
                cwd = str(obj.get("cwd") or "")
                eff_proj = project
                if cwd:
                    m_p = re.search(r"[/\\]projects[/\\]([^/\\]+)", cwd, re.IGNORECASE)
                    if m_p:
                        eff_proj = m_p.group(1)

                prev = deduped.get(key)
                if prev is None:
                    deduped[key] = {
                        "message_id": mid,
                        "session_id": sid,
                        "project": eff_proj,
                        "model": model,
                        "ts": ts,
                        "input": inp,
                        "cache_write": cw,
                        "cache_read": cr,
                        "output": out_t,
                    }
                else:
                    # Streaming chunks repeat cumulative counts; keep highest counters per message ID
                    prev["input"] = max(prev["input"], inp)
                    prev["cache_write"] = max(prev["cache_write"], cw)
                    prev["cache_read"] = max(prev["cache_read"], cr)
                    prev["output"] = max(prev["output"], out_t)
                    if ts and (not prev["ts"] or ts > prev["ts"]):
                        prev["ts"] = ts
                    if model and prev["model"] == "claude-sonnet":
                        prev["model"] = model
    except Exception:
        return []

    return list(deduped.values())


def _claude_file_records(project: str, path: Path) -> Tuple[List[Dict[str, Any]], float]:
    """Return a transcript's records and its mtime. Reads the file only if it changed."""
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size, project)
    known = _PARSED_FILES.get(path)
    if known is None or known[0] != stamp:
        known = (stamp, _parse_claude_jsonl_file(project, path))
        _PARSED_FILES[path] = known
    return known[1], st.st_mtime


def scan_claude_local_usage(
    claude_dir: Optional[Path] = None,
    *,
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """Scan local Claude Code JSONL transcripts + stats-cache.json into Bitflux token series."""
    cdir = claude_dir or CLAUDE_CODE_DIR
    now = now or _utc_now()
    cut_30d = (now - dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_14d = (now - dt.timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_7d = (now - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_24h = (now - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_5h = (now - dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    mtime_cutoff = (now - dt.timedelta(days=32)).timestamp()

    windows: Dict[str, Dict[str, Any]] = {k: _empty_token_bucket() for k in ("5h", "24h", "7d", "30d")}
    by_project_7d: Dict[str, Dict[str, Any]] = defaultdict(_empty_token_bucket)
    by_project_24h: Dict[str, Dict[str, Any]] = defaultdict(_empty_token_bucket)
    by_project_5h: Dict[str, Dict[str, Any]] = defaultdict(_empty_token_bucket)
    by_model_7d: Dict[str, Dict[str, Any]] = defaultdict(_empty_token_bucket)
    ctx_hist_7d = [
        {"label": lbl, "min": lo, "max": hi, "calls": 0, "total": 0, "non_cached": 0}
        for (lbl, lo, hi) in CONTEXT_BUCKETS
    ]

    hourly_map: Dict[str, Dict[str, Any]] = {}
    for i in range(23, -1, -1):
        h_dt = (now - dt.timedelta(hours=i)).replace(minute=0, second=0, microsecond=0)
        hk = h_dt.strftime("%Y-%m-%dT%H:00Z")
        hourly_map[hk] = {
            "hour_utc": hk,
            "label": h_dt.astimezone().strftime("%I%p").lstrip("0") or "12AM",
            "input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "calls": 0,
        }

    daily_map: Dict[str, Dict[str, Any]] = {}
    for i in range(13, -1, -1):
        d_dt = (now - dt.timedelta(days=i)).astimezone().date()
        dk = d_dt.isoformat()
        daily_map[dk] = {
            "date": dk,
            "label": d_dt.strftime("%b %d"),
            "input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "calls": 0,
        }

    sessions_meta: Dict[str, Dict[str, Any]] = {}
    host = _self_host()
    files = _iter_claude_jsonl_files(cdir, mtime_cutoff)

    def _acc(b: Dict[str, Any], sid: str, inp: int, cw: int, cr: int, out_t: int, ctx: int, usd: float) -> None:
        tot = inp + cw + cr + out_t
        nc = inp + cw + out_t
        b["calls"] += 1
        b["input"] += inp
        b["cache_write"] += cw
        b["cache_read"] += cr
        b["output"] += out_t
        b["non_cached"] += nc
        b["total"] += tot
        b["est_usd"] += usd
        if ctx > b["peak_ctx"]:
            b["peak_ctx"] = ctx
        b["sessions_set"].add(sid)

    loaded: List[Tuple[float, str, Path, List[Dict[str, Any]]]] = []
    for proj, fpath in files:
        try:
            records, mtime = _claude_file_records(proj, fpath)
        except OSError:  # deleted since it was listed
            continue
        loaded.append((mtime, proj, fpath, records))
    for gone in set(_PARSED_FILES) - {item[2] for item in loaded}:
        _PARSED_FILES.pop(gone, None)
    loaded.sort(key=lambda item: (item[0], str(item[2])))

    # A resumed or forked session starts with a copy of the older messages. Count each message once.
    seen_messages: set[str] = set()
    for mtime, proj, _, records in loaded:
        fallback_ts = dt.datetime.fromtimestamp(mtime, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for rec in records:
            if not rec["message_id"].startswith("anon-"):
                if rec["message_id"] in seen_messages:
                    continue
                seen_messages.add(rec["message_id"])
            ts = rec["ts"] or fallback_ts
            ev_dt = _parse_iso(ts)
            if ev_dt is None:
                continue
            ts_norm = ev_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            if ts_norm < cut_30d:
                continue

            sid = rec["session_id"]
            p_name = rec["project"] or proj
            mod = rec["model"]
            inp, cw, cr, out_t = rec["input"], rec["cache_write"], rec["cache_read"], rec["output"]
            ctx = inp + cw + cr
            tot = ctx + out_t
            usd = estimate_claude_api_usd(mod, inp, cw, cr, out_t)

            _acc(windows["30d"], sid, inp, cw, cr, out_t, ctx, usd)

            ss = sessions_meta.get(sid)
            if ss is None:
                ss = {
                    "session_id": sid,
                    "session_short": sid[:8],
                    "host": host,
                    "project": p_name,
                    "model": format_claude_model_label(mod),
                    "calls": 0,
                    "total": 0,
                    "est_api_usd": 0.0,
                    "last_active": ts_norm,
                }
                sessions_meta[sid] = ss
            ss["calls"] += 1
            ss["total"] += tot
            ss["est_api_usd"] = round(ss["est_api_usd"] + usd, 4)
            if ts_norm > ss["last_active"]:
                ss["last_active"] = ts_norm
                ss["model"] = format_claude_model_label(mod)

            if ts_norm >= cut_14d:
                dk = ev_dt.astimezone().date().isoformat()
                dbk = daily_map.get(dk)
                if dbk is not None:
                    dbk["calls"] += 1
                    dbk["input"] += inp
                    dbk["cache_write"] += cw
                    dbk["cache_read"] += cr
                    dbk["output"] += out_t

            if ts_norm >= cut_7d:
                _acc(windows["7d"], sid, inp, cw, cr, out_t, ctx, usd)
                _acc(by_project_7d[p_name], sid, inp, cw, cr, out_t, ctx, usd)
                _acc(by_model_7d[mod], sid, inp, cw, cr, out_t, ctx, usd)
                for cb in ctx_hist_7d:
                    if cb["min"] <= ctx < cb["max"]:
                        cb["calls"] += 1
                        cb["total"] += tot
                        cb["non_cached"] += (inp + cw + out_t)
                        break

            if ts_norm >= cut_24h:
                _acc(windows["24h"], sid, inp, cw, cr, out_t, ctx, usd)
                _acc(by_project_24h[p_name], sid, inp, cw, cr, out_t, ctx, usd)
                hk = ev_dt.replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00Z")
                hbk = hourly_map.get(hk)
                if hbk is not None:
                    hbk["calls"] += 1
                    hbk["input"] += inp
                    hbk["cache_write"] += cw
                    hbk["cache_read"] += cr
                    hbk["output"] += out_t

            if ts_norm >= cut_5h:
                _acc(windows["5h"], sid, inp, cw, cr, out_t, ctx, usd)
                _acc(by_project_5h[p_name], sid, inp, cw, cr, out_t, ctx, usd)

    def _finalize_bucket(b: Dict[str, Any], hours_span: float) -> Dict[str, Any]:
        inp, cw, cr, out_t = b["input"], b["cache_write"], b["cache_read"], b["output"]
        denom = inp + cw + cr
        hit_pct = round(100.0 * cr / denom, 1) if denom > 0 else 0.0
        reuse_x = round(denom / max(1, inp + cw), 1) if (inp + cw) > 0 else 1.0
        return {
            "sessions": len(b["sessions_set"]),
            "calls": b["calls"],
            "input": inp,
            "cache_write": cw,
            "cache_read": cr,
            "output": out_t,
            "non_cached": b["non_cached"],
            "total": b["total"],
            "cache_hit_pct": hit_pct,
            "cache_reuse_x": reuse_x,
            "peak_ctx": b["peak_ctx"],
            "est_api_usd": round(b["est_usd"], 2),
            "tokens_per_hr": round(b["total"] / max(1.0, hours_span)),
        }

    win_out = {
        "5h": _finalize_bucket(windows["5h"], 5.0),
        "24h": _finalize_bucket(windows["24h"], 24.0),
        "7d": _finalize_bucket(windows["7d"], 168.0),
        "30d": _finalize_bucket(windows["30d"], 720.0),
    }

    def _finalize_group(gmap: Dict[str, Dict[str, Any]], grand_tot: int, *, is_model: bool = False) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for k, b in gmap.items():
            denom = b["input"] + b["cache_write"] + b["cache_read"]
            hit = round(100.0 * b["cache_read"] / denom, 1) if denom > 0 else 0.0
            row: Dict[str, Any] = {
                "key": k,
                "label": format_claude_model_label(k) if is_model else k,
                "sessions": len(b["sessions_set"]),
                "calls": b["calls"],
                "input": b["input"],
                "cache_write": b["cache_write"],
                "cache_read": b["cache_read"],
                "output": b["output"],
                "non_cached": b["non_cached"],
                "total": b["total"],
                "share_pct": round(100.0 * b["total"] / grand_tot, 1) if grand_tot > 0 else 0.0,
                "cache_hit_pct": hit,
                "peak_ctx": b["peak_ctx"],
                "est_api_usd": round(b["est_usd"], 2),
            }
            if is_model:
                row["quota_weight"] = _claude_model_rates(k)[4]
            rows.append(row)
        rows.sort(key=lambda r: r["total"], reverse=True)
        return rows

    tot7 = win_out["7d"]["total"]
    for cb in ctx_hist_7d:
        cb["share_pct"] = round(100.0 * cb["total"] / tot7, 1) if tot7 > 0 else 0.0

    daily_series = []
    for d in daily_map.values():
        dtot = d["input"] + d["cache_write"] + d["cache_read"] + d["output"]
        dden = d["input"] + d["cache_write"] + d["cache_read"]
        daily_series.append({
            **d,
            "total": dtot,
            "cache_hit_pct": round(100.0 * d["cache_read"] / dden, 1) if dden > 0 else 0.0,
        })

    hourly_series = []
    for h in hourly_map.values():
        htot = h["input"] + h["cache_write"] + h["cache_read"] + h["output"]
        hden = h["input"] + h["cache_write"] + h["cache_read"]
        hourly_series.append({
            **h,
            "total": htot,
            "cache_hit_pct": round(100.0 * h["cache_read"] / hden, 1) if hden > 0 else 0.0,
        })

    recent_sessions = sorted(sessions_meta.values(), key=lambda x: x["last_active"], reverse=True)[:12]
    for rs in recent_sessions:
        rs["est_api_usd"] = round(rs["est_api_usd"], 2)

    # Supplementary lifetime stats from ~/.claude/stats-cache.json when available
    stats_cache = _read_json(cdir / "stats-cache.json")
    stats_summary: Dict[str, Any] = {}
    if stats_cache:
        stats_summary = {
            "total_sessions": int(stats_cache.get("totalSessions") or 0),
            "total_messages": int(stats_cache.get("totalMessages") or 0),
            "first_session_date": str(stats_cache.get("firstSessionDate") or ""),
            "last_computed_date": str(stats_cache.get("lastComputedDate") or ""),
        }

    return {
        "files_scanned": len(files),
        "windows": win_out,
        "projects_by_window": {
            "5h": _finalize_group(by_project_5h, win_out["5h"]["total"])[:16],
            "24h": _finalize_group(by_project_24h, win_out["24h"]["total"])[:16],
            "7d": _finalize_group(by_project_7d, tot7)[:18],
        },
        "by_project": _finalize_group(by_project_7d, tot7)[:18],
        "by_model": _finalize_group(by_model_7d, tot7, is_model=True),
        "context_buckets": ctx_hist_7d,
        "daily_14d": daily_series,
        "hourly_24h": hourly_series,
        "recent_sessions": recent_sessions,
        "stats_cache": stats_summary,
    }


# ---------------------------------------------------------------------------
# Smart Advisor & Multi-Provider Subscription Portfolio
# ---------------------------------------------------------------------------

def _inferred_plan_meta(cfg: Dict[str, Any], quota: Dict[str, Any], today: Optional[dt.date] = None) -> Dict[str, Any]:
    tier = str(cfg.get("plan_tier") or "evaluating").lower()
    sub_type = str(quota.get("subscription_type") or "").lower()
    rate_tier = str(quota.get("rate_limit_tier") or "").lower()

    # Auto-detect live OAuth plan tier if user left config in "evaluating"
    effective_tier = tier
    if tier == "evaluating":
        if "20x" in rate_tier:
            effective_tier = "max_20x"
        elif "5x" in rate_tier or "max" in sub_type:
            effective_tier = "max_5x"
        elif "pro" in sub_type:
            effective_tier = "pro"
        elif "team" in sub_type:
            effective_tier = "team"

    cat = CLAUDE_PLAN_CATALOG.get(effective_tier, CLAUDE_PLAN_CATALOG["evaluating"])
    monthly_cost = float(cfg.get("monthly_cost_usd") or 0.0)
    if monthly_cost <= 0.0 and effective_tier != "evaluating" and tier == "evaluating":
        monthly_cost = float(cat["monthly_usd"])

    bday = cfg.get("billing_day")
    if bday is None and quota.get("inferred_billing_day") is not None:
        bday = quota.get("inferred_billing_day")
    next_renewal_date = ""
    days_until_renewal = None
    if bday is not None:
        next_renewal_date, days_until_renewal = _next_monthly_date(int(bday), today=today)

    status = str(cfg.get("subscription_status") or "evaluating").lower()
    if status == "evaluating" and effective_tier not in ("evaluating", "free") and (
        quota.get("status") == "live" or str(quota.get("billing_type") or "").lower() == "stripe_subscription"
    ):
        status = "active"

    return {
        "plan_tier": effective_tier,
        "configured_tier": tier,
        "plan_label": cfg.get("plan_label") if tier != "evaluating" else cat["label"],
        "badge": cat["badge"],
        "monthly_cost_usd": round(monthly_cost, 2),
        "billing_day": bday,
        "next_renewal_date": next_renewal_date,
        "days_until_renewal": days_until_renewal,
        "status": status,
        "extra_usage_guard": bool(cfg.get("extra_usage_guard", True)),
        "notes": str(cfg.get("notes") or ""),
    }


def build_claude_suggestions(
    runtime: Dict[str, Any],
    quota: Dict[str, Any],
    tokens: Dict[str, Any],
    plan: Dict[str, Any],
) -> List[Dict[str, Any]]:
    suggestions: List[Dict[str, Any]] = []
    w7 = (tokens.get("windows") or {}).get("7d") or {}
    w30 = (tokens.get("windows") or {}).get("30d") or {}
    tot7 = int(w7.get("total") or 0)
    api30 = float(w30.get("est_api_usd") or 0.0)
    api7 = float(w7.get("est_api_usd") or 0.0)

    # 1. Onboarding / Live Quota Auth Guidance
    q_status = str(quota.get("status") or "")
    if q_status == "no_oauth_credentials":
        has_desk = bool(runtime.get("desktop_installed"))
        has_cli = bool(runtime.get("cli_installed"))
        suggestions.append({
            "id": "claude-connect-telemetry",
            "priority": "medium",
            "icon": "sparkles",
            "category": "Live Quota Setup",
            "est_savings": "Live 5H & 7D Gauges",
            "title": (
                "Claude Desktop Ready — Link Claude Code CLI for Live 5H/7D Quota & Token Telemetry"
                if has_desk and not has_cli
                else "Sign In to Standalone Claude Code (`claude auth login`) for Live 5H/7D Gauges & Headless Peer"
            ),
            "plain_english": (
                "Claude Desktop is installed! Bitflux automatically reads live 5-hour/7-day rate limits "
                "and per-project token transcripts as soon as Claude Code has a local OAuth session in ~/.claude/."
                if not has_cli
                else "Claude Code transcripts are already live, and running `claude auth login` once in a terminal populates ~/.claude/.credentials.json for live 5H/7D quota meters and headless claude-peer runs."
            ),
            "technical_detail": (
                "Install CLI with `omarchy install ai cli claude` (optional) and sign in via `claude auth login` "
                "so ~/.claude/.credentials.json & ~/.claude/projects/*.jsonl populate live gauges automatically."
                if not has_cli
                else "Run `claude auth login` in a terminal to store claudeAiOauth in ~/.claude/.credentials.json."
            ),
            "action_label": "Copy CLI Install" if not has_cli else "Copy Auth Login",
            "action_copy": "omarchy install ai cli claude" if not has_cli else "claude auth login",
        })

    # 2. Extra Usage Overdraft Alert
    ex = quota.get("extra_usage") or {}
    if ex.get("is_enabled"):
        suggestions.append({
            "id": "claude-extra-usage-alert",
            "priority": "high",
            "icon": "shield",
            "category": "Overdraft Guard",
            "est_savings": "$0 Overage Cap",
            "title": "Claude Extra Usage (Pay-Per-Token Overage) Is Enabled",
            "plain_english": (
                "Extra Usage lets Anthropic bill pay-as-you-go charges if your 5-hour or 7-day subscription tank hits 100%."
            ),
            "technical_detail": (
                f"Used credits: {ex.get('used_credits') or 0} / limit: {ex.get('monthly_limit') or 'unset'}. "
                "Disable Extra Usage in claude.ai/settings/billing if you want a strict $0 hard stop."
            ),
            "action_label": "Billing Settings",
            "action_copy": "https://claude.ai/settings/billing",
        })

    # 3. Subscription Tier Right-Sizing & ROI
    monthly_cost = float(plan.get("monthly_cost_usd") or 0.0)
    proj_monthly_api = round(max(api30, api7 * 4.28), 2)
    if proj_monthly_api > 0:
        if proj_monthly_api <= 35.0:
            rec_tier = "Claude Pro ($20/mo)"
        elif proj_monthly_api <= 180.0:
            rec_tier = "Claude Max 5× ($100/mo)"
        else:
            rec_tier = "Claude Max 20× ($200/mo)"
        roi_x = round(proj_monthly_api / monthly_cost, 1) if monthly_cost > 0 else None
        suggestions.append({
            "id": "claude-tier-roi",
            "priority": "ok" if (roi_x is None or roi_x >= 1.5) else "medium",
            "icon": "vault",
            "category": "Subscription ROI",
            "est_savings": f"{roi_x}× API Value" if roi_x else f"~${proj_monthly_api:.0f}/mo API eq",
            "title": f"Projected Claude API Value ~${proj_monthly_api:,.0f}/mo — Sweet Spot: {rec_tier}",
            "plain_english": (
                f"Based on your local Claude transcripts (${api7:,.2f} API eq in 7d), "
                f"{rec_tier} gives the highest dollar-for-dollar quota efficiency."
            ),
            "technical_detail": (
                f"7D API eq: ${api7:,.2f} · 30D API eq: ${api30:,.2f} · Configured plan: {plan.get('plan_label')} (${monthly_cost:,.2f}/mo)."
            ),
            "action_label": "Configure Plan",
            "action_copy": "",
        })

    # 4. Prompt Cache Write Churn vs Cache Hit Rate
    if tot7 > 0:
        hit7 = float(w7.get("cache_hit_pct") or 0.0)
        cw7 = int(w7.get("cache_write") or 0)
        inp7 = int(w7.get("input") or 0)
        cw_share = round(100.0 * cw7 / max(1, inp7 + cw7 + int(w7.get("cache_read") or 0)), 1)
        suggestions.append({
            "id": "claude-prompt-cache-hygiene",
            "priority": "medium" if (hit7 < 75.0 or cw_share > 25.0) else "ok",
            "icon": "zap",
            "category": "Prompt Cache Hygiene",
            "est_savings": f"{w7.get('cache_reuse_x', 1.0)}× Reuse ({hit7}% Hit)",
            "title": f"Claude Prompt Cache Hit Rate {hit7}% (Cache Writes {cw_share}% of Context)",
            "plain_english": (
                "Anthropic charges 1.25× to write new prompt cache blocks and only 0.1× to read them. "
                "Anthropic's ephemeral cache expires after ~5 minutes of idle time — batch follow-ups before stepping away."
            ),
            "technical_detail": (
                f"7D Fresh: {inp7:,} · Cache Write: {cw7:,} · Cache Read: {int(w7.get('cache_read') or 0):,} · Output: {int(w7.get('output') or 0):,}."
            ),
            "action_label": "Copy /compact",
            "action_copy": "/compact",
        })

    # 5. Opus vs Sonnet Right-Sizing
    by_model = tokens.get("by_model") or []
    opus_share = sum(float(m.get("share_pct") or 0.0) for m in by_model if "opus" in str(m.get("key") or "").lower())
    if tot7 > 0 and opus_share >= 55.0:
        suggestions.append({
            "id": "claude-opus-rightsizing",
            "priority": "high",
            "icon": "cpu",
            "category": "Model Right-Sizing",
            "est_savings": "~2.5×–5× Weekly Tank",
            "title": f"Claude Opus Accounts for {opus_share:.1f}% of 7-Day Token Volume",
            "plain_english": (
                "Opus drains Claude's 5-hour and 7-day subscription caps much faster than Sonnet. "
                "Use `/model sonnet` for routine edits & tests and reserve Opus for deep architecture or hard bugs."
            ),
            "technical_detail": (
                "Switch mid-session in Claude Code with `/model sonnet` or `/model opus`."
            ),
            "action_label": "Copy /model sonnet",
            "action_copy": "/model sonnet",
        })

    return suggestions


def build_subscription_portfolio(
    claude_plan: Dict[str, Any],
    credits_cfg: Optional[Dict[str, Any]] = None,
    analytics_accounts: Optional[List[Dict[str, Any]]] = None,
    today: Optional[dt.date] = None,
) -> Dict[str, Any]:
    """Unified renewal & cost calendar across Tri-Ultra (U1/U2/U3) + Claude."""
    today = today or dt.date.today()
    colab_cfg = (credits_cfg or {}).get("colab") or {}
    scheds = colab_cfg.get("slot_schedules") or {}
    accts_by_slot = {str(a.get("slot") or ""): a for a in (analytics_accounts or []) if isinstance(a, dict)}

    items: List[Dict[str, Any]] = []
    for slot_key, badge, default_label, default_day in (
        ("primary", "U1", "Google AI Ultra 1", 1),
        ("secondary", "U2", "Google AI Ultra 2", 1),
        ("tertiary", "U3", "Google AI Ultra 3", 1),
    ):
        sc = scheds.get(slot_key) if isinstance(scheds.get(slot_key), dict) else {}
        acct = accts_by_slot.get(slot_key) or {}
        if not sc and not acct:
            continue
        bday = int(sc.get("billing_day") or sc.get("grant_day") or default_day)
        next_dt, days_left = _next_monthly_date(bday, today=today)
        status = str(sc.get("subscription_status") or "active").lower()
        cost = sc.get("monthly_cost_usd")
        cost_val = float(cost) if cost is not None else 0.0
        items.append({
            "id": slot_key,
            "provider": "google",
            "badge": str(acct.get("badge") or badge),
            "label": str(acct.get("label") or default_label),
            "status": status,
            "billing_day": bday,
            "next_renewal_date": next_dt,
            "days_until_renewal": days_left,
            "monthly_cost_usd": round(cost_val, 2),
            "weekly_left_pct": acct.get("weekly_left_pct"),
            "colab_cu": (acct.get("colab") or {}).get("balance_cu"),
            "gcloud_usd": (acct.get("gcloud") or {}).get("remaining_usd"),
            "urgent": status == "active" and days_left <= 5,
        })

    items.append({
        "id": "claude",
        "provider": "anthropic",
        "badge": str(claude_plan.get("badge") or "CLAUDE"),
        "label": str(claude_plan.get("plan_label") or "Claude"),
        "status": str(claude_plan.get("status") or "evaluating"),
        "billing_day": claude_plan.get("billing_day"),
        "next_renewal_date": claude_plan.get("next_renewal_date") or "",
        "days_until_renewal": claude_plan.get("days_until_renewal"),
        "monthly_cost_usd": float(claude_plan.get("monthly_cost_usd") or 0.0),
        "weekly_left_pct": None,
        "colab_cu": None,
        "gcloud_usd": None,
        "urgent": (
            claude_plan.get("status") == "active"
            and claude_plan.get("days_until_renewal") is not None
            and int(claude_plan["days_until_renewal"]) <= 5
        ),
    })

    active_monthly = round(sum(it["monthly_cost_usd"] for it in items if it["status"] == "active"), 2)
    next_urgent = sorted(
        [it for it in items if it["status"] == "active" and it["days_until_renewal"] is not None],
        key=lambda x: int(x["days_until_renewal"]),
    )
    return {
        "items": items,
        "active_monthly_total_usd": active_monthly,
        "next_charge": next_urgent[0] if next_urgent else None,
    }


# ---------------------------------------------------------------------------
# Local Collection & Peer Mesh Merge Entry Points
# ---------------------------------------------------------------------------

def collect_claude_local(force: bool = False) -> Dict[str, Any]:
    """Collect local Claude Desktop, Claude Code CLI, OAuth quotas, and JSONL token telemetry."""
    if not force:
        cached = _MEM_CACHE.get("claude_local")
        if cached and (time.monotonic() - cached[0]) < 6.0:
            return copy.deepcopy(cached[1])

    cfg = load_claude_config()
    runtime = detect_claude_runtime()
    quota = probe_claude_oauth_usage(cfg, cli_version=runtime.get("cli_version") or "", force=force)
    tokens = scan_claude_local_usage()
    plan = _inferred_plan_meta(cfg, quota)
    suggestions = build_claude_suggestions(runtime, quota, tokens, plan)

    payload = {
        "ok": True,
        "generated_at": _utc_now_iso(),
        "host": runtime["host"],
        "runtime": runtime,
        "hosts": [runtime],
        "plan": plan,
        "quota": quota,
        "tokens": tokens,
        "suggestions": suggestions,
        "config": cfg,
    }
    _MEM_CACHE["claude_local"] = (time.monotonic(), copy.deepcopy(payload))
    return payload


def merge_claude_fleet(
    local_claude: Dict[str, Any],
    peer_claudes: List[Dict[str, Any]],
    *,
    credits_cfg: Optional[Dict[str, Any]] = None,
    analytics_accounts: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Merge local and Peer Mesh Claude snapshots into a single unified Claude module payload."""
    merged = copy.deepcopy(local_claude or collect_claude_local(force=False))
    hosts_list: List[Dict[str, Any]] = []
    seen_hosts: set[str] = set()
    if isinstance(merged.get("runtime"), dict):
        hosts_list.append(merged["runtime"])
        seen_hosts.add(str(merged["runtime"].get("host") or ""))

    # Merge hosts, prefer best live OAuth quota across peers, and sum token windows/sessions
    best_quota = merged.get("quota") or {}
    q_rank = {"live": 4, "cached": 3, "rate_limited": 2, "manual_snapshot": 1, "token_expired": 0, "no_oauth_credentials": -1, "error": -2}

    tok = merged.setdefault("tokens", {})
    wins = tok.setdefault("windows", {})
    by_proj_map: Dict[str, Dict[str, Any]] = {p["key"]: copy.deepcopy(p) for p in (tok.get("by_project") or [])}
    by_mod_map: Dict[str, Dict[str, Any]] = {m["key"]: copy.deepcopy(m) for m in (tok.get("by_model") or [])}
    daily_idx = {d["date"]: d for d in (tok.get("daily_14d") or [])}
    hourly_idx = {h["hour_utc"]: h for h in (tok.get("hourly_24h") or [])}
    recent_sess: List[Dict[str, Any]] = list(tok.get("recent_sessions") or [])
    seen_sids = {(s.get("host"), s.get("session_id")) for s in recent_sess}

    for pc in peer_claudes or []:
        if not isinstance(pc, dict) or not pc.get("ok"):
            continue
        pr = pc.get("runtime")
        if isinstance(pr, dict):
            hname = str(pr.get("host") or pc.get("host") or "")
            if hname and hname not in seen_hosts:
                hosts_list.append(pr)
                seen_hosts.add(hname)
        pq = pc.get("quota") or {}
        if q_rank.get(str(pq.get("status") or ""), -9) > q_rank.get(str(best_quota.get("status") or ""), -9):
            best_quota = copy.deepcopy(pq)

        ptok = pc.get("tokens") or {}
        for wk in ("5h", "24h", "7d", "30d"):
            pw = (ptok.get("windows") or {}).get(wk)
            lw = wins.get(wk)
            if isinstance(pw, dict) and isinstance(lw, dict) and int(pw.get("calls") or 0) > 0:
                for fld in ("sessions", "calls", "input", "cache_write", "cache_read", "output", "non_cached", "total"):
                    lw[fld] = int(lw.get(fld) or 0) + int(pw.get(fld) or 0)
                lw["est_api_usd"] = round(float(lw.get("est_api_usd") or 0.0) + float(pw.get("est_api_usd") or 0.0), 2)
                lw["peak_ctx"] = max(int(lw.get("peak_ctx") or 0), int(pw.get("peak_ctx") or 0))
                denom = lw["input"] + lw["cache_write"] + lw["cache_read"]
                lw["cache_hit_pct"] = round(100.0 * lw["cache_read"] / denom, 1) if denom > 0 else 0.0
                lw["cache_reuse_x"] = round(denom / max(1, lw["input"] + lw["cache_write"]), 1) if (lw["input"] + lw["cache_write"]) > 0 else 1.0

        for p_item in ptok.get("by_project") or []:
            k = p_item.get("key")
            if not k:
                continue
            if k not in by_proj_map:
                by_proj_map[k] = copy.deepcopy(p_item)
            else:
                dst = by_proj_map[k]
                for fld in ("sessions", "calls", "input", "cache_write", "cache_read", "output", "non_cached", "total"):
                    dst[fld] = int(dst.get(fld) or 0) + int(p_item.get(fld) or 0)
                dst["est_api_usd"] = round(float(dst.get("est_api_usd") or 0.0) + float(p_item.get("est_api_usd") or 0.0), 2)
                dst["peak_ctx"] = max(int(dst.get("peak_ctx") or 0), int(p_item.get("peak_ctx") or 0))

        for m_item in ptok.get("by_model") or []:
            k = m_item.get("key")
            if not k:
                continue
            if k not in by_mod_map:
                by_mod_map[k] = copy.deepcopy(m_item)
            else:
                dst = by_mod_map[k]
                for fld in ("sessions", "calls", "input", "cache_write", "cache_read", "output", "non_cached", "total"):
                    dst[fld] = int(dst.get(fld) or 0) + int(m_item.get(fld) or 0)
                dst["est_api_usd"] = round(float(dst.get("est_api_usd") or 0.0) + float(m_item.get("est_api_usd") or 0.0), 2)

        for pd in ptok.get("daily_14d") or []:
            dst = daily_idx.get(pd.get("date"))
            if dst:
                for fld in ("calls", "input", "cache_write", "cache_read", "output", "total"):
                    dst[fld] = int(dst.get(fld) or 0) + int(pd.get(fld) or 0)

        for ph in ptok.get("hourly_24h") or []:
            dst = hourly_idx.get(ph.get("hour_utc"))
            if dst:
                for fld in ("calls", "input", "cache_write", "cache_read", "output", "total"):
                    dst[fld] = int(dst.get(fld) or 0) + int(ph.get(fld) or 0)

        for ps in ptok.get("recent_sessions") or []:
            skey = (ps.get("host"), ps.get("session_id"))
            if skey not in seen_sids:
                recent_sess.append(ps)
                seen_sids.add(skey)

    tot7 = int(((wins.get("7d") or {}).get("total")) or 0)
    proj_rows = sorted(by_proj_map.values(), key=lambda x: int(x.get("total") or 0), reverse=True)[:18]
    for r in proj_rows:
        r["share_pct"] = round(100.0 * int(r.get("total") or 0) / tot7, 1) if tot7 > 0 else 0.0
        den = int(r.get("input") or 0) + int(r.get("cache_write") or 0) + int(r.get("cache_read") or 0)
        r["cache_hit_pct"] = round(100.0 * int(r.get("cache_read") or 0) / den, 1) if den > 0 else 0.0
    mod_rows = sorted(by_mod_map.values(), key=lambda x: int(x.get("total") or 0), reverse=True)
    for r in mod_rows:
        r["share_pct"] = round(100.0 * int(r.get("total") or 0) / tot7, 1) if tot7 > 0 else 0.0
        den = int(r.get("input") or 0) + int(r.get("cache_write") or 0) + int(r.get("cache_read") or 0)
        r["cache_hit_pct"] = round(100.0 * int(r.get("cache_read") or 0) / den, 1) if den > 0 else 0.0

    tok["by_project"] = proj_rows
    tok["by_model"] = mod_rows
    tok["recent_sessions"] = sorted(recent_sess, key=lambda x: str(x.get("last_active") or ""), reverse=True)[:12]

    merged["hosts"] = hosts_list
    merged["quota"] = best_quota
    merged["plan"] = _inferred_plan_meta(merged.get("config") or load_claude_config(), best_quota)
    merged["suggestions"] = build_claude_suggestions(merged.get("runtime") or {}, best_quota, tok, merged["plan"])
    merged["subscription_portfolio"] = build_subscription_portfolio(
        merged["plan"],
        credits_cfg=credits_cfg,
        analytics_accounts=analytics_accounts,
    )
    # Stamp live Claude 7D remaining onto portfolio's Claude row if present
    c_7d = (best_quota.get("seven_day") or {}).get("remaining_pct")
    if c_7d is not None:
        for it in merged["subscription_portfolio"].get("items") or []:
            if it.get("id") == "claude":
                it["weekly_left_pct"] = c_7d
    return merged


if __name__ == "__main__":
    print(json.dumps(collect_claude_local(force=True), indent=2, ensure_ascii=False))
