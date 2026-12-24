#!/usr/bin/env python3
"""
Command Deck — Comprehensive System, Custom Binaries, Desktop Apps, Shell Plugins,
Background Services & Antigravity Ecosystem Inventory Collector.

Pure Python 3.9+ stdlib, zero external dependencies, zero secret reads.
Works across Omarchy/Arch Linux, macOS, and Windows.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Rich human-readable metadata for known Sovereign / Fleet / Omarchy binaries & shims.
# Newly added scripts not in this map automatically inherit descriptions from their header docstrings/comments.
KNOWN_BINARIES: dict[str, dict[str, str]] = {
    # Browser / Chrome for Testing
    "chrome-testing": {
        "category": "Browser",
        "description": "Launch Chrome for Testing Canary with CDP :9223, WebMCP, 1Password NMH, and Native Dark Selector.",
        "runCmd": "chrome-testing",
    },
    "agent-chrome": {
        "category": "Browser",
        "description": "Alias for chrome-testing (primary browser for Antigravity interactive & authenticated web flows on CDP :9223).",
        "runCmd": "agent-chrome",
    },
    "agent_chrome": {
        "category": "Browser",
        "description": "Underscore alias for chrome-testing (CDP :9223).",
        "runCmd": "agent_chrome",
    },
    "chrome-tabs": {
        "category": "Browser",
        "description": "Fuzzy switch/search open Chrome for Testing tabs over CDP :9223.",
        "runCmd": "chrome-tabs",
        "hotkey": "SUPER + ALT + T",
    },
    "chrome-send-to-pixel": {
        "category": "Browser",
        "description": "Send the active Chrome for Testing tab URL directly to Pixel 10 Pro XL.",
        "runCmd": "chrome-send-to-pixel",
        "hotkey": "SUPER + SHIFT + P",
    },
    "chrome-testing-update": {
        "category": "Browser",
        "description": "Atomically download and stage the latest Chrome for Testing Canary release in /opt/chrome-for-testing.",
        "runCmd": "sudo /usr/local/bin/chrome-testing-update",
    },
    "chrome-testing-rollback": {
        "category": "Browser",
        "description": "Roll back Chrome for Testing Canary to the previous N-1 staged build.",
        "runCmd": "chrome-testing-rollback",
    },
    # Fleet / Omarchy / Sync
    "m-om": {
        "category": "Fleet & Sync",
        "description": "Dual-host Omarchy 4.6+ SSOT CLI: status, doctor --interop, parity, capture, apply, handoff, mullvad, upgrade-fleet.",
        "runCmd": "m-om doctor --interop",
    },
    "projects-sync": {
        "category": "Fleet & Sync",
        "description": "Sovereign Git hub & zero-mutation WIP mirror CLI (status, sync, reconcile, pickup, bootstrap, hydrate, data).",
        "runCmd": "projects-sync status",
    },
    "m-om-hex-sync": {
        "category": "Dictation & AI",
        "description": "Idempotent additive sync of canonical Hex dictation transforms, vocabulary, and modes.",
        "runCmd": "m-om-hex-sync",
    },
    "agent-pulse-state": {
        "category": "Fleet & Sync",
        "description": "Emit live fleet parity and agent status JSON for the m.agent-pulse Quickshell bar widget.",
        "runCmd": "agent-pulse-state",
    },
    "ai-run": {
        "category": "System",
        "description": "Run local AI or heavy benchmark workloads inside isolated background-ai.slice to protect compositor responsiveness.",
        "runCmd": "ai-run -- <command>",
    },
    "antigravity-update-check": {
        "category": "Fleet & Sync",
        "description": "Check for upstream Antigravity package updates and notify on new versions.",
        "runCmd": "antigravity-update-check",
    },
    "antigravity-upgrade-upstream": {
        "category": "Fleet & Sync",
        "description": "Upgrade Antigravity Desktop / CLI from upstream release channel.",
        "runCmd": "antigravity-upgrade-upstream",
    },
    "reboot-windows": {
        "category": "System",
        "description": "One-shot UEFI BootNext reboot into Windows 11 dual-boot (Legion only).",
        "runCmd": "reboot-windows",
    },
    "sovereign-ac-nosleep.sh": {
        "category": "System",
        "description": "Hold systemd sleep + lid-switch inhibitor on AC power or active Colab/Antigravity runs above 25% battery (--check).",
        "runCmd": "sovereign-ac-nosleep.sh --check",
    },
    "display-off": {
        "category": "System",
        "description": "Turn off Omarchy/Hyprland displays & keyboard backlight while keeping laptop awake (systemd-inhibit + ScreenSaver D-Bus, 15% unplugged battery floor, --lock, --all desk fanout, --wake, --status).",
        "runCmd": "display-off --status",
        "hotkey": "SUPER + CTRL + 0 / SUPER + CTRL + ALT + 0 / SUPER + SHIFT + CTRL + 0",
    },
    "sovereign-chaos-audit.py": {
        "category": "Fleet & Sync",
        "description": "Active chaos and resilience verification harness across Sovereign stack services.",
        "runCmd": "sovereign-chaos-audit.py",
    },
    "sovereign-overnight-fail-alert.py": {
        "category": "Fleet & Sync",
        "description": "OnFailure webhook notifier sending overnight timer failure alerts to Grok Bot.",
        "runCmd": "sovereign-overnight-fail-alert.py --help",
    },
    "sovereign-tick.py": {
        "category": "Fleet & Sync",
        "description": "15-minute unified Sovereign scheduler tick for background maintenance and health checks.",
        "runCmd": "sovereign-tick.py",
    },
    "mkinitcpio": {
        "category": "System",
        "description": "Omarchy wrapper around /usr/bin/mkinitcpio that warns and offers to run limine-mkinitcpio for UKI updates.",
        "runCmd": "sudo limine-mkinitcpio",
    },
    # Omni Live (supersedes legacy Sovereign Skydive)
    "omni": {
        "category": "Omni Live",
        "description": "Real-time Gemini 3.8 Live voice + desktop co-pilot with native Wayland/CDP control, dual-brain delegation, and remote peer RPC.",
        "runCmd": "omni --help",
    },
    "omni-toggle": {
        "category": "Omni Live",
        "description": "Start, stop, mute, sandbox, or focus Omni Studio inside Antigravity Command.",
        "runCmd": "omni-toggle",
        "hotkey": "SUPER + ALT + D",
    },
    "omni-notes": {
        "category": "Omni Live",
        "description": "Private OmniNotes CRUD, compacted (<15K tok) Gemini Neon XHigh self-audit, and Morning Review Queue CLI.",
        "runCmd": "omni-notes train --dry-run",
    },
    "omni-bench": {
        "category": "Omni Live",
        "description": "Isolated GTK4+Cairo Visual Target Arena for Omni regressions, precision, and self-play chaos monkey benchmarks.",
        "runCmd": "omni-bench --suite regressions --json",
    },
    "fleetkm": {
        "category": "Fleet & Sync",
        "description": "FleetKM virtual KVM switcher and seamless multi-host keyboard/mouse router across linux-x86-host and linux-arm-host.",
        "runCmd": "fleetkm status",
    },
    "fleetkmd": {
        "category": "Fleet & Sync",
        "description": "FleetKM low-latency input transport daemon coordinating cursor/keyboard edges over Tailscale LAN.",
        "runCmd": "systemctl --user status fleetkmd.service",
    },
    "claude-peer": {
        "category": "1Password & AI",
        "description": "Symmetric 1-hop Claude Code delegation bridge (worktree-isolated edits and independent code reviews).",
        "runCmd": "claude-peer --help",
    },
    "claude-gce-vm": {
        "category": "Cloud & Colab",
        "description": "Idle-guarded Spot GCE VM & local-science launcher for Claude Science remote compute.",
        "runCmd": "claude-gce-vm status",
    },
    "gpu-vram-guard": {
        "category": "System",
        "description": "Monitors RTX 5090 VRAM headroom and protects local GPU inference/compositor stability.",
        "runCmd": "gpu-vram-guard --status",
    },
    "bitflux-fuel-state": {
        "category": "Cloud & Colab",
        "description": "Emit live Tri-Ultra + Claude quota/fuel telemetry JSON for the m.bitflux-fuel Quickshell bar widget.",
        "runCmd": "bitflux-fuel-state",
    },
    # Legacy Sovereign Skydive (superseded by Omni Live)
    "sovereign-skydive": {
        "category": "Omni Live",
        "description": "Legacy alias superseded by `omni` (Gemini 3.8 Live voice + desktop co-pilot).",
        "runCmd": "omni --help",
        "deprecatedBy": "omni",
    },
    "sovereign-skydive-toggle": {
        "category": "Omni Live",
        "description": "Legacy alias superseded by `omni-toggle`.",
        "runCmd": "omni-toggle",
        "deprecatedBy": "omni-toggle",
    },
    "sovereign-skydive-bench": {
        "category": "Omni Live",
        "description": "Legacy alias superseded by `omni-bench`.",
        "runCmd": "omni-bench --suite regressions --json",
        "deprecatedBy": "omni-bench",
    },
    # Cloud / Bitflux / Colab / GCP
    "bitflux-colab": {
        "category": "Cloud & Colab",
        "description": "Tri-Ultra (U1/U2/U3) Google Colab GPU/CPU pool dispatcher with live CU balance and surplus routing.",
        "runCmd": "bitflux-colab status",
    },
    "colab": {
        "category": "Cloud & Colab",
        "description": "Google Colab CLI (uv tool) for managing remote Colab runtimes and terminal execution.",
        "runCmd": "colab --help",
    },
    "physproof-colab": {
        "category": "Cloud & Colab",
        "description": "Offload PhysProof Lean 4 builds, verification, and cache sync onto Tri-Ultra Colab runtimes.",
        "runCmd": "physproof-colab status",
    },
    "physproof-colab.py": {
        "category": "Cloud & Colab",
        "description": "Canonical Python implementation of physproof-colab (remote Lean 4 Colab builder).",
        "runCmd": "physproof-colab.py --help",
    },
    "overnight-cloud-gpu.py": {
        "category": "Cloud & Colab",
        "description": "Example Project overnight Colab L4 GPU inference and twin forecast runner.",
        "runCmd": "overnight-cloud-gpu.py --help",
    },
    "cloud-burn-guard.py": {
        "category": "Cloud & Colab",
        "description": "Audit Tri-Ultra Colab + GCP spend, reap orphan sessions, and emit morning burn summaries.",
        "runCmd": "cloud-burn-guard.py --help",
    },
    "ultra-switch.py": {
        "category": "Cloud & Colab",
        "description": "Inspect and switch active Tri-Ultra (U1/U2/U3) Google account quota slots.",
        "runCmd": "ultra-switch.py status",
    },
    "gcloud": {
        "category": "Cloud & Colab",
        "description": "Google Cloud SDK CLI for GCP projects, IAM, storage, and Vertex AI.",
        "runCmd": "gcloud config list",
    },
    "gsutil": {
        "category": "Cloud & Colab",
        "description": "Google Cloud Storage transfer CLI.",
        "runCmd": "gsutil version",
    },
    "bq": {
        "category": "Cloud & Colab",
        "description": "Google BigQuery CLI for querying cloud datasets and billing tables.",
        "runCmd": "bq ls",
    },
    # 1Password / AI / Messaging
    "op": {
        "category": "1Password & AI",
        "description": "Fail-closed headless 1Password Bot vault shim (injects SA token into child /usr/bin/op with read-through cache, zero pop-ups).",
        "runCmd": "op vault list",
    },
    "op-bot": {
        "category": "1Password & AI",
        "description": "Explicit alias for the headless 1Password Bot vault CLI shim.",
        "runCmd": "op-bot vault list",
    },
    "op-cached": {
        "category": "1Password & AI",
        "description": "Cached 1Password CLI wrapper for ultra-fast repeated vault/item reads.",
        "runCmd": "op-cached --help",
    },
    "grokbot": {
        "category": "1Password & AI",
        "description": "Grok Bot CLI (grokbotagent-cli) for webhook dispatch and bridge orchestration.",
        "runCmd": "grokbot --help",
    },
    "messagesd": {
        "category": "Messaging",
        "description": "Self-hosted 4-device SMS/MMS/RCS mesh Go daemon (libgm Active-Standby + local SQLite FTS5 mirror on :18793).",
        "runCmd": "systemctl --user status messagesd.service",
    },
    # Audio / Sonos Beam
    "beam-ctl": {
        "category": "Audio & Sonos",
        "description": "Control Sonos Beam Gen 2 hardware volume, EQ, Night Sound, Speech Enhancement, and BeamLink routing.",
        "runCmd": "beam-ctl status",
    },
    "beam-txd": {
        "category": "Audio & Sonos",
        "description": "Low-latency 24-bit PipeWire audio sender streaming desktop audio to Sonos Beam via homelab-host.",
        "runCmd": "systemctl --user status beam-txd.service",
    },
    "beam-volume-key": {
        "category": "Audio & Sonos",
        "description": "Smart hardware volume key router (drives Sonos Beam directly when default sink, else PipeWire).",
        "runCmd": "beam-volume-key status",
        "hotkey": "XF86AudioRaiseVolume / LowerVolume / Mute",
    },
    # Pixel Mesh
    "pixel-phone": {
        "category": "Pixel Mesh",
        "description": "CLI client for Pixel 10 Pro XL SovereignDeck (:1822) — battery, notifications, actions, and telemetry.",
        "runCmd": "pixel-phone status",
    },
    "pixel-adb-connect": {
        "category": "Pixel Mesh",
        "description": "Auto-heal and reconnect Wireless ADB to Pixel 10 Pro XL over LAN/Tailscale.",
        "runCmd": "pixel-adb-connect",
    },
    "pixel-airpods-handoff": {
        "category": "Pixel Mesh",
        "description": "One-shot AirPods Bluetooth handoff between workstation and Pixel 10 Pro XL.",
        "runCmd": "pixel-airpods-handoff",
    },
    "pixel-approve": {
        "category": "Pixel Mesh",
        "description": "Mobile push approval gate for privileged actions via Pixel SovereignDeck.",
        "runCmd": "pixel-approve --help",
    },
    "pixel-beam-file": {
        "category": "Pixel Mesh",
        "description": "Beam local files directly to Pixel 10 Pro XL over Tailscale/LAN.",
        "runCmd": "pixel-beam-file --help",
    },
    "pixel-flex-display": {
        "category": "Pixel Mesh",
        "description": "Launch scrcpy remote display / virtual secondary display session with Pixel 10 Pro XL.",
        "runCmd": "pixel-flex-display",
        "hotkey": "SUPER + ALT + P",
    },
    "pixel-notif-action": {
        "category": "Pixel Mesh",
        "description": "Trigger quick-reply or dismiss actions on mirrored Pixel notifications.",
        "runCmd": "pixel-notif-action --help",
    },
    "pixel-otp-paste": {
        "category": "Pixel Mesh",
        "description": "Fetch and type/paste the latest 2FA/OTP code received on Pixel.",
        "runCmd": "pixel-otp-paste",
        "hotkey": "SUPER + ALT + V",
    },
    "pixel-wan-audio": {
        "category": "Pixel Mesh",
        "description": "Stream audio between workstation and Pixel 10 Pro XL over Tailscale WAN.",
        "runCmd": "pixel-wan-audio --help",
    },
    "pixel-webcam": {
        "category": "Pixel Mesh",
        "description": "Use Pixel 10 Pro XL camera as a virtual Linux webcam feed.",
        "runCmd": "pixel-webcam",
    },
    "pixel_bar_bridge.py": {
        "category": "Pixel Mesh",
        "description": "Background SSE bridge feeding live Pixel status into the m.pixel Quickshell bar widget.",
        "runCmd": "systemctl --user status pixel-bar-bridge.service",
    },
    "pixel_clip_notif_sync.py": {
        "category": "Pixel Mesh",
        "description": "Background Wayland clipboard, Smart OTP, and actionable notification sync daemon for Pixel.",
        "runCmd": "systemctl --user status pixel-clip-notif-sync.service",
    },
    "desktop-telemetry-reporter": {
        "category": "Pixel Mesh",
        "description": "Reports workstation CPU/RAM/GPU/Hyprland/Tailscale telemetry every 60s to pixel-hubd.",
        "runCmd": "desktop-telemetry-reporter --once",
    },
    # Pixel Voice & Telephony (Mode 2 RTX 5090 + Bluetooth HFP-HF)
    "pixel-hfp-bridge": {
        "category": "Pixel Voice & Calls",
        "description": "Native PipeWire Bluetooth HFP-HF headset/car-kit call bridge for Pixel 10 Pro XL — dial, answer, carrier DTMF (AT+VTS), RejectSCO idle safety lock, and Hold-Music Sentinel (hold-wait --ivr ...).",
        "runCmd": "pixel-hfp-bridge status",
    },
    "pixel-call-intel": {
        "category": "Pixel Voice & Calls",
        "description": "First-ring caller context pre-brief (<5 ms parallel read across Life OS, Cortex, and Messages) and post-call Markdown receipt extractor (NATO/alphanumeric codes, appointments, follow-ups).",
        "runCmd": "pixel-call-intel prebrief --name \"\"",
    },
    "pixel-voice-enroll": {
        "category": "Pixel Voice & Calls",
        "description": "Record a guided 14 s local 24 kHz voice clip via PipeWire, audit RMS/clipping, train Mode 2 Qwen3-TTS-0.6B-Base zero-shot voice clone, hot-reload :18796, and audition playback.",
        "runCmd": "pixel-voice-enroll",
    },
    "pixel-voice-prewarm": {
        "category": "Pixel Voice & Calls",
        "description": "Predictive Mode 2 RTX 5090 voice worker pre-warmer (:18796 Hex/Parakeet STT + vLLM-Omni Qwen3-TTS-0.6B + Kokoro Turn-1 fallback) for imminent calendar calls or --force.",
        "runCmd": "pixel-voice-prewarm --force",
    },
}

AI_CLIS: list[tuple[str, str, str]] = [
    ("agy", "Antigravity CLI for headless agent prompts, status, and automation.", "agy --version"),
    ("pi", "Pi terminal coding agent supporting multiple model providers.", "pi --help"),
    ("grok", "Grok CLI for fast terminal queries and xAI orchestration.", "grok --help"),
    ("grokbot", "Grok Bot CLI bridge for webhooks, routines, and desktop dispatch.", "grokbot --help"),
    ("hex", "Local GPU voice dictation & screen-annotation CLI/daemon.", "hex status"),
    ("op", "Headless 1Password Bot vault CLI shim (zero Desktop pop-ups).", "op vault list"),
    ("gh", "GitHub CLI for PRs, issues, releases, and Actions.", "gh auth status"),
    ("tailscale", "Tailscale mesh VPN, Serve, Funnel, and exit-node CLI.", "tailscale status"),
    ("claude", "Claude Code CLI.", "claude --version"),
    ("codex", "OpenAI Codex CLI.", "codex --version"),
    ("opencode", "OpenCode terminal coding agent.", "opencode --version"),
    ("cloudflared", "Cloudflare Tunnel CLI.", "cloudflared --version"),
]


def _extract_script_description(path: Path) -> str:
    """Best-effort extract a concise 1-line description from a script's docstring or top comment."""
    try:
        with path.open("rb") as fh:
            raw = fh.read(2048)
        if b"\x00" in raw:
            return "Compiled native executable."
        text = raw.decode("utf-8", errors="ignore")
    except Exception:
        return ""
    lines = text.splitlines()
    # Try Python module docstring
    m = re.search(r'(?:"""|\'\'\')\s*([^\n]+)', text)
    if m:
        desc = m.group(1).strip()
        if desc and not desc.startswith("SPDX"):
            return desc[:160]
    # Try top comment lines after shebang
    for ln in lines[:12]:
        s = ln.strip()
        if not s or s.startswith("#!") or s.startswith("set -") or s.startswith("from __future__"):
            continue
        if s.startswith("#"):
            c = s.lstrip("#").strip()
            if len(c) >= 8 and not c.lower().startswith(("coding:", "eslint", "type:", "ruff")):
                return c[:160]
        else:
            break
    return ""


def _infer_category(name: str, target: str) -> str:
    low = f"{name} {target}".lower()
    if "omni" in low or "skydive" in low:
        return "Omni Live"
    if "pixel" in low or "adb" in low:
        return "Pixel Mesh"
    if "chrome" in low or "browser" in low:
        return "Browser"
    if "beam" in low or "sonos" in low or "audio" in low:
        return "Audio & Sonos"
    if "colab" in low or "bitflux" in low or "gcloud" in low or "cloud" in low or "ultra" in low or "gce" in low:
        return "Cloud & Colab"
    if "m-om" in low or "zima" in low or "sovereign" in low or "antigravity" in low or "fleetkm" in low:
        return "Fleet & Sync"
    if "op" == name or "op-" in low or "grok" in low or "hex" in low or "claude" in low:
        return "1Password & AI"
    if "message" in low:
        return "Messaging"
    return "System"


_KNOWN_ALIAS_PARENTS: dict[str, str] = {
    "agent-chrome": "chrome-testing",
    "agent_chrome": "chrome-testing",
    "op-bot": "op",
    "physproof-colab.py": "physproof-colab",
}


def collapse_binary_aliases(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Fold symlinks, wrapper aliases, and .py/.sh twins into canonical entries with `aliases: [...]`."""
    by_name = {b["name"]: b for b in items}
    by_resolved: dict[str, str] = {}
    for b in items:
        if not b.get("symlinkTarget"):
            try:
                by_resolved[str(Path(b["path"]).resolve())] = b["name"]
            except Exception:
                pass

    absorbed: set[str] = set()
    aliases_map: dict[str, list[str]] = {}

    for b in items:
        nm = b["name"]
        parent = ""
        if nm in _KNOWN_ALIAS_PARENTS and _KNOWN_ALIAS_PARENTS[nm] in by_name:
            parent = _KNOWN_ALIAS_PARENTS[nm]
        elif nm.endswith((".py", ".sh")) and nm.rsplit(".", 1)[0] in by_name:
            parent = nm.rsplit(".", 1)[0]
        elif b.get("symlinkTarget"):
            tgt_name = Path(b["symlinkTarget"]).name
            if tgt_name != nm and tgt_name in by_name:
                parent = tgt_name
            else:
                try:
                    res = str(Path(b["path"]).resolve())
                    cand = by_resolved.get(res, "")
                    if cand and cand != nm:
                        parent = cand
                except Exception:
                    pass

        if parent and parent != nm and parent not in absorbed:
            absorbed.add(nm)
            aliases_map.setdefault(parent, []).append(nm)

    out: list[dict[str, Any]] = []
    for b in items:
        if b["name"] in absorbed:
            continue
        rec = dict(b)
        als = sorted(set(aliases_map.get(b["name"], [])))
        if als:
            rec["aliases"] = als
        out.append(rec)
    out.sort(key=lambda x: (x["category"], x["name"].lower()))
    return out, len(absorbed)


def _discover_binding_hotkeys() -> dict[str, str]:
    """Map executable basenames referenced in bindings.lua exec targets to their live Hyprland chord."""
    mapping: dict[str, str] = {}
    try:
        import sys as _sys
        sdir = str(Path(__file__).resolve().parent)
        if sdir not in _sys.path:
            _sys.path.insert(0, sdir)
        import shortcuts_atlas as sa_mod  # noqa: E402
        parsed = sa_mod.parse_personal_bindings_lua()
        for b in parsed.get("binds") or []:
            cmd = str(b.get("command") or "")
            keys = str(b.get("keys") or "")
            if not cmd or not keys:
                continue
            for tok in re.findall(r"[A-Za-z0-9_.-]+", cmd):
                if len(tok) >= 3 and tok not in ("exec", "bash", "sh", "python3", "omarchy", "hyprctl", "dispatch"):
                    mapping.setdefault(tok.lower(), keys)
    except Exception:
        pass
    return mapping


def _is_program(p: Path) -> bool:
    if p.is_symlink():
        return True
    if os.name != "nt":
        return os.access(p, os.X_OK)
    # Windows calls every file executable, so go by extension or a #! line.
    exts = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").lower().split(";")
    if p.suffix.lower() in exts:
        return True
    with open(p, "rb") as fh:
        return fh.read(2) == b"#!"


def collect_custom_binaries(home: Path | None = None, extra_dirs: list[Path] | None = None) -> list[dict[str, Any]]:
    home = home or Path.home()
    dirs = extra_dirs if extra_dirs is not None else [home / ".local" / "bin", Path("/usr/local/bin")]
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for d in dirs:
        if not d.is_dir():
            continue
        scope = "user" if str(d).startswith(str(home)) else "system"
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
        except Exception:
            continue
        for p in entries:
            if p.name.startswith(".") or p.name == "__pycache__":
                continue
            try:
                if p.is_dir() and not p.is_symlink():
                    continue
                is_exec = _is_program(p)
                if not is_exec:
                    continue
            except Exception:
                continue
            key = f"{scope}:{p.name}"
            if key in seen:
                continue
            seen.add(key)
            target = ""
            if p.is_symlink():
                try:
                    target = os.readlink(p)
                except Exception:
                    target = ""
            meta = KNOWN_BINARIES.get(p.name, {})
            desc = meta.get("description") or _extract_script_description(p.resolve() if p.exists() else p)
            if not desc and target:
                desc = f"Symlink to {target}"
            if not desc:
                desc = f"Executable in {d}"
            rec_item: dict[str, Any] = {
                "id": f"bin:{scope}:{p.name}",
                "name": p.name,
                "scope": scope,
                "category": meta.get("category") or _infer_category(p.name, target),
                "description": desc,
                "path": str(p),
                "symlinkTarget": target,
                "runCmd": meta.get("runCmd") or p.name,
                "hotkey": meta.get("hotkey", ""),
            }
            if meta.get("deprecatedBy"):
                rec_item["deprecatedBy"] = meta["deprecatedBy"]
            items.append(rec_item)
    items.sort(key=lambda x: (x["category"], x["name"].lower()))
    return items


def _parse_desktop_file(fp: Path) -> dict[str, str] | None:
    try:
        text = fp.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return None
    in_main = False
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_main = (line == "[Desktop Entry]")
            continue
        if not in_main or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k not in fields:
            fields[k.strip()] = v.strip()
    if fields.get("Hidden", "").lower() == "true" or fields.get("NoDisplay", "").lower() == "true":
        return None
    if fields.get("Type") and fields.get("Type") != "Application":
        return None
    name = fields.get("Name")
    exec_cmd = fields.get("Exec")
    if not name or not exec_cmd:
        return None
    clean_exec = re.sub(r"\s+%[fFuUdDnNickvm]\b", "", exec_cmd).strip()
    cats = [c for c in fields.get("Categories", "").split(";") if c]
    return {
        "name": name,
        "description": fields.get("Comment") or fields.get("GenericName") or f"Desktop application ({fp.stem})",
        "category": cats[0] if cats else "Application",
        "runCmd": clean_exec,
        "desktopId": fp.name,
        "path": str(fp),
    }


def collect_desktop_apps(home: Path | None = None, app_dirs: list[Path] | None = None, opt_dirs: list[Path] | None = None) -> list[dict[str, Any]]:
    home = home or Path.home()
    dirs = app_dirs if app_dirs is not None else [
        home / ".local" / "share" / "applications",
        Path("/usr/share/applications"),
    ]
    by_id: dict[str, dict[str, Any]] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        scope = "user" if str(d).startswith(str(home)) else "system"
        try:
            files = sorted(d.glob("*.desktop"), key=lambda p: p.name.lower())
        except Exception:
            continue
        for fp in files:
            if fp.name in by_id:
                continue
            parsed = _parse_desktop_file(fp)
            if not parsed:
                continue
            parsed["id"] = f"app:{fp.stem}"
            parsed["scope"] = scope
            by_id[fp.name] = parsed

    # Also capture standalone /opt and ~/.local/opt bundles not already listed
    o_dirs = opt_dirs if opt_dirs is not None else [Path("/opt"), home / ".local" / "opt"]
    known_names = {v["name"].lower() for v in by_id.values()}
    for od in o_dirs:
        if not od.is_dir():
            continue
        scope = "user-opt" if str(od).startswith(str(home)) else "opt"
        try:
            children = sorted(od.iterdir(), key=lambda p: p.name.lower())
        except Exception:
            continue
        for child in children:
            if not child.is_dir() or child.name.startswith("."):
                continue
            if child.name.lower() in known_names or child.name.lower() in ("google",):
                continue
            by_id[f"opt:{child.name}"] = {
                "id": f"opt:{child.name}",
                "name": child.name,
                "scope": scope,
                "category": "Standalone Bundle",
                "description": f"Standalone installation under {child}",
                "runCmd": f"ls {child}",
                "desktopId": child.name,
                "path": str(child),
            }

    apps = list(by_id.values())
    apps.sort(key=lambda x: (0 if x["scope"] == "user" else 1, x["name"].lower()))
    return apps


def collect_shell_plugins(home: Path | None = None) -> list[dict[str, Any]]:
    home = home or Path.home()
    pdir = home / ".config" / "omarchy" / "plugins"
    if not pdir.is_dir():
        return []
    active_ids: set[str] = set()
    shell_json = home / ".config" / "omarchy" / "shell.json"
    if shell_json.is_file():
        try:
            sj = json.loads(shell_json.read_text(encoding="utf-8"))
            layout = (sj.get("bar") or {}).get("layout") or {}
            for section in layout.values():
                if isinstance(section, list):
                    for entry in section:
                        if isinstance(entry, dict) and entry.get("id"):
                            active_ids.add(str(entry["id"]))
        except Exception:
            pass
    out: list[dict[str, Any]] = []
    for d in sorted(pdir.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir():
            continue
        mf = d / "manifest.json"
        meta: dict[str, Any] = {}
        if mf.is_file():
            try:
                meta = json.loads(mf.read_text(encoding="utf-8"))
            except Exception:
                pass
        pid = str(meta.get("id") or d.name)
        out.append({
            "id": pid,
            "name": str(meta.get("name") or pid),
            "version": str(meta.get("version") or "1.0.0"),
            "description": str(meta.get("description") or "Custom Omarchy Quickshell plugin"),
            "activeInBar": pid in active_ids,
            "path": str(d),
            "runCmd": f"omarchy agent look plugin {pid}",
        })
    return out


def collect_ecosystem(home: Path | None = None) -> dict[str, Any]:
    home = home or Path.home()
    cfg_path = home / ".gemini" / "config" / "config.json"
    cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    plugins_cfg = cfg.get("plugins") or {}
    plugins_dir = home / ".gemini" / "config" / "plugins"
    plugins: list[dict[str, Any]] = []
    if plugins_dir.is_dir():
        for d in sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower()):
            if not d.is_dir():
                continue
            pj = d / ".claude-plugin" / "plugin.json"
            if not pj.is_file():
                pj = d / "plugin.json"
            meta: dict[str, Any] = {}
            if pj.is_file():
                try:
                    meta = json.loads(pj.read_text(encoding="utf-8"))
                except Exception:
                    pass
            pstate = plugins_cfg.get(d.name)
            enabled = True if not isinstance(pstate, dict) else (pstate.get("enabled") is not False)
            plugins.append({
                "name": d.name,
                "version": str(meta.get("version") or "?"),
                "enabled": enabled,
                "description": str(meta.get("description") or "")[:180],
                "path": str(d),
            })

    skills_dir = home / ".gemini" / "config" / "skills"
    standalone_skills: list[dict[str, str]] = []
    if skills_dir.is_dir():
        for d in sorted(skills_dir.iterdir(), key=lambda p: p.name.lower()):
            if d.is_dir() or d.is_symlink():
                standalone_skills.append({
                    "name": d.name,
                    "path": str(d),
                    "target": os.readlink(d) if d.is_symlink() else "",
                })

    sidecars_cfg = cfg.get("sidecars") or {}
    sidecars: list[dict[str, Any]] = []
    for sname, sdata in sorted(sidecars_cfg.items()):
        enabled = True if not isinstance(sdata, dict) else (sdata.get("enabled") is not False)
        sidecars.append({
            "name": sname,
            "enabled": enabled,
        })

    clis: list[dict[str, str]] = []
    for cname, cdesc, ccmd in AI_CLIS:
        resolved = shutil.which(cname)
        if resolved:
            clis.append({
                "name": cname,
                "path": resolved,
                "description": cdesc,
                "runCmd": ccmd,
            })

    return {
        "plugins": plugins,
        "standaloneSkills": standalone_skills,
        "sidecars": sidecars,
        "clis": clis,
    }


def _batch_systemctl_show(units: list[str]) -> dict[str, dict[str, str]]:
    """Run one batched `systemctl --user show` call (<25ms) for RSS/peak memory, exit status & next elapse."""
    if not units or platform.system().lower() != "linux" or not shutil.which("systemctl"):
        return {}
    props = "Id,ActiveState,SubState,Result,ExecMainStatus,MemoryCurrent,MemoryPeak,NextElapseUSecRealtime"
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "show", "--no-pager", f"--property={props}", *units[:80]],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if proc.returncode != 0:
            return {}
    except Exception:
        return {}
    out: dict[str, dict[str, str]] = {}
    cur: dict[str, str] = {}
    for ln in proc.stdout.splitlines():
        if not ln.strip():
            if cur.get("Id"):
                out[cur["Id"]] = cur
            cur = {}
            continue
        if "=" in ln:
            k, v = ln.split("=", 1)
            cur[k.strip()] = v.strip()
    if cur.get("Id"):
        out[cur["Id"]] = cur
    return out


def _bytes_to_mb(raw: str) -> float:
    if not raw or raw in ("[not set]", "infinity", "18446744073709551615"):
        return 0.0
    try:
        val = int(raw)
        if val <= 0 or val > 10**14:
            return 0.0
        return round(val / (1024 * 1024), 1)
    except ValueError:
        return 0.0


def collect_background_services_detailed() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect running + failed systemd --user services & timers, isolating transient app-*.scope into footnote."""
    if platform.system().lower() != "linux" or not shutil.which("systemctl"):
        return [], []
    out: list[dict[str, Any]] = []
    transient_scopes: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. Running + Failed user services
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "list-units", "--type=service", "--state=running,failed", "--no-pager", "--no-legend", "--plain"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split(None, 4)
                if len(parts) >= 5:
                    unit, _load, active, sub, desc = parts
                    if unit in seen:
                        continue
                    seen.add(unit)
                    state = "failed" if (active == "failed" or sub == "failed") else sub
                    rec = {
                        "id": f"svc:{unit}",
                        "name": unit,
                        "kind": "service",
                        "state": state,
                        "description": desc.strip(),
                        "runCmd": f"systemctl --user status {unit}",
                    }
                    if state == "failed" and unit.startswith("app-"):
                        transient_scopes.append(rec)
                    else:
                        out.append(rec)
    except Exception:
        pass

    # 2. Active + Failed user timers
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "list-units", "--type=timer", "--state=active,failed", "--no-pager", "--no-legend", "--plain"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split(None, 4)
                if len(parts) >= 5:
                    unit, _load, active, sub, desc = parts
                    if unit in seen:
                        continue
                    seen.add(unit)
                    state = "failed" if (active == "failed" or sub == "failed") else sub
                    out.append({
                        "id": f"tmr:{unit}",
                        "name": unit,
                        "kind": "timer",
                        "state": state,
                        "description": desc.strip(),
                        "runCmd": f"systemctl --user list-timers {unit}",
                    })
    except Exception:
        pass

    # 3. Transient failed desktop app-*.scope cgroups (isolated cleanly from Sovereign daemon alerts)
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "list-units", "--type=scope", "--state=failed", "--no-pager", "--no-legend", "--plain"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split(None, 4)
                if len(parts) >= 4:
                    unit = parts[0]
                    transient_scopes.append({
                        "id": f"scope:{unit}",
                        "name": unit,
                        "kind": "scope",
                        "state": "failed",
                        "description": parts[4].strip() if len(parts) >= 5 else "Transient application scope",
                    })
    except Exception:
        pass

    # Enrich via single batched systemctl show call
    show_map = _batch_systemctl_show([u["name"] for u in out])
    for item in out:
        props = show_map.get(item["name"]) or {}
        if props:
            item["result"] = props.get("Result") or ""
            raw_ex = props.get("ExecMainStatus") or ""
            if raw_ex.isdigit():
                item["execMainStatus"] = int(raw_ex)
            mem_cur = _bytes_to_mb(props.get("MemoryCurrent") or "")
            mem_pk = _bytes_to_mb(props.get("MemoryPeak") or "")
            if mem_cur > 0:
                item["memoryCurrentMb"] = mem_cur
            if mem_pk > 0:
                item["memoryPeakMb"] = mem_pk
            nxt = (props.get("NextElapseUSecRealtime") or "").strip()
            if nxt and nxt not in ("n/a", "0", "[not set]"):
                item["nextElapse"] = nxt

    # Sort failed units to the very top so they are never hidden
    out.sort(key=lambda x: (0 if x["state"] == "failed" else (1 if x["kind"] == "service" else 2), x["name"].lower()))
    return out, transient_scopes


def collect_background_services() -> list[dict[str, Any]]:
    """Collect running & failed user systemd services & timers on Linux (no-op on macOS/Windows)."""
    svcs, _ = collect_background_services_detailed()
    return svcs


def _advisor_job_path() -> Path:
    return Path.home() / ".config" / "command-deck" / "system-advisor-job.json"


def get_system_advisor_status() -> dict[str, Any]:
    try:
        import sys as _sys
        sdir = str(Path(__file__).resolve().parent)
        if sdir not in _sys.path:
            _sys.path.insert(0, sdir)
        import agy_worker  # noqa: E402
        return agy_worker.read_job(_advisor_job_path())
    except Exception:
        return {"status": "idle"}


def run_system_advisor_action(args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run 4 deterministic static probes + launch detached $0 Gemini Script & Service Optimizer."""
    a = args or {}
    action = str(a.get("action") or "run_advisor").strip().lower()
    if action == "advisor_status":
        return {"ok": True, "advisorJob": get_system_advisor_status(), "systemInventory": build_system_inventory()}

    import sys as _sys
    sdir = str(Path(__file__).resolve().parent)
    if sdir not in _sys.path:
        _sys.path.insert(0, sdir)
    import agy_worker  # noqa: E402

    inv = build_system_inventory()
    bins = inv.get("binaries") or []
    svcs = inv.get("services") or []
    failed_svcs = [s for s in svcs if s.get("state") == "failed"]

    # 4 deterministic static probes (PII-scrubbed)
    dup_aliases = [{"name": b["name"], "aliases": b["aliases"]} for b in bins if b.get("aliases")]
    deprecated = [{"name": b["name"], "replacedBy": b["deprecatedBy"]} for b in bins if b.get("deprecatedBy")]
    unbound_tools = [b["name"] for b in bins if b.get("scope") == "user" and not b.get("hotkey") and b.get("category") in ("Omni Live", "Browser", "Pixel Mesh", "Fleet & Sync")][:12]
    failed_journals: list[dict[str, Any]] = []
    for fs in failed_svcs[:4]:
        jtail = ""
        if shutil.which("journalctl"):
            try:
                p = subprocess.run(
                    ["journalctl", "--user", "-u", fs["name"], "-n", "12", "--no-pager", "-o", "short"],
                    capture_output=True, text=True, timeout=3,
                )
                jtail = agy_worker.scrub_pii((p.stdout or "")[-900:])
            except Exception:
                pass
        failed_journals.append({"unit": fs["name"], "execMainStatus": fs.get("execMainStatus"), "result": fs.get("result"), "journalTail": jtail})

    probe_payload = {
        "host": inv["summary"]["hostname"],
        "collapsedAliasCount": inv["summary"].get("collapsedAliasCount", 0),
        "duplicateAliases": dup_aliases[:15],
        "deprecatedScripts": deprecated,
        "unboundHighValueTools": unbound_tools,
        "failedUnits": failed_journals,
    }
    schema = {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string"},
                        "title": {"type": "string"},
                        "recommendation": {"type": "string"},
                    },
                    "required": ["kind", "title", "recommendation"],
                },
            },
        },
        "required": ["headline", "findings"],
    }
    prompt = (
        "You are an Omarchy Linux Sovereign Systems Engineer.\n"
        "Analyze the 4 deterministic probe outputs below (collapsed aliases, deprecated scripts, unbound tools, and failed systemd --user units).\n"
        "Return 2 to 5 crisp, concrete, non-destructive cleanup or repair recommendations as strict JSON matching the schema.\n\n"
        f"PROBES:\n{json.dumps(probe_payload, ensure_ascii=False)}"
    )
    job = agy_worker.start_job(
        "system-script-optimizer",
        prompt=prompt,
        schema=schema,
        job_path=_advisor_job_path(),
        model=str(a.get("model") or "gemini-helium-high"),
        effort="high",
        timeout_s=180,
        force=bool(a.get("force", False)),
    )
    inv["advisorJob"] = job
    return {"ok": bool(job.get("ok", True)), "advisorJob": job, "systemInventory": inv}


def build_system_inventory(home: Path | None = None, include_services: bool = True) -> dict[str, Any]:
    home = home or Path.home()
    raw_binaries = collect_custom_binaries(home=home)
    binaries, collapsed_aliases = collapse_binary_aliases(raw_binaries)

    # Join live bindings.lua exec hotkeys onto canonical binaries
    hk_map = _discover_binding_hotkeys()
    for b in binaries:
        if not b.get("hotkey"):
            cand_names = [b["name"].lower()] + [a.lower() for a in (b.get("aliases") or [])]
            for cn in cand_names:
                if cn in hk_map:
                    b["hotkey"] = hk_map[cn]
                    break

    apps = collect_desktop_apps(home=home)
    shell_plugins = collect_shell_plugins(home=home)
    ecosystem = collect_ecosystem(home=home)
    if include_services:
        services, transient_scopes = collect_background_services_detailed()
    else:
        services, transient_scopes = [], []

    failed_svcs = [s for s in services if s.get("state") == "failed"]
    failed_triage: list[dict[str, Any]] = []
    if failed_svcs:
        try:
            import sys as _sys
            sdir = str(Path(__file__).resolve().parent)
            if sdir not in _sys.path:
                _sys.path.insert(0, sdir)
            import systemd_triage as st_mod  # noqa: E402
            failed_triage = st_mod.triage_failed_units(failed_svcs)
        except Exception:
            failed_triage = []
    categories = sorted({b["category"] for b in binaries})
    summary = {
        "hostname": socket.gethostname(),
        "os": platform.system().lower(),
        "arch": platform.machine(),
        "binaryCount": len(binaries),
        "collapsedAliasCount": collapsed_aliases,
        "userBinaryCount": sum(1 for b in binaries if b["scope"] == "user"),
        "systemBinaryCount": sum(1 for b in binaries if b["scope"] == "system"),
        "appCount": len(apps),
        "shellPluginCount": len(shell_plugins),
        "activeBarPluginCount": sum(1 for p in shell_plugins if p.get("activeInBar")),
        "pluginCount": len(ecosystem["plugins"]),
        "enabledPluginCount": sum(1 for p in ecosystem["plugins"] if p.get("enabled")),
        "sidecarCount": len(ecosystem["sidecars"]),
        "aiCliCount": len(ecosystem["clis"]),
        "serviceCount": sum(1 for s in services if s["kind"] == "service"),
        "timerCount": sum(1 for s in services if s["kind"] == "timer"),
        "failedServiceCount": len(failed_svcs),
        "failedServiceNames": [s["name"] for s in failed_svcs],
        "transientFailedScopeCount": len(transient_scopes),
        "totalCount": len(binaries) + len(apps) + len(shell_plugins) + len(ecosystem["clis"]) + len(services),
        "binaryCategories": categories,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return {
        "summary": summary,
        "binaries": binaries,
        "apps": apps,
        "shellPlugins": shell_plugins,
        "ecosystem": ecosystem,
        "services": services,
        "failedTriage": failed_triage,
        "transientFailedScopes": transient_scopes,
        "advisorJob": get_system_advisor_status(),
    }


def search_system_inventory(inv: dict[str, Any], query: str, kind: str = "all", limit: int = 25) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    tokens = [t for t in re.split(r"[^a-z0-9_-]+", q) if len(t) >= 2]
    if not tokens and not q:
        return []

    def score(primary: str, secondary: str) -> int:
        p = primary.lower()
        s = secondary.lower()
        sc = 0
        if q and q in p:
            sc += 30
        for tok in tokens:
            if tok in p:
                sc += 14
            elif tok in s:
                sc += 6
        return sc

    hits: list[tuple[int, dict[str, Any]]] = []
    if kind in ("all", "binaries"):
        for b in inv.get("binaries") or []:
            sc = score(f"{b['name']} {b['category']}", f"{b['description']} {b.get('runCmd','')} {b.get('hotkey','')}")
            if sc > 0:
                hits.append((sc, {"kind": "binary", **b}))
    if kind in ("all", "apps"):
        for a in inv.get("apps") or []:
            sc = score(f"{a['name']} {a['category']}", f"{a['description']} {a.get('runCmd','')}")
            if sc > 0:
                hits.append((sc, {"kind": "app", **a}))
    if kind in ("all", "shell"):
        for p in inv.get("shellPlugins") or []:
            sc = score(f"{p['id']} {p['name']}", p["description"])
            if sc > 0:
                hits.append((sc, {"kind": "shell_plugin", **p}))
    if kind in ("all", "ecosystem"):
        for c in (inv.get("ecosystem") or {}).get("clis") or []:
            sc = score(c["name"], f"{c['description']} {c['path']}")
            if sc > 0:
                hits.append((sc, {"kind": "ai_cli", **c}))
    if kind in ("all", "services"):
        for sv in inv.get("services") or []:
            sc = score(sv["name"], f"{sv['kind']} {sv['description']}")
            if sc > 0:
                hits.append((sc, {"kind": sv["kind"], **sv}))

    hits.sort(key=lambda x: (-x[0], x[1].get("name", "").lower()))
    return [h[1] for h in hits[:limit]]


if __name__ == "__main__":
    data = build_system_inventory()
    print(json.dumps(data["summary"], indent=2))
