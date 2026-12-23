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
   - Never ask for the bot token in chat and never write it into `sidecar.json`. Tell the user to save the `@BotFather` token themselves in a terminal, for example `mkdir -p ~/.config/telegram-gateway && umask 077 && pbpaste > ~/.config/telegram-gateway/bot_token` after copying it (or point `TELEGRAM_BOT_TOKEN_FILE` at another file).
   - Ask only for their numeric Telegram User ID (not a secret) for `TELEGRAM_ALLOWED_USER_IDS`.
   - Write `~/.gemini/config/sidecars/telegram-gateway/sidecar.json` invoking `/usr/bin/python3 ~/.gemini/config/plugins/macos-bridge/scripts/telegram_gateway.py` (expand `~` to your home directory) with `"restart_policy": "always"` and `TELEGRAM_ALLOWED_USER_IDS` in its env, and direct the user to enable it in `[Open Automations Dashboard](sidecar://dashboard)`.
   - The gateway only routes text the allow-listed user types in a private chat with the bot; forwarded messages, group chats and other senders are ignored. Older setups with `TELEGRAM_BOT_TOKEN` in `sidecar.json` still work, but moving the token into the file is recommended.
