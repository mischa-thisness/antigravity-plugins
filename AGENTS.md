# Antigravity Plugins — Workspace Context

Read `README.md`, `mcp/README.md`, and `CONTRIBUTING.md` for architecture, plugin standards, and setup details.

## Quick Orientation
- **Public Repo (MIT):** `https://github.com/mischa-thisness/antigravity-plugins`
- **Plugin Catalog (`plugins/`, 17 plugins total):**
  - **Portable (13 — macOS / Windows 11 / Linux):** `agency-engine`, `beeper-bridge`, `colab-cloud-hub`, `command-deck`, `cortex-memory`, `fastmail-bridge`, `grokbot-bridge`, `life-os`, `peer-mesh`, `pixel-bridge`, `privacy-counsel`, `sonos-bridge`, `tailscale-admin`.
  - **macOS Native (2):** `macos-bridge`, `macos-control`.
  - **Windows 11 Native (2):** `windows-bridge`, `windows-control`.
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
  - `python3 -m unittest discover -s tests -p "test_*.py" -v` *(guard-hook corpus, installer golden files, manager, MCP conformance)*
  - `node --test "tests/js/*.test.mjs"`
  - `python3 -m unittest discover -s plugins/grokbot-bridge/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/life-os/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/cortex-memory/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/peer-mesh/tests -p "test_*.py" -v`
  - `python3 -m unittest discover -s plugins/colab-cloud-hub/tests -p "test_*.py" -v`
  - Multi-OS GitHub Actions workflow: `.github/workflows/ci.yml` (`ubuntu-latest`, `macos-latest`, `windows-latest`) and local `.githooks/pre-commit`.
