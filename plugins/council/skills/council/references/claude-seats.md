# On-Axis Claude Cognitive Seats & Bitflux `> 30%` Routing (`claude-peer`)

Cross-family deliberation (Gemini + Claude Opus) breaks single-family belief martingales because distinct pretraining and RLHF pipelines decorrelate blind spots.

## 1. Bitflux 5H / 7D Remaining-Quota Allocation Matrix (`claude=auto`)

Read `~/.config/bitflux/claude_usage_cache.json` locally (`five_hour: null` = `100%` remaining; `min_rem = min(five_h_remaining_pct, seven_d_remaining_pct)`):

| Quota Band | Condition | Tier 1 (`quick`) | Tier 2 (`standard`) | Tier 3 (`deep` · Deep Council) | `tribunal` / Tier 4 (`swarm`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`abundant`** | **`min_rem > 30%`** (`used < 70%`) | `2` native + **`1` `claude-falsifier`** (1-seat stateless) | `4` native + **`2` Claude** (`falsifier`, `code-surgeon`) via `--agents-file` + DISSENT early-stop | `5` native (+0–2 spec) + **`3` Claude** (`falsifier`, `code-surgeon`, `minimalist`/`formal-guardian`) via `--agents-file` + **`claude-shadow-arbiter`** | Gemini Blue vs Claude Red clash (+ optional `--mode edit` isolated worktree benchmark spike in `swarm`) |
| **`conserve`** | **`15% < min_rem <= 30%`** | `3` native (`0` Claude) | `4` native + **`1` `claude-falsifier`** (stateless) | `5` native + **`2` Claude** (`falsifier`, `code-surgeon`) via `--agents-file` | `1` stateless `claude-falsifier` Red Prosecutor |
| **`depleted` / `1-hop`** | **`min_rem <= 15%`**, `DEPTH >= 1`, or `claude-peer` absent | `3` native (`model="inherit"`) | `5` native (`model="inherit"`) | `5–7` native (`model="inherit"`) | `100%` native `swarm` / `run_workflow` |

## 2. The Five On-Axis Claude Cognitive Seats

Grounded in Anthropic's Assistant Axis research: **zero theatrical roleplay**; differentiate strictly via reference-class priors, `Read`/`Grep`/`Glob` verification duties, and asymmetric scoring penalties:

1. **`claude-falsifier` (Prosecutor):**
   - *Prior:* 70% of multi-repo migrations and new abstractions miss a hidden coupling or fail to beat a `<= 50`-LOC patch.
   - *Loss Rule:* **Zero credit** for `APPROVE_WITH_GATES`. Scored strictly on exhibiting a concrete `file:line` / `EV-*` counterexample or a `<= 20%`-effort baseline achieving `>= 80%` value.
2. **`claude-code-surgeon` (Empirical Symbol & Error-Path Verifier):**
   - *Prior:* Design summaries diverge from actual symbol tables, call graphs, lock scopes, and error paths.
   - *Loss Rule:* Must execute `Grep`/`Read` on touched modules; forbidden from repeating uninspected architecture claims.
3. **`claude-minimalist` (Subtractive Operator):**
   - *Prior:* Every new daemon, table, or config knob imposes compounding maintenance tax across hosts.
   - *Loss Rule:* Scored positively on net LOC/components deleted without weakening safety invariants.
4. **`claude-formal-guardian` (Fail-Closed Boundary & TCB Auditor):**
   - *Prior:* Any invariant enforced only by prompt prose rather than a fail-closed check, type, test, or OS boundary will eventually leak.
   - *Loss Rule:* Zero credit for prompt-only mitigations; requires mechanical enforcement and negative tests.
5. **`claude-shadow-arbiter` (Cross-Family Minority Dissent Judge):**
   - *Prior:* Single-family Chairmen systematically over-weight their own model family's phrasing.
   - *Loss Rule:* Audits anonymized R2 briefs + Borda scores strictly to rescue unrefuted minority objections into `minority_dissent_md` and an armed `dissent_trigger`.

## 3. Dual `claude-peer` Execution Modes & 6 Hard Engineering Rules

1. **Parent-Level Concurrency:** Invoke `claude-peer` via `run_command` at the parent orchestrator turn **in parallel with `run_workflow`** — never inside a `run_workflow` child agent.
2. **Mode A — Single-Seat Stateless (`1` Claude seat):**
   ```bash
   claude-peer run --mode read --cwd "$TARGET_DIR" --wait 90 --max-budget-usd 4 \
     --append-system-prompt-file "$SCRATCH/shared_prefix.txt" \
     --schema "$SCRATCH/r1_schema.json" < "$SCRATCH/claude_r1_prompt.txt"
   ```
3. **Mode B — Schema-Sanitized `--agents-file` (`2–3` Claude seats under 1 `flock` lease):**
   ```bash
   claude-peer run --mode read --cwd "$TARGET_DIR" --wait 90 --max-budget-usd 12 \
     --agents-file "$SCRATCH/claude_agents.json" \
     --append-system-prompt-file "$SCRATCH/shared_prefix.txt" \
     --schema "$SCRATCH/multi_r1_schema.json" < "$SCRATCH/claude_chamber_r1.txt"
   ```
   `claude-peer --agents-file` automatically strips inline `mcpServers`, `hooks`, and write tools, rejects privilege escalation (`permissionMode != "dontAsk"` or nested `Agent` tools), enables top-level `Agent` in `--tools`, and scales `--max-budget-usd`.
4. **Never `--resume` Into Round 2:** Always run Round 2 as a fresh **stateless** `claude-peer run` with the cached `--append-system-prompt-file` prefix + shuffled `Brief 1..N` packet. This preserves Full Response Anonymization and avoids cumulative `--max-budget-usd` session aborts while hitting Anthropic's 5-minute prompt cache.
5. **Non-Repo Strategy Decisions:** Never pass `--cwd ~` (`claude-peer` rejects `$HOME` with `EXIT_USAGE=2`). Pass `--cwd "<Artifact Directory Path>/scratch"` and stage Phase 0 evidence files there for Claude to `Read`.
6. **Graceful Fallback:** If `claude-peer` returns `EXIT_BUSY (75)`, `EXIT_REFUSED (77)`, or times out, log the fallback and proceed immediately with native `model="inherit"` quorum.
