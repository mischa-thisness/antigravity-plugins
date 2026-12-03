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

**Input** (one JSON object on stdin). The guards accept every shape the hosts send, through one
`extract_tool_call` helper that is identical in all four guards (a test keeps the copies in step):

| Shape | Tool name | Arguments |
| --- | --- | --- |
| `{"toolCall": {"name": ..., "args": {...}}}` | `toolCall.name` | `toolCall.args` |
| `{"tool_name": ..., "tool_input": {...}}` | `tool_name` | `tool_input` |
| `{"name": ..., "args": {...}}` | `name` | `args` |

Shell commands are read from `CommandLine`, `command` or `command_line`; file paths from `Path`, `TargetFile`,
`path` or `target_file`.

**Output**: exactly one JSON line on stdout:

```json
{"decision": "allow"}
{"decision": "deny", "reason": "..."}
{"decision": "force_ask", "reason": "..."}
```

`deny` and `force_ask` always carry a non-empty `reason`. The allow/deny corpus lives in
`tests/hook_cases.json` and runs every case in both the `toolCall` and `tool_name`/`tool_input` shapes.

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
