---
name: macos-control
description: >-
  Full-spectrum native macOS control runbook: Peekaboo (ScreenCaptureKit + AX),
  Hammerspoon (hs Lua IPC), AudioTee + SwitchAudioSource + WhisperKit ANE
  audio/speech, displayplacer + blueutil + shortcuts + defaults system settings, Finder JXA + mdfind +
  tag + trash, Chrome live CDP + AppleEvents, non-interactive sudo -n, optional 1Password CLI,
  and catastrophic safety guardrails.
---

# macOS Maximal Control Runbook

## 1. Non-Hijacking Screen & App Control (Background-First Ladder)
> **HARD RULE**: Never hijack the user's physical mouse, scroll wheel, or foreground focus (`cliclick`, `hs.mouse.absolutePosition`, `hs.eventtap.leftClick`/`scrollWheel`, `app:activate()`, or `peekaboo --foreground`) without explicit approval. Never run multi-step foreground click/scroll loops.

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
  - Move/snap focused window via AX API (zero mouse movement): `hs -c 'return snapWindow("left")'` / `moveWindowToScreen("External")`
  - Show visual status toast: `hs -c 'return agentHUD("Task complete", 2)'`
- **Tier 3 — Foreground HID / Hotkey Recorders (STOP & ASK)**:
  - If an app rejects background AX / `CGEventPostToPid` (e.g., macOS hotkey recorders, custom canvases), **do NOT fall back to `cliclick` or `--foreground` loops**. Report the limitation and let the user take the quick foreground step (or use an isolated headless VM like `lume`/`tart` for autonomous GUI sessions).
  - Diagnose locked keyboard (`SecureInput`): `ioreg -l -w 0 | grep -i kCGSSessionSecureInputPID`

## 2. Audio, Voice & Apple Neural Engine Transcription
- **Devices & Volume**:
  - List devices: `SwitchAudioSource -a`
  - Pin built-in/wired mic (protects Bluetooth headphones such as `WH-1000XM4`, `AirPods`, `Bose`, or `Beats` stereo A2DP): `SwitchAudioSource -t input -s "<Built-in Microphone>"`
  - Volume / mute: `osascript -e "set volume output volume 50"`
- **System Audio Capture (Zero Drivers)**:
  - Stream 16 kHz mono PCM from system output: `audiotee --sample-rate 16000 | ffmpeg -f f32le -ar 16000 -ac 1 -i - -t 10 /tmp/sys_audio.wav`
- **ANE Speech-to-Text (`whisperkit-cli`)**:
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

## 4. Google Chrome & Web
- **Live Chrome CDP**: Use `chrome_devtools` MCP tools (`list_pages`, `take_snapshot`, `click`, `evaluate_script`).
- **Zero-Overhead Tab Query (AppleEvents)**:
  - `osascript -l JavaScript -e 'Application("Google Chrome").windows().flatMap((w,wi) => w.tabs().map((t,ti) => wi+":"+ti+" "+t.title()+" -> "+t.url())).join("\n")'`

## 5. Optional 1Password CLI (`op`)
- **Secret Injection Hygiene**:
  - List items: `op item list --format json`
  - Inject secret references into a subprocess without leaking to logs: `op run -- <cmd>`
  - Fetch a specific field only when explicitly needed: `op read "op://<Vault>/<Item>/<field>"`
  - Create credential: `op item create --category login --title "..." --vault "<Vault>" username="..." --generate-password`
