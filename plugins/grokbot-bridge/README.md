<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Grok Bot Bridge icon" /></td>
  <td><strong>Grok Bot Bridge</strong> &nbsp;·&nbsp; <code>Multi-Agent</code><br/><sub>Bidirectional Tailscale Funnel & webhook bridge with live monitor UI</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Grok Bot Bridge Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Grok Bot ↔ Antigravity Bidirectional Bridge (`grokbot-bridge` v2.3.0)

Bidirectional interoperability plugin uniting **xAI Grok Bot** (fast front-desk UI & 24/7 cloud teammate) with **Google Antigravity** (subscription-backed deep compute, multi-agent `/deep-research`, custom skills, installed plugins, shared Cortex Memory / Life OS, and multi-machine Peer Mesh across Windows and macOS).

Built in **pure Python 3.9+ stdlib** — **zero external runtime dependencies**.

---

## Architecture

```mermaid
flowchart LR
    GB["Grok Bot<br/>Desktop · Mobile · Cloud VM"]
    TF["Tailscale Funnel (Primary)<br/>https://host.tailnet.ts.net/mcp"]
    CF["Optional Cloudflare Worker<br/>https://agy-mcp.example.com/mcp"]
    MCP["antigravity-mcp (:18791)<br/>Streamable HTTP · SSE · stdio<br/>90+ Mounted Tools · agy_multimodal · X Vault"]
    BRIDGE["agy-bridge CLI + jobs.db<br/>Detached Async Worker (30m)<br/>bridge_events Audit Trail"]
    AGY["Antigravity (`agy -p`)<br/>Custom Skills · Installed Plugins<br/>/deep-research · Remote Control"]
    SHARED["Optional Shared Substrate<br/>cortex.db · life_os.db · x_research.db"]
    UI["Grok Bot Bridge Monitor<br/>SEP-1865 Sidebar & Side-Pane App"]
    WH["Grok Bot Webhook Routine<br/>Bearer (crsr_) or HMAC (whsec_)"]

    GB -- "HTTPS + 256-bit Bearer" --> TF --> MCP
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
  - **Core Bridge Tools & 90+ Dynamically Mounted Sibling MCP Tools** over Streamable HTTP (`/mcp`), legacy SSE (`/sse`, `/messages`), and `--stdio`: core `agy_ask`, `agy_run_skill`, `agy_deep_research`, `agy_multimodal`, `agy_open_conversation`, `agy_job_status`, `agy_jobs_list`, `agy_job_cancel`, `agy_list_capabilities`, plus dynamically mounted, schema-validated allowlisted tools across installed sibling plugins (`life-os` tasks/Money/Privacy, `homelab` NOC/Smart Home/Peer Mesh/Tailscale, and `cortex` Hybrid RRF memory/KG/artifacts/transcripts/routines) while blocking raw shell/file exfiltration and destructive mutations.
  - **Sandboxed Multimodal Vision & Audio Runner (`agy_multimodal` / `POST /v1/multimodal`):** Subscription-backed image and audio inference executed in an isolated temporary `--sandbox --disable-slash-commands --json-schema` directory with Bearer auth, strict MIME allowlisting, an 8 MB payload cap, and optional opt-in `allow_web_search` for live web/market lookups while maintaining zero shell/local-file access.
  - **Local X Research Vault (`scripts/x_research.py`, `skills/x-research/SKILL.md`):** Pure-stdlib SQLite FTS5 store (`~/.gemini/cortex/x_research.db`) indexing X posts, emoji-tagged quote-posts (`👍` vs `👍👍`), replies with 2-hop parent chains, bookmarks (+ folders), and likes via concurrent `api.fxtwitter.com` full-context hydration, official X Data Archive import (`tweets.js`/`like.js`), Obsidian Markdown mirroring (`~/Documents/Cortex-Vault/X-Research/`), 7 remote sync/ingest/search tools on `antigravity-mcp`, and 5 local MCP tools (`x_research_search/get/stats/triage/sync`) on `grokbot-bridge_grokbot`.
  - **Subscription-Only Default & Low-Footprint Daemon:** `agy_deep_research` defaults to `engine="antigravity"` (runs on your Antigravity subscription with \$0 separate API billing), launches detached with a 30-minute timeout, saves & indexes reports, and automatically pushes a completion webhook back to Grok Bot. Caps `OPENBLAS_NUM_THREADS=1` / `OMP_NUM_THREADS=1` before imports to keep Windows virtual commit minimal (~34 MB).
  - **Mullvad-VPN-Safe Remote Ingress:** Works over **Tailscale Funnel** even when a Mullvad exit node blocks outbound Cloudflare Argo Tunnel port `7844`. An optional Cloudflare Worker proxy lives in [cloudflare/agy-mcp-proxy-worker.js](cloudflare/agy-mcp-proxy-worker.js).
- **Antigravity → Grok Bot (`grokbot-bridge_grokbot` MCP — 14 Tools):**
  - `grokbot_status`, `open_grokbot_bridge`, `bridge_monitor_snapshot` (app-only), `bridge_jobs`, `grokbot_send_webhook` (auto-detects `Authorization: Bearer` for `crsr_...` and Standard Webhooks HMAC-SHA256 for `whsec_...`; supports cache-first 1Password `op://` refs or user-only local secrets), `grokbot_configure_webhook`, `grokbot_open_chat` (`grokbot://app/v1/prompt` locally or via Peer Mesh; <= 990 chars, never auto-sends), `grokbot_cli` (`grokbotagent-cli`), `grok_cli_ask` (`grok -p`), plus `x_research_search`, `x_research_get`, `x_research_stats`, `x_research_triage`, and `x_research_sync`.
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

Runtime host endpoints, peer hostnames, and bot IDs live outside Git in `~/.config/antigravity-bridge/config.json` (see [config.example.json](config.example.json)), and secrets live in 1Password `Bot` vault (`op://`) or user-only files in `~/.config/antigravity-bridge/`.

CLI shims at `~/.local/bin/agy-bridge(.cmd)` and `~/.local/bin/antigravity-mcp(.cmd)` invoke `~/.gemini/config/plugins/grokbot-bridge/scripts/agy_bridge.py` and `antigravity_mcp.py`. See [templates/grokbot-setup-guide.md](templates/grokbot-setup-guide.md) for Grok Bot connector & routine setup, [CHANGELOG.md](CHANGELOG.md) for release history, and [SECURITY.md](SECURITY.md) for the security model.
