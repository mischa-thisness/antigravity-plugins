#!/usr/bin/env python3
"""
Bitflux — Multi-Ultra (U1/U2/U3) Token, Colab & GCloud MCP Server + SEP-1865 Live App (`bitflux_cloud` v2.3.0).

Pure Python 3.9+ stdlib stdio MCP server supporting both newline-delimited JSON-RPC
and Content-Length framed transport. Exposes:
  - `open_cloud_hub`         (aux_pane + global sidebar interactive Mission Control UI)
  - `cloud_status`           (live Colab + GCloud runs, active GPUs, progress, combined burn)
  - `cloud_credits`          (unified Colab CU + GCloud credit treasury & per-GPU runway)
  - `cloud_hub_snapshot`     (app-only live refresh endpoint for the UI)
  - `cloud_run_log`          (live ANSI-stripped & redacted tail of any local/peer run log)
  - `cloud_emit_event`       (push project/special-run progress events into the live feed)
  - `cloud_configure_credits`(edit combined GCloud credit ledger & sync across peers)
  - `cloud_stop_session`     (safely stop an active Colab session to halt CU burn)
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Dict, List

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stdin, "reconfigure"):
    try:
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cloud_hub_core as core  # noqa: E402

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
NO_WIN = 0x08000000 if IS_WIN else 0
ULTRA_SWITCH_SCRIPT = Path.home() / ".local" / "bin" / "ultra-switch.py"
OAUTH_URL_RE = re.compile(r"(https://accounts\.google\.com/[^\s)\"'>]+)")
GOOGLE_CODE_RE = re.compile(r"^4/[0-9A-Za-z_-]{20,}$")
_CLOUD_AUTH_LOCK = threading.Lock()
_CLOUD_AUTH_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _read_clipboard_cloud() -> str:
    if IS_WIN:
        try:
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            u32.OpenClipboard.argtypes = [ctypes.c_void_p]
            u32.OpenClipboard.restype = ctypes.c_int
            u32.GetClipboardData.argtypes = [ctypes.c_uint]
            u32.GetClipboardData.restype = ctypes.c_void_p
            u32.CloseClipboard.argtypes = []
            u32.CloseClipboard.restype = ctypes.c_int
            k32.GlobalLock.argtypes = [ctypes.c_void_p]
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            k32.GlobalUnlock.restype = ctypes.c_int
            if not u32.OpenClipboard(None):
                return ""
            try:
                handle = u32.GetClipboardData(13)
                if not handle:
                    return ""
                ptr = k32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr) or ""
                finally:
                    k32.GlobalUnlock(handle)
            finally:
                u32.CloseClipboard()
        except Exception:
            return ""
    if IS_MAC:
        try:
            return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=2).stdout or ""
        except Exception:
            return ""
    for clip_cmd in (["wl-paste", "-n"], ["xclip", "-o", "-selection", "clipboard"], ["xsel", "-ob"]):
        try:
            if shutil.which(clip_cmd[0]):
                return subprocess.run(clip_cmd, capture_output=True, text=True, timeout=2).stdout or ""
        except Exception:
            continue
    return ""


def _open_cloud_browser(url: str) -> bool:
    if not (url or "").startswith("https://"):
        return False
    try:
        if IS_WIN:
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        if IS_MAC:
            subprocess.Popen(["open", url])
            return True
        return bool(webbrowser.open(url, new=2))
    except Exception:
        return False

SERVER_NAME = "bitflux_cloud"
SERVER_VERSION = "2.4.1"
APP_URI = "ui://bitflux/app.html"
UI_HTML_PATH = SCRIPT_DIR / "cloud_hub_ui.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

CLAUDE_TOOLSET_ALLOWLIST = frozenset({
    "cloud_status",
    "cloud_credits",
    "cloud_token_analytics",
    "cloud_claude_status",
    "cloud_hub_snapshot",
    "cloud_run_log",
    "cloud_stop_session",
})
ACTIVE_TOOLSET = "all"


def _active_tools() -> List[Dict[str, Any]]:
    if ACTIVE_TOOLSET == "claude":
        return [t for t in TOOLS if t.get("name") in CLAUDE_TOOLSET_ALLOWLIST]
    return list(TOOLS)


def _tool_allowed(name: str) -> bool:
    if ACTIVE_TOOLSET == "claude":
        return name in CLAUDE_TOOLSET_ALLOWLIST
    return True

PANE_META = {
    "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Bitflux"},
            {"type": "global", "title": "Bitflux"},
        ]
    },
}
MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_cloud_hub",
        "description": (
            "Open the interactive Bitflux dashboard in the side pane or sidebar: "
            "multi-account (U1/U2/U3) AI token usage & quota reset analytics, Anthropic Claude Desktop/Code "
            "quotas & prompt-cache ROI, interactive topology flow map, smart token optimizer, live Colab "
            "GPU/CPU sessions & project run progress bars across Peer Mesh workstations, live log tail viewer, "
            "GCloud fleet & BigQuery service spend, and combined Colab Compute Units + Google Cloud credits treasury."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": {
                    "type": "string",
                    "enum": ["overview", "claude", "live", "tokens", "colab", "gcloud", "events", "credits", "glossary"],
                    "description": "Optional initial tab (default: overview).",
                },
                "host": {
                    "type": "string",
                    "description": "Optional host filter (default: all).",
                },
                "force": {
                    "type": "boolean",
                    "description": "Bypass short TTL caches and force fresh live probes.",
                },
            },
        },
        "_meta": PANE_META,
    },
    {
        "name": "cloud_status",
        "description": (
            "Return a concise live operational status across Google Colab and Google Cloud (gcloud) "
            "across local and Peer Mesh workstations: active Colab sessions with resolved human names, "
            "in-flight project runs with parsed progress bars, active GCE VMs/Cloud Run jobs, and "
            "combined Colab + GCloud credit balance & burn rate."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "description": "Force fresh CLI/mesh telemetry probes."},
                "include_peers": {"type": "boolean", "description": "Query Peer Mesh host for remote runs/logs (default true)."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_credits",
        "description": (
            "Return the combined Google Colab Compute Units + Google Cloud (GCloud) credit treasury: "
            "live Colab CU balance & USD equivalent, configured GCloud monthly/promo credits minus spend, "
            "total combined cloud compute value, combined live $/hr burn rate, and per-GPU runway hours "
            "(G4 RTX PRO 6000, L4, A100, H100, T4, TPU v6e-1, CPU High-RAM)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "description": "Force fresh live Colab usage & GCloud VM probes."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_token_analytics",
        "description": (
            "Return multi-account (U1 Primary, U2 Secondary & U3 Tertiary) Antigravity AI token usage analytics, "
            "7-day weekly & 5-hour burst quota remaining, reset countdowns, token burn velocity, "
            "per-project unified AI Token + Colab Compute rankings, model-tier & context-depth breakdowns, "
            "and quantified Smart Token Optimization recommendations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string",
                    "enum": ["5h", "24h", "7d", "30d"],
                    "description": "Time window for primary token summary (default: 7d).",
                },
                "force": {"type": "boolean", "description": "Force fresh live quota & transcript probes."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_claude_status",
        "description": (
            "Return live Anthropic Claude module telemetry across local & Peer Mesh hosts: "
            "Claude Desktop & Claude Code CLI install/running status, live 5-hour/7-day (+ Opus/Sonnet) "
            "OAuth subscription quotas, Extra Usage overdraft guard, 5h/24h/7d/30d token & prompt-cache "
            "analytics, per-project & per-model tables, subscription ROI, smart optimization tips, "
            "and unified Tri-Ultra + Claude renewal calendar."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string",
                    "enum": ["5h", "24h", "7d", "30d"],
                    "description": "Time window for primary Claude token summary (default: 7d).",
                },
                "force": {"type": "boolean", "description": "Force fresh live OAuth & transcript probes."},
                "include_peers": {"type": "boolean", "description": "Aggregate Peer Mesh hosts (default true)."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_configure_claude",
        "description": (
            "Update the Bitflux Claude subscription ledger (~/.config/bitflux/claude_config.json) "
            "and mirror it across online Peer Mesh hosts: plan tier (evaluating/free/pro/max_5x/max_20x/team/api), "
            "monthly cost USD, billing renewal day, subscription status, Extra Usage guard, manual quota snapshot, and notes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "plan_tier": {
                    "type": "string",
                    "enum": ["evaluating", "free", "pro", "max_5x", "max_20x", "team", "api"],
                    "description": "Claude subscription plan tier.",
                },
                "plan_label": {"type": "string", "description": "Optional display label override."},
                "monthly_cost_usd": {"type": "number", "description": "Monthly subscription cost in USD (e.g. 20, 100, 200)."},
                "billing_day": {"type": "integer", "description": "Monthly billing renewal day of month (1-31)."},
                "subscription_status": {
                    "type": "string",
                    "enum": ["evaluating", "active", "canceled", "paused"],
                    "description": "Subscription lifecycle status.",
                },
                "extra_usage_guard": {"type": "boolean", "description": "Alert if Anthropic Extra Usage pay-per-token overdraft is enabled."},
                "manual_five_h_used_pct": {"type": "number", "description": "Optional observed 5H % used when OAuth CLI is not linked."},
                "manual_seven_d_used_pct": {"type": "number", "description": "Optional observed 7D % used when OAuth CLI is not linked."},
                "notes": {"type": "string", "description": "Optional notes."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_hub_snapshot",
        "description": "App-only live refresh snapshot for the Bitflux UI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean"},
                "include_peers": {"type": "boolean"},
            },
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "cloud_run_log",
        "description": (
            "Fetch the live ANSI-stripped, secret-redacted log tail of any Colab or GCloud project run "
            "on local or Peer Mesh workstations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "Workstation host where the log file resides."},
                "path": {"type": "string", "description": "Absolute path to the .log or .jsonl file."},
                "lines": {"type": "integer", "description": "Number of tail lines to return (default 120, max 400)."},
            },
            "required": ["path"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_emit_event",
        "description": (
            "Emit a structured live progress or milestone event into the Bitflux activity feed "
            "whenever pushing a project, starting a special Colab/GCloud run, reaching a milestone, or finishing a job."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project name (e.g. example-project, PhysProof)."},
                "title": {"type": "string", "description": "Concise event headline."},
                "status": {
                    "type": "string",
                    "enum": ["info", "provisioning", "running", "completed", "failed", "warning"],
                    "description": "Event lifecycle status.",
                },
                "platform": {"type": "string", "enum": ["colab", "gcloud", "claude", "hybrid"], "description": "Target cloud platform."},
                "session": {"type": "string", "description": "Optional Colab session or GCP VM/job name."},
                "gpu": {"type": "string", "description": "Optional accelerator (e.g. G4, L4, A100, H100, CPU High-RAM)."},
                "stage": {"type": "string", "description": "Optional current stage label (e.g. 'Cell 3/6' or 'Pass 1 50/80')."},
                "progress_pct": {"type": "number", "description": "Optional 0-100 progress percentage."},
                "detail": {"type": "string", "description": "Optional details, output summary, or Drive URL."},
                "log_path": {"type": "string", "description": "Optional local log path for 1-click tail inspection."},
                "cost_cu": {"type": "number", "description": "Optional estimated CUs consumed."},
                "cost_usd": {"type": "number", "description": "Optional estimated USD spent."},
            },
            "required": ["project", "title"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_configure_credits",
        "description": (
            "Update the unified Colab + GCloud credit ledger (~/.config/bitflux/credits.json) "
            "and mirror it automatically to the peer machine over Peer Mesh. Supports manual credits, "
            "recurring monthly auto-accrual (with 12-month stacking/expiry), live BigQuery Cloud Billing "
            "Export auto-polling, console-verified credit line items, Colab $/CU rate, and watched dirs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "monthly_ai_ultra_credit_usd": {"type": "number", "description": "Static monthly GCP credit in USD (ignored when auto_accrual_enabled is true)."},
                "promo_trial_credit_usd": {"type": "number", "description": "One-time GCP promo / free trial credit balance in USD (e.g. 300)."},
                "manual_mtd_spend_usd": {"type": "number", "description": "Tracked month-to-date GCP credit spend in USD (auto-replaced when BigQuery export is live)."},
                "billing_project_id": {"type": "string", "description": "Optional default GCP billing project ID."},
                "notes": {"type": "string", "description": "Optional ledger note."},
                "auto_accrual_enabled": {"type": "boolean", "description": "Enable automatic monthly credit accrual (e.g. Google AI Ultra $100/mo)."},
                "auto_accrual_label": {"type": "string", "description": "Label for recurring credit tranche."},
                "auto_accrual_monthly_usd": {"type": "number", "description": "Monthly recurring credit amount in USD (e.g. 100)."},
                "auto_accrual_start_date": {"type": "string", "description": "First accrual date in YYYY-MM-DD format (e.g. 2026-11-23)."},
                "auto_accrual_grant_day": {"type": "integer", "description": "Day of month (1-28) new monthly tranche accrues."},
                "auto_accrual_expiry_months": {"type": "integer", "description": "Months before each accrued tranche expires (default 12)."},
                "bq_enabled": {"type": "boolean", "description": "Enable native BigQuery Cloud Billing Export live auto-polling."},
                "bq_project_id": {"type": "string", "description": "GCP project hosting the BigQuery Cloud Billing export dataset."},
                "bq_dataset": {"type": "string", "description": "BigQuery dataset name (leave blank to auto-discover *billing* dataset)."},
                "bq_table": {"type": "string", "description": "BigQuery table name (leave blank to auto-discover gcp_billing_export_v1_*)."},
                "bq_lookback_months": {"type": "integer", "description": "Lookback window in months for BigQuery credit consumption (default 12)."},
                "bq_refresh_interval_min": {"type": "integer", "description": "BigQuery query cache interval in minutes (default 15)."},
                "console_verified_balance_usd": {"type": "number", "description": "Exact remaining GCloud credit balance read from Cloud Billing Console."},
                "console_verified_account_id": {"type": "string", "description": "Billing Account ID verified in Cloud Console."},
                "console_verified_credits": {
                    "type": "array",
                    "description": "Exact active credit line items observed in Cloud Billing Console.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string"},
                            "original_usd": {"type": "number"},
                            "remaining_usd": {"type": "number"},
                            "expires_at": {"type": "string"},
                        },
                    },
                },
                "clear_console_verified": {"type": "boolean", "description": "Clear stored console-verified snapshot to revert to accrual/BigQuery calculation."},
                "cu_usd_rate": {"type": "number", "description": "USD equivalent per Colab Compute Unit (default 0.10)."},
                "monthly_cu_grant": {"type": "number", "description": "Monthly Colab CU allowance (default 2500 for Google AI Ultra)."},
                "plan_name": {"type": "string", "description": "Colab subscription label (default 'Google AI Ultra')."},
                "watch_dirs": {"type": "array", "items": {"type": "string"}, "description": "Extra project root directories to scan for Colab/GCloud logs."},
                "watched_logs": {"type": "array", "items": {"type": "string"}, "description": "Extra explicit log file paths to monitor."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_stop_session",
        "description": (
            "Safely terminate an active Google Colab runtime session on a local or Peer Mesh workstation "
            "to stop CU burn immediately (supports isolated --config state files and U1/U2/U3 ADC slots)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "description": "Colab session name (e.g. pt-nb09-optix)."},
                "host": {"type": "string", "description": "Workstation host that owns the session config."},
                "config_path": {"type": "string", "description": "Optional isolated *_colab_state.json path for the session."},
                "slot": {"type": "string", "enum": ["primary", "secondary", "tertiary", ""], "description": "Optional Ultra slot (primary/secondary/tertiary) for isolated ADC sessions."},
            },
            "required": ["session"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "cloud_switch_account",
        "description": (
            "App-only sanctioned 4-node Ultra Fleet & Cloud subscription switcher: sync U1/U2/U3 across "
            "all 4 nodes (Windows, Mac, Zima, Pixel — atomic desktop gcloud/active_slot + guided official "
            "Google OAuth for out-of-sync agy nodes), isolated per-slot Colab ADC OAuth, AI Credits "
            "fleet overdraft lock, and NanoKVM-Pro HUD refresh."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "status",
                        "fleet_status",
                        "fleet_sync_slot",
                        "fleet_start_node",
                        "fleet_poll_session",
                        "fleet_submit_code",
                        "fleet_cancel",
                        "switch_gcloud",
                        "start_gcloud_login",
                        "start_colab_adc_login",
                        "start_colab_reauth",
                        "submit_code",
                        "poll_session",
                        "refresh_hud",
                        "toggle_ai_credits",
                        "sync_peer",
                        "launch_claude_desktop",
                        "refresh_claude_usage",
                    ],
                },
                "target": {"type": "string", "enum": ["primary", "secondary", "tertiary"]},
                "node": {"type": "string"},
                "mode": {"type": "string"},
                "enabled": {"type": "boolean"},
                "force": {"type": "boolean"},
                "session_id": {"type": "string"},
                "code": {"type": "string"},
            },
            "required": ["action"],
        },
        "_meta": APP_ONLY,
    },
]


def _load_ui_html() -> str:
    if UI_HTML_PATH.exists():
        return UI_HTML_PATH.read_text(encoding="utf-8")
    return "<!doctype html><html><body><h3>Bitflux UI missing</h3></body></html>"


def _compact_status_text(snap: Dict[str, Any]) -> str:
    t = snap.get("treasury") or {}
    comb = t.get("combined") or {}
    c_tr = t.get("colab") or {}
    g_tr = t.get("gcloud") or {}
    sessions = (snap.get("colab") or {}).get("sessions") or []
    runs = snap.get("runs") or []
    live_runs = [r for r in runs if r.get("live") or r.get("status") in ("running", "provisioning")]
    vms = (snap.get("gcloud") or {}).get("vms") or []

    lines = [
        f"Bitflux ({snap.get('self_host')}) — {snap.get('generated_at')}",
        f"Combined Compute Credit: ${comb.get('total_usd_equiv', 0):.2f} USD eq "
        f"(Colab {c_tr.get('balance_cu')} CU ≈ ${c_tr.get('equiv_usd', 0):.2f} + "
        f"GCloud ${g_tr.get('remaining_usd', 0):.2f} remaining)",
        f"Combined Live Burn: ${comb.get('live_burn_usd_hr', 0):.2f}/hr "
        f"(Colab {c_tr.get('live_burn_cu_hr', 0):.2f} CU/hr + GCloud ${g_tr.get('live_vm_burn_usd_hr', 0):.2f}/hr)",
        f"Active Colab Sessions ({len(sessions)}):",
    ]
    if sessions:
        for s in sessions:
            pct = f" ({s['progress_pct']}%)" if s.get("progress_pct") is not None else ""
            stage = f" — {s.get('stage')}" if s.get("stage") else ""
            sub = f" | {s.get('substep')}" if s.get("substep") else ""
            lines.append(
                f"  - {s.get('name')} [{s.get('hardware')}/{s.get('variant')}] on {s.get('host')} "
                f"({s.get('project')}){stage}{sub}{pct}"
            )
    else:
        lines.append("  - None (0.00 CU/hr idle)")

    lines.append(f"Live / Recent Project Runs ({len(live_runs)} active / {len(runs)} tracked):")
    for r in runs[:8]:
        pct = f" {r['progress_pct']}%" if r.get("progress_pct") is not None else ""
        sub = f" — {r.get('substep')}" if r.get("substep") else ""
        lines.append(
            f"  - [{str(r.get('status') or '').upper()}{pct}] {r.get('project')}/{r.get('session')} "
            f"({r.get('host')}): {r.get('stage')}{sub}"
        )

    gc = snap.get("gcloud") or {}
    if gc.get("authenticated"):
        lines.append(
            f"GCloud: authenticated as {gc.get('account')} (project={gc.get('project') or 'unset'}), "
            f"{gc.get('running_vms_count', 0)}/{len(vms)} VMs running, "
            f"{len(gc.get('cloud_run_jobs') or [])} Cloud Run jobs."
        )
    else:
        lines.append("GCloud: CLI installed, not signed in yet (`gcloud auth login --no-launch-browser`).")

    cl = snap.get("claude") or {}
    if cl:
        c_rt = cl.get("runtime") or {}
        c_pl = cl.get("plan") or {}
        c_q = cl.get("quota") or {}
        c_5h = (c_q.get("five_hour") or {}).get("remaining_pct")
        c_7d = (c_q.get("seven_day") or {}).get("remaining_pct")
        c_w7 = ((cl.get("tokens") or {}).get("windows") or {}).get("7d") or {}
        q_str = (
            f"7D {c_7d:.1f}% / 5H {c_5h:.1f}% left"
            if (c_7d is not None and c_5h is not None)
            else f"quota={c_q.get('status') or 'unlinked'}"
        )
        desk_st = "running" if c_rt.get("desktop_running") else ("installed" if c_rt.get("desktop_installed") else "not installed")
        cli_st = f"CLI v{c_rt.get('cli_version') or '?'}" if c_rt.get("cli_installed") else "CLI not installed"
        lines.append(
            f"Claude ({c_pl.get('plan_label') or 'Claude'} · {c_pl.get('status') or 'evaluating'}): "
            f"Desktop {desk_st} ({c_rt.get('desktop_version') or '—'}), {cli_st}, {q_str}, "
            f"7D {c_w7.get('total', 0):,} tok (~${c_w7.get('est_api_usd', 0.0):.2f} API eq)."
        )
    return "\n".join(lines)


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "open_cloud_hub":
        force = bool(args.get("force", False))
        snap = core.build_combined_snapshot(force=force, include_peers=True)
        raw_tab = str(args.get("tab") or "overview").strip().lower()
        snap["initial_tab"] = "colab" if raw_tab == "live" else raw_tab
        snap["initial_host"] = str(args.get("host") or "all")
        return {
            "content": [{"type": "text", "text": _compact_status_text(snap)}],
            "structuredContent": snap,
        }

    if name == "cloud_token_analytics":
        force = bool(args.get("force", False))
        win = str(args.get("window") or "7d").strip().lower()
        if win not in ("5h", "24h", "7d", "30d"):
            win = "7d"
        snap = core.build_combined_snapshot(force=force, include_peers=True)
        an = snap.get("analytics") or {}
        tok = an.get("tokens") or {}
        payload = {
            "ok": True,
            "generated_at": snap.get("generated_at"),
            "selected_window": win,
            "window_summary": (tok.get("windows") or {}).get(win) or {},
            "all_windows": tok.get("windows") or {},
            "accounts": an.get("accounts") or [],
            "fleet": an.get("fleet") or {},
            "top_projects": ((tok.get("projects_by_window") or {}).get(win) or tok.get("by_project") or [])[:12],
            "by_model": tok.get("by_model") or [],
            "by_category": tok.get("by_category") or [],
            "context_buckets": tok.get("context_buckets") or [],
            "suggestions": an.get("suggestions") or [],
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    if name == "cloud_claude_status":
        force = bool(args.get("force", False))
        include_peers = args.get("include_peers", True) is not False
        win = str(args.get("window") or "7d").strip().lower()
        if win not in ("5h", "24h", "7d", "30d"):
            win = "7d"
        snap = core.build_combined_snapshot(force=force, include_peers=include_peers)
        cl = snap.get("claude") or {}
        tok = cl.get("tokens") or {}
        payload = {
            "ok": bool(cl.get("ok", True)),
            "generated_at": snap.get("generated_at"),
            "selected_window": win,
            "runtime": cl.get("runtime") or {},
            "hosts": cl.get("hosts") or [],
            "plan": cl.get("plan") or {},
            "quota": cl.get("quota") or {},
            "window_summary": (tok.get("windows") or {}).get(win) or {},
            "all_windows": tok.get("windows") or {},
            "top_projects": ((tok.get("projects_by_window") or {}).get(win) or tok.get("by_project") or [])[:12],
            "by_model": tok.get("by_model") or [],
            "context_buckets": tok.get("context_buckets") or [],
            "recent_sessions": tok.get("recent_sessions") or [],
            "suggestions": cl.get("suggestions") or [],
            "subscription_portfolio": cl.get("subscription_portfolio") or {},
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    if name == "cloud_configure_claude":
        patch: Dict[str, Any] = {}
        for k in ("plan_tier", "plan_label", "monthly_cost_usd", "billing_day", "subscription_status", "extra_usage_guard", "notes"):
            if k in args and args[k] is not None:
                patch[k] = args[k]
        mq: Dict[str, Any] = {}
        if "manual_five_h_used_pct" in args and args["manual_five_h_used_pct"] is not None:
            mq["five_h_used_pct"] = float(args["manual_five_h_used_pct"])
            mq["recorded_at"] = core.utc_now_iso()
        if "manual_seven_d_used_pct" in args and args["manual_seven_d_used_pct"] is not None:
            mq["seven_d_used_pct"] = float(args["manual_seven_d_used_pct"])
            mq["recorded_at"] = core.utc_now_iso()
        if mq:
            patch["manual_quota"] = mq
        res = core.save_claude_config(patch, sync_peer=True)
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "cloud_hub_snapshot":
        force = bool(args.get("force", False))
        include_peers = args.get("include_peers", True) is not False
        snap = core.build_combined_snapshot(force=force, include_peers=include_peers)
        return {
            "content": [{"type": "text", "text": json.dumps({"ok": True, "generated_at": snap.get("generated_at")})}],
            "structuredContent": snap,
        }

    if name == "cloud_status":
        force = bool(args.get("force", False))
        include_peers = args.get("include_peers", True) is not False
        snap = core.build_combined_snapshot(force=force, include_peers=include_peers)
        compact = {
            "ok": True,
            "generated_at": snap.get("generated_at"),
            "hosts": snap.get("hosts"),
            "treasury": snap.get("treasury"),
            "watchdog": snap.get("watchdog"),
            "surplus_budget_path": snap.get("surplus_budget_path"),
            "active_colab_sessions": (snap.get("colab") or {}).get("sessions") or [],
            "gcloud": {
                "authenticated": (snap.get("gcloud") or {}).get("authenticated"),
                "account": (snap.get("gcloud") or {}).get("account"),
                "project": (snap.get("gcloud") or {}).get("project"),
                "running_vms_count": (snap.get("gcloud") or {}).get("running_vms_count"),
                "vms": (snap.get("gcloud") or {}).get("vms") or [],
                "cloud_run_jobs": (snap.get("gcloud") or {}).get("cloud_run_jobs") or [],
            },
            "claude": {
                "runtime": (snap.get("claude") or {}).get("runtime") or {},
                "plan": (snap.get("claude") or {}).get("plan") or {},
                "quota": (snap.get("claude") or {}).get("quota") or {},
                "tokens_7d": (((snap.get("claude") or {}).get("tokens") or {}).get("windows") or {}).get("7d") or {},
                "subscription_portfolio": (snap.get("claude") or {}).get("subscription_portfolio") or {},
            },
            "runs": [
                {
                    "session": r.get("session"),
                    "project": r.get("project"),
                    "host": r.get("host"),
                    "status": r.get("status"),
                    "live": r.get("live"),
                    "gpu": r.get("gpu"),
                    "stage": r.get("stage"),
                    "substep": r.get("substep"),
                    "progress_pct": r.get("progress_pct"),
                    "last_error": r.get("last_error"),
                    "updated_at": r.get("updated_at"),
                    "log_path": r.get("log_path"),
                }
                for r in (snap.get("runs") or [])[:15]
            ],
            "recent_events": (snap.get("events") or [])[:15],
        }
        return {
            "content": [{"type": "text", "text": json.dumps(compact, indent=2, ensure_ascii=False)}],
            "structuredContent": compact,
        }

    if name == "cloud_credits":
        force = bool(args.get("force", False))
        snap = core.build_combined_snapshot(force=force, include_peers=True)
        payload = {
            "ok": True,
            "generated_at": snap.get("generated_at"),
            "treasury": snap.get("treasury"),
            "active_colab_sessions": len((snap.get("colab") or {}).get("sessions") or []),
            "running_gcp_vms": (snap.get("gcloud") or {}).get("running_vms_count", 0),
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    if name == "cloud_run_log":
        res = core.get_run_log(
            host=str(args.get("host") or ""),
            path_str=str(args.get("path") or ""),
            lines=int(args.get("lines") or 120),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "cloud_emit_event":
        res = core.emit_event(
            project=str(args.get("project") or "general"),
            title=str(args.get("title") or "Cloud update"),
            status=str(args.get("status") or "info"),
            platform_name=str(args.get("platform") or "colab"),
            session=str(args.get("session") or ""),
            gpu=str(args.get("gpu") or ""),
            stage=str(args.get("stage") or ""),
            progress_pct=args.get("progress_pct"),
            detail=str(args.get("detail") or ""),
            log_path=str(args.get("log_path") or ""),
            cost_cu=args.get("cost_cu"),
            cost_usd=args.get("cost_usd"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
        }

    if name == "cloud_configure_credits":
        patch: Dict[str, Any] = {}
        colab_patch: Dict[str, Any] = {}
        gcloud_patch: Dict[str, Any] = {}
        accrual_patch: Dict[str, Any] = {}
        bq_patch: Dict[str, Any] = {}
        cv_patch: Dict[str, Any] = {}

        for k in ("cu_usd_rate", "monthly_cu_grant", "plan_name"):
            if k in args and args[k] is not None:
                colab_patch[k] = args[k]
        for k in ("monthly_ai_ultra_credit_usd", "promo_trial_credit_usd", "manual_mtd_spend_usd", "billing_project_id", "notes"):
            if k in args and args[k] is not None:
                gcloud_patch[k] = args[k]

        accrual_map = {
            "auto_accrual_enabled": "enabled",
            "auto_accrual_label": "label",
            "auto_accrual_monthly_usd": "monthly_grant_usd",
            "auto_accrual_start_date": "start_date",
            "auto_accrual_grant_day": "grant_day_of_month",
            "auto_accrual_expiry_months": "expiry_months",
        }
        for arg_k, cfg_k in accrual_map.items():
            if arg_k in args and args[arg_k] is not None:
                accrual_patch[cfg_k] = args[arg_k]

        bq_map = {
            "bq_enabled": "enabled",
            "bq_project_id": "project_id",
            "bq_dataset": "dataset",
            "bq_table": "table",
            "bq_lookback_months": "lookback_months",
            "bq_refresh_interval_min": "refresh_interval_min",
        }
        for arg_k, cfg_k in bq_map.items():
            if arg_k in args and args[arg_k] is not None:
                bq_patch[cfg_k] = args[arg_k]

        if args.get("clear_console_verified"):
            cv_patch = {"verified_at": "", "account_id": "", "total_remaining_usd": None, "credits": []}
        else:
            if "console_verified_balance_usd" in args and args["console_verified_balance_usd"] is not None:
                cv_patch["total_remaining_usd"] = float(args["console_verified_balance_usd"])
                cv_patch["verified_at"] = core.utc_now_iso()
            if "console_verified_account_id" in args and args["console_verified_account_id"] is not None:
                cv_patch["account_id"] = str(args["console_verified_account_id"])
            if "console_verified_credits" in args and isinstance(args["console_verified_credits"], list):
                cv_patch["credits"] = args["console_verified_credits"]
                cv_patch["verified_at"] = core.utc_now_iso()

        if accrual_patch:
            gcloud_patch["auto_accrual"] = accrual_patch
        if bq_patch:
            gcloud_patch["bigquery_billing"] = bq_patch
        if cv_patch:
            gcloud_patch["console_verified"] = cv_patch
        if colab_patch:
            patch["colab"] = colab_patch
        if gcloud_patch:
            patch["gcloud"] = gcloud_patch
        for k in ("watch_dirs", "watched_logs"):
            if k in args and isinstance(args[k], list):
                patch[k] = args[k]
        res = core.save_credits_config(patch, sync_peer=True)
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "cloud_stop_session":
        res = core.stop_colab_session(
            session=str(args.get("session") or ""),
            host=str(args.get("host") or ""),
            config_path=str(args.get("config_path") or ""),
            slot=str(args.get("slot") or ""),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "cloud_switch_account":
        res = _handle_cloud_switch_account(args)
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    raise ValueError(f"Unknown tool: {name}")


def _run_ultra_cli(args: List[str], timeout: float = 20.0) -> Dict[str, Any]:
    if not ULTRA_SWITCH_SCRIPT.is_file():
        return {"ok": False, "error": f"missing_script: {ULTRA_SWITCH_SCRIPT}"}
    py = shutil.which("python") or shutil.which("python3") or sys.executable
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    try:
        p = subprocess.run(
            [py, "-X", "utf8", str(ULTRA_SWITCH_SCRIPT), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WIN,
            env=env,
        )
        out = (p.stdout or "").strip()
        if out.startswith("{"):
            return json.loads(out)
        return {"ok": p.returncode == 0, "stdout": out, "stderr": (p.stderr or "").strip()}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _spawn_oauth_session(
    kind: str,
    cmd: List[str],
    target: str,
    *,
    extra_env: Dict[str, str] | None = None,
    on_success_copy: tuple[Path, Path] | None = None,
) -> Dict[str, Any]:
    with _CLOUD_AUTH_LOCK:
        for old in _CLOUD_AUTH_SESSIONS.values():
            ev = old.get("stop_watch")
            if ev is not None:
                ev.set()
    baseline_clip = _read_clipboard_cloud().strip()
    resolved = list(cmd)
    if resolved:
        exe = shutil.which(resolved[0])
        if exe:
            resolved[0] = exe
    proc_env = os.environ.copy()
    if extra_env:
        proc_env.update(extra_env)
    try:
        proc = subprocess.Popen(
            resolved,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=proc_env,
            creationflags=NO_WIN,
        )
    except Exception as e:
        return {"ok": False, "kind": kind, "error": f"spawn_failed: {e}"}

    sid = f"{kind}-{uuid.uuid4().hex[:8]}"
    stop_ev = threading.Event()
    sess: Dict[str, Any] = {
        "id": sid,
        "kind": kind,
        "target": target,
        "proc": proc,
        "lines": [],
        "done": False,
        "submitted": False,
        "auto_caught": False,
        "result": None,
        "returncode": None,
        "stop_watch": stop_ev,
        "on_success_copy": on_success_copy,
        "created_at": time.time(),
    }
    with _CLOUD_AUTH_LOCK:
        _CLOUD_AUTH_SESSIONS[sid] = sess

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                ln = line.rstrip("\r\n")
                if ln:
                    sess["lines"].append(ln)
        except Exception:
            pass
        finally:
            try:
                sess["returncode"] = proc.wait(timeout=2)
            except Exception:
                sess["returncode"] = proc.poll()
            sess["done"] = True

    threading.Thread(target=_reader, daemon=True).start()

    auth_url = ""
    deadline = time.time() + 10.0
    while time.time() < deadline:
        for ln in list(sess["lines"]):
            m = OAUTH_URL_RE.search(ln)
            if m:
                auth_url = m.group(1).rstrip(").,;\"'")
                break
        if auth_url or sess["done"]:
            break
        time.sleep(0.2)

    opened = _open_cloud_browser(auth_url) if auth_url else False
    if auth_url:
        def _clip_watch() -> None:
            end_t = time.time() + 240.0
            last_seen = baseline_clip
            while not stop_ev.is_set() and time.time() < end_t:
                time.sleep(0.45)
                if stop_ev.is_set() or sess.get("submitted"):
                    return
                c = _read_clipboard_cloud().strip()
                if not c or c == last_seen:
                    continue
                last_seen = c
                if GOOGLE_CODE_RE.match(c):
                    sess["auto_caught"] = True
                    _handle_cloud_switch_account({"action": "submit_code", "session_id": sid, "code": c})
                    return

        threading.Thread(target=_clip_watch, daemon=True).start()

    return {
        "ok": bool(auth_url),
        "kind": kind,
        "target": target,
        "session_id": sid,
        "auth_url": auth_url,
        "browser_opened": opened,
        "clipboard_watching": bool(auth_url),
        "recent_logs": list(sess["lines"])[-10:],
        "error": "" if auth_url else ("exited_early" if sess["done"] else "oauth_url_timeout"),
    }


_ULTRA_FLEET_MOD = None


def _get_ultra_fleet_core():
    global _ULTRA_FLEET_MOD
    if _ULTRA_FLEET_MOD is not None:
        return _ULTRA_FLEET_MOD
    import importlib.util
    candidates = [
        Path.home() / ".gemini" / "config" / "plugins" / "homelab" / "scripts" / "ultra_fleet_core.py",
        Path(__file__).resolve().parents[2] / "homelab" / "scripts" / "ultra_fleet_core.py",
        Path.home() / "Projects" / "homelab" / "plugin" / "homelab" / "scripts" / "ultra_fleet_core.py",
    ]
    for cand in candidates:
        if cand.is_file():
            try:
                spec = importlib.util.spec_from_file_location("bitflux_ultra_fleet_core", str(cand))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    _ULTRA_FLEET_MOD = mod
                    return mod
            except Exception:
                continue
    return None


def _handle_cloud_switch_account(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    target = str(args.get("target") or "primary").strip().lower()
    if target not in ("primary", "secondary", "tertiary"):
        target = "primary"

    if action == "status":
        d = _run_ultra_cli(["status", "--local-only", "--json"], timeout=15.0)
        return {"ok": bool(d.get("ok")), "cloud": d.get("cloud") or {}, "local": d.get("local") or {}}

    if action == "fleet_status":
        d = _run_ultra_cli(["status", "--json"], timeout=28.0)
        return d

    if action == "fleet_sync_slot":
        # 1. Atomically align desktop gcloud + active_slot.json across Win/Mac
        cloud_res = _run_ultra_cli(["fleet-cloud", "--target", target, "--json"], timeout=24.0)
        # 2. Mirror active_slot.json + credits + ADC + ultra-switch.py to online peers (non-fatal)
        try:
            peer_sync = core.sync_tri_ultra_to_peer("", include_plugin_pull=False, force_probe=False)
        except Exception as exc:
            peer_sync = {"ok": False, "error": core.redact(str(exc))[:140]}
        core._CACHE.clear()
        # 3. Start guided official Google OAuth queue ONLY for nodes whose agy is not yet on target
        uf = _get_ultra_fleet_core()
        if uf is None:
            return {
                "ok": bool(cloud_res.get("ok")),
                "target": target,
                "cloud_sync": cloud_res,
                "peer_sync": peer_sync,
                "error": "ultra_fleet_core_not_installed",
            }
        agy_res = uf._start_auto_sync_fleet(target=target)
        return {
            "ok": bool(agy_res.get("ok") or agy_res.get("already_aligned")),
            "target": target,
            "cloud_sync": cloud_res,
            "peer_sync": peer_sync,
            **agy_res,
        }

    if action == "fleet_start_node":
        uf = _get_ultra_fleet_core()
        if uf is None:
            return {"ok": False, "error": "ultra_fleet_core_not_installed"}
        node = str(args.get("node") or "").strip()
        mode = str(args.get("mode") or "no_browser").strip().lower()
        return uf._start_interactive_agy_switch(node, mode=mode, auto_open=True, watch_clipboard=True, target_slot=target)

    if action == "fleet_poll_session":
        uf = _get_ultra_fleet_core()
        if uf is None:
            return {"ok": False, "state": "failed", "error": "ultra_fleet_core_not_installed"}
        return uf._poll_session(str(args.get("session_id") or ""))

    if action == "fleet_submit_code":
        uf = _get_ultra_fleet_core()
        if uf is None:
            return {"ok": False, "error": "ultra_fleet_core_not_installed"}
        res = uf._submit_interactive_code(
            str(args.get("node") or ""),
            str(args.get("session_id") or ""),
            str(args.get("code") or ""),
        )
        if res.get("ok"):
            core._CACHE.clear()
        return res

    if action == "fleet_cancel":
        uf = _get_ultra_fleet_core()
        if uf is None:
            return {"ok": True, "cancelled": False}
        return uf._cancel_session(str(args.get("session_id") or ""))

    if action == "switch_gcloud":
        res = _run_ultra_cli(["fleet-cloud", "--target", target, "--json"], timeout=24.0)
        core._CACHE.clear()
        return res

    if action == "refresh_hud":
        return _run_ultra_cli(["refresh-hud", "--json"], timeout=10.0)

    if action == "toggle_ai_credits":
        st_arg = "on" if bool(args.get("enabled", False)) else "off"
        res = _run_ultra_cli(["ai-credits", st_arg, "--fleet", "--json"], timeout=22.0)
        core._CACHE.clear()
        return res

    if action == "sync_peer":
        return core.sync_tri_ultra_to_peer("", include_plugin_pull=False, force_probe=True)

    if action == "launch_claude_desktop":
        if core.claude_mod is None:
            return {"ok": False, "error": "claude_telemetry_unavailable"}
        res = core.claude_mod.launch_claude_desktop()
        core._CACHE.pop("local_snapshot", None)
        core._CACHE.pop("combined_snapshot", None)
        return res

    if action == "refresh_claude_usage":
        if core.claude_mod is None:
            return {"ok": False, "error": "claude_telemetry_unavailable"}
        core._CACHE.pop("local_snapshot", None)
        core._CACHE.pop("combined_snapshot", None)
        return core.claude_mod.collect_claude_local(force=True)

    if action == "start_gcloud_login":
        _run_ultra_cli(["cloud", "--target", target, "--json"], timeout=15.0)
        return _spawn_oauth_session("gcloud", ["gcloud", "auth", "login", "--no-launch-browser"], target)

    if action == "start_colab_adc_login":
        gc_bin = core._find_gcloud_bin()
        if not gc_bin:
            return {"ok": False, "error": "gcloud_cli_not_installed"}
        slot_k = target if target in ("primary", "secondary", "tertiary") else "secondary"
        adc_cfg_dir = core.GCLOUD_ADC_DIR / slot_k
        adc_cfg_dir.mkdir(parents=True, exist_ok=True)
        core.COLAB_ADC_DIR.mkdir(parents=True, exist_ok=True)
        src_adc = adc_cfg_dir / "application_default_credentials.json"
        dst_adc = core.COLAB_ADC_DIR / f"{slot_k}.json"
        scopes = (
            "openid,"
            "https://www.googleapis.com/auth/cloud-platform,"
            "https://www.googleapis.com/auth/userinfo.email,"
            "https://www.googleapis.com/auth/colaboratory"
        )
        return _spawn_oauth_session(
            "colab_adc",
            [gc_bin, "auth", "application-default", "login", "--no-launch-browser", f"--scopes={scopes}"],
            slot_k,
            extra_env={"CLOUDSDK_CONFIG": str(adc_cfg_dir)},
            on_success_copy=(src_adc, dst_adc),
        )

    if action == "start_colab_reauth":
        force = bool(args.get("force", False))
        cb = shutil.which("colab")
        if not cb:
            return {"ok": False, "error": "colab_cli_not_installed"}
        if not force:
            p_s = subprocess.run([cb, "sessions"], capture_output=True, text=True, timeout=12, creationflags=NO_WIN)
            out_s = (p_s.stdout or "").strip()
            if p_s.returncode == 0 and out_s and "no active" not in out_s.lower():
                lines = [ln for ln in out_s.splitlines() if ln.strip() and not ln.strip().startswith("─") and "NAME" not in ln.upper()]
                if lines:
                    return {"ok": False, "error": "active_colab_sessions_detected", "detail": "Stop active Colab sessions first (or check Force) before switching Colab account."}
        p_lo = subprocess.run([cb, "logout"], capture_output=True, text=True, timeout=12, creationflags=NO_WIN)
        if p_lo.returncode != 0:
            return {"ok": False, "error": f"colab_logout_failed: {(p_lo.stderr or p_lo.stdout).strip()}"}
        meta_path = core.HUB_CONFIG_DIR / "active_slot.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        except Exception:
            meta = {}
        meta["colab_slot"] = target
        meta["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return _spawn_oauth_session("colab", [cb, "usage"], target)

    if action == "poll_session":
        sid = str(args.get("session_id") or "")
        with _CLOUD_AUTH_LOCK:
            sess = _CLOUD_AUTH_SESSIONS.get(sid)
        if not sess:
            return {"ok": False, "state": "expired"}
        if sess.get("result") is not None:
            r = dict(sess["result"])
            r["state"] = "completed" if r.get("ok") else "failed"
            return r
        if sess.get("submitted"):
            return {"ok": True, "state": "submitting", "kind": sess.get("kind"), "target": sess.get("target")}
        return {"ok": True, "state": "waiting", "kind": sess.get("kind"), "target": sess.get("target")}

    if action == "submit_code":
        sid = str(args.get("session_id") or "")
        code = str(args.get("code") or "").strip()
        if not code:
            return {"ok": False, "error": "code_required"}
        with _CLOUD_AUTH_LOCK:
            sess = _CLOUD_AUTH_SESSIONS.get(sid)
        if not sess:
            return {"ok": False, "error": "session_not_found_or_expired"}
        if sess.get("submitted"):
            return sess.get("result") or {"ok": True, "already_submitted": True}
        sess["submitted"] = True
        ev = sess.get("stop_watch")
        if ev is not None:
            ev.set()
        proc = sess.get("proc")
        if proc is None or proc.poll() is not None or proc.stdin is None:
            res = {"ok": False, "error": "session_already_closed", "recent_logs": list(sess.get("lines") or [])[-10:]}
            sess["result"] = res
            return res
        try:
            proc.stdin.write(code + "\n")
            proc.stdin.flush()
        except Exception as e:
            res = {"ok": False, "error": f"stdin_failed: {e}"}
            sess["result"] = res
            return res
        deadline = time.time() + 25.0
        while time.time() < deadline and not sess.get("done"):
            time.sleep(0.25)
        ok = bool(sess.get("done") and sess.get("returncode") == 0)
        if ok:
            copy_pair = sess.get("on_success_copy")
            if copy_pair and len(copy_pair) == 2:
                src_p, dst_p = copy_pair
                try:
                    if src_p.is_file():
                        core.write_private_file(dst_p, src_p.read_bytes())
                except Exception:
                    pass
            core._CACHE.clear()
            _run_ultra_cli(["refresh-hud", "--json"], timeout=8.0)
        res = {
            "ok": ok,
            "kind": sess.get("kind"),
            "target": sess.get("target"),
            "auto_caught": bool(sess.get("auto_caught")),
            "returncode": sess.get("returncode"),
            "recent_logs": list(sess.get("lines") or [])[-10:],
            "error": "" if ok else f"auth_failed_rc_{sess.get('returncode')}",
        }
        sess["result"] = res
        return res

    return {"ok": False, "error": f"unknown_action: {action}"}


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def main(argv: List[str] | None = None) -> int:
    global ACTIVE_TOOLSET
    parser = argparse.ArgumentParser(description="Bitflux Cloud & Token Analytics MCP Server")
    parser.add_argument(
        "--toolset",
        choices=("all", "claude"),
        default="all",
        help="Restrict exposed/callable MCP tools (default: all; 'claude' exposes the read/ops allowlist).",
    )
    args = parser.parse_args(argv)
    ACTIVE_TOOLSET = args.toolset

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        if raw.lower().startswith(b"content-length:"):
            use_cl = True
            try:
                length = max(0, int(raw.split(b":", 1)[1]))
            except ValueError:
                continue
            while True:
                sep = sys.stdin.buffer.readline()
                if sep in (b"\r\n", b"\n", b""):
                    break
            raw = sys.stdin.buffer.read(length)
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, use_cl)
            continue
        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}, use_cl)
            continue

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if req_id is None:
            continue
        if not isinstance(params, dict) or not isinstance(params.get("arguments") or {}, dict):
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Params and arguments must be objects"}}, use_cl)
            continue

        try:
            if method == "initialize":
                proto = str(params.get("protocolVersion") or "2025-03-26")
                if proto not in SUPPORTED_PROTOCOLS:
                    proto = "2025-03-26"
                result: Any = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "Bitflux v2.4 MCP App: multi-account (U1/U2/U3) AI token & quota analytics, "
                        "Anthropic Claude Desktop/Code quotas & prompt-cache ROI module, "
                        "simultaneous Tri-Ultra Colab GPU/CPU CU treasury & isolated ADC connector, "
                        "interactive topology diagram, smart token optimizer, live Colab sessions & project "
                        "run progress across Peer Mesh workstations, and multi-slot GCloud BigQuery billing."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": _active_tools()}
            elif method == "tools/call":
                try:
                    tname = str(params.get("name") or "")
                    if not _tool_allowed(tname):
                        result = {
                            "isError": True,
                            "content": [{
                                "type": "text",
                                "text": json.dumps({
                                    "ok": False,
                                    "rejected": True,
                                    "error": f"Forbidden: tool '{tname}' is disabled in --toolset {ACTIVE_TOOLSET} mode.",
                                }),
                            }],
                        }
                    else:
                        result = handle_tool(tname, params.get("arguments") or {})
                except Exception as exc:
                    result = {
                        "isError": True,
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": core.redact(str(exc))})}],
                    }
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Bitflux",
                            "description": "Real-time Colab & Google Cloud live feed, project run progress tracker, and combined credit treasury.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": _load_ui_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg(
                    {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
                    use_cl,
                )
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg(
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": core.redact(str(exc))}},
                use_cl,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
