---
name: nano-kvm
description: >-
  Control a configured Sipeed NanoKVM-Pro Desk for Out-of-Band BIOS/UEFI access, virtual ISO
  mounting, EDID switching, USB-NCM toggling, live HDMI screenshots, HID typing/macros, visual
  change waits, and latency benchmarking via `homelab-hub_netops`.
---

# NanoKVM-Pro Out-of-Band Control (`/nano-kvm`)

Operate your Out-of-Band Sipeed NanoKVM-Pro (configured under `nodes.kvm` in `~/.config/homelab/config.json`) for headless BIOS/UEFI rescue, OS installs, and remote console access even when your router or hypervisor is offline.

## Setup & Credentials
- Configure `nodes.kvm.enabled: true`, `primary_host`, optional `fallback_host` (`10.41.30.1` USB-NCM), and `ssh_host` in `~/.config/homelab/config.json`.
- Provide credentials via `NANOKVM_USERNAME` / `NANOKVM_PASSWORD` / `NANOKVM_API_KEY`, an owner-only `~/.config/homelab/nano_creds.json`, or optional headless 1Password (`op_item_id`).

## Playbook (`netops_nano_control`)
- **Live HDMI Frame:** `netops_nano_control(action="screenshot", quality=78)`
- **Virtual ISO Vault (`/data`):** `iso_list`, `iso_mount(file="proxmox.iso", cdrom=false)` (defaults to 512B USB Flash Drive mode for reliable UEFI booting), `iso_unmount`
- **BIOS / UEFI Entry:** `bios_spam(key="Delete", duration_s=5)` — sends rapid keystrokes and detects visual HDMI frame changes automatically
- **Interactive HID:** `type_text(text="...", press_enter=true)`, `press_keys(keys=["F11"])`, `hid_reset`
- **Display & Gadget:** `edid_set(edid="nanokvm-pro-1920x1080-60")`, `usb_ncm(usb_ncm_action="status|enable|disable", confirm=true)`, `benchmark(iterations=4)`

## Safety Gates
- Sending `Ctrl+Alt+Del` or toggling `usb_ncm` requires explicit `confirm=true`.
- Keep NanoKVM-Pro strictly on an independent Out-of-Band Wi-Fi / Tailscale path separate from the primary LAN it rescues.
- Never wipe disks or modify bootloaders without explicit confirmation.
