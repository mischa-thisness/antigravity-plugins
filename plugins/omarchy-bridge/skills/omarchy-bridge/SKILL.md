---
name: omarchy-bridge
description: Native Omarchy / Arch Linux Hyprland & Wayland MCP tools (`omarchy-bridge_omarchy`): `omarchy_desktop_state`, `omarchy_window_manage`, `omarchy_notify`, `omarchy_clipboard`, `omarchy_search_files`, `omarchy_screenshot`, `omarchy_audio_guard`, and `omarchy_scripts_list`. Use whenever inspecting Linux desktop/Hyprland/GPU/PipeWire state, managing Wayland windows, sending non-activating HUD banners, reading/setting clipboard, searching files, taking grim screenshots, or managing Bluetooth A2DP audio.
---

# Omarchy Linux Native Bridge (`omarchy-bridge`)

Use the `omarchy-bridge_omarchy` MCP tools on `linux-x86-host` (`x86_64`) and `linux-arm-host` (`aarch64`):

1. **`omarchy_desktop_state`**: Returns live Hyprland monitors (name, resolution, refresh rate, scale, active workspace), focused window (`class`, `title`, `address`, `pid`), RAM/Btrfs/battery telemetry, NVIDIA GPU stats (if `nvidia-smi` is present), and PipeWire default sink/source.
2. **`omarchy_window_manage`**: List all Hyprland clients or act on a window (`focus`, `move_monitor`, `move_workspace`, `togglefloating`, `fullscreen`, `close`) by `address`, `class`, or `title`.
3. **`omarchy_notify`**: Emit non-focus-stealing Mako / Wayland notifications (`urgency`: `low|normal|critical`, optional `timeout_ms`, optional `speak: true`).
4. **`omarchy_clipboard`**: Read or write the Wayland UTF-8 clipboard via `wl-paste` / `wl-copy` (or copy a PNG file).
5. **`omarchy_search_files`**: Fast filename (`fd`) and content (`rg`) search across `~/Projects` or any directory.
6. **`omarchy_screenshot`**: Headless PNG capture via `grim` (`mode`: `all`, `monitor`, `active_window`, or `region`).
7. **`omarchy_audio_guard`**: Inspect PipeWire sinks/sources (`status`), verify/install WirePlumber A2DP lock (`lock_a2dp`), pin a non-BT default microphone (`pin_mic`), switch output (`set_sink`), or mute/unmute (`mute`).
8. **`omarchy_scripts_list`**: List `~/.local/bin` tools, active `systemd --user` services & timers, and Hyprland config files.
