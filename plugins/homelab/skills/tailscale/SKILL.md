---
name: tailscale
description: >-
  Tailscale tailnet & local node control via `homelab_netops` (REST API v2 + `tailscale` CLI):
  devices, MagicDNS/Split DNS, HuJSON ACLs, auth keys, audit logs, exit nodes/Mullvad, and Taildrop.
---

# Tailscale Control Plane (`/tailscale`)

## Architecture & Auth
- **Control Plane (`homelab_netops` `ts_*` tools):** Authenticates to `https://api.tailscale.com/api/v2` via OAuth Client Credentials (`TAILSCALE_OAUTH_CLIENT_ID`, `TAILSCALE_OAUTH_CLIENT_SECRET`, optional `TAILSCALE_TAILNET`), owner-only `~/.config/homelab/tailscale_oauth.json`, or optional headless 1Password `op_cache.py` (`Tailscale OAuth`). Exchanges for a short-lived 1-hour Bearer token in memory with automatic refresh.
- **Local Node CLI:** Auto-discovers the platform `tailscale` / `tailscale.exe` binary on macOS, Windows, and Linux.

## Tool Playbook
1. **Devices:** `ts_devices_list`, `ts_device_get`, `ts_device_update` (`name`, `authorized`, `key_expiry_disabled`, `tags`, `routes`), `ts_device_delete` (requires `confirm=true`).
2. **DNS & Split DNS:** `ts_dns_get`, `ts_dns_update` (`section`: `preferences`, `nameservers`, `searchpaths`, `splitDns`).
3. **ACLs / Policy:** `ts_acl_get`, `ts_acl_validate_or_set` (only validates by default; then apply with `apply=true` and `if_match` set to the ETag from `ts_acl_get`).
4. **Keys, Settings & Audit Logs:** `ts_keys_manage`, `ts_tailnet_settings`, `ts_api_raw`.
5. **Local Node & Exit Nodes:** `ts_local_status` (`status`, `netcheck`, `exit_nodes`, `serve`), `ts_local_control` (`set_exit_node`, `clear_exit_node`, `ping`, `set_accept_routes`).

## Safety Rules
- Never log, echo, or commit raw OAuth client secrets or minted auth keys.
- Always validate ACL policies (without `apply`) before applying.
- Require explicit confirmation before deleting any active device.
