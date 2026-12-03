# Changelog

All notable changes to `grokbot-bridge` will be documented in this file.

## [Unreleased]

### Security
- **Setup no longer recommends Tailscale Funnel.** The guide now uses `tailscale serve` (tailnet-only) or an identity-aware proxy. Requests that Tailscale marks as Funnel traffic are limited to the read-only scope unless `allow_agent_over_funnel` is set.
- **Bridge-requested agent runs keep permission checks.** `antigravity-mcp` tools and jobs never pass `--dangerously-skip-permissions`, locally or via Peer Mesh (`/v1/agy` now honours `"skip_permissions": false`). The local `agy-bridge` CLI also defaults to permission checks; opt back in with `AGY_BRIDGE_SKIP_PERMISSIONS=cli` or `"cli_skip_permissions": true`.
- **Scoped tokens.** New read-only `read_token` (search and job inspection only); the existing `token` keeps the agent scope.
- **Local approval for remote agent runs.** Over HTTP, `agy_ask` / `agy_run_skill` / `agy_deep_research` are parked as `pending_approval` until `agy-bridge approve <job_id>` (`agy-bridge pending`, `agy-bridge deny`). Disable with `"remote_agent_approval": "off"`.
- **Rate limit** on agent launches (`agent_rate_limit_per_hour`, default 20).
- **`cortex_store` via the bridge** can no longer pin memories, caps importance at 3 and tags entries `origin:grokbot-bridge`.
- **HTTP daemon hardening.** `antigravity-mcp` (and the Peer Mesh daemon) now time out stalled sockets and cap concurrent connections at 64 (extra connections get `503`). `/health` no longer returns the host name. CORS is off unless an origin is listed in `cors_allowed_origins`. Environment tokens shorter than 32 bytes stop the server at startup; token files shorter than 32 bytes are regenerated. **Upgrade:** if you set `ANTIGRAVITY_BRIDGE_TOKEN` / `ANTIGRAVITY_BRIDGE_READ_TOKEN` by hand, make sure each is at least 32 bytes; if a browser page calls the server, add its origin to `cors_allowed_origins`.
- **Bounded sessions and guarded parsing.** `GET /mcp` now answers `405` (the server never pushes messages) instead of holding a thread for up to two hours. Session ids expire after 24 hours unused and are capped at 1,000; legacy `/sse` streams are capped at 16 and 6 hours, and `/messages` closes a stream that stops reading instead of blocking. Malformed stdio or HTTP JSON-RPC now gets a `-32700` / `-32600` / `-32603` reply instead of silence or a dropped connection, `/v1/snapshot` answers `400` for non-integer limits, and request bodies are limited to 4 MiB.
- **Cloudflare Worker proxy is no longer an open relay.** A request path such as `//evil.example/x` used to resolve to a foreign host. The Worker now relays only `/mcp`, `/sse`, `/messages`, `/health` and `/healthz` with GET/HEAD/POST/DELETE/OPTIONS, builds the upstream URL from the configured origin and refuses any other origin. The client-selectable `x-bridge-prefer: fallback` header now needs `ALLOW_PREFER_HEADER = "1"`. **Upgrade:** redeploy the Worker; add `ALLOW_PREFER_HEADER` only if you use the header for failover tests.
- **Bridge Monitor buttons no longer build inline JavaScript from job data.** Copy, Open Report, Cancel and the expandable cards use `data-*` attributes and one delegated click listener, so a crafted `conversation_id`, job id or report path cannot inject script into the app iframe. (The Colab Cloud Hub got the same change.)
- `SECURITY.md` now states plainly that the agent tools amount to remote command execution for whoever holds the agent token.

### Performance
- **`cortex_store` returns without waiting for the Cortex peer sync.** The bridge schedules the sync on a background thread (stores that arrive meanwhile share one follow-up sync) and reports `"peer_sync": "scheduled"`. The one-shot `agy-bridge cortex store` CLI still syncs before it exits and reports `peer_synced`.

## [2.0.0] - 2026-11-29

### Added
- **Interactive SEP-1865 MCP App (`open_grokbot_bridge` — Grok Bot Bridge Monitor):** Native Antigravity sidebar and side-pane dashboard with live 2-second polling (`bridge_monitor_snapshot`), live ingress RTT strip, active/recent async job cards with 1-click Cancel and Open Report (`com.google.antigravity/toggle-aux-pane`), unified bidirectional `All Events` audit log, and built-in **Send to Grok** control deck.
- **Cross-Node Live Monitoring:** Added Bearer-authenticated `GET /v1/snapshot` to `antigravity-mcp` so secondary peers display live primary-node jobs and events seamlessly.
- **Runtime Configuration (`~/.config/antigravity-bridge/config.json`):** Fully externalized ingress URLs, peer aliases, bot rosters, and optional 1Password `op://` references for zero-leak open-source portability.
- **Cross-Platform Installer (`install.py`), CI Workflow (`.github/workflows/ci.yml`), Pre-Commit Secret Guard (`.githooks/pre-commit`), and Automated Test Suite (`tests/test_bridge.py`).**

### Fixed
- Automatically strip conflicting `--effort` flags when `--model` already encodes an effort suffix (e.g., `gemini-4-neon-xhigh`).
- Raised async `agy_ask`, `agy_run_skill`, and `agy_deep_research` worker timeouts to 1,800s (30 minutes) with automatic default `inbox` webhook callbacks.
- Added HTTP/1.1 `Connection: close` on `4xx`/`5xx` responses and `Transfer-Encoding: chunked` body parsing in `antigravity_mcp.py`.
- Added automatic `Authorization: Bearer` detection for `crsr_...` Grok Bot / Cursor webhook keys alongside Standard Webhooks HMAC-SHA256 (`whsec_...`).

## [1.0.0] - 2026-11-28

### Added
- Initial bidirectional bridge (`agy-bridge` CLI, `antigravity-mcp` Streamable HTTP + legacy SSE + stdio server with 13 typed tools, `grokbot-bridge_grokbot` MCP plugin, Tailscale Funnel ingress, and Cloudflare Worker reverse proxy).
