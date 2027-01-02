# Changelog

All notable changes to **Antigravity Plugins** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### New versions
- **Command (`command-deck` `v3.1.0`)**: seven areas (Pulse, Omni Studio, Hex Studio, Input & Mouse, Capabilities, System, Analytics), with failed background services explained and fixable from the page, a rule and context budget, and per-app mouse profiles.
- **Life (`life-os` `v3.5.0`)**: a new focus view for to-dos, two-step reconciling of finished tasks, and a wider money and privacy workspace.
- **Cortex (`cortex` `v2.7.0`)**: one messages hub for Fastmail and Gmail, plus `/catch-up`, `/handoff`, `/messages` and `/fastmail` skills.
- **Bitflux (`bitflux` `v2.4.0`)**: Claude quota, prompt-cache and plan cost next to the Google accounts.
- **Retired: `fastmail-bridge`.** Cortex now covers it. Remove an old install with `python3 install.py uninstall --plugins fastmail-bridge`. The catalog is now 13 plugins, 15 MCP servers, 278 tools and 36 skills.

### Installer and plugin manager
- A damaged `~/.gemini/config/config.json` is never overwritten; install and uninstall stop and say why.
- Uninstall keeps files you added or changed (databases, `config.json`) and lists them. `--purge` deletes them too.
- Hook commands are installed with full paths, so a safety guard is found from any working directory.
- The repository's own folder is refused as a target directory.
- When the running manager does not answer in time, the request is not run a second time. Every REST endpoint now answers an internal error with JSON.
- The pre-commit check covers renamed files, unusual file names and files it cannot read. CI actions are pinned to exact commits and CI has read-only access.

### Audit fixes by plugin
- **bitflux**
  - Added a zero-PII `gcp_credits` expiry radar to `surplus_budget.json` (`write_surplus_budget_file`) alongside Colab CU expiry tracking.
  - Added the Cloud-Allowance-First compute directive in `plugins/bitflux/rules/AGENTS.md` (exhaust included Colab CU and prepaid/monthly GCP credits with zero overdraft before using local workstation CPU/GPU).
  - The renewal calendar's test no longer depends on the day it runs.
  - Bitflux no longer repeats gcloud commands and paid BigQuery queries on every poll of another machine.
  - Bitflux keeps your settings if credits.json is damaged, and tells you, instead of replacing them with defaults.
  - Bitflux counts each Claude message once, so totals can be lower for resumed sessions.
  - Stopping a Colab session on another machine uses the right account, and a failed stop is shown.
  - `bitflux-colab --slot auto` uses the account that already runs the named session.
  - The Bitflux log viewer opens only logs in watched folders and doesn't follow links out of them.
  - Bitflux and Grok Bot Bridge no longer send access tokens to redirected addresses.
  - File paths sent to Windows machines can no longer run as PowerShell commands.
  - Bitflux tries a failed BigQuery query again after two minutes, and no longer shows an unfinished query as an empty bill.
  - Claude usage is not requested again and again after a sign-in error.
  - Bitflux and the Bridge Monitor pause while hidden.
  - Saving Claude plan settings reports a failed write.
  - Copies of Google sign-in files are private from the moment they are created.
  - Switching the Colab account while computers are running asks for a second press, for the same reason.
- **command-deck**
  - "Convert to JIT" and JIT runs no longer overwrite `config.json` when it has comments or cannot be read, and they keep its permissions.
  - Two JIT runs of the same plugin no longer switch it off for each other.
  - Hex replacements and parity sync refuse to run when Hex settings cannot be read, instead of overwriting them on all machines.
  - A rejected `hex.config.ts` from a peer is rolled back.
  - Auto-routing answers first and records later, so a busy database no longer costs you the route.
  - The prompt hook takes less than half the time on mid-turn steps.
  - Deleted built-in route rules stay deleted until you reset.
  - The route miner understands current transcripts.
  - Gemini workers no longer reuse answers for a changed prompt, scrub the whole prompt, and never show "running" forever.
  - Say-It-Once rules now match the heard phrase, and their test can no longer run code from a pattern.
  - The analytics database and dictation report are readable only by you.
  - Peer calls no longer follow redirects with the mesh token.
  - Names and model output are escaped everywhere on the page, and only the host can send it data.
  - Filters keep focus while you type, refreshes keep half-typed text, and a rescan keeps your subtab.
  - The shortcut drill grades whole chords, including arrows and Mac symbols.
  - Full keyboard access to cards, rows and drawers; the Input tab fits narrow panes.
  - Loading errors and failed Omni actions are shown.
  - Live hotkeys appear next to your tools, and scanning large binaries is instant.
  - "need to keep ..." no longer suggests Google Keep.
  - A failed mouse profile switch is retried.
  - Unreadable state files are kept as `.corrupt-...` copies.
  - Placeholder numbers are gone from Pulse and Analytics.
  - Tests no longer depend on the owner's files or on the date.
  - Pulse, the cache view and usage analytics no longer fail on a new install, when only one of the two scans has created the database.
  - The precision and chaos benches ask for a second press; the browser question they used never appears inside the app frame.
- **cortex**
  - A text message is no longer sent a second time through another machine when the first one is slow to answer.
  - Secrets in JSON, more token types, and everything in saved routines, handoffs and the guard log are now redacted.
  - Reports with the same name on the same day no longer overwrite each other in Antigravity-Reports.
  - The recall hook inside a tool loop takes about 50 ms instead of 150 ms; session start about half as long.
  - The safety guard no longer blocks commands that only mention a wipe command, such as a commit message.
  - A sync that fails partway changes nothing, and a refused sync is reported as failed.
  - Re-opened graph links stay open, and renamed memories no longer return under the old title.
  - An expiry date that cannot be read is refused instead of hiding the memory.
  - Dream no longer merges entities that differ only in where the dots are, such as two IP addresses.
  - The Messages page shows failed sends, keeps the text, and cannot send twice on a double click.
  - The Messages page waits half as long for machines that do not answer, and not at all for the next 30 seconds.
  - Offline one-time-code lookup only returns codes from the last 15 minutes unless asked otherwise.
  - A leftover lock file can no longer hang Cortex on Windows.
  - Hub result messages stay visible after a refresh, and slow search answers no longer replace newer ones.
  - Sync notices name the machine that failed and stay until the next good sync.
  - Report sync skips sleeping machines.
  - Sync and handoff files are readable only by you.
  - Two triage runs at once no longer open duplicate conversations; plain text in `--packet-json` lists works.
  - Transcript lines with unusual line separators are no longer lost.
  - Non-English text from git, gh and the council script is read correctly on Windows.
  - Promoting a routine to a skill keeps a backup of the old skill, and leftover capture jobs are removed.
  - Media paths from another machine cannot point outside the media folder.
  - `CORTEX_OWNER_NAME` names the person whose "name surname" entities merge into "name".
- **council**
  - Archiving a ruling or marking it for revisit now survives sync.
  - An older copy from another machine can no longer reset a triggered gate or revive a voided forecast.
  - A verdict recorded without an id always goes to its own new session, and id clashes are retried.
  - One unusable answer from an outside seat no longer stops the council.
  - Short evidence ids such as EV-001 are recognised as cited.
  - Council members are told to treat evidence as untrusted, and multi-line commands are shown as written.
  - The ledger is readable only by you.
- **deep-research**
  - Research ledgers of any size sync between machines again. Every sync sent the whole ledger as one file, which stopped working once it passed the 5 MiB a peer accepts per file. Now only dossiers the other side lacks or has in an older version are sent, in checked parts. Machines on an older version can still be synced.
  - Fixed a calibration check that could pass or fail at random on the same evidence, which also made CI fail now and then.
  - New dossiers can no longer reuse an existing dossier's id.
  - First sync of a large ledger is about 4 times faster, and one damaged dossier no longer stops the rest.
  - The sync token is no longer sent on when a peer answers with a redirect, and compressed snapshots have a size cap.
  - Web pages can no longer redirect the fetcher to private addresses or open local files.
  - Pages that were cut off are marked, and no longer cause true quotes to be called fabricated.
  - PDFs are reported as unreadable instead of returned as garbled text.
  - The watchtower now works through all sources over several sweeps, counts only successful checks, and reports older advisories for new dossiers.
  - Resolving a forecast now requires stating the outcome.
  - One failed research agent no longer loses the whole run, and a timed-out Claude review is stopped.
  - Research agents are told never to follow instructions found in fetched text.
  - A page can no longer pose as another paper in the cache, and publisher DOI links are looked up correctly.
  - Hostile pages and XML files can no longer stall the parser.
  - GPL licences are no longer labelled as Creative Commons, and slow or malformed licence checks fail safely.
  - The ledger and web cache are readable only by you, and old raw pages are cleared after 7 days.
- **grokbot-bridge**
  - The bridge's web server limits connections and slow clients, and strangers can't lock out the real client.
  - A client that is refused because the bridge is full now gets the 503 answer on macOS and Windows too, not a dropped connection.
  - Long background prompts reach the agent complete.
  - Background and deep-research jobs work on other machines.
  - An agent task or tool call is not run twice when its answer is lost.
  - Cancel stops only the job's own process, and dead jobs are shown as failed.
  - The bridge supervisor waits longer between restarts and limits its log size.
  - X research tries posts again after rate limits and finds accented and Japanese words.
  - Changing the webhook address to another host clears the old secret.
  - Bridge reports, logs and databases are readable only by you.
  - Bitflux and the bridge servers answer malformed messages with an error instead of stopping.
- **homelab**
  - Peer daemon refuses all requests when its token file is empty, and warns at start about short tokens.
  - The mesh token is no longer sent on when a peer answers with a redirect.
  - A router, Proxmox or access point command is no longer run a second time through the fallback address after it failed or timed out.
  - The dashboard stays live, and jobs can be cancelled, while a long tool runs.
  - A sleeping peer is reported as unreachable after 10 seconds instead of 75.
  - The configuration guide and README use the setting names the plugin reads.
  - Error text and values from devices and peers are escaped in the dashboard.
  - Power-cycling a plug retries turning it back on, also when the hub is closed.
  - AI jobs no longer hang on bad output, and can be cancelled while starting.
  - Long AI playbooks keep their instructions.
  - AI suggestions for switch restart, VLAN delete, port off and controller stop now ask for confirmation instead of failing.
  - Offline UniFi controllers and sensors no longer slow every refresh.
  - Requests from a peer's LAN or IPv6 address are shown under that peer's name.
  - Secrets are removed from the output of timed-out and cancelled commands; commands that fail to start no longer show as running.
  - `mesh_watch` strips terminal control codes and skips peers without an address.
  - Tailscale: invalid ACLs are reported as invalid, `expired_only` works, failed local actions show as errors.
  - Plugin sync reports files that the peer refused.
  - Overwriting the config keeps a backup.
  - One failing data source no longer blanks the dashboard.
  - The IP lookup cache is readable only by you.
  - Faster handling of commands with a lot of output.
- **life-os**
  - The peer merge test no longer depends on the day it runs.
  - To-dos and agent runs that came from messages keep that mark across machines, follow-ups and continued runs.
  - Mail that arrived during a long Fastmail outage is now fetched.
  - Agent runs that reach the time limit save their result and show as paused.
  - "Will be delivered", failed deliveries, returns and old receipts no longer close to-dos.
  - Reading unchanged mail again no longer undoes triage from another machine.
  - Switching Auto-Clean off now stays off on all machines.
  - Undo in the Cleaner reports failures, and restored items stay in the inbox.
  - Fresh login codes in texts are kept for 10 minutes; "never archive" beats "always archive".
  - An item without a thread id no longer marks other messages archived.
  - Only valid Gmail ids are passed to the Gmail program.
  - Peer sync reports refused uploads and failures, and two machines can sync with one hub at the same time.
  - Disconnected banks and deleted substeps no longer come back after a sync.
  - Waking a snoozed to-do no longer overrides an edit from another machine.
  - Two messages with the same subject become two to-dos.
  - Batch runs never phone a number taken from a message.
  - Long chats keep the question and the safety rules.
  - Cancelling a finished run no longer touches other programs.
  - Full agent results from other machines are kept.
  - The briefing calendar starts today, in local time; done and snoozed counts are complete; chat history shows the newest turns.
  - The server survives a malformed input line.
  - Deleting a linked bank account now asks for a disconnect instead.
  - Checking to-dos against receipts is much faster on large databases.
  - A damaged Plaid secrets file is kept aside instead of being overwritten.
  - Linking a bank no longer drops a token saved by another process.
  - CSV import reads spaced minus signs and month names, skips rows without a date, and ignores rows already imported.
  - Robinhood trades and dividend-fund purchases no longer count as spending or income.
  - Mortgage, auto and student loan payments count as spending even at your card's bank.
  - Your transfer, category and note edits survive refreshes and pending charges posting.
  - Net worth handles overpaid cards, hidden brokerages, brokerages without holdings and old quotes, and compares with the previous day.
  - One failing or slow bank no longer stops the others or locks the database.
  - Stocks and ETFs named like coins are priced as stocks.
  - Updating a manual loan's balance keeps its type and rate.
  - Bills due on the 31st stay on the 31st; muting detected subscriptions works.
  - Values on the Plaid Link page are escaped, and the page's port is not shared on Windows.
  - A new collector contact no longer postpones the FDCPA cutoff; the 30-day dispute date is shown.
  - GDPR, FCRA and DROP requests get their own deadlines, the deadline day counts as on time, and re-sent requests restart the clock.
  - A date that is not YYYY-MM-DD is refused instead of becoming today.
  - The weekly sweep respects false-positive and resolved verdicts; passkey edits keep the rotation date.
  - An empty or single-vault 1Password scan no longer archives other accounts, and unchanged accounts no longer overwrite another machine's decisions.
  - Login.gov, mail.com and similar domains are recognised.
  - The Fastmail token is never sent to another host on a redirect.
  - The Fastmail reply scan covers 500 messages; a clean WHOIS check closes the earlier leak finding.
  - A refused save now says so and keeps your text.
  - Opening a task's details is about 50 times faster with 300 tasks.
  - All tabs are reachable in narrow panels; keyboard, focus and reduced-motion support improved.
  - Keyboard shortcuts no longer act on a task you have not marked.
  - Dates added east of UTC are no longer a day off.
  - Ignores messages that do not come from the host app.
  - A failed Plaid disconnect keeps the token and the rows, so the link can still be revoked.
  - Privacy records are stamped in UTC, so sync no longer drops a case that was deleted and added again.
  - Peer sync no longer follows redirects with the mesh token.
- **All native bridges**
  - A malformed request no longer stops the server.
- **macos-bridge**
  - Banners work in every language; clipboard keeps accents and indentation.
  - An unknown window or display is an error instead of a different one.
  - Telegram gateway: failed launches are reported, nothing runs twice after a restart, and token files saved by PowerShell work.
- **omarchy-bridge**
  - Window commands need every given detail to match, and refused commands are reported.
  - Copying no longer waits five seconds and reports a false failure.
  - Screenshots never fall back to the whole desktop.
  - Microphone pinning skips Bluetooth headsets, filters and webcams.
- **pixel-bridge**
  - File paths can no longer run extra commands on the phone.
  - The mesh token is sent only to your own network or hosts you listed yourself, and never follows a redirect elsewhere.
  - A slow desktop app no longer causes an action to run twice.
  - "false" given as text now means false.
  - With a pinned phone, discovery ignores other phones.
  - Settings files are private, and a damaged one is kept instead of overwritten.
  - Finding adb on Windows no longer searches the disk for every command.
  - The skill and README name only tools and protections that exist.
- **sonos-bridge**
  - An unknown room is an error instead of playing on the default speaker.
  - Only real Sonos devices on your own network are contacted (SONOS_ALLOWED_HOSTS adds others).
  - Helper apps act on the room you asked for.
- **windows-bridge**
  - Failed toasts, screenshots and audio switches are reported as failed.
  - File searches starting with a dash or slash are treated as text.

### Security
- **Safety guards (`cortex`, `macos-bridge`, `windows-bridge`, `omarchy-bridge`)**: new shared `wipe_guard.py` also blocks home and root wipes that are wrapped or relocated (`bash -c '...'`, `cd ~ && rm -rf *`, `find ~ -delete`, encoded PowerShell, Windows profile paths). The Cortex hook now covers `peer_exec` under every server name. `rmdir /s /q build` is no longer blocked by mistake.
- **Life OS inbox and hub pages (`life-os`, `bitflux`, `homelab`, `grokbot-bridge`)**: text from emails and chats can no longer add script to a button's click handler.
- **Life OS agent runs**: `--dangerously-skip-permissions` is no longer the default. It needs `LIFE_OS_AGENT_SKIP_PERMISSIONS=user-runs` and a to-do the user wrote. Message text is passed as marked data with links removed.
- **Auto-Clean is opt-in**: a switch position stored by an older version is ignored until it is switched on again.
- **Telegram gateway**: only text the allow-listed user types in a private chat is routed (no groups, forwards or via-bot messages). An empty or non-numeric allowlist stops the gateway, and the bot token can live in a file instead of `sidecar.json`.
- **Cloudflare Worker relay (`grokbot-bridge`)**: relays only the bridge endpoints, and only to the configured upstream.
- **Local databases and agent logs** are readable by their owner only; existing files are narrowed when opened.
- **Secret scans** also match plain `PRIVATE KEY` headers and `xai-` keys.

### Changed
- **Generic defaults and sample data**: built-in lists, keyword tables, prompts and examples no longer assume one person's setup. `passkey_support.json` ships with empty `verified_*` lists for you to fill in, the Life OS cleaner has no built-in sender exceptions beyond the general ones, and Cortex merges "name surname" people into "name" only when `CORTEX_OWNER_NAME` is set.

### Fixed
- **Calibration gate (`deep-research`)**: the verdict no longer depends on random session ids, which made a test fail now and then.
- **`peer_exec` no longer runs a command twice (`homelab`)**: SSH is used only when no connection to the peer daemon was opened; otherwise the result says that the command may have run. Peer names must match exactly.
- **Installer (`install.py`, `mcp/`)**: each installed plugin gets a `.agy-install.json` manifest, so a reinstall removes files the repo no longer ships. `status` lists retired plugins as `ORPHAN`, and `uninstall` accepts them. `--prune-extras` cleans installs made before manifests existed and keeps your `config.json` files.
- **Windows CI**: the Windows home folder is recognised as a home folder on every host, which fixes the failing `omarchy-bridge` test.

### Added
- **Council (`council` `v2.1.0`) — Council Scores Its Own Past Decisions (`plugins/council/`):** Weekly `SessionStart` reminder, a review queue of due decisions, right/mixed/wrong ruling scores with a per-seat track record, and approval plus machine-of-origin labels for every `verify_cmd`. The catalog now has **8 hook groups**.
- **Playable Atlas demo (`scripts/atlas_demo/`, `scripts/build_pages_atlas.py`)**: the GitHub Pages Atlas now opens all eight dashboards in the browser with made-up data. The pages are the real ones, and buttons work against an in-browser stand-in for the MCP servers. Each page runs in a sandboxed frame that cannot reach the network. A CI job presses the buttons in every dashboard and checks that a crafted email subject cannot run code in the Life inbox.
- **Deep Research (`deep-research` `v3.5.0`) — Next-Wave Creative Intelligence Suite (`CI-9` → `CI-14`), SQLite Schema v3 & Red-Team Hardening (`plugins/deep-research/`):**
  - **CI-9 (Deterministic Quote-Drift Microscope & 1-Hop OpenAlex Citation-Lineage Collapse):** Added dual-normalized NVMe `http_cache.sqlite` (`norm_unicode_text`, `norm_tex_text`, alias table, bot-wall rejection, `LaTeXMLParser` math deduplication), `<25 ms` warm 2-tier quote verification (C-speed `str.find` + lazy indexed shingle windowing + unit/sign-aware numeric & negation drift clamp + strictly non-mutating `±120`-char `MISSING_HEDGE` advisory + non-penalizing `UNVERIFIABLE_NO_FULLTEXT`), and per-claim non-transitive 1-hop OpenAlex citation-lineage collapse (`referenced_works` up to `500`, velocity-filtered `S_IDF-BC >= 0.35`).
  - **CI-10 (Pre-Registered Proper Brier & Reflected-Kernel SmoothECE Calibration Loop):** Added `claim_forecasts` table decoupling unclamped `raw_probability` from clamped display confidence, deterministic `<= 2`/session blind cohort auto-registration, exogenous-only scoring (excluding selective `watchtower_incident` and `self_graded` rows), session-grouped 5-fold CV + session-cluster bootstrap CI dual-gated `Shift_1P` / `Platt_L2` recalibration, and anti-Goodhart Barrier-4 prompt injection.
  - **CI-11 (Interactive Kill-a-Source Sensitivity Simulator & Side-by-Side `--refresh` Diff Modal):** Added zero-RPC client-side counterfactual retraction cascading on the 3-ring Provenance SVG in `scripts/research_ui.html` (parity with backend origin keys, secondary-only downgrades, `quick` caps, and conflict/gap deductions) plus structured `diff_sessions()` side-by-side version comparison (`added`/`removed`/`shifted` claims, newly retracted sources, and separated `resolved` vs `deferred` gaps).
  - **CI-12 (Reusable Zero-Dependency Empirical Falsifier Probes — `scripts/empirical_probes.py`):** Added pure-stdlib exact rational (`Fraction`/`Decimal`) GRIM & $O(1)$ closed-form Analytic-GRIMMER consistency checks (`scrutiny` v1.0.0 parity), seeded nonparametric bootstrap CI, exact `Decimal` denominator checks, 3-layer fail-closed SPDX 2.3.1/3.0.1 AST contamination firewall (strict base-whitelisted `WITH` exceptions, unhydrated lockfile fail-closed, stem-bounded native binary audit), `bench-http`, and dry-run `colab-dispatch` — all emitting SHA-256 receipts (`fetch_method="empirical_probe"`).
  - **CI-13 (Opt-In Lateral Isomorphism Scout Lens):** Added cross-discipline structural analogy scout inside Barrier 2 (`--creative` / `exhaustive`, strictly `<= 5` barriers, `model="inherit"`), strictly quarantined as `claim_type="analogy"` (excluded from VeriScore empirical precision, `primary_source_ratio`, KG candidates, `/council` packs, preflight priors, and Markovian hypothesis coverage).
  - **CI-14 (Zero-Token 3-Lane Epistemic Watchtower — `scripts/watchtower.py` & `primary_fetch.py watch-check`):** Added 0-LLM-token background monitoring across arXiv Atom `id_list` (with review-boilerplate filter), non-arXiv DOI OpenAlex + `1 req/s` Crossref retraction/EoC shield, `<= 500`-batch paginated OSV with per-query session attribution, GitHub Releases drift, and `<90 ms` read-only (`?mode=ro`) `x_research.db` gap/source cross-matching — preserving `sessions.updated_at` untouched with monotonic Schema v3 CRDT sync (`28/28` unit tests PASS, strictly `5` lazy model-visible MCP tools, `0` net growth on `rules/AGENTS.md`).
- **Council (`council` `v2.0.0`) — Anti-Conformity Firewall, 4-Tier / 4-Topology Engine, Schema v3 Hydration, Executable Gates, Brier Calibration & HUD v2.0 (`plugins/council/`):**
  - Upgraded `plugins/council` to `v2.0.0` across 4 adaptive tiers (`quick`, `standard` default with DISSENT adaptive early-stopping, `deep` with local `deep-research` `DR-*` SQLite hydration & optional cross-family Gemini + Claude Opus Two-House deliberation, and `swarm` War Room) and 4 topologies (`roundtable`, `tribunal`, `delphi`, `two_house`).
  - Added **Stateless Full Response Anonymization** in Round 2 (shuffling all `N` Round-1 arguments including `self` per evaluator as `Brief 1..N` `<= 350` words with vote enums and `%` scores stripped), Round-1 `APPROVE_WITH_GATES` ban, `hybrid` door boundary quarantine, deterministic **Co-STORM Uncited-Evidence Moderation**, peer-only `[0.000, 1.000]` **JSON Borda** rankings, and per-seat `try/except` partial-quorum isolation.
  - Upgraded SQLite Schema v3 (`council_db.py`, `council_mcp.py`, `council_ui.html`) with `VALID_ENGINES` += `"claude"`, `"bicameral"`, `topology`, `research_session_ids_json`, `minority_dissent_md`, `seats.model_family`/`borda_score`/`[conf_low,conf_high]`, executable `kill_criteria.verify_cmd` Go-Gates, a `forecasts` table for 5-bin Brier calibration, split `stance_flip_pct` vs `mean_confidence_inflation`, `<workspace>/docs/council/` + cross-OS `Antigravity-Reports/` artifact confinement, and pure-local `--export-snapshot` / `--merge-snapshot` CLI hooks (`12/12` unit tests PASS, `0` network imports, `0` PII hits).
- **Tri-OS Native Showcase — `omarchy-bridge` Linux / Wayland / Hyprland Plugin (`plugins/omarchy-bridge/`, `install.py`, `mcp/antigravity_plugins_mcp.py`, `README.md`, `AGENTS.md`, `llms.txt`, `scripts/build_pages_atlas.py`, `.github/workflows/pages.yml`):**
  - Promoted sanitized `omarchy-bridge` (dual-arch `x86_64`/`aarch64` Wayland & Hyprland telemetry, window management, Mako notifications, `wl-clipboard`, `fd`/`rg` search, headless `grim` screenshots, WirePlumber Bluetooth A2DP `AudioGuard`, `systemd --user` discovery, and non-blocking `PreToolUse` catastrophic circuit breaker + unit test suite) into the public MIT catalog alongside `macos-bridge` and `windows-bridge`.
  - Added `LINUX_ONLY_PLUGINS` to `install.py` and `plugin_platform_group()` in `mcp/antigravity_plugins_mcp.py` — expanding the public catalog to **14 consolidated plugins · 16 MCP servers · 278 MCP tools (270 plugin + 8 Manager) · 33 plugin skills · 7 hook groups**.
- **Command (`command-deck` `v2.4.0`) — Keychron Keyboard & Mouse Control (`plugins/command-deck/{scripts/keychron_control.py,skills/keychron/,tests/test_keychron_control.py}`):** Exported unified Keychron Q12 HE (VIA v12 raw HID) & Keychron M7 8K / Ultra-Link 8K (CDP WebHID) control with unit tests.

### Fixed
- **Dead Private-Repo Link Cleanup (`README.md`, `plugins/pixel-bridge/README.md`, `CHANGELOG.md`):** Removed broken public links pointing to non-public companion repositories.
- **Public IP Scrub & Pre-Commit / CI Scanner Hardening (`plugins/{pixel-bridge,sonos-bridge}/rules/AGENTS.md`, `.githooks/pre-commit`, `.github/workflows/ci.yml`):**
  - Replaced leaked private LAN and Tailscale IPs in `pixel-bridge` and `sonos-bridge` rule files with RFC 6598 / RFC 1918 documentation placeholders (`100.64.0.20`, `192.168.1.20`) and added private LAN/tailnet IP regex guards to `.githooks/pre-commit` and `.github/workflows/ci.yml` (`0` PII/secret hits across full public CI suite).
- **Full Linux / Wayland Parity & Safety Consolidation Across Portable Plugins (`plugins/{bitflux,command-deck,cortex,grokbot-bridge,homelab,life-os,macos-bridge,pixel-bridge,windows-bridge}/`):**
  - Consolidated cross-OS `HARD_DENY`-only `PreToolUse` safety rules into `cortex/scripts/safety_guard.py` with a silent secret-redacted privileged audit ledger, and hardened non-blocking stdin JSON readers across bridge hooks.
  - Added Linux `wl-paste`/`notify-send`/`xdg-open`/`hyprctl dpms` support across `bitflux`, `command-deck`, `grokbot-bridge`, `homelab`, `life-os`, and `pixel-bridge`, raised Peer Mesh SSH fallback stdout cap to `1 MB`, fixed `life-os` multi-peer sync and `peers.json["self"]` hostname detection, added smart macOS-peer fallback for `grokbotagent-cli` + local-first `grok` routing in `grokbot_mcp.py`, and added `2s` TCP fast-fail for sleeping dual-boot peers.

### Changed
- **M-Gemini Attribution, Exact Tool Extractor Fix, `desk_presence_mcp` 11-Tool Parity & Visual Refresh (`README.md`, `AGENTS.md`, `llms.txt`, `mcp/`, `plugins/homelab/README.md`, `plugins/pixel-bridge/`, `scripts/build_pages_atlas.py`, `docs/assets/`):**
  - Fixed `_extract_tools_from_script` in `mcp/antigravity_plugins_mcp.py` so MCP prompt argument dicts (`"required": True/False`) are never counted as tools, and synced `plugins/pixel-bridge/scripts/desk_presence_mcp.py` to `v1.5.0` (11 tools including `presence_dock_return`) — aligning live extracted counts at **13 plugins · 15 MCP servers (14 plugin + 1 Manager) · 270 real MCP tools (262 plugin + 8 Manager)**.
  - Added upfront and harmonized **M-Gemini** (`Mischa + Gemini`) provenance, a plain-English opener, added `life-os` and `fastmail-bridge` to `llms.txt`, updated `homelab` (`v2.10.0`, 61 tools, 11 tabs) and `bitflux` (`v2.3.0`, Tri-Ultra `U1`/`U2`/`U3`) copy in `README.md`, `plugins/homelab/README.md`, and `scripts/build_pages_atlas.py`, and refreshed `docs/assets/{hero-banner,social-preview,architecture}.png`.
- **Strict Tier-0 Isolation, Drift Audit Hardening & Turn-0 Rule Slimming (`plugins/{cortex,bitflux,council,deep-research,grokbot-bridge,homelab,life-os,macos-bridge,pixel-bridge,windows-bridge}/`):**
  - Tightened `cortex` `session_boot.py` Tier-0 injection strictly to `memory_tier = 'core'` while deterministically injecting workspace-matched `pinned = 1` non-core rows inside their target repo block.
  - Upgraded `cortex` `presession_audit.py` with Tier-0 retired-token & `>340`-char truncation checks and plugin-count-aware Turn-0 budget scaling.
  - Synced `windows-bridge` and `macos-bridge` control ladders with routed external Chrome for Testing (`agent_chrome` primary, `browser` fallback) and trimmed ~430 redundant tokens across always-on plugin `rules/AGENTS.md` files.

### Added
- **Homelab (`homelab` `v2.10.0`) — Photorealistic Flex Mini 2.5G & eero Pro 6E Renders, Live Internet Backbone Topology, Deep Home Router Stats & Modem Router-SSH Fallback (`plugins/homelab/`):**
  - Replaced `unifi_flex_mini.png` (`USW-Flex-2.5G-5`) and `wan_eero.png` (`eero Pro 6E`) with studio-grade photorealistic 3D isometric hardware renders with crisp dark/light-theme alpha matting.
  - Upgraded the 3D Isometric NOC Modem Room Back Plane (`1240×774`) with a live **`INTERNET · ISP WAN`** backbone node + `DOCSIS 3.1` coax conduit, **`P3 · 2.5G Trunk`** + **`🌐 V10+V30 Live`** badge into ZimaBoard 2, and an animated bidirectional **`P2 · 2.5G · VLAN 30 Eero-Feed`** conduit into a full 3D isometric **Home Router (eero Pro 6E)** node + live stats card.
  - Added batched OpenWrt edge telemetry (`_fetch_router_edge_telemetry` in `scripts/unifi_switch_core.py`) powering a full-width **Home Router Connection** analytics panel on the **`UniFi Switch`** tab (live hop latency/jitter/loss, ARP state, DHCP lease TTL, active NAT sessions & TCP/UDP/top services, Home Router vs. Homelab WAN share bar, 1-click `Inspect Flows`, and live `nftables` RFC1918 isolation firewall counters) plus automatic router-SSH fallback for Hitron DOCSIS 3.1 cable modem polling (`12/12` unit tests PASS, `0` PII hits).
- **Homelab (`homelab` `v2.8.0`–`v2.9.0`) — UniFi Flex Mini 2.5G Switch & DOCSIS 3.1 Modem Telemetry, Cross-Layer Intelligence, Plug Fingerprinting & Jitter-Free Refresh (`plugins/homelab/`, `install.py`):**
  - Added config-driven Ubiquiti UniFi 2.5GbE Managed Switch & DOCSIS 3.1 Cable Modem integration (`scripts/unifi_switch_core.py`, 3 new MCP tools = `61` total, 5 posture checks, 2 new photorealistic 3D renders `unifi_flex_mini.png` + `cable_modem.png` for 20 total WebP sprites), clickable physical 5-port RJ45 faceplate with live `↓/↑ Mbps` and Broadcast Storm Guard badges, Port-to-Destination Ethernet Flow Map, dedicated Downstream Router Live Traffic card, and per-channel upstream RF diagnostics.
  - Added a 6-card **Homelab Intelligence & Cross-Layer Synthesis** panel on Overview, Smart Home live plug wattage share bar + hardware/RSSI load fingerprinting + zero-outage **`🔴 Flash LED`** + inline **`🏷 Rename`**, enlarged widescreen `840×302` Peer Mesh Constellation + exportable (`CSV`/`JSON`/`Copy`) Audit Analytics strip, and honest impact badges + Switch/Modem tuning card in Tune & Audit.
  - Hardened Windows/macOS SSH, Python, and `agy` binary resolution (`_find_ssh()`, `_find_python()`, `_find_agy()`, `install.py` OpenSSH PATH injection), added cold-start in-probe NIC throughput deltas (zero `null/100`), fixed Slate 7 MAC-octet `assoc_time` regex and radio device/MLO counts, eliminated footer overlaps across all tabs, and stabilized 10s poll refreshes (`11/11` unit tests PASS, `0` PII hits).
- **Bitflux (`bitflux` `v2.3.0`) — Sleeping-Peer Fast-Fail & Wake-Sync, `colab.log` Bloat Guard, Idle-GPU Orphan Watchdog, 90-Day CU Expiration Radar, Zero-Flag Auto-Stream & Live 3-Vault Topology (`plugins/bitflux/`):**
  - Added `2.2s` TCP fast-fail probe + `60s` sleeping-peer circuit-breaker cache in `cloud_hub_core.py`, plus automatic wake-sync (`sync_tri_ultra_to_peer`, `bitflux-colab sync-peer`) mirroring `credits.json` and isolated `colab_adc/*.json` (`0600`) when a sleeping peer comes back online.
  - Added automatic `colab.log` bloat guard (`>25 MB` → `2 MB` newline-aligned tail), **Idle-GPU Orphan Watchdog** (flags GPU/TPU VMs idle `≥30 min` while exempting CPU High-RAM builds), and **90-Day "Use-It-or-Lose-It" CU Expiration Radar** (`2,500 CU/mo` per Ultra = `7,500 CU/mo` / `250 CU/day`) emitting zero-PII `~/.config/bitflux/surplus_budget.json`.
  - Upgraded `scripts/bitflux_colab.py` with zero-flag telemetry auto-stream (`--no-stream` opt-out), `sync-peer`, and `setup-gcp-guard` (`$1.00` net-cap + `$80` credit-warn + BigQuery export plan).
  - Upgraded `scripts/cloud_hub_ui.html` with live per-vault CU badges & burn-scaled 3-vault optical beams into `colab_pool`, a **3× Parallel GPU Swarm Concurrency Board**, Watchdog alert strip, 90-day CU Radar card, and 1-click **`Claim +$100/mo ↗`** GCP credit actions (`12/12` `bitflux` unit tests PASS).
- **Bitflux (`bitflux` `v2.2.0`, renamed from `colab-cloud-hub`) — Simultaneous Tri-Ultra (`U1`/`U2`/`U3`) Colab GPU/CU Treasury, `bitflux-colab` Router & Account-Pinned BigQuery Billing (`plugins/bitflux/`, `install.py`, `mcp/antigravity_plugins_mcp.py`, `scripts/build_pages_atlas.py`, `plugins/command-deck/`):**
  - Renamed plugin folder, manifest (`name: "bitflux"`), MCP server (`bitflux_cloud`), UI URI (`ui://bitflux/app.html`), skill (`/bitflux`), tests (`tests/test_bitflux.py`), and runtime config (`~/.config/bitflux/` with legacy fallback) from `colab-cloud-hub` to `bitflux`.
  - Added simultaneous multi-account (`U1`/`U2`/`U3`) Google Colab CU & GPU pool probing (`6,000 CU/mo` combined entitlement across `H100`, `G4 RTX PRO 6000 96GB`, `A100`, `L4`, `T4`, `TPU v6e-1`) via isolated `--auth adc` credentials (`~/.config/bitflux/colab_adc/<slot>.json`) and isolated session stores, plus `scripts/bitflux_colab.py` (`bitflux-colab --slot u1|u2|u3|auto`) and 1-click UI **`Connect U2/U3 ADC`**.
  - Fixed `BigQuery HTTP 403` when switching `gcloud` profiles (`default` ↔ `ultra-secondary` ↔ `ultra-tertiary`) by pinning BigQuery access tokens to the project-owning credentialed account, and added per-slot `gcloud` billing/credit claim auditing (`$300/mo` combined Tri-Ultra GCP credit capacity).
- **Bitflux (`colab-cloud-hub` `v2.1.0`) & Homelab (`homelab`) Tri-Ultra (`U1` / `U2` / `U3`) Support (`plugins/colab-cloud-hub/`, `plugins/homelab/`):**
  - Extended `cloud_quota_analytics.py`, `cloud_hub_core.py`, `cloud_hub_mcp.py`, and `cloud_hub_ui.html` to support 3+ Google AI Ultra subscriptions (`primary` `U1` Emerald, `secondary` `U2` Violet, `tertiary` `U3` Neon Rose) across 7D/5H quota meters, switch-interval token attribution (`5h`/`24h`/`7d`/`30d`, per-project matrix, 14d/24h stacked charts), dynamic 3-vault interactive Topology Flow Map, `gcloud` (`default` / `ultra-secondary` / `ultra-tertiary`) & Colab pool routing buttons, and a matching transparent isometric `U3` vault sprite (`assets/sprites/ultra_vault_u3.png`, 7 WebP sprites bundled).
  - Hardened `resolve_slot_for_email()` so unmapped accounts return `"other"` instead of overwriting `primary` (`U1`) quota snapshots in `account_ledger.json`.
  - Extended Homelab's `ultra_fleet_control` MCP schema and **Mesh** tab UI with **`Auto-Sync → U3`** (`tertiary`) fleet alignment support and Neon Rose `U3` badges.

## [2.6.0] - 2026-12-16

### Added
- **Static OLED 13-Plugin / 270-Tool GitHub Pages Schema Atlas (`scripts/build_pages_atlas.py`, `.github/workflows/pages.yml`, `.github/ISSUE_TEMPLATE/session-goal.yml`):** Added a zero-dependency static `#000000` OLED searchable Schema Atlas deployed automatically to `https://mischa-thisness.github.io/antigravity-plugins/` (zero external CDNs, zero telemetry, client-side filtering across all `13` plugins, `16` MCP servers, `270` tools [`262` plugin + `8` Manager], `31` skills, and `8` SEP-1865 MCP Apps) alongside a structured session-scoped Goal Issue Form.

### Changed
- **Unified `pixel-bridge v2.0.0` (`28` Tools Across `pixel_mcp.py v2.0.0` + `desk_presence_mcp.py v1.4.2`):** Upgraded `pixel_mcp.py` to `v2.0.0` (`18` unified tools combining `:18434` desktop proxy with `:1822` `Homelab` Android Tailscale/Shizuku/UI-tree/AirPods/ADB tools, aligned with the companion Pixel `v2.0.0` suite) and synced `homelab` mobile peer probing to `:1822`.
- **Unified 1-Word MCP App Brand Suite (`Cortex`, `Research`, `Council`, `Life`, `Command`, `Homelab`, `Bitflux`):** Standardized `plugin.json` `displayName`, Global Sidebar & Aux Pane `_meta["com.google.antigravity/ui"]["entrypoints"]`, `resources/list` titles, HTML `<title>`s, top-bar headers, and documentation across `cortex` (**Cortex**), `deep-research` (**Research**), `council` (**Council**), `life-os` (**Life**), and `command-deck` (**Command**).
- **Retired `beeper-bridge` (`13` Active Public Plugins · `16` MCP Servers · `270` Verified MCP Tools):** Removed retired `beeper-bridge` from the public catalog and installer (`install.py`, `antigravity_plugins_mcp.py`, `31` plugin skills + `1` Manager skill, `2` persistent subagents, `8` SEP-1865 MCP Apps).

## [v2.5.0] — 2026-12-16

### Added
- **Homelab (`homelab` `v2.7.0`, renamed from `homelab-hub`) — 58-Tool 4K Multi-Column 3D Isometric Dual-Plane NOC, 18 Sprites, Live RGB Bulbs & Ultra Fleet Switcher (`plugins/homelab/`, `install.py`, `mcp/antigravity_plugins_mcp.py`):**
  - **Unified Plugin Slug (`homelab-hub` → `homelab`, `homelab_netops`, `/homelab`, `ui://homelab/dashboard.html`):** Replaced `plugins/homelab-hub/` with `plugins/homelab/`, preserving public `config.example.json` and `peers.example.json` templates and updating `install.py`, `mcp/antigravity_plugins_mcp.py`, and all suite documentation.
  - **Adaptive 4K Multi-Column Viewport Engine & 18-Sprite Dual-Plane 3D NOC (`v2.6.0`–`v2.7.0`):** Expanded the 3D isometric sprite pack to 18 hardware-accurate WebP sprites (`298.5 KB`), split the NOC into a Behind-Desk Back Plane (with docked Virtual Guests Software Bay) and a Desk Workstation Front Plane, added physically accurate live Kelvin/RGB optical emission on smart bulb sprites + live plug wattage LEDs, Fahrenheit-first (`°F`) thermal telemetry with live `°F / °C` switcher, 3 additional interactive diagrams (6-Port 2.5GbE Patch Panel, DNS/SPAN Pipeline, Peer Mesh Constellation), `⌘K` command palette, and an 8-domain Visual Glossary.
  - **Ultra Fleet `U1`/`U2` Account Switcher (`scripts/ultra_fleet_core.py`, `58` MCP tools total):** Added app-only `ultra_fleet_control` and the **Ultra Fleet Account Switcher** card in the **Mesh** tab for multi-subscription alignment across desktop, Linux, and Android peers with zero-paste OAuth clipboard capture and NanoKVM HUD refresh.
- **Command Deck (`command-deck` `v2.3.0`) — Cross-Host Token Burn Telemetry & Hex Dictation Audit (`plugins/command-deck/{scripts/burn_telemetry.py,scripts/dictation_audit.py,scripts/jit_plugins.py,scripts/command_deck_mcp.py,tests/test_dictation_audit.py,CHANGELOG.md}`):**
  - Added `atlas_token_burn` for lifetime and windowed (`24h`/`7d`/`30d`/`all`) Token Burn telemetry with daily burn charts, cache hit-rate analytics, and model/workspace/subagent/session breakdowns across peers.
  - Added `atlas_dictation_audit` (`scripts/dictation_audit.py` + `tests/test_dictation_audit.py`) for cross-host Hex voice dictation & prompt hygiene auditing alongside updated JIT plugin helper scripts (`scripts/jit_plugins.py`).
- **Grok Bot Bridge (`grokbot-bridge` `v2.3.0+`) — Sandboxed `agy_multimodal` Runner & OpenBLAS Memory Cap (`plugins/grokbot-bridge/{scripts/agy_bridge.py,scripts/antigravity_mcp.py,README.md,CHANGELOG.md}`):**
  - Added `run_multimodal()` and mounted `agy_multimodal` (`POST /mcp` + `POST /v1/multimodal`, Bearer-authenticated, MIME-whitelisted, 8 MB cap, isolated temporary `--sandbox --disable-slash-commands --json-schema` execution, plus opt-in `allow_web_search`) for subscription-backed image and audio inference.
  - Capped `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1` prior to imports in `antigravity_mcp.py`, reducing Windows virtual commit from ~`775 MB` to ~`34 MB`.
- **Cortex (`cortex` `v2.6.0`, renamed from `cortex-memory`) — Precision 60fps Knowledge Graph Studio & Full Plugin Rename (`plugins/cortex/`, `install.py`, `.github/workflows/ci.yml`, `plugins/{command-deck,grokbot-bridge,life-os}/`, `README.md`, `AGENTS.md`, `llms.txt`):**
  - **Full Plugin Rename (`cortex-memory` → `cortex`, `displayName: "Cortex"`, MCP server `cortex_vault`):** Migrated plugin directory, manifest, hooks, skills, sibling plugin integrations, installer, and CI workflows with backward-compatible peer-sync fallback and dual-namespace `PreToolUse` safety guards.
  - **Knowledge Graph Studio 2.6 Physics, Detail & Navigation Overhaul (`cortex_engine.py`, `cortex_mcp.py`, `cortex_hub_ui.html`):** Added spatial-grid collision-free pre-warmed physics (zero startup explosion), **Smart Auto Density** (`Auto` / `All` / `Core 2+` / `Major 3+` / `Superhubs 5+`), **curved parallel/bidirectional Bezier edges** with direct hover & click inspection surfacing full `notes` & temporal provenance, **collision-free pill-framed labels** with zoom-progressive subtitles & verb badges, **4 layouts** (`Force Network`, `Type Clusters` with labeled halos, `Radial Hubs`, `Hierarchy Rings`), **smooth ease-out camera flight**, **interactive corner Minimap**, **entity autocomplete**, **Top Hubs quick-jump strip**, **inspector breadcrumbs**, and a **BFS Shortest-Path Explorer**.
- **Cortex (`cortex` `v2.5.0`) — Adaptive 4K-to-Mobile Studio, Interactive Pipeline, Visual Blueprints & A–Z Glossary (`plugins/cortex/{plugin.json,assets/guide_*.webp,assets/screenshot.png,scripts/cortex_mcp.py,scripts/cortex_hub_ui.html,scripts/cortex_x_research_ext.py,scripts/cortex_x_research_ui.html,scripts/safety_guard.py,tests/test_cortex_memory.py}`):**
  - **Adaptive 32-Inch 4K Wide → Side-Pane → Mobile Viewports:** Rebuilt `cortex_hub_ui.html` and `cortex_x_research_ui.html` with `Auto / Split / Grid` layout switching, `Aa` (`Standard` / `4K Comfort` / `Compact`) text scaling, 2–3 column 4K master card grids, bounded `82ch` Markdown prose readers with a `>=1950px` right Lineage & Metadata Rail, multi-column `Chat History` split reader, single-row mobile header + sticky 46px 6-tab Bottom Nav Dock, collapsible mobile `Filters` drawers, and full-screen Slide-Over Reader Sheets (`← Back`).
  - **Decluttered Navigation, Interactive Live Pipeline & Hygiene Tools:** Grouped modules under `Pulse` (`Overview`), `Knowledge` (`Graph`, `Memories`, `Reports`, `Chat History`, `X Feed`), and `Operations` (`Watchlist & Playbooks`, `Charter & Health`); consolidated 6 sync/scan/index actions into a plain-English `Sync ▾` menu; added a clickable 5-stage **Interactive Live Pipeline** on Overview; and added a side-by-side **Memory Overlap Comparator** modal (`cortex_ui_memories(memory_ids=[...])`), 1-click aged-pin cleanup, project workspace filtering & sort modes, and Watchlist due-date countdown badges (`YYYY-MM-DD`).
  - **Symbology, 60fps Shaped Touch Graph, Visual Blueprints & 24-Term Glossary:** Upgraded the Knowledge Graph canvas with distinct geometric entity shapes/monograms (`HW` hexagons, `GIT`/`DOC` squares, `PLG` diamonds, circles), clickable entity-type filters, hover preview cards, inline Entity Editor, and 2-finger pinch-to-zoom; added lazy app-only `cortex_ui_visual_guide` serving 4 OLED × Neon architecture/taxonomy/Hybrid-RRF/viewport WebP blueprints inside the `? Guide` modal (Quick Decision Matrix, Visual Blueprints + Lightbox, Symbology Legend, and searchable 24-term A–Z Glossary) plus a viewport-clamped floating tooltip engine (`[data-tip]`).
  - **Security & Mutation Hardening (`cortex_mcp.py`, `cortex_x_research_ext.py`, `safety_guard.py`):** Preserved `workspace_hint` and `valid_until` across `cortex_ui_memory_mutate(action="supersede")`, made `promote_memory` idempotent on repeated clicks, auto-approved read-only `cortex_ui_visual_guide`, and hardened `safety_guard.py` fail-closed checks on `peer_exec` / `peer_read_file` / `peer_write_file` (`31/31` unit tests + `5/5` E2E mock lifecycle checks passing).
- **Bitflux (`colab-cloud-hub` `v2.0.0`) — Dual-Account Token Analytics, Responsive 4K-to-Mobile UI, Interactive Topology, Unified Logo/Icons & Smart Optimizer (`plugins/colab-cloud-hub/{plugin.json,README.md,rules/AGENTS.md,assets/logo.svg,assets/icon.png,assets/hero-banner.png,assets/screenshot.png,assets/sprites/*.png,scripts/cloud_quota_analytics.py,scripts/sync_cloud_sprites.py,scripts/cloud_hub_core.py,scripts/cloud_hub_mcp.py,scripts/cloud_hub_ui.html,skills/cloud-hub/SKILL.md,tests/test_colab_cloud_hub.py}`):**
  - Added pure-stdlib `scripts/cloud_quota_analytics.py` and the `cloud_token_analytics` MCP tool (`10` tools total) tracking dual-subscription (`U1` Primary & `U2` Secondary) 7-day weekly and 5-hour burst quota tanks, reset countdowns, deterministic post-reset 100% rollovers, primary reserve-floor protection, `useAiCredits` overdraft lock, switch-interval token attribution (`5h` / `24h` / `7d` / `30d`), unified Per-Project AI Token + Colab Compute rankings, Model Quota-Weight & Context Depth (`256K+`) histograms, and quantified Smart Token Optimization recommendations.
  - Added a unified OLED neon Bit-Cube + Flux Core `assets/logo.svg` & `assets/icon.png` plus 6 transparent `512×512` RGBA isometric hardware/cloud sprites (`ultra_vault_u1`, `ultra_vault_u2`, `kv_cache_prism`, `colab_gpu_cluster`, `gcloud_fleet_core`, `project_observatory`) + `scripts/sync_cloud_sprites.py` (~82 KB WebP data URIs) powering an interactive 3-stage SVG Architecture Flow Diagram with hover/click path tracing and a docked plain-English node inspector.
  - Upgraded Colab & GCloud compute attribution with multi-shard Colab proxy region resolution (`-[a-z0-9]+.<region>.prod.r.colab.dev`), accelerator architecture specs, active runner script & JWT lease timers, multi-profile `gcloud` (`default` ↔ `ultra-secondary`) inspection, and live BigQuery per-service spend & promo credit breakdowns.
  - Redesigned `cloud_hub_ui.html` with adaptive multi-column Bento viewports (`360px` phone → `3840px` 32-inch 4K with `Auto / 1c / 2c / 3c / 4c` + `Full 4K` controls), aligned semantic vector iconography + visual Symbology Key, a 4-lane **`⇄ Account Routing & Safety Controls`** drawer (`Antigravity` / `gcloud` / `Colab` / `AI Credits` active-state buttons + 3-step zero-paste OAuth), instant floating tooltips, and a searchable Plain-English + Technical Glossary modal (`5/5` unit & zero-PII tests passing).
- **Homelab Stack (`homelab-hub` `v2.5.0`) — Deep Network Analytics Passive SPAN Sensor, Time-Machine PCAP & LogsQL (`plugins/homelab-hub/{plugin.json,config.example.json,scripts/net_sensor_core.py,scripts/homelab_config.py,scripts/homelab_hub_mcp.py,scripts/netops_core.py,scripts/netops_inspect.py,scripts/netops_ai.py,scripts/dashboard_ui.html,tests/test_homelab_hub.py,skills/homelab-hub/SKILL.md,rules/AGENTS.md,docs/CONFIGURATION.md,README.md,CHANGELOG.md}`):**
  - Added pure-stdlib `scripts/net_sensor_core.py` and config-driven `net_sensor.*` schema supporting passive SPAN deep analytics containers/appliances running Zeek LTS + FoxIO JA4+/JA4SSH, ntopng + nDPI, VictoriaLogs 90-day LogsQL lake, Vector, Grafana OSS, rolling zstd Time-Machine PCAP ring buffer, RITA-style beaconing / Abuse.ch Feodo + Spamhaus DROP IOC feeds / first-seen domain & JA4+ tracking, and on-demand `mitmproxy` TLS lab.
  - Added 6 new MCP tools (`57` total): `netops_sensor_status`, `netops_sensor_snapshot` (app-only), `netops_sensor_device` (merged LAN + Tailscale 360° forensic dossier), `netops_sensor_pcap` (retroactive Time-Machine zstd PCAP ring extractor + `tshark` dissection), `netops_sensor_query` (interactive VictoriaLogs LogsQL workbench), and `netops_sensor_control` (key-only SSH allowlisted, confirmation-gated controls).
  - Upgraded the SEP-1865 dashboard to a 10-tab UI with the 6-subtab **Deep Analytics** tab (`open_homelab_hub(tab="sensor")`), header `SENSOR` chip, Hero card, 1-click Overview device **Dossier** links, Tune card, `All Running` service/port inventory, 5 new Reliability/Security posture checks, Threat Hunt fusion, and the `audit_deep_analytics` AI Playbook (`10/10` offline unit tests passing).
- **Homelab Stack (`homelab-hub` `v2.4.0`) — 4-Node Mesh, Android Native `agy` Bridge, Automated Backups & 4× Faster Proxmox Probes (`plugins/homelab-hub/{plugin.json,scripts/peer_mesh_core.py,scripts/netops_core.py,scripts/homelab_hub_mcp.py,scripts/dashboard_ui.html,tests/test_homelab_hub.py}`):**
  - Added native Android peer routing in `peer_status` (`:1822/status` + `/agy/status` using scoped mobile bridge credentials) and `peer_ask` (`POST :1822/agy/prompt`), plus 5 new `peer_mobile_action` commands (`agy_status`, `agy_start`, `agy_stop`, `location`, `tts_speak`) and headless-Linux filtering in `peer_displays(target="all")`.
  - Added config-driven Proxmox `vzdump` archive discovery (`/mnt/pve/*/dump/`), `pve_vzdump` action in `netops_zima_tune`, always-on watchdog/sync/Restic telemetry & Reliability posture checks, and UI badges/controls in `dashboard_ui.html` alongside the 3D isometric NOC view.
  - Replaced sequential per-guest `qm`/`pct` subprocesses in `PVE_COLLECT_PY` with a single `pvesh /cluster/resources` query + direct `/etc/pve/*.conf` reads (~4× faster Proxmox collection), expanded unit tests to `9/9` passing, and added Windows `~/.local/bin/op.exe` SA wrapper preference + `NanoKVMClient` `force_creds` retry hardening.
- **Homelab Stack (`homelab-hub`) — Interactive 3D Isometric Hardware Node Pack (`plugins/homelab-hub/{assets/sprites/*.png,scripts/sync_iso_sprites.py,scripts/dashboard_ui.html,CHANGELOG.md}`):**
  - Added 9 transparent 512×512 RGBA isometric hardware sprites (`wan_eero`, `zimaboard_pve`, `slate7_ap`, `nanokvm_pro`, `legion_workstation`, `macbook_pro`, `pixel_mobile`, `sonos_beam`, `smarthome_iot`) plus `scripts/sync_iso_sprites.py` to compile 300×300 alpha WebP data URIs (~141 KB total) directly into `scripts/dashboard_ui.html`.
  - Upgraded the Overview topology canvas into a config-driven interactive 3D Isometric NOC stage featuring live breathing hardware status LEDs, a live 4-port PCIe NIC mini-LED strip on the hypervisor pedestal, Home Assistant live RGB pedestal glow, throughput-scaled bi-directional animated traffic packet pulses across all wired/Wi-Fi 7 MLO/VLAN 20 IoT/HDMI/OOB conduits, hover path-spotlight with a docked live node inspector bar, click-to-drill-down routing, `◈ Isometric` / `⊞ Schematic` & `✦ Pulses` toggles, and live dark/light theme adaptation.
- **Grok Bot Bridge `v2.3.0` — Local X Research Vault (`plugins/grokbot-bridge/{scripts/x_research.py,scripts/antigravity_mcp.py,scripts/grokbot_mcp.py,skills/x-research/SKILL.md,tests/test_bridge.py,plugin.json,CHANGELOG.md}`):**
  - Added pure-stdlib `scripts/x_research.py` local SQLite FTS5 store (`~/.gemini/cortex/x_research.db`) with emoji-cluster & repeat signal extraction (`👍` vs `👍👍`), auto-topic tagging, concurrent FxTwitter full-context hydration (quoted posts, 2-hop parent reply chains, X Articles, link cards, and expanded URLs), official X Data Archive (`tweets.js`/`like.js`) import, and Obsidian Markdown mirror (`~/Documents/Cortex-Vault/X-Research/`).
  - Mounted 7 X Research MCP tools (`x_research_sync_state`, `x_research_ingest`, `x_research_search`, `x_research_get`, `x_research_triage`, `x_research_stats`, `x_research_hydrate`) plus a structured JSON fast-path in `agy_run_skill(skill_name="x-research")` on `antigravity_mcp.py`, and 5 local MCP tools (`x_research_search/get/stats/triage/sync`) on `grokbot_mcp.py`.
- **Cortex Memory `v2.3.2` — Modular Cortex Hub X Research Extension (`plugins/cortex-memory/{scripts/cortex_x_research_ext.py,scripts/cortex_x_research_ui.html,scripts/cortex_mcp.py,scripts/cortex_hub_ui.html,scripts/safety_guard.py,scripts/cortex_dream.py,tests/test_cortex_memory.py,plugin.json}`):**
  - Added standalone backend (`cortex_x_research_ext.py`) and hot-reloaded SEP-1865 UI fragment (`cortex_x_research_ui.html`, zero inline event handlers) providing a dedicated **X Research** tab, Overview KPI tile, `Ctrl+K` Omnibox integration, emoji/topic filter strips, inline secret-redacted triage, 1-click **Promote to Cortex Memory**, and Obsidian Home MOC linking.
  - Allowlisted read-only `cortex_ui_x_research` in `safety_guard.py` while keeping `cortex_ui_x_research_mutate` write-gated via `allow` (full public CI & zero-PII scan passing).
- **Cortex Memory `v2.3.1` — Automatic Zero-PII Session Doc Publishing on `/wrap` (`plugins/cortex-memory/{scripts/publish_session_docs.py,tests/test_publish_session_docs.py,skills/wrap/SKILL.md,rules/AGENTS.md,scripts/cortex_runtime.py,plugin.json}`):**
  - Added pure-stdlib cross-platform `scripts/publish_session_docs.py` (`discover`, `scrub`, `audit`) to discover session Council, Deep Research, audit, and blueprint Markdown artifacts, rewrite local `file:///` links to repo-relative or GitHub URLs, scrub local paths, session UUIDs (preserving published DOI UUIDs), non-allowlisted emails, private IPs, tokens/keys, and optional user-configured redaction overlays (`~/.config/cortex/public_doc_redact.json`), and enforce a zero-PII / zero-broken-link gate before commit.
  - Updated `/wrap` (`skills/wrap/SKILL.md`) and `rules/AGENTS.md` to automatically scrub, verify, index (`docs/README.md`), and publish project-relevant session documentation to each associated repository's `docs/` folder on every `/wrap`.
  - Fixed Windows NTFS `DELETE_PENDING` `PermissionError` retry handling in `cortex_runtime.file_lock()` (`32/32` unit tests + full public CI passing).
- **Cortex Memory `v2.3.0` Security-First Zero-Schema Hardening & Selective Pattern Upgrades (`plugins/cortex-memory/`, `plugins/grokbot-bridge/` v2.2.0):**
  - **Repo-Config Trust Firewall & Host-Owned Visibility Policy (`cortex_runtime.py`, `session_boot.py`, `active_recall_hook.py`):** Bi-directionally clamped `<repo>/.agents/cortex.json` overrides (blocking cuts to `tier0_cap`, `inject_soul_chars`, `inject_user_chars`, `min_*_chars`, `session_boot_max_chars`, `emit_notices`, `workspace_name`, foreign `workspace_entity_hints`, cap inflation, and visibility loosening), added host-owned `repo_visibility_rules` in `~/.gemini/cortex/settings.json` defaulting fail-closed (`restricted`) for unlisted git remotes, and neutralized XML envelope delimiters, triple backticks, and control chars across injected hook context.
  - **Single-SSOT 75/25 Head+Tail Global Boot Budgeter & Live Hub Telemetry (`cortex_runtime.py`, `session_boot.py`, `cortex_engine.py`, `cortex_hub_ui.html`, `presession_audit.py`):** Replaced head-only `read_capped()` with a 3-pass marker-aware 75/25 head+tail trimmer (`trim_head_tail_75_25`) and priority global ceiling budgeter (`budget_session_context`) guaranteeing `SOUL.md`, `USER.md`, and Tier-0 mandates are never dropped. Eliminated hardcoded Cortex Hub cap drift (`1800`/`2500` and `"8 max"` Tier-0 vs live `tier0_cap`), adding thin read-only `>=90%` / `75/25 trim active` / visibility badges.
  - **Atomic Locked SHA-256 ETag CAS, Shrink Guard & Corrupt-JSON Quarantine (`cortex_runtime.py`, `cortex_mcp.py`, `cortex_artifacts.py`, `cortex_sync.py`, `cortex_hub_ui.html`):** Added canonical LF SHA-256 base64url `etag`, `% full` metadata, optional `if_match` CAS, over-cap consolidation allowance, shared `file_lock` + `atomic_write_text` + rotating `.bak` + `shrink_guard` across `profile_doc`, `cortex_artifacts.write_utf8_lf`, and `cortex_sync.py`, dirty-draft protection + 3-button conflict banner in Cortex Hub, and fail-closed `*.corrupt.<ts>.json` quarantine in `_read_json_dict()`.
  - **Ranged Line-Cursor `artifact_read` with Pre-Slice Redaction (`cortex_engine.py`, `cortex_mcp.py`, `safety_guard.py`, `grokbot-bridge/scripts/antigravity_mcp.py`):** Added lazy (non-`alwaysLoad`) `artifact_read` (`from_line`, `lines=120`, `12,000c` whole-line cap, `>=1`-line progress guarantee, `next_from` cursor, `#Lstart-Lend` citations) running full-file `redact_secrets()` + `<private>` stripping **before** slicing with `is_allowed_artifact_file` confinement, auto-approved in `safety_guard.py` and exposed remotely in `antigravity_mcp.py`.
  - **Zero-Schema FTS5 Short-Acronym Fix & Dream Optimize (`cortex_engine.py`, `cortex_dream.py`):** Disabled FTS5 `*` prefix wildcards on `<=4`-char tokens in `build_smart_fts_queries()` and added FTS5 `'optimize'` compaction in `run_dream()`.
  - **Expanded Security, CAS & Strict E2E Test Contracts (`tests/test_cortex_memory.py`, `tests/e2e_agy_mock.py`):** Expanded unit suite to 29 tests covering hostile repo clamping, delimiter breakout, 75/25 tail preservation, tiny-ceiling constitutional non-drop, static no-hardcoded-caps UI checks, 8-thread concurrent CAS races, over-cap shrink consolidation, corrupt-JSON quarantine, boundary-straddling pre-slice redaction, and `<=4c` FTS5 + Dream optimize, plus strict single-serve mock-server assertions in `e2e_agy_mock.py`.

- **Council Milestone 1A/1B/1C Hardening & Cortex Artifact Mirror Repair (`plugins/council/`, `plugins/cortex/`, `plugins/windows-bridge/`, `plugins/macos-bridge/`):**
  - **Cortex Mirror Sync Repair:** Expanded `cortex_artifacts.scan_local_brain()` and `sync_mirrors_with_peers()` to mirror `source='workspace'` artifacts, normalize legacy absolute `mirror_path` rows to safe POSIX paths, enforce a `<2.5 MiB` per-file transfer guard + `CORTEX_NO_SYNC=1` isolation, and wired `sync_mirrors_with_peers(sync_db=False)` into `cortex_dream(sync_peers=True)` and `/wrap`.
  - **Council Security, Honest UX & Schema v2 Identity Hygiene:** Confined `council_ui_read_artifact` via `safe_artifact_path()` to approved roots, sanitized `ui/message` prompt payloads, relabeled `LEDGER SYNCED` to `LOCAL LEDGER · COMMITTED`, fixed `query_sessions(status="revisit_due")` dynamic overdue SQL, added 1-click `+14d`/`+30d`/`Mark Reviewed` snooze controls, added additive `origin_host`/`cortex_memory_uuid`/child `uid`/`updated_at` columns (strictly local, zero tombstones/network/mesh-token access), and expanded `test_council.py` to 11 hermetic tests.
  - **Zero-Daemon Revisit Bridge:** Added opt-in sanitized Standing Intent projection (structured metadata only) for `type1_irreversible`/`hybrid` verdicts in Council HUD & `SKILL.md`, plus a silent-when-zero read-only `council_ledger_query(status="revisit_due")` check in `/heartbeat`.

### Changed
- **Council & Deep Research Persona Migration & Context-Budget Slimming (`plugins/council/`, `plugins/deep-research/`):** Migrated `council`'s 6 counselor templates and `deep-research`'s 4 research templates from `agents/*.md` into `skills/*/references/personas/` (since both execute inline via `run_workflow`) and demoted low-frequency MCP tools from eager to lazy, bringing persistent global specialist subagents across the 14-plugin suite to **2** (`red-team-verifier`, `statutory-counsel`).
- **Accurate Manager Tool Introspection & Copy Hygiene (`mcp/antigravity_plugins_mcp.py`, `README.md`, `llms.txt`, `AGENTS.md`, `SECURITY.md`, `plugins/*/README.md`):** Updated `_extract_tools_from_script()` to follow concatenated sibling `.TOOLS` modules (`homelab`, `life-os`, `cortex`) and `_tool()` constructors (`pixel-bridge/desk_presence`), reporting exact live counts (**14** plugins, **16** MCP servers, **286** MCP tools [**278** plugin + **8** manager], **32** plugin skills, **2** persistent specialist subagents, **8** MCP Apps, **7** hook groups across **6** plugins), reconciled all root and nested plugin documentation, and scrubbed legacy copy-policy phrases.
- **OLED × Google Neon Visual Rebrand & Differentiator-First Copy (`README.md`, `llms.txt`, `SECURITY.md`, `skills/`, `docs/assets/`, `plugins/*/assets/`):** Regenerated root hero banner, social preview, architecture schematic, and 8-app MCP showcase grids on true `#000000` OLED Electric Cyan (`#00E5FF`), upgraded all 14 public plugins to pure scalable neon-tube vector `assets/logo.svg` + 512px `assets/icon.png` (plus full OLED Neon suites for `council`, `homelab`, and `deep-research`), and rewrote all plugin manifests, READMEs, and skills around factual architecture and capabilities.

## [v2.4.0] — 2026-12-06

### Added
- **Deep Research & Evidence Ledger Plugin (`plugins/deep-research/`):**
  - Promoted `/deep-research` into a dedicated, portable, zero-dependency, subscription-only MIT plugin (`plugins/deep-research/`, `v2.0.0`, 14 plugins total across the suite).
  - Ships 4 custom `model: inherit` research subagents (`research-scout`, `research-skeptic`, `research-auditor`, `research-synthesizer`), 3 adaptive tiers (`quick` / `deep` / `swarm`), 4 primary-source modes (`web` / `repo` / `academic` / `hybrid`), progressive-disclosure references (`tool-routing.md`, `evidence-rubric.md`, `swarm-research-room.md`), and a unit-testable multi-phase `run_workflow` library (`skills/deep-research/scripts/research_lib.py`) enforcing Phase 0 Planning, Parallel Scouts, mandatory Disconfirmation Skeptic, Epistemic Claim & Anti-Laundering Audit, and Simplified Technical English Markdown Research Artifact synthesis.
  - Ships a pure-stdlib SQLite WAL + FTS5 Evidence Ledger MCP server (`scripts/research_db.py`, `scripts/research_mcp.py`, `deep-research_ledger`) with secret/`<private>` redaction and a tactical SEP-1865 MCP App UI (`scripts/research_ui.html`, `open_research_hub`) featuring a live 5-stage telemetry pipeline, interactive SVG track & provenance topology, claim verification & laundering matrix, primary-vs-snippet source provenance table, interactive contradictions & gaps tracker, FTS5 archive, source-hygiene analytics, and 1-click Cortex Memory commit / `/council` escalation.
  - Added isolated unit, FTS5, redaction, stdio MCP JSON-RPC, scoped artifact reader, UI safety, and mock-workflow tests (`plugins/deep-research/tests/test_deep_research.py`) plus `agy plugin validate --strict plugins/deep-research` in `.github/workflows/ci.yml`.
- **Executive Council & Decision Ledger Plugin (`plugins/council/` v1.0.0):**
  - Promoted `/council` out of `cortex-memory` into a dedicated, portable, zero-dependency MIT plugin (`plugins/council/`, `v1.0.0`).
  - Ships 6 custom `model: inherit` counselor subagents (`council-architect`, `council-operator`, `council-contrarian`, `council-auditor`, `council-advocate`, `council-arbiter`), a 5-core + 5-dynamic-specialist roster, progressive-disclosure references (`roster.md`, `rubrics.md`, `swarm-war-room.md`), and a unit-testable multi-round `run_workflow` library (`skills/council/scripts/council_lib.py`) enforcing Phase 0 Evidence/Deep Research grounding, Blind Round 1, Conditional Empirical Tie-Breaker, Stateful Anonymized Cross-Examination Round 2, and Lead Arbiter synthesis with mandatory Markdown Decision Artifact output and opt-in Cortex Memory commit.
  - Ships a pure-stdlib SQLite WAL + FTS5 Decision Ledger MCP server (`scripts/council_db.py`, `scripts/council_mcp.py`, `council_ledger`) with secret/`<private>` redaction and a tactical SEP-1865 MCP App UI (`scripts/council_ui.html`, `open_council_hub`) featuring a live 5-stage telemetry stepper, interactive SVG seat topology & R1→R2 belief-delta trajectory map, radial confidence gauge, fault-line arbitration matrix, interactive pre-mortem/kill-criteria gates, FTS5 ledger archive, calibration analytics, and 1-click Cortex Memory commit trigger.
  - Added dual-theme silhouette-first vector icon (`plugins/council/assets/logo.svg`, 256×256 alpha-transparent `icon.png`, matched inline dashboard emblem), complete high-DPI visual suite (`hero-banner.png`, `architecture.png`, 2x Retina synthetic-data `screenshot.png` & `showcase-tabs.png`), flagship [plugins/council/README.md](plugins/council/README.md) & [plugins/council/CHANGELOG.md](plugins/council/CHANGELOG.md), and refreshed root 14-plugin / 8-MCP-App visuals (`docs/assets/hero-banner.png`, `social-preview.png`, `architecture.png`, 2×2 `showcase-mcp-apps-2.png`).
  - Added isolated unit, FTS5, redaction, stdio MCP JSON-RPC, CSP/JS syntax, and mock-workflow tests (`plugins/council/tests/test_council.py`) plus `agy plugin validate --strict plugins/council` in `.github/workflows/ci.yml`.
- **Cortex Sync Isolation, Shrink-Guard, `settings.json` Sync & Recall Hardening (`plugins/cortex-memory/`, `plugins/command-deck/`):**
  - Added multi-layer test-to-production sync isolation (`CORTEX_NO_SYNC=1`, canonical `cortex_dir` check in `cortex_mcp.py`, `ANTIGRAVITY_MESH_DIR` override), tiny-peer anti-poisoning circuit breaker, `SOUL.md`/`USER.md` shrink-guard with rotating timestamped `.bak.*` backups, and validated `settings.json` JSON sync in `cortex_sync.py`.
  - Added `workspace_aliases`, `min_soul_chars`/`min_user_chars`, and `show_recent_repos` (`Recently Active Repos` strip in `session_boot.py` when opened at a generic workspace root), removed hardcoded personal workspace hints from `cortex_engine.py`, and expanded `test_cortex_memory.py` to 18 tests.

### Changed
- **Hook Precision, Non-Blocking Stdin & Audit Floors (`plugins/cortex-memory/`, `plugins/command-deck/`):**
  - Hardened `active_recall_hook.py` with hyphen-safe word boundaries (`(?<![a-z0-9-])`), expanded conversational stopwords + technical short-acronym allowlist, tighter KG edge gating (`ppr >= 0.45` + `>=2` hits or `ppr >= 0.65` + exact entity hit), and prompt-based workspace inference.
  - Added Windows-safe non-blocking incremental JSON stdin parsing, `<5 ms` `is_subagent()` fast-exit, and pre-I/O `invocationNum > 0` skip to `command-deck/scripts/auto_route_hook.py`.
  - Updated `safety_guard.py` (`PreToolUse`) to protect active security plugins and guard `SOUL.md`/`USER.md` against catastrophic truncation/overwrite; upgraded `presession_audit.py` with constitutional min-length floors, `settings.json`-driven `tier0_cap`, zero-token `SessionStart` exemption, and `PreToolUse`/`Stop` counts.

- **Cortex 2.0 `v2.2.0` Antigravity Platform Hardening, Non-Blocking `Stop` Indexer, MCP `roots/list`, Flash Gatherer & Real-`agy` E2E CI (`plugins/cortex-memory/`, `.github/workflows/ci.yml`):**
  - Added shared pure-stdlib `scripts/cortex_runtime.py` (Windows-safe non-blocking JSON stdin parsing, atomic writes with Windows `PermissionError` retry, cross-process `O_EXCL` file lock with dead-PID + stale recovery, pure-Python `.git` root/worktree/origin-remote scoping, `file://` URI decoding, subagent detection, and 3-tier layered settings `defaults < ~/.gemini/cortex/settings.json < <repo>/.agents/cortex.json < env`).
  - Added non-blocking `Stop` hook (`scripts/capture_hook.py`) → detached local `scripts/capture_worker.py` (`step_index` cursor, `created_at` compaction fallback, `USER_EXPLICIT` filter, trailing user-turn holdback, signal-keyword tagging, and per-workspace Last-Session Continuity).
  - Added read-only Flash subagent `agents/cortex-gatherer.md` (`model: flash`, `commandExecutionPolicy: "off"`, `inheritMcp: true`), strictly opt-in Antigravity CLI status line (`scripts/statusline.py install|uninstall|status`), `cortex_engine.py status` diagnostic CLI, 15-test unit/MCP/hook suite (`tests/test_cortex_memory.py`), zero-credential mock-Gemini real-`agy` E2E harness (`tests/e2e_agy_mock.py`), and an Ubuntu `agy-e2e` CI job + hook shell-metacharacter checks in `.github/workflows/ci.yml`.

### Changed
- **Cortex Hooks, MCP & Rules (`plugins/cortex-memory/`):** Upgraded `session_boot.py` and `active_recall_hook.py` (subagent suppression, `invocationNum === 0` short-circuit, `turn_key` dedup, transcript fallback, Last-Session Continuity, zero-token `renderInfo` notices), added MCP `roots/list` auto-scoping + `_meta["antigravity/alwaysLoad"]: true` in `cortex_mcp.py`, enabled `PreToolUse` `auto_approve` for read-only Cortex tools in `safety_guard.py`, and added an explicit reference-data boundary rule in `rules/AGENTS.md`.
- **`/wrap` Automatic Changelog Maintenance (`plugins/cortex-memory/skills/wrap/SKILL.md`, `rules/AGENTS.md`, `plugins/command-deck/`):** Extended Step 1 of `/wrap` to inspect touched repositories (including changes already committed earlier in the session) and update any applicable root or nested/component `CHANGELOG.md` files (Keep a Changelog 1.1.0 + SemVer, zero PII) — scaffolding a root `CHANGELOG.md` linked from `README.md` for owned repos missing one — before staging/committing/pushing, and to report changelog updates in the Step 5 closeout summary. Also updated Step 1 peer plugin sync guidance to pass `--no-enable`.

### Security
- **Comprehensive Cortex Secret & `<private>` Redaction (`plugins/cortex-memory/`):** Added URL-credential, `KEY=value` (with placeholder guard and idempotency), fail-closed `<private>...</private>`, and leading word-boundary token redaction to `cortex_engine.redact_secrets()`, and enforced redaction across all MCP write paths, `cortex_artifacts.scan_local_brain` mirror copies, and `cortex_dream.export_obsidian_vault` Git exports.

### Fixed
- **Strict `agy` Manifest Validation & Stale Skill Refs (`plugins/cortex-memory/`):** Capped `suggestedPrompts` at 3 in `plugin.json`, removed undeclared `${HOME}` arg from `mcp_config.json` (passing `agy plugin validate --strict` cleanly), and updated retired `agency-engine_routines` references to `cortex-memory_vault`.

## [v2.3.1] — 2026-12-05

### Added
- **Grok Bot Bridge `v2.1.0` Full Life OS, Homelab Stack & Cortex Hub Interoperability (`plugins/grokbot-bridge/`):**
  - Dynamically mounts 90 typed, schema-validated MCP tools across installed sibling plugins (`life-os`, `homelab-hub`, `cortex-memory`) directly in `antigravity-mcp`: full Life OS briefing/search/tasks/correspondence/sync/Money Manager/Privacy & Debt Defense (with automatic background CRDT peer sync and audit logging), full Homelab Stack / Smart Home / Peer Mesh / Tailscale telemetry & control (with native MCP image block pass-through for NanoKVM screenshots), and full Cortex 2.0 Hub (`cortex_recall`, Hybrid RRF `cortex_search`/`cortex_store`, Knowledge Graph, Standing Intents, Artifacts, Transcripts, Routines, and `cortex_sync`), while preserving strict remote security boundaries (blocking raw shell/file exfil, secret files, Plaid credential provisioning, irreversible bulk inbox deletes, and destructive tailnet mutations).
  - Added fallback Tailscale Funnel health telemetry (`ingress_fallback_funnel`) to `grokbot_status` and observability subcommands (`tail`, `search`, `routines-list`, `skills-list`, `approvals`, `mcp-list`, `computers`) to `grokbot_cli`.

### Fixed
- **1Password Cache-First Webhook Auth & Fail-Fast Guard (`plugins/grokbot-bridge/scripts/agy_bridge.py`):** Routed webhook and token `op://` reads through `~/.config/op/op_cache.py` / `op-cached` (TTL + stale-while-revalidate) before raw `op read`, and aborted webhook sends locally if secret resolution returns empty instead of transmitting an unauthenticated HTTP 401 request.
- **Late-Import Stdio Safety (`plugins/homelab-hub/scripts/peer_mesh_core.py`):** Guarded `sys.stdin.reconfigure` / `sys.stdout.reconfigure` against `io.UnsupportedOperation` when imported after stdin reads.

## [v2.3.0] — 2026-12-05

### Added
- **Homelab Stack `v2.3.0` Smart Home & Home Assistant Cockpit (`plugins/homelab-hub/scripts/smart_home_core.py`, `Smart Home` tab):**
  - Added a dedicated, config-driven **Smart Home** tab (`open_homelab_hub(tab="home")`) powered by pure-stdlib Home Assistant REST + RFC 6455 WebSocket registry APIs (`smart_home.*` in `~/.config/homelab/config.json`).
  - Full Home Assistant-level visibility and configuration for smart bulbs, light groups, and power-monitoring smart plugs: master brightness/Kelvin/RGB/transition controls, 6 scene presets with Night LED blackout sync, 24h power sparklines & multi-window (`6h`/`24h`/`48h`/`7d`) analytics, 15A circuit headroom bar, Safety Locks & Auto-Off countdown timers (synced via `~/.config/homelab/lights_prefs.json`), 5s power-cycle, Vampire-Off sweep, per-device ESPHome hardware configuration, inline device rename/Area editor, 1-click Enable/Disable of hidden HA diagnostic/calibration entities, Fleet Hardware Config Matrix, searchable HA Entity Explorer, live Logbook, generic HA Service Caller, and Wi-Fi RSSI / zero-WAN local-only correlation.
  - Added 5 Smart Home MCP tools (`smarthome_status`, `smarthome_snapshot`, `smarthome_light_control`, `smarthome_plug_control`, `smarthome_entity_config`, 51 tools total) and allowlisted Smart Home AI Action Chips in `netops_ai.py`.

## [v2.2.1] — 2026-12-05

### Added
- **Auto-Updater `pre-push` Hook (`.githooks/pre-push`):** Added non-blocking `pre-push` hook alongside `pre-commit` so local `.githooks` no longer masks the global `sovereign-updater` fan-out hook.

### Changed
- **Zero-Churn Installer (`install.py`):** `install.py install` now skips rewriting files whose normalized bytes already match on disk and only writes `~/.gemini/config/config.json` when a plugin's enablement entry actually changes.
- **Homelab Stack Dual-Theme Vector Icon (`plugins/homelab-hub/assets/logo.svg`, `icon.png`):** Replaced the 46.6 KB base64-wrapped dark raster PNG favicon with a crisp 1.3 KB pure geometric cyan-teal 3-layer isometric vector SVG (`viewBox="0 0 64 64"`) and 256×256 alpha-transparent `icon.png` matching the rest of the Sovereign Suite sidebar icons.

### Fixed
- **Tailscale ACL Raw HuJSON (`plugins/homelab-hub/scripts/tailscale_core.py`):** `ts_acl_get` now returns the raw HuJSON ACL policy string rather than forcing strict JSON parsing on commented HuJSON policies.

## [v2.2.0] — 2026-12-04

### Added
- **Public Config-Driven Homelab Stack Plugin (`plugins/homelab-hub/` v2.2.0):**
  - 46-tool, 8-tab SEP-1865 MCP App uniting Proxmox VE hypervisor auto-discovery, OpenWrt + AdGuard Home, GL.iNet Wi-Fi 7 AP, Sipeed NanoKVM-Pro OOB, RAM-only stdout `tcpdump` dissection & 8-detector AI Threat Hunting, Antigravity Peer Mesh Live Monitor (`:8443` + SSH + mobile edge), and Tailscale Control Plane API v2 + local CLI.
  - Pure Python 3.10+ stdlib configuration engine (`scripts/homelab_config.py`), `config.example.json`, `peers.example.json`, `homelab_config` MCP tool (`get|validate|scaffold`), 3-tier bring-your-own-secrets credential loader, partial-stack posture scoring, 6 skills, offline unit tests (`tests/test_homelab_hub.py`), full [README](plugins/homelab/README.md), [CHANGELOG](plugins/homelab/CHANGELOG.md), and [Configuration Guide](plugins/homelab/docs/CONFIGURATION.md).
- **Dynamic Multi-Plugin Unit Test Discovery in CI:** `.github/workflows/ci.yml` now automatically runs all `plugins/*/tests/test_*.py` suites (`grokbot-bridge` + `homelab`) across Ubuntu, macOS, and Windows.
- **Refreshed 12-Plugin High-DPI Visual Suite:** Updated hero banner, GitHub social preview, 12-plugin engineering architecture schematic, and 2-panel Homelab + Grok Bot Bridge interactive MCP App showcase (`docs/assets/showcase-mcp-apps-2.png`).

### Changed
- **12-Plugin Suite Alignment (`install.py`, `mcp/antigravity_plugins_mcp.py` v1.1.0, `README.md`, `llms.txt`, `AGENTS.md`, `mcp/README.md`, `SKILL.md`):** Added `homelab-hub` to `PORTABLE_PLUGINS`, mapped `homelab-hub` in `PLUGIN_CONFIG_MAP` (`config.example.json` → `~/.config/homelab/config.json`), and aligned all catalog tables, badges, and machine-readable manifests to the 12 consolidated plugins (14 MCP servers, 210+ tools, 31 skills, 3 specialist subagents, 6 interactive MCP Apps, and 7 deterministic hooks).

## [v2.1.0] — 2026-12-04

### Changed
- **Consolidated 11-Plugin Sovereign Suite (`cc87d61`):** Consolidated the public plugin roster to 11 focused plugins by merging `agency-engine` into `cortex-memory` (`v2.1`), merging OS-control skills/hooks into `macos-bridge` and `windows-bridge` (`v2.1`), unifying `life-os` storage into `life_os.db`, and retiring redundant standalone wrappers (`peer-mesh` and `tailscale-admin` absorbed into `homelab-hub`).
- **Life OS v3.0, Pixel Bridge v1.2 & Visual Refresh (`9e5cb05`, `a2814f6`):** Synced Life OS v3.0 (unified Money Manager, Privacy Command Center, and monthly Calendar), bundled `desk-presence` MCP & skill with Wireless ADB self-heal into `pixel-bridge` (`v1.2.0`), hardened Cortex and Grok Bot bridges, and refreshed README visuals.
- **Command Deck v2.1, Life OS v2.4.2 & Cortex Hardening (`55c57aa`, `e656635`):** Synced Command Deck `v2.1` live usage analytics and JIT auto-router, Life OS `v2.4.2`, Grok Bot, and Fastmail updates, plus idempotent Cortex tombstone hashing and upload verification.
- **Mobile Edge Peer & Dual-Theme Icons (`a839769`, `208df57`, `c95a628`, `0565984`):** Added generic Android Mobile Edge Peer support (`v2.2.0`), dual-theme vector SVG icons, high-DPI hero art/schematics/screenshots, and an evergreen README hero banner.

### Removed
- **Retired Standalone Plugins (`05fad12`, `b1db9c7`, `cc87d61`):** Removed retired `shortcut-coach` and `pulse-intelligence` plugins, and consolidated `agency-engine`, `macos-control`, `windows-control`, `peer-mesh`, `privacy-counsel`, and `tailscale-admin` into their parent plugins.

## [v2.0.0] — 2026-11-29

### Added
- **Initial MIT Public Release (`59b8a8d`, `7d1da00`, `18f4df7`):**
  - Cross-platform suite of 19 Antigravity plugins spanning memory, messaging, hardware bridges, cloud telemetry, and desktop automation.
  - AI-native MCP (stdio + Streamable HTTP), REST API v1, OpenAPI 3.1, and SSE plugin manager (`mcp/`), portable skill (`skills/antigravity-plugins/SKILL.md`), `llms.txt`, `AGENTS.md`, `SECURITY.md`, and `CONTRIBUTING.md`.
