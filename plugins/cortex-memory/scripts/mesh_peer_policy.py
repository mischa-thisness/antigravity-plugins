#!/usr/bin/env python3
"""Which Peer Mesh daemon URLs may receive the shared mesh bearer token.

The mesh token authorizes /v1/exec, file read/write and agent launches on every desktop peer, so
clients only send it to:
  * the local daemon on a loopback address (http://127.0.0.1:<port>), or
  * a remote daemon behind `tailscale serve`: https:// on a *.ts.net name or a Tailscale address
    (100.64.0.0/10 or fd7a:115c:a1e0::/48).
Android peers (os: "android") never run the daemon and never receive the token, whatever their url.
Setting PEER_MESH_ALLOW_ANY_PEER_URL=1 lifts the https/Tailscale-host rule (not the Android rule)
for setups that front the daemon differently.

Identical copies live in several plugins' scripts/ folders because each plugin installs on its own;
tests/test_mesh_peer_policy.py keeps them byte-identical.
"""
from __future__ import annotations

import ipaddress
import os
import urllib.parse
from typing import Any, Mapping, Optional, Union

ALLOW_ANY_PEER_URL_ENV = "PEER_MESH_ALLOW_ANY_PEER_URL"
_TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def _ip(host: str) -> Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h == "localhost":
        return True
    addr = _ip(h)
    return bool(addr is not None and addr.is_loopback)


def is_tailnet_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if h.endswith(".ts.net") and len(h) > len(".ts.net"):
        return True
    addr = _ip(h)
    if addr is None:
        return False
    return addr in _TAILNET_V4 if addr.version == 4 else addr in _TAILNET_V6


def mesh_peer_url_error(url: str, meta: Optional[Mapping[str, Any]] = None) -> str:
    """Return "" when `url` may receive the mesh bearer token, otherwise a short reason."""
    if meta is not None and str(meta.get("os") or "").strip().lower() == "android":
        return "android peers do not run the mesh daemon and never receive the mesh token"
    raw = (url or "").strip()
    if not raw:
        return "no daemon url configured"
    try:
        parts = urllib.parse.urlsplit(raw)
        host = (parts.hostname or "").lower()
    except ValueError:
        return "malformed daemon url"
    if parts.scheme not in ("http", "https") or not host:
        return "daemon url must look like https://<host>[:port]"
    if is_loopback_host(host):
        return ""
    if os.environ.get(ALLOW_ANY_PEER_URL_ENV, "").strip() == "1":
        return ""
    if parts.scheme != "https":
        return "remote daemon urls must use https:// (tailscale serve); set PEER_MESH_ALLOW_ANY_PEER_URL=1 to override"
    if not is_tailnet_host(host):
        return (
            "remote daemon host must be a *.ts.net name or a Tailscale address (100.64.0.0/10); "
            "set PEER_MESH_ALLOW_ANY_PEER_URL=1 to override"
        )
    return ""


def require_mesh_peer_url(url: str, meta: Optional[Mapping[str, Any]] = None, peer_name: str = "") -> str:
    """Return the url without a trailing slash, or raise ValueError when it may not receive the token."""
    err = mesh_peer_url_error(url, meta)
    if err:
        label = f"peer '{peer_name}'" if peer_name else "peer"
        raise ValueError(f"Refusing to send the mesh token to {label}: {err}")
    return (url or "").strip().rstrip("/")
