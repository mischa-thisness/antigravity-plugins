# Changelog

All notable changes to `grokbot-bridge` will be documented in this file.

## [2.3.0] - 2026-12-08

### Added
- **Sovereign X Research Vault (`scripts/x_research.py`, `skills/x-research/SKILL.md`):** Local SQLite FTS5 (`~/.gemini/cortex/x_research.db`) + emoji/priority signal parser + auto-topic tagger + free concurrent `api.fxtwitter.com` full-context hydrator (hydrating quoted posts, parent reply chains up to 2 hops, X Articles, link cards, and expanded URLs) + Obsidian/Cortex-Vault Markdown mirror (`~/Documents/Cortex-Vault/X-Research/`) + official X Data Archive (`tweets.js`/`like.js`) importer.
- **Bidirectional X Research MCP Tools:** Mounted `x_research_sync_state`, `x_research_ingest`, `x_research_search`, `x_research_get`, `x_research_triage`, `x_research_stats`, and `x_research_hydrate` on `antigravity-mcp` (`:18791`) so Grok Bot can backfill and live-sync Posts, Quote-Posts, Replies, Bookmarks (+ Folders), and Likes directly over the bridge, plus `x_research_search`, `x_research_get`, `x_research_stats`, `x_research_triage`, and `x_research_sync` on `grokbot-bridge_grokbot` for Antigravity.

## [Unreleased]

### Changed
- **OLED × Google Neon Visual Suite & Copy Polish (`assets/`, `plugin.json`, `README.md`, `SECURITY.md`, `skills/`):** Upgraded `logo.svg` to pure scalable `#000000` OLED Plasma Magenta (`#FF2E93`) vector geometry, regenerated 512px `icon.png` and OLED-framed `screenshot.png`, and removed buzzword phrasing across manifests, docs, and skills.

## [2.1.0] - 2026-12-05

### Added
- **Full Life OS Interoperability in `antigravity-mcp`:** Upgraded `life_briefing` and `life_search` to delegate directly to `life-os` (`life_mcp.py`) for rich KPIs, P0/14-day deadlines, Life Vault key dates, untriaged Gmail/Fastmail/Beeper correspondence, sync freshness, Privacy Command Center rollups, and upcoming bills. Dynamically mounted allowlisted read/write tools across Tasks (`life_action_list`, `life_correspondence_triage`, `life_sync_local`, `life_sync_peers`, `life_agent_*`, `life_cleaner_scan`), Money Manager (`life_finance_summary`, `life_finance_transactions`, `life_finance_portfolio`, `life_finance_sync`, `life_finance_manage` — zero credential exposure), and Privacy/Debt Defense (`privacy_dashboard_summary`, `ccpa_*`, `broker_registry_*`, `account_*`, `spam_*`, `data_sharing_*`, `osint_*`, `debt_case_*`) with automatic background CRDT peer sync and full `bridge_events` audit logging.
- **Full Homelab Stack, Smart Home, Peer Mesh & Tailscale Interoperability:** Dynamically mounted allowlisted `homelab-hub` tools directly in `antigravity-mcp` (`homelab_status`, `netops_flows_detail`, `netops_security_audit`, `netops_threat_hunt`, `netops_packet_capture`, `netops_adguard_control`, `netops_zima_tune`, `netops_slate_tune`, `netops_nano_control` with native MCP image block pass-through, `smarthome_*`, `peer_list/status/activity/handoff/displays/mobile_*`, `ts_devices_list/get/update`, `ts_dns_get/update`, `ts_acl_get`, `ts_tailnet_settings`, `ts_local_status/control`) while strictly blocking raw shell/file exfil (`peer_exec`, `peer_read_file`, `peer_write_file`) and destructive tailnet key/ACL/delete mutations.
- **Full Cortex 2.0 Hub Interoperability:** Upgraded `cortex_search`, `cortex_store`, and `cortex_artifacts_search` to delegate to Cortex 2.0 Hybrid RRF + Semantic Sketch + 2-Hop KG PPR with automatic peer sync, and mounted `cortex_recall`, `kg_query_entity`, `kg_upsert_relation`, `intent_manage`, `artifact_upsert`, `transcript_search`, `routine_list`, `routine_get`, `routine_save`, and `cortex_sync`.
- **Fallback Ingress Monitoring & Expanded `grokbot_cli`:** Added `ingress_fallback_funnel` health telemetry to `grokbot_status` and expanded `grokbot_cli` with observability subcommands (`tail`, `search`, `routines-list`, `skills-list`, `approvals`, `mcp-list`, `computers`).

### Fixed
- **1Password Cache-First Webhook Auth & Fail-Fast Guard:** Routed `_resolve_webhook_secrets()` and `_load_bridge_token()` through `~/.config/op/op_cache.py` / `op-cached` (TTL + stale-while-revalidate) before raw `op read`, preventing intermittent 1Password rate-limit empty-header HTTP 401 webhook failures; aborted webhook sends locally with a clear error if secret resolution ever returns empty.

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
