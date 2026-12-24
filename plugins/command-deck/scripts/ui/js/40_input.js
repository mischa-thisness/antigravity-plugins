// Input & Mouse Studio:
//   - App Focus Pill Bar with real Freedesktop app icons
//   - Dual Interactive Hardware SVGs (Keychron M7 8K + Q12 HE Macro Row & Sonos Knob)
//   - 7-Profile Per-App Mouse Matrix (<2ms Lua hot-reload) with destructive override warnings
//   - Opt-In 30m Mouse-Miss Practice Lease & Opportunities Strip
//   - Spacious Collapsible App-Centric Shortcut Accordions
//   - 60-Second Interactive Mouse + Keyboard SM-2 Quiz Modal
//   - Subscription-Only Gemini Input Ergonomics Coach

let scSlotPopover = null; // { profile, slot, binding }
let scQuizState = null;   // { active, cards, idx, startedAt, results, done }
let scCoachBusy = false;

async function refreshShortcutsAtlas() {
  if (scBusy) return;
  scBusy = true; render();
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "summary" } });
    if (res && res.structuredContent && res.structuredContent.shortcutsAtlas && ATLAS) {
      ATLAS.shortcutsAtlas = res.structuredContent.shortcutsAtlas;
      if (res.structuredContent.icons) Object.assign(ATLAS.icons || (ATLAS.icons = {}), res.structuredContent.icons);
      updateTopBadges();
    }
  } catch (e) { showToast("Shortcuts refresh failed: " + String(e)); }
  finally { scBusy = false; render(); }
}

async function toggleShortcutPin(id) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "toggle_pin", shortcut_id: id } });
    if (res && res.structuredContent && res.structuredContent.shortcutsAtlas && ATLAS) {
      ATLAS.shortcutsAtlas = res.structuredContent.shortcutsAtlas;
      render();
    }
  } catch (e) { showToast("Pin failed: " + String(e)); }
}

async function toggleShortcutMastered(id) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "toggle_mastered", shortcut_id: id } });
    if (res && res.structuredContent && res.structuredContent.shortcutsAtlas && ATLAS) {
      ATLAS.shortcutsAtlas = res.structuredContent.shortcutsAtlas;
      render();
    }
  } catch (e) { showToast("Mastered toggle failed: " + String(e)); }
}

async function deleteCustomShortcutItem(id) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "delete_custom", shortcut_id: id } });
    if (res && res.structuredContent && res.structuredContent.shortcutsAtlas && ATLAS) {
      ATLAS.shortcutsAtlas = res.structuredContent.shortcutsAtlas;
      render();
    }
  } catch (e) { showToast("Delete custom failed: " + String(e)); }
}

async function submitCustomShortcut(ev) {
  ev.preventDefault();
  const title = (document.getElementById("csTitle")?.value || "").trim();
  const keys = (document.getElementById("csKeys")?.value || "").trim();
  const description = (document.getElementById("csDesc")?.value || "").trim();
  if (!title || !keys) { showToast("Title and key chord required."); return; }
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "add_custom", title, keys, description } });
    if (res && res.structuredContent && res.structuredContent.shortcutsAtlas && ATLAS) {
      ATLAS.shortcutsAtlas = res.structuredContent.shortcutsAtlas;
      showAddCustomShortcut = false;
      render();
    }
  } catch (e) { showToast("Add custom failed: " + String(e)); }
}

function openMouseSlotPopover(profile, slotKey, curSpec) {
  scSlotPopover = {
    profile,
    slotKey,
    kind: (curSpec && curSpec.kind) || "native",
    mods: (curSpec && curSpec.mods) || "",
    key: (curSpec && curSpec.key) || "",
    preset: (curSpec && curSpec.preset) || "claude-quote",
    dispatcher: (curSpec && curSpec.dispatcher) || "workspace e-1",
    label: (curSpec && curSpec.label) || "",
  };
  render();
}

async function saveMouseSlotBinding(ev) {
  ev.preventDefault();
  if (!scSlotPopover) return;
  const kind = document.getElementById("mpKind")?.value || "native";
  const mods = (document.getElementById("mpMods")?.value || "").trim();
  const key = (document.getElementById("mpKey")?.value || "").trim();
  const preset = (document.getElementById("mpPreset")?.value || "").trim();
  const dispatcher = (document.getElementById("mpDisp")?.value || "").trim();
  const label = (document.getElementById("mpLabel")?.value || "").trim();
  const spec = { kind, label };
  if (kind === "key" || kind === "voice_toggle" || kind === "send_and_clear_voice") {
    spec.mods = mods; spec.key = key;
  } else if (kind === "preset_cmd") {
    spec.preset = preset;
  } else if (kind === "dispatcher") {
    spec.dispatcher = dispatcher;
  }
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_shortcuts",
      arguments: {
        action: "save_mouse_bind",
        app_profile: scSlotPopover.profile,
        slot_key: scSlotPopover.slotKey,
        action_spec: spec,
      }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.ok) {
      if (sc.shortcutsAtlas && ATLAS) ATLAS.shortcutsAtlas = sc.shortcutsAtlas;
      scSlotPopover = null;
      showToast(`Saved ${spec.label || spec.kind} & hot-reloaded Hyprland Lua (${sc.reloadMs || "<2"}ms).`);
      render();
    } else showToast((sc && sc.error) || "Mouse bind save failed");
  } catch (e) { showToast("Mouse bind error: " + String(e)); }
}

async function toggleHwAutoSwitch(nextVal) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "save_hw_profile", auto_switch: !!nextVal } });
    const sc = res && res.structuredContent;
    if (sc && sc.shortcutsAtlas && ATLAS) ATLAS.shortcutsAtlas = sc.shortcutsAtlas;
    showToast(nextVal ? "App-Aware Keychron M7 8K DPI/Polling auto-switch ENABLED (debounced >=1.5s)." : "App-Aware M7 8K auto-switch disabled.");
    render();
  } catch (e) { showToast("HW profile toggle failed: " + String(e)); }
}

async function applyHwProfileNow(profileKey) {
  try {
    const res = await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "apply_hw_profile", app_profile: profileKey, force: true } });
    const sc = res && res.structuredContent;
    showToast(sc && sc.ok ? `Applied M7 8K profile '${profileKey}' (${sc.applied?.dpi} DPI / ${sc.applied?.pollingRate} Hz).` : ((sc && sc.error) || "HW apply skipped/failed"));
  } catch (e) { showToast("HW apply error: " + String(e)); }
}

async function togglePracticeLease(enable, minutes) {
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_shortcuts",
      arguments: { action: enable ? "start_practice" : "stop_practice", minutes: Number(minutes || 30) }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.shortcutsAtlas && ATLAS) ATLAS.shortcutsAtlas = sc.shortcutsAtlas;
    showToast(enable ? `Started ${minutes || 30}m Mouse-Miss Practice Lease (0% overhead outside leases).` : "Stopped Mouse-Miss Practice Lease (mouse:272 observers disabled).");
    render();
  } catch (e) { showToast("Practice lease error: " + String(e)); }
}

async function runInputErgonomicsCoach(forceRefresh) {
  if (scCoachBusy) return;
  scCoachBusy = true; render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_shortcuts",
      arguments: { action: "start_ergonomics_coach", force: !!forceRefresh }
    });
    const sc = res && res.structuredContent;
    if (sc && sc.shortcutsAtlas && ATLAS) ATLAS.shortcutsAtlas = sc.shortcutsAtlas;
    showToast(sc && sc.ok ? "Gemini Input Ergonomics Coach dispatched (subscription-only $0)." : ((sc && sc.error) || "Coach error"));
  } catch (e) { showToast("Coach error: " + String(e)); }
  finally { scCoachBusy = false; render(); }
}

// 60-Second Mouse + Keyboard SM-2 Quiz
async function startSm2Quiz() {
  const sa = (ATLAS && ATLAS.shortcutsAtlas) || {};
  const due = (sa.sm2Due || []).slice(0, 8);
  const fallback = (sa.shortcuts || []).filter(s => s.pinned || s.essential).slice(0, 8);
  const cards = due.length ? due : fallback;
  if (!cards.length) { showToast("No shortcuts available for drill."); return; }
  scQuizState = { active: true, cards, idx: 0, cardStartedAt: Date.now(), results: [], done: false, lastFeedback: "" };
  try { await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "set_quiz_passthrough", enabled: true } }); } catch (_) {}
  render();
  setTimeout(() => { document.getElementById("quizCaptureArena")?.focus(); }, 40);
}

async function stopSm2Quiz() {
  scQuizState = null;
  try { await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "set_quiz_passthrough", enabled: false } }); } catch (_) {}
  render();
}

// Closing the pane mid-drill must also end key passthrough in the window manager.
window.addEventListener("pagehide", () => { if (scQuizState) stopSm2Quiz(); });

function normalizeCapturedChord(mods, token) {
  const parts = [];
  if (mods.meta) parts.push("SUPER");
  if (mods.ctrl) parts.push("CTRL");
  if (mods.alt) parts.push("ALT");
  if (mods.shift) parts.push("SHIFT");
  parts.push(token.toUpperCase());
  return parts.join(" + ");
}

const CHORD_NAMES = {
  "⌘": "SUPER", CMD: "SUPER", COMMAND: "SUPER", META: "SUPER", WIN: "SUPER", "⌃": "CTRL", CONTROL: "CTRL",
  "⌥": "ALT", OPT: "ALT", OPTION: "ALT", "⇧": "SHIFT", "←": "ARROWLEFT", "→": "ARROWRIGHT", "↑": "ARROWUP", "↓": "ARROWDOWN",
  LEFT: "ARROWLEFT", RIGHT: "ARROWRIGHT", UP: "ARROWUP", DOWN: "ARROWDOWN", RETURN: "ENTER", "↵": "ENTER", "⏎": "ENTER",
  ESC: "ESCAPE", DEL: "DELETE", PGUP: "PAGEUP", PGDN: "PAGEDOWN", SPACEBAR: "SPACE",
};
function chordKey(text) {
  const t = String(text || "").toUpperCase().replace(/([⌘⌃⌥⇧])\s*\+?\s*/g, "$1+").trim();
  const parts = t.split(/\s*\+\s*/).filter(Boolean).map(p => CHORD_NAMES[p] || p);
  if (/\+\s*\+$/.test(t) || t === "+") parts.push("+");
  // "?" already implies Shift, so Shift only counts next to letters, digits and named keys.
  const symbol = parts.some(p => p.length === 1 && !/[A-Z0-9]/.test(p));
  return Array.from(new Set(parts)).filter(p => !(symbol && p === "SHIFT")).sort().join("+");
}
// "Ctrl + P / F13", "Ctrl+K or Ctrl+J" and "△ Triangle (F13 (XF86Tools))" each accept any one of their chords.
function quizChordMatches(expected, captured) {
  const text = String(expected || "");
  const options = [text, ...text.split(/\s+(?:\/|or)\s+|,\s+/i), ...(/\(/.test(text) ? text.match(/\bF\d{1,2}\b|\bXF86\w+|\bmouse[:_]\w+/gi) || [] : [])];
  const want = new Set(options.map(chordKey).filter(Boolean));
  return captured.some(c => want.has(chordKey(c)));
}

async function gradeQuizAttempt(capturedLabel, altLabel) {
  if (!scQuizState || scQuizState.done || scQuizState.busy) return;
  const card = scQuizState.cards[scQuizState.idx];
  const reactionMs = Math.max(50, Date.now() - scQuizState.cardStartedAt);
  const matched = quizChordMatches(card.keys, [capturedLabel, altLabel]);
  const grade = matched ? (reactionMs < 1200 ? 5 : reactionMs < 2500 ? 4 : 3) : 1;
  scQuizState.results.push({ id: card.id, title: card.title, expected: card.keys, captured: capturedLabel, matched, reactionMs, grade });
  scQuizState.lastFeedback = matched ? `✓ ${capturedLabel} (${reactionMs}ms · q=${grade})` : `✕ Got ${capturedLabel} — expected ${card.keys}`;
  const quiz = scQuizState;
  quiz.busy = true; // a second key press while the grade is saved must not grade the same card again
  try {
    await rpcSend("tools/call", {
      name: "atlas_shortcuts",
      arguments: { action: "record_quiz_grade", shortcut_id: card.id, app_profile: card.appGroup || "global_default", grade, reaction_ms: reactionMs }
    });
  } catch (_) {}
  quiz.busy = false;
  if (scQuizState !== quiz) return; // drill ended meanwhile
  if (scQuizState.idx + 1 < scQuizState.cards.length) {
    scQuizState.idx++;
    scQuizState.cardStartedAt = Date.now();
  } else {
    scQuizState.done = true;
    try { await rpcSend("tools/call", { name: "atlas_shortcuts", arguments: { action: "set_quiz_passthrough", enabled: false } }); } catch (_) {}
  }
  render();
}

function onQuizKeyDown(ev) {
  if (!scQuizState || scQuizState.done) return;
  if (["Control", "Shift", "Alt", "Meta"].includes(ev.key)) return;
  if (ev.target !== ev.currentTarget) return; // the arena's own buttons keep Enter and Space
  const wanted = String(scQuizState.cards[scQuizState.idx].keys || "");
  if (ev.key === "Tab" && !/\btab\b/i.test(wanted)) return; // Tab still moves on, so the keyboard is never trapped
  ev.preventDefault(); ev.stopPropagation();
  const mods = { ctrl: ev.ctrlKey, shift: ev.shiftKey, alt: ev.altKey, meta: ev.metaKey };
  const token = ev.key === " " ? "SPACE" : ev.key;
  // The physical key too: Shift+1 arrives as "!" and Option+P on a Mac as "π".
  const code = (/^(?:Key|Digit)(\w)$/.exec(ev.code || "") || [])[1] || token;
  gradeQuizAttempt(normalizeCapturedChord(mods, token), normalizeCapturedChord(mods, code));
}

function onQuizMouseDown(ev) {
  if (!scQuizState || scQuizState.done) return;
  const map = { 1: "mouse:274", 3: "mouse:275", 4: "mouse:276" };
  const tok = map[ev.button];
  if (!tok) return;
  ev.preventDefault(); ev.stopPropagation();
  gradeQuizAttempt(normalizeCapturedChord({ ctrl: ev.ctrlKey, shift: ev.shiftKey, alt: ev.altKey, meta: ev.metaKey }, tok));
}

function renderM7MouseSvg(activeProfileKey, profileObj, modLayer, usageBySlot) {
  const bindings = (profileObj && profileObj.bindings) || {};
  const prefix = modLayer === "bare" ? "" : (modLayer.toUpperCase() + " + ");
  const slotInfo = (token, fallbackLbl) => {
    const fullKey = prefix + token;
    const spec = bindings[fullKey];
    const lbl = spec ? (spec.label || (spec.kind === "native" ? "Native" : `${spec.mods ? spec.mods + "+" : ""}${spec.key || spec.preset || spec.dispatcher || spec.kind}`)) : (modLayer === "bare" ? fallbackLbl : "+ Bind Chord");
    const bound = !!spec && spec.kind !== "native";
    const hits = Number((usageBySlot && usageBySlot[fullKey]) || 0);
    return { fullKey, spec, lbl, bound, hits };
  };

  const s274 = slotInfo("mouse:274", "Native Middle");
  const s275 = slotInfo("mouse:275", "Native Back");
  const s276 = slotInfo("mouse:276", "Native Fwd");
  const sLeft = slotInfo("mouse_left", "Native Tilt L");
  const sRight = slotInfo("mouse_right", "Native Tilt R");
  const sWup = slotInfo("mouse_up", modLayer === "bare" ? "Native Scroll" : "+ Wheel Up");
  const sWdn = slotInfo("mouse_down", modLayer === "bare" ? "Native Scroll" : "+ Wheel Down");
  const sAltR = { fullKey: "ALT + Alt_R", spec: profileObj && profileObj.voiceHoldTap, lbl: (profileObj && profileObj.voiceHoldTap && profileObj.voiceHoldTap.label) || "Smart Voice / Hex PTT", bound: true, hits: 0 };

  const node = (x, y, lx, ly, title, info, editable) => {
    const fill = info.bound ? "rgba(99,102,241,0.22)" : "rgba(15,23,42,0.75)";
    const stroke = info.bound ? "#818cf8" : "rgba(148,163,184,0.35)";
    const dash = info.bound ? "" : 'stroke-dasharray="3 2"';
    const click = editable ? `onclick="openMouseSlotPopover(${jsArg(activeProfileKey)},${jsArg(info.fullKey)},${jsArg(info.spec || { kind: "native" })})"` : "";
    return `
      <g class="hw-hotspot" ${click}>
        <line x1="${x}" y1="${y}" x2="${lx}" y2="${ly}" stroke="${stroke}" stroke-width="1.2"/>
        <circle cx="${x}" cy="${y}" r="4" fill="${info.bound ? '#5ee7ff' : '#94a3b8'}"/>
        <rect class="hw-node-pill" x="${lx < x ? lx - 148 : lx}" y="${ly - 15}" width="148" height="30" rx="6" fill="${fill}" stroke="${stroke}" ${dash}/>
        <text x="${lx < x ? lx - 141 : lx + 7}" y="${ly - 3}" fill="#94a3b8" font-size="9" font-weight="700">${esc(title)}${info.hits ? ` · ×${info.hits}` : ""}</text>
        <text x="${lx < x ? lx - 141 : lx + 7}" y="${ly + 10}" fill="#f1f5f9" font-size="10" font-weight="700">${esc(info.lbl.slice(0, 22))}</text>
      </g>
    `;
  };

  return `
    <svg viewBox="0 0 470 265" style="width:100%;height:auto;max-height:260px;display:block;">
      <!-- Keychron M7 8K sculpted ergonomic body -->
      <path d="M235 28 C196 28 178 58 175 106 C172 152 178 214 205 234 C222 246 248 246 265 234 C292 214 298 152 295 106 C292 58 274 28 235 28 Z" fill="#131926" stroke="rgba(148,163,184,0.45)" stroke-width="1.8"/>
      <line x1="235" y1="30" x2="235" y2="96" stroke="rgba(148,163,184,0.28)" stroke-width="1.2"/>
      <!-- Scroll Wheel -->
      <rect x="227" y="48" width="16" height="38" rx="7" fill="#1f2937" stroke="#6366f1" stroke-width="1.5"/>
      <!-- Thumb rest & side buttons -->
      <rect x="171" y="90" width="6" height="24" rx="2" fill="#38bdf8"/>
      <rect x="170" y="120" width="6" height="24" rx="2" fill="#818cf8"/>
      <rect x="171" y="152" width="7" height="20" rx="2" fill="#f59e0b"/>
      <text x="235" y="218" text-anchor="middle" fill="#64748b" font-size="10" font-weight="700">KEYCHRON M7 8K</text>
      ${node(173, 102, 152, 68, "FWD THUMB (276)", s276, true)}
      ${node(173, 132, 152, 128, "BACK THUMB (275)", s275, true)}
      ${node(174, 162, 152, 188, "LOWER VOICE (Alt_R)", sAltR, false)}
      ${node(235, 67, 316, 46, "MIDDLE CLICK (274)", s274, true)}
      ${node(243, 56, 316, 98, "WHEEL UP / TILT L", modLayer === "bare" ? sLeft : sWup, true)}
      ${node(243, 78, 316, 150, "WHEEL DN / TILT R", modLayer === "bare" ? sRight : sWdn, true)}
      <text x="316" y="206" fill="#94a3b8" font-size="9.5">Click any slot to rebind</text>
      <text x="316" y="220" fill="#34d399" font-size="9.5">Hot-reloads Lua in &lt;2ms</text>
    </svg>
  `;
}

function renderQ12MacroSvg(hw) {
  const kbd = (hw && hw.keyboard) || {};
  return `
    <svg viewBox="0 0 340 210" style="width:100%;height:auto;max-height:220px;display:block;">
      <rect x="10" y="12" width="320" height="186" rx="12" fill="#131926" stroke="rgba(148,163,184,0.35)" stroke-width="1.5"/>
      <text x="24" y="34" fill="#94a3b8" font-size="10" font-weight="700">KEYCHRON Q12 HE · TOP-LEFT MACRO ROW (${kbd.connected ? "VIA HID LIVE" : "MAPPED"})</text>
      <!-- Sonos Knob -->
      <circle cx="56" cy="96" r="28" fill="#1e293b" stroke="#a855f7" stroke-width="2"/>
      <circle cx="56" cy="96" r="18" fill="#0f172a" stroke="rgba(168,85,247,0.5)" stroke-width="1"/>
      <line x1="56" y1="78" x2="56" y2="88" stroke="#e879f9" stroke-width="2.5" stroke-linecap="round"/>
      <text x="56" y="142" text-anchor="middle" fill="#e879f9" font-size="9.5" font-weight="700">SONOS KNOB</text>
      <text x="56" y="156" text-anchor="middle" fill="#94a3b8" font-size="8.5">Vol / Mute</text>
      <!-- Triangle r0c1 -->
      <rect x="106" y="64" width="66" height="62" rx="8" fill="rgba(99,102,241,0.18)" stroke="#6366f1" stroke-width="1.5"/>
      <text x="139" y="88" text-anchor="middle" fill="#c7d2fe" font-size="18" font-weight="800">△</text>
      <text x="139" y="106" text-anchor="middle" fill="#f1f5f9" font-size="9.5" font-weight="700">F13 / M0</text>
      <text x="139" y="119" text-anchor="middle" fill="#94a3b8" font-size="8.5">Screenshot</text>
      <!-- Square r0c2 -->
      <rect x="182" y="64" width="66" height="62" rx="8" fill="rgba(244,63,94,0.16)" stroke="#f43f5e" stroke-width="1.5"/>
      <text x="215" y="88" text-anchor="middle" fill="#fda4af" font-size="18" font-weight="800">□</text>
      <text x="215" y="106" text-anchor="middle" fill="#f1f5f9" font-size="9.5" font-weight="700">F14 · Hex</text>
      <text x="215" y="119" text-anchor="middle" fill="#94a3b8" font-size="8.5">Annotate / Pen</text>
      <!-- X r0c3 -->
      <rect x="258" y="64" width="60" height="62" rx="8" fill="rgba(16,185,129,0.16)" stroke="#10b981" stroke-width="1.5"/>
      <text x="288" y="88" text-anchor="middle" fill="#6ee7b7" font-size="18" font-weight="800">✕</text>
      <text x="288" y="106" text-anchor="middle" fill="#f1f5f9" font-size="9.5" font-weight="700">F15</text>
      <text x="288" y="119" text-anchor="middle" fill="#94a3b8" font-size="8.5">Screen Rec</text>
      <text x="106" y="152" fill="#94a3b8" font-size="9">Shift: Scrollshot · OCR · Clip Annotate</text>
      <text x="106" y="168" fill="#94a3b8" font-size="9">Alt: Live Pen (hex annotate draw) · +Webcam</text>
    </svg>
  `;
}

function renderInputTab(root) {
  const sa = (ATLAS && ATLAS.shortcutsAtlas) || {};
  if (sa.isStub) {
    root.innerHTML = `<div class="card"><div class="muted">Hydrating Input &amp; Mouse Studio (Hyprland + Keychron + Mouse Matrix)...</div></div>`;
    ensureTabHydrated("input");
    return;
  }
  const sum = sa.summary || {};
  const shortcuts = sa.shortcuts || [];
  const conflicts = sa.conflicts || [];
  const mp = sa.mouseProfiles || { profiles: {}, activeProfile: "antigravity" };
  const profiles = mp.profiles || {};
  const trainer = sa.trainer || {};
  const lease = trainer.practiceLease || { active: false };
  const misses = trainer.topMisses || [];
  const coach = trainer.coachReport || { status: "idle" };
  const q = ((document.getElementById("q")?.value || "") + " " + scQuery).trim().toLowerCase();

  const appGroups = [
    ["all", "All Apps", "app:global_default"],
    ["antigravity", "Antigravity", "app:antigravity"],
    ["claude", "Claude", "app:claude"],
    ["chrome_web", "Chrome / Web", "app:chrome_web"],
    ["terminal", "Terminal", "app:terminal"],
    ["code_editor", "Code / Editor", "app:code_editor"],
    ["media_youtube", "Media / YouTube", "app:media_youtube"],
    ["voice_capture", "Voice & Capture", "app:voice_capture"],
    ["system_wm", "System / WM", "app:system_wm"],
  ];

  const activeMatrixProfile = scAppFocus !== "all" && profiles[scAppFocus] ? scAppFocus : (profiles.antigravity ? "antigravity" : Object.keys(profiles)[0] || "global_default");
  const modLayers = ["bare", "shift", "ctrl", "alt", "super", "ctrl+shift"];

  // Group shortcuts by appGroup for spacious collapsible accordions
  const filtered = shortcuts.filter(s => {
    if (scHideMastered && s.mastered) return false;
    if (scAppFocus !== "all" && (s.appGroup || "system_wm") !== scAppFocus) return false;
    if (scLayer !== "all" && s.layer !== scLayer) return false;
    if (q) {
      const hay = `${s.title} ${s.keys} ${s.category} ${s.description} ${s.command || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const byApp = {};
  for (const s of filtered) {
    const ag = s.appGroup || "system_wm";
    if (!byApp[ag]) byApp[ag] = [];
    byApp[ag].push(s);
  }
  const appLabelMap = Object.fromEntries(appGroups.map(a => [a[0], { label: a[1], icon: a[2] }]));

  const conflictWarningForSlot = (prof, slot) => {
    if (slot === "mouse:274" && (prof === "chrome_web" || prof === "terminal" || prof === "code_editor")) {
      return "⚠️ Warning: Overriding bare mouse:274 swallows native middle-click (tab close / Linux PRIMARY paste) across this entire window. Consider binding Shift/Ctrl + mouse:274 instead.";
    }
    if ((slot === "mouse:275" || slot === "mouse:276") && prof === "chrome_web") {
      return "⚠️ Warning: Overriding bare mouse:275/276 replaces browser Back/Forward. Consider Shift/Ctrl + mouse:275/276 instead.";
    }
    return "";
  };

  root.innerHTML = `
    <div class="input-studio">
      <!-- Zone A: Sticky App Focus Pill Bar with real Freedesktop icons -->
      <div class="toolbar" style="margin-bottom:0;">
        <div class="chips">
          ${appGroups.map(([key, lbl, ico]) => `
            <button class="chip ${scAppFocus === key ? 'active' : ''}" onclick="scAppFocus=${jsArg(key)};render();">
              ${iconHtml(ico, "app:global_default", true)} <span>${esc(lbl)}</span>
            </button>
          `).join("")}
        </div>
        <div class="chips">
          <button class="btn" onclick="startSm2Quiz()">⚡ 60s Mouse+Key Drill${(sa.sm2Due || []).length ? ` (${sa.sm2Due.length} due)` : ""}</button>
          <button class="toggle-pill ${lease.active ? 'toggle-on' : 'toggle-off'}" data-tip="Opt-in 30m Mouse-Miss Practice Lease: enables stationary click observation via Tier A Hyprland layers + Chrome :9223 CDP AX (0% overhead outside leases)." onclick="togglePracticeLease(${lease.active ? 'false' : 'true'}, 30)">${lease.active ? `🎯 Practice Lease: ON (${lease.remainingMin || 30}m)` : "🎯 Start 30m Mouse-Miss Practice"}</button>
          <button class="btn-sec" onclick="runInputErgonomicsCoach(false)" ${scCoachBusy ? "disabled" : ""}>✦ Gemini Input Coach</button>
          <button class="btn-sec" onclick="refreshShortcutsAtlas()" ${scBusy ? "disabled" : ""}>↻</button>
        </div>
      </div>

      ${conflicts.length ? `
        <div class="sys-alert-banner" style="margin-bottom:0;">
          <div>
            <strong style="color:#fb7185;">⚠️ ${conflicts.length} Live Shortcut Collision(s) Detected</strong>
            <div class="muted" style="font-size:11.5px;">${esc(conflicts.map(c => `${c.keys}: ${(c.entries || []).join(" vs ")}`).join(" · "))}</div>
          </div>
        </div>
      ` : ""}

      <!-- Interactive 60s Mouse+Key SM-2 Quiz Modal -->
      ${scQuizState ? `
        <div id="quizCaptureArena" class="quiz-arena" tabindex="0" onkeydown="onQuizKeyDown(event)" onmousedown="onQuizMouseDown(event)" oncontextmenu="event.preventDefault()">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
            <strong>⚡ 60s Mouse + Keyboard SM-2 Reflex Drill (${Math.min(scQuizState.idx + 1, scQuizState.cards.length)}/${scQuizState.cards.length})</strong>
            <button class="btn-sec" onclick="stopSm2Quiz()">End Drill</button>
          </div>
          ${scQuizState.done ? `
            <div style="font-size:14px;font-weight:700;color:#34d399;margin-bottom:8px;">Drill Complete! ${scQuizState.results.filter(r => r.matched).length}/${scQuizState.results.length} matched cleanly.</div>
            <div style="display:grid;gap:4px;">${scQuizState.results.map(r => `<div style="font-size:12px;">${r.matched ? "✓" : "✕"} <strong>${esc(r.title)}</strong> — Expected <span class="kbd">${esc(r.expected)}</span> · Captured <code>${esc(r.captured)}</code> (${r.reactionMs}ms, q=${r.grade})</div>`).join("")}</div>
          ` : (() => {
            const c = scQuizState.cards[scQuizState.idx];
            return `
              <div style="font-size:12px;color:var(--muted);margin-bottom:4px;">Press the physical key chord OR mouse thumb/middle button now (focused arena captures mouse:274..276):</div>
              <div style="font-size:18px;font-weight:800;margin-bottom:8px;">${iconHtml(c.appIcon || "app:global_default", "app:global_default", true)} ${esc(c.title)}</div>
              <div class="muted" style="font-size:12px;margin-bottom:10px;">${esc(c.description || "")}</div>
              ${scQuizState.lastFeedback ? `<div class="pill" style="margin-bottom:8px;">${esc(scQuizState.lastFeedback)}</div>` : ""}
              <div class="chips"><button class="btn-sec" onclick="gradeQuizAttempt('SKIPPED')">Skip / Show Answer (${esc(c.keys)})</button></div>
            `;
          })()}
        </div>
      ` : ""}

      <!-- Zone B: Dual Interactive Hardware SVG Canvas -->
      <div class="hw-svg-grid">
        <div class="card">
          <div class="card-title">
            <span class="title-lead">${iconHtml("app:" + activeMatrixProfile, "app:global_default", true)} <span>Per-App Mouse Matrix: <strong>${esc((profiles[activeMatrixProfile] && profiles[activeMatrixProfile].label) || activeMatrixProfile)}</strong></span></span>
            <div class="chips">
              ${modLayers.map(m => `<button class="chip ${scMouseMod === m ? 'active' : ''}" onclick="scMouseMod=${jsArg(m)};render();">${esc(m.toUpperCase())}</button>`).join("")}
            </div>
          </div>
          ${renderM7MouseSvg(activeMatrixProfile, profiles[activeMatrixProfile], scMouseMod, trainer.mouseChordHits || {})}
          ${scSlotPopover ? `
            <div data-scope="${esc(scSlotPopover.profile + " " + scSlotPopover.slotKey)}" style="margin-top:10px;padding:10px;border-radius:9px;background:var(--surface2);border:1px solid var(--accent);">
              <div class="card-title" style="margin-bottom:6px;">
                <span>Rebind <code>${esc(scSlotPopover.slotKey)}</code> in <strong>${esc(scSlotPopover.profile)}</strong></span>
                <button class="btn-sec" onclick="scSlotPopover=null;render();">Cancel</button>
              </div>
              ${conflictWarningForSlot(scSlotPopover.profile, scSlotPopover.slotKey) ? `<div class="muted" style="color:#fbbf24;font-size:11.5px;margin-bottom:7px;">${esc(conflictWarningForSlot(scSlotPopover.profile, scSlotPopover.slotKey))}</div>` : ""}
              <form onsubmit="saveMouseSlotBinding(event)" style="display:grid;gap:7px;">
                <div class="form-grid" style="margin-top:0;">
                  <select id="mpKind" class="field" onchange="scSlotPopover.kind=this.value;render();">
                    <option value="native" ${scSlotPopover.kind==='native'?'selected':''}>Native Pass-Through</option>
                    <option value="key" ${scSlotPopover.kind==='key'?'selected':''}>Send Key Chord</option>
                    <option value="voice_toggle" ${scSlotPopover.kind==='voice_toggle'?'selected':''}>Voice Toggle + Duck</option>
                    <option value="send_and_clear_voice" ${scSlotPopover.kind==='send_and_clear_voice'?'selected':''}>Send + Clear Voice</option>
                    <option value="preset_cmd" ${scSlotPopover.kind==='preset_cmd'?'selected':''}>Trusted Preset Command</option>
                    <option value="dispatcher" ${scSlotPopover.kind==='dispatcher'?'selected':''}>Hyprland Dispatcher</option>
                  </select>
                  <input id="mpLabel" class="field" placeholder="Human label" value="${esc(scSlotPopover.label)}" />
                </div>
                ${(scSlotPopover.kind === "key" || scSlotPopover.kind === "voice_toggle" || scSlotPopover.kind === "send_and_clear_voice") ? `
                  <div class="form-grid" style="margin-top:0;">
                    <input id="mpMods" class="field" placeholder="Modifiers (e.g. CTRL, CTRL SHIFT)" value="${esc(scSlotPopover.mods)}" />
                    <input id="mpKey" class="field" placeholder="Key (e.g. L, Return, Tab, W)" value="${esc(scSlotPopover.key)}" />
                  </div>
                ` : ""}
                ${scSlotPopover.kind === "preset_cmd" ? `
                  <select id="mpPreset" class="field">
                    ${["claude-quote", "chrome-tabs", "chrome-send-to-pixel", "m-om-media-key-play", "m-om-media-key-prev", "m-om-media-key-next", "beam-volume-up", "beam-volume-down", "omni-toggle", "omarchy-screenshot"].map(p => `<option value="${p}" ${scSlotPopover.preset===p?'selected':''}>${p}</option>`).join("")}
                  </select>
                ` : ""}
                ${scSlotPopover.kind === "dispatcher" ? `
                  <select id="mpDisp" class="field">
                    ${["workspace e-1", "workspace e+1", "killactive", "togglefloating", "fullscreen 1"].map(d => `<option value="${d}" ${scSlotPopover.dispatcher===d?'selected':''}>${d}</option>`).join("")}
                  </select>
                ` : ""}
                <div style="display:flex;justify-content:flex-end;"><button type="submit" class="btn">Save &amp; Hot-Reload (&lt;2ms)</button></div>
              </form>
            </div>
          ` : ""}
        </div>

        <div class="card">
          <div class="card-title"><span>Keychron Q12 HE · Macro Row &amp; Knob</span><span class="pill">${(sa.hardware && sa.hardware.connected) ? "HID Live" : "Software Map"}</span></div>
          ${renderQ12MacroSvg(sa.hardware)}
          <div class="muted" style="font-size:11px;margin-top:6px;">
            Zero-Keylogger Shortcut Counter: plain &amp; Shift-only keys dropped in Lua; only Ctrl/Alt/Super/F-key/mouse chords aggregate in RAM.
          </div>
        </div>
      </div>

      <!-- Zone C: Mouse-Miss Opportunities & Gemini Coach -->
      ${misses.length ? `
        <div class="card" style="border-color:rgba(245,158,11,0.45);">
          <div class="card-title"><span>🎯 Mouse-Miss Opportunities (Practice Lease Telemetry)</span><span class="pill pill-route">${misses.length} top misses</span></div>
          <div style="display:grid;gap:7px;">
            ${misses.slice(0, 4).map(m => `
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 0;border-top:1px solid var(--border);font-size:12px;">
                <span class="title-lead">${iconHtml("app:" + (m.app_profile || "global_default"), "app:global_default", true)} Clicked <strong>"${esc(m.control_label)}"</strong> ${m.miss_count}× → use <span class="kbd">${esc(m.shortcut_keys || m.shortcut_id)}</span></span>
                <button class="btn-sec" data-sc-pin="${esc(m.shortcut_id)}">★ Queue in Drill</button>
              </div>
            `).join("")}
          </div>
        </div>
      ` : ""}

      ${coach.status === "done" && coach.result ? `
        <div class="card" style="border-color:rgba(99,102,241,0.5);">
          <div class="card-title"><span style="color:#c7d2fe;">✦ Gemini Input Ergonomics Coach</span><span class="pill">${coach.cached ? "Cached" : esc(coach.model || "agy")}</span></div>
          <div style="font-size:12.5px;margin-bottom:8px;">${esc(coach.result.executiveTakeaway || "")}</div>
          <div class="grid">
            ${(coach.result.proposedMouseBinds || []).map(b => `
              <div class="card" style="background:var(--bg);padding:8px 10px;">
                <div class="card-title" style="font-size:12px;"><span>${esc(b.appProfile)} · <code>${esc(b.slot)}</code></span><span class="pill pill-use">~${fmtNum(b.estDailyClicksSaved)}/day</span></div>
                <div class="muted" style="font-size:11.5px;">${esc(b.rationale || "")}</div>
              </div>
            `).join("")}
          </div>
        </div>
      ` : ""}

      <!-- Zone C2: Zero-Keylogger Chord-Sequence Macro Miner & Opt-In App-Aware M7 8K DPI/Polling -->
      ${(() => {
        const cseq = (sa.chordSequences && sa.chordSequences.proposals) || [];
        const hwp = sa.hwProfiles || { autoSwitchHardware: false, profiles: {} };
        const hwEntries = Object.entries(hwp.profiles || {});
        return `
          <div class="grid-2">
            <div class="card">
              <div class="card-title">
                <span>⛓ Zero-Keylogger Chord-Sequence Macro Miner</span>
                <span class="pill">${cseq.length} chain(s)</span>
              </div>
              ${cseq.length ? cseq.slice(0, 4).map(s => `
                <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;padding:5px 0;border-top:1px solid var(--border);font-size:11.5px;">
                  <span><span class="kbd" style="font-size:10px;">${esc(s.sequence)}</span> <span class="muted">(${esc(s.appProfile)} · ${s.count}×)</span></span>
                  <span class="pill pill-route">→ ${esc(s.recommendedTarget)}</span>
                </div>
              `).join("") : `<div class="muted" style="font-size:11.5px;">Watching 2-step &amp; 3-step modifier-chord chains (&le;3s in-app, plain/Shift keys dropped in Lua). Repeated &ge;3× chains appear here as M7 8K / Q12 HE macro proposals.</div>`}
            </div>
            <div class="card">
              <div class="card-title">
                <span>🎚 App-Aware M7 8K DPI &amp; Polling Presets</span>
                <button class="toggle-pill ${hwp.autoSwitchHardware ? 'toggle-on' : 'toggle-off'}" onclick="toggleHwAutoSwitch(${hwp.autoSwitchHardware ? 'false' : 'true'})">Auto: ${hwp.autoSwitchHardware ? 'ON' : 'OFF'}</button>
              </div>
              <div class="chips">
                ${hwEntries.map(([pk, pv]) => `
                  <button class="chip" onclick="applyHwProfileNow(${jsArg(pk)})" data-tip="Click to apply ${pv.dpi} DPI / ${pv.pollingRate} Hz immediately">
                    <strong>${esc(pv.label || pk)}</strong> <span class="muted">${pv.dpi} DPI · ${pv.pollingRate}Hz</span>
                  </button>
                `).join("")}
              </div>
            </div>
          </div>
        `;
      })()}

      <!-- Zone D: Spacious Collapsible App-Centric Shortcut Accordions -->
      <div class="toolbar" style="margin-bottom:0;">
        <div class="chips">
          <input id="scFilter" class="field" style="width:210px;padding:4px 8px;font-size:11.5px;" placeholder="Filter shortcuts..." value="${esc(scQuery)}" oninput="scQuery=this.value;render();" />
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:11.5px;color:var(--muted);cursor:pointer;">
            <input type="checkbox" ${scHideMastered ? 'checked' : ''} onchange="scHideMastered=this.checked;render();" /> Hide Mastered
          </label>
        </div>
        <button class="btn-sec" onclick="showAddCustomShortcut=!showAddCustomShortcut;render();">${showAddCustomShortcut ? "Cancel" : "+ Custom Note"}</button>
      </div>

      ${showAddCustomShortcut ? `
        <form onsubmit="submitCustomShortcut(event)" class="card" style="gap:8px;">
          <div class="form-grid" style="margin-top:0;">
            <input id="csTitle" class="field" placeholder="Action title" />
            <input id="csKeys" class="field" placeholder="Key chord (e.g. SUPER + SHIFT + Z)" />
            <input id="csDesc" class="field" placeholder="Description" />
          </div>
          <div style="display:flex;justify-content:flex-end;"><button type="submit" class="btn">Save Shortcut</button></div>
        </form>
      ` : ""}

      <div style="display:flex;flex-direction:column;gap:14px;">
        ${Object.entries(byApp).map(([ag, items]) => {
          const meta = appLabelMap[ag] || { label: ag, icon: "app:global_default" };
          const totalHits = items.reduce((a, x) => a + Number(x.hitCount || 0), 0);
          const masteredCount = items.filter(x => x.mastered).length;
          const pct = Math.round((masteredCount / Math.max(1, items.length)) * 100);
          const startOpen = scAppFocus !== "all" || ag === "antigravity" || ag === "claude" || !!q;
          return `
            <details class="app-group-card" ${startOpen ? "open" : ""}>
              <summary>
                <div class="title-lead">
                  ${iconHtml(meta.icon, "app:global_default", "lg")}
                  <div>
                    <strong style="font-size:13.5px;">${esc(meta.label)}</strong>
                    <div class="muted" style="font-size:11px;">${items.length} shortcuts · ${fmtNum(totalHits)} hits · Mastery ${pct}%</div>
                  </div>
                </div>
                <span class="pill">${items.length}</span>
              </summary>
              <div style="margin-top:10px;">
                ${items.map(s => `
                  <div class="sc-row ${s.mastered ? 'mastered' : ''}">
                    <div><span class="kbd">${esc(s.keys)}</span></div>
                    <div style="min-width:0;">
                      <div style="font-weight:650;font-size:12.5px;">${esc(s.title)} ${s.hitCount ? `<span class="pill pill-use">${s.hitCount}×</span>` : ""}</div>
                      <div class="muted" style="font-size:11.5px;">${esc(s.description || "")}</div>
                    </div>
                    <div class="chips">
                      <button class="sc-star ${s.pinned ? 'on' : ''}" data-sc-pin="${esc(s.id)}" data-tip="Pin to Practicing Now">★</button>
                      <button class="sc-check ${s.mastered ? 'on' : ''}" data-sc-master="${esc(s.id)}" data-tip="Mark mastered">✓</button>
                      ${s.source === "custom" ? `<button class="btn-danger" style="padding:2px 6px;" data-sc-del="${esc(s.id)}">×</button>` : ""}
                    </div>
                  </div>
                `).join("")}
              </div>
            </details>
          `;
        }).join("")}
      </div>
    </div>
  `;
}
