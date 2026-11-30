#!/usr/bin/env python3
"""
Colab & GCloud Mission Control MCP Server + SEP-1865 Live App (`colab-cloud-hub_cloud` v1.1.0).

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

import json
import sys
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

SERVER_NAME = "colab-cloud-hub_cloud"
SERVER_VERSION = "1.1.0"
APP_URI = "ui://colab-cloud-hub/app.html"
UI_HTML_PATH = SCRIPT_DIR / "cloud_hub_ui.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

PANE_META = {
    "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Colab & GCloud"},
            {"type": "global", "title": "Colab & GCloud"},
        ]
    },
}
MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_cloud_hub",
        "description": (
            "Open the interactive Colab & GCloud Mission Control dashboard in the side pane or sidebar: "
            "live streaming feed of active Colab GPU/CPU sessions and project run progress bars across "
            "your local host and configured Peer Mesh workstations, live log tail viewer, GCloud VM/Cloud Run fleet status, and "
            "combined Colab Compute Units + Google Cloud credits treasury."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": {
                    "type": "string",
                    "enum": ["live", "gcloud", "events", "credits"],
                    "description": "Optional initial tab (default: live).",
                },
                "host": {
                    "type": "string",
                    "description": "Optional host filter: 'all' or a specific Peer Mesh hostname.",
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
            "across all configured hosts: active Colab sessions with resolved human names, "
            "in-flight project runs with parsed progress bars, active GCE VMs/Cloud Run jobs, and "
            "combined Colab + GCloud credit balance & burn rate."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "description": "Force fresh CLI/mesh telemetry probes."},
                "include_peers": {"type": "boolean", "description": "Query Peer Mesh hosts for remote runs/logs (default true)."},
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
        "name": "cloud_hub_snapshot",
        "description": "App-only live refresh snapshot for the Colab & GCloud Mission Control UI.",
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
            "on the local host or any configured Peer Mesh host."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "Host where the log file resides (omit for local host, or specify a Peer Mesh hostname)."},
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
            "Emit a structured live progress or milestone event into the Colab & GCloud Mission Control feed "
            "whenever pushing a project, starting a special Colab/GCloud run, reaching a milestone, or finishing a job."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project name (e.g. my-ml-project, lean-formalization)."},
                "title": {"type": "string", "description": "Concise event headline."},
                "status": {
                    "type": "string",
                    "enum": ["info", "provisioning", "running", "completed", "failed", "warning"],
                    "description": "Event lifecycle status.",
                },
                "platform": {"type": "string", "enum": ["colab", "gcloud", "hybrid"], "description": "Target cloud platform."},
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
            "Update the unified Colab + GCloud credit ledger (~/.config/colab-cloud-hub/credits.json) "
            "and mirror it automatically to configured peer machines over Peer Mesh. Supports manual credits, "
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
                "auto_accrual_start_date": {"type": "string", "description": "First accrual date in YYYY-MM-DD format (e.g. 2026-01-01)."},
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
                "monthly_cu_grant": {"type": "number", "description": "Monthly Colab CU allowance (default 2000 for Google AI Ultra)."},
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
            "Safely terminate an active Google Colab runtime session on the local host or a Peer Mesh host "
            "to stop CU burn immediately (supports isolated --config state files)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "description": "Colab session name (e.g. gpu-train)."},
                "host": {"type": "string", "description": "Host that owns the session config (omit for local host, or specify a Peer Mesh hostname)."},
                "config_path": {"type": "string", "description": "Optional isolated *_colab_state.json path for the session."},
            },
            "required": ["session"],
        },
        "_meta": MODEL_AND_APP,
    },
]


def _load_ui_html() -> str:
    if UI_HTML_PATH.exists():
        return UI_HTML_PATH.read_text(encoding="utf-8")
    return "<!doctype html><html><body><h3>Colab &amp; GCloud UI missing</h3></body></html>"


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
        f"Colab & GCloud Mission Control ({snap.get('self_host')}) — {snap.get('generated_at')}",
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
    return "\n".join(lines)


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "open_cloud_hub":
        force = bool(args.get("force", False))
        snap = core.build_combined_snapshot(force=force, include_peers=True)
        snap["initial_tab"] = str(args.get("tab") or "live")
        snap["initial_host"] = str(args.get("host") or "all")
        return {
            "content": [{"type": "text", "text": _compact_status_text(snap)}],
            "structuredContent": snap,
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
            "active_colab_sessions": (snap.get("colab") or {}).get("sessions") or [],
            "gcloud": {
                "authenticated": (snap.get("gcloud") or {}).get("authenticated"),
                "account": (snap.get("gcloud") or {}).get("account"),
                "project": (snap.get("gcloud") or {}).get("project"),
                "running_vms_count": (snap.get("gcloud") or {}).get("running_vms_count"),
                "vms": (snap.get("gcloud") or {}).get("vms") or [],
                "cloud_run_jobs": (snap.get("gcloud") or {}).get("cloud_run_jobs") or [],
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
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def main() -> int:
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
            length = int(raw.split(b":", 1)[1].strip())
            while True:
                sep = sys.stdin.buffer.readline()
                if sep in (b"\r\n", b"\n", b""):
                    break
            body = sys.stdin.buffer.read(length)
            msg = json.loads(body.decode("utf-8"))
        else:
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                continue

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if req_id is None:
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
                        "Colab & GCloud Mission Control MCP App: live Colab GPU/CPU sessions, project run progress "
                        "feed across local and Peer Mesh workstations, GCloud fleet telemetry, and combined Colab CU + GCloud credits."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                try:
                    result = handle_tool(str(params.get("name") or ""), params.get("arguments") or {})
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
                            "name": "Colab & GCloud Mission Control",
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
