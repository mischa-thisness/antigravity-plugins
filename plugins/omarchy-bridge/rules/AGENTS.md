# Omarchy Linux Rules (`omarchy-bridge`)
- **Control Ladder**: (0) CLI / systemd / API / MCP / external browser (`agent_chrome` `:9223`) → (1) `omarchy-bridge_omarchy` (`omarchy_*`) → (2) `hyprctl` / `wtype` / `ydotool` → (3) Hard Gates.
- **Displays & Compositor**: Hyprland on Wayland (`x86_64` RTX 5090 + dual 240Hz OLEDs or `aarch64` Apple Silicon 120Hz Retina); prefer native Wayland apps, `grim` screenshots, and `wl-copy`/`wl-paste`.
- **AudioGuard & PipeWire**: Keep WirePlumber `bluetooth.autoswitch-to-headset-profile = false` and pin non-BT microphone (`omarchy_audio_guard`) so Bluetooth headphones stay in stereo A2DP.
- **Sovereign Hub**: Use `projects-sync status|sync|pickup` for zero-mutation Git/WIP mirroring across devices while keeping active clones on local encrypted Btrfs NVMe.
