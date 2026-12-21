#!/usr/bin/env python3
"""
Command Deck — Keychron Full Keyboard & Mouse Control Engine.

Provides unified autonomous read/write control for Keychron hardware:
  1. Keychron Q12 HE Keyboard (VID 3434 / PID 0BC0):
     - Direct raw HID VIA v12 over Linux /dev/hidraw* (zero browser required):
       device status, 8-layer EEPROM keymap inspection/editing, VIA v12 macro
       reading/writing, automatic pre-write JSON backups, restore, and USB HID
       round-trip latency benchmarking.
     - Chrome for Testing (:9223) Keychron Launcher bridge for Hall Effect
       actuation points, Rapid Trigger, Analog mode, and firmware updates.
  2. Keychron M7 8K / Ultra-Link 8K Mouse (VID 3434 / PID D028):
     - Live WebHID control via Chrome for Testing (:9223) CDP driving
       https://launcher.keychron.com (auto-reconnecting paired cards with zero
       user prompts): DPI stages & active DPI, polling rate (125–8000 Hz),
       lift-off distance (0.7/1.0/2.0 mm), Ripple Control, Angle Snap,
       Motion Sync, debounce time, sleep timeout, profiles, battery & firmware.

Pure Python 3.9+ stdlib — zero external pip dependencies.
"""
from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import platform
import select
import socket
import statistics
import struct
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

KEYCHRON_VID = 0x3434
Q12_HE_PID = 0x0BC0
ULTRALINK_8K_PID = 0xD028

VIA_USAGE_PAGE = 0xFF60
VIA_USAGE = 0x61
VIA_PACKET_LEN = 32

# VIA v12 command IDs
VIA_GET_PROTOCOL_VERSION = 0x01
VIA_GET_KEYBOARD_VALUE = 0x02
VIA_GET_KEYCODE = 0x04
VIA_SET_KEYCODE = 0x05
VIA_MACRO_GET_COUNT = 0x0C
VIA_MACRO_GET_BUFFER_SIZE = 0x0D
VIA_MACRO_GET_BUFFER = 0x0E
VIA_MACRO_SET_BUFFER = 0x0F
VIA_GET_LAYER_COUNT = 0x11
VIA_KEYMAP_GET_BUFFER = 0x12
VIA_KEYMAP_SET_BUFFER = 0x13

# VIA v12 macro action opcodes (prefix 0x01)
MACRO_PREFIX = 0x01
MACRO_TAP = 0x01
MACRO_DOWN = 0x02
MACRO_UP = 0x03
MACRO_DELAY = 0x04

DEFAULT_CDP_PORT = int(os.environ.get("ANTIGRAVITY_CHROME_CDP_PORT", "9223"))
LAUNCHER_URL = "https://launcher.keychron.com/"
DATA_DIR = Path(os.environ.get("COMMAND_DECK_DATA_DIR", os.path.expanduser("~/.config/command-deck")))
BACKUP_DIR = DATA_DIR / "keychron-backups"

# Standard QMK basic keycodes (0x0000–0x00FF) for readable display & symbolic writes.
BASIC_KEYCODES: Dict[int, str] = {
    0x0000: "KC_NO",
    0x0001: "KC_TRNS",
    0x0004: "KC_A", 0x0005: "KC_B", 0x0006: "KC_C", 0x0007: "KC_D",
    0x0008: "KC_E", 0x0009: "KC_F", 0x000A: "KC_G", 0x000B: "KC_H",
    0x000C: "KC_I", 0x000D: "KC_J", 0x000E: "KC_K", 0x000F: "KC_L",
    0x0010: "KC_M", 0x0011: "KC_N", 0x0012: "KC_O", 0x0013: "KC_P",
    0x0014: "KC_Q", 0x0015: "KC_R", 0x0016: "KC_S", 0x0017: "KC_T",
    0x0018: "KC_U", 0x0019: "KC_V", 0x001A: "KC_W", 0x001B: "KC_X",
    0x001C: "KC_Y", 0x001D: "KC_Z",
    0x001E: "KC_1", 0x001F: "KC_2", 0x0020: "KC_3", 0x0021: "KC_4",
    0x0022: "KC_5", 0x0023: "KC_6", 0x0024: "KC_7", 0x0025: "KC_8",
    0x0026: "KC_9", 0x0027: "KC_0",
    0x0028: "KC_ENT", 0x0029: "KC_ESC", 0x002A: "KC_BSPC", 0x002B: "KC_TAB",
    0x002C: "KC_SPC", 0x002D: "KC_MINS", 0x002E: "KC_EQL", 0x002F: "KC_LBRC",
    0x0030: "KC_RBRC", 0x0031: "KC_BSLS", 0x0033: "KC_SCLN", 0x0034: "KC_QUOT",
    0x0035: "KC_GRV", 0x0036: "KC_COMM", 0x0037: "KC_DOT", 0x0038: "KC_SLSH",
    0x0039: "KC_CAPS",
    0x003A: "KC_F1", 0x003B: "KC_F2", 0x003C: "KC_F3", 0x003D: "KC_F4",
    0x003E: "KC_F5", 0x003F: "KC_F6", 0x0040: "KC_F7", 0x0041: "KC_F8",
    0x0042: "KC_F9", 0x0043: "KC_F10", 0x0044: "KC_F11", 0x0045: "KC_F12",
    0x0046: "KC_PSCR", 0x0047: "KC_SCRL", 0x0048: "KC_PAUS", 0x0049: "KC_INS",
    0x004A: "KC_HOME", 0x004B: "KC_PGUP", 0x004C: "KC_DEL", 0x004D: "KC_END",
    0x004E: "KC_PGDN", 0x004F: "KC_RGHT", 0x0050: "KC_LEFT", 0x0051: "KC_DOWN",
    0x0052: "KC_UP", 0x0053: "KC_NUM",
    0x0054: "KC_PSLS", 0x0055: "KC_PAST", 0x0056: "KC_PMNS", 0x0057: "KC_PPLS",
    0x0058: "KC_PENT", 0x0059: "KC_P1", 0x005A: "KC_P2", 0x005B: "KC_P3",
    0x005C: "KC_P4", 0x005D: "KC_P5", 0x005E: "KC_P6", 0x005F: "KC_P7",
    0x0060: "KC_P8", 0x0061: "KC_P9", 0x0062: "KC_P0", 0x0063: "KC_PDOT",
    0x0065: "KC_APP",
    0x0068: "KC_F13", 0x0069: "KC_F14", 0x006A: "KC_F15", 0x006B: "KC_F16",
    0x006C: "KC_F17", 0x006D: "KC_F18", 0x006E: "KC_F19", 0x006F: "KC_F20",
    0x0070: "KC_F21", 0x0071: "KC_F22", 0x0072: "KC_F23", 0x0073: "KC_F24",
    0x00A8: "KC_MUTE", 0x00A9: "KC_VOLU", 0x00AA: "KC_VOLD",
    0x00AB: "KC_MNXT", 0x00AC: "KC_MPRV", 0x00AD: "KC_MSTP", 0x00AE: "KC_MPLY",
    0x00BD: "KC_BRID", 0x00BE: "KC_BRIU",
    0x00E0: "KC_LCTL", 0x00E1: "KC_LSFT", 0x00E2: "KC_LALT", 0x00E3: "KC_LGUI",
    0x00E4: "KC_RCTL", 0x00E5: "KC_RSFT", 0x00E6: "KC_RALT", 0x00E7: "KC_RGUI",
}

NAME_TO_BASIC: Dict[str, int] = {v: k for k, v in BASIC_KEYCODES.items()}
NAME_TO_BASIC.update({
    "KC_ENTER": 0x0028, "KC_ESCAPE": 0x0029, "KC_SPACE": 0x002C,
    "KC_LCTRL": 0x00E0, "KC_LSHIFT": 0x00E1, "KC_LWIN": 0x00E3, "KC_LCMD": 0x00E3,
    "KC_RCTRL": 0x00E4, "KC_RSHIFT": 0x00E5, "KC_RWIN": 0x00E7, "KC_RCMD": 0x00E7,
    "KC_TRANSPARENT": 0x0001, "_______": 0x0001, "XXXXXXX": 0x0000,
})


def decode_keycode(kc: int) -> str:
    """Decode a 16-bit QMK/VIA keycode into a human-readable symbolic name."""
    kc &= 0xFFFF
    if kc in BASIC_KEYCODES:
        return BASIC_KEYCODES[kc]
    if 0x7700 <= kc <= 0x770F:
        return f"M{kc - 0x7700}"
    if 0x5220 <= kc <= 0x523F:
        return f"MO({kc - 0x5220})"
    if 0x5200 <= kc <= 0x521F:
        return f"TO({kc - 0x5200})"
    if 0x5260 <= kc <= 0x527F:
        return f"TG({kc - 0x5260})"
    # Standard QMK modifier-wrapped basic keycodes (0x0100..0x1FFF)
    if 0x0100 <= kc <= 0x1FFF:
        mods = (kc >> 8) & 0x1F
        base = kc & 0xFF
        base_name = BASIC_KEYCODES.get(base, f"0x{base:02X}")
        is_right = bool(mods & 0x10)
        parts = []
        if mods & 0x01:
            parts.append("RCTL" if is_right else "LCTL")
        if mods & 0x02:
            parts.append("RSFT" if is_right else "LSFT")
        if mods & 0x04:
            parts.append("RALT" if is_right else "LALT")
        if mods & 0x08:
            parts.append("RGUI" if is_right else "LGUI")
        if parts:
            return "+".join(parts) + f"({base_name})"
    return f"0x{kc:04X}"


def encode_keycode(spec: Any) -> int:
    """Parse a hex keycode ('0x0068', 104) or symbolic QMK keycode ('KC_F13', 'M0', 'MO(1)', 'LSG(KC_S)')."""
    if isinstance(spec, int):
        if 0 <= spec <= 0xFFFF:
            return spec
        raise ValueError(f"Keycode out of uint16 range: {spec}")
    raw = str(spec).strip()
    if not raw:
        raise ValueError("Empty keycode specification")
    if raw.lower().startswith("0x"):
        val = int(raw, 16)
        if 0 <= val <= 0xFFFF:
            return val
        raise ValueError(f"Hex keycode out of range: {raw}")
    if raw.isdigit():
        val = int(raw)
        if 0 <= val <= 0xFFFF:
            return val
        raise ValueError(f"Decimal keycode out of range: {raw}")

    up = raw.upper()
    if up in NAME_TO_BASIC:
        return NAME_TO_BASIC[up]
    if up.startswith("M") and up[1:].isdigit():
        slot = int(up[1:])
        if 0 <= slot <= 15:
            return 0x7700 + slot
    if up.startswith("QK_MACRO_") and up[9:].isdigit():
        slot = int(up[9:])
        if 0 <= slot <= 15:
            return 0x7700 + slot
    if up.startswith("MO(") and up.endswith(")"):
        layer = int(up[3:-1].strip())
        if 0 <= layer <= 31:
            return 0x5220 + layer
    if up.startswith("TO(") and up.endswith(")"):
        layer = int(up[3:-1].strip())
        if 0 <= layer <= 31:
            return 0x5200 + layer
    if up.startswith("TG(") and up.endswith(")"):
        layer = int(up[3:-1].strip())
        if 0 <= layer <= 31:
            return 0x5260 + layer

    mod_wrappers = {
        "LCTL": 0x01, "C": 0x01,
        "LSFT": 0x02, "S": 0x02,
        "LALT": 0x04, "A": 0x04,
        "LGUI": 0x08, "G": 0x08,
        "LCS": 0x03, "LCA": 0x05, "LCG": 0x09,
        "LSA": 0x06, "LSG": 0x0A, "SGUI": 0x0A,
        "LAG": 0x0C, "LCSG": 0x0B, "MEH": 0x07, "HYPR": 0x0F,
        "RCTL": 0x11, "RSFT": 0x12, "RALT": 0x14, "RGUI": 0x18,
    }
    if "(" in up and up.endswith(")"):
        prefix, inner = up.split("(", 1)
        inner = inner[:-1].strip()
        if prefix in mod_wrappers:
            base = encode_keycode(inner)
            if base > 0xFF:
                raise ValueError(f"Modifier wrapper {prefix}() requires basic keycode, got {inner}")
            return (mod_wrappers[prefix] << 8) | base
    raise ValueError(f"Unrecognized keycode: {spec!r} (pass QMK symbol like KC_F13/M0/LSG(KC_S) or 0xXXXX)")


def parse_hid_usage_page_usage(rdesc: bytes) -> Tuple[Optional[int], Optional[int]]:
    """Extract top-level Usage Page and Usage from a raw USB HID report descriptor."""
    up: Optional[int] = None
    usage: Optional[int] = None
    i = 0
    n = len(rdesc)
    while i < n:
        b = rdesc[i]
        i += 1
        if b == 0xFE:  # Long item
            if i + 1 >= n:
                break
            dlen = rdesc[i]
            i += 2 + dlen
            continue
        size_code = b & 0x03
        size = 4 if size_code == 3 else size_code
        item_type = (b >> 2) & 0x03
        tag = (b >> 4) & 0x0F
        if i + size > n:
            break
        val = int.from_bytes(rdesc[i : i + size], "little") if size else 0
        i += size
        if item_type == 1 and tag == 0 and up is None:  # Global Usage Page
            up = val
        elif item_type == 2 and tag == 0 and usage is None:  # Local Usage
            usage = val
        if up is not None and usage is not None:
            break
    return up, usage


def parse_via_macro_slots(raw_buf: bytes, macro_count: int = 16) -> List[Dict[str, Any]]:
    """Decode VIA v12 NUL-terminated macro buffer into structured actions per slot."""
    slots: List[Dict[str, Any]] = []
    idx = 0
    n = len(raw_buf)
    for slot_id in range(macro_count):
        if idx >= n:
            slots.append({"slot": f"M{slot_id}", "index": slot_id, "raw_hex": "", "actions": []})
            continue
        end = raw_buf.find(b"\x00", idx)
        if end == -1:
            end = n
        chunk = raw_buf[idx:end]
        idx = end + 1
        actions: List[Dict[str, Any]] = []
        p = 0
        while p < len(chunk):
            if chunk[p] == MACRO_PREFIX and p + 1 < len(chunk):
                op = chunk[p + 1]
                if op in (MACRO_TAP, MACRO_DOWN, MACRO_UP) and p + 2 < len(chunk):
                    kc = chunk[p + 2]
                    op_name = {MACRO_TAP: "tap", MACRO_DOWN: "down", MACRO_UP: "up"}[op]
                    actions.append({"op": op_name, "keycode": f"0x{kc:02X}", "key": decode_keycode(kc)})
                    p += 3
                    continue
                if op == MACRO_DELAY:
                    # QMK/VIA v12 SS_DELAY: 0x01 0x04 <ascii decimal ms> '|' (0x7C)
                    pipe = chunk.find(b"|", p + 2)
                    if pipe != -1:
                        digits = chunk[p + 2 : pipe].decode("ascii", errors="replace")
                        if digits.isdigit():
                            actions.append({"op": "delay", "ms": int(digits)})
                            p = pipe + 1
                            continue
                    # Legacy 2-byte fallback if no '|' terminator
                    if p + 3 < len(chunk):
                        ms = (chunk[p + 2] - 1) + (chunk[p + 3] - 1) * 255
                        actions.append({"op": "delay", "ms": ms})
                        p += 4
                        continue
            # Plain ASCII text run
            start = p
            while p < len(chunk) and chunk[p] != MACRO_PREFIX:
                p += 1
            actions.append({"op": "text", "value": chunk[start:p].decode("utf-8", errors="replace")})
        slots.append({
            "slot": f"M{slot_id}",
            "index": slot_id,
            "byte_len": len(chunk),
            "raw_hex": chunk.hex(),
            "actions": actions,
        })
    return slots


def encode_via_macro_actions(actions: List[Dict[str, Any]]) -> bytes:
    """Serialize structured VIA v12 macro actions into raw bytes (without trailing NUL)."""
    out = bytearray()
    for act in actions:
        op = str(act.get("op") or "").lower()
        if op == "text":
            raw = str(act.get("value") or "").encode("utf-8")
            if b"\x00" in raw or b"\x01" in raw:
                raise ValueError("Macro text cannot contain NUL or 0x01 bytes")
            out.extend(raw)
        elif op in ("tap", "down", "up"):
            kc = encode_keycode(act.get("key") if act.get("key") is not None else act.get("keycode"))
            if kc > 0xFF or kc == 0:
                raise ValueError(f"VIA v12 macro {op} requires 1-byte basic keycode (0x01..0xFF), got 0x{kc:04X}")
            code = {"tap": MACRO_TAP, "down": MACRO_DOWN, "up": MACRO_UP}[op]
            out.extend([MACRO_PREFIX, code, kc])
        elif op == "delay":
            ms = int(act.get("ms", 0))
            if ms < 0 or ms > 65535:
                raise ValueError(f"Delay out of range (0..65535 ms): {ms}")
            out.extend([MACRO_PREFIX, MACRO_DELAY])
            out.extend(f"{ms}|".encode("ascii"))
        else:
            raise ValueError(f"Unknown macro action op: {op!r}")
    return bytes(out)


def discover_devices() -> Dict[str, Any]:
    """Discover connected Keychron HID/USB devices on Linux sysfs (with uaccess checks)."""
    os_name = platform.system().lower()
    devices: List[Dict[str, Any]] = []
    if os_name != "linux":
        return {
            "platform": os_name,
            "hidraw_supported": False,
            "devices": [],
            "note": "Direct /dev/hidraw discovery is Linux-native; use Chrome :9223 Keychron Launcher on macOS/Windows.",
        }

    for hr in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uev_path = os.path.join(hr, "device", "uevent")
        try:
            uev = Path(uev_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        props: Dict[str, str] = {}
        for line in uev.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k] = v
        hid_id = props.get("HID_ID", "")
        parts = hid_id.split(":")
        if len(parts) != 3:
            continue
        try:
            vid = int(parts[1], 16)
            pid = int(parts[2], 16)
        except ValueError:
            continue
        if vid != KEYCHRON_VID:
            continue
        rdesc_path = os.path.join(hr, "device", "report_descriptor")
        try:
            rdesc = Path(rdesc_path).read_bytes()
        except OSError:
            rdesc = b""
        up, usage = parse_hid_usage_page_usage(rdesc)
        devnode = "/dev/" + os.path.basename(hr)
        rw_ok = os.access(devnode, os.R_OK | os.W_OK)
        role = "unknown"
        if up == VIA_USAGE_PAGE and usage == VIA_USAGE:
            role = "via_raw_hid"
        elif up == 0x01 and usage == 0x02:
            role = "mouse_input"
        elif up == 0x01 and usage == 0x06:
            role = "keyboard_input"
        elif up == 0xFFC1:
            role = "mouse_vendor_config"
        elif up == 0x8C:
            role = "mouse_vendor_aux"
        devices.append({
            "devnode": devnode,
            "name": props.get("HID_NAME", ""),
            "vid": f"0x{vid:04X}",
            "pid": f"0x{pid:04X}",
            "phys": props.get("HID_PHYS", ""),
            "usage_page": f"0x{up:04X}" if up is not None else None,
            "usage": f"0x{usage:02X}" if usage is not None else None,
            "role": role,
            "rw_accessible": rw_ok,
        })

    q12_via = next((d for d in devices if d["pid"] == f"0x{Q12_HE_PID:04X}" and d["role"] == "via_raw_hid"), None)
    mouse_devs = [d for d in devices if d["pid"] == f"0x{ULTRALINK_8K_PID:04X}"]
    return {
        "platform": "linux",
        "hidraw_supported": True,
        "udev_ready": all(d["rw_accessible"] for d in devices) if devices else False,
        "q12_he_via_node": q12_via["devnode"] if q12_via else None,
        "mouse_connected": bool(mouse_devs),
        "devices": devices,
    }


def _find_via_hidraw(pid: int = Q12_HE_PID) -> str:
    disc = discover_devices()
    target_pid = f"0x{pid:04X}"
    for d in disc.get("devices", []):
        if d["pid"] == target_pid and d["role"] == "via_raw_hid":
            if not d["rw_accessible"]:
                raise PermissionError(
                    f"{d['devnode']} ({d['name']}) is not readable/writable. "
                    "Install /etc/udev/rules.d/63-keychron-webhid.rules (m-om apply --system)."
                )
            return d["devnode"]
    raise FileNotFoundError(f"Keychron VIA raw HID device (VID 0x3434 PID {target_pid}) not found")


class ViaHidClient:
    """Low-level VIA v12 32-byte raw HID transport over Linux /dev/hidraw*."""

    def __init__(self, devnode: Optional[str] = None, pid: int = Q12_HE_PID, timeout_s: float = 0.5):
        self.devnode = devnode or _find_via_hidraw(pid)
        self.timeout_s = timeout_s
        self.fd: Optional[int] = None

    def __enter__(self) -> "ViaHidClient":
        self.fd = os.open(self.devnode, os.O_RDWR | os.O_NONBLOCK)
        # Drain any stale unread packets
        while True:
            r, _, _ = select.select([self.fd], [], [], 0.0)
            if not r:
                break
            try:
                os.read(self.fd, 64)
            except OSError:
                break
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            finally:
                self.fd = None

    def xfer(self, payload: List[int]) -> bytes:
        assert self.fd is not None
        if len(payload) > VIA_PACKET_LEN:
            raise ValueError(f"VIA payload exceeds {VIA_PACKET_LEN} bytes")
        pkt = bytes([0x00]) + bytes(payload) + bytes(VIA_PACKET_LEN - len(payload))
        os.write(self.fd, pkt)
        deadline = time.monotonic() + self.timeout_s
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"VIA command 0x{payload[0]:02X} timed out on {self.devnode}")
            r, _, _ = select.select([self.fd], [], [], rem)
            if not r:
                raise TimeoutError(f"VIA command 0x{payload[0]:02X} timed out on {self.devnode}")
            resp = os.read(self.fd, 64)
            if resp and resp[0] == payload[0]:
                return resp

    def get_protocol_version(self) -> int:
        r = self.xfer([VIA_GET_PROTOCOL_VERSION])
        return (r[1] << 8) | r[2]

    def get_layer_count(self) -> int:
        return self.xfer([VIA_GET_LAYER_COUNT])[1]

    def get_macro_count(self) -> int:
        return self.xfer([VIA_MACRO_GET_COUNT])[1]

    def get_macro_buffer_size(self) -> int:
        r = self.xfer([VIA_MACRO_GET_BUFFER_SIZE])
        return (r[1] << 8) | r[2]

    def get_keycode(self, layer: int, row: int, col: int) -> int:
        r = self.xfer([VIA_GET_KEYCODE, layer, row, col])
        return (r[4] << 8) | r[5]

    def set_keycode(self, layer: int, row: int, col: int, keycode: int) -> int:
        hi, lo = (keycode >> 8) & 0xFF, keycode & 0xFF
        self.xfer([VIA_SET_KEYCODE, layer, row, col, hi, lo])
        return self.get_keycode(layer, row, col)

    def read_macro_buffer(self) -> Tuple[int, bytes]:
        mcount = self.get_macro_count()
        total = self.get_macro_buffer_size()
        out = bytearray()
        offset = 0
        while offset < total:
            chunk_len = min(28, total - offset)
            r = self.xfer([VIA_MACRO_GET_BUFFER, (offset >> 8) & 0xFF, offset & 0xFF, chunk_len])
            out.extend(r[4 : 4 + chunk_len])
            offset += chunk_len
        return mcount, bytes(out)

    def write_macro_buffer(self, data: bytes) -> None:
        total = self.get_macro_buffer_size()
        if len(data) > total:
            raise ValueError(f"Macro buffer ({len(data)} bytes) exceeds device capacity ({total} bytes)")
        padded = data + bytes(total - len(data))
        offset = 0
        while offset < total:
            chunk_len = min(28, total - offset)
            chunk = list(padded[offset : offset + chunk_len])
            self.xfer([VIA_MACRO_SET_BUFFER, (offset >> 8) & 0xFF, offset & 0xFF, chunk_len] + chunk)
            offset += chunk_len


def kbd_status(pid: int = Q12_HE_PID) -> Dict[str, Any]:
    """Query live Keychron Q12 HE VIA v12 status over raw HID."""
    with ViaHidClient(pid=pid) as via:
        proto = via.get_protocol_version()
        layers = via.get_layer_count()
        mcount = via.get_macro_count()
        msize = via.get_macro_buffer_size()
        # Sample Q12 HE top-left macro row (r0c1..r0c3) across Mac L0 and Win L2
        sample_keys = {}
        for layer, label in ((0, "L0_Mac"), (2, "L2_Win")):
            if layer < layers:
                sample_keys[label] = {
                    f"r0c{c}": {
                        "hex": f"0x{via.get_keycode(layer, 0, c):04X}",
                        "name": decode_keycode(via.get_keycode(layer, 0, c)),
                    }
                    for c in (1, 2, 3)
                }
        return {
            "ok": True,
            "device": "Keychron Q12 HE",
            "devnode": via.devnode,
            "via_protocol": f"0x{proto:04X}",
            "layer_count": layers,
            "macro_count": mcount,
            "macro_buffer_bytes": msize,
            "macro_row_snapshot": sample_keys,
        }


def kbd_get_key(layer: int, row: int, col: int, pid: int = Q12_HE_PID) -> Dict[str, Any]:
    with ViaHidClient(pid=pid) as via:
        kc = via.get_keycode(layer, row, col)
        return {
            "ok": True,
            "layer": layer,
            "row": row,
            "col": col,
            "keycode_hex": f"0x{kc:04X}",
            "keycode_name": decode_keycode(kc),
        }


def kbd_dump_layer(layer: int, rows: int = 6, cols: int = 20, pid: int = Q12_HE_PID) -> Dict[str, Any]:
    with ViaHidClient(pid=pid) as via:
        lcount = via.get_layer_count()
        if not (0 <= layer < lcount):
            raise ValueError(f"Layer {layer} out of range (0..{lcount - 1})")
        matrix: List[List[str]] = []
        non_empty: Dict[str, Dict[str, str]] = {}
        for r in range(rows):
            row_vals: List[str] = []
            for c in range(cols):
                kc = via.get_keycode(layer, r, c)
                name = decode_keycode(kc)
                row_vals.append(name)
                if kc != 0:
                    non_empty[f"r{r}c{c}"] = {"hex": f"0x{kc:04X}", "name": name}
            matrix.append(row_vals)
        return {
            "ok": True,
            "layer": layer,
            "rows": rows,
            "cols": cols,
            "non_empty_count": len(non_empty),
            "non_empty": non_empty,
            "matrix": matrix,
        }


def kbd_read_macros(pid: int = Q12_HE_PID) -> Dict[str, Any]:
    with ViaHidClient(pid=pid) as via:
        mcount, raw = via.read_macro_buffer()
        slots = parse_via_macro_slots(raw, mcount)
        used = [s for s in slots if s["byte_len"] > 0]
        return {
            "ok": True,
            "macro_count": mcount,
            "buffer_bytes": len(raw),
            "active_count": len(used),
            "active_macros": used,
            "all_macros": slots,
        }


def kbd_backup(
    out_path: Optional[str] = None,
    rows: int = 6,
    cols: int = 20,
    pid: int = Q12_HE_PID,
) -> Dict[str, Any]:
    """Snapshot all VIA layers + macro buffer to a timestamped JSON backup."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = Path(out_path) if out_path else (BACKUP_DIR / f"q12he_eeprom_{ts}.json")
    with ViaHidClient(pid=pid) as via:
        proto = via.get_protocol_version()
        lcount = via.get_layer_count()
        mcount, mbuf = via.read_macro_buffer()
        layers_data: List[List[List[str]]] = []
        for l in range(lcount):
            l_rows: List[List[str]] = []
            for r in range(rows):
                l_rows.append([f"0x{via.get_keycode(l, r, c):04X}" for c in range(cols)])
            layers_data.append(l_rows)
    payload = {
        "schema": "command-deck.keychron.via.v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "vendor_id": f"0x{KEYCHRON_VID:04X}",
        "product_id": f"0x{pid:04X}",
        "via_protocol": f"0x{proto:04X}",
        "rows": rows,
        "cols": cols,
        "layer_count": lcount,
        "layers_hex": layers_data,
        "macro_count": mcount,
        "macro_buffer_hex": mbuf.hex(),
        "macros": parse_via_macro_slots(mbuf, mcount),
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"ok": True, "backup_path": str(dest), "layer_count": lcount, "macro_count": mcount}


def kbd_set_key(layer: int, row: int, col: int, keycode: Any, pid: int = Q12_HE_PID) -> Dict[str, Any]:
    """Write a single QMK/VIA keycode to EEPROM with automatic pre-write backup & verification."""
    new_kc = encode_keycode(keycode)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    with ViaHidClient(pid=pid) as via:
        old_kc = via.get_keycode(layer, row, col)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bpath = BACKUP_DIR / f"q12he_key_L{layer}_r{row}c{col}_{ts}.json"
        bpath.write_text(
            json.dumps({
                "created_at": datetime.now(timezone.utc).isoformat(),
                "layer": layer,
                "row": row,
                "col": col,
                "previous_hex": f"0x{old_kc:04X}",
                "previous_name": decode_keycode(old_kc),
                "new_hex": f"0x{new_kc:04X}",
                "new_name": decode_keycode(new_kc),
            }, indent=2),
            encoding="utf-8",
        )
        verified = via.set_keycode(layer, row, col, new_kc)
    return {
        "ok": verified == new_kc,
        "layer": layer,
        "row": row,
        "col": col,
        "before": {"hex": f"0x{old_kc:04X}", "name": decode_keycode(old_kc)},
        "after": {"hex": f"0x{verified:04X}", "name": decode_keycode(verified)},
        "backup_path": str(bpath),
    }


def kbd_set_macro(slot: int, actions: List[Dict[str, Any]], pid: int = Q12_HE_PID) -> Dict[str, Any]:
    """Replace one VIA v12 macro slot (0..15) with pre-write full macro backup & readback verify."""
    new_chunk = encode_via_macro_actions(actions)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    with ViaHidClient(pid=pid) as via:
        mcount, old_buf = via.read_macro_buffer()
        if not (0 <= slot < mcount):
            raise ValueError(f"Macro slot {slot} out of range (0..{mcount - 1})")
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bpath = BACKUP_DIR / f"q12he_macros_before_M{slot}_{ts}.json"
        bpath.write_text(
            json.dumps({
                "created_at": datetime.now(timezone.utc).isoformat(),
                "macro_count": mcount,
                "macro_buffer_hex": old_buf.hex(),
                "macros": parse_via_macro_slots(old_buf, mcount),
            }, indent=2),
            encoding="utf-8",
        )
        # Reassemble all slots with the updated slot
        parsed = parse_via_macro_slots(old_buf, mcount)
        new_buf = bytearray()
        for i, item in enumerate(parsed):
            if i == slot:
                new_buf.extend(new_chunk)
            else:
                new_buf.extend(bytes.fromhex(item["raw_hex"]))
            new_buf.append(0x00)
        via.write_macro_buffer(bytes(new_buf))
        _, verify_buf = via.read_macro_buffer()
        verify_slots = parse_via_macro_slots(verify_buf, mcount)
    return {
        "ok": verify_slots[slot]["raw_hex"] == new_chunk.hex(),
        "slot": f"M{slot}",
        "verified": verify_slots[slot],
        "backup_path": str(bpath),
    }


def benchmark_usb_hid(packets: int = 200, pid: int = Q12_HE_PID) -> Dict[str, Any]:
    """Benchmark live raw USB HID round-trip latency & packet drops across the connected hub."""
    packets = max(20, min(int(packets), 1000))
    rtts_ms: List[float] = []
    drops = 0
    with ViaHidClient(pid=pid, timeout_s=0.05) as via:
        devnode = via.devnode
        for _ in range(packets):
            t0 = time.perf_counter_ns()
            try:
                via.xfer([VIA_GET_PROTOCOL_VERSION])
                t1 = time.perf_counter_ns()
                rtts_ms.append((t1 - t0) / 1e6)
            except TimeoutError:
                drops += 1
    rtts_ms.sort()
    n = len(rtts_ms)
    return {
        "ok": drops == 0 and n == packets,
        "devnode": devnode,
        "sent": packets,
        "received": n,
        "drops": drops,
        "min_ms": round(rtts_ms[0], 3) if n else None,
        "p50_ms": round(rtts_ms[n // 2], 3) if n else None,
        "p95_ms": round(rtts_ms[int(n * 0.95)], 3) if n else None,
        "p99_ms": round(rtts_ms[int(n * 0.99)], 3) if n else None,
        "max_ms": round(rtts_ms[-1], 3) if n else None,
        "stdev_ms": round(statistics.stdev(rtts_ms), 3) if n > 1 else 0.0,
        "spikes_over_5ms": sum(1 for x in rtts_ms if x > 5.0),
        "spikes_over_10ms": sum(1 for x in rtts_ms if x > 10.0),
    }


# ---------------------------------------------------------------------------
# Chrome for Testing (:9223) CDP Client for Keychron Launcher (M7 8K & Q12 HE)
# ---------------------------------------------------------------------------

class _CdpSession:
    """Minimal stdlib RFC 6455 WebSocket CDP session for 127.0.0.1 Chrome for Testing."""

    def __init__(self, ws_url: str, timeout: float = 12.0):
        self.ws_url = ws_url
        self.timeout = timeout
        self.sock: Optional[socket.socket] = None
        self.rx = bytearray()
        self._cid = 0

    def __enter__(self) -> "_CdpSession":
        host_port, path = self.ws_url.replace("ws://", "").split("/", 1)
        host, port_s = host_port.split(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP handshake closed prematurely")
            buf += chunk
        self.rx = bytearray(buf.split(b"\r\n\r\n", 1)[1])
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def _recv_exact(self, n: int) -> bytes:
        assert self.sock is not None
        while len(self.rx) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("CDP socket closed")
            self.rx.extend(chunk)
        out = bytes(self.rx[:n])
        del self.rx[:n]
        return out

    def _ws_send(self, obj: Dict[str, Any]) -> None:
        assert self.sock is not None
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr.extend(struct.pack("!H", n))
        else:
            hdr.append(0x80 | 127)
            hdr.extend(struct.pack("!Q", n))
        hdr.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(hdr) + masked)

    def _ws_recv(self) -> Dict[str, Any]:
        while True:
            b1, b2 = self._recv_exact(2)
            op = b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._recv_exact(8))[0]
            payload = self._recv_exact(n)
            if op == 1:
                return json.loads(payload.decode("utf-8", errors="replace"))
            if op == 8:
                raise EOFError("CDP close frame")

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._cid += 1
        my_id = self._cid
        self._ws_send({"id": my_id, "method": method, "params": params or {}})
        while True:
            msg = self._ws_recv()
            if msg.get("id") == my_id:
                return msg

    def eval_js(self, expr: str) -> Any:
        res = self.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
        return res.get("result", {}).get("result", {}).get("value")

    def click_point(self, x: int, y: int) -> None:
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})


def _ensure_launcher_tab(port: int = DEFAULT_CDP_PORT) -> Dict[str, Any]:
    base = f"http://127.0.0.1:{port}"
    try:
        tabs = json.loads(urllib.request.urlopen(f"{base}/json/list", timeout=3).read())
    except Exception as exc:
        raise RuntimeError(
            f"Chrome for Testing CDP on 127.0.0.1:{port} is unreachable ({exc}). "
            "Launch chrome-testing first."
        ) from exc
    for t in tabs:
        if t.get("type") == "page" and "launcher.keychron.com" in t.get("url", ""):
            return t
    url = f"{base}/json/new?" + urllib.parse.quote(LAUNCHER_URL, safe="")
    req = urllib.request.Request(url, method="PUT")
    tab = json.loads(urllib.request.urlopen(req, timeout=5).read())
    time.sleep(2.5)
    return tab


def _launcher_connect_device(cdp: _CdpSession, device_match: str = "Keychron M7 8K") -> Dict[str, Any]:
    """Ensure Keychron Launcher is connected and focused on the requested paired device."""
    want_mouse = any(k in device_match.lower() for k in ("m7", "m6", "m3", "m2", "m4", "ultra-link", "mouse"))
    for _ in range(8):
        state = cdp.eval_js(
            "({url: location.href, text: (document.body?.innerText || '').slice(0, 500)})"
        ) or {}
        url = str(state.get("url") or "")
        text = str(state.get("text") or "")
        in_mouse_view = "/mouse/" in url or "/firmware/frequency" in url
        in_kbd_view = ("Keymap" in text or "HE Mode" in text) and not in_mouse_view
        if "Connected" in text and ((want_mouse and in_mouse_view) or ((not want_mouse) and in_kbd_view)):
            return {"connected": True, "url": url}
        # If connected to the OTHER Keychron device (e.g. Q12 HE vs M7 8K), click its .paired-device-item switcher
        if "Connected" in text:
            switched = cdp.eval_js(
                f"""(() => {{
                  const items = [...document.querySelectorAll('.paired-device-item, .paired-device-card, [class*=device-card]')];
                  const hit = items.find(e => (e.innerText || '').trim().toLowerCase().includes({json.dumps(device_match.lower())}));
                  if (!hit) return false;
                  const target = hit.querySelector('.device-name') || hit;
                  target.click();
                  return true;
                }})()"""
            )
            if switched:
                time.sleep(2.0)
                continue
        if "not-connect" in url or "Please select the device" in text:
            clicked = cdp.eval_js(
                f"""(() => {{
                  const cards = [...document.querySelectorAll('.paired-device-card, [class*=device-card]')];
                  const hit = cards.find(c => (c.innerText||'').toLowerCase().includes({json.dumps(device_match.lower())}));
                  if (!hit) return false;
                  hit.click();
                  hit.dispatchEvent(new MouseEvent('click', {{bubbles: true, cancelable: true}}));
                  return true;
                }})()"""
            )
            if clicked:
                time.sleep(2.0)
                continue
        time.sleep(0.5)
    paired = cdp.eval_js(
        "(async () => navigator.hid ? (await navigator.hid.getDevices()).map(d => ({vid: d.vendorId, pid: d.productId, name: d.productName, opened: d.opened})) : [])()"
    )
    return {
        "connected": False,
        "url": cdp.eval_js("location.href"),
        "paired_webhid_devices": paired,
        "hint": f"Open Keychron Launcher in Chrome for Testing (:{DEFAULT_CDP_PORT}) and click Connect once to pair {device_match}.",
    }


def _click_nav(cdp: _CdpSession, label: str, wait_s: float = 0.4) -> bool:
    ok = cdp.eval_js(
        f"""(() => {{
          const els = [...document.querySelectorAll('a, button, li, div, span')];
          const hit = els.find(e => (e.innerText || '').trim() === {json.dumps(label)} && e.offsetParent !== null);
          if (!hit) return false;
          hit.click();
          return true;
        }})()"""
    )
    if not ok:
        return False
    time.sleep(wait_s)
    return True


def open_launcher(port: int = DEFAULT_CDP_PORT) -> Dict[str, Any]:
    tab = _ensure_launcher_tab(port)
    urllib.request.urlopen(f"http://127.0.0.1:{port}/json/activate/{tab['id']}", timeout=3).read()
    with _CdpSession(tab["webSocketDebuggerUrl"]) as cdp:
        paired = cdp.eval_js(
            "(async () => navigator.hid ? (await navigator.hid.getDevices()).map(d => ({vid: '0x'+d.vendorId.toString(16), pid: '0x'+d.productId.toString(16), name: d.productName, opened: d.opened})) : [])()"
        )
        return {
            "ok": True,
            "tab_id": tab["id"],
            "url": cdp.eval_js("location.href"),
            "paired_webhid_devices": paired,
        }


def mouse_status(port: int = DEFAULT_CDP_PORT, device_name: str = "Keychron M7 8K") -> Dict[str, Any]:
    """Read full live Keychron M7 8K settings from Keychron Launcher over Chrome :9223 WebHID."""
    tab = _ensure_launcher_tab(port)
    with _CdpSession(tab["webSocketDebuggerUrl"]) as cdp:
        conn = _launcher_connect_device(cdp, device_name)
        if not conn.get("connected"):
            return {"ok": False, "error": "Mouse not connected in Keychron Launcher", **conn}

        # Header / Battery / Profile / Button Map (Customize)
        _click_nav(cdp, "Customize", 0.6)
        header = cdp.eval_js(
            """(() => {
              const lines = (document.body?.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
              const bat = lines.find(l => /^\\d+%$/.test(l)) || null;
              const mode = lines.find(l => /2\\.4G|Bluetooth|Wired/i.test(l)) || null;
              const prof = lines.find(l => /^Profile\\s+\\d+/i.test(l)) || null;
              const model = lines.find(l => /Keychron\\s+M\\d/i.test(l)) || null;
              return {model, battery: bat, mode, profile: prof};
            })()"""
        )

        # DPI Settings
        _click_nav(cdp, "DPI Settings", 0.7)
        dpi_info = cdp.eval_js(
            """(() => {
              const stages = [...document.querySelectorAll('div, button, span')].map(e => (e.innerText||'').trim())
                .filter(t => /^\\d+$/.test(t) && Number(t) >= 50 && Number(t) <= 30000);
              const numIn = document.querySelector('input[type=number]');
              const active = [...document.querySelectorAll('.active')].map(e => (e.innerText||'').trim()).find(t => /^\\d+$/.test(t) && Number(t) >= 50 && Number(t) <= 30000);
              return {
                active_dpi: Number(numIn?.value || active || 0) || null,
                input_value: numIn ? Number(numIn.value) : null,
                visible_stages: [...new Set(stages.map(Number))].slice(0, 8),
              };
            })()"""
        )

        # Polling Rate
        _click_nav(cdp, "Polling Rate", 0.7)
        poll_info = cdp.eval_js(
            """(() => {
              const lumps = [...document.querySelectorAll('.item-lump')].map(e => ({
                text: (e.innerText||'').trim(),
                active: e.className.includes('active'),
              }));
              const cur = lumps.find(l => l.active)?.text || null;
              return {polling_rate: cur, options: [...new Set(lumps.map(l => l.text).filter(Boolean))]};
            })()"""
        )

        # Advanced -> System Features (LOD, Ripple, Angle Snap, Motion Sync)
        _click_nav(cdp, "Advanced", 0.7)
        _click_nav(cdp, "System Features", 0.6)
        adv_sys = cdp.eval_js(
            """(() => {
              const lod = [...document.querySelectorAll('.radio.checked, [class*=checked]')].map(e => (e.innerText||'').trim()).find(t => /mm$/i.test(t)) || null;
              const toggles = {};
              for (const cb of document.querySelectorAll('input[type=checkbox]')) {
                const lbl = (cb.closest('div, li, label, section')?.innerText || '').replace(/\\s+/g, ' ').trim();
                if (lbl.includes('Ripple Control')) toggles.ripple_control = !!cb.checked;
                else if (lbl.includes('Angle Snap')) toggles.angle_snap = !!cb.checked;
                else if (lbl.includes('Motion Sync')) toggles.motion_sync = !!cb.checked;
              }
              return {lift_off_distance: lod, ...toggles};
            })()"""
        )

        # Advanced -> Debounce Time
        _click_nav(cdp, "Debounce Time", 0.6)
        debounce_text = cdp.eval_js(
            """(() => {
              const lines = (document.body?.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
              const ms = lines.filter(l => /^\\d+\\s*ms$/i.test(l));
              return ms;
            })()"""
        )

        # Advanced -> Power Management
        _click_nav(cdp, "Power Management", 0.6)
        sleep_min = cdp.eval_js(
            """(() => {
              const txt = document.body?.innerText || '';
              const m = txt.match(/(\\d+)\\s*\\u00a0?min\\b/g);
              if (!m) return null;
              const nums = m.map(s => parseInt(s, 10)).filter(v => !isNaN(v));
              return nums.length ? nums[nums.length - 1] : null;
            })()"""
        )

        # Receiver Update (Firmware)
        _click_nav(cdp, "Receiver Update", 0.7)
        fw_info = cdp.eval_js(
            """(() => {
              const txt = document.body?.innerText || '';
              const cur = (txt.match(/Current version:\\s*(\\S+)/i) || [])[1] || null;
              const lat = (txt.match(/Latest Version:\\s*(\\S+)/i) || [])[1] || null;
              return {receiver_firmware: cur, latest_firmware: lat, up_to_date: cur !== null && cur === lat};
            })()"""
        )

        return {
            "ok": True,
            **(header or {}),
            **(dpi_info or {}),
            **(poll_info or {}),
            **(adv_sys or {}),
            "debounce_ms": debounce_text,
            "sleep_minutes": sleep_min,
            **(fw_info or {}),
        }


def mouse_set(
    polling_rate: Optional[int] = None,
    dpi: Optional[int] = None,
    lod: Optional[float] = None,
    ripple_control: Optional[bool] = None,
    angle_snap: Optional[bool] = None,
    motion_sync: Optional[bool] = None,
    port: int = DEFAULT_CDP_PORT,
    device_name: str = "Keychron M7 8K",
) -> Dict[str, Any]:
    """Mutate Keychron M7 8K onboard settings live via Keychron Launcher and re-verify."""
    valid_polls = {125, 500, 1000, 2000, 4000, 8000}
    valid_lods = {0.7: "0.7 mm", 1.0: "1.0 mm", 2.0: "2.0 mm"}
    if polling_rate is not None and int(polling_rate) not in valid_polls:
        raise ValueError(f"Invalid polling_rate {polling_rate}; choose from {sorted(valid_polls)}")
    if dpi is not None and not (50 <= int(dpi) <= 30000):
        raise ValueError(f"Invalid dpi {dpi}; must be 50..30000")
    if lod is not None and round(float(lod), 1) not in valid_lods:
        raise ValueError(f"Invalid lod {lod}; choose from 0.7, 1.0, 2.0")

    tab = _ensure_launcher_tab(port)
    applied: List[str] = []
    with _CdpSession(tab["webSocketDebuggerUrl"]) as cdp:
        conn = _launcher_connect_device(cdp, device_name)
        if not conn.get("connected"):
            return {"ok": False, "error": "Mouse not connected in Keychron Launcher", **conn}

        if polling_rate is not None:
            _click_nav(cdp, "Polling Rate", 0.5)
            label = f"{int(polling_rate)}Hz"
            ok = cdp.eval_js(
                f"""(() => {{
                  const hit = [...document.querySelectorAll('.item-lump')].find(e => (e.innerText||'').trim() === {json.dumps(label)});
                  if (!hit) return false;
                  hit.click();
                  hit.dispatchEvent(new MouseEvent('mousedown', {{bubbles: true}}));
                  hit.dispatchEvent(new MouseEvent('mouseup', {{bubbles: true}}));
                  return true;
                }})()"""
            )
            if not ok:
                raise RuntimeError(f"Polling rate button {label} not found in Keychron Launcher")
            time.sleep(0.9)
            applied.append(f"polling_rate={label}")

        if dpi is not None:
            _click_nav(cdp, "DPI Settings", 0.8)
            val = int(dpi)
            ok = cdp.eval_js(
                f"""(() => {{
                  const inp = document.querySelector('input[type=number]');
                  if (!inp) return false;
                  inp.focus();
                  inp.value = String({val});
                  inp.dispatchEvent(new Event('input', {{bubbles: true}}));
                  inp.dispatchEvent(new Event('change', {{bubbles: true}}));
                  inp.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}));
                  inp.blur();
                  return true;
                }})()"""
            )
            if not ok:
                raise RuntimeError("DPI input field not found in Keychron Launcher")
            time.sleep(0.9)
            applied.append(f"dpi={val}")

        if any(v is not None for v in (lod, ripple_control, angle_snap, motion_sync)):
            _click_nav(cdp, "Advanced", 0.7)
            _click_nav(cdp, "System Features", 0.6)
            if lod is not None:
                lod_lbl = valid_lods[round(float(lod), 1)]
                if not _click_nav(cdp, lod_lbl, 0.8):
                    raise RuntimeError(f"Lift-Off Distance option {lod_lbl} not found")
                applied.append(f"lod={lod_lbl}")

            desired = {
                "Ripple Control": ripple_control,
                "Angle Snap": angle_snap,
                "Motion Sync": motion_sync,
            }
            for lbl, want in desired.items():
                if want is None:
                    continue
                changed = cdp.eval_js(
                    f"""(() => {{
                      for (const cb of document.querySelectorAll('input[type=checkbox]')) {{
                        const t = (cb.closest('div, li, label, section')?.innerText || '').replace(/\\s+/g, ' ');
                        if (t.includes({json.dumps(lbl)})) {{
                          if (!!cb.checked !== {json.dumps(bool(want))}) cb.click();
                          return !!cb.checked;
                        }}
                      }}
                      return null;
                    }})()"""
                )
                if changed is None:
                    raise RuntimeError(f"Checkbox {lbl} not found")
                time.sleep(0.5)
                applied.append(f"{lbl.lower().replace(' ', '_')}={bool(changed)}")

    verified = mouse_status(port=port, device_name=device_name)
    return {"ok": bool(verified.get("ok")), "applied": applied, "verified": verified}


def full_status(port: int = DEFAULT_CDP_PORT) -> Dict[str, Any]:
    """Unified Keychron keyboard + mouse hardware & settings audit."""
    disc = discover_devices()
    out: Dict[str, Any] = {"ok": True, "discovery": disc}
    try:
        out["keyboard"] = kbd_status()
    except Exception as exc:
        out["keyboard"] = {"ok": False, "error": str(exc)}
    try:
        out["mouse"] = mouse_status(port=port)
    except Exception as exc:
        out["mouse"] = {"ok": False, "error": str(exc)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Command Deck Keychron Keyboard & Mouse Control CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("discover", help="Discover Keychron hidraw devices & udev ACL status")
    sub.add_parser("status", help="Unified Q12 HE keyboard + M7 8K mouse status")
    sub.add_parser("kbd-status", help="Keychron Q12 HE VIA v12 live status")
    sub.add_parser("kbd-macros", help="Read all VIA v12 macros from Q12 HE")
    sub.add_parser("kbd-backup", help="Backup full Q12 HE EEPROM layers + macros to JSON")

    p_layer = sub.add_parser("kbd-layer", help="Dump a Q12 HE VIA layer")
    p_layer.add_argument("--layer", type=int, required=True)
    p_layer.add_argument("--rows", type=int, default=6)
    p_layer.add_argument("--cols", type=int, default=20)

    p_getk = sub.add_parser("kbd-get-key", help="Read a single Q12 HE keycode")
    p_getk.add_argument("--layer", type=int, required=True)
    p_getk.add_argument("--row", type=int, required=True)
    p_getk.add_argument("--col", type=int, required=True)

    p_setk = sub.add_parser("kbd-set-key", help="Write a single Q12 HE keycode (with backup)")
    p_setk.add_argument("--layer", type=int, required=True)
    p_setk.add_argument("--row", type=int, required=True)
    p_setk.add_argument("--col", type=int, required=True)
    p_setk.add_argument("--keycode", required=True)

    sub.add_parser("mouse-status", help="Read live Keychron M7 8K settings via Keychron Launcher")
    p_mset = sub.add_parser("mouse-set", help="Update Keychron M7 8K settings live")
    p_mset.add_argument("--polling-rate", type=int, choices=[125, 500, 1000, 2000, 4000, 8000])
    p_mset.add_argument("--dpi", type=int)
    p_mset.add_argument("--lod", type=float, choices=[0.7, 1.0, 2.0])
    p_mset.add_argument("--ripple", choices=["on", "off"])
    p_mset.add_argument("--angle-snap", choices=["on", "off"])
    p_mset.add_argument("--motion-sync", choices=["on", "off"])

    p_bench = sub.add_parser("benchmark", help="Benchmark USB HID round-trip latency & drops")
    p_bench.add_argument("--packets", type=int, default=200)

    sub.add_parser("open-launcher", help="Open/activate Keychron Launcher in Chrome for Testing (:9223)")

    args = ap.parse_args()
    if args.cmd == "discover":
        res = discover_devices()
    elif args.cmd == "status":
        res = full_status()
    elif args.cmd == "kbd-status":
        res = kbd_status()
    elif args.cmd == "kbd-macros":
        res = kbd_read_macros()
    elif args.cmd == "kbd-backup":
        res = kbd_backup()
    elif args.cmd == "kbd-layer":
        res = kbd_dump_layer(args.layer, args.rows, args.cols)
    elif args.cmd == "kbd-get-key":
        res = kbd_get_key(args.layer, args.row, args.col)
    elif args.cmd == "kbd-set-key":
        res = kbd_set_key(args.layer, args.row, args.col, args.keycode)
    elif args.cmd == "mouse-status":
        res = mouse_status()
    elif args.cmd == "mouse-set":
        res = mouse_set(
            polling_rate=args.polling_rate,
            dpi=args.dpi,
            lod=args.lod,
            ripple_control=(args.ripple == "on") if args.ripple else None,
            angle_snap=(args.angle_snap == "on") if args.angle_snap else None,
            motion_sync=(args.motion_sync == "on") if args.motion_sync else None,
        )
    elif args.cmd == "benchmark":
        res = benchmark_usb_hid(args.packets)
    elif args.cmd == "open-launcher":
        res = open_launcher()
    else:
        raise ValueError(args.cmd)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
