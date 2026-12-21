# macOS Rules (`mac-host`)
- **Control Ladder**: (0) CLI/API/MCP/`defaults`/`hs -c`/`agent_chrome` (`browser` fallback) → (1) `peekaboo` & `hs.axuielement` → (2) foreground `peekaboo`/`cliclick`/JXA (verify & restore app) → (3) Hard Gates. Never click raw unscaled coords or assume `AXFrame.h/2` on SwiftUI lists.
- **Displays & Audio**: `PG32UCDP` (`3360x1890` pts / 240Hz) + XDR (`3456x2234`). Pin `MacBook Pro Microphone` (`48000 Hz`) via `SwitchAudioSource` on `WH-1000XM4` connect for stereo A2DP; `audiotee` (capture) / `BlackHole 2ch` (routing).
- **FS, Sudo, 1Password & Voice**: Prefer `/usr/bin/trash` over `rm`; pass `sudo -n`; use headless `op` / `op-cached` (`op-bot`, zero Touch ID prompts). Voice PTT: flash `macos_notify(mode="hud", speak=True)`.
