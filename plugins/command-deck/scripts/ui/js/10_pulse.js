// Command Pulse Landing Cockpit + Dynamic Validated Playbook Sheet + Gemini Command Advisor

async function runPulseAdvisor(forceRefresh) {
  if (advisorBusy) return;
  advisorBusy = true;
  render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_pulse_advisor",
      arguments: { action: "run", force: !!forceRefresh }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.advisor) {
      advisorState = sc.advisor;
      if (advisorState.status === "running") {
        showToast("Gemini Command Advisor running in background (single-flight flock, $0 API burn)...");
        pollPulseAdvisor();
      } else if (advisorState.status === "done") {
        showToast(advisorState.cached ? "Command Advisor loaded from SHA-256 cache (0 tokens)." : "Command Advisor synthesis complete.");
      } else if (advisorState.error) {
        showToast(advisorState.error);
      }
    }
  } catch (e) {
    showToast("Advisor error: " + String(e));
  } finally {
    advisorBusy = false;
    render();
  }
}

async function pollPulseAdvisor() {
  for (let i = 0; i < 45; i++) {
    await new Promise(r => setTimeout(r, 2500));
    if (advisorState.status !== "running") break;
    try {
      const res = await rpcSend("tools/call", { name: "atlas_pulse_advisor", arguments: { action: "status" } });
      const sc = res && res.structuredContent;
      if (sc && sc.advisor) {
        advisorState = sc.advisor;
        if (currentTab === "pulse") render();
        if (advisorState.status !== "running") break;
      }
    } catch (_) { break; }
  }
}

function renderPlaybookSheet() {
  const body = document.getElementById("playbookBody");
  if (!body || !ATLAS) return;
  const q = (document.getElementById("pbFilter")?.value || "").trim().toLowerCase();
  const groups = ATLAS.playbookRecipes || ATLAS.starterCards || [];
  let html = `<div class="muted" style="font-size:11.5px;margin-bottom:10px;">Live-validated against your installed skills &amp; valid harness modes · Zero M#11569-disabled <code>/browser</code> or dead skills · Click any pill to copy.</div>`;
  let shown = 0;
  for (const g of groups) {
    const items = (g.items || []).filter(it => {
      if (!q) return true;
      return `${it.cmd} ${it.label} ${it.cue || ""} ${it.prompt || ""} ${g.group}`.toLowerCase().includes(q);
    });
    if (!items.length) continue;
    shown += items.length;
    html += `
      <details open style="margin-bottom:10px;background:var(--bg);border:1px solid var(--border);border-radius:9px;padding:8px 10px;">
        <summary style="cursor:pointer;font-weight:700;font-size:12.5px;display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <span class="title-lead">${iconHtml(g.iconKey, "kind:skill", true)} <span>${esc(g.group)}</span></span>
          <span class="pill">${items.length}</span>
        </summary>
        ${g.subtitle ? `<div class="muted" style="font-size:11px;margin:4px 0 6px;">${esc(g.subtitle)}</div>` : ""}
        <div style="display:grid;gap:5px;margin-top:6px;">
          ${items.map(it => `
            <div class="card-interactive" style="padding:7px 9px;border:1px solid var(--border);border-radius:7px;background:var(--surface);position:relative;" ${it.targetKind === "skill" ? `data-inspect-kind="skill" data-inspect-target="${esc(it.targetId)}"` : ""}>
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;">
                <span class="title-lead">${iconHtml(it.iconKey, "kind:skill", true)} ${cmdPill(it.cmd)} <strong style="font-size:12px;">${esc(it.label)}</strong></span>
                ${it.uses ? `<span class="pill pill-use">${fmtNum(it.uses)}×</span>` : ""}
              </div>
              <div class="muted" style="font-size:11px;margin-top:3px;">${esc(it.cue || "")}</div>
              <div class="rollover-bar">
                <button class="micro-btn" data-prompt="${esc(it.prompt || it.cmd)}">▶ Run</button>
              </div>
            </div>
          `).join("")}
        </div>
      </details>
    `;
  }
  if (!shown) {
    html += `<div class="muted">No live recipes match "${esc(q)}".</div>`;
  }
  body.innerHTML = html;
  makeClickablesFocusable(body);
}

async function pulseRemediateUnit(unit, mode) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_system_inventory", arguments: { action: "triage_remediate", unit, mode: mode || "reset_failed" } });
    const sc = res && res.structuredContent;
    if (sc && sc.systemInventory && ATLAS) {
      ATLAS.systemInventory = sc.systemInventory;
      updateTopBadges();
    }
    const dr = sc && sc.dryRun ? ` · Dry-run: ${sc.dryRun.prompt_est_tokens || 0} tok OK` : "";
    showToast(sc && sc.ok ? `Cleared failed state for ${unit}${dr}.` : ((sc && sc.error) || "Remediation failed"));
    render();
  } catch (e) { showToast("Remediation error: " + String(e)); }
}

function renderPulseTab(root) {
  const q = (document.getElementById("q")?.value || "").trim().toLowerCase();
  if (q) {
    renderGlobalSearch(root, q);
    return;
  }
  const omni = ATLAS.omniStudio || {};
  const omniRt = omni.runtime || {};
  const omniCnt = omni.counts || {};
  const tb = ATLAS.tokenBurn || {};
  const tsum = tb.summary || {};
  const w5 = (tb.windows && tb.windows["5h"]) || {};
  const w24 = (tb.windows && tb.windows["24h"]) || {};
  const sc = ATLAS.shortcutsAtlas || {};
  const scSum = sc.summary || {};
  const sys = ATLAS.systemInventory || {};
  const sysSum = sys.summary || {};
  const budget = ATLAS.contextBudget || {};
  const ana = ATLAS.analytics || {};
  const ar = ATLAS.autoRoutes || {};

  // Active Triage items (zero dead boxes — only active signals!)
  const triage = [];
  if (Number(scSum.conflictCount || 0) > 0) {
    triage.push({
      crit: true,
      title: `${scSum.conflictCount} Live Shortcut Collision(s) Detected`,
      detail: "Duplicate Hyprland keybindings competing on the same chord.",
      btnLabel: "Resolve in Input →",
      tab: "input",
    });
  }
  if (Number(sysSum.failedServiceCount || 0) > 0) {
    const ft = (sys.failedTriage || [])[0];
    triage.push({
      crit: true,
      title: `${sysSum.failedServiceCount} Failed User Daemon(s): ${(sysSum.failedServiceNames || []).join(", ")}`,
      detail: ft ? `Pre-diagnosis (${ft.cause}): ${ft.remediation}` : "Inspect systemd --user units.",
      btnLabel: "Diagnose in System →",
      tab: "system",
      remediateUnit: ft ? ft.unit : "",
      remediateMode: ft ? ft.safeAction : "reset_failed",
    });
  }
  if (Number(omniCnt.reviewQueue || 0) > 0) {
    triage.push({
      crit: false,
      title: `${omniCnt.reviewQueue} Omni Morning Review Proposal(s)`,
      detail: "Awaiting your 1-click accept/dismiss before injecting into OmniNotes.",
      btnLabel: "Review in Omni →",
      tab: "omni",
    });
  }
  const jitCands = budget.jitCandidates || [];
  if (jitCands.length > 0) {
    triage.push({
      crit: false,
      title: `${jitCands.length} Plugin(s) Ready for JIT Standby`,
      detail: `${jitCands.map(c => c.plugin).join(", ")} are enabled 24/7 despite low usage.`,
      btnLabel: "Optimize Budget →",
      tab: "mcp",
    });
  }

  // Practicing Now pinned shortcuts
  const pinnedShortcuts = (sc.pinnedShortcuts || (sc.shortcuts || []).filter(s => s.pinned)).slice(0, 6);

  // 7-Day Daily Drivers Velocity Dock
  const routeBySkill = {};
  for (const r of (ar.rules || [])) {
    if (r.enabled && r.examples && r.examples.length) {
      routeBySkill[String(r.skill || "").toLowerCase()] = r.examples[0];
    }
  }
  const drivers = (ATLAS.skills || [])
    .filter(s => !s.jitDisabled)
    .slice()
    .sort((a, b) => ((b.usage?.uses7d || 0) - (a.usage?.uses7d || 0)) || ((b.usage?.total || 0) - (a.usage?.total || 0)))
    .slice(0, 8);

  const advResult = advisorState && advisorState.result;
  const advProps = (advResult && Array.isArray(advResult.proposals)) ? advResult.proposals : [];
  const harness = ATLAS.harnessAdvisor || {};
  const hFuel = harness.fuel || {};

  root.innerHTML = `
    <div class="pulse-gauges">
      <div class="pulse-gauge" data-jump-tab="omni" data-tip="Click to open Omni Studio — live 3.8 Live + Helium runtime, rules, and Morning Review Queue.">
        <div class="pulse-gauge-top">
          <span>${omniRt.active ? "🟢 Omni LIVE" : "⚪ Omni Idle"}</span>
          <span>${esc(omni.host || ATLAS.platform || "local")}</span>
        </div>
        <div class="pulse-gauge-val" style="color:${omniRt.active ? '#5ee7ff' : 'var(--fg)'};">${omniCnt.rulesActive || 0} Rules · ${omniCnt.openTotal || 0} Open</div>
        <div class="pulse-gauge-sub">${omniCnt.reviewQueue ? `${omniCnt.reviewQueue} queued proposal(s)` : `${omniCnt.glossaryTerms || 0} phonetic glossary terms`}</div>
      </div>

      <div class="pulse-gauge" data-jump-tab="analytics" data-tip="Served from a fast SQLite pulse rollup (<15ms). Click to open unified Analytics & Tufte sparklines.">
        <div class="pulse-gauge-top">
          <span>5h / 24h Token Burn</span>
          <span style="color:#34d399;">${tsum.cacheHitPct || 0}% cache</span>
        </div>
        <div class="pulse-gauge-val">${fmtTok(w5.total || 0)} <span class="muted" style="font-size:12px;font-weight:600;">/ ${fmtTok(w24.total || 0)}</span></div>
        <div class="pulse-gauge-sub">T1 p50: ${fmtTok(tsum.turn1Median || 0)} · ${fmtNum(tsum.zeroCacheBusts || 0)} busts</div>
      </div>

      <div class="pulse-gauge" data-jump-tab="input" data-tip="Keychron Q12 HE + M7 8K Per-App Mouse Matrix, Shortcut Counter & opt-in Mouse-Miss Trainer.">
        <div class="pulse-gauge-top">
          <span>Input &amp; Hardware</span>
          <span class="pill ${Number(scSum.conflictCount || 0) > 0 ? 'pill-prune' : 'pill-use'}">${Number(scSum.conflictCount || 0) > 0 ? `${scSum.conflictCount} conflict!` : "0 conflicts"}</span>
        </div>
        <div class="pulse-gauge-val">${scSum.totalShortcuts ? fmtNum(scSum.totalShortcuts) + " binds" : "7 App Profiles"}</div>
        <div class="pulse-gauge-sub">M7 8K Mouse Matrix · Q12 HE Macros</div>
      </div>

      <div class="pulse-gauge" data-jump-tab="mcp" data-tip="Estimated Turn-1 prompt context tax calibrated against live turn1_tokens p50.">
        <div class="pulse-gauge-top">
          <span>Turn-1 Context Tax</span>
          <span style="color:#34d399;">−${fmtTok(budget.savedTokens || 0)} saved</span>
        </div>
        <div class="pulse-gauge-val">~${fmtTok(budget.totalEstTokens || 0)} tok</div>
        <div class="pulse-gauge-sub">${(ATLAS.stats || {}).ruleCount || 0} rules · ${budget.eagerMcpCount || 0} eager / ${budget.lazyMcpCount || 0} lazy MCP</div>
      </div>
    </div>

    ${triage.length ? `
      <div class="section-head"><h3>⚡ Active Triage <span class="pill pill-prune">${triage.length}</span></h3></div>
      <div class="triage-strip">
        ${triage.map(t => `
          <div class="triage-card ${t.crit ? 'crit' : ''}">
            <div style="min-width:0;">
              <div style="font-weight:700;font-size:12.5px;">${esc(t.title)}</div>
              <div class="muted" style="font-size:11px;">${esc(t.detail)}</div>
            </div>
            <div class="chips" style="flex-shrink:0;">
              ${t.remediateUnit ? `<button class="btn" onclick="pulseRemediateUnit(${jsArg(t.remediateUnit)},${jsArg(t.remediateMode || 'reset_failed')})">✓ Reset &amp; Verify</button>` : ""}
              <button class="btn-sec" data-jump-tab="${esc(t.tab)}">${esc(t.btnLabel)}</button>
            </div>
          </div>
        `).join("")}
      </div>
    ` : ""}

    ${pinnedShortcuts.length ? `
      <div class="section-head">
        <h3>★ Practicing Now <span class="pill">${pinnedShortcuts.length}</span></h3>
        <button class="btn-sec" data-jump-tab="input">Open 60s Drill →</button>
      </div>
      <div class="chips" style="margin-bottom:12px;">
        ${pinnedShortcuts.map(s => `
          <button class="chip" data-jump-tab="input" data-jump-query="${esc(s.title)}" data-tip="${esc(s.description || s.keys)}">
            <span class="kbd" style="font-size:10px;padding:1px 5px;">${esc(s.keys)}</span>
            <span>${esc(s.title)}</span>
          </button>
        `).join("")}
      </div>
    ` : ""}

    <div class="section-head">
      <h3>🚀 7-Day Daily Drivers <span class="pill">${drivers.length}</span></h3>
      <div class="chips">
        <button class="btn-sec" onclick="openPlaybookSheet()">📖 Full Playbook</button>
        <button class="btn-sec" data-jump-tab="skills">All ${(ATLAS.stats || {}).skillCount || 0} Skills →</button>
      </div>
    </div>
    <div class="driver-dock">
      ${drivers.map(s => {
        const cue = routeBySkill[s.name.toLowerCase()];
        const u = s.usage || {};
        return `
          <div class="driver-card card-interactive" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px;">
              <span class="title-lead">${iconHtml(s.iconKey, "kind:skill", true)} ${cmdPill(s.slash)}</span>
              <span class="pill pill-use">${u.uses7d ? `${u.uses7d}/7d` : `${u.total || 0}×`}</span>
            </div>
            <div class="muted" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(cue ? `🗣 "${cue}"` : (s.description || "").slice(0, 72))}</div>
            <div class="rollover-bar">
              <button class="micro-btn" data-prompt="${esc(cue || `Use /${s.name}`)}">▶ Run</button>
            </div>
          </div>
        `;
      }).join("")}
    </div>

    ${harness.bestCodeHarness ? `
      <div class="card" style="margin-bottom:12px;border-color:rgba(16,185,129,0.38);">
        <div class="card-title">
          <span>🧭 Cross-Harness Fuel &amp; Best Harness Now: <strong style="color:#34d399;">${esc(harness.bestCodeHarness)}</strong></span>
          <div class="chips">
            ${hFuel.claudeAvailable ? `<span class="pill ${hFuel.claudeBicameralReady ? 'pill-use' : 'pill-route'}">Claude: ${hFuel.claude5hRemPct}% 5h · ${hFuel.claude7dRemPct}% 7d</span>` : ""}
            ${hFuel.colabBalanceCu ? `<span class="pill">Colab: ${fmtNum(Math.round(hFuel.colabBalanceCu))} CU (${esc(hFuel.colabRecommendedSlot || 'U1')})</span>` : ""}
            <button class="btn-sec" data-jump-tab="analytics">Full Scorecard →</button>
          </div>
        </div>
        <div class="grid-2">
          ${(harness.routingMatrix || []).slice(0, 2).map(rm => `
            <div style="font-size:11.5px;padding:6px 8px;border-radius:7px;background:var(--bg);border:1px solid var(--border);">
              <div><strong>${esc(rm.workload)}</strong> → <span style="color:#5ee7ff;">${esc(rm.recommended)}</span></div>
              <div class="muted" style="font-size:11px;">${esc(rm.reason)}</div>
            </div>
          `).join("")}
        </div>
      </div>
    ` : ""}

    <div class="card" style="border-color:rgba(99,102,241,0.42);">
      <div class="card-title">
        <span style="color:#c7d2fe;">✦ Gemini Command Advisor <span class="pill">Subscription-Only · $0 API · Single-Flight</span></span>
        <div class="chips">
          <button class="btn" onclick="runPulseAdvisor(false)" ${advisorBusy || advisorState.status === "running" ? "disabled" : ""}>${advisorState.status === "running" ? "Synthesizing..." : "✦ Audit Workflow Friction"}</button>
          ${advisorState.status === "done" ? `<button class="btn-sec" onclick="runPulseAdvisor(true)" ${advisorBusy ? "disabled" : ""}>Refresh</button>` : ""}
        </div>
      </div>
      ${advisorState.status === "running" ? `
        <div class="muted" style="font-size:12px;"><span class="audit-pulse" style="margin-right:6px;"></span>Analyzing unrouted explicit skills, Turn-1 rule bloat, shortcut conflicts, and daemon health via local <code>agy --json-schema</code>...</div>
      ` : advisorState.status === "error" ? `
        <div style="color:#fb7185;font-size:12px;">${esc(advisorState.error || "Advisor error")}</div>
      ` : advProps.length ? `
        <div style="font-weight:650;font-size:12.5px;margin-bottom:8px;">${esc(advResult.headline || "")} ${advisorState.cached ? '<span class="pill">SHA-256 Cache Hit</span>' : ""}</div>
        <div class="grid">
          ${advProps.map(p => `
            <div class="card" style="background:var(--bg);padding:9px 10px;">
              <div class="card-title" style="font-size:12px;">
                <span><span class="pill ${p.priority === 'P0' ? 'pill-prune' : 'pill-route'}">${esc(p.priority)} · ${esc(p.kind)}</span> ${esc(p.title)}</span>
              </div>
              <div class="muted" style="font-size:11.5px;margin-bottom:4px;">${esc(p.rationale)}</div>
              <div style="font-size:11px;color:#34d399;">Impact: ${esc(p.impact)}</div>
            </div>
          `).join("")}
        </div>
      ` : `
        <div class="muted" style="font-size:12px;">On-demand only (never auto-runs on tab mount). Click <strong>✦ Audit Workflow Friction</strong> to synthesize 3–5 concrete auto-routing, JIT standby, and rule-trimming upgrades via local <code>agy</code> with SHA-256 caching.</div>
      `}
    </div>
  `;
}

function renderGlobalSearch(root, q) {
  const parsed = tokenizeQuery(q);
  const modes = (ATLAS.coreModes || []).map(m => ({ sc: scoreSearch(`${m.slash} ${m.title}`, `${m.when} ${m.example}`, q, parsed), item: m })).filter(x => x.sc > 0).sort((a, b) => b.sc - a.sc).slice(0, 6);
  const skills = (ATLAS.skills || []).map(s => ({ sc: scoreSearch(`${s.name} ${s.slash} ${s.plugin}`, `${s.description} ${s.category}`, q, parsed), item: s })).filter(x => x.sc > 0).sort((a, b) => b.sc - a.sc).slice(0, 18);
  const tools = [];
  for (const srv of (ATLAS.mcpServers || [])) {
    for (const t of (srv.tools || [])) {
      const sc = scoreSearch(`${srv.server} ${t.name}`, `${t.summary} ${srv.title}`, q, parsed);
      if (sc > 0) tools.push({ sc, item: { server: srv.server, iconKey: srv.iconKey, ...t } });
    }
  }
  tools.sort((a, b) => b.sc - a.sc);
  const topTools = tools.slice(0, 18);

  root.innerHTML = `
    <div class="section-head"><h3>Search Results for "${esc(q)}"</h3><button class="btn-sec" onclick="clearSearch()">Clear</button></div>
    ${skills.length ? `
      <div class="section-head"><h3>Skills <span class="pill">${skills.length}</span></h3></div>
      <div class="card" style="padding:0;overflow:hidden;margin-bottom:12px;">
        ${skills.map(({ item: s }) => `
          <div class="skill-row" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}">
            ${iconHtml(s.iconKey, "kind:skill", true)}
            ${cmdPill(s.slash)}
            <div class="skill-desc-1l">${esc(s.description)}</div>
            <span class="pill">${esc(s.category)}</span>
            ${usagePill(s.usage)}
            <div class="rollover-bar"><button class="micro-btn" data-prompt="${esc(`Use /${s.name}`)}">▶ Run</button></div>
          </div>
        `).join("")}
      </div>
    ` : ""}
    ${topTools.length ? `
      <div class="section-head"><h3>MCP Tools <span class="pill">${topTools.length}</span></h3></div>
      <div class="grid" style="margin-bottom:12px;">
        ${topTools.map(({ item: t }) => `
          <div class="card card-interactive" data-inspect-kind="mcp_tool" data-inspect-target="${esc(t.server + '/' + t.name)}">
            <div class="card-title"><span class="title-lead">${iconHtml(t.iconKey, "kind:mcp", true)} ${cmdPill(t.name)}</span><span class="pill">${t.uses || 0}×</span></div>
            <div class="muted" style="font-size:11.5px;">${esc(t.summary || t.server)}</div>
          </div>
        `).join("")}
      </div>
    ` : ""}
    ${modes.length ? `
      <div class="section-head"><h3>Client Modes <span class="pill">${modes.length}</span></h3></div>
      <div class="grid">
        ${modes.map(({ item: m }) => `
          <div class="card">
            <div class="card-title"><span class="title-lead">${iconHtml(m.iconKey, "mode:/plan", true)} ${cmdPill(m.slash)} <strong>${esc(m.title)}</strong></span>${m.disabledReason ? `<span class="pill pill-banned">⛔ M#11569 Disabled</span>` : usagePill(m.usage)}</div>
            <div class="muted" style="font-size:11.5px;">${esc(m.disabledReason || m.when)}</div>
          </div>
        `).join("")}
      </div>
    ` : ""}
    ${(!skills.length && !topTools.length && !modes.length) ? `<div class="card"><div class="muted">No capabilities matched "${esc(q)}". Try switching tabs or opening 📖 Playbook.</div></div>` : ""}
  `;
}
