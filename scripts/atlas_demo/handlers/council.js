window.DEMO_HANDLERS.council = (data, { clone, iso }) => {
  const { bootstrap, bundles, artifacts } = data;
  const find = (id) => {
    if (!bundles[id]) throw new Error("Unknown decision " + id);
    return bundles[id];
  };
  const pick = (rows, id, uid) => rows.find((r) => r.id === id || (uid && r.uid === uid));
  const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;

  function refresh() {
    const all = Object.values(bundles);
    for (const b of all) {
      const gates = b.kill_criteria;
      const done = b.forecasts.filter((f) => f.outcome === 0 || f.outcome === 1);
      Object.assign(b.telemetry, {
        armed_gates: gates.filter((g) => g.status === "armed").length,
        triggered_gates: gates.filter((g) => g.status === "triggered").length,
        resolved_forecasts: done.length,
        session_brier_score: done.length ? mean(done.map((f) => (f.probability - f.outcome) ** 2)) : null,
      });
    }
    const stats = bootstrap.stats;
    const gates = all.flatMap((b) => b.kill_criteria);
    const forecasts = all.flatMap((b) => b.forecasts);
    const done = forecasts.filter((f) => f.outcome === 0 || f.outcome === 1);
    stats.total_sessions = all.length;
    stats.decided_sessions = all.filter((b) => b.session.status === "decided").length;
    stats.uncommitted_cortex = all.filter((b) => !b.session.cortex_logged).length;
    stats.gates = gates.reduce((sum, g) => ({ ...sum, [g.status]: (sum[g.status] || 0) + 1 }), {});
    stats.armed_gate_ratio_pct = gates.length ? Math.round((1000 * (stats.gates.armed || 0)) / gates.length) / 10 : 0;
    stats.forecasts_total = forecasts.length;
    stats.forecasts_resolved = done.length;
    stats.brier_score = done.length ? Math.round(mean(done.map((f) => (f.probability - f.outcome) ** 2)) * 10000) / 10000 : null;
    stats.brier_buckets = stats.brier_buckets.map((bucket, i) => {
      const rows = done.filter((f) => Math.min(4, Math.floor(f.probability * 5)) === i);
      return {
        ...bucket,
        count: rows.length,
        mean_pred_pct: rows.length ? Math.round(1000 * mean(rows.map((f) => f.probability))) / 10 : null,
        actual_rate_pct: rows.length ? Math.round(1000 * mean(rows.map((f) => f.outcome))) / 10 : null,
      };
    });
    bootstrap.recent_sessions = bootstrap.recent_sessions
      .filter((s) => bundles[s.id])
      .map((s) => {
        const next = { ...s };
        for (const key of Object.keys(s)) if (key in bundles[s.id].session) next[key] = bundles[s.id].session[key];
        return next;
      });
    bootstrap.total_sessions = all.length;
    return stats;
  }

  return {
    council_ui_bootstrap: ({ session_id }) => {
      refresh();
      const id = bundles[session_id] ? session_id : bootstrap.recent_sessions[0]?.id;
      return { ...bootstrap, active_bundle: id ? bundles[id] : null };
    },
    council_ui_session: ({ session_id }) => find(session_id),
    council_ui_search: ({ query = "", tier, door_type, uncommitted_only }) => {
      refresh();
      const words = query.toLowerCase().split(/\s+/).filter(Boolean);
      const items = bootstrap.recent_sessions.filter((s) => {
        const text = JSON.stringify(bundles[s.id]).toLowerCase();
        return (!tier || s.tier === tier) && (!door_type || s.door_type === door_type) && (!uncommitted_only || !s.cortex_logged) && words.every((w) => text.includes(w));
      });
      return { items, sessions: items, total: items.length, total_count: items.length };
    },
    council_ui_read_artifact: ({ session_id }) => artifacts[session_id] || { exists: false, content: "" },
    council_ui_mutate: (args) => {
      if (args.action === "recover_stale") return { recovered: [], stats: refresh() };
      if (args.action === "delete_session") {
        delete bundles[args.session_id];
        return { deleted: true, session_id: args.session_id, stats: refresh() };
      }
      const bundle = find(args.session_id);
      if (args.action === "update_gate") {
        pick(bundle.kill_criteria, args.gate_id, args.gate_uid).status = args.gate_status;
      } else if (args.action === "update_forecast") {
        const f = pick(bundle.forecasts, args.forecast_id, args.forecast_uid);
        f.outcome = args.forecast_outcome ?? null;
        f.brier_component = f.outcome === null ? null : (f.probability - f.outcome) ** 2;
        f.resolved_at = f.outcome === null ? "" : iso();
        if (args.forecast_notes !== undefined) f.outcome_notes = args.forecast_notes;
      } else if (args.action === "update_session") {
        for (const key of ["status", "review_date", "outcome_notes", "cortex_logged"]) if (args[key] !== undefined) bundle.session[key] = args[key];
      }
      const stats = refresh();
      return { bundle: clone(bundle), stats };
    },
  };
};
