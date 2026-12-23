# Homelab Configuration Guide

Homelab (`homelab`) keeps **100% of your private topology, SSH hosts, IP addresses, device inventory, and credentials strictly outside Git** in local owner-only configuration files under `~/.config/homelab/` (and optionally `~/.config/antigravity-mesh/` for Peer Mesh).

You can enable **any subset** of hardware tiers and software integrations — from **Tailscale + Peer Mesh only** (zero routers/hypervisors required) up to a complete **Proxmox VE + OpenWrt + AdGuard Home + Wi-Fi 7 AP + NanoKVM-Pro OOB** stack.

---

## 1. Quick Scaffold & Validation

```bash
# 1. Create ~/.config/homelab/config.json from config.example.json (0600 permissions)
python3 ~/.gemini/config/plugins/homelab/scripts/homelab_config.py init

# 2. Validate your config, CIDR syntax, SSH key path & enabled tiers
python3 ~/.gemini/config/plugins/homelab/scripts/homelab_config.py validate

# 3. Inspect redacted effective configuration
python3 ~/.gemini/config/plugins/homelab/scripts/homelab_config.py status
```

You can override the config location with `HOMELAB_CONFIG_PATH=/path/to/config.json`. Changes to `config.json` are detected automatically via file `mtime` — no MCP server restart is required.

---

## 2. Schema Reference (`~/.config/homelab/config.json`)

Start from [`config.example.json`](../config.example.json):

### Top-Level Fields
- `stack_name` *(string)*: Display title in the NOC dashboard header (e.g. `"My Homelab"`).
- `ssh_key` *(string)*: Path to your default Ed25519 SSH private key (e.g. `"~/.ssh/id_ed25519"`). Leave blank `""` to use your default `~/.ssh/config` identity and SSH agent.
- `op_vault` *(string, optional)*: 1Password vault name or ID used **only** if you explicitly configure `op_item_id` on a service.

### Network & Subnets (`network`)
Used for CIDR scope classification (`homelab-lan`, `iot-vlan`, `upstream-lan`, `tailscale`, `public`) and OOB isolation checks:

```json
"network": {
  "lan_cidr": "192.168.1.0/24",
  "iot_cidr": "192.168.20.0/24",
  "iot_vlan_label": "VLAN 20 IoT",
  "upstream_cidr": "192.168.0.0/24",
  "upstream_label": "ISP Gateway",
  "local_domain": "homelab.home.arpa"
}
```

### Hardware Nodes (`nodes`)

#### A. Proxmox VE Hypervisor (`nodes.pve`)
- Set `"enabled": true`, `"ssh_host"` (matches `~/.ssh/config` Host alias or `root@192.168.1.2`), `"ip"`, `"web_url"`.
- **Auto-Discovery:** Physical NICs, `vmbr*` bridges, `/` + `/mnt/pve/*` disk mounts, SMART SSD model/health, and VMs/LXCs are automatically discovered!
- **Optional `nic_labels`:** Add human-friendly port labels, chip names, and peers for any interface (`"nic0": {"port_label": "Port 1 (WAN)", "chip": "Intel I226-V", "peer": "ISP Modem"}`). Any unmapped NIC still appears automatically with its kernel interface name, driver, speed, throughput, and thermal readings.
- **`router_vmid`:** If your OpenWrt router runs as a Proxmox VM (e.g. VMID `100`), setting `router_vmid` unlocks Snapshot-Guarded AI Playbooks (automatic pre-change snapshots before firewall edits) and guarded VM reboot controls. Set to `null` if your router is bare-metal.

#### B. OpenWrt Core Router + AdGuard Home (`nodes.zima`)
- Set `"enabled": true`, `"ssh_host"`, `"ip"`, and `"capture_interfaces"` (e.g. `["eth0", "eth1", "tailscale0", "any"]`).
- **Requirements on OpenWrt:** SSH key auth; optional `tcpdump-mini` (or `tcpdump`) for RAM-only packet dissection.
- **AdGuard Home (`nodes.zima.adguard`):**
  - Set `"enabled": true` and `"base_url"` (e.g. `"https://192.168.1.1:3000"` or `"http://192.168.1.1:3000"`).
  - Set `"verify_tls": false` if using a self-signed LAN cert.
  - Supply credentials via any of the 3 supported tiers in [Section 3](#3-credential-priority-3-tier-bring-your-own-secrets).

#### C. GL.iNet / OpenWrt Wi-Fi AP (`nodes.slate`)
- Set `"enabled": true`, `"ssh_host"`, `"ip"`, `"has_pwm_fan"` (`true` for Slate 7 / Flint 2 active fan controls), `"has_lcd_hud"` (`true` for Slate 7 ST7789 LCD controls), and `"capture_interfaces"`.
- Automatically reads `iw` station telemetry, Wi-Fi 7 MLO / EHT / WPA3-SAE capability, thermal zones, fan duty, and `/overlay` NAND usage.

#### D. Sipeed NanoKVM-Pro OOB (`nodes.nano`)
- Set `"enabled": true`, `"ssh_host"`, `"primary_host"` (e.g. `"kvm.your-tailnet.ts.net"`), optional `"fallback_host"` (LAN/OOB IP), and `"web_url"`.
- Supply NanoKVM-Pro web login credentials via any of the 3 supported tiers in [Section 3](#3-credential-priority-3-tier-bring-your-own-secrets).
- Automatically checks OOB network isolation (confirming the KVM cannot directly reach your main `lan_cidr` when placed on an upstream/guest OOB Wi-Fi + Tailscale network).

#### E. Home Assistant Smart Home (`smart_home`)
- Set `"enabled": true`, `"base_url"` (e.g. `"http://192.168.1.6:8123"` or `"http://homeassistant.local:8123"`), `"web_url"`, and optional `"utility_rate_per_kwh"` / `"circuit_limit_watts"`.
- Connects over both Home Assistant REST (`/api/states`, `/api/services`, `/api/history`, `/api/logbook`) and Home Assistant WebSocket (`/api/websocket`) to auto-discover smart bulbs, light groups, power-monitoring smart plugs, areas, and every active or hidden ESPHome hardware configuration & diagnostic entity.
- Supply your Home Assistant Long-Lived Access Token via `HA_URL` + `HA_TOKEN`, owner-only `~/.config/homelab/ha_creds.json` (`{"url": "http://...", "long_lived_token": "..."}`), or optional `smart_home.op_item_id`.
- Safety Locks, utility rate, circuit headroom limit, and Night LED blackout preferences sync via `~/.config/homelab/lights_prefs.json`.

#### F. Deep Network Analytics Passive SPAN Sensor (`net_sensor`)
- Set `"enabled": true`, `"ip"` (or explicit `"api_url"`, `"vlogs_url"`, `"grafana_url"`, `"ntopng_url"`, `"mitmproxy_url"`), `"ctid"` (e.g. `104`), and `"pve_ssh_host"` (or direct `"ssh_host"` for non-Proxmox hosts).
- **Fast Read Path:** Queries the sensor Forensic API (`:9440/health`, `/intel`, `/device`, `/pcap/inspect`) and VictoriaLogs native LogsQL `| stats` (`:9428/select/logsql/query`) in parallel over read-only LAN HTTP.
- **Authenticated Control Path:** All operational controls (`run_intel_now`, `refresh_iocs`, `service_action`, `span_verify`/`span_reapply`, `pcap_prune`, `sync_devices`, `zeek_deploy`, `mitmproxy_start`/`mitmproxy_stop`) execute strictly over key-only SSH (`pct exec <ctid>` on Proxmox or direct `ssh_host`) with allowlists and `confirm=true` gates.
- Optional environment variable overrides: `HOMELAB_SENSOR_IP`, `HOMELAB_SENSOR_URL`, `HOMELAB_SENSOR_VLOGS_URL`.

#### G. Ubiquiti UniFi Managed VLAN Switch & DOCSIS Cable Modem (`unifi_switch`)
- Set `"enabled": true`, `"controller_url"` (e.g. `"https://192.168.1.9:8443"`), `"site": "default"`, `"switch_ip"` (optional filter when multiple UniFi switches exist), and optional `"controller_ctid"` / `"pve_ssh_host"` for LXC controller restart.
- Optional `"cable_modem"` sub-object (`"enabled": true`, `"url": "http://192.168.100.1"`, `"type": "hitron"`) polls local DOCSIS 3.1 Downstream/Upstream RF SNR, power levels, and uncorrectable codewords directly from your cable modem's LAN status page.
- Optional `"downstream_router"` sub-object (`"enabled": true`, `"label": "Downstream Wi-Fi"`, `"ip": "192.168.30.7"`, `"vlan": 30`) surfaces Router-on-a-Stick downstream gateway reachability alongside the switch faceplate.
- Supply UniFi Network Server local admin credentials via `UNIFI_USER`/`UNIFI_PASS`, owner-only `~/.config/homelab/unifi_creds.json` (`{"username": "...", "password": "..."}`), or optional `unifi_switch.op_item_id`.

### Known Devices & Expected Listeners (`known_devices`, `expected_listeners`)
- `known_devices`: Map LAN/IoT IP addresses to friendly names, roles, and connection media (`{"name": "workstation", "role": "Linux Desktop", "medium": "Wired 2.5GbE"}`). Any unlisted DHCP/ARP client still appears cleanly via its DHCP lease hostname or IP.
- `expected_listeners`: Per-node baseline of expected open listening ports (`pve`, `zima`, `slate`, `nano`) so `netops_security_audit` and `netops_threat_hunt` flag any unexpected socket immediately.

---

## 3. Credential Priority (3-Tier Bring-Your-Own-Secrets)

Homelab never stores plaintext secrets inside `config.json` or Git. For each authenticated service (**AdGuard Home**, **NanoKVM-Pro**, **Tailscale Control Plane**), credentials resolve in strict priority order:

| Priority | Source | AdGuard Home | NanoKVM-Pro | Tailscale Control Plane API v2 |
| :---: | :--- | :--- | :--- | :--- |
| **1 (Highest)** | **Environment Variables** | `AGH_USER`, `AGH_PASS` | `NANO_USER`, `NANO_PASS` | `TAILSCALE_OAUTH_CLIENT_ID` + `TAILSCALE_OAUTH_CLIENT_SECRET` *(or `TAILSCALE_API_KEY`)* |
| **2 (Recommended)** | **Owner-Only Local JSON (`0600`)** | `~/.config/homelab/adguard_creds.json` | `~/.config/homelab/nano_creds.json` | `~/.config/homelab/tailscale_oauth.json` |
| **3 (Optional)** | **Headless 1Password SA (`op`)** | Only if `adguard.op_item_id` is set | Only if `nano.op_item_id` is set | Only if `tailscale.op_item_id` is set |

### Local JSON Credential Formats (`chmod 600`)

**`~/.config/homelab/adguard_creds.json`** and **`~/.config/homelab/nano_creds.json`**:
```json
{
  "username": "admin",
  "password": "your-strong-password"
}
```

**`~/.config/homelab/tailscale_oauth.json`**:
```json
{
  "client_id": "k123456CNTRL",
  "client_secret": "tskey-client-...",
  "tailnet": "your-tailnet-id-or-domain"
}
```

> **Tip (Tailscale Local CLI Only):** Even without Tailscale API v2 OAuth credentials, `ts_local_status` and `ts_local_control` work out of the box using your locally signed-in `tailscale` CLI binary.

---

## 4. Antigravity Peer Mesh Setup (`~/.config/antigravity-mesh/`)

To monitor and coordinate multiple workstations (and optional Android mobile edge peers) inside Homelab:

1. Copy [`peers.example.json`](../peers.example.json) to `~/.config/antigravity-mesh/peers.json` (`chmod 600`) and list each machine's Tailscale IP / MagicDNS hostname, port (`8443`), OS, and SSH alias.
2. Generate a shared 32-byte random hex token into `~/.config/antigravity-mesh/token` (`chmod 600`) across your peers:
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))" > ~/.config/antigravity-mesh/token
   chmod 600 ~/.config/antigravity-mesh/token
   ```
3. Run your Peer Mesh daemon on `127.0.0.1:18789` (exposed strictly to your tailnet via `tailscale serve --bg --https=8443 http://127.0.0.1:18789`).
4. `peer_exec` falls back to SSH (where configured) only when the daemon could not be contacted at all. If the daemon answers with an error or the connection drops, the command may already have run, so it is reported with `may_have_run: true` and not repeated. Pass `transport="ssh"` to run over SSH on purpose, for example when the daemon is down behind `tailscale serve`.
5. Peer names must match exactly (case is ignored). A partial name such as `mac` returns the close matches instead of picking one.

---

## 5. Common Partial-Stack Recipes

### Recipe A: Peer Mesh + Tailscale Only (Zero Homelab Hardware)
Set all four `nodes.*.enabled` flags to `false`, keep `peer_mesh.enabled: true` and `tailscale.enabled: true`. All Peer Mesh (`peer_*`, `open_mesh_monitor`) and Tailscale (`ts_*`) tools work at 100% with clean zero-error NOC posture.

### Recipe B: Proxmox VE + OpenWrt + AdGuard Home (No GL.iNet AP or NanoKVM)
Set `nodes.pve.enabled: true`, `nodes.zima.enabled: true`, `nodes.slate.enabled: false`, `nodes.nano.enabled: false`. Posture gauges score only Proxmox + OpenWrt + AdGuard, and the live topology SVG renders your exact active nodes.

### Recipe C: OpenWrt Router + Packet Threat Lab Only (Bare-Metal Router)
Set `nodes.zima.enabled: true` with `nodes.pve.enabled: false`, `nodes.slate.enabled: false`, `nodes.nano.enabled: false`. Full conntrack + AdGuard DNS + ASN flow correlation, RAM-only `tcpdump` dissection, and 8-detector AI Threat Hunting work independently of Proxmox.

---

## 6. Environment Variable Quick Overrides

| Variable | Overrides |
| :--- | :--- |
| `HOMELAB_CONFIG_PATH` | Path to `config.json` (default `~/.config/homelab/config.json`) |
| `HOMELAB_STACK_NAME` | `stack_name` |
| `HOMELAB_SSH_KEY` | `ssh_key` |
| `HOMELAB_OP_VAULT` | `op_vault` |
| `HOMELAB_PVE_HOST` / `HOMELAB_PVE_IP` | `nodes.pve.ssh_host` / `nodes.pve.ip` |
| `HOMELAB_ROUTER_HOST` / `HOMELAB_ROUTER_IP` | `nodes.zima.ssh_host` / `nodes.zima.ip` |
| `AGH_BASE_URL` / `AGH_USER` / `AGH_PASS` | AdGuard Home URL & credentials |
| `HOMELAB_AP_HOST` / `HOMELAB_AP_IP` | `nodes.slate.ssh_host` / `nodes.slate.ip` |
| `NANO_HOST` / `NANO_FALLBACK_HOST` / `NANO_USER` / `NANO_PASS` | NanoKVM-Pro host & credentials |
| `TAILSCALE_TAILNET` / `TAILSCALE_TAILNET_DOMAIN` | Tailscale API tailnet ID & MagicDNS domain |
| `TAILSCALE_OAUTH_CLIENT_ID` / `TAILSCALE_OAUTH_CLIENT_SECRET` | Tailscale Control Plane OAuth v2 credentials |
| `TAILSCALE_API_KEY` | Optional static Tailscale API token |
| `HA_URL` / `HOMELAB_HA_URL` | `smart_home.base_url` (auto-enables `smart_home`) |
| `HA_TOKEN` / `HOMELAB_HA_TOKEN` | Home Assistant Long-Lived Access Token |
| `HA_OP_ITEM_ID` | Optional 1Password item ID for Home Assistant credentials |
| `HOMELAB_UNIFI_URL` / `UNIFI_CONTROLLER_URL` | `unifi_switch.controller_url` (auto-enables `unifi_switch`) |
| `UNIFI_USER` / `UNIFI_PASS` | UniFi Network Server local admin credentials |
| `HOMELAB_MODEM_URL` | `unifi_switch.cable_modem.url` |
