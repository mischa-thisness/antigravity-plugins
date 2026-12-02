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

Symmetric Tailscale-only HTTPS + SSH agent-to-agent bridge and real-time observability suite across desktop peers (`mac-host` macOS, `win-host` Windows 11, `linux-host` Linux) plus **Android Mobile Edge Peers** (`android-phone` / any `os: "android"` entry in `peers.json`).

## Architecture
- Local daemon (`scripts/peer_daemon.py` v2.2.0) binds strictly to `127.0.0.1:18789` inside the logged-in desktop session (LaunchAgent on macOS, Interactive Scheduled Task on Windows, `systemd --user` service on Linux).
- Exposed tailnet-only via `tailscale serve --bg --https=8443 http://127.0.0.1:18789`.
- Constant-time Bearer token auth stored in `~/.config/antigravity-mesh/token` and backed up in 1Password `Bot` vault (`Antigravity Peer Mesh Token`).
- Verified caller attribution prefers `ip_map` / `Tailscale-User-Login` over client-supplied `X-Mesh-From` (recording mismatched claims separately), restricts `X-Mesh-Silent` strictly to read-only status/list endpoints, and redacts credentials across commands, outputs, and handoffs before persisting into `~/.config/antigravity-mesh/activity.db` (SQLite WAL, auto-pruned to last 2,000 events) or broadcasting over SSE (`/v1/events`).
- **Mobile Edge Peer Integration (v2.2.0, zero new Android daemon required):** Desktop daemons passively report local USB/wireless ADB attachment, active `scrcpy` sessions, and merged `~/.local/state/pixel-bridge/audit.jsonl` events (`category: pixel-bridge`). `peer_mesh_mcp.py` synthesizes Android peer cards using battery-safe cached Tailscale + endpoint checks (`:8022` SSH, `:1821` `/status`, `:8080` Portal) and exposes on-demand `peer_mobile_probe` and `peer_mobile_action` controls.

## Visibility Surfaces
1. **Mesh Monitor Plugin UI (`open_mesh_monitor` / `/mesh-monitor`)**: Interactive SEP-1865 MCP App in Antigravity's left sidebar and side pane (`+` menu) showing live in-flight jobs with streaming terminal output, 1-click **Kill** button, filterable bidirectional audit trail (including `pixel-bridge` & mobile caller traffic), Mobile Edge Peer card with transport chips & contextual quick actions (**Deep Probe**, **Flex Display**, **Full Mirror**, **Ping Shade**, **AirPods → Mac**, **ADB USB Lockdown**), desktop **Displays Off (Awake) / Wake** controls, active/recent incoming SSH sessions, async handoffs, and desktop HUD alert toggle.
2. **Live Terminal Watcher (`mesh-watch`)**: Zero-dependency ANSI SSE stream with automatic reconnect (`mesh-watch`, `mesh-watch --interactive`, `mesh-watch --all`, `mesh-watch --peer mac-host`, `mesh-watch --once`).
3. **Optional Desktop HUD Alerts**: Zero-focus floating toast on Windows (`MeshHudForm` with `WS_EX_NOACTIVATE`), native Hammerspoon HUD (`hs.alert.show`, falling back to `osascript`) on macOS, and `notify-send` on Linux when remote interactive commands start (`off` | `interactive` | `all`).
