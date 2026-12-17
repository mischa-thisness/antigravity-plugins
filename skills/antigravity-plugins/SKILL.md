---
name: antigravity-plugins
description: Discover, search, inspect, validate, install, uninstall, and safely configure the 13 consolidated cross-platform Google Antigravity plugins (16 MCP servers, 270 MCP tools, 31 plugin skills, 2 persistent specialist subagents, 8 1-word MCP Apps, 6 hook groups) via MCP (stdio or Streamable HTTP :18437/mcp), REST/SSE, or install.py.
---

# Antigravity Plugins — Portable AI Agent Skill

Use this skill whenever the user wants to browse, search, audit, install, update, uninstall, or configure any of the 13 Google Antigravity plugins in `antigravity-plugins`.

## Preferred Control Ladder

1. **MCP First (Fastest & Richest):**
   - **Stdio (zero background process):** `python3 mcp/antigravity_plugins_mcp.py`
   - **Streamable HTTP (`--http`):** `http://127.0.0.1:18437/mcp`
   - Start with `plugins_list(platform="auto")` or `plugins_status()` to see OS compatibility and current sync state.
2. **Local REST API / SSE (Non-MCP Agents):**
   - Inspect schema via `GET http://127.0.0.1:18437/openapi.json` and `GET http://127.0.0.1:18437/.well-known/agent.json`.
   - Query `GET /api/v1/plugins`, `GET /api/v1/search?q=...`, `GET /api/v1/status`, `GET /api/v1/validate`, or stream updates via `GET /api/v1/events`.
   - Invoke any tool via `POST /api/v1/tool/<tool_name>`.
3. **CLI Fallback (`install.py`):**
   - `python3 install.py list`
   - `python3 install.py status`
   - `python3 install.py install --dry-run` / `python3 install.py install --plugins <a,b>`
   - `python3 install.py uninstall --plugins <a,b>`

## High-Signal Tool Selection

- **Discover plugins for a goal:** `plugins_search(query="...")` followed by `plugins_inspect(plugin="...", include_readme=true)`
- **Audit workspace sync:** `plugins_status(platform="auto")`
- **Verify repo / PR hygiene:** `plugins_validate()` (checks JSON/MIT manifests, portability, Python & Node syntax, and zero-PII/secret leaks)
- **Safe installation:** Always preview first with `plugins_install(plugins=[...], dry_run=true)` before running `dry_run=false`
- **Safe configuration:** Call `plugins_configure(plugin="...", action="inspect")` first, then `action="scaffold"` or `action="update"` with non-secret settings

## Safety Guardrails

- **Preview Before Mutating:** Prefer `dry_run: true` before installing or uninstalling plugins in live `~/.gemini/config/plugins`.
- **Never Write Raw Secrets Without Confirmation:** `plugins_configure` automatically rejects secret/token keys and values (`secret_value_blocked`). Direct users to environment variables or 1Password CLI (`op://...`) and never pass `allow_secrets: true` unless the user explicitly confirmed writing to a `0600` local file.
- **No Secret Leakage:** All config reads automatically redact sensitive values to `***REDACTED***`; never print or commit raw credentials, tokens, or personal hostnames.
- **Isolated Self-Test:** Verify server health anytime via `python3 mcp/antigravity_plugins_mcp.py --self-test` (runs in a temporary directory and never mutates `~/.gemini/config/`).
