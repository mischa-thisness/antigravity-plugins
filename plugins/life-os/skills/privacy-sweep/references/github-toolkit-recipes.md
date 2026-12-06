# Curated Cross-Platform Privacy GitHub Toolkit Recipes (Live-Verified Nov 2026)

All tools below were live-verified on GitHub (Nov 2026) and selected for cross-platform macOS (`uv`/`uvx`, `brew`, `go`, `npx`) and Windows 11 (`uv`/`uvx`, `winget`, `go`, `npx`) — **zero Docker required**, **direct CLI/API execution with no third-party SaaS middlemen**.

---

## 0. Built-In Zero-Dependency `life-os` Privacy Helper (`privacy_toolkit.py`)
```bash
# macOS (zsh/bash):
TOOLKIT="$HOME/.gemini/config/plugins/life-os/scripts/privacy_toolkit.py"
PY=python3

# Windows (PowerShell):
# $TOOLKIT = "$env:USERPROFILE\.gemini\config\plugins\life-os\scripts\privacy_toolkit.py"
# $PY = "python"

# 1. Sync live GitHub datasets (JustDeleteMe, JustGetMyData, CA CPPA 603-broker CSV)
"$PY" "$TOOLKIT" sync-datasets

# 2. Instant lookup (deletion URL, export URL, CA DROP status, affiliate family, live Datenanfragen DPO)
"$PY" "$TOOLKIT" lookup "spokeo.com" --live-cdb
"$PY" "$TOOLKIT" lookup "intelius" --live-cdb

# 3. Deterministic RFC 8058 safety gate (dry-run by default; add --execute ONLY after confirmation)
"$PY" "$TOOLKIT" check-rfc8058 --headers-file /tmp/sample_headers.txt

# 4. Read-only 1Password Login metadata audit (never reads passwords!)
"$PY" "$TOOLKIT" audit-1password

# 5. Cross-pillar SQLite deadline & queue check
"$PY" "$TOOLKIT" check-deadlines
```

---

## 1. Data Broker Opt-Out & Exposure Removal
- **Go Local Erasure Daemon + Native MCP (`drumandbytes/delistd`)**:
  ```bash
  go install github.com/drumandbytes/delistd@latest
  ```
- **Go 750+ Broker Email Dispatcher (`digisamroc/eraser`)**:
  ```bash
  git clone https://github.com/digisamroc/eraser && cd eraser && go build .
  ```
- **Python + Playwright CMP/Broker Runner w/ macOS iMessage Alerts (`stephenlthorn/auto-identity-remove`)**:
  ```bash
  git clone https://github.com/stephenlthorn/auto-identity-remove
  ```
- **Local Go 400+ Broker TUI (`ide-digital/nulltrace`)**:
  ```bash
  go install github.com/ide-digital/nulltrace@latest
  ```

---

## 2. Self-OSINT, Exposure Audit, Breaches & Developer Git Self-Doxing
- **Username & Profile PII Dossier (`soxoj/maigret`, 41.2k★)**:
  ```bash
  uvx maigret <username> --top-sites 500 --json simple
  ```
- **Modern Email + Username Oracle w/ Native MCP (`kaifcodec/user-scanner`, 5.7k★ — replaces stalled `holehe`)**:
  ```bash
  uvx --from "user-scanner[mcp]" user-scanner --help
  ```
- **Google Public Footprint Self-Audit (`mxrch/GHunt`, 19.9k★)**:
  ```bash
  uvx ghunt email <your-gmail@gmail.com>
  ```
- **Breach & Infostealer-Log Sweep (`wKovacs64/pwned` + `vflame6/leaker`)**:
  ```bash
  npx pwned pw <password-check-k-anon>
  go install github.com/vflame6/leaker@latest
  ```
- **Developer Git History Secret & Self-Doxing Audit (`gitleaks` + `trufflehog` + `MailAccess`)**:
  ```bash
  # macOS / Linux:
  brew install gitleaks trufflehog
  # Windows (WinGet / Scoop):
  # winget install --id Gitleaks.Gitleaks -e
  # scoop install gitleaks trufflehog
  gitleaks detect --source /path/to/repo --verbose
  trufflehog git file:///path/to/repo --no-verification
  uvx mailaccess <your-email>
  ```
- **Turnkey Multi-Tool Self-OSINT MCP Suites**:
  - `uvx clearfront` (`scottmartinanderson/clearfront`)
  - `uvx osint-toolbox-mcp` (`renkagod/osint-toolbox-mcp`)

---

## 3. Social Media, UGC, Git History & File Metadata Scrubbers
- **Multi-Platform Desktop Scrubber (`lockdown-systems/cyd`)**: X, Bluesky, Facebook, Reddit (archive-backed).
- **Reddit Overwrite-Before-Delete (`andrewbanchich/shreddit`)**: Rust CLI supporting `--gdpr-export-dir` (bypasses 1,000-item API cap!).
- **Discord Safe Scrubber (`pratherbytecraft/discrub`)**: Chrome/Firefox extension importing Discord Data Package ZIP with v2.1.4+ anti-ban pacing.
- **Git Email/Author Rewrite (`newren/git-filter-repo`, 13.5k★)**:
  ```bash
  # macOS / Linux:
  brew install git-filter-repo
  # Windows (uv / pip / Scoop):
  # uv tool install git-filter-repo   # or: scoop install git-filter-repo
  # Always run on a fresh mirror clone; remember closed GitHub PRs need GitHub Support GC!
  ```
- **Layered File Metadata Scrubbing (`exiftool` + `mat2`)**:
  ```bash
  # macOS / Linux:
  brew install exiftool mat2
  # Windows (WinGet / Scoop + uv):
  # winget install --id OliverBetz.ExifTool -e   # or: scoop install exiftool
  # uvx mat2 sensitive_document.pdf              # (or run mat2 inside WSL2 for full Poppler/Cairo support)
  exiftool -all= photo.jpg
  mat2 sensitive_document.pdf   # Deep Poppler/Cairo re-render (non-reversible PDF sanitization)
  ```

---

## 4. Email Spam, RFC 8058 Unsubscribe, Declarative Filters & Fastmail Alias Hygiene
- **Declarative Git-Managed Gmail Filters (`mbrt/gmailctl`, 2.2k★)**:
  ```bash
  # macOS / Linux:
  brew install gmailctl
  # Windows (Go / Scoop):
  # go install github.com/mbrt/gmailctl/cmd/gmailctl@latest
  gmailctl download && gmailctl diff && gmailctl apply
  ```
- **Safety-First Fastmail RFC 8058 CLI (`cboone/fm` — no send/delete, DKIM `h=` + SSRF verified)**:
  ```bash
  go install github.com/cboone/fm@latest
  ```
- **Fastmail Masked Email CRUD + Leak Auditor (`dvcrn/maskedemail-cli` + `wheelercj/email-linter` + `radiosilence/fastmail-cli`)**:
  ```bash
  go install github.com/dvcrn/maskedemail-cli@latest
  go install github.com/wheelercj/email-linter@latest
  ```
- **Cross-Provider Filter Compiler (`raineorshine/email-filter-builder` -> Gmail + Sieve from 1 JSON)**:
  ```bash
  npx email-filter-builder --help
  ```
- **Newsletter-to-RSS Bridge w/ Auto RFC 8058 Unsubscribe (`juherr/kill-the-news`)**: Deploy free on Cloudflare Workers under a custom subdomain.

---

## 5. Offline Account Discovery & Vault/Browser Audits
- **Local SayMine Alternative w/ HIBP + GDPR Drafts + MCP (`wslyvh/paperweight`, 559★)**: macOS app / source build.
- **50GB+ Google Takeout `.mbox` Account Miner (`dcarrero/mboxshell` or `queelius/mail-memex` MCP)**:
  ```bash
  # Query local Takeout MBOX offline for historical signup/welcome/receipt emails
  uvx --from "git+https://github.com/queelius/mail-memex" mail-memex --help
  ```
- **Apple Hide My Email Auditor (`glizzykingdreko/icloud-hme`)**:
  ```bash
  uvx icloud-hme --help
  ```
- **Local Browser Saved-Login Audit (`moonD4rk/HackBrowserData`, 14.7k★)**:
  - **CAUTION:** Output includes plaintext credentials/cookies — run strictly for self-audit and remove immediately afterward via `/usr/bin/trash` (macOS), Recycle Bin via PowerShell `Microsoft.VisualBasic.FileIO.FileSystem::DeleteFile(..., 'SendToRecycleBin')` (Windows), or secure shred (`sdelete` / `shred`)!
