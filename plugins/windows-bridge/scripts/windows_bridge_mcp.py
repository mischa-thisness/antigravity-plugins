#!/usr/bin/env python3
"""
Windows Native Bridge MCP Server v2.0.0 for Antigravity on win-host.
Pure Python 3.13 stdlib + Win32 ctypes + CoreAudio PowerShell helper (zero pip deps).

Exposes 8 native Windows 11 sovereign tools (full parity with macos-bridge):
  1. win_desktop_state  - Frontmost app/window, monitors (EDID names/Hz/DPI), CoreAudio, battery, RAM, disks
  2. win_window_manage  - List, focus, snap, move, minimize/maximize/restore windows across displays
  3. win_notify         - Native Windows 11 Toast & non-activating floating Agent HUD banner + SAPI voice
  4. win_clipboard      - Direct Win32 UTF-8 clipboard get/set
  5. win_search_files   - Everything (es.exe) -> fd -> rg -> Python fallback (filename & content)
  6. win_screenshot     - Per-Monitor DPI-aware PNG capture (primary, monitor, all, background PrintWindow)
  7. win_audio_guard    - CoreAudio & Bluetooth A2DP AudioGuard (pin non-BT mic / suppress HFP / switch output)
  8. win_scripts_list   - Discover Raycast Script Commands, ~/.local/bin scripts, and user Scheduled Tasks
"""
from __future__ import annotations

import base64
import csv
import ctypes
import html
import io
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if os.name == "nt":
    import ctypes.wintypes as wt
else:  # Allows syntax/unit testing of pure helpers on POSIX
    class _DummyWT:
        LONG = ctypes.c_long
        DWORD = ctypes.c_uint32
        UINT = ctypes.c_uint32
        WORD = ctypes.c_uint16
        BYTE = ctypes.c_uint8
        BOOL = ctypes.c_int
        WCHAR = ctypes.c_wchar
        HWND = ctypes.c_void_p
        HANDLE = ctypes.c_void_p
        HGLOBAL = ctypes.c_void_p
        HMONITOR = ctypes.c_void_p
        HDC = ctypes.c_void_p
        LPARAM = ctypes.c_longlong
        LPWSTR = ctypes.c_wchar_p
    wt = _DummyWT()  # type: ignore

SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
AUDIO_GUARD_PS1 = Path.home() / ".local" / "bin" / "windows-audio-guard.ps1"
BUNDLED_AUDIO_GUARD_PS1 = Path(__file__).resolve().parent / "windows_audio_guard.ps1"

# Ensure Per-Monitor V2 DPI awareness so all Win32 coords/screenshots use physical pixels.
if os.name == "nt":
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    gdi32 = ctypes.windll.gdi32
    dwmapi = ctypes.windll.dwmapi
    try:
        shcore = ctypes.windll.shcore
    except Exception:
        shcore = None

    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
else:
    user32 = kernel32 = gdi32 = dwmapi = shcore = None  # type: ignore


# ---------------------------------------------------------------------------
# Win32 Structures & Function Prototypes
# ---------------------------------------------------------------------------

class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wt.DWORD),
        ("szDevice", wt.WCHAR * 32),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wt.UINT),
        ("modeInfoIdx", wt.UINT),
        ("statusFlags", wt.UINT),
    ]


class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wt.UINT), ("Denominator", wt.UINT)]


class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wt.UINT),
        ("modeInfoIdx", wt.UINT),
        ("outputTechnology", wt.UINT),
        ("rotation", wt.UINT),
        ("scaling", wt.UINT),
        ("refreshRate", DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", wt.UINT),
        ("targetAvailable", wt.BOOL),
        ("statusFlags", wt.UINT),
    ]


class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", wt.UINT),
    ]


class DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("infoType", wt.UINT),
        ("id", wt.UINT),
        ("adapterId", LUID),
        ("pad", ctypes.c_byte * 48),
    ]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", wt.UINT),
        ("size", wt.UINT),
        ("adapterId", LUID),
        ("id", wt.UINT),
    ]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", wt.WCHAR * 32),
    ]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("flags", wt.UINT),
        ("outputTechnology", wt.UINT),
        ("edidManufactureId", wt.WORD),
        ("edidProductCodeId", wt.WORD),
        ("connectorInstance", wt.UINT),
        ("monitorFriendlyDeviceName", wt.WCHAR * 64),
        ("monitorDevicePath", wt.WCHAR * 128),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wt.BYTE),
        ("BatteryFlag", wt.BYTE),
        ("BatteryLifePercent", wt.BYTE),
        ("SystemStatusFlag", wt.BYTE),
        ("BatteryLifeTime", wt.DWORD),
        ("BatteryFullLifeTime", wt.DWORD),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD),
        ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


# Configure critical Win32 return/arg types for 64-bit safety
if os.name == "nt":
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
    kernel32.GlobalFree.restype = wt.HGLOBAL
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
    kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(SYSTEM_POWER_STATUS)]
    kernel32.GetSystemPowerStatus.restype = wt.BOOL
    kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
    kernel32.GlobalMemoryStatusEx.restype = wt.BOOL
    kernel32.GetLogicalDrives.restype = wt.DWORD
    kernel32.GetDriveTypeW.argtypes = [wt.LPWSTR]
    kernel32.GetDriveTypeW.restype = wt.UINT

    user32.GetForegroundWindow.restype = wt.HWND
    user32.IsWindow.argtypes = [wt.HWND]
    user32.IsWindow.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL
    user32.IsZoomed.argtypes = [wt.HWND]
    user32.IsZoomed.restype = wt.BOOL
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user32.MonitorFromWindow.restype = wt.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wt.BOOL
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.SetWindowPos.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.BringWindowToTop.argtypes = [wt.HWND]
    user32.BringWindowToTop.restype = wt.BOOL
    user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    user32.AttachThreadInput.restype = wt.BOOL
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wt.LONG
    user32.GetThreadDesktop.argtypes = [wt.DWORD]
    user32.GetThreadDesktop.restype = wt.HANDLE
    user32.GetUserObjectInformationW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    user32.GetUserObjectInformationW.restype = wt.BOOL
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.CloseClipboard.restype = wt.BOOL
    user32.EmptyClipboard.restype = wt.BOOL
    user32.GetClipboardData.argtypes = [wt.UINT]
    user32.GetClipboardData.restype = wt.HANDLE
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
    user32.IsClipboardFormatAvailable.restype = wt.BOOL
    user32.GetWindowDC.argtypes = [wt.HWND]
    user32.GetWindowDC.restype = wt.HDC
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
    user32.PrintWindow.restype = wt.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
    gdi32.SelectObject.restype = wt.HANDLE
    gdi32.DeleteObject.argtypes = [wt.HANDLE]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.CreateDIBSection.argtypes = [
        wt.HDC,
        ctypes.c_void_p,
        wt.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wt.HANDLE,
        wt.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wt.HANDLE

    dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
MONITOR_DEFAULTTONEAREST = 2
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PW_RENDERFULLCONTENT = 0x00000002
DRIVE_FIXED = 3
INTERNAL_TECHS = {11, 0x80000000}  # DISPLAYPORT_EMBEDDED, INTERNAL


# ---------------------------------------------------------------------------
# Subprocess & PowerShell Helpers
# ---------------------------------------------------------------------------

def _ps_exe() -> str:
    return shutil.which("powershell.exe") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def _run_ps_encoded(script: str, timeout: float = 15.0, sta: bool = False) -> Tuple[int, str, str]:
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    cmd = [_ps_exe(), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden"]
    if sta:
        cmd.append("-STA")
    cmd.extend(["-EncodedCommand", enc])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,  # Else PowerShell reads the MCP client's request stream.
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creationflags,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _spawn_ps_detached(script: str, sta: bool = True) -> None:
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    cmd = [_ps_exe(), "-NoProfile", "-WindowStyle", "Hidden"]
    if sta:
        cmd.append("-STA")
    cmd.extend(["-EncodedCommand", enc])
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )


def _resolve_audio_guard_ps1() -> Optional[Path]:
    if AUDIO_GUARD_PS1.exists():
        return AUDIO_GUARD_PS1
    if BUNDLED_AUDIO_GUARD_PS1.exists():
        return BUNDLED_AUDIO_GUARD_PS1
    return None


def _run_audio_guard(action: str, mic_match: str = "", out_match: str = "", device_pattern: str = "") -> Dict[str, Any]:
    script_path = _resolve_audio_guard_ps1()
    if script_path is None:
        return {"ok": False, "error": f"AudioGuard script missing at {AUDIO_GUARD_PS1} and {BUNDLED_AUDIO_GUARD_PS1}"}
    cmd = [
        _ps_exe(),
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
        "-Action",
        action,
    ]
    if mic_match:
        cmd.extend(["-MicMatch", mic_match])
    if out_match:
        cmd.extend(["-OutMatch", out_match])
    if device_pattern:
        cmd.extend(["-DevicePattern", device_pattern])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,  # Else PowerShell reads the MCP client's request stream.
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15.0,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()}
    raw = proc.stdout.strip()
    if not raw:
        return {"ok": False, "error": f"Empty output from {script_path.name}"}
    # Parse last JSON line in case PowerShell printed any warning prefix
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return _checked_switch(json.loads(line))
    return _checked_switch(json.loads(raw))


def _checked_switch(res: Dict[str, Any]) -> Dict[str, Any]:
    """The script always says ok; whether Windows accepted the new default is in pin_ok / switch_ok."""
    if res.get("pin_ok") is False or res.get("switch_ok") is False:
        res.update(ok=False, error="Windows refused to change the default audio device.")
    return res


def _get_battery_status() -> Optional[Dict[str, Any]]:
    if os.name != "nt":
        return None
    try:
        st = SYSTEM_POWER_STATUS()
        if not kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return None
        if st.BatteryFlag == 128:
            return {"present": False, "ac_online": st.ACLineStatus == 1}
        ac_map = {0: False, 1: True}
        pct = None if st.BatteryLifePercent == 255 else int(st.BatteryLifePercent)
        rem_min = None if st.BatteryLifeTime == 0xFFFFFFFF else round(st.BatteryLifeTime / 60.0, 1)
        return {
            "present": True,
            "ac_online": ac_map.get(st.ACLineStatus),
            "percent": pct,
            "charging": bool(st.BatteryFlag & 8),
            "battery_saver": bool(st.SystemStatusFlag & 1),
            "remaining_minutes": rem_min,
        }
    except Exception:
        return None


def _get_memory_info() -> Optional[Dict[str, Any]]:
    if os.name != "nt":
        return None
    try:
        ms = MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(ms)
        if not kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return None
        return {
            "load_pct": int(ms.dwMemoryLoad),
            "total_gb": round(ms.ullTotalPhys / (1024 ** 3), 2),
            "available_gb": round(ms.ullAvailPhys / (1024 ** 3), 2),
        }
    except Exception:
        return None


def _get_fixed_drives() -> List[str]:
    drives: List[str] = []
    if os.name == "nt":
        try:
            mask = int(kernel32.GetLogicalDrives())
            for i in range(26):
                if mask & (1 << i):
                    drv = f"{chr(65 + i)}:\\"
                    if kernel32.GetDriveTypeW(drv) == DRIVE_FIXED:
                        drives.append(drv)
        except Exception:
            pass
    if not drives:
        for drv in ("C:\\", "V:\\"):
            if os.path.exists(drv):
                drives.append(drv)
    return drives


# ---------------------------------------------------------------------------
# Monitors & Display Discovery (Pure Win32)
# ---------------------------------------------------------------------------

def _query_display_metadata() -> Dict[str, Dict[str, Any]]:
    """Map GDI device name (e.g. \\\\.\\DISPLAY1) -> friendly name, refresh rate, internal flag."""
    meta: Dict[str, Dict[str, Any]] = {}
    try:
        np, nm = wt.UINT(0), wt.UINT(0)
        if user32.GetDisplayConfigBufferSizes(2, ctypes.byref(np), ctypes.byref(nm)) != 0:
            return meta
        paths = (DISPLAYCONFIG_PATH_INFO * np.value)()
        modes = (DISPLAYCONFIG_MODE_INFO * nm.value)()
        if user32.QueryDisplayConfig(2, ctypes.byref(np), paths, ctypes.byref(nm), modes, None) != 0:
            return meta
        for i in range(np.value):
            p = paths[i]
            src = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
            src.header.type = 1
            src.header.size = ctypes.sizeof(src)
            src.header.adapterId = p.sourceInfo.adapterId
            src.header.id = p.sourceInfo.id
            user32.DisplayConfigGetDeviceInfo(ctypes.byref(src))

            tgt = DISPLAYCONFIG_TARGET_DEVICE_NAME()
            tgt.header.type = 2
            tgt.header.size = ctypes.sizeof(tgt)
            tgt.header.adapterId = p.targetInfo.adapterId
            tgt.header.id = p.targetInfo.id
            user32.DisplayConfigGetDeviceInfo(ctypes.byref(tgt))

            gdi_name = src.viewGdiDeviceName
            tech = int(p.targetInfo.outputTechnology)
            is_internal = tech in INTERNAL_TECHS
            friendly = tgt.monitorFriendlyDeviceName.strip()
            if not friendly:
                friendly = "Legion Built-in Display" if is_internal else gdi_name.replace("\\\\.\\", "")
            num = p.targetInfo.refreshRate.Numerator
            den = p.targetInfo.refreshRate.Denominator or 1
            hz = round(num / den, 2) if num else None
            meta[gdi_name] = {
                "friendly_name": friendly,
                "is_internal": is_internal,
                "output_technology": tech,
                "refresh_hz": hz,
            }
    except Exception:
        pass
    return meta


def get_monitors() -> List[Dict[str, Any]]:
    meta = _query_display_metadata()
    monitors: List[Dict[str, Any]] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)

    def _cb(hmon, _hdc, _lprc, _lparam):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            dev = mi.szDevice
            r = mi.rcMonitor
            w = mi.rcWork
            dpi_x, dpi_y = wt.UINT(96), wt.UINT(96)
            if shcore is not None:
                try:
                    shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
                except Exception:
                    pass
            m = meta.get(dev, {})
            monitors.append({
                "index": len(monitors) + 1,
                "device": dev,
                "name": m.get("friendly_name") or dev.replace("\\\\.\\", ""),
                "primary": bool(mi.dwFlags & 1),
                "is_internal": bool(m.get("is_internal", False)),
                "refresh_hz": m.get("refresh_hz"),
                "dpi": int(dpi_x.value),
                "scale_pct": int(round((dpi_x.value / 96.0) * 100)),
                "bounds": {"x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top},
                "work_area": {"x": w.left, "y": w.top, "w": w.right - w.left, "h": w.bottom - w.top},
            })
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    return monitors


def resolve_monitor(selector: str, monitors: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    sel = (selector or "").strip().lower()
    if not sel or not monitors:
        return None
    if sel == "primary":
        return next((m for m in monitors if m["primary"]), monitors[0])
    if sel == "secondary":
        return next((m for m in monitors if not m["primary"]), monitors[0])
    if sel.isdigit():
        idx = int(sel)
        if 1 <= idx <= len(monitors):
            return monitors[idx - 1]
    # Exact device or friendly name match
    for m in monitors:
        if sel == m["device"].lower() or sel == m["name"].lower():
            return m
    # Friendly aliases (PG32UCDP/Swift, Legion/Lenovo/internal, android-phone/Pixel)
    if any(k in sel for k in ("pg32", "swift", "asus", "main")):
        hit = next((m for m in monitors if "pg32" in m["name"].lower() or "asus" in m["name"].lower()), None)
        if hit:
            return hit
    if any(k in sel for k in ("legion", "lenovo", "builtin", "built-in", "internal", "laptop")):
        hit = next((m for m in monitors if m["is_internal"] or "legion" in m["name"].lower() or "lenovo" in m["name"].lower()), None)
        if hit:
            return hit
    if any(k in sel for k in ("pixel", "apollo", "artemis", "virtual")):
        hit = next((m for m in monitors if "pixel" in m["name"].lower()), None)
        if hit:
            return hit
    # Generic substring fallback
    return next((m for m in monitors if sel in m["name"].lower() or sel in m["device"].lower()), None)


# ---------------------------------------------------------------------------
# Window Inspection & Control (Pure Win32)
# ---------------------------------------------------------------------------

def _process_name_for_pid(pid: int) -> Tuple[str, str]:
    if not pid:
        return "", ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return "", ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        sz = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            full = buf.value
            return Path(full).stem, full
    finally:
        kernel32.CloseHandle(h)
    return "", ""


def _window_title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _window_cloaked(hwnd: int) -> bool:
    cloaked = wt.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return hr == 0 and cloaked.value != 0


def _window_rects(hwnd: int) -> Tuple[RECT, RECT]:
    raw = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(raw))
    ext = RECT()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(ext), ctypes.sizeof(ext))
    if hr != 0:
        ext = raw
    return raw, ext


def _monitor_for_hwnd(hwnd: int, monitors: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    mi = MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(mi)
    if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        dev = mi.szDevice
        for m in monitors:
            if m["device"] == dev:
                return m
    return None


def _describe_window(hwnd: int, monitors: List[Dict[str, Any]], fg_hwnd: int) -> Dict[str, Any]:
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name, exe_path = _process_name_for_pid(int(pid.value))
    raw, ext = _window_rects(hwnd)
    mon = _monitor_for_hwnd(hwnd, monitors)
    return {
        "hwnd": int(hwnd or 0),
        "pid": int(pid.value),
        "process": proc_name,
        "exe": exe_path,
        "title": _window_title(hwnd),
        "class_name": _window_class(hwnd),
        "rect": {
            "x": ext.left,
            "y": ext.top,
            "w": ext.right - ext.left,
            "h": ext.bottom - ext.top,
        },
        "raw_rect": {
            "x": raw.left,
            "y": raw.top,
            "w": raw.right - raw.left,
            "h": raw.bottom - raw.top,
        },
        "monitor_device": mon["device"] if mon else None,
        "monitor_name": mon["name"] if mon else None,
        "is_minimized": bool(user32.IsIconic(hwnd)),
        "is_maximized": bool(user32.IsZoomed(hwnd)),
        "is_foreground": int(hwnd or 0) == int(fg_hwnd or 0),
    }


def list_visible_windows(monitors: Optional[List[Dict[str, Any]]] = None, limit: int = 50) -> List[Dict[str, Any]]:
    if monitors is None:
        monitors = get_monitors()
    fg = int(user32.GetForegroundWindow() or 0)
    results: List[Dict[str, Any]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if _window_cloaked(hwnd):
            return True
        title = _window_title(hwnd).strip()
        if not title:
            return True
        exstyle = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if (exstyle & WS_EX_TOOLWINDOW) and not (exstyle & WS_EX_APPWINDOW):
            return True
        raw, _ = _window_rects(hwnd)
        if (raw.right - raw.left) <= 0 or (raw.bottom - raw.top) <= 0:
            if not user32.IsIconic(hwnd):
                return True
        results.append(_describe_window(hwnd, monitors, fg))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return results[: max(1, min(limit, 200))]


def _find_target_window(args: Dict[str, Any], monitors: List[Dict[str, Any]]) -> Tuple[Optional[int], List[Dict[str, Any]]]:
    if args.get("hwnd") is not None:
        raw_h = args["hwnd"]
        hwnd = int(raw_h, 0) if isinstance(raw_h, str) else int(raw_h)
        if user32.IsWindow(hwnd):
            return hwnd, []
        raise ValueError(f"Window handle {hwnd} is not a valid Win32 window.")

    title_q = (args.get("title") or "").strip().lower()
    proc_q = (args.get("process") or "").strip().lower()
    if title_q or proc_q:
        wins = list_visible_windows(monitors, limit=200)
        scored: List[Tuple[int, Dict[str, Any]]] = []
        for w in wins:
            t = w["title"].lower()
            p = w["process"].lower()
            if title_q and title_q not in t:
                continue
            if proc_q and proc_q not in p:
                continue
            score = 0
            if title_q and t == title_q:
                score += 10
            if proc_q and p == proc_q:
                score += 10
            if w["is_foreground"]:
                score += 2
            scored.append((score, w))
        scored.sort(key=lambda item: item[0], reverse=True)
        if not scored:
            raise ValueError(f"No visible window matched title={args.get('title')!r} process={args.get('process')!r}")
        return scored[0][1]["hwnd"], [item[1] for item in scored[:5]]

    fg = int(user32.GetForegroundWindow() or 0)
    if not fg:
        raise ValueError("No foreground window found and no hwnd/title/process provided.")
    return fg, []


def _set_window_frame_compensated(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    """Position window so its visible DWM frame lands cleanly on (x, y, w, h)."""
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    raw, ext = _window_rects(hwnd)
    pad_left = ext.left - raw.left
    pad_top = ext.top - raw.top
    pad_right = raw.right - ext.right
    pad_bottom = raw.bottom - ext.bottom
    # Sanity clamp in case DWM frame isn't initialized yet
    if not (-40 <= pad_left <= 40 and -40 <= pad_right <= 40 and -40 <= pad_top <= 40 and -40 <= pad_bottom <= 40):
        pad_left = pad_top = pad_right = pad_bottom = 0
    user32.SetWindowPos(
        hwnd,
        0,
        int(x - pad_left),
        int(y - pad_top),
        int(w + pad_left + pad_right),
        int(h + pad_top + pad_bottom),
        SWP_NOZORDER | SWP_NOACTIVATE,
    )


def _focus_window(hwnd: int) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    fg = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
            attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        return ok
    finally:
        if attached_tgt:
            user32.AttachThreadInput(cur_tid, tgt_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


# ---------------------------------------------------------------------------
# Clipboard (Pure Win32 CF_UNICODETEXT)
# ---------------------------------------------------------------------------

def clipboard_get(max_chars: int = 20000) -> str:
    for _ in range(6):
        if user32.OpenClipboard(None):
            try:
                if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                    return ""
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    text = ctypes.wstring_at(ptr)
                    return text[:max_chars]
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        time.sleep(0.025)
    raise RuntimeError("Could not open Windows clipboard (locked by another process).")


def clipboard_set(text: str) -> int:
    data = (text + "\x00").encode("utf-16-le")
    for _ in range(6):
        if user32.OpenClipboard(None):
            hmem = None
            try:
                user32.EmptyClipboard()
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not hmem:
                    raise RuntimeError("GlobalAlloc failed for clipboard buffer.")
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    raise RuntimeError("GlobalLock failed for clipboard buffer.")
                try:
                    ctypes.memmove(ptr, data, len(data))
                finally:
                    kernel32.GlobalUnlock(hmem)
                if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    raise RuntimeError("SetClipboardData failed.")
                hmem = None  # Ownership transferred to Windows clipboard
                return len(text)
            finally:
                if hmem:
                    kernel32.GlobalFree(hmem)
                user32.CloseClipboard()
        time.sleep(0.025)
    raise RuntimeError("Could not open Windows clipboard for writing.")


# ---------------------------------------------------------------------------
# Notifications (Native Windows 11 Toast + Non-Activating Floating Agent HUD)
# ---------------------------------------------------------------------------

ACCENT_HEX = {
    "cyan": "#38BDF8",
    "purple": "#A855F7",
    "emerald": "#10B981",
    "amber": "#F59E0B",
    "red": "#EF4444",
}


def send_hud_banner(title: str, message: str, duration_seconds: float = 3.0, accent: str = "cyan") -> None:
    dur_ms = int(max(500, min(15000, duration_seconds * 1000)))
    color_hex = ACCENT_HEX.get((accent or "cyan").lower(), "#38BDF8")
    t_b64 = base64.b64encode((title or "Antigravity").encode("utf-8")).decode("ascii")
    m_b64 = base64.b64encode((message or "").encode("utf-8")).decode("ascii")
    ps = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @"
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

public class AgentHudForm : Form {{
    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);
    private Color _accent;
    public AgentHudForm(string title, string msg, Color accent, int durationMs) {{
        _accent = accent;
        this.FormBorderStyle = FormBorderStyle.None;
        this.ShowInTaskbar = false;
        this.TopMost = true;
        this.StartPosition = FormStartPosition.Manual;
        this.BackColor = Color.FromArgb(18, 20, 28);
        this.Opacity = 0.94;
        this.Width = 540;
        this.Height = 74;

        var scr = Screen.PrimaryScreen.WorkingArea;
        this.Location = new Point(scr.Left + (scr.Width - this.Width) / 2, scr.Top + 26);

        var titleLbl = new Label {{
            Text = title,
            ForeColor = accent,
            Font = new Font("Segoe UI Semibold", 9.5f),
            AutoSize = false,
            Location = new Point(22, 12),
            Size = new Size(this.Width - 44, 20)
        }};
        var msgLbl = new Label {{
            Text = msg,
            ForeColor = Color.FromArgb(242, 245, 250),
            Font = new Font("Segoe UI", 11.5f),
            AutoSize = false,
            Location = new Point(22, 34),
            Size = new Size(this.Width - 44, 28)
        }};
        this.Controls.Add(titleLbl);
        this.Controls.Add(msgLbl);

        var timer = new Timer {{ Interval = durationMs }};
        timer.Tick += (s, e) => {{
            timer.Stop();
            var fade = new Timer {{ Interval = 20 }};
            fade.Tick += (fs, fe) => {{
                if (this.Opacity <= 0.08) {{ fade.Stop(); this.Close(); }}
                else {{ this.Opacity -= 0.12; }}
            }};
            fade.Start();
        }};
        this.Shown += (s, e) => {{
            try {{ int pref = 2; DwmSetWindowAttribute(this.Handle, 33, ref pref, 4); }} catch {{}}
            timer.Start();
        }};
    }}
    protected override bool ShowWithoutActivation {{ get {{ return true; }} }}
    protected override CreateParams CreateParams {{
        get {{
            var cp = base.CreateParams;
            cp.ExStyle |= 0x08000000 | 0x00000080 | 0x00000008 | 0x00000020; // NOACTIVATE | TOOLWINDOW | TOPMOST | TRANSPARENT
            return cp;
        }}
    }}
    protected override void OnPaint(PaintEventArgs e) {{
        base.OnPaint(e);
        using (var pen = new Pen(_accent, 2)) {{
            e.Graphics.DrawRectangle(pen, 1, 1, this.Width - 3, this.Height - 3);
        }}
    }}
}}
"@ -ReferencedAssemblies System.Windows.Forms,System.Drawing
$t = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{t_b64}'))
$m = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{m_b64}'))
$c = [System.Drawing.ColorTranslator]::FromHtml('{color_hex}')
$form = New-Object AgentHudForm($t, $m, $c, {dur_ms})
[System.Windows.Forms.Application]::Run($form)
"""
    _spawn_ps_detached(ps, sta=True)


def send_windows_toast(title: str, message: str) -> Dict[str, Any]:
    t_esc = html.escape(title or "Antigravity", quote=True)
    m_esc = html.escape(message or "", quote=True)
    xml_b64 = base64.b64encode(
        f'<toast><visual><binding template="ToastGeneric"><text>{t_esc}</text><text>{m_esc}</text></binding></visual></toast>'.encode("utf-8")
    ).decode("ascii")
    ps = f"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xmlStr = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{xml_b64}'))
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xmlStr)
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
$appId = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
Write-Output 'toast_sent'
"""
    rc, out, err = _run_ps_encoded(ps, timeout=10.0)
    return {"toast_ok": rc == 0, "detail": out or err}


def speak_async(text: str) -> None:
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    ps = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = 2
$txt = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))
$s.Speak($txt)
"""
    _spawn_ps_detached(ps, sta=False)


# ---------------------------------------------------------------------------
# Instant File Search (Everything es.exe -> fd -> rg -> Python fallback)
# ---------------------------------------------------------------------------

def _find_es_exe() -> Optional[str]:
    for cand in [
        shutil.which("es"),
        shutil.which("es.exe"),
        r"C:\Program Files\Everything\es.exe",
        str(Path.home() / ".local" / "bin" / "es.exe"),
    ]:
        if cand and Path(cand).exists():
            return cand
    return None


def search_files(
    query: str,
    root_path: Optional[str] = None,
    mode: str = "auto",
    content_search: bool = False,
    limit: int = 30,
    extensions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    limit = max(1, min(int(limit or 30), 200))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    exts = [e.lstrip(".").lower() for e in (extensions or []) if e and e.strip()]
    search_root = str(Path(root_path).expanduser()) if root_path else str(Path.home())

    if content_search:
        rg = shutil.which("rg") or shutil.which("rg.exe")
        if rg:
            cmd = [rg, "--line-number", "--no-heading", "--color", "never", "--max-count", "5", "--smart-case"]
            for ext in exts:
                cmd.extend(["-g", f"*.{ext}"])
            cmd.extend(["--", query, search_root])
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15.0, creationflags=creationflags)
            matches = []
            for ln in proc.stdout.splitlines():
                if not ln.strip():
                    continue
                parts = ln.split(":", 2)
                if len(parts) == 3 and len(parts[0]) == 1:
                    m = re.match(r"^([A-Za-z]:[^:]+):(\d+):(.*)$", ln)
                    if m:
                        matches.append({"path": m.group(1), "line": int(m.group(2)), "text": m.group(3)[:240]})
                else:
                    m = re.match(r"^([A-Za-z]:[^:]+|[^:]+):(\d+):(.*)$", ln)
                    if m:
                        matches.append({"path": m.group(1), "line": int(m.group(2)), "text": m.group(3)[:240]})
                if len(matches) >= limit:
                    break
            return {"backend": "rg_content", "query": query, "root": search_root, "count": len(matches), "results": matches}

        # Pure Python content_search fallback (zero external dependencies)
        q_low = query.lower()
        matches = []
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "AppData"}
        for dirpath, dirnames, filenames in os.walk(search_root):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for fn in filenames:
                if exts and not any(fn.lower().endswith("." + e) for e in exts):
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    if os.path.getsize(fp) > 2 * 1024 * 1024:
                        continue
                    with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                        for lineno, ln in enumerate(f, 1):
                            if q_low in ln.lower():
                                matches.append({"path": fp, "line": lineno, "text": ln.rstrip()[:240]})
                                if len(matches) >= limit:
                                    return {"backend": "python_content", "query": query, "root": search_root, "count": len(matches), "results": matches}
                except Exception:
                    continue
        return {"backend": "python_content", "query": query, "root": search_root, "count": len(matches), "results": matches}

    # 1. Everything CLI (es.exe) if available & responsive
    # es.exe has no "--", and "-exit" or "-reindex" would be obeyed, so such queries go to fd.
    es = _find_es_exe() if mode in ("auto", "everything") and not query.startswith(("-", "/")) else None
    if es:
        cmd = [es, "-n", str(limit)]
        if root_path:
            cmd.extend(["-path", search_root])
        q_terms = [query]
        if exts:
            q_terms.append("ext:" + ";".join(exts))
        cmd.extend(q_terms)
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6.0, creationflags=creationflags)
            if proc.returncode == 0:
                lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][:limit]
                return {"backend": "everything", "query": query, "root": root_path or "*", "count": len(lines), "results": lines}
        except Exception:
            if mode == "everything":
                raise

    # 2. fd.exe (super fast Rust finder installed via WinGet)
    fd = (shutil.which("fd") or shutil.which("fd.exe")) if mode in ("auto", "fd") else None
    if fd:
        cmd = [fd, "--max-results", str(limit), "--color", "never", "--ignore-case"]
        for ext in exts:
            cmd.extend(["-e", ext])
        cmd.extend(["--", query, search_root])
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15.0, creationflags=creationflags)
        if proc.returncode in (0, 1):
            lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][:limit]
            return {"backend": "fd", "query": query, "root": search_root, "count": len(lines), "results": lines}

    # 3. rg --files fallback
    rg = (shutil.which("rg") or shutil.which("rg.exe")) if mode in ("auto", "rg_files") else None
    if rg:
        cmd = [rg, "--files", search_root]
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15.0, creationflags=creationflags)
        q_low = query.lower()
        hits = []
        for ln in proc.stdout.splitlines():
            if q_low in ln.lower():
                if exts and not any(ln.lower().endswith("." + e) for e in exts):
                    continue
                hits.append(ln.strip())
                if len(hits) >= limit:
                    break
        return {"backend": "rg_files", "query": query, "root": search_root, "count": len(hits), "results": hits}

    # 4. Pure Python walk fallback
    q_low = query.lower()
    hits = []
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "AppData"}
    for dirpath, dirnames, filenames in os.walk(search_root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fn in filenames:
            if q_low in fn.lower():
                if exts and not any(fn.lower().endswith("." + e) for e in exts):
                    continue
                hits.append(os.path.join(dirpath, fn))
                if len(hits) >= limit:
                    return {"backend": "python_walk", "query": query, "root": search_root, "count": len(hits), "results": hits}
    return {"backend": "python_walk", "query": query, "root": search_root, "count": len(hits), "results": hits}


# ---------------------------------------------------------------------------
# DPI-Aware Screenshot Capture (PIL.ImageGrab + System.Drawing Fallback)
# ---------------------------------------------------------------------------

def _current_desktop_name() -> str:
    try:
        hdesk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        if not hdesk:
            return ""
        buf = ctypes.create_unicode_buffer(256)
        need = wt.DWORD(0)
        if user32.GetUserObjectInformationW(hdesk, 2, buf, 512, ctypes.byref(need)):
            return buf.value
    except Exception:
        pass
    return ""


def _capture_bbox_to_png(bbox: Tuple[int, int, int, int], dest: Path, max_width: Optional[int] = None) -> Tuple[int, int, str]:
    x1, y1, x2, y2 = bbox
    w, h = max(1, x2 - x1), max(1, y2 - y1)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image, ImageGrab  # type: ignore

        img = ImageGrab.grab(bbox=(x1, y1, x2, y2), all_screens=True)
        if max_width and img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((int(max_width), max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
        img.save(str(dest), format="PNG", optimize=True)
        return img.width, img.height, "PIL.ImageGrab"
    except Exception:
        pass

    # Pure .NET System.Drawing fallback (zero pip dependencies)
    out_w, out_h = w, h
    if max_width and w > max_width:
        out_w = int(max_width)
        out_h = max(1, int(h * (max_width / float(w))))
    dest_b64 = base64.b64encode(str(dest).encode("utf-8")).decode("ascii")
    ps = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$dest = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{dest_b64}'))
$bmp = New-Object System.Drawing.Bitmap({w}, {h})
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen({x1}, {y1}, 0, 0, (New-Object System.Drawing.Size({w}, {h})))
$g.Dispose()
if ({out_w} -ne {w}) {{
    $scaled = New-Object System.Drawing.Bitmap({out_w}, {out_h})
    $sg = [System.Drawing.Graphics]::FromImage($scaled)
    $sg.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $sg.DrawImage($bmp, 0, 0, {out_w}, {out_h})
    $sg.Dispose()
    $bmp.Dispose()
    $scaled.Save($dest, [System.Drawing.Imaging.ImageFormat]::Png)
    $scaled.Dispose()
}} else {{
    $bmp.Save($dest, [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}}
Write-Output 'ok'
"""
    rc, _, err = _run_ps_encoded(ps, timeout=15.0)
    if rc != 0 or not dest.exists():
        raise RuntimeError(f"Screenshot capture failed: {err}")
    return out_w, out_h, "System.Drawing"


def _encode_png_bgra(bgra: bytes, width: int, height: int) -> bytes:
    """Zero-dependency PNG encoder converting top-down 32-bit BGRA pixels to RGB PNG."""
    stride = width * 4
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # Filter type None
        row = bgra[y * stride : (y + 1) * stride]
        # Convert BGRA -> RGB
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        rows.extend(rgb)

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + ctype + data + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + _chunk(b"IEND", b"")


def _capture_window_printwindow(hwnd: int, dest: Path, max_width: Optional[int] = None) -> Optional[Tuple[int, int, str]]:
    """True background Win32 PrintWindow(PW_RENDERFULLCONTENT) capture (works even when occluded)."""
    if os.name != "nt":
        return None
    raw, _ = _window_rects(hwnd)
    w, h = raw.right - raw.left, raw.bottom - raw.top
    if w <= 0 or h <= 0:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    hdc_win = user32.GetWindowDC(hwnd)
    if not hdc_win:
        return None
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    if not hdc_mem:
        user32.ReleaseDC(hwnd, hdc_win)
        return None
    hbmp = None
    old_obj = None
    try:
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # Top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            return None
        old_obj = gdi32.SelectObject(hdc_mem, hbmp)
        ok = bool(user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT))
        if not ok:
            ok = bool(user32.PrintWindow(hwnd, hdc_mem, 0))
        if not ok:
            return None
        buf = ctypes.string_at(bits.value, w * h * 4)
        # Reject all-zero black captures (some DirectComposition windows) so caller falls back to bbox
        if not any(buf[0::4]) and not any(buf[1::4]) and not any(buf[2::4]):
            return None
        try:
            from PIL import Image  # type: ignore

            img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
            if max_width and img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((int(max_width), max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
            img.save(str(dest), format="PNG", optimize=True)
            return img.width, img.height, "Win32.PrintWindow+PIL"
        except Exception:
            dest.write_bytes(_encode_png_bgra(buf, w, h))
            return w, h, "Win32.PrintWindow"
    except Exception:
        return None
    finally:
        if old_obj:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)


def _list_windows_scripts(include_scheduled_tasks: bool = True) -> Dict[str, Any]:
    raycast_dir = Path.home() / ".config" / "raycast" / "scripts"
    local_bin = Path.home() / ".local" / "bin"
    raycast_scripts = (
        sorted(p.name for p in raycast_dir.iterdir() if p.is_file())
        if raycast_dir.is_dir()
        else []
    )
    local_scripts = (
        sorted(p.name for p in local_bin.iterdir() if p.is_file())
        if local_bin.is_dir()
        else []
    )
    tasks: List[Dict[str, str]] = []
    if include_scheduled_tasks and os.name == "nt":
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.run(
                ["schtasks.exe", "/Query", "/FO", "CSV", "/NH"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                reader = csv.reader(io.StringIO(proc.stdout))
                for row in reader:
                    if not row:
                        continue
                    tname = row[0].strip()
                    if not tname or tname.startswith("\\Microsoft\\"):
                        continue
                    tasks.append({
                        "name": tname,
                        "next_run": row[1].strip() if len(row) > 1 else "",
                        "status": row[2].strip() if len(row) > 2 else "",
                    })
                    if len(tasks) >= 60:
                        break
        except Exception:
            pass
    return {
        "raycast_scripts": raycast_scripts,
        "local_bin": local_scripts,
        "scheduled_tasks": tasks,
    }


def capture_screenshot(args: Dict[str, Any]) -> Dict[str, Any]:
    monitors = get_monitors()
    target = (args.get("target") or "").strip().lower()
    display = (args.get("display") or "").strip()
    if not target:
        target = "monitor" if display else "primary"

    out_arg = (args.get("output_path") or "").strip()
    if out_arg:
        dest = Path(out_arg).expanduser()
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = Path(tempfile.gettempdir()) / f"win_bridge_{target}_{ts}.png"

    max_width = args.get("max_width")
    max_width_int = int(max_width) if max_width else None

    if target == "primary":
        mon = next((m for m in monitors if m["primary"]), monitors[0])
        b = mon["bounds"]
        bbox = (b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"])
        w, h, backend = _capture_bbox_to_png(bbox, dest, max_width_int)
        meta = {"monitor": mon["name"], "device": mon["device"]}
    elif target == "monitor":
        mon = resolve_monitor(display or "primary", monitors)
        if not mon:
            raise ValueError(f"Display not found: {display!r}. Available: {[m['name'] for m in monitors]}")
        b = mon["bounds"]
        bbox = (b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"])
        w, h, backend = _capture_bbox_to_png(bbox, dest, max_width_int)
        meta = {"monitor": mon["name"], "device": mon["device"]}
    elif target == "all":
        min_x = min(m["bounds"]["x"] for m in monitors)
        min_y = min(m["bounds"]["y"] for m in monitors)
        max_x = max(m["bounds"]["x"] + m["bounds"]["w"] for m in monitors)
        max_y = max(m["bounds"]["y"] + m["bounds"]["h"] for m in monitors)
        bbox = (min_x, min_y, max_x, max_y)
        w, h, backend = _capture_bbox_to_png(bbox, dest, max_width_int)
        meta = {"monitors": [m["name"] for m in monitors]}
    elif target == "window":
        hwnd, _ = _find_target_window(args, monitors)
        assert hwnd is not None
        _, ext = _window_rects(hwnd)
        bbox = (ext.left, ext.top, ext.right, ext.bottom)
        pw_res = _capture_window_printwindow(hwnd, dest, max_width_int)
        if pw_res is not None:
            w, h, backend = pw_res
        else:
            w, h, backend = _capture_bbox_to_png(bbox, dest, max_width_int)
        meta = {"hwnd": hwnd, "title": _window_title(hwnd)}
    else:
        raise ValueError(f"Unsupported target: {target!r}")

    return {
        "ok": dest.exists(),
        "path": str(dest),
        "target": target,
        "backend": backend,
        "width": w,
        "height": h,
        "bytes": dest.stat().st_size if dest.exists() else 0,
        "bbox": {"x1": bbox[0], "y1": bbox[1], "x2": bbox[2], "y2": bbox[3]},
        **meta,
    }


# ---------------------------------------------------------------------------
# MCP Tool Definitions
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "win_desktop_state",
        "description": "Inspect live Windows 11 desktop state: frontmost process/app, focused window title & rect, all monitors (EDID names, resolution, refresh rate, DPI, bounds, primary), default CoreAudio playback/capture endpoints + volume/mute, and system disks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_audio": {"type": "boolean", "default": True},
                "include_system": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "win_window_manage",
        "description": "List top-level visible Windows, focus/activate, snap (left, right, top, bottom, max, center, quadrants), minimize/maximize/restore, or move a window to a target display (e.g. 'PG32UCDP'/'Swift', 'Legion', 'android-phone', 'primary').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "focus", "snap", "move", "minimize", "maximize", "restore"],
                },
                "hwnd": {"type": "integer", "description": "Optional Win32 window handle from action='list'."},
                "title": {"type": "string", "description": "Optional case-insensitive substring match on window title."},
                "process": {"type": "string", "description": "Optional case-insensitive substring match on process name (e.g. 'Code', 'chrome', 'WindowsTerminal')."},
                "slot": {
                    "type": "string",
                    "enum": ["left", "right", "top", "bottom", "max", "center", "top_left", "top_right", "bottom_left", "bottom_right"],
                    "description": "Target snap slot when action='snap'.",
                },
                "display": {"type": "string", "description": "Target monitor alias/name/device (e.g. 'PG32UCDP', 'Swift', 'Legion', 'android-phone', 'primary', '1', '2')."},
                "limit": {"type": "integer", "default": 50, "description": "Max windows returned for action='list'."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "win_notify",
        "description": "Display a non-activating floating Agent Status HUD banner (zero focus theft, mirrors Hammerspoon agentHUD) and/or native Windows 11 Toast notification, with optional SAPI speech.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "default": "Antigravity"},
                "message": {"type": "string"},
                "mode": {"type": "string", "enum": ["hud", "toast", "both"], "default": "hud"},
                "duration_seconds": {"type": "number", "default": 3.0},
                "accent": {"type": "string", "enum": ["cyan", "purple", "emerald", "amber", "red"], "default": "cyan"},
                "speak": {"type": "boolean", "default": False},
            },
            "required": ["message"],
        },
    },
    {
        "name": "win_clipboard",
        "description": "Get or set Windows plaintext clipboard (UTF-8) directly via Win32 CF_UNICODETEXT.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set", "read", "write"]},
                "text": {"type": "string", "description": "Text to copy when action='set' or 'write'."},
                "max_chars": {"type": "integer", "default": 20000},
            },
            "required": ["action"],
        },
    },
    {
        "name": "win_search_files",
        "description": "Instant file search on Windows via Everything CLI (es.exe) if available, with automatic fallback to fd.exe, ripgrep (rg.exe, including optional content_search), or Python traversal.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Filename pattern, Everything query, or text pattern (when content_search=true)."},
                "path": {"type": "string", "description": "Optional root folder to scope search (defaults to user profile)."},
                "mode": {"type": "string", "enum": ["auto", "everything", "fd", "rg_files", "python"], "default": "auto"},
                "content_search": {"type": "boolean", "default": False},
                "extensions": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["query"],
        },
    },
    {
        "name": "win_screenshot",
        "description": "Capture a Per-Monitor DPI-aware PNG screenshot of the primary display, a named monitor, the full virtual desktop, or a specific window without stealing focus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_path": {"type": "string", "description": "Optional destination .png path (auto-generated in %TEMP% if omitted)."},
                "target": {"type": "string", "enum": ["primary", "monitor", "all", "window"], "default": "primary"},
                "display": {"type": "string", "description": "Monitor name/alias when target='monitor' (e.g. 'PG32UCDP', 'Legion', 'android-phone')."},
                "hwnd": {"type": "integer", "description": "Window handle when target='window'."},
                "title": {"type": "string", "description": "Window title substring when target='window'."},
                "process": {"type": "string", "description": "Process name substring when target='window'."},
                "max_width": {"type": "integer", "description": "Optional max pixel width for downscaling large 4K captures."},
            },
        },
    },
    {
        "name": "win_audio_guard",
        "description": "Windows AudioGuard (Hammerspoon AudioGuard counterpart): inspect Bluetooth headphones (WH-1000XM4, AirPods) & CoreAudio default playback/capture devices, pin a non-Bluetooth Realtek mic across all 3 CoreAudio roles to keep stereo A2DP intact, disable HFP degradation, or switch playback output.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "pin_mic", "disable_hfp", "set_output"], "default": "status"},
                "mic_match": {"type": "string", "description": "Optional microphone substring to pin (auto-selects non-BT Realtek mic if omitted)."},
                "out_match": {"type": "string", "description": "Output playback device substring when action='set_output'."},
                "device_pattern": {"type": "string", "default": "WH-1000XM4|AirPods|Hands-Free|HFP"},
            },
        },
    },
    {
        "name": "win_scripts_list",
        "description": "List available Windows automation entry points (counterpart to macos_shortcuts_list): Raycast Script Commands (~/.config/raycast/scripts), local helper scripts (~/.local/bin), and non-Microsoft user Windows Scheduled Tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_scheduled_tasks": {"type": "boolean", "default": True},
            },
        },
    },
]


# ---------------------------------------------------------------------------
# Tool Dispatcher
# ---------------------------------------------------------------------------

def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "win_desktop_state":
        monitors = get_monitors()
        fg = int(user32.GetForegroundWindow() or 0)
        focused = _describe_window(fg, monitors, fg) if fg else None

        now_local = datetime.now().astimezone()
        state: Dict[str, Any] = {
            "host": platform.node(),
            "desktop": _current_desktop_name(),
            "local_time": now_local.isoformat(),
            "timezone": now_local.tzname() or "UTC",
            "front_app": focused["process"] if focused else None,
            "focused_window": focused,
            "monitors": monitors,
        }

        if args.get("include_audio", True):
            audio = _run_audio_guard("status")
            if audio.get("ok"):
                r0 = (audio.get("default_render") or {}).get("console") or {}
                c0 = (audio.get("default_capture") or {}).get("console") or {}
                state["audio"] = {
                    "playback_device": r0.get("name"),
                    "playback_volume_pct": r0.get("volume_pct"),
                    "playback_muted": r0.get("muted"),
                    "capture_device": c0.get("name"),
                    "capture_volume_pct": c0.get("volume_pct"),
                    "capture_muted": c0.get("muted"),
                    "bluetooth_headphones_connected": audio.get("bluetooth_headphones_connected"),
                    "hfp_degradation_risk": audio.get("hfp_degradation_risk"),
                    "active_render_count": len(audio.get("active_render") or []),
                    "active_capture_count": len(audio.get("active_capture") or []),
                }
            else:
                state["audio"] = {"error": audio.get("error")}

        if args.get("include_system", True):
            disks = {}
            for drv in _get_fixed_drives():
                try:
                    du = shutil.disk_usage(drv)
                    disks[drv] = {
                        "free_gb": round(du.free / (1024 ** 3), 2),
                        "total_gb": round(du.total / (1024 ** 3), 2),
                    }
                except Exception:
                    pass
            state["system"] = {
                "os": f"Windows {platform.release()} ({platform.version()})",
                "cpu_count": os.cpu_count(),
                "memory": _get_memory_info(),
                "battery": _get_battery_status(),
                "disks": disks,
            }

        return {"content": [{"type": "text", "text": json.dumps(state, indent=2)}]}

    if name == "win_window_manage":
        action = (args.get("action") or "").strip().lower()
        monitors = get_monitors()
        if action == "list":
            wins = list_visible_windows(monitors, limit=int(args.get("limit", 50)))
            return {"content": [{"type": "text", "text": json.dumps({"count": len(wins), "windows": wins}, indent=2)}]}

        hwnd, _ = _find_target_window(args, monitors)
        assert hwnd is not None
        fg = int(user32.GetForegroundWindow() or 0)

        if action == "focus":
            ok = _focus_window(hwnd)
            info = _describe_window(hwnd, monitors, int(user32.GetForegroundWindow() or 0))
            return {"content": [{"type": "text", "text": json.dumps({"ok": ok, "action": "focus", "window": info}, indent=2)}]}

        if action == "minimize":
            user32.ShowWindow(hwnd, SW_MINIMIZE)
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "action": "minimize", "window": _describe_window(hwnd, monitors, fg)}, indent=2)}]}

        if action == "maximize":
            user32.ShowWindow(hwnd, SW_MAXIMIZE)
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "action": "maximize", "window": _describe_window(hwnd, monitors, fg)}, indent=2)}]}

        if action == "restore":
            user32.ShowWindow(hwnd, SW_RESTORE)
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "action": "restore", "window": _describe_window(hwnd, monitors, fg)}, indent=2)}]}

        if action == "move":
            disp = args.get("display") or ""
            target_mon = resolve_monitor(disp, monitors)
            if not target_mon:
                raise ValueError(f"Display not found: {disp!r}. Available: {[m['name'] for m in monitors]}")
            was_max = bool(user32.IsZoomed(hwnd))
            cur_mon = _monitor_for_hwnd(hwnd, monitors) or monitors[0]
            _, ext = _window_rects(hwnd)
            cur_w = max(320, ext.right - ext.left)
            cur_h = max(240, ext.bottom - ext.top)
            cw = cur_mon["work_area"]
            tw = target_mon["work_area"]
            rel_x = (ext.left - cw["x"]) / max(1, cw["w"])
            rel_y = (ext.top - cw["y"]) / max(1, cw["h"])
            new_w = min(cur_w, tw["w"])
            new_h = min(cur_h, tw["h"])
            new_x = int(max(tw["x"], min(tw["x"] + tw["w"] - new_w, tw["x"] + rel_x * tw["w"])))
            new_y = int(max(tw["y"], min(tw["y"] + tw["h"] - new_h, tw["y"] + rel_y * tw["h"])))
            _set_window_frame_compensated(hwnd, new_x, new_y, new_w, new_h)
            if was_max:
                user32.ShowWindow(hwnd, SW_MAXIMIZE)
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps({"ok": True, "action": "move", "display": target_mon["name"], "window": _describe_window(hwnd, monitors, fg)}, indent=2),
                }]
            }

        if action == "snap":
            slot = (args.get("slot") or "").strip().lower()
            if not slot:
                raise ValueError("slot is required for action='snap'")
            disp = (args.get("display") or "").strip()
            target_mon = resolve_monitor(disp, monitors) if disp else (_monitor_for_hwnd(hwnd, monitors) or monitors[0])
            if not target_mon:
                raise ValueError(f"Display not found: {disp!r}")
            wa = target_mon["work_area"]
            x, y, w, h = wa["x"], wa["y"], wa["w"], wa["h"]
            presets = {
                "left": (x, y, w // 2, h),
                "right": (x + w // 2, y, w - w // 2, h),
                "top": (x, y, w, h // 2),
                "bottom": (x, y + h // 2, w, h - h // 2),
                "max": (x, y, w, h),
                "center": (x + int(w * 0.15), y + int(h * 0.10), int(w * 0.70), int(h * 0.80)),
                "top_left": (x, y, w // 2, h // 2),
                "top_right": (x + w // 2, y, w - w // 2, h // 2),
                "bottom_left": (x, y + h // 2, w // 2, h - h // 2),
                "bottom_right": (x + w // 2, y + h // 2, w - w // 2, h - h // 2),
            }
            if slot not in presets:
                raise ValueError(f"Unknown snap slot: {slot!r}")
            tx, ty, tw, th = presets[slot]
            _set_window_frame_compensated(hwnd, tx, ty, tw, th)
            if slot == "max":
                user32.ShowWindow(hwnd, SW_MAXIMIZE)
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps({"ok": True, "action": "snap", "slot": slot, "display": target_mon["name"], "window": _describe_window(hwnd, monitors, fg)}, indent=2),
                }]
            }

        raise ValueError(f"Unsupported window action: {action!r}")

    if name == "win_notify":
        title = str(args.get("title") or "Antigravity")
        message = str(args.get("message") or "")
        if not message:
            raise ValueError("message is required for win_notify")
        mode = (args.get("mode") or "hud").strip().lower()
        duration = float(args.get("duration_seconds", 3.0))
        accent = str(args.get("accent") or "cyan")
        result: Dict[str, Any] = {"ok": True, "mode": mode, "title": title, "message": message}
        if mode in ("hud", "both"):
            send_hud_banner(title, message, duration_seconds=duration, accent=accent)
            result["hud_launched"] = True
        if mode in ("toast", "both"):
            toast_res = send_windows_toast(title, message)
            result.update(toast_res)
            if mode == "toast" and not toast_res.get("toast_ok"):
                result["ok"] = False
        if args.get("speak"):
            speak_async(f"{title}. {message}")
            result["spoken"] = True
        return {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]}

    if name == "win_clipboard":
        action = (args.get("action") or "").strip().lower()
        if action in ("get", "read"):
            txt = clipboard_get(max_chars=int(args.get("max_chars", 20000)))
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "action": "get", "length": len(txt), "text": txt}, indent=2)}]}
        if action in ("set", "write"):
            text = str(args.get("text") or "")
            n = clipboard_set(text)
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "action": "set", "chars_copied": n}, indent=2)}]}
        raise ValueError(f"Unsupported clipboard action: {action!r}")

    if name == "win_search_files":
        q = (args.get("query") or "").strip()
        if not q:
            raise ValueError("query is required for win_search_files")
        res = search_files(
            query=q,
            root_path=args.get("path"),
            mode=(args.get("mode") or "auto").strip().lower(),
            content_search=bool(args.get("content_search", False)),
            limit=int(args.get("limit", 30)),
            extensions=args.get("extensions"),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "win_screenshot":
        res = capture_screenshot(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "win_audio_guard":
        action = (args.get("action") or "status").strip().lower()
        res = _run_audio_guard(
            action=action,
            mic_match=str(args.get("mic_match") or ""),
            out_match=str(args.get("out_match") or ""),
            device_pattern=str(args.get("device_pattern") or ""),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "win_scripts_list":
        res = _list_windows_scripts(include_scheduled_tasks=bool(args.get("include_scheduled_tasks", True)))
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    raise ValueError(f"Unknown tool: {name}")


# ---------------------------------------------------------------------------
# Stdio JSON-RPC Loop (Supports Both Newline-Delimited & Content-Length)
# ---------------------------------------------------------------------------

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
                    "serverInfo": {"name": "windows-bridge", "version": "2.0.0"},
                    "instructions": "Native Windows 11 desktop telemetry, window management, HUD/Toast notifications, clipboard, file/content search, PrintWindow/monitor screenshots, Bluetooth A2DP AudioGuard, and automation scripts discovery.",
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
