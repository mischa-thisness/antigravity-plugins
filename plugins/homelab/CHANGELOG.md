# Changelog

All notable changes to **Homelab (`homelab`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- **Linux `peer_displays` Keep-Awake Parity (`scripts/peer_mesh_core.py`):** Routed Linux `peer_displays` (`off`, `wake`, `status`, `--dry-run`, `--keep-awake`) through `~/.local/bin/display-off` (with automatic `hyprctl dispatch dpms` fallback) for full 3-OS keep-awake + keyboard-backlight + ScreenSaver-inhibit parity with macOS `display-off-kbd` and Windows `display-off.exe`.

### Fixed
- Peer daemon refuses all requests when its token file is empty, and warns at start about short tokens.
- The mesh token is no longer sent on when a peer answers with a redirect.
- A router, Proxmox or access point command is no longer run a second time through the fallback address after it failed or timed out.
- The dashboard stays live, and jobs can be cancelled, while a long tool runs.
- A sleeping peer is reported as unreachable after 10 seconds instead of 75.
- The configuration guide and README use the setting names the plugin reads.
- Error text and values from devices and peers are escaped in the dashboard.
- Power-cycling a plug retries turning it back on, also when the hub is closed.
- AI jobs no longer hang on bad output, and can be cancelled while starting.
- Long AI playbooks keep their instructions.
- AI suggestions for switch restart, VLAN delete, port off and controller stop now ask for confirmation instead of failing.
- Offline UniFi controllers and sensors no longer slow every refresh.
- Requests from a peer's LAN or IPv6 address are shown under that peer's name.
- Secrets are removed from the output of timed-out and cancelled commands; commands that fail to start no longer show as running.
- `mesh_watch` strips terminal control codes and skips peers without an address.
- Tailscale: invalid ACLs are reported as invalid, `expired_only` works, failed local actions show as errors.
- Plugin sync reports files that the peer refused.
- Overwriting the config keeps a backup.
- One failing data source no longer blanks the dashboard.
- The IP lookup cache is readable only by you.
- Faster handling of commands with a lot of output.
- **`peer_exec` no longer runs a command twice (`scripts/peer_mesh_core.py`):** Any daemon error, including a dropped connection or a timeout, used to repeat the command over SSH. SSH is now used only when no connection was opened; otherwise the result carries `may_have_run: true`. `transport="ssh"` runs over SSH on request, and `cwd` and `shell` are now honoured there.
- **Exact peer names (`scripts/peer_mesh_core.py`, `scripts/mesh_watch.py`):** A partial name could select the wrong machine (`min` matched `mac-mini`). Names must now match exactly, ignoring case; near misses are listed in the error.
- **Dashboard click handlers (`scripts/dashboard_ui.html`):** Values from devices and peers are now encoded for the script context, so a name with quotes can no longer break out of a button's handler.
- **Cross-OS Ultra Fleet OAuth & Dynamic Peer Resolution (`scripts/ultra_fleet_core.py`, `scripts/dashboard_ui.html`):**
  - Replaced hardcoded node aliases with dynamic `peers.json` lookup (`_resolve_node_info`), added PowerShell-safe SSH commands for Windows targets, added a base64 Peer Mesh Aqua-GUI FIFO bridge for remote macOS targets so macOS Login Keychain stays unlocked during OAuth, added `cancel_session` daemon recovery + post-login slot verification, and added **Skip → Continue** on failed nodes in `dashboard_ui.html` instead of clearing `ultraSyncQueue`.

## [2.10.0] - 2026-12-19

### Added
- **Studio-Grade Realistic 3D Hardware Renders (`assets/sprites/unifi_flex_mini.png`, `assets/sprites/wan_eero.png`):**
  - Replaced the flat matte Flex Mini 2.5G sprite with a photorealistic 3D isometric studio render of the Ubiquiti `USW-Flex-2.5G-5` featuring brushed-steel shielded 2.5GbE RJ45 ports, active emerald-cyan link LEDs on Ports 1–3, recessed Ubiquiti `U` emblem, royal-blue front status LED, and USB-C power port with crisp dark/light-theme alpha matting.
  - Upgraded `wan_eero.png` to a photorealistic 3D isometric studio render of the eero Pro 6E mesh router (pillowed porcelain-white glossy top, embossed silver wordmark, tapered satin sides, vented charcoal base, and glowing front status pinhole LED).
- **Live Internet Backbone & 3D Home Router Topology Map (`scripts/dashboard_ui.html`):**
  - Upgraded both the **3D Isometric NOC** Modem Room Back Plane (`1240×774`) and the **2D `⊞ Schematic`** view (`1120×342`, with `fmtTemp()` `°F/°C` support) with an explicit live **`INTERNET · ISP WAN`** backbone node (live status badge, WAN IP, ping RTT, packet loss, CAKE SQM bandwidth, and live `↓/↑ Mbps`) connected via an animated **`DOCSIS 3.1`** coax conduit into the cable modem, **`P1 · 2.5G V10`** into the Flex Mini 2.5G, **`P3 · 2.5G Trunk`** + **`🌐 V10+V30 Live`** badge into ZimaBoard 2, and an animated bidirectional **`P2 · 2.5G · VLAN 30 Eero-Feed`** conduit straight into a full 3D isometric **Home Router (eero Pro 6E)** node + live telemetry card (replacing the previous 25px pill stub).
- **Deep Live Home Router & Internet Uplink Connection Statistics (`scripts/unifi_switch_core.py`, `scripts/homelab_hub_mcp.py`, `scripts/dashboard_ui.html`):**
  - Added batched OpenWrt edge telemetry (`_fetch_router_edge_telemetry` + `_parse_router_edge_telemetry`) collecting live ISP WAN IP/gateway, external ping RTT/jitter/loss, CAKE SQM `pk_delay`/bandwidth, plus downstream home router hop latency/jitter/loss, ARP neighbor state, DHCP hostname & lease remaining TTL, active NAT flow count & TCP/UDP/established breakdown, top active services/ports, directional & combined `%` share of house WAN volume, and live `nftables` RFC1918 isolation firewall counters.
  - Expanded the **`UniFi Switch`** tab with a dedicated full-width **Home Router Connection** analytics panel (3D eero sprite, 4 live KPI cards, Home Router vs. Homelab WAN share bar, top active services pills, 1-click `Inspect Flows` jump, and verified `nftables` isolation audit strip) plus live Internet trunk telemetry in the Switch/Controller card and Overview synthesis card.

### Fixed
- **Tailscale / Remote-WAN Cable Modem Reachability Fallback (`scripts/unifi_switch_core.py`):** Added automatic batched SSH fallback via the configured OpenWrt router (`probe_via: "router_ssh"`) whenever direct HTTP to `192.168.100.1` is intercepted by a Tailscale exit node or remote WAN route, keeping DOCSIS 3.1 RF diagnostics 100% online everywhere.
- **Turn-0 Plugin Rule Slimming (`rules/AGENTS.md`):** Trimmed always-on `rules/AGENTS.md` (`472 → 350 tok`) while retaining full `tab="unifi"`, `netops_unifi_*`, `netops_sensor_*`, and zero-flash-wear guardrails.

## [2.9.0] - 2026-12-17

### Fixed
- **Zero-PATH Bulletproof SSH & Ultra Fleet Execution (`scripts/netops_core.py`, `scripts/ultra_fleet_core.py`, `install.py`):**
  - Resolved absolute `ssh.exe` (`C:\Program Files\OpenSSH\ssh.exe` → `System32\OpenSSH` → `PATH`), `sys.executable`, and `agy` binary paths internally so Proxmox VE, OpenWrt, Slate 7, Packet Lab, and Ultra Fleet never fail with `[WinError 2]` or false Offline states even inside stripped MCP subprocess environments.
  - Added `C:\Program Files\OpenSSH` to Windows plugin installer `PATH` injection in `install.py`.
- **Zero-Null Header Stats & Instant Cold-Start Live Throughput (`scripts/netops_core.py`, `scripts/unifi_switch_core.py`, `scripts/homelab_hub_mcp.py`, `scripts/dashboard_ui.html`):**
  - Added zero-delay in-probe NIC delta sampling across `PVE_COLLECT_PY` and UniFi switch poll-delta blending so `wan_rx_mbps`, `wan_tx_mbps`, `lan_rx_mbps`, `lan_tx_mbps`, and all per-port switch rates report live `Mbps` on the very first poll (no `null/100` gauges or fake `Idle`).
- **Slate 7 Wireless Client Parser & Radio Summary (`scripts/netops_core.py`, `scripts/dashboard_ui.html`):**
  - Fixed `_parse_wlanconfig_sta()` `assoc_time` regex matching middle MAC address octets (e.g. `95:12:61`) by scanning after column 18 with whitespace boundaries, and fixed radio header summary to report exact distinct devices, radio links, and MLO links.
- **Zero Footer Overlap & Jitter-Free Poll Refresh Stability (`scripts/dashboard_ui.html`):**
  - Replaced viewport-crushing `html, body { height: 100% }` + `min-height: 0` card clipping with fluid document flow so module content never overlaps `.footer-note`.
  - Stabilized 10-second background polls with `tabular-nums`, fixed KPI card heights, active-tab-only background re-rendering, `window.scrollY` preservation, and focus-guards on active form inputs (Smart Home + UniFi Port Editor).

### Added
- **Cross-Layer Homelab Intelligence & Synthesis (`Overview` tab):** Added a 6-card live synthesis panel deriving non-obvious operational insights across WAN/downstream traffic share, room electrical & smart plug load fingerprints, DOCSIS 3.1 RF + CAKE headroom, privacy/DNS/zero-drop SPAN, hardware longevity, and Peer Mesh posture; removed the redundant `⚡ Traffic Flow` toggle from the Live Homelab Map header.
- **Smart Home Plug Identification, Load-Share Bar & Zero-Outage LED Flash (`Smart Home` tab):** Added a live plug wattage breakdown bar, automatic hardware load & Wi-Fi RSSI fingerprinting clues on each plug card, 1-click inline **`🏷 Rename`** (`smarthome_entity_config(update_device)`), and **`🔴 Flash LED`** (toggles each KAUF plug's red indicator LED for 5s with zero power interruption).
- **UniFi Switch Live Port-to-Destination Flow Map & Dedicated Downstream Router Traffic Card (`UniFi Switch` tab):** Added live `↓/↑ Mbps` directly on each physical RJ45 faceplate tile, a 5-port visual Port-to-Destination flow grid, and a dedicated **Downstream Router Live Traffic** card displaying real-time `→ Into` vs `← From` Mbps, session GB, and `%` share of WAN volume (cross-correlated with OpenWrt VLAN subinterface counters).
- **Enlarged Peer Mesh Constellation & Exportable Audit Analytics (`Peer Mesh` tab):** Expanded the Tailscale Constellation SVG (`840×302`) with rich 3-line per-peer telemetry badges, added a live Audit Analytics summary strip (Filtered Events, Success Rate, Avg/P95 Latency, Top Category, Busiest Route), and added 1-click **`⬇ CSV`**, **`⬇ JSON`**, and **`📋 Copy`** export actions.
- **Tune & Audit Impact Badges & Switch/Modem Card (`Tune & Audit` tab):** Added honest recommendation badges (marking `flow_offloading: OFF` as already optimal for Packet Lab visibility), active cooling preset highlights, a UniFi Switch & Cable Modem tuning card, and a pass/warn/fail matrix verdict badge.

## [2.8.0] - 2026-12-17

### Added
- **Ubiquiti UniFi 2.5GbE Managed VLAN Switch & DOCSIS 3.1 Cable Modem Integration (`scripts/unifi_switch_core.py`, `assets/sprites/unifi_flex_mini.png`, `UniFi Switch` tab):**
  - Added config-driven (`unifi_switch.*` in `~/.config/homelab/config.json`) live telemetry, visual topology integration, posture scoring, and full port/VLAN/switch configuration via pure-stdlib UniFi Network Server REST API + optional Hitron/DOCSIS 3.1 cable modem JSON telemetry (`192.168.100.1`).
  - **3 New MCP Tools (61 total):** `netops_unifi_status`, `netops_unifi_snapshot` (app-only fast refresh), and confirmation-gated `netops_unifi_control` (`configure_port`, `set_switch_settings`, `set_auto_upgrade`, `locate`, `check_firmware`, `create_vlan`, `delete_vlan`, `restart_switch`, `controller_service`).
  - **19th & 20th Isometric 3D Hardware Renders & Interactive 5-Port Faceplate (`scripts/dashboard_ui.html`):** Added hardware-accurate studio renders `unifi_flex_mini.png` (`USW-Flex-2.5G-5` matte-white seamless front faceplate + USB-C + PoE IN) and `cable_modem.png` (`Hitron CODA56` upright waffle-grille tower) embedded as WebP base64 into `ISO_SPRITES`, upgraded the 3D Isometric NOC Back Plane with dedicated Cable Modem → Flex Mini 2.5G → ZimaBoard Trunk + Port 2 isolated downstream arrows, added `LXC 105` UniFi Controller to the Virtual Guests Bay, aligned NanoKVM-Pro wired LAN + USB HID links directly to ZimaBoard 2, and added the dedicated **`UniFi Switch`** tab (`open_homelab_hub(tab="unifi")`, hotkey `U`, `⌘K` palette, header `UNIFI` chip) featuring a clickable physical 5-port RJ45 faceplate (with Broadcast Storm Guard badges), live Port Config Editor, global switch toggles, VLAN Registry CRUD, and Hitron CODA56 per-channel RF diagnostics.
  - **5 New Posture & Audit Checks (`scripts/netops_core.py`, `scripts/homelab_hub_mcp.py`, `scripts/netops_ai.py`):** Added `rel_unifi_online`, `perf_unifi_errors`, `rel_unifi_auto_upgrade`, `rel_modem_rf_ds`, and `perf_modem_rf_us` checks across `homelab_status`, `netops_security_audit`, and AI Action Chips allowlist.
- **4-Node Ultra Fleet Account Switcher & Zero-Paste Clipboard OAuth (`scripts/ultra_fleet_core.py`, `scripts/homelab_hub_mcp.py`, `scripts/dashboard_ui.html`):**
  - Added app-only `ultra_fleet_control` and the **Ultra Fleet Account Switcher** card in the **Mesh** tab for config-driven multi-subscription (`U1`/`U2`) quota & alignment tracking across desktop, headless Linux, and Android peers.
  - Added 1-click **`Auto-Sync → U2 / U1`** sequential wizard with native host browser launch (`os.startfile` / `open`), scoped Win32/`pbpaste` Google OAuth clipboard auto-catching, automatic systemd/mobile daemon restart, `useAiCredits` toggles, and instant NanoKVM-Pro HUD refresh (`POST /action refresh_ai`).

## [2.7.0] - 2026-12-15

### Changed
- **Unified Brand & Plugin Slug (`homelab` / `homelab_netops`):** Renamed plugin slug from `homelab-hub` to **`homelab`** (`skills/homelab/SKILL.md` `/homelab`, `homelab_netops`, `ui://homelab/dashboard.html`) and unified all UI titles, sidebars, docs, and display copy under **`Homelab`**.

### Added
- **Hardware-Accurate Photorealistic 3D Sprite Overhaul (`assets/sprites/*.png`, `scripts/dashboard_ui.html`):**
  - Replaced & expanded the Nano Banana 3D isometric hardware pack to **18 alpha-matted sprites (`298.5 KB` WebP)** matching exact physical hardware designs: **GL.iNet Slate 7 (`GL-BE3600`)** matte-charcoal body with glowing cyan horizontal HUD & dual flat paddle antennas, **Sipeed NanoKVM-Pro Desk Edition** matte-black CNC block with 1.47" LCD & signature orange-ring knurled rotary dial, **ZimaBoard 2 (`1664`)** silver ribbed all-aluminum chassis atop its matching **2-Bay HDD Rack Tray (`ZBA073`)** + side 4-port 2.5GbE PCIe card, **arm-mounted workstations**, **smartphone on magnetic Qi2 circular desk mount**, **32" 4K OLED + top PTZ webcam on VESA desk arm**, **neutral frosted A19 smart bulb**, and **compact matte-white KAUF PLF12 smart plug**.
- **Desk-Accurate Dual-Plane 3D NOC & Docked Virtual Guests Bay (`scripts/dashboard_ui.html`):**
  - Split the 3D Isometric NOC into a **Behind-Desk Back Plane** (WAN Gateway, Physical ZimaBoard 2 + docked **`INSIDE ZIMABOARD 2 · VIRTUAL GUESTS (SOFTWARE BAY)`** clearly separating virtual VMs/LXCs like `OpenWrt`, `Always-On Agent`, `Deep Analytics SPAN Sensor`, and `Home Assistant` from physical desk hardware, plus Behind-Desk Smart Home) and a **Desk Workstation Front Plane** matching the real arm-mounted physical array (Left Arm Workstation, Front-Left Magnetic Mobile Mount, Center 32" OLED + PTZ Cam, Slate 7 perched above left side of Sonos Beam Gen 2, NanoKVM-Pro perched above right side of Sonos Beam Gen 2, Right Elevated Arm Workstation aligned with top of monitor).
- **Live Real-Time RGB & Kelvin Smart Bulb Rendering (`scripts/dashboard_ui.html`):**
  - Added physically accurate Kelvin-to-RGB conversion and multi-layer SVG optical emission (`multiply` glass-dome tinting + `screen` core luminance + radial wall bloom) over individual neutral frosted A19 bulb sprites so each bulb in the topology dynamically mirrors its exact live Home Assistant on/off state, RGB color or Kelvin warmth, and brightness percentage, alongside live per-plug wattage & status LEDs.

## [2.6.0] - 2026-12-15

### Added
- **Adaptive 4K Multi-Column Modular Viewport Engine (`scripts/dashboard_ui.html`):**
  - Added a 12-track responsive multi-column workspace grid (`Auto | 2 | 3 | 4` columns, `Full 4K | 2560 px | 1920 px` canvas width, `Compact | Standard | 4K Crisp | Large` fluid typography auto-scaling on `>=2300px` 4K displays, and `⊞ Multi-Pane / Quad-View` sub-view unpacking across Smart Home, Peer Mesh, Deep Sensor, and Packet Lab).
  - Added universal per-widget modular frame controls (`?` Explain, `↔` 1-Col/2-Col/Full span resize, `⤢` Full-Screen Focus/Maximize, and `▾` Fold/Collapse) persisted in `localStorage`.
- **Expanded 15-Sprite Nano Banana 3D Isometric Suite & 4 Interactive Live Diagrams (`assets/sprites/*.png`, `scripts/sync_iso_sprites.py`, `scripts/dashboard_ui.html`):**
  - Added 6 transparent 3D isometric hardware & forensic sprites (`deep_sensor`, `always_on_server`, `dns_shield_prism`, `tailscale_mesh`, `power_meter_plug`, `packet_forensics`).
  - Upgraded the 3D Isometric NOC Stage to 11 dynamic nodes (adding Passive SPAN `Deep Analytics Sensor`, 3rd Always-On Linux Mesh Peer, and wired/wireless KVM link auto-detection) alongside 3 new interactive diagrams: **6-Port 2.5GbE Physical RJ45 Patch Panel**, **End-to-End Traffic, DNS Shield & SPAN Pipeline**, and **Peer Mesh & Tailscale Constellation**.
- **Universal Smart Hover Tooltips, 45+ SVG Symbology Glyphs, `⌘K` Palette & 8-Domain Visual Glossary (`scripts/dashboard_ui.html`):**
  - Added device-class vector icons, 4-bar RF signal strength meters, radial SVG posture arc gauges, auto-jargon hover explainer cards (`#hlSmartTip`), `⌘K`/`Ctrl+K` quick command palette, `1–0` / `?` / `R` keyboard shortcuts, and an illustrated searchable **Visual Glossary & Plain-English Decoder** drawer.

### Changed
- **De-Cluttered 4-Role Command Hierarchy & Dockable Navigation (`scripts/dashboard_ui.html`):**
  - Consolidated the former 6-bar top chrome into a single-row Command Bar (`Fleet & Mesh Matrix ▾` popover + `Viewport ▾` + `✦ AI Playbooks ▾` command menu + `📖 Glossary`), grouped primary navigation into 4 semantic domains (`Command`, `Living & Fleet`, `Hardware`, `Security & Ops`) with 1-click **Grouped Top Bar vs. Docked Left Sidebar Rail** switching, and auto-condensed the 7 Hero KPI cards into a 1-line live ribbon on detail tabs.
- **Fahrenheit-First (`°F`) Thermal Telemetry (`scripts/dashboard_ui.html`, `scripts/netops_core.py`, `scripts/homelab_hub_mcp.py`):**
  - Standardized all CPU, NIC silicon die, SSD, Wi-Fi radio, PWM fan curve presets (`144°F / 154°F / 167°F`), KVM SoC, and mobile battery temperatures on Fahrenheit (`°F`) by default with a live `°F / °C` unit switcher and dual-unit hover tooltips.

## [2.5.0] - 2026-12-15

### Added
- **Deep Network Analytics & Passive SPAN Sensor Integration (`scripts/net_sensor_core.py`, `Deep Analytics` tab):**
  - Added full config-driven (`net_sensor.*` in `~/.config/homelab/config.json`) visibility, forensic inspection, and confirmation-gated controllability for passive SPAN network analytics containers/appliances running **Zeek LTS + FoxIO JA4+/JA4SSH**, **ntopng + nDPI**, **VictoriaLogs 90-day LogsQL lake**, **Vector**, **Grafana OSS**, **rolling 80 GB zstd Time-Machine PCAP ring**, **RITA-style Beaconing / Abuse.ch Feodo + Spamhaus DROP IOCs / First-Seen / Exfil intelligence**, and **on-demand `mitmproxy` TLS inspection lab**.
  - **6 New MCP Tools (57 total):** `netops_sensor_status`, `netops_sensor_snapshot` (app-only fast refresh), `netops_sensor_device` (merged LAN + Tailscale 360° Device Forensic Dossier), `netops_sensor_pcap` (retroactive Time-Machine zstd PCAP ring extractor + `tshark` dissection + optional `.pcap` export), `netops_sensor_query` (interactive VictoriaLogs LogsQL workbench with 14 forensic presets), and `netops_sensor_control` (authenticated SSH allowlisted controls: `run_intel_now`, `refresh_iocs`, `mitmproxy_start`/`mitmproxy_stop`, `service_action`, `span_verify`/`span_reapply`, `pcap_prune`, `sync_devices`, `zeek_status`/`zeek_deploy`).
  - **10-Tab Dashboard UI (`scripts/dashboard_ui.html`):** Added the dedicated **Deep Analytics** tab (`open_homelab_hub(tab="sensor")`) with 6 subtabs (*Overview & SPAN*, *Beacons, IOCs & Threats*, *TLS, JA4+ & DNS*, *Time-Machine PCAP*, *Device 360° & Mobile Fusion*, *LogsQL Explorer*), 60-minute live SPAN throughput sparkline, 8+1 service control matrix, live `mitmproxy` active safety banner, Grafana 4-dashboard quick launcher, header `SENSOR` status chip, Hero strip **Deep Analytics · SPAN** card, 1-click Overview **Dossier** links, Tune workbench card, and `All Running` sensor service/port inventory.
  - **Posture, Threat Hunt & Inline AI Fusion (`netops_core.py`, `netops_inspect.py`, `netops_ai.py`):** Added 5 Reliability & Security posture checks (`rel_sensor_online`, `rel_sensor_span`, `rel_sensor_storage`, `sec_sensor_ioc`, `sec_sensor_mitmproxy`), fused `deep_sensor_intel` directly into `netops_threat_hunt`, allowlisted `netops_sensor_*` 1-click AI Action Chips, and added the **`audit_deep_analytics`** ("Deep Forensics & Beacons") push-button AI playbook.

### Changed
- **Android `peer_ask` Effort & Timeout (`scripts/peer_mesh_core.py`):** Forwarded optional `effort` reasoning level to Android mobile bridge peers and raised the Android prompt timeout ceiling from `300s` to `420s`.

## [2.4.0] - 2026-12-13

### Added
- **4-Node Mesh & Native Android `agy` Bridge (`scripts/peer_mesh_core.py`, `scripts/dashboard_ui.html`):**
  - Routed `peer_status` and `peer_ask` on Android peers natively to SovereignDeck `:1822` (`/status`, `/agy/status`, `POST /agy/prompt`) using scoped mobile bridge credentials (`pixel-bridge/secrets.json` only, never sending desktop `mesh_token`), plus 5 new `peer_mobile_action` controls (`agy_status`, `agy_start`, `agy_stop`, `location`, `tts_speak`).
  - Excluded headless Linux servers (e.g., always-on LXC nodes) from `peer_displays(target="all")` fanouts and added `ALWAYS-ON` / `AGY ACTIVE` badges and 1-click `Start/Stop AGY` & `GPS` controls in the Peer Mesh UI.
- **Automated Backups, Always-On Watchdog & 4× Faster Proxmox Probes (`scripts/netops_core.py`, `scripts/homelab_hub_mcp.py`, `scripts/dashboard_ui.html`, `tests/test_homelab_hub.py`):**
  - Added config-driven Proxmox `vzdump` backup discovery (`/mnt/pve/*/dump/`), `pve_vzdump` action in `netops_zima_tune`, and always-on Watchdog/Sync/Restic telemetry & Reliability posture checks.
  - Replaced per-guest sequential `qm`/`pct` subprocesses in `PVE_COLLECT_PY` with a single `pvesh /cluster/resources` call + direct `/etc/pve/*.conf` reads (~4× faster collection), reconciled the 3D isometric `dashboard_ui.html` + `sync_iso_sprites.py`, and expanded unit tests to `9/9` passing.

### Fixed
- **Windows 1Password Wrapper & NanoKVM MCP Session Retry (`scripts/netops_core.py`):** Prefer `~/.local/bin/op.exe` zero-prompt service-account wrapper on Windows before demanding ambient `OP_SERVICE_ACCOUNT_TOKEN`, and only force credential refresh in `NanoKVMClient.mcp_call()` on HTTP `401`/`403` auth errors rather than `400`/`404` session resets.

### Changed
- **Turn-1 Context-Budget Slimming (`mcp_config.json`, `skills/*/SKILL.md`):** Demoted 4 low-frequency eager tools (`open_homelab_hub`, `open_mesh_monitor`, `netops_threat_hunt`, `peer_activity`) to lazy while preserving sidebar/side-pane MCP App entrypoints and keeping `homelab_status` + `peer_status` eager; tightened YAML frontmatter descriptions across all 6 skills.
- **OLED × Google Neon Visual Suite & Copy Polish (`assets/`, `plugin.json`, `README.md`, `skills/homelab/SKILL.md`):** Regenerated pure-vector `#000000` OLED Signal Emerald (`#00FF94`) `logo.svg`, `icon.png`, `hero-banner.png`, `social-preview.png`, `architecture.png`, `screenshot.png`, and `showcase-tabs.png`, and focused plugin metadata on concrete Proxmox/OpenWrt/Smart Home/Peer Mesh/Tailscale capabilities.

## [2.3.0] - 2026-12-05

### Added
- **Smart Home & Home Assistant Cockpit (`scripts/smart_home_core.py`, `Smart Home` tab):** Added a dedicated, config-driven **Smart Home** tab (`open_homelab_hub(tab="home")`) backed by pure-stdlib Home Assistant REST + RFC 6455 WebSocket registry APIs (`smart_home.*` in `~/.config/homelab/config.json`).
  - **Bulbs & Plugs Control Cockpit:** Master brightness, warm-to-cool Kelvin slider, full RGB color picker, 6 scene presets (`Night`, `Dim`, `Cozy`, `Bright`, `Daylight`, `Ember`), light groups, per-bulb/per-plug cards with live Wi-Fi RSSI/PHY correlation from the AP and zero-WAN local-only verification from OpenWrt, 15A circuit headroom meter, Safety Locks & Auto-Off countdown timers (synced via `~/.config/homelab/lights_prefs.json`), 5s power-cycle, Vampire-Off sweep, and indicator LED blackout sync.
  - **Home Assistant-Level Device & Entity Registry Configuration:** Per-device expandable config drawers & Fleet Hardware Config Matrix for inline device renaming, Area assignment, live ESPHome config controls (`Power On State`, `Default Fade`, `Boot State`, `Button Config`, `Blue/Red LED Config & Brightness`), bulk-apply fleet controls, and 1-click Enable/Disable of hidden HA diagnostic & calibration entities (`IP Address`, `Uptime`, `Restart Firmware`, `Scale Power/Voltage/Current`, `Use Threshold`, `Debounce Time`, `Cold/Warm RGB`, `Max Power`).
  - **Power & Energy Analytics + HA Entity Explorer & Logbook:** Multi-window (`6h`/`24h`/`48h`/`7d`) multi-plug SVG power curves, daily kWh / cost / 30-day projection breakdown, standby audit, searchable complete HA Entity Registry table, live HA Logbook viewer, and generic HA Service Caller.
  - **New Smart Home MCP Tools (51 total):** `smarthome_status`, `smarthome_snapshot` (app-only fast refresh), `smarthome_light_control`, `smarthome_plug_control`, and `smarthome_entity_config`, plus allowlisted AI Action Chips in `scripts/netops_ai.py`.

### Changed
- **Dual-Theme Pure Vector Icon (`assets/logo.svg`, `assets/icon.png`):** Replaced the 46.6 KB base64-wrapped dark raster PNG favicon with a crisp 1.3 KB pure geometric cyan-teal 3-layer isometric vector SVG (`viewBox="0 0 64 64"`) and 256×256 alpha-transparent `icon.png` for clear 18px sidebar and catalog legibility across Dark and Light themes.

## [2.2.0] - 2026-12-04

### Added
- **Config-Driven Public Architecture (`scripts/homelab_config.py`):** Pure Python 3.10+ stdlib configuration loader reading `~/.config/homelab/config.json` (with `HOMELAB_CONFIG_PATH` override, mtime auto-reload, environment variable overrides, secret redaction, and CLI `init|validate|status`).
- **Ready-to-Edit Templates:** Added `config.example.json` and `peers.example.json` with zero hardcoded personal data, IPs, hostnames, or credentials.
- **New `homelab_config` MCP Tool:** Inspect (secrets redacted), validate, or scaffold `~/.config/homelab/config.json` directly from Antigravity or any MCP client (bringing total tools to 46).
- **Dynamic First-Time Setup UI & Partial-Stack Adaptation:** Added an inline setup banner with 1-click starter config scaffolding in `scripts/dashboard_ui.html`, dynamic topology SVG generation driven by configured nodes and live mesh peers, dynamic dropdowns, and partial-stack posture scoring so enabling any subset of tiers produces accurate Security, Performance, and Reliability scores.
- **Auto-Discovering Proxmox Collector:** `PVE_COLLECT_PY` now dynamically discovers physical NICs, `vmbr*` bridges, root + `/mnt/pve/*` storage mounts, SMART SSD models, and node hostname on any Proxmox VE host.
- **3-Tier Bring-Your-Own-Secrets Credential Loader:** Supports environment variables → local owner-only `0600` JSON files (`adguard_creds.json`, `nano_creds.json`, `tailscale_oauth.json`) → optional headless 1Password CLI (`op`) only when `op_item_id` is explicitly configured.
- **Offline Unit Test Suite (`tests/test_homelab_hub.py`):** 6 deterministic stdlib tests validating config defaults, scaffolding/validation, env overrides & redaction, partial-stack posture scoring, CIDR classification, and live stdio JSON-RPC MCP framing.
- **Documentation & Sovereign Studio Visuals:** Added full [README.md](README.md), [docs/CONFIGURATION.md](docs/CONFIGURATION.md), Sovereign Studio hero banner, social preview, engineering architecture schematic, squircle icon, and 2x Retina synthetic-data MCP App screenshots.

### Changed
- **Zero-PII Public Hardening:** Removed all hardcoded private LAN/IoT/upstream CIDRs, SSH aliases, hostnames, Tailscale tailnet identifiers, and 1Password item IDs across all Python modules, UI templates, `rules/AGENTS.md`, and all 6 `skills/*/SKILL.md` guides.
- **Portable `mcp_config.json`:** Standardized on portable `python3`, `${PLUGIN_ROOT}`, and `${HOME}` placeholders for cross-OS `install.py` normalization across macOS, Windows 11, and Linux.
- **Updated Skills Reference:** Fixed legacy `tailscale-admin_control` tool namespace references in `skills/tailscale/SKILL.md` to `homelab_netops`.

## [2.1.0] - 2026-11-30

### Added
- **Unified Tailscale Control Plane API v2 & Local CLI (`scripts/tailscale_core.py`):** Absorbed the former standalone `tailscale-admin` plugin directly into `homelab_netops` with 13 tools (`ts_devices_list`, `ts_device_get`, `ts_device_update`, `ts_device_delete`, `ts_dns_get`, `ts_dns_update`, `ts_acl_get`, `ts_acl_validate_or_set`, `ts_keys_manage`, `ts_tailnet_settings`, `ts_api_raw`, `ts_local_status`, `ts_local_control`) and the `tailscale` skill.

## [2.0.0] - 2026-11-26

### Added
- **Unified Peer Mesh Live Monitor (`scripts/peer_mesh_core.py`, `scripts/mesh_watch.py`):** Consolidated the former standalone `peer-mesh` plugin into Homelab with live in-flight remote job streaming, OpenSSH session visibility, cross-machine `peer_ask`/`peer_exec`, file I/O, async handoffs, cross-OS plugin syncing, display awake controls, mobile edge telemetry, and the dedicated **Peer Mesh** dashboard tab (`open_mesh_monitor`).

## [1.2.0] - 2026-11-18

### Added
- **Push-Button AI Playbooks & Snapshot-Guarded Executor:** Added 5 1-click AI playbooks (*Heal Safe Warnings*, *Fix Blocked App*, *Why Is It Slow?*, *AI Inspect KVM Screen*, *Audit Mesh & SSH*), Read-Only Analyst vs. Snapshot-Guarded Executor toggle (auto-snapshotting the router VM prior to firewall edits), and inline clickable action chips.

## [1.1.0] - 2026-11-10

### Added
- **Inline Antigravity AI Network Analyst (`scripts/netops_ai.py`):** Added streaming inline AI investigation drawer inside the SEP-1865 MCP App with live telemetry context, throughput history charts, and 1-click threat investigation buttons.

## [1.0.0] - 2026-11-01

### Added
- **Initial Homelab Network Command MCP App:** 4-node parallel telemetry collector (`scripts/netops_core.py`), zero-flash-wear stdout `tcpdump` packet dissector & 8-detector DFIR threat hunter (`scripts/netops_inspect.py`), AdGuard Home & safe reversible tuning tools, and interactive SEP-1865 dashboard UI.
