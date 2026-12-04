---
name: weekly-home-network-audit
description: >-
  Comprehensive multi-host defensive home network & DFIR audit using `homelab-hub_netops`: fleet
  posture & socket baseline checks, conntrack + AdGuard DNS + ASN threat hunting, RAM-only packet
  capture inspection, Tailscale device & key-expiry review, and Peer Mesh SSH/activity auditing.
  Strictly read-only.
---

# Weekly Home Network & Multi-Host Defensive Audit

Strictly read-only defensive audit across your configured Homelab Stack, Peer Mesh workstations, and Tailscale tailnet.

## Execution Steps
1. **Fleet Security, Performance & Reliability Audit:**
   - Call `homelab-hub_netops/netops_security_audit(force=true)` to check firewall policies, SSH key-only enforcement, listening sockets against baselines, flash wear guardrails, thermals, and DNS filtering across all enabled nodes.
2. **Live DFIR Traffic & RAM-Only Packet Hunt:**
   - Call `homelab-hub_netops/netops_threat_hunt(capture_seconds=4, max_packets=120, interface="any")` to correlate active conntrack flows, AdGuard DNS answers, ASN/org ownership, and live TLS SNI / DNS / HTTP packets (zero flash writes).
3. **Tailscale Control Plane Inventory & Key Expiry Check:**
   - Call `homelab-hub_netops/ts_devices_list()` to audit online states, client versions, advertised routes, and upcoming key expirations (<45 days triggers renewal advisory).
4. **Peer Mesh & OpenSSH Activity Audit:**
   - Call `homelab-hub_netops/peer_activity(peer="all", include_ssh=true)` to inspect active remote jobs, recent commands, incoming SSH sessions, and recent logins across all configured desktop peers.
5. **Synthesize Report:**
   - Deliver a crisp posture table (Security / Performance / Reliability scores), classify any findings (`[BENIGN]` / `[WATCH]` / `[SUSPICIOUS]` / `[ACTION_NEEDED]`), and list concrete reversible hardening recommendations without mutating live config.
