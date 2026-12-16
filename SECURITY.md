# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability, credential-handling bug, or accidental secret/PII leak in `antigravity-plugins`, please report it privately rather than opening a public issue:

- **GitHub Security Advisories:** Use the repository's **Security -> Advisories -> Report a vulnerability** flow (preferred).
- **Direct Contact:** Reach out via GitHub (`@mischa-thisness`) with reproduction steps, affected plugin name, and impact.

## Security Architecture & Guarantees

1. **Zero Secrets in Repository:**
   - No API keys, OAuth tokens, private keys, cookies, or runtime SQLite databases are ever committed.
   - `.gitignore`, `.githooks/pre-commit`, and GitHub Actions CI automatically reject secret patterns, private keys, `.env` files, and hardcoded user paths or private Tailscale domains.
2. **Zero-Secret Configuration Model:**
   - Plugins read credentials from environment variables first, optional owner-only (`0600`) local config files under `~/.config/<plugin>/`, or optional in-memory 1Password CLI (`op read`) lookups without writing secrets to disk.
3. **Deterministic `PreToolUse` Guardrails:**
   - `cortex`, `beeper-bridge`, `macos-bridge`, and `windows-bridge` ship `PreToolUse` hooks that deterministically deny catastrophic root/home wipes, destructive disk commands, and unsafe mutations.
4. **Zero-Hijack Computer Use:**
   - OS bridges (`macos-bridge`, `windows-bridge`) and their consolidated control skills (`/macos-control`, `/windows-control`) prioritize non-invasive API/CLI/AX/Win32 operations over seizing live pointer or keyboard focus.
5. **Loopback & Tailnet-Only Daemons:**
   - Local HTTP bridges (`mcp/antigravity_plugins_mcp.py` on `:18437`, `homelab` Peer Mesh on `:8443`, `grokbot-bridge` on `:18791`) bind to `127.0.0.1` by default and require constant-time Bearer token authentication when exposed remotely or over Tailscale Serve/Funnel.
   - `mcp/antigravity_plugins_mcp.py` additionally rejects browser `Origin:` headers (`403`), enforces `Cache-Control: no-store`, supports a master kill switch (`AGY_PLUGINS_MCP_ENABLED=false`), rejects raw secret values in `plugins_configure` unless explicitly overridden, and redacts sensitive fields on read.
