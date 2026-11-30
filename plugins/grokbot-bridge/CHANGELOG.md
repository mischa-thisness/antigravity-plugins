# Changelog

All notable changes to `grokbot-bridge` will be documented in this file.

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
