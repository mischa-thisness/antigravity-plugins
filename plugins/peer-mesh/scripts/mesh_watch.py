#!/usr/bin/env python3
"""
mesh-watch: Live color-coded terminal monitor for Antigravity Peer Mesh (SSE stream + snapshot).

Usage:
  mesh-watch                       Stream live activity on this machine
  mesh-watch --interactive         Hide background cortex-sync and health checks
  mesh-watch --all                 Stream all configured mesh peers simultaneously
  mesh-watch --peer mac-workstation Stream a specific peer machine
  mesh-watch --once                Print current active jobs, SSH sessions & recent events, then exit
  mesh-watch --hud interactive     Toggle non-activating desktop HUD alerts (off|interactive|all)
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_peer_policy import load_mesh_credential, require_mesh_peer_url  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

CONFIG_DIR = Path.home() / ".config" / "antigravity-mesh"
TOKEN_FILE = CONFIG_DIR / "token"  # shared legacy token; the per-machine client_key sits next to it
PEERS_FILE = CONFIG_DIR / "peers.json"
NOISE_CATS = {"health", "cortex-sync", "cortex-artifacts"}
PRINT_LOCK = threading.Lock()


def _enable_win_ansi() -> None:
    if os.name != "nt":
        return
    try:
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(h, ctypes.byref(mode)):
            k32.SetConsoleMode(h, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
BLUE = "\033[34m"


# Remote peers control job output, summaries, SSH cmdlines and names. Strip C0 controls other than
# newline and tab, DEL and C1 controls (ESC, CSI, OSC, ...) before anything reaches the terminal, so
# remote text cannot move the cursor, retitle the window or write the clipboard (OSC 52).
_TERMINAL_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _safe(value) -> str:
    return _TERMINAL_CONTROL_RE.sub("", str(value if value is not None else ""))


def _sanitize(obj):
    """Recursively strip terminal control characters from every string in a decoded JSON value."""
    if isinstance(obj, str):
        return _safe(obj)
    if isinstance(obj, dict):
        return {_safe(k): _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    return obj


def _c_host(name: str) -> str:
    n = _safe(name or "?")
    low = n.lower()
    if "pixel" in low or "android" in low or "phone" in low:
        return f"{GREEN}{BOLD}{n}{RESET}"
    if "mac" in low or "darwin" in low or "osx" in low:
        return f"{MAGENTA}{BOLD}{n}{RESET}"
    if "win" in low:
        return f"{CYAN}{BOLD}{n}{RESET}"
    if "linux" in low or "server" in low:
        return f"{GREEN}{BOLD}{n}{RESET}"
    return f"{BOLD}{n}{RESET}"


def _c_status(status: str, rc=None) -> str:
    s = (status or "").lower()
    if s in ("running", "queued"):
        return f"{YELLOW}{BOLD}{s.upper()}{RESET}"
    if s == "ok":
        return f"{GREEN}{BOLD}OK{RESET}" + (f"{DIM}(rc={rc}){RESET}" if rc is not None else "")
    return f"{RED}{BOLD}{s.upper() or 'ERR'}{RESET}" + (f"{RED}(rc={rc}){RESET}" if rc is not None else "")


def _fmt_local_time(iso: str | None) -> str:
    if not iso:
        return datetime.now().strftime("%H:%M:%S")
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%H:%M:%S")
    except Exception:
        return str(iso)[11:19]


def _fmt_dur(ms) -> str:
    if ms is None:
        return ""
    if ms < 1000:
        return f"{ms}ms"
    return f"{ms / 1000:.1f}s"


def _load_cfg() -> tuple[dict, str]:
    cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    tok = load_mesh_credential(TOKEN_FILE)
    return cfg, tok


def _peer_url(cfg: dict, peer: str) -> tuple[str, str]:
    self_name = cfg.get("self") or socket.gethostname()
    peers = cfg.get("peers") or {}
    if peer in peers:
        pname = peer
    else:
        matches = [k for k in peers if peer.lower() in k.lower()]
        if not matches:
            raise SystemExit(f"Unknown peer '{peer}'. Known: {', '.join(peers.keys())}")
        pname = matches[0]
    if pname == self_name:
        return pname, f"http://127.0.0.1:{int(cfg.get('port') or 18789)}"
    meta = peers[pname] if isinstance(peers[pname], dict) else {}
    try:
        return pname, require_mesh_peer_url(str(meta.get("url") or ""), meta, pname)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def _http_json(url: str, token: str, method: str = "GET", payload: dict | None = None, timeout: int = 8) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-Mesh-Client": "mesh-watch",
        "X-Mesh-Silent": "1",
    }
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = ssl.create_default_context() if url.startswith("https://") else None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return _sanitize(json.loads(resp.read().decode("utf-8", errors="replace")))


def _print_event_line(target: str, ev: dict, *, prefix: str = "", interactive: bool = False) -> None:
    cat = ev.get("category", "other")
    if interactive and cat in NOISE_CATS:
        return
    ts = _fmt_local_time(ev.get("started_at") or ev.get("finished_at"))
    src = ev.get("source_peer", "?")
    dst = ev.get("target_peer") or target
    kind = (ev.get("kind") or "?").upper()
    client = ev.get("client") or ""
    dur = _fmt_dur(ev.get("duration_ms") if ev.get("duration_ms") is not None else ev.get("elapsed_ms"))
    summ = (ev.get("summary") or "").replace("\r", " ").replace("\n", " ↵ ")
    if len(summ) > 160:
        summ = summ[:157] + "..."
    tag_col = DIM if cat in NOISE_CATS else (GREEN if cat == "pixel-bridge" else BLUE)
    with PRINT_LOCK:
        print(
            f"{DIM}{ts}{RESET} {prefix}"
            f"{_c_host(src)} → {_c_host(dst)} "
            f"{tag_col}[{kind}/{cat}]{RESET} "
            f"{_c_status(ev.get('status', ''), ev.get('returncode'))} "
            f"{DIM}{dur} ({client}){RESET}\n"
            f"    {summ}"
        )
        sys.stdout.flush()


def _print_snapshot(target: str, base_url: str, token: str, limit: int, interactive: bool) -> None:
    q = urllib.parse.urlencode({"limit": limit, "hide_noise": "1" if interactive else "0", "include_ssh": "1"})
    act = _http_json(f"{base_url}/v1/activity?{q}", token)
    with PRINT_LOCK:
        print(f"\n{BOLD}═══ Peer Mesh Activity: {_c_host(target)} {DIM}(v{act.get('daemon_version')}, PID {act.get('pid')}, HUD={act.get('settings', {}).get('notify_mode')}){RESET} {BOLD}═══{RESET}")
    active = act.get("active") or []
    if active:
        with PRINT_LOCK:
            print(f"{YELLOW}{BOLD}● RUNNING RIGHT NOW ({len(active)}):{RESET}")
        for j in active:
            _print_event_line(target, j, prefix=f"{YELLOW}▶ {RESET}", interactive=False)
            live_out = (j.get("live_stdout") or "").strip()
            if live_out:
                with PRINT_LOCK:
                    for ln in live_out.splitlines()[-5:]:
                        print(f"      {DIM}│ {ln}{RESET}")
    else:
        with PRINT_LOCK:
            print(f"{DIM}● 0 mesh commands running right now.{RESET}")

    ssh = act.get("ssh") or {}
    ssh_sess = ssh.get("active_sessions") or []
    if ssh_sess:
        with PRINT_LOCK:
            print(f"{YELLOW}{BOLD}● ACTIVE SSH SESSIONS ({len(ssh_sess)}):{RESET}")
            for s in ssh_sess:
                print(f"    sshd-session PID {s.get('session_pid')} (started {_fmt_local_time(s.get('started'))})")
                for ch in s.get("children") or []:
                    print(f"      {CYAN}└─ PID {ch.get('pid')} {ch.get('name')}:{RESET} {ch.get('cmdline')}")
    recent_ssh = [x for x in (ssh.get("recent_logins") or []) if x.get("event") == "accepted"][:5]
    if recent_ssh:
        with PRINT_LOCK:
            print(f"{DIM}● Recent SSH logins:{RESET}")
            for lg in recent_ssh:
                print(f"    {DIM}{_fmt_local_time(lg.get('time'))}{RESET} {_c_host(lg.get('peer') or lg.get('remote_ip'))} → {_c_host(target)} ({lg.get('user')}@{lg.get('remote_ip')})")

    recent = list(reversed(act.get("recent") or []))
    if recent:
        with PRINT_LOCK:
            print(f"{BOLD}● Recent Mesh Events ({len(recent)}):{RESET}")
        for ev in recent:
            _print_event_line(target, ev, interactive=interactive)
    else:
        with PRINT_LOCK:
            print(f"{DIM}● No recorded events yet.{RESET}")


def _stream_peer(target: str, base_url: str, token: str, *, interactive: bool, show_output: bool, limit: int) -> None:
    seen_initial = False
    active_cats: dict[str, str] = {}
    while True:
        try:
            url = f"{base_url}/v1/events"
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "text/event-stream",
                    "X-Mesh-Client": "mesh-watch",
                },
            )
            ctx = ssl.create_default_context() if url.startswith("https://") else None
            with urllib.request.urlopen(req, timeout=45, context=ctx) as resp:
                ev_name = "message"
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        continue
                    if line.startswith(":"):
                        continue
                    if line.startswith("event:"):
                        ev_name = line.split(":", 1)[1].strip()
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line.split(":", 1)[1].strip()
                    try:
                        data = _sanitize(json.loads(data_str))
                    except Exception:
                        continue

                    if ev_name == "snapshot":
                        if not seen_initial:
                            seen_initial = True
                            with PRINT_LOCK:
                                print(f"{GREEN}● Connected live SSE → {_c_host(target)} {DIM}({base_url}, v{data.get('daemon_version')}){RESET}")
                            for ev in reversed((data.get("recent") or [])[:limit]):
                                _print_event_line(target, ev, interactive=interactive)
                            for j in data.get("active") or []:
                                active_cats[j["id"]] = j.get("category", "other")
                                _print_event_line(target, j, prefix=f"{YELLOW}▶ {RESET}", interactive=interactive)
                            with PRINT_LOCK:
                                print(f"{DIM}── Streaming live events (Ctrl+C to exit) ──{RESET}")
                                sys.stdout.flush()
                    elif ev_name == "job_start":
                        active_cats[data.get("id", "")] = data.get("category", "other")
                        _print_event_line(target, data, prefix=f"{YELLOW}▶ {RESET}", interactive=interactive)
                    elif ev_name == "job_output":
                        if not show_output:
                            continue
                        jid = data.get("id", "")
                        if interactive and active_cats.get(jid) in NOISE_CATS:
                            continue
                        chunk = (data.get("chunk") or "").rstrip("\r\n")
                        if not chunk:
                            continue
                        col = RED if data.get("stream") == "stderr" else DIM
                        with PRINT_LOCK:
                            for ln in chunk.splitlines():
                                print(f"    {col}│ {ln}{RESET}")
                            sys.stdout.flush()
                    elif ev_name == "job_end":
                        active_cats.pop(data.get("id", ""), None)
                        _print_event_line(target, data, prefix=f"{GREEN}✓ {RESET}" if data.get("status") == "ok" else f"{RED}✗ {RESET}", interactive=interactive)
                    elif ev_name == "event":
                        _print_event_line(target, data, interactive=interactive)
        except KeyboardInterrupt:
            return
        except Exception as exc:
            with PRINT_LOCK:
                print(f"{YELLOW}[{target}] SSE disconnected ({_safe(exc)}); reconnecting in 2s...{RESET}")
                sys.stdout.flush()
            time.sleep(2.0)


def main() -> int:
    _enable_win_ansi()
    p = argparse.ArgumentParser(description="Live terminal monitor for Antigravity Peer Mesh")
    p.add_argument("--peer", default="", help="Target peer name (defaults to local machine)")
    p.add_argument("--all", action="store_true", help="Watch all configured daemon peers simultaneously")
    p.add_argument("--interactive", "-i", action="store_true", help="Hide background cortex-sync & health checks")
    p.add_argument("--once", action="store_true", help="Print current snapshot (active jobs, SSH, recent) and exit")
    p.add_argument("--limit", type=int, default=15, help="Initial recent events to show (default 15)")
    p.add_argument("--no-output", action="store_true", help="Hide live stdout/stderr streaming lines")
    p.add_argument("--hud", choices=["off", "interactive", "all"], help="Set desktop HUD notification mode on target peer and exit")
    args = p.parse_args()

    cfg, token = _load_cfg()
    self_name = cfg.get("self") or socket.gethostname()

    if args.hud:
        pname, base = _peer_url(cfg, args.peer or self_name)
        res = _http_json(f"{base}/v1/settings", token, method="POST", payload={"notify_mode": args.hud})
        print(f"Updated HUD alerts on {pname}: {res.get('settings')}")
        return 0

    targets: list[tuple[str, str]] = []
    if args.all:
        for pname, meta in (cfg.get("peers") or {}).items():
            if isinstance(meta, dict) and (meta.get("os") or "").lower() in ("windows", "darwin", "linux"):
                targets.append(_peer_url(cfg, pname))
    else:
        targets.append(_peer_url(cfg, args.peer or self_name))

    if args.once:
        for pname, base in targets:
            try:
                _print_snapshot(pname, base, token, args.limit, args.interactive)
            except Exception as exc:
                print(f"{RED}[{pname}] Error: {_safe(exc)}{RESET}")
        return 0

    if len(targets) == 1:
        pname, base = targets[0]
        try:
            _stream_peer(pname, base, token, interactive=args.interactive, show_output=not args.no_output, limit=args.limit)
        except KeyboardInterrupt:
            pass
        return 0

    threads = []
    for pname, base in targets:
        t = threading.Thread(
            target=_stream_peer,
            args=(pname, base, token),
            kwargs={"interactive": args.interactive, "show_output": not args.no_output, "limit": args.limit},
            daemon=True,
        )
        t.start()
        threads.append(t)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
