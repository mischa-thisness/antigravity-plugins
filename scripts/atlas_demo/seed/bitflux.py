"""Synthetic Bitflux: invented compute accounts, machines and runs, totalled by the plugin's own treasury and quota code."""
from __future__ import annotations

import json
import os
import random
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

from harness import REPO, Server

NOW = datetime.now(timezone.utc).replace(hour=17, minute=0, second=0, microsecond=0)
GPUS, TPUS = ["H100", "G4", "A100", "L4", "T4"], ["V6E1", "V5E1"]
LOGS = {
    "~/projects/sunroom/logs/search-ranker.log": ["epoch 1/12 loss 0.812", "epoch 2/12 loss 0.604", "epoch 3/12 loss 0.498", "epoch 4/12 loss 0.431", "epoch 5/12 loss 0.389", "epoch 6/12 loss 0.361", "epoch 7/12 loss 0.342", "saved checkpoint ranker-07", "epoch 8/12 step 410/650 loss 0.331"],
    "~/projects/greenhouse/logs/leaf-photos.log": ["reading 1,840 photos", "batch 10/58", "batch 20/58", "batch 21/58 waiting for the photo folder"],
    "~/projects/sunroom/logs/replay-benchmark.log": ["home 1 of 20: 1.1 s", "home 20 of 20: 1.4 s", "worst replay 1.9 s", "done"],
    "~/projects/greenhouse/logs/label-check.log": ["loading labels", "ValueError: 14 photos have no label", "stopped"],
}


def t(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _session(name: str, slot: str, badge: str, gpu: str, spec: str, rate: float, region: str, host: str, project: str, script: str, idle: float) -> Dict[str, Any]:
    return {"name": name, "alias": name, "resolved": True, "endpoint": f"demo-{name}-000000", "hardware": gpu, "hardware_spec": spec, "shape": "High-RAM", "est_cu_hr": rate, "region": region, "host": host, "project": project, "runner_script": script, "last_exec_at": t(-idle), "lease_minutes_left": 41, "kernel_id_short": "demo", "config_path": "", "account_slot": slot, "account_badge": badge, "account_email": f"{slot}@example.com"}


def _run(name: str, host: str, project: str, gpu: str, status: str, log: str, stage: str, substep: str, pct: Any, ago: float, error: str = "") -> Dict[str, Any]:
    return {"id": f"run-{name}", "session": name, "title": name.replace("-", " ").capitalize(), "host": host, "project": project, "gpu": gpu, "platform": "colab", "status": status, "live": status == "running", "pid": 5120 if name == "search-ranker" else None, "stage": stage, "substep": substep, "progress_pct": pct, "log_path": log, "tail": LOGS[log], "last_line": LOGS[log][-1], "last_error": error, "updated_at": t(-ago)}


def _collectors() -> Dict[str, Any]:
    ranker = _session("search-ranker", "primary", "U1", "L4", "NVIDIA L4 · 24 GB", 2.33, "us-central1", "studio-mac", "sunroom", "train_ranker.py", 0.01)
    leaves = _session("leaf-photos", "secondary", "U2", "T4", "NVIDIA T4 · 16 GB", 1.96, "europe-west4", "studio-win", "greenhouse", "label_leaves.py", 0.8)

    def slot(key: str, badge: str, label: str, cu: float, sessions: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"slot": key, "badge": badge, "label": label, "email": f"{key}@example.com", "authenticated": True, "auth_mode": "adc_isolated", "adc_path": "", "sessions_config_path": "", "balance_cu": cu, "monthly_cu_grant": 2500.0, "usage_rate_cu_hr": sum(s["est_cu_hr"] for s in sessions), "active_assignments_count": len(sessions), "eligible_gpus": GPUS, "eligible_tpus": TPUS, "sessions": sessions, "source": "live_api", "error": ""}

    by_slot = {"primary": slot("primary", "U1", "Studio", 3120.4, [ranker]), "secondary": slot("secondary", "U2", "Spare", 1780.9, [leaves])}
    colab = {"installed": True, "binary": "colab", "authenticated": True, "account": "primary@example.com", "balance_cu": 4901.3, "usage_rate_cu_hr": 4.29, "active_assignments_count": 2, "eligible_gpus": GPUS, "eligible_tpus": TPUS, "colab_log_health": {"exists": True, "size_mb": 3.4, "max_mb": 25.0, "keep_mb": 2.0, "trimmed": False, "freed_mb": 0.0}, "sessions": [ranker, leaves], "by_slot": by_slot, "authenticated_slots": ["primary", "secondary"], "pending_auth_slots": [], "total_slots_configured": 2, "per_slot_monthly_cu_grant": 2500.0, "total_monthly_cu_grant": 5000.0, "source": "live_api_multi_ultra", "error": "", "checked_at": t(0), "endpoint_map": {}}
    vm = {"name": "sunroom-build", "zone": "us-central1-a", "machine_type": "e2-standard-4", "provisioning": "SPOT", "status": "RUNNING", "accelerators": [], "est_usd_hr": 0.047, "project": "sunroom-demo", "slot": "primary", "badge": "U1"}
    idle = {**vm, "name": "photo-archive", "zone": "europe-west4-b", "machine_type": "e2-small", "provisioning": "STANDARD", "status": "TERMINATED", "est_usd_hr": 0.0}
    jobs = [{"name": "nightly-replay-check", "region": "us-central1", "project": "sunroom-demo", "slot": "primary", "badge": "U1", "execution_count": 61, "latest_execution": "nightly-061", "latest_status": "EXECUTION_SUCCEEDED", "updated_at": t(-9)}]
    bill = [{"name": "billingAccounts/DEMO", "displayName": "Demo billing", "open": True}]
    configs = [{"name": "default", "is_active": True, "account": "primary@example.com", "slot": "primary", "badge": "U1", "label": "Studio", "project": "sunroom-demo", "region": "us-central1", "credentialed": True}, {"name": "ultra-secondary", "is_active": False, "account": "secondary@example.com", "slot": "secondary", "badge": "U2", "label": "Spare", "project": "greenhouse-demo", "region": "europe-west4", "credentialed": True}]

    def pool(cfg: Dict[str, Any], vms: List[Dict[str, Any]], burn: float, runs: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"slot": cfg["slot"], "badge": cfg["badge"], "label": cfg["label"], "config_name": cfg["name"], "is_active": cfg["is_active"], "account": cfg["account"], "credentialed": True, "project": cfg["project"], "projects": [cfg["project"]], "billing_accounts": bill, "open_billing_accounts_count": 1, "vms": vms, "running_vms_count": int(burn > 0), "live_vm_burn_usd_hr": burn, "cloud_run_jobs": runs, "credit_claim_status": "active_billing", "potential_monthly_grant_usd": 100.0}

    off = {"enabled": False, "status": "disabled", "project_id": "", "dataset": "", "table": "", "table_fqn": "", "lookback_months": 12, "refresh_interval_min": 15, "mtd_gross_usd": 0.0, "mtd_credits_applied_usd": 0.0, "mtd_promo_credits_used_usd": 0.0, "mtd_net_usd": 0.0, "lookback_gross_usd": 0.0, "total_promo_credits_used_usd": 0.0, "latest_invoice_month": "", "credit_breakdown": [], "checked_at": t(0), "error": ""}
    gcloud = {"installed": True, "binary": "gcloud", "authenticated": True, "account": "primary@example.com", "accounts": ["primary@example.com", "secondary@example.com"], "project": "sunroom-demo", "region": "us-central1", "zone": "us-central1-a", "billing_accounts": bill, "vms": [vm, idle], "running_vms_count": 1, "live_vm_burn_usd_hr": 0.047, "cloud_run_jobs": jobs, "bigquery_billing": off, "bigquery_billing_by_slot": {"primary": off}, "setup_hint": "", "error": "", "checked_at": t(0), "active_config": "default", "configurations": configs, "by_slot": {"primary": pool(configs[0], [vm, idle], 0.047, jobs), "secondary": pool(configs[1], [], 0.0, [])}}
    runs = [
        _run("search-ranker", "studio-mac", "sunroom", "L4", "running", list(LOGS)[0], "Epoch 8 of 12", "step 410 of 650", 63.6, 0.01),
        _run("leaf-photos", "studio-win", "greenhouse", "T4", "running", list(LOGS)[1], "Batch 21 of 58", "waiting for the photo folder", 36.2, 0.8),
        _run("replay-benchmark", "studio-mac", "sunroom", "CPU", "completed", list(LOGS)[2], "Finished", "", 100.0, 26),
        _run("label-check", "studio-win", "greenhouse", "T4", "failed", list(LOGS)[3], "Stopped", "", 12.0, 50, "ValueError: 14 photos have no label"),
    ]

    def ev(n: int, ago: float, status: str, platform: str, project: str, host: str, title: str, detail: str) -> Dict[str, Any]:
        return {"id": f"ev-demo-{n}", "timestamp": t(-ago), "status": status, "platform": platform, "project": project, "host": host, "title": title, "detail": detail}

    events = [
        ev(6, 0.3, "running", "colab", "sunroom", "studio-mac", "Search ranker reached epoch 8", "Loss 0.331, down from 0.812."),
        ev(5, 0.8, "warning", "colab", "greenhouse", "studio-win", "Leaf photos is waiting", "The GPU has been idle for 48 minutes."),
        ev(4, 9, "completed", "gcloud", "sunroom", "studio-mac", "Nightly replay check passed", "61 runs, no failures this week."),
        ev(3, 26, "completed", "colab", "sunroom", "studio-mac", "Replay benchmark finished", "The worst of 20 homes took 1.9 seconds."),
        ev(2, 50, "failed", "colab", "greenhouse", "studio-win", "Label check stopped", "14 photos have no label."),
    ]
    node = {"ok": True, "authenticated": True, "account": "primary@example.com", "slot": "primary", "badge": "U1", "weekly_left_pct": 58.0, "weekly_reset": t(71), "five_h_left_pct": 74.0, "five_h_reset": t(2.6), "claude_weekly_pct": 81.0, "use_ai_credits": False}
    fleet = {"ok": True, "self": "studio-mac", "fleet_aligned": True, "active_slots": ["primary"], "primary_reserve_pct": 2.0, "nodes": {"studio-mac": {**node, "host": "studio-mac", "os": "darwin"}, "studio-win": {**node, "host": "studio-win", "os": "windows"}}, "cloud": {"gcloud_slot": "primary", "gcloud_active_config": "default", "gcloud_account": "primary@example.com", "gcloud_project": "sunroom-demo", "colab_slot": "primary"}}
    return {"colab": colab, "gcloud": gcloud, "runs": runs, "events": events, "fleet": fleet}


def _child() -> None:
    """Runs inside the temporary HOME: real totals and advice, invented probe results."""
    sys.path.insert(0, str(REPO / "plugins/bitflux/scripts"))
    import cloud_hub_core as core

    # The page clock starts at NOW, so the plugin's own "days left" sums must too.
    core.time = SimpleNamespace(time=NOW.timestamp, monotonic=time.monotonic, sleep=time.sleep)
    core.utc_now_iso = lambda: t(0)
    core.token_analytics._utc_now = lambda: NOW
    core.token_analytics._utc_now_iso = lambda: t(0)
    fake = _collectors()
    core.self_host = lambda: "studio-mac"
    core._detect_active_cloud_processes = lambda: [{"pid": 5120, "elapsed": "02:41", "command": "python train_ranker.py", "host": "studio-mac"}]
    core.collect_colab_local = lambda *_a, **_k: fake["colab"]
    core.collect_gcloud_local = lambda *_a, **_k: fake["gcloud"]
    core._collect_log_runs_local = lambda *_a, **_k: fake["runs"]
    core._collect_colab_history_local = lambda *_a, **_k: ([], fake["events"])
    core._maybe_notify_idle_gpu_hud = lambda *_a, **_k: None
    # Never look at the Claude programs on the computer that runs this script.
    core.claude_mod._detect_running_claude_procs = lambda: (False, True, 1)
    core.claude_mod._find_claude_cli_bin = core.claude_mod._find_claude_desktop_bin = lambda: None
    core._load_mesh_peers = lambda: ({}, "studio-mac", "")
    core.token_analytics._probe_fleet_quotas = lambda *_a, **_k: fake["fleet"]
    core.token_analytics._refresh_command_deck_index_fast = lambda *_a, **_k: None
    json.dump({"snapshot": core.build_combined_snapshot(force=True), "fleet": fake["fleet"], "logs": LOGS}, sys.stdout)


def _claude_sessions(home: Path) -> None:
    """Two weeks of invented Claude Code sessions, in the transcript format the dashboard reads."""
    rng = random.Random(5)
    for n in range(24):
        project = ("sunroom", "greenhouse", "life")[n % 3]
        start = NOW - timedelta(hours=2 + n * 13.5)
        folder = home / f".claude/projects/-Users-username-{project}"
        folder.mkdir(parents=True, exist_ok=True)
        rows = []
        for step in range(rng.randint(6, 18)):
            usage = {"input_tokens": rng.randint(20, 900), "cache_creation_input_tokens": rng.randint(800, 6000), "cache_read_input_tokens": 12000 + step * 5200, "output_tokens": rng.randint(180, 2100)}
            at = (start + timedelta(minutes=step * 2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            model = "claude-opus-5-6" if n % 4 else "claude-sonnet-5-6"
            rows.append(json.dumps({"type": "assistant", "sessionId": f"demo-{n:03d}", "cwd": f"/Users/username/{project}", "timestamp": at, "requestId": f"req-{n}-{step}", "message": {"id": f"msg-{n}-{step}", "role": "assistant", "model": model, "usage": usage, "content": []}}))
        (folder / f"demo-{n:03d}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    config = {"plan_tier": "max_5x", "monthly_cost_usd": 100, "billing_day": 12, "subscription_status": "active", "manual_quota": {"five_h_used_pct": 34, "seven_d_used_pct": 52, "recorded_at": t(-0.5)}}
    (home / ".config/bitflux/claude_config.json").write_text(json.dumps(config), encoding="utf-8")


def build(home: Path) -> Dict[str, Any]:
    import command

    with Server("command", home) as srv:
        srv.call("atlas_token_burn")
    db = sqlite3.connect(home / ".config/command-deck/analytics.db")
    command._tokens(db, random.Random(8), NOW)
    db.commit()
    db.close()
    conf = home / ".config/bitflux"
    conf.mkdir(parents=True, exist_ok=True)
    (home / ".config/homelab").mkdir(parents=True, exist_ok=True)
    slots = {k: {"badge": b, "label": l, "role": r, "email": f"{k}@example.com", "gcloud_project": p} for k, b, l, r, p in (("primary", "U1", "Studio", "Main work", "sunroom-demo"), ("secondary", "U2", "Spare", "Overflow", "greenhouse-demo"))}
    grant = {"enabled": True, "label": "Monthly cloud credit", "monthly_grant_usd": 100.0, "start_date": (date.today() - timedelta(days=130)).isoformat(), "grant_day_of_month": 5, "expiry_months": 12, "max_stacked_months": 12}
    (home / ".config/homelab/ultra_accounts.json").write_text(json.dumps({"primary_reserve_pct": 2.0, "slots": slots}), encoding="utf-8")
    (conf / "credits.json").write_text(json.dumps({"gcloud": {"manual_mtd_spend_usd": 37.6, "notes": "Demo ledger", "auto_accrual": grant}}), encoding="utf-8")
    ledger = {"slots": {"secondary": {"weekly_left_pct": 91.0, "weekly_reset": t(118), "five_h_left_pct": 100.0, "five_h_reset": t(4.8), "claude_weekly_pct": 96.0, "use_ai_credits": False}}, "host_intervals": {"studio-win": [{"slot": "secondary", "start": "2026-01-01T00:00:00Z", "end": t(-60)}, {"slot": "primary", "start": t(-60), "end": ""}]}}
    (conf / "account_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    _claude_sessions(home)
    env = {"HOME": str(home), "USERPROFILE": str(home), "PATH": os.defpath, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}
    out = subprocess.run([sys.executable, __file__], env=env, cwd=home, capture_output=True, text=True, timeout=120)
    if out.returncode:
        raise RuntimeError(out.stderr[-2000:])
    data = json.loads(out.stdout)
    # The two invented computers, since the sample is recorded on one.
    first = data["snapshot"]["hosts"][0]
    first.update(os="darwin")
    data["snapshot"]["hosts"].append({**first, "host": "studio-win", "os": "windows", "is_self": False, "active_processes": 1, "runs_count": 2, "error": ""})
    return data


if __name__ == "__main__":
    _child()
