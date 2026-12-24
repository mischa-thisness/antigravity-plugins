# MCP & AI Agent Integration (`antigravity-plugins` v1.1.0)

`antigravity-plugins` ships with a **first-class, zero-dependency AI-agent management server** (`mcp/antigravity_plugins_mcp.py`, pure Python 3.9+ stdlib) that makes the entire 13-plugin suite (**15** plugin MCP servers + **1** Manager = **16** total, **270** plugin tools + **8** manager tools = **278** tools total, **33** plugin skills, **2** persistent specialist subagents, **8** 1-word interactive SEP-1865 MCP Apps, and **8** hook groups) searchable, inspectable, auditable, installable, and configurable by any MCP or HTTP agent across **macOS**, **Windows 11**, and **Linux**.

- **Stdio MCP (Default, Zero Dependencies):** `python3 mcp/antigravity_plugins_mcp.py`
- **Streamable HTTP MCP (`--http`):** `POST http://127.0.0.1:18437/mcp`
- **Local REST API v1 + OpenAPI 3.1:** `GET http://127.0.0.1:18437/openapi.json` & `/api/v1/*`
- **Live Server-Sent Events (SSE):** `GET http://127.0.0.1:18437/api/v1/events`
- **Agent Discovery Manifest:** `GET http://127.0.0.1:18437/.well-known/agent.json`

Supports MCP JSON-RPC 2.0 protocol versions **`2024-11-05`** through **`2026-01-26`**, tool annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), `structuredContent`, `resources/list` + `resources/read`, `prompts/list` + `prompts/get`, `ping`, and `notifications/initialized`.

---

## 1-Step Client Setup

### Option A — Stdio MCP (Recommended: Zero Background Process)

Works with **Claude Desktop, Claude Code, Antigravity, Cursor, Codex, and Windsurf** with zero pip installs:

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

*(On Windows, use `"command": "python"` if `python3` is not on `PATH`. If `AGY_PLUGINS_URL` is set in the environment, stdio mode automatically proxies to the live HTTP server and falls back locally if offline.)*

### Option B — Streamable HTTP MCP (`--http --port 18437`)

Start the local HTTP MCP + REST + SSE server:

```bash
python3 mcp/antigravity_plugins_mcp.py --http --port 18437
```

Connect **Antigravity, Cursor, Claude Code, Codex, Windsurf, or OpenAI Agents SDK**:

```json
{
  "mcpServers": {
    "antigravity-plugins": {
      "url": "http://127.0.0.1:18437/mcp"
    }
  }
}
```

**VS Code (`.vscode/mcp.json`):**

```json
{
  "servers": {
    "antigravity-plugins": {
      "type": "http",
      "url": "http://127.0.0.1:18437/mcp"
    }
  }
}
```

**CLI Config Generator:**

```bash
python3 mcp/antigravity_plugins_mcp.py --print-config stdio
python3 mcp/antigravity_plugins_mcp.py --print-config http
python3 mcp/antigravity_plugins_mcp.py --print-config vscode
python3 mcp/antigravity_plugins_mcp.py --print-config claude
python3 mcp/antigravity_plugins_mcp.py --print-config cursor
python3 mcp/antigravity_plugins_mcp.py --print-config antigravity
python3 mcp/antigravity_plugins_mcp.py --print-config codex
```

---

## MCP Capabilities

### 8 Tools (Read + Write with MCP Annotations & Structured Outputs)

| Tool | Read-Only | Destructive | What It Controls |
| :--- | :---: | :---: | :--- |
| `plugins_list` | Yes | No | List all 13 plugins with OS compatibility, MCP server/tool/skill/agent/hook counts, and live install/sync status |
| `plugins_search` | Yes | No | Ranked full-text search across plugin manifests, READMEs, skills, rules, subagents, MCP configs, and tool schemas |
| `plugins_inspect` | Yes | No | Full manifest, install/sync state, MCP servers & tool lists, skills, agents, rules, hooks, env vars, and redacted configs |
| `plugins_status` | Yes | No | SHA-256 sync check comparing repo plugins (post OS normalization) against `~/.gemini/config/plugins` & `config.json`; reports stale files no longer shipped (`-path`) and orphaned retired/off-catalog plugin folders |
| `plugins_validate` | Yes | No | Validate JSON/MIT manifests, portability, Python syntax, Node.js syntax, and PII/secret hygiene for 1 or all plugins |
| `plugins_install` | No | No | Install & enable selected or OS-compatible plugins with automatic `$HOME`/`python3`/`node`/`npx` path resolution, writes a `.agy-install.json` manifest and prunes files a previous install wrote that are no longer shipped (`dry_run`, `prune_extras` supported) |
| `plugins_uninstall` | No | Yes | Remove installed plugins (files you added or changed stay unless `purge`) and disable them in `~/.gemini/config/config.json` (`dry_run` supported); also accepts retired plugins and orphan folders reported by `plugins_status` |
| `plugins_configure` | No | No | Inspect (secrets redacted), scaffold from `*.example.*`, or merge non-secret settings into a plugin's config (blocks raw secrets unless `allow_secrets=true`) |

### 3 Live Resources (`resources/read`)

- `agy-plugins://catalog` — Complete 13-plugin catalog JSON (platforms, manifests, counts, install state)
- `agy-plugins://status` — Live installed vs repository sync status and enabled state
- `agy-plugins://health` — Host OS, resolved `python`/`node`/`npx` binaries, repo paths, and active security guardrails *(secrets redacted)*

### 3 Built-In Prompts (`prompts/get`)

- `recommend-plugins` (`use_case`) — Recommend the ideal plugin subset for the user's OS and workflow goal
- `install-workstation-suite` (`platform`) — Preview (`dry_run`), install OS-compatible plugins, verify sync, and scaffold configs
- `audit-plugin-hygiene` (`plugin`) — Audit JSON manifests, syntax, portability, and zero-PII/secret hygiene across one or all plugins

---

## Local REST API v1, OpenAPI 3.1 & Live SSE

When running with `--http` (default `http://127.0.0.1:18437`), every capability is also available over standard HTTP JSON & SSE:

- **Discovery & Live Stream:**
  - `GET /.well-known/agent.json` — Agent Discovery Manifest
  - `GET /openapi.json` — OpenAPI 3.1.0 specification
  - `GET /api/v1/health` — Server & host binary health
  - `GET /api/v1/status` — Installed vs repo sync status
  - `GET /api/v1/plugins` — Full 13-plugin catalog (`?platform=`, `?category=`, `?installed_only=true`)
  - `GET /api/v1/plugins/{name}` — Detailed plugin inspection (`?include_readme=true`)
  - `GET /api/v1/search?q=<query>&scope=all&limit=15` — Full-text ranked search
  - `GET /api/v1/validate?plugins=a,b` — Schema, syntax, portability, and PII/secret audit
  - `GET /api/v1/events` — Real-time Server-Sent Events (`text/event-stream`) emitting `connected`, `snapshot`, `plugins_installed`, `plugins_uninstalled`, and `plugin_configured`
- **Mutations (`POST`):**
  - `POST /api/v1/install`
  - `POST /api/v1/uninstall`
  - `POST /api/v1/configure`
  - `POST /api/v1/tool/{tool_name}`

```bash
# Inspect sync status
curl -s http://127.0.0.1:18437/api/v1/status

# Search plugins & tools
curl -s "http://127.0.0.1:18437/api/v1/search?q=sonos"

# Dry-run install a subset of plugins
curl -s -X POST http://127.0.0.1:18437/api/v1/install \
  -H "Content-Type: application/json" \
  -d '{"plugins":["homelab","cortex"],"dry_run":true}'

# Subscribe to real-time SSE lifecycle events
curl -N http://127.0.0.1:18437/api/v1/events
```

---

## Environment Variables & Guardrails

| Variable / Setting | Default | Purpose |
| :--- | :--- | :--- |
| `AGY_PLUGINS_MCP_HOST` | `127.0.0.1` | HTTP bind address (loopback-only by default) |
| `AGY_PLUGINS_MCP_PORT` | `18437` | HTTP listen port |
| `AGY_PLUGINS_TOKEN` | *(empty)* | Optional Bearer token (constant-time `hmac.compare_digest` check via `Authorization: Bearer <token>`). Also reads `agent_remote_token` in `~/.config/antigravity-plugins/config.json`. |
| `AGY_PLUGINS_MCP_ENABLED` | `true` | Master kill switch (`false` returns `503 agent_mcp_disabled`). Also reads `agent_mcp_enabled` in `~/.config/antigravity-plugins/config.json`. |
| `AGY_PLUGINS_URL` | *(empty)* | Optional live HTTP server URL for stdio-to-HTTP proxying (falls back to direct local execution if unreachable) |
| `AGY_PLUGINS_HOME` | `$HOME` | Optional isolated home directory override (used by `--self-test` and sandboxed CI runs) |

### Security Guarantees

- **Loopback-Only Default & DNS-Rebinding Defense:** Binds to `127.0.0.1` by default, blocks non-loopback requests unless `AGY_PLUGINS_TOKEN` is configured, and rejects suspicious `Host:` headers in loopback mode.
- **Browser CSRF Protection:** Every HTTP endpoint rejects any request carrying a browser `Origin:` header (`403 browser_origin_forbidden`) and sends `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- **Secret Blocking & Automatic Redaction:** `plugins_configure` rejects raw secret keys/tokens by default (`secret_value_blocked`) unless the caller passes `allow_secrets: true` after explicit user confirmation, and automatically redacts secret fields (`***REDACTED***`) in all inspection/read responses.
- **Zero-Mutation Self-Test:** Run `python3 mcp/antigravity_plugins_mcp.py --self-test` at any time — it executes all 31+ stdio, tool, guardrail, HTTP, OpenAPI, CSRF, auth, kill-switch, and SSE checks inside an isolated temporary directory without touching your live `~/.gemini/config/`.
