---
name: tailscale
description: >-
  Full agential control over your Tailscale tailnet (`your-tailnet.ts.net`, ID `<your-tailnet-id>`)
  and the local Tailscale node (`mac-host` on macOS or `win-host` on Windows) via the `tailscale-admin_control`
  MCP server (non-expiring OAuth via 1Password `op-bot` + local CLI). Use whenever inspecting or managing
  Tailscale devices, deleting stale machines, editing DNS/Split DNS, validating or updating ACL policies,
  minting auth keys, checking audit logs, toggling local Tailscale or Mullvad exit nodes, or sending files via Taildrop.
---

# Tailscale Sovereign Control (`/tailscale`)

## Architecture & Auth
- **Control Plane (`tailscale-admin_control` MCP)**: Automatically fetches `client_id` and `client_secret` in-memory from 1Password `Bot` vault (`Tailscale OAuth`, non-expiring `all` write scopes) via 1Password `op` / `op-bot` (cross-platform on macOS and Windows), exchanges them for a 1-hour Bearer token at `https://api.tailscale.com/api/v2/oauth/token`, and auto-refreshes before expiry. Zero plaintext secrets on disk.
- **Local Node (`mac-host` / `win-host`)**: Uses `/Applications/Tailscale.app/Contents/MacOS/Tailscale` (and `~/.local/bin/tailscale`) on macOS, or `C:\Program Files\Tailscale\tailscale.exe` on Windows.

## Tool Playbook
1. **Devices**:
   - `ts_devices_list` — list/filter all devices (`query`, `os`, `online_only`, `expired_only`).
   - `ts_device_get` — full metadata + advertised/enabled routes by hostname, IP, nodeId, or numeric ID.
   - `ts_device_update` — `rename`, `authorize`, `key_expiry`, `set_tags`, `set_routes`, `set_ip`, `expire_key`.
   - `ts_device_delete` — permanently remove a device (requires `confirm_hostname` matching target hostname).
2. **DNS & Split DNS**:
   - `ts_dns_get` — read MagicDNS, global nameservers, search paths, Split DNS, and full DNS config.
   - `ts_dns_update` — update MagicDNS, global nameservers, search paths, Split DNS (`null` value removes a domain), or `overrideLocalDns`.
3. **ACLs / Policy**:
   - `ts_acl_get` — read current HuJSON policy + ETag.
   - `ts_acl_validate_or_set` — defaults to `validate_only: true`; always validate first, then apply with ETag safety (`If-Match`).
4. **Auth Keys, Tailnet Settings & Audit Logs**:
   - `ts_keys_manage` — list, create, or delete tailnet auth/API keys.
   - `ts_tailnet_settings` — read/patch tailnet settings or fetch configuration audit logs.
   - `ts_api_raw` — escape hatch for any Tailscale API v2 endpoint (Users, Services, Webhooks, Posture, Contacts).
5. **Local Node (`mac-host` / `win-host`) & Mullvad Exit Nodes**:
   - `ts_local_status` — local daemon status, available exit nodes (including Mullvad), Tailnet Lock, `netcheck`.
   - `ts_local_control` — `up`, `down`, `set_exit_node` (or clear with `""`), `suggest_exit_node`, `set_prefs`, `ping`, `file_send` (Taildrop), `serve_status`, `funnel_status`.

## Safety Rules
- Never echo raw OAuth secrets or newly created auth keys into logs or commit them to files.
- Always validate ACL policy changes (`validate_only: true`) before applying.
- Never delete active devices (`mac-host`, `win-host`, `pixel`) without explicit confirmation.
