window.DEMO_HANDLERS.command = (data, { clone, iso, notice }) => {
  const { atlas, analytics, burn, sessions, schemas, texts } = data;
  const defaults = clone(atlas.autoRoutes);
  const audit = atlas.dictationAudit;
  const routes = () => atlas.autoRoutes;
  const windowKey = (days, hours) => (hours ? hours + "h" : days ? days + "d" : "all");

  function tokens({ days = 0, hours = 0, host = "all", surface = "all" }) {
    const found = burn[[host, surface, windowKey(days, hours)].join("|")];
    if (!found) {
      notice("The demo filters by computer or by surface, not both at once.");
      throw new Error("Pick one filter at a time in the demo.");
    }
    return found;
  }

  function usage({ days = 0, host = "all" }) {
    return analytics[host + "|" + days] || analytics["all|0"];
  }

  function matches(prompt) {
    const text = String(prompt || "").trim();
    if (!text || !routes().enabled) return [];
    const typed = new Set([...text.toLowerCase().matchAll(/(?:^|\s)\/([a-z0-9_-]+)/g)].map((m) => m[1]));
    const out = [];
    for (const rule of routes().rules) {
      if (!rule.enabled || typed.has(rule.skill) || out.some((m) => m.skill === rule.skill)) continue;
      if (rule.max_prompt_chars && text.length > rule.max_prompt_chars) continue;
      const pattern = rule.patterns.find((p) => new RegExp(p.replace(/^\(\?i\)/, ""), "i").test(text));
      if (pattern) out.push({ ruleId: rule.id, skill: rule.skill, label: rule.label, pattern, skillPath: "", installed: rule.installed });
    }
    return out.slice(0, 2);
  }

  function rule(id) {
    const found = routes().rules.find((r) => r.id === id);
    if (!found) throw new Error("Auto-route rule not found: " + id);
    return found;
  }

  function stamp() {
    audit.generatedAt = iso();
    audit.summary.newVocabCount = audit.vocabSuggestions.length;
    audit.summary.newReplCount = audit.replacementSuggestions.length;
    return { ok: true, audit, peers: [{ peer: "studio-win", ok: true }] };
  }

  const omni = () => atlas.omniStudio;
  const inputs = () => atlas.shortcutsAtlas;

  // These start a Gemini run, move the mouse or change a real computer, so the demo says no.
  function refuse(what) {
    throw new Error(what + " is switched off in the demo.");
  }

  function countOmni() {
    const { notes, reviewQueue, glossary, counts } = omni();
    const active = (kind) => notes.filter((n) => n.kind === kind && n.status === "active").length;
    Object.assign(counts, {
      rulesActive: active("rule"),
      rulesPaused: notes.filter((n) => n.status === "paused").length,
      todosOpen: active("todo"),
      bugsOpen: active("bug"),
      openTotal: active("todo") + active("bug"),
      resolved: notes.filter((n) => n.status === "done").length,
      total: notes.length,
      reviewQueue: reviewQueue.length,
      glossaryTerms: glossary.entries.length,
      glossaryTotal: glossary.entries.length,
    });
    glossary.activeCount = glossary.totalCount = glossary.entries.length;
    omni().ruleHealth.activeCount = counts.rulesActive;
    return omni();
  }

  function addNote(note) {
    const letter = { rule: "R", todo: "T", bug: "B" }[note.kind] || "N";
    const saved = {
      kind: "rule", area: "general", priority: "P2", bad_behavior: "", resolution: "", source: "demo", ...note,
      id: letter + String(omni().notes.length + 1).padStart(3, "0"), status: "active", created_at: iso(), updated_at: iso(), effectivenessState: "untested", estTokens: 24,
    };
    omni().notes.unshift(saved);
    return { ok: true, saved, omniStudio: countOmni() };
  }

  function shortcut(id) {
    const found = inputs().shortcuts.find((s) => s.id === id);
    if (!found) throw new Error("Shortcut not found: " + id);
    return found;
  }

  function countInputs() {
    const list = inputs().shortcuts;
    inputs().pinnedShortcuts = list.filter((s) => s.pinned);
    Object.assign(inputs().summary, { totalShortcuts: list.length, pinnedCount: inputs().pinnedShortcuts.length, masteredCount: list.filter((s) => s.mastered).length });
    return inputs();
  }

  return {
    open_command_deck: (args) => ({ ...atlas, analytics: usage(args), tokenBurn: burn["all|all|all"] }),
    atlas_analytics: (args) => ({
      analytics: usage(args),
      peerSyncResult: args.sync_peers ? { peers: [{ peer: "studio-win", ok: true, newImported: 0 }] } : null,
    }),
    atlas_token_burn: (args) => {
      if (args.action === "cache_forensics") return { ok: true, cacheForensics: atlas.cacheForensics };
      if (args.action === "harness_advisor") return { ok: true, harnessAdvisor: atlas.harnessAdvisor };
      if (args.action === "harness_audit" || args.action === "synthesize") refuse("The Gemini usage review");
      if (args.action === "session") {
        const sessionDetail = sessions[args.conversation_id];
        if (!sessionDetail) throw new Error("No token history for this session.");
        return { ok: true, sessionDetail };
      }
      const synced = args.action === "sync_peers" || args.sync_peers;
      return { ok: true, tokenBurn: tokens(args), cacheForensics: atlas.cacheForensics, harnessAdvisor: atlas.harnessAdvisor, peerSyncResult: synced ? { peers: [{ peer: "studio-win", ok: true, newEvents: 0, pushedEvents: 0 }] } : null };
    },
    atlas_inspect: ({ kind, target }) => {
      if (kind === "mcp_tool") {
        const key = Object.keys(schemas).find((k) => k === target || k.endsWith("/" + target));
        if (key) return { kind, server: key.split("/")[0], schema: schemas[key] };
      } else if (kind === "plugin") {
        const plugin = atlas.plugins.find((p) => p.name === target || p.dir === target);
        if (plugin) return { kind, plugin, skills: atlas.skills.filter((s) => s.plugin === plugin.name) };
      } else {
        const name = String(target).replace(/^\//, "");
        const row = kind === "skill" ? atlas.skills.find((s) => s.name === name || s.slash === "/" + name) : null;
        const text = texts[kind + ":" + (row ? row.name : target)];
        if (text) return text;
      }
      throw new Error("Not found: " + target);
    },
    atlas_autoroute_manage: (args) => {
      switch (args.action) {
        case "mine":
          return { ok: true, routeMiner: { summary: { missedEarlyReads: 0, evictedRescues: 0, falsePositives: 0, pendingProposals: 0, promptsScanned: 186 }, proposals: [] } };
        case "accept_proposal":
        case "dismiss_proposal":
          return { ok: true, autoRoutes: routes() };
        case "test":
          return { ok: true, prompt: args.prompt, matches: matches(args.prompt), globalEnabled: routes().enabled };
        case "set_global":
          routes().enabled = !!args.enabled;
          break;
        case "toggle":
          rule(args.rule_id).enabled = !!args.enabled;
          break;
        case "delete":
          rule(args.rule_id);
          routes().rules = routes().rules.filter((r) => r.id !== args.rule_id);
          break;
        case "reset":
          atlas.autoRoutes = clone(defaults);
          break;
        case "upsert": {
          for (const p of args.patterns) new RegExp(p, "i");
          const id = args.skill.toLowerCase().replace(/[^a-z0-9_-]+/g, "-");
          const entry = {
            ...args,
            id,
            enabled: true,
            examples: String(args.examples || "").split(",").map((x) => x.trim()).filter(Boolean),
            notes: "Custom natural-language auto-routing rule.",
            installed: atlas.skills.some((s) => s.name === args.skill),
            iconKey: "kind:skill",
            totalUses: 0,
            autoRoutedUses: 0,
            lastUsedAt: "",
          };
          routes().rules = [entry, ...routes().rules.filter((r) => r.id !== id)];
          break;
        }
      }
      return { ok: true, autoRoutes: routes() };
    },
    atlas_pulse_advisor: (args) => (args.action === "run" ? refuse("The Gemini advisor") : { ok: true, advisor: { status: "idle" } }),
    atlas_jit_manage: (args) => {
      if (args.action === "rule_diet_audit") return { ok: true, ruleDiet: atlas.ruleDiet };
      if (args.action === "rule_diet_run") refuse("The Gemini rule review");
      if (args.action === "convert_to_jit") return { ok: true, plugin: args.plugin, enabled: false };
      return { ok: true, removed: args.server };
    },
    atlas_system_inventory: (args) => {
      const inv = atlas.systemInventory;
      if (args.action === "run_advisor") refuse("The Gemini script review");
      if (args.action === "triage_diagnose") refuse("The Gemini diagnosis");
      if (args.action === "triage_remediate") {
        inv.services.forEach((s) => s.name === args.unit && Object.assign(s, { state: "running", result: "success", execMainStatus: 0 }));
        inv.failedTriage = inv.failedTriage.filter((t) => t.unit !== args.unit);
        const failed = inv.services.filter((s) => s.state === "failed").map((s) => s.name);
        Object.assign(inv.summary, { failedServiceCount: failed.length, failedServiceNames: failed });
      }
      return { ok: true, systemInventory: inv, icons: {} };
    },
    atlas_shortcuts: (args) => {
      const action = args.action;
      if (action === "toggle_pin" || action === "toggle_mastered") {
        const key = action === "toggle_pin" ? "pinned" : "mastered";
        const item = shortcut(args.shortcut_id);
        item[key] = !item[key];
      } else if (action === "add_custom") {
        inputs().shortcuts.unshift({
          id: "custom." + inputs().shortcuts.length, layer: "personal", category: "Custom Personal Notes", title: args.title, description: args.description || "", keys: args.keys,
          command: "", source: "custom", essential: false, pinned: false, mastered: false, appGroup: "global_default", appIcon: "app:global_default",
        });
      } else if (action === "delete_custom") {
        shortcut(args.shortcut_id);
        inputs().shortcuts = inputs().shortcuts.filter((s) => s.id !== args.shortcut_id);
      } else if (action === "save_mouse_bind") {
        inputs().mouseProfiles.profiles[args.app_profile].bindings[args.slot_key] = args.action_spec;
      } else if (action === "save_hw_profile") {
        if (args.auto_switch !== undefined) inputs().hwProfiles.autoSwitchHardware = !!args.auto_switch;
      } else if (action === "apply_hw_profile") {
        const { dpi, pollingRate } = inputs().hwProfiles.profiles[args.app_profile] || inputs().hwProfiles.profiles.default;
        return { ok: true, applied: { dpi, pollingRate } };
      } else if (action === "start_practice" || action === "stop_practice") {
        const active = action === "start_practice";
        inputs().trainer.practiceLease = { active, remainingMin: active ? args.minutes || 30 : 0 };
        inputs().summary.practiceLeaseActive = active;
      } else if (action === "start_ergonomics_coach") refuse("The Gemini coach");
      return { ok: true, shortcutsAtlas: countInputs(), icons: {} };
    },
    atlas_omni_studio: (args) => {
      const o = omni();
      const take = (id) => {
        const item = o.reviewQueue.find((q) => q.id === id);
        o.reviewQueue = o.reviewQueue.filter((q) => q.id !== id);
        return item;
      };
      switch (args.action) {
        case "add_note":
          return addNote({ kind: args.kind, title: args.title, good_behavior: args.good_behavior, bad_behavior: args.bad_behavior, area: args.area, priority: args.priority });
        case "update_note":
          if (args.status === "delete") o.notes = o.notes.filter((n) => n.id !== args.note_id);
          else o.notes.forEach((n) => n.id === args.note_id && (n.status = args.status));
          break;
        case "accept_queue": {
          const item = take(args.queue_id);
          if (item) return addNote({ ...item });
          break;
        }
        case "dismiss_queue":
          take(args.queue_id);
          break;
        case "add_glossary":
          o.glossary.entries.unshift({ term: args.term, aliases: String(args.aliases || "").split(",").map((a) => a.trim()).filter(Boolean), source: "omni", removable: true, active: true, rank: 1 });
          o.glossary.entries.forEach((e, i) => (e.rank = i + 1));
          return { ok: true, savedTerm: args.term, omniStudio: countOmni() };
        case "delete_glossary":
          o.glossary.entries = o.glossary.entries.filter((e) => e.term !== args.term);
          break;
        case "save_drill":
          o.drills.push({ id: "D" + String(o.drills.length + 1).padStart(3, "0"), area: args.area || "general", title: args.title || "Replay: " + (args.tool || "tool"), bad_behavior: args.bad_behavior || args.sample || "" });
          break;
        case "status":
        case "sync_peer":
        case "clear_audit_job":
          break;
        case "capture_screen":
        case "interact_screen":
        case "control":
          refuse("Seeing or controlling a screen");
        default:
          refuse("This voice assistant run");
      }
      return { ok: true, omniStudio: countOmni() };
    },
    atlas_dictation_audit: (args) => {
      const s = audit.summary;
      const extra = { hexAnnotate: atlas.hexAnnotate, sayItOnce: atlas.sayItOnce };
      if (args.action === "status") return { ok: true, audit, ...extra };
      if (args.action === "say_it_once_tdd") return { ok: true, existingPassed: 5, existingTotal: 5 };
      if (args.action === "say_it_once_apply") {
        atlas.sayItOnce.bundles = atlas.sayItOnce.bundles.filter((b) => b.id !== args.bundle.id);
        Object.assign(atlas.sayItOnce, { bundleCount: atlas.sayItOnce.bundles.length, appliedCount: atlas.sayItOnce.appliedCount + 1 });
        return { ok: true, appliedLanes: args.bundle.lanes, sayItOnce: atlas.sayItOnce };
      }
      if (args.action === "annotate_inspect") return { ok: true, capture: { ...atlas.hexAnnotate.captures[0], summary: atlas.hexAnnotate.captures[0].summaryExcerpt } };
      if (["sandbox_trace", "run_transform_tests", "record_drill", "annotate_route", "annotate_compile", "say_it_once_compile"].includes(args.action)) refuse("This voice check");
      if (args.action === "add_vocab") {
        audit.vocabSuggestions = audit.vocabSuggestions.filter((v) => v.term !== args.term);
        s.vocabCount += 1;
        audit.parity.hosts.forEach((h) => (h.vocabCount += 1));
      } else if (args.action === "add_replacement") {
        audit.replacementSuggestions = audit.replacementSuggestions.filter((r) => r.matchedPhrase !== args.matched_phrase);
        s.replacementsCount += 1;
        audit.parity.hosts.forEach((h) => (h.replacementsCount += 1));
      } else if (args.action === "sync_parity") {
        const [first, ...rest] = audit.parity.hosts;
        rest.forEach((h) => Object.assign(h, { vocabCount: first.vocabCount, modesCount: first.modesCount, replacementsCount: first.replacementsCount }));
        Object.assign(audit.parity, { aligned: true, parityPct: 100, diffs: [] });
        Object.assign(s, { parityAligned: true, parityPct: 100, healthScore: 100 });
        audit.hygieneChecks.forEach((c) => c.id === "modes_configured" && Object.assign(c, { ok: true, value: "3 modes" }));
        audit.coachingTips = audit.coachingTips.filter((t) => t.severity !== "high");
      }
      return { ...stamp(), ...extra };
    },
  };
};
