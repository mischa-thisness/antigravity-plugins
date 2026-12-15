---
name: tailscale
description: >-
  Tailscale tailnet & local node control via `homelab-hub_netops` (REST API v2 + `tailscale` CLI):
  devices, MagicDNS/Split DNS, HuJSON ACLs, auth keys, audit logs, exit nodes/Mullvad, and Taildrop.
---

# Tailscale Control Plane (`/tailscale`)

## Architecture & Auth
- **Control Plane (`homelab-hub_netops` `ts_*` tools):** Authenticates to `https://api.tailscale.com/api/v2` via OAuth Client Credentials (`TAILSCALE_OAUTH_CLIENT_ID`, `TAILSCALE_OAUTH_CLIENT_SECRET`, optional `TAILSCALE_TAILNET`), owner-only `~/.config/homelab/tailscale_oauth.json`, or optional headless 1Password `op_cache.py` (`Tailscale OAuth`). Exchanges for a short-lived 1-hour Bearer token in memory with automatic refresh.
- **Local Node CLI:** Auto-discovers the platform `tailscale` / `tailscale.exe` binary on macOS, Windows, and Linux.

## Tool Playbook
1. **Devices:** `ts_devices_list`, `ts_device_get`, `ts_device_update` (`rename`, `authorize`, `key_expiry`, `set_tags`, `set_routes`, `set_ip`, `expire_key`), `ts_device_delete` (requires `confirm_hostname`).
2. **DNS & Split DNS:** `ts_dns_get`, `ts_dns_update` (MagicDNS, nameservers, search paths, Split DNS, `overrideLocalDns`).
3. **ACLs / Policy:** `ts_acl_get`, `ts_acl_validate_or_set` (defaults to `validate_only: true`; always validate first, then apply with ETag `If-Match`).
4. **Keys, Settings & Audit Logs:** `ts_keys_manage`, `ts_tailnet_settings`, `ts_api_raw`.
5. **Local Node & Exit Nodes:** `ts_local_status`, `ts_local_control` (`up`, `down`, `set_exit_node`, `suggest_exit_node`, `set_prefs`, `ping`, `file_send`, `serve_status`, `funnel_status`).

## Safety Rules
- Never log, echo, or commit raw OAuth client secrets or minted auth keys.
- Always validate ACL policies (`validate_only: true`) before applying.
- Require explicit confirmation before deleting any active device.
