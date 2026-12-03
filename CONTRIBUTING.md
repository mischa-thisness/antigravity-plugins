# Contributing to Antigravity Plugins

Contributions, bug fixes, portability improvements, and new plugins are welcome!

## Local Setup

1. Clone the repository and enable the repository pre-commit hook:
   ```bash
   git clone https://github.com/mischa-thisness/antigravity-plugins.git
   cd antigravity-plugins
   git config core.hooksPath .githooks
   ```
2. Test installation into an isolated temporary directory without modifying your live `~/.gemini/config/plugins`:
   ```bash
   python3 install.py install --target-dir /tmp/agy-test-plugins
   python3 install.py status --target-dir /tmp/agy-test-plugins
   ```

## Plugin Standards & PR Checklist

Every plugin in `plugins/<name>/` must follow these conventions:

- **Manifest (`plugin.json`):** Include valid `name`, `displayName`, `version`, `description`, `author`, and `"license": "MIT"`.
- **Portable Configs (`mcp_config.json` / `hooks.json`):**
  - Use canonical commands (`python3`, `node`, `npx`) and `${PLUGIN_ROOT}` / `${HOME}` placeholders.
  - Hook commands must name their script as `${PLUGIN_ROOT}/scripts/<hook>.py`, never `./scripts/...`: the host's working directory for hooks is not guaranteed, and a cwd-relative path could run a workspace's own `scripts/` file instead of the plugin's guard. `install.py` rewrites `${PLUGIN_ROOT}` in `hooks.json` to the plugin's absolute install directory, `install.py status` flags any hook script it cannot resolve (`!hook ...`), and CI rejects relative hook script paths.
  - Hook stdin/stdout follows the contract in [`docs/HOOKS.md`](docs/HOOKS.md): `PreToolUse` guards print one `{"decision": ...}` line, `SessionStart` hooks print one `{"injectSteps": [...]}` or `{}` line.
  - Never hardcode OS-specific interpreter paths (`/opt/homebrew/bin/...`, `/usr/bin/python3`, `C:\Users\<user>\...\python.exe`).
- **Zero Hardcoded Personal Data:**
  - Never commit personal emails, private Tailscale `*.ts.net` hostnames, device serials, MAC/RINCON UDNs, 1Password vault/item UUIDs, LAN IPs, or personal usernames.
  - Read user-specific settings from environment variables first, then `~/.config/<plugin>/config.json` (or `config.env`), and ship a `config.example.json` / `config.example.env` template.
- **Cross-Platform Hygiene:**
  - Use LF line endings (`.gitattributes` enforces `* text=auto eol=lf`).
  - Mark shell scripts executable (`git update-index --chmod=+x path/to/script.sh` if committing from Windows).
  - Keep runtime dependencies minimal (prefer Python 3.9+ / Node.js 22+ stdlib wherever feasible). CI runs the full suite on Python 3.9 (Ubuntu) as well as 3.13 (all three OSes), so avoid newer-only APIs such as `Path.write_text(newline=...)`, `match` statements or `X | Y` outside postponed annotations.

## Verification Before Opening a PR

Run the same checks executed by GitHub Actions CI:

```bash
python3 install.py list
python3 install.py install --dry-run
python3 mcp/antigravity_plugins_mcp.py --self-test
python3 -m py_compile install.py mcp/antigravity_plugins_mcp.py $(find plugins -name '*.py')
python3 -m unittest discover -s tests -p "test_*.py"     # hooks, installer, manager, MCP conformance
node --test "tests/js/*.test.mjs"                         # Node.js validator tests
```

The repository tests run against a temporary home directory and never touch your live `~/.gemini/config`.

- **Guard hooks:** all four guard hooks share one rules engine, `shared/guard_rules.py`. Change rules there (never in a plugin's vendored `scripts/guard_rules.py`), run `python3 shared/vendor.py` to refresh the copies, and add allow and deny cases to `tests/hook_cases.json`. See [docs/HOOKS.md](docs/HOOKS.md).
- **Installer path rewriting:** when `install.normalize_for_target` or a plugin's `mcp_config.json` / `hooks.json` changes intentionally, regenerate the golden file with `python3 tests/test_install.py --update-golden` and review the diff.
- **Plugin suites:** plugins with a `tests/` folder (`grokbot-bridge`, `life-os`, `cortex-memory`, `peer-mesh`, `colab-cloud-hub`) run with `python3 -m unittest discover -s plugins/<name>/tests -p "test_*.py"`.

All pull requests are automatically validated across `ubuntu-latest`, `macos-latest`, and `windows-latest` via `.github/workflows/ci.yml`.
