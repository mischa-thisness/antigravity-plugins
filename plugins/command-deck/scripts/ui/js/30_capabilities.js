// Capabilities Pillar:
//   Lens A: 3-Tier Skills + Inline NL Auto-Routing & Transcript-Mined Proposals
//   Lens B: Unified MCP & Plugins + Segmented Turn-1 Context Budget (~35.6k tok) + 1-Click JIT Standby
//   Lens C: 4-Primitive Execution & Guardrails (Client Modes, Isolated Subagents, Rules Table, 4-Stage Hooks Pipeline)

async function toggleGlobalAutoRoute(nextVal) {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "set_global", enabled: !!nextVal } });
    await reloadAtlas();
  } catch (e) { showToast("Toggle auto-routing failed: " + String(e)); }
}

async function toggleAutoRule(ruleId, nextVal) {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "toggle", rule_id: ruleId, enabled: !!nextVal } });
    await reloadAtlas();
  } catch (e) { showToast("Toggle rule failed: " + String(e)); }
}

async function deleteAutoRule(ruleId) {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "delete", rule_id: ruleId } });
    await reloadAtlas();
  } catch (e) { showToast("Delete rule failed: " + String(e)); }
}

async function resetAutoRules() {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "reset" } });
    await reloadAtlas();
  } catch (e) { showToast("Reset rules failed: " + String(e)); }
}

async function runRouteTester() {
  const inp = document.getElementById("routeTestInput");
  testRouteQuery = (inp ? inp.value : testRouteQuery) || "";
  try {
    const res = await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "test", prompt: testRouteQuery } });
    if (res && res.structuredContent) {
      testRouteResult = res.structuredContent;
      render();
    }
  } catch (e) { showToast("Route tester error: " + String(e)); }
}

async function submitNewRoute(ev) {
  ev.preventDefault();
  const skill = (document.getElementById("nrSkill")?.value || "").trim().replace(/^\//, "");
  const label = (document.getElementById("nrLabel")?.value || "").trim();
  const patterns = (document.getElementById("nrPatterns")?.value || "").split("\n").map(s => s.trim()).filter(Boolean);
  const examples = (document.getElementById("nrExamples")?.value || "").split(",").map(s => s.trim()).filter(Boolean);
  if (!skill || !patterns.length) { showToast("Skill and at least one regex pattern are required."); return; }
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "upsert", skill, label, patterns, examples } });
    showAddRouteForm = false;
    showToast(`Saved Auto-Route rule for /${skill}`);
    await reloadAtlas();
  } catch (e) { showToast("Save rule failed: " + String(e)); }
}

async function runRouteMinerNow() {
  try {
    showToast("Mining transcripts for missed early SKILL.md reads & false positives...");
    const res = await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "mine" } });
    const sc = res && res.structuredContent;
    if (sc && sc.routeMiner && ATLAS) {
      ATLAS.routeMiner = sc.routeMiner;
      showToast(`Route Miner: ${sc.routeMiner.summary?.missedEarlyReads || 0} missed early reads, ${(sc.routeMiner.proposals || []).length} backtested proposal(s).`);
      render();
    }
  } catch (e) { showToast("Route Miner error: " + String(e)); }
}

async function handleRouteProposal(proposalId, accept) {
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_autoroute_manage",
      arguments: { action: accept ? "accept_proposal" : "dismiss_proposal", rule_id: proposalId }
    });
    const sc = res && res.structuredContent;
    showToast(accept ? `Accepted auto-route proposal ${proposalId}` : `Dismissed ${proposalId}`);
    if (sc && sc.ok) await reloadAtlas();
  } catch (e) { showToast("Proposal action failed: " + String(e)); }
}

async function convertPluginToJit(pluginName) {
  if (!pluginName) return;
  try {
    const res = await rpcSend("tools/call", { name: "atlas_jit_manage", arguments: { action: "convert_to_jit", plugin: pluginName } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok) {
      showToast(`Converted ${pluginName} to JIT Standby (0 idle tokens; auto-activates via PreInvocation).`);
      await reloadAtlas();
    } else showToast((sc && sc.error) || "JIT conversion failed");
  } catch (e) { showToast("JIT error: " + String(e)); }
}

async function runRuleDietAuditor(forceRefresh) {
  try {
    showToast("Launching Always-On Rule Diet & Telegraphic Compression Auditor ($0)...");
    const res = await rpcSend("tools/call", { name: "atlas_jit_manage", arguments: { action: "rule_diet_run", force: !!forceRefresh } });
    const sc = res && res.structuredContent;
    if (sc && sc.ruleDiet && ATLAS) ATLAS.ruleDiet = sc.ruleDiet;
    showToast(sc && sc.ok ? "Gemini Rule Diet Auditor launched (single-flight $0)." : ((sc && sc.error) || "Rule diet failed"));
    render();
  } catch (e) { showToast("Rule diet error: " + String(e)); }
}

async function cleanOrphanMcpCache(serverName) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_jit_manage", arguments: { action: "clean_orphan_cache", server: serverName } });
    const sc = res && res.structuredContent;
    showToast(sc && sc.ok ? `Cleaned stale MCP cache: ${serverName}` : ((sc && sc.error) || "Clean failed"));
    if (sc && sc.ok) await reloadAtlas();
  } catch (e) { showToast("Clean error: " + String(e)); }
}

function renderCapabilitiesTab(root) {
  const st = ATLAS.stats || {};
  const ar = ATLAS.autoRoutes || { enabled: true, rules: [] };
  const mined = (ATLAS.routeMiner && ATLAS.routeMiner.proposals) || [];
  const subnav = `
    <div class="toolbar">
      <div class="chips">
        <button class="chip ${capSubtab === 'skills' ? 'active' : ''}" data-cap-sub="skills">Skills &amp; Auto-Routing (${st.skillCount || 0})</button>
        <button class="chip ${capSubtab === 'mcp' ? 'active' : ''}" data-cap-sub="mcp">MCP, Plugins &amp; Context Budget (${st.pluginCount || 0} · ${fmtNum(st.mcpToolCount || 0)})</button>
        <button class="chip ${capSubtab === 'guardrails' ? 'active' : ''}" data-cap-sub="guardrails">Execution &amp; Guardrails (${st.coreModeCount || 0} · ${st.agentCount || 0} · ${st.ruleCount || 0})</button>
      </div>
      ${capSubtab === "skills" ? `
        <div class="chips">
          <button class="toggle-pill ${ar.enabled !== false ? 'toggle-on' : 'toggle-off'}" onclick="toggleGlobalAutoRoute(${ar.enabled === false ? 'true' : 'false'})">⚡ Auto-Router: ${ar.enabled !== false ? 'ON' : 'OFF'}</button>
          <button class="btn-sec" onclick="expandAutoRouter=!expandAutoRouter;render();">${expandAutoRouter ? "Hide Router Drawer" : `NL Rules (${(ar.rules || []).length}${mined.length ? ` · +${mined.length}` : ""})`}</button>
        </div>
      ` : ""}
    </div>
  `;

  if (capSubtab === "skills") {
    root.innerHTML = subnav + renderSkillsLensHtml();
  } else if (capSubtab === "mcp") {
    root.innerHTML = subnav + renderMcpPluginsBudgetHtml();
  } else {
    root.innerHTML = subnav + renderGuardrailsLensHtml();
  }
}

function renderSkillsLensHtml() {
  const q = (document.getElementById("q")?.value || "").trim().toLowerCase();
  const parsed = tokenizeQuery(q);
  const ar = ATLAS.autoRoutes || { enabled: true, rules: [] };
  const routeBySkill = {};
  for (const r of (ar.rules || [])) {
    if (r.enabled) routeBySkill[String(r.skill || "").toLowerCase()] = r;
  }
  const miner = ATLAS.routeMiner || {};
  const minedBySkill = {};
  for (const p of (miner.proposals || [])) {
    if (p.status === "pending") minedBySkill[String(p.skill_name || p.skillName || "").toLowerCase()] = p;
  }

  let skills = (ATLAS.skills || []).slice();
  if (q) skills = skills.filter(s => scoreSearch(`${s.name} ${s.slash} ${s.plugin}`, `${s.description} ${s.category}`, q, parsed) > 0);
  if (skillCat !== "All") skills = skills.filter(s => s.category === skillCat);
  if (skillUsageFilter === "used") skills = skills.filter(s => (s.usage?.total || 0) > 0);
  else if (skillUsageFilter === "unused") skills = skills.filter(s => (s.usage?.total || 0) === 0);
  else if (skillUsageFilter === "routed") skills = skills.filter(s => !!s.autoRouteId);
  else if (skillUsageFilter === "jit") skills = skills.filter(s => !!s.jitDisabled);

  const cmp = (a, b) => {
    if (skillSort === "name") return a.name.localeCompare(b.name);
    if (skillSort === "recent") return String(b.usage?.lastUsedAt || "").localeCompare(String(a.usage?.lastUsedAt || ""));
    return ((b.usage?.uses7d || 0) - (a.usage?.uses7d || 0)) || ((b.usage?.total || 0) - (a.usage?.total || 0)) || a.name.localeCompare(b.name);
  };
  skills.sort(cmp);

  // Split into 3 visual tiers (zero flat wall of 62 identical cards)
  const tier1 = [];
  const tier2ByDomain = {};
  const tier3 = [];
  for (const s of skills) {
    const u = s.usage || {};
    const isInternal = s.name.startsWith("swarm_") || s.name.startsWith("migrate-");
    if (s.jitDisabled || isInternal || ((u.total || 0) === 0 && !s.autoRouteId)) {
      tier3.push(s);
    } else if ((u.uses7d || 0) >= 3 || (u.total || 0) >= 25) {
      tier1.push(s);
    } else {
      const d = s.category || "Antigravity Core & Workflows";
      if (!tier2ByDomain[d]) tier2ByDomain[d] = [];
      tier2ByDomain[d].push(s);
    }
  }

  const routerDrawerHtml = expandAutoRouter ? `
    <div class="card" style="margin-bottom:12px;border-color:rgba(245,158,11,0.45);">
      <div class="card-title">
        <span>⚡ Inline NL Auto-Router &amp; Transcript Proposal Queue (${(ar.rules || []).filter(r => r.enabled).length}/${(ar.rules || []).length} active)</span>
        <div class="chips">
          <button class="btn" onclick="runRouteMinerNow()">⛏ Mine Transcripts</button>
          <button class="btn-sec" onclick="showAddRouteForm=!showAddRouteForm;render();">${showAddRouteForm ? "Cancel" : "+ New Rule"}</button>
          <button class="btn-sec" onclick="resetAutoRules()">Reset Defaults</button>
        </div>
      </div>
      <div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap;">
        <input id="routeTestInput" class="field" style="flex:1;min-width:200px;" value="${esc(testRouteQuery)}" placeholder="Test natural-language phrase (e.g. wrap this up)..." onkeydown="if(event.key==='Enter')runRouteTester()" />
        <button class="btn" onclick="runRouteTester()">Test Phrase</button>
      </div>
      ${testRouteResult ? `
        <div style="margin-bottom:8px;padding:7px 9px;border-radius:7px;background:var(--bg);border:1px solid var(--border);font-size:11.5px;">
          ${(testRouteResult.matches || []).length
            ? `Matched: ${(testRouteResult.matches || []).map(m => `<span class="pill pill-use">/${esc(m.skill)} (${esc(m.ruleId)})</span>`).join(" ")}`
            : `<span class="muted">No auto-route rule matched "${esc(testRouteResult.prompt || '')}".</span>`}
        </div>
      ` : ""}
      ${showAddRouteForm ? `
        <form onsubmit="submitNewRoute(event)" style="display:grid;gap:7px;margin-bottom:10px;padding:9px;background:var(--bg);border-radius:8px;border:1px solid var(--border);">
          <div class="form-grid" style="margin-top:0;">
            <input id="nrSkill" class="field" placeholder="Target skill name (e.g. gmail)" />
            <input id="nrLabel" class="field" placeholder="Rule label" />
          </div>
          <textarea id="nrPatterns" class="field mono" rows="2" placeholder="Regex patterns (one per line, e.g. \\bcheck\\s+my\\s+gmail\\b)"></textarea>
          <input id="nrExamples" class="field" placeholder="Example spoken phrases (comma-separated)" />
          <div style="display:flex;justify-content:flex-end;"><button type="submit" class="btn">Save Rule</button></div>
        </form>
      ` : ""}
      ${(miner.proposals || []).filter(p => p.status === "pending").length ? `
        <div class="section-head" style="margin-top:4px;"><h3>⛏ Backtested Transcript Proposals (&le;1 Collision)</h3></div>
        <div class="grid" style="margin-bottom:10px;">
          ${(miner.proposals || []).filter(p => p.status === "pending").map(p => `
            <div class="card" style="background:var(--bg);border-color:rgba(16,185,129,0.4);">
              <div class="card-title"><span>${cmdPill("/" + p.skill_name)} <span class="pill pill-use">${p.matched_positives} hits · ${p.historical_collisions} coll</span></span></div>
              <div class="muted mono" style="font-size:11px;margin-bottom:4px;">${esc((p.patterns || []).join(" | "))}</div>
              <div class="muted" style="font-size:11px;margin-bottom:6px;">${esc(p.rationale || "")}</div>
              <div class="btn-row">
                <button class="btn" onclick="handleRouteProposal(${jsArg(p.proposal_id)}, true)">+ Accept Rule</button>
                <button class="btn-sec" onclick="handleRouteProposal(${jsArg(p.proposal_id)}, false)">Dismiss</button>
              </div>
            </div>
          `).join("")}
        </div>
      ` : ""}
      <div style="max-height:220px;overflow:auto;border:1px solid var(--border);border-radius:8px;">
        ${(ar.rules || []).map(r => `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 9px;border-top:1px solid var(--border);font-size:11.5px;">
            <span class="title-lead">${iconHtml(r.iconKey, "kind:skill", true)} ${cmdPill("/" + r.skill)} <span>${esc(r.label || r.id)}</span> ${r.autoRoutedUses ? `<span class="pill pill-use">${r.autoRoutedUses}×</span>` : ""}</span>
            <div class="chips">
              <button class="toggle-pill ${r.enabled ? 'toggle-on' : 'toggle-off'}" data-toggle-rule="${esc(r.id)}" data-next="${r.enabled ? '0' : '1'}">${r.enabled ? 'ON' : 'OFF'}</button>
              <button class="btn-danger" style="padding:2px 6px;" data-del-rule="${esc(r.id)}">×</button>
            </div>
          </div>
        `).join("")}
      </div>
    </div>
  ` : "";

  const renderSkillRow = (s) => {
    const r = routeBySkill[s.name.toLowerCase()];
    const mp = minedBySkill[s.name.toLowerCase()];
    const cue = r && r.examples && r.examples[0] ? `🗣 "${r.examples[0]}"` : "";
    const badge = r
      ? `<span class="pill pill-route" data-tip="Natural-language auto-routed via rule ${esc(r.id)}">⚡ Auto</span>`
      : (mp ? `<span class="pill pill-prune" data-tip="Mined from transcripts: ${mp.matched_positives} missed early reads">⛏ +Route</span>`
      : (s.jitDisabled ? `<span class="pill pill-heavy">⚡ JIT</span>` : ""));
    return `
      <div class="skill-row" tabindex="0" role="button" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}">
        ${iconHtml(s.iconKey, "kind:skill", true)}
        ${cmdPill(s.slash)}
        <div class="skill-desc-1l">${esc(cue || s.description)}</div>
        ${badge}
        ${usagePill(s.usage)}
        <div class="rollover-bar">
          <button class="micro-btn" data-prompt="${esc(s.jitDisabled ? `Run JIT plugin ${s.plugin} for /${s.name}` : (r && r.examples && r.examples[0] ? r.examples[0] : `Use /${s.name}`))}">▶ Run</button>
          <button class="micro-btn" data-open-uri="${esc(fileUri(s.path))}" data-fb-kind="skill" data-fb-target="${esc(s.name)}">📂</button>
        </div>
      </div>
    `;
  };

  return `
    ${routerDrawerHtml}
    <div class="toolbar">
      <div class="chips">
        <select class="sel" onchange="skillCat=this.value;render();">${categoryOptions(ATLAS.skills || [], skillCat)}</select>
        <button class="chip ${skillUsageFilter === 'all' ? 'active' : ''}" data-ufilter="all">All (${(ATLAS.skills || []).length})</button>
        <button class="chip ${skillUsageFilter === 'used' ? 'active' : ''}" data-ufilter="used">Active</button>
        <button class="chip ${skillUsageFilter === 'routed' ? 'active' : ''}" data-ufilter="routed">⚡ Routed</button>
        <button class="chip ${skillUsageFilter === 'jit' ? 'active' : ''}" data-ufilter="jit">JIT Standby</button>
      </div>
      <div class="chips">
        <select class="sel" onchange="skillSort=this.value;render();">
          <option value="most_used" ${skillSort === 'most_used' ? 'selected' : ''}>Sort: 7d Velocity</option>
          <option value="recent" ${skillSort === 'recent' ? 'selected' : ''}>Sort: Recently Used</option>
          <option value="name" ${skillSort === 'name' ? 'selected' : ''}>Sort: Name</option>
        </select>
        <button class="btn-sec" onclick="skillViewMode=skillViewMode==='rows'?'cards':'rows';render();">${skillViewMode === 'rows' ? '⊞ Cards' : '☰ Rows'}</button>
      </div>
    </div>

    ${tier1.length ? `
      <div class="section-head"><h3>Tier 1 · Core Daily Drivers <span class="pill pill-use">${tier1.length}</span></h3></div>
      <div class="grid-compact" style="margin-bottom:14px;">
        ${tier1.slice(0, 14).map(s => {
          const u = s.usage || {};
          const tot = Math.max(1, u.total || 1);
          const pExp = Math.round(((u.explicit || 0) / tot) * 100);
          const pR = Math.round(((u.autoRouted || 0) / tot) * 100);
          const pA = Math.max(0, 100 - pExp - pR);
          const r = routeBySkill[s.name.toLowerCase()];
          return `
            <div class="driver-card card-interactive" tabindex="0" role="button" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px;">
                <span class="title-lead">${iconHtml(s.iconKey, "kind:skill", true)} ${cmdPill(s.slash)}</span>
                ${usagePill(u)}
              </div>
              <div class="muted" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-bottom:5px;">${esc(r && r.examples && r.examples[0] ? `🗣 "${r.examples[0]}"` : s.description)}</div>
              <div class="bar-track" style="height:4px;"><div class="bar-seg-exp" style="width:${pExp}%;"></div><div class="bar-seg-routed" style="width:${pR}%;"></div><div class="bar-seg-auto" style="width:${pA}%;"></div></div>
              <div class="rollover-bar">
                <button class="micro-btn" data-prompt="${esc(r && r.examples && r.examples[0] ? r.examples[0] : `Use /${s.name}`)}">▶ Run</button>
              </div>
            </div>
          `;
        }).join("")}
      </div>
    ` : ""}

    <div class="section-head"><h3>Tier 2 · Sovereign Domain Swimlanes</h3></div>
    ${Object.entries(tier2ByDomain).map(([dom, list]) => `
      <details open style="margin-bottom:10px;background:var(--surface);border:1px solid var(--border);border-radius:10px;overflow:hidden;">
        <summary style="cursor:pointer;padding:8px 12px;font-weight:700;font-size:12.5px;display:flex;justify-content:space-between;align-items:center;background:rgba(255,255,255,0.02);">
          <span>${esc(dom)}</span>
          <span class="pill">${list.length} skills · ${fmtNum(list.reduce((a, x) => a + (x.usage?.total || 0), 0))}×</span>
        </summary>
        ${skillViewMode === "rows"
          ? `<div>${list.map(renderSkillRow).join("")}</div>`
          : `<div class="grid-compact" style="padding:10px;">${list.map(s => `<div class="card card-interactive" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}"><div class="card-title"><span class="title-lead">${iconHtml(s.iconKey, "kind:skill", true)} ${cmdPill(s.slash)}</span>${usagePill(s.usage)}</div><div class="muted" style="font-size:11.5px;">${esc(s.description)}</div></div>`).join("")}</div>`}
      </details>
    `).join("")}

    ${tier3.length ? `
      <details style="margin-top:12px;background:var(--surface);border:1px solid var(--border);border-radius:10px;overflow:hidden;">
        <summary style="cursor:pointer;padding:9px 12px;font-weight:700;font-size:12.5px;display:flex;justify-content:space-between;align-items:center;">
          <span>Tier 3 · Dormant, Harness-Internal &amp; JIT On-Demand Shelf</span>
          <span class="pill">${tier3.length} skills (${tier3.filter(s => s.jitDisabled).length} JIT)</span>
        </summary>
        <div>${tier3.map(renderSkillRow).join("")}</div>
      </details>
    ` : ""}
  `;
}

function renderMcpPluginsBudgetHtml() {
  const b = ATLAS.contextBudget || {};
  const total = Math.max(1, Number(b.totalEstTokens || 35600));
  const segs = b.segments || [];
  const jitCands = b.jitCandidates || [];
  const orphans = b.orphanMcpCaches || [];
  const plugins = (ATLAS.plugins || []).slice();
  const servers = (ATLAS.mcpServers || []).slice();
  const serversByPlugin = {};
  for (const s of servers) {
    const p = s.plugin || s.server.split("_")[0];
    if (!serversByPlugin[p]) serversByPlugin[p] = [];
    serversByPlugin[p].push(s);
  }
  const zeroUseToolsCount = servers.reduce((acc, s) => acc + (s.tools || []).filter(t => !t.uses).length, 0);

  return `
    <div class="card" style="margin-bottom:12px;">
      <div class="card-title">
        <span>Turn-1 Context Budget: <strong>~${fmtTok(b.totalEstTokens || 0)} tok/chat</strong> ${b.empiricalTurn1P50 ? `<span class="pill">Actual p50: ${fmtTok(b.empiricalTurn1P50)}</span>` : ""}</span>
        <span class="pill pill-use">Lazy + JIT Savings: −${fmtTok(b.savedTokens || 0)} tok/turn</span>
      </div>
      <div class="budget-bar">
        ${segs.map(sg => `<div class="bseg ${esc(sg.cls)}" style="width:${Math.max(2, Math.round((sg.tokens / total) * 100))}%;" data-tip="${esc(sg.label)}: ~${fmtNum(sg.tokens)} tok"></div>`).join("")}
      </div>
      <div class="legend" style="margin-bottom:0;">
        ${segs.map(sg => `<span class="leg-item"><span class="leg-dot ${esc(sg.cls)}"></span>${esc(sg.label)} (~${fmtTok(sg.tokens)})</span>`).join("")}
      </div>
    </div>

    ${(jitCands.length || orphans.length) ? `
      <div class="card" style="margin-bottom:12px;border-color:rgba(245,158,11,0.45);">
        <div class="card-title"><span>⚡ JIT &amp; Hygiene Advisor (${jitCands.length + orphans.length} Ready Actions)</span></div>
        <div style="display:grid;gap:6px;">
          ${jitCands.map(c => `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;padding:5px 0;border-top:1px solid var(--border);">
              <span><strong>${esc(c.plugin)}</strong> <span class="muted">(${fmtNum(c.mcpUses)} MCP calls · ${fmtNum(c.unusedTools)}/${fmtNum(c.totalTools)} tools unused · saves ~${fmtNum(c.estSavingsTok)} tok)</span></span>
              <button class="btn" data-jit-standby="${esc(c.plugin)}">Convert to JIT Standby</button>
            </div>
          `).join("")}
          ${orphans.map(o => `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;padding:5px 0;border-top:1px solid var(--border);">
              <span>Stale MCP cache: <code>${esc(o.server)}</code> <span class="muted">(${o.kb} KB)</span></span>
              <button class="btn-sec" data-clean-orphan-mcp="${esc(o.server)}">Clean Stale Cache</button>
            </div>
          `).join("")}
        </div>
      </div>
    ` : ""}

    <div class="toolbar">
      <div class="chips">
        <button class="chip ${mcpViewMode === 'grouped' ? 'active' : ''}" onclick="mcpViewMode='grouped';render();">Grouped by Plugin (${plugins.length})</button>
        <button class="chip ${mcpViewMode === 'flat' ? 'active' : ''}" onclick="mcpViewMode='flat';render();">Flat MCP Servers (${servers.length})</button>
      </div>
      <div class="chips">
        <button class="chip ${mcpFilterMode === 'all' ? 'active' : ''}" onclick="mcpFilterMode='all';render();">All</button>
        <button class="chip ${mcpFilterMode === 'unused' ? 'active' : ''}" onclick="mcpFilterMode='unused';render();">0-Use Tools (${zeroUseToolsCount})</button>
        <button class="chip ${mcpFilterMode === 'jit' ? 'active' : ''}" onclick="mcpFilterMode='jit';render();">JIT Standby (${plugins.filter(p => p.jitDisabled).length})</button>
      </div>
    </div>

    ${mcpViewMode === "grouped" ? `
      <div style="display:grid;gap:8px;">
        ${plugins
          .filter(p => mcpFilterMode !== "jit" || p.jitDisabled)
          .sort((a, b) => ((b.usage?.total || 0) - (a.usage?.total || 0)) || a.name.localeCompare(b.name))
          .map(p => {
            const pSrvs = serversByPlugin[p.name] || serversByPlugin[p.dir] || [];
            const pTools = pSrvs.flatMap(s => (s.tools || []).map(t => ({ ...t, server: s.server })));
            const shownTools = mcpFilterMode === "unused" ? pTools.filter(t => !t.uses) : pTools;
            if (mcpFilterMode === "unused" && !shownTools.length) return "";
            return `
              <div class="card">
                <details class="mcp-det">
                  <summary>
                    <div class="title-lead">
                      <span class="mcp-chev">▶</span>
                      ${iconHtml(p.iconKey, "kind:plugin", false)}
                      <div>
                        <div style="font-weight:700;font-size:13px;">${esc(p.displayName || p.name)} ${p.jitDisabled ? '<span class="pill pill-heavy">⚡ JIT Standby</span>' : '<span class="pill pill-use">Enabled</span>'} ${p.ruleEstTokens ? `<span class="pill">~${p.ruleEstTokens}t rules</span>` : ""}</div>
                        <div class="mcp-sub">${p.skillCount || 0} skills · ${pSrvs.length} MCP server(s) (${pTools.length} tools) · ${fmtNum(p.usage?.total || 0)} uses</div>
                      </div>
                    </div>
                    <div class="chips">
                      ${p.jitEligible && !p.jitDisabled ? `<button class="btn-sec" data-jit-standby="${esc(p.name)}">⚡ JIT Standby</button>` : ""}
                      <button class="btn-sec" data-inspect-kind="plugin" data-inspect-target="${esc(p.name)}">Inspect</button>
                    </div>
                  </summary>
                  ${shownTools.length ? `
                    <div style="margin-top:9px;padding-top:8px;border-top:1px solid var(--border);display:flex;flex-wrap:wrap;gap:6px;">
                      ${shownTools.map(t => `
                        <button class="chip" data-inspect-kind="mcp_tool" data-inspect-target="${esc(t.server + '/' + t.name)}" data-tip="${esc(t.summary || t.name)}">
                          ${t.eager ? '<span style="color:#fb7185;font-weight:800;">EAGER</span>' : '<span style="color:#38bdf8;">LAZY</span>'}
                          <span class="mono">${esc(t.name)}</span>
                          <span class="muted">${t.uses ? t.uses + "×" : "0"}</span>
                        </button>
                      `).join("")}
                    </div>
                  ` : `<div class="muted" style="margin-top:8px;">Skill-only / rule plugin (0 MCP tools).</div>`}
                </details>
              </div>
            `;
          }).join("")}
      </div>
    ` : `
      <div style="display:grid;gap:8px;">
        ${servers.map(s => {
          const tools = mcpFilterMode === "unused" ? (s.tools || []).filter(t => !t.uses) : (s.tools || []);
          if (mcpFilterMode === "unused" && !tools.length) return "";
          return `
            <div class="card">
              <details class="mcp-det">
                <summary>
                  <div class="title-lead"><span class="mcp-chev">▶</span>${iconHtml(s.iconKey, "kind:mcp", false)}<div><strong>${esc(s.title)}</strong> <span class="pill">${tools.length} tools</span><div class="mcp-sub">${esc(s.description)}</div></div></div>
                  <span class="pill pill-use">${fmtNum(s.usage?.total || 0)}×</span>
                </summary>
                <div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px;">
                  ${tools.map(t => `<button class="chip" data-inspect-kind="mcp_tool" data-inspect-target="${esc(s.server + '/' + t.name)}">${t.eager ? '🔥 ' : ''}<span class="mono">${esc(t.name)}</span> (${t.uses || 0})</button>`).join("")}
                </div>
              </details>
            </div>
          `;
        }).join("")}
      </div>
    `}
  `;
}

function renderGuardrailsLensHtml() {
  const modes = ATLAS.coreModes || [];
  const activeModes = modes.filter(m => !m.disabledReason && ["/swarm", "/goal", "/grill-me", "/plan"].includes(m.slash));
  const utilModes = modes.filter(m => !m.disabledReason && !["/swarm", "/goal", "/grill-me", "/plan"].includes(m.slash));
  const bannedModes = modes.filter(m => !!m.disabledReason);

  const agents = ATLAS.agents || [];
  const rules = (ATLAS.rules || []).slice().sort((a, b) => (b.estTokens || 0) - (a.estTokens || 0));
  const hooks = ATLAS.hooks || [];
  const ruleTok = rules.reduce((a, r) => a + (r.estTokens || 0), 0);
  const maxRuleTok = Math.max(1, rules[0]?.estTokens || 1);

  const stages = ["SessionStart", "PreInvocation", "PreToolUse", "Stop"];
  const hooksByStage = {};
  for (const st of stages) hooksByStage[st] = [];
  for (const h of hooks) {
    for (const ev of (h.events || [])) {
      if (!hooksByStage[ev]) hooksByStage[ev] = [];
      hooksByStage[ev].push(h);
    }
  }

  return `
    <div class="card" style="margin-bottom:12px;">
      <div class="card-title">
        <span>Every-Turn Context Tax Meter (Always-On Guardrails)</span>
        <span class="pill pill-heavy">Always-On Rules: ~${fmtNum(ruleTok)} tok / turn (100% of turns)</span>
      </div>
      <div class="muted" style="font-size:11.5px;">Includes <code>RULE[user_global]</code> (<code>~/.gemini/GEMINI.md</code>) + all enabled plugin <code>AGENTS.md</code> files. Client slash modes &amp; isolated subagent bodies cost <strong>0 idle tok/turn</strong>.</div>
    </div>

    <div class="section-head"><h3>1. Client-Only Harness Slash Modes <span class="pill pill-lean">0 idle tok/turn · User types /</span></h3></div>
    <div class="grid-compact" style="margin-bottom:8px;">
      ${activeModes.map(m => `
        <div class="card card-interactive">
          <div class="card-title"><span class="title-lead">${iconHtml(m.iconKey, "mode:/plan", true)} ${cmdPill(m.slash)} <strong>${esc(m.title)}</strong></span>${usagePill(m.usage)}</div>
          <div class="muted" style="font-size:11.5px;">${esc(m.when)}</div>
        </div>
      `).join("")}
    </div>
    <div class="chips" style="margin-bottom:12px;">
      ${utilModes.map(m => `<span class="pill" data-tip="${esc(m.when)}">${cmdPill(m.slash)} ${esc(m.title)} (${m.usage?.total || 0}×)</span>`).join("")}
      ${bannedModes.map(m => `<span class="pill pill-banned" data-tip="${esc(m.disabledReason)}">⛔ ${esc(m.slash)} — M#11569 Disabled (Use Chrome Canary :9223)</span>`).join("")}
    </div>

    <div class="section-head"><h3>2. Isolated Specialist Subagents <span class="pill">Separate Child Context Window</span></h3></div>
    <div class="grid-compact" style="margin-bottom:14px;">
      ${agents.map(a => `
        <div class="card" style="${a.disabledReason ? 'opacity:0.72;border-color:rgba(244,63,94,0.45);' : ''}">
          <div class="card-title">
            <span class="title-lead">${iconHtml(a.iconKey, "kind:agent", true)} <strong>${esc(a.name)}</strong></span>
            ${a.disabledReason ? `<span class="pill pill-banned">⛔ M#11569 Disabled</span>` : usagePill(a.usage)}
          </div>
          <div class="muted" style="font-size:11.5px;">${esc(a.disabledReason || a.description)}</div>
        </div>
      `).join("")}
    </div>

    <div class="section-head">
      <h3>3. Always-On Rules &amp; Rule Diet Guard <span class="pill pill-heavy">${rules.length} files · ~${fmtNum(ruleTok)} tok/turn</span></h3>
      <div class="chips">
        <button class="btn" onclick="runRuleDietAuditor(false)">✦ Gemini Rule Diet</button>
        <button class="btn-council" data-prompt="/council Audit all active Antigravity AGENTS.md and GEMINI.md rules for token bloat, overlap, and clarity.">⚖️ /council Audit All Rules</button>
      </div>
    </div>
    ${(() => {
      const rd = ATLAS.ruleDiet || {};
      const contras = rd.contradictions || [];
      const ovs = rd.overlaps || [];
      const zur = rd.zeroUseRules || [];
      const dj = rd.dietJob || {};
      const hasAny = !!(Number(rd.ruleCount || 0) > 0 || contras.length || ovs.length || zur.length || (dj.status && dj.status !== "idle"));
      if (!hasAny) return "";
      const isClean = !contras.length && !ovs.length && !zur.length;
      return `
        <div class="card" style="margin-bottom:10px;border-color:${contras.length ? 'rgba(244,63,94,0.45)' : (isClean ? 'rgba(16,185,129,0.40)' : 'rgba(245,158,11,0.45)')};">
          <div class="card-title">
            <span>🩺 Always-On Rule Diet &amp; Contradiction Guard</span>
            <div class="chips">
              ${contras.length ? `<span class="pill pill-prune">${contras.length} stale/conflict</span>` : `<span class="pill pill-use">✓ 0 conflicts</span>`}
              ${ovs.length ? `<span class="pill pill-route">${ovs.length} overlaps</span>` : `<span class="pill pill-use">✓ 0 overlaps</span>`}
              ${zur.length ? `<span class="pill pill-route">${zur.length} zero-use</span>` : `<span class="pill pill-use">✓ 0 zero-use tax</span>`}
              ${rd.estSaveTokensPerTurn ? `<span class="pill pill-use">Save ~${fmtNum(rd.estSaveTokensPerTurn)} tok/turn</span>` : ""}
            </div>
          </div>
          ${isClean && (!dj.status || dj.status === "idle") ? `<div class="muted" style="font-size:11.5px;">All ${rules.length} always-on rule files passed M#11569, retired-plugin, retired-host, and Jaccard overlap checks (~${fmtNum(rd.totalRuleTokens || ruleTok)} tok/turn).</div>` : ""}
          ${contras.slice(0, 4).map(c => `<div style="font-size:11.5px;margin-bottom:4px;"><span class="pill ${c.severity === 'high' ? 'pill-prune' : 'pill-route'}">${esc(c.plugin)}:${c.line}</span> ${esc(c.detail)}</div>`).join("")}
          ${zur.length ? `<div class="muted" style="font-size:11.5px;margin-top:4px;">Zero-use rule tax: ${zur.map(z => `<strong>${esc(z.plugin)}</strong> (~${z.estTokens}t/turn)`).join(", ")}</div>` : ""}
          ${dj.status === "done" && dj.result ? `
            <div style="margin-top:8px;padding-top:7px;border-top:1px solid var(--border);font-size:11.5px;">
              <strong>✦ Gemini Diet Proposal:</strong> ${esc(dj.result.headline || "")}
              ${(dj.result.patches || []).slice(0, 4).map(p => `<div class="muted" style="margin-top:3px;"><span class="pill pill-use">−${fmtNum(p.estSavingsTok)}t</span> <strong>${esc(p.plugin)}</strong> (${esc(p.kind)}): ${esc(p.issue)}</div>`).join("")}
            </div>
          ` : dj.status === "running" ? `<div class="muted" style="font-size:11.5px;margin-top:4px;">Gemini Rule Diet Auditor synthesizing lossless compressions...</div>` : ""}
        </div>
      `;
    })()}
    <div class="card" style="padding:0;overflow:hidden;margin-bottom:14px;">
      <div class="tbl-wrap"><table class="tb-table">
        <thead><tr><th>Source</th><th>File</th><th style="width:180px;">Token Share</th><th class="num">Est. Tok</th><th class="num">Lines</th><th>Digest</th></tr></thead>
        <tbody>
          ${rules.map(r => `
            <tr style="cursor:pointer;" data-inspect-kind="rule" data-inspect-target="${esc(r.path)}">
              <td><span class="title-lead">${iconHtml(r.iconKey, "kind:rule", true)} <strong>${esc(r.plugin)}</strong></span></td>
              <td class="mono">${esc(r.file)}</td>
              <td><div class="bar-track" style="height:7px;"><div style="width:${Math.max(4, Math.round(((r.estTokens || 0) / maxRuleTok) * 100))}%;background:#f59e0b;height:100%;"></div></div></td>
              <td class="num tnum">${fmtNum(r.estTokens || 0)}</td>
              <td class="num tnum muted">${r.lines || 0}</td>
              <td class="muted" style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(r.preview || "")}</td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
    </div>

    <div class="section-head"><h3>4. Synchronous Lifecycle Hooks <span class="pill">${hooks.length} Hooks · 4-Stage Pipeline</span></h3></div>
    <div class="hook-pipeline">
      ${stages.map((st, idx) => `
        <div class="hook-stage">
          <div style="font-weight:750;font-size:12px;margin-bottom:6px;color:#fbbf24;">${idx + 1}. ${esc(st)}</div>
          ${(hooksByStage[st] || []).length
            ? (hooksByStage[st] || []).map(h => `<div class="card-interactive" style="padding:5px 7px;border:1px solid var(--border);border-radius:6px;margin-bottom:5px;background:var(--bg);font-size:11.5px;" data-inspect-kind="hook" data-inspect-target="${esc(h.path)}"><strong>${esc(h.name)}</strong> <span class="muted">(${esc(h.plugin)})</span></div>`).join("")
            : `<div class="muted" style="font-size:11px;">No hooks in stage</div>`}
        </div>
      `).join("")}
    </div>
  `;
}
