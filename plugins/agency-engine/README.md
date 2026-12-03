<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Agency Engine icon" /></td>
  <td><strong>Agency Engine</strong> &nbsp;·&nbsp; <code>Orchestration</code><br/><sub>Reusable Routines, /council deliberations & /evolve self-improvement</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Autonomous Agency, Routines & Self-Evolution

Equips Antigravity with Grok-Bot-style reusable **Routines** (`/routine`), Nous-Hermes-style trajectory mining & skill evolution (`/evolve`), a 3-agent **Adversarial Council** (`/council`), cross-platform `/bootstrap-stack` toolchain auditing (macOS, Windows, and Linux), `chief-of-staff` + `red-team-verifier` agents, and a cross-platform `PreToolUse` **Sovereign Safety Guard**.

## MCP Server (`routines` — `scripts/agency_mcp.py`)

Stores reusable Routines in `~/.gemini/cortex/cortex.db` (SQLite WAL mode, synced across peers via `cortex-memory`).

| Tool | Purpose |
| :--- | :--- |
| `routine_save` | Save or update a parameterized, replayable Routine (`slug`, `title`, `description`, `parameters`, `steps_markdown`, `verification`, `schedule_hint`). |
| `routine_list` | List all saved Routines with run counts, last run timestamps, and schedule hints. |
| `routine_get` | Fetch the full playbook for a saved Routine and optionally increment `run_count` (`record_run: true`). |
| `routine_promote_to_skill` | Promote a saved Routine into a global slash-command skill at `~/.gemini/config/skills/<slug>/SKILL.md` with sanitized YAML frontmatter. |
| `trajectory_digest` | Inspect recent Antigravity conversation transcripts (`transcript.jsonl`) with path-traversal validation and automatic secret redaction for `/routine` or `/evolve`. |

## Hooks (`hooks.json`)

- **`sovereign-safety-guard` (`PreToolUse` on `run_command`, file edits and exec-capable MCP tools -> `scripts/safety_guard.py`)**:
  - Best-effort and fail-closed: an unreadable payload or an internal error is a `deny`; commands handed to `bash -c`, `powershell -Command`/`-EncodedCommand`, `cmd /c`, `eval` or piped into `sh`/`xargs` are unwrapped and checked; MCP calls to `peer_exec`, `pixel_adb_shell` and `pixel_termux_exec` have their `command` checked like a shell command, `peer_write_file` its `path`, and `life_agent_run`/`life_agent_batch`, `plugins_uninstall` and mutating `ts_*` tools ask first. Shutdown/restart always asks. Edits to the guards, `hooks.json`, `~/.gemini/config/config.json`, `mcp_config.json` or the installed plugins ask first.
  - Uses the shared guard engine (`scripts/guard_rules.py`, vendored from `shared/guard_rules.py`) and enforces the rules of every OS, so it is never weaker than the `macos-control` or `windows-control` circuit breaker (including their `diskutil`/`csrutil`/`tmutil`/`nvram`, `cipher /w`, `wbadmin`/`wmic shadowcopy` and shutdown rules).
  - **Hard Deny** across macOS, Windows, and Linux: recursive root/home/system wipes (`rm` flag-order-independent on `/`, `~`, `$HOME`, `/Users`, `/home`, the current user's home directory, and quoted paths; Windows `Remove-Item`/`ri`/`del`/`erase`/`rd`/`rmdir` on drive roots, `C:\Windows`, `C:\Users`, the current user's home directory, `Program Files`, `$env:USERPROFILE`, `%USERPROFILE%`), `mkfs`, raw `dd` to block devices, `Format-Volume`/`Clear-Disk`/`Initialize-Disk`/`Remove-Partition`, `format X:`, scripted or destructive `diskpart`, `bcdedit /delete`, `manage-bde -off`/`Disable-BitLocker`, `vssadmin delete shadows`, `reg delete HKLM\SYSTEM|SAM|SECURITY`, POSIX and batch (`%0|%0`) fork bombs.
  - **Force Ask** across macOS, Windows, and Linux: macOS Keychain dumps/plaintext lookups (`security dump-keychain`, `security find-*-password -w`), Windows Credential Manager/DPAPI/Registry credential saves (`cmdkey`, `VaultCmd`, `ProtectedData::Unprotect`, `reg save HKLM\SAM|SYSTEM|SECURITY`), Linux `secret-tool`, shell reads of SSH keys / AWS credentials / `.netrc` / mesh or 1Password tokens, and echoing `OP_SERVICE_ACCOUNT_TOKEN`.

## Skills & Agents

- **Skills**: `/routine`, `/evolve`, `/council`, `/bootstrap-stack` (macOS, Windows, and Linux).
- **Agents**: `chief-of-staff` (cross-platform executive orchestrator using `macos_notify`, `win_notify`, or `notify-send`) and `red-team-verifier`.
