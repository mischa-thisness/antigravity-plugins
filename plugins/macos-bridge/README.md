<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="macOS Bridge icon" /></td>
  <td><strong>macOS Bridge</strong> &nbsp;·&nbsp; <code>Native OS</code><br/><sub>Native macOS telemetry, window snapping, CoreAudio & HUD alerts</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# macOS Native Bridge & Messaging Gateway (`macos-bridge`)

Native macOS OS MCP bridge for Antigravity (mirroring `windows-bridge` capabilities) built with pure Python 3.9+ stdlib + parameterized JXA + Hammerspoon IPC.

## MCP Tools (`macos-bridge_os`)
- **`macos_system_status`**: Live macOS host health, frontmost app & focused window, monitors (names, resolution/bounds, refresh rate), CoreAudio playback/capture/volume & Bluetooth A2DP status, battery, disk free space, load averages, and IANA timezone.
- **`macos_window_manage`**: List visible windows, focus/activate, snap (`left`, `right`, `top`, `bottom`, `max`, `center`, quadrants), minimize/maximize/restore, or move across displays (`External`, `Built-in`, `primary`, `secondary`, `1`, `2`, or monitor name substring) via Hammerspoon AX IPC with JXA fallback.
- **`macos_notify`**: Non-activating floating Agent Status HUD banner (Hammerspoon `agentHUD`) and/or native macOS Notification Center banner (`toast` / `hud` / `both`), plus optional detached `say` voice alert.
- **`macos_clipboard`**: Plaintext UTF-8 clipboard read/write (`pbpaste` / `pbcopy`, accepts `get`/`set`/`read`/`write` + `max_chars`).
- **`macos_spotlight_search`**: Instant Spotlight (`mdfind`) search with optional `content_search` (`rg`/Python fallback), extension filters, and `fd`/Python traversal fallbacks.
- **`macos_capture_screen`**: Silent PNG capture (`screencapture -x`) for primary display, named monitor, full desktop, or specific window (`-l <window_id>`), with optional `max_width` downscaling via `sips`.
- **`macos_audio_guard`**: Inspect Bluetooth headphones (`WH-1000XM4`, `AirPods`, `Bose`, `Beats`) & CoreAudio defaults via `SwitchAudioSource`, pin a non-Bluetooth built-in microphone to keep stereo A2DP intact, switch playback output, or set output volume.
- **`macos_reminders`** & **`macos_notes`**: List/create Apple Reminders and search/create HTML-escaped Apple Notes via safe parameterized JXA.
- **`macos_shortcuts_list`**: List configured Apple Shortcuts (and optional `~/.local/bin` automation scripts).

## Skills & Sidecar
- `/computer-use` — Unified web + native macOS computer-use playbook
- `/heartbeat` — On-demand or recurring proactive executive delta monitoring
- `/messaging-gateway` — Antigravity Remote Control, Remote Agents, and hardened `telegram_gateway.py` sidecar
