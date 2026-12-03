<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Grok Bot Bridge icon" /></td>
  <td><strong>Grok Bot Bridge</strong> &nbsp;·&nbsp; <code>Multi-Agent</code><br/><sub>Bidirectional tailnet-only MCP & webhook bridge with live monitor UI</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Grok Bot Bridge Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Grok Bot ↔ Antigravity Sovereign Bridge (`grokbot-bridge` v2.0.0)

Bidirectional interoperability plugin uniting **xAI Grok Bot** (fast front-desk UI & 24/7 cloud teammate) with **Google Antigravity** (subscription-backed deep compute, multi-agent `/deep-research`, custom skills, installed plugins, shared Cortex Memory / Life OS, and multi-machine Peer Mesh across Windows and macOS).

Built in **pure Python 3.9+ stdlib** — **zero external runtime dependencies**.

---

## Architecture

```mermaid
flowchart LR
    GB["Grok Bot<br/>Desktop · Mobile · Cloud VM"]
    TF["Tailscale Serve (tailnet-only)<br/>https://your-host.your-tailnet.ts.net/mcp"]
    CF["Optional identity-protected proxy<br/>https://agy-mcp.example.com/mcp"]
    MCP["antigravity-mcp (:18791)<br/>Streamable HTTP · SSE · stdio<br/>13 Typed Tools + /v1/snapshot"]
    BRIDGE["agy-bridge CLI + jobs.db<br/>Detached Async Worker (30m)<br/>bridge_events Audit Trail"]
    AGY["Antigravity (`agy -p`)<br/>Custom Skills · Installed Plugins<br/>/deep-research · Remote Control"]
    SHARED["Optional Shared Substrate<br/>cortex.db · life_os.db"]
    UI["Grok Bot Bridge Monitor<br/>SEP-1865 Sidebar & Side-Pane App"]
    WH["Grok Bot Webhook Routine<br/>Bearer (crsr_) or HMAC (whsec_)"]

    GB -- "HTTPS + scoped 256-bit Bearer" --> TF --> MCP
    GB -. "Optional Custom Domain" .-> CF --> TF
    GB -- "Local Exec (Auto-Review)" --> BRIDGE
    MCP --> BRIDGE
    MCP --> SHARED
    BRIDGE --> AGY
    BRIDGE -- "Async Completion Push" --> WH --> GB
    UI <-- "2s Live Poll + Actions" --> BRIDGE
    UI -- "grokbot CLI / grokbot://" --> GB
```

---

## Capabilities

- **Grok Bot → Antigravity (`antigravity-mcp` & `agy-bridge`):**
  - **13 Typed MCP Tools** over Streamable HTTP (`/mcp`), legacy SSE (`/sse`, `/messages`), and `--stdio`: `agy_ask`, `agy_run_skill`, `agy_deep_research`, `agy_open_conversation`, `agy_job_status`, `agy_jobs_list`, `agy_job_cancel`, `agy_list_capabilities`, `cortex_search`, `cortex_store`, `cortex_artifacts_search`, `life_briefing`, and `life_search`.
  - **Subscription-Only Default:** `agy_deep_research` defaults to `engine="antigravity"` (runs on your Antigravity subscription with $0 separate API billing), launches detached with a 30-minute timeout, saves & indexes reports, and pushes a completion webhook back to Grok Bot when the call names `notify_routine` (results leave the machine only on request; `AGY_BRIDGE_DEFAULT_NOTIFY_ROUTINE=inbox` restores the old always-notify default).
  - **Tailnet-Only Remote Ingress:** Publish the server with **`tailscale serve`** so only devices on your tailnet can reach it (works alongside a Mullvad exit node). Do not use Tailscale Funnel: it exposes the agent endpoint to the whole internet. An optional Cloudflare Worker proxy lives in [cloudflare/agy-mcp-proxy-worker.js](cloudflare/agy-mcp-proxy-worker.js); put Cloudflare Access (or another identity check) in front of it. The Worker relays only `/mcp`, `/sse`, `/messages`, `/health` and `/healthz`, always to the configured upstream origin, and ignores `x-bridge-prefer` unless `ALLOW_PREFER_HEADER=1`.
  - **Scoped Tokens, Permission Checks & Local Approval:** `read_token` only searches and inspects; `token` can also launch agents. Bridge-requested agent runs never use `--dangerously-skip-permissions`, are rate limited, and over HTTP wait for `agy-bridge approve <job_id>` on the workstation. See [SECURITY.md](SECURITY.md) and the [setup guide](templates/grokbot-setup-guide.md).
- **Antigravity → Grok Bot (`grokbot-bridge_grokbot` MCP):**
  - `grokbot_send_webhook` (auto-detects `Authorization: Bearer` for `crsr_...` and Standard Webhooks HMAC-SHA256 for `whsec_...`; supports 1Password `op://` refs or user-only local secrets).
  - Webhook destinations are limited to an allowlist of hosts (`allowed_hosts` in `~/.config/antigravity-bridge/webhooks.json` plus the comma-separated `AGY_WEBHOOK_ALLOWED_HOSTS`). `agy-bridge webhook-set` run in your own terminal adds the URL's host; `grokbot_configure_webhook` asks for confirmation and can only use hosts that are already allowed. Routines saved before the allowlist existed keep working: their hosts count as allowed.
  - `grokbot_open_chat` (`grokbot://app/v1/prompt` locally or via Peer Mesh; <= 990 chars, never auto-sends).
  - `grokbot_cli` (`grokbotagent-cli`) & `grok_cli_ask` (`grok -p`) locally on macOS or over Peer Mesh.
- **Interactive Live Monitor (`open_grokbot_bridge` — SEP-1865 MCP App):**
  - Native Antigravity **left sidebar** and **side-pane `+` menu** app (`Grok Bot Bridge`) showing endpoint RTTs, active/recent jobs with 1-click Cancel & Open Report (`com.google.antigravity/toggle-aux-pane`), unified bidirectional event feed, and a Send to Grok deck.
  - Cross-node live view: secondary peers automatically pull live state from the primary node's Bearer-protected `GET /v1/snapshot`.

---

## Install, Sync & Test

```bash
# From the antigravity-plugins repo root:
python3 install.py install --plugins grokbot-bridge
python3 install.py status  --plugins grokbot-bridge

# Run unit & SEP-1865 MCP App verification tests:
python3 -m unittest discover -s plugins/grokbot-bridge/tests -v
```

Runtime host endpoints, peer hostnames, and bot IDs live outside Git in `~/.config/antigravity-bridge/config.json` (see [config.example.json](config.example.json)), and secrets live in an optional 1Password vault (`op://`) or user-only files in `~/.config/antigravity-bridge/`.

CLI shims at `~/.local/bin/agy-bridge(.cmd)` and `~/.local/bin/antigravity-mcp(.cmd)` invoke `~/.gemini/config/plugins/grokbot-bridge/scripts/agy_bridge.py` and `antigravity_mcp.py`. See [templates/grokbot-setup-guide.md](templates/grokbot-setup-guide.md) for Grok Bot connector & routine setup and [SECURITY.md](SECURITY.md) for the security model.
