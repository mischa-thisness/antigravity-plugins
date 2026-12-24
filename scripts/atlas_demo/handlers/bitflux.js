window.DEMO_HANDLERS.bitflux = ({ snapshot: snap, fleet, logs }, { now, iso, notice }) => {
  const round = (n, places = 2) => Number(n.toFixed(places));
  const accounts = snap.analytics.accounts;
  let seq = 0;

  function event(e) {
    snap.events.unshift({ id: "ev-visit-" + ++seq, timestamp: iso(), platform: "colab", project: "general", host: snap.self_host, detail: "", ...e });
  }

  // Same sums as compute_treasury() in cloud_hub_core.py, for the numbers a visitor can change.
  function total() {
    const { combined, colab, gcloud } = snap.treasury;
    colab.live_burn_cu_hr = round(snap.colab.sessions.reduce((sum, s) => sum + s.est_cu_hr, 0));
    colab.live_burn_usd_hr = round(colab.live_burn_cu_hr * colab.cu_usd_rate, 3);
    colab.equiv_usd = round(colab.balance_cu * colab.cu_usd_rate);
    colab.runway_hours_at_current_burn = colab.live_burn_cu_hr ? round(colab.balance_cu / colab.live_burn_cu_hr, 1) : null;
    for (const [slot, pool] of Object.entries(colab.by_slot)) {
      const mine = snap.colab.sessions.filter((s) => s.account_slot === slot);
      pool.live_burn_cu_hr = round(mine.reduce((sum, s) => sum + s.est_cu_hr, 0));
      pool.live_burn_usd_hr = round(pool.live_burn_cu_hr * colab.cu_usd_rate, 3);
      pool.active_sessions_count = mine.length;
      Object.assign(accounts.find((a) => a.slot === slot).colab, { rate_cu_hr: pool.live_burn_cu_hr, active_sessions_count: mine.length, active_sessions: mine.map((s) => s.name) });
    }
    combined.total_usd_equiv = round(colab.equiv_usd + gcloud.remaining_usd);
    combined.live_burn_usd_hr = round(colab.live_burn_usd_hr + gcloud.live_vm_burn_usd_hr, 3);
    combined.runway_hours_at_current_burn = combined.live_burn_usd_hr ? round(combined.total_usd_equiv / combined.live_burn_usd_hr, 1) : null;
    combined.colab_share_pct = round((100 * colab.equiv_usd) / combined.total_usd_equiv, 1);
    combined.gcloud_share_pct = round(100 - combined.colab_share_pct, 1);
  }

  function useSlot(slot, names) {
    const account = accounts.find((a) => a.slot === slot);
    if (!account) throw new Error("This demo has two accounts");
    for (const name of names) Object.assign(fleet.nodes[name], { slot, badge: account.badge, account: account.email, weekly_left_pct: account.weekly_left_pct, five_h_left_pct: account.five_h_left_pct });
    fleet.active_slots = [...new Set(Object.values(fleet.nodes).map((n) => n.slot))];
    fleet.fleet_aligned = fleet.active_slots.length === 1;
    for (const a of accounts) {
      a.active_nodes = Object.keys(fleet.nodes).filter((n) => fleet.nodes[n].slot === a.slot);
      a.is_active_agy = a.active_nodes.length > 0;
    }
    Object.assign(snap.analytics.fleet, { nodes: fleet.nodes, active_slots: fleet.active_slots, aligned: fleet.fleet_aligned });
  }

  const actions = {
    fleet_status: () => fleet,
    fleet_sync_slot: ({ target }) => {
      useSlot(target, Object.keys(fleet.nodes));
      actions.switch_gcloud({ target });
      return { ok: true, already_aligned: true };
    },
    switch_gcloud: ({ target }) => {
      const g = snap.gcloud;
      const config = g.configurations.find((c) => c.slot === target);
      if (!config) throw new Error("This demo has two accounts");
      for (const c of g.configurations) c.is_active = c === config;
      for (const [slot, pool] of Object.entries(g.by_slot)) pool.is_active = slot === target;
      for (const [slot, pool] of Object.entries(snap.treasury.gcloud.by_slot)) pool.is_active = slot === target;
      for (const a of accounts) a.gcloud.active_on_this_account = a.slot === target;
      Object.assign(g, { active_config: config.name, account: config.account, project: config.project });
      Object.assign(fleet.cloud, { gcloud_slot: target, gcloud_active_config: config.name, gcloud_account: config.account, gcloud_project: config.project });
      return { ok: true, gcloud: { gcloud_config: config.name } };
    },
    toggle_ai_credits: ({ enabled }) => {
      for (const a of accounts) a.use_ai_credits = enabled;
      return { ok: true, useAiCredits: enabled };
    },
    refresh_hud: () => ({ ok: true }),
    sync_peer: () => ({ ok: true, peers: { "studio-win": { online: true } } }),
  };

  const PLANS = { evaluating: "Evaluating", free: "Free", pro: "Pro", max_5x: "Max 5x", max_20x: "Max 20x", team: "Team", api: "API" };

  return {
    cloud_configure_claude: (args) => {
      const config = snap.claude.config;
      for (const key of ["plan_tier", "monthly_cost_usd", "billing_day", "subscription_status", "extra_usage_guard", "notes"]) {
        if (args[key] !== undefined) config[key] = args[key];
      }
      config.plan_label = PLANS[config.plan_tier] || config.plan_tier;
      return { ok: true, config, peer_synced: true };
    },
    cloud_hub_snapshot: () => ({ ...snap, generated_at: iso() }),
    cloud_run_log: ({ host, path }) => {
      if (!logs[path]) throw new Error("This run has no log in the demo");
      return { ok: true, host, path, updated_at: iso(), lines: logs[path] };
    },
    cloud_stop_session: ({ session }) => {
      const found = snap.colab.sessions.find((s) => s.name === session);
      if (!found) throw new Error("This session is not running");
      snap.colab.sessions = snap.colab.sessions.filter((s) => s !== found);
      const pool = snap.colab.by_slot[found.account_slot];
      Object.assign(pool, { sessions: pool.sessions.filter((s) => s.name !== session), usage_rate_cu_hr: 0, active_assignments_count: 0 });
      const dog = snap.watchdog;
      dog.alerts = dog.alerts.filter((a) => a.session !== session);
      dog.has_alerts = dog.alerts.length > 0;
      dog.monitored_gpu_sessions = snap.colab.sessions.length;
      dog.total_idle_burn_cu_hr = round(dog.alerts.reduce((sum, a) => sum + a.est_cu_hr, 0));
      for (const run of snap.runs.filter((r) => r.session === session)) Object.assign(run, { status: "completed", live: false, pid: null, stage: "Stopped", substep: "stopped from the dashboard", updated_at: iso() });
      total();
      event({ status: "completed", project: found.project, host: found.host, title: "Stopped " + session, detail: `Saved ${found.est_cu_hr} compute units an hour.` });
      return { ok: true, session };
    },
    cloud_configure_credits: (args) => {
      const colab = snap.credits_config.colab;
      const gcloud = snap.credits_config.gcloud;
      const pool = snap.treasury.gcloud;
      Object.assign(colab, { cu_usd_rate: args.cu_usd_rate, monthly_cu_grant: args.monthly_cu_grant });
      Object.assign(gcloud, { monthly_ai_ultra_credit_usd: args.monthly_ai_ultra_credit_usd, promo_trial_credit_usd: args.promo_trial_credit_usd, manual_mtd_spend_usd: args.manual_mtd_spend_usd, billing_project_id: args.billing_project_id, notes: args.notes });
      Object.assign(gcloud.auto_accrual, { enabled: args.auto_accrual_enabled, monthly_grant_usd: args.auto_accrual_monthly_usd, start_date: args.auto_accrual_start_date, grant_day_of_month: args.auto_accrual_grant_day, expiry_months: args.auto_accrual_expiry_months });
      // One grant on the start date, then one on each grant day since; the oldest lapse after expiry_months.
      const start = new Date(args.auto_accrual_start_date + "T00:00:00Z");
      const today = new Date(now());
      let grants = start <= today ? 1 : 0;
      for (let m = 0; grants && m < 240; m++) {
        const day = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + m, args.auto_accrual_grant_day));
        if (day > today) break;
        if (day > start) grants += 1;
      }
      const count = args.auto_accrual_enabled ? Math.min(grants, args.auto_accrual_expiry_months) : 0;
      const recurring = args.auto_accrual_enabled ? count * args.auto_accrual_monthly_usd : args.monthly_ai_ultra_credit_usd;
      Object.assign(pool.auto_accrual, gcloud.auto_accrual, { active_tranches_count: count, accrued_active_usd: recurring });
      const granted = recurring + args.promo_trial_credit_usd;
      Object.assign(pool, { monthly_ai_ultra_credit_usd: args.monthly_ai_ultra_credit_usd, promo_trial_credit_usd: args.promo_trial_credit_usd, total_granted_usd: granted, manual_mtd_spend_usd: args.manual_mtd_spend_usd, effective_spend_usd: args.manual_mtd_spend_usd, remaining_usd: round(Math.max(0, granted - args.manual_mtd_spend_usd)), notes: args.notes });
      pool.balance_formula = (args.auto_accrual_enabled ? `Auto-accrued ${count}x $${args.auto_accrual_monthly_usd}` : `Monthly $${recurring.toFixed(2)}`) + (args.promo_trial_credit_usd ? ` + Promo $${args.promo_trial_credit_usd.toFixed(2)}` : "") + ` - $${args.manual_mtd_spend_usd.toFixed(2)} MTD spend`;
      const own = { remaining_usd: pool.remaining_usd, total_granted_usd: granted, effective_spend_usd: args.manual_mtd_spend_usd };
      Object.assign(pool.by_slot.primary, own);
      accounts.find((a) => a.slot === "primary").gcloud.remaining_usd = pool.remaining_usd;
      snap.treasury.colab.cu_usd_rate = args.cu_usd_rate;
      total();
      return { ok: true, peer_synced: true };
    },
    cloud_emit_event: (e) => {
      event(e);
      return { ok: true };
    },
    cloud_switch_account: (args) => {
      if (actions[args.action]) return actions[args.action](args);
      notice("The demo never signs in to Google. In the app, this opens Google's own sign-in page.");
      return { ok: false, error: "Sign-in is off in this demo" };
    },
  };
};
