#!/usr/bin/env node
/**
 * Hermetic regression test suite for ~/.config/hex/hex.config.ts deterministic transforms.
 * Verifies 56 real-world positive dictation fixes + negative English false-positive guards
 * across dedup-stutters, skill-activations, contextual-tech-polish, and question-mark-restore.
 *
 * Usage:
 *   node plugins/command-deck/tests/test_hex_transforms.mjs [path/to/hex.config.ts]
 */
import assert from "node:assert/strict"
import fs from "node:fs"
import { stripTypeScriptTypes } from "node:module"
import os from "node:os"
import path from "node:path"
import vm from "node:vm"

const cliArgs = process.argv.slice(2)
const jsonMode = cliArgs.includes("--json")
const posArgs = cliArgs.filter((a) => a !== "--json")
const configPath = posArgs[0] || path.join(os.homedir(), ".config", "hex", "hex.config.ts")
if (!fs.existsSync(configPath)) {
  if (jsonMode) {
    console.log(JSON.stringify({ ok: true, skipped: true, passed: 0, failed: 0, total: 0, durationMs: 0, cases: [] }))
  } else {
    console.log(`SKIP: Hex transform config not found at ${configPath}`)
  }
  process.exit(0)
}

// Strip TypeScript annotations the same way Hex's embedded QuickJS runtime does
const rawTs = fs.readFileSync(configPath, "utf8")
const stripped = typeof stripTypeScriptTypes === "function"
  ? stripTypeScriptTypes(rawTs, { mode: "strip" })
  : rawTs
      .replace(/interface\s+\w+\s*\{[\s\S]*?\}/g, "")
      .replace(/:\s*ReadonlyArray<readonly \[RegExp, string\]>/g, "")
      .replace(/:\s*readonly SkillRule\[\]/g, "")
      .replace(/\(text:\s*string\):\s*string/g, "(text)")
      .replace(/,\s*(word|cmd|lead|w1|w2|full):\s*string/g, ", $1")
      .replace(/,\s*offset:\s*number/g, ", offset")
const jsCode = stripped
  .replace(/^import\s+.*$/gm, "")
  .replace(/export\s+default\s+defineHexConfig\(/, "module.exports = (")

const ctx = { module: { exports: null } }
vm.runInNewContext(jsCode, ctx)
const t = ctx.module.exports.transformations

function runAI(input) {
  let s = input
  s = t["dedup-stutters"].transform(s)
  s = t["skill-activations"].transform(s)
  s = t["contextual-tech-polish"].transform(s)
  s = t["question-mark-restore"].transform(s)
  return s
}

const cases = [
  // --- SOUL.md / USER.md / AGENTS.md / CHANGELOG.md / README ---
  [
    "Take a look at the sole document, take a look at all the pre-hooks, pre-session hooks, the user MD.",
    "Take a look at SOUL.md, take a look at all the pre-hooks, pre-session hooks, the USER.md.",
  ],
  [
    "Let's audit all the pre-hooks the agents file the sole I'm not sure if they're optimized for this project. Let's let's take a deep look at all the prompts hidden prompts the the hooks the pre-session stuff like user MD and Sol MD and then of course agents MD",
    "Let's audit all the pre-hooks the agents file SOUL.md I'm not sure if they're optimized for this project. Let's take a deep look at all the prompts hidden prompts the hooks the pre-session stuff like USER.md and SOUL.md and then of course AGENTS.md",
  ],
  [
    "Do a comprehensive audit of our session start hook. I want to look at the soul. I want to look at heartbeat all the pre-session hooks. Maybe grill me. Grill me so that we can better design the soul and stuff.",
    "Do a comprehensive audit of our session start hook. I want to look at SOUL.md. I want to look at heartbeat all the pre-session hooks. Maybe grill me. /grill-me so that we can better design SOUL.md and stuff.",
  ],
  [
    "Make the repo read me rich and informative",
    "Make the repo README rich and informative",
  ],
  // Negative guards for soul/sole
  [
    "The sole purpose of this script is speed.",
    "The sole purpose of this script is speed.",
  ],
  [
    "Check the sole reason why pre-hooks fired.",
    "Check the sole reason why pre-hooks fired.",
  ],
  [
    "He is the sole owner of the domain.",
    "He is the sole owner of the domain.",
  ],
  [
    "We need some soul searching before deciding.",
    "We need some soul searching before deciding.",
  ],

  // --- Domains & PhysProof URLs ---
  [
    "When we work on Lean OS, how is it reflected in the fizzproof.thisness.s live web app",
    "When we work on Lean OS, how is it reflected in the physproof.example.com live web app",
  ],
  [
    "link it in the fistproof.distance.s",
    "link it in the physproof.example.com",
  ],
  [
    "push it PhysProof dot this this dot us",
    "push it physproof.example.com",
  ],
  [
    "Example Project Pt.distness.us.",
    "Example Project pt.example.com.",
  ],
  [
    "start a conversation in the FizzBroof Lean Source project",
    "start a conversation in the PhysProof Lean Source project",
  ],
  [
    "anytime we work on PhysProof Source SLEN we want it streaming live",
    "anytime we work on PhysProof source / Lean we want it streaming live",
  ],

  // --- Silicon vs Silicone ---
  [
    "base it off of the Arch Linux, the Aurora Silicone",
    "base it off of the Arch Linux, the Aurora Silicon",
  ],
  [
    "the PhysProof SOC the silicone Isn't RISC V the silicon",
    "the PhysProof SoC the silicon Isn't RISC-V the silicon",
  ],
  [
    "I need a clear silicone phone case from Amazon.",
    "I need a clear silicone phone case from Amazon.",
  ],

  // --- mac-host / host frames ---
  [
    "And book is back online.",
    "And mac-host is back online.",
  ],
  [
    "migrate all the movie files from Legion and Book.",
    "migrate all the movie files from Legion and mac-host.",
  ],
  [
    "We're gonna go path A for both my Legion and book.",
    "We're gonna go path A for both my Legion and mac-host.",
  ],
  [
    "Pixel, Legion, Book, Nano, Slate, Zima.",
    "Pixel, Legion, mac-host, Nano, Slate, Zima.",
  ],
  [
    "Keep it in your knowledge book or read a book about audiobooks.",
    "Keep it in your knowledge book or read a book about audiobooks.",
  ],

  // --- Stutters & Whitelist ---
  [
    "make it a polished AAA plus plus repo",
    "make it a polished AAA++ repo",
  ],
  [
    "a complete perfect A plus plus repo",
    "a complete perfect A++ repo",
  ],
  [
    "What happened to the icons for the for the six plugins",
    "What happened to the icons for the six plugins?",
  ],
  [
    "Why are the fans ripping? What what what can we do",
    "Why are the fans ripping? What can we do?",
  ],
  [
    "Can we can we verify Hyprland with lean",
    "Can we verify Hyprland with Lean?",
  ],
  [
    "offer or to log to log the final decision",
    "offer or to log the final decision",
  ],
  [
    "Automate, automate, automate.",
    "Automate, automate, automate.",
  ],
  [
    "I know that that works.",
    "I know that that works.",
  ],

  // --- Skill Activations ---
  ["Wrap it up.", "/wrap"],
  ["We'll wrap it up.", "/wrap"],
  ["I'll wrap it up.", "/wrap"],
  ["Commit, push, sync, and wrap up.", "/wrap Commit, push, and sync."],
  ["Yeah, let's run council and then run the PhysProof system fixes", "/council and then run the PhysProof system fixes"],
  ["I want to do deep research on WebAssembly", "/deep-research WebAssembly"],
  ["We need to do a hex speech-to-text optimization run. Look at soul.", "/atlas Run the Hex dictation & speech-to-text optimization audit: Look at SOUL.md."],
  ["yeah let's brainstorm and grill me", "yeah let's brainstorm and /grill-me"],
  ["Keep it super basic. And then grill me on the style guides.", "Keep it super basic. And then /grill-me on the style guides."],
  // Single-trigger guard on repeated mid-sentence "grill me"
  ["Keep it super basic. And then grill me on style. Grill me on tech.", "Keep it super basic. And then /grill-me on style. Grill me on tech."],
  // Negative skill guards
  ["If you need to grill me or do some deep research, let me know.", "If you need to grill me or do some deep research, let me know."],
  ["Let's take a look at the council skill.", "Let's take a look at the council skill."],
  ["I think you should grill me on the column layout.", "I think you should grill me on the column layout."],

  // --- Tech fixes ---
  ["Tail scales back up.", "Tailscale's back up."],
  ["Antigravity has full pseudo permissions", "Antigravity has full sudo permissions"],
  ["daily cash hit rates and model breakdowns", "daily cache hit rates and model breakdowns"],
  ["Yeah, commit the vertex to Cortex memory", "Yeah, commit the verdict to Cortex memory"],
  ["update PhysProof and Claude up our GitHub repo", "update PhysProof and clean up our GitHub repo"],
  ["related to Antigravity or Aggie", "related to Antigravity or agy"],
  ["Antigravity EG Gemini will be the operator", "Antigravity agy Gemini will be the operator"],
  ["better toolchains for heavy coal builds", "better toolchains for heavy cold builds"],
  ["How does P equals B QP relate to fuel in lean code", "How does P = BQP relate to fuel in Lean code?"],
  ["verify it with lean", "verify it with Lean"],

  // --- Trailing question marks ---
  ["So this has to remain plugged in. Is that for a total of 30 days", "So this has to remain plugged in. Is that for a total of 30 days?"],
  ["What is taking so long? What can we do about it", "What is taking so long? What can we do about it?"],
  ["Can we use a remote", "Can we use a remote?"],
  ["Let me know. What I need is more speed", "Let me know. What I need is more speed"],

  // --- Cloud Code -> Claude Code (positive & negative English guard) ---
  ["Let's run Cloud Code with Antigravity mcp.", "Let's run Claude Code with Antigravity mcp."],
  ["Deploy our cloud code to the staging bucket.", "Deploy our cloud code to the staging bucket."],
]

const t0 = Date.now()
let passed = 0
let failed = 0
const results = []
for (const [inp, exp] of cases) {
  const got = runAI(inp)
  let ok = false
  try {
    assert.equal(got, exp)
    passed++
    ok = true
  } catch {
    failed++
    if (!jsonMode) {
      console.error(`FAIL:\n  IN : ${inp}\n  EXP: ${exp}\n  GOT: ${got}`)
    }
  }
  results.push({ input: inp, expected: exp, got, passed: ok })
}
const durationMs = Date.now() - t0
if (jsonMode) {
  console.log(JSON.stringify({ ok: failed === 0, passed, failed, total: cases.length, durationMs, cases: results }))
} else {
  console.log(`Passed ${passed}/${cases.length} Hex transform tests (${failed} failed).`)
}
if (failed > 0) process.exit(1)
