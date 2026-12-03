---
name: messaging-gateway
description: >-
  Configure omnichannel remote and mobile access to Antigravity on Windows: Antigravity Remote Control PWA,
  Remote Agents, Gemini Live Voice Mode, and the OpenClaw-style Telegram Sidecar Gateway. Use when
  the user wants to message or control Antigravity from their phone, Telegram, or another device.
---

# Omnichannel Mobile & Messaging Gateway (`/messaging-gateway`)

Give the user three complementary ways to reach Antigravity from anywhere:

1. **Native Antigravity Remote Control (Zero Token Setup, Full Artifacts & Push Notifications)**:
   - Open **Settings (Ctrl+,) > Application > Enable Remote Control**, then visit `https://antigravity.google.com` on phone/tablet and add to Home Screen for push notifications.
2. **Remote Agents (Cloud Computer When PC Is Asleep)**:
   - Create a **New Remote Project** in the left sidebar or at `https://antigravity.google.com` so tasks keep running even when the workstation is asleep.
3. **OpenClaw-Style Telegram Bot Sidecar (`telegram_gateway.py`)**:
   - Never ask for the bot token in chat and never write it into `sidecar.json`. Tell the user to save the `@BotFather` token themselves in PowerShell, for example `New-Item -ItemType Directory -Force "$HOME\.config\telegram-gateway" | Out-Null; Get-Clipboard | Set-Content -NoNewline "$HOME\.config\telegram-gateway\bot_token"` after copying it (or point `TELEGRAM_BOT_TOKEN_FILE` at another file).
   - Ask only for their numeric Telegram User ID (not a secret) for `TELEGRAM_ALLOWED_USER_IDS`.
   - Write `%USERPROFILE%\.gemini\config\sidecars\telegram-gateway\sidecar.json` invoking `python3 -X utf8 %USERPROFILE%\.gemini\config\plugins\windows-bridge\scripts\telegram_gateway.py` (using your resolved `python3`/`python.exe` and expanded profile path) with `"restart_policy": "always"` and `TELEGRAM_ALLOWED_USER_IDS` in its env, and direct the user to enable it in `[Open Automations Dashboard](sidecar://dashboard)`.
   - The gateway only routes text the allow-listed user types in a private chat with the bot; forwarded messages, group chats and other senders are ignored. Older setups with `TELEGRAM_BOT_TOKEN` in `sidecar.json` still work, but moving the token into the file is recommended.
