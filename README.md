<!-- oled-neon:hero:start -->
<p align="center">
  <img src="docs/assets/hero-banner.png" alt="Antigravity Plugins — 14 Cross-Platform Agent Plugins & Live Schema Atlas" width="100%" />
</p>
<!-- oled-neon:hero:end -->

# Antigravity Plugins

[![Release](https://img.shields.io/github/v/release/mischa-thisness/antigravity-plugins?style=flat-square)](https://github.com/mischa-thisness/antigravity-plugins/releases)
[![CI](https://github.com/mischa-thisness/antigravity-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/mischa-thisness/antigravity-plugins/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)
[![Platforms](https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows%2011%20%7C%20Linux-222222?style=flat-square)](#quick-start)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP%20%26%20Stdio-00E5FF?style=flat-square)](#ai-agent--mcp-plugin-manager)
[![MCP Apps](https://img.shields.io/badge/MCP_Apps-8_1--Word_HUDs-A855F7?style=flat-square)](#interactive-mcp-app-dashboards)
[![Plugins](https://img.shields.io/badge/Plugins-14_Consolidated_%C2%B7_278_Tools-00FF94?style=flat-square)](#plugin-catalog)
[![Schema Atlas](https://img.shields.io/badge/Live_Atlas-GitHub_Pages-FF6B2B?style=flat-square)](https://mischa-thisness.github.io/antigravity-plugins/)

A suite of **14 consolidated, cross-platform plugins** for [Google Antigravity](https://antigravity.google) (**16 MCP servers** — 15 plugin servers + 1 Manager, **278 MCP tools** — 270 plugin + 8 manager, **33 plugin skills**, **2 persistent specialist subagents**, **8 1-word interactive SEP-1865 MCP Apps** — **`Cortex`**, **`Research`**, **`Council`**, **`Life`**, **`Command`**, **`Homelab`**, **`Bitflux`**, and **`Bridge`**, and **7 deterministic safety/boot hook groups**) — spanning hybrid-RRF persistent memory, adversarial multi-agent executive council & decision ledger, primary-source deep research & anti-laundering evidence ledger, real-life/Plaid/privacy operations, config-driven Homelab `v2.10.0` 3D NOC + UniFi Flex Mini 2.5G & DOCSIS 3.1 + Passive SPAN Deep Analytics + Smart Home + Peer Mesh + Tailscale administration, Bitflux `v2.3.0` Tri-Ultra (`U1`/`U2`/`U3`) AI token & cloud GPU/Colab telemetry, native macOS/Windows/Linux OS suites, communications, and hardware bridges — plus a **zero-dependency stdlib MCP / REST / OpenAPI / SSE Plugin Manager** and a [**live searchable GitHub Pages Schema Atlas**](https://mischa-thisness.github.io/antigravity-plugins/).

*In plain English: a modular plugin ecosystem that equips Google Antigravity with persistent cross-session memory, structured multi-agent decision councils, deep web/code research, personal finance/privacy tracking, a 3D homelab & network NOC, Tri-Ultra cloud GPU telemetry, and native macOS/Windows/Android hardware bridges — all installed with one zero-dependency Python script.*

[Live Schema Atlas](https://mischa-thisness.github.io/antigravity-plugins/) · [Try the live demo](https://mischa-thisness.github.io/antigravity-plugins/demo/index.html) · [Highlights](#highlights) · [AI Agent & MCP](#ai-agent--mcp-plugin-manager) · [Plugin Catalog](#plugin-catalog) · [Repository Layout](#repository-layout) · [Quick Start](#quick-start) · [Configuration](#configuration--credentials) · [Security Model](#security-model) · [Changelog](CHANGELOG.md)

**Built by M-Gemini** — architected, directed, and live-tested across macOS, Windows 11, Linux, and homelab hardware by **Mischa** ([`@mischa-thisness`](https://github.com/mischa-thisness)) in direct collaboration with **Gemini** (Google Antigravity), which composed and audited the codebase alongside him · [AI Authorship & Provenance](#ai-authorship--provenance) · Licensed under the [MIT License](LICENSE).

---

<!-- oled-neon:showcase:start -->
## Interactive MCP App Dashboards

> Rendered live from native Antigravity SEP-1865 MCP App UIs with sanitized synthetic demo data (**8** interactive apps across the 14-plugin suite).

<p align="center">
  <img src="docs/assets/showcase-mcp-apps-1.png" alt="Life v3.0, Command, Cortex & Research Interactive MCP Apps" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/showcase-mcp-apps-2.png" alt="Council, Homelab v2.10, Bitflux v2.3 (Tri-Ultra Colab & GCloud) & Bridge Interactive MCP Apps" width="100%" />
</p>
<!-- oled-neon:showcase:end -->

---

## Highlights

- **AI-Native / Full MCP Plugin Manager (Zero Dependencies):**
  - **Universal Python 3.9+ Stdlib MCP Server (`mcp/antigravity_plugins_mcp.py`):** Zero pip packages required — runs as a **Stdio MCP** server (default) or **Streamable HTTP MCP** server (`--http --port 18437`, `http://127.0.0.1:18437/mcp`).
  - **8 Intent-Shaped Read & Write Tools + 3 Live Resources + 3 Prompts:** Let Claude Code, Cursor, Antigravity, Codex, VS Code, Windsurf, or OpenAI Agents search all 14 plugins & 270 plugin tool schemas, inspect manifests/env vars/configs, run SHA-256 sync checks, audit syntax & zero-PII hygiene, install/uninstall plugins with `dry_run` previews, and scaffold non-secret configs.
  - **Local REST API v1 + OpenAPI 3.1 + Live SSE Events:** `/api/v1/*`, `/openapi.json`, `/.well-known/agent.json`, and `/api/v1/events` real-time SSE stream, plus repo-root [llms.txt](llms.txt), [AGENTS.md](AGENTS.md), and portable [skills/antigravity-plugins/SKILL.md](skills/antigravity-plugins/SKILL.md).
  - **Built-In Safety Guardrails:** Loopback-only default (`127.0.0.1`), browser `Origin:` CSRF blocking (`403`), `Cache-Control: no-store`, optional constant-time Bearer token (`AGY_PLUGINS_TOKEN`), master kill switch (`AGY_PLUGINS_MCP_ENABLED`), automatic secret redaction on read, raw-secret rejection in `plugins_configure` unless explicitly overridden, and an isolated `--self-test` that never mutates live `~/.gemini/config/`.
- **14 Consolidated Cross-Platform Plugins Across 3 OSes:**
  - **3 Native OS & Safety Suites:** `macos-bridge` (macOS), `windows-bridge` (Windows 11), and `omarchy-bridge` (Arch / Omarchy Linux Wayland & Hyprland), each uniting native desktop telemetry, window management, AudioGuard, and deterministic `PreToolUse` catastrophic circuit breakers.
- **1-Command Zero-Churn Cross-Platform Installer (`install.py`):** Automatically resolves host `python3`/`node`/`npx` binaries and `$HOME` paths into `mcp_config.json` and `hooks.json` while keeping canonical portable placeholders in Git, skipping disk rewrites whenever normalized bytes already match.

---

## AI Agent & MCP Plugin Manager

Manage, search, validate, install, uninstall, and configure the entire 14-plugin suite directly from any MCP client, REST agent, or CI runner.

### 1-Step MCP Connection

**Option A — Stdio MCP (Recommended · Zero Background Process · Zero Pip Deps):**
Works with Antigravity, Claude Desktop, Claude Code, Cursor, Codex, and Windsurf:

```json
{
  "mcpServers": {
    "antigravity-plugins": {
      "command": "python3",
      "args": ["/absolute/path/to/antigravity-plugins/mcp/antigravity_plugins_mcp.py"]
    }
  }
}
```

**Option B — Streamable HTTP MCP + REST + SSE (`--http --port 18437`):**
Start the local HTTP server (`python3 mcp/antigravity_plugins_mcp.py --http --port 18437`) and connect:

```json
{
  "mcpServers": {
    "antigravity-plugins": {
      "url": "http://127.0.0.1:18437/mcp"
    }
  }
}
```

For **VS Code** (`.vscode/mcp.json`), use `"servers": { "antigravity-plugins": { "type": "http", "url": "http://127.0.0.1:18437/mcp" } }`.

**CLI Config Generators & Isolated Self-Test:**
```bash
python3 mcp/antigravity_plugins_mcp.py --print-config stdio       # or http|claude|cursor|antigravity|codex|vscode
python3 mcp/antigravity_plugins_mcp.py --self-test                # isolated temp HOME; never mutates ~/.gemini/config
```

### MCP Tools, Resources & Prompts

| Tool | Read-Only | Controls |
| :--- | :---: | :--- |
| `plugins_list` | Yes | List all 14 plugins with OS compatibility, MCP server/tool/skill/agent/hook counts, and live install/sync state |
| `plugins_search` | Yes | Ranked full-text search across manifests, READMEs, skills, rules, subagents, MCP configs, and tool definitions |
| `plugins_inspect` | Yes | Full manifest, install state, MCP servers & tool names, skills, agents, rules, hooks, env vars, and redacted configs |
| `plugins_status` | Yes | SHA-256 sync check comparing repo plugins against `~/.gemini/config/plugins` and `~/.gemini/config/config.json` |
| `plugins_validate` | Yes | Validate JSON/MIT manifests, portability, Python/Node syntax, and zero-PII/secret hygiene across 1 or all plugins |
| `plugins_install` | No | Install & enable selected or OS-compatible plugins with automatic `$HOME`/`python3`/`node` normalization (`dry_run` supported) |
| `plugins_uninstall` | No | Cleanly remove installed plugins and disable them in `~/.gemini/config/config.json` (`dry_run` supported) |
| `plugins_configure` | No | Inspect (secrets redacted), scaffold from `*.example.*`, or merge non-secret settings (blocks raw secrets by default) |

- **3 Live Resources (`resources/read`):** `agy-plugins://catalog`, `agy-plugins://status`, `agy-plugins://health` *(secrets redacted)*.
- **3 Built-In Prompts (`prompts/get`):** `recommend-plugins`, `install-workstation-suite`, `audit-plugin-hygiene`.

### What Your AI Agent Can Do (Example Prompts)

- **Discover capabilities across 14 plugins & 278 MCP tools (Read):** *"Which plugins handle Executive Council deliberations, Deep Research, Proxmox/OpenWrt telemetry, Tailscale DNS, local Sonos control, or cross-machine memory sync, and what env vars do they need?"* → calls `plugins_search` and `plugins_inspect`.
- **Audit workstation drift & zero-PII hygiene (Read):** *"Compare my installed `~/.gemini/config/plugins/` against this repo using SHA-256 hashes and verify every Python/Node script passes syntax and zero-PII checks."* → calls `plugins_status` and `plugins_validate`.
- **Preview & install an OS-matched plugin suite (Write):** *"Dry-run installing `homelab`, `cortex`, and `life-os`, show every file and binary path that will be rewritten, then apply the install."* → calls `plugins_install(dry_run=true)` followed by `plugins_install(dry_run=false)`.
- **Scaffold & update non-secret configs safely (Write + Guardrail):** *"Scaffold `~/.config/homelab/config.json` from its example template and set my stack name, without writing any raw tokens to disk."* → calls `plugins_configure(plugin="homelab", action="scaffold")` and `plugins_configure(plugin="homelab", action="update")` (raw secrets are rejected by default unless explicitly opted in, and all reads redact sensitive keys).
- **Cleanly remove an unused plugin (Write):** *"Uninstall `sonos-bridge` and disable it in `~/.gemini/config/config.json`."* → calls `plugins_uninstall(plugins=["sonos-bridge"])`.

### Local REST API v1, OpenAPI 3.1 & Real-Time SSE

When running with `--http` on `http://127.0.0.1:18437`:
- **Discovery & Live Stream:** `GET /.well-known/agent.json`, `GET /openapi.json` (OpenAPI 3.1.0), `GET /api/v1/health`, `GET /api/v1/status`, `GET /api/v1/plugins`, `GET /api/v1/plugins/{name}`, `GET /api/v1/search?q=...`, `GET /api/v1/validate`, `GET /api/v1/events` (`text/event-stream` SSE).
- **Control (`POST`):** `/api/v1/install`, `/api/v1/uninstall`, `/api/v1/configure`, `/api/v1/tool/{tool_name}`.

```bash
# Inspect installed vs repo sync status
curl -s http://127.0.0.1:18437/api/v1/status

# Search across all 14 plugins, skills, and 270 plugin MCP tools
curl -s "http://127.0.0.1:18437/api/v1/search?q=tailscale"

# Dry-run install selected plugins
curl -s -X POST http://127.0.0.1:18437/api/v1/install \
  -H "Content-Type: application/json" \
  -d '{"plugins":["homelab","cortex"],"dry_run":true}'

# Subscribe to real-time lifecycle events (SSE)
curl -N http://127.0.0.1:18437/api/v1/events
```

See [mcp/README.md](mcp/README.md) for full client setup, environment variables, Bearer token auth, and guardrails.

---

## Plugin Catalog

### Core Cognition, Agency & Discovery
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/cortex/assets/icon.png" width="28" height="28" align="absmiddle" alt="cortex" /> &nbsp;[`cortex`](plugins/cortex/) | Portable | **`v2.6.0`** — Bicameral persistent memory (`SOUL.md`, `USER.md` + Hybrid RRF SQLite FTS5 & HippoRAG PPR vault), Adaptive 4K-to-mobile studio, Knowledge Graph Studio 2.6 (collision-free physics, 4 layouts, Bezier edge inspection, BFS shortest-path), X Research tab, ranged `artifact_read`, `/wrap` zero-PII doc publisher, Routines (`/routine`), `/evolve`, `red-team-verifier` agent, `PreToolUse` safety guard, and CRDT peer sync. *(Renamed from `cortex-memory` + `agency-engine`.)* |
| <img src="plugins/council/assets/icon.png" width="28" height="28" align="absmiddle" alt="council" /> &nbsp;[`council`](plugins/council/) | Portable | Anti-conformity & bicameral Executive Council v2.0 (`/council`) & tactical Decision Ledger MCP App (`open_council_hub`): 4 adaptive tiers, 4 topologies (`roundtable`, `tribunal`, `delphi`, `two_house`), Phase 0 Deep Research SQLite hydration, Blind R1 → Co-STORM Moderator & Empirical Tie-Breaker → Stateless Full-Anonymized Cross-Exam R2 + JSON Borda Matrix → Trajectory Arbiter, Protected Minority Dissent, executable `verify_cmd` MADR v4.0 gates, Brier calibration, and opt-in Cortex commit. |
| <img src="plugins/deep-research/assets/icon.png" width="28" height="28" align="absmiddle" alt="deep-research" /> &nbsp;[`deep-research`](plugins/deep-research/) | Portable | Multi-agent Deep Research (`/deep-research`) & tactical Evidence Ledger MCP App (`open_research_hub`): 3 adaptive tiers (`quick`/`deep`/`swarm`), 4 primary-source modes (`web`/`repo`/`academic`/`hybrid`), 4 `model: inherit` research persona templates under `skills/deep-research/references/personas/`, mandatory Disconfirmation Skeptic + anti-laundering claim audit, SVG track topology HUD, SQLite WAL + FTS5 archive, Markdown Research Artifacts, and 1-click Cortex / `/council` handoffs. |
| <img src="plugins/command-deck/assets/icon.png" width="28" height="28" align="absmiddle" alt="command-deck" /> &nbsp;[`command-deck`](plugins/command-deck/) | Portable | **`v2.3.0`** — Interactive Command MCP App with cross-host usage analytics, **lifetime & windowed Token Burn Telemetry** (`atlas_token_burn`), **Hex Dictation Audit** (`atlas_dictation_audit`), natural-language `PreInvocation` auto-routing, and search across every installed plugin, skill, MCP tool, subagent, and hook. |

### Life Ops, Money, Privacy & Communications
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/life-os/assets/icon.png" width="28" height="28" align="absmiddle" alt="life-os" /> &nbsp;[`life-os`](plugins/life-os/) | Portable | Personal Ops, Money & Privacy Command Center: SQLite FTS5 archive across Gmail/Fastmail/Drive/SMS/Calendar, Plaid Money Manager, 7-pillar Privacy Command Center (155+ broker umbrellas, CCPA/DROP, 1Password & Passkeys, OSINT diff, debt defense + `statutory-counsel` agent), autonomous action runner, inbox cleaner, and CRDT peer sync. *(Includes former `privacy-counsel`.)* |
| <img src="plugins/fastmail-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="fastmail-bridge" /> &nbsp;[`fastmail-bridge`](plugins/fastmail-bridge/) | Portable | RFC 8620/8621 Fastmail JMAP MCP server for instant mailbox search, thread reading, triage, and safe draft creation. |

### Homelab NOC, Mesh, Cloud & Hardware Bridges
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/homelab/assets/icon.png" width="28" height="28" align="absmiddle" alt="homelab" /> &nbsp;[`homelab`](plugins/homelab/) | Portable | **`v2.10.0` — 61-tool, 11-tab 4K multi-column 3D Isometric Dual-Plane NOC & Smart Home MCP App** (`~/.config/homelab/config.json`): 20 photorealistic isometric sprites, live Internet WAN + eero Pro 6E Home Router telemetry, Ubiquiti UniFi Flex Mini 2.5G VLAN Switch & DOCSIS 3.1 Cable Modem RF diagnostics, live real-time RGB/Kelvin smart bulbs, Passive SPAN Deep Network Analytics (Zeek + JA4+, ntopng, VictoriaLogs LogsQL, Time-Machine zstd PCAP ring), Proxmox VE auto-discovery, OpenWrt + AdGuard Home, GL.iNet Wi-Fi 7 AP, Home Assistant Smart Home, Sipeed NanoKVM-Pro OOB, RAM-only stdout `tcpdump` & AI Threat Hunt, live Tailscale Peer Mesh Monitor (`:8443` + SSH + mobile edge + Ultra Fleet switcher), and Tailscale Control Plane API v2 + local CLI. *(Renamed from `homelab-hub`; consolidates `peer-mesh` and `tailscale-admin`.)* |
| <img src="plugins/bitflux/assets/icon.png" width="28" height="28" align="absmiddle" alt="bitflux" /> &nbsp;[`bitflux`](plugins/bitflux/) | Portable | **Bitflux (`v2.3.0`)** — Tri-Ultra (`U1`/`U2`/`U3`) AI token usage & quota analytics, simultaneous Google Colab GPU/TPU/High-RAM CU treasury (`bitflux-colab`, 90-day CU Expiration Radar, Idle-GPU Orphan Watchdog), sleeping-peer fast-fail & wake-sync, multi-slot `gcloud` & account-pinned BigQuery billing, responsive 4K-to-mobile Bento UI, live 3-vault optical topology, Smart Optimizer, remote log tailing, and zero-waste session teardown. |
| <img src="plugins/grokbot-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="grokbot-bridge" /> &nbsp;[`grokbot-bridge`](plugins/grokbot-bridge/) | Portable | **`v2.3.0`** — Bidirectional Grok Bot <-> Antigravity bridge (`Bridge` MCP App) with authenticated local MCP HTTP daemon (`:18791`), **X Research Vault** (SQLite FTS5 + concurrent FxTwitter hydration + Obsidian mirror), **90+ dynamically mounted sibling MCP tools** (`life-os`, `homelab`, `cortex`), sandboxed **`agy_multimodal`** image/audio runner, optional Cloudflare Worker failover proxy, webhook triggers, `grokbot://` chat handoff, and interactive Bridge Monitor UI. |
| <img src="plugins/pixel-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="pixel-bridge" /> &nbsp;[`pixel-bridge`](plugins/pixel-bridge/) | Portable | **`v2.0.0`** — Unified 18-tool `pixel_mcp` (`:18434` desktop proxy + `:1822` `Homelab` Android Tailscale bridge, Shizuku UID 2000, Wireless ADB self-heal, UI trees, AirPods handoff, `scrcpy v5.0.1`) & 11-tool `desk_presence_mcp` (`:18431` rotating HMAC-SHA256 BLE proximity, wireless-dock return wake & Bedtime Sleep Mode), paired with the companion Pixel `v2.0.0` Android/desktop suite. |
| <img src="plugins/sonos-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="sonos-bridge" /> &nbsp;[`sonos-bridge`](plugins/sonos-bridge/) | Portable | Pure-stdlib UPnP/SOAP Sonos controller on port `1400` (volume/ramp, EQ, Night Sound, Speech Enhancement, SPDIF optical routing, Favorites, multi-room grouping, TTS/chime announcements, and optional CLI enhancers). |

### Native OS Bridges & Safety Suites
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/macos-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="macos-bridge" /> &nbsp;[`macos-bridge`](plugins/macos-bridge/) | macOS | Native macOS telemetry, window snapping, notifications, clipboard, Spotlight search, screenshots, Bluetooth A2DP `AudioGuard`, zero-hijack computer-use runbook (`/macos-control`), and deterministic `PreToolUse` catastrophic circuit breaker. *(Consolidates former `macos-control`.)* |
| <img src="plugins/windows-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="windows-bridge" /> &nbsp;[`windows-bridge`](plugins/windows-bridge/) | Windows 11 | Native Win32 desktop telemetry, multi-monitor window snapping, Toast & non-activating HUD banners, UTF-8 clipboard, file search, screenshots, CoreAudio `AudioGuard`, zero-hijack computer-use runbook (`/windows-control`), and deterministic `PreToolUse` catastrophic circuit breaker. *(Consolidates former `windows-control`.)* |
| [`omarchy-bridge`](plugins/omarchy-bridge/) | Linux (Omarchy / Hyprland) | Native dual-arch (`x86_64` & `aarch64`) Wayland & Hyprland MCP bridge: monitor/GPU/RAM/PipeWire telemetry, Hyprland window management, Mako HUD notifications, `wl-clipboard`, `fd`/`rg` search, headless `grim` screenshots, WirePlumber Bluetooth A2DP `AudioGuard`, `systemd --user` discovery, and deterministic `PreToolUse` catastrophic circuit breaker. |

---

<!-- oled-neon:arch:start -->
## Architecture & Signal Flow

<p align="center">
  <img src="docs/assets/architecture.png" alt="Antigravity Plugins Architecture & Signal Flow" width="100%" />
</p>
<!-- oled-neon:arch:end -->

---

## Repository Layout

```text
antigravity-plugins/
├── install.py                           # Cross-platform CLI installer (list, status, install, uninstall)
├── mcp/
│   ├── antigravity_plugins_mcp.py       # Zero-dep Python 3.9+ stdlib MCP (stdio & HTTP), REST, OpenAPI & SSE server
│   └── README.md                        # MCP client setup, 8 tools, 3 resources, 3 prompts & guardrails
├── skills/
│   └── antigravity-plugins/SKILL.md     # Portable cross-agent skill definition
├── plugins/                             # 14 consolidated Antigravity plugins (plugin.json, MCP servers, skills, agents, hooks)
│   ├── bitflux/                         # Bitflux Tri-Ultra AI Token, Colab GPU & GCloud MCP App (v2.3.0)
│   ├── command-deck/                    # Command MCP App — Capability Atlas, Token Burn & Hex Dictation Audit (v2.3.0)
│   ├── cortex/                          # Cortex MCP App — Bicameral Memory & 60fps Knowledge Graph Studio (v2.6.0)
│   ├── council/                         # Council MCP App (v2.0.0)
│   ├── deep-research/                   # Research MCP App (v2.0.0)
│   ├── fastmail-bridge/                 # RFC 8620/8621 Fastmail JMAP MCP Server
│   ├── grokbot-bridge/                  # Bridge MCP App, X Research Vault & agy_multimodal (v2.3.0)
│   ├── homelab/                         # Homelab MCP App — 61-Tool 11-Tab 4K 3D NOC, UniFi/DOCSIS, SPAN & Mesh (v2.10.0)
│   ├── life-os/                         # Life MCP App — Tasks, Plaid Money Manager & 7-Pillar Privacy (v3.0.0)
│   ├── macos-bridge/                    # Native macOS Telemetry, AudioGuard, Runbook & PreToolUse Circuit Breaker
│   ├── omarchy-bridge/                  # Native Linux/Hyprland Wayland Telemetry, PipeWire AudioGuard & Circuit Breaker
│   ├── pixel-bridge/                    # Unified 18-Tool Pixel + 11-Tool DeskPresence BLE Bridge (v2.0.0)
│   ├── sonos-bridge/                    # Pure-Stdlib Sonos UPnP/SOAP :1400 Controller
│   └── windows-bridge/                  # Native Windows 11 Telemetry, AudioGuard, Runbook & PreToolUse Circuit Breaker
├── docs/assets/                         # Hero banner, social preview, architecture blueprint & MCP App showcases
├── scripts/
│   ├── atlas_demo/                      # Playable demo of the 8 MCP Apps (refresh its made-up data: seed/seed_fixtures.py)
│   └── build_pages_atlas.py             # Zero-dep static OLED GitHub Pages Schema Atlas generator
├── .github/
│   ├── ISSUE_TEMPLATE/session-goal.yml  # Structured session-scoped goal issue form
│   └── workflows/{ci.yml,pages.yml}     # Multi-OS CI (Ubuntu, macOS, Windows) + GitHub Pages Schema Atlas deploy
├── .githooks/
│   ├── pre-commit                       # Local secret/PII/DB pre-commit guard
│   └── pre-push                         # Non-blocking pre-push updater fan-out hook
├── CHANGELOG.md                         # Release history & plugin consolidation changelog
├── llms.txt                             # Machine-readable AI discovery index
├── AGENTS.md                            # Developer / coding-agent workspace context
├── SECURITY.md                          # Security policy & guarantees
├── CONTRIBUTING.md                      # Contributor standards & PR checklist
└── LICENSE                              # MIT License
```

---

## Quick Start

### 1. Clone the repository
```bash
git clone https://github.com/mischa-thisness/antigravity-plugins.git
cd antigravity-plugins
```

### 2. List available plugins
```bash
python3 install.py list
```

### 3. Install plugins (CLI or MCP)
```bash
# Preview installation first (no files written)
python3 install.py install --dry-run

# Install all plugins supported on your current OS (auto-detects macOS, Windows, or Linux)
python3 install.py install

# Or install a specific subset (e.g. Homelab + Cortex + Life)
python3 install.py install --plugins homelab,cortex,life-os
```

On Windows PowerShell:
```powershell
python install.py install --plugins homelab,cortex,life-os,windows-bridge
```

`install.py` automatically resolves your host's `python3` / `node` / `npx` binaries and `$HOME` paths in `mcp_config.json` and `hooks.json`, copies each plugin into `~/.gemini/config/plugins/<name>`, and enables it in `~/.gemini/config/config.json` (pass `--no-enable` to skip editing `config.json`).

Each installed plugin gets a `.agy-install.json` manifest (repo commit, target OS and the SHA-256 of every file written). Reinstalling deletes files the previous manifest lists that the repo no longer ships, so renamed or removed scripts and hooks do not keep running. Files you add to a plugin folder yourself are left alone. For folders installed before manifests existed, `status` lists files the repo does not ship as `-path` drift; check that list, then run `install --prune-extras` once to delete them.

### 4. Check status, uninstall, or start the AI Plugin Manager
```bash
python3 install.py status        # '+' missing, '~' changed, '-' no longer shipped; ORPHAN = retired plugin still installed
python3 install.py uninstall --plugins sonos-bridge
python3 install.py uninstall --plugins cortex-memory,peer-mesh   # retired plugins that status lists as ORPHAN

# Verify the MCP server in an isolated temp directory
python3 mcp/antigravity_plugins_mcp.py --self-test

# Launch local Streamable HTTP MCP + REST + OpenAPI + SSE on :18437
python3 mcp/antigravity_plugins_mcp.py --http --port 18437
```

---

## Configuration & Credentials

Every plugin ships config-driven with zero hardcoded accounts, IPs, device serials, or secrets:

1. **Environment variables (recommended default):** Standard env vars (e.g. `AGH_USER`/`AGH_PASS`, `NANO_USER`/`NANO_PASS`, `FASTMAIL_API_TOKEN`, `TAILSCALE_OAUTH_CLIENT_ID`, `GEMINI_API_KEY`, `SONOS_IP`, `PIXEL_ADB_SERIAL`) take highest priority.
2. **Per-plugin config files:** Hardware, homelab, mesh, and triage plugins read owner-only `~/.config/<plugin>/config.json` (e.g. `~/.config/homelab/config.json`, `~/.config/antigravity-mesh/peers.json`, `~/.config/life-os/rules.json`). Scaffold them safely via `plugins_configure(action="scaffold")` or copy each plugin's `*.example.*` template.
3. **Optional 1Password CLI (`op`) integration:** Plugins that support secret rotation or zero-disk credentials also accept an optional headless 1Password service account (`OP_SERVICE_ACCOUNT_TOKEN` or `~/.config/op/bot-service-token`) with a configurable vault name (`OP_VAULT`, default `Bot`) — only invoked when an explicit item ID is configured.

---

## Security Model

- **Zero Secrets or Personal Data in Git:** `.gitignore`, `.githooks/pre-commit`, and multi-OS GitHub Actions CI automatically reject API tokens, private keys, `.db`/`.sqlite` files, `.env` secrets, private `*.ts.net` hostnames, device serials, and hardcoded user home paths. Enable the local pre-commit hook via:
  ```bash
  git config core.hooksPath .githooks
  ```
- **Hardened MCP / REST / SSE Guardrails:** `mcp/antigravity_plugins_mcp.py` binds strictly to `127.0.0.1` by default, blocks browser `Origin:` headers (`403`) against CSRF/DNS-rebinding, enforces `Cache-Control: no-store`, supports constant-time Bearer token auth (`AGY_PLUGINS_TOKEN`) and a master kill switch (`AGY_PLUGINS_MCP_ENABLED`), blocks raw secrets in `plugins_configure` by default, and redacts sensitive fields on read.
- **Multi-OS CI:** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) validates Python, Node.js, JSON, Shell, and PowerShell syntax, runs all `plugins/*/tests` unit test suites and `mcp/antigravity_plugins_mcp.py --self-test`, checks PII/secret hygiene, and smoke-tests `install.py` across `ubuntu-latest`, `macos-latest`, and `windows-latest`.

---

## AI Authorship & Provenance

Antigravity Plugins is built collaboratively by **M-Gemini** — **Mischa** ([`@mischa-thisness`](https://github.com/mischa-thisness), plugin architecture, live homelab/mesh/cloud hardware testing, and review) and **Gemini** via **Google Antigravity** (composing and auditing all 14 plugins, 16 MCP servers, 8 SEP-1865 MCP App UIs, safety hook groups, the zero-dependency Plugin Manager, the GitHub Pages Schema Atlas generator, unit tests, CI workflows, and documentation).

---

## Documentation

- [plugins/council/README.md](plugins/council/README.md) — Executive Council (`/council`) & tactical Decision Ledger MCP App guide, roster, tiers, and verification.
- [plugins/deep-research/README.md](plugins/deep-research/README.md) — Subscription-only multi-agent Deep Research (`/deep-research`) & Evidence Ledger MCP App guide.
- [plugins/homelab/README.md](plugins/homelab/README.md) — Config-driven Homelab 3D NOC, Passive SPAN Deep Analytics, Smart Home, Peer Mesh & Tailscale plugin guide & [docs/CONFIGURATION.md](plugins/homelab/docs/CONFIGURATION.md).
- [mcp/README.md](mcp/README.md) — MCP stdio & Streamable HTTP setup, 8 tools, 3 resources, 3 prompts, REST/SSE API, and guardrails.
- [CHANGELOG.md](CHANGELOG.md) — Release history and notable changes.
- [llms.txt](llms.txt) — Concise machine-readable discovery index for LLMs and autonomous coding agents.
- [AGENTS.md](AGENTS.md) — Coding-agent orientation and workspace invariants.
- [skills/antigravity-plugins/SKILL.md](skills/antigravity-plugins/SKILL.md) — Drop-in portable AI agent skill.
- [SECURITY.md](SECURITY.md) — Security architecture and private vulnerability reporting.
- [CONTRIBUTING.md](CONTRIBUTING.md) — Plugin conventions and PR checklist.
- [LICENSE](LICENSE) — MIT License.

---

## License

MIT License — Copyright (c) 2026 Mischa (`mischa-thisness`). See [LICENSE](LICENSE).
