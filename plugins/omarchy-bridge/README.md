# Omarchy Linux Native Bridge & Safety Suite (`omarchy-bridge`)

Native **Omarchy / Arch Linux Wayland & Hyprland** MCP server (`omarchy-bridge_omarchy`, dual-arch `x86_64` & `aarch64`) + deterministic `PreToolUse` catastrophic circuit breaker, bringing full native OS parity alongside `macos-bridge` and `windows-bridge`.

Pure Python 3.9+ stdlib — zero pip dependencies.

## Included Capabilities

### MCP Tools (`omarchy-bridge_omarchy`, 8 tools)
| Tool | Description |
| :--- | :--- |
| `omarchy_desktop_state` | Live Hyprland monitors, focused window, workspaces, NVIDIA GPU stats (`nvidia-smi`), RAM, battery, Btrfs/filesystem usage, and PipeWire default audio |
| `omarchy_window_manage` | List, focus, move across monitors/workspaces, float, fullscreen, or close Hyprland windows |
| `omarchy_notify` | Non-focus-stealing Wayland/Mako HUD notification banner with optional speech (`espeak-ng`/`spd-say`) |
| `omarchy_clipboard` | Read or write the Wayland UTF-8 clipboard via `wl-paste` / `wl-copy` |
| `omarchy_search_files` | Fast filename (`fd`) or content (`rg`) search with pure-Python fallback |
| `omarchy_screenshot` | Headless PNG capture via `grim` (`all`, `monitor`, `active_window`, or `region`) |
| `omarchy_audio_guard` | WirePlumber Bluetooth A2DP lock (`51-omarchy-audioguard-a2dp.conf`), non-BT default mic pinning, sink switching, and mute control |
| `omarchy_scripts_list` | Discover `~/.local/bin` tools, running `systemd --user` services & timers, and `~/.config/hypr/*.conf` files |

### Deterministic Safety Hook (`hooks.json` -> `scripts/circuit_breaker.py`)
Non-blocking `PreToolUse` guard that enforces `HARD_DENY` on irreversible host damage (`rm -rf /`, `rm -rf ~`, `rm -rf $HOME`, `/boot`, `/etc`, raw `dd of=/dev/...`, `mkfs*`, `wipefs`, `sgdisk -Z`, `blkdiscard`, `cryptsetup luksFormat/luksErase`, and `sbctl reset`) across both local `run_command` and remote `peer_exec` calls.

## Optional Environment Variables
- `OMARCHY_EXTRA_MOUNTS`: Colon-separated additional mount paths to include in `omarchy_desktop_state` disk telemetry.

## Verification
```bash
python3 -m unittest discover -s plugins/omarchy-bridge/tests -p "test_*.py" -v
```
