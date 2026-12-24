---
name: handoff
description: >-
  Start a fresh Antigravity conversation with a structured Handoff Packet (`handoff.md`)
  and exact session model preservation (never silently downgrading to `flash`). Supports
  4 modes: (1) Wave / low-context handoff (+ optional archive of outgoing chat),
  (2) Side-quest spin-off for parallel tangents/bugs without derailing current context,
  (3) Cross-project relay targeting another registered Antigravity project with dual-repo
  git snapshots, and (4) Event-driven morning triage queue (`enqueue`, `queue`, `drain`,
  `scaffold-sidecar`). Use whenever the user invokes `/handoff` or asks to hand off a
  wave/phase to a new session, spin off a side-quest conversation, relay work to another
  project, or dispatch overnight triage alerts.
---

# Session Handoff, Side-Quest, Cross-Project Relay & Event Triage (`/handoff`)

Launch a new Antigravity conversation programmatically via `ConversationService` using
`~/.gemini/config/plugins/cortex/scripts/handoff_conversation.py` — zero copy-pasting,
zero lost dead ends, and strict model preservation.

## Hard Invariants

1. **Exact Session Model Preservation (Default):** ALWAYS hand off to the exact model
   the current session is running on (e.g., `gemini-4-neon-xhigh`, `gemini-4-carbon-high`).
   `handoff_conversation.py` detects this automatically from `transcript.jsonl` (`--model same`).
   **Never** silently omit `"model"` or downgrade to `flash`. Only pass an explicit `--model`
   override when the user explicitly requests one (e.g., *"spin off a quick Flash side-quest"*).
2. **Handoff Packet First (`handoff.md`):** Always capture a concise, structured packet
   under `<appDataDir>/brain/<outgoing-conv-id>/` (non-clobbering filenames for multiple
   spin-offs) containing:
   - **1. Goal & Binary Verify Gate** (exact pass/fail command or outcome)
   - **2. Verified Ground Truth** (auto-captured git branch, HEAD SHA, dirty files + live runtime facts)
   - **3. Dead Ends / Do Not Repeat** (failed hypotheses, rejected approaches, environment gotchas)
   - **4. Exact Next Wave Scope** (numbered next steps + key file paths)
   Keep the initial prompt short — point directly at `handoff.md` and list the outgoing
   `transcript.jsonl` strictly as a deep-archaeology escape hatch.
3. **Archiving Handoff = Full `/wrap` First (Mechanically Enforced):** Whenever a
   handoff ends by archiving the outgoing session (the **default for Mode 1: Wave /
   Low-Context Handoffs**, or any mode where `--archive` is requested), you **MUST
   execute `/wrap` Steps 1–3 BEFORE running `handoff_conversation.py launch --archive`**:
   - **Step 1 (Docs, Repos, Changelogs, Commit & Push):** Run `publish_session_docs.py`
     (which automatically skips ephemeral `handoff*.md` / `triage-*.md`), audit touched
     Git repos, update `CHANGELOG.md` for notable completed changes, and commit/push
     verified work (+ fast-forward clean peers / `sync.py install` for plugin edits).
     *(Smart WIP rule: if the working tree holds intentional incomplete/unverified WIP
     meant specifically for the next wave to finish, honor `/wrap`'s Hold gate — do NOT
     commit broken code; commit completed milestones only and record the exact dirty WIP
     in `handoff.md`.)*
   - **Step 2 (Cortex Distillation):** Distill durable facts, decisions, SHAs, and
     lessons via `memory_store` / `kg_upsert_relation` / `artifact_upsert`.
   - **Step 3 (Dream, Obsidian Vault & Peer Sync):** Run
     `cortex_dream(export_vault=true, sync_peers=true)` so the incoming session boots
     with up-to-date Cortex memory, transcripts, and synced peers.
   - **Step 4 (Atomic Launch + Archive):** Now run `handoff_conversation.py launch`
     with `--archive --unpin-old --wrap-completed --wrap-summary "<1-line wrap receipt>"`
     so `handoff.md` captures the **post-wrap Git HEAD SHA** (zero race condition!) and
     the outgoing chat archives ONLY after `CreateConversation` succeeds.
   - `handoff_conversation.py` **fails closed** if `--archive` is passed without
     `--wrap-completed` (or `--skip-wrap-reason` if the user explicitly opted out of
     wrapping). Skip archiving if `/wrap` Steps 1–3 hit a hard blocker needing a reply in
     this thread. Never call `DeleteConversation`.
   - **Non-archiving handoffs** (`side-quest`, `cross-project` without `--archive`, or a
     wave handoff where the user explicitly asks to keep this session open) do **not** run
     full `/wrap` so parallel spin-offs stay instant and non-disruptive.
4. **Return a Clickable Jump Link:** `CreateConversation` starts the new thread in the
   sidebar without forcibly stealing window focus — always surface the returned
   `[Title](conversation://<new-id>)` link prominently in your reply.

## Helper Script Path

- macOS / Linux: `python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py"`
- Windows PowerShell: `python "$HOME\.gemini\config\plugins\cortex\scripts\handoff_conversation.py"`

*(If a terminal sandbox blocks loopback HTTP `403` / connection refused, rerun only the
`handoff_conversation.py` command outside the sandbox.)*

## Mode 1: Wave / Low-Context Handoff (`--mode wave`, default)

Use when context is filling up or pushing the next phase/wave to a clean session in the
same project. **By default, a Wave Handoff wraps and archives the outgoing session**
(unless the user asks to keep it open):

1. **Run Full `/wrap` Steps 1–3 First** (see `skills/wrap/SKILL.md` — publish sanitized
   session docs, audit touched Git repos + update `CHANGELOG.md` + commit/push completed
   work while leaving intentional unverified next-wave WIP intact, distill durable
   knowledge to Cortex, and run `cortex_dream(export_vault=true, sync_peers=true)`).
   *(Skip Step 1 only if the user explicitly asked to keep the outgoing conversation open
   without archiving, or explicitly opted out of wrapping.)*
2. *(Optional)* Run `inspect` to verify detected session model and post-wrap git snapshot:
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" inspect
   ```
3. Launch with `--packet-json -` (preferred for clean multi-line quoting) or CLI flags:
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" launch --packet-json - <<'JSON'
   {
     "mode": "wave",
     "title": "Wave 2: <Concise Title>",
     "wave": "wave-2",
     "goal": "<Exact objective for the new session>",
     "verify_gate": "<Exact test/verify command or binary pass condition>",
     "verified_state": [
       "<Verified service/build/runtime fact>"
     ],
     "dead_ends": [
       "<Failed approach or trap — do NOT repeat>"
     ],
     "next_steps": [
       "<Step 1>",
       "<Step 2>"
     ],
     "key_files": [
       "/abs/path/to/primary_file"
     ],
     "autonomous_loop": false,
     "archive": true,
     "unpin_old": true,
     "wrap_completed": true,
     "wrap_summary": "<Repo SHA/push status, Cortex memories saved, Vault SHA & peer sync>"
   }
   JSON
   ```
   - Set `"archive": false` (and omit `"wrap_completed"`) if the user wants to keep this
     outgoing session open.
   - Set `"autonomous_loop": true` (or `--autonomous-loop`) to embed a `/goal`-style
     verify-until-green contract directly in the prompt (since client-only `/goal` slash
     shortcuts do not expand over RPC).
   - Pass `--stage-only` if the user wants the conversation created idle with no prompt so
     they can open it and run `/goal` or `/boost` manually while referencing `handoff.md`.

## Mode 2: Side-Quest Offloading (`--mode side-quest`)

Use mid-session when an unrelated bug, audit, or tangent appears and should run in parallel
without polluting the current context window:

```bash
python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" launch \
  --mode side-quest \
  --title "Side-Quest: <Short Topic>" \
  --goal "<Isolated investigation or fix>" \
  --verify-gate "<Pass condition>" \
  --dead-end "<Any already-ruled-out cause>" \
  --next-step "<First check>"
```

- Preserves the current session's exact model by default; pass `--model flash` (or another
  model) **only** if the user explicitly asks for a lighter triage model.
- Leaves the current conversation open and unarchived.

## Mode 3: Cross-Project Relay (`--mode cross-project`)

Use after landing work in one repo to kick off the downstream integration wave directly
inside another Antigravity project workspace:

1. List registered projects (from `~/.gemini/config/projects/*.json`):
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" projects
   ```
2. Launch targeting `--project <name|repo-folder|uuid>` (automatically captures git SHAs
   and dirty previews from **both** source and target repos):
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" launch \
     --mode cross-project \
     --project PhysProof \
     --title "Relay: <Downstream Integration>" \
     --goal "<How to integrate upstream SHA/changes>" \
     --verify-gate "<Target repo verify gate>" \
     --next-step "<Downstream step 1>"
   ```

## Mode 4: Event-Driven Morning Triage (`enqueue` / `queue` / `drain` / `scaffold-sidecar`)

Turn overnight background failures (Colab runs, systemd timers, Homelab alerts) into
pre-triaged interactive conversations waiting in your sidebar:

1. **Headless Producer (cron / systemd / script — needs ZERO Antigravity env vars):**
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" enqueue \
     --source physproof-overnight-purity \
     --severity critical \
     --project PhysProof \
     --title "Purity Regression in RingTheory" \
     --summary "2 lemmas failed verification on Colab U2" \
     --log-path "$HOME/.local/share/forge-nightly/latest_morning_digest.md" \
     --dedupe-key physproof-purity-ringtheory
   ```
   Writes a secret-scrubbed, deduped JSON item into `~/.gemini/cortex/triage_queue/pending/`.
2. **Inspect Queue:** `handoff_conversation.py queue` (Cortex `SessionStart` also surfaces
   a compact notice automatically ONLY when `pending/` is non-empty — zero token overhead
   when empty).
3. **Drain Into Sidebar Conversations:**
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" drain
   ```
   Spawns one focused sidebar conversation per pending item (critical first, pinned on
   `critical`, redacted log tails attached, atomically moved `pending/` → `done/`).
4. **Scheduled Morning Sidecar (Optional):**
   Run `handoff_conversation.py scaffold-sidecar --write` to stage a **DISABLED**
   `morning-event-triage` sidecar under `~/.gemini/config/sidecars/morning-event-triage/sidecar.json`
   (never auto-enable; follow the `automation` skill and surface
   `<automation-card sidecar-id="morning-event-triage"></automation-card>` for opt-in).

## Reply Format After Launch

Keep your response concise and immediately actionable:
- Clickable jump link: `[<Title>](conversation://<new-id>)`
- Exact **model**, **project**, **mode**, and **packet path** (`file:///...`)
- If archived (full `/wrap` + handoff): include the concise `/wrap` receipt — Git repo/changelog/commit/push & peer sync status (or intentional WIP left for the next wave), Cortex memories distilled, Obsidian Vault SHA & synced peer counts, and confirmation that this conversation was archived.
- Otherwise confirm this conversation was left open (plus any fallback warning).
