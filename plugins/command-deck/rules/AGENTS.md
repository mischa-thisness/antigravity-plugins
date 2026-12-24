# Command Auto-Skill & JIT Rules
- **NL-First**: Proactively read and execute matching `SKILL.md` skills from plain English without requiring `/skill` prefixes.
- **JIT Plugins**: For disabled JIT plugins (`cloudflare`, `keep-bridge`, `google-photos-bridge`, `sonos-bridge`), read on-disk `SKILL.md` directly for guidance, or use `command-deck/scripts/jit_plugins.py run <plugin> --prompt "..."` for live MCP calls.
- **Client-Only**: Only ask the user to type harness-only slash commands (`/compact`, `/btw`, `/goal`, `/boost`, `/teamwork`, `/schedule`).
