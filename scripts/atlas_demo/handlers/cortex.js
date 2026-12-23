window.DEMO_HANDLERS.cortex = (data, { clone, iso, dataUri }) => {
  const { hub, memories, graph, reports, report_bodies, transcripts, x_list } = data;
  const posts = data.x_items;
  const stamp = () => iso().slice(0, 19).replace("T", " ");
  const lower = (v) => JSON.stringify(v).toLowerCase();
  const wordsOf = (q) => String(q || "").toLowerCase().split(/[^\p{L}\p{N}-]+/u).filter(Boolean);
  const hit = (row, words) => words.every((w) => lower(row).includes(w));
  const live = (m) => m.superseded_by === null;
  const tally = (rows) => rows.reduce((sum, key) => ({ ...sum, [key]: (sum[key] || 0) + 1 }), {});
  const page = (rows, { limit = 60, offset = 0 }) => rows.slice(offset, offset + limit);
  const nodes = new Map(graph.nodes.map((n) => [n.id, n]));
  const edges = graph.edges;
  let nextId = 1000;

  function memory(id) {
    const found = memories.find((m) => m.id === Number(id));
    if (!found) throw new Error("Memory not found");
    return found;
  }

  function store(fields) {
    const row = {
      ...clone(memories[0]), id: ++nextId, uuid: "demo-" + nextId, category: "fact", memory_tier: "project", title: "", content: "", tags: "", importance: 3, workspace_hint: "",
      superseded_by: null, recall_count: 0, last_recalled_at: null, valid_from: null, valid_until: null, created_at: stamp(), updated_at: stamp(), ...fields, pinned: fields.pinned ? 1 : 0,
    };
    memories.push(row);
    return row;
  }

  function degrees() {
    for (const n of nodes.values()) Object.assign(n, { degree: 0, in_degree: 0, out_degree: 0, neighbors_preview: [] });
    for (const e of edges.filter((x) => !x.valid_until)) {
      const [from, to] = [nodes.get(e.subject), nodes.get(e.object)];
      from.degree++; from.out_degree++; to.degree++; to.in_degree++;
      if (from.neighbors_preview.length < 4) from.neighbors_preview.push(to.id);
      if (to.neighbors_preview.length < 4) to.neighbors_preview.push(from.id);
    }
    return [...nodes.values()].sort((a, b) => b.degree - a.degree || a.id.localeCompare(b.id));
  }

  function snapshot() {
    const active = memories.filter(live);
    const ranked = degrees();
    Object.assign(hub.stats, { tier_counts: tally(active.map((m) => m.memory_tier)), category_counts: tally(active.map((m) => m.category)), top_hubs: ranked.slice(0, 12).map((n) => ({ name: n.id, degree: n.degree })) });
    Object.assign(hub.stats.counts, {
      memories_active: active.length,
      memories_superseded: memories.length - active.length,
      memories_pinned: active.filter((m) => m.pinned).length,
      memories_core: active.filter((m) => m.memory_tier === "core").length,
      entities: nodes.size,
      relations_active: edges.filter((e) => !e.valid_until).length,
      relations_historical: edges.filter((e) => e.valid_until).length,
      intents_active: hub.intents.filter((i) => i.status === "active").length,
      intents_total: hub.intents.length,
    });
    return hub;
  }

  function graphView({ include_historical, collapse_reports, entity_type, predicate, focus_entity, hops = 2, min_degree = 0 }) {
    const ranked = degrees();
    const all = edges.filter((e) => include_historical || !e.valid_until);
    let shown = all.filter((e) => {
      const types = [nodes.get(e.subject).type, nodes.get(e.object).type];
      return (!predicate || e.predicate === predicate) && (!entity_type || types.includes(entity_type)) && !(collapse_reports && types.includes("report"));
    });
    const focus = String(focus_entity || "").trim().toLowerCase();
    const seeds = focus ? ranked.filter((n) => n.id.toLowerCase().includes(focus)).map((n) => n.id) : [];
    if (focus) {
      const keep = new Set(seeds);
      for (let i = 0; i < Math.max(1, Math.min(hops, 3)); i++) {
        const edge = [...keep];
        for (const e of shown) {
          if (edge.includes(e.subject)) keep.add(e.object);
          if (edge.includes(e.object)) keep.add(e.subject);
        }
      }
      shown = shown.filter((e) => keep.has(e.subject) && keep.has(e.object));
    }
    const candidates = new Set(shown.flatMap((e) => [e.subject, e.object]));
    let effective = 0;
    if (min_degree > 1 && !focus) {
      const core = shown.filter((e) => nodes.get(e.subject).degree >= min_degree && nodes.get(e.object).degree >= min_degree);
      if (core.length >= 2 && new Set(core.flatMap((e) => [e.subject, e.object])).size >= 4) [shown, effective] = [core, min_degree];
    }
    const used = new Set([...shown.flatMap((e) => [e.subject, e.object]), ...seeds]);
    const counts = (keys) => Object.entries(tally(keys)).map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
    return {
      total_nodes: nodes.size, total_edges: all.length, candidate_nodes: candidates.size, shown_nodes: used.size, shown_edges: shown.length,
      effective_min_degree: effective, hidden_leaf_count: effective ? candidates.size - used.size : 0,
      predicates: counts(all.map((e) => e.predicate)), entity_types: counts(ranked.map((n) => n.type)),
      top_hubs: ranked.slice(0, 14).map(({ id, type, degree }) => ({ id, type, degree })),
      entity_index: ranked.map(({ id, type, degree, summary }) => ({ id, type, degree, summary })),
      nodes: ranked.filter((n) => used.has(n.id)), edges: shown,
    };
  }

  function dossier({ entity, action, edge_id, entity_type, summary, aliases }) {
    const node = nodes.get(entity);
    if (action === "update_entity" && node) Object.assign(node, { type: entity_type || node.type, summary, aliases, updated_at: stamp() });
    if (action === "invalidate_edge") edges.find((e) => e.id === edge_id).valid_until = iso().slice(0, 10);
    const byState = (a, b) => Boolean(a.valid_until) - Boolean(b.valid_until);
    return {
      entity: node ? { name: node.id, entity_type: node.type, summary: node.summary, aliases: node.aliases, updated_at: node.updated_at } : { name: entity, entity_type: "entity", summary: "", aliases: "" },
      outgoing: edges.filter((e) => e.subject === entity).sort(byState),
      incoming: edges.filter((e) => e.object === entity).sort(byState),
      related_memories: memories.filter((m) => live(m) && hit(m, wordsOf(entity))).slice(0, 12),
      related_reports: reports.items.filter((r) => hit([r, report_bodies[r.id]?.content], wordsOf(entity))),
    };
  }

  const xStats = () => {
    const s = x_list.stats;
    const rows = Object.values(posts);
    for (const state of ["inbox", "triaged", "actioned"]) s.totals[state] = hub.x_research[state] = rows.filter((p) => p.action_status === state).length;
    return s;
  };

  return {
    open_cortex_hub: snapshot,
    cortex_ui_memories: (args) => {
      if (args.memory_ids) return { ok: true, memories: args.memory_ids.map(memory) };
      if (args.memory_id) {
        const m = memory(args.memory_id);
        const ref = (x) => ({ id: x.id, title: x.title, updated_at: x.updated_at });
        const newer = memories.find((x) => x.id === m.superseded_by);
        return { ok: true, memory: m, superseded_by_ref: newer ? ref(newer) : null, supersedes_refs: memories.filter((x) => x.superseded_by === m.id).map(ref) };
      }
      const words = wordsOf(args.query);
      const tiers = ["core", "project", "working", "episodic"];
      const rows = memories.filter((m) => (args.include_superseded || live(m)) && (!args.category || m.category === args.category) && (!args.tier || m.memory_tier === args.tier) && (!args.workspace || m.workspace_hint === args.workspace) && (!args.pinned_only || m.pinned) && hit(m, words));
      const newest = (a, b) => b.updated_at.localeCompare(a.updated_at);
      const order = {
        updated: newest,
        recalled: (a, b) => b.recall_count - a.recall_count,
        importance: (a, b) => b.importance - a.importance || newest(a, b),
      }[args.sort] || ((a, b) => tiers.indexOf(a.memory_tier) - tiers.indexOf(b.memory_tier) || b.pinned - a.pinned || b.importance - a.importance || newest(a, b));
      const spaces = tally(memories.filter((m) => live(m) && m.workspace_hint).map((m) => m.workspace_hint));
      return {
        total_active: memories.filter(live).length, total_all: memories.length, matched: rows.length, offset: args.offset || 0, limit: args.limit || 60,
        workspaces: Object.entries(spaces).map(([name, count]) => ({ name, count })), items: page(rows.sort(order), args),
      };
    },
    cortex_ui_memory_mutate: ({ action, memory_id, ...fields }) => {
      const m = memory(memory_id);
      if (action === "supersede") {
        const next = store({ ...m, ...fields, id: ++nextId, superseded_by: null, recall_count: 0, created_at: stamp(), updated_at: stamp() });
        Object.assign(m, { superseded_by: next.id, pinned: 0 });
        return { ok: true, action, old_id: m.id, new_id: next.id };
      }
      if (action === "toggle_pin") m.pinned = m.pinned ? 0 : 1;
      if (action === "set_tier") m.memory_tier = fields.memory_tier;
      if (action === "archive") Object.assign(m, { superseded_by: -1, pinned: 0 });
      if (action === "restore") m.superseded_by = null;
      if (action === "update") Object.assign(m, fields, { pinned: Number(fields.pinned ?? m.pinned) });
      m.updated_at = stamp();
      return { ok: true, action, memory: m };
    },
    memory_store: (args) => ({ stored_id: store(args).id, memory_tier: args.memory_tier || "project", superseded: null }),
    cortex_ui_graph: graphView,
    cortex_ui_entity_dossier: dossier,
    kg_upsert_relation: ({ subject, predicate, object, subject_type, object_type, notes = "" }) => {
      for (const [id, type] of [[subject, subject_type], [object, object_type]]) {
        if (!nodes.has(id)) nodes.set(id, { ...clone(graph.nodes[0]), id, type: type || "concept", raw_type: type || "concept", summary: "", aliases: "", top_predicates: [predicate], report_count: 0, updated_at: stamp() });
      }
      const edge = { ...clone(edges[0]), id: ++nextId, subject, predicate, object, notes, valid_from: null, valid_until: null, created_at: stamp() };
      edges.unshift(edge);
      return { ok: true, relation: edge };
    },
    cortex_ui_reports: (args) => {
      const rows = reports.items.filter((r) => (!args.host || r.host === args.host) && (!args.doc_type || r.doc_type === args.doc_type) && hit([r, report_bodies[r.id]?.content], wordsOf(args.query)));
      return { ...reports, matched: rows.length, offset: args.offset || 0, items: page(rows, args) };
    },
    cortex_ui_read_artifact: ({ artifact_id }) => report_bodies[artifact_id],
    cortex_ui_transcripts: (args) => {
      const rows = transcripts.items.filter((t) => hit(t, wordsOf(args.query)));
      return { total: transcripts.total, matched: rows.length, items: page(rows, args) };
    },
    cortex_ui_omnibox: ({ query }) => {
      const words = wordsOf(query);
      if (!words.length) return { query, memories: [], entities: [], relations: [], artifacts: [], transcripts: [], routines: [], intents: [], x_research: [] };
      const ranked = degrees();
      return {
        query,
        memories: memories.filter((m) => live(m) && hit(m, words)).slice(0, 6),
        entities: ranked.filter((n) => hit([n.id, n.summary], words)).slice(0, 8).map((n) => ({ name: n.id, ppr: n.degree / (2 * edges.length) })),
        relations: edges.filter((e) => hit([e.subject, e.predicate, e.object, e.notes], words)).slice(0, 6),
        artifacts: reports.items.filter((r) => hit([r, report_bodies[r.id]?.content], words)),
        transcripts: transcripts.items.filter((t) => hit(t, words)),
        routines: hub.routines.filter((r) => hit(r, words)),
        intents: hub.intents.filter((i) => hit([i.title, i.directive], words)),
        x_research: Object.values(posts).filter((p) => hit([p.text, p.my_note, p.auto_tags], words)).map((p) => ({ tweet_id: p.tweet_id, my_emojis: p.my_emojis, streams: p.streams, action_status: p.action_status, signal_score: p.signal_score, created_at: p.created_at.slice(0, 10), headline: p.my_note || p.text })),
      };
    },
    cortex_ui_visual_guide: async () => ({
      ok: true,
      diagrams: await Promise.all([
        ["architecture", "How a memory is made and used", "From conversation to stored memory to the next session."],
        ["taxonomy", "Where does information belong?", "Core rules, project facts, goals, routines and graph links."],
        ["retrieval", "How Cortex finds a memory", "Keyword, meaning and graph search, combined into one ranking."],
        ["viewports", "Layouts from phone to large screen", "How the hub adapts to the space it has."],
      ].map(async ([id, title, caption]) => ({ id, title, caption, data_uri: await dataUri("media/guide_" + id + ".webp") }))),
    }),
    intent_manage: (args) => {
      if (args.action === "create") {
        const intent = { ...clone(hub.intents[0]), id: ++nextId, title: args.title, directive: args.directive, cadence_hint: args.cadence_hint, priority: args.priority, status: "active", events: [], created_at: stamp(), updated_at: stamp(), last_checked_at: null };
        hub.intents.unshift(intent);
        return { ok: true, intent_id: intent.id };
      }
      const intent = hub.intents.find((i) => i.id === args.intent_id);
      if (args.action === "update_status") intent.status = args.status;
      if (args.action === "log_event") {
        intent.events.unshift({ id: ++nextId, intent_id: intent.id, event_type: args.event_type, summary: args.summary, status: "logged", created_at: stamp() });
        intent.last_checked_at = stamp();
      }
      return { ok: true, intent_id: intent.id };
    },
    profile_doc: ({ doc_name, content }) => {
      hub.docs[doc_name] = content;
      hub.doc_etags[doc_name] = "demo-" + ++nextId;
      const meta = hub.stats.docs_meta[doc_name];
      Object.assign(meta, { chars: content.length, raw_chars: content.length, pct: Math.round((1000 * content.length) / meta.cap) / 10, will_trim: content.length > meta.cap, near_cap: content.length > meta.cap * 0.9, etag: hub.doc_etags[doc_name] });
      hub.stats.docs_chars[doc_name] = content.length;
      return { ok: true, doc_name, etag: hub.doc_etags[doc_name], chars: content.length };
    },
    cortex_dream: ({ demote_stale_pins }) => {
      if (demote_stale_pins) for (const m of memories) if (m.pinned && m.memory_tier !== "core") m.pinned = 0;
      hub.dream_runs.unshift({ ...clone(hub.dream_runs[0]), id: ++nextId, started_at: stamp(), finished_at: stamp() });
      hub.stats.last_dream = hub.dream_runs[0];
      return { ok: true, vault: { files_written: memories.filter(live).length, git_commit: "" } };
    },
    cortex_sync: () => ({ ok: true, peers: [{ peer: "studio-win", ok: true }] }),
    artifact_scan: () => ({ ok: true, indexed: 0, total: reports.total }),
    routine_promote_to_skill: ({ slug }) => ({ ok: true, slug }),
    cortex_ui_x_research: (args) => {
      if (args.tweet_id) return posts[args.tweet_id] ? { ok: true, available: true, item: posts[args.tweet_id] } : { ok: false, available: true, error: "Post not found" };
      const rows = Object.values(posts).filter((p) =>
        (!args.stream || args.stream === "all" || p.streams.includes(args.stream)) && (!args.action_status || args.action_status === "all" || p.action_status === args.action_status) && (!args.emoji || p.my_emojis.includes(args.emoji)) &&
        (!args.tag || p.auto_tags.includes(args.tag)) && (!args.domain || p.domains.includes(args.domain)) && (!args.has_note || p.my_note) && p.signal_score >= (args.min_signal || 0) && hit([p.text, p.my_note, p.author_name, p.auto_tags], wordsOf(args.query)));
      const order = { signal: (a, b) => b.signal_score - a.signal_score, oldest: (a, b) => a.created_at.localeCompare(b.created_at) }[args.sort] || ((a, b) => b.created_at.localeCompare(a.created_at));
      return { ok: true, available: true, matched: rows.length, offset: args.offset || 0, limit: args.limit || 40, emoji_filter: args.emoji || "", items: page(rows.sort(order), args), stats: xStats() };
    },
    cortex_ui_x_research_mutate: (args) => {
      if (args.action === "export_vault") return { ok: true, monthly_files: 1, items: Object.keys(posts).length };
      const post = posts[args.tweet_id];
      if (args.action === "promote_memory") {
        if (post.cortex_memory_id) return { ok: true, action: args.action, memory_id: post.cortex_memory_id, already_promoted: true, item: post };
        const m = store({ title: "Post by " + post.author_name + ": " + post.text.slice(0, 60), content: post.text + (post.my_note ? "\n\nNote: " + post.my_note : ""), tags: ["x-research", ...post.auto_tags].join(",") });
        post.cortex_memory_id = m.id;
        if (post.action_status === "inbox") post.action_status = "triaged";
        return { ok: true, action: args.action, memory_id: m.id, title: m.title, item: post };
      }
      for (const key of ["action_status", "action_priority", "action_notes", "linked_project"]) if (args[key] !== undefined) post[key] = args[key];
      post.auto_tags = [...new Set([...post.auto_tags, ...(args.add_tags || [])])];
      return { ok: true, action: "triage", updated: [post.tweet_id], item: post };
    },
  };
};
