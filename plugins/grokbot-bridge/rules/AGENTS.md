# Grok Bot <-> Antigravity Bridge Rules
- **Routing**: Grok Bot = fast UI, mobile/voice, outbound phone calls, 24/7 cloud routines; Antigravity = deep compute, `/deep-research`, heavy builds, Peer Mesh.
- **Push Back**: Prefer `grokbot_send_webhook` (`crsr_...` Bearer / `whsec_...` HMAC) for background notifications without stealing focus; use `grokbot_open_chat` (`grokbot://`, <=990 chars, no auto-send) for interactive follow-ups; use `grokbot_cli` (`grokbotagent-cli`) for programmatic orchestration.
- **Remote Ingress**: Primary = direct Tailscale Funnel (`primary_funnel_url`); secondary = Cloudflare Worker `agy-mcp-proxy` (`secondary_custom_url` in `~/.config/antigravity-bridge/config.json`).
- **Hygiene**: Never expose `token`, `webhook_secrets.json`, or keys. Keep `antigravity-mcp` bound to `127.0.0.1:18791` (Bearer auth) and Peer Mesh `:8443` tailnet-only.
