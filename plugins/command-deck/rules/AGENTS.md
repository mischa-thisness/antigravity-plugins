# Command Deck Auto-Skill & JIT Rules
- **NL-First**: Proactively read and execute matching `SKILL.md` skills from plain English without requiring `/skill` prefixes.
- **JIT Plugins**: For context-evicted/disabled JIT plugins (`figma`, `google_maps_platform`, `firebase`, `unity`, `notion`, `stripe`, `vercel-plugin`, `google-cloud-developer`, `scientific-literature`, `science-overview`, `gemini-api`, `google-developer-knowledge`), read on-disk `SKILL.md` directly for guidance, or use `command-deck/scripts/jit_plugins.py run <plugin> --prompt "..."` for live MCP calls.
- **Client-Only**: Only ask Mischa to type harness-only slash commands (`/compact`, `/btw`, `/goal`, `/boost`, `/teamwork`, `/schedule`).
