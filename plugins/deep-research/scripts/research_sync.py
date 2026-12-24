#!/usr/bin/env python3
"""
Bidirectional, lossless Schema v2 CRDT sync for the Deep Research Evidence Ledger
across Antigravity Peer Mesh hosts (Linux / macOS / Windows).

Uses pure Python 3.9+ stdlib over Tailscale Peer Mesh HTTPS (:8443 + Bearer token),
strictly honors CORTEX_NO_SYNC=1 / DEEP_RESEARCH_NO_SYNC=1, skips offline Tailscale
peers in <5 ms without timeouts, preserves historical grades prospectively, heals
cross-OS artifact paths without bumping updated_at (zero LWW ping-pong), and cleans up
remote staging files in a finally block.
"""
from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import shlex
import socket
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import research_db


def _mesh_paths() -> Tuple[Path, Path]:
    env_dir = os.environ.get("ANTIGRAVITY_MESH_DIR", "").strip()
    mdir = Path(os.path.expanduser(env_dir)) if env_dir else (Path.home() / ".config" / "antigravity-mesh")
    return mdir / "peers.json", mdir / "token"


def _load_mesh() -> Tuple[Dict[str, Any], str]:
    peers_file, token_file = _mesh_paths()
    cfg = json.loads(peers_file.read_text(encoding="utf-8"))
    token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not token and token_file.exists():
        token = token_file.read_text(encoding="utf-8").strip()
    return cfg, token


def _sync_disabled() -> str:
    for var in ("CORTEX_NO_SYNC", "DEEP_RESEARCH_NO_SYNC"):
        if os.environ.get(var, "").strip().lower() in ("1", "true", "yes", "on"):
            return var
    return ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _open_no_redirect(req: urllib.request.Request, timeout: float) -> Any:
    """urlopen() that refuses redirects: urllib would re-send the mesh token to the new host."""
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    return opener.open(req, timeout=timeout)


def _http_call(
    peer_meta: Dict[str, Any],
    token: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    url = str(peer_meta["url"]).rstrip("/") + path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    self_peer = ""
    try:
        peers_file, _ = _mesh_paths()
        self_peer = (json.loads(peers_file.read_text(encoding="utf-8")).get("self") or "").strip()
    except Exception:
        pass
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-Mesh-Client": "deep-research-sync",
    }
    if self_peer:
        headers["X-Mesh-From"] = self_peer
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _open_no_redirect(req, timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _remote_python_bin(peer_meta: Dict[str, Any]) -> str:
    if peer_meta.get("python"):
        return str(peer_meta["python"])
    os_name = (peer_meta.get("os") or "").lower()
    if os_name == "windows":
        return "python"
    if os_name == "linux":
        return "python3"
    return "/opt/homebrew/bin/python3"


def _remote_research_dir(peer_meta: Dict[str, Any]) -> str:
    explicit = str(peer_meta.get("deep_research_dir") or "").strip()
    if explicit:
        return explicit.rstrip("/\\")
    is_win = (peer_meta.get("os") or "").lower() == "windows"
    sep = "\\" if is_win else "/"
    cdir = str(peer_meta.get("cortex_dir") or "").strip().rstrip("/\\")
    if not cdir:
        return ""
    home_base = re.sub(r"[\\/]\.gemini[\\/]cortex$", "", cdir, flags=re.IGNORECASE)
    if not home_base or home_base == cdir:
        return ""
    return f"{home_base}{sep}.config{sep}deep-research"


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _remote_py_cmd(is_win: bool, py_bin: str, script: str, args: List[str]) -> str:
    if is_win:
        parts = [f"& {_ps_quote(py_bin)}", "-X", "utf8", _ps_quote(script)] + [_ps_quote(a) for a in args]
        return " ".join(parts)
    parts = [shlex.quote(py_bin), "-X", "utf8", shlex.quote(script)] + [shlex.quote(a) for a in args]
    return " ".join(parts)


def _remote_cleanup_cmd(is_win: bool, py_bin: str, paths: List[str]) -> str:
    code = "import pathlib,sys;[pathlib.Path(p).unlink(missing_ok=True) for p in sys.argv[1:]]"
    if is_win:
        parts = [f"& {_ps_quote(py_bin)}", "-c", _ps_quote(code)] + [_ps_quote(p) for p in paths]
        return " ".join(parts)
    parts = [shlex.quote(py_bin), "-c", shlex.quote(code)] + [shlex.quote(p) for p in paths]
    return " ".join(parts)


def _tailscale_peer_online_map() -> Dict[str, bool]:
    """Read local tailscaled peer Online status with zero network packets (fail-open {})."""
    raw = ""
    sock_path = "/run/tailscale/tailscaled.sock"
    if os.path.exists(sock_path):
        try:
            class _UnixHTTP(http.client.HTTPConnection):
                def connect(self) -> None:
                    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.sock.settimeout(1.0)
                    self.sock.connect(sock_path)

            conn = _UnixHTTP("local-tailscaled.sock", timeout=1.0)
            conn.request("GET", "/localapi/v0/status")
            resp = conn.getresponse()
            if resp.status == 200:
                raw = resp.read().decode("utf-8", errors="ignore")
            conn.close()
        except Exception:
            raw = ""
    if not raw:
        try:
            p = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=2.0)
            if p.returncode == 0:
                raw = p.stdout
        except Exception:
            return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    out: Dict[str, bool] = {}
    for peer in (data.get("Peer") or {}).values():
        if not isinstance(peer, dict):
            continue
        online = bool(peer.get("Online", False))
        dn = str(peer.get("DNSName") or "").strip().rstrip(".").lower()
        hn = str(peer.get("HostName") or "").strip().lower()
        if dn:
            out[dn] = online
        if hn:
            out[hn] = online
        for ip in peer.get("TailscaleIPs") or []:
            ips = str(ip).strip().lower()
            if ips:
                out[ips] = online
    return out


def _is_peer_offline_in_tailscale(ts_map: Dict[str, bool], meta: Dict[str, Any]) -> bool:
    if not ts_map:
        return False
    checks: List[str] = []
    url_val = str(meta.get("url") or "")
    if url_val:
        try:
            host = (urllib.parse.urlparse(url_val).hostname or "").strip().rstrip(".").lower()
            if host:
                checks.append(host)
        except Exception:
            pass
    for k in ("tailscale_dns", "tailscale_ip"):
        v = str(meta.get(k) or "").strip().rstrip(".").lower()
        if v:
            checks.append(v)
    for key in checks:
        if key in ts_map:
            return not ts_map[key]
    return False


ZLIB_WIRE_THRESHOLD_BYTES = 3_500_000
MAX_DECOMPRESSED_SNAPSHOT_BYTES = 512 * 1024 * 1024


def _encode_wire_snapshot(snap: Dict[str, Any], *, force_zlib: bool = False) -> str:
    """Serialize snapshot, wrapping in zlib+b64 envelope above 3.5 MiB to stay well under Peer Mesh's 5 MiB limit."""
    raw_str = json.dumps(snap, ensure_ascii=False)
    raw_bytes = raw_str.encode("utf-8")
    if force_zlib or len(raw_bytes) > ZLIB_WIRE_THRESHOLD_BYTES:
        comp = zlib.compress(raw_bytes, level=6)
        return json.dumps(
            {
                "_dr_sync_encoding": "zlib+b64",
                "raw_bytes": len(raw_bytes),
                "payload_b64": base64.b64encode(comp).decode("ascii"),
            },
            separators=(",", ":"),
        )
    return raw_str


def _decode_wire_snapshot(text: str) -> Dict[str, Any]:
    """Decode either a plain Schema v2 JSON snapshot or a zlib+b64 wire envelope."""
    parsed = json.loads(text)
    if isinstance(parsed, dict) and parsed.get("_dr_sync_encoding") == "zlib+b64":
        decomp = zlib.decompressobj()
        raw_bytes = decomp.decompress(base64.b64decode(str(parsed.get("payload_b64") or "")), MAX_DECOMPRESSED_SNAPSHOT_BYTES)
        if decomp.unconsumed_tail:
            raise ValueError("Compressed Deep Research snapshot exceeds the maximum allowed size")
        return json.loads(raw_bytes.decode("utf-8"))
    return parsed


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    tmp.replace(path)


def sync_with_peer(
    peer_name: str,
    peer_meta: Dict[str, Any],
    token: str,
    *,
    db_path: Optional[Path] = None,
    since_utc: str = "",
    timeout: float = 18.0,
) -> Dict[str, Any]:
    remote_dir = _remote_research_dir(peer_meta)
    remote_plugins = str(peer_meta.get("plugins_dir") or "").rstrip("/\\")
    if not remote_dir or not remote_plugins:
        return {"ok": False, "peer": peer_name, "error": "Peer missing cortex_dir or plugins_dir"}
    is_win = (peer_meta.get("os") or "").lower() == "windows"
    sep = "\\" if is_win else "/"
    py_bin = _remote_python_bin(peer_meta)

    tag = f"{os.getpid()}_{uuid.uuid4().hex[:10]}"
    in_path = f"{remote_dir}{sep}.research_sync_in_{tag}.json"
    out_path = f"{remote_dir}{sep}.research_sync_out_{tag}.json"
    remote_db = f"{remote_dir}{sep}ledger.db"
    remote_script = f"{remote_plugins}{sep}deep-research{sep}scripts{sep}research_sync.py"

    resolved_db = Path(db_path).expanduser() if db_path else research_db.default_db_path()
    try:
        conn = research_db.connect_db(resolved_db)
        try:
            local_snap = research_db.export_sync_snapshot(conn, since_utc=since_utc)
        finally:
            conn.close()

        write_res = _http_call(
            peer_meta,
            token,
            "POST",
            "/v1/file/write",
            {"path": in_path, "content": _encode_wire_snapshot(local_snap)},
            timeout=timeout,
        )
        if not write_res.get("ok"):
            raise RuntimeError(f"Failed staging ledger snapshot to {peer_name}: {write_res}")

        cmd = _remote_py_cmd(
            is_win,
            py_bin,
            remote_script,
            ["--db-path", remote_db, "--merge-file", in_path, "--out", out_path],
        )
        exec_res = _http_call(
            peer_meta,
            token,
            "POST",
            "/v1/exec",
            {"command": cmd, "timeout": int(timeout) + 10},
            timeout=timeout + 15,
        )
        if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
            stderr = str(exec_res.get("stderr") or exec_res.get("stdout") or exec_res)
            if "No such file" in stderr or "can't open file" in stderr:
                return {
                    "ok": False,
                    "peer": peer_name,
                    "skipped_not_upgraded": True,
                    "error": "Remote peer does not yet have deep-research v3.0 research_sync.py installed",
                }
            raise RuntimeError(f"Remote merge failed on {peer_name}: {stderr[:400]}")

        remote_stats: Dict[str, Any] = {}
        try:
            remote_stats = json.loads((exec_res.get("stdout") or "").strip())
        except Exception:
            remote_stats = {"raw": (exec_res.get("stdout") or "").strip()[:300]}

        read_res = _http_call(peer_meta, token, "POST", "/v1/file/read", {"path": out_path}, timeout=timeout)
        if not read_res.get("ok"):
            raise RuntimeError(f"Failed reading post-merge snapshot from {peer_name}: {read_res}")
        remote_snap = _decode_wire_snapshot(read_res["content"])

        conn = research_db.connect_db(resolved_db)
        try:
            local_stats = research_db.merge_sync_snapshot(conn, remote_snap, heal_paths=True, db_path=resolved_db)
            total_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        finally:
            conn.close()

        state_path = resolved_db.parent / "sync_state.json"
        _atomic_write_json(
            state_path,
            {
                "last_sync_utc": datetime.now(timezone.utc).isoformat(),
                "peer": peer_name,
                "total_sessions": int(total_sessions),
                "local_merge": local_stats,
                "remote_merge": remote_stats,
            },
        )
        return {
            "ok": True,
            "peer": peer_name,
            "remote_merge": remote_stats,
            "local_merge": local_stats,
            "total_sessions": int(total_sessions),
        }
    finally:
        try:
            clean_cmd = _remote_cleanup_cmd(is_win, py_bin, [in_path, out_path])
            _http_call(
                peer_meta,
                token,
                "POST",
                "/v1/exec",
                {"command": clean_cmd, "timeout": 10},
                timeout=12.0,
            )
        except Exception:
            pass


def sync_with_peers(
    target_peer: Optional[str] = None,
    *,
    db_path: Optional[Path] = None,
    since_utc: str = "",
    timeout: float = 18.0,
) -> Dict[str, Any]:
    disabled = _sync_disabled()
    if disabled:
        return {"ok": True, "skipped": disabled, "results": []}
    peers_file, token_file = _mesh_paths()
    env_token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not peers_file.exists() or (not env_token and not token_file.exists()):
        return {"ok": False, "error": "Antigravity peer mesh config not found", "results": []}
    cfg, token = _load_mesh()
    self_name = (cfg.get("self") or "").strip()
    ts_online_map = {} if target_peer else _tailscale_peer_online_map()
    results: List[Dict[str, Any]] = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if pname == self_name:
            continue
        if target_peer and pname.lower() != target_peer.lower():
            continue
        if not meta.get("cortex_dir") or not meta.get("plugins_dir"):
            continue
        if not target_peer and _is_peer_offline_in_tailscale(ts_online_map, meta):
            results.append({"ok": False, "peer": pname, "sleeping": True, "error": "tailscale_offline"})
            continue
        try:
            results.append(
                sync_with_peer(
                    pname,
                    meta,
                    token,
                    db_path=db_path,
                    since_utc=since_utc,
                    timeout=timeout,
                )
            )
        except Exception as exc:
            results.append({"ok": False, "peer": pname, "error": research_db.redact_secrets(str(exc))})
    if not results:
        if target_peer:
            return {"ok": False, "self": self_name, "error": f"Peer not found: {target_peer}", "results": []}
        return {"ok": True, "self": self_name, "note": "No remote Deep Research peers configured.", "results": []}
    ok_count = sum(1 for r in results if r.get("ok"))
    all_ok = all(r.get("ok") for r in results)
    overall_ok = all_ok if target_peer else (ok_count > 0)
    return {
        "ok": overall_ok,
        "all_ok": all_ok,
        "synced_count": ok_count,
        "total_peers": len(results),
        "self": self_name,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Bidirectional Schema v2 CRDT sync for Deep Research ledger.db")
    parser.add_argument("--db-path", default="", help="Override ledger.db path")
    parser.add_argument("--export", metavar="FILE", help="Export Schema v2 snapshot JSON (or '-' for stdout)")
    parser.add_argument("--merge-file", metavar="FILE", help="Merge snapshot JSON file into local ledger.db and delete input")
    parser.add_argument("--out", metavar="FILE", help="When used with --merge-file, write post-merge snapshot JSON here")
    parser.add_argument("--since", default="", help="Optional ISO UTC lower bound for incremental export")
    parser.add_argument("--sync", action="store_true", help="Bidirectionally sync ledger.db with reachable mesh peers")
    parser.add_argument("--peer", help="Optional specific peer name")
    parser.add_argument("--timeout", type=float, default=18.0)
    parser.add_argument("--status", action="store_true", help="Print local ledger session/claim counts & last sync state")
    args = parser.parse_args()

    resolved_db = Path(args.db_path).expanduser() if args.db_path else research_db.default_db_path()

    if args.export:
        conn = research_db.connect_db(resolved_db)
        try:
            snap = research_db.export_sync_snapshot(conn, since_utc=args.since)
        finally:
            conn.close()
        text = json.dumps(snap, ensure_ascii=False, indent=2)
        if args.export == "-":
            print(text)
        else:
            Path(args.export).write_text(text, encoding="utf-8", newline="\n")
        return 0

    if args.merge_file:
        in_p = Path(args.merge_file)
        incoming = _decode_wire_snapshot(in_p.read_text(encoding="utf-8"))
        conn = research_db.connect_db(resolved_db)
        try:
            stats = research_db.merge_sync_snapshot(conn, incoming, heal_paths=True, db_path=resolved_db)
            post_snap = research_db.export_sync_snapshot(conn) if args.out else None
        finally:
            conn.close()
        try:
            in_p.unlink(missing_ok=True)
        except Exception:
            pass
        if args.out and post_snap is not None:
            Path(args.out).write_text(_encode_wire_snapshot(post_snap), encoding="utf-8", newline="\n")
        print(json.dumps(stats, ensure_ascii=False))
        return 0

    if args.status:
        conn = research_db.connect_db(resolved_db)
        try:
            analytics = research_db.get_research_analytics(conn)
        finally:
            conn.close()
        st_file = resolved_db.parent / "sync_state.json"
        last_sync = json.loads(st_file.read_text(encoding="utf-8")) if st_file.exists() else None
        print(
            json.dumps(
                {
                    "db_path": str(resolved_db),
                    "total_sessions": analytics["total_sessions"],
                    "total_claims": analytics["total_claims"],
                    "total_sources": analytics["total_sources"],
                    "last_sync": last_sync,
                },
                indent=2,
            )
        )
        return 0

    res = sync_with_peers(target_peer=args.peer, db_path=resolved_db, since_utc=args.since, timeout=args.timeout)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
