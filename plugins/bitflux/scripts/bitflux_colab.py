#!/usr/bin/env python3
"""bitflux-colab — Tri-Ultra (U1/U2/U3) Multi-Account Google Colab CLI Router.

Allows PhysProof, PhysProof Forge, Everything Port Townsend, and any local workflow
to address ALL THREE Google AI Ultra 20X Colab Compute Unit & GPU pools (`U1`, `U2`, `U3`)
concurrently without signing out of `U1` or disrupting active sibling sessions.

Usage:
  bitflux-colab status [--json]
  bitflux-colab auth --slot u2|u3|u1
  bitflux-colab --slot u1|u2|u3|auto [--] <colab subcommand and args...>

Examples:
  bitflux-colab status
  bitflux-colab auth --slot u2
  bitflux-colab --slot u2 usage
  bitflux-colab --slot auto new -s exp-c1-run --gpu A100
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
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


def select_best_slot(colab_info: Dict[str, Any]) -> Tuple[str, str]:
    """Choose the authenticated Ultra slot with the highest verified CU balance (tie-break: fewest active VMs)."""
    by_slot = colab_info.get("by_slot") or {}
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


def build_colab_invocation(
    slot_key: str,
    colab_args: List[str],
    *,
    colab_bin: Optional[str] = None,
) -> Tuple[List[str], Dict[str, str], str]:
    """Return (argv, env_overrides, resolved_auth_mode) for executing colab on `slot_key`."""
    bin_path = colab_bin or core._find_colab_bin()
    if not bin_path:
        raise FileNotFoundError("google-colab-cli (`colab`) not found on PATH.")

    sk = normalize_slot(slot_key)
    if sk == "auto":
        snap = core.collect_colab_local(core.load_credits_config(), force=False)
        sk, _ = select_best_slot(snap)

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
        "active_sessions": colab.get("sessions") or [],
    }
    if as_json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    ct = treasury["colab"]
    gt = treasury["gcloud"]
    print(f"Bitflux Tri-Ultra Compute Pools ({len(ct.get('authenticated_slots') or [])}/{ct.get('total_slots_configured', 3)} Colab live)")
    print(f"  Colab Verified CU: {ct.get('balance_cu') or 0:.2f} CU (~${ct.get('equiv_usd') or 0:.2f}) | Entitlement: {ct.get('total_monthly_cu_grant', 6000):.0f} CU/mo | Burn: {ct.get('live_burn_cu_hr', 0):.2f} CU/hr")
    for sk in ("primary", "secondary", "tertiary"):
        sl = (ct.get("by_slot") or {}).get(sk)
        if not sl:
            continue
        state = f"{sl['balance_cu']:.2f} CU ({sl['auth_mode']})" if sl.get("authenticated") and sl.get("balance_cu") is not None else "PENDING ADC AUTH (`bitflux-colab auth --slot " + sl["badge"].lower() + "`)"
        print(f"    [{sl['badge']}] {sl.get('email') or sk}: {state} | {sl.get('active_sessions_count', 0)} active VM(s)")
    print(f"  GCloud Credits: ${gt.get('remaining_usd', 0):.2f} verified remaining (BQ={(gt.get('bigquery_billing') or {}).get('status')}) | Tri-Ultra Capacity: ${gt.get('potential_tri_ultra_monthly_usd', 300):.0f}/mo")
    for sk in ("primary", "secondary", "tertiary"):
        gs = (gt.get("by_slot") or {}).get(sk)
        if not gs:
            continue
        print(f"    [{gs['badge']}] gcloud={gs.get('config_name')} | cred={gs.get('credentialed')} | project={gs.get('project') or 'unlinked'} | status={gs.get('credit_claim_status')} | rem=${gs.get('remaining_usd', 0):.2f}")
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
    dst_adc.write_bytes(src_adc.read_bytes())
    if os.name != "nt":
        os.chmod(dst_adc, 0o600)
    print(f"[bitflux-colab] Saved isolated ADC credentials -> {dst_adc}")
    # Verify immediately with `colab --auth adc usage`
    v_cmd, v_env, _ = build_colab_invocation(sk, ["usage"])
    full_env = os.environ.copy()
    full_env.update(v_env)
    print(f"[bitflux-colab] Verifying live Colab CU balance for slot '{sk}'...")
    return subprocess.call(v_cmd, env=full_env)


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

    slot = "auto"
    rest = args_in
    if rest[0] in ("--slot", "-u"):
        if len(rest) < 2:
            print("Error: --slot requires a value (u1|u2|u3|auto).", file=sys.stderr)
            return 2
        slot = rest[1]
        rest = rest[2:]
    elif rest[0].startswith("--slot="):
        slot = rest[0].split("=", 1)[1]
        rest = rest[1:]
    if rest and rest[0] == "--":
        rest = rest[1:]
    if not rest:
        return cmd_status(as_json=False)

    try:
        cmd, env_ovr, _ = build_colab_invocation(slot, rest)
    except Exception as exc:
        print(f"[bitflux-colab] {exc}", file=sys.stderr)
        return 1

    full_env = os.environ.copy()
    full_env.update(env_ovr)
    return subprocess.call(cmd, env=full_env)


if __name__ == "__main__":
    raise SystemExit(main())
