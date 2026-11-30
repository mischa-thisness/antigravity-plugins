---
name: tailscale
description: >-
  Full agential control over your Tailscale tailnet and local Tailscale node (macOS, Windows, or Linux)
  via the `tailscale-admin_control` MCP server (OAuth / API key env vars or optional 1Password CLI + local CLI).
  Use whenever inspecting or managing Tailscale devices, deleting stale machines, editing DNS/Split DNS,
  validating or updating ACL policies, minting auth keys, checking audit logs, toggling local Tailscale or
  Mullvad exit nodes, or sending files via Taildrop.
---

# Tailscale Sovereign Control (`/tailscale`)

## Architecture & Auth
- **Control Plane (`tailscale-admin_control` MCP)**: Authenticates via environment variables first (`TAILSCALE_OAUTH_CLIENT_ID` + `TAILSCALE_OAUTH_CLIENT_SECRET`, or `TAILSCALE_API_KEY`, plus optional `TAILSCALE_TAILNET`), with optional 1Password CLI fallback (`op://${OP_VAULT}/Tailscale OAuth/{client_id,client_secret,tailnet}`, where `OP_VAULT` defaults to `Bot`). OAuth client credentials exchange automatically for 1-hour Bearer tokens at `https://api.tailscale.com/api/v2/oauth/token` with pre-expiry refresh.
- **Local Node (macOS / Windows / Linux)**: Uses `/Applications/Tailscale.app/Contents/MacOS/Tailscale` or `tailscale` on macOS/Linux, and `C:\Program Files\Tailscale\tailscale.exe` on Windows.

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
5. **Local Node & Mullvad Exit Nodes**:
   - `ts_local_status` — local daemon status, available exit nodes (including Mullvad), Tailnet Lock, `netcheck`.
   - `ts_local_control` — `up`, `down`, `set_exit_node` (or clear with `""`), `suggest_exit_node`, `set_prefs`, `ping`, `file_send` (Taildrop), `serve_status`, `funnel_status`.

## Safety Rules
- Never echo raw OAuth secrets or newly created auth keys into logs or commit them to files.
- Always validate ACL policy changes (`validate_only: true`) before applying.
- Never delete active devices without explicit confirmation.
