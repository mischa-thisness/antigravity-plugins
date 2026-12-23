window.DEMO_HANDLERS.homelab = ({ snapshot: snap, fleet, packets }, { now, iso, clone, notice }) => {
  const home = snap.smart_home;
  const sw = snap.unifi_switch;
  const guard = snap.zima.adguard;
  const started = now();
  const jobs = new Map();
  const round = (n, places = 2) => Number(n.toFixed(places));
  let seq = 0;

  // ---- Health checks: fixing a warning raises the score, with the weights from evaluate_posture() ----
  function fixed(id, detail) {
    const check = snap.posture.checks.find((c) => c.id === id);
    if (!check || check.status === "pass") return;
    Object.assign(check, { status: "pass", detail });
    delete check.tune;
    snap.posture.recommendations = snap.posture.recommendations.filter((r) => r.id !== id);
    const mine = snap.posture.checks.filter((c) => c.pillar === check.pillar);
    const count = (status) => mine.filter((c) => c.status === status).length;
    const worth = { pass: 1, warn: 0.55, fail: 0 };
    const all = mine.reduce((sum, c) => sum + c.weight, 0);
    snap.posture.scores[check.pillar] = { score: Math.round((100 * mine.reduce((sum, c) => sum + c.weight * worth[c.status], 0)) / all), pass: count("pass"), warn: count("warn"), fail: count("fail"), total: mine.length };
  }

  function clearFindings(test) {
    const found = snap.inspection;
    found.findings = found.findings.filter((f) => !test(f));
    snap.summary.findings_total = found.findings.length;
    if (!found.findings.some((f) => f.severity !== "LOW")) fixed("sec_live_threats", "Zero critical or high-severity flow/DNS anomalies detected.");
  }

  // ---- Network ----
  function poll() {
    const last = snap.throughput_history.at(-1);
    const down = round(120 + 70 * Math.sin(now() / 40000) + 25 * Math.random());
    const next = { ts: iso(), t: new Date(now()).toTimeString().slice(0, 8), wan_rx: down, wan_tx: round(down / 16), lan_rx: round(down / 8), lan_tx: round(down * 1.1), flows: last.flows, nics: { nic0: [down, round(down / 16)], nic1: [round(down / 8), round(down * 1.1)] } };
    snap.throughput_history = [...snap.throughput_history.slice(-59), next];
    Object.assign(snap.summary, { wan_rx_mbps: next.wan_rx, wan_tx_mbps: next.wan_tx, lan_rx_mbps: next.lan_rx, lan_tx_mbps: next.lan_tx });
    mesh();
    return { ...snap, generated_at: iso() };
  }

  function capture({ vantage = "zima", interface: iface = "any", bpf_filter = "", max_packets = 120 }) {
    const host = /host (\S+)/.exec(bpf_filter)?.[1];
    const port = Number(/port (\d+)/.exec(bpf_filter)?.[1]);
    const rows = packets.filter((p) => (!host || p.src_ip === host || p.dst_ip === host) && (!port || p.sport === port || p.dport === port)).slice(0, max_packets);
    const tally = (list) => Object.entries(list.reduce((all, k) => ({ ...all, [k]: (all[k] || 0) + 1 }), {}));
    const named = rows.filter((p) => p.info.startsWith("TLS SNI: ")).map((p) => p.info.slice(9));
    return {
      ok: true, vantage, interface: iface, bpf_applied: bpf_filter || "not port 22", elapsed_ms: 640, saved_pcap_path: "", packets: rows,
      summary: { total_packets: rows.length, total_bytes: rows.reduce((sum, p) => sum + p.length, 0), protocols: Object.fromEntries(tally(rows.map((p) => p.proto))), top_pairs: tally(rows.map((p) => `${p.src_label} -> ${p.dst_label}`)).map(([pair, n]) => ({ pair, packets: n })), tls_snis: tally(named).map(([sni, count]) => ({ sni, count })), dns_events: [] },
    };
  }

  const dns = {
    toggle_filter: ({ url, enabled }) => {
      guard.filters.find((f) => f.url === url).enabled = enabled;
      guard.total_filter_rules = guard.filters.reduce((sum, f) => sum + (f.enabled ? f.rules_count : 0), 0);
    },
    add_block_domain: ({ domain }) => {
      guard.user_rules.unshift(`||${domain}^`);
      for (const q of guard.recent_queries) if (q.domain.endsWith(domain)) q.blocked = true;
      clearFindings((f) => f.detector === "dns_entropy" && f.dst.endsWith(domain));
    },
    add_allow_domain: ({ domain }) => void guard.user_rules.unshift(`@@||${domain}^`),
    remove_user_rule: ({ rule }) => void (guard.user_rules = guard.user_rules.filter((r) => r !== rule)),
    add_rewrite: ({ domain, answer }) => void guard.config.rewrites.push({ domain, answer }),
    delete_rewrite: ({ domain, answer }) => void (guard.config.rewrites = guard.config.rewrites.filter((r) => r.domain !== domain || r.answer !== answer)),
    flush_cache: () => {},
    refresh_filters: () => void guard.filters.forEach((f) => (f.last_updated = iso())),
  };

  const blocks = [];
  const router = {
    stop_stray_process: () => {
      const stray = (l) => l.port === 5201;
      snap.zima.listeners = snap.zima.listeners.filter((l) => !stray(l));
      snap.all_listeners = snap.all_listeners.filter((l) => !stray(l));
      snap.zima.processes = snap.zima.processes.filter((p) => !p.command.includes("iperf3"));
      snap.summary.unexpected_listeners = 0;
      fixed("sec_unexpected_listeners", "All open sockets across enabled nodes match your configured baseline.");
      clearFindings((f) => f.detector === "unexpected_listener");
    },
    set_flow_offloading: ({ enabled }) => void (snap.zima.firewall.flow_offloading = enabled),
    block_ip_temp: ({ ip, minutes }) => {
      blocks.push(`${ip} for ${minutes} minutes`);
      clearFindings((f) => f.dst.includes(ip));
    },
    list_temp_blocks: () => ({ output: blocks.join("\n") || "No temporary blocks." }),
    pve_nic_ethtool: ({ iface }) => ({ output: `Settings for ${iface}:\n  Speed: 2500Mb/s\n  Duplex: Full\n  Link detected: yes` }),
    pve_fstrim: () => ({ output: "/: 41 GiB trimmed" }),
    pve_vm_snapshot: ({ vmid }) => void snap.pve.guests.find((g) => g.vmid === vmid).snapshots.push("from-dashboard-" + ++seq),
    pve_vzdump: ({ vmid }) => {
      const guest = snap.pve.guests.find((g) => g.vmid === vmid);
      const file = { file: `vzdump-${guest.type}-${vmid}-now.zst`, storage_dir: "/mnt/pve/data-ssd/dump", guest_type: guest.type, vmid, size_mb: 120, mtime_utc: iso(), age_hours: 0 };
      guest.backups.unshift(file);
      snap.pve.vzdump_backups.unshift(file);
      return { output: "Backup finished" };
    },
    run_bench_audit: ({ mode }) => ({ output: `${mode} check\n${snap.posture.checks.map((c) => `${c.status.toUpperCase().padEnd(5)} ${c.title}`).join("\n")}` }),
  };

  const ap = {
    fan_curve: ({ preset, target_c }) => {
      const target = target_c || { quiet: 76, balanced: 68, cool: 62 }[preset];
      snap.slate.fan.config.temperature = target;
      const running = target < snap.slate.peak_temp_c;
      Object.assign(snap.slate.fan, { cur_state: running ? 90 : 0, duty_pct: running ? 35.3 : 0 });
      if (running) fixed("rel_slate_thermal", `The fan now runs at 35% and aims for ${target}°C.`);
    },
    lcd_control: ({ blank, brightness }) => void Object.assign(snap.slate.lcd, { blanked: blank, ...(brightness === undefined ? {} : { brightness }) }),
  };

  function screen() {
    const canvas = Object.assign(document.createElement("canvas"), { width: 960, height: 540 });
    const g = canvas.getContext("2d");
    g.fillRect(0, 0, 960, 540);
    g.fillStyle = "#d6d6d6";
    g.font = "20px monospace";
    ["Welcome to the made-up Proxmox server.", "", "Open https://192.168.1.2:8006 to manage it.", "", "pve login: _"].forEach((line, i) => g.fillText(line, 40, 70 + i * 32));
    return canvas.toDataURL("image/jpeg", 0.8).split(",")[1];
  }

  const kvm = {
    screenshot: () => {
      const image_b64 = screen();
      return { image_b64, elapsed_ms: 212, size_kb: Math.round(image_b64.length / 1365), sha256_16: "demo" };
    },
    benchmark: ({ iterations }) => ({ iterations, median_ms: 212, fastest_ms: 198, slowest_ms: 241 }),
    iso_mount: ({ file, cdrom }) => void (snap.nano.storage.mounted = { file, cdrom }),
    iso_unmount: () => void (snap.nano.storage.mounted = {}),
    edid_set: ({ edid }) => void (snap.nano.hdmi.edid = edid),
    usb_ncm: ({ usb_ncm_action }) => void (snap.nano.virtual_devices.usb_ncm_enabled = usb_ncm_action === "enable"),
    type_text: () => notice("The demo has no real computer to type on."),
    press_keys: () => notice("The demo has no real computer to type on."),
    bios_spam: () => notice("The demo has no real computer to type on."),
    hid_reset: () => {},
  };

  // ---- Desk switch ----
  const lan = {
    configure_port: ({ port_idx, confirm, ...change }) => {
      const port = sw.ports.find((p) => p.port_idx === port_idx);
      if (port_idx <= 2 && !confirm) return { ok: false, confirm_required: true, error: `Port ${port_idx} carries the internet or the server. Click Confirm to change it.` };
      const net = sw.networks.find((n) => n._id === change.native_networkconf_id || n.vlan === change.native_vlan);
      const known = Object.fromEntries(Object.entries(change).filter(([k]) => k in port));
      Object.assign(port, known, net ? { native_networkconf_id: net._id, native_vlan: net.vlan, native_name: net.name } : {});
    },
    create_vlan: ({ vlan, name }) => {
      if (sw.networks.some((n) => n.vlan === vlan)) return { ok: false, error: `VLAN ${vlan} already exists` };
      sw.networks.push({ _id: "net-" + vlan, name, vlan, vlan_enabled: true, purpose: "corporate", is_default: false });
      sw.summary.vlan_count = sw.networks.length;
    },
    delete_vlan: ({ network_id }) => {
      if (sw.ports.some((p) => p.native_networkconf_id === network_id)) return { ok: false, error: "A port still uses this network" };
      sw.networks = sw.networks.filter((n) => n._id !== network_id);
      sw.summary.vlan_count = sw.networks.length;
    },
    set_switch_settings: (change) => void Object.assign(sw.switch, Object.fromEntries(Object.entries(change).filter(([k]) => k in sw.switch))),
    set_auto_upgrade: ({ enabled }) => {
      sw.site_settings.auto_upgrade = enabled;
      if (!enabled) fixed("rel_unifi_auto_upgrade", "Auto-upgrade OFF (manual maintenance window only)");
    },
    locate: ({ enabled }) => void (sw.switch.locating = enabled),
    check_firmware: () => {},
    controller_service: () => {},
    restart_switch: () => void (sw.switch.uptime_s = 0),
  };

  // ---- Smart home ----
  const lit = () => home.bulbs.filter((b) => b.is_on);
  const targets = (list, { entity_id, entity_ids }) => {
    const ids = entity_ids || (entity_id ? [entity_id] : ["all"]);
    const group = home.light_groups.filter((g) => ids.includes(g.entity_id)).flatMap((g) => g.members);
    return ids.includes("all") ? list : list.filter((d) => ids.includes(d.entity_id) || group.includes(d.entity_id));
  };
  const sum = (list, key) => list.reduce((total, d) => total + d[key], 0);
  const drawn = new Map(home.plugs.map((p) => [p.entity_id, { power_w: p.power_w, current_a: p.current_a }]));

  function setPower(plug, on) {
    if (!on && plug.locked) throw new Error(`${plug.name} is locked. Unlock it first.`);
    Object.assign(plug, { is_on: on, state: on ? "on" : "off", device_in_use: on, last_changed: iso(), timer_ends: on ? plug.timer_ends : 0 }, on ? drawn.get(plug.entity_id) : { power_w: 0, current_a: 0 });
  }

  function setLeds(on) {
    for (const plug of home.plugs) {
      Object.assign(plug, { blue_led_config: on ? "Power Status" : "No Automation", blue_led_brightness: on ? 75 : 0 });
      for (const e of plug.config_entities) {
        if (e.entity_id.includes("blue_led_config")) e.state = plug.blue_led_config;
        if (e.entity_id.includes("blue_led_brightness")) e.state = String(plug.blue_led_brightness);
      }
    }
  }

  function shine(bulbs, { brightness_pct, kelvin, rgb }) {
    for (const b of bulbs) {
      Object.assign(b, { is_on: true, state: "on", brightness_pct: brightness_pct ?? (b.is_on ? b.brightness_pct : 60), last_changed: iso() });
      if (rgb) Object.assign(b, { color_mode: "rgb", rgb_color: rgb });
      else if (kelvin) Object.assign(b, { color_mode: "color_temp", color_temp_kelvin: kelvin, rgb_color: null });
    }
  }

  function smart() {
    for (const plug of home.plugs) {
      if (plug.resume_at && now() >= plug.resume_at) {
        plug.resume_at = 0;
        plug.rebooting = false;
        setPower(plug, true);
      }
      if (plug.timer_ends && now() >= plug.timer_ends) setPower(plug, false);
      plug.timer_remaining_s = plug.timer_ends ? Math.round((plug.timer_ends - now()) / 1000) : 0;
    }
    for (const g of home.light_groups) {
      const on = home.bulbs.filter((b) => g.members.includes(b.entity_id) && b.is_on);
      g.is_on = on.length > 0;
      g.brightness_pct = on.length ? Math.round(sum(on, "brightness_pct") / on.length) : 0;
    }
    const on = lit();
    const colour = on.find((b) => b.color_mode === "rgb");
    const watts = round(sum(home.plugs, "power_w"));
    Object.assign(home.summary, {
      bulbs_on: on.length, plugs_on: home.plugs.filter((p) => p.is_on).length, plugs_locked: home.plugs.filter((p) => p.locked).length, plugs_in_use: home.plugs.filter((p) => p.device_in_use).length,
      master_brightness_pct: on.length ? Math.round(sum(on, "brightness_pct") / on.length) : 10, master_mode: colour ? "rgb" : "color_temp", master_rgb: colour ? colour.rgb_color : null, master_kelvin: on.length && !colour ? Math.round(sum(on, "color_temp_kelvin") / on.length) : 2800,
      total_watts: watts, total_amps: round(sum(home.plugs, "current_a"), 3), circuit_limit_watts: home.prefs.CircuitLimitWatts, circuit_load_pct: round(Math.min(100, (100 * watts) / home.prefs.CircuitLimitWatts), 1),
      daily_cost_usd: round(home.summary.daily_kwh * home.prefs.UtilityRatePerKwh, 3), monthly_projected_usd: round(home.summary.daily_kwh * 30 * home.prefs.UtilityRatePerKwh), plug_leds_blackout: home.plugs.every((p) => p.blue_led_config === "No Automation"),
    });
    const states = new Map([...home.bulbs, ...home.plugs].flatMap((d) => [[d.entity_id, d.state], ...d.config_entities.map((e) => [e.entity_id, e.state])]));
    for (const e of home.all_entities) if (states.has(e.entity_id)) e.state = states.get(e.entity_id);
    return { ...home, generated_at: iso() };
  }

  const swatches = { ember: { rgb: [255, 112, 20] }, warm: { kelvin: 2800 }, soft: { kelvin: 3600 }, neutral: { kelvin: 4800 }, cool: { kelvin: 6500 }, ruby: { rgb: [255, 42, 32] }, ocean: { rgb: [46, 152, 255] } };
  const lights = {
    all_off: () => home.bulbs.forEach((b) => Object.assign(b, { is_on: false, state: "off", brightness_pct: 0 })),
    all_on: () => shine(home.bulbs, {}),
    toggle: (a) => targets(home.bulbs, a).forEach((b) => (b.is_on ? Object.assign(b, { is_on: false, state: "off", brightness_pct: 0 }) : shine([b], {}))),
    turn_on: (a) => shine(targets(home.bulbs, a), a),
    preset: ({ preset }) => {
      shine(home.bulbs, home.presets.find((p) => p.id === preset));
      if (home.prefs.NightBlackoutPlugLeds && preset === "night") setLeds(false);
      if (home.prefs.NightBlackoutPlugLeds && ["bright", "daylight"].includes(preset)) setLeds(true);
    },
    swatch: ({ swatch }) => shine(lit().length ? lit() : home.bulbs, swatches[swatch]),
  };

  const plugs = {
    toggle: (a) => targets(home.plugs, a).forEach((p) => setPower(p, !p.is_on)),
    all_on: () => home.plugs.forEach((p) => setPower(p, true)),
    all_off: () => home.plugs.filter((p) => !p.locked).forEach((p) => setPower(p, false)),
    vampire_off: ({ threshold_w }) => home.plugs.filter((p) => p.is_on && !p.locked && p.power_w < threshold_w).forEach((p) => setPower(p, false)),
    set_lock: (a) => {
      for (const p of targets(home.plugs, a)) p.locked = a.locked;
      home.prefs.LockedPlugs = home.plugs.filter((p) => p.locked).map((p) => p.entity_id);
    },
    set_timer: (a) => targets(home.plugs, a).forEach((p) => {
      if (p.locked) throw new Error(`${p.name} is locked. Unlock it first.`);
      p.timer_ends = now() + a.minutes * 60000;
    }),
    cancel_timer: (a) => targets(home.plugs, a).forEach((p) => (p.timer_ends = 0)),
    power_cycle: (a) => targets(home.plugs, a).forEach((p) => {
      setPower(p, false);
      Object.assign(p, { rebooting: true, resume_at: now() + a.delay_s * 1000 });
    }),
    set_leds: ({ led_mode }) => setLeds(led_mode === "restore"),
    update_prefs: (a) => {
      const names = { utility_rate_per_kwh: "UtilityRatePerKwh", circuit_limit_watts: "CircuitLimitWatts", night_blackout_plug_leds: "NightBlackoutPlugLeds" };
      for (const [k, name] of Object.entries(names)) if (a[k] !== undefined) home.prefs[name] = a[k];
      return { prefs: home.prefs };
    },
  };

  const every = () => [...home.bulbs, ...home.plugs];
  function setEntity(id, change) {
    for (const e of [...home.all_entities, ...every().flatMap((d) => [...d.config_entities, ...d.diagnostic_entities])]) if (e.entity_id === id) Object.assign(e, change);
    const quick = { power_on_state: "power_on_state", boot_state: "boot_state", blue_led_config: "blue_led_config" };
    for (const [part, field] of Object.entries(quick)) if (id.endsWith(part) && change.state) every().filter((d) => d.config_entities.some((e) => e.entity_id === id)).forEach((d) => (d[field] = change.state));
  }

  const settings = {
    get_history: ({ hours, buckets }) => {
      const stretch = (list) => Array.from({ length: buckets }, (_, i) => list[Math.floor((i * list.length) / buckets)]);
      const series = Object.fromEntries(home.plugs.map((p) => [p.power_sensor_id, { entity_id: p.power_sensor_id, hours, buckets: stretch(p.sparkline_24h), peak_w: p.peak_24h_w, avg_w: p.avg_24h_w, samples: 49 }]));
      return { hours, buckets, series, room_total: stretch(home.room_sparkline_24h) };
    },
    get_logbook: ({ entity_id, hours }) => {
      const entries = every().filter((d) => !entity_id || d.entity_id === entity_id).map((d) => ({ when: d.last_changed, entity_id: d.entity_id, name: d.name, state: d.state, message: "" }));
      return { hours, entity_id: entity_id || "all", count: entries.length, entries };
    },
    set_number: ({ entity_id, value }) => setEntity(entity_id, { state: String(value) }),
    select_option: ({ entity_id, option }) => setEntity(entity_id, { state: option }),
    set_switch: ({ entity_id, enabled }) => setEntity(entity_id, { state: enabled ? "on" : "off" }),
    update_entity: ({ entity_id, enabled }) => setEntity(entity_id, { enabled, disabled_by: enabled ? null : "user" }),
    press_button: () => {},
    update_device: ({ device_id, name_by_user, area_id }) => {
      const area = home.areas.find((a) => a.area_id === area_id);
      Object.assign(every().find((d) => d.device_id === device_id), { name: name_by_user, area_id, area_name: area ? area.name : "" });
    },
    bulk_apply_config: ({ device_type, setting, value }) => {
      const list = device_type.startsWith("plug") ? home.plugs : home.bulbs;
      const found = list.flatMap((d) => d.config_entities).filter((e) => e.entity_id.includes(setting));
      for (const e of found) setEntity(e.entity_id, { state: String(value) });
      return { applied: found.map((e) => e.entity_id), errors: [] };
    },
  };

  // ---- Computers ----
  function mesh() {
    const m = snap.mesh;
    for (const peer of Object.values(m.peers)) {
      for (const job of [...peer.active]) {
        const secs = Math.round((now() - Date.parse(job.started_at)) / 1000);
        const tests = Math.min(214, 43 + Math.round((now() - started) / 400));
        Object.assign(job, { elapsed_ms: secs * 1000, live_stdout: `${tests - 1} of 214 tests passed\n${tests} of 214 tests passed` });
        if (tests === 214) finish(peer, job, "ok", "214 of 214 tests passed");
      }
    }
    m.total_active_jobs = Object.values(m.peers).reduce((n, p) => n + p.active.length, 0);
    return { ...m, fetched_at: iso() };
  }

  function finish(peer, job, status, text) {
    peer.active = peer.active.filter((j) => j !== job);
    peer.recent.unshift({ ...job, status, duration_ms: now() - Date.parse(job.started_at), returncode: status === "ok" ? 0 : 1, stdout_preview: text, stderr_preview: "" });
  }

  // ---- The helper that explains things ----
  const answers = {
    heal_warnings: { text: "## Three safe fixes\n\n- **Test server on the router.** `iperf3` is still listening on port 5201. [ACTION_NEEDED]\n- **Access point is warm.** It is at 75°C and the fan is off. [WATCH]\n- **Switch updates itself.** It could restart at night. [WATCH]", actions: ["sec_unexpected_listeners", "rel_slate_thermal", "rel_unifi_auto_upgrade"] },
    why_slow: { text: "## Nothing is slow right now\n\n- The living room TV is streaming and uses most of the 184 Mbps.\n- Name lookups take 8 ms on average.\n- All wired links run at 2.5 Gbps. [BENIGN]" },
    fix_blocked_app: { text: "## What was blocked\n\n`metrics.editor.example` is blocked for **studio-win**. It only sends usage numbers, so the editor works without it. [BENIGN]" },
    inspect_nano_hdmi: { text: "## The server screen\n\nThe server has started normally and waits at its login prompt. [BENIGN]" },
    audit_mesh_ssh: { text: "## Two computers, one job\n\n- **studio-mac** is running the tests on **studio-win**.\n- One terminal is open between them, signed in with a key. [BENIGN]\n- `label_check.py` failed yesterday because 14 photos have no label. [WATCH]" },
  };
  answers.audit_deep_analytics = { text: "## The deep sensor is off\n\nThis demo lab has no traffic sensor, so there are no long-term records to read. [BENIGN]" };
  const general = "## One device to look at\n\n- **air-sensor** sends data to `198.51.100.90`, a server with no name. [SUSPICIOUS]\n- It also looks up a long random name every few minutes, which is common for usage tracking. [WATCH]\n- The tunnel from **studio-win** is a normal VPN. [BENIGN]\n\nBlock the address for an hour and see whether the sensor still works.";

  function ask(title, text, actions, extra) {
    const id = "ai-demo-" + ++seq;
    jobs.set(id, { title, text, actions, began: now(), stopped: false });
    return { ok: true, job_id: id, title, ...extra };
  }

  function answer({ job_id }) {
    const job = jobs.get(job_id);
    if (!job) throw new Error("This answer is no longer here");
    const elapsed_ms = now() - job.began;
    const done = elapsed_ms > 3000;
    const steps = ["Read the network", "Compare with last week", "Write the answer"].slice(0, 1 + Math.floor(elapsed_ms / 1100));
    if (job.stopped) return { ok: true, status: "cancelled", elapsed_ms, steps: [] };
    return { ok: true, status: done ? "done" : "running", elapsed_ms, conversation_id: "demo", current_step: done ? "Finished" : steps.at(-1), steps: steps.map((label, i) => ({ label, state: !done && i === steps.length - 1 ? "ACTIVE" : "DONE" })), response_md: done ? job.text : "", proposed_actions: done ? job.actions : [] };
  }

  const via = (table) => (args) => {
    if (!table[args.action]) throw new Error("This control is not in the demo");
    return { ok: true, action: args.action, ...table[args.action](args) };
  };

  const noSensor = () => {
    throw new Error("The deep sensor is off in this lab");
  };

  return {
    netops_sensor_control: noSensor,
    netops_sensor_device: noSensor,
    netops_sensor_pcap: noSensor,
    netops_sensor_query: noSensor,
    netops_snapshot: () => {
      smart();
      return poll();
    },
    smarthome_snapshot: smart,
    mesh_snapshot: mesh,
    netops_unifi_snapshot: () => ({ ...sw, generated_at: iso() }),
    netops_sensor_snapshot: () => snap.net_sensor,
    netops_adguard_control: via(dns),
    netops_zima_tune: via(router),
    netops_slate_tune: via(ap),
    netops_nano_control: via(kvm),
    netops_unifi_control: via(lan),
    smarthome_light_control: via(lights),
    smarthome_plug_control: via(plugs),
    smarthome_entity_config: via(settings),
    netops_packet_capture: capture,
    netops_threat_hunt: (args) => {
      const { packets: rows, ...rest } = capture(args);
      const flows = snap.inspection.flows;
      return { ok: true, generated_at: iso(), posture_scores: snap.posture.scores, fleet_summary: snap.summary, deterministic_findings: snap.inspection.findings, unexpected_listeners: snap.all_listeners.filter((l) => !l.expected), flagged_flows: flows.filter((f) => f.risk !== "normal"), top_external_flows: flows.filter((f) => f.dst_scope === "public"), top_talkers: snap.inspection.top_talkers, top_destinations: snap.inspection.top_destinations, dns_forensics: { recent_blocked: guard.recent_queries.filter((q) => q.blocked).slice(0, 25) }, packet_capture: { ...rest, sample_packets: rows } };
    },
    netops_ai_investigate: ({ title }) => ask(title, general, [{ tool: "netops_zima_tune", label: "Block 198.51.100.90 for an hour", args: { action: "block_ip_temp", ip: "198.51.100.90", minutes: 60 }, why: "No device needs it", style: "warn", confirm_required: true }]),
    netops_ai_playbook: ({ playbook }) => {
      const found = answers[playbook];
      const actions = (found.actions || []).map((id) => snap.posture.recommendations.find((r) => r.id === id)).filter(Boolean).map((r) => ({ ...clone(r.tune), why: r.title, style: "ok" }));
      return ask(playbook, found.text, actions, playbook === "inspect_nano_hdmi" ? { preview_image_b64: screen(), preview_caption: "Server screen" } : {});
    },
    netops_ai_job_status: answer,
    netops_ai_job_cancel: ({ job_id }) => {
      jobs.get(job_id).stopped = true;
      return { ok: true };
    },
    ultra_fleet_control: ({ action, node, enabled }) => {
      if (action === "status") return fleet;
      if (action === "refresh_hud") return { ok: true };
      if (action === "toggle_ai_credits") {
        for (const [name, n] of Object.entries(fleet.nodes)) if (!node || node === name) n.use_ai_credits = enabled;
        return { ok: true };
      }
      notice("The demo never signs in to Google. In the app, this opens Google's own sign-in page.");
      return { ok: false, error: "Sign-in is off in this demo" };
    },
    peer_cancel_job: ({ peer, job_id }) => {
      const p = snap.mesh.peers[peer];
      const job = p.active.find((j) => j.id === job_id);
      if (job) finish(p, job, "killed", "Stopped from the dashboard.");
      return { ok: true };
    },
    peer_monitor_settings: ({ peer, notify_mode }) => {
      snap.mesh.peers[peer].settings.notify_mode = notify_mode;
      return { ok: true };
    },
    peer_displays: () => ({ ok: true }),
    peer_mobile_probe: ({ peer }) => {
      snap.mesh.peers[peer].telemetry.probed_at = iso();
      return mesh();
    },
    peer_mobile_action: ({ action }) => (action === "location" ? { ok: true, location: { lat: 0, lon: 0, accuracy_m: 12 } } : { ok: true, transport: "demo" }),
    peer_handoff: ({ peer, project, title, body }) => {
      snap.mesh.peers[peer].inbox.unshift({ id: "note-visit-" + ++seq, from: snap.mesh.self, project, title, body, timestamp: iso() });
      return { ok: true };
    },
    peer_sync_plugin: ({ plugin_name, target_peer }) => ({ ok: true, plugin: plugin_name, target: target_peer, note: "Nothing was copied. This is a demo." }),
    homelab_config: () => ({ ok: true, message: "The demo keeps no settings file" }),
  };
};
