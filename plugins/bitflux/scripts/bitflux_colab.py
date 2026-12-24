#!/usr/bin/env python3
"""bitflux-colab — Tri-Ultra (U1/U2/U3) Multi-Account Google Colab CLI Router (v2.3.0).

Allows PhysProof, PhysProof Forge, Example Project, and any local workflow
to address ALL THREE Google AI Ultra 20X Colab Compute Unit & GPU pools (`U1`, `U2`, `U3`)
concurrently without signing out of `U1` or disrupting active sibling sessions.

Features:
  - Simultaneous Tri-Ultra routing (`--slot u1|u2|u3|auto`) via isolated ADC & session configs
  - Zero-flag auto-streaming to `physproof-live` for `physproof*`/`exp-*`/`lean*`/`rung2-*`/`pi-lab-*`
    runs executed via `-f/--file` or `--cmd` (opt out via `--no-stream` or `BITFLUX_NO_AUTOSTREAM=1`)
  - Peer Mesh sync (`bitflux-colab sync-peer [peer] [--pull-plugin]`)
  - Safe `$1.00` hard net-spend GCP cap & BigQuery billing guard helper (`setup-gcp-guard`)

Usage:
  bitflux-colab status [--json]
  bitflux-colab auth --slot u2|u3|u1
  bitflux-colab sync-peer [peer_name] [--pull-plugin]
  bitflux-colab setup-gcp-guard --slot u2|u3 --project <PROJECT_ID> --billing <BILLING_ID> [--execute]
  bitflux-colab [--slot u1|u2|u3|auto] [--no-stream] [--] <colab subcommand and args...>

Examples:
  bitflux-colab status
  bitflux-colab auth --slot u2
  bitflux-colab --slot u2 usage
  bitflux-colab --slot auto new -s exp-c1-run --gpu G4
  bitflux-colab --slot u2 exec -s physproof-w3 -f build.py
  bitflux-colab sync-peer mac-host --pull-plugin
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    import cloud_hub_core as core
except Exception:
    # Support invocation from ~/.local/bin/bitflux-colab.py
    for cand in (
        Path.home() / ".gemini" / "config" / "plugins" / "bitflux" / "scripts",
        Path.home() / ".gemini" / "config" / "plugins" / "colab-cloud-hub" / "scripts",
    ):
        if cand.is_dir() and str(cand) not in sys.path:
            sys.path.insert(0, str(cand))
    import cloud_hub_core as core  # type: ignore


SLOT_ALIASES: Dict[str, str] = {
    "u1": "primary",
    "1": "primary",
    "primary": "primary",
    "u2": "secondary",
    "2": "secondary",
    "secondary": "secondary",
    "u3": "tertiary",
    "3": "tertiary",
    "tertiary": "tertiary",
    "auto": "auto",
}

SLOT_SHORT: Dict[str, str] = {
    "primary": "u1",
    "secondary": "u2",
    "tertiary": "u3",
}

SLOT_GCLOUD_CONFIG: Dict[str, str] = {
    "primary": "default",
    "secondary": "ultra-secondary",
    "tertiary": "ultra-tertiary",
}

PHYSPROOF_AUTOSTREAM_RE = re.compile(r"^(?:physproof|exp-|lean|rung2-|pi-lab-)", re.IGNORECASE)

COLAB_ADC_SCOPES = (
    "openid,"
    "https://www.googleapis.com/auth/cloud-platform,"
    "https://www.googleapis.com/auth/userinfo.email,"
    "https://www.googleapis.com/auth/colaboratory"
)


def normalize_slot(raw: str) -> str:
    key = (raw or "auto").strip().lower()
    if key not in SLOT_ALIASES:
        raise ValueError(f"Unsupported Ultra slot {raw!r}; expected u1, u2, u3, primary, secondary, tertiary, or auto.")
    return SLOT_ALIASES[key]


def select_best_slot(colab_info: Dict[str, Any], *, credits_cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """Choose the best authenticated Ultra slot: prioritize soonest expiring tranche (<=45d),
    then highest verified CU balance (tie-break: fewest active VMs).
    """
    by_slot = colab_info.get("by_slot") or {}
    cfg = credits_cfg if credits_cfg is not None else core.load_credits_config()
    try:
        radar = core.compute_colab_expiry_radar(by_slot, cfg)
        rec_sk = str(radar.get("recommended_burn_slot") or "")
        days_left = radar.get("days_until_next_expiry")
        exp_cu = float(radar.get("next_expiry_cu") or 0.0)
        if rec_sk and rec_sk in by_slot and by_slot[rec_sk].get("authenticated") and days_left is not None and int(days_left) <= 45 and exp_cu >= 100.0:
            return rec_sk, f"auto_expiry_first({rec_sk}:{exp_cu:.0f}CU_exp_{days_left}d)"
    except Exception:
        pass

    candidates: List[Tuple[float, int, int, str]] = []
    order_rank = {"primary": 0, "secondary": 1, "tertiary": 2}
    for sk, info in by_slot.items():
        if not info.get("authenticated"):
            continue
        bal = float(info.get("balance_cu") or 0.0)
        active = int(info.get("active_assignments_count") or len(info.get("sessions") or []))
        candidates.append((bal, -active, -order_rank.get(sk, 9), sk))
    if not candidates:
        return "primary", "fallback_default_keyring"
    candidates.sort(reverse=True)
    chosen = candidates[0][3]
    return chosen, f"auto_selected_highest_cu({chosen}:{candidates[0][0]:.1f}CU)"


def find_physproof_compute_telem() -> Optional[Path]:
    """Locate physproof-live's zero-PII compute_telem.py emitter if installed locally."""
    env_override = os.environ.get("BITFLUX_PHYSPROOF_TELEM", "").strip()
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return p
    for base in (Path.home() / "Projects", Path.home() / "projects"):
        cand = base / "physproof-live" / "scripts" / "compute_telem.py"
        if cand.is_file():
            return cand
    return None


def parse_autostream_exec_args(
    colab_args: List[str],
    *,
    no_stream: bool = False,
) -> Optional[Dict[str, str]]:
    """Inspect `colab_args` to decide whether to auto-wrap with `compute_telem.py colab-exec`.

    Only activates for `exec` targeting a PhysProof/Forge/Lean session (`physproof*`, `exp-*`,
    `lean*`, `rung2-*`, `pi-lab-*`) invoked with `-f/--file` or `--cmd` (leaves quick inline
    one-liners and non-PhysProof sessions untouched).
    """
    if no_stream:
        return None
    if os.environ.get("BITFLUX_NO_AUTOSTREAM") == "1" or os.environ.get("BITFLUX_AUTOSTREAM_ACTIVE") == "1":
        return None
    if not colab_args or colab_args[0].lower() != "exec":
        return None

    session = ""
    file_arg = ""
    cmd_arg = ""
    timeout_arg = ""
    remote_cwd = ""
    target_lbl = ""
    i = 1
    while i < len(colab_args):
        tok = colab_args[i]
        if tok in ("-s", "--session") and i + 1 < len(colab_args):
            session = colab_args[i + 1].strip()
            i += 2
        elif tok.startswith("--session="):
            session = tok.split("=", 1)[1].strip()
            i += 1
        elif tok in ("-f", "--file") and i + 1 < len(colab_args):
            file_arg = colab_args[i + 1].strip()
            i += 2
        elif tok.startswith("--file="):
            file_arg = tok.split("=", 1)[1].strip()
            i += 1
        elif tok == "--cmd" and i + 1 < len(colab_args):
            cmd_arg = colab_args[i + 1].strip()
            i += 2
        elif tok.startswith("--cmd="):
            cmd_arg = tok.split("=", 1)[1].strip()
            i += 1
        elif tok == "--timeout" and i + 1 < len(colab_args):
            timeout_arg = colab_args[i + 1].strip()
            i += 2
        elif tok.startswith("--timeout="):
            timeout_arg = tok.split("=", 1)[1].strip()
            i += 1
        elif tok == "--remote-cwd" and i + 1 < len(colab_args):
            remote_cwd = colab_args[i + 1].strip()
            i += 2
        elif tok == "--target" and i + 1 < len(colab_args):
            target_lbl = colab_args[i + 1].strip()
            i += 2
        else:
            # Unrecognized flag or inline positional code string -> skip auto-wrap safely
            return None

    if not session or not PHYSPROOF_AUTOSTREAM_RE.match(session):
        return None
    if not file_arg and not cmd_arg:
        return None
    return {
        "session": session,
        "file": file_arg,
        "cmd": cmd_arg,
        "timeout": timeout_arg,
        "remote_cwd": remote_cwd,
        "target": target_lbl,
    }


def build_autostream_invocation(
    slot_key: str,
    parsed_exec: Dict[str, str],
    telem_script: Path,
    *,
    python_bin: Optional[str] = None,
) -> Tuple[List[str], Dict[str, str]]:
    """Build command + env for zero-flag auto-stream via `physproof-live/scripts/compute_telem.py`."""
    sk = normalize_slot(slot_key)
    short = SLOT_SHORT.get(sk, "auto")
    cmd = [
        python_bin or sys.executable,
        str(telem_script),
        "colab-exec",
        "-s",
        parsed_exec["session"],
        "--slot",
        short,
    ]
    if parsed_exec.get("file"):
        cmd.extend(["-f", parsed_exec["file"]])
    if parsed_exec.get("cmd"):
        cmd.extend(["--cmd", parsed_exec["cmd"]])
    if parsed_exec.get("timeout"):
        cmd.extend(["--timeout", parsed_exec["timeout"]])
    if parsed_exec.get("remote_cwd"):
        cmd.extend(["--remote-cwd", parsed_exec["remote_cwd"]])
    if parsed_exec.get("target"):
        cmd.extend(["--target", parsed_exec["target"]])
    return cmd, {
        "BITFLUX_ACTIVE_COLAB_SLOT": sk,
        "BITFLUX_AUTOSTREAM_ACTIVE": "1",
    }


def _slot_of_session(snap: Dict[str, Any], colab_args: List[str]) -> str:
    """Return the slot that already runs the session named with -s, or '' if none does."""
    name = ""
    for i, arg in enumerate(colab_args):
        if arg in ("-s", "--session") and i + 1 < len(colab_args):
            name = colab_args[i + 1]
            break
        if arg.startswith("--session="):
            name = arg.split("=", 1)[1]
            break
    if name:
        for sk, info in (snap.get("by_slot") or {}).items():
            if any(name in (s.get("name"), s.get("alias")) for s in info.get("sessions") or []):
                return str(sk)
    return ""


def build_colab_invocation(
    slot_key: str,
    colab_args: List[str],
    *,
    colab_bin: Optional[str] = None,
    no_stream: bool = False,
    telem_script: Optional[Path] = None,
) -> Tuple[List[str], Dict[str, str], str]:
    """Return (argv, env_overrides, resolved_auth_mode) for executing colab on `slot_key`."""
    sk = normalize_slot(slot_key)
    if sk == "auto":
        snap = core.collect_colab_local(core.load_credits_config(), force=False)
        sk = _slot_of_session(snap, colab_args) or select_best_slot(snap)[0]

    # Zero-flag auto-stream for PhysProof / Forge / Lean script or command executions
    parsed_auto = parse_autostream_exec_args(colab_args, no_stream=no_stream)
    if parsed_auto is not None:
        telem = telem_script if telem_script is not None else find_physproof_compute_telem()
        if telem is not None and telem.is_file():
            cmd, env_ovr = build_autostream_invocation(sk, parsed_auto, telem)
            return cmd, env_ovr, f"physproof_autostream:{sk}"

    bin_path = colab_bin or core._find_colab_bin()
    if not bin_path:
        raise FileNotFoundError("google-colab-cli (`colab`) not found on PATH.")

    adc_path = core.colab_slot_adc_path(sk)
    sessions_path = core.colab_slot_sessions_path(sk)
    env_overrides: Dict[str, str] = {"BITFLUX_ACTIVE_COLAB_SLOT": sk}

    has_config_flag = any(a == "--config" or a.startswith("--config=") for a in colab_args)
    has_auth_flag = any(a == "--auth" or a.startswith("--auth=") for a in colab_args)

    cmd = [bin_path]
    if adc_path.is_file():
        if not has_auth_flag:
            cmd.extend(["--auth", "adc"])
        if not has_config_flag:
            sessions_path.parent.mkdir(parents=True, exist_ok=True)
            cmd.extend(["--config", str(sessions_path)])
        env_overrides["GOOGLE_APPLICATION_CREDENTIALS"] = str(adc_path)
        auth_mode = "adc_isolated"
    else:
        if sk != "primary":
            raise RuntimeError(
                f"Ultra slot '{sk}' is not yet linked via isolated Colab ADC ({adc_path}). "
                f"Run `bitflux-colab auth --slot {sk}` once (zero disruption to U1)."
            )
        auth_mode = "oauth2_keyring"

    cmd.extend(colab_args)
    return cmd, env_overrides, auth_mode


def cmd_status(as_json: bool = False) -> int:
    cfg = core.load_credits_config()
    colab = core.collect_colab_local(cfg, force=True)
    gcloud = core.collect_gcloud_local(force=True, credits_cfg=cfg)
    treasury = core.compute_treasury(colab, gcloud, cfg)
    watchdog = core.evaluate_idle_gpu_watchdog(colab.get("sessions") or [], [], [], cfg, notify=False)
    surplus_path = core.write_surplus_budget_file(treasury, colab, watchdog=watchdog)
    out = {
        "ok": True,
        "colab": treasury["colab"],
        "gcloud": {
            "remaining_usd": treasury["gcloud"]["remaining_usd"],
            "total_granted_usd": treasury["gcloud"]["total_granted_usd"],
            "effective_spend_usd": treasury["gcloud"]["effective_spend_usd"],
            "bigquery_status": (treasury["gcloud"].get("bigquery_billing") or {}).get("status"),
            "potential_tri_ultra_monthly_usd": treasury["gcloud"].get("potential_tri_ultra_monthly_usd"),
            "by_slot": treasury["gcloud"].get("by_slot"),
        },
        "watchdog": watchdog,
        "surplus_budget_path": str(surplus_path) if surplus_path else "",
        "active_sessions": colab.get("sessions") or [],
    }
    if as_json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    ct = treasury["colab"]
    gt = treasury["gcloud"]
    radar = ct.get("expiry_radar") or {}
    log_h = ct.get("colab_log_health") or {}
    print(f"Bitflux Tri-Ultra Compute Pools ({len(ct.get('authenticated_slots') or [])}/{ct.get('total_slots_configured', 3)} Colab live)")
    print(
        f"  Colab Verified CU: {ct.get('balance_cu') or 0:.2f} CU (~${ct.get('equiv_usd') or 0:.2f}) | "
        f"Entitlement: {ct.get('total_monthly_cu_grant', 7500):.0f} CU/mo ({radar.get('daily_sustainable_cu', 250):.0f} CU/day) | "
        f"Burn: {ct.get('live_burn_cu_hr', 0):.2f} CU/hr"
    )
    if radar.get("next_expiry_date"):
        nh = radar.get("next_expiry_gpu_hours") or {}
        print(
            f"  90-Day CU Radar: Next expiry {radar.get('next_expiry_badge')} {radar.get('next_expiry_cu', 0):.1f} CU "
            f"on {radar.get('next_expiry_date')} ({radar.get('days_until_next_expiry')}d | ~{nh.get('g4_hours', 0):.0f}h G4 / {nh.get('h100_hours', 0):.0f}h H100) "
            f"| <=30d: {radar.get('expiring_30d_cu', 0):.1f} CU | Burn first: {radar.get('recommended_cli_flag')}"
        )
    for sk in ("primary", "secondary", "tertiary"):
        sl = (ct.get("by_slot") or {}).get(sk)
        if not sl:
            continue
        sr = (radar.get("by_slot") or {}).get(sk) or {}
        exp_hint = f" | next exp {sr['next_expiry_date']} ({sr['days_until_next_expiry']}d)" if sr.get("next_expiry_date") else ""
        state = (
            f"{sl['balance_cu']:.2f} CU ({sl['auth_mode']})"
            if sl.get("authenticated") and sl.get("balance_cu") is not None
            else "PENDING ADC AUTH (`bitflux-colab auth --slot " + sl["badge"].lower() + "`)"
        )
        print(f"    [{sl['badge']}] {sl.get('email') or sk}: {state} | {sl.get('active_sessions_count', 0)} active VM(s){exp_hint}")
    print(f"  GCloud Credits: ${gt.get('remaining_usd', 0):.2f} verified remaining (BQ={(gt.get('bigquery_billing') or {}).get('status')}) | Tri-Ultra Capacity: ${gt.get('potential_tri_ultra_monthly_usd', 300):.0f}/mo")
    for sk in ("primary", "secondary", "tertiary"):
        gs = (gt.get("by_slot") or {}).get(sk)
        if not gs:
            continue
        print(f"    [{gs['badge']}] gcloud={gs.get('config_name')} | cred={gs.get('credentialed')} | project={gs.get('project') or 'unlinked'} | status={gs.get('credit_claim_status')} | rem=${gs.get('remaining_usd', 0):.2f}")
    wd_str = (
        f"ALERT: {len(watchdog['alerts'])} idle GPU VM(s) burning {watchdog['total_idle_burn_cu_hr']:.2f} CU/hr"
        if watchdog.get("has_alerts")
        else f"OK (0 idle GPUs; {watchdog.get('ignored_cpu_sessions', 0)} CPU VM(s) exempt)"
    )
    log_str = f"{log_h.get('size_mb', 0):.2f} MB" + (f" (trimmed -{log_h.get('freed_mb', 0):.1f} MB)" if log_h.get("trimmed") else "")
    print(f"  Guards: Watchdog={wd_str} | colab.log={log_str} | surplus_budget={surplus_path or 'n/a'}")
    return 0


def cmd_auth(slot_raw: str) -> int:
    sk = normalize_slot(slot_raw)
    if sk == "auto":
        raise ValueError("Specify an explicit slot for auth: u1, u2, or u3.")
    gc_bin = core._find_gcloud_bin()
    if not gc_bin:
        print("Error: gcloud CLI not found on PATH.", file=sys.stderr)
        return 1
    adc_cfg_dir = core.GCLOUD_ADC_DIR / sk
    adc_cfg_dir.mkdir(parents=True, exist_ok=True)
    core.COLAB_ADC_DIR.mkdir(parents=True, exist_ok=True)
    src_adc = adc_cfg_dir / "application_default_credentials.json"
    dst_adc = core.COLAB_ADC_DIR / f"{sk}.json"

    print(f"[bitflux-colab] Starting isolated official Colab ADC login for slot '{sk}' (zero impact on U1 or running VMs)...")
    print(f"[bitflux-colab] Sign in with your {sk.upper()} Google AI Ultra account when prompted.")
    env = os.environ.copy()
    env["CLOUDSDK_CONFIG"] = str(adc_cfg_dir)
    cmd = [
        gc_bin,
        "auth",
        "application-default",
        "login",
        "--no-launch-browser",
        f"--scopes={COLAB_ADC_SCOPES}",
    ]
    rc = subprocess.call(cmd, env=env)
    if rc != 0:
        return rc
    if not src_adc.is_file():
        print(f"[bitflux-colab] Login exited 0, but {src_adc} was not created.", file=sys.stderr)
        return 1
    core.write_private_file(dst_adc, src_adc.read_bytes())
    print(f"[bitflux-colab] Saved isolated ADC credentials -> {dst_adc}")
    # Verify immediately with `colab --auth adc usage`
    v_cmd, v_env, _ = build_colab_invocation(sk, ["usage"])
    full_env = os.environ.copy()
    full_env.update(v_env)
    print(f"[bitflux-colab] Verifying live Colab CU balance for slot '{sk}'...")
    return subprocess.call(v_cmd, env=full_env)


def cmd_sync_peer(peer_name: str = "", pull_plugin: bool = False, as_json: bool = False) -> int:
    res = core.sync_tri_ultra_to_peer(peer_name, include_plugin_pull=pull_plugin, force_probe=True)
    if as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    peers = res.get("peers") or {}
    if not peers:
        print(f"[bitflux-colab] Sync failed: {res.get('error', 'no peers configured')}", file=sys.stderr)
        return 1
    for pname, info in peers.items():
        if not info.get("online"):
            print(f"  [{pname}] OFFLINE / SLEEPING — {info.get('error')} (will auto-sync automatically on wake)")
            continue
        files_s = ", ".join(info.get("synced_files") or []) or "none"
        pull_s = " | plugin_updated=yes" if info.get("plugin_pulled") else ""
        err_s = f" | errors={'; '.join(info['errors'])}" if info.get("errors") else ""
        print(f"  [{pname}] ONLINE — synced: {files_s}{pull_s}{err_s}")
    return 0 if res.get("ok") else 1


def build_gcp_guard_plan(slot_raw: str, project_id: str, billing_id: str) -> Dict[str, Any]:
    """Generate the exact zero-overage `$1.00` net-cap + `$80` credit-warn + BigQuery billing export plan."""
    sk = normalize_slot(slot_raw)
    if sk == "auto":
        raise ValueError("Specify an explicit slot: u1, u2, or u3.")
    if not re.match(r"^[a-z][a-z0-9\-]{4,28}[a-z0-9]$", project_id):
        raise ValueError(f"Invalid GCP project ID: {project_id!r}")
    if not re.match(r"^[A-Z0-9]{6}-[A-Z0-9]{6}-[A-Z0-9]{6}$", billing_id):
        raise ValueError(f"Invalid GCP billing account ID (expected XXXXXX-XXXXXX-XXXXXX): {billing_id!r}")

    cfg_name = SLOT_GCLOUD_CONFIG[sk]
    badge = SLOT_SHORT[sk].upper()
    commands: List[Tuple[str, List[str]]] = [
        ("Bind project to named gcloud configuration", ["gcloud", "config", "set", "project", project_id, f"--configuration={cfg_name}"]),
        ("Link billing account to project", ["gcloud", "billing", "projects", "link", project_id, f"--billing-account={billing_id}", f"--configuration={cfg_name}"]),
        ("Enable Billing Budgets, Pub/Sub & BigQuery APIs", ["gcloud", "services", "enable", "billingbudgets.googleapis.com", "pubsub.googleapis.com", "bigquery.googleapis.com", "cloudbilling.googleapis.com", f"--project={project_id}", f"--configuration={cfg_name}"]),
        ("Create Pub/Sub topic for $1.00 kill-switch alerts", ["gcloud", "pubsub", "topics", "create", "billing-cap-alerts", f"--project={project_id}", f"--configuration={cfg_name}"]),
        ("Create $1.00 HARD Net-Spend Cap Budget", ["gcloud", "billing", "budgets", "create", f"--billing-account={billing_id}", f"--display-name={project_id}-1usd-net-cap", f"--filter-projects=projects/{project_id}", "--budget-amount=1USD", "--credit-types-treatment=include-all-credits", "--threshold-rule=percent=0.5", "--threshold-rule=percent=1.0", f"--notifications-rule-pubsub-topic=projects/{project_id}/topics/billing-cap-alerts", f"--configuration={cfg_name}"]),
        ("Create $80 Monthly Credit Burn Warning Budget", ["gcloud", "billing", "budgets", "create", f"--billing-account={billing_id}", f"--display-name={project_id}-80usd-credit-warn", f"--filter-projects=projects/{project_id}", "--budget-amount=80USD", "--credit-types-treatment=exclude-all-credits", "--threshold-rule=percent=0.8", "--threshold-rule=percent=1.0", f"--notifications-rule-pubsub-topic=projects/{project_id}/topics/billing-cap-alerts", f"--configuration={cfg_name}"]),
        ("Create BigQuery billing_export dataset (US multi-region)", ["bq", f"--project_id={project_id}", "mk", "--location=US", "--dataset", f"{project_id}:billing_export"]),
    ]
    return {
        "slot": sk,
        "badge": badge,
        "gcloud_config": cfg_name,
        "project_id": project_id,
        "billing_id": billing_id,
        "benefits_url": "https://me.developers.google.com/benefits",
        "billing_export_console_url": f"https://console.cloud.google.com/billing/{billing_id}/export?project={project_id}",
        "commands": commands,
    }


def cmd_setup_gcp_guard(slot_raw: str, project_id: str, billing_id: str, execute: bool = False) -> int:
    plan = build_gcp_guard_plan(slot_raw, project_id, billing_id)
    print(f"Bitflux GCP $1.00 Net-Cap Guard Plan [{plan['badge']} / config={plan['gcloud_config']}]")
    print(f"  Project: {plan['project_id']} | Billing: {plan['billing_id']}")
    print(f"  Mode: {'EXECUTE (live)' if execute else 'DRY-RUN (safe preview; pass --execute after claiming $100/mo credit)'}\n")

    for idx, (desc, argv) in enumerate(plan["commands"], 1):
        print(f"  [{idx}] {desc}")
        print(f"      $ {' '.join(argv)}")
        if execute:
            rc = subprocess.call(argv)
            if rc != 0:
                print(f"      ! Step {idx} exited with code {rc} (continuing safely if resource already exists)", file=sys.stderr)

    print(f"\n  Final Cloud Console step (1 click): Open {plan['billing_export_console_url']}")
    print("  and enable Standard usage cost -> BigQuery dataset `billing_export`.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    if not args_in or args_in[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if args_in[0] == "status":
        return cmd_status(as_json="--json" in args_in[1:])
    if args_in[0] == "auth":
        p = argparse.ArgumentParser(prog="bitflux-colab auth")
        p.add_argument("--slot", "-s", required=True, help="Target Ultra slot: u1, u2, or u3")
        ns = p.parse_args(args_in[1:])
        return cmd_auth(ns.slot)
    if args_in[0] == "sync-peer":
        p = argparse.ArgumentParser(prog="bitflux-colab sync-peer")
        p.add_argument("peer", nargs="?", default="", help="Optional peer hostname (default: all configured peers)")
        p.add_argument("--pull-plugin", action="store_true", help="Also git pull & reinstall bitflux plugin on peer")
        p.add_argument("--json", action="store_true", help="Emit JSON result")
        ns = p.parse_args(args_in[1:])
        return cmd_sync_peer(ns.peer, pull_plugin=ns.pull_plugin, as_json=ns.json)
    if args_in[0] == "setup-gcp-guard":
        p = argparse.ArgumentParser(prog="bitflux-colab setup-gcp-guard")
        p.add_argument("--slot", "-s", required=True, help="Ultra slot: u1, u2, or u3")
        p.add_argument("--project", required=True, help="GCP project ID (e.g. my-gcp-project-u2)")
        p.add_argument("--billing", required=True, help="GCP billing account ID (XXXXXX-XXXXXX-XXXXXX)")
        p.add_argument("--execute", action="store_true", help="Run commands live (default is safe dry-run preview)")
        ns = p.parse_args(args_in[1:])
        return cmd_setup_gcp_guard(ns.slot, ns.project, ns.billing, execute=ns.execute)

    slot = "auto"
    no_stream = False
    rest = list(args_in)
    while rest:
        if rest[0] in ("--slot", "-u"):
            if len(rest) < 2:
                print("Error: --slot requires a value (u1|u2|u3|auto).", file=sys.stderr)
                return 2
            slot = rest[1]
            rest = rest[2:]
        elif rest[0].startswith("--slot="):
            slot = rest[0].split("=", 1)[1]
            rest = rest[1:]
        elif rest[0] == "--no-stream":
            no_stream = True
            rest = rest[1:]
        elif rest[0] == "--":
            rest = rest[1:]
            break
        else:
            break

    if not rest:
        return cmd_status(as_json=False)

    try:
        cmd, env_ovr, _ = build_colab_invocation(slot, rest, no_stream=no_stream)
    except Exception as exc:
        print(f"[bitflux-colab] {exc}", file=sys.stderr)
        return 1

    full_env = os.environ.copy()
    full_env.update(env_ovr)
    return subprocess.call(cmd, env=full_env)


if __name__ == "__main__":
    raise SystemExit(main())
