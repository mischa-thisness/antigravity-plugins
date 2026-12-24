// 4-Tier System & Runtime Atlas:
//   - Top Failed-Unit Alert Banner (real daemons surfaced; transient app-*.scope isolated to footnote)
//   - Tier 1: Desktop & Shell Surface (Quickshell Bar Widgets + User GUI Apps)
//   - Tier 2: De-Aliased Sovereign Domain Stacks & Custom CLIs (~/.local/bin + /usr/local/bin) w/ Icons & Hotkey Jump-Chips
//   - Tier 3: Live Daemons & Scheduled Timers (systemd --user Health, RSS Memory, Last/Next Fire)
//   - Tier 4: Antigravity Agent Runtime (AI CLIs & Sidecars — plugins deduplicated to Capabilities!)
//   - Async Gemini System & Script Optimizer ($0 subscription via agy_worker.py)

let sysBusy = false;
let sysAdvBusy = false;

async function refreshSystemInventory() {
  if (sysBusy) return;
  sysBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_system_inventory", arguments: { action: "summary" } });
    if (res && res.structuredContent && res.structuredContent.systemInventory && ATLAS) {
      ATLAS.systemInventory = res.structuredContent.systemInventory;
      if (res.structuredContent.icons) Object.assign(ATLAS.icons || (ATLAS.icons = {}), res.structuredContent.icons);
      updateTopBadges();
    }
  } catch (e) { showToast("System inventory refresh failed: " + String(e)); }
  finally { sysBusy = false; render(); }
}

async function remediateFailedUnit(unit, mode) {
  if (sysBusy) return;
  sysBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_system_inventory", arguments: { action: "triage_remediate", unit, mode: mode || "reset_failed" } });
    const sc = res && res.structuredContent;
    if (sc && sc.systemInventory && ATLAS) { ATLAS.systemInventory = sc.systemInventory; updateTopBadges(); }
    const dr = sc && sc.dryRun ? ` (dry-run: ${sc.dryRun.prompt_est_tokens || 0} tok OK)` : "";
    showToast(sc && sc.ok ? `Reset failed state for ${unit}${dr}.` : ((sc && sc.error) || "Remediation failed"));
  } catch (e) { showToast("Remediation error: " + String(e)); }
  finally { sysBusy = false; render(); }
}

async function deepDiagnoseFailedUnit(unit) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_system_inventory", arguments: { action: "triage_diagnose", unit } });
    const sc = res && res.structuredContent;
    showToast(sc && sc.ok ? `Deep Gemini diagnosis launched for ${unit} (hash ${sc.errorHash}).` : ((sc && sc.error) || "Diagnosis failed"));
  } catch (e) { showToast("Diagnosis error: " + String(e)); }
}

async function runSystemOptimizer(forceRefresh) {
  if (sysAdvBusy) return;
  sysAdvBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_system_inventory",
      arguments: { action: "run_advisor", force: !!forceRefresh }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.systemInventory && ATLAS) ATLAS.systemInventory = sc.systemInventory;
    showToast(sc && sc.ok ? "Gemini System & Script Optimizer launched (single-flight $0)." : ((sc && sc.error) || "Optimizer error"));
  } catch (e) { showToast("Optimizer error: " + String(e)); }
  finally { sysAdvBusy = false; render(); }
}

function sysCategoryIcon(cat) {
  const low = String(cat || "").toLowerCase();
  if (low.includes("omni") || low.includes("voice")) return "sys:omni";
  if (low.includes("browser") || low.includes("chrome")) return "sys:browser";
  if (low.includes("pixel") || low.includes("mobile")) return "sys:pixel";
  if (low.includes("cloud") || low.includes("colab")) return "sys:cloud";
  if (low.includes("fleet") || low.includes("sync") || low.includes("zima")) return "sys:fleet";
  if (low.includes("audio") || low.includes("sonos")) return "sys:audio";
  if (low.includes("security") || low.includes("1password") || low.includes("op")) return "sys:security";
  if (low.includes("messag")) return "sys:messaging";
  if (low.includes("ai") || low.includes("agent")) return "sys:ai";
  return "sys:system";
}

function renderSystemTab(root) {
  const inv = (ATLAS && ATLAS.systemInventory) || {};
  if (inv.isStub) {
    root.innerHTML = `<div class="card"><div class="muted">Hydrating 4-Tier System &amp; Runtime Atlas...</div></div>`;
    ensureTabHydrated("system");
    return;
  }
  const sum = inv.summary || {};
  const binaries = inv.binaries || [];
  const apps = inv.apps || [];
  const shellPlugins = inv.shellPlugins || [];
  const eco = inv.ecosystem || { clis: [], sidecars: [] };
  const services = inv.services || [];
  const transientScopes = inv.transientFailedScopes || [];
  const advisor = inv.advisorJob || { status: "idle" };
  const q = (document.getElementById("q")?.value || "").trim().toLowerCase();

  const failedSvcs = services.filter(s => s.state === "failed");
  const triageByUnit = {};
  for (const t of (inv.failedTriage || [])) triageByUnit[t.unit] = t;
  const cats = ["All", ...Array.from(new Set(binaries.map(b => b.category || "System"))).sort()];

  const matchQ = (txt) => !q || String(txt || "").toLowerCase().includes(q);
  const fBins = binaries.filter(b => (sysStackFilter === "All" || b.category === sysStackFilter) && matchQ(`${b.name} ${b.category} ${b.description} ${(b.aliases || []).join(" ")}`));
  const fSvcs = services.filter(s => matchQ(`${s.name} ${s.description} ${s.state}`));
  const fApps = apps.filter(a => matchQ(`${a.name} ${a.description} ${a.runCmd}`));

  const binsByCat = {};
  for (const b of fBins) {
    const c = b.category || "System";
    if (!binsByCat[c]) binsByCat[c] = [];
    binsByCat[c].push(b);
  }

  root.innerHTML = `
    ${failedSvcs.length ? `
      <div class="sys-alert-banner">
        <div style="min-width:0;">
          <strong style="color:#fb7185;">🔴 ${failedSvcs.length} Failed Sovereign Unit(s): ${esc(failedSvcs.map(s => s.name).join(", "))}</strong>
          ${failedSvcs.map(s => {
            const tr = triageByUnit[s.name];
            return `<div class="muted" style="font-size:11.5px;margin-top:2px;"><strong>${esc(s.name)}</strong> (exit=${s.execMainStatus ?? "?"}${s.memoryPeakMb ? ` · ${s.memoryPeakMb} MB pk` : ""})${tr ? ` — <span style="color:#fbbf24;">${esc(tr.cause)}</span>: ${esc(tr.remediation)} <span class="pill" style="font-size:10px;">#${esc(tr.errorHash)}</span>` : ""}</div>`;
          }).join("")}
        </div>
        <div class="chips" style="flex-shrink:0;">
          ${failedSvcs.slice(0, 1).map(s => {
            const tr = triageByUnit[s.name];
            return `<button class="btn" onclick="remediateFailedUnit(${jsArg(s.name)},${jsArg((tr && tr.safeAction) || 'reset_failed')})">✓ Reset &amp; Verify</button>
                    <button class="btn-sec" onclick="deepDiagnoseFailedUnit(${jsArg(s.name)})">✦ Deep Triage</button>`;
          }).join("")}
          <button class="btn-sec" data-prompt="${esc(`Diagnose failed systemd --user unit(s): ${failedSvcs.map(s => s.name).join(', ')} using journalctl --user -u and fix the root cause.`)}">Diagnose in Chat</button>
        </div>
      </div>
    ` : ""}

    <div class="toolbar">
      <div class="chips">
        <button class="chip ${sysViewMode === 'atlas' ? 'active' : ''}" data-sys-mode="atlas">🏛 4-Tier Atlas</button>
        <button class="chip ${sysViewMode === 'services' ? 'active' : ''}" data-sys-mode="services">⚙ Daemons &amp; Timers (${services.length})</button>
        <button class="chip ${sysViewMode === 'all' ? 'active' : ''}" data-sys-mode="all">📦 All Binaries &amp; Apps (${binaries.length + apps.length})</button>
      </div>
      <div class="chips">
        <span class="pill">${esc(sum.hostname || "host")} (${esc(sum.arch || "")})</span>
        ${sum.collapsedAliasCount ? `<span class="pill pill-use">${sum.collapsedAliasCount} aliases collapsed</span>` : ""}
        <button class="btn" onclick="runSystemOptimizer(false)" ${sysAdvBusy || advisor.status === "running" ? "disabled" : ""}>${advisor.status === "running" ? "Optimizing..." : "✦ Gemini Script Optimizer"}</button>
        <button class="btn-sec" onclick="refreshSystemInventory()" ${sysBusy ? "disabled" : ""}>↻</button>
      </div>
    </div>

    ${advisor.status === "done" && advisor.result ? `
      <div class="card" style="margin-bottom:12px;border-color:rgba(99,102,241,0.5);">
        <div class="card-title"><span style="color:#c7d2fe;">✦ Gemini System &amp; Script Optimizer</span><span class="pill">${advisor.cached ? "Cached" : esc(advisor.model || "agy")}</span></div>
        <div style="font-size:12px;margin-bottom:6px;">${esc(advisor.result.headline || "")}</div>
        <div class="grid">
          ${(advisor.result.findings || []).map(f => `
            <div class="card" style="background:var(--bg);padding:8px 10px;">
              <div class="card-title" style="font-size:12px;"><span><span class="pill pill-route">${esc(f.kind)}</span> ${esc(f.title)}</span></div>
              <div class="muted" style="font-size:11.5px;">${esc(f.recommendation)}</div>
            </div>
          `).join("")}
        </div>
      </div>
    ` : ""}

    ${sysViewMode === "atlas" ? `
      <div class="chips" style="margin-bottom:10px;">
        ${cats.map(c => `<button class="chip ${sysStackFilter === c ? 'active' : ''}" onclick="sysStackFilter=${jsArg(c)};render();">${esc(c)}</button>`).join("")}
      </div>

      <!-- Tier 1: Desktop & Shell Surface -->
      <div class="sys-tier-card">
        <div class="section-head" style="margin-top:0;"><h3>TIER 1 · Desktop &amp; Quickshell Bar Surface <span class="pill">${shellPlugins.length} widgets · ${apps.length} apps</span></h3></div>
        <div class="chips" style="margin-bottom:8px;">
          ${shellPlugins.map(p => `<span class="pill ${p.activeInBar ? 'pill-use' : ''}" data-tip="${esc(p.description || p.id)}">${iconHtml("omarchy-bridge", "sys:system", true)} <strong>${esc(p.id)}</strong>${p.activeInBar ? " · BAR" : ""}</span>`).join("")}
        </div>
        <details>
          <summary class="muted" style="cursor:pointer;font-size:11.5px;">Show ${fApps.length} installed desktop applications</summary>
          <div class="grid-compact" style="margin-top:8px;">
            ${fApps.slice(0, 30).map(a => `
              <div class="card" style="padding:8px 10px;background:var(--bg);">
                <div class="card-title" style="font-size:12px;"><span>${esc(a.name)}</span>${cmdPill(a.runCmd || a.name)}</div>
                <div class="muted" style="font-size:11px;">${esc((a.description || a.category || "").slice(0, 75))}</div>
              </div>
            `).join("")}
          </div>
        </details>
      </div>

      <!-- Tier 2: De-Aliased Sovereign Domain Stacks & Custom CLIs -->
      <div class="sys-tier-card">
        <div class="section-head" style="margin-top:0;"><h3>TIER 2 · Sovereign Domain Stacks &amp; Custom CLIs <span class="pill">${fBins.length} canonical tools</span></h3></div>
        ${Object.entries(binsByCat).map(([cat, list]) => `
          <details open style="margin-bottom:8px;border:1px solid var(--border);border-radius:8px;overflow:hidden;background:var(--bg);">
            <summary style="cursor:pointer;padding:7px 10px;font-weight:700;font-size:12px;display:flex;justify-content:space-between;align-items:center;">
              <span class="title-lead">${iconHtml(sysCategoryIcon(cat), "sys:system", true)} <span>${esc(cat)}</span></span>
              <span class="pill">${list.length}</span>
            </summary>
            <div>
              ${list.map(b => `
                <div class="skill-row" style="grid-template-columns:auto minmax(140px,auto) 1fr auto auto;">
                  ${iconHtml(sysCategoryIcon(b.category), "sys:system", true)}
                  <span>${cmdPill(b.name)}${(b.aliases && b.aliases.length) ? ` <span class="pill" data-tip="Collapsed aliases: ${esc(b.aliases.join(', '))}">+${b.aliases.length}</span>` : ""}${b.deprecatedBy ? ` <span class="pill pill-prune">→ ${esc(b.deprecatedBy)}</span>` : ""}</span>
                  <div class="skill-desc-1l">${esc(b.description || b.path)}</div>
                  ${b.hotkey ? `<button class="chip" style="font-size:10px;padding:1px 6px;" data-jump-tab="input" data-jump-query="${esc(b.name)}" data-tip="Jump to Input & Mouse binding">⌨ ${esc(b.hotkey)} ↗</button>` : `<span></span>`}
                  <span class="pill">${esc(b.scope || "user")}</span>
                </div>
              `).join("")}
            </div>
          </details>
        `).join("")}
      </div>

      <!-- Tier 3: Live Daemons & Scheduled Timers -->
      <div class="sys-tier-card">
        <div class="section-head" style="margin-top:0;"><h3>TIER 3 · Live systemd --user Daemons &amp; Timers <span class="pill">${fSvcs.length}</span></h3></div>
        ${renderServicesTableHtml(fSvcs, transientScopes)}
      </div>

      <!-- Tier 4: Antigravity Agent Runtime (deduplicated: Plugins live in Capabilities -> MCP & Plugins) -->
      <div class="sys-tier-card">
        <div class="section-head" style="margin-top:0;">
          <h3>TIER 4 · Antigravity Agent Runtime <span class="pill">${(eco.clis || []).length} AI CLIs · ${(eco.sidecars || []).length} Sidecars</span></h3>
          <button class="btn-sec" data-jump-tab="mcp">Manage Plugins &amp; Budget →</button>
        </div>
        <div class="chips">
          ${(eco.clis || []).map(c => `<span class="pill" data-tip="${esc(c.description || c.path)}">${iconHtml("sys:ai", "sys:system", true)} ${cmdPill(c.name)}</span>`).join("")}
          ${(eco.sidecars || []).map(sc => `<span class="pill ${sc.enabled ? 'pill-use' : ''}">sidecar:${esc(sc.name)}</span>`).join("")}
        </div>
      </div>
    ` : sysViewMode === "services" ? `
      <div class="card">${renderServicesTableHtml(fSvcs, transientScopes)}</div>
    ` : `
      <div class="card" style="padding:0;overflow:hidden;">
        ${fBins.map(b => `
          <div class="skill-row">
            ${iconHtml(sysCategoryIcon(b.category), "sys:system", true)}
            ${cmdPill(b.name)}
            <div class="skill-desc-1l">${esc(b.description || b.path)}</div>
            <span class="pill">${esc(b.category)}</span>
            ${b.hotkey ? `<button class="chip" style="font-size:10px;" data-jump-tab="input" data-jump-query="${esc(b.name)}">⌨ ${esc(b.hotkey)} ↗</button>` : `<span class="pill">${esc(b.scope)}</span>`}
          </div>
        `).join("")}
      </div>
    `}
  `;
}

function renderServicesTableHtml(services, transientScopes) {
  return `
    <div class="tbl-wrap"><table class="tb-table">
      <thead><tr><th>State</th><th>Unit</th><th>Kind</th><th class="num">RSS / Peak</th><th>Next / Result</th><th>Description</th></tr></thead>
      <tbody>
        ${services.map(s => {
          const isFail = s.state === "failed";
          const ico = isFail ? "status:failed" : (s.kind === "timer" ? "status:timer" : "status:running");
          return `
            <tr style="${isFail ? 'background:rgba(244,63,94,0.08);' : ''}">
              <td><span class="title-lead">${iconHtml(ico, "status:running", true)} <span class="pill ${isFail ? 'pill-prune' : 'pill-use'}">${esc(s.state)}</span></span></td>
              <td class="mono">${cmdPill(s.name, s.runCmd)}</td>
              <td><span class="pill">${esc(s.kind)}</span></td>
              <td class="num tnum">${s.memoryCurrentMb ? s.memoryCurrentMb + " MB" : (s.memoryPeakMb ? s.memoryPeakMb + " MB pk" : "—")}</td>
              <td class="muted">${esc(s.nextElapse || s.result || "—")}</td>
              <td class="muted">${esc(s.description || "")}</td>
            </tr>
          `;
        }).join("")}
      </tbody>
    </table></div>
    ${(transientScopes && transientScopes.length) ? `
      <details style="margin-top:8px;">
        <summary class="muted" style="cursor:pointer;font-size:11px;">Transient App Scopes (${transientScopes.length} filtered out of daemon alerts)</summary>
        <div class="muted mono" style="font-size:11px;margin-top:4px;">${esc(transientScopes.map(x => x.name).join(", "))}</div>
      </details>
    ` : ""}
  `;
}
