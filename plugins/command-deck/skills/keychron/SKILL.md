---
name: keychron
description: >-
  Inspect, benchmark, and configure your Keychron Q12 HE keyboard (direct VIA v12 raw HID:
  8 layers, keycodes, timed macros M0–M15, EEPROM backups, plus Keychron Launcher HE actuation)
  and Keychron M7 8K / Ultra-Link 8K mouse (DPI, polling rate 125–8000 Hz, Lift-Off Distance,
  Ripple Control, Angle Snap, Motion Sync, debounce, sleep timeout, battery, receiver firmware)
  via Command Deck's `atlas_keychron` MCP tool or `scripts/keychron_control.py`.
  Use whenever auditing or changing Keychron keyboard/mouse settings, DPI, polling rate,
  macros, keymaps, or USB HID latency.
---

# Keychron Full Keyboard & Mouse Control (`/keychron`)

Unified autonomous control for **Keychron Q12 HE** (`3434:0BC0`) and **Keychron M7 8K / Ultra-Link 8K** (`3434:D028`), built directly into the **Command (`command-deck`)** plugin.

## Capabilities & Tool Routing (`atlas_keychron` MCP Tool)

Prefer the `command-deck_atlas` MCP tool **`atlas_keychron`** (or run `${PLUGIN_ROOT}/scripts/keychron_control.py` directly from CLI):

| Action | Device | What It Does |
|---|---|---|
| `status` | Both | Discovers Keychron `hidraw` devices + `uaccess` ACLs, queries live Q12 HE VIA v12 metadata + macro row, and reads live M7 8K mouse settings via Chrome `:9223` Keychron Launcher |
| `mouse_status` | M7 8K | Reads live Battery %, 2.4G/BT mode, Active Profile, Receiver FW, Active DPI & stages, Polling Rate, LOD, Ripple Control, Angle Snap, Motion Sync, Debounce, and Sleep timeout |
| `mouse_set` | M7 8K | Live-updates any combination of `polling_rate` (`125..8000`), `dpi` (`50..30000`), `lod` (`0.7`/`1.0`/`2.0`), `ripple_control`, `angle_snap`, `motion_sync`, and re-verifies readback |
| `kbd_status` | Q12 HE | Direct raw HID VIA v12 status (`0x000C`, 8 layers, 16 macros, `r0c1–r0c3` snapshot) — zero browser required |
| `kbd_get_key` / `kbd_dump_layer` | Q12 HE | Reads individual keycodes or dumps a full layer (`0–7`) directly from EEPROM |
| `kbd_set_key` | Q12 HE | Writes a QMK/VIA keycode (`KC_F13`, `M0`, `MO(1)`, `LSG(KC_S)`, or `0xXXXX`) with automatic pre-write JSON backup in `~/.config/command-deck/keychron-backups/` and readback verification |
| `kbd_read_macros` / `kbd_set_macro` | Q12 HE | Reads all 16 VIA v12 macros (`M0–M15`) or updates a macro slot (`tap`/`down`/`up`/`delay`/`text`) with automatic pre-write backup |
| `kbd_backup` | Q12 HE | Saves a full 8-layer keymap + macro buffer JSON snapshot to `~/.config/command-deck/keychron-backups/` |
| `benchmark` | USB Hub / HID | Runs 200+ raw USB HID round-trips and reports `min/p50/p95/p99/max/stdev`, packet drops, and `>5 ms` spikes |
| `open_launcher` | Both | Opens/focuses `https://launcher.keychron.com` in Chrome for Testing (`:9223`) for Hall Effect actuation points, Rapid Trigger, firmware updates, or one-time WebHID pairing |

## Prerequisites & Safety

- **Linux `udev` ACL (`m-om`):** Requires `/etc/udev/rules.d/63-keychron-webhid.rules` (`idVendor=="3434"`, `MODE="0660", TAG+="uaccess"` on `hidraw` + `usb`) so both Python raw HID and Chrome for Testing (`:9223`) access Keychron hardware without `sudo`.
- **Automatic Backups:** Every Q12 HE EEPROM write (`kbd_set_key`, `kbd_set_macro`) automatically saves a timestamped pre-write JSON backup under `~/.config/command-deck/keychron-backups/` before mutating flash.
- **Wayland / 240 Hz Baseline:** Keep M7 8K at **2000 Hz** (or 1000 Hz), **Motion Sync ON**, **Ripple Control OFF**, **Angle Snap OFF** (avoiding 8000 Hz Wayland `SYN_DROPPED` storms).
