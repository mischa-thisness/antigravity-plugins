---
name: bootstrap-stack
description: >-
  Audit and optionally install the full cross-platform agent developer toolchain on macOS (Homebrew),
  Windows (WinGet), or Linux (pacman/yay/apt): uv, Node.js LTS, GitHub CLI gh, Antigravity CLI agy,
  Playwright/Chromium, ripgrep, fd, jq, ffmpeg, and Python/Git. Use when setting up a fresh Mac,
  Windows, or Linux workstation or unlocking local Node/Python MCP servers and CLI power tools.
---

# Cross-Platform Agent Toolchain Bootstrap (`/bootstrap-stack`)

1. **Non-Destructive Audit First**:
   - **macOS (`mac-host`)**: Run a single read-only check across `/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin`, and `PATH` for `brew`, `uv`, `node`, `npm`, `npx`, `gh`, `agy`, `rg`, `fd`, `jq`, `ffmpeg`, `python3`, `sqlite3`, and `git`.
   - **Windows (`win-host`)**: Run a single read-only PowerShell `Get-Command` audit across `PATH`, `%LOCALAPPDATA%\agy\bin`, `%LOCALAPPDATA%\Microsoft\WinGet\Links`, and `%USERPROFILE%\.local\bin` for `winget`, `uv`, `node`, `npm`, `npx`, `gh`, `agy`, `rg`, `fd`, `jq`, `ffmpeg`, `python`, `sqlite3`, and `git`.
   - **Linux (`linux-host`)**: Run a single read-only shell `command -v` audit across `/usr/bin`, `/usr/local/bin`, `~/.local/bin`, and `PATH` for `pacman`/`paru`/`yay` (or `apt`), `uv`, `node`, `npm`, `npx`, `gh`, `agy`, `rg`, `fd`, `jq`, `ffmpeg`, `python3`, `sqlite3`, `git`, `notify-send`, and `tailscale`.
2. **Present Clear Status Matrix**:
   - Show what is already installed vs. missing, and explain concretely what each missing binary unlocks for Antigravity (e.g., `npx`/`uvx` unlocks 1,000+ community MCP servers; `gh` unlocks autonomous PR/CI triage; `agy` unlocks terminal headless & `--remote-control` daemon; `notify-send` unlocks desktop alerts on Linux).
3. **Explicit User Confirmation Before Installing**:
   - Ask the user which components they want installed before executing Homebrew (`brew install`) on macOS, WinGet (`winget install`) / official installers on Windows, or `sudo pacman -S` / `paru -S` (CachyOS/Arch) or `sudo apt-get install` (Debian/Ubuntu) on Linux.
