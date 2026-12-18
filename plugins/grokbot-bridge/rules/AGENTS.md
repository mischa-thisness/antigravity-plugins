# Grok Bot <-> Antigravity Bridge Rules
- **Routing**: Grok Bot = fast UI, mobile/voice, outbound calls, 24/7 cloud routines; Antigravity = deep compute, `/deep-research`, heavy builds, Peer Mesh.
- **Push Back**: Prefer `grokbot_send_webhook` (`crsr_...` / `whsec_...`) for background alerts without focus steal; `grokbot_open_chat` (`grokbot://`, <=990 chars, no auto-send) for interactive follow-ups; `grokbot_cli` (`grokbotagent-cli`) for CLI orchestration.
- **Ingress & Hygiene**: Primary = Tailscale Funnel (`primary_funnel_url`); secondary = CF Worker `agy-mcp-proxy` (`secondary_custom_url` in `~/.config/antigravity-bridge/config.json`). Keep `antigravity-mcp` on `127.0.0.1:18791` (Bearer) and Peer Mesh `:8443` tailnet-only; never expose tokens or `webhook_secrets.json`.
