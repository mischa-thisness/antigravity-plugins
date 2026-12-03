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

It also picks the credential a client sends (load_mesh_credential): this machine's own client key
(PEER_MESH_KEY or ~/.config/antigravity-mesh/client_key), which each daemon maps to per-caller scopes in
its access.json, and otherwise the legacy shared token (PEER_MESH_TOKEN or ~/.config/antigravity-mesh/token).

And it resolves peer names the same way in every client (resolve_peer_name: exact names only, never a
substring) and picks the remote desktop peer for background tasks (pick_desktop_peer).

Identical copies live in several plugins' scripts/ folders because each plugin installs on its own;
tests/test_mesh_peer_policy.py keeps them byte-identical.
"""
from __future__ import annotations

import ipaddress
import os
import urllib.parse
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple, Union

ALLOW_ANY_PEER_URL_ENV = "PEER_MESH_ALLOW_ANY_PEER_URL"
CLIENT_KEY_ENV = "PEER_MESH_KEY"
LEGACY_TOKEN_ENV = "PEER_MESH_TOKEN"
# Mirrors peer_daemon.MIN_TOKEN_CHARS: daemons refuse shorter shared tokens and never issue shorter keys.
MIN_CREDENTIAL_CHARS = 32
DESKTOP_OSES = ("darwin", "windows", "linux")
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


def resolve_peer_name(peers: Mapping[str, Any], query: str) -> str:
    """Return the peers.json name that `query` refers to: the exact name, else the one name equal to it
    ignoring case. Never a partial match, so "mac" cannot pick "mac-mini" over "mac-workstation".
    Raises ValueError when unknown or ambiguous, listing the candidates."""
    q = (query or "").strip()
    if q in peers:
        return q
    low = q.lower()
    hits = sorted(str(n) for n in peers if str(n).lower() == low)
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise ValueError(f"Peer name '{q}' is ambiguous (matches {', '.join(hits)}); use the exact name")
    near = sorted(str(n) for n in peers if low and low in str(n).lower())
    hint = f" Did you mean: {', '.join(near)}?" if near else ""
    raise ValueError(f"Unknown peer '{q}'.{hint} Available peers: {', '.join(sorted(str(n) for n in peers))}")


def pick_desktop_peer(cfg: Mapping[str, Any], preferred: str = "", role: str = "") -> Tuple[str, Optional[Mapping[str, Any]]]:
    """Choose the remote desktop daemon peer for a background task (Life OS sync, Beeper access).

    `preferred` (a peer name) must resolve exactly, be a darwin/windows/linux peer other than `self` and
    have a url that may receive the token, else ValueError; naming `self` is ignored. Without it, the first
    such peer with `<role>: true` wins, then the first one that does not set `<role>: false`.
    Returns ("", None) when no peer qualifies.
    """
    peers = cfg.get("peers") or {}
    self_name = str(cfg.get("self") or "").strip()

    def _problem(name: str, meta: Any) -> str:
        if not isinstance(meta, Mapping):
            return "is not a peer entry"
        if str(meta.get("os") or "").strip().lower() not in DESKTOP_OSES:
            return f"is not a desktop peer (os must be one of {', '.join(DESKTOP_OSES)})"
        return mesh_peer_url_error(str(meta.get("url") or ""), meta)

    want = (preferred or "").strip()
    if want:
        name = resolve_peer_name(peers, want)
        if name != self_name:
            err = _problem(name, peers[name])
            if err:
                raise ValueError(f"Peer '{name}' cannot be used: {err}")
            return name, peers[name]
    candidates = [(n, m) for n, m in peers.items() if n != self_name and not _problem(n, m)]
    if role:
        for n, m in candidates:
            if m.get(role) is True:
                return n, m
        candidates = [(n, m) for n, m in candidates if m.get(role) is not False]
    return candidates[0] if candidates else ("", None)


def default_mesh_dir() -> Path:
    return Path.home() / ".config" / "antigravity-mesh"


def find_mesh_credential(
    token_file: Optional[Union[str, Path]] = None, key_file: Optional[Union[str, Path]] = None
) -> Tuple[str, str]:
    """Return (credential, source) for the mesh bearer, or ("", "") when none is configured.

    Order: PEER_MESH_KEY, PEER_MESH_TOKEN, the client_key file, the shared token file. `key_file`
    defaults to "client_key" next to `token_file` (default ~/.config/antigravity-mesh/token).
    """
    tok_path = Path(token_file) if token_file else default_mesh_dir() / "token"
    key_path = Path(key_file) if key_file else tok_path.with_name("client_key")
    for env in (CLIENT_KEY_ENV, LEGACY_TOKEN_ENV):
        val = os.environ.get(env, "").strip()
        if val:
            return val, env
    for p in (key_path, tok_path):
        try:
            val = p.read_text(encoding="utf-8-sig").strip()
        except OSError:
            continue
        if val:
            return val, str(p)
    return "", ""


def mesh_credential_configured(
    token_file: Optional[Union[str, Path]] = None, key_file: Optional[Union[str, Path]] = None
) -> bool:
    return bool(find_mesh_credential(token_file, key_file)[0])


def load_mesh_credential(
    token_file: Optional[Union[str, Path]] = None, key_file: Optional[Union[str, Path]] = None
) -> str:
    """The bearer value to send to mesh daemons; raises RuntimeError when missing or too short."""
    cred, source = find_mesh_credential(token_file, key_file)
    if not cred:
        tok_path = Path(token_file) if token_file else default_mesh_dir() / "token"
        raise RuntimeError(
            f"No Peer Mesh credential: set {CLIENT_KEY_ENV} or create {tok_path.with_name('client_key')} "
            f"(peer_daemon.py --init-client-key), or use the shared token {tok_path} / {LEGACY_TOKEN_ENV}"
        )
    if len(cred) < MIN_CREDENTIAL_CHARS:
        raise RuntimeError(
            f"Peer Mesh credential from {source} is shorter than {MIN_CREDENTIAL_CHARS} characters; "
            "daemons refuse it. Generate a strong one with peer_daemon.py --init-client-key or --init-token"
        )
    return cred
