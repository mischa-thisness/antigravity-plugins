// Dedicated Hex Studio Pillar (Voice/STT Trainer + QuickJS 4-Stage Sandbox + Hex Annotate Gallery & Route Debugger)

let hexSandboxInput = "Take a look at the sole document and grill me on lean code";
let hexSandboxResult = null;
let hexRegResult = null;
let hexDrillIdx = 0;
let hexDrillFeedback = "";
let hexAnnotateInspect = null;
let hexRouteDebugResult = null;
let hexBusy = false;
let hexTddResults = {};
let hexCompileDraft = null;

async function testSayItOnceTdd(bundleId, spec) {
  if (!spec || !spec.pattern) return;
  hexBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: {
        action: "say_it_once_tdd",
        pattern: spec.pattern,
        replacement: spec.replacement,
        positive_input: spec.positiveInput || "",
        positive_expected: spec.positiveExpected || "",
        negative_input: spec.negativeInput || "Verify regular English text stays untouched.",
      }
    });
    const sc = res && res.structuredContent;
    if (sc) {
      hexTddResults[bundleId] = sc;
      showToast(sc.ok ? `TDD PASS (${sc.existingPassed}/${sc.existingTotal} existing + new guard)!` : (sc.error || "TDD guard failed"));
    }
  } catch (e) { showToast("TDD gate error: " + String(e)); }
  finally { hexBusy = false; render(); }
}

async function applySayItOnceBundle(bundle) {
  if (!bundle) return;
  hexBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "say_it_once_apply", bundle, sync_peers: false }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.sayItOnce && ATLAS) ATLAS.sayItOnce = sc.sayItOnce;
    showToast(sc && sc.ok ? `Applied across: ${(sc.appliedLanes || []).join(", ")}` : ((sc && sc.errors && sc.errors.join("; ")) || "Apply failed"));
  } catch (e) { showToast("Say-It-Once apply error: " + String(e)); }
  finally { hexBusy = false; render(); }
}

async function runSayItOnceCompiler() {
  hexBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_dictation_audit", arguments: { action: "say_it_once_compile" } });
    const sc = res && res.structuredContent;
    if (sc && sc.sayItOnce && ATLAS) ATLAS.sayItOnce = sc.sayItOnce;
    showToast(sc && sc.ok ? "Gemini Say-It-Once 3-Way Compiler launched ($0)." : ((sc && sc.error) || "Compiler failed"));
  } catch (e) { showToast("Compiler error: " + String(e)); }
  finally { hexBusy = false; render(); }
}

async function compileHexAnnotateCapture(captureId) {
  hexBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "annotate_compile", capture_id: captureId, mode: "auto" }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.hexAnnotate && ATLAS) ATLAS.hexAnnotate = sc.hexAnnotate;
    if (sc && sc.compiled) hexCompileDraft = sc;
    showToast(sc && sc.ok ? `Compiled capture as '${sc.compiled?.category || 'action'}' (+ Gemini refinement running).` : ((sc && sc.error) || "Compile failed"));
  } catch (e) { showToast("Compile capture error: " + String(e)); }
  finally { hexBusy = false; render(); }
}

async function runDictationAudit(syncPeers) {
  if (dictBusy) return;
  dictBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "run", sync_peers: !!syncPeers, days: 14 }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.audit && ATLAS) {
      ATLAS.dictationAudit = sc.audit;
      if (sc.hexAnnotate) ATLAS.hexAnnotate = sc.hexAnnotate;
      if (sc.sayItOnce) ATLAS.sayItOnce = sc.sayItOnce;
      updateTopBadges();
      showToast(`Hex Studio refreshed (Health ${sc.audit.summary?.healthScore || 0}/100).`);
    }
  } catch (e) { showToast("Hex audit failed: " + String(e)); }
  finally { dictBusy = false; render(); }
}

async function syncHexParityNow() {
  if (dictBusy) return;
  dictBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_dictation_audit", arguments: { action: "sync_parity" } });
    const sc = res && res.structuredContent;
    if (sc && sc.audit && ATLAS) ATLAS.dictationAudit = sc.audit;
    showToast(sc && sc.ok ? "Synced 1:1 Hex config parity across online peers." : ((sc && sc.error) || "Parity sync failed"));
  } catch (e) { showToast("Parity sync failed: " + String(e)); }
  finally { dictBusy = false; render(); }
}

async function quickAddHexVocab(term, soundsLike, btn) {
  if (!term) return;
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "add_vocab", term, sounds_like: soundsLike || "", sync_peers: true }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.audit && ATLAS) ATLAS.dictationAudit = sc.audit;
    showToast(`Added "${term}" to Hex vocabulary.`);
    render();
  } catch (e) { showToast("Add vocab failed: " + String(e)); }
}

async function quickAddHexRepl(matchedPhrase, output, btn) {
  if (!matchedPhrase || !output) return;
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "add_replacement", matched_phrase: matchedPhrase, output, sync_peers: true }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.audit && ATLAS) ATLAS.dictationAudit = sc.audit;
    showToast(`Added replacement "${matchedPhrase}" → "${output}".`);
    render();
  } catch (e) { showToast("Add replacement failed: " + String(e)); }
}

async function runHexSandboxTrace() {
  const inp = document.getElementById("hexSandboxInp");
  hexSandboxInput = (inp ? inp.value : hexSandboxInput) || "";
  if (!hexSandboxInput.trim()) return;
  hexBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "sandbox_trace", phrase: hexSandboxInput }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.trace) hexSandboxResult = sc.trace;
    else showToast((sc && sc.error) || "Sandbox trace failed");
  } catch (e) { showToast("Sandbox error: " + String(e)); }
  finally { hexBusy = false; render(); }
}

async function runHexTransformSuite() {
  hexBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "run_transform_tests" }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.testSuite) {
      hexRegResult = sc.testSuite;
      showToast(`QuickJS Transform Suite: ${hexRegResult.passed}/${hexRegResult.total} PASS`);
    } else showToast((sc && sc.error) || "Transform test run failed");
  } catch (e) { showToast("Transform test error: " + String(e)); }
  finally { hexBusy = false; render(); }
}

async function inspectHexAnnotateCapture(captureId) {
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "annotate_inspect", capture_id: captureId }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.capture) { hexAnnotateInspect = sc.capture; render(); }
  } catch (e) { showToast("Inspect capture error: " + String(e)); }
}

async function debugHexAnnotateRoute(target) {
  const inp = document.getElementById("hexRouteTarget");
  const val = target || (inp ? inp.value : "") || "";
  if (!val) return;
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "annotate_route", target: val }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.routeResult) { hexRouteDebugResult = sc.routeResult; render(); }
  } catch (e) { showToast("Route debug error: " + String(e)); }
}

function checkHexDrillInput(expected) {
  const val = (document.getElementById("hexDrillInput")?.value || "").trim();
  const ok = val.toLowerCase() === String(expected || "").trim().toLowerCase();
  hexDrillFeedback = ok ? `✓ Exact match! ("${val}")` : `Δ Got "${val}" vs expected "${expected}"`;
  rpcSend("tools/call", {
    name: "atlas_dictation_audit",
    arguments: { action: "record_drill", target: expected, matched: ok }
  }).catch(() => {});
  render();
}

function renderHexStudioTab(root) {
  const da = (ATLAS && ATLAS.dictationAudit) || {};
  if (da.isStub) {
    root.innerHTML = `<div class="card"><div class="muted">Hydrating Hex Studio (Voice Diff Miner, QuickJS Sandbox &amp; Hex Annotate)...</div></div>`;
    ensureTabHydrated("hex");
    return;
  }
  const sum = da.summary || {};
  const parity = da.parity || {};
  const postEdits = da.postDictationEdits || [];
  const vocabSugg = da.vocabSuggestions || [];
  const replSugg = da.replacementSuggestions || [];
  const ann = (ATLAS && ATLAS.hexAnnotate) || da.hexAnnotate || { captures: [], q12Bindings: [] };
  const captures = ann.captures || [];

  const drillDeck = [
    { prompt: 'Speak: "wrap it up"', expected: "/wrap", tag: "Spoken Slash" },
    { prompt: 'Speak: "grill me on the sole document"', expected: "/grill-me on SOUL.md", tag: "Context Guard" },
    { prompt: 'Speak: "do deep research on WebAssembly"', expected: "/deep-research WebAssembly", tag: "Spoken Slash" },
    { prompt: 'Speak: "convene the council on Hyprland"', expected: "/council on Hyprland", tag: "Spoken Slash" },
    ...postEdits.slice(0, 4).map(pe => ({ prompt: `Fix mishearing "${pe.heard}" → "${pe.corrected}"`, expected: pe.corrected, tag: "Post-Edit Miner" })),
  ];
  const curCard = drillDeck[hexDrillIdx % Math.max(1, drillDeck.length)];

  const subnav = `
    <div class="toolbar">
      <div class="chips">
        <button class="chip ${hexSubtab === 'trainer' ? 'active' : ''}" data-hex-sub="trainer">🎙 Voice Diff Miner &amp; Drill (${postEdits.length + vocabSugg.length})</button>
        <button class="chip ${hexSubtab === 'sandbox' ? 'active' : ''}" data-hex-sub="sandbox">🧪 QuickJS 4-Stage Sandbox (57+ Tests)</button>
        <button class="chip ${hexSubtab === 'annotate' ? 'active' : ''}" data-hex-sub="annotate">🖍 Hex Annotate Studio (${captures.length})</button>
        <button class="chip ${hexSubtab === 'parity' ? 'active' : ''}" data-hex-sub="parity">⇄ Cross-Host Parity (${parity.parityPct ?? 100}%)</button>
      </div>
      <div class="chips">
        <button class="btn-sec" onclick="runDictationAudit(false)" ${dictBusy ? "disabled" : ""}>${dictBusy ? "Scanning..." : "Scan Now"}</button>
        <button class="btn" onclick="syncHexParityNow()" ${dictBusy ? "disabled" : ""}>Sync Parity</button>
      </div>
    </div>
  `;

  if (hexSubtab === "trainer") {
    root.innerHTML = subnav + `
      <div class="kpi-grid">
        <div class="kpi"><div class="kpi-label">Hex Health</div><div class="kpi-val" style="color:#34d399;">${sum.healthScore || 0}/100</div><div class="kpi-sub">${sum.vocabCount || 0} vocab · ${sum.replacementsCount ?? sum.replacementCount ?? 0} replacements</div></div>
        <div class="kpi"><div class="kpi-label">Post-Edit Diffs Mined</div><div class="kpi-val" style="color:#fbbf24;">${postEdits.length}</div><div class="kpi-sub">history.json ↔ USER_EXPLICIT &amp; retries</div></div>
        <div class="kpi"><div class="kpi-label">Vocab / Repl Candidates</div><div class="kpi-val">${vocabSugg.length + replSugg.length}</div><div class="kpi-sub">1-click boost into Hex + Omni</div></div>
        <div class="kpi"><div class="kpi-label">Hex Annotate Bundles</div><div class="kpi-val" style="color:#5ee7ff;">${captures.length}</div><div class="kpi-sub">Q12 HE □ (F14) red-ink captures</div></div>
      </div>

      <div class="card" style="margin-bottom:12px;border-color:rgba(99,102,241,0.45);">
        <div class="card-title">
          <span>🗣 Interactive Spoken-Slash &amp; Phonetic Flashcard Drill (${(hexDrillIdx % drillDeck.length) + 1}/${drillDeck.length})</span>
          <div class="chips">
            <span class="pill pill-route">${esc(curCard.tag)}</span>
            <button class="btn-sec" onclick="hexDrillIdx=(hexDrillIdx+1)%${drillDeck.length};hexDrillFeedback='';render();">Next Card →</button>
          </div>
        </div>
        <div style="font-size:14px;font-weight:750;margin-bottom:6px;">${esc(curCard.prompt)}</div>
        <div class="muted" style="font-size:11.5px;margin-bottom:8px;">Expected output: <code>${esc(curCard.expected)}</code></div>
        <div style="display:flex;gap:7px;flex-wrap:wrap;">
          <input id="hexDrillInput" data-no-keep class="field" style="flex:1;min-width:220px;" placeholder="Focus here, hold Right-Alt & speak..." onkeydown="if(event.key==='Enter')checkHexDrillInput(${jsArg(curCard.expected)})" />
          <button class="btn" onclick="checkHexDrillInput(${jsArg(curCard.expected)})">Check Match</button>
        </div>
        ${hexDrillFeedback ? `<div style="margin-top:7px;font-size:12px;color:${hexDrillFeedback.startsWith('✓') ? '#34d399' : '#fbbf24'};">${esc(hexDrillFeedback)}</div>` : ""}
      </div>

      ${(() => {
        const sio = (ATLAS && ATLAS.sayItOnce) || { bundleCount: 0, bundles: [], compilerJob: {} };
        const bundles = sio.bundles || [];
        return `
          <div class="card" style="margin-bottom:12px;border-color:rgba(16,185,129,0.42);">
            <div class="card-title">
              <span>⚡ Unified "Say-It-Once" 3-Way Compiler (Hex ↔ Omni Glossary ↔ Auto-Router) <span class="pill pill-use">${bundles.length} bundle(s)</span></span>
              <button class="btn" onclick="runSayItOnceCompiler()" ${hexBusy ? "disabled" : ""}>✦ Gemini 3-Way Compiler</button>
            </div>
            ${bundles.length ? `
              <div style="display:grid;gap:7px;">
                ${bundles.slice(0, 6).map(b => {
                  const tdd = hexTddResults[b.id];
                  return `
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 8px;border-radius:7px;background:var(--bg);border:1px solid var(--border);font-size:11.5px;">
                      <div style="min-width:0;">
                        <strong>${esc(b.title)}</strong>
                        ${(b.lanes || []).map(l => `<span class="pill" style="margin-left:4px;">${esc(l)}</span>`).join("")}
                        ${tdd ? `<span class="pill ${tdd.ok ? 'pill-use' : 'pill-prune'}">${tdd.ok ? `TDD ✓ ${tdd.existingPassed}/${tdd.existingTotal}` : 'TDD ✕'}</span>` : ""}
                        <div class="muted" style="font-size:11px;">${esc(b.rationale || "")}</div>
                      </div>
                      <div class="chips">
                        ${b.quickjsSpec ? `<button class="btn-sec" onclick="testSayItOnceTdd(${jsArg(b.id)},${jsArg(b.quickjsSpec)})">🧪 Test TDD</button>` : ""}
                        <button class="btn" onclick="applySayItOnceBundle(${jsArg(b)})">⚡ Apply Lanes</button>
                      </div>
                    </div>
                  `;
                }).join("")}
              </div>
            ` : `<div class="muted" style="font-size:11.5px;">All Hex vocab, Omni phonetic glossary, and Auto-Router signals are currently aligned.</div>`}
          </div>
        `;
      })()}

      ${postEdits.length ? `
        <div class="section-head"><h3>🔍 Post-Dictation Human-Edit &amp; Retry Diff Miner <span class="pill pill-route">${postEdits.length}</span></h3></div>
        <div class="grid" style="margin-bottom:12px;">
          ${postEdits.slice(0, 12).map(pe => `
            <div class="card">
              <div class="card-title"><span><code>${esc(pe.heard)}</code> → <strong style="color:#34d399;">${esc(pe.corrected)}</strong></span><span class="pill">${pe.count}× · ${esc(pe.source || 'diff')}</span></div>
              <div class="muted" style="font-size:11.5px;margin-bottom:8px;">Recommended: <strong>${esc(pe.routeKind || 'vocab')}</strong></div>
              <div class="btn-row">
                <button class="btn" data-add-vocab="${esc(pe.corrected)}" data-sounds-like="${esc(pe.heard)}">+ Add --sounds-like</button>
                <button class="btn-sec" data-add-repl="${esc(pe.heard)}" data-repl-out="${esc(pe.corrected)}">+ Replacement</button>
              </div>
            </div>
          `).join("")}
        </div>
      ` : ""}

      <div class="grid-2">
        <div class="card">
          <div class="card-title"><span>Top Vocabulary Suggestions</span><span class="pill">${vocabSugg.length}</span></div>
          ${vocabSugg.length ? vocabSugg.slice(0, 10).map(v => `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-top:1px solid var(--border);font-size:12px;">
              <span><strong>${esc(v.term)}</strong> <span class="muted">${v.soundsLike ? `(${esc(v.soundsLike)})` : ""} · ${v.hits ?? v.count ?? 0}×</span></span>
              <button class="btn-sec" data-add-vocab="${esc(v.term)}" data-sounds-like="${esc(v.soundsLike || '')}">+ Boost</button>
            </div>
          `).join("") : `<div class="muted">All detected terms are already boosted.</div>`}
        </div>
        <div class="card">
          <div class="card-title"><span>Compound Replacement Candidates</span><span class="pill">${replSugg.length}</span></div>
          ${replSugg.length ? replSugg.slice(0, 10).map(r => `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-top:1px solid var(--border);font-size:12px;">
              <span><code>${esc(r.matchedPhrase || r.from)}</code> → <strong>${esc(r.output || r.to)}</strong></span>
              <button class="btn-sec" data-add-repl="${esc(r.matchedPhrase || r.from)}" data-repl-out="${esc(r.output || r.to)}">+ Add</button>
            </div>
          `).join("") : `<div class="muted">All high-value compound replacements installed.</div>`}
        </div>
      </div>
    `;
  } else if (hexSubtab === "sandbox") {
    root.innerHTML = subnav + `
      <div class="card" style="margin-bottom:12px;">
        <div class="card-title">
          <span>🧪 4-Stage QuickJS Pipeline Tracer (<code>~/.config/hex/hex.config.ts</code>)</span>
          <button class="btn-council" onclick="runHexTransformSuite()" ${hexBusy ? "disabled" : ""}>▶ Run All 57+ Regression Tests</button>
        </div>
        <div style="display:flex;gap:7px;flex-wrap:wrap;margin-bottom:10px;">
          <input id="hexSandboxInp" class="field" style="flex:1;min-width:260px;" value="${esc(hexSandboxInput)}" placeholder="Enter raw ASR phrase to trace through all 4 stages..." onkeydown="if(event.key==='Enter')runHexSandboxTrace()" />
          <button class="btn" onclick="runHexSandboxTrace()" ${hexBusy ? "disabled" : ""}>Trace Pipeline</button>
        </div>
        ${hexSandboxResult ? `
          <div style="display:grid;gap:7px;">
            ${(hexSandboxResult.stages || []).map((st, idx) => `
              <div style="padding:8px 10px;border-radius:8px;background:var(--bg);border:1px solid ${st.changed ? 'var(--accent)' : 'var(--border)'};font-size:12px;">
                <div style="display:flex;justify-content:space-between;margin-bottom:3px;">
                  <strong>${idx + 1}. ${esc(st.name)}</strong>
                  <span class="pill ${st.changed ? 'pill-use' : ''}">${st.changed ? 'TRANSFORMED' : 'unchanged'}</span>
                </div>
                <div class="mono" style="font-size:11.5px;">${esc(st.output)}</div>
              </div>
            `).join("")}
          </div>
        ` : `<div class="muted" style="font-size:12px;">Click <strong>Trace Pipeline</strong> to inspect exact output across <code>dedup-stutters</code> → <code>skill-activations</code> → <code>contextual-tech-polish</code> → <code>question-mark-restore</code>.</div>`}
      </div>

      ${hexRegResult ? `
        <div class="card" style="border-color:${hexRegResult.failed === 0 ? 'rgba(52,211,153,0.5)' : 'rgba(251,113,133,0.5)'};">
          <div class="card-title">
            <span style="color:${hexRegResult.failed === 0 ? '#34d399' : '#fb7185'};">Hex Transform Suite: ${hexRegResult.passed}/${hexRegResult.total} PASS (${hexRegResult.failed} failed)</span>
            <span class="pill">${hexRegResult.durationMs || 0} ms</span>
          </div>
          <div style="max-height:320px;overflow:auto;">
            <table class="tb-table">
              <thead><tr><th>#</th><th>Status</th><th>Input</th><th>Output</th></tr></thead>
              <tbody>
                ${(hexRegResult.cases || []).map((c, i) => `
                  <tr>
                    <td class="muted tnum">${i + 1}</td>
                    <td><span class="pill ${c.passed ? 'pill-use' : 'pill-prune'}">${c.passed ? 'PASS' : 'FAIL'}</span></td>
                    <td class="muted">${esc(c.input)}</td>
                    <td class="mono">${esc(c.got)}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        </div>
      ` : ""}
    `;
  } else if (hexSubtab === "annotate") {
    root.innerHTML = subnav + `
      <div class="card" style="margin-bottom:12px;border-color:rgba(244,63,94,0.42);">
        <div class="card-title"><span>□ Keychron Q12 HE <code>Square</code> (F14 / code:192) Annotate Workflow Trainer</span><span class="pill">4-Step Wayland Flow</span></div>
        <div class="hook-pipeline">
          <div class="hook-stage" style="border-top-color:#f43f5e;"><strong>1. Start / Stop</strong><div class="muted" style="font-size:11.5px;margin-top:3px;"><span class="kbd">□ F14</span> → <code>hex annotate toggle</code></div></div>
          <div class="hook-stage" style="border-top-color:#f59e0b;"><strong>2. Toggle Red Pen</strong><div class="muted" style="font-size:11.5px;margin-top:3px;"><span class="kbd">ALT + □</span> → <code>hex annotate draw</code></div></div>
          <div class="hook-stage" style="border-top-color:#06b6d4;"><strong>3. OCR Region</strong><div class="muted" style="font-size:11.5px;margin-top:3px;"><span class="kbd">SHIFT + □</span> → <code>omarchy-capture-text</code></div></div>
          <div class="hook-stage" style="border-top-color:#10b981;"><strong>4. Route to Agent</strong><div class="muted" style="font-size:11.5px;margin-top:3px;"><code>hex annotate route</code> → zero-side-effect check</div></div>
        </div>
      </div>

      <div class="card" style="margin-bottom:12px;">
        <div class="card-title"><span>🧭 <code>hex annotate route</code> Visual Debugger (Read-Only · Sends Nothing)</span></div>
        <div style="display:flex;gap:7px;flex-wrap:wrap;">
          <input id="hexRouteTarget" class="field" style="flex:1;min-width:220px;" placeholder="Enter capture ID or page URL (e.g. https://github.com/owner/repo)..." />
          <button class="btn" onclick="debugHexAnnotateRoute()">Test Route</button>
        </div>
        ${hexRouteDebugResult ? `<pre style="max-height:180px;">${esc(typeof hexRouteDebugResult === 'string' ? hexRouteDebugResult : JSON.stringify(hexRouteDebugResult, null, 2))}</pre>` : ""}
      </div>

      <div class="section-head"><h3>🖍 Capture Gallery (<code>~/.local/share/hex/annotations/</code>) <span class="pill">${captures.length}</span></h3></div>
      ${captures.length ? `
        <div class="hex-thumb-grid">
          ${captures.map(c => `
            <div class="card">
              ${c.thumbnailDataUri ? `<img class="hex-thumb-img" src="${esc(c.thumbnailDataUri)}" alt="contact sheet" />` : ""}
              <div class="card-title" style="margin-top:7px;">
                <strong class="mono" style="font-size:11.5px;">${esc(c.id)}</strong>
                <span class="pill">${c.markCount || 0} marks · ${c.wordCount || 0}w</span>
              </div>
              <div class="muted" style="font-size:11.5px;margin-bottom:6px;">${esc((c.summaryExcerpt || c.app || "").slice(0, 110))}</div>
              <div class="btn-row">
                <button class="btn" data-prompt="${esc(`[hex-annotate ${c.bundlePath || c.id}] Inspect my capture and address what I marked.`)}">Send to Chat</button>
                <button class="btn-council" onclick="compileHexAnnotateCapture(${jsArg(c.id)})" ${hexBusy ? "disabled" : ""}>✦ Compile → Action</button>
                <button class="btn-sec" onclick="inspectHexAnnotateCapture(${jsArg(c.id)})">Timeline</button>
                <button class="btn-sec" onclick="debugHexAnnotateRoute(${jsArg(c.id)})">Route</button>
              </div>
            </div>
          `).join("")}
        </div>
      ` : `<div class="card"><div class="muted">No <code>.hexannotation</code> bundles found yet. Press <span class="kbd">□ F14</span> to record a screen+voice+ink capture.</div></div>`}

      ${hexCompileDraft && hexCompileDraft.compiled ? `
        <div class="card" style="margin-top:12px;border-color:rgba(168,85,247,0.5);">
          <div class="card-title">
            <span style="color:#d8b4fe;">✦ Compiled Hex Annotate Action (${esc(hexCompileDraft.compiled.category)})</span>
            <div class="chips">
              <button class="btn" data-prompt="${esc(hexCompileDraft.compiled.sendToChatPrompt || '')}">▶ Execute in Chat</button>
              <button class="btn-sec" onclick="hexCompileDraft=null;render();">Close</button>
            </div>
          </div>
          <pre style="max-height:190px;">${esc(JSON.stringify(hexCompileDraft.compiled.artifact, null, 2))}</pre>
        </div>
      ` : ""}

      ${hexAnnotateInspect ? `
        <div class="card" style="margin-top:12px;border-color:var(--cyan);">
          <div class="card-title"><span>Dual-Track Timeline: <code>${esc(hexAnnotateInspect.id)}</code></span><button class="btn-sec" onclick="hexAnnotateInspect=null;render();">Close</button></div>
          <div class="muted" style="font-size:11.5px;margin-bottom:6px;">Marks (${(hexAnnotateInspect.marks || []).length}) &amp; Routing:</div>
          <div class="timeline-track" style="margin-bottom:8px;">
            ${(hexAnnotateInspect.marks || []).length ? (hexAnnotateInspect.marks || []).map((m, i) => `<span class="pill omni-badge-bug">#${i + 1} ${esc(m.kind || 'mark')} @ ${Number(m.time_s || m.t || 0).toFixed(1)}s</span>`).join("") : `<span class="muted">No red-ink marks recorded.</span>`}
          </div>
          ${hexAnnotateInspect.summary ? `<pre style="max-height:220px;">${esc(hexAnnotateInspect.summary)}</pre>` : ""}
        </div>
      ` : ""}
    `;
  } else {
    root.innerHTML = subnav + `
      <div class="card">
        <div class="card-title"><span>Cross-Host Hex Parity</span><span class="pill ${parity.aligned ? 'pill-use' : 'pill-route'}">${parity.parityPct ?? 100}% aligned</span></div>
        <div class="muted" style="font-size:12px;">${(parity.diffs || []).length ? esc(JSON.stringify(parity.diffs, null, 2)) : "Hex vocabulary, replacements, and quickjs transforms are in 1:1 parity across reachable peers."}</div>
      </div>
    `;
  }
}
