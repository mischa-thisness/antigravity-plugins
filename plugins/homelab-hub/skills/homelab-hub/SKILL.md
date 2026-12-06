---
name: homelab-hub
description: >-
  Open the unified Homelab Stack, Peer Mesh & Tailscale NOC dashboard (side pane & sidebar) or run
  live telemetry, configuration scaffolding/validation, Peer Mesh remote command/SSH/mobile monitoring,
  security/performance/reliability audits, RAM-only packet capture dissection, conntrack+DNS+ASN flow
  correlation, Antigravity AI suspicious-traffic hunting, and safe live tuning across Proxmox VE,
  OpenWrt + AdGuard Home, GL.iNet Wi-Fi APs, Sipeed NanoKVM-Pro OOB KVM, and Tailscale Peer Mesh hosts.
---

# Homelab Stack, Smart Home, Peer Mesh & Tailscale (`homelab-hub` v2.3.0)

Config-driven multi-host NOC dashboard, Home Assistant Smart Home cockpit, Peer Mesh Live Monitor, packet examiner, threat hunter, Tailscale control plane, and live tuning workbench powered by `~/.config/homelab/config.json`:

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
1. **Visual NOC & Smart Home Dashboard**: Call `open_homelab_hub()` (or `open_homelab_hub(tab="home"|"mesh"|"zima"|"slate"|"nano"|"inspect"|"tune"|"services")`).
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
