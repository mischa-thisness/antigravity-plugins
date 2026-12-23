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

  return {
    open_command_deck: (args) => ({ ...atlas, analytics: usage(args), tokenBurn: burn["all|all|all"] }),
    atlas_analytics: (args) => ({
      analytics: usage(args),
      peerSyncResult: args.sync_peers ? { peers: [{ peer: "studio-win", ok: true, newImported: 0 }] } : null,
    }),
    atlas_token_burn: (args) => {
      if (args.action === "session") {
        const sessionDetail = sessions[args.conversation_id];
        if (!sessionDetail) throw new Error("No token history for this session.");
        return { ok: true, sessionDetail };
      }
      const synced = args.action === "sync_peers" || args.sync_peers;
      return { ok: true, tokenBurn: tokens(args), peerSyncResult: synced ? { peers: [{ peer: "studio-win", ok: true, newEvents: 0, pushedEvents: 0 }] } : null };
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
    atlas_dictation_audit: (args) => {
      const s = audit.summary;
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
      return stamp();
    },
  };
};
