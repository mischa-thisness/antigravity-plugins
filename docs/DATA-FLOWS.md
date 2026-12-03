# Personal data flows

Several plugins index personal data (mail, messages, notifications, legal and debt cases, memories). This page
lists what each one collects, where it is stored, where it is copied, what leaves the machine, and the switches
that limit it. Defaults are the conservative choice unless noted.

## At rest

| Store | Written by | Holds |
| --- | --- | --- |
| `~/.gemini/cortex/life_os.db` (`LIFE_OS_DATA_DIR`) | life-os | To-dos, obligations and accounts ("vault" cards), the correspondence index (Fastmail, Gmail, Beeper, Keep, Drive, Calendar: sender, recipients, subject, up to 4000 characters of body), agent runs and their results, cleaner decisions |
| `~/.gemini/cortex/cortex.db` | cortex-memory, agency-engine, grokbot-bridge | Memories, standing intents, entity graph, report index |
| `~/.gemini/cortex/privacy_cases.db` (`PRIVACY_COUNSEL_DATA_DIR`) | privacy-counsel | Broker cases, account inventory, debt-collector cases, OSINT findings |
| `~/.config/antigravity-bridge/` | grokbot-bridge | Job queue with prompts and answers (`jobs.db`), research reports, webhook routines, logs |
| `~/.config/antigravity-mesh/` | peer-mesh | Activity log with command output previews (`activity.db`), peer inbox, credentials |
| `~/.local/state/pixel-bridge/audit.jsonl` | pixel-bridge | Tool audit trail (message bodies and commands redacted) |
| `~/Documents/Antigravity-Reports/<host>/` (`ANTIGRAVITY_REPORTS_DIR`) | grokbot-bridge, cortex-memory | Copies of research reports, often inside a cloud-synced folder |

None of these stores are encrypted by the plugins. On macOS and Linux they are owner-only (`0600` files in `0700`
directories, see [SECURITY.md](../SECURITY.md)); on Windows the user profile ACLs protect them. Full-disk encryption
(FileVault, BitLocker, LUKS) is the at-rest protection to rely on.

**One-time codes.** Life OS masks OTP-like codes (a 4-8 digit code in text that mentions a code, PIN, verification or
sign-in) in subjects, bodies and message metadata before it stores them, so they are not synced to peers or read
into agent context. Set `LIFE_OS_KEEP_OTP_CODES=1` to store them unmasked. Pixel Bridge masks the same pattern in
notifications and in `pixel_sms_list` results, and reads ADB notifications without `--noredact` unless `unredacted_notifications` is `true` in
`~/.config/pixel-bridge/config.json`.

**Retention.** Correspondence rows are kept until you delete them. Set `LIFE_OS_CORRESPONDENCE_RETENTION_DAYS`
(for example `180`) to drop older rows after each ingest; rows linked to a to-do are kept. Set the same value on
every peer, or peer sync brings pruned rows back.

## Between your machines (Peer Mesh)

| Flow | What travels | Limit it with |
| --- | --- | --- |
| Life OS peer sync (`life_sync.py`) | To-dos, vault cards, correspondence (body capped at 1800 characters), agent runs, cleaner state | `LIFE_OS_SYNC_EXCLUDE=correspondence_index,obligations_and_accounts` keeps those tables on this machine (neither sent nor accepted) |
| Cortex sync (`cortex_sync.py`) | Memories, intents, entity graph, report index; profile docs are staged for review | Scoped mesh credentials (`--scopes`, `--file-roots`) |
| Life OS Beeper fallback | Up to 1000 recent chat messages read from a peer's Beeper database through `/v1/exec` | `LIFE_OS_PEER`, peer flags `"beeper": false` |

Sync traffic runs over the mesh daemon (HTTPS through `tailscale serve`, bearer-authenticated). Staging files on
the receiving peer are owner-only and deleted after the merge.

## Off your machines

| Flow | Destination | What is sent | When |
| --- | --- | --- | --- |
| Grok Bot webhook callback | The routine's host (allowlisted) | Job title, up to 3000 characters of the agent's answer, job metadata | Only when the run names `notify_routine` (MCP) or `--notify-routine` (CLI). `AGY_BRIDGE_DEFAULT_NOTIFY_ROUTINE=<routine>` restores the old "every async job" default |
| OSINT sweep (`weekly_osint_sweep.py`) | XposedOrNot, Hudson Rock, HIBP, Serper | Your email addresses; full name and city (Serper) | Only with `--allow-third-party` for that run, or `PRIVACY_OSINT_ALLOW_THIRD_PARTY=1` for a sweep you schedule yourself. Without it the report lists what would have been sent. WHOIS/RDAP lookups of your own domains always run; maigret runs only with `--run-maigret` |
| Mail and message ingest | Fastmail, Gmail, Google Drive and Calendar APIs, Beeper Desktop | Your credentials and queries | Each `life_ingest.py` run, for the sources selected |
| Agent runs | Your agent host's model provider | Prompts, including linked mail or message text | Each run you or a schedule starts |

Report a flow that is missing here as a documentation bug.
