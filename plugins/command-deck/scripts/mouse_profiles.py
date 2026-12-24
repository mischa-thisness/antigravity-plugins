#!/usr/bin/env python3
"""
Per-App Mouse Keys Matrix (`mouse_profiles.py`) for Command Deck v3.0 & Hyprland 0.57.2.

Manages `~/.config/command-deck/mouse_profiles.json` (0600) with a strict 5-primitive
allowlist (zero arbitrary shell injection from JSON), 7 canonical app profiles
(Media/YouTube, Antigravity, Claude, Chrome/Web, Terminal, Code/Editor, Global Default),
destructive-override warnings, and <2ms live reload via
`hyprctl dispatch 'o.command_deck.reload_mouse_profiles'`.

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import deck_files

DATA_DIR = Path(os.environ.get("COMMAND_DECK_DATA_DIR", os.path.expanduser("~/.config/command-deck")))
MOUSE_PROFILES_FILE = DATA_DIR / "mouse_profiles.json"

ALLOWED_ACTION_KINDS = frozenset({
    "native",
    "inherit",
    "key",
    "voice_toggle",
    "send_and_clear_voice",
    "dispatcher",
    "preset_cmd",
})

ALLOWED_PRESET_CMDS = frozenset({
    "claude-quote",
    "chrome-tabs",
    "chrome-send-to-pixel",
    "m-om-media-key-play",
    "m-om-media-key-prev",
    "m-om-media-key-next",
    "beam-volume-up",
    "beam-volume-down",
    "beam-volume-mute",
    "omni-toggle",
    "omarchy-screenshot",
})

ALLOWED_DISPATCHERS = frozenset({
    "workspace e-1",
    "workspace e+1",
    "killactive",
    "togglefloating",
    "fullscreen 1",
    "togglespecialworkspace warmboot",
})

ALLOWED_MODS_TOKENS = frozenset({"SHIFT", "CTRL", "ALT", "SUPER"})
ALLOWED_MOUSE_TOKENS = frozenset({
    "mouse:274",
    "mouse:275",
    "mouse:276",
    "mouse_left",
    "mouse_right",
    "mouse_up",
    "mouse_down",
})
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,28}$")

# Evaluated top-to-bottom so YouTube tabs in Chrome match media_youtube before chrome_web
PROFILE_ORDER = [
    "media_youtube",
    "antigravity",
    "claude",
    "chrome_web",
    "terminal",
    "code_editor",
    "global_default",
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_mouse_profiles() -> Dict[str, Any]:
    return {
        "schemaVersion": 1,
        "updatedAt": _utc_now_iso(),
        "activePreset": "ergonomic-v1",
        "respectFleetKm": True,
        "profileOrder": list(PROFILE_ORDER),
        "profiles": {
            "media_youtube": {
                "label": "Media / YouTube",
                "match": {
                    "classes": ["mpv", "tim.ytmusic", "omaview", "vlc"],
                    "chromeTitleSubstrings": ["youtube", "picture in picture"],
                },
                "voiceHoldTap": {"kind": "preset_cmd", "preset": "omarchy-dictation", "label": "Hex PTT"},
                "bindings": {
                    "mouse:274": {"kind": "preset_cmd", "preset": "m-om-media-key-play", "label": "Play / Pause"},
                    "mouse:275": {"kind": "key", "mods": "", "key": "Left", "label": "Seek -5s / Prev"},
                    "mouse:276": {"kind": "key", "mods": "", "key": "Right", "label": "Seek +5s / Next"},
                    "SHIFT + mouse:275": {"kind": "preset_cmd", "preset": "m-om-media-key-prev", "label": "Previous Track"},
                    "SHIFT + mouse:276": {"kind": "preset_cmd", "preset": "m-om-media-key-next", "label": "Next Track"},
                    "CTRL + mouse:275": {"kind": "preset_cmd", "preset": "beam-volume-down", "label": "Beam Vol Down"},
                    "CTRL + mouse:276": {"kind": "preset_cmd", "preset": "beam-volume-up", "label": "Beam Vol Up"},
                },
            },
            "antigravity": {
                "label": "Antigravity",
                "match": {"classes": ["antigravity", "antigravity-app", "org.omarchy.agy"]},
                "voiceHoldTap": {"kind": "key", "mods": "CTRL", "key": "M", "duckAudio": True, "thresholdMs": 350, "label": "Smart 350ms Ctrl+M"},
                "bindings": {
                    "mouse:274": {"kind": "key", "mods": "CTRL", "key": "L", "label": "Quote / Focus Composer"},
                    "mouse:275": {"kind": "voice_toggle", "mods": "CTRL", "key": "M", "label": "Voice Toggle + Duck"},
                    "mouse:276": {"kind": "send_and_clear_voice", "mods": "", "key": "Return", "label": "Send + Clear Voice"},
                    "SHIFT + mouse:275": {"kind": "key", "mods": "CTRL SHIFT", "key": "B", "label": "Toggle Side Panel"},
                    "SHIFT + mouse:276": {"kind": "key", "mods": "CTRL ALT", "key": "O", "label": "Toggle Overview"},
                    "CTRL + mouse:275": {"kind": "key", "mods": "ALT", "key": "Down", "label": "Prev Chat"},
                    "CTRL + mouse:276": {"kind": "key", "mods": "ALT", "key": "Up", "label": "Next Chat"},
                },
            },
            "claude": {
                "label": "Claude",
                "match": {"classes": ["com.anthropic.claude", "org.omarchy.claude"]},
                "voiceHoldTap": {"kind": "key", "mods": "CTRL", "key": "D", "duckAudio": True, "thresholdMs": 350, "label": "Smart 350ms Ctrl+D"},
                "bindings": {
                    "mouse:274": {"kind": "preset_cmd", "preset": "claude-quote", "label": "Claude Quote"},
                    "mouse:275": {"kind": "voice_toggle", "mods": "CTRL", "key": "D", "label": "Voice Toggle + Duck"},
                    "mouse:276": {"kind": "send_and_clear_voice", "mods": "", "key": "Return", "label": "Send + Clear Voice"},
                    "SHIFT + mouse:275": {"kind": "key", "mods": "", "key": "F6", "label": "Cycle Pane"},
                    "SHIFT + mouse:276": {"kind": "key", "mods": "CTRL", "key": "N", "label": "New Chat"},
                    "CTRL + mouse:275": {"kind": "key", "mods": "CTRL", "key": "Tab", "label": "Next Tab"},
                    "CTRL + mouse:276": {"kind": "key", "mods": "CTRL SHIFT", "key": "Tab", "label": "Prev Tab"},
                },
            },
            "chrome_web": {
                "label": "Chrome / Web",
                "match": {"classes": ["chrome-testing", "google-chrome", "chromium"], "classPrefixes": ["chrome-"]},
                "voiceHoldTap": {"kind": "preset_cmd", "preset": "omarchy-dictation", "label": "Hex PTT"},
                "bindings": {
                    "mouse:274": {"kind": "native", "label": "Native (Open/Close Tab)"},
                    "mouse:275": {"kind": "native", "label": "Native History Back"},
                    "mouse:276": {"kind": "native", "label": "Native History Fwd"},
                    "SHIFT + mouse:275": {"kind": "key", "mods": "CTRL SHIFT", "key": "Tab", "label": "Prev Tab"},
                    "SHIFT + mouse:276": {"kind": "key", "mods": "CTRL", "key": "Tab", "label": "Next Tab"},
                    "CTRL + mouse:275": {"kind": "key", "mods": "CTRL", "key": "W", "label": "Close Tab"},
                    "CTRL + mouse:276": {"kind": "key", "mods": "CTRL SHIFT", "key": "T", "label": "Reopen Closed Tab"},
                    "SUPER + mouse:275": {"kind": "preset_cmd", "preset": "chrome-tabs", "label": "Chrome Tabs Picker"},
                    "SUPER + mouse:276": {"kind": "preset_cmd", "preset": "chrome-send-to-pixel", "label": "Send Tab to Pixel"},
                },
            },
            "terminal": {
                "label": "Terminal",
                "match": {"classes": ["com.mitchellh.ghostty", "ghostty", "foot", "alacritty", "kitty", "omarchy-terminal"]},
                "voiceHoldTap": {"kind": "preset_cmd", "preset": "omarchy-dictation", "label": "Hex PTT"},
                "bindings": {
                    "mouse:274": {"kind": "native", "label": "Native Primary Paste"},
                    "mouse:275": {"kind": "key", "mods": "CTRL SHIFT", "key": "C", "label": "Copy"},
                    "mouse:276": {"kind": "key", "mods": "CTRL SHIFT", "key": "V", "label": "Paste"},
                    "SHIFT + mouse:275": {"kind": "key", "mods": "SHIFT", "key": "Prior", "label": "Scroll Page Up"},
                    "SHIFT + mouse:276": {"kind": "key", "mods": "SHIFT", "key": "Next", "label": "Scroll Page Down"},
                    "CTRL + mouse:275": {"kind": "key", "mods": "CTRL", "key": "C", "label": "Interrupt (Ctrl+C)"},
                    "CTRL + mouse:276": {"kind": "key", "mods": "CTRL", "key": "L", "label": "Clear Screen"},
                },
            },
            "code_editor": {
                "label": "Code / Editor",
                "match": {"classes": ["code", "code-url-handler", "dev.zed.zed", "neovide", "omawrite", "plain"]},
                "voiceHoldTap": {"kind": "preset_cmd", "preset": "omarchy-dictation", "label": "Hex PTT"},
                "bindings": {
                    "mouse:274": {"kind": "native", "label": "Native Multi-Cursor/Paste"},
                    "mouse:275": {"kind": "key", "mods": "ALT", "key": "Left", "label": "Navigate Back"},
                    "mouse:276": {"kind": "key", "mods": "ALT", "key": "Right", "label": "Navigate Forward"},
                    "SHIFT + mouse:275": {"kind": "key", "mods": "CTRL", "key": "P", "label": "Quick Open"},
                    "SHIFT + mouse:276": {"kind": "key", "mods": "CTRL SHIFT", "key": "P", "label": "Command Palette"},
                    "CTRL + mouse:275": {"kind": "key", "mods": "CTRL", "key": "B", "label": "Toggle Sidebar"},
                    "CTRL + mouse:276": {"kind": "key", "mods": "CTRL", "key": "J", "label": "Toggle Panel"},
                },
            },
            "global_default": {
                "label": "Global Default",
                "match": {"classes": []},
                "voiceHoldTap": {"kind": "preset_cmd", "preset": "omarchy-dictation", "label": "Hex PTT"},
                "bindings": {
                    "mouse:274": {"kind": "native", "label": "Native Middle Click"},
                    "mouse:275": {"kind": "native", "label": "Native Back"},
                    "mouse:276": {"kind": "native", "label": "Native Forward"},
                    "SUPER + mouse:275": {"kind": "dispatcher", "dispatcher": "workspace e-1", "label": "Prev Workspace"},
                    "SUPER + mouse:276": {"kind": "dispatcher", "dispatcher": "workspace e+1", "label": "Next Workspace"},
                },
            },
        },
    }


def validate_slot_key(slot_key: str) -> str:
    """Validate and canonicalize a mouse slot key like 'SHIFT + mouse:275' or 'mouse:274'."""
    raw = str(slot_key or "").strip()
    if not raw:
        raise ValueError("slot_key is required")
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Invalid slot_key: {slot_key}")
    token = parts[-1].lower()
    if token not in ALLOWED_MOUSE_TOKENS:
        raise ValueError(f"Unsupported mouse token '{token}' (allowed: {sorted(ALLOWED_MOUSE_TOKENS)})")
    mods: List[str] = []
    for m in parts[:-1]:
        mu = m.upper()
        if mu not in ALLOWED_MODS_TOKENS:
            raise ValueError(f"Unsupported modifier '{m}' in slot_key '{slot_key}'")
        if mu not in mods:
            mods.append(mu)
    # Bare wheel up/down must stay native so normal scrolling is never hijacked
    if token in ("mouse_up", "mouse_down") and not mods:
        raise ValueError("Bare mouse_up/mouse_down cannot be overridden; add a modifier (Ctrl/Alt/Super/Shift).")
    return (" + ".join(mods) + " + " + token) if mods else token


def validate_action_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Strictly validate a mouse binding action spec against the 5 allowlisted primitives (zero raw shell)."""
    if not isinstance(spec, dict):
        raise ValueError("action_spec must be an object")
    kind = str(spec.get("kind") or "native").strip().lower()
    if kind not in ALLOWED_ACTION_KINDS:
        raise ValueError(f"Disallowed action kind '{kind}' (allowed: {sorted(ALLOWED_ACTION_KINDS)})")
    # Reject any legacy shell/cmd escape hatches explicitly
    for forbidden in ("shell", "cmd", "exec", "command", "bash", "sh"):
        if forbidden in spec:
            raise ValueError(f"Forbidden raw execution key '{forbidden}' in action_spec (use allowlisted preset_cmd)")

    label = str(spec.get("label") or "").strip()[:64]
    if kind in ("native", "inherit"):
        return {"kind": kind, "label": label or ("Native" if kind == "native" else "Inherit Global")}

    if kind in ("key", "voice_toggle", "send_and_clear_voice"):
        key = str(spec.get("key") or "").strip()
        if not key or not _SAFE_KEY_RE.match(key):
            raise ValueError(f"Invalid key token: '{key}'")
        raw_mods = str(spec.get("mods") or "").strip().upper()
        mod_tokens = [m for m in re.split(r"[\s+]+", raw_mods) if m]
        for mt in mod_tokens:
            if mt not in ALLOWED_MODS_TOKENS:
                raise ValueError(f"Invalid modifier '{mt}' in action_spec.mods")
        clean_mods = " ".join(mod_tokens)
        return {
            "kind": kind,
            "mods": clean_mods,
            "key": key,
            "label": label or (f"{clean_mods}+{key}" if clean_mods else key),
        }

    if kind == "preset_cmd":
        preset = str(spec.get("preset") or "").strip()
        if preset not in ALLOWED_PRESET_CMDS:
            raise ValueError(f"Disallowed preset_cmd '{preset}' (allowed: {sorted(ALLOWED_PRESET_CMDS)})")
        return {"kind": "preset_cmd", "preset": preset, "label": label or preset}

    if kind == "dispatcher":
        disp = str(spec.get("dispatcher") or "").strip()
        if disp not in ALLOWED_DISPATCHERS:
            raise ValueError(f"Disallowed dispatcher '{disp}' (allowed: {sorted(ALLOWED_DISPATCHERS)})")
        return {"kind": "dispatcher", "dispatcher": disp, "label": label or disp}

    raise ValueError(f"Unsupported action kind: {kind}")


def destructive_override_warning(profile: str, slot_key: str, spec: Dict[str, Any]) -> str:
    if spec.get("kind") in ("native", "inherit"):
        return ""
    if slot_key == "mouse:274" and profile in ("chrome_web", "terminal", "code_editor"):
        return f"Overriding bare mouse:274 in {profile} swallows native middle-click (tab close / PRIMARY paste)."
    if slot_key in ("mouse:275", "mouse:276") and profile == "chrome_web":
        return "Overriding bare mouse:275/276 in chrome_web replaces browser Back/Forward navigation."
    return ""


def load_mouse_profiles(path: Path = MOUSE_PROFILES_FILE) -> Dict[str, Any]:
    defaults = default_mouse_profiles()
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, dict) or not isinstance(raw.get("profiles"), dict):
            return defaults
        # Merge defaults so any newly added profile is always present
        merged = dict(defaults)
        merged.update({k: v for k, v in raw.items() if k != "profiles"})
        prof_map = dict(defaults["profiles"])
        for k, v in raw["profiles"].items():
            if isinstance(v, dict):
                prof_map[k] = v
        merged["profiles"] = prof_map
        return merged
    except ValueError:
        deck_files.set_aside_unreadable(path)
        return defaults
    except Exception:
        return defaults


def save_mouse_profiles(data: Dict[str, Any], path: Path = MOUSE_PROFILES_FILE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data["updatedAt"] = _utc_now_iso()
    tmp = path.with_suffix(".json.tmp")
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if os.name == "nt":
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    else:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    return path


def reload_hyprland_mouse_matrix() -> Dict[str, Any]:
    """Trigger <2ms live IPC reload via `hyprctl dispatch 'o.command_deck.reload_mouse_profiles'`."""
    if platform.system().lower() != "linux" or not shutil.which("hyprctl"):
        return {"ok": False, "skipped": True, "reloadMs": 0.0}
    env = dict(os.environ)
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        rt = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "hypr"
        if rt.is_dir():
            sigs = sorted(rt.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
            if sigs:
                env["HYPRLAND_INSTANCE_SIGNATURE"] = sigs[0].name
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            ["hyprctl", "dispatch", "o.command_deck.reload_mouse_profiles"],
            capture_output=True, text=True, timeout=2.0, env=env,
        )
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return {"ok": proc.returncode == 0, "reloadMs": ms, "stdout": proc.stdout.strip()}
    except Exception as exc:
        return {"ok": False, "reloadMs": round((time.perf_counter() - t0) * 1000, 2), "error": str(exc)}


def update_mouse_binding(
    app_profile: str,
    slot_key: str,
    action_spec: Dict[str, Any],
    *,
    path: Path = MOUSE_PROFILES_FILE,
    reload_live: bool = True,
) -> Dict[str, Any]:
    prof = str(app_profile or "").strip().lower()
    data = load_mouse_profiles(path=path)
    if prof not in data["profiles"]:
        raise ValueError(f"Unknown app_profile: {prof}")
    clean_slot = validate_slot_key(slot_key)
    clean_spec = validate_action_spec(action_spec)
    warning = destructive_override_warning(prof, clean_slot, clean_spec)

    bindings = data["profiles"][prof].setdefault("bindings", {})
    if clean_spec["kind"] == "inherit":
        bindings.pop(clean_slot, None)
    else:
        bindings[clean_slot] = clean_spec
    save_mouse_profiles(data, path=path)
    reload_res = reload_hyprland_mouse_matrix() if reload_live else {"ok": True, "skipped": True, "reloadMs": 0.0}
    return {
        "ok": True,
        "appProfile": prof,
        "slotKey": clean_slot,
        "actionSpec": clean_spec,
        "warning": warning,
        "reload": reload_res,
        "reloadMs": reload_res.get("reloadMs", 0.0),
        "mouseProfiles": data,
    }


def ensure_profiles_file(path: Path = MOUSE_PROFILES_FILE) -> Path:
    if not path.is_file():
        save_mouse_profiles(default_mouse_profiles(), path=path)
    return path
