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
1. Copy [`peers.example.json`](peers.example.json) to `~/.config/antigravity-mesh/peers.json` and update `self` and each peer's Tailscale URL, OS, user, and optional overrides (`python`, `node`, `npx`, `plugins_dir`, `cortex_dir`, `projects`). Optionally add an Android peer with `"os": "android"` to enable the Mobile Edge Peer card.
2. Generate the shared bearer token once with `python scripts/peer_daemon.py --init-token` (writes 43 random characters to `~/.config/antigravity-mesh/token`, mode `0600` on macOS/Linux) and copy that file to every peer, or set `PEER_MESH_TOKEN` in the environment. The daemon refuses to start, and answers `503` on every `/v1/*` endpoint, when the token is missing, empty or shorter than 32 characters; replace a weak token with `--init-token --force` and redistribute it.

## Architecture
- Local daemon (`scripts/peer_daemon.py` v2.2.0) binds strictly to `127.0.0.1:18789` inside the logged-in desktop session (LaunchAgent on macOS, Interactive Scheduled Task on Windows, `systemd --user` service on Linux).
- Exposed tailnet-only via `tailscale serve --bg --https=8443 http://127.0.0.1:18789`.
- Constant-time Bearer token auth stored in `~/.config/antigravity-mesh/token` (or `PEER_MESH_TOKEN`). More than 20 failed attempts from one remote address within 60 seconds are answered with `429` until the window passes (behind `tailscale serve` the remote address is the last `X-Forwarded-For` hop that serve appends).
- Clients (Peer Mesh MCP, Life OS sync/cleaner/ingest, Cortex sync/artifacts, Colab Cloud Hub, Grok Bot bridge, Beeper proxy) only send the mesh token to the local daemon on loopback or to an `https://` peer `url` on a `*.ts.net` name or Tailscale address (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`). Peers with `"os": "android"` never receive it. Set `PEER_MESH_ALLOW_ANY_PEER_URL=1` only if you front the daemon some other way.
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
