window.DEMO_HANDLERS.life = (data, { now, iso, notice }) => {
  const { state, events, previews, runs, transactions, scan } = data;
  const fin = state.finance;
  const hub = state.privacy_hub;
  const OPEN = ["open", "in_progress", "blocked", "waiting"];
  const LIVE = ["queued", "running"];
  const HIDDEN_SLUGS = ["__inbox_clean__", "__full_sync__"];
  const template = state.actions.find((a) => a.owner === "agent").automation;
  const humanTemplate = state.actions.find((a) => a.owner === "human").automation;
  let serial = 100;
  const nextId = () => ++serial;
  const slugify = (text) => String(text).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 48) || "item-" + nextId();
  const action = (slug) => state.actions.find((a) => a.slug === slug);
  const patch = (row, from, keys) => keys.forEach((k) => from[k] !== undefined && (row[k] = from[k]));
  const count = (rows, test) => rows.filter(test).length;
  const day = (offset) => iso(now() + offset * 86400000).slice(0, 10);

  function must(row, what) {
    if (!row) throw new Error("Not found: " + what);
    return row;
  }

  function log(slug, type, detail) {
    (events[slug] ||= []).unshift({ event_id: "ev-" + nextId(), action_slug: slug, event_type: type, detail, actor: "you", created_at: iso() });
  }

  /* A pretend agent: its steps finish on a timer, so the dashboard's own polling shows it moving. */
  const plans = {
    chat: ["Read the task", "Checked the linked mail"],
    inbox_clean: ["Read the newest messages", "Sorted them", "Archived the noise"],
    call: ["Sent the task to Grok Bot", "Phone call finished"],
    default: ["Read the task and linked mail", "Did the safe steps", "Wrote the summary"],
  };

  function start(slug, playbook, instruction) {
    const live = Object.values(runs).find((r) => r.action_slug === slug && LIVE.includes(r.status));
    if (live) return live;
    const item = action(slug);
    const plan = plans[playbook] || plans.default;
    const run = {
      run_id: "run-demo-" + nextId(), action_slug: slug, action_title: item?.title || (slug === "__inbox_clean__" ? "Inbox sweep" : "Full sync"),
      playbook, execution_mode: "background", host: state.host, status: "running", pid: null, conversation_id: "", current_step: plan[0],
      result_md: "", handoff_md: "", error: "", duration_ms: null, tokens_total: null, started_at: iso(), updated_at: iso(), finished_at: "",
      is_system: HIDDEN_SLUGS.includes(slug), step_count: 1, is_missing_session: false, is_timeout: false, status_detail: plan[0],
      steps: [], has_more_output: false, user_message: instruction || "", demo: { plan, from: now() },
    };
    runs[run.run_id] = run;
    if (item && item.status === "open") item.status = "in_progress";
    if (item) log(slug, "agent_run", "Started a demo agent run");
    return run;
  }

  function finish(run) {
    const item = action(run.action_slug);
    run.status = "completed";
    run.current_step = run.status_detail = "Finished";
    run.finished_at = run.updated_at = iso();
    run.duration_ms = now() - run.demo.from;
    run.tokens_total = 18400;
    run.result_md = run.playbook === "chat"
      ? "This is a canned reply, because no model runs in the demo. With the plugin installed, your agent reads the task" + (item ? " **" + item.title + "**" : "") + " and its linked mail, then answers here."
      : "Demo run finished. With the plugin installed, your agent would do the safe steps here and stop before anything it cannot undo.";
  }

  function tick() {
    for (const run of Object.values(runs)) {
      if (!run.demo || !LIVE.includes(run.status)) continue;
      const done = Math.floor((now() - run.demo.from) / 2600);
      run.steps = run.demo.plan.slice(0, done + 1).map((label, i) => ({ ts: iso(run.demo.from + i * 2600), kind: "tool", label, state: i < done ? "DONE" : "ACTIVE" }));
      run.step_count = run.steps.length;
      run.current_step = run.status_detail = run.steps[run.steps.length - 1].label;
      if (done >= run.demo.plan.length) finish(run);
    }
  }

  function refresh() {
    tick();
    const all = Object.values(runs).sort((a, b) => LIVE.includes(b.status) - LIVE.includes(a.status) || b.started_at.localeCompare(a.started_at));
    state.agent_runs = all.map(({ demo, prompt, ...run }) => run);
    for (const a of state.actions) {
      a.latest_run = state.agent_runs.find((r) => r.action_slug === a.slug) || null;
      a.automation = { ...(a.owner === "human" ? humanTemplate : template) };
    }
    const rank = (a) => (OPEN.includes(a.status) ? 0 : a.status === "snoozed" ? 1 : 2) + a.priority + (a.due_date || "9999");
    state.actions.sort((a, b) => rank(a).localeCompare(rank(b)));
    const open = state.actions.filter((a) => OPEN.includes(a.status));
    const due = (days) => count(open, (a) => a.due_date && a.due_date >= state.today && a.due_date <= day(days));
    state.new_signals = state.new_signals.filter((s) => s.triage_status === "new");
    state.by_domain = open.reduce((sum, a) => ({ ...sum, [a.domain]: (sum[a.domain] || 0) + 1 }), {});
    const cleared = count(hub.brokers, (b) => ["suppressed", "verified_removed", "not_listed"].includes(b.status));
    const needs = count(hub.accounts, (a) => ["rotate_p0", "rotate_p1", "weak", "breached"].includes(a.rotation_status));
    Object.assign(state.kpis, {
      open_actions: open.length,
      human_only_actions: count(open, (a) => a.owner === "human"),
      agent_queue_actions: count(open, (a) => a.owner !== "human"),
      agent_ready_actions: count(open, (a) => a.owner !== "human"),
      p0_critical: count(open, (a) => a.priority === "P0"),
      overdue: count(open, (a) => a.due_date && a.due_date < state.today),
      due_72h: due(3),
      due_14d: due(14),
      done_actions: count(state.actions, (a) => a.status === "done"),
      snoozed_actions: count(state.actions, (a) => a.status === "snoozed"),
      new_signals: state.new_signals.length,
      vault_count: state.vault.length,
      running_agents: count(all, (r) => LIVE.includes(r.status)),
      needs_input_agents: count(open, (a) => a.latest_run?.status === "needs_input"),
      completed_agents: count(all, (r) => r.status === "completed" && !r.is_system),
      auto_clean_enabled: state.cleaner.config.auto_clean_enabled,
      archived_7d: count(state.cleaner.recent_items, (i) => i.status === "archived"),
      priv_brokers_cleared: cleared,
      priv_needs_rotation: needs,
      priv_unreviewed: count(hub.accounts, (a) => a.user_decision === "unreviewed"),
      priv_active_leaks: count(hub.sharing, (e) => e.status === "active"),
    });
    state.cleaner.total_archived_7d = state.kpis.archived_7d;
    const tally = (rows, key) => rows.reduce((sum, r) => ({ ...sum, [r[key]]: (sum[r[key]] || 0) + 1 }), {});
    Object.assign(hub.summary.pillar_4_broker_umbrella_coverage, { suppressed_or_removed: cleared, by_status: tally(hub.brokers, "status") });
    Object.assign(hub.summary.pillar_2_email_spam_hygiene, { by_action: tally(hub.spam_senders, "action_taken") });
    Object.assign(hub.summary.pillar_3_selective_account_removal, { by_user_decision: tally(hub.accounts, "user_decision") });
    Object.assign(hub.summary.pillar_5_data_sharing_and_osint, { active_sharing_edges: state.kpis.priv_active_leaks });
    Object.assign(hub.summary.pillar_7_password_and_1p_hygiene, { needs_rotation_total: needs, by_rotation_status: tally(hub.accounts, "rotation_status") });
    money();
  }

  function money() {
    const k = fin.kpis;
    const total = (type) => fin.accounts.filter((a) => a.type === type).reduce((sum, a) => sum + Math.abs(a.current_balance), 0);
    const invested = fin.accounts.some((a) => a.account_id === "invest") ? fin.portfolio.total_value : 0;
    k.total_investments = invested + fin.accounts.filter((a) => a.type === "investment" && a.is_manual).reduce((sum, a) => sum + a.current_balance, 0);
    k.total_cash = total("depository");
    k.total_credit_debt = total("credit");
    k.total_loan_debt = total("loan");
    k.other_assets = total("other");
    k.net_worth = k.total_cash + k.total_investments + k.other_assets - k.total_credit_debt - k.total_loan_debt;
    k.account_count = fin.accounts.length;
    k.hidden_account_count = fin.hidden_accounts.length;
    k.recurring_monthly_outflow = fin.recurring.filter((r) => r.direction === "outflow").reduce((sum, r) => sum + r.monthly_estimate, 0);
    Object.assign(state.kpis, { net_worth: k.net_worth, total_cash: k.total_cash, total_investments: k.total_investments, fin_account_count: k.account_count });
  }

  const BY_TAB = {
    briefing: ["actions", "new_signals", "calendar_events", "calendar_events_7d"],
    actions: ["actions"],
    calendar: ["actions", "calendar_events", "calendar_events_7d"],
    inbox: ["new_signals", "inbox_feed", "cleaner"],
    cleaner: ["cleaner"],
    drive: ["drive_docs"],
    vault: ["vault"],
    privacy: ["privacy_hub"],
    money: [],
    agents: [],
  };
  const LAZY = [...new Set(Object.values(BY_TAB).flat())];

  function snapshot(tab) {
    refresh();
    const k = state.kpis;
    if (tab === "runs_poll") {
      return { poll_only: true, as_of_local: state.as_of_local, host: state.host, max_concurrent_agents: 8, running_agents: k.running_agents, needs_input_agents: k.needs_input_agents, completed_agents: k.completed_agents, runs: state.agent_runs.slice(0, 20) };
    }
    const out = { ...state, loaded_tab: tab, as_of_local: iso().slice(0, 19).replace("T", " ") };
    for (const key of LAZY) if (!BY_TAB[tab]?.includes(key)) delete out[key];
    if (tab !== "agents") out.agent_runs = state.agent_runs.filter((r) => LIVE.includes(r.status));
    if (tab !== "money") {
      out.finance = { partial: true, config: fin.config, kpis: fin.kpis, upcoming_bills: fin.upcoming_bills, calendar_recurring: ["calendar", "briefing"].includes(tab) ? fin.calendar_recurring : [], recurring: tab === "calendar" ? fin.recurring : [] };
    }
    return out;
  }

  function addAction(args) {
    const slug = args.slug || slugify(args.title);
    let row = action(slug);
    if (!row) {
      row = { id: nextId(), slug, title: "", domain: "work_projects", priority: "P1", status: "open", due_date: "", amount_usd: null, summary: "", next_step: "", source_refs: "[]", owner: "agent", tags: "", auto_detected: 0, snooze_until: "", created_at: iso(), completed_at: "", automation_hint: "" };
      state.actions.push(row);
    }
    patch(row, args, ["title", "domain", "priority", "status", "due_date", "amount_usd", "summary", "next_step", "owner", "tags"]);
    if (!["human", "agent"].includes(row.owner)) row.owner = "agent";
    row.updated_at = iso();
    log(slug, "updated", args.event_note || "Saved in the dashboard");
    return row;
  }

  function allSignals() {
    return [...state.new_signals, ...state.inbox_feed];
  }

  function setTriage(ids, status) {
    const wanted = new Set(ids);
    for (const row of allSignals()) {
      if (wanted.has(row.id) || row.thread_ids?.some((id) => wanted.has(id))) row.triage_status = status;
    }
    if (status === "ignored") state.inbox_feed = state.inbox_feed.filter((r) => r.triage_status !== "ignored");
    return { ok: true, updated_count: wanted.size };
  }

  const contains = (q, ...fields) => fields.some((f) => String(f || "").toLowerCase().includes(q));

  function findTransactions({ query = "", account_id = "", direction = "all", category = "", pending_only, limit = 250 }) {
    const q = query.toLowerCase();
    return transactions.filter((x) =>
      (!q || contains(q, x.name, x.merchant_name, x.effective_category, x.notes)) &&
      (!account_id || x.account_id === account_id) &&
      (!category || x.effective_category === category) &&
      (!pending_only || x.pending) &&
      (direction === "all" || !direction || (direction === "inflow") === x.amount > 0)).slice(0, limit);
  }

  function archive(items, trigger) {
    const clean_id = "clean-demo-" + nextId();
    for (const it of items) {
      state.cleaner.recent_items.unshift({ ...it, id: nextId(), clean_id, status: "archived", actioned_at: iso() });
      scan.splice(scan.findIndex((s) => s.external_id === it.external_id), 1);
    }
    state.cleaner.recent_runs.unshift({ clean_id, trigger, mode: state.cleaner.config.mode, channels_json: '["gmail","fastmail","beeper"]', dry_run: 0, scanned_count: scan.length + items.length, archived_count: items.length, kept_count: scan.length, errors_json: "[]", host: state.host, started_at: iso(), finished_at: iso() });
    return { ok: true, archived_count: items.length };
  }

  const moneyActions = {
    rename_account: (a) => Object.assign(account(a.account_id), { custom_name: a.custom_name, display_name: a.custom_name || account(a.account_id).name }),
    toggle_hide_account: (a) => {
      const row = account(a.account_id);
      row.is_hidden = a.is_hidden ? 1 : 0;
      const every = [...fin.accounts, ...fin.hidden_accounts];
      fin.accounts = every.filter((x) => !x.is_hidden);
      fin.hidden_accounts = every.filter((x) => x.is_hidden);
    },
    delete_account: (a) => {
      fin.accounts = fin.accounts.filter((x) => x.account_id !== a.account_id);
      fin.hidden_accounts = fin.hidden_accounts.filter((x) => x.account_id !== a.account_id);
    },
    upsert_account: (a) => {
      const row = { account_id: "manual-" + nextId(), item_id: "", official_name: "", mask: "", subtype: "", available_balance: null, credit_limit: null, iso_currency: "USD", apr_pct: null, min_payment: null, next_due_date: "", last_statement_balance: null, is_hidden: 0, notes: "", custom_name: "", ...a, is_manual: 1, display_name: a.name, updated_at: iso() };
      delete row.action;
      fin.accounts.push(row);
    },
    mute_recurring: (a) => {
      const ids = a.stream_ids || [a.stream_id];
      for (const key of ["recurring", "calendar_recurring"]) fin[key] = fin[key].filter((r) => !ids.includes(r.stream_id));
    },
    upsert_budget: (a) => {
      const category = a.category.toUpperCase();
      const spent = fin.spending_by_category_30d.find((c) => c.category === category);
      const old = fin.budgets.find((b) => b.category === category);
      const row = old || { category, spent_mtd_usd: spent?.spent_mtd || 0, spent_30d_usd: spent?.spent_30d || 0, spent_all_time_usd: spent?.spent_all_time || 0, top_merchants_mtd: spent?.top_merchants || [], notes: "" };
      row.monthly_limit_usd = a.monthly_limit_usd;
      row.pct_used = a.monthly_limit_usd ? Math.round((1000 * row.spent_mtd_usd) / a.monthly_limit_usd) / 10 : 0;
      if (!old) fin.budgets.push(row);
    },
    delete_budget: (a) => (fin.budgets = fin.budgets.filter((b) => b.category !== a.category)),
    recategorize: () => ({ ok: true, transactions_updated: 0, recurring_updated: 0 }),
    force_refresh_item: () => ({ ok: true }),
    disconnect_item: (a) => {
      fin.items = fin.items.filter((i) => i.item_id !== a.item_id);
      fin.accounts = fin.accounts.filter((x) => x.item_id !== a.item_id);
    },
    import_csv: () => {
      notice("The demo does not read files.");
      return { ok: true, imported: 0 };
    },
  };

  function account(id) {
    return must([...fin.accounts, ...fin.hidden_accounts].find((a) => a.account_id === id), id);
  }

  const cleanerActions = {
    update: ({ action: _drop, channels, ...rest }) => {
      Object.assign(state.cleaner.config, rest);
      if (channels) Object.assign(state.cleaner.config.channels, channels);
    },
    add_rule: (a) => state.cleaner.rules.push({ id: nextId(), rule_type: a.rule_type, channel: a.channel, pattern: a.pattern, note: a.note || "", created_at: iso() }),
    delete_rule: (a) => (state.cleaner.rules = state.cleaner.rules.filter((r) => r.id !== a.rule_id)),
  };

  const noPlaid = () => {
    notice("The demo never connects a bank.");
    throw new Error("The demo never connects a bank");
  };
  const prompt = ({ slug, instruction }) => {
    const item = action(slug);
    return { ok: true, slug, title: item?.title || slug, prompt: ["Work on this Life OS task: " + (item?.title || slug), item?.summary, item && "Next step: " + item.next_step, instruction].filter(Boolean).join("\n") };
  };

  return {
    open_life_hub: ({ tab = "briefing" }) => ({ ...snapshot(tab), initial_tab: tab }),
    life_app_dashboard_data: ({ tab = "briefing" }) => snapshot(tab),

    life_action_upsert: addAction,
    life_action_complete: (a) => {
      const row = must(action(a.slug), a.slug);
      row.status = a.status || "done";
      row.snooze_until = a.snooze_until || "";
      row.completed_at = row.status === "done" ? iso() : "";
      log(a.slug, row.status, a.note || "Marked " + row.status);
      return row;
    },
    life_action_delete: ({ slug }) => {
      state.actions = state.actions.filter((a) => a.slug !== slug);
    },
    life_action_events: ({ slug }) => ({ ok: true, slug, events: events[slug] || [] }),
    life_obligation_upsert: (a) => {
      const slug = a.slug || slugify(a.name);
      let row = state.vault.find((v) => v.slug === slug);
      if (!row) state.vault.push((row = { id: nextId(), slug, drive_file_id: "" }));
      return Object.assign(row, a, { slug, updated_at: iso() });
    },
    life_obligation_delete: ({ slug }) => {
      state.vault = state.vault.filter((v) => v.slug !== slug);
    },

    life_correspondence_triage: (a) => {
      if (a.action === "promote") {
        const signal = must(allSignals().find((s) => s.id === a.id || s.thread_ids?.includes(a.id)), a.id);
        const row = addAction({ title: signal.title_or_subject, summary: signal.snippet_or_body, next_step: "Read the message and decide.", priority: "P1", owner: a.run_agent ? "agent" : "human", event_note: "Made from a message" });
        signal.linked_action_slug = row.slug;
        setTriage([signal.id], "triaged");
        if (a.run_agent) start(row.slug, "autopilot");
        return { ok: true, slug: row.slug };
      }
      if (a.action === "set_status") return setTriage([a.id], a.triage_status);
      const ids = a.ids || allSignals().filter((s) => s.triage_status === "new" && s.importance_score <= a.max_score).map((s) => s.id);
      return setTriage(ids, a.triage_status);
    },
    life_search: ({ query, source }) => {
      const q = query.toLowerCase();
      const from = (name) => !source || source === "all" || source === name;
      const mail = new Map([...allSignals(), ...state.drive_docs, ...state.calendar_events.map((e) => ({ ...e, source: "gcalendar", category: "calendar_event" }))].map((r) => [r.id, r]));
      const hit = (rows, ...keys) => (from("privacy") ? rows.filter((r) => contains(q, ...keys.map((k) => r[k]))).slice(0, 25) : []);
      return {
        query,
        actions: from("actions") ? state.actions.filter((a) => contains(q, a.title, a.summary, a.next_step)) : [],
        correspondence: [...mail.values()].filter((r) => (from(r.source)) && contains(q, r.title_or_subject, r.snippet_or_body, r.sender_or_owner)),
        vault: from("vault") ? state.vault.filter((v) => contains(q, v.name, v.identifier, v.details, v.contact_info)) : [],
        transactions: from("plaid") || from("money") ? findTransactions({ query, limit: 30 }) : [],
        privacy: { accounts: hit(hub.accounts, "service_name", "domain"), brokers: hit(hub.brokers, "name", "domain"), ccpa_cases: hit(hub.urgent_cases, "broker", "next_action"), debt_cases: [], osint: hit(hub.osint, "finding_key") },
      };
    },
    life_drive_preview: ({ id, external_id }) => must(previews[id] || Object.values(previews).find((p) => p.external_id === external_id), "document"),
    life_chat_history: ({ slug, limit = 15 }) => {
      tick();
      const turns = Object.values(runs).filter((r) => r.action_slug === slug).sort((a, b) => a.started_at.localeCompare(b.started_at));
      return { ok: true, slug, turns: turns.slice(-limit).map(({ demo, prompt: _drop, ...r }) => ({ user_message: "", ...r })) };
    },
    life_open_conversation: (a) => ({ ...prompt(a), mode: "prompt" }),
    life_agent_prompt: prompt,

    life_agent_run: (a) => {
      const old = runs[a.continue_run_id];
      if (old?.status === "needs_input") old.status = "completed";
      const run = start(a.slug, a.playbook || old?.playbook || "autopilot", a.instruction);
      return { ok: true, run_id: run.run_id, status: run.status, slug: a.slug };
    },
    life_agent_batch: ({ slugs, max_agents = 8 }) => {
      refresh();
      const pick = slugs || state.actions.filter((a) => a.owner !== "human" && a.status === "open").map((a) => a.slug);
      const list = pick.slice(0, max_agents).map((slug) => start(slug, "autopilot"));
      return { ok: true, launched_count: list.length, runs: list.map((r) => ({ run_id: r.run_id, slug: r.action_slug })) };
    },
    life_agent_status: ({ run_id }) => {
      tick();
      return must(runs[run_id], run_id);
    },
    life_agent_cancel: ({ run_id }) => {
      const run = must(runs[run_id], run_id);
      Object.assign(run, { status: "cancelled", current_step: "Stopped by you", status_detail: "Stopped by you", finished_at: iso() });
    },
    life_agent_dismiss: ({ run_id, dismiss_all_old }) => {
      const gone = Object.values(runs).filter((r) => (dismiss_all_old ? !LIVE.includes(r.status) && r.status !== "needs_input" : r.run_id === run_id));
      gone.forEach((r) => delete runs[r.run_id]);
      return { ok: true, dismissed: gone.length };
    },
    life_grok_dispatch: ({ slug, instruction }) => ({ ok: true, run_id: start(slug, "call", instruction).run_id, phones: [] }),

    life_cleaner_config: (a) => {
      must(cleanerActions[a.action], a.action)(a);
      return { ok: true, config: state.cleaner.config, rules: state.cleaner.rules };
    },
    life_cleaner_scan: ({ channels }) => {
      const safe = state.cleaner.rules.filter((r) => r.rule_type === "never_archive").map((r) => r.pattern.toLowerCase());
      const rows = scan.filter((s) => channels.includes(s.channel)).map((s) => (safe.some((p) => contains(p, s.sender, s.subject)) ? { ...s, verdict: "keep", bucket: "whitelisted", reason: "On your keep list" } : s));
      const archive_candidates = rows.filter((s) => s.verdict === "archive");
      const keep_items = rows.filter((s) => s.verdict === "keep");
      const channel_status = Object.fromEntries(channels.map((c) => [c, { ok: true, live: true, scanned: count(rows, (r) => r.channel === c), archive_candidates: count(archive_candidates, (r) => r.channel === c), keep: count(keep_items, (r) => r.channel === c), note: "" }]));
      return { ok: true, mode: state.cleaner.config.mode, scanned_count: rows.length, archive_candidates, keep_items, channel_status, errors: [] };
    },
    life_cleaner_execute: ({ items, trigger }) => archive(items, trigger),
    life_cleaner_undo: ({ item_id, whitelist_sender }) => {
      const item = must(state.cleaner.recent_items.find((i) => i.id === item_id), item_id);
      item.status = "restored";
      if (whitelist_sender) cleanerActions.add_rule({ rule_type: "never_archive", channel: item.channel, pattern: item.sender.match(/<([^>]+)>/)?.[1] || item.sender, note: "Restored by you" });
      return { ok: true };
    },

    life_finance_manage: (a) => {
      const out = must(moneyActions[a.action], a.action)(a);
      return out?.ok ? out : { ok: true };
    },
    life_finance_transactions: (a) => {
      if (a.action !== "update") return { transactions: findTransactions(a) };
      for (const x of [...transactions, ...fin.recent_transactions]) {
        if (x.transaction_id === a.transaction_id) Object.assign(x, { user_category: a.user_category, effective_category: a.user_category || x.category_primary, notes: a.notes, is_transfer: a.is_transfer ? 1 : 0 });
      }
    },
    life_finance_portfolio: () => ({ ...fin.portfolio, quote_refresh: { updated: fin.portfolio.holdings.length } }),
    life_finance_sync: () => ({ ok: true, synced_items: fin.items.length }),
    life_finance_search_institutions: () => {
      notice("The demo has no bank list.");
      return { institutions: [] };
    },
    life_finance_configure: noPlaid,
    life_finance_link_start: noPlaid,

    life_sync_local: () => {
      state.sync_state.forEach((s) => (s.last_sync_at = iso()));
      return { ok: true, results: { gcalendar: { status: "ok", scanned: state.calendar_events.length, calendars: 1 } } };
    },
    life_sync_peers: () => ({ ok: true, peer: "studio-win" }),

    broker_registry_update: ({ name, status, cascade_umbrella }) => {
      const row = must(hub.brokers.find((b) => b.name === name), name);
      for (const b of hub.brokers) if (b === row || (cascade_umbrella && b.parent_umbrella === row.parent_umbrella)) Object.assign(b, { status, last_checked: state.today });
    },
    account_select_for_deletion: ({ services, decision }) => {
      hub.accounts.forEach((a) => services.includes(a.service_name) && (a.user_decision = decision));
    },
    account_update_security: ({ service_name, ...rest }) => {
      Object.assign(must(hub.accounts.find((a) => a.service_name === service_name), service_name), rest);
    },
    data_sharing_upsert: (a) => {
      const edge = must(hub.sharing.find((e) => e.source_service === a.source_service && e.target_entity === a.target_entity), a.source_service);
      edge.status = a.status;
    },
    spam_upsert_sender: ({ sender_domain, action_taken }) => {
      Object.assign(must(hub.spam_senders.find((s) => s.sender_domain === sender_domain), sender_domain), { action_taken, action_date: state.today });
    },
    sync_1password_audit: () => ({ ok: true, sync_result: { status: "ok", live_1p_logins: hub.accounts.length, deep_fetched: 0, cached_unchanged: hub.accounts.length } }),
  };
};
