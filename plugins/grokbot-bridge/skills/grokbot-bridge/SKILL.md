---
name: grokbot-bridge
description: >-
  Open the interactive Grok Bot Bridge Monitor UI or manage the bidirectional Grok Bot <-> Antigravity
  Sovereign Bridge across Windows and macOS: inspect live Grok Bot MCP calls & async Deep Research
  jobs, push webhooks to Grok Bot Routines, open grokbot:// chats, and invoke grokbot/grok CLIs.
---

# Grok Bot <-> Antigravity Bridge & Live Monitor (`/grokbot-bridge`)

## Interactive Sidebar / Side-Pane UI
- Call **`open_grokbot_bridge`** (or click **Grok Bot Bridge** in Antigravity's left sidebar or side-pane `+` menu) to open the live SEP-1865 monitor:
  - **Live & Jobs**: Real-time view of active/recent Antigravity jobs triggered by Grok Bot with 1-click **Cancel**, **Open Report** in side pane, and **Remote Control** link.
  - **All Events**: Unified bidirectional audit log of every inbound Grok Bot MCP call (`cortex_search`, `life_briefing`, `agy_ask`, `agy_deep_research`, etc.), Peer Mesh Grok Bot call, and outbound webhook / CLI / `grokbot://` handoff.
  - **Send to Grok**: Direct webhook push (`Antigravity Inbox`), `grokbot` CLI messaging, and `grokbot://` compose handoff.

## Antigravity -> Grok Bot Tools (`grokbot-bridge_grokbot` MCP)
1. **`open_grokbot_bridge`** — Open the interactive Grok Bot Bridge Monitor (side pane / sidebar).
2. **`grokbot_status`** — Check bridge health across configured remote ingress, `antigravity-mcp :18791`, webhooks, Remote Control, and `grokbot`/`grok` CLIs.
3. **`grokbot_send_webhook`** — Push an autonomous webhook into a configured Grok Bot Webhook Routine (`Authorization: Bearer` or HMAC-SHA256).
4. **`grokbot_configure_webhook`** — Register/update a Grok Bot Webhook Routine URL and key/secret.
5. **`grokbot_open_chat`** — Open `grokbot://app/v1/prompt?id=<bot-id>&text=<msg>` locally or on a configured peer.
6. **`grokbot_cli`** — Drive `grokbotagent-cli` (`agents`, `team`, `inbox`, `ask`, `send`, `wait`, `reply`) locally or via Peer Mesh.
7. **`grok_cli_ask`** — Run fast headless `grok -p` locally or via Peer Mesh.
8. **`bridge_jobs`** — List, inspect, or cancel async Antigravity / Deep Research jobs.

## Grok Bot -> Antigravity Entrypoints
- **Primary (Tailscale Serve, tailnet-only)**: `https://your-host.your-tailnet.ts.net/mcp`
- **Secondary (Optional identity-protected custom domain)**: `https://agy-mcp.example.com/mcp`
- **Auth**: `Authorization: Bearer <token>` — read-only scope from `~/.config/antigravity-bridge/read_token`, agent scope from `~/.config/antigravity-bridge/token`
- **Approval**: agent runs requested over HTTP stay `pending_approval` until the user runs `agy-bridge approve <job_id>` (list with `agy-bridge pending`)
