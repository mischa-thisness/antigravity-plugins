# Hook Contract

This is the input/output contract every hook in this repo follows. It records the conventions the shipped
hooks use and that `tests/test_hooks.py` enforces; Antigravity's own hook documentation is not vendored here,
so treat it as the repo's reference, and update it together with the hooks if the host contract changes.

## `hooks.json`

Each plugin's `hooks.json` maps a hook name to an object with `enabled` and one list per event:

```json
{
  "my-guard": {
    "enabled": true,
    "PreToolUse": [
      {
        "matcher": "run_command|write_file",
        "hooks": [{ "type": "command", "command": "python3 ${PLUGIN_ROOT}/scripts/my_guard.py", "timeout": 5 }]
      }
    ]
  },
  "my-boot": {
    "enabled": true,
    "SessionStart": [{ "type": "command", "command": "python3 ${PLUGIN_ROOT}/scripts/session_boot.py", "timeout": 10 }]
  }
}
```

- `PreToolUse` entries wrap their commands in `{ "matcher": <tool-name regex>, "hooks": [...] }`.
  `SessionStart` entries are flat `{ "type", "command", "timeout" }` objects. Both shapes are what the
  shipped hooks use; `install.py` and the tests accept either.
- Commands name the interpreter canonically (`python3`) and the script as `${PLUGIN_ROOT}/scripts/<name>`,
  never `./scripts/...`: a hook must not depend on the host's working directory, which may be the user's
  workspace. `install.py install` rewrites the interpreter and pins `${PLUGIN_ROOT}` to the plugin's absolute
  install directory; `install.py status` reports any hook script it cannot resolve as `!hook <path>`, and CI
  rejects relative hook script paths.

## `PreToolUse` guards

The guards are **best-effort guardrails, not a sandbox**. They parse and pattern-match what an agent
is about to run; an obfuscated or novel command can still get through. Keep the host's own permission
checks on and do not treat the guards as a reason to run agents with those checks skipped.

All four guards are thin wrappers around one rules engine, `shared/guard_rules.py`:

| Hook | Plugin | Scopes it enforces |
| --- | --- | --- |
| `safety_guard.py` | `agency-engine` | `any`, `posix`, `macos`, `windows`, `self`, `mcp` |
| `circuit_breaker.py` | `macos-control` | `any`, `posix`, `macos`, `self`, `mcp` |
| `circuit_breaker.py` | `windows-control` | `any`, `posix`, `windows`, `self`, `mcp` |
| `beeper_guard.py` | `beeper-bridge` | `beeper`, `self` |

- `self` protects the guards themselves: edits to `safety_guard.py`, `guard_rules.py`, `beeper_guard.py`,
  the circuit breakers, any `hooks.json`, `~/.gemini/config/config.json`, `mcp_config.json` or the installed
  plugins directory, and `install.py uninstall`, all ask the user first. So do `agy-bridge webhook-set`
  (which adds a webhook host to the allowlist) and edits to `antigravity-bridge/webhooks.json`.
- `mcp` covers MCP tools that execute commands, write files or change remote state. `peer_exec`,
  `pixel_adb_shell` and `pixel_termux_exec` have their `command` checked exactly like a shell command (a
  `peer_exec` to the local machine is a local shell); `peer_write_file` has its `path` checked like a file
  edit; `life_agent_run`/`life_agent_batch`, `plugins_uninstall` (unless `dry_run`) and the mutating
  `ts_*` tools (`ts_device_delete`, `ts_device_update`, `ts_dns_update`, applying an ACL, creating or
  deleting keys, changing tailnet settings, non-GET `ts_api_raw`, `ts_local_control` down/exit
  node/prefs/file send), `pixel_sms_send`, `pixel_file_transfer` over Taildrop or LocalSend, and
  `grokbot_configure_webhook` ask first. Eager calls (`mcp_<server>_<tool>`) and lazy ones (`call_mcp_tool` with
  `ServerName`/`ToolName`/`Arguments`, also when `Arguments` is a JSON string) are both handled, and the
  three guards' `hooks.json` matchers name these tools (a test checks the matchers).
- `beeper` covers Beeper Desktop: direct writes or SQL mutations of the `BeeperTexts` databases are
  denied; permanent message or bridge deletion, and `beeper_send_message` / `beeper_stage_draft` with a
  `filePath` attachment, ask first (plain text sends pass).

The engine holds one rule table (`RULES`: id, kind, scope, decision, regexes, reason) over shell
commands, file paths and MCP tool names, plus structural checks that need the command split into
clauses (recursive deletes of protected roots, `find -delete`, `rsync --delete`, drive formats,
shutdown/restart). Commands handed to another interpreter are unwrapped and checked too: prefixes
such as `\rm`, `command`, `env VAR=1`, `sudo -u user`, `nohup`, `timeout`, `xargs`, `wsl`; `bash -c` /
`sh -c` / `su -c`; `powershell`/`pwsh` with `-Command`, a positional command or `-EncodedCommand`
(decoded; an undecodable one asks); `cmd /c`; `eval` / `Invoke-Expression`; text piped into a shell
(`echo '...' | sh`); and targets piped into a delete (`ls ~ | xargs rm -rf`). Shutdown and restart always
ask the user: there is no flag or comment an agent can add to skip that (only a PowerShell `-WhatIf` dry
run or aborting a pending shutdown passes). The strongest finding wins: `deny` over `force_ask` over
`allow`. The portable
`safety_guard` enforces the rules of every OS, so its decision is always the stricter of the two OS
breakers' (a test checks this over the whole corpus).

### Vendored engine

Plugins install as standalone folders, so a hook cannot import from `shared/` at runtime. Each
shared module is vendored instead: a byte-identical copy sits next to the hook
(`plugins/<plugin>/scripts/guard_rules.py`), and `shared/vendor.py` lists which plugins get which
module. Edit only `shared/guard_rules.py`, then run `python3 shared/vendor.py` to refresh the copies.
`python3 shared/vendor.py --check` (run by CI and by `tests/test_hooks.py`) fails when a copy is
missing or differs. Use the same mechanism for any other module shared between plugins.

**Input** (one JSON object on stdin). The guards accept every shape the hosts send, through the
engine's `extract_tool_call`:

| Shape | Tool name | Arguments |
| --- | --- | --- |
| `{"toolCall": {"name": ..., "args": {...}}}` | `toolCall.name` | `toolCall.args` |
| `{"tool_name": ..., "tool_input": {...}}` | `tool_name` | `tool_input` |
| `{"name": ..., "args": {...}}` | `name` | `args` |

`args` may also be a JSON string holding the object. A bare `{"command": "..."}` is read as a
`run_command` call. Shell commands are read from `CommandLine`, `command` or `command_line`; file paths
from `Path`, `TargetFile`, `path`, `target_file` or `file_path`. When a call carries several of these keys,
every one is checked and the strongest decision wins, so a harmless decoy key cannot hide the one the tool
runs. A working directory in `Cwd`, `cwd`, `WorkingDirectory` or `working_directory`, or a `cd` /
`Set-Location` / `pushd` earlier in the same command, that is a protected root makes `.` and `*`
protected targets too (`cd ~ && rm -rf .`).

**Fail closed.** A guard never answers `allow` for something it could not check. An empty or non-JSON
payload, a payload that is not an object or names no tool, a `toolCall`/`args` that is not an object,
a missing or broken `guard_rules.py`, or any exception while checking is answered with `deny` and a
reason that says what went wrong.

**Output**: exactly one JSON line on stdout:

```json
{"decision": "allow"}
{"decision": "deny", "reason": "..."}
{"decision": "force_ask", "reason": "..."}
```

`deny` and `force_ask` always carry a non-empty `reason`. The allow/deny corpus lives in
`tests/hook_cases.json` and runs every case in both the `toolCall` and `tool_name`/`tool_input` shapes;
cases named `bypass-*` are known evasions that must stay closed.

## `SessionStart` boot hooks

**Input**: the host's JSON payload on stdin. The boot hooks read and ignore it.

**Output**: exactly one JSON line on stdout, either the context to inject:

```json
{"injectSteps": [{"systemMessage": {"systemMessage": "<text to add to the session>"}}]}
```

or `{}` when there is nothing to add (no database yet, nothing urgent, or any error). Both
`cortex-memory/scripts/session_boot.py` and `life-os/scripts/session_boot.py` emit this format, and
`tests/test_hooks.py` (`SessionStartContractTests`) parses their stdout against it. Keep boot hooks inside their
`timeout` and never print anything else to stdout; diagnostics go to stderr.
