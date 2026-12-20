---
name: homelab
description: >-
  Homelab, Smart Home, Peer Mesh & Tailscale NOC dashboard and live ops via `homelab_netops`:
  Proxmox VE, OpenWrt + AdGuard Home, Wi-Fi AP, NanoKVM-Pro, Home Assistant bulbs/plugs, RAM-only PCAP,
  flow/DNS threat hunting, and safe tuning.
---

# Homelab, UniFi VLAN Switch, Deep Analytics Sensor, Smart Home, Peer Mesh & Tailscale (`homelab` v2.10.0)

Config-driven multi-host NOC dashboard, Home Assistant Smart Home cockpit, Peer Mesh Live Monitor, packet examiner, threat hunter, Tailscale control plane, and live tuning workbench powered by `~/.config/homelab/config.json`:

- **Ubiquiti UniFi Managed VLAN Switch & DOCSIS Cable Modem (`unifi_switch`)**: Live 2.5GbE port faceplate, per-port speed/RX/TX/errors/drops, VLAN registry CRUD, Native/Tagged VLAN & STP & Broadcast Storm Guard editor, Flow Control/Jumbo/LED/Auto-Upgrade Guard toggles, confirmed switch/controller restarts (`netops_unifi_status`, `netops_unifi_control`), plus optional Hitron DOCSIS 3.1 Downstream/Upstream RF health telemetry.
- **Deep Network Analytics Sensor (`net_sensor` — Passive SPAN LXC / Appliance):** Full visibility and controllability over your passive SPAN analytics stack — zero-drop `tc clsact` + `act_mirred` mirror health & 60m sparkline, 8 core services (`zeek` + FoxIO `JA4+`/`JA4SSH`, `ntopng` + `nDPI`, `victorialogs` 90-day LogsQL lake, `vector`, `grafana-server` + 4 dashboard deep links, `net-pcap` 80GB rolling zstd Time-Machine ring, `net-collectors`, `net-api`), on-demand `net-mitmproxy` TLS lab switch, RITA-style beaconing / Abuse.ch Feodo + Spamhaus DROP IOC feeds / high-upload exfil / first-seen domain & JA4+ watchlist / unanswered S0 SYN scans, retroactive Time-Machine PCAP extraction (`netops_sensor_pcap`), merged LAN+Tailscale Device 360° dossiers (`netops_sensor_device`), mobile telemetry fusion (`pixel-telemetry`), interactive VictoriaLogs LogsQL Explorer (`netops_sensor_query`), and confirmation-gated SSH controls (`netops_sensor_control`).
- **Smart Home (`smart_home` — Home Assistant REST + WebSocket):** Full Home Assistant-level visibility and configuration for smart bulbs, light groups, and power-monitoring smart plugs — live brightness/Kelvin/RGB/transition/scene presets, 24h power sparklines, 15A circuit headroom, Safety Locks & Auto-Off timers (synced via `~/.config/homelab/lights_prefs.json`), 5s power-cycle, Vampire-Off sweep, per-device ESPHome hardware config (Boot State, Power-On State, Button Config, Default Fade, LED Config/Brightness), 1-click enable/disable of hidden HA diagnostic/calibration entities, inline device rename & Area assignment, full HA Entity Explorer & Logbook, and cross-correlated Wi-Fi RSSI + zero-WAN local-only verification.
- **Proxmox VE Hypervisor (`nodes.hypervisor`)**: Auto-discovered physical NIC matrix with live RX/TX Mbps/pps & optional per-die thermal probes, storage pool & SMART wear monitoring, eMMC/SSD flash guardrails, VM/LXC hardware configs, and 1-click snapshots.
- **OpenWrt Core Router & AdGuard Home (`nodes.router`)**: Conntrack table & firewall posture, SQM CAKE QoS, DoH proxies, DHCP leases/ARP inventory, Tailscale subnet router status, and full AdGuard Home control (toggles, blocklists, user block/allow rules, DNS rewrites, 24h histogram, and query log).
- **GL.iNet / OpenWrt Wi-Fi AP (`nodes.ap`)**: Wi-Fi 7 MLO / multi-band station telemetry, L2 IoT VLAN isolation checks, Qualcomm NSS/PPE/ECM hardware offload telemetry, thermal sensors + active PWM `gl_fan` curve presets, LCD backlight/stealth control, and NAND `/overlay` wear tracking.
- **Sipeed NanoKVM-Pro OOB KVM (`nodes.kvm`)**: True Out-of-Band BIOS/ISO rescue KVM over HTTPS + native 1.2.16 MCP, live HDMI signal & inline screenshots, virtual `/data` ISO vault (512B USB Flash Drive vs CD-ROM), EDID hot-swap, HID typing/macros (`bios_spam`), USB-NCM toggle, and latency benchmarking.
- **Peer Mesh Live Monitor (`mesh`)**: Real-time remote command & `agy -p` streaming (`stdout`/`stderr`), 1-click job kill, incoming OpenSSH session & login tracking, Android mobile edge telemetry & quick controls, desktop Displays Off (Awake) / Wake guards, async handoffs, and 1-click cross-host plugin sync.
- **Tailscale Control Plane (`tailscale`)**: Full Control Plane API v2 (`ts_*`) + local `tailscale` CLI management.

## First-Time Configuration
1. Run `homelab_config(action="scaffold")` (or `python3 scripts/homelab_config.py init`) to create `~/.config/homelab/config.json` from `config.example.json`.
2. Enable only the hardware tiers you own (`"enabled": true/false`) and fill in your SSH aliases, LAN/IoT CIDRs, optional Home Assistant URL (`smart_home.base_url`), and credentials (env vars, `~/.config/homelab/*_creds.json`, or optional headless 1Password `op`).
3. Verify with `homelab_config(action="validate")`.

## Playbook
1. **Visual NOC, UniFi Switch, Deep Analytics & Smart Home Dashboard**: Call `open_homelab_hub()` (or `open_homelab_hub(tab="unifi"|"sensor"|"home"|"mesh"|"zima"|"slate"|"nano"|"inspect"|"tune"|"services")`).
2. **Ubiquiti UniFi Switch & Cable Modem (`unifi_switch`)**:
   - Inspect live port speeds, VLAN tags, errors/drops, controller health, and DOCSIS 3.1 Downstream/Upstream RF levels: `netops_unifi_status(force=true)`.
   - Edit port Native/Tagged VLANs, STP, Broadcast Storm Guard, Flow Control, Jumbo Frames, LED, Auto-Upgrade Guard, or VLANs (destructive ops require `confirm=true`): `netops_unifi_control(...)`.
2. **Deep Network Analytics & Time-Machine PCAP (`net_sensor`)**:
   - Inspect live SPAN drops/pps/Mbps, 8+1 services, 19 VictoriaLogs streams, RITA beacons, IOCs, JA4+ fingerprints, and mobile fusion: `netops_sensor_status(hours=24)`.
   - Pull a merged LAN + Tailscale 360° forensic dossier for any host: `netops_sensor_device(device="...", hours=24)`.
   - Extract and dissect packets retroactively from the 80GB rolling zstd PCAP ring: `netops_sensor_pcap(minutes=60, preset="tls_sni", device="...")`.
   - Run any read-only VictoriaLogs LogsQL query across all streams: `netops_sensor_query(preset="adguard_blocked", hours=6)` or `netops_sensor_query(query="stream:zeek-ssl ja4:*")`.
   - Control sensor ops (`run_intel_now`, `refresh_iocs`, `span_verify`/`span_reapply`, `sync_devices`, `zeek_status`/`zeek_deploy`, `service_action`, `pcap_prune` with `confirm=true`, `mitmproxy_start` with `confirm=true` / `mitmproxy_stop`): `netops_sensor_control(...)`.
2. **Smart Home Bulbs & Plugs**:
   - Inspect live bulbs, light groups, plugs, 24h wattage, and hardware config entities: `smarthome_status()`.
   - Control bulbs/presets/Kelvin/RGB: `smarthome_light_control(...)`.
   - Control plugs, Safety Locks, Auto-Off timers, 5s power-cycle, Vampire-Off, LEDs, or shared prefs: `smarthome_plug_control(...)`.
   - Configure hardware selects/numbers, rename devices, assign HA Areas, enable/disable hidden HA diagnostic/calibration entities, inspect logbook/history, or call any HA service: `smarthome_entity_config(...)`.
3. **Concise Status / Posture Audit**: Call `homelab_status(force=true)` or `netops_security_audit(force=true)`.
4. **Deep Traffic Investigation / AI Threat Hunt**:
   - Call `netops_threat_hunt(capture_seconds=4, max_packets=120, interface="any")`.
   - Narrow to a specific device with `netops_flows_detail(search="...")` or `netops_packet_capture(vantage="zima", interface="eth0", bpf_filter="host <ip>", max_packets=120, duration_s=5)`.
5. **Safe Live Tuning**:
   - AdGuard Home: `netops_adguard_control(...)` (toggles, block/allow domains, rewrites, cache flush, querylog).
   - Router / Proxmox: `netops_zima_tune(...)` (`pve_vm_snapshot`, `set_flow_offloading`, `stop_stray_process`, `pve_fstrim`, `pve_nic_ethtool`, `block_ip_temp` with `confirm=true`).
   - Wi-Fi AP: `netops_slate_tune(...)` (`fan_curve`, `lcd_control`, `wifi_detail`).
   - OOB KVM: `netops_nano_control(...)` (`screenshot`, `iso_mount`, `edid_set`, `bios_spam`, `type_text`, `press_keys`, `usb_ncm` with `confirm=true`).

## Hard Safety & Flash Rules
- **Zero Flash Wear**: All packet captures stream strictly over stdout with hard packet (`<=500`) and duration (`<=15s`) caps. Never write continuous PCAPs or telemetry logs to router NAND or hypervisor eMMC.
- **Snapshot & Confirmation Gates**: Snapshot your router VM before firewall edits; require explicit `confirm=true` before `shutdown`/`reboot`, `Ctrl+Alt+Del`, `usb_ncm` toggle, or live firewall IP blocks.
