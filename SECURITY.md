# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability, credential-handling bug, or accidental secret/PII leak in `antigravity-plugins`, please report it privately rather than opening a public issue:

- **GitHub Security Advisories:** Use the repository's **Security -> Advisories -> Report a vulnerability** flow (preferred).
- **Direct Contact:** Reach out via GitHub (`@mischa-thisness`) with reproduction steps, affected plugin name, and impact.

## Security Architecture & Guarantees

1. **Zero Secrets in Repository:**
   - No API keys, OAuth tokens, private keys, cookies, or runtime SQLite databases are ever committed.
   - `.gitignore`, `.githooks/pre-commit`, and GitHub Actions CI automatically reject secret patterns, private keys, `.env` files, and hardcoded user paths or private Tailscale domains.
2. **Local-First Credential Model:**
   - Plugins read credentials from environment variables first, optional owner-only (`0600`) local config files under `~/.config/<plugin>/`, or optional in-memory 1Password CLI (`op read`) lookups without writing secrets to disk.
   - Tools that save a token to 1Password (`beeper_configure_token`, `fastmail_configure_token`) pipe the item JSON to `op item edit` / `op item create -` on stdin, so the secret never appears on a command line or in process listings (`shared/op_item.mjs`; needs 1Password CLI 2.x with piped-template support).
   - The headless 1Password service-account token is read from `OP_SERVICE_ACCOUNT_TOKEN` or the plaintext file `~/.config/op/bot-service-token` (keep it mode `0600`; any process running as you can read it). Scope that service account to a vault holding only the credentials these plugins need.
3. **Best-Effort `PreToolUse` Guardrails (not a sandbox):**
   - `agency-engine`, `beeper-bridge`, `macos-control`, and `windows-control` ship `PreToolUse` hooks that deny catastrophic root/home wipes and destructive disk commands, and ask for confirmation before credential dumps, shutdowns, changes to the guards or to `~/.gemini/config`, and exec-capable MCP tools (`peer_exec`, `peer_write_file`, `pixel_adb_shell`, `pixel_termux_exec`, mutating `ts_*` tools, `life_agent_run`, `plugins_uninstall`) and tools that can send data off the machine (Beeper file attachments, `pixel_sms_send`, `pixel_file_transfer` over Taildrop/LocalSend, `grokbot_configure_webhook`).
   - They are regex and parsing guardrails: they unwrap common shell tricks (`\rm`, `command rm`, `bash -c`, `powershell -Command`/`-EncodedCommand`, `cmd /c`, pipes into `sh` or `xargs`), but an obfuscated or novel command can still get through. Do not rely on them as a reason to run agents with permission checks skipped.
   - They fail closed: a payload a guard cannot read, a missing rules file or an internal error is answered with `deny`. See [docs/HOOKS.md](docs/HOOKS.md).
4. **Zero-Hijack Computer Use:**
   - OS bridges (`macos-bridge`, `windows-bridge`) and control runbooks (`macos-control`, `windows-control`) prioritize non-invasive API/CLI/AX/Win32 operations over seizing live pointer or keyboard focus.
5. **Loopback & Tailnet-Only Daemons:**
   - Local HTTP bridges (`mcp/antigravity_plugins_mcp.py` on `:18437`, `peer-mesh`, `grokbot-bridge`) bind to `127.0.0.1` by default and require constant-time Bearer token authentication when exposed remotely or over Tailscale Serve/Funnel.
   - `mcp/antigravity_plugins_mcp.py` additionally rejects browser `Origin:` headers (`403`), enforces `Cache-Control: no-store`, supports a master kill switch (`AGY_PLUGINS_MCP_ENABLED=false`), refuses install/uninstall/configure over HTTP unless a bearer token is configured (even from loopback), confines tool-supplied `target_dir` values to the plugins directory unless the operator opts out (`--allow-any-target-dir`), rejects raw secret values in `plugins_configure` unless explicitly overridden, and redacts sensitive fields on read.
6. **Owner-Only Personal Data at Rest (macOS/Linux):**
   - The SQLite stores (`cortex.db`, `life_os.db`, `privacy_cases.db`, `jobs.db`, `activity.db`), agent and daemon logs, the peer inbox, bearer tokens, webhook config and the Cortex / Life OS sync staging files are created mode `0600` inside `0700` directories (`~/.gemini/cortex`, `~/.config/antigravity-bridge`, `~/.config/antigravity-mesh`), whatever the process umask. Files and directories left wider by older versions are narrowed the next time a plugin opens them; parent directories such as `~/.config` or `~/.gemini` are not touched. Tokens are created with the narrow mode from the start (no write-then-`chmod` window).
   - New files a peer writes through the mesh daemon's `/v1/file/write` are `0600` too (or `0755` when the caller asks for an executable); an existing file keeps its mode.
   - Research reports mirrored into `~/Documents/Antigravity-Reports` are copied with the same `0600` mode, but that folder is often synced to a cloud drive. Point `ANTIGRAVITY_REPORTS_DIR` somewhere unsynced if that matters to you.
   - What each plugin collects, replicates and sends off the machine, and the switches that limit it, is listed in [docs/DATA-FLOWS.md](docs/DATA-FLOWS.md).
   - The shared helper is `shared/private_files.py`, vendored into each plugin that stores personal data. On Windows the profile ACLs already restrict these paths and modes are left alone.
