#!/usr/bin/env python3
"""
Homelab Network Command — Inline Antigravity AI Analyst & Action Engine (`netops_ai.py` v1.2.0).

Spawns a headless `agy -p --output-format stream-json` background worker directly from the
Homelab Hub MCP server with:
  - Structured, server-validated 1-Click Action Chips (`proposed_actions`) emitted by Gemini
  - Two explicit safety modes:
      * `readonly` (default): Read-only analysis + validated 1-Click Action Chips
      * `executor`: Snapshot-Guarded Executor for safe reversible changes (mandatory VM 100
        snapshot before any router/firewall edit, post-change verification, never destructive)
  - Four built-in 1-click Agentic Playbooks:
      1. `heal_warnings`      — Heal Safe Warnings (auto-fix reversible WARNs + report score delta)
      2. `fix_blocked_app`    — Fix Blocked App / Site (AdGuard per-device forensics -> 1-click Allow)
      3. `why_slow`           — Why Is It Slow? (4-node 2.5G + CAKE + DNS + Wi-Fi 7 MLO triage)
      4. `inspect_nano_hdmi`  — AI Inspect NanoKVM Screen (captures live HDMI JPEG + Gemini Vision!)

Zero flash wear on homelab nodes; job state stays strictly bounded in local RAM.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg
import netops_core as core
import peer_mesh_core as mesh_mod

IS_WINDOWS = os.name == "nt"
DEFAULT_TIMEOUT_SEC = 180
PREVIEW_INTERVAL_SEC = 0.25
MAX_JOBS = 25
MAX_PROMPT_CHARS = 14000
PROMPT_TAIL_CHARS = 4000  # kept when a prompt is too long: playbooks put their instructions after the data

_JOBS_LOCK = threading.RLock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_PROCS: Dict[str, subprocess.Popen] = {}

# Strict server-side allowlist for AI-proposed 1-Click Action Chips
ALLOWED_CHIP_TOOLS: Dict[str, Optional[set]] = {
    "netops_adguard_control": {
        "set_protection", "set_filtering", "set_dnssec", "set_safebrowsing",
        "set_parental", "set_safesearch", "toggle_filter", "refresh_filters",
        "flush_cache", "add_block_domain", "remove_block_domain", "add_allow_domain",
        "remove_user_rule", "add_rewrite", "delete_rewrite",
    },
    "netops_zima_tune": {
        "set_flow_offloading", "stop_stray_process", "block_ip_temp", "unblock_ip",
        "list_temp_blocks", "pve_fstrim", "pve_nic_ethtool", "pve_vm_snapshot",
        "run_bench_audit",
    },
    "netops_slate_tune": {"fan_curve", "lcd_control", "wifi_detail"},
    "netops_nano_control": {
        "screenshot", "iso_mount", "iso_unmount", "edid_set", "hid_reset",
        "bios_spam", "benchmark", "usb_ncm",
    },
    "netops_packet_capture": None,  # validated separately
    "peer_cancel_job": None,        # validated separately (always confirm_required)
    "peer_mobile_probe": None,
    "smarthome_light_control": {
        "turn_on", "turn_off", "toggle", "all_on", "all_off", "preset", "swatch", "set_color", "set_effect",
    },
    "smarthome_plug_control": {
        "turn_on", "turn_off", "toggle", "all_on", "all_off", "power_cycle",
        "vampire_off", "set_lock", "set_timer", "cancel_timer", "set_leds",
    },
    "smarthome_entity_config": {
        "set_number", "select_option", "set_switch", "press_button",
        "update_device", "update_entity", "bulk_apply_config",
    },
    "netops_sensor_control": {
        "run_intel_now", "refresh_iocs", "mitmproxy_start", "mitmproxy_stop",
        "service_action", "span_verify", "span_reapply", "pcap_prune",
        "sync_devices", "zeek_status", "zeek_deploy",
    },
    "netops_sensor_pcap": None,
    "netops_sensor_device": None,
    "netops_sensor_query": None,
    "netops_unifi_control": {
        "configure_port", "create_vlan", "delete_vlan", "set_switch_settings",
        "set_auto_upgrade", "locate", "check_firmware", "restart_switch", "controller_service",
    },
}

ACTION_BLOCK_RE = re.compile(r"```homelab-actions\s*([\s\S]*?)```", re.I)

ACTION_CONTRACT_PROMPT = (
    "\nAction Chips Contract:\n"
    "Whenever there are concrete, executable next steps in the Homelab dashboard (blocking/allowing a domain, "
    "flushing DNS cache, tuning Wi-Fi AP fan curve, running a targeted packet capture, taking a router VM snapshot, "
    "stopping stray iperf3/tcpdump, temp-blocking an IP, running SSD fstrim, or capturing/controlling NanoKVM), "
    "append a SINGLE fenced JSON array block at the very end using EXACTLY the language tag `homelab-actions` (max 5 items):\n"
    "```homelab-actions\n"
    "[\n"
    "  {\"label\": \"Allow example.com\", \"tool\": \"netops_adguard_control\", \"args\": {\"action\": \"add_allow_domain\", \"domain\": \"example.com\"}, \"style\": \"ok\", \"why\": \"Unblocks broken API\"},\n"
    "  {\"label\": \"Set AP Fan -> 68°C\", \"tool\": \"netops_slate_tune\", \"args\": {\"action\": \"fan_curve\", \"preset\": \"balanced\"}, \"style\": \"warn\", \"why\": \"Cools 74C TSENS\"},\n"
    "  {\"label\": \"Sniff 1.2.3.4 (eth0)\", \"tool\": \"netops_packet_capture\", \"args\": {\"vantage\": \"zima\", \"interface\": \"eth0\", \"bpf_filter\": \"host 1.2.3.4\", \"max_packets\": 60, \"duration_s\": 5}, \"style\": \"cyan\", \"why\": \"Inspect TLS SNI\"}\n"
    "]\n"
    "```\n"
    "Only use valid tools: `netops_adguard_control`, `netops_zima_tune`, `netops_slate_tune`, `netops_nano_control`, `netops_packet_capture`, `netops_sensor_control`, `netops_sensor_pcap`, `netops_sensor_device`, `netops_sensor_query`. "
    "If no action is needed, omit the `homelab-actions` block.\n"
)


def _enriched_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    for k in (
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_TRAJECTORY_ID",
        "ANTIGRAVITY_SOURCE_METADATA",
    ):
        env.pop(k, None)
    home = str(Path.home())
    if IS_WINDOWS:
        prepend = [
            rf"{home}\.local\bin",
            rf"{home}\AppData\Local\agy\bin",
            rf"{home}\AppData\Local\Programs\Python\Python313",
            rf"{home}\AppData\Local\Programs\Python\Python313\Scripts",
            rf"{home}\AppData\Local\Microsoft\WinGet\Links",
            rf"{home}\AppData\Roaming\npm",
        ]
        cur = [p for p in env.get("PATH", "").split(";") if p]
        env["PATH"] = ";".join(dict.fromkeys(prepend + cur))
    else:
        prepend = [
            f"{home}/.local/bin",
            "/opt/homebrew/bin",
            "/opt/homebrew/sbin",
            "/usr/local/bin",
        ]
        cur = [p for p in env.get("PATH", "/usr/bin:/bin").split(":") if p]
        env["PATH"] = ":".join(dict.fromkeys(prepend + cur))
    return env


def find_agy_bin(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    e = env or _enriched_env()
    found = shutil.which("agy", path=e.get("PATH"))
    if found:
        return found
    home = Path.home()
    candidates = (
        [
            home / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
            home / ".local" / "bin" / "agy.exe",
            home / ".local" / "bin" / "agy.cmd",
            home / ".gemini" / "bin" / "agy.exe",
        ]
        if IS_WINDOWS
        else [
            home / ".local" / "bin" / "agy",
            Path("/opt/homebrew/bin/agy"),
            Path("/usr/local/bin/agy"),
        ]
    )
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def _kill_proc_tree(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is not None:
            return
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
                **core._subproc_kw(),
            )
        else:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:
        pass


def _friendly_step_label(raw_name: str) -> str:
    clean = re.sub(r"^mcp_[^_]+_[^_]+_", "", (raw_name or "tool").strip())
    return clean.replace("_", " ").strip().title() or "Running tool"


def _prune_old_jobs() -> None:
    if len(_JOBS) <= MAX_JOBS:
        return
    ordered = sorted(_JOBS.items(), key=lambda kv: kv[1].get("created_ts", 0.0))
    for jid, j in ordered[:-MAX_JOBS]:
        if j.get("status") != "running":
            _JOBS.pop(jid, None)


def _bounded_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value or default)))
    except (TypeError, ValueError, OverflowError):
        return default


def parse_and_validate_actions(raw_md: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Extract and strictly validate ```homelab-actions``` JSON array; return (clean_md, validated_actions)."""
    if not raw_md:
        return "", []
    actions: List[Dict[str, Any]] = []
    matches = list(ACTION_BLOCK_RE.finditer(raw_md))
    if not matches:
        return raw_md, []

    for m in matches:
        blob = m.group(1).strip()
        try:
            parsed = json.loads(blob)
        except Exception:
            continue
        if isinstance(parsed, dict):
            parsed = [parsed]
        if not isinstance(parsed, list):
            continue
        for item in parsed[:6]:
            if not isinstance(item, dict):
                continue
            tool = str(item.get("tool") or "").strip()
            if tool not in ALLOWED_CHIP_TOOLS:
                continue
            args = item.get("args")
            if not isinstance(args, dict):
                continue
            allowed_acts = ALLOWED_CHIP_TOOLS[tool]
            act_name = str(args.get("action") or "").strip()
            if allowed_acts is not None and act_name not in allowed_acts:
                continue

            # Clean shallow copy of args & strip any LLM-supplied `confirm=True` so UI enforces confirmation
            clean_args: Dict[str, Any] = {}
            for k, v in args.items():
                if k == "confirm":
                    continue
                if isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(x, (str, int)) for x in v)):
                    clean_args[k] = v

            # Validate packet capture bounds strictly
            if tool == "netops_packet_capture":
                vantage = str(clean_args.get("vantage") or "zima").lower()
                if vantage not in ("zima", "slate"):
                    vantage = "zima"
                clean_args["vantage"] = vantage
                clean_args["interface"] = str(clean_args.get("interface") or ("eth0" if vantage == "zima" else "br-lan"))
                clean_args["max_packets"] = _bounded_int(clean_args.get("max_packets"), 60, 20, 250)
                clean_args["duration_s"] = _bounded_int(clean_args.get("duration_s"), 5, 2, 10)
            elif tool == "peer_cancel_job":
                if not clean_args.get("peer") or not clean_args.get("job_id"):
                    continue

            # Determine if chip needs double-click confirmation in UI
            confirm_req = False
            if tool == "peer_cancel_job":
                confirm_req = True
            elif tool == "netops_zima_tune" and act_name in ("block_ip_temp", "set_flow_offloading"):
                confirm_req = True
            elif tool == "netops_adguard_control" and act_name in ("set_protection", "set_filtering") and clean_args.get("enabled") is False:
                confirm_req = True
            elif tool == "netops_nano_control" and act_name in ("usb_ncm", "iso_mount", "iso_unmount", "bios_spam"):
                confirm_req = True
            elif tool == "smarthome_plug_control" and act_name in ("power_cycle", "all_off"):
                confirm_req = True
            elif tool == "smarthome_entity_config" and act_name in ("press_button",):
                confirm_req = True
            elif tool == "netops_sensor_control" and (
                act_name in ("mitmproxy_start", "pcap_prune")
                or (act_name == "service_action" and str(clean_args.get("op") or "").lower() == "stop")
            ):
                confirm_req = True
            elif tool == "netops_unifi_control" and (  # the switch code refuses these without confirm=true
                act_name in ("restart_switch", "delete_vlan")
                or (act_name == "configure_port" and clean_args.get("enable") is False)
                or (act_name == "controller_service" and str(clean_args.get("op") or "").lower() == "stop")
            ):
                confirm_req = True

            style = str(item.get("style") or "").lower().strip()
            if style not in ("ok", "warn", "danger", "cyan", "ghost"):
                if confirm_req or act_name in ("block_ip_temp", "add_block_domain"):
                    style = "warn"
                elif act_name in ("add_allow_domain", "fan_curve", "pve_fstrim", "refresh_filters", "flush_cache"):
                    style = "ok"
                else:
                    style = "cyan"

            label = str(item.get("label") or f"{tool}: {act_name}").strip()[:68]
            why = str(item.get("why") or "").strip()[:120]
            actions.append({
                "id": f"act_{len(actions) + 1}",
                "label": label,
                "tool": tool,
                "args": clean_args,
                "style": style,
                "why": why,
                "confirm_required": confirm_req,
            })

    clean_md = ACTION_BLOCK_RE.sub("", raw_md).strip()
    return clean_md, actions[:6]


def _run_worker(job_id: str, prompt: str, conversation_id: str, effort: str, timeout_sec: int) -> None:
    env = _enriched_env()
    agy_bin = find_agy_bin(env)
    t0 = time.monotonic()

    def _upd(**fields: Any) -> None:
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
            if job is not None:
                job.update(fields)
                job["elapsed_ms"] = int((time.monotonic() - t0) * 1000)

    if not agy_bin:
        _upd(
            status="error",
            current_step="Antigravity CLI (`agy`) not found in PATH",
            error="Could not locate `agy` binary to run inline investigation.",
            finished_at=core.utc_now_iso(),
        )
        return

    cmd = [
        agy_bin,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
        "--effort",
        effort,
        "--dangerously-skip-permissions",
    ]
    if conversation_id:
        cmd.extend(["--conversation", conversation_id])

    homelab_dir = Path.home() / "Projects" / "homelab"
    cwd = str(homelab_dir if homelab_dir.exists() else Path.home())

    proc_kw: Dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        **core._subproc_kw(),
    }

    try:
        proc = subprocess.Popen(cmd, **proc_kw)
    except Exception as exc:
        _upd(
            status="error",
            current_step="Failed to launch Antigravity CLI",
            error=core.redact(str(exc)),
            finished_at=core.utc_now_iso(),
        )
        return

    with _JOBS_LOCK:
        _PROCS[job_id] = proc
        job = _JOBS.get(job_id)
        cancelled = bool(job and job.get("status") == "cancelled")
        if job and not cancelled:
            job["current_step"] = "Connected to Antigravity AI — reasoning over live telemetry..."
    if cancelled:  # cancelled while the process was starting
        _kill_proc_tree(proc)

    timed_out = threading.Event()

    def _on_timeout() -> None:
        if proc.poll() is None:
            timed_out.set()
            _kill_proc_tree(proc)

    timer = threading.Timer(float(timeout_sec), _on_timeout)
    timer.daemon = True
    timer.start()

    stderr_lines: List[str] = []

    def _drain_err() -> None:
        if proc.stderr:
            for ln in proc.stderr:
                stderr_lines.append(ln)
                if len(stderr_lines) > 120:
                    stderr_lines.pop(0)

    t_err = threading.Thread(target=_drain_err, daemon=True)
    t_err.start()

    conv_id = conversation_id or ""
    text_chunks: List[str] = []
    next_preview = 0.0
    final_response = ""
    final_ok: Optional[bool] = None
    steps: List[Dict[str, Any]] = [{"label": "Started Antigravity inline engine", "state": "DONE"}]
    step_idx_map: Dict[int, int] = {}

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue

            etype = ev.get("event")
            if etype == "init":
                conv_id = str(ev.get("conversation_id") or conv_id)
                steps.append({"label": "Analyzing live homelab telemetry", "state": "DONE"})
                _upd(conversation_id=conv_id, steps=list(steps[-20:]), current_step="Analyzing findings & building actions...")
            elif etype == "step_update":
                su = ev.get("step_update") or {}
                if su.get("conversation_id") and not conv_id:
                    conv_id = str(su["conversation_id"])
                stype = su.get("step_type") or ""
                sstate = su.get("state") or ""
                sidx = su.get("step_index")
                if stype == "tool":
                    tinfo = su.get("tool_info") or {}
                    tname = su.get("tool_name") or tinfo.get("name") or "tool"
                    lbl = _friendly_step_label(tname)
                    if sstate == "ACTIVE":
                        steps.append({"label": lbl, "state": "ACTIVE"})
                        if isinstance(sidx, int):
                            step_idx_map[sidx] = len(steps) - 1
                        _upd(conversation_id=conv_id, steps=list(steps[-20:]), current_step=f"Running {lbl}...")
                    elif sstate == "DONE":
                        if isinstance(sidx, int) and sidx in step_idx_map and 0 <= step_idx_map[sidx] < len(steps):
                            steps[step_idx_map[sidx]]["state"] = "DONE"
                        _upd(conversation_id=conv_id, steps=list(steps[-20:]), current_step=f"Completed {lbl}")
                elif stype == "agent_response":
                    delta = su.get("text_delta") or ""
                    if delta:
                        text_chunks.append(delta)
                    if delta and time.monotonic() >= next_preview:
                        next_preview = time.monotonic() + PREVIEW_INTERVAL_SEC
                        preview = core.redact("".join(text_chunks).strip())
                        clean_prev, acts_prev = parse_and_validate_actions(preview)
                        _upd(
                            conversation_id=conv_id,
                            response_md=clean_prev[:32000],
                            proposed_actions=acts_prev,
                            current_step="Streaming Antigravity AI response...",
                        )
            elif etype == "result":
                res = ev.get("result") or {}
                conv_id = str(res.get("conversation_id") or conv_id)
                final_response = str(res.get("response") or "".join(text_chunks)).strip()
                final_ok = str(res.get("status", "SUCCESS")).upper() == "SUCCESS"
    except Exception as exc:
        final_ok = False
        stderr_lines.append(f"Unexpected output from agy: {exc}")
        _kill_proc_tree(proc)
    finally:
        timer.cancel()
        rc = proc.wait()
        t_err.join(timeout=2)
        with _JOBS_LOCK:
            _PROCS.pop(job_id, None)

    with _JOBS_LOCK:
        cur_status = (_JOBS.get(job_id) or {}).get("status")
    if cur_status == "cancelled":
        return

    raw_body = core.redact((final_response or "".join(text_chunks)).strip())
    clean_body, valid_actions = parse_and_validate_actions(raw_body)
    if timed_out.is_set():
        _upd(
            status="error",
            conversation_id=conv_id,
            response_md=clean_body[:32000],
            proposed_actions=valid_actions,
            current_step=f"Timed out after {timeout_sec}s",
            error=f"Inline AI investigation timed out after {timeout_sec}s.",
            finished_at=core.utc_now_iso(),
        )
        return

    if rc == 0 and final_ok is not False and (clean_body or valid_actions):
        steps.append({"label": f"Ready ({len(valid_actions)} action chip{'s' if len(valid_actions) != 1 else ''})", "state": "DONE"})
        _upd(
            status="done",
            conversation_id=conv_id,
            response_md=clean_body[:32000],
            proposed_actions=valid_actions,
            steps=list(steps[-20:]),
            current_step="Analysis complete",
            finished_at=core.utc_now_iso(),
        )
    else:
        err_txt = core.redact(("".join(stderr_lines).strip() or f"agy exited with rc={rc}")[-800:])
        _upd(
            status="error",
            conversation_id=conv_id,
            response_md=clean_body[:32000],
            proposed_actions=valid_actions,
            current_step="Analysis error",
            error=err_txt,
            finished_at=core.utc_now_iso(),
        )


def start_investigation(
    title: str,
    prompt: str,
    context_kind: str = "general",
    conversation_id: str = "",
    effort: str = "low",
    mode: str = "readonly",
    preview_image_b64: str = "",
    preview_caption: str = "",
) -> Dict[str, Any]:
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Prompt is required."}
    if len(clean_prompt) > MAX_PROMPT_CHARS:
        clean_prompt = (
            clean_prompt[: MAX_PROMPT_CHARS - PROMPT_TAIL_CHARS]
            + "\n...[truncated for inline analysis]...\n"
            + clean_prompt[-PROMPT_TAIL_CHARS:]
        )

    eff = str(effort or "low").lower().strip()
    if eff not in ("low", "medium", "high"):
        eff = "low"

    exec_mode = str(mode or "readonly").lower().strip()
    if exec_mode not in ("readonly", "executor"):
        exec_mode = "readonly"

    conv_clean = str(conversation_id or "").strip()
    if conv_clean and not re.fullmatch(r"[A-Za-z0-9_-]{8,96}", conv_clean):
        conv_clean = ""

    router_vmid = int(hcfg.get_node_cfg("hypervisor").get("router_vmid") or 100)
    stack_name = str((hcfg.load_config().get("stack") or {}).get("name") or "Homelab")
    if not conv_clean:
        if exec_mode == "executor":
            header = (
                f"You are Antigravity running in **SNAPSHOT-GUARDED EXECUTOR MODE** inside the {stack_name} dashboard.\n"
                "Execution & Safety Rules:\n"
                "1. You ARE authorized to execute safe, reversible fixes via `homelab_netops` MCP tools (`netops_adguard_control`, `netops_slate_tune`, `netops_zima_tune`, `netops_packet_capture`, `netops_nano_control`).\n"
                f"2. MANDATORY PRE-CHANGE GUARD: Before modifying any OpenWrt firewall/forwarding/network config, ALWAYS snapshot router VM {router_vmid} first via `netops_zima_tune(action='pve_vm_snapshot', vmid={router_vmid})`.\n"
                f"3. HARD SAFETY BLOCK: NEVER execute destructive or connectivity-severing ops (`shutdown`/`reboot` VM {router_vmid}, `Ctrl+Alt+Del`, disabling `usb_ncm`, modifying bootloaders/MTD, or blocking private/Tailscale IPs). For risky or policy-choice actions, do NOT run them — instead emit them as `homelab-actions` 1-click confirmation chips!\n"
                "4. After applying any change, verify live reachability/state (`homelab_status(force=true)`) and report a concise Before -> After summary.\n"
                "5. Keep formatting crisp (verdict pills `[BENIGN]`/`[WATCH]`/`[SUSPICIOUS]`/`[ACTION_NEEDED]` where relevant, concise bullets, no fluff).\n"
                + ACTION_CONTRACT_PROMPT + "\n"
            )
        else:
            header = (
                f"You are Antigravity running in **READ-ONLY ANALYST MODE** inside the {stack_name} dashboard.\n"
                "Rules:\n"
                "1. Answer directly and concisely from the provided live telemetry/evidence first (only run read-only inspection tools if genuinely needed; NEVER mutate router/firewall/KVM/AdGuard config directly).\n"
                "2. For every finding/flow/host analyzed, start with a clear verdict tag: **[BENIGN]**, **[WATCH]**, **[SUSPICIOUS]**, or **[ACTION_NEEDED]**.\n"
                "3. Explain in plain English: WHAT the device is talking to, WHY it looks like that, and WHETHER any action is recommended.\n"
                "4. Keep formatting crisp (short bullets / compact table, zero boilerplate).\n"
                + ACTION_CONTRACT_PROMPT + "\n"
            )
        wrapped_prompt = header + clean_prompt
    else:
        if exec_mode == "executor":
            wrapped_prompt = (
                f"[Mode: Snapshot-Guarded Executor — safe reversible homelab_netops tool execution authorized; snapshot VM {router_vmid} before router/FW edits; never destructive; emit ```homelab-actions``` chips for risky/confirm steps.]\n\n"
                + clean_prompt
            )
        else:
            wrapped_prompt = (
                "[Mode: Read-Only Analyst — do NOT mutate config; emit ```homelab-actions``` JSON chips for any recommended fixes.]\n\n"
                + clean_prompt
            )

    job_id = "ai_" + uuid.uuid4().hex[:10]
    now_iso = core.utc_now_iso()
    record: Dict[str, Any] = {
        "ok": True,
        "job_id": job_id,
        "title": str(title or "Homelab AI Investigation")[:140],
        "context_kind": str(context_kind or "general")[:40],
        "mode": exec_mode,
        "status": "running",
        "current_step": "Launching Antigravity inline engine...",
        "steps": [{"label": "Launching Antigravity inline engine", "state": "ACTIVE"}],
        "response_md": "",
        "proposed_actions": [],
        "preview_image_b64": preview_image_b64,
        "preview_caption": preview_caption,
        "conversation_id": conv_clean,
        "error": "",
        "created_at": now_iso,
        "created_ts": time.time(),
        "finished_at": "",
        "elapsed_ms": 0,
    }
    with _JOBS_LOCK:
        _JOBS[job_id] = record
        _prune_old_jobs()

    t = threading.Thread(
        target=_run_worker,
        args=(job_id, wrapped_prompt, conv_clean, eff, DEFAULT_TIMEOUT_SEC),
        daemon=True,
    )
    t.start()
    return dict(record)


def start_playbook(
    playbook: str,
    device: str = "",
    hint: str = "",
    mode: str = "",
    effort: str = "medium",
) -> Dict[str, Any]:
    """Run one of the 4 built-in Homelab AI Push-Button Playbooks with fresh live telemetry."""
    pb = str(playbook or "").strip().lower()

    if pb == "heal_warnings":
        snap = core.build_full_snapshot(force=True, include_asn=False)
        posture = snap.get("posture") or {}
        scores = posture.get("scores") or {}
        issues = [c for c in (posture.get("checks") or []) if c.get("status") != "pass"]
        recs = posture.get("recommendations") or []
        unexp = [l for l in (snap.get("all_listeners") or []) if not l.get("expected")]
        eff_mode = mode if mode in ("readonly", "executor") else "executor"
        prompt = (
            "PLAYBOOK: **Heal Safe Warnings Across Configured Homelab Nodes**\n"
            f"Current Scores: Security={scores.get('security',{}).get('score')}/100, "
            f"Performance={scores.get('performance',{}).get('score')}/100, "
            f"Reliability={scores.get('reliability',{}).get('score')}/100.\n"
            f"Active Warnings/Fails:\n```json\n{json.dumps(issues, indent=2)}\n```\n"
            f"Recommendations:\n```json\n{json.dumps(recs, indent=2)}\n```\n"
            f"Unexpected Listeners:\n```json\n{json.dumps(unexp, indent=2)}\n```\n"
            "Instructions:\n"
            "- If in Executor mode: automatically apply ONLY clearly safe, reversible fixes for real operational warnings "
            "(e.g., stopping stray `iperf3`/`tcpdump`, running `pve_fstrim`, refreshing AdGuard filters if needed). "
            "For preference-based or connectivity-impacting tweaks (like AP fan curve target, flow_offloading, or USB-NCM), "
            "do NOT force them silently unless clearly degraded — instead explain the tradeoff AND emit a 1-click `homelab-actions` chip so the operator can toggle it with one click!\n"
            "- If zero warnings exist, confirm all enabled nodes are nominal and suggest the single highest-value optional optimization (with a chip if applicable).\n"
            "- Report a crisp **Before → After** table."
        )
        return start_investigation(
            title="Playbook: Heal Safe Warnings",
            prompt=prompt,
            context_kind="playbook_heal",
            effort=effort,
            mode=eff_mode,
        )

    if pb == "fix_blocked_app":
        agh = core.collect_adguard(querylog_limit=300)
        dev_filter = str(device or "").strip().lower()
        hint_clean = str(hint or "").strip()
        qs = agh.get("recent_queries") or []
        if dev_filter and dev_filter != "all":
            qs = [
                q for q in qs
                if dev_filter in f"{q.get('client','')} {q.get('client_name','')}".lower()
            ]
        blocked = [q for q in qs if q.get("blocked")][:60]
        allowed_sample = [q for q in qs if not q.get("blocked")][:25]
        prompt = (
            "PLAYBOOK: **Diagnose & Fix Blocked App / Website in AdGuard Home**\n"
            f"Target Device Filter: `{device or 'All Devices'}`"
            + (f" | App/Site Hint: `{hint_clean}`" if hint_clean else "") + "\n"
            f"Active Blocklists: {[f['name'] for f in (agh.get('filters') or []) if f.get('enabled')]}\n"
            f"Existing Custom Rules: {agh.get('user_rules') or []}\n"
            f"Recent BLOCKED DNS Queries ({len(blocked)}):\n```json\n"
            + json.dumps(
                [{"t": q.get("time"), "dev": q.get("client_name") or q.get("client"), "dom": q.get("domain"), "reason": q.get("reason")} for q in blocked],
                indent=2,
            )
            + "\n```\n"
            f"Recent Allowed Context ({len(allowed_sample)}):\n```json\n"
            + json.dumps(
                [{"dev": q.get("client_name") or q.get("client"), "dom": q.get("domain")} for q in allowed_sample],
                indent=2,
            )
            + "\n```\n"
            "Instructions:\n"
            "1. Group the blocked domains into **(A) Likely App/Site Breakage (false positives)** vs **(B) Pure Telemetry/Ads (safe to keep blocked)**.\n"
            "2. Highlight the exact domain(s) most likely causing breakage for the hinted app/device.\n"
            "3. Emit 1-click `homelab-actions` chips using `netops_adguard_control` (`add_allow_domain`) for any false-positive domain(s) plus a `flush_cache` chip!"
        )
        return start_investigation(
            title=f"Playbook: Fix Blocked App ({device or 'All'}{': ' + hint_clean if hint_clean else ''})",
            prompt=prompt,
            context_kind="playbook_unblock",
            effort="low",
            mode=mode if mode in ("readonly", "executor") else "readonly",
        )

    if pb == "why_slow":
        snap = core.build_full_snapshot(force=True, include_asn=True)
        wifi_det = core.tune_slate("wifi_detail")
        pve = snap.get("pve") or {}
        zima = snap.get("zima") or {}
        slate = snap.get("slate") or {}
        insp = snap.get("inspection") or {}
        agh = zima.get("adguard") or {}
        diag = {
            "scores": (snap.get("posture") or {}).get("scores"),
            "pve_cpu_mem": {"cpu": pve.get("cpu"), "mem": pve.get("mem"), "peak_nic_c": pve.get("peak_nic_temp_c")},
            "pve_nics": [
                {k: n.get(k) for k in ("iface", "peer", "operstate", "speed_mbps", "rx_mbps", "tx_mbps", "rx_pps", "tx_pps", "rx_errors", "tx_errors", "rx_drops", "tx_drops", "temp_c")}
                for n in (pve.get("nics") or [])
            ],
            "zima_router": {
                "cpu_pct": zima.get("cpu_pct"),
                "loadavg": zima.get("loadavg"),
                "conntrack": {k: (zima.get("conntrack") or {}).get(k) for k in ("count", "max", "use_pct")},
                "flow_offloading": (zima.get("firewall") or {}).get("flow_offloading"),
                "sqm": (zima.get("config") or {}).get("sqm"),
            },
            "adguard": {"avg_ms": agh.get("avg_processing_ms"), "queries_24h": agh.get("num_dns_queries_24h"), "block_pct": agh.get("block_pct")},
            "slate_wifi": {
                "peak_temp_c": slate.get("peak_temp_c"),
                "fan": slate.get("fan"),
                "nss_ecm": slate.get("nss_ecm"),
                "radios": slate.get("radios"),
                "stations": slate.get("stations"),
            },
            "top_talkers": (insp.get("top_talkers") or [])[:6],
            "top_destinations": (insp.get("top_destinations") or [])[:6],
            "throughput_history_tail": (snap.get("throughput_history") or [])[-8:],
            "slate_channel_survey_snippet": (wifi_det.get("output") or "")[-1800:],
        }
        prompt = (
            "PLAYBOOK: **Why Is My Internet / Wi-Fi / LAN Slow? (Full 4-Node Bottleneck Triage)**\n"
            + (f"User symptom note: `{hint}`\n" if hint else "")
            + f"Live Multi-Node Performance Telemetry:\n```json\n{json.dumps(diag, indent=2)}\n```\n"
            "Instructions:\n"
            "1. Evaluate all 5 layers: **(1) WAN / OpenWrt CAKE SQM**, **(2) Zima 2.5GbE NICs & Errors/Drops**, **(3) AdGuard DNS Latency**, **(4) Slate 7 Wi-Fi 7 MLO PHY/RSSI/Channel Survey & ECM**, and **(5) Active Bandwidth Hogs**.\n"
            "2. Identify whether everything is healthy right now OR name the exact bottleneck with numbers.\n"
            "3. Emit concrete 1-click `homelab-actions` chips for any actionable tuning fix (e.g., flush DNS, cool Slate fan, run Quick 2.5G Bench Audit, toggle flow_offloading, or sniff a top talker)."
        )
        return start_investigation(
            title="Playbook: Why Is It Slow? (4-Node Triage)",
            prompt=prompt,
            context_kind="playbook_slow",
            effort=effort,
            mode=mode if mode in ("readonly", "executor") else "readonly",
        )

    if pb == "inspect_nano_hdmi":
        shot = core.control_nano("screenshot", quality=82, timeout_ms=2200)
        if not shot.get("ok") or not shot.get("image_b64"):
            return {
                "ok": False,
                "error": f"Could not capture NanoKVM HDMI screenshot: {shot.get('error') or 'no HDMI signal'}",
            }
        nano_snap = core.collect_nano()
        img_b64 = shot["image_b64"]
        # Save single overwritten local workstation cache JPEG (zero homelab flash wear) so `agy` can inspect via `read_file`
        core.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        img_path = core.CACHE_DIR / "nano_hdmi_latest.jpg"
        try:
            img_path.write_bytes(base64.b64decode(img_b64))
        except Exception as exc:
            return {"ok": False, "error": f"Failed to stage HDMI JPEG for AI vision: {exc}"}

        meta_ctx = {
            "captured_at": shot.get("captured_at"),
            "capture_ms": shot.get("elapsed_ms"),
            "size_kb": shot.get("size_kb"),
            "hdmi": nano_snap.get("hdmi"),
            "wifi": nano_snap.get("wifi"),
            "soc_temp_c": nano_snap.get("soc_temp_c"),
            "usb_ncm_enabled": (nano_snap.get("virtual_devices") or {}).get("usb_ncm_enabled"),
            "mounted_iso": (nano_snap.get("storage") or {}).get("mounted"),
            "available_isos": [i.get("name") for i in ((nano_snap.get("storage") or {}).get("isos") or [])],
        }
        prompt = (
            "PLAYBOOK: **Visual AI Inspection of Live NanoKVM-Pro HDMI Console**\n"
            f"IMPORTANT: Call `read_file` on `{img_path}` RIGHT NOW to visually inspect the live HDMI frame captured from ZimaBoard 2!\n"
            + (f"User note: `{hint}`\n" if hint else "")
            + f"NanoKVM Hardware Context:\n```json\n{json.dumps(meta_ctx, indent=2)}\n```\n"
            "Instructions:\n"
            "1. Describe exactly what is visible on ZimaBoard 2's HDMI console right now (Proxmox login prompt, kernel/boot logs, BIOS/UEFI, blank/sleep screen, or any visible errors/IPs).\n"
            "2. State whether the host console looks **[BENIGN]** (normal idle login prompt) or **[ACTION_NEEDED]** (stuck boot, error, BIOS).\n"
            "3. Emit helpful 1-click `homelab-actions` chips via `netops_nano_control` if relevant (e.g., `Capture Fresh Frame`, `Reset HID`, `BIOS Spam (Del)`, or mounting a recovery ISO in 512B Flash mode — remember AMI UEFI requires `cdrom: false`!)."
        )
        return start_investigation(
            title="Playbook: AI Vision Inspect NanoKVM HDMI",
            prompt=prompt,
            context_kind="playbook_nano_vision",
            effort="low",
            mode=mode if mode in ("readonly", "executor") else "readonly",
            preview_image_b64=img_b64,
            preview_caption=f"Live HDMI captured in {shot.get('elapsed_ms')}ms · {shot.get('size_kb')} KB · {(nano_snap.get('hdmi') or {}).get('width')}×{(nano_snap.get('hdmi') or {}).get('height')}@{(nano_snap.get('hdmi') or {}).get('fps')}Hz",
        )

    if pb == "audit_mesh_ssh":
        msnap = mesh_mod.get_safe_mesh_snapshot(target="all", limit=40, include_ssh=True, force_mobile=False)
        hsnap = core.build_full_snapshot(force=False, include_asn=False)
        peers_digest = {}
        for pname, pobj in (msnap.get("peers") or {}).items():
            non_noise = [
                {
                    "id": e.get("id"),
                    "t": e.get("started_at"),
                    "from": e.get("source_peer"),
                    "cat": e.get("category"),
                    "kind": e.get("kind"),
                    "status": e.get("status"),
                    "rc": e.get("returncode"),
                    "ms": e.get("duration_ms"),
                    "cmd": (e.get("summary") or "")[:180],
                    "err": (e.get("stderr_preview") or "")[:200] if e.get("status") != "ok" else "",
                }
                for e in (pobj.get("recent") or [])
                if e.get("category") not in ("health", "cortex-sync", "cortex-artifacts")
            ][:15]
            peers_digest[pname] = {
                "online": pobj.get("online"),
                "peer_type": pobj.get("peer_type"),
                "rtt_ms": pobj.get("rtt_ms"),
                "lan_ip": pobj.get("lan_ip"),
                "active_jobs": pobj.get("active") or [],
                "stats": pobj.get("stats") or {},
                "ssh_active": (pobj.get("ssh") or {}).get("active_sessions") or [],
                "ssh_tcp22": (pobj.get("ssh") or {}).get("connections") or [],
                "ssh_recent_logins": ((pobj.get("ssh") or {}).get("recent_logins") or [])[:8],
                "transports": pobj.get("transports"),
                "telemetry": pobj.get("telemetry"),
                "recent_interactive": non_noise,
            }
        peer_names = ", ".join(sorted(peers_digest.keys())) or "configured peers"
        prompt = (
            "PLAYBOOK: **Audit Peer Mesh Activity, Remote Commands & OpenSSH Sessions**\n"
            + (f"User focus: `{hint}`\n" if hint else "")
            + f"Peer Mesh & SSH Snapshot (`self={msnap.get('self')}`):\n```json\n{json.dumps(peers_digest, indent=2)}\n```\n"
            + f"Homelab Unexpected Listeners: `{json.dumps([l for l in (hsnap.get('all_listeners') or []) if not l.get('expected')])}`\n"
            "Instructions:\n"
            f"1. Audit **(1) Currently Running Remote Jobs** (flag any stuck/runaway commands), **(2) Recent Interactive Commands & Failed Jobs** across {peer_names}, **(3) Live Incoming SSH Sessions & Recent OpenSSH Logins**, and **(4) Mobile Edge Peer Transport Security** (e.g., whether wireless ADB is exposed vs Tailscale/USB).\n"
            "2. Tag each peer/finding with **[BENIGN]**, **[WATCH]**, **[SUSPICIOUS]**, or **[ACTION_NEEDED]**.\n"
            "3. Emit concrete 1-click `homelab-actions` chips if useful (e.g., `peer_cancel_job` for a stuck job, `peer_mobile_probe` to refresh mobile telemetry, or `netops_packet_capture` on `tailscale0` / LAN)."
        )
        return start_investigation(
            title="Playbook: Audit Peer Mesh & SSH Activity",
            prompt=prompt,
            context_kind="playbook_mesh_audit",
            effort="low",
            mode=mode if mode in ("readonly", "executor") else "readonly",
        )

    if pb == "audit_deep_analytics":
        import net_sensor_core as ns_mod  # noqa: E402

        ns = ns_mod.collect_net_sensor(force=True, hours=6)
        if not ns.get("enabled") or not ns.get("online"):
            return {"ok": False, "error": f"Deep Analytics sensor is not reachable: {ns.get('error') or 'disabled'}"}
        an = ns.get("analytics") or {}
        intl = ns.get("intel") or {}
        px = ns.get("pixel_fusion") or {}
        digest = {
            "summary": ns.get("summary"),
            "services": ns.get("services"),
            "span": ns.get("eth1_span"),
            "pcap_ring": {k: v for k, v in (ns.get("pcap_ring") or {}).items() if k != "slices"},
            "top_beacons": (intl.get("top_beacons") or [])[:12],
            "ioc_hits": intl.get("ioc_hits") or [],
            "exfil_candidates": (intl.get("exfil_candidates") or [])[:8],
            "first_seen_domains": (intl.get("first_seen_domains") or [])[:15],
            "first_seen_ja4s": (intl.get("first_seen_ja4s") or [])[:10],
            "top_direct_ip": (intl.get("top_direct_ip") or [])[:8],
            "top_s0_attempts": (an.get("top_s0_attempts") or [])[:10],
            "top_blocked_domains": (an.get("top_blocked_domains") or [])[:12],
            "top_ja4": (an.get("top_ja4") or [])[:10],
            "recent_weird": (ns.get("recent_weird") or [])[:10],
            "pixel_fusion": {
                "total_events": px.get("total_events"),
                "breakdown": px.get("breakdown"),
                "latest_thermal": px.get("latest_thermal"),
                "latest_rf": px.get("latest_rf"),
                "recent_anomalies": (px.get("recent_anomalies") or [])[:6],
            },
        }
        prompt = (
            "PLAYBOOK: **Deep Network Forensics, Beaconing, JA4+ & Passive SPAN Audit**\n"
            + (f"User focus: `{hint}`\n" if hint else "")
            + f"Live 6h Passive SPAN Sensor Snapshot (`{ns.get('host')}` · `{ns.get('ip')}`):\n```json\n{json.dumps(digest, indent=2)}\n```\n"
            "Instructions:\n"
            "1. Audit **(1) RITA Beaconing & IOC Hits**, **(2) Exfiltration & Direct-IP Candidates**, **(3) First-Seen Domains & JA4+ Fingerprints**, **(4) Unanswered/Blocked S0 SYN Floods**, **(5) Passive SPAN / PCAP Ring / mitmproxy Health**, and **(6) Mobile Edge Telemetry Anomalies**.\n"
            "2. Classify each notable item as **[BENIGN]**, **[WATCH]**, **[SUSPICIOUS]**, or **[ACTION_NEEDED]** in plain English (identifying exact devices and likely apps/SDKs).\n"
            "3. Emit concrete 1-click `homelab-actions` chips where useful (e.g., `netops_sensor_pcap` to retroactively extract packets from the 80GB ring, `netops_adguard_control` to block a tracker domain, `netops_zima_tune` `block_ip_temp`, or `netops_sensor_control` to run intel / reapply SPAN / stop mitmproxy)."
        )
        return start_investigation(
            title="Playbook: Deep Forensics & Beacon Audit",
            prompt=prompt,
            context_kind="playbook_deep_analytics",
            effort="medium",
            mode=mode if mode in ("readonly", "executor") else "readonly",
        )

    return {"ok": False, "error": f"Unknown AI playbook: {playbook}"}


def get_job_status(job_id: str) -> Dict[str, Any]:
    jid = str(job_id or "").strip()
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if not job:
            return {"ok": False, "error": f"Unknown AI job: {jid}"}
        out = dict(job)
        if out.get("status") == "running":
            out["elapsed_ms"] = int((time.time() - float(out.get("created_ts") or time.time())) * 1000)
        # Don't resend heavy preview JPEG on every poll once delivered on start!
        out.pop("preview_image_b64", None)
        return out


def cancel_job(job_id: str) -> Dict[str, Any]:
    jid = str(job_id or "").strip()
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if not job:
            return {"ok": False, "error": f"Unknown AI job: {jid}"}
        job["status"] = "cancelled"
        job["current_step"] = "Cancelled by user"
        job["finished_at"] = core.utc_now_iso()
        proc = _PROCS.pop(jid, None)
    if proc is not None:
        _kill_proc_tree(proc)
    return {"ok": True, "job_id": jid, "status": "cancelled"}
