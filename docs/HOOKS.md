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

All four guards are thin wrappers around one rules engine, `shared/guard_rules.py`:

| Hook | Plugin | Scopes it enforces |
| --- | --- | --- |
| `safety_guard.py` | `agency-engine` | `any`, `posix`, `macos`, `windows`, `self` |
| `circuit_breaker.py` | `macos-control` | `any`, `posix`, `macos`, `self` |
| `circuit_breaker.py` | `windows-control` | `any`, `posix`, `windows`, `self` |
| `beeper_guard.py` | `beeper-bridge` | `beeper` |

The engine holds one rule table (`RULES`: id, kind, scope, decision, regexes, reason) over shell
commands, file paths and MCP tool names, plus structural checks that need the command split into
clauses (recursive deletes of protected roots, `find -delete`, `rsync --delete`, drive formats,
shutdown/restart). The strongest finding wins: `deny` over `force_ask` over `allow`. The portable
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
