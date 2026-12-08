# Changelog

All notable changes to **Antigravity Plugins** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Homelab Stack (`homelab-hub`) — Interactive 3D Isometric Hardware Node Pack (`plugins/homelab-hub/{assets/sprites/*.png,scripts/sync_iso_sprites.py,scripts/dashboard_ui.html,CHANGELOG.md}`):**
  - Added 9 transparent 512×512 RGBA isometric hardware sprites (`wan_eero`, `zimaboard_pve`, `slate7_ap`, `nanokvm_pro`, `legion_workstation`, `macbook_pro`, `pixel_mobile`, `sonos_beam`, `smarthome_iot`) plus `scripts/sync_iso_sprites.py` to compile 300×300 alpha WebP data URIs (~141 KB total) directly into `scripts/dashboard_ui.html`.
  - Upgraded the Overview topology canvas into a config-driven interactive 3D Isometric NOC stage featuring live breathing hardware status LEDs, a live 4-port PCIe NIC mini-LED strip on the hypervisor pedestal, Home Assistant live RGB pedestal glow, throughput-scaled bi-directional animated traffic packet pulses across all wired/Wi-Fi 7 MLO/VLAN 20 IoT/HDMI/OOB conduits, hover path-spotlight with a docked live node inspector bar, click-to-drill-down routing, `◈ Isometric` / `⊞ Schematic` & `✦ Pulses` toggles, and live dark/light theme adaptation.
- **Grok Bot Bridge `v2.3.0` — Local X Research Vault (`plugins/grokbot-bridge/{scripts/x_research.py,scripts/antigravity_mcp.py,scripts/grokbot_mcp.py,skills/x-research/SKILL.md,tests/test_bridge.py,plugin.json,CHANGELOG.md}`):**
  - Added pure-stdlib `scripts/x_research.py` local SQLite FTS5 store (`~/.gemini/cortex/x_research.db`) with emoji-cluster & repeat signal extraction (`👍` vs `👍👍`), auto-topic tagging, concurrent FxTwitter full-context hydration (quoted posts, 2-hop parent reply chains, X Articles, link cards, and expanded URLs), official X Data Archive (`tweets.js`/`like.js`) import, and Obsidian Markdown mirror (`~/Documents/Cortex-Vault/X-Research/`).
  - Mounted 7 X Research MCP tools (`x_research_sync_state`, `x_research_ingest`, `x_research_search`, `x_research_get`, `x_research_triage`, `x_research_stats`, `x_research_hydrate`) plus a structured JSON fast-path in `agy_run_skill(skill_name="x-research")` on `antigravity_mcp.py`, and 5 local MCP tools (`x_research_search/get/stats/triage/sync`) on `grokbot_mcp.py`.
- **Cortex Memory `v2.3.2` — Modular Cortex Hub X Research Extension (`plugins/cortex-memory/{scripts/cortex_x_research_ext.py,scripts/cortex_x_research_ui.html,scripts/cortex_mcp.py,scripts/cortex_hub_ui.html,scripts/safety_guard.py,scripts/cortex_dream.py,tests/test_cortex_memory.py,plugin.json}`):**
  - Added standalone backend (`cortex_x_research_ext.py`) and hot-reloaded SEP-1865 UI fragment (`cortex_x_research_ui.html`, zero inline event handlers) providing a dedicated **X Research** tab, Overview KPI tile, `Ctrl+K` Omnibox integration, emoji/topic filter strips, inline secret-redacted triage, 1-click **Promote to Cortex Memory**, and Obsidian Home MOC linking.
  - Allowlisted read-only `cortex_ui_x_research` in `safety_guard.py` while keeping `cortex_ui_x_research_mutate` write-gated via `allow` (full public CI & zero-PII scan passing).
- **Cortex Memory `v2.3.1` — Automatic Zero-PII Session Doc Publishing on `/wrap` (`plugins/cortex-memory/{scripts/publish_session_docs.py,tests/test_publish_session_docs.py,skills/wrap/SKILL.md,rules/AGENTS.md,scripts/cortex_runtime.py,plugin.json}`):**
  - Added pure-stdlib cross-platform `scripts/publish_session_docs.py` (`discover`, `scrub`, `audit`) to discover session Council, Deep Research, audit, and blueprint Markdown artifacts, rewrite local `file:///` links to repo-relative or GitHub URLs, scrub local paths, session UUIDs (preserving published DOI UUIDs), non-allowlisted emails, private IPs, tokens/keys, and optional user-configured redaction overlays (`~/.config/cortex/public_doc_redact.json`), and enforce a zero-PII / zero-broken-link gate before commit.
  - Updated `/wrap` (`skills/wrap/SKILL.md`) and `rules/AGENTS.md` to automatically scrub, verify, index (`docs/README.md`), and publish project-relevant session documentation to each associated repository's `docs/` folder on every `/wrap`.
  - Fixed Windows NTFS `DELETE_PENDING` `PermissionError` retry handling in `cortex_runtime.file_lock()` (`32/32` unit tests + full public CI passing).
- **Cortex Memory `v2.3.0` Security-First Zero-Schema Hardening & Selective Pattern Upgrades (`plugins/cortex-memory/`, `plugins/grokbot-bridge/` v2.2.0):**
  - **Repo-Config Trust Firewall & Host-Owned Visibility Policy (`cortex_runtime.py`, `session_boot.py`, `active_recall_hook.py`):** Bi-directionally clamped `<repo>/.agents/cortex.json` overrides (blocking cuts to `tier0_cap`, `inject_soul_chars`, `inject_user_chars`, `min_*_chars`, `session_boot_max_chars`, `emit_notices`, `workspace_name`, foreign `workspace_entity_hints`, cap inflation, and visibility loosening), added host-owned `repo_visibility_rules` in `~/.gemini/cortex/settings.json` defaulting fail-closed (`restricted`) for unlisted git remotes, and neutralized XML envelope delimiters, triple backticks, and control chars across injected hook context.
  - **Single-SSOT 75/25 Head+Tail Global Boot Budgeter & Live Hub Telemetry (`cortex_runtime.py`, `session_boot.py`, `cortex_engine.py`, `cortex_hub_ui.html`, `presession_audit.py`):** Replaced head-only `read_capped()` with a 3-pass marker-aware 75/25 head+tail trimmer (`trim_head_tail_75_25`) and priority global ceiling budgeter (`budget_session_context`) guaranteeing `SOUL.md`, `USER.md`, and Tier-0 mandates are never dropped. Eliminated hardcoded Cortex Hub cap drift (`1800`/`2500` and `"8 max"` Tier-0 vs live `tier0_cap`), adding thin read-only `>=90%` / `75/25 trim active` / visibility badges.
  - **Atomic Locked SHA-256 ETag CAS, Shrink Guard & Corrupt-JSON Quarantine (`cortex_runtime.py`, `cortex_mcp.py`, `cortex_artifacts.py`, `cortex_sync.py`, `cortex_hub_ui.html`):** Added canonical LF SHA-256 base64url `etag`, `% full` metadata, optional `if_match` CAS, over-cap consolidation allowance, shared `file_lock` + `atomic_write_text` + rotating `.bak` + `shrink_guard` across `profile_doc`, `cortex_artifacts.write_utf8_lf`, and `cortex_sync.py`, dirty-draft protection + 3-button conflict banner in Cortex Hub, and fail-closed `*.corrupt.<ts>.json` quarantine in `_read_json_dict()`.
  - **Ranged Line-Cursor `artifact_read` with Pre-Slice Redaction (`cortex_engine.py`, `cortex_mcp.py`, `safety_guard.py`, `grokbot-bridge/scripts/antigravity_mcp.py`):** Added lazy (non-`alwaysLoad`) `artifact_read` (`from_line`, `lines=120`, `12,000c` whole-line cap, `>=1`-line progress guarantee, `next_from` cursor, `#Lstart-Lend` citations) running full-file `redact_secrets()` + `<private>` stripping **before** slicing with `is_allowed_artifact_file` confinement, auto-approved in `safety_guard.py` and exposed remotely in `antigravity_mcp.py`.
  - **Zero-Schema FTS5 Short-Acronym Fix & Dream Optimize (`cortex_engine.py`, `cortex_dream.py`):** Disabled FTS5 `*` prefix wildcards on `<=4`-char tokens in `build_smart_fts_queries()` and added FTS5 `'optimize'` compaction in `run_dream()`.
  - **Expanded Security, CAS & Strict E2E Test Contracts (`tests/test_cortex_memory.py`, `tests/e2e_agy_mock.py`):** Expanded unit suite to 29 tests covering hostile repo clamping, delimiter breakout, 75/25 tail preservation, tiny-ceiling constitutional non-drop, static no-hardcoded-caps UI checks, 8-thread concurrent CAS races, over-cap shrink consolidation, corrupt-JSON quarantine, boundary-straddling pre-slice redaction, and `<=4c` FTS5 + Dream optimize, plus strict single-serve mock-server assertions in `e2e_agy_mock.py`.

### Changed
- **OLED × Google Neon Visual Rebrand & Differentiator-First Copy (`README.md`, `llms.txt`, `SECURITY.md`, `skills/`, `docs/assets/`, `plugins/*/assets/`):** Regenerated root hero banner, social preview, architecture schematic, and 8-app MCP showcase grids on true `#000000` OLED Electric Cyan (`#00E5FF`), upgraded all 14 public plugins to pure scalable neon-tube vector `assets/logo.svg` + 512px `assets/icon.png` (plus full OLED Neon suites for `council`, `homelab-hub`, and `deep-research`), and rewrote all plugin manifests, READMEs, and skills around factual architecture and capabilities.
### Added
- **Council Milestone 1A/1B/1C Hardening & Cortex Artifact Mirror Repair (`plugins/council/`, `plugins/cortex-memory/`, `plugins/windows-bridge/`, `plugins/macos-bridge/`):**
  - **Cortex Mirror Sync Repair:** Expanded `cortex_artifacts.scan_local_brain()` and `sync_mirrors_with_peers()` to mirror `source='workspace'` artifacts, normalize legacy absolute `mirror_path` rows to safe POSIX paths, enforce a `<2.5 MiB` per-file transfer guard + `CORTEX_NO_SYNC=1` isolation, and wired `sync_mirrors_with_peers(sync_db=False)` into `cortex_dream(sync_peers=True)` and `/wrap`.
  - **Council Security, Honest UX & Schema v2 Identity Hygiene:** Confined `council_ui_read_artifact` via `safe_artifact_path()` to approved roots, sanitized `ui/message` prompt payloads, relabeled `LEDGER SYNCED` to `LOCAL LEDGER · COMMITTED`, fixed `query_sessions(status="revisit_due")` dynamic overdue SQL, added 1-click `+14d`/`+30d`/`Mark Reviewed` snooze controls, added additive `origin_host`/`cortex_memory_uuid`/child `uid`/`updated_at` columns (strictly local, zero tombstones/network/mesh-token access), and expanded `test_council.py` to 11 hermetic tests.
  - **Zero-Daemon Revisit Bridge:** Added opt-in sanitized Standing Intent projection (structured metadata only) for `type1_irreversible`/`hybrid` verdicts in Council HUD & `SKILL.md`, plus a silent-when-zero read-only `council_ledger_query(status="revisit_due")` check in `/heartbeat`.

## [v2.4.0] — 2026-12-06

### Added
- **Deep Research & Evidence Ledger Plugin (`plugins/deep-research/`):**
  - Promoted `/deep-research` into a dedicated, portable, zero-dependency, subscription-only MIT plugin (`plugins/deep-research/`, `v2.0.0`, 14 plugins total across the suite).
  - Ships 4 custom `model: inherit` research subagents (`research-scout`, `research-skeptic`, `research-auditor`, `research-synthesizer`), 3 adaptive tiers (`quick` / `deep` / `swarm`), 4 primary-source modes (`web` / `repo` / `academic` / `hybrid`), progressive-disclosure references (`tool-routing.md`, `evidence-rubric.md`, `swarm-research-room.md`), and a unit-testable multi-phase `run_workflow` library (`skills/deep-research/scripts/research_lib.py`) enforcing Phase 0 Planning, Parallel Scouts, mandatory Disconfirmation Skeptic, Epistemic Claim & Anti-Laundering Audit, and Simplified Technical English Markdown Research Artifact synthesis.
  - Ships a pure-stdlib SQLite WAL + FTS5 Evidence Ledger MCP server (`scripts/research_db.py`, `scripts/research_mcp.py`, `deep-research_ledger`) with secret/`<private>` redaction and a tactical SEP-1865 MCP App UI (`scripts/research_ui.html`, `open_research_hub`) featuring a live 5-stage telemetry pipeline, interactive SVG track & provenance topology, claim verification & laundering matrix, primary-vs-snippet source provenance table, interactive contradictions & gaps tracker, FTS5 archive, source-hygiene analytics, and 1-click Cortex Memory commit / `/council` escalation.
  - Added isolated unit, FTS5, redaction, stdio MCP JSON-RPC, scoped artifact reader, UI safety, and mock-workflow tests (`plugins/deep-research/tests/test_deep_research.py`) plus `agy plugin validate --strict plugins/deep-research` in `.github/workflows/ci.yml`.
- **Executive Council & Decision Ledger Plugin (`plugins/council/` v1.0.0):**
  - Promoted `/council` out of `cortex-memory` into a dedicated, portable, zero-dependency MIT plugin (`plugins/council/`, `v1.0.0`).
  - Ships 6 custom `model: inherit` counselor subagents (`council-architect`, `council-operator`, `council-contrarian`, `council-auditor`, `council-advocate`, `council-arbiter`), a 5-core + 5-dynamic-specialist roster, progressive-disclosure references (`roster.md`, `rubrics.md`, `swarm-war-room.md`), and a unit-testable multi-round `run_workflow` library (`skills/council/scripts/council_lib.py`) enforcing Phase 0 Evidence/Deep Research grounding, Blind Round 1, Conditional Empirical Tie-Breaker, Stateful Anonymized Cross-Examination Round 2, and Lead Arbiter synthesis with mandatory Markdown Decision Artifact output and opt-in Cortex Memory commit.
  - Ships a pure-stdlib SQLite WAL + FTS5 Decision Ledger MCP server (`scripts/council_db.py`, `scripts/council_mcp.py`, `council_ledger`) with secret/`<private>` redaction and a tactical SEP-1865 MCP App UI (`scripts/council_ui.html`, `open_council_hub`) featuring a live 5-stage telemetry stepper, interactive SVG seat topology & R1→R2 belief-delta trajectory map, radial confidence gauge, fault-line arbitration matrix, interactive pre-mortem/kill-criteria gates, FTS5 ledger archive, calibration analytics, and 1-click Cortex Memory commit trigger.
  - Added dual-theme silhouette-first vector icon (`plugins/council/assets/logo.svg`, 256×256 alpha-transparent `icon.png`, matched inline dashboard emblem), complete Sovereign Studio visual suite (`hero-banner.png`, `architecture.png`, 2x Retina synthetic-data `screenshot.png` & `showcase-tabs.png`), flagship [plugins/council/README.md](plugins/council/README.md) & [plugins/council/CHANGELOG.md](plugins/council/CHANGELOG.md), and refreshed root 14-plugin / 8-MCP-App visuals (`docs/assets/hero-banner.png`, `social-preview.png`, `architecture.png`, 2×2 `showcase-mcp-apps-2.png`).
  - Added isolated unit, FTS5, redaction, stdio MCP JSON-RPC, CSP/JS syntax, and mock-workflow tests (`plugins/council/tests/test_council.py`) plus `agy plugin validate --strict plugins/council` in `.github/workflows/ci.yml`.
- **Cortex Sync Isolation, Shrink-Guard, `settings.json` Sync & Recall Hardening (`plugins/cortex-memory/`, `plugins/command-deck/`):**
  - Added multi-layer test-to-production sync isolation (`CORTEX_NO_SYNC=1`, canonical `cortex_dir` check in `cortex_mcp.py`, `ANTIGRAVITY_MESH_DIR` override), tiny-peer anti-poisoning circuit breaker, `SOUL.md`/`USER.md` shrink-guard with rotating timestamped `.bak.*` backups, and validated `settings.json` JSON sync in `cortex_sync.py`.
  - Added `workspace_aliases`, `min_soul_chars`/`min_user_chars`, and `show_recent_repos` (`Recently Active Repos` strip in `session_boot.py` when opened at a generic workspace root), removed hardcoded personal workspace hints from `cortex_engine.py`, and expanded `test_cortex_memory.py` to 18 tests.

### Changed
- **Hook Precision, Non-Blocking Stdin & Audit Floors (`plugins/cortex-memory/`, `plugins/command-deck/`):**
  - Hardened `active_recall_hook.py` with hyphen-safe word boundaries (`(?<![a-z0-9-])`), expanded conversational stopwords + technical short-acronym allowlist, tighter KG edge gating (`ppr >= 0.45` + `>=2` hits or `ppr >= 0.65` + exact entity hit), and prompt-based workspace inference.
  - Added Windows-safe non-blocking incremental JSON stdin parsing, `<5 ms` `is_subagent()` fast-exit, and pre-I/O `invocationNum > 0` skip to `command-deck/scripts/auto_route_hook.py`.
  - Updated `safety_guard.py` (`PreToolUse`) to protect active security plugins and guard `SOUL.md`/`USER.md` against catastrophic truncation/overwrite; upgraded `presession_audit.py` with constitutional min-length floors, `settings.json`-driven `tier0_cap`, zero-token `SessionStart` exemption, and `PreToolUse`/`Stop` counts.

- **Cortex 2.0 `v2.2.0` Antigravity Platform Hardening, Non-Blocking `Stop` Indexer, MCP `roots/list`, Flash Gatherer & Real-`agy` E2E CI (`plugins/cortex-memory/`, `.github/workflows/ci.yml`):**
  - Added shared pure-stdlib `scripts/cortex_runtime.py` (Windows-safe non-blocking JSON stdin parsing, atomic writes with Windows `PermissionError` retry, cross-process `O_EXCL` file lock with dead-PID + stale recovery, pure-Python `.git` root/worktree/origin-remote scoping, `file://` URI decoding, subagent detection, and 3-tier layered settings `defaults < ~/.gemini/cortex/settings.json < <repo>/.agents/cortex.json < env`).
  - Added non-blocking `Stop` hook (`scripts/capture_hook.py`) → detached local `scripts/capture_worker.py` (`step_index` cursor, `created_at` compaction fallback, `USER_EXPLICIT` filter, trailing user-turn holdback, signal-keyword tagging, and per-workspace Last-Session Continuity).
  - Added read-only Flash subagent `agents/cortex-gatherer.md` (`model: flash`, `commandExecutionPolicy: "off"`, `inheritMcp: true`), strictly opt-in Antigravity CLI status line (`scripts/statusline.py install|uninstall|status`), `cortex_engine.py status` diagnostic CLI, 15-test unit/MCP/hook suite (`tests/test_cortex_memory.py`), zero-credential mock-Gemini real-`agy` E2E harness (`tests/e2e_agy_mock.py`), and an Ubuntu `agy-e2e` CI job + hook shell-metacharacter checks in `.github/workflows/ci.yml`.

### Changed
- **Cortex Hooks, MCP & Rules (`plugins/cortex-memory/`):** Upgraded `session_boot.py` and `active_recall_hook.py` (subagent suppression, `invocationNum === 0` short-circuit, `turn_key` dedup, transcript fallback, Last-Session Continuity, zero-token `renderInfo` notices), added MCP `roots/list` auto-scoping + `_meta["antigravity/alwaysLoad"]: true` in `cortex_mcp.py`, enabled `PreToolUse` `auto_approve` for read-only Cortex tools in `safety_guard.py`, and added an explicit reference-data boundary rule in `rules/AGENTS.md`.
- **`/wrap` Automatic Changelog Maintenance (`plugins/cortex-memory/skills/wrap/SKILL.md`, `rules/AGENTS.md`, `plugins/command-deck/`):** Extended Step 1 of `/wrap` to inspect touched repositories (including changes already committed earlier in the session) and update any applicable root or nested/component `CHANGELOG.md` files (Keep a Changelog 1.1.0 + SemVer, zero PII) — scaffolding a root `CHANGELOG.md` linked from `README.md` for owned repos missing one — before staging/committing/pushing, and to report changelog updates in the Step 5 closeout summary. Also updated Step 1 peer plugin sync guidance to pass `--no-enable`.

### Security
- **Comprehensive Cortex Secret & `<private>` Redaction (`plugins/cortex-memory/`):** Added URL-credential, `KEY=value` (with placeholder guard and idempotency), fail-closed `<private>...</private>`, and leading word-boundary token redaction to `cortex_engine.redact_secrets()`, and enforced redaction across all MCP write paths, `cortex_artifacts.scan_local_brain` mirror copies, and `cortex_dream.export_obsidian_vault` Git exports.

### Fixed
- **Strict `agy` Manifest Validation & Stale Skill Refs (`plugins/cortex-memory/`):** Capped `suggestedPrompts` at 3 in `plugin.json`, removed undeclared `${HOME}` arg from `mcp_config.json` (passing `agy plugin validate --strict` cleanly), and updated retired `agency-engine_routines` references to `cortex-memory_vault`.

## [v2.3.1] — 2026-12-05

### Added
- **Grok Bot Bridge `v2.1.0` Full Life OS, Homelab Stack & Cortex Hub Interoperability (`plugins/grokbot-bridge/`):**
  - Dynamically mounts 90 typed, schema-validated MCP tools across installed sibling plugins (`life-os`, `homelab-hub`, `cortex-memory`) directly in `antigravity-mcp`: full Life OS briefing/search/tasks/correspondence/sync/Money Manager/Privacy & Debt Defense (with automatic background CRDT peer sync and audit logging), full Homelab Stack / Smart Home / Peer Mesh / Tailscale telemetry & control (with native MCP image block pass-through for NanoKVM screenshots), and full Cortex 2.0 Hub (`cortex_recall`, Hybrid RRF `cortex_search`/`cortex_store`, Knowledge Graph, Standing Intents, Artifacts, Transcripts, Routines, and `cortex_sync`), while preserving strict remote security boundaries (blocking raw shell/file exfil, secret files, Plaid credential provisioning, irreversible bulk inbox deletes, and destructive tailnet mutations).
  - Added fallback Tailscale Funnel health telemetry (`ingress_fallback_funnel`) to `grokbot_status` and observability subcommands (`tail`, `search`, `routines-list`, `skills-list`, `approvals`, `mcp-list`, `computers`) to `grokbot_cli`.

### Fixed
- **1Password Cache-First Webhook Auth & Fail-Fast Guard (`plugins/grokbot-bridge/scripts/agy_bridge.py`):** Routed webhook and token `op://` reads through `~/.config/op/op_cache.py` / `op-cached` (TTL + stale-while-revalidate) before raw `op read`, and aborted webhook sends locally if secret resolution returns empty instead of transmitting an unauthenticated HTTP 401 request.
- **Late-Import Stdio Safety (`plugins/homelab-hub/scripts/peer_mesh_core.py`):** Guarded `sys.stdin.reconfigure` / `sys.stdout.reconfigure` against `io.UnsupportedOperation` when imported after stdin reads.

## [v2.3.0] — 2026-12-05

### Added
- **Homelab Stack `v2.3.0` Smart Home & Home Assistant Cockpit (`plugins/homelab-hub/scripts/smart_home_core.py`, `Smart Home` tab):**
  - Added a dedicated, config-driven **Smart Home** tab (`open_homelab_hub(tab="home")`) powered by pure-stdlib Home Assistant REST + RFC 6455 WebSocket registry APIs (`smart_home.*` in `~/.config/homelab/config.json`).
  - Full Home Assistant-level visibility and configuration for smart bulbs, light groups, and power-monitoring smart plugs: master brightness/Kelvin/RGB/transition controls, 6 scene presets with Night LED blackout sync, 24h power sparklines & multi-window (`6h`/`24h`/`48h`/`7d`) analytics, 15A circuit headroom bar, Safety Locks & Auto-Off countdown timers (synced via `~/.config/homelab/lights_prefs.json`), 5s power-cycle, Vampire-Off sweep, per-device ESPHome hardware configuration, inline device rename/Area editor, 1-click Enable/Disable of hidden HA diagnostic/calibration entities, Fleet Hardware Config Matrix, searchable HA Entity Explorer, live Logbook, generic HA Service Caller, and Wi-Fi RSSI / zero-WAN local-only correlation.
  - Added 5 Smart Home MCP tools (`smarthome_status`, `smarthome_snapshot`, `smarthome_light_control`, `smarthome_plug_control`, `smarthome_entity_config`, 51 tools total) and allowlisted Smart Home AI Action Chips in `netops_ai.py`.

## [v2.2.1] — 2026-12-05

### Added
- **Auto-Updater `pre-push` Hook (`.githooks/pre-push`):** Added non-blocking `pre-push` hook alongside `pre-commit` so local `.githooks` no longer masks the global `sovereign-updater` fan-out hook.

### Changed
- **Zero-Churn Installer (`install.py`):** `install.py install` now skips rewriting files whose normalized bytes already match on disk and only writes `~/.gemini/config/config.json` when a plugin's enablement entry actually changes.
- **Homelab Stack Dual-Theme Vector Icon (`plugins/homelab-hub/assets/logo.svg`, `icon.png`):** Replaced the 46.6 KB base64-wrapped dark raster PNG favicon with a crisp 1.3 KB pure geometric cyan-teal 3-layer isometric vector SVG (`viewBox="0 0 64 64"`) and 256×256 alpha-transparent `icon.png` matching the rest of the Sovereign Suite sidebar icons.

### Fixed
- **Tailscale ACL Raw HuJSON (`plugins/homelab-hub/scripts/tailscale_core.py`):** `ts_acl_get` now returns the raw HuJSON ACL policy string rather than forcing strict JSON parsing on commented HuJSON policies.

## [v2.2.0] — 2026-12-04

### Added
- **Public Config-Driven Homelab Stack Plugin (`plugins/homelab-hub/` v2.2.0):**
  - 46-tool, 8-tab SEP-1865 MCP App uniting Proxmox VE hypervisor auto-discovery, OpenWrt + AdGuard Home, GL.iNet Wi-Fi 7 AP, Sipeed NanoKVM-Pro OOB, RAM-only stdout `tcpdump` dissection & 8-detector AI Threat Hunting, Antigravity Peer Mesh Live Monitor (`:8443` + SSH + mobile edge), and Tailscale Control Plane API v2 + local CLI.
  - Pure Python 3.10+ stdlib configuration engine (`scripts/homelab_config.py`), `config.example.json`, `peers.example.json`, `homelab_config` MCP tool (`get|validate|scaffold`), 3-tier bring-your-own-secrets credential loader, partial-stack posture scoring, 6 skills, offline unit tests (`tests/test_homelab_hub.py`), full [README](plugins/homelab-hub/README.md), [CHANGELOG](plugins/homelab-hub/CHANGELOG.md), and [Configuration Guide](plugins/homelab-hub/docs/CONFIGURATION.md).
- **Dynamic Multi-Plugin Unit Test Discovery in CI:** `.github/workflows/ci.yml` now automatically runs all `plugins/*/tests/test_*.py` suites (`grokbot-bridge` + `homelab-hub`) across Ubuntu, macOS, and Windows.
- **Refreshed 12-Plugin Sovereign Studio Visual Suite:** Updated hero banner, GitHub social preview, 12-plugin engineering architecture schematic, and 2-panel Homelab Stack + Grok Bot Bridge interactive MCP App showcase (`docs/assets/showcase-mcp-apps-2.png`).

### Changed
- **12-Plugin Suite Alignment (`install.py`, `mcp/antigravity_plugins_mcp.py` v1.1.0, `README.md`, `llms.txt`, `AGENTS.md`, `mcp/README.md`, `SKILL.md`):** Added `homelab-hub` to `PORTABLE_PLUGINS`, mapped `homelab-hub` in `PLUGIN_CONFIG_MAP` (`config.example.json` → `~/.config/homelab/config.json`), and aligned all catalog tables, badges, and machine-readable manifests to the 12 consolidated plugins (14 MCP servers, 210+ tools, 31 skills, 3 specialist subagents, 6 interactive MCP Apps, and 7 deterministic hooks).

## [v2.1.0] — 2026-12-04

### Changed
- **Consolidated 11-Plugin Sovereign Suite (`cc87d61`):** Consolidated the public plugin roster to 11 focused plugins by merging `agency-engine` into `cortex-memory` (`v2.1`), merging OS-control skills/hooks into `macos-bridge` and `windows-bridge` (`v2.1`), unifying `life-os` storage into `life_os.db`, and retiring redundant standalone wrappers (`peer-mesh` and `tailscale-admin` absorbed into `homelab-hub`).
- **Life OS v3.0, Pixel Bridge v1.2 & Visual Refresh (`9e5cb05`, `a2814f6`):** Synced Life OS v3.0 (unified Money Manager, Privacy Command Center, and monthly Calendar), bundled `desk-presence` MCP & skill with Wireless ADB self-heal into `pixel-bridge` (`v1.2.0`), hardened Cortex and Grok Bot bridges, and refreshed README visuals.
- **Command Deck v2.1, Life OS v2.4.2 & Cortex Hardening (`55c57aa`, `e656635`):** Synced Command Deck `v2.1` live usage analytics and JIT auto-router, Life OS `v2.4.2`, Grok Bot, and Fastmail updates, plus idempotent Cortex tombstone hashing and upload verification.
- **Mobile Edge Peer & Dual-Theme Icons (`a839769`, `208df57`, `c95a628`, `0565984`):** Added generic Android Mobile Edge Peer support (`v2.2.0`), dual-theme vector SVG icons, Sovereign Studio hero art/schematics/screenshots, and an evergreen README hero banner.

### Removed
- **Retired Standalone Plugins (`05fad12`, `b1db9c7`, `cc87d61`):** Removed retired `shortcut-coach` and `pulse-intelligence` plugins, and consolidated `agency-engine`, `macos-control`, `windows-control`, `peer-mesh`, `privacy-counsel`, and `tailscale-admin` into their parent plugins.

## [v2.0.0] — 2026-11-29

### Added
- **Initial MIT Public Release (`59b8a8d`, `7d1da00`, `18f4df7`):**
  - Cross-platform suite of 19 Antigravity plugins spanning memory, messaging, hardware bridges, cloud telemetry, and desktop automation.
  - AI-native MCP (stdio + Streamable HTTP), REST API v1, OpenAPI 3.1, and SSE plugin manager (`mcp/`), portable skill (`skills/antigravity-plugins/SKILL.md`), `llms.txt`, `AGENTS.md`, `SECURITY.md`, and `CONTRIBUTING.md`.
