<!-- oled-neon:hero:start -->
<p align="center">
  <img src="assets/hero-banner.png" alt="Homelab — Config-Driven NOC · Peer Mesh · Tailscale" width="100%" />
</p>
<!-- oled-neon:hero:end -->

<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Homelab icon" /></td>
  <td><strong>Homelab (<code>homelab</code>)</strong> &nbsp;·&nbsp; <code>Config-Driven NOC · Deep Analytics · Smart Home · Peer Mesh · Tailscale</code><br/><sub>Config-driven Antigravity plugin &amp; 10-tab SEP-1865 MCP App uniting Proxmox VE, OpenWrt + AdGuard Home, Passive SPAN Deep Network Analytics (Zeek/JA4+, ntopng, VictoriaLogs, Grafana, 80GB PCAP Ring), Wi-Fi 7 AP, NanoKVM-Pro OOB, Home Assistant Smart Bulbs &amp; Plugs, RAM-only packet dissection, Antigravity Peer Mesh &amp; Tailscale Control Plane — 100% Python 3.10+ stdlib</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](../../LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20Zero--Pip%20Stdlib-06B6D4?style=flat-square)](#quick-start)
[![MCP Tools](https://img.shields.io/badge/MCP%20Tools-58%20Tools%20%2B%2010--Tab%20UI-6E56CF?style=flat-square)](#mcp-tools-homelab_netops)
[![Platforms](https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows%2011%20%7C%20Linux-222222?style=flat-square)](#quick-start)
[![Zero Flash Wear](https://img.shields.io/badge/Storage-Zero%20Flash%20Wear%20RAM%20PCAP-16A34A?style=flat-square)](#security--zero-flash-wear-guarantees)

[Live UI Showcase](#live-mcp-app-showcase) · [Architecture](#architecture--signal-flow) · [Quick Start](#quick-start) · [Partial-Stack Support](#enable-only-what-you-own) · [MCP Tools (58)](#mcp-tools-homelab_netops) · [Skills (6)](#included-skills) · [Configuration Guide](docs/CONFIGURATION.md) · [Changelog](CHANGELOG.md)

---

## Live MCP App Showcase

> Rendered directly from `scripts/dashboard_ui.html` with 100% synthetic demo data — works natively in Antigravity's side pane and full-page sidebar (`ui://homelab/dashboard.html`).

<p align="center">
  <img src="assets/screenshot.png" alt="Homelab — Live NOC Overview, Security/Performance/Reliability Posture & Dynamic Topology" width="100%" />
</p>

<p align="center">
  <img src="assets/showcase-tabs.png" alt="Homelab — Peer Mesh Live Monitor & Packet and Threat Lab (DFIR)" width="100%" />
</p>

---

## Highlights

- **Adaptive 4K Multi-Column 3D Isometric Dual-Plane NOC (`v2.6.0`–`v2.7.0`):** 10-tab, 12-track modular workspace (`Auto | 2 | 3 | 4` columns, `Full 4K | 2560 px | 1920 px`, per-widget `↔` / `⤢` / `▾` frames, `⌘K` command palette, Fahrenheit-first `°F` thermal telemetry with live `°F / °C` switcher, and an 8-domain Visual Glossary). Splits the interactive 3D topology into a **Behind-Desk Back Plane** (WAN, physical hypervisor + docked Virtual Guests Software Bay, behind-desk smart home) and a **Desk Workstation Front Plane** rendered with **18 hardware-accurate 3D isometric sprites** (`298.5 KB` WebP) plus 3 live companion diagrams (6-Port 2.5GbE Patch Panel, DNS/SPAN Pipeline, and Peer Mesh Constellation).
- **Live Real-Time RGB & Kelvin Smart Home Cockpit (`smart_home_core.py`, `Smart Home` Tab):** Pure-stdlib Home Assistant REST + WebSocket integration with physically accurate Kelvin-to-RGB optical emission on smart bulb sprites, live per-plug wattage & status LEDs, 6 scene presets, 24h/7d energy curves, 15A circuit headroom bar, Safety Locks & Auto-Off timers, per-device ESPHome configuration, hidden diagnostic entity toggles, Logbook, and HA Entity Explorer.
- **Passive SPAN Deep Network Analytics, Time-Machine PCAP & LogsQL (`net_sensor_core.py`, `Deep Analytics` Tab):** Config-driven 6-subtab forensic sensor view integrating **Zeek LTS + FoxIO JA4+/JA4SSH**, **ntopng + nDPI**, **VictoriaLogs 90-day LogsQL** (14 presets), **rolling zstd Time-Machine PCAP ring extraction** (`tshark` dissection), RITA-style beaconing & Abuse.ch/Spamhaus IOC correlation, 360° LAN + Tailscale Device Dossiers, and confirmation-gated `mitmproxy` TLS inspection.
- **100% Config-Driven, Zero-Secret Codebase (`~/.config/homelab/config.json`):** Every hostname, SSH alias, subnet CIDR, known device, listener baseline, Tailnet slug, and credential source lives strictly outside Git. One public codebase powers any homelab — from a single workstation running Tailscale + Peer Mesh to a full multi-gigabit stack.
- **Auto-Discovering Hardware Collectors:** Proxmox VE telemetry dynamically enumerates physical NICs, `vmbr*` Linux bridges, storage mounts (`/` + `/mnt/pve/*`), SMART SSD health, `vzdump` archives, and VMs/LXCs via single-shot `pvesh /cluster/resources` without hardcoded interface tables.
- **Zero-Flash-Wear Packet & Threat Lab (DFIR):** Streams live bounded binary `tcpdump` directly over SSH stdout into an in-memory Python dissector (TLS ClientHello SNI, DNS queries/answers, HTTP Host/Method, TCP flags) and correlates live OpenWrt conntrack flows with AdGuard Home DNS answers + ASN/Org/Country enrichment + Deep Analytics sensor intel — writing **zero bytes** to router NAND or hypervisor eMMC.
- **Inline Antigravity AI Analyst & Snapshot-Guarded Executor:** 6 push-button playbooks (*Heal Safe Warnings*, *Fix Blocked App*, *Why Is It Slow?*, *AI Inspect KVM Screen*, *Audit Mesh & SSH*, *Deep Forensics & Beacons*) plus a live mode switch between **Read-Only Analyst** and **Snapshot-Guarded Executor** (auto-snapshots the router VM before firewall edits).
- **Unified Peer Mesh Live Monitor & Ultra Fleet Switcher (`:8443` Tailscale HTTPS + OpenSSH + Android `:1822`):** Real-time visibility into in-flight remote commands, `agy -p` prompts, active SSH sessions, cross-machine file I/O, async handoffs, plugin syncing, display controls, native Android mobile edge telemetry, and multi-subscription (`U1`/`U2`) Ultra Fleet account alignment.
- **Built-In Tailscale Control Plane API v2 & Local CLI:** Inspect and manage tailnet devices, MagicDNS/Split DNS, ACL/grants HuJSON policies (with dry-run validation), auth keys, and local exit nodes from the same MCP server.
- **Zero External Python Dependencies:** Runs entirely on Python 3.10+ standard library across **macOS**, **Windows 11**, and **Linux**.

---

## Architecture & Signal Flow

<p align="center">
  <img src="assets/architecture.png" alt="Homelab Architecture & Signal Flow" width="100%" />
</p>

---

## Enable Only What You Own

You do **not** need all four hardware nodes to use Homelab. Toggle any combination of tiers in `~/.config/homelab/config.json` — posture scoring (`Security`, `Performance`, `Reliability`), topology rendering, and dropdown selectors automatically adapt to the exact tiers you enable:

| Tier / Module | Config Key | What You Get | Required Hardware |
| :--- | :--- | :--- | :--- |
| **Proxmox VE Hypervisor** | `nodes.pve.enabled` | Auto-discovered NICs & speeds, CPU/NIC thermals, SMART SSD wear, flash-guard checks, VM/LXC inventory, snapshot creation | Any Proxmox VE 8/9 host over SSH |
| **OpenWrt Router + AdGuard Home** | `nodes.zima.enabled` | Firewall (`fw4`) stealth checks, CAKE SQM, live conntrack + DNS + ASN flow correlation, RAM-only `tcpdump`, full AdGuard Home control | Any OpenWrt router (VM or bare-metal) over SSH; AdGuard optional |
| **GL.iNet / OpenWrt Wi-Fi AP** | `nodes.slate.enabled` | Wi-Fi 7 MLO / Wi-Fi 6 station telemetry, RSSI/SNR, PWM fan curves, TSENS thermals, LCD HUD controls, zero-IP IoT VLAN verification | GL.iNet (e.g. Slate 7 / Flint 2) or OpenWrt AP over SSH |
| **Sipeed NanoKVM-Pro OOB** | `nodes.nano.enabled` | Live inline HDMI screenshots, `/data` ISO vault mount/unmount, EDID switching, USB-NCM toggle, OOB isolation audit, BIOS HID keys | Sipeed NanoKVM-Pro (App 1.2+) over HTTPS/SSH |
| **Antigravity Peer Mesh** | `peer_mesh.enabled` | Live multi-machine job stream, `peer_exec`/`peer_ask`, SSH sessions, file I/O, plugin sync, display controls, mobile edge telemetry | 2+ workstations running `peer_daemon.py` or OpenSSH |
| **Tailscale Control Plane** | `tailscale.enabled` | Tailscale API v2 devices, MagicDNS, Split DNS, ACL HuJSON validate/update, auth keys, local CLI exit-node & ping controls | Tailscale CLI and/or OAuth v2 client credentials |
| **Smart Home (Home Assistant)** | `smart_home.enabled` | Full HA-level smart bulb & smart plug control, scene presets, 24h power sparklines, 15A headroom, Safety Locks, Auto-Off timers, per-device ESPHome config & hidden entity enable/disable, rename/area editor, logbook & Entity Explorer | Home Assistant REST + WebSocket API + Long-Lived Token |
| **Deep Network Analytics Sensor** | `net_sensor.enabled` | Passive SPAN zero-drop monitoring, 8+1 service controls, Zeek + FoxIO JA4+/JA4SSH, ntopng/Grafana/VictoriaLogs links, 80GB rolling zstd Time-Machine PCAP extractor, RITA beaconing & Abuse.ch/Spamhaus IOC engine, 360° Device Dossiers, Mobile Fusion & LogsQL Explorer | Passive SPAN LXC/VM running Zeek, VictoriaLogs (`:9428`), Forensic API (`:9440`) & optional Grafana/ntopng/mitmproxy |

---

## Quick Start

### 1. Install the Plugin

From the root of [`antigravity-plugins`](../../README.md):

```bash
# Preview install first (resolves python3 & $HOME automatically)
python3 install.py install --plugins homelab --dry-run

# Install and enable in ~/.gemini/config/
python3 install.py install --plugins homelab
```

On Windows PowerShell:

```powershell
python install.py install --plugins homelab
```

### 2. Scaffold Your Private Local Config

Create `~/.config/homelab/config.json` (owner-only `0600`, completely outside Git) via either the CLI or the MCP tool:

```bash
# CLI (from your installed plugin directory)
python3 ~/.gemini/config/plugins/homelab/scripts/homelab_config.py init
```

Or ask Antigravity directly:
> *"Run `homelab_config(action='scaffold')` and help me configure my Proxmox host and OpenWrt router."*

You can also click **Create Starter `config.json`** directly inside the Homelab dashboard banner on first launch.

### 3. Edit `~/.config/homelab/config.json` & Validate

Fill in the SSH aliases/IPs for the tiers you own (set `"enabled": false` on any tier you don't run), then validate:

```bash
python3 ~/.gemini/config/plugins/homelab/scripts/homelab_config.py validate
```

### 4. Open the Dashboard

Ask Antigravity:
- *"Open Homelab"* → calls `open_homelab_hub()`
- *"Open Peer Mesh Monitor"* → calls `open_mesh_monitor()`
- *"Run an AI threat hunt on my homelab network"* → calls `netops_threat_hunt()`

See **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)** for complete step-by-step setup of SSH keys, AdGuard Home API credentials, NanoKVM-Pro auth, Peer Mesh (`peers.json`), Tailscale OAuth v2, environment variable overrides, and partial-stack recipes.

---

## MCP Tools (`homelab_netops`)

**58 tools** across 8 operational domains (**49** agent-callable + **9** app-only UI endpoints):

### Dashboard, Overview & Configuration (4)
| Tool | Description |
| :--- | :--- |
| `open_homelab_hub` | Open the 10-tab 4K interactive Homelab NOC dashboard (`overview`, `home`, `mesh`, `sensor`, `zima`, `slate`, `nano`, `inspect`, `tune`, `services`). |
| `homelab_status` | Concise live operational status across all enabled nodes: health, Security/Performance/Reliability scores, thermals, NICs, flows, findings & recommendations. |
| `homelab_config` | Inspect (`get`, secrets redacted), validate (`validate`), or scaffold (`scaffold`) `~/.config/homelab/config.json` from `config.example.json`. |
| `netops_security_audit` | Run a full Security, Performance & Reliability posture audit with pass/warn/fail matrix and actionable tuning recommendations. |

### Packet Capture, Flow Forensics & Threat Hunting (3)
| Tool | Description |
| :--- | :--- |
| `netops_threat_hunt` | Full Antigravity AI Threat Hunt: correlates live conntrack flows + AdGuard DNS + ASN/Org/Country, runs bounded RAM-only `tcpdump` dissection, audits listeners, and runs 8 DFIR anomaly detectors. |
| `netops_packet_capture` | Bounded RAM-only live `tcpdump` (`max_packets <= 500`, `duration_s <= 15`) with validated BPF filter and inline TLS SNI / DNS / HTTP / TCP dissector. |
| `netops_flows_detail` | Query live conntrack flows with AdGuard DNS correlation and ASN/Org/Country enrichment, filterable by client IP, protocol, risk, or query. |

### Infrastructure Controls & Safe Reversible Tuning (4)
| Tool | Description |
| :--- | :--- |
| `netops_adguard_control` | Manage AdGuard Home: toggle protection, filtering, DNSSEC, Safe Browsing, Parental, optimistic cache, add/remove block/allow rules, DNS rewrites, refresh filters, or query logs. |
| `netops_zima_tune` | Safe reversible controls for Proxmox VE & OpenWrt router: CAKE SQM toggle, flow offloading, router VM snapshot creation, reload services, or guarded router VM reboot (`confirm=true`). |
| `netops_slate_tune` | Safe reversible controls for GL.iNet / OpenWrt Wi-Fi AP: PWM fan curve presets (`cool`/`balanced`/`quiet`), LCD brightness/blanking, or detailed Wi-Fi station diagnostics. |
| `netops_nano_control` | Full OOB NanoKVM-Pro cockpit: live inline HDMI JPEG capture, `/data` ISO vault list/mount/unmount, EDID switching, USB-NCM toggle, HID keystrokes (`confirm=true` for power/reboot keys). |

### Peer Mesh Live Monitor & Cross-Machine Coordination (16)
| Tool | Description |
| :--- | :--- |
| `open_mesh_monitor` | Open the Peer Mesh Live Monitor tab inside Homelab (`all` or specific peer). |
| `peer_activity` | Inspect live in-flight jobs, recent remote commands, and active OpenSSH sessions across configured mesh peers. |
| `peer_cancel_job` | Cancel/terminate a running remote command or `agy` job on a peer by job ID. |
| `peer_monitor_settings` | Get or update non-activating desktop HUD notification mode (`off`, `interactive`, `all`) on a peer. |
| `peer_list` / `peer_status` | List all configured peers with RTT/OS/daemon version/active jobs, or inspect detailed health & project roots of one peer. |
| `peer_ask` / `peer_exec` | Delegate an Antigravity prompt (`agy -p`) or execute a desktop-session command over `:8443` HTTPS (with automatic SSH fallback). |
| `peer_read_file` / `peer_write_file` | Read files/directories or write UTF-8 files across peer workstations. |
| `peer_plugins` / `peer_sync_plugin` | Inspect installed plugins on a peer or push a local plugin with automatic macOS/Windows/Linux `mcp_config.json` & `hooks.json` normalization. |
| `peer_handoff` | Post or read async project coordination handoff notes in a peer's inbox. |
| `peer_displays` | Sleep or wake desktop monitors while preserving system-awake assertions and audio state. |
| `peer_mobile_probe` / `peer_mobile_action` | Battery-safe on-demand probe and quick actions (`flex_display`, `full_mirror`, `ping_notify`, `adb_heal`, `clipboard_get`) for an Android mobile edge peer. |

### Tailscale Control Plane API v2 & Local CLI (13)
| Tool | Description |
| :--- | :--- |
| `ts_devices_list` / `ts_device_get` | List tailnet devices (filter by query, OS, online-only) or inspect routes, tags, and key expiry for one device. |
| `ts_device_update` / `ts_device_delete` | Authorize, tag, rename, toggle key expiry, update subnet routes, or delete stale devices (`confirm=true`). |
| `ts_dns_get` / `ts_dns_update` | Inspect or update MagicDNS, global nameservers, search paths, and Split DNS domains. |
| `ts_acl_get` / `ts_acl_validate_or_set` | Read tailnet ACL/grants HuJSON (+ ETag), dry-run validate changes, or apply policy updates. |
| `ts_keys_manage` | List, mint (with tags/reusable/ephemeral/preauthorized flags), or revoke Tailscale auth keys. |
| `ts_tailnet_settings` / `ts_api_raw` | Read/update tailnet-wide settings or issue validated Tailscale API v2 calls. |
| `ts_local_status` / `ts_local_control` | Inspect local `tailscale status --json`, `netcheck`, exit nodes, ping peers, or toggle exit node / `--accept-routes`. |

### Deep Network Analytics — Passive SPAN Sensor (5)
| Tool | Description |
| :--- | :--- |
| `netops_sensor_status` | Inspect passive SPAN sensor health, NIC drops, 8+1 service states (Zeek/JA4+, ntopng, VictoriaLogs, Vector, Grafana, PCAP ring, mitmproxy), IOC counts, and storage headroom. |
| `netops_sensor_device` | Build a merged LAN + Tailscale 360° Forensic Device Dossier (flows, DNS queries, JA4+ TLS fingerprints, beacons, IOC hits, and recent PCAP windows). |
| `netops_sensor_pcap` | Extract retroactive packets from the rolling zstd Time-Machine PCAP ring by IP/BPF/time window with inline `tshark` dissection and optional `.pcap` export. |
| `netops_sensor_query` | Run interactive VictoriaLogs LogsQL queries (or 14 built-in forensic presets) against the 90-day network telemetry lake. |
| `netops_sensor_control` | Execute key-only SSH allowlisted sensor controls (`run_intel_now`, `refresh_iocs`, `span_verify`/`span_reapply`, `zeek_status`/`zeek_deploy`, `service_action`, `pcap_prune`, `mitmproxy_start`/`stop` with `confirm=true`). |

### Smart Home — Home Assistant Cockpit (4)
| Tool | Description |
| :--- | :--- |
| `smarthome_status` | Inspect live Home Assistant bulbs, light groups, power-monitoring plugs, 15A circuit headroom, Wi-Fi RSSI/zero-WAN correlation, and active safety locks/timers. |
| `smarthome_light_control` | Control smart bulb power, brightness, Kelvin warmth, RGB color, transitions, scenes, indicator LEDs, and light groups. |
| `smarthome_plug_control` | Control smart plugs, 5-second power-cycles, Vampire-Off sweeps, Safety Locks, and Auto-Off countdown timers. |
| `smarthome_entity_config` | Rename devices, assign Areas, toggle hidden HA diagnostic/calibration entities, update ESPHome hardware configs, inspect Logbook, or invoke HA services. |

### App-Only Interactive UI Endpoints (9)
`netops_snapshot`, `mesh_snapshot`, `netops_sensor_snapshot`, `smarthome_snapshot`, `ultra_fleet_control`, `netops_ai_investigate`, `netops_ai_playbook`, `netops_ai_job_status`, `netops_ai_job_cancel` (scoped strictly to the MCP App frontend).

---

## Included Skills

| Skill | Trigger / Focus |
| :--- | :--- |
| [`homelab`](skills/homelab/SKILL.md) | Unified NOC dashboard, posture audits, packet capture dissection, AI threat hunting & safe tuning |
| [`mesh-monitor`](skills/mesh-monitor/SKILL.md) | Live cross-machine command stream, SSH visibility, job cancellation & desktop HUD alerts |
| [`peer-mesh`](skills/peer-mesh/SKILL.md) | Multi-machine Antigravity delegation (`peer_ask`/`peer_exec`), file I/O, handoffs & plugin syncing |
| [`nano-kvm`](skills/nano-kvm/SKILL.md) | Out-of-band BIOS/UEFI access, live HDMI screenshots, virtual `/data` ISO mounting & EDID/HID controls |
| [`tailscale`](skills/tailscale/SKILL.md) | Tailscale Control Plane API v2 (devices, DNS, ACLs, keys) & local node CLI management |
| [`weekly-home-network-audit`](skills/weekly-home-network-audit/SKILL.md) | Strictly read-only dual-vantage defensive home network & DFIR audit runbook |

---

## Security & Zero-Flash-Wear Guarantees

1. **Zero Secrets or Personal Data in Git:** All hostnames, IPs, SSH aliases, known devices, and credential references live in local owner-only `~/.config/homelab/config.json` (plus `~/.config/antigravity-mesh/peers.json` and `token` if Peer Mesh is enabled). Secret fields are automatically redacted in all status/config outputs.
2. **3-Tier Credential Resolution (Bring Your Own Secrets):**
   - **Priority 1 — Environment Variables:** `AGH_USER`/`AGH_PASS`, `NANO_USER`/`NANO_PASS`, `TAILSCALE_OAUTH_CLIENT_ID`/`TAILSCALE_OAUTH_CLIENT_SECRET` (or `TAILSCALE_API_KEY`).
   - **Priority 2 — Local Owner-Only JSON (`0600`):** `~/.config/homelab/adguard_creds.json`, `~/.config/homelab/nano_creds.json`, `~/.config/homelab/tailscale_oauth.json`.
   - **Priority 3 — Optional Headless 1Password CLI (`op`):** Only invoked if `op_item_id` is explicitly set in your config and `OP_SERVICE_ACCOUNT_TOKEN` (or token file) is present.
3. **Zero Flash Wear:** Live packet captures (`tcpdump`) stream binary stdout directly into RAM with hard caps (`max_packets <= 500`, `duration_s <= 15`) and never write continuous logs or PCAPs to router NAND or hypervisor eMMC.
4. **Validated BPF & Confirmation Gates:** BPF filters reject shell metacharacters; destructive or connectivity-disrupting controls (`reboot`, `delete`, BIOS `Ctrl+Alt+Del`, power keys) require explicit `confirm=true`.
5. **Verified Test Suite:** Run `python3 -m unittest discover -s tests -p "test_*.py" -v` to verify config loading, scaffolding, secret redaction, partial-stack posture scoring, CIDR classification, and live stdio JSON-RPC MCP framing offline.

---

## AI Authorship & Provenance

This plugin — including its config-driven telemetry collectors, passive SPAN forensic engine, Home Assistant Smart Home cockpit, RAM-only packet dissector, 10-tab 4K multi-column SEP-1865 MCP App UI, Peer Mesh & Tailscale integrations, unit tests, and documentation — was generated and built by **Gemini 4 Neon (Extra High / XHigh reasoning effort)** in **Google Antigravity**, under the direction, live hardware testing, and architectural review of Mischa.

---

## License

MIT License — Copyright (c) 2026 Mischa (`mischa-thisness`). See [LICENSE](../../LICENSE).
