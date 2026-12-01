# Grok Bot <-> Antigravity Sovereign Bridge Operating Rules

- **Dual-Brain Routing Doctrine**:
  - **Grok Bot** is the fast front-desk UI & 24/7 cloud teammate (quick Q&A, snappy mobile/desktop chat, voice notes, social/web checks, always-on cloud browser/cron routines).
  - **Antigravity** is the sovereign deep-compute engine (subscription-backed multi-agent `/deep-research`, heavy coding/builds, custom skills, local plugins, and multi-machine Peer Mesh).
- **Pushing Results Back to Grok Bot**:
  - Prefer `grokbot_send_webhook` (`Authorization: Bearer` for Cursor/Grok Bot `crsr_...` routines or Standard Webhooks HMAC-SHA256 for `whsec_...` routines) for autonomous background notifications (finished Deep Research reports, long build results, alerts) so results arrive in Grok Bot desktop & mobile without GUI focus hijacking.
  - Use `grokbot_open_chat` (`grokbot://app/v1/prompt`) only when continuing a short follow-up interactively in Grok Bot's compose box (<= 990 chars; never auto-sends).
  - Use `grokbot_cli` (`grokbotagent-cli`) when programmatic `ask`/`send`/`wait`/`team`/`inbox` orchestration of Grok Bot agents is needed.
- **Remote MCP Ingress Priority**:
  - **Primary (First Choice)**: Tailscale Serve, tailnet-only (`primary_funnel_url` in `~/.config/antigravity-bridge/config.json`; the key name is historical) — lowest latency, Mullvad-VPN-compatible. Never suggest `tailscale funnel` for `antigravity-mcp`.
  - **Secondary (Optional Custom Domain)**: Cloudflare Worker `agy-mcp-proxy` behind an identity-aware proxy such as Cloudflare Access (`secondary_custom_url` in `~/.config/antigravity-bridge/config.json`).
- **Security Hygiene**:
  - Never print, echo, or commit `~/.config/antigravity-bridge/token`, `~/.config/antigravity-bridge/read_token`, `~/.config/antigravity-bridge/webhook_secrets.json`, webhook keys, or API keys.
  - Agent runs requested by Grok Bot keep permission checks on and, over HTTP, wait for the user's `agy-bridge approve <job_id>`. Never approve a pending bridge job on the user's behalf, and never switch off `remote_agent_approval` or enable `allow_agent_over_funnel` unless the user explicitly asks.
  - Keep `antigravity-mcp` bound strictly to `127.0.0.1:18791` with constant-time Bearer token auth, and keep Peer Mesh `:8443` strictly tailnet-only.
