window.DEMO_HANDLERS.research = (data, { clone, iso }) => {
  const { bootstrap, bundles, packs, kg, diffs, artifacts, watchtower, repair } = data;
  let swept = false;
  const find = (id) => {
    if (!bundles[id]) throw new Error("Unknown dossier " + id);
    return bundles[id];
  };
  const count = (rows, test) => rows.filter(test).length;
  const GOOD = ["verified", "corroborated"];

  function refresh() {
    const all = Object.values(bundles);
    for (const { telemetry, claims, gaps } of all) {
      Object.assign(telemetry, {
        verified_claims: count(claims, (c) => GOOD.includes(c.verification)),
        contested_claims: count(claims, (c) => c.verification === "contested"),
        refuted_claims: count(claims, (c) => c.verification === "refuted"),
        unverified_claims: count(claims, (c) => c.verification === "unverified"),
        open_gaps: count(gaps, (g) => g.status === "open"),
      });
    }
    const claims = all.flatMap((b) => b.claims);
    const sessions = all.map((b) => b.session);
    Object.assign(bootstrap.stats, {
      total_sessions: all.length,
      completed_sessions: count(sessions, (s) => s.status === "completed"),
      uncommitted_cortex: count(sessions, (s) => !s.cortex_logged),
      total_claims: claims.length,
      verified_claims: count(claims, (c) => GOOD.includes(c.verification)),
      contested_claims: count(claims, (c) => c.verification === "contested"),
      refuted_claims: count(claims, (c) => c.verification === "refuted"),
      verified_claim_rate: claims.length ? Math.round((100 * count(claims, (c) => GOOD.includes(c.verification))) / claims.length) : 0,
      open_gaps: count(all.flatMap((b) => b.gaps), (g) => g.status === "open"),
      open_watchtower_alerts: count(bootstrap.watchtower_alerts, (a) => a.status === "open"),
    });
    const resolved = bootstrap.pending_forecasts.filter((f) => f.outcome === 0 || f.outcome === 1);
    Object.assign(bootstrap.stats.calibration, {
      n_total_forecasts: bootstrap.pending_forecasts.length,
      n_resolved: resolved.length,
      n_pos: count(resolved, (f) => f.outcome === 1),
      n_neg: count(resolved, (f) => f.outcome === 0),
      pending_count: count(bootstrap.pending_forecasts, (f) => f.resolution_state === "pending"),
      unclamped_brier: resolved.length ? resolved.reduce((sum, f) => sum + f.brier_component, 0) / resolved.length : null,
    });
    bootstrap.recent_sessions = bootstrap.recent_sessions.filter((s) => bundles[s.id]).map((s) => ({ ...s, status: bundles[s.id].session.status, notes: bundles[s.id].session.notes }));
    bootstrap.total_sessions = all.length;
    return bootstrap.stats;
  }

  const actions = {
    update_gap: (a) => {
      find(a.session_id).gaps.find((g) => g.id === a.gap_id).status = a.gap_status;
      return { bundle: bundles[a.session_id], stats: refresh() };
    },
    update_claim: (a) => {
      find(a.session_id).claims.find((c) => c.id === a.claim_id).verification = a.claim_verification;
      return { bundle: bundles[a.session_id], stats: refresh() };
    },
    update_session: (a) => {
      const { session } = find(a.session_id);
      if (a.status) session.status = a.status;
      if (a.notes !== undefined) session.notes = a.notes;
      return { bundle: bundles[a.session_id], stats: refresh() };
    },
    delete_session: (a) => {
      delete bundles[a.session_id];
      return { deleted: true, stats: refresh() };
    },
    resolve_forecast: (a) => {
      const f = bootstrap.pending_forecasts.find((x) => x.uid === a.forecast_uid);
      f.resolution_state = a.resolution_state;
      f.outcome = { resolved_true: 1, resolved_false: 0 }[a.resolution_state] ?? null;
      f.brier_component = f.outcome === null ? null : (f.raw_probability - f.outcome) ** 2;
      f.resolved_at = iso();
      return { forecast: f, pending_forecasts: bootstrap.pending_forecasts, stats: refresh() };
    },
    ack_watchtower_alert: (a) => {
      const alert = bootstrap.watchtower_alerts.find((x) => x.uid === a.alert_uid);
      alert.status = a.alert_status;
      return { alert, watchtower_alerts: bootstrap.watchtower_alerts, stats: refresh() };
    },
    run_watchtower: () => {
      const fresh = swept ? [] : [{ id: 1, uid: "WT-DEMO-1", session_id: "DR-DEMO-0003", lane: "crossref", alert_kind: "source_updated", severity: "high", identifier: "devices.example.net", title: "Phone clock drift report has a new edition", detail: "The new edition covers 600 phones. The open question about clock drift may now have an answer.", source_url: "https://devices.example.net/clock-drift-report", status: "open", created_at: iso(), updated_at: iso() }];
      swept = true;
      bootstrap.watchtower_alerts.push(...fresh);
      return { ...watchtower, watchtower: { ...watchtower.watchtower, new_alerts_count: fresh.length, new_alerts: fresh }, watchtower_alerts: bootstrap.watchtower_alerts, stats: refresh() };
    },
    export_council_pack: (a) => packs[a.session_id],
    kg_preview: (a) => kg[a.session_id],
    session_diff: (a) => {
      const diff = diffs[a.session_id + "|" + a.compare_session_id];
      if (!diff) throw new Error("Pick two different dossiers to compare.");
      return diff;
    },
    repair_paths: () => ({ repair: { ...repair, direct: repair.total, missing: 0 }, stats: refresh() }),
    sync_peers: () => ({ sync: { ok: true, results: [{ peer: "studio-win", ok: true }], peers_synced: 1 }, stats: refresh() }),
  };

  return {
    research_ui_bootstrap: ({ session_id }) => {
      refresh();
      const id = bundles[session_id] ? session_id : bootstrap.recent_sessions[0]?.id;
      return { ...bootstrap, active_bundle: id ? bundles[id] : null };
    },
    research_ui_session: ({ session_id }) => ({ bundle: find(session_id), stats: refresh() }),
    research_ui_search: ({ query = "", tier, mode, uncommitted_only, stale_only }) => {
      refresh();
      const words = query.toLowerCase().split(/\s+/).filter(Boolean);
      const items = bootstrap.recent_sessions.filter((s) => {
        const text = JSON.stringify(bundles[s.id]).toLowerCase();
        return (!tier || s.tier === tier) && (!mode || s.mode === mode) && (!uncommitted_only || !s.cortex_logged) && (!stale_only || s.is_stale) && words.every((w) => text.includes(w));
      });
      return { items, total: items.length };
    },
    research_ui_read_artifact: ({ session_id }) => artifacts[session_id] || { exists: false, content: "" },
    research_ui_mutate: (args) => clone(actions[args.action](args)),
  };
};
