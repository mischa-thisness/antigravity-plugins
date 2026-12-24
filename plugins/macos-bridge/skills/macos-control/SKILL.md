---
name: macos-control
description: >-
  Full-spectrum native control over your M3 Pro MacBook Pro: Peekaboo (ScreenCaptureKit + AX),
  Hammerspoon (hs Lua IPC), cliclick cursor control, AudioTee + SwitchAudioSource + WhisperKit ANE
  audio/speech, displayplacer + blueutil + shortcuts + defaults system settings, Finder JXA + mdfind +
  tag + trash, Chrome 158 live CDP + AppleEvents, non-interactive sudo -n, and 1Password Bot vault (op-bot).
---

# macOS Maximal Control Runbook

## 1. Non-Hijacking Screen & App Control (Background-First Ladder)
> **HARD RULE**: Never hijack your physical mouse, scroll wheel, or foreground focus (`cliclick`, `hs.mouse.absolutePosition`, `hs.eventtap.leftClick`/`scrollWheel`, `app:activate()`, or `peekaboo --foreground`) without explicit approval. Never run multi-step foreground click/scroll loops.

- **Tier 0 — Zero-GUI Control (Always Prefer First)**:
  - CLIs, config files, `defaults`/`plistlib`, AppleEvents/JXA, `hs -c`, `chrome_devtools` MCP, and Antigravity's `browser` subagent (zero cursor/focus impact).
- **Tier 1 — True Background Accessibility (`peekaboo` v4.9+ — Zero Cursor Movement, Zero Focus Theft)**:
  - Check TCC status: `peekaboo permissions status`
  - List windows for an app: `peekaboo window list --app "<AppName>"`
  - Pure AX text tree (zero focus theft, zero image tokens): `peekaboo see --app "<AppName>" --tree --no-screenshot`
  - Verify state without interacting: `peekaboo verify --app "<AppName>"`
  - Background AX press / value / menu (NEVER moves mouse):
    - `peekaboo action --on <ID> --app "<AppName>"` or `peekaboo click --on <ID> --app "<AppName>" --input-strategy actionOnly`
    - `peekaboo set-value --on <ID> "<value>" --app "<AppName>"`
    - `peekaboo menu click --app "<AppName>" --path "File > New"`
    - `peekaboo scroll --direction down --amount 5 --on <ID> --app "<AppName>"` (omit `--foreground`!)
    - `peekaboo type "text" --app "<AppName>"` (targets PID in background)
  - Window screenshot without stealing focus: `screencapture -l <window_id> -x /tmp/win.png`
- **Tier 2 — Instant Desktop State & Helpers (`hs`, Non-Hijacking Only)**:
  - Desktop JSON snapshot: `hs -c 'return desktopStateJSON()'`
  - Move/snap focused window via AX API (zero mouse movement): `hs -c 'return snapWindow("left")'` / `moveWindowToScreen("PG32UCDP")`
  - Show visual status toast: `hs -c 'return agentHUD("Task complete", 2)'`
- **Tier 3 — Foreground HID / Hotkey Recorders (STOP & ASK)**:
  - If an app rejects background AX / `CGEventPostToPid` (e.g., SwiftUI hotkey recorders, custom canvases), **do NOT fall back to `cliclick` or `--foreground` loops**. Report the limitation and let the user take the quick foreground step (or use an isolated headless VM like `lume`/`tart` for autonomous GUI sessions).
  - Diagnose locked keyboard (`SecureInput`): `ioreg -l -w 0 | grep -i kCGSSessionSecureInputPID`

## 2. Audio, Voice & Apple Neural Engine Transcription
- **Devices & Volume**:
  - List devices: `SwitchAudioSource -a`
  - Pin studio mic (protects Sony `WH-1000XM4` stereo A2DP): `SwitchAudioSource -t input -s "MacBook Pro Microphone"`
  - Volume / mute: `osascript -e "set volume output volume 50"`
- **System Audio Capture (Zero Drivers)**:
  - Stream 16 kHz mono PCM from system output: `audiotee --sample-rate 16000 | ffmpeg -f f32le -ar 16000 -ac 1 -i - -t 10 /tmp/sys_audio.wav`
- **ANE Speech-to-Text (`hex` v3.4 + `whisperkit-cli`)**:
  - Live Push-to-Talk + Double-Tap Lock daemon (`Hex.app`, `parakeet_unified_en` streaming): `hex status --json`, `hex transcribe <audio_or_video_file>`, `hex dictation start|stop|cancel`, `hex settings list`
  - Batch WhisperKit CLI: `whisperkit-cli transcribe --audio-path /tmp/sys_audio.wav --model large-v3-turbo`

## 3. System Settings, Hardware, Finder & APFS
- **Displays**: `displayplacer list`
- **Bluetooth**: `blueutil --power`, `blueutil --paired`, `blueutil --connect <MAC>`
- **Focus / Private Toggles**: `/usr/bin/shortcuts list`, `/usr/bin/shortcuts run "<Name>"`
- **Network & Power**: `sudo -n /usr/sbin/networksetup ...`, `sudo -n /usr/bin/pmset -g batt`
- **Finder Live Bridge & Search**:
  - Selected files in Finder: `osascript -l JavaScript -e 'Application("Finder").selection().map(f => Path(f.url().replace("file://","")).toString()).join("\n")'`
  - Active Finder directory: `osascript -l JavaScript -e 'Path(Application("Finder").insertionLocation().url().replace("file://","")).toString()'`
  - Instant Spotlight query: `mdfind "kMDItemDisplayName == '*query*'cd"`
  - Finder tags & safe delete: `tag --add Red <file>`, `/usr/bin/trash <file>`

## 4. Google Chrome 158 & Web
- **Live Personal Chrome CDP**: Use `chrome_devtools` MCP tools (`list_pages`, `take_snapshot`, `click`, `evaluate_script`).
- **Zero-Overhead Tab Query (AppleEvents)**:
  - `osascript -l JavaScript -e 'Application("Google Chrome").windows().flatMap((w,wi) => w.tabs().map((t,ti) => wi+":"+ti+" "+t.title()+" -> "+t.url())).join("\n")'`

## 5. 1Password (`Bot` Vault Autonomous CLI + Desktop App)
- **Zero-Prompt `Bot` Vault (`op-bot`)**:
  - List items: `op-bot item list --vault Bot --format json`
  - Read secret reference into subprocess without leaking to logs: `op-bot run -- <cmd>`
  - Fetch specific field when explicitly needed: `op-bot read "op://Bot/<Item>/<field>"`
  - Create credential: `op-bot item create --category login --title "..." --vault Bot username="..." --generate-password`
