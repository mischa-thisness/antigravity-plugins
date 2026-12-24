#!/usr/bin/env python3
"""
macOS Native Bridge MCP Server v2.0.0 (OpenClaw + Sovereign OS Mastery).
Pure Python 3.9+ stdlib using subprocess + parameterized JXA + Hammerspoon IPC.
Full feature parity with windows-bridge:
  1. macos_system_status    - Live host health, frontmost app/window, monitors, audio, battery, disks
  2. macos_window_manage    - List, focus, snap (10 slots), move across displays, min/max/restore
  3. macos_notify           - Floating Agent HUD (Hammerspoon) & Notification Center banner + voice
  4. macos_clipboard        - UTF-8 clipboard get/set/read/write (pbpaste/pbcopy)
  5. macos_spotlight_search - Instant Spotlight (mdfind) + fd/rg/Python file & content search
  6. macos_capture_screen   - Multi-monitor / window / full-desktop silent PNG capture + resize
  7. macos_audio_guard      - CoreAudio & Bluetooth A2DP AudioGuard (pin non-BT mic / switch output)
  8. macos_reminders        - List or create Apple Reminders via parameterized JXA
  9. macos_notes            - Search or create Apple Notes (HTML-escaped) via parameterized JXA
 10. macos_shortcuts_list   - List Apple Shortcuts & local automation scripts
"""
from __future__ import annotations

import html
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}


def _find_bin(*candidates: str) -> Optional[str]:
    for cand in candidates:
        if not cand:
            continue
        if "/" in cand:
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        else:
            hit = shutil.which(cand)
            if hit:
                return hit
    return None


def _env_with_brew() -> Dict[str, str]:
    env = dict(os.environ)
    extra = ["/opt/homebrew/bin", "/opt/homebrew/sbin", str(Path.home() / ".local/bin"), "/usr/local/bin"]
    cur = env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    parts = [p for p in extra if p not in cur.split(":")]
    if parts:
        env["PATH"] = ":".join(parts) + ":" + cur
    # Apps started from the Dock have no locale, and then pbcopy / pbpaste garble non-ASCII text.
    if not (env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG")):
        env["LC_CTYPE"] = "UTF-8"
    return env


def run_cmd(argv: List[str], input_text: Optional[str] = None, timeout: float = 10.0, env: Optional[Dict[str, str]] = None, strip: bool = True) -> str:
    proc = subprocess.run(
        argv,
        # Without DEVNULL a child would read the MCP client's request stream.
        **({"input": input_text} if input_text is not None else {"stdin": subprocess.DEVNULL}),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        env=env or _env_with_brew(),
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip())
    return proc.stdout.strip() if strip else proc.stdout


def run_jxa(script: str, payload: Dict[str, Any], timeout: float = 12.0) -> str:
    return run_cmd(
        ["/usr/bin/osascript", "-l", "JavaScript", "-", json.dumps(payload)],
        input_text=script,
        timeout=timeout,
    )


def _hs_bin() -> Optional[str]:
    return _find_bin("/opt/homebrew/bin/hs", "/usr/local/bin/hs", "hs")


def _run_hs(lua_code: str, timeout: float = 6.0) -> Optional[str]:
    hs = _hs_bin()
    if not hs:
        return None
    try:
        return run_cmd([hs, "-c", lua_code], timeout=timeout)
    except Exception:
        return None


def _switch_audio_bin() -> Optional[str]:
    return _find_bin("/opt/homebrew/bin/SwitchAudioSource", "/usr/local/bin/SwitchAudioSource", "SwitchAudioSource")


# ---------------------------------------------------------------------------
# Monitors, AudioGuard & Window Helpers (Hammerspoon IPC + JXA Fallback)
# ---------------------------------------------------------------------------

def _get_audio_status(device_pattern: str = "WH-1000XM4|AirPods|Bose|Beats|Hands-Free|HFP") -> Dict[str, Any]:
    sas = _switch_audio_bin()
    out_dev = None
    in_dev = None
    outputs: List[str] = []
    inputs: List[str] = []
    if sas:
        try:
            out_dev = run_cmd([sas, "-c", "-t", "output"], timeout=4.0)
        except Exception:
            pass
        try:
            in_dev = run_cmd([sas, "-c", "-t", "input"], timeout=4.0)
        except Exception:
            pass
        try:
            outputs = [ln.strip() for ln in run_cmd([sas, "-a", "-t", "output"], timeout=4.0).splitlines() if ln.strip()]
        except Exception:
            pass
        try:
            inputs = [ln.strip() for ln in run_cmd([sas, "-a", "-t", "input"], timeout=4.0).splitlines() if ln.strip()]
        except Exception:
            pass

    vol_pct: Optional[int] = None
    in_vol_pct: Optional[int] = None
    muted: Optional[bool] = None
    try:
        vraw = run_cmd(["/usr/bin/osascript", "-e", "get volume settings"], timeout=4.0)
        m_out = re.search(r"output volume:(\d+)", vraw)
        m_in = re.search(r"input volume:(\d+)", vraw)
        m_mut = re.search(r"output muted:(true|false)", vraw, re.I)
        if m_out:
            vol_pct = int(m_out.group(1))
        if m_in:
            in_vol_pct = int(m_in.group(1))
        if m_mut:
            muted = m_mut.group(1).lower() == "true"
    except Exception:
        pass

    pat = re.compile(device_pattern or "WH-1000XM4|AirPods|Hands-Free|HFP", re.I)
    bt_connected = bool((out_dev and pat.search(out_dev)) or any(pat.search(d) for d in outputs))
    hfp_risk = bool(in_dev and pat.search(in_dev))

    return {
        "ok": bool(sas or vol_pct is not None),
        "switch_audio_source_installed": bool(sas),
        "playback_device": out_dev,
        "playback_volume_pct": vol_pct,
        "playback_muted": muted,
        "capture_device": in_dev,
        "capture_volume_pct": in_vol_pct,
        "bluetooth_headphones_connected": bt_connected,
        "hfp_degradation_risk": hfp_risk,
        "active_outputs": outputs,
        "active_inputs": inputs,
    }


def _get_monitors() -> List[Dict[str, Any]]:
    # 1. Try Hammerspoon for live logical screen frames + names
    lua = r"""
    local out = {}
    local primary = hs.screen.primaryScreen()
    for i, s in ipairs(hs.screen.allScreens()) do
      local f = s:fullFrame()
      local w = s:frame()
      local mode = s:currentMode() or {}
      table.insert(out, {
        index = i,
        id = s:id(),
        name = s:name() or ("Display " .. i),
        primary = (primary ~= nil and s:id() == primary:id()),
        refresh_hz = mode.freq,
        scale = mode.scale,
        bounds = { x = math.floor(f.x), y = math.floor(f.y), w = math.floor(f.w), h = math.floor(f.h) },
        work_area = { x = math.floor(w.x), y = math.floor(w.y), w = math.floor(w.w), h = math.floor(w.h) },
      })
    end
    return hs.json.encode(out)
    """
    hs_out = _run_hs(lua, timeout=4.0)
    if hs_out:
        try:
            parsed = json.loads(hs_out)
            if isinstance(parsed, list) and parsed:
                return parsed
        except Exception:
            pass

    # 2. Fallback to system_profiler SPDisplaysDataType -json
    monitors: List[Dict[str, Any]] = []
    try:
        raw = run_cmd(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"], timeout=6.0)
        data = json.loads(raw)
        idx = 1
        for gpu in data.get("SPDisplaysDataType", []):
            for disp in gpu.get("spdisplays_ndrvs", []):
                monitors.append({
                    "index": idx,
                    "name": disp.get("_name") or f"Display {idx}",
                    "primary": disp.get("spdisplays_main") == "spdisplays_yes",
                    "resolution": disp.get("_spdisplays_resolution") or disp.get("spdisplays_resolution"),
                    "is_internal": disp.get("spdisplays_connection_type") == "spdisplays_internal",
                })
                idx += 1
    except Exception:
        pass
    return monitors


def _get_frontmost_info() -> Dict[str, Any]:
    lua = r"""
    local w = hs.window.focusedWindow()
    local app = hs.application.frontmostApplication()
    local out = { front_app = app and app:name() or nil, bundle_id = app and app:bundleID() or nil }
    if w then
      local f = w:frame()
      local sc = w:screen()
      out.focused_window = {
        id = w:id(),
        app = w:application() and w:application():name() or nil,
        title = w:title() or "",
        rect = { x = math.floor(f.x), y = math.floor(f.y), w = math.floor(f.w), h = math.floor(f.h) },
        monitor_name = sc and sc:name() or nil,
        is_minimized = w:isMinimized(),
        is_fullscreen = w:isFullScreen(),
      }
    end
    return hs.json.encode(out)
    """
    hs_out = _run_hs(lua, timeout=4.0)
    if hs_out:
        try:
            parsed = json.loads(hs_out)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    # JXA fallback (no Hammerspoon required)
    jxa = """
    function run() {
      const se = Application("System Events");
      const procs = se.applicationProcesses.whose({ frontmost: true })();
      if (!procs.length) return JSON.stringify({ front_app: null, focused_window: null });
      const p = procs[0];
      let win = null;
      try {
        const ws = p.windows();
        if (ws.length) {
          const w = ws[0];
          const pos = w.position();
          const sz = w.size();
          win = { app: p.name(), title: w.name() || "", rect: { x: pos[0], y: pos[1], w: sz[0], h: sz[1] } };
        }
      } catch (e) {}
      return JSON.stringify({ front_app: p.name(), bundle_id: p.bundleIdentifier(), focused_window: win });
    }
    """
    try:
        return json.loads(run_jxa(jxa, {}, timeout=5.0))
    except Exception:
        return {"front_app": None, "focused_window": None}


def _window_manage(args: Dict[str, Any]) -> Dict[str, Any]:
    action = (args.get("action") or "").strip().lower()
    if action not in {"list", "focus", "snap", "move", "minimize", "maximize", "restore"}:
        raise ValueError(f"Unsupported window action: {action!r}")

    # Prefer Hammerspoon Lua IPC (full multi-monitor AX control with zero mouse hijack)
    if _hs_bin():
        payload_json = json.dumps(args)
        # Escape safely as Lua long bracket string using base64-like JSON via hs.json.decode
        # Use Python json.dumps to produce a double-quoted JSON literal compatible with Lua string escaping
        lua_payload_lit = json.dumps(payload_json)
        lua = f"""
        local p = hs.json.decode({lua_payload_lit})
        local action = string.lower(p.action or "")
        local function descWin(w, fgId)
          local f = w:frame()
          local sc = w:screen()
          local a = w:application()
          return {{
            id = w:id(),
            pid = a and a:pid() or 0,
            app = a and a:name() or "",
            title = w:title() or "",
            rect = {{ x = math.floor(f.x), y = math.floor(f.y), w = math.floor(f.w), h = math.floor(f.h) }},
            monitor_name = sc and sc:name() or nil,
            is_minimized = w:isMinimized(),
            is_fullscreen = w:isFullScreen(),
            is_foreground = (fgId ~= nil and w:id() == fgId),
          }}
        end
        local function resolveScreen(sel)
          local screens = hs.screen.allScreens()
          if not sel or sel == "" then return nil end
          local low = string.lower(sel)
          if low == "primary" then return hs.screen.primaryScreen() end
          if low == "secondary" then
            local pri = hs.screen.primaryScreen()
            for _, s in ipairs(screens) do if not pri or s:id() ~= pri:id() then return s end end
            return screens[1]
          end
          local idx = tonumber(low)
          if idx and idx >= 1 and idx <= #screens then return screens[idx] end
          for _, s in ipairs(screens) do
            local nm = string.lower(s:name() or "")
            if nm == low or string.find(nm, low, 1, true) then return s end
            if (string.find(low, "builtin", 1, true) or string.find(low, "built-in", 1, true) or string.find(low, "internal", 1, true) or string.find(low, "retina", 1, true)) and (string.find(nm, "built-in", 1, true) or string.find(nm, "color lcd", 1, true)) then
              return s
            end
            if (string.find(low, "swift", 1, true) or string.find(low, "pg32", 1, true) or string.find(low, "asus", 1, true)) and (string.find(nm, "pg32", 1, true) or string.find(nm, "asus", 1, true)) then
              return s
            end
          end
          return nil
        end
        local fg = hs.window.focusedWindow()
        local fgId = fg and fg:id() or nil
        if action == "list" then
          local limit = tonumber(p.limit) or 50
          local out = {{}}
          for _, w in ipairs(hs.window.visibleWindows()) do
            if w:isStandard() and (w:title() or "") ~= "" then
              table.insert(out, descWin(w, fgId))
              if #out >= limit then break end
            end
          end
          return hs.json.encode({{ ok = true, backend = "hammerspoon", count = #out, windows = out }})
        end
        local target = nil
        if p.window_id ~= nil then
          target = hs.window.get(tonumber(p.window_id))
        elseif (p.title and p.title ~= "") or (p.app and p.app ~= "") or (p.process and p.process ~= "") then
          local tq = string.lower(p.title or "")
          local aq = string.lower(p.app or p.process or "")
          for _, w in ipairs(hs.window.allWindows()) do
            local wt = string.lower(w:title() or "")
            local wa = string.lower((w:application() and w:application():name()) or "")
            local okT = (tq == "" or string.find(wt, tq, 1, true) ~= nil)
            local okA = (aq == "" or string.find(wa, aq, 1, true) ~= nil)
            if okT and okA and w:isStandard() then
              target = w
              break
            end
          end
        else
          target = fg
        end
        if not target then
          return hs.json.encode({{ ok = false, error = "No matching window found." }})
        end
        if action == "focus" then
          target:unminimize()
          target:focus()
        elseif action == "minimize" then
          target:minimize()
        elseif action == "maximize" then
          target:unminimize()
          target:maximize(0)
        elseif action == "restore" then
          target:unminimize()
        elseif action == "move" then
          local sc = resolveScreen(p.display or "")
          if not sc then return hs.json.encode({{ ok = false, error = "Display not found: " .. tostring(p.display) }}) end
          target:unminimize()
          target:moveToScreen(sc, true, true, 0)
        elseif action == "snap" then
          local slot = string.lower(p.slot or "")
          local sc = (p.display and p.display ~= "") and resolveScreen(p.display) or target:screen()
          if not sc then return hs.json.encode({{ ok = false, error = "Display not found: " .. tostring(p.display) }}) end
          local wa = sc:frame()
          local slots = {{
            left = {{ wa.x, wa.y, wa.w / 2, wa.h }},
            right = {{ wa.x + wa.w / 2, wa.y, wa.w / 2, wa.h }},
            top = {{ wa.x, wa.y, wa.w, wa.h / 2 }},
            bottom = {{ wa.x, wa.y + wa.h / 2, wa.w, wa.h / 2 }},
            max = {{ wa.x, wa.y, wa.w, wa.h }},
            center = {{ wa.x + wa.w * 0.15, wa.y + wa.h * 0.10, wa.w * 0.70, wa.h * 0.80 }},
            top_left = {{ wa.x, wa.y, wa.w / 2, wa.h / 2 }},
            top_right = {{ wa.x + wa.w / 2, wa.y, wa.w / 2, wa.h / 2 }},
            bottom_left = {{ wa.x, wa.y + wa.h / 2, wa.w / 2, wa.h / 2 }},
            bottom_right = {{ wa.x + wa.w / 2, wa.y + wa.h / 2, wa.w / 2, wa.h / 2 }},
          }}
          local rect = slots[slot]
          if not rect then return hs.json.encode({{ ok = false, error = "Unknown snap slot: " .. slot }}) end
          target:unminimize()
          target:setFrame({{ x = rect[1], y = rect[2], w = rect[3], h = rect[4] }}, 0)
        end
        return hs.json.encode({{ ok = true, backend = "hammerspoon", action = action, window = descWin(target, fgId) }})
        """
        hs_out = _run_hs(lua, timeout=8.0)
        if hs_out:
            parsed = json.loads(hs_out)
            if not parsed.get("ok"):
                raise RuntimeError(parsed.get("error") or "Hammerspoon window operation failed")
            return parsed

    # Pure JXA fallback (when Hammerspoon is not running)
    if args.get("window_id") is not None and action != "list":
        raise ValueError("window_id needs Hammerspoon (hs) to be running; use app or title instead.")
    jxa = """
    function run(argv) {
      const p = JSON.parse(argv[0]);
      const action = (p.action || "").toLowerCase();
      const se = Application("System Events");
      const limit = p.limit || 50;
      if (action === "list") {
        const out = [];
        const procs = se.applicationProcesses.whose({ backgroundOnly: false })();
        for (const proc of procs) {
          let ws = [];
          try { ws = proc.windows(); } catch (e) { continue; }
          for (const w of ws) {
            try {
              const title = w.name() || "";
              if (!title) continue;
              const pos = w.position();
              const sz = w.size();
              out.push({
                app: proc.name(),
                title: title,
                rect: { x: pos[0], y: pos[1], w: sz[0], h: sz[1] },
                is_foreground: proc.frontmost(),
              });
              if (out.length >= limit) break;
            } catch (e) {}
          }
          if (out.length >= limit) break;
        }
        return JSON.stringify({ ok: true, backend: "jxa", count: out.length, windows: out });
      }
      const aq = (p.app || p.process || "").toLowerCase();
      const tq = (p.title || "").toLowerCase();
      const procs = se.applicationProcesses.whose({ backgroundOnly: false })();
      let matchProc = null, matchWin = null;
      for (const proc of procs) {
        const pn = (proc.name() || "").toLowerCase();
        if (aq && !pn.includes(aq)) continue;
        if (!aq && !tq && !proc.frontmost()) continue;
        let ws = [];
        try { ws = proc.windows(); } catch (e) { continue; }
        for (const w of ws) {
          const wn = (w.name() || "").toLowerCase();
          if (tq && !wn.includes(tq)) continue;
          matchProc = proc;
          matchWin = w;
          break;
        }
        if (matchWin) break;
      }
      if (!matchProc || !matchWin) return JSON.stringify({ ok: false, error: "No matching window found via System Events." });
      if (action === "focus") {
        matchProc.frontmost = true;
        try { matchWin.actions.byName("AXRaise").perform(); } catch (e) {}
      } else if (action === "minimize") {
        try { matchWin.attributes.byName("AXMinimized").value = true; } catch (e) {}
      } else if (action === "restore") {
        try { matchWin.attributes.byName("AXMinimized").value = false; } catch (e) {}
      } else {
        return JSON.stringify({ ok: false, error: "Action '" + action + "' requires Hammerspoon (hs) IPC to be running." });
      }
      return JSON.stringify({ ok: true, backend: "jxa", action: action, app: matchProc.name(), title: matchWin.name() || "" });
    }
    """
    res = json.loads(run_jxa(jxa, args, timeout=10.0))
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "JXA window operation failed")
    return res


def _search_files(args: Dict[str, Any]) -> Dict[str, Any]:
    query = (args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    only_in = args.get("only_in") or args.get("path")
    search_root = os.path.expanduser(only_in) if only_in else os.path.expanduser("~")
    limit = max(1, min(int(args.get("limit", 25) or 25), 200))
    mode = (args.get("mode") or "auto").strip().lower()
    content_search = bool(args.get("content_search", False))
    exts = [str(e).lstrip(".").lower() for e in (args.get("extensions") or []) if str(e).strip()]

    if content_search:
        rg = _find_bin("/opt/homebrew/bin/rg", "/usr/local/bin/rg", "rg")
        if rg:
            cmd = [rg, "--line-number", "--no-heading", "--color", "never", "--max-count", "5", "--smart-case"]
            for ext in exts:
                cmd.extend(["-g", f"*.{ext}"])
            cmd.extend(["--", query, search_root])
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15.0, env=_env_with_brew())
            matches = []
            for ln in proc.stdout.splitlines():
                parts = ln.split(":", 2)
                if len(parts) == 3 and parts[1].isdigit():
                    matches.append({"path": parts[0], "line": int(parts[1]), "text": parts[2][:240]})
                if len(matches) >= limit:
                    break
            return {"backend": "rg_content", "query": query, "root": search_root, "count": len(matches), "results": matches}

        # Pure Python content fallback
        q_low = query.lower()
        matches = []
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "Library"}
        for dp, dns, fns in os.walk(search_root):
            dns[:] = [d for d in dns if d not in skip_dirs]
            for fn in fns:
                if exts and not any(fn.lower().endswith("." + e) for e in exts):
                    continue
                fp = os.path.join(dp, fn)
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

    # 1. Spotlight (mdfind)
    if mode in ("auto", "spotlight") and os.path.exists("/usr/bin/mdfind"):
        cmd = ["/usr/bin/mdfind"]
        if only_in:
            cmd.extend(["-onlyin", search_root])
        # Guard against queries starting with '-' being interpreted as mdfind options
        md_query = query
        if md_query.startswith("-"):
            md_query = f'kMDItemFSName == "*{md_query}*"c'
        cmd.append(md_query)
        out = run_cmd(cmd, timeout=8.0)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        if exts:
            lines = [ln for ln in lines if any(ln.lower().endswith("." + e) for e in exts)]
        lines = lines[:limit]
        return {"backend": "spotlight", "query": query, "root": search_root if only_in else "*", "count": len(lines), "paths": lines, "results": lines}

    # 2. fd fallback
    fd = _find_bin("/opt/homebrew/bin/fd", "/usr/local/bin/fd", "fd") if mode in ("auto", "fd") else None
    if fd:
        cmd = [fd, "--max-results", str(limit), "--color", "never", "--ignore-case"]
        for ext in exts:
            cmd.extend(["-e", ext])
        cmd.extend(["--", query, search_root])
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15.0, env=_env_with_brew())
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][:limit]
        return {"backend": "fd", "query": query, "root": search_root, "count": len(lines), "paths": lines, "results": lines}

    # 3. Pure Python walk fallback
    q_low = query.lower()
    hits = []
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv"}
    for dp, dns, fns in os.walk(search_root):
        dns[:] = [d for d in dns if d not in skip_dirs]
        for fn in fns:
            if q_low in fn.lower():
                if exts and not any(fn.lower().endswith("." + e) for e in exts):
                    continue
                hits.append(os.path.join(dp, fn))
                if len(hits) >= limit:
                    return {"backend": "python_walk", "query": query, "root": search_root, "count": len(hits), "paths": hits, "results": hits}
    return {"backend": "python_walk", "query": query, "root": search_root, "count": len(hits), "paths": hits, "results": hits}


def _capture_screen(args: Dict[str, Any]) -> Dict[str, Any]:
    target = (args.get("target") or "").strip().lower()
    display = (args.get("display") or "").strip()
    if not target:
        if display:
            target = "monitor"
        elif args.get("window_id") or args.get("app") or args.get("title"):
            target = "window"
        else:
            target = "primary"

    out_arg = (args.get("output_path") or "").strip()
    if out_arg:
        dest = Path(os.path.expanduser(out_arg))
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = Path(tempfile.gettempdir()) / f"macos_bridge_{target}_{ts}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)

    cmd = ["/usr/sbin/screencapture", "-x"]
    meta: Dict[str, Any] = {}

    if target == "primary":
        cmd.extend(["-D", "1"])
        meta["display"] = 1
    elif target == "monitor":
        disp_idx = 1
        if display.isdigit():
            disp_idx = int(display)
        else:
            monitors = _get_monitors()
            low = display.lower()
            for m in monitors:
                nm = (m.get("name") or "").lower()
                if low == "primary" and m.get("primary"):
                    disp_idx = int(m["index"])
                    meta["monitor"] = m.get("name")
                    break
                if low == "secondary" and not m.get("primary"):
                    disp_idx = int(m["index"])
                    meta["monitor"] = m.get("name")
                    break
                if low in nm or (low in ("builtin", "built-in", "internal", "retina") and ("built-in" in nm or "color lcd" in nm)):
                    disp_idx = int(m["index"])
                    meta["monitor"] = m.get("name")
                    break
            else:
                if low and low != "primary":
                    raise ValueError(f"Display {display!r} not found. Available: {', '.join(str(m.get('name')) for m in monitors) or 'none reported'}")
        cmd.extend(["-D", str(disp_idx)])
        meta["display"] = disp_idx
    elif target == "window":
        wid = args.get("window_id")
        if wid is None:
            wres = _window_manage({"action": "list", "limit": 80})
            aq = (args.get("app") or args.get("process") or "").strip().lower()
            tq = (args.get("title") or "").strip().lower()
            for w in wres.get("windows", []):
                if aq and aq not in (w.get("app") or "").lower():
                    continue
                if tq and tq not in (w.get("title") or "").lower():
                    continue
                if not aq and not tq and not w.get("is_foreground"):
                    continue
                wid = w.get("id")
                meta["app"] = w.get("app")
                meta["title"] = w.get("title")
                break
        if wid is None:
            raise ValueError("Could not resolve macOS window_id for target='window' (ensure Hammerspoon is running or pass window_id).")
        cmd.extend(["-l", str(int(wid)), "-o"])
        meta["window_id"] = int(wid)
    elif target == "all":
        pass
    else:
        raise ValueError(f"Unsupported capture target: {target!r}")

    cmd.append(str(dest))
    run_cmd(cmd, timeout=12.0)

    max_width = args.get("max_width")
    if max_width and dest.exists() and os.path.exists("/usr/bin/sips"):
        try:
            mw = int(max_width)
            if mw > 0:
                run_cmd(["/usr/bin/sips", "--resampleWidth", str(mw), str(dest)], timeout=10.0)
                meta["resized_max_width"] = mw
        except Exception:
            pass

    return {
        "ok": dest.exists(),
        "captured": str(dest),
        "path": str(dest),
        "exists": dest.exists(),
        "target": target,
        "bytes": dest.stat().st_size if dest.exists() else 0,
        **meta,
    }


def _audio_guard(args: Dict[str, Any]) -> Dict[str, Any]:
    action = (args.get("action") or "status").strip().lower()
    pat_str = str(args.get("device_pattern") or "WH-1000XM4|AirPods|Bose|Beats|Hands-Free|HFP")

    if action == "status":
        return _get_audio_status(pat_str)

    sas = _switch_audio_bin()
    if action in ("pin_mic", "disable_hfp"):
        if not sas:
            raise RuntimeError("SwitchAudioSource is not installed (brew install switchaudio-osx).")
        st = _get_audio_status(pat_str)
        bt_pat = re.compile(pat_str, re.I)
        mic_match = (args.get("mic_match") or "").strip().lower()
        chosen = None
        for dev in st.get("active_inputs", []):
            if mic_match and mic_match in dev.lower():
                chosen = dev
                break
        if not chosen and not mic_match:
            # Prefer MacBook Pro Microphone, else first non-BT input
            for dev in st.get("active_inputs", []):
                if "macbook" in dev.lower() and "microphone" in dev.lower():
                    chosen = dev
                    break
            if not chosen:
                for dev in st.get("active_inputs", []):
                    if not bt_pat.search(dev):
                        chosen = dev
                        break
        if not chosen:
            raise RuntimeError(f"No matching non-Bluetooth microphone found in inputs: {st.get('active_inputs')}")
        run_cmd([sas, "-t", "input", "-s", chosen], timeout=5.0)
        after = _get_audio_status(pat_str)
        return {"ok": True, "action": action, "pinned_mic": chosen, "after": after}

    if action == "set_output":
        if not sas:
            raise RuntimeError("SwitchAudioSource is not installed (brew install switchaudio-osx).")
        out_match = (args.get("out_match") or "").strip().lower()
        if not out_match:
            raise ValueError("out_match is required for action='set_output'")
        st = _get_audio_status(pat_str)
        chosen = next((d for d in st.get("active_outputs", []) if out_match in d.lower()), None)
        if not chosen:
            raise RuntimeError(f"Output device matching {out_match!r} not found. Available: {st.get('active_outputs')}")
        run_cmd([sas, "-t", "output", "-s", chosen], timeout=5.0)
        return {"ok": True, "action": "set_output", "output_device": chosen, "after": _get_audio_status(pat_str)}

    if action == "set_volume":
        vol = args.get("volume_pct")
        if vol is None:
            raise ValueError("volume_pct (0-100) is required for action='set_volume'")
        v = max(0, min(100, int(vol)))
        run_cmd(["/usr/bin/osascript", "-e", f"set volume output volume {v}"], timeout=4.0)
        return {"ok": True, "action": "set_volume", "volume_pct": v}

    raise ValueError(f"Unsupported audio_guard action: {action!r}")


# ---------------------------------------------------------------------------
# MCP Tool Definitions
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "macos_system_status",
        "description": "Inspect live macOS desktop & host health: macOS version, frontmost application & focused window, monitors (names/bounds/Hz), CoreAudio playback/capture/volume & Bluetooth A2DP state, battery, disk free space, load averages, and local IANA timezone.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_audio": {"type": "boolean", "default": True},
                "include_system": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "macos_window_manage",
        "description": "List visible macOS windows, focus/activate, snap (left, right, top, bottom, max, center, quadrants), minimize/maximize/restore, or move a window to a target display (e.g. 'PG32UCDP', 'Built-in', 'primary', 'secondary', '1', '2') via Hammerspoon AX IPC with JXA fallback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "focus", "snap", "move", "minimize", "maximize", "restore"],
                },
                "window_id": {"type": "integer", "description": "Optional Hammerspoon/CGWindow ID from action='list'."},
                "app": {"type": "string", "description": "Optional case-insensitive substring match on application name."},
                "process": {"type": "string", "description": "Alias for app (parity with win_window_manage)."},
                "title": {"type": "string", "description": "Optional case-insensitive substring match on window title."},
                "slot": {
                    "type": "string",
                    "enum": ["left", "right", "top", "bottom", "max", "center", "top_left", "top_right", "bottom_left", "bottom_right"],
                },
                "display": {"type": "string", "description": "Target display alias/name/index (e.g. 'PG32UCDP', 'Built-in', 'primary', '1', '2')."},
                "limit": {"type": "integer", "default": 50},
            },
            "required": ["action"],
        },
    },
    {
        "name": "macos_spotlight_search",
        "description": "Instant macOS file & content search via Spotlight (mdfind), with optional content_search (ripgrep/Python), extension filters, and fd/Python fallbacks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Spotlight query, filename keyword, or text pattern (when content_search=true)."},
                "only_in": {"type": "string", "description": "Optional directory path to scope search."},
                "path": {"type": "string", "description": "Alias for only_in (parity with win_search_files)."},
                "mode": {"type": "string", "enum": ["auto", "spotlight", "fd", "python"], "default": "auto"},
                "content_search": {"type": "boolean", "default": False},
                "extensions": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "default": 25},
            },
            "required": ["query"],
        },
    },
    {
        "name": "macos_notify",
        "description": "Display a native macOS Notification Center banner ('toast'), a non-activating Hammerspoon floating Agent HUD ('hud'), or 'both', plus optional spoken voice alert.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "default": "Antigravity"},
                "message": {"type": "string"},
                "subtitle": {"type": "string", "default": "Antigravity"},
                "mode": {"type": "string", "enum": ["toast", "hud", "both"], "default": "toast"},
                "duration_seconds": {"type": "number", "default": 3.0},
                "accent": {"type": "string", "enum": ["cyan", "purple", "emerald", "amber", "red"], "default": "cyan"},
                "speak": {"type": "boolean", "default": False},
            },
            "required": ["message"],
        },
    },
    {
        "name": "macos_clipboard",
        "description": "Read current plaintext clipboard (pbpaste) or copy text directly to the macOS clipboard (pbcopy). Accepts read/get and write/set.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "write", "get", "set"]},
                "text": {"type": "string", "description": "Text to copy when action='write' or 'set'."},
                "max_chars": {"type": "integer", "default": 20000},
            },
            "required": ["action"],
        },
    },
    {
        "name": "macos_audio_guard",
        "description": "macOS AudioGuard (parity with win_audio_guard): inspect CoreAudio playback/input devices & Bluetooth headphones (WH-1000XM4, AirPods), pin MacBook Pro Microphone to prevent 16 kHz mono HFP degradation, switch playback output, or set volume.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "pin_mic", "disable_hfp", "set_output", "set_volume"], "default": "status"},
                "mic_match": {"type": "string", "description": "Optional microphone substring to pin (auto-selects MacBook Pro Microphone if omitted)."},
                "out_match": {"type": "string", "description": "Output playback device substring when action='set_output'."},
                "volume_pct": {"type": "integer", "description": "Output volume 0-100 when action='set_volume'."},
                "device_pattern": {"type": "string", "default": "WH-1000XM4|AirPods|Bose|Beats|Hands-Free|HFP"},
            },
        },
    },
    {
        "name": "macos_reminders",
        "description": "List incomplete Apple Reminders or create a new Reminder via safe parameterized JXA.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create"]},
                "list_name": {"type": "string", "description": "Optional Reminders list name."},
                "title": {"type": "string", "description": "Reminder title (required for create)."},
                "notes": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"],
        },
    },
    {
        "name": "macos_notes",
        "description": "Search Apple Notes titles/snippets or create a new Apple Note (HTML-escaped) via safe parameterized JXA.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["search", "create"]},
                "query": {"type": "string", "default": ""},
                "title": {"type": "string", "default": ""},
                "body": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 15},
            },
            "required": ["action"],
        },
    },
    {
        "name": "macos_shortcuts_list",
        "description": "List available Apple Shortcuts configured on this Mac (and optionally local ~/.local/bin scripts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_local_scripts": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "macos_capture_screen",
        "description": "Capture a silent PNG screenshot of the primary display, a named monitor, all displays, or a specific window (screencapture -x) without stealing focus, with optional max_width downscaling.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_path": {"type": "string", "description": "Optional destination .png path (auto-generated in /tmp if omitted)."},
                "target": {"type": "string", "enum": ["primary", "monitor", "all", "window"], "default": "primary"},
                "display": {"type": "string", "description": "Monitor name/alias/index when target='monitor' (e.g. 'PG32UCDP', 'Built-in', '1', '2')."},
                "window_id": {"type": "integer", "description": "Window ID when target='window'."},
                "app": {"type": "string", "description": "Application name substring when target='window'."},
                "title": {"type": "string", "description": "Window title substring when target='window'."},
                "max_width": {"type": "integer", "description": "Optional max pixel width for downscaling Retina captures."},
            },
        },
    },
]


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "macos_system_status":
        front = _get_frontmost_info()
        monitors = _get_monitors()
        tz_path = os.path.realpath("/etc/localtime")
        tz = tz_path.split("/zoneinfo/")[-1] if "/zoneinfo/" in tz_path else "UTC"
        info: Dict[str, Any] = {
            "host": platform.node(),
            "local_time": datetime.now().astimezone().isoformat(),
            "iana_timezone": tz,
            "front_app": front.get("front_app"),
            "focused_window": front.get("focused_window"),
            "monitors": monitors,
        }
        if args.get("include_audio", True):
            info["audio"] = _get_audio_status()
        if args.get("include_system", True):
            sw = run_cmd(["/usr/bin/sw_vers"]) if os.path.exists("/usr/bin/sw_vers") else platform.platform()
            batt = run_cmd(["/usr/bin/pmset", "-g", "batt"]) if os.path.exists("/usr/bin/pmset") else ""
            usage = shutil.disk_usage(os.path.expanduser("~"))
            info.update({
                "macos": sw.splitlines(),
                "battery": batt.splitlines(),
                "disk_free_gb": round(usage.free / (1024 ** 3), 2),
                "disk_total_gb": round(usage.total / (1024 ** 3), 2),
                "loadavg": os.getloadavg() if hasattr(os, "getloadavg") else None,
            })
        return {"content": [{"type": "text", "text": json.dumps(info, indent=2)}]}

    if name == "macos_window_manage":
        res = _window_manage(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "macos_spotlight_search":
        res = _search_files(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "macos_notify":
        title = str(args.get("title") or "Antigravity")
        message = str(args.get("message") or "")
        if not message:
            raise ValueError("message is required for macos_notify")
        subtitle = str(args.get("subtitle") or "Antigravity")
        mode = (args.get("mode") or "toast").strip().lower()
        duration = max(0.5, min(15.0, float(args.get("duration_seconds", 3.0))))
        result: Dict[str, Any] = {"ok": True, "mode": mode, "title": title, "message": message}

        if mode in ("hud", "both"):
            hud_text = f"{title}: {message}" if title and title != "Antigravity" else message
            # Decoded inside Lua: JSON's \uXXXX is not a valid escape in a Lua string.
            hud_lit = f"hs.json.decode({json.dumps(json.dumps([hud_text]))})[1]"
            hs_res = _run_hs(
                f"if type(agentHUD) == 'function' then agentHUD({hud_lit}, {duration}); return 'agentHUD' "
                f"else hs.alert.show({hud_lit}, {duration}); return 'hs.alert' end",
                timeout=4.0,
            )
            if hs_res is not None:
                result["hud_backend"] = hs_res
            elif mode == "hud":
                # Fallback to Notification Center if Hammerspoon is unavailable
                mode = "toast"
                result["hud_fallback"] = "notification_center"

        if mode in ("toast", "both"):
            jxa = """
            function run(argv) {
              const p = JSON.parse(argv[0]);
              const app = Application.currentApplication();
              app.includeStandardAdditions = true;
              app.displayNotification(p.message, { withTitle: p.title, subtitle: p.subtitle || "" });
              return "sent";
            }
            """
            run_jxa(jxa, {"title": title, "message": message, "subtitle": subtitle})
            result["toast_sent"] = True

        if args.get("speak"):
            subprocess.Popen(
                ["/usr/bin/say", f"{title}. {message}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            result["spoken"] = True

        return {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]}

    if name == "macos_clipboard":
        action = (args.get("action") or "").strip().lower()
        if action in ("read", "get"):
            max_chars = max(1, min(int(args.get("max_chars", 20000) or 20000), 200000))
            txt = run_cmd(["/usr/bin/pbpaste"], strip=False)
            return {"content": [{"type": "text", "text": txt[:max_chars]}]}
        if action in ("write", "set"):
            text = str(args.get("text") or "")
            run_cmd(["/usr/bin/pbcopy"], input_text=text)
            return {"content": [{"type": "text", "text": f"Copied {len(text)} chars to clipboard."}]}
        raise ValueError(f"Unsupported clipboard action: {action!r}")

    if name == "macos_audio_guard":
        res = _audio_guard(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    if name == "macos_reminders":
        if args.get("action") == "create" and not (args.get("title") or "").strip():
            raise ValueError("title is required for macos_reminders action='create'")
        jxa = """
        function run(argv) {
          const p = JSON.parse(argv[0]);
          const Rem = Application("Reminders");
          let list;
          if (p.list_name) {
            const matches = Rem.lists.whose({ name: p.list_name })();
            if (!matches.length) {
              const names = Rem.lists().map(l => l.name());
              throw new Error("Reminders list not found: " + p.list_name + ". Available: " + JSON.stringify(names));
            }
            list = matches[0];
          } else {
            list = Rem.defaultList();
          }
          if (p.action === "create") {
            const r = Rem.Reminder({ name: p.title, body: p.notes || "" });
            list.reminders.push(r);
            return JSON.stringify({ created: r.name(), id: r.id(), list: list.name() });
          }
          const items = list.reminders.whose({ completed: false })();
          const out = items.slice(0, p.limit || 20).map(x => ({ name: x.name(), body: x.body() || "" }));
          return JSON.stringify(out, null, 2);
        }
        """
        res = run_jxa(jxa, args, timeout=15.0)
        return {"content": [{"type": "text", "text": res}]}

    if name == "macos_notes":
        escaped_args = dict(args)
        if args.get("action") == "create":
            title_esc = html.escape(str(args.get("title") or "Untitled"))
            body_esc = html.escape(str(args.get("body") or "")).replace("\n", "<br/>")
            escaped_args["html_body"] = f"<h1>{title_esc}</h1><div>{body_esc}</div>"
        jxa = """
        function run(argv) {
          const p = JSON.parse(argv[0]);
          const Notes = Application("Notes");
          if (p.action === "create") {
            const n = Notes.Note({ body: p.html_body });
            Notes.defaultAccount().notes.push(n);
            return JSON.stringify({ created: n.name(), id: n.id() });
          }
          const q = (p.query || "").toLowerCase();
          const all = Notes.notes();
          const out = [];
          for (let i = 0; i < all.length && out.length < (p.limit || 15); i++) {
            const nm = all[i].name() || "";
            if (!q || nm.toLowerCase().includes(q)) {
              out.push({ name: nm, snippet: (all[i].plaintext() || "").slice(0, 220) });
            }
          }
          return JSON.stringify(out, null, 2);
        }
        """
        res = run_jxa(jxa, escaped_args, timeout=15.0)
        return {"content": [{"type": "text", "text": res}]}

    if name == "macos_shortcuts_list":
        shortcuts: List[str] = []
        if Path("/usr/bin/shortcuts").exists():
            out = run_cmd(["/usr/bin/shortcuts", "list"])
            shortcuts = [ln for ln in out.splitlines() if ln.strip()]
        if args.get("include_local_scripts"):
            local_bin = Path.home() / ".local" / "bin"
            local_scripts = sorted(p.name for p in local_bin.iterdir() if p.is_file()) if local_bin.is_dir() else []
            return {"content": [{"type": "text", "text": json.dumps({"shortcuts": shortcuts, "local_bin": local_scripts}, indent=2)}]}
        return {"content": [{"type": "text", "text": json.dumps(shortcuts, indent=2)}]}

    if name == "macos_capture_screen":
        res = _capture_screen(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    raise ValueError(f"Unknown tool: {name}")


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
                    "serverInfo": {"name": "macos-native-bridge", "version": "2.0.0"},
                    "instructions": "macOS Desktop Status, Window Management, AudioGuard, Spotlight/Content Search, HUD & Toast Notifications, Clipboard, Reminders, Notes, Shortcuts, and Multi-Monitor/Window Screen Capture.",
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
