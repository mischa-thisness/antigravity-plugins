#!/usr/bin/env python3
"""
Android / Pixel Sovereign Bridge MCP Server (Antigravity 2.0).
Pure Python 3.9+ stdlib. Orchestrates:
  - Tier 0 (Deterministic Zero-UI): Tasker HTTP (:1821), Termux sshd (:8022) + Termux:API, adb shell
  - Tier 1 (Fast UI Tree): Mobilerun Portal APK (ContentProvider / HTTP :8080 / WS :8081) + Google android-cli v1.1
  - Tier 2 (Visual & Mirroring): android screen capture --annotate / resolve + scrcpy AV1/H.265/H.264 (OpenGL on macOS, native D3D11/NVDEC on Windows)
  - Audio & Network: Bluetooth audio handoff + ADB transport switching + JSONL audit log
"""
import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SERVER_VERSION = "1.1.0"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
_UNREACHABLE_ERRNOS = {getattr(errno, n) for n in ("ECONNREFUSED", "EHOSTUNREACH", "ENETUNREACH", "WSAECONNREFUSED") if hasattr(errno, n)}


def _resolve_bin(name: str, mac_path: str, win_candidates: List[str]) -> str:
    if IS_WINDOWS:
        for cand in win_candidates:
            if cand and Path(cand).exists():
                return cand
        return shutil.which(name) or shutil.which(f"{name}.exe") or f"{name}.exe"
    if mac_path and Path(mac_path).exists():
        return mac_path
    return shutil.which(name) or mac_path


_LOCAL_APP_DATA = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
_WINGET_LINKS = str(Path(_LOCAL_APP_DATA) / "Microsoft" / "WinGet" / "Links")
_WINGET_PKGS = Path(_LOCAL_APP_DATA) / "Microsoft" / "WinGet" / "Packages"
_ANDROID_SDK_PT = str(Path(_LOCAL_APP_DATA) / "Android" / "Sdk" / "platform-tools")


def _glob_winget(pattern: str) -> str:
    if IS_WINDOWS and _WINGET_PKGS.exists():
        for hit in _WINGET_PKGS.glob(pattern):
            if hit.is_file():
                return str(hit)
    return ""


ADB = _resolve_bin(
    "adb",
    "/opt/homebrew/bin/adb",
    [
        str(Path(_WINGET_LINKS) / "adb.exe"),
        _glob_winget("Google.PlatformTools*/platform-tools/adb.exe"),
        str(Path(_ANDROID_SDK_PT) / "adb.exe"),
    ],
)
SCRCPY = _resolve_bin(
    "scrcpy",
    "/opt/homebrew/bin/scrcpy",
    [
        str(Path(_WINGET_LINKS) / "scrcpy.exe"),
        _glob_winget("Genymobile.scrcpy*/scrcpy*/scrcpy.exe"),
    ],
)
ANDROID_CLI = _resolve_bin(
    "android",
    str(Path.home() / ".local/bin/android"),
    [str(Path.home() / ".local/bin/android.exe")],
)
BLUEUTIL = "/opt/homebrew/bin/blueutil"
SWITCH_AUDIO = "/opt/homebrew/bin/SwitchAudioSource"
LOCALSEND_CLI = _resolve_bin(
    "localsend-cli",
    "/opt/homebrew/bin/localsend-cli",
    [
        str(Path(_WINGET_LINKS) / "localsend-cli.exe"),
        str(Path(_WINGET_LINKS) / "localsend.exe"),
        str(Path.home() / ".local" / "bin" / "localsend-cli.exe"),
        str(Path(_LOCAL_APP_DATA) / "Programs" / "LocalSend" / "localsend-cli.exe"),
    ],
)
TAILSCALE = _resolve_bin(
    "tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    [r"C:\Program Files\Tailscale\tailscale.exe"],
)
SSH_BIN = _resolve_bin("ssh", "/usr/bin/ssh", [r"C:\Windows\System32\OpenSSH\ssh.exe"])

CONFIG_DIR = Path.home() / ".config/pixel-bridge"
CONFIG_PATH = CONFIG_DIR / "config.json"
SECRETS_PATH = CONFIG_DIR / "secrets.json"
AUDIT_PATH = Path.home() / ".local/state/pixel-bridge/audit.jsonl"

DEFAULT_CONFIG: Dict[str, Any] = {
    "usb_serial": "",
    "tailscale_ip": "",
    "lan_ip": "",
    "adb_port": 5555,
    "tasker_port": 1821,
    "portal_http_port": 8080,
    "portal_ws_port": 8081,
    "termux_ssh_port": 8022,
    "termux_user": "",
    "mac_peer": "",
    "airpods_mac": "",
    "airpods_name": "AirPods Pro",
    "studio_mic_name": "MacBook Pro Microphone",
    "default_scrcpy_codec": "av1" if IS_WINDOWS else "h264",
    # False (default): ADB reads notifications without --noredact and one-time codes in any notification
    # text are masked before they reach the agent. True returns raw content, OTPs included.
    "unredacted_notifications": False,
    # Tasker HTTP is plain HTTP with a bearer token: it only goes to tailscale_ip unless this is true.
    "allow_plaintext_lan": False,
    # Optional known_hosts file for the Termux sshd key (default: ~/.ssh/known_hosts). Unknown keys are refused.
    "termux_known_hosts": "",
}

_AUDIT_EXACT_REDACT_KEYS = {"text", "body", "message", "payload"}
_AUDIT_SUBSTR_REDACT_KEYS = ("token", "pass", "secret", "auth", "cookie", "credential")
# Commands (pixel_adb_shell, pixel_termux_exec) are kept in the forensic trail as a short head plus a
# SHA-256 of the full text, with credential-looking values masked; message bodies stay fully redacted.
_AUDIT_COMMAND_KEYS = {"command", "cmd", "shell_command"}
_AUDIT_COMMAND_HEAD = 120
_AUDIT_CRED_RE = re.compile(
    r"(?i)((?:bearer|basic)\s+|(?:token|password|passwd|pwd|secret|api[_-]?key|auth)[=:]\s*)\S+"
)


def _audit_command(value: Any) -> str:
    text = str(value)
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]
    head = _AUDIT_CRED_RE.sub(lambda m: m.group(1) + "<redacted>", text[:_AUDIT_COMMAND_HEAD])
    more = "..." if len(text) > _AUDIT_COMMAND_HEAD else ""
    return f"{head}{more} [sha256:{digest} len:{len(text)}]"


def _redact_audit_value(value: Any) -> Any:
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for k, v in value.items():
            kl = str(k).lower()
            if kl in _AUDIT_COMMAND_KEYS and isinstance(v, (str, int, float)):
                out[k] = _audit_command(v)
            elif kl in _AUDIT_EXACT_REDACT_KEYS or any(sub in kl for sub in _AUDIT_SUBSTR_REDACT_KEYS):
                out[k] = "<redacted>"
            else:
                out[k] = _redact_audit_value(v)
        return out
    if isinstance(value, list):
        return [_redact_audit_value(item) for item in value]
    return value


def load_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    env_overrides = {
        "usb_serial": os.environ.get("PIXEL_ADB_SERIAL", "").strip(),
        "lan_ip": os.environ.get("PIXEL_LAN_IP", "").strip(),
        "tailscale_ip": os.environ.get("PIXEL_TAILSCALE_IP", "").strip(),
        "mac_peer": os.environ.get("PIXEL_MAC_PEER", "").strip(),
    }
    for k, v in env_overrides.items():
        if v:
            cfg[k] = v
    return cfg


def load_secrets() -> Dict[str, Any]:
    if SECRETS_PATH.exists():
        try:
            return json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def audit_log(tool: str, args: Dict[str, Any], status: str, detail: str = "") -> None:
    try:
        AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
        safe_args = _redact_audit_value(args)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "tool": tool,
            "args": safe_args,
            "status": status,
            "detail": detail[:400],
        }
        with AUDIT_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        if not IS_WINDOWS:
            os.chmod(AUDIT_PATH, 0o600)
    except Exception:
        pass


def _build_cmd_env() -> Dict[str, str]:
    env = os.environ.copy()
    if IS_WINDOWS:
        adb_parent = str(Path(ADB).parent) if ADB and Path(ADB).is_file() else ""
        # Place WinGet Links & Android Platform-Tools (real adb.exe) BEFORE ~/.local/bin (adb.cmd)
        extra = [p for p in [adb_parent, _WINGET_LINKS, _ANDROID_SDK_PT, r"C:\Program Files\Tailscale", str(Path.home() / ".local" / "bin")] if p]
        path_key = next((k for k in env if k.lower() == "path"), "Path")
        cur_path = env.get(path_key, "")
        env[path_key] = os.pathsep.join(extra) + (os.pathsep + cur_path if cur_path else "")
    else:
        env["PATH"] = f"/opt/homebrew/bin:{Path.home()}/.local/bin:" + env.get("PATH", "")
    env["ADB"] = ADB
    return env


def run_cmd(argv: List[str], input_text: Optional[str] = None, timeout: float = 15.0) -> str:
    env = _build_cmd_env()
    kwargs: Dict[str, Any] = {}
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    if input_text is None:
        kwargs["stdin"] = subprocess.DEVNULL
    proc = subprocess.run(
        argv,
        input=input_text,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        env=env,
        **kwargs,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip())
    return proc.stdout.strip()


def run_cmd_bytes(argv: List[str], timeout: float = 15.0) -> bytes:
    env = _build_cmd_env()
    kwargs: Dict[str, Any] = {"stdin": subprocess.DEVNULL, "capture_output": True, "timeout": timeout, "env": env}
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.run(argv, **kwargs)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}".encode()).decode("utf-8", errors="replace").strip()
        raise RuntimeError(err)
    return proc.stdout


def _discover_mdns_adb_endpoints() -> List[str]:
    """Cross-platform wireless ADB mDNS discovery using `adb mdns services`."""
    endpoints: List[str] = []
    try:
        out = run_cmd([ADB, "mdns", "services"], timeout=5.0)
    except Exception:
        return endpoints
    for line in out.splitlines():
        if "_adb-tls-connect._tcp" not in line:
            continue
        m = re.search(r"((?:\d{1,3}\.){3}\d{1,3}:\d+)", line)
        if m:
            ep = m.group(1)
            if ep not in endpoints:
                endpoints.append(ep)
    return endpoints


def resolve_adb_serial(cfg: Dict[str, Any], requested: Optional[str] = None) -> Optional[str]:
    if requested:
        return requested
    try:
        out = run_cmd([ADB, "devices"], timeout=5.0)
    except Exception:
        return cfg.get("usb_serial") or None
    online = []
    for line in out.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            online.append(parts[0])
    usb_serial = str(cfg.get("usb_serial") or "").strip()
    if usb_serial and usb_serial in online:
        return usb_serial
    # When usb_serial is unset, prefer the first physical USB device over wireless/mDNS/TCP devices
    if not usb_serial:
        for dev in online:
            if ":" not in dev and not dev.startswith("adb-"):
                return dev
    ts_ip = cfg.get("tailscale_ip")
    if ts_ip:
        for dev in online:
            if dev.startswith(f"{ts_ip}:"):
                return dev
    if online:
        return online[0]
    # Auto-discover the rotating Android Wireless Debugging TLS port via `adb mdns services`. Any LAN device
    # can advertise that service, so only the port is taken from it: `adb connect` goes to the configured
    # tailscale_ip / lan_ip, never to an advertised address.
    configured_hosts = [h for h in (str(ts_ip or "").strip(), str(cfg.get("lan_ip") or "").strip()) if h]
    endpoints = _discover_mdns_adb_endpoints() if configured_hosts else []
    if endpoints:
        candidates: List[str] = []
        for ep in endpoints:
            _, port = ep.rsplit(":", 1)
            for host in configured_hosts:
                cand = f"{host}:{port}"
                if cand not in candidates:
                    candidates.append(cand)
        for cand in candidates:
            try:
                res = run_cmd([ADB, "connect", cand], timeout=4.0)
                low = res.lower()
                if "connected to" in low and "cannot connect" not in low and "failed" not in low:
                    return cand
            except Exception:
                continue
    return None


def adb_cmd(subargs: List[str], serial: Optional[str] = None, timeout: float = 15.0) -> str:
    cfg = load_config()
    target = resolve_adb_serial(cfg, serial)
    cmd = [ADB]
    if target:
        cmd.extend(["-s", target])
    cmd.extend(subargs)
    return run_cmd(cmd, timeout=timeout)


def http_json(url: str, method: str = "GET", payload: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None, timeout: float = 6.0) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except Exception:
            return raw


class TaskerUnavailable(RuntimeError):
    """Tasker HTTP was not attempted (no usable host), so nothing reached the phone."""


def _resolve_http_host(cfg: Dict[str, Any]) -> tuple[str, Optional[str]]:
    ts_ip = str(cfg.get("tailscale_ip") or "").strip()
    if ts_ip:
        return ts_ip, None
    lan_ip = str(cfg.get("lan_ip") or "").strip()
    if lan_ip and cfg.get("allow_plaintext_lan") is True:
        return lan_ip, (
            "Security note: tailscale_ip is not configured; using plaintext LAN HTTP "
            f"({lan_ip}) because allow_plaintext_lan is true. Configure tailscale_ip in ~/.config/pixel-bridge/config.json to encrypt traffic over Tailscale WireGuard."
        )
    if lan_ip:
        # The Tasker bearer token and SMS / clipboard contents would cross the LAN in cleartext.
        raise TaskerUnavailable(
            "Tasker HTTP needs tailscale_ip in ~/.config/pixel-bridge/config.json; plaintext LAN HTTP "
            f"to {lan_ip} is refused unless you set \"allow_plaintext_lan\": true there."
        )
    raise TaskerUnavailable("Neither tailscale_ip nor lan_ip configured in ~/.config/pixel-bridge/config.json")


def _tasker_not_delivered(exc: BaseException) -> bool:
    """True only when the Tasker request provably never reached the phone (no host, refused, unreachable).

    A timeout, an HTTP error status or a malformed reply may come after the phone acted, so callers must not
    retry a non-idempotent action (sending an SMS) over another transport in those cases.
    """
    if isinstance(exc, TaskerUnavailable):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        return False
    reason: Any = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
        return True
    return isinstance(reason, OSError) and getattr(reason, "errno", None) in _UNREACHABLE_ERRNOS


def tasker_request(path: str, method: str = "GET", payload: Optional[Dict[str, Any]] = None, timeout: float = 6.0) -> Any:
    cfg = load_config()
    sec = load_secrets()
    host, _ = _resolve_http_host(cfg)
    token = sec.get("tasker_token", "")
    url = f"http://{host}:{cfg.get('tasker_port', 1821)}{path if path.startswith('/') else '/' + path}"
    hdrs = {"Authorization": f"Bearer {token}", "X-Token": token} if token else {}
    return http_json(url, method=method, payload=payload, headers=hdrs, timeout=timeout)


def termux_ssh(remote_cmd: str, timeout: float = 15.0) -> str:
    cfg = load_config()
    host = cfg.get("tailscale_ip") or cfg.get("lan_ip")
    if not host:
        raise RuntimeError("No tailscale_ip or lan_ip configured for Termux SSH")
    user = cfg.get("termux_user")
    target = f"{user}@{host}" if user else host
    port = str(cfg.get("termux_ssh_port", 8022))
    mesh_key = Path.home() / ".ssh" / "id_ed25519_mesh"
    # Host keys are pinned: an unknown or changed Termux key is refused instead of trusted on first use.
    # Keys already accepted into ~/.ssh/known_hosts keep working; pin a new phone with ssh-keyscan (README).
    cmd = [
        SSH_BIN,
        "-p", port,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "StrictHostKeyChecking=yes",
    ]
    known_hosts = str(cfg.get("termux_known_hosts") or "").strip()
    if known_hosts:
        cmd.extend(["-o", f"UserKnownHostsFile={os.path.expanduser(known_hosts)}"])
    if mesh_key.exists():
        cmd.extend(["-i", str(mesh_key), "-o", "IdentitiesOnly=yes"])
    cmd.extend([target, remote_cmd])
    return run_cmd(cmd, timeout=timeout)


def get_foreground_info(serial: Optional[str] = None) -> Dict[str, Any]:
    raw = adb_cmd(
        [
            "shell",
            'dumpsys activity activities | grep -E "topResumedActivity|mResumedActivity" | head -n 4; '
            'echo "---WIN---"; '
            'dumpsys window windows | grep -E "mCurrentFocus|mFocusedApp" | head -n 4; '
            'echo "---PWR---"; '
            'dumpsys power | grep -E "mWakefulness=|mHoldingDisplaySuspendBlocker=" | head -n 4; '
            'echo "---KEY---"; '
            'dumpsys window policy | grep -E "showing=|isStatusBarKeyguard=" | head -n 4',
        ],
        serial=serial,
        timeout=8.0,
    )
    pkg_match = re.search(r"topResumedActivity=.*? ([a-zA-Z0-9._]+)/([a-zA-Z0-9.$_]+)", raw)
    if not pkg_match:
        pkg_match = re.search(r"mCurrentFocus=Window\{[^\s]+ u\d+ ([a-zA-Z0-9._]+)/([^\s}]+)", raw)
    return {
        "package": pkg_match.group(1) if pkg_match else None,
        "activity": pkg_match.group(2) if pkg_match else None,
        "raw": raw,
    }


# A string that talks about a code / OTP / sign-in gets its 4-8 digit (or G-123456 / 123 456 style) codes masked.
_OTP_CONTEXT_RE = re.compile(
    r"(?i)(code|otp|passcode|password|verif|2fa|two[- ]factor|one[- ]time|\bpin\b|security|log[- ]?in|sign[- ]?in|authenticat)"
)
# A code may end a sentence ("... is 482913."); only a "." or ":" followed by more word characters (1234.56,
# 1.2.3, 12:3456) marks the digits as part of a larger token.
_OTP_CODE_RE = re.compile(
    r"(?<![\w.:/-])(?:[A-Z]{1,3}-)?\d{4,8}(?![\w/-]|[.:]\w)|(?<![\w.:/-])\d{3}[- ]\d{3}(?![\w/-]|[.:]\w)"
)
OTP_MASK = "[code hidden]"


def mask_otp_text(text: str) -> str:
    if not text or not _OTP_CONTEXT_RE.search(text):
        return text
    return _OTP_CODE_RE.sub(OTP_MASK, text)


def mask_notification_codes(value: Any) -> Any:
    """Mask one-time codes in every string of a notification payload (dicts and lists walked recursively)."""
    if isinstance(value, str):
        return mask_otp_text(value)
    if isinstance(value, dict):
        return {k: mask_notification_codes(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_notification_codes(v) for v in value]
    return value


def parse_dumpsys_notifications(raw: str, limit: int = 40) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in raw.splitlines():
        m = re.search(r"NotificationRecord\([^:]+:\s+pkg=([^\s]+)\s+user=[^\s]+\s+id=([^\s]+)\s+tag=([^\s]+)", line)
        if m:
            if cur and (cur.get("title") or cur.get("text")):
                records.append(cur)
            cur = {"package": m.group(1), "id": m.group(2), "tag": m.group(3), "title": "", "text": "", "big_text": ""}
            continue
        if cur is None:
            continue
        for key, field in (("android.title=", "title"), ("android.text=", "text"), ("android.bigText=", "big_text")):
            if key in line and not cur[field]:
                val = line.split(key, 1)[1].strip()
                m2 = re.match(r"^(?:String|SpannableString|CharSequence)\s*\((.*)\)$", val)
                cleaned = m2.group(1) if m2 else val
                if cleaned not in ("null", "Contents hidden"):
                    cur[field] = cleaned
    if cur and (cur.get("title") or cur.get("text")):
        records.append(cur)
    return records[:limit]


TOOLS = [
    {
        "name": "pixel_status",
        "description": "Inspect live Android/Pixel status: ADB connectivity (USB/LAN/Tailscale), battery, temperature, screen/lock state, foreground app/activity, IP addresses, and reachability of Tasker HTTP, Termux SSH, and Mobilerun Portal.",
        "inputSchema": {"type": "object", "properties": {"serial": {"type": "string"}}},
    },
    {
        "name": "pixel_notifications",
        "description": "Read active notifications on the Android/Pixel device (tries Tasker HTTP -> Termux:API over SSH -> ADB dumpsys notification). One-time codes are masked and ADB content stays redacted unless the user set unredacted_notifications in ~/.config/pixel-bridge/config.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 30},
                "package_filter": {"type": "string", "description": "Optional substring filter on package name."},
                "source": {"type": "string", "enum": ["auto", "adb", "tasker", "termux"], "default": "auto"},
            },
        },
    },
    {
        "name": "pixel_notification_post",
        "description": "Post a native notification to the Android/Pixel notification shade via adb cmd notification post.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "body": {"type": "string"},
                "tag": {"type": "string", "default": "antigravity"},
            },
            "required": ["title", "body"],
        },
    },
    {
        "name": "pixel_sms_list",
        "description": "List recent SMS messages from the Android/Pixel device via Tasker HTTP (:1821) or Termux:API (termux-sms-list over Tailscale SSH :8022). One-time codes are masked unless the user set unredacted_notifications in ~/.config/pixel-bridge/config.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 15},
                "type": {"type": "string", "enum": ["inbox", "sent", "all"], "default": "all"},
            },
        },
    },
    {
        "name": "pixel_sms_send",
        "description": "Send an SMS message from the Android/Pixel device via Tasker HTTP (:1821) or Termux:API (termux-sms-send over SSH :8022).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "number": {"type": "string", "description": "Recipient phone number in E.164 or local format."},
                "message": {"type": "string"},
            },
            "required": ["number", "message"],
        },
    },
    {
        "name": "pixel_clipboard",
        "description": "Read or write the Android/Pixel clipboard (via Tasker HTTP :1821 for background reads/writes, or Termux:API / ADB fallback).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string", "description": "Text to set when action='set'."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "pixel_ui_tree",
        "description": "Fetch the fast structured UI/Accessibility tree of the Android/Pixel screen. Uses Mobilerun Portal (ContentProvider or Tailscale HTTP :8080, sub-100ms) with automatic fallback to Google android-cli (`android layout --no-idle`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "backend": {"type": "string", "enum": ["auto", "portal_adb", "portal_http", "android_cli"], "default": "auto"},
                "flat": {"type": "boolean", "default": True},
                "full": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "pixel_screen_capture",
        "description": "Capture a PNG screenshot of the Android/Pixel device. Set annotate=true to draw numbered Set-of-Mark bounding boxes using Google android-cli (`android screen capture --annotate`) and optionally resolve '#N' labels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_path": {"type": "string", "description": "Absolute .png file path to save screenshot."},
                "annotate": {"type": "boolean", "default": False},
                "resolve_string": {"type": "string", "description": "Optional label string like 'tap #12' to resolve coordinates from an existing annotated screenshot."},
            },
            "required": ["output_path"],
        },
    },
    {
        "name": "pixel_input",
        "description": "Inject touch, swipe, text, or hardware key events onto the Android/Pixel device. Supports optional expected_package anti-TOCTOU check so blind taps abort if a sudden popup or app switch occurred.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["tap", "swipe", "text", "keyevent", "back", "home", "recents", "wake", "sleep", "enter"]},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "duration_ms": {"type": "integer", "default": 300},
                "text": {"type": "string"},
                "keycode": {"type": "integer"},
                "display_id": {"type": "integer"},
                "expected_package": {"type": "string", "description": "Optional anti-TOCTOU check: abort if current foreground package != expected_package."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "pixel_launch",
        "description": "Zero-UI deterministic launch of any Android app (by package name) or deep link URI (https://wa.me/..., tel:..., android.settings.*), optionally on a virtual display ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "package": {"type": "string"},
                "uri": {"type": "string"},
                "action": {"type": "string", "default": "android.intent.action.VIEW"},
                "display_id": {"type": "integer"},
            },
        },
    },
    {
        "name": "pixel_system_toggle",
        "description": "Zero-UI Android/Pixel system toggles: wifi, bluetooth, media_play_pause, media_next, media_prev, brightness, dnd, hotspot (via Tasker), or list_packages.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["wifi", "bluetooth", "media_play_pause", "media_next", "media_prev", "brightness", "dnd", "hotspot", "list_packages"]},
                "value": {"type": "string", "description": "e.g. 'on'/'off', brightness 0-255, dnd 'on'/'off'/'priority', or package filter substring."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "pixel_file_transfer",
        "description": "Transfer files between this host (macOS, Windows, or Linux) and the Android/Pixel device via adb push/pull, localsend-cli, or Tailscale Taildrop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string", "enum": ["adb_push", "adb_pull", "taildrop", "localsend"]},
                "local_path": {"type": "string"},
                "remote_path": {"type": "string", "default": "/sdcard/Download/"},
                "target_host": {"type": "string", "description": "Tailscale node name or LAN IP for taildrop/localsend."},
            },
            "required": ["method", "local_path"],
        },
    },
    {
        "name": "pixel_scrcpy_launch",
        "description": "Launch scrcpy with platform-optimal pipeline (H.264 + --hwdec=disabled --render-driver=opengl on macOS for flicker-free high-refresh displays; AV1 + D3D11/NVDEC on Windows; H.264 on Linux). Supports flex_display, full_mirror, wan_5g, camera, or audio_beam.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["flex_display", "full_mirror", "wan_5g", "camera", "audio_beam"], "default": "flex_display"},
                "app_package": {"type": "string", "description": "Optional app package for flex_display (e.g. 'com.whatsapp')."},
                "codec": {"type": "string", "enum": ["av1", "h265", "h264"], "description": "Video codec (defaults to 'h264' on macOS/Linux and 'av1' on Windows)."},
                "screen_off": {"type": "boolean", "default": True},
                "camera_facing": {"type": "string", "enum": ["back", "front"], "default": "back"},
            },
        },
    },
    {
        "name": "pixel_airpods_handoff",
        "description": "1-call deterministic Bluetooth headphone/AirPods handoff between macOS (blueutil + SwitchAudioSource pinning studio_mic_name) and Android/Pixel (Tasker HTTP :1821). direction='to_pixel' works natively from Windows, Linux, and macOS.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["to_mac", "to_pixel"]},
                "airpods_mac": {"type": "string", "description": "Optional override for AirPods Bluetooth MAC address."},
            },
            "required": ["direction"],
        },
    },
    {
        "name": "pixel_tasker_call",
        "description": "Call any authenticated REST endpoint on the Android/Pixel Tasker HTTP Request Event server (:1821) over Tailscale or LAN.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "method": {"type": "string", "enum": ["GET", "POST"], "default": "POST"},
                "payload": {"type": "object"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "pixel_termux_exec",
        "description": "Execute a shell or Termux:API command (termux-location, termux-camera-photo, termux-tts-speak, rsync, etc.) on the Android/Pixel device over Tailscale OpenSSH (:8022).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer", "default": 15},
            },
            "required": ["command"],
        },
    },
    {
        "name": "pixel_adb_shell",
        "description": "Run an arbitrary adb shell command on the Android/Pixel device (audited to ~/.local/state/pixel-bridge/audit.jsonl).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer", "default": 15},
            },
            "required": ["command"],
        },
    },
    {
        "name": "pixel_device_control",
        "description": "Manage ADB transport: enable on-demand tcpip 5555, connect over Tailscale/LAN, revert to USB-only (`adb usb` public-Wi-Fi kill-switch), or update ~/.config/pixel-bridge/config.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["enable_tcpip", "connect_tailscale", "connect_lan", "lockdown_usb", "kill_server", "show_config", "update_config"]},
                "config_patch": {"type": "object"},
            },
            "required": ["action"],
        },
    },
]


def _truncate_json_tree(source: str, tree: Any, max_chars: int = 38000, extra: Optional[Dict[str, Any]] = None) -> str:
    """Serialize UI tree to guaranteed valid JSON within max_chars by trimming node lists cleanly."""
    base: Dict[str, Any] = {"source": source, **(extra or {}), "tree": tree}
    full = json.dumps(base, indent=2)
    if len(full) <= max_chars:
        return full

    def _fit_list(items: List[Any], build_fn: Any) -> str:
        lo, hi = 0, len(items)
        best = json.dumps(build_fn([], len(items)), indent=2)
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = json.dumps(build_fn(items[:mid], len(items)), indent=2)
            if len(cand) <= max_chars:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    if isinstance(tree, list):
        return _fit_list(
            tree,
            lambda sub, total: {
                "source": source,
                **(extra or {}),
                "truncated": True,
                "total_nodes": total,
                "returned_nodes": len(sub),
                "tree": sub,
            },
        )

    if isinstance(tree, dict):
        for list_key in ("nodes", "children", "elements", "a11y_tree", "data", "items"):
            if isinstance(tree.get(list_key), list):
                orig_list = tree[list_key]
                return _fit_list(
                    orig_list,
                    lambda sub, total, lk=list_key: {
                        "source": source,
                        **(extra or {}),
                        "truncated": True,
                        "total_nodes": total,
                        "returned_nodes": len(sub),
                        "tree": {**tree, lk: sub},
                    },
                )

    raw_str = json.dumps(tree) if not isinstance(tree, str) else tree
    budget = max(1000, max_chars - 512)
    return json.dumps(
        {
            "source": source,
            **(extra or {}),
            "truncated": True,
            "tree_preview": raw_str[:budget],
        },
        indent=2,
    )


def _filter_tasker_notifications(res: Any, pkg_filter: str, limit: int) -> tuple[Any, Optional[int]]:
    items: Optional[List[Any]] = None
    container: Optional[Dict[str, Any]] = None
    list_key = ""
    if isinstance(res, list):
        items = res
    elif isinstance(res, dict):
        for k in ("notifications", "items", "data"):
            if isinstance(res.get(k), list):
                items = res[k]
                container = res
                list_key = k
                break
    if items is None:
        return res, None
    filtered = items
    if pkg_filter:
        filtered = [
            x for x in items
            if isinstance(x, dict) and pkg_filter in str(x.get("package") or x.get("packageName") or x.get("app") or "").lower()
        ]
    sliced = filtered[:max(0, limit)]
    if container is not None:
        return {**container, list_key: sliced}, len(sliced)
    return sliced, len(sliced)


def _adb_screencap_png(out_path: str, serial: Optional[str]) -> int:
    cmd = [ADB]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["exec-out", "screencap", "-p"])
    raw = run_cmd_bytes(cmd, timeout=15.0)
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("adb exec-out screencap -p did not return valid PNG image bytes.")
    Path(out_path).write_bytes(raw)
    return len(raw)


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    if name == "pixel_status":
        serial = resolve_adb_serial(cfg, args.get("serial"))
        status: Dict[str, Any] = {"active_adb_serial": serial, "config": cfg}
        try:
            status["adb_devices"] = run_cmd([ADB, "devices", "-l"], timeout=5.0).splitlines()
        except Exception as e:
            status["adb_error"] = str(e)
        if serial:
            try:
                status["foreground"] = get_foreground_info(serial)
                status["battery"] = adb_cmd(["shell", "dumpsys battery | grep -E 'level|status|temperature|powered'"], serial=serial, timeout=6.0).splitlines()
                status["ips"] = adb_cmd(["shell", "ip -4 addr show | grep -E '^[0-9]+:|inet '"], serial=serial, timeout=6.0).splitlines()
                status["model_android"] = adb_cmd(["shell", "echo $(getprop ro.product.model) Android $(getprop ro.build.version.release) SDK $(getprop ro.build.version.sdk)"], serial=serial, timeout=6.0)
            except Exception as e:
                status["probe_error"] = str(e)
        # Check Tasker (authenticated first) & Portal HTTP reachability
        try:
            host, lan_warn = _resolve_http_host(cfg)
        except Exception as host_err:
            host, lan_warn = "", None
            status["tasker_http"] = f"not used: {host_err}"
        if host:
            if lan_warn:
                status["transport_warning"] = lan_warn
            try:
                tasker_request("/ping", method="GET", timeout=1.5)
                status["tasker_http"] = "reachable"
            except Exception as auth_err:
                try:
                    http_json(f"http://{host}:{cfg.get('tasker_port', 1821)}/ping", timeout=1.5)
                    status["tasker_http"] = "reachable (unauthenticated ping)"
                except Exception:
                    status["tasker_http"] = f"unreachable ({type(auth_err).__name__})"
            try:
                http_json(f"http://{host}:{cfg.get('portal_http_port', 8080)}/ping", timeout=1.5)
                status["portal_http"] = "reachable"
            except Exception as e:
                status["portal_http"] = f"unreachable ({type(e).__name__})"
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": json.dumps(status, indent=2)}]}

    if name == "pixel_notifications":
        unredacted = bool(cfg.get("unredacted_notifications", False))

        def _notif_out(payload: Dict[str, Any]) -> Dict[str, Any]:
            if not unredacted:
                payload = mask_notification_codes(payload)
            return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}

        limit = int(args.get("limit", 30))
        pkg_filter = (args.get("package_filter") or "").lower()
        src = args.get("source", "auto")
        if src in ("auto", "tasker"):
            try:
                _, lan_warn = _resolve_http_host(cfg)
                res = tasker_request("/notifications", method="GET", timeout=3.0)
                filtered, count = _filter_tasker_notifications(res, pkg_filter, limit)
                payload: Dict[str, Any] = {"source": "tasker", "notifications": filtered}
                if count is not None:
                    payload["count"] = count
                if lan_warn:
                    payload["transport_warning"] = lan_warn
                audit_log(name, args, "ok", "tasker")
                return _notif_out(payload)
            except Exception:
                if src == "tasker":
                    raise
        if src in ("auto", "termux"):
            try:
                raw = termux_ssh("termux-notification-list", timeout=6.0)
                items = json.loads(raw)
                if pkg_filter:
                    items = [x for x in items if pkg_filter in str(x.get("packageName", "")).lower()]
                audit_log(name, args, "ok", "termux")
                return _notif_out({"source": "termux", "count": len(items[:limit]), "notifications": items[:limit]})
            except Exception:
                if src == "termux":
                    raise
        # --noredact (raw content, OTPs included) only when the user opted in via unredacted_notifications.
        adb_source = "adb_dumpsys_noredact" if unredacted else "adb_dumpsys"
        raw = adb_cmd(["shell", "dumpsys", "notification"] + (["--noredact"] if unredacted else []), timeout=10.0)
        items = parse_dumpsys_notifications(raw, limit=limit * 2)
        if pkg_filter:
            items = [x for x in items if pkg_filter in x["package"].lower()]
        audit_log(name, args, "ok", adb_source)
        return _notif_out({"source": adb_source, "count": len(items[:limit]), "notifications": items[:limit]})

    if name == "pixel_notification_post":
        tag = args.get("tag", "antigravity")
        remote_cmd = " ".join([
            "cmd", "notification", "post", "-S", "bigtext",
            "-t", shlex.quote(args["title"]),
            shlex.quote(tag),
            shlex.quote(args["body"]),
        ])
        out = adb_cmd(["shell", remote_cmd], timeout=8.0)
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out or "Notification posted."}]}

    if name == "pixel_sms_list":
        limit = int(args.get("limit", 15))
        sms_type = args.get("type", "all")
        # SMS bodies carry the same one-time codes as notifications: masked unless unredacted_notifications is true.
        sms_unredacted = bool(cfg.get("unredacted_notifications", False))
        try:
            _, lan_warn = _resolve_http_host(cfg)
            res = tasker_request(f"/sms/list?limit={limit}&type={urllib.parse.quote(sms_type)}", method="GET", timeout=4.0)
            payload: Dict[str, Any] = {"source": "tasker", "messages": res if sms_unredacted else mask_notification_codes(res)}
            if lan_warn:
                payload["transport_warning"] = lan_warn
            audit_log(name, args, "ok", "tasker")
            return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}
        except Exception:
            raw = termux_ssh(f"termux-sms-list -l {limit} -t {shlex.quote(sms_type)}", timeout=10.0)
            if not sms_unredacted:
                try:
                    raw = json.dumps(mask_notification_codes(json.loads(raw)), indent=2)
                except ValueError:
                    raw = "\n".join(mask_otp_text(ln) for ln in raw.splitlines())
            audit_log(name, args, "ok", "termux")
            return {"content": [{"type": "text", "text": raw}]}

    if name == "pixel_sms_send":
        num = args["number"]
        msg = args["message"]
        try:
            _, lan_warn = _resolve_http_host(cfg)
            res = tasker_request("/sms/send", method="POST", payload={"number": num, "message": msg}, timeout=5.0)
            payload = {"source": "tasker", "result": res}
            if lan_warn:
                payload["transport_warning"] = lan_warn
            audit_log(name, args, "ok", "tasker")
            return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}
        except Exception as exc:
            if not _tasker_not_delivered(exc):
                # A timeout or error reply may follow a successful send: retrying over Termux could send it twice.
                audit_log(name, args, "error", f"tasker: {type(exc).__name__}")
                raise RuntimeError(
                    f"Tasker SMS request failed after it may have reached the phone ({type(exc).__name__}: {exc}). "
                    "Not retried over Termux to avoid a duplicate SMS; check the phone before sending again."
                ) from exc
            out = termux_ssh(f"termux-sms-send -n {shlex.quote(num)} {shlex.quote(msg)}", timeout=10.0)
            audit_log(name, args, "ok", "termux")
            return {"content": [{"type": "text", "text": out or "SMS sent via Termux:API."}]}

    if name == "pixel_clipboard":
        act = args["action"]
        if act == "get":
            try:
                _, lan_warn = _resolve_http_host(cfg)
                res = tasker_request("/clipboard/get", method="GET", timeout=3.0)
                payload = {"source": "tasker", "clipboard": res}
                if lan_warn:
                    payload["transport_warning"] = lan_warn
                audit_log(name, args, "ok", "tasker")
                return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}
            except Exception:
                out = termux_ssh("termux-clipboard-get", timeout=6.0)
                audit_log(name, args, "ok", "termux")
                return {"content": [{"type": "text", "text": json.dumps({"source": "termux", "clipboard": out, "note": "On Android 10-17 background reads require Tasker/Shizuku; empty means Termux lacked foreground focus."}, indent=2)}]}
        text = args.get("text", "")
        try:
            _, lan_warn = _resolve_http_host(cfg)
            res = tasker_request("/clipboard/set", method="POST", payload={"text": text}, timeout=3.0)
            payload = {"source": "tasker", "result": res}
            if lan_warn:
                payload["transport_warning"] = lan_warn
            audit_log(name, args, "ok", "tasker")
            return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}
        except Exception:
            termux_ssh(f"printf %s {shlex.quote(text)} | termux-clipboard-set", timeout=6.0)
            audit_log(name, args, "ok", "termux")
            return {"content": [{"type": "text", "text": f"Set clipboard ({len(text)} chars) via Termux:API."}]}

    if name == "pixel_ui_tree":
        backend = args.get("backend", "auto")
        if backend in ("auto", "portal_http"):
            try:
                host, lan_warn = _resolve_http_host(cfg)
            except Exception:
                host, lan_warn = "", None
            if host:
                try:
                    res = http_json(f"http://{host}:{cfg.get('portal_http_port', 8080)}/a11y_tree", timeout=2.5)
                    audit_log(name, args, "ok", "portal_http")
                    extra = {"transport_warning": lan_warn} if lan_warn else None
                    return {"content": [{"type": "text", "text": _truncate_json_tree("mobilerun_portal_http", res, extra=extra)}]}
                except Exception:
                    if backend == "portal_http":
                        raise
        if backend in ("auto", "portal_adb"):
            try:
                raw = adb_cmd(["shell", "content", "query", "--uri", "content://com.mobilerun.portal/a11y_tree"], timeout=5.0)
                if raw and "No result found" not in raw and "Could not find provider" not in raw:
                    audit_log(name, args, "ok", "portal_adb")
                    try:
                        parsed = json.loads(raw)
                        text = _truncate_json_tree("mobilerun_portal_adb", parsed)
                    except Exception:
                        text = raw if len(raw) <= 38000 else raw[:38000].rsplit("\n", 1)[0] + "\n...[truncated]"
                    return {"content": [{"type": "text", "text": text}]}
            except Exception:
                if backend == "portal_adb":
                    raise
        cmd = [ANDROID_CLI, "layout", "--no-idle"]
        serial = resolve_adb_serial(cfg)
        if serial:
            cmd.extend(["--device", serial])
        if args.get("flat", True):
            cmd.append("--flat")
        if args.get("full", False):
            cmd.append("--full")
        out = run_cmd(cmd, timeout=15.0)
        audit_log(name, args, "ok", "android_cli")
        try:
            parsed_out = json.loads(out)
            text = _truncate_json_tree("android_cli", parsed_out)
        except Exception:
            text = out if len(out) <= 38000 else out[:38000].rsplit("\n", 1)[0] + "\n...[truncated]"
        return {"content": [{"type": "text", "text": text}]}

    if name == "pixel_screen_capture":
        out_path = str(Path(os.path.expanduser(args["output_path"])))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        serial = resolve_adb_serial(cfg)
        if args.get("resolve_string"):
            cmd = [ANDROID_CLI, "screen", "resolve", "--screenshot", out_path, "--string", args["resolve_string"]]
            resolved = run_cmd(cmd, timeout=8.0)
            audit_log(name, args, "ok", "resolve")
            return {"content": [{"type": "text", "text": json.dumps({"resolved": resolved, "screenshot": out_path}, indent=2)}]}
        annotate = bool(args.get("annotate"))
        has_android_cli = bool(ANDROID_CLI and (Path(ANDROID_CLI).is_file() or shutil.which(ANDROID_CLI)))
        if annotate or has_android_cli:
            cmd = [ANDROID_CLI, "screen", "capture", "-o", out_path]
            if serial:
                cmd.extend(["--device", serial])
            if annotate:
                cmd.append("--annotate")
            try:
                run_cmd(cmd, timeout=15.0)
                audit_log(name, args, "ok", "annotate" if annotate else "android_cli")
                return {"content": [{"type": "text", "text": json.dumps({"captured": out_path, "annotated": annotate, "backend": "android_cli", "exists": Path(out_path).exists()}, indent=2)}]}
            except Exception:
                if annotate:
                    raise
        # Cross-platform fallback when android-cli is unavailable and annotate=False
        nbytes = _adb_screencap_png(out_path, serial)
        audit_log(name, args, "ok", "adb_screencap")
        return {"content": [{"type": "text", "text": json.dumps({"captured": out_path, "annotated": False, "backend": "adb_screencap", "bytes": nbytes, "exists": Path(out_path).exists()}, indent=2)}]}

    if name == "pixel_input":
        expected = args.get("expected_package")
        if expected:
            fg = get_foreground_info()
            if fg.get("package") != expected:
                audit_log(name, args, "aborted_toctou", f"expected={expected} actual={fg.get('package')}")
                return {"content": [{"type": "text", "text": json.dumps({"aborted": True, "reason": "foreground_mismatch", "expected": expected, "actual": fg.get("package")}, indent=2)}], "isError": True}
        act = args["action"]
        base = ["shell", "input"]
        if args.get("display_id") is not None:
            base.extend(["-d", str(int(args["display_id"]))])
        keymap = {"back": 4, "home": 3, "recents": 187, "wake": 224, "sleep": 223, "enter": 66}
        if act in keymap:
            cmd = base + ["keyevent", str(keymap[act])]
        elif act == "keyevent":
            cmd = base + ["keyevent", str(int(args["keycode"]))]
        elif act == "tap":
            cmd = base + ["tap", str(int(args["x"])), str(int(args["y"]))]
        elif act == "swipe":
            cmd = base + ["swipe", str(int(args["x"])), str(int(args["y"])), str(int(args["x2"])), str(int(args["y2"])), str(int(args.get("duration_ms", 300)))]
        elif act == "text":
            escaped = args["text"].replace(" ", "%s")
            cmd = base + ["text", shlex.quote(escaped)]
        else:
            raise ValueError(f"Unsupported input action: {act}")
        out = adb_cmd(cmd, timeout=10.0)
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out or f"Executed {act}"}]}

    if name == "pixel_launch":
        uri = args.get("uri")
        pkg = args.get("package")
        display_id = args.get("display_id")
        if uri:
            action = args.get("action") or "android.intent.action.VIEW"
            parts = ["am", "start"]
            if display_id is not None:
                parts.extend(["--display", str(int(display_id))])
            parts.extend(["-a", shlex.quote(str(action)), "-d", shlex.quote(str(uri))])
            if pkg:
                parts.append(shlex.quote(str(pkg)))
            out = adb_cmd(["shell", " ".join(parts)], timeout=10.0)
        elif pkg:
            pkg_str = str(pkg)
            if display_id is not None:
                resolved = adb_cmd(
                    ["shell", f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {shlex.quote(pkg_str)}"],
                    timeout=8.0,
                )
                component = ""
                for ln in reversed(resolved.splitlines()):
                    s = ln.strip()
                    if "/" in s and " " not in s:
                        component = s
                        break
                if not component:
                    raise RuntimeError(f"Could not resolve launcher activity for package '{pkg_str}' on display {display_id}: {resolved}")
                out = adb_cmd(
                    ["shell", f"am start --display {int(display_id)} -n {shlex.quote(component)}"],
                    timeout=10.0,
                )
            else:
                out = adb_cmd(
                    ["shell", f"monkey -p {shlex.quote(pkg_str)} -c android.intent.category.LAUNCHER 1"],
                    timeout=10.0,
                )
        else:
            raise ValueError("Provide either 'package' or 'uri'")
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out}]}

    if name == "pixel_system_toggle":
        target = args["target"]
        val = (args.get("value") or "").lower()
        if target == "wifi":
            out = adb_cmd(["shell", "cmd", "wifi", "set-wifi-enabled", "enabled" if val in ("on", "1", "true", "enabled") else "disabled"])
        elif target == "bluetooth":
            out = adb_cmd(["shell", "cmd", "bluetooth_manager", "enable" if val in ("on", "1", "true", "enabled") else "disable"])
        elif target == "media_play_pause":
            out = adb_cmd(["shell", "cmd", "media_session", "dispatch", "play-pause"])
        elif target == "media_next":
            out = adb_cmd(["shell", "cmd", "media_session", "dispatch", "next"])
        elif target == "media_prev":
            out = adb_cmd(["shell", "cmd", "media_session", "dispatch", "previous"])
        elif target == "brightness":
            out = adb_cmd(["shell", "settings", "put", "system", "screen_brightness", str(int(val))])
        elif target == "dnd":
            mode = {"off": "off", "on": "alarms", "priority": "priority", "none": "none"}.get(val, "off")
            out = adb_cmd(["shell", "cmd", "notification", "set_dnd", mode])
        elif target == "hotspot":
            res = tasker_request("/hotspot/toggle", method="POST", payload={"state": val or "toggle"})
            out = json.dumps(res)
        elif target == "list_packages":
            out = adb_cmd(["shell", "pm", "list", "packages", "-3"])
            if val:
                out = "\n".join(ln for ln in out.splitlines() if val in ln.lower())
        else:
            raise ValueError(f"Unknown toggle target: {target}")
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out or f"Toggled {target}"}]}

    if name == "pixel_file_transfer":
        method = args["method"]
        local = os.path.expanduser(args["local_path"])
        remote = args.get("remote_path", "/sdcard/Download/")
        if method == "adb_push":
            out = adb_cmd(["push", local, remote], timeout=60.0)
        elif method == "adb_pull":
            out = adb_cmd(["pull", remote, local], timeout=60.0)
        elif method == "taildrop":
            node = args.get("target_host") or cfg.get("tailscale_ip")
            if not node:
                raise RuntimeError("Provide target_host or set tailscale_ip in config.json")
            out = run_cmd([TAILSCALE, "file", "cp", local, f"{node}:"], timeout=60.0)
        elif method == "localsend":
            host = args.get("target_host") or cfg.get("lan_ip")
            if not host:
                raise RuntimeError("Provide target_host or set lan_ip in config.json for localsend")
            out = run_cmd([LOCALSEND_CLI, "send", "--to", str(host), local], timeout=60.0)
        else:
            raise ValueError(f"Unknown transfer method: {method}")
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out}]}

    if name == "pixel_scrcpy_launch":
        mode = args.get("mode", "flex_display")
        valid_modes = {"flex_display", "full_mirror", "wan_5g", "camera", "audio_beam"}
        if mode not in valid_modes:
            raise ValueError(f"Unsupported scrcpy mode '{mode}'. Valid modes: {', '.join(sorted(valid_modes))}")
        codec = args.get("codec") or cfg.get("default_scrcpy_codec") or ("av1" if IS_WINDOWS else "h264")
        serial = resolve_adb_serial(cfg)
        # Apply AppleAVD/Metal flicker-free flags ONLY on macOS (not Windows or Linux)
        if IS_MACOS:
            hwdec = cfg.get("scrcpy_hwdec", "disabled")
            render_drv = cfg.get("scrcpy_render_driver", "opengl")
            render_flags: List[str] = [f"--hwdec={hwdec}", f"--render-driver={render_drv}"]
        else:
            render_flags = []
        cmd = [SCRCPY, f"--video-codec={codec}", *render_flags, "--keyboard=uhid"]
        if serial:
            cmd.extend(["-s", serial])
        if mode == "flex_display":
            cmd.extend(["--new-display=1280x960/240", "--flex-display", "--no-vd-destroy-content", "--video-bit-rate=12M", "--max-fps=60", "--audio-dup", "--stay-awake", "--window-title=Pixel Flex Display"])
            if args.get("app_package"):
                cmd.extend(["--no-vd-system-decorations", f"--start-app=+{args['app_package']}"])
            if args.get("screen_off", True):
                cmd.append("--turn-screen-off")
        elif mode == "full_mirror":
            cmd.extend(["--video-bit-rate=12M", "--max-fps=60", "--stay-awake", "--power-off-on-close", "--window-title=Android Mirror"])
            if args.get("screen_off", True):
                cmd.append("--turn-screen-off")
        elif mode == "wan_5g":
            cmd.extend(["--max-size=1280", "--video-bit-rate=3M", "--max-fps=40", "--video-buffer=50", "--audio-codec=opus", "--audio-bit-rate=64K", "--audio-buffer=150", "--stay-awake"])
            if args.get("screen_off", True):
                cmd.append("--turn-screen-off")
        elif mode == "camera":
            facing = args.get("camera_facing", "back")
            cmd = [SCRCPY, "--video-source=camera", f"--camera-facing={facing}", "--camera-size=1920x1080", "--camera-fps=60", "--audio-source=mic-voice-communication", *render_flags, "--window-borderless"]
            if serial:
                cmd.extend(["-s", serial])
        elif mode == "audio_beam":
            cmd = [SCRCPY, "--no-video", "--no-window", "--audio-source=output", "--audio-codec=flac", "--audio-buffer=60"]
            if serial:
                cmd.extend(["-s", serial])
        popen_env = _build_cmd_env()
        AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
        err_log = AUDIT_PATH.parent / "scrcpy_last.log"
        err_fh = err_log.open("wb")
        try:
            popen_kwargs: Dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": err_fh,
                "env": popen_env,
            }
            if IS_WINDOWS and hasattr(subprocess, "DETACHED_PROCESS"):
                popen_kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
        finally:
            err_fh.close()
        time.sleep(0.15)
        rc = proc.poll()
        if rc is not None:
            err_tail = ""
            try:
                err_tail = err_log.read_text(encoding="utf-8", errors="replace").strip()[-400:]
            except Exception:
                pass
            raise RuntimeError(f"scrcpy exited immediately with code {rc}: {err_tail or 'no stderr output'}")
        audit_log(name, args, "ok", f"pid={proc.pid}")
        return {"content": [{"type": "text", "text": json.dumps({"launched": True, "pid": proc.pid, "mode": mode, "codec": codec, "command": " ".join(cmd)}, indent=2)}]}

    if name == "pixel_airpods_handoff":
        direction = args["direction"]
        if direction not in ("to_mac", "to_pixel"):
            raise ValueError(f"Unsupported direction: {direction}")
        if direction == "to_mac":
            if not IS_MACOS:
                mac_peer = str(cfg.get("mac_peer") or "").strip()
                hint = (
                    f"invoke via peer_ask(peer='{mac_peer}') from Windows or Linux."
                    if mac_peer
                    else "invoke via peer_ask on your macOS peer (or set PIXEL_MAC_PEER / mac_peer in ~/.config/pixel-bridge/config.json)."
                )
                raise RuntimeError(
                    f"pixel_airpods_handoff(direction='to_mac') uses macOS blueutil/SwitchAudioSource; {hint}"
                )
            mac = args.get("airpods_mac") or cfg.get("airpods_mac")
            if not mac:
                raise RuntimeError("airpods_mac not set in ~/.config/pixel-bridge/config.json — pair AirPods on Mac & run blueutil --paired to set it.")
            results: Dict[str, Any] = {"direction": direction, "airpods_mac": mac}
            try:
                tasker_request("/airpods/disconnect", method="POST", payload={}, timeout=2.0)
                results["pixel_disconnect"] = "sent"
            except Exception as e:
                results["pixel_disconnect"] = f"skipped ({e})"
            run_cmd([BLUEUTIL, "--connect", mac], timeout=10.0)
            time.sleep(0.8)
            try:
                run_cmd([SWITCH_AUDIO, "-t", "input", "-s", cfg.get("studio_mic_name", "MacBook Pro Microphone")], timeout=5.0)
                results["mic_pinned"] = cfg.get("studio_mic_name", "MacBook Pro Microphone")
            except Exception as e:
                results["mic_pinned_error"] = str(e)
            audit_log(name, args, "ok")
            return {"content": [{"type": "text", "text": json.dumps(results, indent=2)}]}

        # direction == "to_pixel" works on macOS (disconnects Mac first) AND natively on Windows/Linux via Tasker
        results = {"direction": direction}
        if IS_MACOS:
            mac = args.get("airpods_mac") or cfg.get("airpods_mac")
            if mac:
                results["airpods_mac"] = mac
                run_cmd([BLUEUTIL, "--disconnect", mac], timeout=8.0)
                try:
                    speaker_name = cfg.get("mac_speakers_name", "MacBook Pro Speakers")
                    run_cmd([SWITCH_AUDIO, "-t", "output", "-s", speaker_name], timeout=5.0)
                except Exception:
                    pass
                time.sleep(0.4)
        else:
            results["host_bluetooth_disconnect"] = "skipped (non-macOS host; triggering Pixel connect directly via Tasker)"
        _, lan_warn = _resolve_http_host(cfg)
        if lan_warn:
            results["transport_warning"] = lan_warn
        results["pixel_connect"] = tasker_request("/airpods/connect", method="POST", payload={}, timeout=4.0)
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": json.dumps(results, indent=2)}]}

    if name == "pixel_tasker_call":
        _, lan_warn = _resolve_http_host(cfg)
        res = tasker_request(args["path"], method=args.get("method", "POST"), payload=args.get("payload"))
        audit_log(name, args, "ok")
        if lan_warn:
            if isinstance(res, dict):
                out_obj = {**res, "transport_warning": lan_warn}
            else:
                out_obj = {"result": res, "transport_warning": lan_warn}
            return {"content": [{"type": "text", "text": json.dumps(out_obj, indent=2)}]}
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2) if not isinstance(res, str) else res}]}

    if name == "pixel_termux_exec":
        out = termux_ssh(args["command"], timeout=float(args.get("timeout", 15)))
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out}]}

    if name == "pixel_adb_shell":
        out = adb_cmd(["shell", args["command"]], timeout=float(args.get("timeout", 15)))
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out}]}

    if name == "pixel_device_control":
        act = args["action"]
        if act == "enable_tcpip":
            port = str(cfg.get("adb_port", 5555))
            out = adb_cmd(["tcpip", port], timeout=8.0)
        elif act == "connect_tailscale":
            ip = cfg.get("tailscale_ip")
            if not ip:
                raise RuntimeError("tailscale_ip is not set in ~/.config/pixel-bridge/config.json")
            out = run_cmd([ADB, "connect", f"{ip}:{cfg.get('adb_port', 5555)}"], timeout=8.0)
        elif act == "connect_lan":
            ip = str(cfg.get("lan_ip") or "").strip()
            if not ip:
                raise RuntimeError("lan_ip is not set in ~/.config/pixel-bridge/config.json")
            out = run_cmd([ADB, "connect", f"{ip}:{cfg.get('adb_port', 5555)}"], timeout=8.0)
        elif act == "lockdown_usb":
            out = adb_cmd(["usb"], timeout=8.0)
        elif act == "kill_server":
            out = run_cmd([ADB, "kill-server"], timeout=8.0)
        elif act == "show_config":
            out = json.dumps(cfg, indent=2)
        elif act == "update_config":
            patch = args.get("config_patch") or {}
            cfg.update(patch)
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            if not IS_WINDOWS:
                os.chmod(CONFIG_PATH, 0o600)
            out = json.dumps(cfg, indent=2)
        else:
            raise ValueError(f"Unknown action: {act}")
        audit_log(name, args, "ok")
        return {"content": [{"type": "text", "text": out}]}

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: dict, use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream: Any, n: int) -> bytes:
    chunks: List[bytes] = []
    remaining = n
    while remaining > 0:
        part = stream.read(remaining)
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def serve_stdio() -> None:
    stdin = sys.stdin.buffer
    while True:
        line = stdin.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        msg: Optional[Dict[str, Any]] = None
        try:
            if raw.lower().startswith(b"content-length:") or raw.lower().startswith(b"content-type:"):
                use_cl = True
                headers: Dict[str, str] = {}
                cur = raw
                while cur:
                    if b":" in cur:
                        k, v = cur.split(b":", 1)
                        headers[k.decode("ascii", errors="ignore").strip().lower()] = v.decode("ascii", errors="ignore").strip()
                    nxt = stdin.readline()
                    if not nxt or nxt in (b"\r\n", b"\n"):
                        break
                    cur = nxt.strip()
                length = int(headers.get("content-length", "0"))
                if length <= 0:
                    continue
                body = _read_exact(stdin, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception:
            continue

        if not isinstance(msg, dict):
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
                    "serverInfo": {"name": "pixel-bridge", "version": SERVER_VERSION},
                    "instructions": "Full sovereign remote control of an Android/Pixel device across USB, LAN, and Tailscale WAN.",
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
                    audit_log(params.get("name", "unknown"), params.get("arguments") or {}, "error", str(exc))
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
