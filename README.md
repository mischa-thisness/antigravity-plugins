<!-- sovereign-studio:hero:start -->
<p align="center">
  <img src="docs/assets/hero-banner.png" alt="Antigravity Plugins — 17 LOCAL-FIRST AI PLUGINS" width="100%" />
</p>
<!-- sovereign-studio:hero:end -->

# Antigravity Plugins

[![Release](https://img.shields.io/github/v/release/mischa-thisness/antigravity-plugins?style=flat-square)](https://github.com/mischa-thisness/antigravity-plugins/releases)
[![CI](https://github.com/mischa-thisness/antigravity-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/mischa-thisness/antigravity-plugins/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)
[![Platforms](https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows%2011%20%7C%20Linux-222222?style=flat-square)](#quick-start)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP%20%26%20Stdio-6E56CF?style=flat-square)](#ai-agent--mcp-plugin-manager)
[![Local First](https://img.shields.io/badge/Architecture-Local--First%20Zero%20Secrets-16A34A?style=flat-square)](#security-model)
[![Plugins](https://img.shields.io/badge/Plugins-17%20Cross--Platform-0EA5E9?style=flat-square)](#plugin-catalog)

A collection of **17 local-first, cross-platform plugins** for [Google Antigravity](https://antigravity.google) (**16 MCP servers**, **170+ MCP tools**, **27 skills**, **3 subagents**, and **6 safety/boot hooks**) — spanning persistent memory, real-life operations, multi-agent orchestration, cloud GPU/Colab mission control, privacy/CCPA automation, OS bridges with zero-hijack guardrails, messaging, hardware control, and multi-machine Tailscale peer coordination — plus a **zero-dependency AI-native MCP / REST / OpenAPI / SSE Plugin Manager**.

[Highlights](#highlights) · [AI Agent & MCP](#ai-agent--mcp-plugin-manager) · [Plugin Catalog](#plugin-catalog) · [Repository Layout](#repository-layout) · [Quick Start](#quick-start) · [Configuration](#configuration--credentials) · [Security Model](#security-model) · [Documentation](#documentation)

Built with full feature parity across **macOS**, **Windows 11**, and **Linux**. Licensed under the [MIT License](LICENSE).

---

<!-- sovereign-studio:showcase:start -->
## Interactive MCP App Dashboards

> Rendered live from each plugin's native Antigravity MCP App UI with sanitized synthetic demo data.

<p align="center">
  <img src="docs/assets/showcase-mcp-apps-1.png" alt="Command Deck, Life OS, Cortex Memory & Colab Cloud Hub MCP Apps" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/showcase-mcp-apps-2.png" alt="Peer Mesh, Grok Bot Bridge & Privacy Counsel MCP Apps" width="100%" />
</p>
<!-- sovereign-studio:showcase:end -->

---

## Highlights

- **AI-Native / Full MCP Plugin Manager (Zero Dependencies):**
  - **Universal Python 3.9+ Stdlib MCP Server (`mcp/antigravity_plugins_mcp.py`):** Zero pip packages required — runs as a **Stdio MCP** server (default) or **Streamable HTTP MCP** server (`--http --port 18437`, `http://127.0.0.1:18437/mcp`).
  - **8 Intent-Shaped Read & Write Tools + 3 Live Resources + 3 Prompts:** Let Claude Code, Cursor, Antigravity, Codex, VS Code, Windsurf, or OpenAI Agents search all 17 plugins & 170+ tool schemas, inspect manifests/env vars/configs, run SHA-256 sync checks, audit syntax & zero-PII hygiene, install/uninstall plugins with `dry_run` previews, and scaffold non-secret configs.
  - **Local REST API v1 + OpenAPI 3.1 + Live SSE Events:** `/api/v1/*`, `/openapi.json`, `/.well-known/agent.json`, and `/api/v1/events` real-time SSE stream, plus repo-root [llms.txt](llms.txt), [AGENTS.md](AGENTS.md), and portable [skills/antigravity-plugins/SKILL.md](skills/antigravity-plugins/SKILL.md).
  - **Built-In Safety Guardrails:** Loopback-only default (`127.0.0.1`), browser `Origin:` CSRF blocking (`403`), `Cache-Control: no-store`, optional constant-time Bearer token (`AGY_PLUGINS_TOKEN`), master kill switch (`AGY_PLUGINS_MCP_ENABLED`), automatic secret redaction on read, raw-secret rejection in `plugins_configure` unless explicitly overridden, and an isolated `--self-test` that never mutates live `~/.gemini/config/`.
- **17 Local-First Sovereign Plugins Across 3 OSes:**
  - **13 Portable Plugins (macOS / Windows 11 / Linux):** Persistent bicameral memory (`cortex-memory`), Life OS command center (`life-os`), Routines & `/council` (`agency-engine`), Privacy/CCPA hub (`privacy-counsel`), Colab & GCloud Mission Control (`colab-cloud-hub`), Grok Bot bidirectional bridge (`grokbot-bridge`), Tailscale Peer Mesh (`peer-mesh`), Sonos UPnP (`sonos-bridge`), Android/Pixel control (`pixel-bridge`), Beeper (`beeper-bridge`), Fastmail JMAP (`fastmail-bridge`), Tailscale Admin (`tailscale-admin`), and Command Deck (`command-deck`).
  - **4 Native OS & Security Plugins:** `macos-bridge` + `macos-control` (macOS) and `windows-bridge` + `windows-control` (Windows 11) with best-effort, fail-closed `PreToolUse` catastrophic circuit breakers and zero-hijack computer-use rules.
- **1-Command Cross-Platform Installer (`install.py`):** Automatically resolves host `python3`/`node`/`npx` binaries and `$HOME` paths into `mcp_config.json` and `hooks.json` while keeping canonical portable placeholders in Git.

---

## AI Agent & MCP Plugin Manager

Manage, search, validate, install, uninstall, and configure the entire 17-plugin suite directly from any MCP client, REST agent, or CI runner.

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
| `plugins_list` | Yes | List all 17 plugins with OS compatibility, MCP server/tool/skill/agent/hook counts, and live install/sync state |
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

- **Discover capabilities across 17 plugins & 170+ tools (Read):** *"Which plugins handle Tailscale DNS, local Sonos control, or cross-machine memory sync, and what env vars do they need?"* → calls `plugins_search` and `plugins_inspect`.
- **Audit workstation drift & zero-PII hygiene (Read):** *"Compare my installed `~/.gemini/config/plugins/` against this repo using SHA-256 hashes and verify every Python/Node script passes syntax and zero-PII checks."* → calls `plugins_status` and `plugins_validate`.
- **Preview & install an OS-matched plugin suite (Write):** *"Dry-run installing `agency-engine`, `cortex-memory`, and `life-os`, show every file and binary path that will be rewritten, then apply the install."* → calls `plugins_install(dry_run=true)` followed by `plugins_install(dry_run=false)`.
- **Scaffold & update non-secret configs safely (Write + Guardrail):** *"Scaffold `~/.config/peer-mesh/config.json` from its example template and set my peer port, without writing any raw tokens to disk."* → calls `plugins_configure(action="scaffold")` and `plugins_configure(action="set")` (raw secrets are rejected by default unless explicitly opted in, and all reads redact sensitive keys).
- **Cleanly remove an unused plugin (Write):** *"Uninstall `sonos-bridge` and disable it in `~/.gemini/config/config.json`."* → calls `plugins_uninstall(plugins=["sonos-bridge"])`.

### Local REST API v1, OpenAPI 3.1 & Real-Time SSE

When running with `--http` on `http://127.0.0.1:18437`:
- **Discovery & Live Stream:** `GET /.well-known/agent.json`, `GET /openapi.json` (OpenAPI 3.1.0), `GET /api/v1/health`, `GET /api/v1/status`, `GET /api/v1/plugins`, `GET /api/v1/plugins/{name}`, `GET /api/v1/search?q=...`, `GET /api/v1/validate`, `GET /api/v1/events` (`text/event-stream` SSE).
- **Control (`POST`):** `/api/v1/install`, `/api/v1/uninstall`, `/api/v1/configure`, `/api/v1/tool/{tool_name}`. Write tools (install, uninstall, configure) require `AGY_PLUGINS_TOKEN` over HTTP, even from loopback; without a token they return `403 token_required_for_writes`.

```bash
# Inspect installed vs repo sync status
curl -s http://127.0.0.1:18437/api/v1/status

# Search across all 17 plugins, skills, and 170+ MCP tools
curl -s "http://127.0.0.1:18437/api/v1/search?q=tailscale"

# Dry-run install selected plugins
# (write endpoints need the server's bearer token, even from loopback)
curl -s -X POST http://127.0.0.1:18437/api/v1/install \
  -H "Authorization: Bearer $AGY_PLUGINS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"plugins":["agency-engine","cortex-memory"],"dry_run":true}'

# Subscribe to real-time lifecycle events (SSE)
curl -N http://127.0.0.1:18437/api/v1/events
```

See [mcp/README.md](mcp/README.md) for full client setup, environment variables, Bearer token auth, and guardrails.

---

## Plugin Catalog

### Core Agency & Memory
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/agency-engine/assets/icon.png" width="28" height="28" align="absmiddle" alt="agency-engine" /> &nbsp;[`agency-engine`](plugins/agency-engine/) | Portable | Reusable Routines engine (`/routine`), `/council` multi-agent deliberation, `/evolve` self-improvement, `/bootstrap-stack`, Chief-of-Staff & Red-Team Verifier agents, and `PreToolUse` safety guard. |
| <img src="plugins/cortex-memory/assets/icon.png" width="28" height="28" align="absmiddle" alt="cortex-memory" /> &nbsp;[`cortex-memory`](plugins/cortex-memory/) | Portable | Bicameral persistent memory (`SOUL.md`, `USER.md`, `HEARTBEAT.md` + SQLite FTS5 vault), temporal knowledge graph, Markdown report/audit index, transcript search, Standing Intents, and CRDT peer sync. |
| <img src="plugins/command-deck/assets/icon.png" width="28" height="28" align="absmiddle" alt="command-deck" /> &nbsp;[`command-deck`](plugins/command-deck/) | Portable | Interactive Command Deck & Capability Atlas MCP App to search and launch every installed plugin, skill, MCP tool, subagent, and workflow. |

### Productivity, Life Ops, Privacy & Communications
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/life-os/assets/icon.png" width="28" height="28" align="absmiddle" alt="life-os" /> &nbsp;[`life-os`](plugins/life-os/) | Portable | Real-life command center & interactive dashboard: SQLite FTS5 archive across Gmail/Fastmail/Drive/SMS/Calendar, deadline & obligation tracker, autonomous action runner, inbox cleaner, and bidirectional CRDT peer sync. |
| <img src="plugins/privacy-counsel/assets/icon.png" width="28" height="28" align="absmiddle" alt="privacy-counsel" /> &nbsp;[`privacy-counsel`](plugins/privacy-counsel/) | Portable | Privacy & CCPA/Delete Act operations hub: 145+ broker umbrella registry, compliance tracking, email spam triage, account deletion queues, OSINT diffs, and interactive Privacy Hub UI. |
| <img src="plugins/beeper-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="beeper-bridge" /> &nbsp;[`beeper-bridge`](plugins/beeper-bridge/) | Portable | Unified Beeper Desktop MCP bridge (Matrix, RCS/SMS, WhatsApp, Signal, Telegram, iMessage) with offline FTS5 search, silent draft staging, and optional Tailscale Peer Mesh proxying. |
| <img src="plugins/fastmail-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="fastmail-bridge" /> &nbsp;[`fastmail-bridge`](plugins/fastmail-bridge/) | Portable | RFC 8620/8621 Fastmail JMAP MCP server for instant mailbox search, thread reading, triage, and safe draft creation. |

### Cloud Compute, Bridges, Hardware & Mesh
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/colab-cloud-hub/assets/icon.png" width="28" height="28" align="absmiddle" alt="colab-cloud-hub" /> &nbsp;[`colab-cloud-hub`](plugins/colab-cloud-hub/) | Portable | Live Google Colab & Google Cloud (`gcloud`) Mission Control dashboard: active GPU/CPU runtime tracking, combined Colab Compute Units + GCP credit treasury, remote log tailing, and zero-waste session teardown. |
| <img src="plugins/grokbot-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="grokbot-bridge" /> &nbsp;[`grokbot-bridge`](plugins/grokbot-bridge/) | Portable | Bidirectional Grok Bot <-> Antigravity bridge with authenticated local MCP HTTP daemon (`:18791`), optional Cloudflare Worker failover proxy, webhook triggers, `grokbot://` chat handoff, and interactive Bridge Monitor UI. |
| <img src="plugins/peer-mesh/assets/icon.png" width="28" height="28" align="absmiddle" alt="peer-mesh" /> &nbsp;[`peer-mesh`](plugins/peer-mesh/) | Portable | Authenticated Tailscale HTTPS (`:8443`) + SSH peer bridge and interactive Mesh Monitor UI for coordinating Antigravity sessions across multiple workstations. |
| <img src="plugins/pixel-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="pixel-bridge" /> &nbsp;[`pixel-bridge`](plugins/pixel-bridge/) | Portable | Android / Pixel remote control over USB, Wi-Fi, and Tailscale via ADB, Tasker, Termux, `scrcpy`, and `@mobilenext/mobile-mcp`. |
| <img src="plugins/sonos-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="sonos-bridge" /> &nbsp;[`sonos-bridge`](plugins/sonos-bridge/) | Portable | Zero-cloud local Sonos control over UPnP/SOAP port `1400` (volume, EQ, Night Sound, Speech Enhancement, SPDIF optical routing, Favorites, grouping, and optional CLI enhancers). |
| <img src="plugins/tailscale-admin/assets/icon.png" width="28" height="28" align="absmiddle" alt="tailscale-admin" /> &nbsp;[`tailscale-admin`](plugins/tailscale-admin/) | Portable | Tailscale Control Plane API v2 + local CLI management (devices, MagicDNS, ACLs, auth keys, exit nodes). |

### Native OS Bridges & Safety Guardrails
| Plugin | Platform | Summary |
| :--- | :---: | :--- |
| <img src="plugins/macos-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="macos-bridge" /> &nbsp;[`macos-bridge`](plugins/macos-bridge/) | macOS | Native macOS telemetry, window snapping/moving, notifications, clipboard, Spotlight/file search, screenshots, and Bluetooth A2DP `AudioGuard`. |
| <img src="plugins/macos-control/assets/icon.png" width="28" height="28" align="absmiddle" alt="macos-control" /> &nbsp;[`macos-control`](plugins/macos-control/) | macOS | Zero-hijack macOS computer-use doctrine, runbook (`/macos-control`), and best-effort `PreToolUse` catastrophic circuit breaker. |
| <img src="plugins/windows-bridge/assets/icon.png" width="28" height="28" align="absmiddle" alt="windows-bridge" /> &nbsp;[`windows-bridge`](plugins/windows-bridge/) | Windows 11 | Native Win32 desktop telemetry, multi-monitor window snapping, Toast & non-activating HUD banners, UTF-8 clipboard, file search, screenshots, and CoreAudio `AudioGuard`. |
| <img src="plugins/windows-control/assets/icon.png" width="28" height="28" align="absmiddle" alt="windows-control" /> &nbsp;[`windows-control`](plugins/windows-control/) | Windows 11 | Zero-hijack Windows 11 computer-use doctrine, runbook (`/windows-control`), and best-effort `PreToolUse` catastrophic circuit breaker. |

---

<!-- sovereign-studio:arch:start -->
## Architecture & Signal Flow

<p align="center">
  <img src="docs/assets/architecture.png" alt="Antigravity Plugins Architecture & Signal Flow" width="100%" />
</p>
<!-- sovereign-studio:arch:end -->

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
├── plugins/                             # 17 cross-platform Antigravity plugins (plugin.json, MCP servers, skills, hooks)
├── .github/workflows/ci.yml             # Multi-OS CI (Ubuntu, macOS, Windows): syntax, tests, PII hygiene, MCP self-test
├── .githooks/pre-commit                 # Local secret/PII/DB pre-commit guard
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

# Or install a specific subset
python3 install.py install --plugins agency-engine,cortex-memory,life-os,privacy-counsel
```

On Windows PowerShell:
```powershell
python install.py install --plugins agency-engine,cortex-memory,windows-bridge,windows-control
```

`install.py` automatically resolves your host's `python3` / `node` / `npx` binaries and `$HOME` paths in `mcp_config.json` and `hooks.json`, pins each hook's `${PLUGIN_ROOT}/scripts/...` path to the plugin's absolute install directory (so safety hooks never depend on the host's working directory), copies each plugin into `~/.gemini/config/plugins/<name>`, and enables it in `~/.gemini/config/config.json` (pass `--no-enable` to skip editing `config.json`).

The high-privilege plugins `grokbot-bridge`, `life-os`, `peer-mesh` and `pixel-bridge` (remote agent bridge, SessionStart hooks over personal data, cross-machine mesh, phone control over ADB) are opt-in: a full install copies them but writes them as disabled in `config.json`. Enable one by naming it, for example `python3 install.py install --plugins peer-mesh`. A plugin you already enabled stays enabled on reinstall. The third-party `@mobilenext/mobile-mcp` server is no longer started by `pixel-bridge` by default; see [`plugins/pixel-bridge/README.md`](plugins/pixel-bridge/README.md) to opt in with a pinned version.

Each installed plugin gets a `.agy-install.json` manifest (repo commit, target OS and the SHA-256 of every file written). Reinstalling deletes files the previous manifest lists that the repo no longer ships, so renamed or removed scripts and hooks do not keep running. Files you add to a plugin folder yourself are left alone. For folders installed before manifests existed, `status` lists files the repo does not ship as `-path` drift; check that list, then run `install --prune-extras` once to delete them.

### 4. Check status, uninstall, or start the AI Plugin Manager
```bash
python3 install.py status        # '+' missing, '~' changed, '-' no longer shipped; ORPHAN = retired plugin still installed
python3 install.py uninstall --plugins sonos-bridge
python3 install.py uninstall --plugins pulse-intelligence,shortcut-coach   # retired plugins from v2.0.0

# Verify the MCP server in an isolated temp directory
python3 mcp/antigravity_plugins_mcp.py --self-test

# Launch local Streamable HTTP MCP + REST + OpenAPI + SSE on :18437
python3 mcp/antigravity_plugins_mcp.py --http --port 18437
```

---

## Configuration & Credentials

Every plugin works **local-first** with zero hardcoded accounts, IPs, device serials, or secrets:

1. **Environment variables (recommended default):** Standard env vars (e.g. `FASTMAIL_API_TOKEN`, `BEEPER_ACCESS_TOKEN`, `TAILSCALE_OAUTH_CLIENT_ID`, `GEMINI_API_KEY`, `SONOS_IP`, `PIXEL_ADB_SERIAL`) take highest priority.
2. **Per-plugin config files:** Hardware, mesh, and triage plugins read `~/.config/<plugin>/config.json` (or `config.env` / `rules.json`). Scaffold them safely via `plugins_configure(action="scaffold")` or copy each plugin's `*.example.*` template.
3. **Optional 1Password CLI (`op`) integration:** Plugins that support secret rotation or zero-disk credentials also accept an optional 1Password service account (`OP_SERVICE_ACCOUNT_TOKEN` or `~/.config/op/bot-service-token`) with a configurable vault name (`OP_VAULT`, default `Bot`).

---

## Security Model

- **Zero Secrets or Personal Data in Git:** `.gitignore`, `.githooks/pre-commit`, and multi-OS GitHub Actions CI automatically reject API tokens, private keys, `.db`/`.sqlite` files, `.env` secrets, private `*.ts.net` hostnames, device serials, and hardcoded user home paths. Enable the local pre-commit hook via:
  ```bash
  git config core.hooksPath .githooks
  ```
- **Hardened MCP / REST / SSE Guardrails:** `mcp/antigravity_plugins_mcp.py` binds strictly to `127.0.0.1` by default, blocks browser `Origin:` headers (`403`) against CSRF/DNS-rebinding, enforces `Cache-Control: no-store`, supports constant-time Bearer token auth (`AGY_PLUGINS_TOKEN`) and a master kill switch (`AGY_PLUGINS_MCP_ENABLED`), blocks raw secrets in `plugins_configure` by default, and redacts sensitive fields on read.
- **Best-Effort `PreToolUse` Circuit Breakers:** `agency-engine`, `beeper-bridge`, `macos-control`, and `windows-control` share one rules engine that blocks catastrophic filesystem/disk commands and asks before credential dumps, shutdowns, edits to the guards or `~/.gemini/config`, and exec-capable MCP tools. They fail closed but are regex guardrails, not a sandbox: keep the host's permission checks on (see [docs/HOOKS.md](docs/HOOKS.md)).
- **Multi-OS CI:** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) validates Python, Node.js, JSON, Shell, and PowerShell syntax, runs unit tests and `mcp/antigravity_plugins_mcp.py --self-test`, checks PII/secret hygiene, and smoke-tests `install.py` across `ubuntu-latest`, `macos-latest`, and `windows-latest`.

---

## AI Authorship & Provenance

This project — including its native platform implementations, embedded & stdio MCP/REST/OpenAPI/SSE server, CLI tooling, test suites, CI workflows, and documentation — was generated and built by **Gemini 4 Neon (Extra High / XHigh reasoning effort)** in **Google Antigravity**, under the direction, testing, and architectural review of Mischa.

---

## Documentation

- [mcp/README.md](mcp/README.md) — MCP stdio & Streamable HTTP setup, 8 tools, 3 resources, 3 prompts, REST/SSE API, and guardrails.
- [llms.txt](llms.txt) — Concise machine-readable discovery index for LLMs and autonomous coding agents.
- [AGENTS.md](AGENTS.md) — Coding-agent orientation and workspace invariants.
- [skills/antigravity-plugins/SKILL.md](skills/antigravity-plugins/SKILL.md) — Drop-in portable AI agent skill.
- [SECURITY.md](SECURITY.md) — Security architecture and private vulnerability reporting.
- [CONTRIBUTING.md](CONTRIBUTING.md) — Plugin conventions and PR checklist.
- [LICENSE](LICENSE) — MIT License.

---

## License

MIT License — Copyright (c) 2026 Mischa (`mischa-thisness`). See [LICENSE](LICENSE).
