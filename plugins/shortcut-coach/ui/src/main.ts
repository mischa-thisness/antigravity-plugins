import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
  type McpUiHostContext,
} from "@modelcontextprotocol/ext-apps";

type Surface = "app" | "cli" | "ide" | "gemini" | "claude" | "chrome" | "macos" | "windows";

const SURFACE_META: Array<{ id: Surface; label: string; name: string }> = [
  { id: "app", label: "AGY", name: "Antigravity App" },
  { id: "cli", label: "CLI", name: "Antigravity CLI" },
  { id: "ide", label: "IDE", name: "IDE" },
  { id: "gemini", label: "Gemini", name: "Gemini" },
  { id: "claude", label: "Claude", name: "Claude" },
  { id: "chrome", label: "Chrome", name: "Chrome" },
  { id: "macos", label: "macOS", name: "macOS" },
  { id: "windows", label: "Windows", name: "Windows" },
];

interface ShortcutItem {
  id: string;
  surface: Surface;
  category: string;
  title: string;
  description: string;
  mac: string[];
  other: string[];
  essential?: boolean;
  badge?: string;
  cliCommand?: string;
  syncedFromCli?: boolean;
  custom?: boolean;
  overridden?: boolean;
  defaultMac?: string[];
  defaultOther?: string[];
}

interface UserState {
  pinned: string[];
  mastered: string[];
  overrides: Record<string, { mac?: string[]; other?: string[] }>;
  customShortcuts: ShortcutItem[];
  streaks: Record<string, number>;
  prefs: {
    platform: "mac" | "other";
    surface: Surface;
    hideMastered: boolean;
    onlyEssentials: boolean;
  };
}

interface Payload {
  shortcuts: ShortcutItem[];
  state: UserState;
  cliKeybindingsPath: string;
  cliOverridesCount: number;
  initialView?: {
    surface?: Surface;
    category?: string;
    query?: string;
    mode?: "sheet" | "drill";
  };
}

const app = new App({ name: "Shortcut Coach", version: "1.1.0" }, {});

let data: Payload | null = null;
let viewMode: "sheet" | "drill" = "sheet";
let activeSurface: Surface = "app";
let activeCategory = "All";
let searchQuery = "";
let platform: "mac" | "other" = "mac";
let hideMastered = false;
let onlyEssentials = false;
let toastMsg = "";
let toastTimer: number | null = null;

// Drill state
let drillScope: "focus" | "essential" | "all" = "focus";
let drillStyle: "quiz" | "flash" = "quiz";
let drillItem: ShortcutItem | null = null;
let drillChoices: ShortcutItem[] = [];
let drillAnsweredId: string | null = null;
let drillFlashRevealed = false;
let drillStats = { right: 0, total: 0, streak: 0 };

// Modal state
let modalMode: null | { type: "edit"; item: ShortcutItem } | { type: "add" } = null;

function esc(s: string): string {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] || c)
  );
}

function showToast(msg: string) {
  toastMsg = msg;
  renderToast();
  if (toastTimer !== null) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toastMsg = "";
    renderToast();
  }, 1800);
}

function renderToast() {
  const existing = document.getElementById("sc-toast");
  if (!toastMsg) {
    existing?.remove();
    return;
  }
  if (existing) {
    existing.textContent = toastMsg;
  } else {
    const el = document.createElement("div");
    el.id = "sc-toast";
    el.className = "toast";
    el.textContent = toastMsg;
    document.body.appendChild(el);
  }
}

function applyContext(ctx?: McpUiHostContext) {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts);
}

function getKeys(item: ShortcutItem): string[] {
  if (item.surface === "macos") return item.mac;
  if (item.surface === "windows") return item.other;
  return platform === "mac" ? item.mac : item.other;
}

function renderKeycaps(tokens: string[]): string {
  return `<span class="kbd-group">${tokens
    .map((tok) => {
      if (tok === "/" || tok === "or" || tok === "–" || tok === "then") {
        return `<span class="kbd-sep">${esc(tok)}</span>`;
      }
      return `<kbd>${esc(tok)}</kbd>`;
    })
    .join("")}</span>`;
}

function parseKeyString(raw: string): string[] {
  const cleaned = raw.trim();
  if (!cleaned) return [];
  if (cleaned.includes(" ")) {
    return cleaned.split(/\s+/).filter(Boolean);
  }
  return cleaned.split("+").map((t) => t.trim()).filter(Boolean);
}

function surfaceShortcuts(): ShortcutItem[] {
  if (!data) return [];
  return data.shortcuts.filter((s) => s.surface === activeSurface);
}

function isPinned(id: string): boolean {
  return Boolean(data?.state.pinned.includes(id));
}

function isMastered(id: string): boolean {
  return Boolean(data?.state.mastered.includes(id));
}

async function persistMutation(action: string, payload: Record<string, unknown>) {
  try {
    const res = await app.callServerTool({
      name: "shortcuts_update_state",
      arguments: { action, payload },
    });
    const sc = (res as { structuredContent?: Payload })?.structuredContent;
    if (sc && Array.isArray(sc.shortcuts)) {
      data = sc;
      render();
    }
  } catch (err) {
    showToast("Could not save change");
    console.error("persistMutation failed", err);
  }
}

function togglePin(id: string) {
  if (!data) return;
  const pinned = new Set(data.state.pinned);
  if (pinned.has(id)) {
    pinned.delete(id);
    showToast("Unpinned from Focus Strip");
  } else {
    pinned.add(id);
    showToast("Pinned to Practicing Now");
  }
  data.state.pinned = Array.from(pinned);
  render();
  void persistMutation("toggle_pin", { id });
}

function toggleMastered(id: string) {
  if (!data) return;
  const mastered = new Set(data.state.mastered);
  if (mastered.has(id)) {
    mastered.delete(id);
    showToast("Moved back to learning");
  } else {
    mastered.add(id);
    showToast("Marked mastered ✓");
  }
  data.state.mastered = Array.from(mastered);
  render();
  void persistMutation("toggle_mastered", { id });
}

function setPlatformPref(p: "mac" | "other") {
  platform = p;
  if (data) data.state.prefs.platform = p;
  render();
  void persistMutation("set_prefs", { platform: p });
}

function setSurfacePref(s: Surface) {
  activeSurface = s;
  activeCategory = "All";
  if (data) data.state.prefs.surface = s;
  if (viewMode === "drill") nextDrillCard();
  else render();
  void persistMutation("set_prefs", { surface: s });
}

function toggleHideMastered() {
  hideMastered = !hideMastered;
  if (data) data.state.prefs.hideMastered = hideMastered;
  render();
  void persistMutation("set_prefs", { hideMastered });
}

function toggleOnlyEssentials() {
  onlyEssentials = !onlyEssentials;
  if (data) data.state.prefs.onlyEssentials = onlyEssentials;
  render();
  void persistMutation("set_prefs", { onlyEssentials });
}

function getDrillPool(): ShortcutItem[] {
  const list = surfaceShortcuts();
  if (drillScope === "essential") {
    const ess = list.filter((s) => s.essential);
    return ess.length >= 4 ? ess : list;
  }
  if (drillScope === "focus") {
    const unmastered = list.filter((s) => !isMastered(s.id));
    if (unmastered.length >= 4) {
      // Weight pinned items higher by putting them first
      const pinned = unmastered.filter((s) => isPinned(s.id));
      const rest = unmastered.filter((s) => !isPinned(s.id));
      return [...pinned, ...pinned, ...rest];
    }
    return list;
  }
  return list;
}

function nextDrillCard() {
  const pool = getDrillPool();
  const allSurface = surfaceShortcuts();
  if (pool.length === 0) {
    drillItem = null;
    drillChoices = [];
    render();
    return;
  }
  let candidate = pool[Math.floor(Math.random() * pool.length)];
  if (pool.length > 1 && drillItem && candidate.id === drillItem.id) {
    const others = pool.filter((x) => x.id !== drillItem!.id);
    if (others.length > 0) {
      candidate = others[Math.floor(Math.random() * others.length)];
    }
  }
  drillItem = candidate;
  drillAnsweredId = null;
  drillFlashRevealed = false;

  // Build 4 distinct keycap options
  const targetKeyStr = getKeys(candidate).join("+");
  const distractors: ShortcutItem[] = [];
  const shuffled = [...allSurface].sort(() => Math.random() - 0.5);
  for (const item of shuffled) {
    if (item.id === candidate.id) continue;
    const ks = getKeys(item).join("+");
    if (ks === targetKeyStr) continue;
    if (distractors.some((d) => getKeys(d).join("+") === ks)) continue;
    distractors.push(item);
    if (distractors.length === 3) break;
  }
  drillChoices = [candidate, ...distractors].sort(() => Math.random() - 0.5);
  render();
}

function answerDrill(correct: boolean, chosenId?: string) {
  if (!drillItem || !data) return;
  drillAnsweredId = chosenId || (correct ? drillItem.id : "__wrong__");
  drillStats.total += 1;
  if (correct) {
    drillStats.right += 1;
    drillStats.streak += 1;
    const prev = data.state.streaks[drillItem.id] || 0;
    const next = prev + 1;
    data.state.streaks[drillItem.id] = next;
    if (next >= 3 && !isMastered(drillItem.id)) {
      data.state.mastered.push(drillItem.id);
      showToast(`3× streak! Auto-mastered "${drillItem.title}" ✓`);
    }
  } else {
    drillStats.streak = 0;
    data.state.streaks[drillItem.id] = 0;
  }
  void persistMutation("record_drill", { id: drillItem.id, correct });
  render();
}

function renderShortcutRow(item: ShortcutItem, isFocus = false): string {
  const pinned = isPinned(item.id);
  const mastered = isMastered(item.id);
  const keys = getKeys(item);
  const badges: string[] = [];
  if (item.essential && !isFocus) {
    badges.push(`<span class="badge badge-essential">Core</span>`);
  }
  if (item.badge) {
    badges.push(`<span class="badge badge-hs" title="Hammerspoon (~/.hammerspoon/init.lua)">${esc(item.badge)}</span>`);
  }
  if (item.syncedFromCli) {
    badges.push(`<span class="badge badge-synced">CLI Synced</span>`);
  } else if (item.overridden || item.custom) {
    badges.push(`<span class="badge badge-custom">Custom</span>`);
  }

  return `
    <div class="shortcut-row ${isFocus ? "focus-row" : ""} ${mastered ? "mastered" : ""}" data-id="${esc(item.id)}">
      <div class="sc-left">
        <div class="sc-title-line">
          <span class="sc-title">${esc(item.title)}</span>
          ${badges.join("")}
        </div>
        <div class="sc-desc">${esc(item.description)}</div>
      </div>
      <div class="sc-right">
        ${renderKeycaps(keys)}
        <div class="sc-actions ${pinned || mastered ? "has-state" : ""}">
          <button class="mini-btn ${pinned ? "pinned" : ""}" data-act="pin" data-id="${esc(item.id)}" title="${pinned ? "Unpin from Practicing Now" : "Pin to Practicing Now"}">★</button>
          <button class="mini-btn ${mastered ? "mastered" : ""}" data-act="master" data-id="${esc(item.id)}" title="${mastered ? "Unmark mastered" : "Mark as mastered"}">✓</button>
          <button class="mini-btn" data-act="edit" data-id="${esc(item.id)}" title="Edit / Rebind shortcut">✎</button>
        </div>
      </div>
    </div>
  `;
}

function renderSheetView(): string {
  const all = surfaceShortcuts();
  const pinnedItems = all.filter((s) => isPinned(s.id) && (!hideMastered || !isMastered(s.id)));

  const q = searchQuery.trim().toLowerCase();
  const filtered = all.filter((s) => {
    if (hideMastered && isMastered(s.id)) return false;
    if (onlyEssentials && !s.essential) return false;
    if (activeCategory !== "All" && s.category !== activeCategory) return false;
    if (q) {
      const hay = `${s.title} ${s.description} ${s.category} ${s.badge || ""} ${s.mac.join(" ")} ${s.other.join(" ")} ${s.cliCommand || ""}`.toLowerCase();
      return hay.includes(q);
    }
    return true;
  });

  // Group preserving catalog order
  const groups = new Map<string, ShortcutItem[]>();
  for (const item of filtered) {
    const arr = groups.get(item.category) || [];
    arr.push(item);
    groups.set(item.category, arr);
  }

  let focusHtml = "";
  if (!q && activeCategory === "All" && pinnedItems.length > 0) {
    focusHtml = `
      <section class="focus-card">
        <div class="focus-head">
          <div class="focus-title">★ Practicing Now (${pinnedItems.length})</div>
          <span class="focus-sub">Pin any shortcut with ★</span>
        </div>
        <div class="focus-list">
          ${pinnedItems.map((it) => renderShortcutRow(it, true)).join("")}
        </div>
      </section>
    `;
  }

  let bodyHtml = "";
  if (filtered.length === 0) {
    bodyHtml = `
      <div class="empty-state">
        <div><strong>No shortcuts match this filter.</strong></div>
        <div style="font-size:11.5px;">${
          hideMastered
            ? "You may have mastered everything here — toggle off Hide Mastered or clear filters."
            : "Try a different keyword or category."
        }</div>
        <button class="btn-secondary" data-act="reset-filters">Clear Filters</button>
      </div>
    `;
  } else {
    bodyHtml = `
      <div class="sections-grid">
        ${Array.from(groups.entries())
          .map(
            ([cat, items]) => `
          <section class="group-card">
            <div class="group-header">
              <span class="group-title">${esc(cat)}</span>
              <span class="group-count">${items.length}</span>
            </div>
            <div>
              ${items.map((it) => renderShortcutRow(it, false)).join("")}
            </div>
          </section>
        `
          )
          .join("")}
      </div>
    `;
  }

  return `${focusHtml}${bodyHtml}`;
}

function renderDrillView(): string {
  if (!drillItem) {
    nextDrillCard();
    if (!drillItem) {
      return `<div class="empty-state">No shortcuts available to drill in this surface.</div>`;
    }
  }
  const item = drillItem;
  const streak = data?.state.streaks[item.id] || 0;
  const answered = drillAnsweredId !== null;
  const isCorrect = drillAnsweredId === item.id;

  let body = "";
  if (drillStyle === "quiz") {
    body = `
      <div class="drill-choices">
        ${drillChoices
          .map((ch) => {
            let cls = "";
            if (answered) {
              if (ch.id === item.id) cls = "correct";
              else if (ch.id === drillAnsweredId) cls = "wrong";
            }
            return `
              <button class="choice-btn ${cls}" data-act="quiz-pick" data-id="${esc(ch.id)}" ${answered ? "disabled" : ""}>
                ${renderKeycaps(getKeys(ch))}
              </button>
            `;
          })
          .join("")}
      </div>
      ${
        answered
          ? `
        <div class="drill-feedback ${isCorrect ? "ok" : "err"}">
          <span>${isCorrect ? `✓ Spot on! (${streak}/3 toward mastered)` : `Not quite — it's ${esc(getKeys(item).join(" "))}`}</span>
          <button class="btn-primary" data-act="drill-next">Next →</button>
        </div>
      `
          : ""
      }
    `;
  } else {
    body = `
      <div class="flash-reveal">
        ${
          drillFlashRevealed
            ? `
          ${renderKeycaps(getKeys(item))}
          <div style="display:flex;gap:8px;margin-top:4px;">
            <button class="btn-secondary" data-act="flash-grade" data-ok="0">Still learning</button>
            <button class="btn-primary" data-act="flash-grade" data-ok="1">Knew it ✓</button>
          </div>
        `
            : `
          <div style="font-size:11.5px;color:var(--fg-2);">Recall the shortcut in your head, then reveal.</div>
          <button class="btn-primary" data-act="flash-reveal">Reveal Keys</button>
        `
        }
      </div>
    `;
  }

  return `
    <div class="drill-wrap">
      <div class="drill-controls">
        <div class="seg">
          <button class="seg-btn ${drillScope === "focus" ? "active" : ""}" data-act="drill-scope" data-val="focus">Unmastered</button>
          <button class="seg-btn ${drillScope === "essential" ? "active" : ""}" data-act="drill-scope" data-val="essential">Core</button>
          <button class="seg-btn ${drillScope === "all" ? "active" : ""}" data-act="drill-scope" data-val="all">All</button>
        </div>
        <div class="seg">
          <button class="seg-btn ${drillStyle === "quiz" ? "active" : ""}" data-act="drill-style" data-val="quiz">4-Choice</button>
          <button class="seg-btn ${drillStyle === "flash" ? "active" : ""}" data-act="drill-style" data-val="flash">Flashcard</button>
        </div>
      </div>

      <div class="drill-card">
        <div class="drill-kicker">
          <span>${esc(item.category)} · ${isPinned(item.id) ? "★ Practicing" : isMastered(item.id) ? "✓ Mastered" : "Learning"}</span>
          <span>Session: ${drillStats.right}/${drillStats.total} · 🔥 ${drillStats.streak}</span>
        </div>
        <div class="drill-prompt">${esc(item.title)}</div>
        <div class="drill-desc">${esc(item.description)}</div>
        ${body}
      </div>
      <div style="font-size:11px;color:var(--fg-3);text-align:center;">
        Safe recall mode — tap choices instead of pressing system hotkeys like ${platform === "mac" ? "⌘W or ⌘N" : "Ctrl+W or Ctrl+N"}.
      </div>
    </div>
  `;
}

function renderModal(): string {
  if (!modalMode) return "";
  if (modalMode.type === "edit") {
    const it = modalMode.item;
    return `
      <div class="modal-backdrop" data-act="modal-close-bg">
        <div class="modal">
          <h3>Edit Shortcut</h3>
          <div style="font-size:12px;color:var(--fg-2);"><strong>${esc(it.title)}</strong></div>
          <div class="field">
            <label>macOS Keys (separate keycaps with spaces, e.g. ⌘ ⇧ P)</label>
            <input id="m-mac" value="${esc(it.mac.join(" "))}" placeholder="⌘ ⇧ P" />
          </div>
          <div class="field">
            <label>Linux / Windows Keys (e.g. Ctrl ⇧ P)</label>
            <input id="m-other" value="${esc(it.other.join(" "))}" placeholder="Ctrl ⇧ P" />
          </div>
          <div style="font-size:11px;color:var(--fg-3);">
            Tip: Mirror any custom key you set in Antigravity via <strong>${platform === "mac" ? "⌘," : "Ctrl+,"} → Settings → Shortcuts</strong>.
          </div>
          <div class="modal-actions">
            ${
              it.custom
                ? `<button class="btn-danger" data-act="modal-delete" data-id="${esc(it.id)}" style="margin-right:auto;">Delete</button>`
                : it.overridden
                  ? `<button class="btn-secondary" data-act="modal-reset" data-id="${esc(it.id)}" style="margin-right:auto;">Reset Default</button>`
                  : ""
            }
            <button class="btn-secondary" data-act="modal-close">Cancel</button>
            <button class="btn-primary" data-act="modal-save-edit" data-id="${esc(it.id)}">Save</button>
          </div>
        </div>
      </div>
    `;
  }

  return `
    <div class="modal-backdrop" data-act="modal-close-bg">
      <div class="modal">
        <h3>Add Custom Shortcut</h3>
        <div class="field">
          <label>Action Name</label>
          <input id="m-title" placeholder="e.g. Submit Prompt or Toggle Terminal" />
        </div>
        <div class="field">
          <label>Short Description</label>
          <input id="m-desc" placeholder="What does this shortcut do?" />
        </div>
        <div class="field">
          <label>Category</label>
          <input id="m-cat" value="Custom" />
        </div>
        <div class="field">
          <label>macOS Keys (space-separated keycaps, e.g. Right ⌘ or ⌘ Enter)</label>
          <input id="m-mac" placeholder="⌘ Enter" />
        </div>
        <div class="field">
          <label>Linux / Windows Keys (e.g. Ctrl Enter or Win ⇧ Z)</label>
          <input id="m-other" placeholder="Ctrl Enter" />
        </div>
        <div class="modal-actions">
          <button class="btn-secondary" data-act="modal-close">Cancel</button>
          <button class="btn-primary" data-act="modal-save-add">Add Shortcut</button>
        </div>
      </div>
    </div>
  `;
}

function render() {
  const root = document.getElementById("root");
  if (!root) return;
  if (!data) {
    root.innerHTML = `<div class="main"><div class="empty-state">Loading Antigravity shortcuts...</div></div>`;
    return;
  }

  const allSurface = surfaceShortcuts();
  const masteredCount = allSurface.filter((s) => isMastered(s.id)).length;
  const pct = allSurface.length ? Math.round((masteredCount / allSurface.length) * 100) : 0;
  const cats = ["All", ...Array.from(new Set(allSurface.map((s) => s.category)))];

  // Preserve search focus & caret if user is actively typing in #q
  const activeEl = document.activeElement as HTMLInputElement | null;
  const wasSearchFocused = activeEl?.id === "q";
  const caretPos = wasSearchFocused ? activeEl.selectionStart : null;

  const activeMeta = SURFACE_META.find((s) => s.id === activeSurface) || SURFACE_META[0];
  const isFixedPlatformSurface = activeSurface === "macos" || activeSurface === "windows";

  root.innerHTML = `
    <div class="shell">
      <header class="topbar">
        <div class="surface-strip" role="tablist" aria-label="App / Surface">
          ${SURFACE_META.map(
            (s) =>
              `<button class="surface-tab ${activeSurface === s.id ? "active" : ""}" data-act="surface" data-val="${s.id}" title="${esc(s.name)}">${esc(s.label)}</button>`
          ).join("")}
        </div>

        <div class="row-head">
          <div class="seg" aria-label="Mode">
            <button class="seg-btn accent ${viewMode === "sheet" ? "active" : ""}" data-act="mode" data-val="sheet">Sheet</button>
            <button class="seg-btn accent ${viewMode === "drill" ? "active" : ""}" data-act="mode" data-val="drill">Drill</button>
          </div>
          <div style="display:flex;align-items:center;gap:5px;">
            ${
              isFixedPlatformSurface
                ? ""
                : `<div class="seg" aria-label="Platform">
              <button class="seg-btn ${platform === "mac" ? "active" : ""}" data-act="platform" data-val="mac" title="macOS keys">⌘</button>
              <button class="seg-btn ${platform === "other" ? "active" : ""}" data-act="platform" data-val="other" title="Linux / Windows keys">Ctrl</button>
            </div>`
            }
            ${viewMode === "sheet" ? `<button class="icon-btn" data-act="open-add" title="Add custom shortcut">+ Add</button>` : ""}
          </div>
        </div>

        ${
          viewMode === "sheet"
            ? `
          <div class="search-row">
            <div class="search-box">
              <input id="q" class="search-input" value="${esc(searchQuery)}" placeholder="Filter ${esc(activeMeta.name)} shortcuts (press / to focus)..." />
              <button id="q-clear" class="search-clear" data-act="clear-search" title="Clear" style="display:${searchQuery ? "inline-flex" : "none"};">×</button>
            </div>
          </div>

          <div class="meta-row">
            <div class="progress-wrap" title="Mastered shortcuts on this surface">
              <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
              <span class="progress-label">${masteredCount}/${allSurface.length} mastered</span>
            </div>
            <div class="filter-pills">
              <button class="icon-btn ${onlyEssentials ? "active" : ""}" data-act="toggle-essentials">Core</button>
              <button class="icon-btn ok ${hideMastered ? "active" : ""}" data-act="toggle-hide-mastered">Hide ✓</button>
            </div>
          </div>

          <div class="cat-bar">
            ${cats
              .map(
                (c) => `<button class="chip ${activeCategory === c ? "active" : ""}" data-act="cat" data-val="${esc(c)}">${esc(c)}</button>`
              )
              .join("")}
          </div>
        `
            : ""
        }
      </header>

      <main id="main-slot" class="main">
        ${viewMode === "sheet" ? renderSheetView() : renderDrillView()}
      </main>

      <footer class="footer-tip">
        <span>Tip: Right-click this tab → <strong>Pin Tab</strong> to keep docked (${platform === "mac" ? "⌘⇧B" : "Ctrl+⇧+B"}).</span>
        <span>${
          activeSurface === "cli"
            ? data.cliOverridesCount > 0
              ? `Synced ${data.cliOverridesCount} CLI override(s)`
              : "Live-watches CLI keybindings.json"
            : activeSurface === "macos"
              ? "Native macOS + ~/.hammerspoon/init.lua (HS)"
              : activeSurface === "windows"
                ? "Windows 11 · Snap Layouts, PowerToys & Raycast"
                : activeSurface === "gemini"
                  ? `Verified from Gemini · Rebind in ${platform === "mac" ? "⌘," : "Ctrl+,"}`
                  : activeSurface === "claude"
                    ? `Verified from Claude · ${platform === "mac" ? "⌘/" : "Ctrl+/"} shows built-in modal`
                    : activeSurface === "chrome"
                      ? platform === "mac"
                        ? "Verified from Chrome + Hammerspoon (HS)"
                        : "Verified from Chrome (Windows / Linux)"
                      : `Rebind in ${platform === "mac" ? "⌘," : "Ctrl+,"} → Shortcuts`
        }</span>
      </footer>
    </div>
    ${renderModal()}
  `;

  const qInput = document.getElementById("q") as HTMLInputElement | null;
  if (qInput) {
    qInput.addEventListener("input", (e) => {
      searchQuery = (e.target as HTMLInputElement).value;
      const clearBtn = document.getElementById("q-clear");
      if (clearBtn) clearBtn.style.display = searchQuery ? "inline-flex" : "none";
      const mainEl = document.getElementById("main-slot");
      if (mainEl && viewMode === "sheet") {
        mainEl.innerHTML = renderSheetView();
      }
    });
    if (wasSearchFocused) {
      qInput.focus();
      if (caretPos !== null) qInput.setSelectionRange(caretPos, caretPos);
    }
  }

  renderToast();
}

function hydrate(payload: Payload) {
  data = payload;
  if (payload.state?.prefs) {
    platform = payload.state.prefs.platform || "mac";
    activeSurface = payload.state.prefs.surface || "app";
    hideMastered = Boolean(payload.state.prefs.hideMastered);
    onlyEssentials = Boolean(payload.state.prefs.onlyEssentials);
  }
  if (payload.initialView) {
    if (payload.initialView.surface) activeSurface = payload.initialView.surface;
    if (payload.initialView.category) activeCategory = payload.initialView.category;
    if (payload.initialView.query !== undefined) searchQuery = payload.initialView.query;
    if (payload.initialView.mode) viewMode = payload.initialView.mode;
  }
  if (viewMode === "drill") nextDrillCard();
  else render();
}

// Event delegation for all buttons
document.addEventListener("click", (ev) => {
  const target = (ev.target as HTMLElement)?.closest<HTMLElement>("[data-act]");
  if (!target) return;
  const act = target.dataset.act;
  const val = target.dataset.val || "";
  const id = target.dataset.id || "";

  if (act === "modal-close-bg" && ev.target !== target) return;

  switch (act) {
    case "surface":
      setSurfacePref(val as Surface);
      break;
    case "mode":
      viewMode = val as "sheet" | "drill";
      if (viewMode === "drill") nextDrillCard();
      else render();
      break;
    case "platform":
      setPlatformPref(val as "mac" | "other");
      break;
    case "cat":
      activeCategory = val;
      render();
      break;
    case "clear-search":
      searchQuery = "";
      render();
      break;
    case "reset-filters":
      searchQuery = "";
      activeCategory = "All";
      onlyEssentials = false;
      hideMastered = false;
      if (data) {
        data.state.prefs.onlyEssentials = false;
        data.state.prefs.hideMastered = false;
      }
      render();
      void persistMutation("set_prefs", { onlyEssentials: false, hideMastered: false });
      break;
    case "toggle-essentials":
      toggleOnlyEssentials();
      break;
    case "toggle-hide-mastered":
      toggleHideMastered();
      break;
    case "pin":
      togglePin(id);
      break;
    case "master":
      toggleMastered(id);
      break;
    case "edit": {
      const item = data?.shortcuts.find((s) => s.id === id);
      if (item) {
        modalMode = { type: "edit", item };
        render();
      }
      break;
    }
    case "open-add":
      modalMode = { type: "add" };
      render();
      break;
    case "modal-close":
    case "modal-close-bg":
      modalMode = null;
      render();
      break;
    case "modal-save-edit": {
      const macStr = (document.getElementById("m-mac") as HTMLInputElement)?.value || "";
      const otherStr = (document.getElementById("m-other") as HTMLInputElement)?.value || "";
      const macKeys = parseKeyString(macStr);
      const otherKeys = parseKeyString(otherStr);
      if (macKeys.length === 0 && otherKeys.length === 0) {
        showToast("Enter at least one key");
        return;
      }
      modalMode = null;
      showToast("Saved custom binding");
      void persistMutation("set_override", {
        id,
        mac: macKeys.length ? macKeys : otherKeys,
        other: otherKeys.length ? otherKeys : macKeys,
      });
      break;
    }
    case "modal-reset":
      modalMode = null;
      showToast("Reset to default");
      void persistMutation("reset_override", { id });
      break;
    case "modal-delete":
      modalMode = null;
      showToast("Deleted custom shortcut");
      void persistMutation("delete_custom", { id });
      break;
    case "modal-save-add": {
      const title = ((document.getElementById("m-title") as HTMLInputElement)?.value || "").trim();
      const desc = ((document.getElementById("m-desc") as HTMLInputElement)?.value || "").trim();
      const cat = ((document.getElementById("m-cat") as HTMLInputElement)?.value || "Custom").trim() || "Custom";
      const macKeys = parseKeyString((document.getElementById("m-mac") as HTMLInputElement)?.value || "");
      const otherKeys = parseKeyString((document.getElementById("m-other") as HTMLInputElement)?.value || "");
      if (!title || (macKeys.length === 0 && otherKeys.length === 0)) {
        showToast("Title and at least one key binding are required");
        return;
      }
      modalMode = null;
      showToast("Added custom shortcut");
      void persistMutation("add_custom", {
        surface: activeSurface,
        category: cat,
        title,
        description: desc || "Custom shortcut",
        mac: macKeys.length ? macKeys : otherKeys,
        other: otherKeys.length ? otherKeys : macKeys,
      });
      break;
    }
    case "drill-scope":
      drillScope = val as "focus" | "essential" | "all";
      nextDrillCard();
      break;
    case "drill-style":
      drillStyle = val as "quiz" | "flash";
      drillAnsweredId = null;
      drillFlashRevealed = false;
      render();
      break;
    case "quiz-pick":
      if (drillItem && drillAnsweredId === null) {
        answerDrill(id === drillItem.id, id);
      }
      break;
    case "drill-next":
      nextDrillCard();
      break;
    case "flash-reveal":
      drillFlashRevealed = true;
      render();
      break;
    case "flash-grade": {
      const ok = target.dataset.ok === "1";
      answerDrill(ok);
      nextDrillCard();
      break;
    }
  }
});

// Safe keyboard conveniences inside the iframe (only bare `/` and `Escape`)
document.addEventListener("keydown", (ev) => {
  if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
  const tag = (document.activeElement?.tagName || "").toLowerCase();
  const isTyping = tag === "input" || tag === "textarea";
  if (ev.key === "Escape") {
    if (modalMode) {
      modalMode = null;
      render();
    } else if (searchQuery) {
      searchQuery = "";
      render();
    }
    return;
  }
  if (!isTyping && ev.key === "/" && viewMode === "sheet" && !modalMode) {
    ev.preventDefault();
    const qInput = document.getElementById("q") as HTMLInputElement | null;
    qInput?.focus();
  }
});

// Register MCP App handlers BEFORE connect()
app.ontoolresult = (result) => {
  const sc = (result as { structuredContent?: Payload })?.structuredContent;
  if (sc && Array.isArray(sc.shortcuts)) {
    hydrate(sc);
  }
};

app.onhostcontextchanged = (ctx) => {
  applyContext(ctx);
};

async function boot() {
  render();
  try {
    await app.connect();
    applyContext(app.getHostContext());
    if (!data && app.getHostCapabilities()?.serverTools) {
      const res = await app.callServerTool({ name: "shortcuts_get_state", arguments: {} });
      const sc = (res as { structuredContent?: Payload })?.structuredContent;
      if (sc && Array.isArray(sc.shortcuts)) {
        hydrate(sc);
      }
    }
  } catch (err) {
    console.error("MCP App connect failed", err);
  }
}

void boot();
