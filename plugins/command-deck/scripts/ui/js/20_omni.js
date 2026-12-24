// Sole Unified Omni Studio (M#11663) — Live Stream, 25-Session Quality & Friction, Rule Health, Glossary, Neon XHigh Auditor & omni-bench Drills

let omniSubtab = "stream";
let omniSessionId = "";
let omniFrictionOnly = false;
let omniBusy = false;
let omniTrainBusy = false;
let omniAuditModel = "gemini-4-neon-xhigh";
let omniTrainEffort = "xhigh";
let omniShowAddForm = false;
let omniShowPromptBlock = false;
let omniCorrDraft = null;
let omniAutoPoll = false;
let omniTargetHost = "local";
let omniRegBusy = false;
let omniRegResult = null;
let omniBenchBusy = false;
let omniScreenOpen = false;
let omniScreenLive = false;
let omniScreenBusy = false;
let omniScreenData = null;
let omniClickMode = "left";
let omniGlossaryQuery = "";
let omniShowGlossaryPrompt = false;
let omniShowAddGlossary = false;
let omniShowGuide = false;
let omniRuleAuditBusy = false;

setInterval(() => {
  if (currentTab !== "omni" || !ATLAS) return;
  const st = ATLAS.omniStudio || {};
  const runningAudit = st.auditJob && st.auditJob.status === "running";
  const runningBench = st.benchJob && st.benchJob.status === "running";
  const runningRuleAudit = st.ruleAuditJob && st.ruleAuditJob.status === "running";
  const runningClusterTrace = st.clusterTraceJob && st.clusterTraceJob.status === "running";
  if (omniAutoPoll || runningAudit || runningBench || runningRuleAudit || runningClusterTrace) {
    refreshOmniStudio(true);
  }
  if (omniScreenOpen && omniScreenLive) {
    captureOmniScreen(true);
  }
}, 2500);

async function setOmniTargetHost(host) {
  const nextH = host || "local";
  if (nextH === omniTargetHost) return;
  omniTargetHost = nextH;
  omniSessionId = "";
  omniRegResult = null;
  omniScreenData = null;
  omniScreenOpen = nextH !== "local";
  await refreshOmniStudio(false);
  if (omniScreenOpen) captureOmniScreen(true);
}

async function captureOmniScreen(silent) {
  if (omniScreenBusy) return;
  omniScreenBusy = true;
  if (!silent) render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "capture_screen", target_host: omniTargetHost, max_edge: 1200, quality: 66 }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.screen) omniScreenData = sc.screen;
    else if (!silent) showToast((sc && sc.error) || "Display capture failed");
  } catch (e) {
    if (!silent) showToast("Display capture error: " + String(e));
  } finally {
    omniScreenBusy = false;
    if (currentTab === "omni") render();
  }
}

async function onOmniScreenClick(ev) {
  const img = ev.currentTarget;
  if (!img || omniScreenBusy) return;
  const rect = img.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const nx = Math.max(0, Math.min(1000, Math.round(((ev.clientX - rect.left) / rect.width) * 1000)));
  const ny = Math.max(0, Math.min(1000, Math.round(((ev.clientY - rect.top) / rect.height) * 1000)));
  const args = { action: "interact_screen", target_host: omniTargetHost, x: nx, y: ny, refresh_screen: true };
  if (omniClickMode === "draw") {
    args.interact_op = "draw"; args.shape = "circle"; args.label = `Studio (${nx},${ny})`;
  } else {
    args.interact_op = "click"; args.button = omniClickMode === "right" ? "right" : "left"; args.double = omniClickMode === "double";
  }
  omniScreenBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: args });
    const sc = res && res.structuredContent;
    if (sc && sc.ok) {
      if (sc.screen) omniScreenData = sc.screen;
      showToast((sc.result && sc.result.summary) || `Sent ${args.interact_op} (${nx},${ny})`);
    } else showToast((sc && sc.error) || "Display interaction failed");
  } catch (e) { showToast("Display interaction error: " + String(e)); }
  finally { omniScreenBusy = false; render(); }
}

async function sendOmniScreenType(ev) {
  ev.preventDefault();
  const inp = document.getElementById("omniScreenTypeInput");
  const text = (inp && inp.value) || "";
  if (!text) return;
  omniScreenBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "interact_screen", target_host: omniTargetHost, interact_op: "type", text, refresh_screen: true }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.ok) {
      const cur = document.getElementById("omniScreenTypeInput"); // the page was redrawn meanwhile
      if (cur && cur.value === text) cur.value = "";
      if (sc.screen) omniScreenData = sc.screen;
      showToast((sc.result && sc.result.summary) || "Typed text on target display");
    } else showToast((sc && sc.error) || "Type failed");
  } catch (e) { showToast("Type error: " + String(e)); }
  finally { omniScreenBusy = false; render(); }
}

async function sendOmniScreenKey(combo) {
  if (!combo || omniScreenBusy) return;
  omniScreenBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "interact_screen", target_host: omniTargetHost, interact_op: "key", combos: [combo], refresh_screen: true }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.ok) {
      if (sc.screen) omniScreenData = sc.screen;
      showToast((sc.result && sc.result.summary) || `Sent key ${combo}`);
    } else showToast((sc && sc.error) || "Key send failed");
  } catch (e) { showToast("Key error: " + String(e)); }
  finally { omniScreenBusy = false; render(); }
}

async function refreshOmniStudio(silent) {
  if (omniBusy) return;
  omniBusy = true;
  if (!silent) render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "status", target_host: omniTargetHost, session_id: omniSessionId, friction_only: false, limit: 200 }
    });
    if (res && res.structuredContent && res.structuredContent.omniStudio && ATLAS) {
      ATLAS.omniStudio = res.structuredContent.omniStudio;
      if (!omniSessionId && ATLAS.omniStudio.selectedSessionId) omniSessionId = ATLAS.omniStudio.selectedSessionId;
      updateTopBadges();
    }
  } catch (e) {
    if (!silent) showToast("Omni Studio refresh failed: " + String(e));
  } finally {
    omniBusy = false;
    if (currentTab === "omni") render();
  }
}

async function runOmniControl(command) {
  if (!command) return;
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "control", target_host: omniTargetHost, command } });
    if (res && res.structuredContent && res.structuredContent.omniStudio && ATLAS) {
      ATLAS.omniStudio = res.structuredContent.omniStudio;
      updateTopBadges();
      showToast(`Omni control (${ATLAS.omniStudio.host || omniTargetHost}): ${command}`);
      render();
    } else if (res && res.structuredContent && res.structuredContent.error) showToast(res.structuredContent.error);
  } catch (e) { showToast("Omni control failed: " + String(e)); }
}

async function syncOmniNotesPeer() {
  if (omniBusy) return;
  omniBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "sync_peer" } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok) {
      if (sc.omniStudio && ATLAS) ATLAS.omniStudio = sc.omniStudio;
      showToast(`Privately synced OmniNotes -> ${sc.peer} over Tailscale.`);
    } else showToast((sc && sc.error) || "Peer sync failed.");
  } catch (e) { showToast("Peer sync error: " + String(e)); }
  finally { omniBusy = false; render(); }
}

async function updateOmniNoteStatus(noteId, status) {
  if (!noteId || !status) return;
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "update_note", target_host: omniTargetHost, note_id: noteId, status, session_id: omniSessionId }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) {
      ATLAS.omniStudio = sc.omniStudio;
      updateTopBadges();
      showToast(`OmniNote ${noteId} -> ${status}`);
      render();
    } else showToast((sc && sc.error) || "Update note failed.");
  } catch (e) { showToast("Update note failed: " + String(e)); }
}

async function submitOmniNoteForm(ev, fromCorrection) {
  ev.preventDefault();
  const prefix = fromCorrection ? "omniCorr" : "omniAdd";
  const kind = document.getElementById(prefix + "Kind")?.value || "rule";
  const area = document.getElementById(prefix + "Area")?.value || "general";
  const priority = document.getElementById(prefix + "Prio")?.value || "P1";
  const title = (document.getElementById(prefix + "Title")?.value || "").trim();
  const bad = (document.getElementById(prefix + "Bad")?.value || "").trim();
  const good = (document.getElementById(prefix + "Good")?.value || "").trim();
  if (!title && !good) { showToast("Enter a title or target behavior."); return; }
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: {
        action: "add_note", target_host: omniTargetHost, kind, area, priority,
        title: title || good.slice(0, 80), bad_behavior: bad, good_behavior: good || title,
        source: fromCorrection ? "command-correction" : "command-studio", session_id: omniSessionId
      }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) {
      ATLAS.omniStudio = sc.omniStudio;
      omniCorrDraft = null; omniShowAddForm = false;
      updateTopBadges();
      showToast(`Saved private OmniNote ${sc.saved.id} -> ~/.config/omni/notes.md`);
      render();
    } else showToast((sc && sc.error) || "Save note failed.");
  } catch (e) { showToast("Save note failed: " + String(e)); }
}

async function runOmniHeliumTrain(applyNow) {
  if (omniTrainBusy) return;
  omniTrainBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: {
        action: "train_helium", target_host: omniTargetHost, model: omniAuditModel,
        effort: omniTrainEffort, apply: Boolean(applyNow), async_job: true, session_id: omniSessionId
      }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; updateTopBadges(); }
    if (sc && sc.ok && (sc.started || sc.alreadyRunning)) {
      omniAutoPoll = true;
      showToast(sc.alreadyRunning ? "A Gemini Neon XHigh audit is already running." : `Started background ${omniAuditModel} audit.`);
    } else showToast((sc && sc.error) || "Failed to launch Neon XHigh audit.");
  } catch (e) { showToast("Audit launch error: " + String(e)); }
  finally { omniTrainBusy = false; render(); }
}

async function runOmniRuleBloatAudit() {
  if (omniRuleAuditBusy) return;
  omniRuleAuditBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "audit_rules_bloat", target_host: omniTargetHost }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.omniStudio && ATLAS) ATLAS.omniStudio = sc.omniStudio;
    showToast(sc && sc.ok ? "Gemini Rule Bloat & Conflict Auditor launched (single-flight $0)." : ((sc && sc.error) || "Rule audit failed"));
  } catch (e) { showToast("Rule audit error: " + String(e)); }
  finally { omniRuleAuditBusy = false; render(); }
}

let omniBenchArmed = { suite: "", until: 0 };
async function runOmniBenchSuite(suite) {
  if (omniBenchBusy) return;
  // confirm() does nothing in the sandboxed app frame, so ask for a second press instead.
  if (suite === "precision" || suite === "chaos") {
    if (omniBenchArmed.suite !== suite || Date.now() > omniBenchArmed.until) {
      omniBenchArmed = { suite, until: Date.now() + 6000 };
      showToast(`The ${suite} bench moves the mouse and windows on the selected computer. Press it again to start.`, 6000);
      return;
    }
    omniBenchArmed = { suite: "", until: 0 };
  }
  omniBenchBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "run_bench", suite, target_host: omniTargetHost }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.omniStudio && ATLAS) ATLAS.omniStudio = sc.omniStudio;
    if (sc && sc.regressions) omniRegResult = sc.regressions;
    showToast(sc && sc.ok ? `omni-bench (${suite}) ${sc.started ? "started in background" : "complete"}.` : ((sc && sc.error) || "Bench error"));
  } catch (e) { showToast("Bench error: " + String(e)); }
  finally { omniBenchBusy = false; render(); }
}

async function traceOmniClusterSource(tool, area, sample) {
  try {
    showToast(`Tracing root cause for ${tool || area} in ~/.local/bin/omni (read-only $0)...`);
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "trace_cluster", tool, area, sample }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.omniStudio && ATLAS) ATLAS.omniStudio = sc.omniStudio;
    showToast(sc && sc.ok ? "Cluster Root-Cause Diff & Test Synthesizer launched." : ((sc && sc.error) || "Trace failed"));
    render();
  } catch (e) { showToast("Trace error: " + String(e)); }
}

async function saveOmniDrillFromCluster(clusterKey, area, tool, sample) {
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_omni_studio",
      arguments: { action: "save_drill", title: `${area}:${tool}`, area, bad_behavior: sample, good_behavior: `Avoid repeating ${clusterKey}` }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.omniStudio && ATLAS) ATLAS.omniStudio = sc.omniStudio;
    showToast(sc && sc.ok ? `Saved Replay Drill: ${sc.drill?.id || clusterKey}` : ((sc && sc.error) || "Save drill failed"));
    render();
  } catch (e) { showToast("Save drill failed: " + String(e)); }
}

async function acceptOmniProposal(idx) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "accept_audit_proposal", target_host: omniTargetHost, proposal_index: Number(idx) } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; updateTopBadges(); showToast(`Accepted ${sc.saved.id}`); render(); }
    else showToast((sc && sc.error) || "Accept failed.");
  } catch (e) { showToast("Accept failed: " + String(e)); }
}

async function dismissOmniProposal(idx) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "dismiss_audit_proposal", target_host: omniTargetHost, proposal_index: Number(idx) } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; updateTopBadges(); showToast("Dismissed proposal."); render(); }
    else showToast((sc && sc.error) || "Dismiss failed.");
  } catch (e) { showToast("Dismiss failed: " + String(e)); }
}

async function clearOmniAuditReceipt() {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "clear_audit_job", target_host: omniTargetHost } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; render(); }
  } catch (e) { showToast("Clear receipt failed: " + String(e)); }
}

async function submitOmniGlossaryForm(ev) {
  ev.preventDefault();
  const term = (document.getElementById("omniGlTerm")?.value || "").trim();
  const aliases = (document.getElementById("omniGlAliases")?.value || "").trim();
  if (!term) { showToast("Enter a glossary term."); return; }
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "add_glossary", target_host: omniTargetHost, term, aliases } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; omniShowAddGlossary = false; updateTopBadges(); showToast(`Added "${sc.savedTerm}"`); render(); }
  } catch (e) { showToast("Glossary add error: " + String(e)); }
}

async function deleteOmniGlossaryTerm(term) {
  if (!term) return;
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "delete_glossary", target_host: omniTargetHost, term } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; updateTopBadges(); showToast(`Removed "${term}"`); render(); }
    else showToast((sc && sc.error) || `Could not remove "${term}".`);
  } catch (e) { showToast("Glossary delete error: " + String(e)); }
}

async function handleOmniQueue(queueId, accept) {
  if (!queueId) return;
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: accept ? "accept_queue" : "dismiss_queue", target_host: omniTargetHost, queue_id: queueId } });
    const sc = res && res.structuredContent;
    if (sc && sc.ok && sc.omniStudio && ATLAS) { ATLAS.omniStudio = sc.omniStudio; updateTopBadges(); showToast(accept ? `Accepted ${queueId}` : `Dismissed ${queueId}`); render(); }
    else showToast((sc && sc.error) || "Review Queue update failed.");
  } catch (e) { showToast("Review Queue error: " + String(e)); }
}

async function runOmniRegressions() {
  if (omniRegBusy) return;
  omniRegBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_omni_studio", arguments: { action: "run_regressions", target_host: omniTargetHost } });
    const sc = res && res.structuredContent;
    if (sc && sc.regressions) {
      omniRegResult = sc.regressions;
      showToast(`Omni regressions: ${Number(omniRegResult.passed)}/${Number(omniRegResult.total)} PASS (${Number(omniRegResult.duration_ms)} ms)`);
    } else showToast((sc && sc.error) || "Regression suite failed");
  } catch (e) { showToast("Regression suite error: " + String(e)); }
  finally { omniRegBusy = false; render(); }
}

function renderOmniNoteForm(prefix, defaults, fromCorrection) {
  const d = defaults || { kind: "rule", area: "general", priority: "P1", title: "", bad: "", good: "" };
  const areas = ["general", "browser", "canvas", "voice", "vision", "os", "hud", "delegation", "audio"];
  return `
    <div class="omni-corr-drawer">
      <div class="card-title" style="margin-bottom:6px;">
        <span style="color:#5ee7ff;">${fromCorrection ? "Train Omni From Transcript Turn" : "New Private OmniNote"}</span>
        <button class="btn-sec" onclick="${fromCorrection ? 'omniCorrDraft=null' : 'omniShowAddForm=false'};render();">Cancel</button>
      </div>
      <form data-scope="${esc(d.bad || "")}" onsubmit="submitOmniNoteForm(event, ${fromCorrection ? 'true' : 'false'})">
        <div class="form-grid" style="margin-bottom:8px;">
          <select id="${prefix}Kind" class="field">
            <option value="rule" ${d.kind === 'rule' ? 'selected' : ''}>Training Rule (Auto-Injected in Both Brains)</option>
            <option value="todo" ${d.kind === 'todo' ? 'selected' : ''}>Improvement To-Do</option>
            <option value="bug" ${d.kind === 'bug' ? 'selected' : ''}>Bug / Defect</option>
          </select>
          <select id="${prefix}Area" class="field">${areas.map(a => `<option value="${a}" ${d.area === a ? 'selected' : ''}>Area: ${a}</option>`).join("")}</select>
          <select id="${prefix}Prio" class="field">${["P0","P1","P2","P3"].map(p => `<option value="${p}" ${d.priority === p ? 'selected' : ''}>Priority: ${p}</option>`).join("")}</select>
        </div>
        <div style="display:grid;gap:7px;">
          <input id="${prefix}Title" class="field" placeholder="Short imperative title" value="${esc(d.title || '')}" />
          <input id="${prefix}Bad" class="field" placeholder="Observed / Avoid" value="${esc(d.bad || '')}" />
          <input id="${prefix}Good" class="field" placeholder="Always Do / Target Fix" value="${esc(d.good || '')}" />
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:9px;gap:8px;flex-wrap:wrap;">
          <span class="muted" style="font-size:11px;">Saved locally to <code>~/.config/omni/notes.json</code> (0600).</span>
          <button type="submit" class="btn">Save &amp; Train Omni</button>
        </div>
      </form>
    </div>
  `;
}

function renderOmniQualitySparkline(series) {
  if (!series || !series.length) return "";
  const w = 120, h = 22, pad = 2;
  const pts = series.map((s, i) => {
    const x = series.length === 1 ? w / 2 : pad + (i / (series.length - 1)) * (w - pad * 2);
    const y = h - pad - ((Math.max(0, Math.min(100, Number(s.quality || 0))) / 100) * (h - pad * 2));
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" style="vertical-align:middle;"><polyline fill="none" stroke="#5ee7ff" stroke-width="1.6" points="${pts}"/></svg>`;
}

function renderOmniStudioTab(root) {
  const st = (ATLAS && ATLAS.omniStudio) || {};
  if (st.isStub) {
    root.innerHTML = `<div class="card"><div class="muted">Hydrating Omni Studio telemetry...</div></div>`;
    ensureTabHydrated("omni");
    return;
  }
  const rt = st.runtime || {};
  const cnt = st.counts || {};
  const trStats = st.transcriptStats || {};
  const notes = st.notes || [];
  const sessions = st.sessions || [];
  const allEvents = st.events || [];
  const analytics = st.analytics || {};
  const ruleHealth = st.ruleHealth || {};
  const clusters = analytics.recurringClusters || [];
  const taxonomy = analytics.frictionTaxonomy || {};
  const handoff = analytics.brainHandoff || {};
  const drills = st.drills || [];
  const benchJob = st.benchJob || { status: "idle" };
  const ruleAuditJob = st.ruleAuditJob || { status: "idle" };
  const traceJob = st.clusterTraceJob || { status: "idle" };
  const q = (document.getElementById("q")?.value || "").trim().toLowerCase();

  const barCls = rt.externalVoicePaused ? "paused" : (rt.brainTier === "deep" ? "deep" : "");
  const dotCls = !rt.active ? "" : (rt.externalVoicePaused ? "paused" : (rt.brainTier === "deep" ? "deep" : "live"));
  const rules = notes.filter(n => n.kind === "rule");
  const tallyOpen = notes.filter(n => (n.kind === "todo" || n.kind === "bug") && n.status === "active");
  const tallyDone = notes.filter(n => n.status === "done");

  let events = omniFrictionOnly ? allEvents.filter(e => e.friction) : allEvents;
  if (q) events = events.filter(e => (String(e.tag || "") + " " + String(e.text || "")).toLowerCase().includes(q));

  let bodyHtml = "";
  if (omniSubtab === "stream") {
    const taxLabels = [
      ["tool_timeout_error", "Tool Err", "#fb7185"],
      ["capture_ws_stall", "Frame/WS Stall", "#f59e0b"],
      ["stt_barge_or_correction", "Barge-In / STT", "#a855f7"],
      ["spin_loop", "Spin-Loop", "#f43f5e"],
      ["pre_click_veto", "Mouse Veto", "#06b6d4"],
      ["repeat_rule_violation", "Rule Violation", "#fb923c"],
    ];
    bodyHtml = `
      ${analytics.sessionsAnalyzed ? `
        <div class="card" style="margin-bottom:10px;">
          <div class="card-title">
            <span>7-Bucket Friction Taxonomy (${analytics.sessionsAnalyzed} Sessions) · Quality Avg: <strong style="color:#5ee7ff;">${analytics.avgQualityScore ?? 100}/100</strong> ${renderOmniQualitySparkline(analytics.qualitySeries || [])}</span>
            <span class="pill">3.8 Live → Helium p50: ${handoff.p50Ms ? (handoff.p50Ms / 1000).toFixed(1) + "s" : "—"} · p90: ${handoff.p90Ms ? (handoff.p90Ms / 1000).toFixed(1) + "s" : "—"}</span>
          </div>
          <div class="chips">
            ${taxLabels.map(([k, lbl, col]) => `<span class="pill" style="border-color:${col}55;color:${Number(taxonomy[k] || 0) > 0 ? col : 'var(--muted)'};">${lbl}: ${taxonomy[k] || 0}</span>`).join("")}
          </div>
          ${clusters.length ? `
            <div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border);display:grid;gap:5px;">
              <div class="muted" style="font-size:11px;font-weight:700;text-transform:uppercase;">Top Recurring Friction Clusters</div>
              ${clusters.slice(0, 4).map(cl => `
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;font-size:11.5px;">
                  <span><span class="pill omni-badge-bug">${cl.count}× / ${cl.sessions} sess</span> <strong>${esc(cl.tool || cl.area)}</strong> — ${esc(cl.stem)}</span>
                  <div class="chips">
                    <button class="btn-sec" style="padding:2px 7px;font-size:10.5px;" onclick="traceOmniClusterSource(${jsArg(cl.tool || '')},${jsArg(cl.area || 'general')},${jsArg(cl.sample || cl.stem || '')})">🔍 Trace Source</button>
                    <button class="btn-sec" style="padding:2px 7px;font-size:10.5px;" data-omni-correct="${esc(cl.sample || cl.stem)}">+ Draft Rule</button>
                    <button class="btn-sec" style="padding:2px 7px;font-size:10.5px;" onclick="saveOmniDrillFromCluster(${jsArg(cl.key || '')},${jsArg(cl.area || 'general')},${jsArg(cl.tool || 'tool')},${jsArg(cl.sample || cl.stem || '')})">Save Drill</button>
                  </div>
                </div>
              `).join("")}
            </div>
          ` : ""}
          ${traceJob.status && traceJob.status !== "idle" ? `
            <div style="margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--bg);border:1px solid rgba(94,231,255,0.45);font-size:11.5px;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:4px;">
                <strong style="color:#5ee7ff;">🔍 Cluster Root-Cause Diff &amp; Test (${esc(traceJob.status)})</strong>
                ${traceJob.result && traceJob.result.fixInChatPrompt ? `<button class="btn" style="padding:2px 8px;font-size:11px;" data-prompt="${esc(traceJob.result.fixInChatPrompt)}">Fix in Chat</button>` : ""}
              </div>
              ${traceJob.status === "running" ? `<div class="muted">Tracing failing symbol in <code>~/.local/bin/omni</code> via read-only <code>agy_worker</code>...</div>`
                : traceJob.result ? `
                  <div><strong>${esc(traceJob.result.fileLine || "")}</strong> — ${esc(traceJob.result.rootCause || "")}</div>
                  ${traceJob.result.minimalDiff ? `<pre style="max-height:130px;margin-top:5px;">${esc(traceJob.result.minimalDiff)}</pre>` : ""}
                  ${traceJob.result.regressionTestSnippet ? `<details style="margin-top:4px;"><summary class="muted" style="cursor:pointer;">Suggested 1-check omni-bench regression test</summary><pre style="max-height:110px;">${esc(traceJob.result.regressionTestSnippet)}</pre></details>` : ""}
                ` : `<div class="muted">${esc(traceJob.error || "")}</div>`}
            </div>
          ` : ""}
        </div>
      ` : ""}

      <div class="toolbar">
        <div class="chips" style="align-items:center;">
          <select class="field" style="width:auto;padding:4px 8px;font-size:11.5px;" onchange="omniSessionId=this.value;refreshOmniStudio(false);">
            ${sessions.length ? sessions.map(s => `<option value="${esc(s.sessionId)}" ${s.sessionId === (st.selectedSessionId || omniSessionId) ? 'selected' : ''}>${esc(s.sessionId)} (${s.eventCount} ev · ${s.frictionCount} friction${s.qualityScore !== undefined ? ` · Q${s.qualityScore}` : ""})${s.isLatest ? ' ★ Latest' : ''}</option>`).join("") : `<option value="">No archived sessions yet</option>`}
          </select>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:11.5px;color:var(--muted);cursor:pointer;">
            <input type="checkbox" ${omniFrictionOnly ? 'checked' : ''} onchange="omniFrictionOnly=this.checked;render();" /> ⚠️ Friction Only (${trStats.frictionEvents || 0})
          </label>
        </div>
        <div class="chips">
          <button class="btn-sec" onclick="omniSubtab='train';render();">Audit w/ Neon XHigh →</button>
        </div>
      </div>

      ${omniCorrDraft ? renderOmniNoteForm("omniCorr", omniCorrDraft, true) : ""}

      <div class="card" style="padding:0;overflow:hidden;">
        ${events.length === 0
          ? `<div style="padding:14px;" class="muted">No transcript events match this filter. Start Omni (<code>SUPER+ALT+D</code>) to stream live turns.</div>`
          : events.slice().reverse().slice(0, 120).map(ev => {
              const tag = String(ev.tag || "");
              const txt = String(ev.text || "");
              const fric = Boolean(ev.friction);
              const tCls = fric ? "omni-tag-err" : (tag === "YOU" ? "omni-tag-you" : tag === "OMNI" ? "omni-tag-omni" : tag.startsWith("HELIUM") ? "omni-tag-helium" : tag === "NOTE" ? "omni-tag-note" : "omni-tag-tool");
              const spin = ev.meta && ev.meta.spin_loop ? ` <span class="pill omni-badge-bug">SPIN-LOOP</span>` : "";
              const msTag = ev.meta && ev.meta.ms ? ` <span class="pill">${Math.round(ev.meta.ms)}ms</span>` : "";
              const canCorr = fric || tag === "OMNI" || tag === "TOOL_RESULT" || tag === "HELIUM-DONE" || tag === "ERROR";
              return `
                <div class="omni-ev ${fric ? 'fric' : ''}">
                  <div class="omni-tag ${tCls}">${esc(ev.time || "")} ${esc(tag)}</div>
                  <div style="min-width:0;word-break:break-word;">${esc(txt.slice(0, 460))}${spin}${msTag}</div>
                  <div>${canCorr ? `<button class="btn-sec" style="padding:2px 7px;font-size:11px;" data-omni-correct="${esc('[' + tag + '] ' + txt.slice(0, 180))}">+ Correct</button>` : ""}</div>
                </div>
              `;
            }).join("")}
      </div>
    `;
  } else if (omniSubtab === "rules") {
    const filteredRules = q ? rules.filter(r => (r.title + " " + r.good_behavior + " " + r.bad_behavior + " " + r.area).toLowerCase().includes(q)) : rules;
    const tokUsed = Number(ruleHealth.activeTokens || 0);
    const tokCap = Number(ruleHealth.softTokenCap || 1200);
    const pct = Math.min(100, Math.round((tokUsed / Math.max(1, tokCap)) * 100));
    bodyHtml = `
      <div class="card" style="margin-bottom:10px;">
        <div class="card-title">
          <span>Prompt Rule Budget: <strong>~${tokUsed} / ${tokCap} tok</strong> · ${cnt.rulesActive || 0} / 24 active slots ${ruleHealth.evictedCount ? `<span class="pill pill-prune">${ruleHealth.evictedCount} EVICTED</span>` : ""}</span>
          <div class="chips">
            <button class="btn" onclick="omniShowAddForm=!omniShowAddForm;render();">${omniShowAddForm ? "Close Form" : "+ Add Rule"}</button>
            <button class="btn-sec" onclick="omniShowPromptBlock=!omniShowPromptBlock;render();">${omniShowPromptBlock ? "Hide Prompt" : "Inspect Prompt"}</button>
            <button class="btn-council" onclick="runOmniRuleBloatAudit()" ${omniRuleAuditBusy || ruleAuditJob.status === "running" ? "disabled" : ""}>${ruleAuditJob.status === "running" ? "Auditing Rules..." : "✦ Gemini Rule Bloat & Conflict Audit"}</button>
          </div>
        </div>
        <div class="bar-track" style="height:8px;"><div style="width:${pct}%;background:${pct > 85 ? 'var(--amber)' : '#5ee7ff'};height:100%;"></div></div>
        ${ruleAuditJob.status === "done" && ruleAuditJob.result ? `
          <div style="margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--bg);border:1px solid rgba(94,231,255,0.35);font-size:11.5px;">
            <strong>Gemini Rule Audit:</strong> ${esc(ruleAuditJob.result.summary || JSON.stringify(ruleAuditJob.result).slice(0, 300))}
          </div>
        ` : ""}
      </div>
      ${omniShowAddForm ? renderOmniNoteForm("omniAdd", { kind: "rule", area: "general", priority: "P1" }, false) : ""}
      ${omniShowPromptBlock ? `
        <div class="card" style="margin-bottom:12px;">
          <div class="card-title"><span style="color:#5ee7ff;">Verbatim Prompt Block Injected Into Both Brains</span><button class="btn-sec" onclick="copyText(${jsArg(st.promptBlock || '')}, this)">Copy</button></div>
          <div class="omni-prompt-box">${esc(st.promptBlock || "(No active training rules yet.)")}</div>
        </div>
      ` : ""}
      <div class="grid">
        ${filteredRules.length === 0 ? `<div class="card"><div class="muted">No training rules saved yet.</div></div>` :
          filteredRules.map(n => {
            const eff = n.effectivenessState || "untested";
            const effCls = eff === "effective" ? "pill-use" : (eff === "violated" ? "pill-prune" : (eff === "dormant" ? "pill-route" : ""));
            return `
              <div class="card">
                <div class="card-title">
                  <span style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
                    <span class="pill ${n.status === 'paused' ? '' : 'omni-badge-rule'}">${esc(n.id)} · ${esc(n.priority || 'P2')} · ${esc(n.area || 'general')}</span>
                    <strong>${esc(n.title)}</strong>
                  </span>
                  <div class="chips">
                    ${n.estTokens ? `<span class="pill">~${n.estTokens}t</span>` : ""}
                    <span class="pill ${effCls}">${esc(eff.toUpperCase())}</span>
                    ${n.evictedByCap ? `<span class="pill pill-prune">EVICTED (&gt;24)</span>` : ""}
                  </div>
                </div>
                ${n.bad_behavior ? `<div class="muted" style="font-size:11.5px;margin-bottom:3px;"><strong>Avoid:</strong> ${esc(n.bad_behavior)}</div>` : ""}
                <div style="font-size:12px;margin-bottom:6px;"><strong>Always:</strong> ${esc(n.good_behavior)}</div>
                <div class="btn-row">
                  <button class="btn-sec" data-omni-note-id="${esc(n.id)}" data-omni-note-status="${n.status === 'paused' ? 'active' : 'paused'}">${n.status === 'paused' ? 'Resume' : 'Pause'}</button>
                  <button class="btn-danger" data-omni-note-id="${esc(n.id)}" data-omni-note-status="delete">Delete</button>
                </div>
              </div>
            `;
          }).join("")}
      </div>
    `;
  } else if (omniSubtab === "tally") {
    const fOpen = q ? tallyOpen.filter(n => (n.title + " " + n.good_behavior + " " + n.bad_behavior + " " + n.area).toLowerCase().includes(q)) : tallyOpen;
    const fDone = q ? tallyDone.filter(n => (n.title + " " + n.resolution + " " + n.area).toLowerCase().includes(q)) : tallyDone;
    bodyHtml = `
      <div class="toolbar">
        <button class="btn" onclick="omniShowAddForm=!omniShowAddForm;render();">${omniShowAddForm ? "Close Form" : "+ Add To-Do / Bug"}</button>
        <span class="muted" style="font-size:11.5px;">Click <strong>Fix in Chat</strong> on any open item to have Antigravity implement &amp; verify it.</span>
      </div>
      ${omniShowAddForm ? renderOmniNoteForm("omniAdd", { kind: "todo", area: "general", priority: "P1" }, false) : ""}
      <div class="section-head"><h3>Open Improvement Tally <span class="pill">${fOpen.length}</span></h3></div>
      <div class="grid" style="margin-bottom:14px;">
        ${fOpen.length === 0 ? `<div class="card"><div class="muted">All logged Omni to-dos and bugs are resolved!</div></div>` :
          fOpen.map(n => {
            const fixPrompt = `Implement and verify Omni improvement ${n.id} [${n.priority}][${n.area}]: "${n.title}". Observed: ${n.bad_behavior || "n/a"}. Target fix: ${n.good_behavior}.`;
            return `
              <div class="card">
                <div class="card-title"><span class="pill ${n.kind === 'bug' ? 'omni-badge-bug' : 'omni-badge-todo'}">${esc(n.id)} · ${esc(n.priority || 'P2')} · ${esc(n.area || 'general')}</span><strong>${esc(n.title)}</strong></div>
                ${n.bad_behavior ? `<div class="muted" style="font-size:11.5px;margin-bottom:3px;"><strong>Observed:</strong> ${esc(n.bad_behavior)}</div>` : ""}
                <div style="font-size:12px;margin-bottom:6px;"><strong>Target:</strong> ${esc(n.good_behavior)}</div>
                <div class="btn-row">
                  <button class="btn" data-prompt="${esc(fixPrompt)}">Fix in Chat</button>
                  <button class="btn-sec" data-omni-note-id="${esc(n.id)}" data-omni-note-status="done">✓ Mark Done</button>
                  <button class="btn-danger" data-omni-note-id="${esc(n.id)}" data-omni-note-status="delete">Delete</button>
                </div>
              </div>
            `;
          }).join("")}
      </div>
      <div class="section-head"><h3>Resolved Fixes <span class="pill omni-badge-done">${fDone.length}</span></h3></div>
      <div class="grid">
        ${fDone.map(n => `
          <div class="card" style="opacity:0.86;">
            <div class="card-title"><span class="pill omni-badge-done">✓ ${esc(n.id)}</span><strong>${esc(n.title)}</strong><button class="btn-sec" data-omni-note-id="${esc(n.id)}" data-omni-note-status="active">Reopen</button></div>
            ${n.resolution ? `<div class="muted" style="font-size:11.5px;color:#34d399;">${esc(n.resolution)}</div>` : ""}
          </div>
        `).join("")}
      </div>
    `;
  } else if (omniSubtab === "glossary") {
    const gl = st.glossary || { activeCount: 0, totalCount: 0, maxTerms: 60, entries: [], promptBlock: "" };
    const gq = (omniGlossaryQuery || q || "").trim().toLowerCase();
    const entries = (gl.entries || []).filter(e => !gq || (e.term + " " + (e.aliases || []).join(" ") + " " + (e.source || "")).toLowerCase().includes(gq));
    bodyHtml = `
      <div class="card" style="margin-bottom:12px;border-color:rgba(94,231,255,0.42);">
        <div class="card-title">
          <span style="color:#5ee7ff;">Phonetic Vocabulary Glossary (${gl.activeCount || 0} active / ${gl.totalCount || 0} total)</span>
          <div class="chips">
            <button class="btn-sec" data-jump-tab="hex">↔ Open Hex Studio</button>
            <button class="btn" onclick="omniShowAddGlossary=!omniShowAddGlossary;render();">${omniShowAddGlossary ? "Close Form" : "+ Add Custom Term"}</button>
            <button class="btn-sec" onclick="omniShowGlossaryPrompt=!omniShowGlossaryPrompt;render();">${omniShowGlossaryPrompt ? "Hide Prompt Block" : "Inspect Injected Block"}</button>
          </div>
        </div>
        <div class="muted" style="font-size:12px;margin-bottom:9px;">Frequency-ranked phonetic terms boosted into <strong>Gemini 3.8 Live</strong> from <code>glossary.txt</code> + live Hex vocabulary + <code>seed.json</code>.</div>
        <input id="omniGlossaryFilter" class="field" placeholder="Filter glossary terms, aliases, or source..." value="${esc(omniGlossaryQuery)}" oninput="omniGlossaryQuery=this.value;render();" />
      </div>
      ${omniShowAddGlossary ? `
        <div class="omni-corr-drawer">
          <form onsubmit="submitOmniGlossaryForm(event)" style="display:grid;gap:8px;">
            <div class="form-grid" style="margin-top:0;">
              <input id="omniGlTerm" class="field" placeholder="Canonical spelling (e.g. OmniNotes)" />
              <input id="omniGlAliases" class="field" placeholder="Sound-alike aliases (comma-separated)" />
            </div>
            <div style="display:flex;justify-content:flex-end;gap:8px;"><button type="button" class="btn-sec" onclick="omniShowAddGlossary=false;render();">Cancel</button><button type="submit" class="btn">Save Term</button></div>
          </form>
        </div>
      ` : ""}
      ${omniShowGlossaryPrompt ? `<div class="card" style="margin-bottom:12px;"><div class="omni-prompt-box">${esc(gl.promptBlock || "")}</div></div>` : ""}
      <div class="card" style="padding:0;overflow:hidden;">
        <div class="tbl-wrap"><table class="tb-table">
          <thead><tr><th>#</th><th>Canonical Term</th><th>Sound-Alike Aliases</th><th>Source</th><th>Live Boost</th><th></th></tr></thead>
          <tbody>
            ${entries.map(e => `
              <tr>
                <td class="muted tnum">${e.rank}</td>
                <td><strong>${esc(e.term)}</strong></td>
                <td class="muted">${(e.aliases && e.aliases.length) ? esc(e.aliases.join(", ")) : '<span style="opacity:0.55;">(exact)</span>'}</td>
                <td><span class="pill">${esc(e.source || 'local')}</span></td>
                <td>${e.active ? '<span class="pill omni-badge-done">ACTIVE (Top 60)</span>' : '<span class="pill">Overflow</span>'}</td>
                <td>${e.removable ? `<button class="btn-danger" style="padding:2px 7px;font-size:11px;" data-omni-del-glossary="${esc(e.term)}">Remove</button>` : ""}</td>
              </tr>
            `).join("")}
          </tbody>
        </table></div>
      </div>
    `;
  } else if (omniSubtab === "train") {
    const queueItems = st.reviewQueue || [];
    const job = st.auditJob || { status: "idle" };
    const auditRunning = job.status === "running";
    const jobProposals = Array.isArray(job.proposals) ? job.proposals : [];
    const jobApplied = Array.isArray(job.applied) ? job.applied : [];
    const usage = job.usage || {};
    bodyHtml = `
      <div class="card" style="margin-bottom:12px;border-color:rgba(232,121,249,0.55);">
        <div class="card-title">
          <span style="color:#e879f9;">Principal Epistemic Auditor &amp; omni-bench Suite (Gemini Neon XHigh via agy · $0 Cloud Compute)</span>
          <span class="pill">${st.agyAvailable ? "agy ready" : "agy missing"}</span>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;">
          <select class="field" style="width:auto;padding:5px 8px;font-size:12px;" onchange="omniSessionId=this.value;refreshOmniStudio(false);">
            ${sessions.map(s => `<option value="${esc(s.sessionId)}" ${s.sessionId === (st.selectedSessionId || omniSessionId) ? 'selected' : ''}>${esc(s.sessionId)} (${s.eventCount} ev · ${s.frictionCount} friction)${s.isLatest ? ' ★' : ''}</option>`).join("")}
          </select>
          <select class="field" style="width:auto;padding:5px 8px;font-size:12px;" onchange="omniAuditModel=this.value;omniTrainEffort=this.value.includes('xhigh')?'xhigh':'high';">
            <option value="gemini-4-neon-xhigh" ${omniAuditModel === 'gemini-4-neon-xhigh' ? 'selected' : ''}>Auditor: Gemini Neon (XHigh · Default)</option>
            <option value="gemini-4-neon-high" ${omniAuditModel === 'gemini-4-neon-high' ? 'selected' : ''}>Auditor: Gemini Neon (High)</option>
            <option value="gemini-helium-xhigh" ${omniAuditModel === 'gemini-helium-xhigh' ? 'selected' : ''}>Auditor: Gemini Helium (XHigh)</option>
            <option value="gemini-helium-high" ${omniAuditModel === 'gemini-helium-high' ? 'selected' : ''}>Auditor: Gemini Helium (High · Fast)</option>
          </select>
          <button class="btn" onclick="runOmniHeliumTrain(false)" ${(omniTrainBusy || auditRunning) ? "disabled" : ""}>${auditRunning ? `Auditing (${Math.round(job.elapsed_s || 0)}s)…` : "Audit w/ Neon XHigh (Preview)"}</button>
          <button class="btn-council" onclick="runOmniHeliumTrain(true)" ${(omniTrainBusy || auditRunning) ? "disabled" : ""}>${auditRunning ? "Audit Running…" : "Audit & Apply All"}</button>
          <button class="btn-sec" onclick="runOmniRegressions()" ${omniRegBusy ? "disabled" : ""}>${omniRegBusy ? "Running 11 Checks..." : "▶ Run Regression Suite"}</button>
          <button class="btn-sec" onclick="runOmniBenchSuite('precision')" ${omniBenchBusy ? "disabled" : ""}>🎯 Bench: Precision</button>
          <button class="btn-sec" onclick="runOmniBenchSuite('chaos')" ${omniBenchBusy ? "disabled" : ""}>🐒 Bench: Chaos</button>
        </div>
      </div>

      ${benchJob.status && benchJob.status !== "idle" ? `
        <div class="card" style="margin-bottom:10px;border-color:rgba(94,231,255,0.45);">
          <div class="card-title"><span>omni-bench (${esc(benchJob.suite || 'suite')}) · ${esc(benchJob.status)}</span><span class="pill">${benchJob.duration_s ? benchJob.duration_s + "s" : ""}</span></div>
          <div class="muted" style="font-size:11.5px;">${esc(benchJob.summary || benchJob.error || "Running async benchmark...")}</div>
        </div>
      ` : ""}

      ${auditRunning ? `
        <div class="audit-live-card">
          <span style="display:inline-flex;align-items:center;gap:8px;color:#f5d0fe;font-weight:700;font-size:12.5px;">
            <span class="audit-pulse"></span>
            Auditing <code>${esc(job.session_id || 'latest')}</code> (${Number(job.elapsed_s || 0).toFixed(0)}s elapsed)
          </span>
        </div>
      ` : ""}

      ${(job.status === "done" || job.status === "error") ? `
        <div class="card" style="margin-bottom:12px;border-color:${job.status === 'done' ? 'rgba(52,211,153,0.5)' : 'rgba(251,113,133,0.55)'};">
          <div class="card-title">
            <span style="color:${job.status === 'done' ? '#34d399' : '#fb7185'};">${job.status === 'done' ? '✓ Last Neon XHigh Audit Receipt' : '✕ Last Audit Error'} · ${esc(job.model_label || job.model || 'Gemini Neon (XHigh)')}</span>
            <button class="btn-sec" style="padding:2px 7px;font-size:11px;" onclick="clearOmniAuditReceipt()">Dismiss</button>
          </div>
          <div class="muted" style="font-size:11.5px;margin-bottom:6px;">Finished ${esc(job.finished_at || '')} · ${job.events_audited || 0} ev · ${Number(job.duration_s || 0).toFixed(1)}s${usage.total_tokens ? ` · ${fmtNum(usage.total_tokens)} tok` : ""}</div>
          ${job.error ? `<div style="color:#fb7185;font-size:12px;">${esc(job.error)}</div>` : ""}
          ${jobApplied.length ? `<div class="muted" style="color:#34d399;">Saved ${jobApplied.length} note(s).</div>` : ""}
        </div>
      ` : ""}

      ${omniRegResult ? `
        <div class="card" style="margin-bottom:12px;border-color:${omniRegResult.ok ? 'rgba(52,211,153,0.45)' : 'rgba(251,113,133,0.45)'};">
          <div class="card-title">
            <span style="color:${omniRegResult.ok ? '#34d399' : '#fb7185'};">Deterministic Regression Suite · ${Number(omniRegResult.passed)}/${Number(omniRegResult.total)} PASS (${Number(omniRegResult.duration_ms)} ms)</span>
            <button class="btn-sec" onclick="omniRegResult=null;render();">Hide</button>
          </div>
          ${(omniRegResult.checks || []).map(c => `<div style="display:flex;justify-content:space-between;font-size:11.5px;padding:3px 0;border-top:1px solid var(--border);"><span><strong style="color:${c.passed ? '#34d399' : '#fb7185'};">${c.passed ? 'PASS' : 'FAIL'}</strong> <code>${esc(c.id)}</code> ${esc(c.name)}</span><span class="muted">${esc(c.detail || '')} (${Number(c.ms)}ms)</span></div>`).join("")}
        </div>
      ` : ""}

      ${queueItems.length ? `
        <div class="section-head"><h3>Morning Review Queue <span class="pill omni-badge-rule">${queueItems.length}</span></h3></div>
        <div class="grid" style="margin-bottom:12px;">
          ${queueItems.map(qItem => `
            <div class="card" style="border-color:rgba(251,191,36,0.45);">
              <div class="card-title"><span class="pill omni-badge-rule">${esc(qItem.id || 'Q')}</span><strong>${esc(qItem.title)}</strong></div>
              <div style="font-size:12px;margin-bottom:8px;">${esc(qItem.good_behavior)}</div>
              <div class="btn-row"><button class="btn" data-omni-accept-q="${esc(qItem.id || '')}">✓ Accept</button><button class="btn-sec" data-omni-dismiss-q="${esc(qItem.id || '')}">Dismiss</button></div>
            </div>
          `).join("")}
        </div>
      ` : ""}

      ${jobProposals.length ? `
        <div class="section-head"><h3>Neon XHigh Audit Proposals <span class="pill omni-badge-rule">${jobProposals.length}</span></h3></div>
        <div class="grid" style="margin-bottom:12px;">
          ${jobProposals.map((p, idx) => `
            <div class="card" style="border-color:rgba(94,231,255,0.4);">
              <div class="card-title"><span class="pill omni-badge-rule">${esc(p.kind)} · ${esc(p.priority || 'P2')}</span><strong>${esc(p.title)}</strong></div>
              <div style="font-size:12px;margin-bottom:8px;">${esc(p.good_behavior)}</div>
              <div class="btn-row"><button class="btn" data-omni-accept-prop="${idx}">✓ Accept</button><button class="btn-sec" data-omni-dismiss-prop="${idx}">Dismiss</button></div>
            </div>
          `).join("")}
        </div>
      ` : ""}

      ${drills.length ? `
        <div class="section-head"><h3>Saved Transcript Replay Drills <span class="pill">${drills.length}</span></h3></div>
        <div class="grid">
          ${drills.map(d => `
            <div class="card">
              <div class="card-title"><span class="pill omni-badge-todo">${esc(d.id)} · ${esc(d.area || 'general')}</span><strong>${esc(d.title)}</strong></div>
              <div class="muted" style="font-size:11.5px;">${esc(d.bad_behavior || d.good_behavior || '')}</div>
            </div>
          `).join("")}
        </div>
      ` : ""}
    `;
  }

  const fleet = st.fleet || { localHost: st.localHost || st.host || "local", peers: [] };
  const activeHostLabel = st.host || fleet.localHost || "local";
  const auditJob = st.auditJob || { status: "idle" };
  const auditBadgeCount = (Array.isArray(auditJob.proposals) ? auditJob.proposals.length : 0) + (cnt.reviewQueue || 0);

  root.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:9px;">
      <div class="chips" style="align-items:center;">
        <span class="muted" style="font-size:11px;font-weight:700;text-transform:uppercase;">Host:</span>
        <button class="chip ${omniTargetHost === 'local' ? 'active' : ''}" onclick="setOmniTargetHost('local')">● This Host (${esc(fleet.localHost || activeHostLabel)})</button>
        ${(fleet.peers || []).map(p => `<button class="chip ${omniTargetHost === p.name ? 'active' : ''}" onclick="setOmniTargetHost(${jsArg(p.name)})"><span style="color:${p.online ? '#34d399' : '#94a3b8'};">●</span> ${esc(p.name)}</button>`).join("")}
      </div>
      <div class="chips">
        <button class="toggle-pill ${omniScreenOpen ? 'toggle-on' : 'toggle-off'}" onclick="omniScreenOpen=!omniScreenOpen;render();if(omniScreenOpen && !omniScreenData) captureOmniScreen(false);">${omniScreenOpen ? "📺 Display: OPEN" : "📺 View & Control Display"}</button>
      </div>
    </div>

    ${omniScreenOpen ? `
      <div class="card" style="margin-bottom:12px;border-color:rgba(94,231,255,0.45);">
        <div class="card-title">
          <span style="color:#5ee7ff;">📺 Live Display — <strong>${esc(activeHostLabel)}</strong></span>
          <div class="chips">
            <select class="field" style="width:auto;padding:3px 7px;font-size:11px;" onchange="omniClickMode=this.value;">
              <option value="left" ${omniClickMode === 'left' ? 'selected' : ''}>Left</option>
              <option value="double" ${omniClickMode === 'double' ? 'selected' : ''}>Double</option>
              <option value="right" ${omniClickMode === 'right' ? 'selected' : ''}>Right</option>
              <option value="draw" ${omniClickMode === 'draw' ? 'selected' : ''}>Draw Ring</option>
            </select>
            <button class="toggle-pill ${omniScreenLive ? 'toggle-on' : 'toggle-off'}" onclick="omniScreenLive=!omniScreenLive;render();if(omniScreenLive) captureOmniScreen(true);">${omniScreenLive ? "Live: ON" : "Live: OFF"}</button>
            <button class="btn-sec" onclick="captureOmniScreen(false)" ${omniScreenBusy ? "disabled" : ""}>Capture</button>
          </div>
        </div>
        ${omniScreenData && omniScreenData.dataUrl ? `
          <div style="border-radius:8px;overflow:hidden;border:1px solid var(--border);background:#07090f;margin-bottom:8px;">
            <img src="${esc(omniScreenData.dataUrl)}" onclick="onOmniScreenClick(event)" style="width:100%;max-height:420px;object-fit:contain;display:block;cursor:crosshair;" />
          </div>
        ` : `<div class="muted" style="padding:10px 0;">Click <strong>Capture</strong> to stream ${esc(activeHostLabel)}'s live Wayland display.</div>`}
        <form onsubmit="sendOmniScreenType(event)" style="display:flex;gap:6px;flex-wrap:wrap;">
          <input id="omniScreenTypeInput" class="field" style="flex:1;min-width:160px;padding:5px 8px;" placeholder="Type text into ${esc(activeHostLabel)}..." />
          <button type="submit" class="btn">Send</button>
          <button type="button" class="btn-sec" onclick="sendOmniScreenKey('Return')">Enter</button>
          <button type="button" class="btn-sec" onclick="sendOmniScreenKey('Escape')">Esc</button>
        </form>
      </div>
    ` : ""}

    <div class="omni-live-bar ${barCls}">
      <div style="display:flex;align-items:center;gap:9px;flex-wrap:wrap;">
        <span class="omni-dot ${dotCls}"></span>
        <strong>${rt.active ? `Omni LIVE · ${esc(rt.activeBrain || '3.8 Live')}` : "Omni Idle"} (${esc(activeHostLabel)})</strong>
        <span class="omni-privacy-pill">🔒 Private Local-Only Notes</span>
      </div>
      <div class="chips">
        ${rt.active
          ? `<button class="btn-danger" data-omni-ctrl="stop">Stop</button><button class="btn-sec" data-omni-ctrl="mute">${rt.muted ? "Unmute" : "Mute"}</button><button class="btn-sec" data-omni-ctrl="clear-canvas">Clear Canvas</button>`
          : `<button class="btn" data-omni-ctrl="live">▶ Start Live</button><button class="btn-sec" data-omni-ctrl="sandbox">Sandbox</button>`}
        <button class="toggle-pill ${omniAutoPoll ? 'toggle-on' : 'toggle-off'}" onclick="omniAutoPoll=!omniAutoPoll;render();">${omniAutoPoll ? "Stream: ON" : "Stream: PAUSED"}</button>
        <button class="btn-sec" onclick="refreshOmniStudio(false)" ${omniBusy ? "disabled" : ""}>Refresh</button>
        <button class="btn-sec" onclick="syncOmniNotesPeer()" ${omniBusy ? "disabled" : ""}>Sync ↔ Peer</button>
      </div>
    </div>

    <div class="chips" style="margin-bottom:10px;">
      <button class="chip ${omniSubtab === 'stream' ? 'active' : ''}" data-omni-sub="stream">Telemetry &amp; Transcript (${allEvents.length})</button>
      <button class="chip ${omniSubtab === 'rules' ? 'active' : ''}" data-omni-sub="rules">Training Rules (${cnt.rulesActive || 0})</button>
      <button class="chip ${omniSubtab === 'tally' ? 'active' : ''}" data-omni-sub="tally">Improvement Tally (${cnt.openTotal || 0})</button>
      <button class="chip ${omniSubtab === 'glossary' ? 'active' : ''}" data-omni-sub="glossary">Glossary (${cnt.glossaryTerms || 0})</button>
      <button class="chip ${omniSubtab === 'train' ? 'active' : ''}" data-omni-sub="train">Audit, Drills &amp; Bench${auditBadgeCount ? ` (${auditBadgeCount})` : ""}</button>
    </div>

    ${bodyHtml}
  `;
}
