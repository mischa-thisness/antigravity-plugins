# MCP & AI Agent Integration (`antigravity-plugins` v1.0.0)

`antigravity-plugins` ships with a **first-class, zero-dependency AI-agent management server** (`mcp/antigravity_plugins_mcp.py`, pure Python 3.9+ stdlib) that makes the entire 17-plugin suite searchable, inspectable, auditable, installable, and configurable by any MCP or HTTP agent across **macOS**, **Windows 11**, and **Linux**.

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
| `plugins_list` | Yes | No | List all 17 plugins with OS compatibility, MCP server/tool/skill/agent/hook counts, and live install/sync status |
| `plugins_search` | Yes | No | Ranked full-text search across plugin manifests, READMEs, skills, rules, subagents, MCP configs, and tool schemas |
| `plugins_inspect` | Yes | No | Full manifest, install/sync state, MCP servers & tool lists, skills, agents, rules, hooks, env vars, and redacted configs |
| `plugins_status` | Yes | No | SHA-256 sync check comparing repo plugins (post OS normalization) against `~/.gemini/config/plugins` & `config.json`; reports stale files no longer shipped (`-path`) and orphaned retired/off-catalog plugin folders |
| `plugins_validate` | Yes | No | Validate JSON/MIT manifests, portability, Python syntax, Node.js syntax, and PII/secret hygiene for 1 or all plugins |
| `plugins_install` | No | No | Install & enable selected or OS-compatible plugins with automatic `$HOME`/`python3`/`node`/`npx` path resolution, writes a `.agy-install.json` manifest and prunes files a previous install wrote that are no longer shipped (`dry_run`, `prune_extras` supported); a full install leaves the high-privilege plugins `grokbot-bridge`, `life-os`, `peer-mesh`, `pixel-bridge` disabled unless named or already enabled |
| `plugins_uninstall` | No | Yes | Cleanly remove installed plugin folders and disable them in `~/.gemini/config/config.json` (`dry_run` supported); also accepts the retired `pulse-intelligence` / `shortcut-coach` and orphan folders reported by `plugins_status` |
| `plugins_configure` | No | No | Inspect (secrets redacted), scaffold from `*.example.*`, or merge non-secret settings into a plugin's config (blocks raw secrets and token-bearing endpoints unless `AGY_PLUGINS_ALLOW_SECRET_WRITES=1` and `allow_secrets=true`) |

### 3 Live Resources (`resources/read`)

- `agy-plugins://catalog` — Complete 17-plugin catalog JSON (platforms, manifests, counts, install state)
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
  - `GET /api/v1/plugins` — Full 17-plugin catalog (`?platform=`, `?category=`, `?installed_only=true`)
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
# (write endpoints need the server's bearer token, even from loopback)
curl -s -X POST http://127.0.0.1:18437/api/v1/install \
  -H "Authorization: Bearer $AGY_PLUGINS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"plugins":["agency-engine","cortex-memory"],"dry_run":true}'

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
| `AGY_PLUGINS_ALLOW_ANY_TARGET_DIR` | *(unset)* | Set to `1` (or start the manager with `--allow-any-target-dir`) to let tool callers pass a `target_dir` outside `~/.gemini/config/plugins` and `AGY_PLUGINS_TARGET_DIR`. Leave unset for agent use. |
| `AGY_PLUGINS_TARGET_DIR` | *(unset)* | Operator-chosen plugins directory; used as the default and also allowed as a `target_dir` root. |
| `AGY_PLUGINS_ALLOW_SECRET_WRITES` | *(unset)* | Set to `1` to let `plugins_configure` honour `allow_secrets: true` (raw secrets and token-bearing endpoint fields). Leave unset for agent use. |
| `AGY_PLUGINS_HOME` | `$HOME` | Optional isolated home directory override (used by `--self-test` and sandboxed CI runs) |

### Security Guarantees

- **Loopback-Only Default & DNS-Rebinding Defense:** Binds to `127.0.0.1` by default, blocks non-loopback requests unless `AGY_PLUGINS_TOKEN` is configured, and rejects suspicious `Host:` headers in loopback mode.
- **Writes Require a Token over HTTP:** `plugins_install`, `plugins_uninstall` and `plugins_configure` (via `/mcp`, `/api/v1/install|uninstall|configure` or `/api/v1/tool/...`) are refused with `403 token_required_for_writes` unless `AGY_PLUGINS_TOKEN` (or `agent_remote_token`) is configured and sent as `Authorization: Bearer <token>`, even from loopback. Read-only tools keep working without a token, and the stdio transport is unaffected. **Upgrading:** if you drive writes over `--http` (or through `AGY_PLUGINS_URL` proxying), set the same `AGY_PLUGINS_TOKEN` for the server and the client.
- **Confined `target_dir`:** `plugins_install`, `plugins_uninstall` and `plugins_status` accept a `target_dir` only inside `~/.gemini/config/plugins` (or `AGY_PLUGINS_TARGET_DIR`); anything else returns `target_dir_not_allowed` unless the operator started the manager with `--allow-any-target-dir` / `AGY_PLUGINS_ALLOW_ANY_TARGET_DIR=1`. `install.py --target-dir` is a human-run CLI and is not restricted.
- **Browser CSRF Protection:** Every HTTP endpoint rejects any request carrying a browser `Origin:` header (`403 browser_origin_forbidden`) and sends `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- **Secret Blocking & Automatic Redaction:** `plugins_configure` rejects raw secret keys/tokens (`secret_value_blocked`) and automatically redacts secret fields (`***REDACTED***`) in all inspection/read responses. For the `peer-mesh`, `grokbot-bridge` and `pixel-bridge` configs, whose URLs and addresses receive a bearer token, it also rejects any endpoint field (`url`, `*_url`, `tailscale_ip`, `lan_ip`, `ssh`, ...) with `endpoint_change_blocked`; edit those files by hand. `allow_secrets: true` is honoured only when the person running the manager set `AGY_PLUGINS_ALLOW_SECRET_WRITES=1`, so a model cannot lift either guard by itself.
- **Zero-Mutation Self-Test:** Run `python3 mcp/antigravity_plugins_mcp.py --self-test` at any time — it runs the manager's unit tests in [`tests/test_manager.py`](../tests/test_manager.py) (stdio protocol, tools, guardrails, HTTP, OpenAPI, CSRF, Host-header, loopback, auth, kill-switch and SSE checks), each inside its own temporary home, without touching your live `~/.gemini/config/`. The same tests run with `python3 -m unittest discover -s tests` and can be selected individually.
