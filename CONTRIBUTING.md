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
  - Never hardcode OS-specific interpreter paths (`/opt/homebrew/bin/...`, `/usr/bin/python3`, `C:\Users\<user>\...\python.exe`).
- **Zero Hardcoded Personal Data:**
  - Never commit personal emails, private Tailscale `*.ts.net` hostnames, device serials, MAC/RINCON UDNs, 1Password vault/item UUIDs, LAN IPs, or personal usernames.
  - Read user-specific settings from environment variables first, then `~/.config/<plugin>/config.json` (or `config.env`), and ship a `config.example.json` / `config.example.env` template.
- **Cross-Platform Hygiene:**
  - Use LF line endings (`.gitattributes` enforces `* text=auto eol=lf`).
  - Mark shell scripts executable (`git update-index --chmod=+x path/to/script.sh` if committing from Windows).
  - Keep runtime dependencies minimal (prefer Python 3.9+ / Node.js 22+ stdlib wherever feasible).

## Verification Before Opening a PR

Run the same checks executed by GitHub Actions CI:

```bash
python3 install.py list
python3 install.py install --dry-run
python3 mcp/antigravity_plugins_mcp.py --self-test
python3 -m py_compile install.py mcp/antigravity_plugins_mcp.py $(find plugins -name '*.py')
```

All pull requests are automatically validated across `ubuntu-latest`, `macos-latest`, and `windows-latest` via `.github/workflows/ci.yml`.
