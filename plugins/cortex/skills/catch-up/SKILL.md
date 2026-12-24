---
name: catch-up
description: >-
  Re-enter an idle or older Antigravity conversation with minimal cognitive load, or cleanly
  drop and archive it if the work is no longer needed. Runs a single-call multi-source
  preflight probe (`handoff_conversation.py catchup --fetch`) across multi-remote Git drift
  (`origin` + `zima`), newer active/archived sibling conversations, Cortex memory, live
  background tasks/cloud runs, and optional GitHub PRs — then classifies into DROP
  (handle-only cleanup + archive), CONTINUE (conceptual drift audit + disposable-worktree
  rebase + 15-second 4-part ELI5), or CONTINUE + RE-HANDOFF (fresh same-model `/handoff`
  when thread context is bloated/stale). Use whenever the user says `/catch-up`, "catch up",
  "catch me up", "where did we leave off", or asks whether an old thread is still needed.
---

# Catch Up (`/catch-up`)

Get back into flow on an idle Antigravity thread in **15 seconds**, or clear it out cleanly
if another session or commit already superseded it.

## Upfront Authorization & Hard Guardrails

Saying `/catch-up`, *"catch up"*, or *"catch me up"* authorizes:
- Fetching `origin` / `zima` (non-destructive) and inspecting sibling chats, Cortex memory,
  live tasks, and optional GitHub PRs.
- Stopping **this thread's own** task-started resources strictly by verified handle (task ID,
  PID after checking cmdline, exact temp branch/DB name — **never** by port, process name,
  or wildcard).
- Rebasing a **task-owned feature branch** in a disposable worktree (if dirty) and pushing
  `--force-with-lease` against the pre-rebase head SHA on non-default branches.
- Archiving this conversation via `archive_conversation.py --unpin` on a clear **DROP**.

**Hard Stops (Never Violate):**
- **Never** force-push `main`/`master` or a shared/public default branch, and **never** merge
  or close someone else's PR.
- **Never** delete or overwrite user-owned dirty worktree files (list them cleanly instead).
- **Never** stop active `physproof` Colab sessions or unrelated peer jobs.
- **Never** leak your surname, personal email, local paths, or secrets on GitHub (use
  only your public handle), and honor any hard stop recorded in memory.
- **Never** call `DeleteConversation` — settling uses `archive_conversation.py --unpin`.

## Step 1: Single-Call Preflight Probe + Live Relevance Triage

1. Run the deterministic preflight probe first:
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/handoff_conversation.py" catchup --fetch
   ```
   *(Windows PowerShell: `python "$HOME\.gemini\config\plugins\cortex\scripts\handoff_conversation.py" catchup --fetch`.)*
   This returns in one call:
   - True thread idle duration (`idle_hours`, anchored before this turn's prompt), step/turn
     counts, transcript size, and `context_bloat_level` (`low` / `medium` / `high`).
   - Git branch, ahead/behind vs `origin` and `zima`, dirty preview, and commits/files landed
     on the default branch **since this thread went idle**.
   - Newer active **and** archived sibling conversations in the same `projectId` (catching
     fixes already shipped and `/wrap`ped in another chat!).
   - Optional GitHub PR status (degrades gracefully when `gh` is unauthenticated).
2. Cross-check **Cortex** (`cortex_recall` on this thread's core topic/subsystem) — plus
   `manage_task(list)` and `cloud_status` if this thread started background tasks or Colab/GCP
   runs.
3. Answer four questions against live reality:
   - Was this work already merged, landed on `origin`/`zima`, or completed in a newer sibling
     conversation?
   - Does the problem still exist on the current default branch, or did newer architecture
     obsolete it?
   - Are there live blockers, dirty files, or orphaned tasks tied to this thread?
   - If still needed, is this thread's context still lean (`low`/`medium`) or stale/bloated
     (`high` / `rehandoff_recommended: true`)?

**Disposition Rule:** Choose **DROP** *only* when the evidence is clear. Choose **CONTINUE**
whenever the work is still needed or borderline. Choose **CONTINUE + RE-HANDOFF** when the
work is still needed *and* the thread context is bloated/stale or had a major base pivot.

---

## Outcome A: `DROP` — Clean Up & Settle

1. **Close own artifacts (if applicable):** If this thread opened its own obsolete PR or temp
   branch (and `gh` is authed), close only *our* PR with a one-line reason (only your public handle, zero secrets/PII; confirm first if public/shared).
2. **Handle-Only Cleanup:** Stop only resources started by this thread using exact recorded
   handles (`manage_task(kill)` by TaskId, verified PID + cmdline, or exact orphaned non-`physproof`
   Colab session). Leave shared data and user-owned dirty worktree files untouched and note them.
3. **Minimal Cortex Note (Optional):** Store a 1-line decision via `memory_store` *only* if
   dropping establishes a durable architectural fact; skip ephemeral chatter.
4. **Settle (Archive):** Only if every cleanup step succeeded, archive this conversation:
   ```bash
   python3 "$HOME/.gemini/config/plugins/cortex/scripts/archive_conversation.py" --unpin
   ```
   Post a 3-line receipt citing the exact commit SHA or sibling `[Title](conversation://<id>)`
   that superseded this thread, any untouched dirty files noted, and confirmation that the
   chat is archived. On any cleanup failure, leave the thread unarchived and report the blocker.

---

## Outcome B: `CONTINUE` — Conceptual Modernize & 15-Second ELI5

1. **Conceptual Drift Audit (Not a Blind Rebase):**
   - Inspect `commits_since_idle` and `touched_files_since_idle` on the default branch for
     **conceptual conflicts** — changed APIs, schemas, invariants, or deleted/moved files.
     *A clean rebase does not prove the implementation still fits.*
   - If the goal still holds but the old implementation no longer fits the new architecture,
     **stop before rebasing/pushing** and describe the smallest credible rewrite in the ELI5.
   - Otherwise, if on a task-owned feature branch behind base:
     - Use a **disposable git worktree** if the active checkout has uncommitted user edits.
     - Rebase onto the fetched default ref, verify intent with `git range-diff`, run focused
       checks for the touched area, and push `--force-with-lease` against the pre-rebase SHA
       (only if a remote tracking branch/PR already exists).
     - On `main`/`master` with no feature branch, leave dirty edits untouched and report the
       exact `behind`/`dirty` posture.
2. **15-Second Scannable ELI5 (Strictly Concise — No Commit Logs or Diff Play-by-Play):**
   Leave the thread unarchived and output exactly four tight blocks:
   - **What this is:** One sentence on the problem and why it still matters.
   - **Where it's at:** Branch/PR/sibling links, what's already built, conceptual drift or
     rebase status, and live check state.
   - **What's left:** 1–3 bullets on actual blockers or remaining work.
   - **Next step:** One concrete action or single decision, recommendation first.

---

## Outcome C: `CONTINUE + RE-HANDOFF` — Modernize & Escalate to `/handoff`

When the work is still needed **and** `rehandoff_recommended` is `true` (heavy/bloated
transcript or major architectural shift since idle):
1. Deliver the exact **15-second ELI5** from Outcome B above (including any conceptual drift
   discovered).
2. Explicitly recommend switching to a fresh, exact-same-model session via **`/handoff`**
   (which runs `/wrap` Steps 1–3 first, writes a clean modernized `handoff.md` with the newly
   verified ground truth & dead ends, launches the exact current model, and archives this
   bloated thread).
3. If the user says *"go ahead"* (or asked for *"catch up and hand off"* upfront), invoke the
   `/handoff` skill immediately.
