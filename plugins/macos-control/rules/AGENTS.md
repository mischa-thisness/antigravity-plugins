# macOS Maximal Control Operating Rules

- **Zero-Hijack Computer-Use Doctrine (HARD RULE)**:
  - **NEVER hijack the user's live mouse, scroll wheel, or foreground keyboard focus** (`cliclick`, `hs.mouse.absolutePosition`, `hs.eventtap.leftClick`, `hs.eventtap.scrollWheel`, `app:activate()`, or `peekaboo --foreground`) without explicit approval — and **NEVER run multi-step foreground click/scroll loops** on the live desktop.
  - Follow this strict escalation ladder so the user always keeps full control of their Mac:
    1. **Tier 0 — Zero-GUI Control (Default)**: Use CLIs, config files, `defaults`/`plistlib`, AppleEvents/JXA object models, `hs -c` IPC, `chrome_devtools` MCP, or Antigravity's built-in `browser` subagent (zero cursor/focus impact).
    2. **Tier 1 — Background Accessibility (Zero Cursor / Zero Focus Theft)**: Use `peekaboo action`, `peekaboo set-value`, `peekaboo menu`, `peekaboo click --on <ID> --input-strategy actionOnly`, background `peekaboo scroll` (no `--foreground`), or `hs.axuielement` `AXPress`/`AXSetValue`.
    3. **Tier 2 — Targeted Background Events (`CGEventPostToPid`)**: Use `peekaboo` background mode (`type --app <App>`, default background `click` without `--foreground`) ONLY if the app supports targeted PID delivery without stealing focus.
    4. **Tier 3 — Stop & Hand Off (or Isolate)**: If a UI strictly requires global foreground HID input (e.g., macOS hotkey recorders like Raycast `Record Hotkey` or custom canvases rejecting background AX/PID events), **STOP immediately** rather than hijacking the cursor — let the user perform the quick UI step (or use an isolated VM/container if autonomous GUI work is needed).
  - Never click raw unscaled pixel coordinates or blindly assume `AXFrame.h / 2` on virtualized macOS UI lists.
- **Display & Retina Scale Awareness**:
  - Query live monitors, logical points vs. physical Retina pixel scaling, and display names dynamically via `macos_system_status` (from `macos-bridge`), `hs -c`, or `displayplacer list` instead of hardcoding display models or coordinates.
- **Audio Hygiene (`AudioGuard` — Bluetooth Stereo A2DP Protection)**:
  - Keep input pinned to a non-Bluetooth microphone (such as the built-in Mac microphone at 48 kHz) via `macos_audio_guard(action="pin_mic")` or `SwitchAudioSource -t input -s "<Built-in Microphone>"` whenever Bluetooth headphones (e.g., `WH-1000XM4`, `AirPods`, `Bose`, `Beats`) are active for output so Bluetooth stays in high-res stereo A2DP rather than dropping to 16 kHz mono HFP.
  - Use `audiotee` for zero-driver system audio capture (Core Audio Taps) and `BlackHole 2ch` when routing agent audio into calls.
- **Optional 1Password CLI (`op`) Hygiene**:
  - If 1Password CLI (`op`) is configured, prefer `op run` or `op inject` over printing raw secrets to stdout whenever passing credentials into tools or scripts, and never echo `OP_SERVICE_ACCOUNT_TOKEN` or raw secrets into chat or logs.
- **Safe Filesystem & Non-Interactive Sudo**:
  - Prefer `/usr/bin/trash <path>` over `rm` when deleting user files so Finder "Put Back" recovery works.
  - Always pass `-n` (`sudo -n ...`) for non-interactive admin commands so subprocesses never hang waiting on a TTY password prompt.
- **Catastrophic Circuit Breaker**:
  - `macos-control` enforces a best-effort, fail-closed `PreToolUse` guard blocking destructive root/home recursive deletes (`rm -rf` on `/`, `~`, `$HOME`, `/Users`, `/Users/<user>`, `/Applications`, `/System`, `/Library`), `diskutil` erase/partition/APFS wipes, `csrutil disable`/`kmutil`, raw `dd of=/dev/disk*`, `newfs`/`mkfs`, `tmutil delete`, `nvram -c`, plus explicit human confirmation for `shutdown`/`reboot`/`halt` (the host prompts the user; there is no flag an agent can add to skip it), exec-capable MCP tools (`peer_exec`, `pixel_adb_shell`, ...), `~/.gemini/config` changes, `sudoers`/`pam.d`, Gatekeeper/firewall disable, keychain dumps, private keys, service tokens, and Antigravity safety hooks.
