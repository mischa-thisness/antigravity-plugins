#!/usr/bin/env python3
"""
Omarchy Linux Native Bridge MCP Server v1.0.0 (dual-arch x86_64 & aarch64).
Pure Python 3 stdlib stdio JSON-RPC server (zero pip dependencies).

Exposes 8 native Wayland / Hyprland / PipeWire tools (parity with windows-bridge & macos-bridge):
  1. omarchy_desktop_state  - Hyprland monitors, active window, workspaces, GPU, RAM, battery, disks, PipeWire
  2. omarchy_window_manage  - List, focus, move across monitors/workspaces, float, fullscreen, close windows
  3. omarchy_notify         - Non-activating Mako/Wayland notification + optional TTS
  4. omarchy_clipboard      - wl-paste / wl-copy UTF-8 clipboard
  5. omarchy_search_files   - fd -> rg -> plocate -> Python fallback (filename & content)
  6. omarchy_screenshot     - Headless grim PNG capture (all, monitor, active_window, region)
  7. omarchy_audio_guard    - WirePlumber Bluetooth A2DP lock, non-BT mic pin, sink switching, mute
  8. omarchy_scripts_list   - Discover ~/.local/bin, systemd --user units/timers, Hyprland configs
"""
from __future__ import annotations

import base64
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
WIREPLUMBER_A2DP_CONF = (
    Path.home()
    / ".config"
    / "wireplumber"
    / "wireplumber.conf.d"
    / "51-omarchy-audioguard-a2dp.conf"
)
WIREPLUMBER_A2DP_CONTENT = """# Managed by omarchy-bridge AudioGuard: keep Bluetooth headphones in stereo A2DP
monitor.bluez.properties = {
  bluez5.autoswitch-profile = false
}
wireplumber.settings = {
  bluetooth.autoswitch-to-headset-profile = false
}
"""


def _run(cmd: List[str], input_bytes: Optional[bytes] = None, timeout: int = 15) -> Tuple[int, bytes, bytes]:
    try:
        proc = subprocess.run(
            cmd,
            # Without DEVNULL a child would read the MCP client's request stream.
            **({"input": input_bytes} if input_bytes is not None else {"stdin": subprocess.DEVNULL}),
            capture_output=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, b"", f"timeout after {timeout}s".encode()
    except FileNotFoundError:
        return 127, b"", f"command not found: {cmd[0]}".encode()
    except Exception as exc:
        return 1, b"", str(exc).encode()


def _run_text(cmd: List[str], input_text: Optional[str] = None, timeout: int = 15) -> Tuple[int, str, str]:
    rc, out, err = _run(cmd, input_text.encode("utf-8") if input_text is not None else None, timeout=timeout)
    return rc, out.decode("utf-8", errors="replace").strip(), err.decode("utf-8", errors="replace").strip()


def _wl_copy(data: bytes) -> Tuple[int, str]:
    """wl-copy leaves a child that owns the clipboard and keeps stderr open, so a pipe there never ends."""
    with tempfile.TemporaryFile() as err:
        try:
            rc = subprocess.run(["wl-copy"], input=data, stdout=subprocess.DEVNULL, stderr=err, timeout=5).returncode
        except subprocess.TimeoutExpired:
            return 124, "timeout after 5s"
        except OSError as exc:
            return 127, str(exc)
        err.seek(0)
        return rc, err.read().decode("utf-8", errors="replace").strip()


def _hyprctl_json(subcmd: str) -> Any:
    if not shutil.which("hyprctl"):
        return None
    rc, out, _ = _run_text(["hyprctl", "-j", subcmd], timeout=5)
    if rc != 0 or not out:
        return None
    try:
        return json.loads(out)
    except Exception:
        return None


def _read_meminfo() -> Dict[str, Any]:
    mem: Dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                key = parts[0].rstrip(":")
                if parts[1].isdigit():
                    mem[key] = int(parts[1])  # KiB
    except Exception:
        return {}
    total = mem.get("MemTotal", 0)
    avail = mem.get("MemAvailable", 0)
    used = max(0, total - avail)
    return {
        "total_gib": round(total / (1024 * 1024), 2),
        "used_gib": round(used / (1024 * 1024), 2),
        "available_gib": round(avail / (1024 * 1024), 2),
        "swap_total_gib": round(mem.get("SwapTotal", 0) / (1024 * 1024), 2),
        "swap_free_gib": round(mem.get("SwapFree", 0) / (1024 * 1024), 2),
    }


def _read_battery() -> List[Dict[str, Any]]:
    ps_dir = Path("/sys/class/power_supply")
    if not ps_dir.is_dir():
        return []
    bats = []
    for item in sorted(ps_dir.iterdir()):
        tfile = item / "type"
        if not tfile.exists():
            continue
        if tfile.read_text(errors="ignore").strip().lower() != "battery":
            continue
        entry: Dict[str, Any] = {"name": item.name}
        for field in ("capacity", "status", "charge_control_end_threshold"):
            fp = item / field
            if fp.exists():
                val = fp.read_text(errors="ignore").strip()
                entry[field] = int(val) if val.isdigit() else val
        bats.append(entry)
    return bats


def _read_gpu() -> Optional[Dict[str, Any]]:
    if not shutil.which("nvidia-smi"):
        return None
    rc, out, _ = _run_text(
        [
            "nvidia-smi",
            "--query-gpu=name,driver_version,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,power.limit",
            "--format=csv,noheader,nounits",
        ],
        timeout=5,
    )
    if rc != 0 or not out:
        return None
    parts = [p.strip() for p in out.splitlines()[0].split(",")]
    if len(parts) < 8:
        return {"raw": out}
    return {
        "name": parts[0],
        "driver": parts[1],
        "temp_c": parts[2],
        "util_pct": parts[3],
        "vram_used_mib": parts[4],
        "vram_total_mib": parts[5],
        "power_w": parts[6],
        "power_limit_w": parts[7],
    }


def _read_disks() -> List[Dict[str, Any]]:
    extra = [p.strip() for p in os.environ.get("OMARCHY_EXTRA_MOUNTS", "").split(":") if p.strip()]
    targets = ["/", str(Path.home()), str(Path.home() / "Projects"), str(Path.home() / "Work"), *extra]
    seen_devs = set()
    rows = []
    for t in targets:
        p = Path(t)
        if not p.exists():
            continue
        try:
            st = os.stat(p)
            if st.st_dev in seen_devs:
                continue
            seen_devs.add(st.st_dev)
            du = shutil.disk_usage(p)
            rows.append(
                {
                    "mount": t,
                    "total_gib": round(du.total / (1024**3), 2),
                    "used_gib": round(du.used / (1024**3), 2),
                    "free_gib": round(du.free / (1024**3), 2),
                }
            )
        except Exception:
            pass
    return rows


def _wpctl_default_info() -> Dict[str, Any]:
    if not shutil.which("wpctl"):
        return {"available": False}
    info: Dict[str, Any] = {"available": True}
    for key, node in (("default_sink", "@DEFAULT_AUDIO_SINK@"), ("default_source", "@DEFAULT_AUDIO_SOURCE@")):
        rc_v, vol, _ = _run_text(["wpctl", "get-volume", node], timeout=3)
        rc_i, desc, _ = _run_text(["wpctl", "inspect", node], timeout=3)
        nick = ""
        if rc_i == 0:
            for line in desc.splitlines():
                if "node.description" in line or "node.nick" in line:
                    m = re.search(r'"([^"]+)"', line)
                    if m:
                        nick = m.group(1)
                        break
        info[key] = {"name": nick, "volume": vol if rc_v == 0 else ""}
    return info


def tool_desktop_state(args: Dict[str, Any]) -> Dict[str, Any]:
    monitors = _hyprctl_json("monitors") or []
    active = _hyprctl_json("activewindow") or {}
    workspaces = _hyprctl_json("workspaces") or []
    return {
        "hostname": socket.gethostname(),
        "arch": platform.machine(),
        "kernel": platform.release(),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "hyprland": bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "monitors": [
            {
                "name": m.get("name"),
                "description": m.get("description"),
                "width": m.get("width"),
                "height": m.get("height"),
                "refreshRate": m.get("refreshRate"),
                "scale": m.get("scale"),
                "x": m.get("x"),
                "y": m.get("y"),
                "focused": m.get("focused"),
                "activeWorkspace": (m.get("activeWorkspace") or {}).get("id"),
            }
            for m in monitors
            if isinstance(m, dict)
        ],
        "active_window": {
            "address": active.get("address"),
            "class": active.get("class"),
            "title": active.get("title"),
            "pid": active.get("pid"),
            "workspace": (active.get("workspace") or {}).get("id"),
            "monitor": active.get("monitor"),
            "floating": active.get("floating"),
            "fullscreen": active.get("fullscreen"),
        }
        if isinstance(active, dict)
        else {},
        "workspaces_count": len(workspaces) if isinstance(workspaces, list) else 0,
        "memory": _read_meminfo(),
        "battery": _read_battery(),
        "gpu": _read_gpu(),
        "disks": _read_disks(),
        "audio": _wpctl_default_info(),
    }


def _find_window(clients: List[Dict[str, Any]], address: str = "", cls: str = "", title: str = "") -> Optional[Dict[str, Any]]:
    for c in clients:
        if address and c.get("address", "").lower() == address.lower():
            return c
    if address:
        return None
    for c in clients:
        if cls and cls.lower() in str(c.get("class", "")).lower():
            if not title or title.lower() in str(c.get("title", "")).lower():
                return c
    for c in clients:
        if title and not cls and title.lower() in str(c.get("title", "")).lower():
            return c
    return None


def tool_window_manage(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "list").lower()
    clients = _hyprctl_json("clients")
    if not isinstance(clients, list):
        return {"ok": False, "error": "Hyprland is not reachable (hyprctl gave no window list)."}
    if action == "list":
        return {
            "count": len(clients),
            "windows": [
                {
                    "address": c.get("address"),
                    "class": c.get("class"),
                    "title": c.get("title"),
                    "pid": c.get("pid"),
                    "workspace": (c.get("workspace") or {}).get("id"),
                    "monitor": c.get("monitor"),
                    "at": c.get("at"),
                    "size": c.get("size"),
                    "floating": c.get("floating"),
                }
                for c in clients
                if isinstance(c, dict)
            ],
        }

    target = _find_window(
        clients,
        address=str(args.get("address") or ""),
        cls=str(args.get("app_class") or ""),
        title=str(args.get("title") or ""),
    )
    if not target:
        return {"ok": False, "error": "Matching Hyprland window not found."}
    addr = f"address:{target['address']}"

    if action == "focus":
        rc, out, err = _run_text(["hyprctl", "dispatch", "focuswindow", addr])
    elif action == "move_workspace":
        ws = str(args.get("workspace") or "1")
        rc, out, err = _run_text(["hyprctl", "dispatch", "movetoworkspace", f"{ws},{addr}"])
    elif action == "move_monitor":
        mon = str(args.get("monitor") or "")
        if not mon:
            return {"ok": False, "error": "monitor is required for move_monitor"}
        _run_text(["hyprctl", "dispatch", "focuswindow", addr])
        rc, out, err = _run_text(["hyprctl", "dispatch", "movewindow", f"mon:{mon}"])
    elif action == "togglefloating":
        rc, out, err = _run_text(["hyprctl", "dispatch", "togglefloating", addr])
    elif action == "fullscreen":
        _run_text(["hyprctl", "dispatch", "focuswindow", addr])
        rc, out, err = _run_text(["hyprctl", "dispatch", "fullscreen", "1"])
    elif action == "close":
        rc, out, err = _run_text(["hyprctl", "dispatch", "closewindow", addr])
    else:
        return {"ok": False, "error": f"Unknown action: {action}"}

    # hyprctl exits 0 even when Hyprland refuses; only the reply says so.
    ok = rc == 0 and out.lower() in ("", "ok")
    return {"ok": ok, "action": action, "target": target.get("title"), "stdout": out, "stderr": err}


def tool_notify(args: Dict[str, Any]) -> Dict[str, Any]:
    title = str(args.get("title") or "Antigravity")
    message = str(args.get("message") or "")
    urgency = str(args.get("urgency") or "normal")
    timeout_ms = int(args.get("timeout_ms") or 4000)
    speak = bool(args.get("speak") or False)

    sent = False
    err = ""
    if shutil.which("notify-send"):
        rc, _, err = _run_text(
            ["notify-send", "-a", "Antigravity", "-u", urgency, "-t", str(timeout_ms), "--", title, message],
            timeout=5,
        )
        sent = rc == 0
    else:
        err = "notify-send not found"

    spoken = False
    if speak and message:
        for tts in (["espeak-ng", "--", message], ["spd-say", "--", message]):
            if shutil.which(tts[0]):
                try:
                    subprocess.Popen(tts, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    spoken = True
                    break
                except Exception:
                    pass
    return {"ok": sent, "spoken": spoken, "error": err or None}


def tool_clipboard(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "get").lower()
    if action == "get":
        if not shutil.which("wl-paste"):
            return {"ok": False, "error": "wl-paste not installed"}
        rc, raw, err = _run(["wl-paste", "--no-newline"], timeout=5)
        text = raw.decode("utf-8", errors="replace")  # Unstripped: indentation is part of what was copied.
        return {"ok": rc == 0, "text": text if rc == 0 else "", "error": err.decode("utf-8", errors="replace").strip() or None}
    if action == "set":
        if not shutil.which("wl-copy"):
            return {"ok": False, "error": "wl-copy not installed"}
        text = str(args.get("text") or "")
        rc, err = _wl_copy(text.encode("utf-8"))
        return {"ok": rc == 0, "bytes": len(text.encode("utf-8")), "error": err or None}
    return {"ok": False, "error": f"Unknown action: {action}"}


def tool_search_files(args: Dict[str, Any]) -> Dict[str, Any]:
    query = str(args.get("query") or "")
    root = str(Path(args.get("path") or str(Path.home() / "Projects")).expanduser())
    mode = str(args.get("mode") or "filename").lower()
    limit = max(1, min(int(args.get("limit") or 50), 200))
    if not query:
        return {"ok": False, "error": "query is required"}

    if mode == "content":
        if not shutil.which("rg"):
            return {"ok": False, "error": "Content search needs ripgrep (rg), which is not installed."}
        rc, out, err = _run_text(["rg", "--no-heading", "--line-number", "--max-count", "5", "-m", str(limit), "--", query, root], timeout=15)
        lines = out.splitlines()[:limit] if out else []
        return {"ok": rc in (0, 1), "engine": "rg", "count": len(lines), "matches": lines, "error": err if rc > 1 else None}

    if shutil.which("fd"):
        rc, out, err = _run_text(["fd", "--max-results", str(limit), "--", query, root], timeout=15)
        lines = out.splitlines()[:limit] if out else []
        return {"ok": rc == 0, "engine": "fd", "count": len(lines), "matches": lines, "error": err or None}

    # Pure Python fallback
    q_low = query.lower()
    matches: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", "target", ".lake", ".venv")]
        for fn in filenames:
            if q_low in fn.lower():
                matches.append(os.path.join(dirpath, fn))
                if len(matches) >= limit:
                    return {"ok": True, "engine": "python", "count": len(matches), "matches": matches}
    return {"ok": True, "engine": "python", "count": len(matches), "matches": matches}


def tool_screenshot(args: Dict[str, Any]) -> Dict[str, Any]:
    if not shutil.which("grim"):
        return {"ok": False, "error": "grim not installed"}
    mode = str(args.get("mode") or "all").lower()
    out_path = os.path.abspath(
        os.path.expanduser(str(args.get("output_path") or os.path.join(tempfile.gettempdir(), f"omarchy_shot_{int(time.time())}.png")))
    )
    cmd = ["grim"]
    if mode == "monitor":
        mon = str(args.get("monitor") or "")
        if not mon:
            mons = _hyprctl_json("monitors") or []
            foc = next((m.get("name") for m in mons if isinstance(m, dict) and m.get("focused")), "")
            mon = foc
        if mon:
            cmd.extend(["-o", mon])
    elif mode == "active_window":
        act = _hyprctl_json("activewindow") or {}
        at = act.get("at")
        sz = act.get("size")
        if isinstance(at, list) and isinstance(sz, list) and len(at) == 2 and len(sz) == 2:
            cmd.extend(["-g", f"{at[0]},{at[1]} {sz[0]}x{sz[1]}"])
        else:
            return {"ok": False, "error": "No active window to capture."}
    elif mode == "region":
        geom = str(args.get("geometry") or "")
        if not geom:
            return {"ok": False, "error": "geometry ('X,Y WxH') is required for mode='region'"}
        cmd.extend(["-g", geom])
    cmd.append(out_path)
    rc, _, err = _run_text(cmd, timeout=10)
    if rc != 0:
        return {"ok": False, "error": err or f"grim failed rc={rc}"}
    res: Dict[str, Any] = {"ok": True, "path": out_path, "bytes": Path(out_path).stat().st_size if Path(out_path).exists() else 0}
    if args.get("return_base64") and Path(out_path).exists() and res["bytes"] <= 4 * 1024 * 1024:
        res["base64_png"] = base64.b64encode(Path(out_path).read_bytes()).decode("ascii")
    return res


def tool_audio_guard(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "status").lower()
    if action == "lock_a2dp":
        WIREPLUMBER_A2DP_CONF.parent.mkdir(parents=True, exist_ok=True)
        WIREPLUMBER_A2DP_CONF.write_text(WIREPLUMBER_A2DP_CONTENT, encoding="utf-8")
        _run_text(["systemctl", "--user", "restart", "wireplumber"], timeout=8)
        return {"ok": True, "config": str(WIREPLUMBER_A2DP_CONF), "restarted": "wireplumber"}

    if action == "status":
        rc, out, _ = _run_text(["wpctl", "status"], timeout=5)
        return {
            "ok": rc == 0,
            "a2dp_lock_installed": WIREPLUMBER_A2DP_CONF.exists(),
            "defaults": _wpctl_default_info(),
            "wpctl_status": out[:4000],
        }

    if action == "pin_mic":
        rc, out, _ = _run_text(["wpctl", "status"], timeout=5)
        if rc != 0:
            return {"ok": False, "error": "wpctl unavailable"}
        in_sources = False
        chosen_id = None
        chosen_name = ""
        for line in out.splitlines():
            if "Sources:" in line:
                in_sources = True
                continue
            if in_sources and re.search(r"^\W*[A-Z]\w*:?\s*$", line):
                break  # Next heading (Filters:, Streams:, Video). Sources further down are webcams.
            if in_sources:
                m = re.search(r"(\d+)\.\s+(.+?)(?:\s+\[vol:|$)", line)
                if m:
                    nid, name = m.group(1), m.group(2).strip()
                    # A headset often shows only its model name, so ask PipeWire what it is.
                    _, details, _ = _run_text(["wpctl", "inspect", nid], timeout=3)
                    bluetooth = "bluez" in details.lower()
                    if not bluetooth and not any(b in name.lower() for b in ("bluez", "bluetooth", "airpods", "headset", "handsfree")):
                        chosen_id, chosen_name = nid, name
                        break
        if not chosen_id:
            return {"ok": False, "error": "No non-Bluetooth PipeWire audio source found"}
        rc2, _, err2 = _run_text(["wpctl", "set-default", chosen_id], timeout=5)
        return {"ok": rc2 == 0, "pinned_source_id": chosen_id, "pinned_source_name": chosen_name, "error": err2 or None}

    if action == "set_sink":
        sink_id = str(args.get("sink_id") or "")
        if not sink_id:
            return {"ok": False, "error": "sink_id required"}
        rc, _, err = _run_text(["wpctl", "set-default", sink_id], timeout=5)
        return {"ok": rc == 0, "sink_id": sink_id, "error": err or None}

    if action == "mute":
        val = str(args.get("mute_state") or "toggle")  # 1, 0, toggle
        rc, _, err = _run_text(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", val], timeout=5)
        return {"ok": rc == 0, "mute_state": val, "error": err or None}

    return {"ok": False, "error": f"Unknown action: {action}"}


def tool_scripts_list(args: Dict[str, Any]) -> Dict[str, Any]:
    local_bin = Path.home() / ".local" / "bin"
    bins = sorted(p.name for p in local_bin.iterdir()) if local_bin.is_dir() else []
    rc_s, svcs, _ = _run_text(["systemctl", "--user", "list-units", "--type=service", "--state=running", "--no-pager", "--plain"], timeout=5)
    rc_t, timers, _ = _run_text(["systemctl", "--user", "list-timers", "--no-pager", "--plain"], timeout=5)
    hypr_dir = Path.home() / ".config" / "hypr"
    hypr_files = sorted(p.name for p in hypr_dir.glob("*.conf")) if hypr_dir.is_dir() else []
    return {
        "local_bin": bins,
        "running_user_services": [l.split()[0] for l in svcs.splitlines() if l.strip().endswith(".service") or ".service " in l] if rc_s == 0 else [],
        "user_timers": timers.splitlines()[:30] if rc_t == 0 else [],
        "hypr_configs": hypr_files,
    }


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "omarchy_desktop_state",
        "description": "Inspect live Omarchy / Hyprland desktop state: monitors, active window, workspaces, RTX/GPU stats, RAM, battery, Btrfs disks, and PipeWire default audio.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "omarchy_window_manage",
        "description": "List or manage Hyprland windows (list, focus, move_monitor, move_workspace, togglefloating, fullscreen, close).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "focus", "move_monitor", "move_workspace", "togglefloating", "fullscreen", "close"]},
                "address": {"type": "string"},
                "app_class": {"type": "string"},
                "title": {"type": "string"},
                "monitor": {"type": "string"},
                "workspace": {"type": "string"},
            },
        },
    },
    {
        "name": "omarchy_notify",
        "description": "Send a non-activating Wayland/Mako HUD notification banner with optional speech.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "message": {"type": "string"},
                "urgency": {"type": "string", "enum": ["low", "normal", "critical"]},
                "timeout_ms": {"type": "integer"},
                "speak": {"type": "boolean"},
            },
            "required": ["message"],
        },
    },
    {
        "name": "omarchy_clipboard",
        "description": "Read or write the Wayland UTF-8 clipboard via wl-paste / wl-copy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "omarchy_search_files",
        "description": "Fast filename (fd) or content (rg) search across local directories.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "path": {"type": "string"},
                "mode": {"type": "string", "enum": ["filename", "content"]},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "omarchy_screenshot",
        "description": "Capture a headless PNG screenshot via grim (all displays, focused/named monitor, active_window, or region).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["all", "monitor", "active_window", "region"]},
                "monitor": {"type": "string"},
                "geometry": {"type": "string"},
                "output_path": {"type": "string"},
                "return_base64": {"type": "boolean"},
            },
        },
    },
    {
        "name": "omarchy_audio_guard",
        "description": "PipeWire & WirePlumber Bluetooth A2DP AudioGuard: status, lock_a2dp, pin_mic, set_sink, mute.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "lock_a2dp", "pin_mic", "set_sink", "mute"]},
                "sink_id": {"type": "string"},
                "mute_state": {"type": "string"},
            },
        },
    },
    {
        "name": "omarchy_scripts_list",
        "description": "List ~/.local/bin scripts, running systemd --user services & timers, and Hyprland config files.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

HANDLERS = {
    "omarchy_desktop_state": tool_desktop_state,
    "omarchy_window_manage": tool_window_manage,
    "omarchy_notify": tool_notify,
    "omarchy_clipboard": tool_clipboard,
    "omarchy_search_files": tool_search_files,
    "omarchy_screenshot": tool_screenshot,
    "omarchy_audio_guard": tool_audio_guard,
    "omarchy_scripts_list": tool_scripts_list,
}


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    fn = HANDLERS.get(name)
    if not fn:
        raise ValueError(f"Unknown tool: {name}")
    res = fn(args)
    return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}


def _read_exact(stream, length: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < length:
        part = stream.read(length - len(chunks))
        if not part:
            break
        chunks.extend(part)
    return bytes(chunks)


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def serve_stdio() -> None:
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if raw.lower().startswith(b"content-length:"):
                use_cl = True
                length = int(raw.split(b":", 1)[1].strip())
                while True:
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC request"}}, use_cl)
            continue
        method = msg.get("method")
        req_id = msg.get("id")
        if req_id is None:
            continue
        try:
            if method == "initialize":
                cp = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                proto = cp if cp in SUPPORTED_PROTOCOLS else "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "omarchy-bridge", "version": "1.0.0"},
                    "instructions": "Native Omarchy/Arch Linux Wayland, Hyprland, PipeWire, grim, wl-clipboard, and systemd telemetry & control.",
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    result = handle_tool(params.get("name", ""), params.get("arguments") or {})
                except Exception as exc:
                    result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


if __name__ == "__main__":
    serve_stdio()
