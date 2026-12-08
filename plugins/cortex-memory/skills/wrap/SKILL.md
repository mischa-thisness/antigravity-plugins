---
name: wrap
description: End-of-session closeout trigger (/wrap). Discovers, scrubs (zero-PII/zero-local-paths/verified links), and publishes session research, council, audit, and blueprint docs to their associated repo docs/ folders, audits touched Git repos, updates changelogs (CHANGELOG.md), commits and pushes session work when needed, distills durable facts, architectural decisions, preferences, file paths, and lessons learned into Cortex 2.0 Memory and Knowledge Graph, indexes reports & transcripts, updates the Git-tracked Obsidian Markdown Vault, bidirectionally syncs win-host <-> mac-host, and archives the conversation out of the Antigravity sidebar.
---

# Session Closeout, Git Sync, Shared Cortex Sync & Archive (`/wrap`)

Run this 5-step closeout procedure whenever the user invokes `/wrap` or asks to wrap up / archive a session:

1. **Publish Sanitized Session Docs, Audit Touched Git Repositories — Update Changelogs, Commit & Push Accordingly**:
   - **Publish session documentation to associated repo `docs/` (Zero-PII Hygiene Gate)** *(before changelog & commit/push)*:
     - Run `python "$HOME/.gemini/config/plugins/cortex-memory/scripts/publish_session_docs.py" discover` (or `python3` on macOS/Linux) to list any publishable Markdown artifacts created in this session (Executive Council decision records, Deep Research dossiers, pre-ledger research surveys, benchmark dossiers, architecture blueprints, execution plans, and live/performance audits — automatically skipping ephemeral `task.md`, `implementation_plan.md`, `walkthrough.md`, and `scratch/`).
     - **Scope filter:** Publish ONLY project-relevant technical documentation into its associated project repository's `docs/<council|research|audits|blueprints>/` folder. Never publish personal/private life, legal, financial, medical, privacy-sweep, or homelab-credential docs into public repositories.
     - **Scrub & verify (mandatory):** For each publishable artifact, run:
       `python "$HOME/.gemini/config/plugins/cortex-memory/scripts/publish_session_docs.py" scrub --src <artifact_md> --repo <repo_dir> --dest docs/<category>/<filename>.md --write`
       This rewrites local `file:///` links to repo-relative / GitHub URLs, strips `conversation://` links, local home paths, Cortex memory IDs (`M#...`), raw session UUIDs (preserving published DOI UUIDs), non-allowlisted emails, private/tailnet IPs, tokens/keys, and applies the local redaction overlay (`~/.config/cortex/public_doc_redact.json`, if present).
     - Inspect the scrubbed output for any contextual leaks an automated regex cannot know (live visitor session IDs, operator timezone/colo, personal hardware/peripheral model fingerprints, live webhook/account IDs, personal billing figures, or dangling local scratch filenames), then re-run `publish_session_docs.py audit --repo <repo_dir> --paths <new_docs...>` **plus** any repository-specific privacy/hygiene scanner (`privacy_scan.py`, `audit_repo_hygiene.py`, `check_lean_hygiene.py`) until **0 privacy findings and 0 broken relative links**.
     - Update `<repo>/docs/README.md` (creating it if absent) with the newly published entries and ensure root `README.md` links `docs/README.md`. If the target repo's main checkout has unrelated dirty WIP, publish via a clean detached worktree branched from `origin/<branch>` so unrelated WIP is never disturbed.
   - Inspect the active workspace repo and any other Git repositories modified or committed to during the session (`git status -sb`, `git diff --stat`, recent session commits via `git log -n 5 --stat`, and ahead/behind tracking status). If installed Antigravity plugins under `~/.gemini/config/plugins/` were edited in this session, also check the plugins repo (e.g., `sync.py status` / `sync.py export --plugins <changed>`).
   - **Update applicable changelogs** *(before committing/pushing — including when session work was already committed earlier without a changelog entry)*:
     - Check every touched repo for a root `CHANGELOG.md` as well as any relevant nested/component changelogs for modified subpackages or plugins (e.g., `plugins/<name>/CHANGELOG.md`, `docs/CHANGELOG.md`).
     - Whenever notable changes were made during the session (features, fixes, behavioral/architecture/security/breaking changes, or release milestones) and are not yet recorded:
       - Update each applicable changelog in its existing style (Keep a Changelog 1.1.0 + SemVer: concise bullets under `## [Unreleased]` — or the stamped release heading if cutting a release — grouped under `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, or `Security`, with zero surname, personal emails, secrets, or PII).
       - If an owned repository has notable changes and is missing a root `CHANGELOG.md`, scaffold a Keep a Changelog 1.1.0 `CHANGELOG.md` and link `[CHANGELOG.md](CHANGELOG.md)` from `README.md`.
       - Skip changelog edits for read-only/no-op sessions, trivial scratch edits, third-party repos without a changelog, or changes already accurately documented.
   - **Decide whether a commit and/or push is needed**:
     - **Clean / untouched**: If no repo was modified (and no missed changelog entries remain) and no session commits are unpushed, note "no repo commit/push needed" and proceed immediately to Step 2.
     - **Ready to commit & push**: If completed, verified session work (including any changelog updates) has uncommitted changes or unpushed local commits:
       - Verify hygiene first: no secrets, tokens, `.env` files, private keys, runtime SQLite DBs (`.db`/`-wal`/`-shm`), or scratch/build artifacts; honor configured Git identity, signing, and `USER.md` privacy/attribution directives (zero surname / private email leaks).
       - Stage **only** files belonging to this session's work (leave unrelated WIP untouched and report it), create a concise conventional commit (including changelog updates, or a `docs(changelog): ...` commit if code was already committed), and push to the repo's tracking remote (`origin/<branch>`).
       - If the repo is also checked out cleanly on a reachable peer host (`win-host` ↔ `mac-host`), fast-forward pull it (and run `sync.py install --no-enable --plugins <changed>` when plugin code changed).
     - **Hold & ask (safety gates)**: Do **not** auto-commit or push if changes are incomplete/failing verification, branches have diverged (never force-push or amend already-pushed commits), the target is a third-party `upstream` remote, or a public/release repo needs explicit user confirmation (e.g., sanitized public export via `export_public.py`). Flag the exact status in Step 5 instead.

2. **Distill Durable Knowledge & Index Reports**:
   - Review the session for durable facts, preferences, decisions, paths, commit SHAs, and lessons (skip ephemeral chatter).
   - Store concise entries via `memory_store` (set `memory_tier: "core"` ONLY for permanent guardrails/mandates, `project` for architecture/state, `working` + `valid_until` for temporary tasks; pass `supersedes_id` when updating outdated facts) and wire key relationships via `kg_upsert_relation`.
   - Register any major Markdown reports via `artifact_upsert` (with `link_entity` / `link_predicate`) or `artifact_scan`.

3. **Dream Consolidation, Obsidian Vault Export & Bidirectional Peer Sync**:
   - Call `cortex_dream(export_vault=true, sync_peers=true)` (or `cortex_sync` + `artifact_scan(mirror=true, sync_peers=true)` separately) so local transcripts are FTS5-indexed, the Obsidian Git Markdown Vault (`~/Documents/Cortex-Vault/`) commits a clean diff, and both `win-host` and `mac-host` immediately hold the unified `cortex.db` (schema v4), profile docs, and mirrored `Antigravity-Reports/` Markdown files (including Council Decision Artifacts and `source='workspace'` reports, bounded `<2.5 MiB` per file).

4. **Archive Current Conversation in Antigravity**:
   - Run the cross-platform helper (`python "$HOME/.gemini/config/plugins/cortex-memory/scripts/archive_conversation.py"` on Windows PowerShell, or `python3 "$HOME/.gemini/config/plugins/cortex-memory/scripts/archive_conversation.py"` on macOS/Linux), which calls Antigravity's local `ConversationService/UpdateConversation` API with `annotations.archived = true` on `$ANTIGRAVITY_CONVERSATION_ID` so the chat clears out of the sidebar while keeping its full transcript intact (never call `DeleteConversation`).
   - **Skip archiving (leave visible in sidebar)** if:
     - the user explicitly asked to keep the conversation open / not archive it, OR
     - Steps 1–3 hit an unresolved blocker or decision requiring an immediate reply in this conversation (e.g., held-back/diverged Git changes, failing verification, or failed sync).
   - If `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN` / `ANTIGRAVITY_CONVERSATION_ID` are unavailable (e.g., headless CLI / remote run), skip cleanly and note it.

5. **Concise Handoff Confirmation**:
   - Summarize in 3–6 bullets: Git repository & changelog actions taken (repo, branch, updated changelogs or why none applied, commit SHA, push & peer sync status — or why no commit/push was needed / what was held back), what was saved to Cortex, the unified counts synced across `win-host` and `mac-host`, the Obsidian Vault Git commit SHA, whether the conversation was archived (or why it was kept open), and any pending user actions.
