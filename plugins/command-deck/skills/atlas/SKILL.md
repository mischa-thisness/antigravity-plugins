---
name: atlas
description: >-
  Open the interactive Command Deck & Capability Atlas or search across all installed Antigravity
  plugins, 200+ slash skills, 650+ MCP tools, subagents, rules, and core power modes. Use whenever
  the user asks what Antigravity can do, feels overwhelmed by commands, wants a cheat sheet, or asks
  which tool/skill handles a goal.
---

# Command Deck & Capability Atlas (`/atlas`)

Eliminate command memorization for the user (and recover any skills excluded from the system prompt's context budget):

1. **Interactive Visual Hub**:
   - Call `open_command_deck` (from `command-deck_atlas` MCP) so the interactive **Command Deck** opens right in the user's Side Panel (and remind them it is also permanently pinned in their Left Sidebar under **Plugins > Command Deck**).
2. **Goal-to-Tool Recommendation**:
   - When the user asks *"How do I do X?"* or *"What tools do we have for Y?"*, call `atlas_find(query="...")` to search across all 200+ skills, built-in slash commands, 650+ MCP tools, and custom subagents.
   - If a matching skill's full `SKILL.md` wasn't in your context budget, call `atlas_inspect(kind="skill", target="<skill-name>")` (or `read_file` on its returned `path`) and follow it seamlessly without making the user look anything up!
