<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Pixel Bridge icon" /></td>
  <td><strong>Pixel Bridge</strong> &nbsp;·&nbsp; <code>Hardware</code><br/><sub>Cross-OS ADB, scrcpy, SMS, notifications & Termux Android control</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Android / Pixel Sovereign Bridge

Cross-platform (macOS, Windows, and Linux) remote control MCP bridge for Android / Google Pixel devices over USB, Home Wi-Fi, and Tailscale WAN, built with pure Python 3.9+ stdlib.

## Configuration
1. Copy [`config.example.json`](config.example.json) to `~/.config/pixel-bridge/config.json` and optionally set `usb_serial`, `tailscale_ip`, `lan_ip`, `termux_user`, and `mac_peer`.
2. Environment variable overrides (take precedence over `config.json`): `PIXEL_ADB_SERIAL`, `PIXEL_LAN_IP`, `PIXEL_TAILSCALE_IP`, `PIXEL_MAC_PEER`.
3. When `usb_serial` / `PIXEL_ADB_SERIAL` is unset, `pixel_mcp.py` automatically detects connected USB and wireless ADB devices via `adb devices` and `adb mdns services`.
4. Store optional Tasker HTTP auth tokens in `~/.config/pixel-bridge/secrets.json` (`{"tasker_token": "..."}`).
5. `pixel_notifications` and `pixel_sms_list` mask one-time codes, and ADB notifications are read without `--noredact`, by default. Set `"unredacted_notifications": true` in `config.json` only if the agent must see raw notification and SMS content, OTPs included. See [docs/DATA-FLOWS.md](../../docs/DATA-FLOWS.md).

## Optional: `@mobilenext/mobile-mcp` (opt-in)
The installed `mcp_config.json` starts only the stdlib `pixel` server. The third-party `mobile_mcp` server (npm package `@mobilenext/mobile-mcp`) runs with your user privileges and ADB access to the phone, so it is not started by default.

To use it, copy the `mobile_mcp` entry from [`mcp_config.mobile-mcp.example.json`](mcp_config.mobile-mcp.example.json) into your host's own MCP server configuration (not into the installed plugin copy, which `install.py` overwrites), replacing `npx` and `${HOME}` with your real paths. Keep the exact version pin: `npx -y` with an exact version does not query the registry for a newer release on every start. To upgrade, review the new release, then bump the version in both the example file and the repository's root `package.json` (Dependabot proposes these bumps; `tests/test_install.py` checks they match).

Do not run `mobile_mcp` at the same time as another `UiAutomation` client (see the Zero-Collision Rule in `rules/AGENTS.md`).

## 3-Tier Execution Architecture
1. **Tier 0 — Deterministic Zero-UI (10–80 ms):** Authenticated Tasker HTTP (`:1821`), Termux OpenSSH (`:8022`) + Termux:API, and pinned Platform-Tools `adb` / `adb.exe` with cross-platform `adb mdns services` wireless discovery.
2. **Tier 1 — Fast Structured Accessibility Tree (50–150 ms):** Mobilerun Portal HTTP (`:8080`) / ContentProvider with fallback to Google `android-cli` (`android layout --no-idle`) and guaranteed valid-JSON node truncation.
3. **Tier 2 — Vision & Hardware Mirroring:** `android screen capture --annotate` (with automatic `adb exec-out screencap -p` fallback when `annotate=false` and `android-cli` is absent) plus `scrcpy` (`flex_display`, `full_mirror`, `wan_5g`, `camera`, `audio_beam`).

## Platform-Optimal Pipelines
- **macOS:** Defaults to `--video-codec=h264 --hwdec=disabled --render-driver=opengl` to avoid AppleAVD/Metal hardware-decode flicker on high-refresh DSC displays.
- **Windows:** Defaults to `--video-codec=av1` with native D3D11/NVDEC hardware decode; prefers WinGet/SDK `adb.exe` before `~/.local/bin/adb.cmd`.
- **Linux:** Defaults to `--video-codec=h264` with native SDL rendering (no macOS-only AppleAVD flags); supports `pixel_airpods_handoff(direction="to_pixel")` natively via Tasker.

## Security Posture
- All shell arguments in `pixel_launch` (`uri`, `action`, `package`, resolved launcher `component`) are `shlex.quote()`d.
- Audit log (`~/.local/state/pixel-bridge/audit.jsonl`, `0600` on POSIX) recursively redacts sensitive payloads (`text`, `body`, `message`, `payload`, and any `token`/`pass`/`secret`/`auth` key).
- Tasker HTTP (plain HTTP with the bearer token) only goes to `tailscale_ip`. Falling back to `lan_ip` needs `"allow_plaintext_lan": true` in `config.json` and then carries a `transport_warning`.
- Termux SSH pins host keys (`StrictHostKeyChecking=yes`): keys already in `~/.ssh/known_hosts` keep working, an unknown or changed key is refused. To pin a new phone, compare the key shown by `ssh-keygen -lf /data/data/com.termux/files/usr/etc/ssh/ssh_host_ed25519_key.pub` in Termux with `ssh-keyscan -p 8022 <tailscale_ip>`, then append that line to `~/.ssh/known_hosts` (or to the file named by `termux_known_hosts`).
- Wireless ADB discovery only takes the rotating port from `adb mdns services`; `adb connect` goes to the configured `tailscale_ip` / `lan_ip`, never to an advertised address. With neither set, nothing is auto-connected.
- `pixel_sms_send` falls back from Tasker to Termux only when Tasker was provably not reached (no host, connection refused, unreachable). After a timeout or an error reply it reports the failure instead, so an SMS is never sent twice.
- The audit log keeps `pixel_adb_shell` / `pixel_termux_exec` commands as their first 120 characters (credential-looking values masked) plus a SHA-256 of the full command.
