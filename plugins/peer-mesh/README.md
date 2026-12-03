<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Peer Mesh icon" /></td>
  <td><strong>Peer Mesh</strong> &nbsp;·&nbsp; <code>Multi-Machine</code><br/><sub>Tailscale HTTPS :8443 desktop-session peer bridge & live monitor</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Peer Mesh Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Antigravity Peer Mesh & Live Monitor (`peer-mesh` v2.2.0)

Symmetric Tailscale-only HTTPS + SSH agent-to-agent bridge and real-time observability suite across macOS, Windows, and Linux workstations — plus optional **Android Mobile Edge Peers** (`os: "android"` in `peers.json`).

## Configuration
1. Copy [`peers.example.json`](peers.example.json) to `~/.config/antigravity-mesh/peers.json` and update `self` and each peer's Tailscale URL, OS, user, and optional overrides (`python`, `node`, `npx`, `plugins_dir`, `cortex_dir`, `projects`). Tools, `mesh-watch` and the Grok Bot bridge address peers by their exact name (case-insensitive); a partial name such as `mac` for `mac-mini` is refused with the list of candidates rather than guessed. Optionally add an Android peer with `"os": "android"` to enable the Mobile Edge Peer card.
2. Generate the shared bearer token once with `python scripts/peer_daemon.py --init-token` (writes 43 random characters to `~/.config/antigravity-mesh/token`, mode `0600` on macOS/Linux) and copy that file to every peer, or set `PEER_MESH_TOKEN` in the environment. The daemon refuses to start, and answers `503` on every `/v1/*` endpoint, when the token is missing, empty or shorter than 32 characters; replace a weak token with `--init-token --force` and redistribute it.
3. Recommended: replace the shared token with per-machine keys and scopes (below), so one compromised machine or plugin no longer unlocks every peer.

## Per-machine keys and scopes
The shared token is a master key: whoever holds it can run commands, read and write any file, enable plugins and launch permission-skipped agents on every peer. Each machine can instead hold its own **client key** (`~/.config/antigravity-mesh/client_key`, or `PEER_MESH_KEY`), and each daemon decides in `~/.config/antigravity-mesh/access.json` what every key may do there. `access.json` stores only SHA-256 fingerprints, never keys, and is re-read on change (no restart needed). All mesh clients (Peer Mesh MCP, `mesh-watch`, Life OS, Cortex, Colab Cloud Hub, Grok Bot bridge, Beeper proxy) send the client key when it exists and the shared token otherwise.

| Scope | Allows |
|---|---|
| `read` | every `GET /v1/*` (status, plugins, activity, SSE events, inbox list, settings, telemetry) |
| `inbox` | `POST /v1/inbox/post` |
| `control` | `POST /v1/settings` (HUD mode) and `POST /v1/activity/cancel` |
| `exec` | `POST /v1/exec` |
| `file.read` / `file.write` | `POST /v1/file/read` / `POST /v1/file/write` |
| `plugins` | `POST /v1/plugins/enable` |
| `agy` | `POST /v1/agy` with `"skip_permissions": false` (permission-checked runs; an `env` override also needs `exec`, and `model`/`effort`/`conversation_id`/`add_dirs` may not start with `-`) |
| `agy.skip_permissions` | `POST /v1/agy` that runs with `--dangerously-skip-permissions` |
| `*` | everything |

Presets: `full` = `*`, `monitor` = `read`, `sync` = `read,inbox,exec,file.read,file.write` (Life OS / Cortex sync, plugin sync), `agent` = `read,inbox,agy`. Per key you can also set `file_roots` (file read/write confined to those directories after resolving symlinks and `..`), `source_ips` (addresses/CIDRs the key may be used from, as reported by `tailscale serve`) and `tailscale_logins`. A request outside a key's scopes gets `403`; an unreadable or invalid `access.json` makes the daemon answer `503` on every `/v1/*` endpoint rather than fall back. Note that `exec` (and `agy.skip_permissions`) can do anything the user can, so give them only to machines you would trust with the shared token.

**Migrating an existing single-token mesh** (nothing breaks at any step; the shared token keeps full access until step 4):
1. On every machine: `python scripts/peer_daemon.py --init-client-key`. This stages a key in `client_key.pending` (local clients keep using the shared token), lets the local daemon accept it with full scope, and prints its fingerprint. Fingerprints are not secret.
2. On every machine, grant every other machine's fingerprint, for example `peer_daemon.py --grant laptop --fingerprint <hex> --scopes sync` or `--scopes full`; add `--file-roots` to confine file access to what sync actually touches: that peer's `cortex_dir` (Cortex and Life OS sync stage files there), its `plugins_dir` (plugin sync) and the reports mirror (`~/Documents/Antigravity-Reports` by default, for Cortex artifacts), e.g. `--file-roots ~/.gemini/cortex,~/.gemini/config/plugins,~/Documents/Antigravity-Reports`. Check with `--list-clients`.
3. On every machine: `peer_daemon.py --activate-client-key`. Its clients now send their own key.
4. When all machines are on keys, stop accepting the shared token on each daemon with `peer_daemon.py --legacy-token-scopes none` (or narrow it, e.g. `--legacy-token-scopes monitor`), then delete `~/.config/antigravity-mesh/token` and unset `PEER_MESH_TOKEN`.

**Revoke** a machine or a leaked key with `--revoke <name>` (or `--revoke <name> --fingerprint <hex>` for one key). **Rotate** with `--init-client-key --force`, grant the new fingerprint on the other peers (the old key stays valid meanwhile), `--activate-client-key`, then `--revoke <name> --fingerprint <old hex>` everywhere. For a read-only dashboard, generate a key anywhere (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), give it to the dashboard and grant its fingerprint (`python -c "import hashlib,sys; print(hashlib.sha256(sys.argv[1].encode()).hexdigest())" <key>`) with `--scopes monitor`. The Android phone never receives a mesh credential. `/healthz` advertises `scoped_credentials` in `features` on daemons that support this.

## Architecture
- Local daemon (`scripts/peer_daemon.py` v2.2.0) binds strictly to `127.0.0.1:18789` inside the logged-in desktop session (LaunchAgent on macOS, Interactive Scheduled Task on Windows, `systemd --user` service on Linux).
- Exposed tailnet-only via `tailscale serve --bg --https=8443 http://127.0.0.1:18789`.
- Bearer auth: per-machine client keys checked by fingerprint against `~/.config/antigravity-mesh/access.json` with per-endpoint scopes, or the legacy shared token in `~/.config/antigravity-mesh/token` (or `PEER_MESH_TOKEN`, constant-time compare, full access unless `access.json` narrows or disables it). The credential name is recorded with every audited event. More than 20 failed attempts from one remote address within 60 seconds are answered with `429` until the window passes (behind `tailscale serve` the remote address is the last `X-Forwarded-For` hop that serve appends).
- Clients (Peer Mesh MCP, Life OS sync/cleaner/ingest, Cortex sync/artifacts, Colab Cloud Hub, Grok Bot bridge, Beeper proxy) only send the mesh token to the local daemon on loopback or to an `https://` peer `url` on a `*.ts.net` name or Tailscale address (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`). Peers with `"os": "android"` never receive it. Set `PEER_MESH_ALLOW_ANY_PEER_URL=1` only if you front the daemon some other way.
- `peer_exec` never re-runs a command over SSH on its own. Daemon errors (`401`/`403`/`500`, timeouts, resets) are returned as errors, because the daemon may already have run the command. Only when you pass `allow_ssh_fallback: true` and the daemon was never reached (connection refused, DNS failure, no route, or no `url` for the peer) does it run the command over the peer's `ssh` host instead, with the same `cwd` and `shell` (Windows peers: `auto`/`powershell`/`pwsh` only). That run uses your SSH keys, so it bypasses the daemon's scopes and does not appear in its activity log; the result is marked `"transport": "ssh-fallback"` with the `daemon_error`.
- The Android status endpoint (`:1821`) only ever receives the phone-scoped `tasker_token` from `~/.config/pixel-bridge/secrets.json`; without one, the probe runs unauthenticated and reports `auth-required`. The mesh token is never sent to the phone.
- The daemon speaks plain HTTP, so it refuses a non-loopback `PEER_MESH_HOST` unless `PEER_MESH_ALLOW_INSECURE_BIND=1` is set; keep the default `127.0.0.1` behind `tailscale serve`.
- Verified caller attribution prefers `ip_map` / `Tailscale-User-Login` over client-supplied `X-Mesh-From` (recording mismatched claims separately). Forwarding and Tailscale identity headers are only trusted on a loopback connection from `tailscale serve`, and only serve's own last `X-Forwarded-For` hop; anything else is stored under `untrusted_headers`, and an unverified `X-Mesh-From` shows as `unverified:<name>`. The daemon restricts `X-Mesh-Silent` strictly to read-only status/list endpoints, and redacts credentials across commands, outputs, and handoffs before persisting into `~/.config/antigravity-mesh/activity.db` (SQLite WAL, auto-pruned to last 2,000 events) or broadcasting over SSE (`/v1/events`).
- Read-only dashboard telemetry: `GET /v1/telemetry/cloud-hub?max_age=60&billing=0` runs the installed Colab Cloud Hub collector (a fixed command, one at a time, cached for `max_age` seconds) and returns its snapshot, so dashboards do not poll through `/v1/exec`. It is audited like a status check (`health` category) and may be polled with `X-Mesh-Silent: 1`; `/v1/exec` itself can never be silenced. Advertised as `cloud_hub_telemetry` in `/healthz` `features`.
- Optional comma-separated substring patterns in `PEER_MESH_UTILITY_PATTERNS` classify recurring background utilities under the `utility` category.
- **Mobile Edge Peer Integration (v2.2.0, zero required Android daemon):** Desktop daemons passively report local USB/wireless ADB attachment, active `scrcpy` sessions, and merged `~/.local/state/pixel-bridge/audit.jsonl` events (`category: pixel-bridge`). `peer_mesh_mcp.py` synthesizes Android peer cards using battery-safe cached Tailscale + endpoint probes (`:8022` SSH, `:1821` `/status`, `:8080` Portal) and exposes on-demand `peer_mobile_probe` and `peer_mobile_action` controls.

## Visibility Surfaces
1. **Mesh Monitor Plugin UI (`open_mesh_monitor` / `/mesh-monitor`)**: Interactive SEP-1865 MCP App in Antigravity's left sidebar and side pane (`+` menu) showing live in-flight jobs with streaming terminal output, 1-click **Kill** button, filterable bidirectional audit trail with dynamic caller/peer filters, optional Android Mobile Edge Peer card with transport chips & quick actions (**Deep Probe**, **Flex Display**, **Full Mirror**, **Ping Shade**, **ADB USB Lockdown**), active/recent incoming SSH sessions (Windows OpenSSH, macOS Unified Log, Linux `ss` + `journalctl`/`auth.log`), async handoffs, and desktop HUD alert toggle.
2. **Live Terminal Watcher (`mesh-watch`)**: Zero-dependency ANSI SSE stream with automatic reconnect (`mesh-watch`, `mesh-watch --interactive`, `mesh-watch --all`, `mesh-watch --once`).
3. **Desktop HUD Alerts (default `interactive`)**: Zero-focus floating toast on Windows (`MeshHudForm` with `WS_EX_NOACTIVATE`), native Hammerspoon HUD (`hs.alert.show`, falling back to `osascript`) on macOS, and `notify-send` on Linux when remote interactive commands start (`off` | `interactive` | `all`). Remote `exec`/`agy` runs alert by default; choose `off` in the monitor to silence them.
