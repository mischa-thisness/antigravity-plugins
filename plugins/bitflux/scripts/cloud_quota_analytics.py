#!/usr/bin/env python3
"""
Multi-Account (Tri-Ultra U1/U2/U3) AI Token & Quota Analytics Engine (`bitflux` v2.2.0).

Pure Python 3.9+ stdlib module providing:
  - Multi-account ("primary" U1 / "secondary" U2 / "tertiary" U3) Antigravity quota, 7D & 5H reset
    countdowns, deterministic post-reset rollover, reserve-floor protection, and
    4-node fleet alignment tracking (`~/.config/bitflux/account_ledger.json`).
  - Switch-interval attribution mapping every indexed LLM turn in
    `~/.config/command-deck/analytics.db` (or raw local Antigravity JSONL transcripts
    as fallback) to its active account slot (`primary` / `secondary` / `tertiary`).
  - Windowed token breakdowns (`5h`, `24h`, `7d`, `30d`), live burn velocity,
    per-project unified Token + Cloud Compute matrix, model-tier quota weight analysis,
    context-depth histograms, 24h hourly & 14d daily series, and data-driven
    Smart Token & Compute Optimization suggestions.

Strictly Zero-PII in source code: all account labels/emails and host topologies are
loaded dynamically at runtime from owner-only `~/.config/` files outside Git.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HOME = Path.home()
IS_WINDOWS = os.name == "nt"
IS_MAC = platform.system() == "Darwin"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

HUB_CONFIG_DIR = Path(
    os.environ.get("BITFLUX_DIR")
    or os.environ.get("COLAB_CLOUD_HUB_DIR")
    or str(HOME / ".config" / "bitflux")
)
LEGACY_HUB_CONFIG_DIR = HOME / ".config" / "colab-cloud-hub"
ACCOUNT_LEDGER_FILE = HUB_CONFIG_DIR / "account_ledger.json"
ACTIVE_SLOT_FILE = HUB_CONFIG_DIR / "active_slot.json"
SLOTS_CFG_HOMELAB = HOME / ".config" / "homelab" / "ultra_accounts.json"
SLOTS_CFG_LOCAL = HUB_CONFIG_DIR / "accounts.json"

COMMAND_DECK_DB = Path(os.environ.get("COMMAND_DECK_DB", str(HOME / ".config" / "command-deck" / "analytics.db")))
COMMAND_DECK_SCRIPTS = HOME / ".gemini" / "config" / "plugins" / "command-deck" / "scripts"
ULTRA_SWITCH_SCRIPT = HOME / ".local" / "bin" / "ultra-switch.py"
AGY_CONFIG_PATH = HOME / ".gemini" / "config" / "config.json"
MESH_PEERS_FILE = HOME / ".config" / "antigravity-mesh" / "peers.json"

EMAIL_RE = re.compile(r"Signed in as\s+([^\s(]+@[^\s(]+)", re.IGNORECASE)

# Approximate relative quota cost weights & reference API $/1M rates for efficiency analytics
MODEL_PRICE_PER_1M: Dict[str, Tuple[float, float, float, float]] = {
    # key_substr: (fresh_in_usd, cache_read_usd, out_usd, relative_quota_weight)
    "neon-xhigh": (2.50, 0.25, 15.00, 1.00),
    "neon-high": (2.00, 0.20, 12.00, 0.80),
    "neon-medium": (1.25, 0.125, 8.00, 0.50),
    "neon-low": (0.75, 0.075, 4.50, 0.30),
    "neon": (2.25, 0.225, 13.50, 0.90),
    "carbon": (1.80, 0.18, 10.50, 0.68),
    "hydrogen": (0.50, 0.05, 3.00, 0.22),
    "flash": (0.30, 0.03, 2.50, 0.14),
    "claude-opus": (3.50, 0.35, 18.00, 1.15),
    "claude": (3.00, 0.30, 15.00, 0.95),
    "gpt": (2.50, 0.25, 10.00, 0.85),
    "checkpoint": (0.50, 0.05, 3.00, 0.20),
    "default": (1.25, 0.125, 10.00, 0.55),
}

CONTEXT_BUCKETS: List[Tuple[str, int, int]] = [
    ("<32K", 0, 32_000),
    ("32K–64K", 32_000, 64_000),
    ("64K–128K", 64_000, 128_000),
    ("128K–256K", 128_000, 256_000),
    ("256K–512K", 256_000, 512_000),
    ("512K+", 512_000, 10**12),
]

_ANALYTICS_CACHE: Dict[str, Tuple[float, Any]] = {}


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


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def _self_host() -> str:
    cfg = _read_json(MESH_PEERS_FILE)
    if cfg.get("self"):
        return str(cfg["self"]).strip()
    return socket.gethostname().split(".")[0].strip().lower() or "localhost"


def format_model_label(model_id: str) -> str:
    m = (model_id or "").strip()
    if not m or m.lower() in ("unknown", "checkpoint"):
        return "Compaction Checkpoint"
    low = m.lower()
    mapping = {
        "gemini-4-neon-xhigh": "Gemini 4 Neon (XHigh)",
        "gemini-4-neon-high": "Gemini 4 Neon (High)",
        "gemini-4-neon-medium": "Gemini 4 Neon (Medium)",
        "gemini-4-neon-low": "Gemini 4 Neon (Low)",
        "gemini-4-carbon-high": "Gemini 4 Carbon (High)",
        "gemini-4-hydrogen-tiered-high": "Gemini 4 Hydrogen (Tiered)",
        "claude-sonnet-5-5-low": "Claude Sonnet 5.5 (Low)",
        "claude-opus-5-5-high": "Claude Opus 5.5 (High)",
    }
    if low in mapping:
        return mapping[low]
    if low.startswith("gemini-"):
        parts = m.split("-")
        tiers = {"xhigh": "XHigh", "high": "High", "medium": "Medium", "low": "Low", "max": "Max"}
        suffix = ""
        if len(parts) >= 3 and parts[-1].lower() in tiers:
            suffix = f" ({tiers[parts[-1].lower()]})"
            parts = parts[:-1]
        base = " ".join(p.capitalize() if not p[0].isdigit() else p for p in parts if p)
        return f"{base}{suffix}"
    return m


def _model_rates(model_id: str) -> Tuple[float, float, float, float]:
    low = (model_id or "").lower()
    for key in (
        "neon-xhigh", "neon-high", "neon-medium", "neon-low", "neon",
        "carbon", "hydrogen", "flash", "claude-opus", "claude", "gpt", "checkpoint",
    ):
        if key in low:
            return MODEL_PRICE_PER_1M[key]
    return MODEL_PRICE_PER_1M["default"]


def _estimate_usd(model_id: str, inp: int, cache: int, out: int) -> float:
    r_in, r_ca, r_out, _ = _model_rates(model_id)
    return (inp * r_in + cache * r_ca + out * r_out) / 1_000_000.0


SLOT_ORDER: Tuple[str, ...] = ("primary", "secondary", "tertiary")
SLOT_DEFAULTS: Dict[str, Tuple[str, str, str, str]] = {
    # slot_key: (badge, label, role, default_gcloud_config)
    "primary": ("U1", "Primary Ultra", "Primary Subscription · Colab & GCP Main", "default"),
    "secondary": ("U2", "Secondary Ultra", "Secondary Overflow Subscription", "ultra-secondary"),
    "tertiary": ("U3", "Tertiary Ultra", "Tertiary Overflow Subscription", "ultra-tertiary"),
}
SLOT_PREFIX: Dict[str, str] = {"primary": "u1", "secondary": "u2", "tertiary": "u3"}


def _ordered_slot_keys(slots_dict: Dict[str, Any]) -> List[str]:
    keys = [k for k in SLOT_ORDER if k in slots_dict]
    for k in slots_dict:
        if k not in keys:
            keys.append(k)
    return keys or ["primary", "secondary"]


def load_accounts_definition() -> Dict[str, Any]:
    """Load configured Ultra account slots from ~/.config/homelab/ultra_accounts.json or local fallback."""
    cfg = _read_json(SLOTS_CFG_HOMELAB) or _read_json(SLOTS_CFG_LOCAL)
    slots_in = cfg.get("slots") if isinstance(cfg.get("slots"), dict) else {}
    out_slots: Dict[str, Dict[str, Any]] = {}
    for slot_key in SLOT_ORDER:
        def_badge, def_label, def_role, def_gc = SLOT_DEFAULTS[slot_key]
        raw = slots_in.get(slot_key) if isinstance(slots_in.get(slot_key), dict) else {}
        if slot_key in ("primary", "secondary") or raw:
            out_slots[slot_key] = {
                "slot": slot_key,
                "badge": str(raw.get("badge") or def_badge),
                "label": str(raw.get("label") or def_label),
                "role": str(raw.get("role") or def_role),
                "email": str(raw.get("email") or "").strip(),
                "gcloud_config": str(raw.get("gcloud_config") or def_gc),
                "gcloud_project": str(raw.get("gcloud_project") or ""),
            }
    return {
        "primary_reserve_pct": float(cfg.get("primary_reserve_pct", 2.0)),
        "slots": out_slots,
    }


def resolve_slot_for_email(email: str, acct_def: Optional[Dict[str, Any]] = None) -> str:
    em = (email or "").strip().lower()
    if not em:
        return "unknown"
    acct_def = acct_def or load_accounts_definition()
    slots = acct_def.get("slots") or {}
    for slot_key in _ordered_slot_keys(slots):
        s_em = str((slots.get(slot_key) or {}).get("email") or "").strip().lower()
        if s_em and s_em == em:
            return slot_key
    return "other"


def _probe_fleet_quotas(acct_def: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
    """Probe live 4-node / local Antigravity usage via ultra-switch.py or direct agy CLI."""
    now_mono = time.monotonic()
    cached = _ANALYTICS_CACHE.get("fleet_quotas")
    if not force and cached and (now_mono - cached[0]) < 18.0:
        return copy.deepcopy(cached[1])

    py = shutil.which("python") or shutil.which("python3") or sys.executable
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"

    if ULTRA_SWITCH_SCRIPT.is_file():
        try:
            proc = subprocess.run(
                [py, "-X", "utf8", str(ULTRA_SWITCH_SCRIPT), "status", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=14.0,
                creationflags=CREATE_NO_WINDOW,
                env=env,
            )
            out = (proc.stdout or "").strip()
            if out.startswith("{"):
                parsed = json.loads(out)
                if parsed.get("ok"):
                    _ANALYTICS_CACHE["fleet_quotas"] = (now_mono, copy.deepcopy(parsed))
                    return parsed
        except Exception:
            pass

    # Direct single-host agy CLI fallback
    agy_bin = shutil.which("agy") or str(HOME / ".local" / "bin" / ("agy.exe" if IS_WINDOWS else "agy"))
    host = _self_host()
    node_info: Dict[str, Any] = {
        "ok": True,
        "host": host,
        "os": platform.system().lower(),
        "authenticated": False,
        "account": "",
        "slot": "signed_out",
        "badge": "OUT",
        "weekly_left_pct": None,
        "weekly_reset": "",
        "five_h_left_pct": None,
        "five_h_reset": "",
        "claude_weekly_pct": None,
        "use_ai_credits": bool((_read_json(AGY_CONFIG_PATH).get("userSettings") or {}).get("useAiCredits", False)),
    }
    try:
        p_st = subprocess.run(
            [agy_bin, "login", "--status"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8.0, creationflags=CREATE_NO_WINDOW, env=env,
        )
        comb = f"{p_st.stdout or ''}\n{p_st.stderr or ''}"
        m = EMAIL_RE.search(comb)
        email = m.group(1).strip() if m else ""
        if p_st.returncode == 0 and (email or "signed in" in comb.lower()):
            slot_key = resolve_slot_for_email(email, acct_def)
            s_cfg = (acct_def.get("slots") or {}).get(slot_key) or {}
            def_badge = SLOT_DEFAULTS.get(slot_key, ("AGY", "", "", ""))[0]
            node_info["authenticated"] = True
            node_info["account"] = email
            node_info["slot"] = slot_key
            node_info["badge"] = s_cfg.get("badge") or def_badge
            p_us = subprocess.run(
                [agy_bin, "usage", "--json"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10.0, creationflags=CREATE_NO_WINDOW, env=env,
            )
            if p_us.returncode == 0 and (p_us.stdout or "").strip():
                ud = json.loads(p_us.stdout)
                for g in (ud.get("command") or {}).get("data", {}).get("groups") or []:
                    for b in g.get("buckets") or []:
                        bid = b.get("id", "")
                        pct = round(float(b.get("remaining_fraction", 1.0)) * 100.0, 1)
                        rst = str(b.get("reset_time") or "")
                        if bid == "gemini-weekly":
                            node_info["weekly_left_pct"] = pct
                            node_info["weekly_reset"] = rst
                        elif bid == "gemini-5h":
                            node_info["five_h_left_pct"] = pct
                            node_info["five_h_reset"] = rst
                        elif bid == "3p-weekly":
                            node_info["claude_weekly_pct"] = pct
    except Exception:
        pass

    fallback = {
        "ok": True,
        "self": host,
        "fleet_aligned": True,
        "active_slots": [node_info["slot"]] if node_info["authenticated"] else [],
        "primary_reserve_pct": acct_def.get("primary_reserve_pct", 2.0),
        "nodes": {host: node_info},
        "cloud": {},
    }
    _ANALYTICS_CACHE["fleet_quotas"] = (now_mono, copy.deepcopy(fallback))
    return fallback


def _update_account_ledger(
    acct_def: Dict[str, Any],
    fleet_probe: Dict[str, Any],
    colab_info: Dict[str, Any],
    gcloud_info: Dict[str, Any],
    treasury: Dict[str, Any],
) -> Dict[str, Any]:
    """Merge live quota, Tri-Ultra Colab, and Tri-Ultra GCloud readings into persistent account_ledger.json."""
    ledger = _read_json(ACCOUNT_LEDGER_FILE) or _read_json(LEGACY_HUB_CONFIG_DIR / "account_ledger.json")
    if not isinstance(ledger.get("slots"), dict):
        ledger["slots"] = {}
    if not isinstance(ledger.get("host_intervals"), dict):
        ledger["host_intervals"] = {}

    now_iso = _utc_now_iso()
    nodes = fleet_probe.get("nodes") if isinstance(fleet_probe.get("nodes"), dict) else {}
    configured_slots = _ordered_slot_keys(acct_def.get("slots") or {})
    valid_slots = set(configured_slots)

    # Initialize slot records cleanly
    for slot_key in configured_slots:
        s_def = (acct_def.get("slots") or {}).get(slot_key) or {}
        def_badge, def_label, def_role, def_gc = SLOT_DEFAULTS.get(slot_key, (slot_key.upper()[:3], slot_key.title(), "", f"ultra-{slot_key}"))
        cur = ledger["slots"].setdefault(slot_key, {})
        cur["slot"] = slot_key
        cur["badge"] = s_def.get("badge") or def_badge
        cur["label"] = s_def.get("label") or def_label
        cur["role"] = s_def.get("role") or def_role
        if s_def.get("email"):
            cur["email"] = s_def["email"]
        cur["gcloud_config"] = s_def.get("gcloud_config") or def_gc
        if s_def.get("gcloud_project"):
            cur["gcloud_project"] = s_def["gcloud_project"]

    # Update quotas & host_intervals from live fleet nodes
    for host_name, n in nodes.items():
        if not isinstance(n, dict) or not n.get("ok") or not n.get("authenticated"):
            continue
        slot_key = str(n.get("slot") or "")
        if slot_key not in valid_slots:
            slot_key = resolve_slot_for_email(str(n.get("account") or ""), acct_def)
        if slot_key not in valid_slots:
            continue

        rec = ledger["slots"][slot_key]
        if n.get("account") and not rec.get("email"):
            rec["email"] = str(n["account"])
        if n.get("weekly_left_pct") is not None:
            rec["weekly_left_pct"] = float(n["weekly_left_pct"])
            rec["last_probed_at"] = now_iso
            rec["last_probed_host"] = host_name
        if n.get("weekly_reset"):
            rec["weekly_reset"] = str(n["weekly_reset"])
        if n.get("five_h_left_pct") is not None:
            rec["five_h_left_pct"] = float(n["five_h_left_pct"])
        if n.get("five_h_reset"):
            rec["five_h_reset"] = str(n["five_h_reset"])
        if n.get("claude_weekly_pct") is not None:
            rec["claude_weekly_pct"] = float(n["claude_weekly_pct"])
        if "use_ai_credits" in n:
            rec["use_ai_credits"] = bool(n["use_ai_credits"])

        # Maintain chronological (host -> slot) switch intervals
        # Notice: if a fresh 7D window started at weekly_reset - 7d, we can infer exact activation start!
        inferred_start = now_iso
        rst_dt = _parse_iso(str(n.get("weekly_reset") or ""))
        if rst_dt is not None:
            cand_start = (rst_dt - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
            if cand_start <= now_iso:
                inferred_start = cand_start

        ivs: List[Dict[str, str]] = ledger["host_intervals"].setdefault(host_name, [])
        if not ivs:
            if slot_key != "primary" and inferred_start < now_iso:
                ivs.append({"slot": "primary", "start": "2026-01-01T00:00:00Z", "end": inferred_start})
                ivs.append({"slot": slot_key, "start": inferred_start, "end": ""})
            else:
                ivs.append({"slot": slot_key, "start": "2026-01-01T00:00:00Z", "end": ""})
        else:
            last_iv = ivs[-1]
            if last_iv.get("slot") != slot_key:
                boundary = inferred_start if (inferred_start > str(last_iv.get("start") or "")) else now_iso
                last_iv["end"] = boundary
                ivs.append({"slot": slot_key, "start": boundary, "end": ""})

    # Attach live per-slot Colab & GCloud telemetry onto EVERY owning account slot (U1/U2/U3)
    active_meta = _read_json(ACTIVE_SLOT_FILE) or _read_json(LEGACY_HUB_CONFIG_DIR / "active_slot.json")
    colab_by_slot = colab_info.get("by_slot") if isinstance(colab_info.get("by_slot"), dict) else {}
    if colab_by_slot:
        for sk, cslot in colab_by_slot.items():
            if sk not in valid_slots:
                continue
            c_rec = ledger["slots"][sk]
            c_rec["colab_authenticated"] = bool(cslot.get("authenticated"))
            c_rec["colab_auth_mode"] = str(cslot.get("auth_mode") or "unlinked")
            if cslot.get("authenticated"):
                if cslot.get("balance_cu") is not None:
                    c_rec["colab_balance_cu"] = float(cslot["balance_cu"])
                c_rec["colab_rate_cu_hr"] = float(cslot.get("usage_rate_cu_hr") or 0.0)
                c_rec["colab_sessions_count"] = len(cslot.get("sessions") or [])
                c_rec["colab_eligible_gpus"] = list(cslot.get("eligible_gpus") or [])
                c_rec["colab_updated_at"] = now_iso
    else:
        colab_email = str(colab_info.get("account") or "")
        colab_slot = resolve_slot_for_email(colab_email, acct_def) if colab_email else str(active_meta.get("colab_slot") or "primary")
        if colab_slot in valid_slots and colab_info.get("authenticated"):
            c_rec = ledger["slots"][colab_slot]
            if colab_info.get("balance_cu") is not None:
                c_rec["colab_balance_cu"] = float(colab_info["balance_cu"])
            c_rec["colab_rate_cu_hr"] = float(colab_info.get("usage_rate_cu_hr") or 0.0)
            c_rec["colab_sessions_count"] = len(colab_info.get("sessions") or [])
            c_rec["colab_eligible_gpus"] = list(colab_info.get("eligible_gpus") or [])
            c_rec["colab_updated_at"] = now_iso

    gc_by_slot = ((treasury.get("gcloud") or {}).get("by_slot")) or {}
    if gc_by_slot:
        for sk, gslot in gc_by_slot.items():
            if sk not in valid_slots:
                continue
            g_rec = ledger["slots"][sk]
            g_rec["gcloud_remaining_usd"] = float(gslot.get("remaining_usd") or 0.0)
            g_rec["gcloud_total_granted_usd"] = float(gslot.get("total_granted_usd") or 0.0)
            g_rec["gcloud_spend_usd"] = float(gslot.get("effective_spend_usd") or 0.0)
            g_rec["gcloud_project"] = str(gslot.get("project") or g_rec.get("gcloud_project") or "")
            g_rec["gcloud_live_burn_usd_hr"] = float(gslot.get("live_vm_burn_usd_hr") or 0.0)
            g_rec["gcloud_claim_status"] = str(gslot.get("credit_claim_status") or "")
            g_rec["gcloud_updated_at"] = now_iso
    else:
        gc_email = str(gcloud_info.get("account") or "")
        gc_slot = resolve_slot_for_email(gc_email, acct_def) if gc_email else str(active_meta.get("gcloud_slot") or "primary")
        if gc_slot in valid_slots and gcloud_info.get("authenticated"):
            g_rec = ledger["slots"][gc_slot]
            g_tr = (treasury.get("gcloud") or {})
            g_rec["gcloud_remaining_usd"] = float(g_tr.get("remaining_usd") or 0.0)
            g_rec["gcloud_total_granted_usd"] = float(g_tr.get("total_granted_usd") or 0.0)
            g_rec["gcloud_spend_usd"] = float(g_tr.get("effective_spend_usd") or 0.0)
            g_rec["gcloud_project"] = str(gcloud_info.get("project") or g_rec.get("gcloud_project") or "")
            g_rec["gcloud_live_burn_usd_hr"] = float(gcloud_info.get("live_vm_burn_usd_hr") or 0.0)
            g_rec["gcloud_updated_at"] = now_iso

    ledger["version"] = 1
    ledger["updated_at"] = now_iso
    _write_json(ACCOUNT_LEDGER_FILE, ledger)
    return ledger


def _slot_for_event(host: str, ts: str, host_intervals: Dict[str, List[Dict[str, str]]]) -> str:
    ivs = host_intervals.get(host)
    if not ivs:
        # Try any host interval table if peer synced
        for cand_ivs in host_intervals.values():
            if cand_ivs:
                ivs = cand_ivs
                break
    if not ivs:
        return "primary"
    for iv in reversed(ivs):
        st = str(iv.get("start") or "")
        en = str(iv.get("end") or "")
        if (not st or ts >= st) and (not en or ts < en):
            return str(iv.get("slot") or "primary")
    return "primary"


def _refresh_command_deck_index_fast() -> None:
    """Trigger incremental (<15ms warm) token transcript indexing if command-deck is present."""
    now_mono = time.monotonic()
    last = _ANALYTICS_CACHE.get("last_bt_index")
    if last and (now_mono - last[0]) < 12.0:
        return
    _ANALYTICS_CACHE["last_bt_index"] = (now_mono, True)
    bt_file = COMMAND_DECK_SCRIPTS / "burn_telemetry.py"
    if not bt_file.is_file():
        return
    try:
        if str(COMMAND_DECK_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(COMMAND_DECK_SCRIPTS))
        import burn_telemetry as bt  # type: ignore
        bt.index_local_token_usage()
    except Exception:
        pass


def _query_token_db(
    host_intervals: Dict[str, List[Dict[str, str]]],
    colab_sessions: List[Dict[str, Any]],
    colab_runs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Query 30-day token events from analytics.db with exact U1/U2/U3 account attribution."""
    _refresh_command_deck_index_fast()
    now = _utc_now()
    cut_30d = (now - dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_14d = (now - dt.timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_7d = (now - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_24h = (now - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_5h = (now - dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def empty_bucket() -> Dict[str, Any]:
        return {
            "calls": 0,
            "compactions": 0,
            "tool_calls": 0,
            "input": 0,
            "cache": 0,
            "output": 0,
            "non_cached": 0,
            "total": 0,
            "u1_total": 0,
            "u2_total": 0,
            "u3_total": 0,
            "u1_non_cached": 0,
            "u2_non_cached": 0,
            "u3_non_cached": 0,
            "u1_calls": 0,
            "u2_calls": 0,
            "u3_calls": 0,
            "est_usd": 0.0,
            "peak_ctx": 0,
            "sessions_set": set(),
        }

    windows: Dict[str, Dict[str, Any]] = {k: empty_bucket() for k in ("5h", "24h", "7d", "30d")}
    by_project_7d: Dict[str, Dict[str, Any]] = defaultdict(empty_bucket)
    by_project_24h: Dict[str, Dict[str, Any]] = defaultdict(empty_bucket)
    by_project_5h: Dict[str, Dict[str, Any]] = defaultdict(empty_bucket)
    by_model_7d: Dict[str, Dict[str, Any]] = defaultdict(empty_bucket)
    by_category_7d: Dict[str, Dict[str, Any]] = defaultdict(empty_bucket)
    by_host_7d: Dict[str, Dict[str, Any]] = defaultdict(empty_bucket)
    ctx_hist_7d = [
        {"label": lbl, "min": lo, "max": hi, "calls": 0, "total": 0, "non_cached": 0, "u1_total": 0, "u2_total": 0, "u3_total": 0}
        for (lbl, lo, hi) in CONTEXT_BUCKETS
    ]

    # 24h hourly buckets & 14d daily buckets
    hourly_map: Dict[str, Dict[str, Any]] = {}
    for i in range(23, -1, -1):
        h_dt = (now - dt.timedelta(hours=i)).replace(minute=0, second=0, microsecond=0)
        hk = h_dt.strftime("%Y-%m-%dT%H:00Z")
        hourly_map[hk] = {
            "hour_utc": hk,
            "label": h_dt.astimezone().strftime("%I%p").lstrip("0") or "12AM",
            "u1_total": 0, "u2_total": 0, "u3_total": 0,
            "u1_non_cached": 0, "u2_non_cached": 0, "u3_non_cached": 0,
            "input": 0, "cache": 0, "output": 0, "calls": 0,
        }

    daily_map: Dict[str, Dict[str, Any]] = {}
    for i in range(13, -1, -1):
        d_dt = (now - dt.timedelta(days=i)).astimezone().date()
        dk = d_dt.isoformat()
        daily_map[dk] = {
            "date": dk,
            "label": d_dt.strftime("%b %d"),
            "u1_total": 0, "u2_total": 0, "u3_total": 0,
            "u1_non_cached": 0, "u2_non_cached": 0, "u3_non_cached": 0,
            "input": 0, "cache": 0, "output": 0, "calls": 0,
        }

    session_stats_7d: Dict[str, Dict[str, Any]] = {}
    db_available = COMMAND_DECK_DB.is_file()

    def _accumulate(b: Dict[str, Any], cid: str, slot: str, inp: int, ca: int, out: int, tc: int, is_comp: bool, ctx: int, usd: float) -> None:
        tot = inp + ca + out
        nc = inp + out
        b["calls"] += 1
        if is_comp:
            b["compactions"] += 1
        b["tool_calls"] += tc
        b["input"] += inp
        b["cache"] += ca
        b["output"] += out
        b["non_cached"] += nc
        b["total"] += tot
        b["est_usd"] += usd
        if ctx > b["peak_ctx"]:
            b["peak_ctx"] = ctx
        b["sessions_set"].add(cid)
        pref = SLOT_PREFIX.get(slot, "u1")
        b[f"{pref}_total"] += tot
        b[f"{pref}_non_cached"] += nc
        b[f"{pref}_calls"] += 1

    if db_available:
        try:
            con = sqlite3.connect(f"file:{COMMAND_DECK_DB}?mode=ro", uri=True, timeout=4.0)
            con.row_factory = sqlite3.Row
            sess_meta: Dict[str, Tuple[str, str, str]] = {}
            for sr in con.execute("SELECT conversation_id, workspace, category, title FROM token_sessions"):
                ws = str(sr["workspace"] or "").strip() or "(No Workspace)"
                cat = str(sr["category"] or "").strip() or "Interactive Chat"
                tl = str(sr["title"] or "").strip()
                sess_meta[str(sr["conversation_id"])] = (ws, cat, tl)

            rows = con.execute(
                """
                SELECT conversation_id, step_type, host, surface, model,
                       input_tokens, cache_read_tokens, output_tokens, tool_calls_count, ts
                FROM token_events
                WHERE ts >= ?
                ORDER BY ts ASC
                """,
                (cut_30d,),
            ).fetchall()
            con.close()

            for r in rows:
                cid = str(r["conversation_id"] or "")
                ts = str(r["ts"] or "")
                host = str(r["host"] or "")
                mod = str(r["model"] or "unknown")
                inp = int(r["input_tokens"] or 0)
                ca = int(r["cache_read_tokens"] or 0)
                out = int(r["output_tokens"] or 0)
                tc = int(r["tool_calls_count"] or 0)
                is_comp = str(r["step_type"] or "") == "CHECKPOINT"
                ctx = inp + ca
                tot = ctx + out
                slot = _slot_for_event(host, ts, host_intervals)
                usd = _estimate_usd(mod, inp, ca, out)
                ws, cat, tl = sess_meta.get(cid, ("(No Workspace)", "Interactive Chat", ""))

                _accumulate(windows["30d"], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)

                if ts >= cut_14d:
                    ev_dt = _parse_iso(ts)
                    if ev_dt is not None:
                        dk = ev_dt.astimezone().date().isoformat()
                        dbk = daily_map.get(dk)
                        if dbk is not None:
                            dbk["calls"] += 1
                            dbk["input"] += inp
                            dbk["cache"] += ca
                            dbk["output"] += out
                            pref = SLOT_PREFIX.get(slot, "u1")
                            dbk[f"{pref}_total"] += tot
                            dbk[f"{pref}_non_cached"] += (inp + out)

                if ts >= cut_7d:
                    _accumulate(windows["7d"], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    _accumulate(by_project_7d[ws], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    _accumulate(by_model_7d[mod], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    _accumulate(by_category_7d[cat], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    _accumulate(by_host_7d[host or "local"], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)

                    for cb in ctx_hist_7d:
                        if cb["min"] <= ctx < cb["max"]:
                            cb["calls"] += 1
                            cb["total"] += tot
                            cb["non_cached"] += (inp + out)
                            pref = SLOT_PREFIX.get(slot, "u1")
                            cb[f"{pref}_total"] += tot
                            break

                    ss = session_stats_7d.get(cid)
                    if ss is None:
                        ss = {"cid": cid, "title": tl or cid[:8], "workspace": ws, "calls": 0, "input": 0, "cache": 0, "output": 0, "peak_ctx": 0, "slot": slot}
                        session_stats_7d[cid] = ss
                    ss["calls"] += 1
                    ss["input"] += inp
                    ss["cache"] += ca
                    ss["output"] += out
                    ss["slot"] = slot
                    if ctx > ss["peak_ctx"]:
                        ss["peak_ctx"] = ctx

                if ts >= cut_24h:
                    _accumulate(windows["24h"], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    _accumulate(by_project_24h[ws], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    ev_dt = _parse_iso(ts)
                    if ev_dt is not None:
                        hk = ev_dt.replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00Z")
                        hbk = hourly_map.get(hk)
                        if hbk is not None:
                            hbk["calls"] += 1
                            hbk["input"] += inp
                            hbk["cache"] += ca
                            hbk["output"] += out
                            pref = SLOT_PREFIX.get(slot, "u1")
                            hbk[f"{pref}_total"] += tot
                            hbk[f"{pref}_non_cached"] += (inp + out)

                if ts >= cut_5h:
                    _accumulate(windows["5h"], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
                    _accumulate(by_project_5h[ws], cid, slot, inp, ca, out, tc, is_comp, ctx, usd)
        except Exception:
            pass

    def _finalize_bucket(b: Dict[str, Any], hours_span: float) -> Dict[str, Any]:
        inp, ca, out = b["input"], b["cache"], b["output"]
        tot = b["total"]
        nc = b["non_cached"]
        hit_pct = round(100.0 * ca / (inp + ca), 1) if (inp + ca) > 0 else 0.0
        reuse_x = round((inp + ca) / max(1, inp), 1) if inp > 0 else 1.0
        return {
            "sessions": len(b["sessions_set"]),
            "calls": b["calls"],
            "compactions": b["compactions"],
            "tool_calls": b["tool_calls"],
            "input": inp,
            "cache": ca,
            "output": out,
            "non_cached": nc,
            "total": tot,
            "u1_total": b["u1_total"],
            "u2_total": b["u2_total"],
            "u3_total": b["u3_total"],
            "u1_non_cached": b["u1_non_cached"],
            "u2_non_cached": b["u2_non_cached"],
            "u3_non_cached": b["u3_non_cached"],
            "u1_calls": b["u1_calls"],
            "u2_calls": b["u2_calls"],
            "u3_calls": b["u3_calls"],
            "u1_share_pct": round(100.0 * b["u1_total"] / tot, 1) if tot > 0 else 0.0,
            "u2_share_pct": round(100.0 * b["u2_total"] / tot, 1) if tot > 0 else 0.0,
            "u3_share_pct": round(100.0 * b["u3_total"] / tot, 1) if tot > 0 else 0.0,
            "cache_hit_pct": hit_pct,
            "cache_reuse_x": reuse_x,
            "peak_ctx": b["peak_ctx"],
            "est_api_usd": round(b["est_usd"], 2),
            "tokens_per_hr": round(tot / max(1.0, hours_span)),
            "non_cached_per_hr": round(nc / max(1.0, hours_span)),
        }

    win_out = {
        "5h": _finalize_bucket(windows["5h"], 5.0),
        "24h": _finalize_bucket(windows["24h"], 24.0),
        "7d": _finalize_bucket(windows["7d"], 168.0),
        "30d": _finalize_bucket(windows["30d"], 720.0),
    }

    # Map active Colab compute onto projects so the Project Matrix unifies Tokens + Cloud Compute!
    proj_colab_map: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"active_vms": 0, "cu_hr": 0.0, "sessions": [], "runs_active": 0})
    for s in colab_sessions:
        pk = str(s.get("project") or "general")
        pm = proj_colab_map[pk]
        pm["active_vms"] += 1
        pm["cu_hr"] = round(pm["cu_hr"] + float(s.get("est_cu_hr") or 0.0), 2)
        pm["sessions"].append(str(s.get("name") or ""))
    for r in colab_runs:
        if r.get("live") or r.get("status") in ("running", "provisioning"):
            pk = str(r.get("project") or "general")
            proj_colab_map[pk]["runs_active"] += 1

    def _finalize_group(gmap: Dict[str, Dict[str, Any]], grand_tot: int, grand_nc: int, *, is_project: bool = False, is_model: bool = False) -> List[Dict[str, Any]]:
        out_list: List[Dict[str, Any]] = []
        # Include any project that has active Colab VMs even if 0 tokens in this window
        keys = set(gmap.keys())
        if is_project:
            keys |= set(proj_colab_map.keys())
        for k in keys:
            b = gmap.get(k) or empty_bucket()
            tot = b["total"]
            nc = b["non_cached"]
            inp, ca = b["input"], b["cache"]
            hit = round(100.0 * ca / (inp + ca), 1) if (inp + ca) > 0 else 0.0
            row: Dict[str, Any] = {
                "key": k,
                "label": format_model_label(k) if is_model else k,
                "sessions": len(b["sessions_set"]),
                "calls": b["calls"],
                "compactions": b["compactions"],
                "tool_calls": b["tool_calls"],
                "input": inp,
                "cache": ca,
                "output": b["output"],
                "non_cached": nc,
                "total": tot,
                "u1_total": b["u1_total"],
                "u2_total": b["u2_total"],
                "u3_total": b["u3_total"],
                "u1_non_cached": b["u1_non_cached"],
                "u2_non_cached": b["u2_non_cached"],
                "u3_non_cached": b["u3_non_cached"],
                "share_pct": round(100.0 * tot / grand_tot, 1) if grand_tot > 0 else 0.0,
                "non_cached_share_pct": round(100.0 * nc / grand_nc, 1) if grand_nc > 0 else 0.0,
                "cache_hit_pct": hit,
                "peak_ctx": b["peak_ctx"],
                "est_api_usd": round(b["est_usd"], 2),
            }
            if is_model:
                _, _, _, q_weight = _model_rates(k)
                row["quota_weight"] = q_weight
            if is_project:
                # Case-insensitive match against active Colab sessions
                cm = proj_colab_map.get(k)
                if not cm:
                    for c_k, c_v in proj_colab_map.items():
                        if c_k.lower() == k.lower():
                            cm = c_v
                            break
                cm = cm or {"active_vms": 0, "cu_hr": 0.0, "sessions": [], "runs_active": 0}
                row["active_colab_vms"] = cm["active_vms"]
                row["colab_cu_hr"] = cm["cu_hr"]
                row["colab_sessions"] = cm["sessions"][:4]
                row["active_runs"] = cm["runs_active"]
            out_list.append(row)
        out_list.sort(key=lambda x: (x["total"], x.get("active_colab_vms", 0)), reverse=True)
        return out_list

    tot7 = win_out["7d"]["total"]
    nc7 = win_out["7d"]["non_cached"]

    daily_series = []
    for d in daily_map.values():
        dtot = d["input"] + d["cache"] + d["output"]
        dhit = round(100.0 * d["cache"] / (d["input"] + d["cache"]), 1) if (d["input"] + d["cache"]) > 0 else 0.0
        daily_series.append({**d, "total": dtot, "cache_hit_pct": dhit})

    hourly_series = []
    for h in hourly_map.values():
        htot = h["input"] + h["cache"] + h["output"]
        hhit = round(100.0 * h["cache"] / (h["input"] + h["cache"]), 1) if (h["input"] + h["cache"]) > 0 else 0.0
        hourly_series.append({**h, "total": htot, "cache_hit_pct": hhit})

    for cb in ctx_hist_7d:
        cb["share_pct"] = round(100.0 * cb["total"] / tot7, 1) if tot7 > 0 else 0.0
        cb["call_pct"] = round(100.0 * cb["calls"] / max(1, win_out["7d"]["calls"]), 1)

    low_cache_sessions = []
    for ss in session_stats_7d.values():
        if ss["calls"] >= 10:
            denom = ss["input"] + ss["cache"]
            hp = round(100.0 * ss["cache"] / denom, 1) if denom > 0 else 0.0
            if hp < 78.0:
                low_cache_sessions.append({**ss, "cache_hit_pct": hp, "total": denom + ss["output"]})
    low_cache_sessions.sort(key=lambda x: x["cache_hit_pct"])

    return {
        "db_available": db_available,
        "windows": win_out,
        "projects_by_window": {
            "5h": _finalize_group(by_project_5h, win_out["5h"]["total"], win_out["5h"]["non_cached"], is_project=True)[:16],
            "24h": _finalize_group(by_project_24h, win_out["24h"]["total"], win_out["24h"]["non_cached"], is_project=True)[:16],
            "7d": _finalize_group(by_project_7d, tot7, nc7, is_project=True)[:18],
        },
        "by_project": _finalize_group(by_project_7d, tot7, nc7, is_project=True)[:18],
        "by_model": _finalize_group(by_model_7d, tot7, nc7, is_model=True),
        "by_category": _finalize_group(by_category_7d, tot7, nc7),
        "by_host": _finalize_group(by_host_7d, tot7, nc7),
        "context_buckets": ctx_hist_7d,
        "daily_14d": daily_series,
        "hourly_24h": hourly_series,
        "low_cache_sessions": low_cache_sessions[:5],
    }


def _enrich_account_cards(
    ledger: Dict[str, Any],
    acct_def: Dict[str, Any],
    fleet_probe: Dict[str, Any],
    token_data: Dict[str, Any],
    colab_info: Dict[str, Any],
    gcloud_info: Dict[str, Any],
    treasury: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Build rich side-by-side U1, U2 & U3 account status, quota, reset, token & compute cards."""
    now = _utc_now()
    reserve_pct = float(acct_def.get("primary_reserve_pct", 2.0))
    nodes = fleet_probe.get("nodes") if isinstance(fleet_probe.get("nodes"), dict) else {}
    w7 = (token_data.get("windows") or {}).get("7d") or {}
    w24 = (token_data.get("windows") or {}).get("24h") or {}
    w5 = (token_data.get("windows") or {}).get("5h") or {}

    cards: List[Dict[str, Any]] = []
    for slot_key in _ordered_slot_keys(acct_def.get("slots") or {}):
        rec = copy.deepcopy(((ledger.get("slots") or {}).get(slot_key)) or {})
        def_badge, def_label, def_role, def_gc = SLOT_DEFAULTS.get(slot_key, (slot_key.upper()[:3], slot_key.title(), "", f"ultra-{slot_key}"))
        badge = str(rec.get("badge") or def_badge)
        email = str(rec.get("email") or "")

        # Determine which fleet nodes are currently signed into this slot
        active_nodes: List[str] = []
        for hname, nd in nodes.items():
            if isinstance(nd, dict) and nd.get("ok") and nd.get("authenticated"):
                ns = str(nd.get("slot") or "")
                if ns == slot_key or (not ns and email and str(nd.get("account") or "").lower() == email.lower()):
                    active_nodes.append(hname)

        # Evaluate 7D Weekly & 5H Burst quotas with deterministic reset rollover
        raw_wk = rec.get("weekly_left_pct")
        wk_rst_str = str(rec.get("weekly_reset") or "")
        wk_rst_dt = _parse_iso(wk_rst_str)
        wk_sec_left = (wk_rst_dt - now).total_seconds() if wk_rst_dt else None
        wk_auto_reset = False
        if wk_sec_left is not None and wk_sec_left <= 0:
            eff_wk = 100.0
            wk_auto_reset = True
        else:
            eff_wk = float(raw_wk) if raw_wk is not None else None

        raw_5h = rec.get("five_h_left_pct")
        h5_rst_str = str(rec.get("five_h_reset") or "")
        h5_rst_dt = _parse_iso(h5_rst_str)
        h5_sec_left = (h5_rst_dt - now).total_seconds() if h5_rst_dt else None
        h5_auto_reset = False
        if h5_sec_left is not None and h5_sec_left <= 0:
            eff_5h = 100.0
            h5_auto_reset = True
        else:
            eff_5h = float(raw_5h) if raw_5h is not None else None

        floor_pct = reserve_pct if slot_key == "primary" else 0.0
        usable_wk = round(max(0.0, eff_wk - floor_pct), 1) if eff_wk is not None else None

        # Cycle pacing math (7D = 168h)
        elapsed_wk_pct = None
        used_wk_pct = round(100.0 - eff_wk, 1) if eff_wk is not None else None
        pacing_label = "Standby"
        pacing_tone = "dim"
        est_runway_hrs = None
        if eff_wk is not None and wk_sec_left is not None and wk_sec_left > 0:
            hrs_left_to_reset = wk_sec_left / 3600.0
            hrs_elapsed = max(0.25, 168.0 - hrs_left_to_reset)
            elapsed_wk_pct = round(min(100.0, (hrs_elapsed / 168.0) * 100.0), 1)
            if slot_key == "primary" and usable_wk is not None and usable_wk <= 4.5 and not active_nodes:
                pacing_label = f"Parked Above {floor_pct:.0f}% Reserve"
                pacing_tone = "ok"
            elif active_nodes and used_wk_pct is not None and used_wk_pct > 0:
                burn_pct_per_hr = used_wk_pct / hrs_elapsed
                avail = usable_wk if usable_wk is not None else eff_wk
                est_runway_hrs = round(avail / burn_pct_per_hr, 1) if burn_pct_per_hr > 0.01 else 999.0
                if est_runway_hrs >= hrs_left_to_reset * 1.05:
                    pacing_label = "Sustainable Through Reset"
                    pacing_tone = "ok"
                elif est_runway_hrs >= hrs_left_to_reset * 0.65:
                    pacing_label = "Moderate Burn · Watch 256K+ Turns"
                    pacing_tone = "warn"
                else:
                    pacing_label = f"Fast Sprint (~{est_runway_hrs:.0f}h at initial burst)"
                    pacing_tone = "warn"
            else:
                pacing_label = "Full Quota Ready" if eff_wk >= 95 else "Healthy Headroom"
                pacing_tone = "ok"

        tok_prefix = SLOT_PREFIX.get(slot_key, "u1")
        # Per-slot live Colab & GCloud telemetry (simultaneous U1/U2/U3 support)
        colab_slot_live = ((colab_info.get("by_slot") or {}).get(slot_key)) if isinstance(colab_info.get("by_slot"), dict) else None
        gcloud_slot_live = (((treasury.get("gcloud") or {}).get("by_slot")) or {}).get(slot_key)

        if colab_slot_live is not None:
            colab_is_here = bool(colab_slot_live.get("authenticated"))
            colab_sessions_here = list(colab_slot_live.get("sessions") or [])
            colab_bal_val = colab_slot_live.get("balance_cu")
            colab_rate_val = float(colab_slot_live.get("usage_rate_cu_hr") or 0.0)
            colab_auth_mode = str(colab_slot_live.get("auth_mode") or "unlinked")
        else:
            colab_is_here = (
                (email and str(colab_info.get("account") or "").lower() == email.lower())
                or (not colab_info.get("account") and slot_key == "primary")
            )
            colab_sessions_here = (colab_info.get("sessions") or []) if colab_is_here else []
            colab_bal_val = colab_info.get("balance_cu") if colab_is_here else rec.get("colab_balance_cu")
            colab_rate_val = colab_info.get("usage_rate_cu_hr", 0.0) if colab_is_here else 0.0
            colab_auth_mode = "oauth2_keyring" if colab_is_here else "unlinked"

        if gcloud_slot_live is not None:
            gcloud_is_here = bool(gcloud_slot_live.get("is_active"))
            g_rem_val = gcloud_slot_live.get("remaining_usd")
            g_proj_val = str(gcloud_slot_live.get("project") or rec.get("gcloud_project") or "")
            g_burn_val = float(gcloud_slot_live.get("live_vm_burn_usd_hr") or 0.0)
            g_vms_val = int(gcloud_slot_live.get("running_vms_count") or 0)
            g_claim_st = str(gcloud_slot_live.get("credit_claim_status") or "")
        else:
            gcloud_is_here = (
                (email and str(gcloud_info.get("account") or "").lower() == email.lower())
                or (not gcloud_info.get("account") and slot_key == "primary")
            )
            g_tr = (treasury.get("gcloud") or {}) if gcloud_is_here else {}
            g_rem_val = g_tr.get("remaining_usd") if gcloud_is_here else rec.get("gcloud_remaining_usd")
            g_proj_val = (gcloud_info.get("project") if gcloud_is_here else rec.get("gcloud_project")) or ""
            g_burn_val = gcloud_info.get("live_vm_burn_usd_hr", 0.0) if gcloud_is_here else 0.0
            g_vms_val = gcloud_info.get("running_vms_count", 0) if gcloud_is_here else 0
            g_claim_st = str(rec.get("gcloud_claim_status") or "")

        cards.append({
            "slot": slot_key,
            "badge": badge,
            "label": rec.get("label") or def_label,
            "role": rec.get("role") or def_role,
            "email": email,
            "is_active_agy": len(active_nodes) > 0,
            "active_nodes": active_nodes,
            "telemetry_state": "live" if active_nodes else ("cached_snapshot" if raw_wk is not None else "awaiting_first_probe"),
            "last_probed_at": rec.get("last_probed_at") or "",
            "weekly_left_pct": eff_wk,
            "weekly_used_pct": used_wk_pct,
            "usable_weekly_left_pct": usable_wk,
            "reserve_floor_pct": floor_pct,
            "weekly_reset": wk_rst_str,
            "weekly_reset_human": _fmt_countdown(wk_sec_left),
            "weekly_reset_local": wk_rst_dt.astimezone().strftime("%a %b %d · %I:%M %p") if wk_rst_dt else "",
            "weekly_auto_reset": wk_auto_reset,
            "elapsed_week_pct": elapsed_wk_pct,
            "five_h_left_pct": eff_5h,
            "five_h_reset": h5_rst_str,
            "five_h_reset_human": _fmt_countdown(h5_sec_left),
            "five_h_reset_local": h5_rst_dt.astimezone().strftime("%I:%M %p") if h5_rst_dt else "",
            "five_h_auto_reset": h5_auto_reset,
            "claude_weekly_pct": rec.get("claude_weekly_pct", 100.0),
            "use_ai_credits": bool(rec.get("use_ai_credits", False)),
            "pacing_label": pacing_label,
            "pacing_tone": pacing_tone,
            "est_runway_hrs": est_runway_hrs,
            "tokens_5h": w5.get(f"{tok_prefix}_total", 0),
            "tokens_24h": w24.get(f"{tok_prefix}_total", 0),
            "tokens_7d": w7.get(f"{tok_prefix}_total", 0),
            "non_cached_7d": w7.get(f"{tok_prefix}_non_cached", 0),
            "calls_7d": w7.get(f"{tok_prefix}_calls", 0),
            "colab": {
                "active_on_this_account": colab_is_here,
                "authenticated": colab_is_here,
                "auth_mode": colab_auth_mode,
                "balance_cu": colab_bal_val,
                "rate_cu_hr": colab_rate_val,
                "active_sessions_count": len(colab_sessions_here),
                "active_sessions": [s.get("name") for s in colab_sessions_here],
                "monthly_grant_cu": int(round(float((colab_slot_live or {}).get("monthly_cu_grant") or (treasury.get("colab") or {}).get("monthly_cu_grant") or 2500))),
            },
            "gcloud": {
                "active_on_this_account": gcloud_is_here,
                "config_name": rec.get("gcloud_config") or def_gc,
                "project": g_proj_val,
                "remaining_usd": g_rem_val,
                "live_vm_burn_usd_hr": g_burn_val,
                "running_vms": g_vms_val,
                "credit_claim_status": g_claim_st,
            },
        })
    return cards


def _build_smart_suggestions(
    accounts: List[Dict[str, Any]],
    token_data: Dict[str, Any],
    colab_info: Dict[str, Any],
    gcloud_info: Dict[str, Any],
    treasury: Dict[str, Any],
    fleet_probe: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Generate personalized, quantified Smart Token & Cloud Compute optimization recommendations."""
    suggestions: List[Dict[str, Any]] = []
    w7 = (token_data.get("windows") or {}).get("7d") or {}
    tot7 = int(w7.get("total") or 0)
    nc7 = int(w7.get("non_cached") or 0)
    calls7 = int(w7.get("calls") or 0)

    # 1. Deep Context Window Tax (>256K context turns)
    ctx_buckets = token_data.get("context_buckets") or []
    deep_tok = sum(int(b.get("total") or 0) for b in ctx_buckets if int(b.get("min") or 0) >= 256_000)
    deep_calls = sum(int(b.get("calls") or 0) for b in ctx_buckets if int(b.get("min") or 0) >= 256_000)
    if tot7 > 0:
        deep_pct = round(100.0 * deep_tok / tot7, 1)
        deep_call_pct = round(100.0 * deep_calls / max(1, calls7), 1)
        if deep_pct >= 35.0:
            suggestions.append({
                "id": "compact-deep-context",
                "priority": "high",
                "icon": "layers",
                "category": "Context Compaction",
                "est_savings": "~30–45% Quota Extension",
                "title": f"{deep_pct}% of 7-Day Tokens ({deep_calls:,} turns) Ran Above 256K Context Depth",
                "plain_english": (
                    "Every reply in a very long chat has to re-read the entire conversation history so far. "
                    f"Right now {deep_call_pct}% of your AI turns carry 256,000 to 700,000+ tokens of history."
                ),
                "technical_detail": (
                    f"{deep_tok / 1e9:.2f}B of {tot7 / 1e9:.2f}B 7d tokens occurred in >=256K buckets (peak {w7.get('peak_ctx', 0):,} tokens). "
                    "Running `/compact` at ~180K–220K or starting a fresh chat after landing a commit cuts per-turn KV & fresh-prefix churn in half."
                ),
                "action_label": "Copy /compact tip",
                "action_copy": "/compact",
            })

    # 2. Model Tier Right-Sizing (Neon XHigh vs Carbon High / Neon Medium / Flash)
    by_model = token_data.get("by_model") or []
    xhigh = next((m for m in by_model if "neon-xhigh" in str(m.get("key") or "").lower()), None)
    if xhigh and tot7 > 0 and float(xhigh.get("share_pct") or 0) >= 55.0:
        xh_pct = float(xhigh["share_pct"])
        xh_nc_pct = float(xhigh["non_cached_share_pct"])
        suggestions.append({
            "id": "model-tier-rightsizing",
            "priority": "high",
            "icon": "cpu",
            "category": "Model Right-Sizing",
            "est_savings": "~1.8x–3.0x Quota Multiplier",
            "title": f"Neon (XHigh) Drives {xh_pct}% of Volume ({xh_nc_pct}% of Non-Cached Burn)",
            "plain_english": (
                "Antigravity deducts weekly & 5-hour quota in proportion to model cost. "
                "Using the heaviest reasoning tier (Neon XHigh) for routine UI edits, log checks, and file plumbing burns quota fastest."
            ),
            "technical_detail": (
                f"Neon (XHigh) accounted for {xhigh['calls']:,} calls ({xhigh['total'] / 1e9:.2f}B tokens). "
                "Reserve Neon (XHigh) for hard Lean 4 proofs & architecture councils; use Carbon (High) or Neon (Medium) for feature builds and Flash for browser subagents."
            ),
            "action_label": "Model Tier Strategy",
            "action_copy": "Reserve Neon (XHigh) for hard proofs/councils; use Carbon (High) for UI/builds and Flash for browser tasks.",
        })

    # 3. Multi-Account (U1 / U2 / U3) Reserve Floor, AI Credits Overdraft & Fleet Alignment
    if len(accounts) >= 2:
        any_credits_on = any(bool(a.get("use_ai_credits")) for a in accounts)
        active_accts = [a for a in accounts if a.get("is_active_agy")]
        primary_acct = next((a for a in accounts if a["slot"] == "primary"), accounts[0])
        lead = active_accts[-1] if active_accts else accounts[-1]
        nodes = fleet_probe.get("nodes") or {}
        out_nodes = [k for k, v in nodes.items() if isinstance(v, dict) and not v.get("authenticated")]
        pool_label = "Tri-Ultra Pacing" if len(accounts) >= 3 else "Dual-Account Pacing"
        summary_parts = [
            f"{a['badge']} {a['weekly_left_pct']:.1f}%" if a.get("weekly_left_pct") is not None else f"{a['badge']} —"
            for a in accounts
        ]
        reset_parts = [
            f"{a['badge']} resets {a.get('weekly_reset_local') or a.get('weekly_reset_human') or '—'}"
            + (f" ({', '.join(a.get('active_nodes') or [])})" if a.get("active_nodes") else "")
            for a in accounts
        ]
        suggestions.append({
            "id": "multi-ultra-orchestration",
            "priority": "medium" if any_credits_on else "ok",
            "icon": "shield",
            "category": pool_label,
            "est_savings": "$0 Overage + Reserve Protected",
            "title": (
                " · ".join(summary_parts)
                + (f" · Active: {lead['badge']}" if active_accts else "")
                + (" · AI Credits Overdraft ON" if any_credits_on else "")
            ),
            "plain_english": (
                f"Managing {len(accounts)} Google AI Ultra subscriptions ({' / '.join(a['badge'] for a in accounts)}). "
                f"Primary ({primary_acct['badge']}) preserves its {primary_acct['reserve_floor_pct']:.0f}% reserve floor while active work runs on {', '.join(a['badge'] for a in active_accts) or lead['badge']}."
                + (" Note: 'Use AI Credits' overdraft is currently ON — toggle it OFF for a hard $0 stop at 0% quota." if any_credits_on else "")
            ),
            "technical_detail": (
                " · ".join(reset_parts) + "."
                + (f" Signed-out edge nodes ({', '.join(out_nodes)}) consume 0 background tokens until needed." if out_nodes else "")
            ),
            "action_label": f"{len(accounts)}-Pool Balanced",
            "action_copy": "",
        })

    # 4. Unscoped (No Workspace) Token Burn
    no_ws = next((p for p in (token_data.get("by_project") or []) if p.get("key") == "(No Workspace)"), None)
    if no_ws and float(no_ws.get("non_cached_share_pct") or 0) >= 6.0:
        suggestions.append({
            "id": "scope-workspaces",
            "priority": "medium",
            "icon": "folder",
            "category": "Workspace Scoping",
            "est_savings": f"~{no_ws['non_cached_share_pct']}% Fresh-Token Pool",
            "title": f"Unscoped '(No Workspace)' Sessions Used {no_ws['total'] / 1e6:.0f}M Tokens ({no_ws['non_cached_share_pct']}% Fresh Burn)",
            "plain_english": (
                "Starting a chat without picking a project folder forces the AI to spend extra turns searching across directories and weakens automatic project memory."
            ),
            "technical_detail": (
                f"{no_ws['sessions']} unscoped sessions made {no_ws['calls']:,} LLM calls with a {no_ws['cache_hit_pct']}% cache hit rate "
                f"(vs ~95%+ in scoped repos like PhysProof). Always launch conversations inside the target repo workspace."
            ),
            "action_label": "Workspace Hygiene",
            "action_copy": "",
        })

    # 5. KV Cache Preservation & Idle Timeout Prevention
    low_ca = token_data.get("low_cache_sessions") or []
    hit7 = float(w7.get("cache_hit_pct") or 0.0)
    reuse7 = float(w7.get("cache_reuse_x") or 1.0)
    suggestions.append({
        "id": "kv-cache-hygiene",
        "priority": "info" if hit7 >= 90.0 else "medium",
        "icon": "zap",
        "category": "KV Cache Efficiency",
        "est_savings": f"{reuse7}x Prefix Reuse ({hit7}% Hit)",
        "title": (
            f"Strong {hit7}% KV Cache Hit Rate ({reuse7}x Reuse)"
            + (f" — {len(low_ca)} Session(s) Had Cold-Prefix Drops (<78%)" if low_ca else " Across All Active Workflows")
        ),
        "plain_english": (
            "Re-using cached conversation memory costs ~10x less quota than sending fresh text. "
            "Pausing 5–10+ minutes in the middle of a giant chat lets the cloud cache expire, forcing a full re-read on your next message."
        ),
        "technical_detail": (
            f"Cached reads: {w7.get('cache', 0) / 1e9:.2f}B vs fresh input: {w7.get('input', 0) / 1e6:.1f}M tokens."
            + (f" Lowest recent multi-turn cache hit: '{low_ca[0]['title'][:42]}' ({low_ca[0]['cache_hit_pct']}% over {low_ca[0]['calls']} calls)." if low_ca else "")
        ),
        "action_label": "Batch prompts before breaks",
        "action_copy": "",
    })

    # 6. Colab CU Pool & GCloud Credit Synergy
    c_tr = treasury.get("colab") or {}
    c_bal = float(c_tr.get("balance_cu") or 0.0)
    c_rate = float(c_tr.get("live_burn_cu_hr") or 0.0)
    per_slot_cu = int(round(float(c_tr.get("monthly_cu_grant") or 2500.0)))
    tot_monthly_cu = int(round(float(c_tr.get("total_monthly_cu_grant") or (len(accounts) * per_slot_cu))))
    g_rem = float((treasury.get("gcloud") or {}).get("remaining_usd") or 0.0)
    acc = ((treasury.get("gcloud") or {}).get("auto_accrual") or {})
    active_sess = len(colab_info.get("sessions") or [])
    if c_bal > 0 or g_rem > 0:
        suggestions.append({
            "id": "cloud-compute-synergy",
            "priority": "ok",
            "icon": "cloud",
            "category": "Compute & Token Synergy",
            "est_savings": f"{c_bal:,.0f} CU + ${g_rem:.2f} GCP Free",
            "title": (
                f"Colab Treasury ({c_bal:,.0f} CU ≈ ${c_bal * 0.10:,.0f}) Has Massive Headroom — Avoid LLM Polling Loops on Long Builds"
            ),
            "plain_english": (
                f"Your {active_sess} active Colab High-RAM VMs cost just {c_rate:.2f} CU/hr (${c_rate * 0.10:.2f}/hr), while LLM chat turns waiting on builds consume valuable AI tokens."
            ),
            "technical_detail": (
                f"Offload heavy `lake build`, LiDAR, and OptiX jobs to Colab ({c_bal:,.1f} CU live; "
                f"{len(accounts)}× Ultra subscriptions provide {tot_monthly_cu:,} CU/mo combined) "
                f"and use single background wait scripts instead of repeated short `colab exec` polling turns. "
                + (f"Next +${acc.get('monthly_grant_usd', 100):.0f} GCP credit arrives {acc.get('next_grant_date')} ({acc.get('days_until_next_grant')}d)." if acc.get("enabled") else "")
            ),
            "action_label": "Zero-Token Build Guard Active",
            "action_copy": "",
        })

    # 7. 90-Day "Use-It-or-Lose-It" Colab CU Expiration Radar
    radar = c_tr.get("expiry_radar") or {}
    exp_30 = float(radar.get("expiring_30d_cu") or 0.0)
    next_cu = float(radar.get("next_expiry_cu") or 0.0)
    next_days = radar.get("days_until_next_expiry")
    rec_badge = str(radar.get("recommended_burn_badge") or "U1")
    rec_flag = str(radar.get("recommended_cli_flag") or "--slot u1")
    daily_sust = float(radar.get("daily_sustainable_cu") or 250.0)
    next_hrs = radar.get("next_expiry_gpu_hours") or {}
    if next_cu > 0 and next_days is not None:
        prio = "high" if float(radar.get("expiring_21d_cu") or 0.0) > 0 else ("medium" if exp_30 > 0 else "info")
        g4_h = float(next_hrs.get("g4_hours") or 0.0)
        h100_h = float(next_hrs.get("h100_hours") or 0.0)
        suggestions.append({
            "id": "colab-90d-expiry-radar",
            "priority": prio,
            "icon": "bolt",
            "category": "90-Day CU Rollover Radar",
            "est_savings": f"{next_cu:,.0f} CU (~{g4_h:.0f}h G4 / {h100_h:.0f}h H100)",
            "title": (
                f"{rec_badge} Oldest Tranche ({next_cu:,.0f} CU) Expires in {next_days}d ({radar.get('next_expiry_date')}) — Burn {rec_badge} First"
            ),
            "plain_english": (
                f"Colab Ultra CUs roll over for 90 days oldest-first. Your 3× Ultra pools regenerate {daily_sust:.0f} CU/day "
                f"(~{daily_sust / 10.05:.1f}h G4/day) — launch GPU sweeps on {rec_badge} first so zero prepaid compute expires unused."
            ),
            "technical_detail": (
                f"Expiring <=30d: {exp_30:,.1f} CU | Next tranche ({rec_badge}): {next_cu:,.1f} CU on {radar.get('next_expiry_date')} "
                f"({g4_h:.0f}h G4 96GB · {h100_h:.0f}h H100 · {float(next_hrs.get('a100_hours') or 0.0):.0f}h A100). "
                f"Zero-PII feed written to `~/.config/bitflux/surplus_budget.json` for Forge & Example Project schedulers."
            ),
            "action_label": f"Copy `bitflux-colab {rec_flag}`",
            "action_copy": f"bitflux-colab {rec_flag} new -s gpu-sweep --gpu G4",
        })

    return suggestions


def collect_token_and_account_analytics(
    colab_info: Dict[str, Any],
    gcloud_info: Dict[str, Any],
    treasury: Dict[str, Any],
    colab_runs: List[Dict[str, Any]],
    *,
    force: bool = False,
) -> Dict[str, Any]:
    """Entry point called by cloud_hub_core.build_combined_snapshot()."""
    now_mono = time.monotonic()
    cached = _ANALYTICS_CACHE.get("full_analytics")
    if not force and cached and (now_mono - cached[0]) < 8.0:
        return copy.deepcopy(cached[1])

    acct_def = load_accounts_definition()
    fleet_probe = _probe_fleet_quotas(acct_def, force=force)
    ledger = _update_account_ledger(acct_def, fleet_probe, colab_info, gcloud_info, treasury)
    host_intervals = ledger.get("host_intervals") or {}
    colab_sessions = colab_info.get("sessions") or []

    token_data = _query_token_db(host_intervals, colab_sessions, colab_runs)
    accounts = _enrich_account_cards(ledger, acct_def, fleet_probe, token_data, colab_info, gcloud_info, treasury)
    suggestions = _build_smart_suggestions(accounts, token_data, colab_info, gcloud_info, treasury, fleet_probe)

    result = {
        "generated_at": _utc_now_iso(),
        "primary_reserve_pct": acct_def.get("primary_reserve_pct", 2.0),
        "fleet": {
            "self": fleet_probe.get("self") or _self_host(),
            "aligned": bool(fleet_probe.get("fleet_aligned", True)),
            "active_slots": fleet_probe.get("active_slots") or [],
            "nodes": fleet_probe.get("nodes") or {},
        },
        "accounts": accounts,
        "tokens": token_data,
        "suggestions": suggestions,
    }
    _ANALYTICS_CACHE["full_analytics"] = (now_mono, copy.deepcopy(result))
    return result
