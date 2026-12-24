#!/usr/bin/env python3
"""
Tailscale Sovereign Control Engine (`tailscale_core.py`) — embedded inside `homelab_netops` v2.1.0.

Pure Python 3.10+ stdlib:
  - Tailscale Control Plane REST API v2 via non-expiring OAuth Client credentials
    loaded through the shared 1Password Bot SA TTL cache (`~/.config/op/op_cache.py`),
    eliminating 1Password API rate-limiting with automatic 1h Bearer token caching.
  - Local Tailscale CLI (`tailscale` / `tailscale.exe`) for status, up/down,
    Mullvad exit nodes, ping, netcheck, and Taildrop.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg

IS_WIN = platform.system() == "Windows"
API_BASE = "https://api.tailscale.com/api/v2"
OP_DIR = Path.home() / ".config" / "op"
if str(OP_DIR) not in sys.path:
    sys.path.insert(0, str(OP_DIR))

_TOKEN_LOCK = threading.Lock()
_TOKEN_CACHE: Dict[str, Any] = {"access_token": "", "expires_at": 0.0}
_TAILNET_CACHE: str = ""


def _find_ts_bin() -> str:
    cands = (
        [
            str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"),
            r"C:\Program Files\Tailscale\tailscale.exe",
        ]
        if IS_WIN
        else [
            str(Path.home() / ".local" / "bin" / "tailscale"),
            "/opt/homebrew/bin/tailscale",
            "/usr/local/bin/tailscale",
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        ]
    )
    for c in cands:
        if c and Path(c).is_file():
            return c
    return shutil.which("tailscale.exe" if IS_WIN else "tailscale") or ("tailscale.exe" if IS_WIN else "tailscale")


def _get_oauth_item() -> Dict[str, str]:
    ts_cfg = (hcfg.load_config().get("tailscale") or {})
    cid = (os.environ.get("TAILSCALE_OAUTH_CLIENT_ID") or "").strip()
    csec = (os.environ.get("TAILSCALE_OAUTH_CLIENT_SECRET") or "").strip()
    tn = (os.environ.get("TAILSCALE_TAILNET") or ts_cfg.get("tailnet") or "").strip()
    if cid and csec:
        return {"client_id": cid, "client_secret": csec, "tailnet": tn or "-"}

    # Optional local owner-only OAuth credentials file (~/.config/homelab/tailscale_oauth.json)
    creds_file = hcfg.expand_path(ts_cfg.get("creds_file") or "~/.config/homelab/tailscale_oauth.json")
    if creds_file.is_file():
        try:
            data = json.loads(creds_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("client_id") and data.get("client_secret"):
                return {
                    "client_id": cid or str(data["client_id"]).strip(),
                    "client_secret": csec or str(data["client_secret"]).strip(),
                    "tailnet": tn or str(data.get("tailnet") or "-").strip() or "-",
                }
        except Exception:
            pass

    # Optional headless 1Password TTL cache fallback
    try:
        import op_cache  # noqa: E402
        item_name = str(ts_cfg.get("op_item_name") or "Tailscale OAuth").strip()
        fields = op_cache.get_item(item_name)
        return {
            "client_id": cid or fields.get("client_id", ""),
            "client_secret": csec or fields.get("client_secret", ""),
            "tailnet": tn or fields.get("tailnet", "-") or "-",
        }
    except Exception as exc:
        raise RuntimeError(
            "Tailscale OAuth credentials not found. Set TAILSCALE_OAUTH_CLIENT_ID & TAILSCALE_OAUTH_CLIENT_SECRET, "
            f"create owner-only {creds_file}, or configure 1Password Bot vault item ('Tailscale OAuth'). ({exc})"
        ) from exc


def _get_tailnet(override: Optional[str] = None) -> str:
    global _TAILNET_CACHE
    if override and str(override).strip():
        return str(override).strip()
    if _TAILNET_CACHE:
        return _TAILNET_CACHE
    try:
        item = _get_oauth_item()
        _TAILNET_CACHE = item.get("tailnet") or "-"
    except Exception:
        _TAILNET_CACHE = "-"
    return _TAILNET_CACHE


def _get_access_token(force: bool = False) -> str:
    now = time.time()
    with _TOKEN_LOCK:
        if not force and _TOKEN_CACHE["access_token"] and (_TOKEN_CACHE["expires_at"] - now) > 120:
            return _TOKEN_CACHE["access_token"]
        item = _get_oauth_item()
        cid, csec = item.get("client_id", ""), item.get("client_secret", "")
        if not cid or not csec:
            raise RuntimeError("Tailscale OAuth credentials missing from 1Password Bot vault ('Tailscale OAuth').")
        body = urllib.parse.urlencode(
            {"client_id": cid, "client_secret": csec, "grant_type": "client_credentials"}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{API_BASE}/oauth/token",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tok = data.get("access_token") or ""
        if not tok:
            raise RuntimeError("Tailscale OAuth endpoint did not return access_token.")
        _TOKEN_CACHE["access_token"] = tok
        _TOKEN_CACHE["expires_at"] = time.time() + float(data.get("expires_in", 3600))
        return tok


def _api_request(
    method: str,
    rel_path: str,
    *,
    body: Any = None,
    raw_body: Optional[str] = None,
    content_type: str = "application/json",
    extra_headers: Optional[Dict[str, str]] = None,
    tailnet: Optional[str] = None,
) -> Tuple[int, Any, Dict[str, str]]:
    clean = str(rel_path or "").strip()
    if not clean.startswith("/") or ".." in clean or "://" in clean:
        raise ValueError(f"Invalid Tailscale API path: {rel_path}")
    tn = urllib.parse.quote(_get_tailnet(tailnet), safe="")
    if clean.startswith("/tailnet/-/"):
        clean = f"/tailnet/{tn}/{clean[len('/tailnet/-/'):]}"
    url = f"{API_BASE}{clean}"

    for attempt in range(2):
        tok = _get_access_token(force=(attempt == 1))
        headers = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
        if extra_headers:
            headers.update(extra_headers)
        data_bytes: Optional[bytes] = None
        if raw_body is not None:
            data_bytes = raw_body.encode("utf-8")
            headers["Content-Type"] = content_type
        elif body is not None:
            data_bytes = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = content_type
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                if extra_headers and "hujson" in str(extra_headers.get("Accept", "")).lower():
                    parsed = raw
                else:
                    try:
                        parsed = json.loads(raw) if raw.strip() else {}
                    except Exception:
                        parsed = raw
                return resp.status, parsed, hdrs
        except urllib.error.HTTPError as he:
            if he.code == 401 and attempt == 0:
                continue
            err_body = he.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Tailscale API {method} {clean} failed (HTTP {he.code}): {err_body}") from he
    raise RuntimeError("Tailscale API authentication failed after retry.")


def _run_local_ts(args: List[str], timeout: int = 20) -> Dict[str, Any]:
    ts_bin = _find_ts_bin()
    proc = subprocess.run(
        [ts_bin] + args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **({"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}),
    )
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "ts_devices_list",
        "description": "List all devices in your Tailscale tailnet via Control Plane API v2 with optional filters (query, os, online_only, expired_only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "os": {"type": "string"},
                "online_only": {"type": "boolean", "default": False},
                "expired_only": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "ts_device_get",
        "description": "Inspect detailed state, routes, tags, and key expiry for a single Tailscale device by device_id or hostname.",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}}, "required": ["device_id"]},
    },
    {
        "name": "ts_device_update",
        "description": "Update a Tailscale device: authorize, set tags, set key_expiry_disabled, set routes, or rename.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "authorized": {"type": "boolean"},
                "key_expiry_disabled": {"type": "boolean"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "routes": {"type": "array", "items": {"type": "string"}},
                "name": {"type": "string"},
            },
            "required": ["device_id"],
        },
    },
    {
        "name": "ts_device_delete",
        "description": "Delete a stale device from the tailnet (requires confirm=true).",
        "inputSchema": {
            "type": "object",
            "properties": {"device_id": {"type": "string"}, "confirm": {"type": "boolean", "default": False}},
            "required": ["device_id"],
        },
    },
    {
        "name": "ts_dns_get",
        "description": "Inspect Tailscale tailnet DNS configuration (MagicDNS, global nameservers, search paths, Split DNS).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ts_dns_update",
        "description": "Update Tailscale DNS settings (preferences, nameservers, searchpaths, or splitDns).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "section": {"type": "string", "enum": ["preferences", "nameservers", "searchpaths", "splitDns"]},
                "payload": {"type": "object"},
            },
            "required": ["section", "payload"],
        },
    },
    {
        "name": "ts_acl_get",
        "description": "Read the tailnet ACL / grants policy file (HuJSON text + ETag).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ts_acl_validate_or_set",
        "description": "Validate (dry-run) or update the tailnet ACL HuJSON policy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hujson": {"type": "string"},
                "apply": {"type": "boolean", "default": False},
                "if_match": {"type": "string"},
            },
            "required": ["hujson"],
        },
    },
    {
        "name": "ts_keys_manage",
        "description": "List, create (mint auth key), or revoke Tailscale tailnet keys.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "delete"], "default": "list"},
                "key_id": {"type": "string"},
                "reusable": {"type": "boolean", "default": False},
                "ephemeral": {"type": "boolean", "default": False},
                "preauthorized": {"type": "boolean", "default": True},
                "tags": {"type": "array", "items": {"type": "string"}},
                "expiry_seconds": {"type": "integer", "default": 3600},
                "description": {"type": "string"},
            },
        },
    },
    {
        "name": "ts_tailnet_settings",
        "description": "Read or update tailnet-wide settings.",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["get", "patch"], "default": "get"}, "patch": {"type": "object"}},
        },
    },
    {
        "name": "ts_api_raw",
        "description": "Send a validated raw Tailscale Control Plane API v2 request (GET/POST/PUT/PATCH/DELETE).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"], "default": "GET"},
                "path": {"type": "string"},
                "body": {"type": "object"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "ts_local_status",
        "description": "Inspect local Tailscale node status (JSON status, netcheck, or exit-node list).",
        "inputSchema": {
            "type": "object",
            "properties": {"mode": {"type": "string", "enum": ["status", "netcheck", "exit_nodes", "serve"], "default": "status"}},
        },
    },
    {
        "name": "ts_local_control",
        "description": "Control local Tailscale node (set exit node, clear exit node, ping peer, accept-routes toggle).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["set_exit_node", "clear_exit_node", "ping", "set_accept_routes"]},
                "target": {"type": "string"},
                "allow_lan_access": {"type": "boolean", "default": True},
                "accept_routes": {"type": "boolean"},
            },
            "required": ["action"],
        },
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}


def _ok(payload: Any, is_err: bool = False) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
        "isError": is_err,
    }


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "ts_devices_list":
        _, data, _ = _api_request("GET", "/tailnet/-/devices?fields=all")
        devs = data.get("devices") or []
        q = str(args.get("query") or "").strip().lower()
        os_f = str(args.get("os") or "").strip().lower()
        online_only = bool(args.get("online_only", False))
        expired_only = bool(args.get("expired_only", False))
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out = []
        for d in devs:
            if os_f and (d.get("os") or "").lower() != os_f:
                continue
            if online_only and not d.get("connectedToControl"):
                continue
            expires = str(d.get("expires") or "")
            if expired_only and (d.get("keyExpiryDisabled") or not "0001-01-02" < expires < now_iso):
                continue
            if q:
                hay = f"{d.get('hostname','')} {d.get('name','')} {' '.join(d.get('addresses') or [])} {' '.join(d.get('tags') or [])}".lower()
                if q not in hay:
                    continue
            out.append(
                {
                    "id": d.get("id") or d.get("nodeId"),
                    "hostname": d.get("hostname"),
                    "name": d.get("name"),
                    "os": d.get("os"),
                    "addresses": d.get("addresses"),
                    "connected": d.get("connectedToControl"),
                    "lastSeen": d.get("lastSeen"),
                    "expires": d.get("expires"),
                    "keyExpiryDisabled": d.get("keyExpiryDisabled"),
                    "tags": d.get("tags") or [],
                    "clientVersion": d.get("clientVersion"),
                    "updateAvailable": d.get("updateAvailable"),
                }
            )
        return _ok({"count": len(out), "devices": out})

    if name == "ts_device_get":
        did = urllib.parse.quote(str(args["device_id"]), safe="")
        _, dev, _ = _api_request("GET", f"/device/{did}?fields=all")
        _, routes, _ = _api_request("GET", f"/device/{did}/routes")
        return _ok({"device": dev, "routes": routes})

    if name == "ts_device_update":
        did = urllib.parse.quote(str(args["device_id"]), safe="")
        results: Dict[str, Any] = {}
        if "authorized" in args:
            _, results["authorized"], _ = _api_request("POST", f"/device/{did}/authorized", body={"authorized": bool(args["authorized"])})
        if "key_expiry_disabled" in args:
            _, results["key"], _ = _api_request("POST", f"/device/{did}/key", body={"keyExpiryDisabled": bool(args["key_expiry_disabled"])})
        if "tags" in args:
            _, results["tags"], _ = _api_request("POST", f"/device/{did}/tags", body={"tags": list(args["tags"] or [])})
        if "routes" in args:
            _, results["routes"], _ = _api_request("POST", f"/device/{did}/routes", body={"routes": list(args["routes"] or [])})
        if "name" in args:
            _, results["name"], _ = _api_request("POST", f"/device/{did}/name", body={"name": str(args["name"])})
        return _ok({"ok": True, "device_id": args["device_id"], "updated": results})

    if name == "ts_device_delete":
        if not args.get("confirm"):
            return _ok({"error": "Refused: pass confirm=true to permanently delete device."}, is_err=True)
        did = urllib.parse.quote(str(args["device_id"]), safe="")
        _api_request("DELETE", f"/device/{did}")
        return _ok({"ok": True, "deleted": args["device_id"]})

    if name == "ts_dns_get":
        out: Dict[str, Any] = {"tailnet": _get_tailnet()}
        for sec, ep in (
            ("preferences", "/tailnet/-/dns/preferences"),
            ("nameservers", "/tailnet/-/dns/nameservers"),
            ("searchpaths", "/tailnet/-/dns/searchpaths"),
            ("splitDns", "/tailnet/-/dns/split-dns"),
        ):
            _, out[sec], _ = _api_request("GET", ep)
        return _ok(out)

    if name == "ts_dns_update":
        sec_map = {
            "preferences": ("POST", "/tailnet/-/dns/preferences"),
            "nameservers": ("POST", "/tailnet/-/dns/nameservers"),
            "searchpaths": ("POST", "/tailnet/-/dns/searchpaths"),
            "splitDns": ("PATCH", "/tailnet/-/dns/split-dns"),
        }
        sec = str(args["section"])
        m, ep = sec_map[sec]
        _, data, _ = _api_request(m, ep, body=args.get("payload") or {})
        return _ok({"ok": True, "section": sec, "result": data})

    if name == "ts_acl_get":
        _, raw, hdrs = _api_request("GET", "/tailnet/-/acl", extra_headers={"Accept": "application/hujson"})
        return _ok({"etag": hdrs.get("etag", ""), "hujson": raw})

    if name == "ts_acl_validate_or_set":
        hujson = str(args["hujson"])
        if args.get("apply"):
            hdrs = {"If-Match": str(args["if_match"])} if args.get("if_match") else None
            _, data, resp_h = _api_request("POST", "/tailnet/-/acl", raw_body=hujson, content_type="application/hujson", extra_headers=hdrs)
            return _ok({"ok": True, "applied": True, "etag": resp_h.get("etag", ""), "result": data})
        _, data, _ = _api_request("POST", "/tailnet/-/acl/validate", raw_body=hujson, content_type="application/hujson")
        # The API answers 200 for a policy with errors too, and describes them in "message".
        valid = not (isinstance(data, dict) and data.get("message"))
        return _ok({"ok": valid, "applied": False, "validation": data}, is_err=not valid)

    if name == "ts_keys_manage":
        act = str(args.get("action") or "list")
        if act == "list":
            _, data, _ = _api_request("GET", "/tailnet/-/keys?all=true")
            return _ok(data)
        if act == "delete":
            kid = urllib.parse.quote(str(args["key_id"]), safe="")
            _api_request("DELETE", f"/tailnet/-/keys/{kid}")
            return _ok({"ok": True, "deleted": args["key_id"]})
        if act == "create":
            create_obj: Dict[str, Any] = {
                "reusable": bool(args.get("reusable", False)),
                "ephemeral": bool(args.get("ephemeral", False)),
                "preauthorized": bool(args.get("preauthorized", True)),
            }
            if args.get("tags"):
                create_obj["tags"] = list(args["tags"])
            payload = {
                "capabilities": {"devices": {"create": create_obj}},
                "expirySeconds": int(args.get("expiry_seconds") or 3600),
                "description": str(args.get("description") or "Antigravity Homelab Key"),
            }
            _, data, _ = _api_request("POST", "/tailnet/-/keys", body=payload)
            return _ok(data)
        raise ValueError(f"Unsupported ts_keys_manage action: {act}")

    if name == "ts_tailnet_settings":
        if str(args.get("action") or "get") == "patch":
            _, data, _ = _api_request("PATCH", "/tailnet/-/settings", body=args.get("patch") or {})
            return _ok(data)
        _, data, _ = _api_request("GET", "/tailnet/-/settings")
        return _ok(data)

    if name == "ts_api_raw":
        status, data, _ = _api_request(str(args.get("method") or "GET"), str(args["path"]), body=args.get("body"))
        return _ok({"status": status, "data": data})

    if name == "ts_local_status":
        mode = str(args.get("mode") or "status")
        if mode == "status":
            r = _run_local_ts(["status", "--json"])
            if r["ok"]:
                try:
                    j = json.loads(r["stdout"])
                    return _ok(
                        {
                            "ok": True,
                            "backend_state": j.get("BackendState"),
                            "self": {
                                "hostname": (j.get("Self") or {}).get("HostName"),
                                "dns_name": (j.get("Self") or {}).get("DNSName"),
                                "ips": (j.get("Self") or {}).get("TailscaleIPs"),
                            },
                            "exit_node": (j.get("ExitNodeStatus") or {}).get("ID"),
                            "health": j.get("Health") or [],
                            "peers_count": len(j.get("Peer") or {}),
                        }
                    )
                except Exception:
                    pass
            return _ok(r, is_err=not r["ok"])
        if mode == "netcheck":
            return _ok(_run_local_ts(["netcheck"]))
        if mode == "exit_nodes":
            return _ok(_run_local_ts(["exit-node", "list"]))
        if mode == "serve":
            return _ok(_run_local_ts(["serve", "status"]))
        raise ValueError(f"Unsupported ts_local_status mode: {mode}")

    if name == "ts_local_control":
        act = str(args["action"])

        def _run(ts_args: List[str]) -> Dict[str, Any]:
            r = _run_local_ts(ts_args)
            return _ok(r, is_err=not r["ok"])

        if act == "set_exit_node":
            t = str(args.get("target") or "").strip()
            if not t:
                return _ok({"error": "target required"}, is_err=True)
            lan = "true" if args.get("allow_lan_access", True) else "false"
            return _run(["set", f"--exit-node={t}", f"--exit-node-allow-lan-access={lan}"])
        if act == "clear_exit_node":
            return _run(["set", "--exit-node="])
        if act == "ping":
            t = str(args.get("target") or "").strip()
            if not t or t.startswith("-"):
                return _ok({"error": "target must be a device name or IP address"}, is_err=True)
            return _run(["ping", "-c", "3", t])
        if act == "set_accept_routes":
            val = "true" if args.get("accept_routes", False) else "false"
            return _run(["set", f"--accept-routes={val}"])
        raise ValueError(f"Unsupported ts_local_control action: {act}")

    raise ValueError(f"Unknown Tailscale tool: {name}")
