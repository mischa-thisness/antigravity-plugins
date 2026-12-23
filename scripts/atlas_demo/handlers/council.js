window.DEMO_HANDLERS.council = (data, { clone, iso }) => {
  const { bootstrap, bundles, artifacts } = data;
  const find = (id) => {
    if (!bundles[id]) throw new Error("Unknown decision " + id);
    return bundles[id];
  };
  const pick = (rows, id, uid) => rows.find((r) => r.id === id || (uid && r.uid === uid));
  const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;

  const round = (x, places) => Math.round(x * 10 ** places) / 10 ** places;
  const HINDSIGHT = { right: 1, mixed: 0.5, wrong: 0 };

  // The three functions below mirror review_queue, _backed_ruling and get_track_record in council_db.py.
  function reviewQueue() {
    const today = iso().slice(0, 10);
    return Object.values(bundles).flatMap(({ session: s, forecasts }) => {
      const dueForecasts = forecasts.filter((f) => f.outcome === null && !f.resolved_at && f.horizon_date && f.horizon_date <= today);
      const dateDue = s.review_date && s.review_date <= today && (!s.outcome_verdict || s.outcome_scored_at.slice(0, 10) < s.review_date);
      const inScope = ["decided", "reversed", "superseded"].includes(s.status);
      if (s.status !== "revisit_due" && !(inScope && (dateDue || dueForecasts.length))) return [];
      return [{ session_id: s.id, title: s.title, verdict_headline: s.verdict_headline, confidence: s.confidence, review_date: s.review_date, due_forecasts: dueForecasts }];
    });
  }

  function backedRuling(stance, session) {
    const norm = (x) => (x === "APPROVE_WITH_GATES" ? "APPROVE" : x);
    const go = ["APPROVE", "OPTION_A", "OPTION_B"];
    const stop = ["REJECT", "PIVOT"];
    const vote = norm(stance);
    const rulings = [session.adopted_option, session.verdict_stance].filter(Boolean).map(norm);
    if (rulings.includes(vote)) return true;
    const opposed = (r) => (go.includes(vote) && stop.includes(r)) || (stop.includes(vote) && go.includes(r)) || (vote.startsWith("OPTION_") && r.startsWith("OPTION_"));
    return rulings.some(opposed) ? false : null;
  }

  function trackRecord(all, minVotes) {
    const scored = all.filter((b) => b.session.outcome_verdict in HINDSIGHT);
    const outcomes = { right: 0, mixed: 0, wrong: 0, unclear: 0 };
    for (const b of all) if (b.session.outcome_verdict) outcomes[b.session.outcome_verdict]++;
    const seats = {};
    for (const b of scored) {
      const actual = HINDSIGHT[b.session.outcome_verdict];
      for (const seat of b.seats) {
        const backed = backedRuling(seat.final_stance, b.session);
        if (backed === null) continue;
        const p = backed ? seat.final_confidence / 100 : 1 - seat.final_confidence / 100;
        const rec = (seats[seat.seat_key] ||= { scored_votes: 0, clear_votes: 0, correct_votes: 0, sum: 0 });
        rec.scored_votes++;
        rec.sum += (p - actual) ** 2;
        if (actual !== 0.5) {
          rec.clear_votes++;
          rec.correct_votes += Number(backed === (actual === 1));
        }
      }
    }
    for (const rec of Object.values(seats)) Object.assign(rec, { vote_brier: rec.sum / rec.scored_votes, enough_history: rec.scored_votes >= minVotes });
    const stated = scored.length ? round(mean(scored.map((b) => b.session.confidence)), 1) : null;
    const actual = scored.length ? round(100 * mean(scored.map((b) => HINDSIGHT[b.session.outcome_verdict])), 1) : null;
    return { scored_decisions: scored.length, outcomes, stated_confidence_pct: stated, actual_success_pct: actual, overconfidence_pts: scored.length ? round(stated - actual, 1) : null, min_votes_to_compare: minVotes, seats };
  }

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
    bootstrap.review_queue = reviewQueue();
    stats.revisit_due = bootstrap.review_queue.length;
    stats.track_record = trackRecord(all, stats.track_record.min_votes_to_compare);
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
        f.resolved_at = f.outcome === null && !args.forecast_void ? "" : iso();
        f.voided = f.outcome === null && Boolean(f.resolved_at);
        if (args.forecast_notes !== undefined) f.outcome_notes = args.forecast_notes;
      } else if (args.action === "update_session") {
        if (args.outcome_verdict !== undefined) bundle.session.outcome_scored_at = iso();
        for (const key of ["status", "review_date", "outcome_notes", "cortex_logged", "outcome_verdict", "adopted_option"]) if (args[key] !== undefined) bundle.session[key] = args[key];
      }
      const stats = refresh();
      return { bundle: clone(bundle), stats, review_queue: bootstrap.review_queue };
    },
  };
};
