---
name: messaging-gateway
description: >-
  Configure omnichannel remote and mobile access to Antigravity: Antigravity Remote Control PWA,
  Remote Agents, Gemini Live Voice Mode, and the OpenClaw-style Telegram Sidecar Gateway. Use when
  the user wants to message or control Antigravity from their phone, Telegram, or another device.
---

# Omnichannel Mobile & Messaging Gateway (`/messaging-gateway`)

Give the user three complementary ways to reach Antigravity from anywhere:

1. **Native Antigravity Remote Control (Zero Token Setup, Full Artifacts & Push Notifications)**:
   - Open **Settings (Cmd+,) > Application > Enable Remote Control**, then visit `https://antigravity.google.com` on phone/tablet and add to Home Screen for push notifications.
2. **Remote Agents (Cloud Computer When Mac Is Asleep)**:
   - Create a **New Remote Project** in the left sidebar or at `https://antigravity.google.com` so tasks keep running even with the laptop lid closed.
3. **OpenClaw-Style Telegram Bot Sidecar (`telegram_gateway.py`)**:
   - Ask the user for their `@BotFather` token and numeric Telegram User ID (for strict allowlist security).
   - Write `~/.gemini/config/sidecars/telegram-gateway/sidecar.json` invoking `/usr/bin/python3 ~/.gemini/config/plugins/macos-bridge/scripts/telegram_gateway.py` (expand `~` to your home directory) with `"restart_policy": "always"`, and direct the user to enable it in `[Open Automations Dashboard](sidecar://dashboard)`.
