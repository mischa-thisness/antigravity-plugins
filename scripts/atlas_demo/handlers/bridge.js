window.DEMO_HANDLERS.bridge = ({ snapshot: snap }, { now, iso }) => {
  const IN = "grokbot->antigravity";
  const OUT = "antigravity->grokbot";
  const started = now();
  let seq = 100;

  function event(direction, channel, action, summary, detail, ms) {
    snap.events.unshift({ seq: ++seq, ts: iso(), direction, channel, action, status: "ok", duration_ms: ms, actor: snap.host, summary, detail_json: JSON.stringify(detail) });
    snap.event_counts[direction] += 1;
  }

  function end(job, status, text) {
    snap.active_jobs = snap.active_jobs.filter((j) => j !== job);
    Object.assign(job, { status, duration_ms: now() - Date.parse(job.created_at), response: status === "completed" ? text : "", error: status === "completed" ? "" : text, webhook_sent: status === "completed" });
    snap.recent_jobs.unshift(job);
    snap.job_counts[status] = (snap.job_counts[status] || 0) + 1;
  }

  return {
    bridge_monitor_snapshot: () => {
      const job = snap.active_jobs[0];
      if (job && now() - started > 60000) {
        end(job, "completed", "All 214 tests pass on studio-win.");
        event(OUT, "webhook", "job.completed", "Sent the test result to Scout", { http_status: 200, job_id: job.id }, 204);
      }
      return { ...snap, fetched_at: iso() };
    },
    bridge_jobs: ({ job_id }) => {
      const job = snap.active_jobs.find((j) => j.id === job_id);
      if (!job) throw new Error("This job is not running");
      end(job, "cancelled", "Cancelled from the dashboard.");
      event(IN, "dashboard", "cancel", "Cancelled " + job_id, { job_id }, 12);
      return { ok: true, job_id, status: "cancelled" };
    },
    grokbot_send_webhook: ({ title, event_type }) => {
      event(OUT, "webhook", event_type, title, { http_status: 200, routine: "inbox" }, 183);
      return { ok: true, http_status: 200, auth_mode: "demo", response: "Nothing left this page" };
    },
    grokbot_cli: ({ subcommand, agent, prompt_or_arg }) => {
      event(OUT, "cli", "grokbot " + subcommand, prompt_or_arg, { agent }, 1900);
      return { ok: true, stdout: (agent || "The bot") + " would answer here. The demo does not contact a real bot." };
    },
    grokbot_open_chat: ({ text, node }) => {
      event(OUT, "app", "open chat", text, { node }, 60);
      return { ok: true, node: node === "local" ? snap.host : node };
    },
  };
};
