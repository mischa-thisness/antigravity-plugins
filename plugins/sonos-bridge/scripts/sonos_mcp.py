#!/usr/bin/env python3
"""
Sonos Sovereign Bridge MCP Server for Antigravity (Windows, macOS, and Linux).
Pure Python 3 stdlib JSON-RPC over stdio with native zero-dependency UPnP/SOAP control
(http://<ip>:1400) for all core Sonos services:
  - RenderingControl (Volume, RampToVolume, Mute, Bass, Treble, Loudness, NightMode, DialogLevel, Sub, Height, AudioDelay)
  - AVTransport (TransportInfo, PositionInfo, MediaInfo, Play, Pause, Stop, Next, Previous, Optical SPDIF, Grouping, SleepTimer)
  - DeviceProperties (LEDState, ButtonLockState, ZoneInfo, ZoneAttributes)
  - ZoneGroupTopology (GetZoneGroupState for multi-room discovery, RINCON UUIDs, IPs, groups)
  - ContentDirectory (Browse FV:2 Favorites & Q:0 Queue)

Optional platform CLI enhancers (used seamlessly when installed, never required):
  - macOS: ~/.local/bin/sonos-beam (CoreAudio USB SPDIF switching, presets, chime, TTS)
  - Windows: BeamWin.exe (Windows audio output switching, presets, chime, TTS)
  - Any OS: sonoscli (`sonos`) for scenes / play-url enrichment
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

SERVER_VERSION = "2.0.0"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
SONOS_UPNP_PORT = int(os.environ.get("SONOS_UPNP_PORT", "1400"))

BEAM_CFG_PATH = Path.home() / ".config" / "sonos-beam" / "config.json"
DEFAULT_MAC_DIRECT_IP = "10.99.42.2"
DEFAULT_LAN_IP = "192.168.1.50"
DEFAULT_RINCON = "RINCON_<your-speaker-udn>"

# Built-in DSP presets applied natively over UPnP/SOAP when no CLI preset enhancer is present
BUILTIN_DSP_PRESETS: Dict[str, Dict[str, Any]] = {
    "flat": {"bass": 0, "treble": 0, "loudness": False, "night": False, "speech": False},
    "music": {"bass": 2, "treble": 2, "loudness": True, "night": False, "speech": False},
    "movie": {"bass": 3, "treble": 1, "loudness": True, "night": False, "speech": True},
    "night": {"bass": -2, "treble": 0, "loudness": False, "night": True, "speech": True},
    "speech": {"bass": -1, "treble": 2, "loudness": False, "night": False, "speech": True},
    "voice": {"bass": -1, "treble": 2, "loudness": False, "night": False, "speech": True},
}


def _first_existing(candidates: List[str]) -> Optional[str]:
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return None


def discover_sonos_beam_cli() -> Optional[str]:
    if not IS_MACOS:
        return None
    return _first_existing([
        str(Path.home() / ".local" / "bin" / "sonos-beam"),
        "/opt/homebrew/bin/sonos-beam",
        "/usr/local/bin/sonos-beam",
        shutil.which("sonos-beam") or "",
    ])


def discover_beamwin_cli() -> Optional[str]:
    if not IS_WINDOWS:
        return None
    local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    return _first_existing([
        str(Path.home() / "Projects" / "BeamWin" / "publish" / "BeamWin.exe"),
        str(Path(local_app) / "BeamWin" / "BeamWin.exe"),
        str(Path.home() / ".local" / "bin" / "BeamWin.exe"),
        shutil.which("BeamWin.exe") or "",
        shutil.which("BeamWin") or "",
    ])


def discover_sonoscli() -> Optional[str]:
    local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    candidates = [
        shutil.which("sonos") or "",
        shutil.which("sonos.exe") or "",
    ]
    if IS_WINDOWS:
        candidates.extend([
            str(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "sonos.exe"),
            str(Path.home() / ".local" / "bin" / "sonos.exe"),
        ])
    else:
        candidates.extend([
            "/opt/homebrew/bin/sonos",
            "/usr/local/bin/sonos",
            str(Path.home() / ".local" / "bin" / "sonos"),
        ])
    return _first_existing(candidates)


SONOS_BEAM = discover_sonos_beam_cli()
BEAM_WIN = discover_beamwin_cli()
SONOS_CLI = discover_sonoscli()


def load_beam_cfg() -> Dict[str, Any]:
    default_ip = DEFAULT_MAC_DIRECT_IP if IS_MACOS else DEFAULT_LAN_IP
    cfg: Dict[str, Any] = {
        "beam_ip": default_ip,
        "beam_room": "beam",
        "beam_rincon": DEFAULT_RINCON,
    }
    try:
        if BEAM_CFG_PATH.exists():
            data = json.loads(BEAM_CFG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
    except Exception:
        pass
    return cfg


def run_cmd(argv: List[str], timeout: float = 15.0) -> str:
    env = os.environ.copy()
    local_bin = str(Path.home() / ".local" / "bin")
    if IS_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        extra = [str(Path(local_app) / "Microsoft" / "WinGet" / "Links"), local_bin]
    else:
        extra = ["/opt/homebrew/bin", "/usr/local/bin", local_bin]
    path_key = next((k for k in env if k.lower() == "path"), "PATH") if IS_WINDOWS else "PATH"
    cur_path = env.get(path_key, "")
    env[path_key] = os.pathsep.join(extra) + (os.pathsep + cur_path if cur_path else "")

    kwargs: Dict[str, Any] = {
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "capture_output": True,
        "stdin": subprocess.DEVNULL,
        "timeout": timeout,
        "env": env,
    }
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = subprocess.run(argv, **kwargs)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip())
    return proc.stdout.strip()


# ---------------------------------------------------------------------------
# Pure Python stdlib Sonos UPnP / SOAP Client (Zero External Dependencies)
# ---------------------------------------------------------------------------

def _split_host_port(target: str) -> Tuple[str, int]:
    t = target.strip()
    if t.startswith("http://") or t.startswith("https://"):
        parsed = urllib.parse.urlparse(t)
        return parsed.hostname or t, parsed.port or SONOS_UPNP_PORT
    if ":" in t and not t.startswith("["):
        h, p = t.rsplit(":", 1)
        if p.isdigit():
            return h, int(p)
    return t, SONOS_UPNP_PORT


def sonos_target_error(target: str) -> str:
    """Why `target` may not receive Sonos requests, or "" when it may.

    Allowed: the configured speaker (beam_ip), hosts in SONOS_ALLOWED_HOSTS, and private, link-local,
    loopback or Tailscale addresses on the Sonos port. Without this, `ip` could aim POSTs at any server.
    """
    host, port = _split_host_port(target)
    if port in (SONOS_UPNP_PORT, 1400):
        allowed = [str(load_beam_cfg().get("beam_ip") or ""), *os.environ.get("SONOS_ALLOWED_HOSTS", "").split(",")]
        if host.lower() in {_split_host_port(a)[0].lower() for a in allowed if a.strip()}:
            return ""
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            return f"{host} is not a configured speaker. Set beam_ip or add it to SONOS_ALLOWED_HOSTS."
        if ip.is_private or (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")):
            return ""
        return f"{host} is not a local address. Add it to SONOS_ALLOWED_HOSTS if it really is your speaker."
    return f"port {port} is not the Sonos port ({SONOS_UPNP_PORT})"


def is_sonos_device(ip: str, timeout: float = 1.5) -> bool:
    """True when the UPnP device description says Sonos; any LAN device can answer an SSDP search."""
    if sonos_target_error(ip):
        return False
    host, port = _split_host_port(ip)
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/xml/device_description.xml", timeout=timeout) as resp:
            root = ET.fromstring(resp.read(256 * 1024))
    except Exception:
        return False
    udn = _find_child_text(root, "UDN")
    return "sonos" in _find_child_text(root, "manufacturer").lower() and udn.startswith("uuid:RINCON_")


def _tcp_reachable(target: str, timeout: float = 0.45) -> bool:
    host, port = _split_host_port(target)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ssdp_discover_sonos(timeout: float = 1.8) -> List[str]:
    """Pure-stdlib SSDP M-SEARCH multicast discovery for Sonos ZonePlayers."""
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 1\r\n"
        "ST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n"
    ).encode("ascii")
    found: List[str] = []
    seen = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.settimeout(timeout)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.sendto(msg, ("239.255.255.250", 1900))
        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                break
            text = data.decode("utf-8", errors="replace")
            if "sonos" in text.lower() or "zoneplayer" in text.lower():
                ip = addr[0]
                if ip not in seen:
                    seen.add(ip)
                    found.append(ip)
    except OSError:
        pass
    finally:
        sock.close()
    return [ip for ip in found if is_sonos_device(ip)]


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _find_child_text(elem: ET.Element, name: str, default: str = "") -> str:
    for node in elem.iter():
        if _local_name(node.tag) == name:
            return (node.text or "").strip()
    return default


def _parse_didl_metadata(meta_xml: str) -> Dict[str, str]:
    if not meta_xml or meta_xml == "NOT_IMPLEMENTED":
        return {}
    out: Dict[str, str] = {}
    try:
        root = ET.fromstring(meta_xml)
        for node in root.iter():
            ln = _local_name(node.tag)
            txt = (node.text or "").strip()
            if not txt:
                continue
            if ln == "title" and "title" not in out:
                out["title"] = txt
            elif ln == "creator" and "artist" not in out:
                out["artist"] = txt
            elif ln == "album" and "album" not in out:
                out["album"] = txt
            elif ln == "streamContent" and "stream_content" not in out:
                out["stream_content"] = txt
    except ET.ParseError:
        pass
    return out


class SonosUPnPClient:
    """Zero-dependency UPnP/SOAP client for Sonos speakers over local LAN/Ethernet port 1400."""

    RENDERING_PATH = "/MediaRenderer/RenderingControl/Control"
    RENDERING_SVC = "urn:schemas-upnp-org:service:RenderingControl:1"
    AVT_PATH = "/MediaRenderer/AVTransport/Control"
    AVT_SVC = "urn:schemas-upnp-org:service:AVTransport:1"
    DEVPROP_PATH = "/DeviceProperties/Control"
    DEVPROP_SVC = "urn:schemas-upnp-org:service:DeviceProperties:1"
    ZGT_PATH = "/ZoneGroupTopology/Control"
    ZGT_SVC = "urn:schemas-upnp-org:service:ZoneGroupTopology:1"
    CD_PATH = "/MediaServer/ContentDirectory/Control"
    CD_SVC = "urn:schemas-upnp-org:service:ContentDirectory:1"

    def __init__(self, target: str, timeout: float = 5.0) -> None:
        err = sonos_target_error(target)
        if err:
            raise ValueError(f"Refusing Sonos target {target!r}: {err}")
        self.host, self.port = _split_host_port(target)
        self.target = f"{self.host}:{self.port}" if self.port != 1400 else self.host
        self.base_url = f"http://{self.host}:{self.port}"
        self.timeout = timeout

    def soap_call(
        self,
        path: str,
        service: str,
        action: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> ET.Element:
        args_xml = "".join(
            f"<{k}>{xml_escape(str(v))}</{k}>" for k, v in (params or {}).items()
        )
        envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:{action} xmlns:u="{service}">{args_xml}</u:{action}>'
            "</s:Body>"
            "</s:Envelope>"
        ).encode("utf-8")

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=envelope,
            method="POST",
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPACTION": f'"{service}#{action}"',
                "User-Agent": "AntigravitySonosBridge/2.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            code = ""
            fault = ""
            if err_body:
                try:
                    eroot = ET.fromstring(err_body)
                    code = _find_child_text(eroot, "errorCode")
                    fault = _find_child_text(eroot, "faultstring")
                except ET.ParseError:
                    pass
            detail = f"UPnP error {code}" if code else (fault or f"HTTP {exc.code}")
            raise RuntimeError(f"Sonos SOAP {action} on {self.target} failed: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Sonos {self.target} unreachable ({exc.reason})") from exc

        try:
            return ET.fromstring(raw)
        except ET.ParseError as exc:
            raise RuntimeError(f"Invalid SOAP XML from {self.target} for {action}") from exc

    # --- RenderingControl ---
    def get_volume(self) -> int:
        root = self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "GetVolume", {"InstanceID": 0, "Channel": "Master"})
        return int(_find_child_text(root, "CurrentVolume", "0"))

    def set_volume(self, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        self.soap_call(
            self.RENDERING_PATH,
            self.RENDERING_SVC,
            "SetVolume",
            {"InstanceID": 0, "Channel": "Master", "DesiredVolume": clamped},
        )
        return clamped

    def ramp_to_volume(self, volume: int, ramp_type: str = "SLEEP_TIMER_RAMP_TYPE") -> Dict[str, Any]:
        clamped = max(0, min(100, int(volume)))
        root = self.soap_call(
            self.RENDERING_PATH,
            self.RENDERING_SVC,
            "RampToVolume",
            {
                "InstanceID": 0,
                "Channel": "Master",
                "RampType": ramp_type,
                "DesiredVolume": clamped,
                "ResetVolumeAfter": 0,
                "ProgramURI": "",
            },
        )
        return {"volume": clamped, "ramp_time_sec": int(_find_child_text(root, "RampTime", "0") or "0")}

    def get_mute(self) -> bool:
        root = self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "GetMute", {"InstanceID": 0, "Channel": "Master"})
        return _find_child_text(root, "CurrentMute", "0") in ("1", "true", "True")

    def set_mute(self, muted: bool) -> bool:
        self.soap_call(
            self.RENDERING_PATH,
            self.RENDERING_SVC,
            "SetMute",
            {"InstanceID": 0, "Channel": "Master", "DesiredMute": 1 if muted else 0},
        )
        return muted

    def get_bass(self) -> int:
        root = self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "GetBass", {"InstanceID": 0})
        return int(_find_child_text(root, "CurrentBass", "0"))

    def set_bass(self, bass: int) -> int:
        clamped = max(-10, min(10, int(bass)))
        self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "SetBass", {"InstanceID": 0, "DesiredBass": clamped})
        return clamped

    def get_treble(self) -> int:
        root = self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "GetTreble", {"InstanceID": 0})
        return int(_find_child_text(root, "CurrentTreble", "0"))

    def set_treble(self, treble: int) -> int:
        clamped = max(-10, min(10, int(treble)))
        self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "SetTreble", {"InstanceID": 0, "DesiredTreble": clamped})
        return clamped

    def get_loudness(self) -> bool:
        root = self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "GetLoudness", {"InstanceID": 0, "Channel": "Master"})
        return _find_child_text(root, "CurrentLoudness", "0") in ("1", "true", "True")

    def set_loudness(self, enabled: bool) -> bool:
        self.soap_call(
            self.RENDERING_PATH,
            self.RENDERING_SVC,
            "SetLoudness",
            {"InstanceID": 0, "Channel": "Master", "DesiredLoudness": 1 if enabled else 0},
        )
        return enabled

    def get_eq(self, eq_type: str) -> int:
        root = self.soap_call(self.RENDERING_PATH, self.RENDERING_SVC, "GetEQ", {"InstanceID": 0, "EQType": eq_type})
        return int(_find_child_text(root, "CurrentValue", "0"))

    def set_eq(self, eq_type: str, value: int) -> int:
        val = int(value)
        self.soap_call(
            self.RENDERING_PATH,
            self.RENDERING_SVC,
            "SetEQ",
            {"InstanceID": 0, "EQType": eq_type, "DesiredValue": val},
        )
        return val

    # --- AVTransport ---
    def get_transport_info(self) -> Dict[str, str]:
        root = self.soap_call(self.AVT_PATH, self.AVT_SVC, "GetTransportInfo", {"InstanceID": 0})
        return {
            "state": _find_child_text(root, "CurrentTransportState"),
            "status": _find_child_text(root, "CurrentTransportStatus"),
            "speed": _find_child_text(root, "CurrentSpeed"),
        }

    def get_position_info(self) -> Dict[str, Any]:
        root = self.soap_call(self.AVT_PATH, self.AVT_SVC, "GetPositionInfo", {"InstanceID": 0})
        meta_raw = _find_child_text(root, "TrackMetaData")
        parsed_meta = _parse_didl_metadata(meta_raw)
        return {
            "track": _find_child_text(root, "Track"),
            "duration": _find_child_text(root, "TrackDuration"),
            "rel_time": _find_child_text(root, "RelTime"),
            "track_uri": _find_child_text(root, "TrackURI"),
            **parsed_meta,
        }

    def get_media_info(self) -> Dict[str, Any]:
        root = self.soap_call(self.AVT_PATH, self.AVT_SVC, "GetMediaInfo", {"InstanceID": 0})
        meta_raw = _find_child_text(root, "CurrentURIMetaData")
        return {
            "nr_tracks": int(_find_child_text(root, "NrTracks", "0") or "0"),
            "current_uri": _find_child_text(root, "CurrentURI"),
            "meta": _parse_didl_metadata(meta_raw),
        }

    def play(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "Play", {"InstanceID": 0, "Speed": 1})

    def pause(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "Pause", {"InstanceID": 0})

    def stop(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "Stop", {"InstanceID": 0})

    def next_track(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "Next", {"InstanceID": 0})

    def previous_track(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "Previous", {"InstanceID": 0})

    def set_av_transport_uri(self, uri: str, metadata: str = "") -> None:
        self.soap_call(
            self.AVT_PATH,
            self.AVT_SVC,
            "SetAVTransportURI",
            {"InstanceID": 0, "CurrentURI": uri, "CurrentURIMetaData": metadata},
        )

    def become_standalone(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "BecomeCoordinatorOfStandaloneGroup", {"InstanceID": 0})

    def switch_to_spdif(self, rincon: str) -> str:
        uri = f"x-sonos-htastream:{rincon}:spdif"
        self.set_av_transport_uri(uri, "")
        return uri

    def join_group(self, coordinator_rincon: str) -> str:
        uri = f"x-rincon:{coordinator_rincon}"
        self.set_av_transport_uri(uri, "")
        return uri

    def get_sleep_timer(self) -> str:
        root = self.soap_call(self.AVT_PATH, self.AVT_SVC, "GetRemainingSleepTimerDuration", {"InstanceID": 0})
        return _find_child_text(root, "RemainingSleepTimerDuration") or "off"

    def set_sleep_timer(self, duration: str) -> str:
        val = "" if duration.lower() in ("off", "none", "0", "cancel", "") else duration
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "ConfigureSleepTimer", {"InstanceID": 0, "NewSleepTimerDuration": val})
        return val or "off"

    def clear_queue(self) -> None:
        self.soap_call(self.AVT_PATH, self.AVT_SVC, "RemoveAllTracksFromQueue", {"InstanceID": 0})

    # --- DeviceProperties ---
    def get_led_state(self) -> str:
        root = self.soap_call(self.DEVPROP_PATH, self.DEVPROP_SVC, "GetLEDState")
        return _find_child_text(root, "CurrentLEDState", "Unknown")

    def set_led_state(self, on: bool) -> str:
        state = "On" if on else "Off"
        self.soap_call(self.DEVPROP_PATH, self.DEVPROP_SVC, "SetLEDState", {"DesiredLEDState": state})
        return state

    def get_button_lock(self) -> str:
        root = self.soap_call(self.DEVPROP_PATH, self.DEVPROP_SVC, "GetButtonLockState")
        return _find_child_text(root, "CurrentButtonLockState", "Unknown")

    def set_button_lock(self, buttons_enabled: bool) -> str:
        # Sonos ButtonLockState: "Off" = touch buttons unlocked/enabled, "On" = touch buttons locked/disabled
        lock_state = "Off" if buttons_enabled else "On"
        self.soap_call(self.DEVPROP_PATH, self.DEVPROP_SVC, "SetButtonLockState", {"DesiredButtonLockState": lock_state})
        return "on" if buttons_enabled else "off"

    def get_zone_info(self) -> Dict[str, str]:
        root = self.soap_call(self.DEVPROP_PATH, self.DEVPROP_SVC, "GetZoneInfo")
        return {
            "serial_number": _find_child_text(root, "SerialNumber"),
            "software_version": _find_child_text(root, "DisplaySoftwareVersion") or _find_child_text(root, "SoftwareVersion"),
            "hardware_version": _find_child_text(root, "HardwareVersion"),
            "ip_address": _find_child_text(root, "IPAddress"),
            "mac_address": _find_child_text(root, "MACAddress"),
        }

    def get_zone_attributes(self) -> Dict[str, str]:
        root = self.soap_call(self.DEVPROP_PATH, self.DEVPROP_SVC, "GetZoneAttributes")
        return {
            "room_name": _find_child_text(root, "CurrentZoneName"),
            "icon": _find_child_text(root, "CurrentIcon"),
        }

    # --- ZoneGroupTopology ---
    def get_zone_groups(self) -> List[Dict[str, Any]]:
        root = self.soap_call(self.ZGT_PATH, self.ZGT_SVC, "GetZoneGroupState")
        state_xml = _find_child_text(root, "ZoneGroupState")
        if not state_xml:
            return []
        groups: List[Dict[str, Any]] = []
        try:
            zroot = ET.fromstring(state_xml)
        except ET.ParseError:
            return []
        for zg in zroot.iter():
            if _local_name(zg.tag) != "ZoneGroup":
                continue
            coord = zg.attrib.get("Coordinator", "")
            gid = zg.attrib.get("ID", "")
            members: List[Dict[str, Any]] = []
            for m in zg:
                if _local_name(m.tag) != "ZoneGroupMember":
                    continue
                if m.attrib.get("Invisible") == "1":
                    continue
                loc = m.attrib.get("Location", "")
                parsed = urllib.parse.urlparse(loc)
                ip = parsed.hostname or ""
                if parsed.port and parsed.port != 1400:
                    ip = f"{ip}:{parsed.port}"
                uuid = m.attrib.get("UUID", "")
                members.append({
                    "room": m.attrib.get("ZoneName", ""),
                    "uuid": uuid,
                    "ip": ip,
                    "is_coordinator": uuid == coord,
                    "software_version": m.attrib.get("SWGen", ""),
                })
            if members:
                coord_member = next((m for m in members if m["is_coordinator"]), members[0])
                groups.append({
                    "group_id": gid,
                    "coordinator_uuid": coord,
                    "coordinator_room": coord_member["room"],
                    "coordinator_ip": coord_member["ip"],
                    "members": members,
                })
        return groups

    # --- ContentDirectory ---
    def browse(self, object_id: str, start: int = 0, count: int = 100) -> List[Dict[str, str]]:
        root = self.soap_call(
            self.CD_PATH,
            self.CD_SVC,
            "Browse",
            {
                "ObjectID": object_id,
                "BrowseFlag": "BrowseDirectChildren",
                "Filter": "*",
                "StartingIndex": start,
                "RequestedCount": count,
                "SortCriteria": "",
            },
        )
        result_xml = _find_child_text(root, "Result")
        if not result_xml:
            return []
        items: List[Dict[str, str]] = []
        try:
            droot = ET.fromstring(result_xml)
        except ET.ParseError:
            return []
        for elem in droot:
            ln = _local_name(elem.tag)
            if ln not in ("item", "container"):
                continue
            item: Dict[str, str] = {"id": elem.attrib.get("id", "")}
            for child in elem:
                cln = _local_name(child.tag)
                txt = (child.text or "").strip()
                if cln == "title":
                    item["title"] = txt
                elif cln == "res" and txt:
                    item["uri"] = txt
                elif cln == "resMD":
                    item["meta"] = txt
                elif cln == "creator":
                    item["artist"] = txt
                elif cln == "album":
                    item["album"] = txt
                elif cln == "description":
                    item["description"] = txt
            items.append(item)
        return items

    def get_full_status(self) -> Dict[str, Any]:
        zone_info = self.get_zone_info()
        zone_attrs = {}
        try:
            zone_attrs = self.get_zone_attributes()
        except Exception:
            pass
        transport = self.get_transport_info()
        position = self.get_position_info()
        media = self.get_media_info()
        volume = self.get_volume()
        muted = self.get_mute()
        eq: Dict[str, Any] = {}
        for key, fn in (
            ("bass", self.get_bass),
            ("treble", self.get_treble),
            ("loudness", self.get_loudness),
            ("night_mode", lambda: bool(self.get_eq("NightMode"))),
            ("speech_enhancement", lambda: bool(self.get_eq("DialogLevel"))),
            ("dialog_sync", lambda: self.get_eq("AudioDelay")),
            ("sub_enable", lambda: bool(self.get_eq("SubEnable"))),
            ("sub_gain", lambda: self.get_eq("SubGain")),
            ("led", self.get_led_state),
            ("sleep_timer", self.get_sleep_timer),
        ):
            try:
                eq[key] = fn()
            except Exception:
                pass
        return {
            "target": self.target,
            "room": zone_attrs.get("room_name") or "",
            "zone_info": zone_info,
            "volume": volume,
            "muted": muted,
            "transport": transport,
            "position": position,
            "media": media,
            "is_optical_spdif": ":spdif" in (media.get("current_uri") or "") or ":spdif" in (position.get("track_uri") or ""),
            "eq_and_hardware": eq,
        }


# ---------------------------------------------------------------------------
# Smart Cross-Platform IP & Room Discovery
# ---------------------------------------------------------------------------

def _default_room(cfg: Dict[str, Any]) -> str:
    return str(cfg.get("beam_room") or "beam").strip().lower()


def resolve_speaker_ip(cfg: Dict[str, Any], ip: Optional[str] = None, room: Optional[str] = None) -> str:
    if ip:
        return ip.strip()

    # Build ordered probe list: config -> platform defaults -> SSDP
    candidates: List[str] = []
    cfg_ip = str(cfg.get("beam_ip") or "").strip()
    if cfg_ip:
        candidates.append(cfg_ip)
    if IS_MACOS:
        candidates.extend([DEFAULT_MAC_DIRECT_IP, DEFAULT_LAN_IP])
    else:
        candidates.append(DEFAULT_LAN_IP)

    # Deduplicate preserving order
    ordered: List[str] = []
    for c in candidates:
        if c and c not in ordered:
            ordered.append(c)

    seed_ip = ""
    for cand in ordered:
        if _tcp_reachable(cand):
            seed_ip = cand
            break

    if not seed_ip:
        ssdp_ips = ssdp_discover_sonos(timeout=1.5)
        if ssdp_ips:
            seed_ip = ssdp_ips[0]

    if not seed_ip:
        seed_ip = ordered[0] if ordered else DEFAULT_LAN_IP

    # If caller targeted a specific room (other than default), look it up via ZoneGroupTopology
    if room:
        target_room = room.strip().lower()
        rooms: List[str] = []
        why = ""
        try:
            groups = SonosUPnPClient(seed_ip, timeout=3.0).get_zone_groups()
            for g in groups:
                for m in g.get("members", []):
                    if m.get("room", "").strip().lower() == target_room and m.get("ip"):
                        return m["ip"]
            # Substring fallback
            for g in groups:
                for m in g.get("members", []):
                    if target_room in m.get("room", "").strip().lower() and m.get("ip"):
                        return m["ip"]
            rooms = sorted({m.get("room", "") for g in groups for m in g.get("members", [])})
        except Exception as e:
            why = f" ({e})"
        # Only the configured default name may fall back; otherwise "Bedroom" would play on the Beam.
        if target_room != _default_room(cfg):
            raise ValueError(f"Sonos room '{room}' not found{why}. Rooms: {', '.join(rooms) or 'none reported'}.")

    return seed_ip


def find_speaker_in_groups(groups: List[Dict[str, Any]], room: Optional[str] = None, ip: Optional[str] = None) -> Optional[Dict[str, Any]]:
    all_members = [m for g in groups for m in g.get("members", [])]
    if room:
        low = room.strip().lower()
        for m in all_members:
            if m.get("room", "").strip().lower() == low:
                return m
        for m in all_members:
            if low in m.get("room", "").strip().lower():
                return m
    if ip:
        host, _ = _split_host_port(ip)
        for m in all_members:
            mh, _ = _split_host_port(m.get("ip", ""))
            if mh == host:
                return m
    if room or (ip and len(all_members) != 1):
        return None
    return all_members[0] if all_members else None


def run_sonoscli(
    args: List[str],
    room: Optional[str] = None,
    ip: Optional[str] = None,
    as_json: bool = False,
    timeout: float = 12.0,
) -> Any:
    if not SONOS_CLI:
        raise RuntimeError("sonoscli (`sonos`) is not installed")
    cfg = load_beam_cfg()
    cmd = [SONOS_CLI] + args
    if ip:
        cmd.extend(["--ip", ip])
    elif room:
        cmd.extend(["--name", room])
    else:
        cmd.extend(["--ip", resolve_speaker_ip(cfg)])
    if as_json:
        cmd.extend(["--format", "json"])
    out = run_cmd(cmd, timeout=timeout)
    if as_json and out:
        try:
            return json.loads(out)
        except Exception:
            return out
    return out


def _parse_bool_toggle(val: Optional[str], current: bool) -> bool:
    if val is None or val.strip() == "" or val.strip().lower() == "toggle":
        return not current
    low = val.strip().lower()
    if low in ("on", "1", "true", "yes", "enable", "enabled"):
        return True
    if low in ("off", "0", "false", "no", "disable", "disabled"):
        return False
    raise ValueError(f"Expected on/off/toggle, got '{val}'")


def _parse_volume_value(val: Any, current_vol: Optional[int] = None) -> int:
    s = str(val).strip()
    if not s:
        raise ValueError("Volume value cannot be empty")
    if s[0] in ("+", "-"):
        try:
            delta = int(s)
        except ValueError as exc:
            raise ValueError(f"Invalid relative volume delta '{s}'") from exc
        if current_vol is None:
            raise ValueError("Current volume required to compute relative delta")
        return max(0, min(100, current_vol + delta))
    try:
        num = int(s)
    except ValueError as exc:
        raise ValueError(f"Invalid volume '{s}' (expected 0-100 or +N/-N)") from exc
    return max(0, min(100, num))


def _apply_builtin_preset(client: SonosUPnPClient, preset_name: str) -> Dict[str, Any]:
    key = preset_name.strip().lower()
    if key not in BUILTIN_DSP_PRESETS:
        raise ValueError(f"Unknown preset '{preset_name}'. Available built-in presets: {', '.join(sorted(BUILTIN_DSP_PRESETS))}")
    spec = BUILTIN_DSP_PRESETS[key]
    applied: Dict[str, Any] = {"preset": key, "backend": "upnp_soap"}
    applied["bass"] = client.set_bass(spec["bass"])
    applied["treble"] = client.set_treble(spec["treble"])
    applied["loudness"] = client.set_loudness(spec["loudness"])
    try:
        client.set_eq("NightMode", 1 if spec["night"] else 0)
        applied["night"] = spec["night"]
    except Exception:
        pass
    try:
        client.set_eq("DialogLevel", 1 if spec["speech"] else 0)
        applied["speech"] = spec["speech"]
    except Exception:
        pass
    return applied


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "sonos_status",
        "description": "Get live status of your Sonos Beam (or any LAN Sonos speaker) natively via UPnP/SOAP across Windows, macOS, and Linux, enriched with sonos-beam / BeamWin / sonoscli when installed. Set discover=true to list all LAN speakers & groups.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "discover": {"type": "boolean", "default": False, "description": "Also discover all Sonos speakers & multi-room groups on the LAN."},
                "room": {"type": "string", "description": "Optional speaker room name (default: beam)."},
                "ip": {"type": "string", "description": "Optional speaker IP override (e.g. 192.168.1.50 or 10.99.42.2)."},
            },
        },
    },
    {
        "name": "sonos_volume",
        "description": "Get, set, step (+N/-N), smoothly ramp volume (0-100 via UPnP RampToVolume), or mute/unmute/toggle Sonos Beam or any Sonos room.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set", "ramp", "mute", "unmute", "toggle_mute"], "default": "get"},
                "value": {"type": "string", "description": "Volume 0-100 or relative delta like '+5' or '-5' (required for set/ramp)."},
                "room": {"type": "string", "description": "Optional speaker room name (default: beam)."},
                "ip": {"type": "string", "description": "Optional speaker IP override."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "sonos_playback",
        "description": "Control Sonos playback (play, pause, stop, next, prev, ungroup) or switch host/Beam audio routing (tv/optical SPDIF, speakers, headphones, toggle).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["play", "pause", "stop", "next", "prev", "tv", "speakers", "headphones", "toggle", "ungroup"],
                },
                "room": {"type": "string", "description": "Optional speaker room name (default: beam)."},
                "ip": {"type": "string", "description": "Optional speaker IP override."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "sonos_eq_and_hardware",
        "description": "Configure Sonos DSP/EQ and hardware toggles natively over UPnP/SOAP: bass (-10..10), treble (-10..10), height (-10..10), loudness (on/off/toggle), night (on/off/toggle), speech (on/off/toggle), dialog (0-5 ms sync), sub_enable (on/off), sub_gain (-15..15), preset (flat/music/movie/night/speech), led (on/off), buttons (on/off), sleep (off or HH:MM:SS), autoplay, ir.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "setting": {
                    "type": "string",
                    "enum": ["bass", "treble", "height", "loudness", "night", "speech", "dialog", "sub_enable", "sub_gain", "autoplay", "preset", "led", "buttons", "ir", "sleep"],
                },
                "value": {"type": "string", "description": "Setting value (omit to query or toggle where supported)."},
                "room": {"type": "string", "description": "Optional speaker room name (default: beam)."},
                "ip": {"type": "string", "description": "Optional speaker IP override."},
            },
            "required": ["setting"],
        },
    },
    {
        "name": "sonos_favorites_and_media",
        "description": "Browse or play Sonos Favorites (UPnP ContentDirectory FV:2), play a URL/URI, inspect/clear playback queue, or list/apply saved sonoscli scenes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["favorites_list", "favorites_open", "play_url", "play_uri", "queue_list", "queue_clear", "scene_list", "scene_apply"],
                },
                "target": {"type": "string", "description": "Favorite title/index, URL, URI, or scene name."},
                "room": {"type": "string", "description": "Optional speaker room name (default: beam)."},
                "ip": {"type": "string", "description": "Optional speaker IP override."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "sonos_group",
        "description": "Inspect or modify Sonos multi-room speaker groups natively via ZoneGroupTopology/AVTransport (status, join, unjoin, party, solo).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "join", "unjoin", "party", "solo"]},
                "room": {"type": "string", "description": "Target speaker room name."},
                "to": {"type": "string", "description": "Coordinator room name (for join)."},
                "ip": {"type": "string", "description": "Optional speaker IP override."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "sonos_announce",
        "description": "Trigger a chime, TTS announcement, DSP preset, or audio URI notification on Sonos Beam (uses BeamWin.exe on Windows, sonos-beam on macOS, or native UPnP play_uri/DSP fallback).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["chime", "tts", "preset", "uri"], "default": "chime"},
                "text": {"type": "string", "description": "Spoken message text (for action='tts')."},
                "preset": {"type": "string", "description": "Preset name such as flat/music/movie/night/speech (for action='preset')."},
                "uri": {"type": "string", "description": "Audio stream/file URI (for action='uri' or custom chime)."},
                "volume": {"type": "integer", "description": "Optional volume (0-100) to set for the announcement."},
                "room": {"type": "string", "description": "Optional speaker room name (default: beam)."},
                "ip": {"type": "string", "description": "Optional speaker IP override."},
            },
            "required": ["action"],
        },
    },
]


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_beam_cfg()
    ip_arg = args.get("ip")
    room = args.get("room")
    target_ip = resolve_speaker_ip(cfg, ip=ip_arg, room=room)
    client = SonosUPnPClient(target_ip)
    # Without an address the helper apps act on the default Beam, so say so when it is another speaker.
    other_room = bool(room) and room.strip().lower() != _default_room(cfg)
    beam_ip_args = ["--ip", target_ip] if ip_arg or other_room else []
    default_ip = not ip_arg or _split_host_port(str(ip_arg))[0] == _split_host_port(str(cfg.get("beam_ip") or ""))[0]
    beam_win = BEAM_WIN if default_ip and not other_room else None  # BeamWin.exe cannot be given an address.

    if name == "sonos_status":
        result: Dict[str, Any] = {"platform": sys.platform, "resolved_ip": target_ip}
        succeeded = 0

        try:
            result["upnp_status"] = client.get_full_status()
            succeeded += 1
        except Exception as e:
            result["upnp_status_error"] = str(e)

        if SONOS_BEAM:
            try:
                beam_cmd = [SONOS_BEAM, "--json"]
                beam_cmd.extend(beam_ip_args)
                beam_cmd.append("status")
                result["beam_and_coreaudio"] = json.loads(run_cmd(beam_cmd, timeout=10.0))
                succeeded += 1
            except Exception as e:
                result["beam_and_coreaudio_error"] = str(e)
        elif BEAM_WIN:
            try:
                bw_out = run_cmd([BEAM_WIN, "status"], timeout=8.0)
                try:
                    result["beamwin_status"] = json.loads(bw_out)
                except Exception:
                    result["beamwin_status"] = bw_out
                succeeded += 1
            except Exception as e:
                result["beamwin_status_error"] = str(e)

        if SONOS_CLI:
            try:
                result["sonoscli_status"] = run_sonoscli(["status"], room=room, ip=target_ip, as_json=True)
                succeeded += 1
            except Exception as e:
                result["sonoscli_status_error"] = str(e)

        if args.get("discover"):
            discovered: Dict[str, Any] = {}
            try:
                discovered["zone_groups"] = client.get_zone_groups()
            except Exception as e:
                discovered["zone_groups_error"] = str(e)
            ssdp_ips = ssdp_discover_sonos(timeout=1.5)
            if ssdp_ips:
                discovered["ssdp_ips"] = ssdp_ips
            if SONOS_CLI:
                try:
                    discovered["sonoscli_discover"] = json.loads(run_cmd([SONOS_CLI, "discover", "--format", "json"], timeout=10.0))
                except Exception as e:
                    discovered["sonoscli_discover_error"] = str(e)
            result["discovered_speakers"] = discovered

        resp: Dict[str, Any] = {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]}
        if succeeded == 0:
            resp["isError"] = True
        return resp

    if name == "sonos_volume":
        act = args.get("action")
        val = args.get("value")
        if act not in ("get", "set", "ramp", "mute", "unmute", "toggle_mute"):
            raise ValueError(f"Unsupported volume action: {act}")
        if act in ("set", "ramp") and (val is None or str(val).strip() == ""):
            raise ValueError(f"value is required for action='{act}'")

        if act == "get":
            vol = client.get_volume()
            muted = client.get_mute()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "volume": vol, "muted": muted}, indent=2)}]}
        if act == "set":
            cur = client.get_volume() if str(val).strip()[:1] in ("+", "-") else None
            desired = _parse_volume_value(val, cur)
            final_v = client.set_volume(desired)
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "volume": final_v}, indent=2)}]}
        if act == "ramp":
            cur = client.get_volume() if str(val).strip()[:1] in ("+", "-") else None
            desired = _parse_volume_value(val, cur)
            ramped = client.ramp_to_volume(desired)
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, **ramped}, indent=2)}]}
        if act == "mute":
            client.set_mute(True)
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "muted": True}, indent=2)}]}
        if act == "unmute":
            client.set_mute(False)
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "muted": False}, indent=2)}]}
        if act == "toggle_mute":
            new_mute = not client.get_mute()
            client.set_mute(new_mute)
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "muted": new_mute}, indent=2)}]}

    if name == "sonos_playback":
        act = args.get("action")
        if act == "play":
            client.play()
            return {"content": [{"type": "text", "text": f"Playing on {target_ip}"}]}
        if act == "pause":
            client.pause()
            return {"content": [{"type": "text", "text": f"Paused on {target_ip}"}]}
        if act == "stop":
            client.stop()
            return {"content": [{"type": "text", "text": f"Stopped on {target_ip}"}]}
        if act == "next":
            client.next_track()
            return {"content": [{"type": "text", "text": f"Skipped to next track on {target_ip}"}]}
        if act == "prev":
            client.previous_track()
            return {"content": [{"type": "text", "text": f"Returned to previous track on {target_ip}"}]}
        if act == "ungroup":
            client.become_standalone()
            return {"content": [{"type": "text", "text": f"Ungrouped {target_ip} into standalone coordinator"}]}
        if act in ("tv", "speakers", "headphones", "toggle"):
            # Use OS-native audio switcher enhancer when installed
            if SONOS_BEAM:
                cmd = [SONOS_BEAM] + beam_ip_args + [act]
                out = run_cmd(cmd)
                return {"content": [{"type": "text", "text": out or f"Executed {act} via sonos-beam"}]}
            if beam_win:
                out = run_cmd([beam_win, act])
                return {"content": [{"type": "text", "text": out or f"Executed {act} via BeamWin"}]}
            if act == "tv":
                rincon = str(cfg.get("beam_rincon") or DEFAULT_RINCON)
                try:
                    groups = client.get_zone_groups()
                    match = find_speaker_in_groups(groups, room=room, ip=target_ip)
                    if match and match.get("uuid"):
                        rincon = match["uuid"]
                except Exception:
                    pass
                uri = client.switch_to_spdif(rincon)
                return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "action": "tv", "spdif_uri": uri, "backend": "upnp_soap"}, indent=2)}]}
            raise RuntimeError(
                f"Host audio output switching ('{act}') requires sonos-beam (macOS) or BeamWin.exe (Windows). "
                "Sonos speaker UPnP transport actions (tv/play/pause/stop/next/prev/ungroup) work natively."
            )
        raise ValueError(f"Unsupported playback action: {act}")

    if name == "sonos_eq_and_hardware":
        setting = args.get("setting")
        val = args.get("value")
        has_val = val is not None and str(val).strip() != ""

        if setting == "bass":
            res_val = client.set_bass(int(val)) if has_val else client.get_bass()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "bass": res_val}, indent=2)}]}
        if setting == "treble":
            res_val = client.set_treble(int(val)) if has_val else client.get_treble()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "treble": res_val}, indent=2)}]}
        if setting == "height":
            res_val = client.set_eq("HeightChannelLevel", max(-10, min(10, int(val)))) if has_val else client.get_eq("HeightChannelLevel")
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "height": res_val}, indent=2)}]}
        if setting == "loudness":
            cur = client.get_loudness()
            res_val = client.set_loudness(_parse_bool_toggle(str(val), cur)) if has_val else cur
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "loudness": res_val}, indent=2)}]}
        if setting == "night":
            cur = bool(client.get_eq("NightMode"))
            if has_val:
                nxt = _parse_bool_toggle(str(val), cur)
                client.set_eq("NightMode", 1 if nxt else 0)
                cur = nxt
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "night": cur}, indent=2)}]}
        if setting == "speech":
            cur = bool(client.get_eq("DialogLevel"))
            if has_val:
                nxt = _parse_bool_toggle(str(val), cur)
                client.set_eq("DialogLevel", 1 if nxt else 0)
                cur = nxt
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "speech": cur}, indent=2)}]}
        if setting == "dialog":
            if has_val:
                clamped = max(0, min(5, int(val)))
                client.set_eq("AudioDelay", clamped)
                res_val = clamped
            else:
                res_val = client.get_eq("AudioDelay")
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "dialog_sync": res_val}, indent=2)}]}
        if setting == "sub_enable":
            cur = bool(client.get_eq("SubEnable"))
            if has_val:
                nxt = _parse_bool_toggle(str(val), cur)
                client.set_eq("SubEnable", 1 if nxt else 0)
                cur = nxt
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "sub_enable": cur}, indent=2)}]}
        if setting == "sub_gain":
            if has_val:
                clamped = max(-15, min(15, int(val)))
                client.set_eq("SubGain", clamped)
                res_val = clamped
            else:
                res_val = client.get_eq("SubGain")
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "sub_gain": res_val}, indent=2)}]}
        if setting == "led":
            if has_val:
                cur_on = client.get_led_state().lower() == "on"
                state = client.set_led_state(_parse_bool_toggle(str(val), cur_on))
            else:
                state = client.get_led_state()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "led": state}, indent=2)}]}
        if setting == "buttons":
            if has_val:
                cur_enabled = client.get_button_lock().lower() != "on"
                state = client.set_button_lock(_parse_bool_toggle(str(val), cur_enabled))
            else:
                state = "off" if client.get_button_lock().lower() == "on" else "on"
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "buttons": state}, indent=2)}]}
        if setting == "sleep":
            res_val = client.set_sleep_timer(str(val).strip()) if has_val else client.get_sleep_timer()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "sleep_timer": res_val}, indent=2)}]}
        if setting == "preset":
            if not has_val:
                return {"content": [{"type": "text", "text": json.dumps({"available_presets": sorted(BUILTIN_DSP_PRESETS)}, indent=2)}]}
            if SONOS_BEAM:
                cmd = [SONOS_BEAM] + beam_ip_args + ["preset", str(val)]
                try:
                    return {"content": [{"type": "text", "text": run_cmd(cmd)}]}
                except Exception:
                    pass
            if beam_win:
                try:
                    return {"content": [{"type": "text", "text": run_cmd([beam_win, "preset", str(val)])}]}
                except Exception:
                    pass
            return {"content": [{"type": "text", "text": json.dumps(_apply_builtin_preset(client, str(val)), indent=2)}]}
        if setting in ("autoplay", "ir"):
            if SONOS_BEAM:
                cmd = [SONOS_BEAM] + beam_ip_args + [setting]
                if has_val:
                    cmd.append(str(val))
                return {"content": [{"type": "text", "text": run_cmd(cmd)}]}
            if beam_win:
                cmd = [beam_win, setting] + ([str(val)] if has_val else [])
                return {"content": [{"type": "text", "text": run_cmd(cmd)}]}
            if setting == "autoplay" and not has_val:
                root = client.soap_call(client.DEVPROP_PATH, client.DEVPROP_SVC, "GetAutoplayRoomUUID", {"Source": "TV"})
                return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "autoplay_room_uuid": _find_child_text(root, "RoomUUID")}, indent=2)}]}
            raise RuntimeError(f"Setting '{setting}' requires sonos-beam (macOS) or BeamWin.exe (Windows) on this host.")
        raise ValueError(f"Unsupported EQ/hardware setting: {setting}")

    if name == "sonos_favorites_and_media":
        act = args.get("action")
        target = args.get("target")
        if act in ("favorites_open", "play_url", "scene_apply") and str(target or "").startswith("-"):
            raise ValueError("target must not start with '-'")
        if act == "favorites_list":
            favs = client.browse("FV:2", start=0, count=100)
            slim = [{"index": i + 1, "title": f.get("title", ""), "uri": f.get("uri", ""), "description": f.get("description", "")} for i, f in enumerate(favs)]
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "count": len(slim), "favorites": slim}, indent=2)}]}
        if act == "favorites_open":
            if not target:
                raise ValueError("target required for favorites_open")
            favs = client.browse("FV:2", start=0, count=100)
            chosen = None
            t_str = str(target).strip()
            if t_str.isdigit():
                idx = int(t_str) - 1
                if 0 <= idx < len(favs):
                    chosen = favs[idx]
            if not chosen:
                low = t_str.lower()
                chosen = next((f for f in favs if f.get("title", "").lower() == low), None)
            if not chosen:
                low = t_str.lower()
                chosen = next((f for f in favs if low in f.get("title", "").lower()), None)
            if not chosen or not chosen.get("uri"):
                if SONOS_CLI:
                    return {"content": [{"type": "text", "text": str(run_sonoscli(["favorites", "open", t_str], room=room, ip=target_ip))}]}
                raise ValueError(f"Favorite '{target}' not found in Sonos Favorites (FV:2).")
            client.set_av_transport_uri(chosen["uri"], chosen.get("meta", ""))
            client.play()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "opened": chosen.get("title"), "uri": chosen.get("uri")}, indent=2)}]}
        if act == "play_url":
            if not target:
                raise ValueError("target URL required for play_url")
            if SONOS_CLI:
                try:
                    out = run_sonoscli(["play-url", target], room=room, ip=target_ip, timeout=20.0)
                    return {"content": [{"type": "text", "text": str(out)}]}
                except Exception:
                    pass
            client.set_av_transport_uri(target, "")
            client.play()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "playing_url": target, "backend": "upnp_soap"}, indent=2)}]}
        if act == "play_uri":
            if not target:
                raise ValueError("target URI required for play_uri")
            client.set_av_transport_uri(target, "")
            client.play()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "playing_uri": target, "backend": "upnp_soap"}, indent=2)}]}
        if act == "queue_list":
            items = client.browse("Q:0", start=0, count=100)
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "count": len(items), "queue": items}, indent=2)}]}
        if act == "queue_clear":
            client.clear_queue()
            return {"content": [{"type": "text", "text": f"Cleared playback queue on {target_ip}"}]}
        if act == "scene_list":
            out = run_sonoscli(["scene", "list"], room=room, ip=target_ip, as_json=True)
            return {"content": [{"type": "text", "text": json.dumps(out, indent=2) if isinstance(out, (dict, list)) else str(out)}]}
        if act == "scene_apply":
            if not target:
                raise ValueError("target scene name required")
            out = run_sonoscli(["scene", "apply", target], room=room, ip=target_ip)
            return {"content": [{"type": "text", "text": str(out)}]}
        raise ValueError(f"Unsupported media action: {act}")

    if name == "sonos_group":
        act = args.get("action")
        if act == "status":
            groups = client.get_zone_groups()
            return {"content": [{"type": "text", "text": json.dumps({"queried_ip": target_ip, "groups": groups}, indent=2)}]}
        if act == "join":
            to_room = args.get("to")
            if not to_room:
                raise ValueError("'to' coordinator room name is required for action='join'")
            groups = client.get_zone_groups()
            coord = find_speaker_in_groups(groups, room=to_room)
            if not coord or not coord.get("uuid"):
                raise ValueError(f"Coordinator room '{to_room}' not found in Sonos topology.")
            member = find_speaker_in_groups(groups, room=room, ip=target_ip)
            member_ip = (member or {}).get("ip") or target_ip
            uri = SonosUPnPClient(member_ip).join_group(coord["uuid"])
            return {"content": [{"type": "text", "text": json.dumps({"joined_ip": member_ip, "coordinator": coord["room"], "uri": uri}, indent=2)}]}
        if act in ("unjoin", "solo"):
            client.become_standalone()
            return {"content": [{"type": "text", "text": f"Set {target_ip} as standalone coordinator ({act})"}]}
        if act == "party":
            groups = client.get_zone_groups()
            coord = find_speaker_in_groups(groups, room=None if ip_arg or not other_room else room, ip=target_ip)
            if not coord:  # A directly wired Beam is reached on an address the topology does not list.
                coord = next((m for g in groups for m in g.get("members", []) if m.get("uuid") == cfg.get("beam_rincon")), None)
            if not coord or not coord.get("uuid"):
                raise ValueError("Unable to identify coordinator speaker for party mode.")
            joined: List[str] = []
            errors: Dict[str, str] = {}
            for g in groups:
                for m in g.get("members", []):
                    if m.get("uuid") == coord["uuid"] or not m.get("ip"):
                        continue
                    try:
                        SonosUPnPClient(m["ip"]).join_group(coord["uuid"])
                        joined.append(m["room"])
                    except Exception as e:
                        errors[m.get("room", m["ip"])] = str(e)
            return {"content": [{"type": "text", "text": json.dumps({"coordinator": coord["room"], "joined": joined, "errors": errors}, indent=2)}]}
        raise ValueError(f"Unsupported group action: {act}")

    if name == "sonos_announce":
        act = args.get("action", "chime")
        vol = args.get("volume")
        if act == "preset":
            preset_name = args.get("preset") or args.get("text")
            if not preset_name:
                raise ValueError("preset name is required for action='preset'")
            if beam_win:
                try:
                    out = run_cmd([beam_win, "preset", str(preset_name)])
                    return {"content": [{"type": "text", "text": out or f"Applied preset '{preset_name}' via BeamWin"}]}
                except Exception:
                    pass
            if SONOS_BEAM:
                try:
                    cmd = [SONOS_BEAM] + beam_ip_args + ["preset", str(preset_name)]
                    out = run_cmd(cmd)
                    return {"content": [{"type": "text", "text": out or f"Applied preset '{preset_name}' via sonos-beam"}]}
                except Exception:
                    pass
            return {"content": [{"type": "text", "text": json.dumps(_apply_builtin_preset(client, str(preset_name)), indent=2)}]}

        if act == "uri":
            uri = args.get("uri")
            if not uri:
                raise ValueError("uri is required for action='uri'")
            if vol is not None:
                client.set_volume(int(vol))
            client.set_av_transport_uri(uri, "")
            client.play()
            return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "announced_uri": uri, "volume": vol, "backend": "upnp_soap"}, indent=2)}]}

        if act == "chime":
            if beam_win:
                cmd = [beam_win, "chime"]
                if vol is not None:
                    cmd.extend(["--volume", str(int(vol))])
                return {"content": [{"type": "text", "text": run_cmd(cmd) or "Played chime via BeamWin"}]}
            if SONOS_BEAM:
                cmd = [SONOS_BEAM] + beam_ip_args + ["chime"]
                return {"content": [{"type": "text", "text": run_cmd(cmd) or "Played chime via sonos-beam"}]}
            if args.get("uri"):
                if vol is not None:
                    client.set_volume(int(vol))
                client.set_av_transport_uri(args["uri"], "")
                client.play()
                return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "chime_uri": args["uri"], "backend": "upnp_soap"}, indent=2)}]}
            raise RuntimeError("No chime enhancer (BeamWin.exe / sonos-beam) installed; pass `uri` to play a custom chime over native UPnP.")

        if act == "tts":
            text = (args.get("text") or "").strip()
            if not text:
                raise ValueError("text is required for action='tts'")
            if text.startswith("-"):
                text = f" {text}"  # The helper apps would read "-5 degrees" as an option.
            if beam_win:
                cmd = [beam_win, "tts", text]
                if vol is not None:
                    cmd.extend(["--volume", str(int(vol))])
                return {"content": [{"type": "text", "text": run_cmd(cmd, timeout=25.0) or f"Spoke TTS via BeamWin"}]}
            if SONOS_BEAM:
                cmd = [SONOS_BEAM] + beam_ip_args + ["tts", text]
                return {"content": [{"type": "text", "text": run_cmd(cmd, timeout=25.0) or f"Spoke TTS via sonos-beam"}]}
            if args.get("uri"):
                if vol is not None:
                    client.set_volume(int(vol))
                client.set_av_transport_uri(args["uri"], "")
                client.play()
                return {"content": [{"type": "text", "text": json.dumps({"target": target_ip, "tts_uri": args["uri"], "backend": "upnp_soap"}, indent=2)}]}
            raise RuntimeError("TTS synthesis requires BeamWin.exe (Windows) or sonos-beam (macOS), or pass a pre-rendered audio `uri` for native UPnP playback.")

        raise ValueError(f"Unsupported announce action: {act}")

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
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


def main() -> None:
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
                pv = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                negotiated = pv if pv in SUPPORTED_PROTOCOLS else "2025-03-26"
                _write_msg({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": negotiated,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "sonos-bridge", "version": SERVER_VERSION},
                        "instructions": "Local zero-cloud Sonos control over UPnP/SOAP (Windows, macOS, Linux) with optional BeamWin / sonos-beam / sonoscli enhancers.",
                    },
                }, use_cl)
            elif method == "ping":
                _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {}}, use_cl)
            elif method == "tools/list":
                _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}, use_cl)
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    res = handle_tool(params.get("name", ""), params.get("arguments") or {})
                except Exception as exc:
                    res = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
                _write_msg({"jsonrpc": "2.0", "id": req_id, "result": res}, use_cl)
            elif method == "resources/list":
                _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}, use_cl)
            elif method == "prompts/list":
                _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}, use_cl)
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


if __name__ == "__main__":
    main()
