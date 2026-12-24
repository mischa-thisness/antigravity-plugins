// Unified Analytics Pillar:
//   - Unified Sticky Filter Header (Window, Host, Surface, Sync Peers, Gemini Telemetry Synthesis)
//   - Lens 1 (Default): Overview — 76px Tufte Sparkline + 14d Dual Micro-Heatmap (Tokens + Mix) + Gemini Telemetry Synthesis + Leaderboards
//   - Lens 2: Sessions & Context Curves — 5h/24h/7d/30d/All Windows, Model Breakdown, Sawtooth Session Inspector
//   - Lens 3: Input & Tri-Modal Voice ROI — Ctrl+M + Omni Live + Hex Dictation/Annotate unified view

let synthBusy = false;

async function refreshAnalytics(days, host, syncPeers) {
  if (syncPeers && syncBusy) return;
  if (syncPeers) {
    syncBusy = true;
    showToast("Syncing command & skill analytics across Tailscale Peer Mesh...", 15000);
    render();
  }
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_analytics",
      arguments: { days: Number(days || 0), host: host || "all", sync_peers: !!syncPeers, top_n: 30 }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.analytics && ATLAS) {
      ATLAS.analytics = sc.analytics;
      anaDays = Number(days || 0);
      anaHost = host || "all";
      updateTopBadges();
    }
    await refreshTokenBurn(Number(days || 0), 0, host || "all", tokSurface, !!syncPeers, false);
  } catch (e) { showToast("Analytics refresh failed: " + String(e)); }
  finally { syncBusy = false; render(); }
}

async function refreshTokenBurn(days, hours, host, surface, syncPeers, forceReindex) {
  if (tokBusy) return;
  tokBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_token_burn",
      arguments: {
        action: forceReindex ? "index" : (syncPeers ? "sync_peers" : "summary"),
        days: Number(days || 0),
        hours: Number(hours || 0),
        host: host || "all",
        surface: surface || "all",
        sync_peers: !!syncPeers,
        force_reindex: !!forceReindex,
        top_n: 35,
      }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.tokenBurn && ATLAS) {
      ATLAS.tokenBurn = sc.tokenBurn;
      if (sc.cacheForensics) ATLAS.cacheForensics = sc.cacheForensics;
      if (sc.harnessAdvisor) ATLAS.harnessAdvisor = Object.assign({ _full: true }, sc.harnessAdvisor);
      tokDays = Number(days || 0); tokHours = Number(hours || 0);
      tokHost = host || "all"; tokSurface = surface || "all";
    }
  } catch (e) { showToast("Token burn refresh failed: " + String(e)); }
  finally { tokBusy = false; render(); }
}

async function inspectTokenSession(cid) {
  if (!cid) return;
  tokSessionLoading = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_token_burn", arguments: { action: "session", conversation_id: cid } });
    if (res && res.structuredContent && res.structuredContent.sessionDetail) {
      tokSessionDetail = res.structuredContent.sessionDetail;
    }
  } catch (e) { showToast("Inspect session failed: " + String(e)); }
  finally { tokSessionLoading = false; render(); }
}

async function runHarnessRoutingAudit(forceRefresh) {
  if (synthBusy) return;
  synthBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_token_burn", arguments: { action: "harness_audit", force: !!forceRefresh } });
    const sc = res && res.structuredContent;
    if (sc && sc.harnessAdvisor && ATLAS) ATLAS.harnessAdvisor = sc.harnessAdvisor;
    showToast(sc && sc.ok ? "Gemini Cross-Harness Routing Audit launched ($0)." : ((sc && sc.error) || "Routing audit failed"));
  } catch (e) { showToast("Routing audit error: " + String(e)); }
  finally { synthBusy = false; render(); }
}

async function runTelemetrySynthesis(forceRefresh) {
  if (synthBusy) return;
  synthBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_token_burn",
      arguments: { action: "synthesize", force: !!forceRefresh }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.telemetrySynthesis && ATLAS) ATLAS.telemetrySynthesis = sc.telemetrySynthesis;
    showToast(sc && sc.ok ? "Gemini Telemetry Synthesis triggered (single-flight $0)." : ((sc && sc.error) || "Synthesis failed"));
  } catch (e) { showToast("Synthesis error: " + String(e)); }
  finally { synthBusy = false; render(); }
}

function renderSparklineSvg(values, color = "#6366f1", w = 88, h = 22) {
  const vals = (values || []).map(v => Number(v || 0));
  if (!vals.length) return "";
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals, minV + 1);
  const pad = 2.5;
  const pts = vals.map((v, i) => {
    const x = vals.length === 1 ? w / 2 : pad + (i / (vals.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - minV) / (maxV - minV)) * (h - pad * 2);
    return [x, y, v];
  });
  const poly = pts.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const area = `${pts[0][0].toFixed(1)},${h - pad} ${poly} ${pts[pts.length - 1][0].toFixed(1)},${h - pad}`;
  const last = pts[pts.length - 1];
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polygon points="${area}" fill="${color}" opacity="0.14"/><polyline fill="none" stroke="${color}" stroke-width="1.5" points="${poly}"/><circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="2.2" fill="#f1f5f9"/></svg>`;
}

function renderTuftePulseStrip(ana, burn, voice) {
  const dailyTok = (burn.daily14d || (burn.daily || []).slice(-14));
  const dailyAct = (ana.timeline14d || []).slice(-14);
  const tokSeries = dailyTok.map(d => Number(d.total || 0));
  const cacheSeries = dailyTok.map(d => Number(d.cacheHitPct || 0));
  const actSeries = dailyAct.map(d => Number(d.total || 0));

  const deltaPct = (arr) => {
    if (arr.length < 14) return null;
    const prev = arr.slice(0, 7).reduce((a, b) => a + b, 0);
    const cur = arr.slice(7).reduce((a, b) => a + b, 0);
    if (prev <= 0) return null;
    return Math.round(((cur - prev) / prev) * 1000) / 10;
  };
  const dTok = deltaPct(tokSeries);
  const dAct = deltaPct(actSeries);
  const fmtDelta = (d) => d === null ? "" : `<span style="color:${d >= 0 ? '#34d399' : '#fb7185'};font-weight:700;">${d >= 0 ? '▲ +' : '▼ '}${d}% 7d</span>`;

  const tsum = burn.summary || {};
  const asum = ana.summary || {};
  const dsum = (voice && voice.summary) || {};
  const maxDayTok = Math.max(1, ...tokSeries);

  const qColor = (v) => {
    if (!v) return "rgba(148,163,184,0.10)";
    const r = v / maxDayTok;
    if (r >= 0.75) return "#6366f1";
    if (r >= 0.45) return "rgba(99,102,241,0.72)";
    if (r >= 0.20) return "rgba(99,102,241,0.44)";
    return "rgba(99,102,241,0.24)";
  };

  // Align 14-day heatmap columns
  const actByDate = {};
  for (const a of dailyAct) actByDate[a.date] = a;
  const cols = dailyTok.length ? dailyTok : dailyAct.map(a => ({ date: a.date, total: 0, calls: 0, cacheHitPct: 0 }));

  return `
    <div class="tufte-strip">
      <div class="tufte-card">
        <div class="tufte-head"><span>Compute Burn (14d)</span>${fmtDelta(dTok)}</div>
        <div class="tufte-mid"><span class="tufte-val">${fmtTok(tokSeries.reduce((a, b) => a + b, 0) || tsum.total || 0)}</span>${renderSparklineSvg(tokSeries, "#6366f1")}</div>
        <div class="muted" style="font-size:10.5px;">Fresh ${fmtTok(tsum.input || 0)} · Out ${fmtTok(tsum.output || 0)}</div>
      </div>
      <div class="tufte-card">
        <div class="tufte-head"><span>Cache &amp; Cold Start</span><span style="color:#34d399;">T1 p50 ${fmtTok(tsum.turn1Median || 0)}</span></div>
        <div class="tufte-mid"><span class="tufte-val">${tsum.cacheHitPct || 0}% hit</span>${renderSparklineSvg(cacheSeries, "#10b981")}</div>
        <div class="muted" style="font-size:10.5px;">${fmtNum(tsum.zeroCacheBusts || 0)} mid-thread zero-cache busts</div>
      </div>
      <div class="tufte-card">
        <div class="tufte-head"><span>Capability Velocity</span>${fmtDelta(dAct)}</div>
        <div class="tufte-mid"><span class="tufte-val">${fmtNum((asum.totalSkillUses || 0) + (asum.totalMcpCalls || 0))} acts</span>${renderSparklineSvg(actSeries, "#06b6d4")}</div>
        <div class="muted" style="font-size:10.5px;">${asum.autoTriggerPct || 0}% NL auto · ${asum.usedInstalledSkills || 0}/${asum.totalInstalledSkills || 0} skills</div>
      </div>
      <div class="tufte-card">
        <div class="tufte-head"><span>Tri-Modal Voice ROI</span><span style="color:#34d399;">${dsum.healthScore ? `${dsum.healthScore}/100` : "not scanned"}</span></div>
        <div class="tufte-mid"><span class="tufte-val">Ctrl+M · Omni · Hex</span></div>
        <div class="muted" style="font-size:10.5px;">${dsum.vocabCount || 0} vocab · F14 Annotate + Alt_R Voice</div>
      </div>
    </div>

    ${cols.length ? `
      <div class="heatmap-wrap">
        <div style="display:flex;justify-content:space-between;font-size:10.5px;color:var(--muted);margin-bottom:4px;">
          <span><strong>14D Dual Micro-Heatmap</strong> (${esc(cols[0].date || '')} → ${esc(cols[cols.length - 1].date || '')})</span>
          <span>Peak: ${fmtTok(maxDayTok)} tok/day</span>
        </div>
        <div class="hm-row">
          <span class="muted" style="font-size:10.5px;">Token Burn</span>
          ${cols.map(d => {
            const a = actByDate[d.date] || {};
            const tip = `${d.date} · ${fmtTok(d.total || 0)} tok (${d.cacheHitPct || 0}% cache) · ${fmtNum(d.calls || 0)} steps · ${fmtNum(a.total || 0)} skill/MCP events`;
            return `<div class="hm-cell" style="background:${qColor(d.total || 0)};" data-tip="${esc(tip)}"></div>`;
          }).join("")}
          <span class="muted tnum" style="font-size:10px;text-align:right;">quantiles</span>
        </div>
        <div class="hm-row">
          <span class="muted" style="font-size:10.5px;">Skill/MCP Mix</span>
          ${cols.map(d => {
            const a = actByDate[d.date] || {};
            const tot = Math.max(1, Number(a.total || 0));
            const pSk = Math.round((Number(a.skills || 0) / tot) * 100);
            const pMcp = Math.round((Number(a.mcp || 0) / tot) * 100);
            const tip = `${d.date} · Skills: ${a.skills || 0}, MCP: ${a.mcp || 0}, Subagents: ${a.agents || 0}, Modes: ${a.modes || 0}`;
            return `<div class="hm-cell" style="background:linear-gradient(90deg, #6366f1 ${pSk}%, #06b6d4 ${pSk}% ${pSk + pMcp}%, #a855f7 ${pSk + pMcp}%);opacity:${a.total ? 0.92 : 0.12};" data-tip="${esc(tip)}"></div>`;
          }).join("")}
          <span class="muted" style="font-size:10px;text-align:right;">Sk/MCP/Sub</span>
        </div>
      </div>
    ` : ""}
  `;
}

function renderSessionCurveSvg(steps) {
  if (!steps || !steps.length) return `<div class="muted">No turns recorded.</div>`;
  const w = 640, h = 110, pad = 16;
  const maxCtx = Math.max(1, ...steps.map(s => (s.input || 0) + (s.cache || 0)));
  const pts = steps.map((s, i) => {
    const x = steps.length === 1 ? w / 2 : pad + (i / (steps.length - 1)) * (w - pad * 2);
    const ctx = (s.input || 0) + (s.cache || 0);
    const y = h - pad - (ctx / maxCtx) * (h - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:110px;display:block;"><polyline fill="none" stroke="#06b6d4" stroke-width="2" points="${pts}"/></svg>`;
}

function renderAnalyticsTab(root) {
  const ana = ATLAS.analytics || {};
  const burn = ATLAS.tokenBurn || {};
  const voice = ATLAS.dictationAudit || {};
  const synth = ATLAS.telemetrySynthesis || { status: "idle" };
  const hosts = Array.from(new Set([...(ana.hosts || []).map(h => h.host), ...(burn.hostsAll || []).map(h => h.host)].filter(Boolean)));

  const header = `
    <div class="toolbar">
      <div class="chips">
        <button class="chip ${anaSubtab === 'overview' ? 'active' : ''}" data-ana-sub="overview">Overview</button>
        <button class="chip ${anaSubtab === 'sessions' ? 'active' : ''}" data-ana-sub="sessions">Sessions &amp; Curves</button>
        <button class="chip ${anaSubtab === 'voice' ? 'active' : ''}" data-ana-sub="voice">Input &amp; Voice ROI</button>
      </div>
      <div class="chips">
        ${[[1, "24h"], [7, "7d"], [14, "14d"], [30, "30d"], [0, "All"]].map(([d, lbl]) => `<button class="chip ${anaDays === d ? 'active' : ''}" data-days="${d}">${lbl}</button>`).join("")}
        <select class="sel" onchange="refreshAnalytics(anaDays, this.value, false);">
          <option value="all" ${anaHost === 'all' ? 'selected' : ''}>Host: All</option>
          ${hosts.map(h => `<option value="${esc(h)}" ${anaHost === h ? 'selected' : ''}>${esc(h)}</option>`).join("")}
        </select>
        <button class="btn-sec" onclick="refreshAnalytics(anaDays, anaHost, true)" ${syncBusy ? "disabled" : ""}>${syncBusy ? "Syncing..." : "⟳ Sync Peers"}</button>
        <button class="btn" onclick="runTelemetrySynthesis(false)" ${synthBusy || synth.status === "running" ? "disabled" : ""}>${synth.status === "running" ? "Synthesizing..." : "✦ Synthesize Insights"}</button>
      </div>
    </div>
  `;

  if (anaSubtab === "overview") {
    const topSk = (ana.topSkills || []).slice(0, 12);
    const topMcp = (ana.topMcpTools || []).slice(0, 12);
    const maxSk = Math.max(1, topSk[0]?.total || 1);
    const maxMcp = Math.max(1, topMcp[0]?.total || 1);
    const sRes = synth.result;

    root.innerHTML = header + renderTuftePulseStrip(ana, burn, voice) + `
      ${synth.status === "done" && sRes ? `
        <div class="card" style="margin-bottom:12px;border-color:rgba(99,102,241,0.5);">
          <div class="card-title"><span style="color:#c7d2fe;">✦ Gemini Telemetry Synthesis</span><span class="pill">${synth.cached ? "SHA-256 Cache" : esc(synth.model || "agy")}</span></div>
          <div style="font-weight:700;font-size:12.5px;margin-bottom:7px;">${esc(sRes.headline || "")}</div>
          <div class="insight-grid" style="margin-bottom:0;">
            ${(sRes.insights || []).map(ins => `
              <div class="insight-card ${ins.severity === 'high' ? 'warn' : 'info'}">
                <div style="font-weight:700;font-size:12px;">${esc(ins.title)}</div>
                <div class="muted" style="font-size:11px;margin:2px 0;">${esc(ins.evidence)}</div>
                <div style="font-size:11px;color:#34d399;">${esc(ins.prescription)}</div>
              </div>
            `).join("")}
          </div>
        </div>
      ` : ""}

      ${(() => {
        const cf = ATLAS.cacheForensics || {};
        const ha = ATLAS.harnessAdvisor || {};
        const causes = cf.byCause || [];
        const knees = cf.workspaceKnees || [];
        const heavy = ha.heavySessions || [];
        const fuel = ha.fuel || {};
        return `
          <div class="grid-2" style="margin-bottom:12px;">
            <div class="card">
              <div class="card-title">
                <span>🔬 Cache-Bust Forensics &amp; Empirical <code>/handoff</code> Knees</span>
                <span class="pill ${cf.totalBusts ? 'pill-route' : 'pill-use'}">${fmtNum(cf.totalBusts || 0)} busts (30d)</span>
              </div>
              <div class="muted" style="font-size:11.5px;margin-bottom:7px;">${esc(cf.headline || "Hydrating cache-bust autopsy...")}</div>
              ${causes.map(c => `
                <div class="bar-row">
                  <span style="font-size:11px;">${esc(c.label)}</span>
                  <div class="bar-track"><div style="width:${Math.max(4, Math.round(c.sharePct || 0))}%;background:${c.cause === 'ttl_idle_gap' ? '#f59e0b' : (c.cause === 'prefix_mutation' ? '#fb7185' : '#6366f1')};height:100%;"></div></div>
                  <span class="tnum muted" style="font-size:11px;">${c.count} (${fmtTok(c.freshTokens)})</span>
                </div>
              `).join("")}
              ${knees.length ? `
                <div style="margin-top:8px;padding-top:7px;border-top:1px solid var(--border);font-size:11px;">
                  <div class="muted" style="font-weight:700;margin-bottom:4px;">Recommended Per-Workspace <code>/handoff</code> Thresholds</div>
                  ${knees.slice(0, 4).map(k => `<div style="display:flex;justify-content:space-between;gap:6px;padding:2px 0;"><span><strong>${esc(k.workspace)}</strong> <span class="muted">(${k.busts} busts)</span></span><span class="pill pill-use">/handoff @ ${esc(k.recommendedHandoffLabel)}</span></div>`).join("")}
                </div>
              ` : ""}
            </div>

            <div class="card">
              <div class="card-title">
                <span>🧭 Cross-Harness Fuel &amp; Routing Scorecard</span>
                <button class="btn-sec" onclick="runHarnessRoutingAudit(false)" ${synthBusy ? "disabled" : ""}>✦ Audit Routing</button>
              </div>
              <div class="chips" style="margin-bottom:8px;">
                ${fuel.claudeAvailable ? `<span class="pill ${fuel.claudeBicameralReady ? 'pill-use' : 'pill-route'}">Claude 5h: ${fuel.claude5hRemPct}% · 7d: ${fuel.claude7dRemPct}%</span>` : ""}
                ${fuel.colabBalanceCu ? `<span class="pill">Colab: ${fmtNum(Math.round(fuel.colabBalanceCu))} CU (${esc(fuel.colabRecommendedSlot || 'U1')})</span>` : ""}
                ${ha.bestCodeHarness ? `<span class="pill pill-use">Code: ${esc(ha.bestCodeHarness)}</span>` : ""}
              </div>
              ${heavy.length ? `
                <div class="muted" style="font-size:11px;font-weight:700;margin-bottom:4px;">Recent High-Retry / Single-Harness Sessions (14d)</div>
                ${heavy.slice(0, 4).map(s => `
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;padding:4px 0;border-top:1px solid var(--border);font-size:11px;">
                    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><strong>${esc(s.workspace)}</strong>: ${esc(s.title)}</span>
                    <span class="pill pill-route">${s.calls} calls · ${s.busts} busts</span>
                  </div>
                `).join("")}
              ` : `<div class="muted" style="font-size:11.5px;">No heavy single-harness retry anomalies in the last 14 days.</div>`}
            </div>
          </div>
        `;
      })()}

      <div class="grid-2">
        <div class="card">
          <div class="card-title"><span>Top Skills (Explicit / Auto-Routed / NL Auto)</span><span class="pill">${topSk.length}</span></div>
          ${topSk.map(s => {
            const pE = Math.round(((s.explicit || 0) / maxSk) * 100);
            const pR = Math.round(((s.autoRouted || 0) / maxSk) * 100);
            const pA = Math.round(((s.auto || 0) / maxSk) * 100);
            return `
              <div class="bar-row">
                <span class="mono" style="font-size:11.5px;">${esc(s.slash || "/" + s.name)}</span>
                <div class="bar-track"><div class="bar-seg-exp" style="width:${pE}%;"></div><div class="bar-seg-routed" style="width:${pR}%;"></div><div class="bar-seg-auto" style="width:${pA}%;"></div></div>
                <span class="tnum muted">${s.total}×</span>
              </div>
            `;
          }).join("")}
        </div>
        <div class="card">
          <div class="card-title"><span>Top MCP Tools</span><span class="pill">${topMcp.length}</span></div>
          ${topMcp.map(t => `
            <div class="bar-row">
              <span class="mono" style="font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(t.id)}</span>
              <div class="bar-track"><div class="bar-seg-mcp" style="width:${Math.max(3, Math.round((t.total / maxMcp) * 100))}%;"></div></div>
              <span class="tnum muted">${t.total}×</span>
            </div>
          `).join("")}
        </div>
      </div>
    `;
  } else if (anaSubtab === "sessions") {
    if (burn.isPulseStub) {
      root.innerHTML = header + `<div class="card"><div class="muted">Hydrating full Token Burn session trees &amp; model breakdowns...</div></div>`;
      ensureTabHydrated("analytics");
      return;
    }
    const wins = burn.windows || {};
    const models = burn.byModel || [];
    const trees = burn.topTrees || [];
    root.innerHTML = header + `
      <div class="win-strip">
        ${[["5h", 0, 5, "5h Window"], ["24h", 0, 24, "24h Window"], ["7d", 7, 0, "7 Days"], ["30d", 30, 0, "30 Days"], ["all", 0, 0, "Lifetime"]].map(([k, d, h, lbl]) => {
          const w = wins[k] || {};
          const act = tokDays === d && tokHours === h;
          return `<button class="win-card ${act ? 'active' : ''}" data-tok-win="${k}" data-tok-days="${d}" data-tok-hours="${h}"><div class="win-title"><span>${lbl}</span><span>${w.cacheHitPct || 0}%</span></div><div class="win-val">${fmtTok(w.total || 0)}</div><div class="win-sub">${fmtNum(w.calls || 0)} calls</div></button>`;
        }).join("")}
      </div>

      ${tokSessionDetail ? `
        <div class="session-drawer">
          <div class="card-title"><span>Sawtooth Context Curve: <strong>${esc(tokSessionDetail.title)}</strong></span><button class="btn-sec" onclick="tokSessionDetail=null;render();">Close</button></div>
          ${renderSessionCurveSvg(tokSessionDetail.steps || [])}
        </div>
      ` : ""}

      ${(() => {
        const cf = ATLAS.cacheForensics || {};
        const ha = ATLAS.harnessAdvisor || {};
        const causes = cf.byCause || [];
        const knees = cf.workspaceKnees || [];
        const heavy = ha.heavySessions || [];
        const fuel = ha.fuel || {};
        return `
          <div class="grid-2" style="margin-bottom:12px;">
            <div class="card">
              <div class="card-title">
                <span>🔬 Cache-Bust Forensics &amp; Empirical <code>/handoff</code> Knees</span>
                <span class="pill ${cf.totalBusts ? 'pill-route' : 'pill-use'}">${fmtNum(cf.totalBusts || 0)} busts (30d)</span>
              </div>
              <div class="muted" style="font-size:11.5px;margin-bottom:7px;">${esc(cf.headline || "Hydrating cache-bust autopsy...")}</div>
              ${causes.map(c => `
                <div class="bar-row">
                  <span style="font-size:11px;">${esc(c.label)}</span>
                  <div class="bar-track"><div style="width:${Math.max(4, Math.round(c.sharePct || 0))}%;background:${c.cause === 'ttl_idle_gap' ? '#f59e0b' : (c.cause === 'prefix_mutation' ? '#fb7185' : '#6366f1')};height:100%;"></div></div>
                  <span class="tnum muted" style="font-size:11px;">${c.count} (${fmtTok(c.freshTokens)})</span>
                </div>
              `).join("")}
              ${knees.length ? `
                <div style="margin-top:8px;padding-top:7px;border-top:1px solid var(--border);font-size:11px;">
                  <div class="muted" style="font-weight:700;margin-bottom:4px;">Recommended Per-Workspace <code>/handoff</code> Thresholds</div>
                  ${knees.slice(0, 4).map(k => `<div style="display:flex;justify-content:space-between;gap:6px;padding:2px 0;"><span><strong>${esc(k.workspace)}</strong> <span class="muted">(${k.busts} busts)</span></span><span class="pill pill-use">/handoff @ ${esc(k.recommendedHandoffLabel)}</span></div>`).join("")}
                </div>
              ` : ""}
            </div>

            <div class="card">
              <div class="card-title">
                <span>🧭 Cross-Harness Fuel &amp; Routing Scorecard</span>
                <button class="btn-sec" onclick="runHarnessRoutingAudit(false)" ${synthBusy ? "disabled" : ""}>✦ Audit Routing</button>
              </div>
              <div class="chips" style="margin-bottom:8px;">
                ${fuel.claudeAvailable ? `<span class="pill ${fuel.claudeBicameralReady ? 'pill-use' : 'pill-route'}">Claude 5h: ${fuel.claude5hRemPct}% · 7d: ${fuel.claude7dRemPct}%</span>` : ""}
                ${fuel.colabBalanceCu ? `<span class="pill">Colab: ${fmtNum(Math.round(fuel.colabBalanceCu))} CU (${esc(fuel.colabRecommendedSlot || 'U1')})</span>` : ""}
                ${ha.bestCodeHarness ? `<span class="pill pill-use">Code: ${esc(ha.bestCodeHarness)}</span>` : ""}
              </div>
              ${heavy.length ? `
                <div class="muted" style="font-size:11px;font-weight:700;margin-bottom:4px;">Recent High-Retry / Single-Harness Sessions (14d)</div>
                ${heavy.slice(0, 4).map(s => `
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;padding:4px 0;border-top:1px solid var(--border);font-size:11px;">
                    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><strong>${esc(s.workspace)}</strong>: ${esc(s.title)}</span>
                    <span class="pill pill-route">${s.calls} calls · ${s.busts} busts</span>
                  </div>
                `).join("")}
              ` : `<div class="muted" style="font-size:11.5px;">No heavy single-harness retry anomalies in the last 14 days.</div>`}
            </div>
          </div>
        `;
      })()}

      <div class="grid-2">
        <div class="card">
          <div class="card-title"><span>By Model (w/ Helium &amp; Neon Pricing Ref)</span></div>
          <div class="tbl-wrap"><table class="tb-table">
            <thead><tr><th>Model</th><th class="num">Total</th><th class="num">Cache %</th><th class="num">Calls</th><th class="num">Ref $</th></tr></thead>
            <tbody>
              ${models.slice(0, 10).map(m => `<tr><td><strong>${esc(m.label)}</strong></td><td class="num tnum">${fmtTok(m.total)}</td><td class="num tnum">${m.cacheHitPct}%</td><td class="num tnum">${fmtNum(m.calls)}</td><td class="num tnum muted">${fmtUsd(m.estUsd)}</td></tr>`).join("")}
            </tbody>
          </table></div>
        </div>
        <div class="card">
          <div class="card-title"><span>Top Session Trees (Click for Sawtooth Curve)</span></div>
          <div class="tbl-wrap"><table class="tb-table">
            <thead><tr><th>Session</th><th class="num">Total</th><th class="num">Calls</th><th class="num">Peak</th></tr></thead>
            <tbody>
              ${trees.slice(0, 12).map(tr => `<tr style="cursor:pointer;" data-tok-session="${esc(tr.cid)}"><td>${esc(tr.title.slice(0, 46))}</td><td class="num tnum">${fmtTok(tr.total)}</td><td class="num tnum">${tr.calls}</td><td class="num tnum muted">${fmtTok(tr.peakCtx)}</td></tr>`).join("")}
            </tbody>
          </table></div>
        </div>
      </div>
    `;
  } else {
    const dsum = voice.summary || {};
    const omniCnt = (ATLAS.omniStudio && ATLAS.omniStudio.counts) || {};
    root.innerHTML = header + `
      <div class="kpi-grid">
        <div class="kpi"><div class="kpi-label">Antigravity / Claude Voice</div><div class="kpi-val" style="color:#5ee7ff;">Alt_R / M275</div><div class="kpi-sub">Smart 350ms Hold-or-Tap Ctrl+M / Ctrl+D</div></div>
        <div class="kpi"><div class="kpi-label">Omni 3.8 Live</div><div class="kpi-val" style="color:#e879f9;">${omniCnt.rulesActive || 0} Rules</div><div class="kpi-sub">SUPER+ALT+D · ${omniCnt.glossaryTerms || 0} phonetic terms</div></div>
        <div class="kpi"><div class="kpi-label">Hex Dictation &amp; Annotate</div><div class="kpi-val" style="color:#34d399;">${dsum.healthScore ? `${dsum.healthScore}/100` : "Not scanned"}</div><div class="kpi-sub">${dsum.vocabCount || 0} vocab · F14 □ red-ink bundles</div></div>
      </div>
      <div class="card">
        <div class="card-title"><span>Tri-Modal Voice &amp; Input Routing Summary</span><div class="chips"><button class="btn-sec" data-jump-tab="hex">Open Hex Studio →</button><button class="btn-sec" data-jump-tab="input">Open Input &amp; Mouse →</button></div></div>
        <div class="muted" style="font-size:12px;">On Omarchy Linux, voice input cleanly splits across 3 specialized lanes: (1) Native <code>Ctrl+M</code> / <code>Ctrl+D</code> inside Antigravity &amp; Claude (auto-ducking Omni &amp; YouTube Music), (2) <strong>Omni 3.8 Live</strong> desktop vision/voice co-pilot, and (3) <strong>Hex STT + Hex Annotate</strong> system-wide dictation &amp; red-ink visual capture.</div>
      </div>
    `;
  }
}
