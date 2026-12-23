# Antigravity Plugins — Workspace Context

Read `README.md`, `CHANGELOG.md`, `mcp/README.md`, and `CONTRIBUTING.md` for architecture, plugin standards, and setup details.

## Quick Orientation
- **Public Repo (MIT):** `https://github.com/mischa-thisness/antigravity-plugins` (Live Schema Atlas: `https://mischa-thisness.github.io/antigravity-plugins/`; built collaboratively by **M-Gemini** — Mischa + Gemini via Google Antigravity)
- **Plugin Catalog (`plugins/`, 14 consolidated plugins · 16 MCP servers [15 plugin + 1 Manager] · 278 MCP tools [270 plugin + 8 Manager] · 33 plugin skills · 2 persistent subagents · 8 1-word SEP-1865 MCP Apps · 8 hook groups):**
  - **Portable (11):** `bitflux` (`Bitflux v2.3.0`), `command-deck` (`Command v2.3.0`), `cortex` (`Cortex v2.6.0`), `council` (`Council v2.1.0`), `deep-research` (`Research`), `fastmail-bridge`, `grokbot-bridge` (`Bridge v2.3.0`), `homelab` (`Homelab v2.10.0`), `life-os` (`Life v3.0.0`), `pixel-bridge` (`v2.0.0`), `sonos-bridge`.
  - **macOS Native (1):** `macos-bridge` *(includes macOS computer-use runbook & `PreToolUse` catastrophic circuit breaker)*.
  - **Windows 11 Native (1):** `windows-bridge` *(includes Windows 11 computer-use runbook & `PreToolUse` catastrophic circuit breaker)*.
  - **Linux / Omarchy Native (1):** `omarchy-bridge` *(dual-arch `x86_64`/`aarch64` Wayland & Hyprland telemetry, PipeWire `AudioGuard`, `grim`, `wl-clipboard` & `PreToolUse` catastrophic circuit breaker)*.
- **Cross-Platform Installer (`install.py`):** Lists, installs, checks SHA-256 sync status, and uninstalls plugins into `~/.gemini/config/plugins`, rewriting `mcp_config.json` and `hooks.json` with host-resolved `python3`/`node`/`npx` and `$HOME` paths while preserving canonical placeholders in Git.
- **AI-Native Plugin Manager (`mcp/antigravity_plugins_mcp.py`, `mcp/README.md`, `skills/antigravity-plugins/SKILL.md`, `llms.txt`):**
  - Zero-dependency Python 3.9+ stdlib MCP server supporting stdio (default) and Streamable HTTP (`--http --port 18437`) + REST API v1 (`/api/v1/*`) + OpenAPI 3.1 (`/openapi.json`) + Agent Discovery (`/.well-known/agent.json`) + Live SSE (`/api/v1/events`).
  - Exposes 8 tools (`plugins_list`, `plugins_search`, `plugins_inspect`, `plugins_status`, `plugins_validate`, `plugins_install`, `plugins_uninstall`, `plugins_configure`), 3 resources (`agy-plugins://catalog`, `agy-plugins://status`, `agy-plugins://health`), and 3 prompts (`recommend-plugins`, `install-workstation-suite`, `audit-plugin-hygiene`).
- **Hygiene & Zero-PII Rules:**
  - Never commit API keys, tokens, private keys, runtime SQLite DBs, personal emails, private `*.ts.net` domains, device serials, RINCON UDNs, LAN/Tailscale personal IPs, or hardcoded user home directories (`/Users/<user>/` or `C:\Users\<user>\`).
  - Keep `mcp_config.json` and `hooks.json` strictly portable (`python3`, `node`, `npx`, `${PLUGIN_ROOT}`, `${HOME}`).
  - All user-specific runtime configs live outside the repo under `~/.config/<plugin>/` or `~/.gemini/cortex/`, scaffolded from `*.example.*` templates.
- **Verification Commands:**
  - `python3 install.py list`
  - `python3 mcp/antigravity_plugins_mcp.py --self-test` *(isolated temp home; never mutates live `~/.gemini/config/`)*
  - `python3 -m unittest discover -s plugins/bitflux/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/command-deck/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/cortex/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/council/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/deep-research/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/grokbot-bridge/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/homelab/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/omarchy-bridge/tests -p "test_*.py" -v`
  - Multi-OS GitHub Actions workflow: `.github/workflows/ci.yml` (`ubuntu-latest`, `macos-latest`, `windows-latest`) and local `.githooks/pre-commit`.
