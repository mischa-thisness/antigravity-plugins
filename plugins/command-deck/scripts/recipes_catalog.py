#!/usr/bin/env python3
"""
Dynamic, Live-Validated Playbook & Recipe Catalog (`recipes_catalog.py`) for Command Deck v3.0.

Replaces the static v2.x `STARTER_CARDS` wall with a live-validated catalog:
  - Hard-excludes M#11569-prohibited `/browser` and dead/uninstalled skills
    (`/tavily-search`, `/bootstrap-stack`, `/heartbeat`, `/sync-repos`).
  - Zero stale hostnames (`linux-host` eliminated; uses live OS/host labels).
  - Auto-synthesizes clean spoken-cue recipes for every installed skill + valid
    client slash mode + Cortex Routine, grouped cleanly into the 7 Sovereign Domains.

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

from typing import Any, Dict, List

BANNED_COMMANDS = frozenset({"/browser", "browser"})
DEAD_LEGACY_COMMANDS = frozenset({
    "/tavily-search",
    "/bootstrap-stack",
    "/heartbeat",
    "/sync-repos",
})

DOMAIN_ORDER = [
    "Omarchy & Linux Desktop",
    "Sovereign Memory, Research & Council",
    "Formal Verification & Science",
    "Homelab, Mesh & Devices",
    "Life OS, Comms & Security",
    "Cloud, Compute & Web",
    "Antigravity Core & Workflows",
]

DOMAIN_META: Dict[str, Dict[str, str]] = {
    "Omarchy & Linux Desktop": {
        "iconKey": "omarchy-bridge",
        "subtitle": "Hyprland, Quickshell, Keychron Q12 HE / M7 8K, DeskPresence, Hex Annotate, and Chrome :9223.",
    },
    "Sovereign Memory, Research & Council": {
        "iconKey": "cortex",
        "subtitle": "Cortex 2.0 Memory, /wrap closeout, /handoff, /catch-up, /council debates, and /deep-research.",
    },
    "Formal Verification & Science": {
        "iconKey": "physproof-lean",
        "subtitle": "PhysProof Lean 4 epistemic audits, autonomous theorem proving, and verified-metal checks.",
    },
    "Homelab, Mesh & Devices": {
        "iconKey": "homelab",
        "subtitle": "Proxmox/OpenWrt/UniFi/Sensor NOC, Tailscale Peer Mesh, Pixel 10 Pro XL, and local Sonos Beam.",
    },
    "Life OS, Comms & Security": {
        "iconKey": "life-os",
        "subtitle": "Life OS briefings, 7-pillar Privacy Defense, Gmail, Fastmail, 4-device Messages, Calendar, Drive & 1Password.",
    },
    "Cloud, Compute & Web": {
        "iconKey": "bitflux",
        "subtitle": "Bitflux Tri-Ultra Colab GPUs & GCP runway, Grok Bot Sovereign Bridge, and JIT Cloudflare Workers.",
    },
    "Antigravity Core & Workflows": {
        "iconKey": "mode:/plan",
        "subtitle": "Client slash modes (/plan, /grill-me, /goal, /boost, /swarm, /teamwork) and programmable agent workflows.",
    },
}

# Curated high-signal recipe overrides (validated against live installed skills/modes at build time)
CURATED_RECIPES: Dict[str, Dict[str, str]] = {
    "/plan": {
        "label": "Reviewable step-by-step plan",
        "cue": "Client mode · type /plan",
        "prompt": "/plan Design a clean implementation plan with binary verification gates before editing code.",
    },
    "/grill-me": {
        "label": "Interactive architecture interview",
        "cue": "Client mode · type /grill-me",
        "prompt": "/grill-me Interview me to resolve design trade-offs and edge cases before we build.",
    },
    "/goal": {
        "label": "Unstoppable verified goal loop",
        "cue": "Client mode · type /goal",
        "prompt": "/goal Complete the implementation, run all tests, and verify zero errors before stopping.",
    },
    "/boost": {
        "label": "Adversarial deep debugging rounds",
        "cue": "Client mode · type /boost",
        "prompt": "/boost Isolate the root cause, challenge the fix adversarially, and verify with tests.",
    },
    "/swarm": {
        "label": "Live multi-worker agent board",
        "cue": "Client mode · type /swarm",
        "prompt": "/swarm Split these independent modules across parallel workers with an independent verifier.",
    },
    "/teamwork": {
        "label": "Multi-milestone engineering team",
        "cue": "Client mode · type /teamwork",
        "prompt": "/teamwork Build and benchmark this multi-milestone system with critic and auditor gates.",
    },
    "/btw": {
        "label": "Quick read-only side question",
        "cue": "Client mode · type /btw",
        "prompt": "/btw Explain what this configuration file does without interrupting the active run.",
    },
    "/compact": {
        "label": "Free context window in long chats",
        "cue": "Client mode · type /compact",
        "prompt": "/compact",
    },
    "/wrap": {
        "label": "Session closeout, changelog & Cortex peer sync",
        "cue": '🗣 "wrap this up"',
        "prompt": "Wrap this session up, update CHANGELOG.md if needed, distill durable memories, and sync Cortex across online peers.",
    },
    "/handoff": {
        "label": "Clean same-model Wave / Side-Quest handoff",
        "cue": '🗣 "hand this off"',
        "prompt": "Generate a structured handoff packet and start a fresh same-model conversation for the next wave.",
    },
    "/catch-up": {
        "label": "Re-enter or cleanly drop an idle thread",
        "cue": '🗣 "catch me up"',
        "prompt": "Run the catch-up preflight probe across git drift, sibling chats, and Cortex memory.",
    },
    "/council": {
        "label": "5-seat adversarial Executive Council",
        "cue": '🗣 "convene the council"',
        "prompt": "Convene an Executive Council to stress-test the architecture, risks, and trade-offs of this decision.",
    },
    "/deep-research": {
        "label": "Subscription-only multi-agent Deep Research",
        "cue": '🗣 "do deep research on..."',
        "prompt": "Run multi-agent Deep Research grounded in primary sources with skeptic and citation audits.",
    },
    "/omarchy": {
        "label": "Customize Hyprland, Quickshell, themes & bindings",
        "cue": '🗣 "customize my Omarchy desktop"',
        "prompt": "Inspect and safely customize my Omarchy Hyprland / Quickshell configuration.",
    },
    "/omarchy-browser": {
        "label": "Web task via Chrome Canary (:9223) / agent browser",
        "cue": "Replaces M#11569-disabled /browser",
        "prompt": "Use external Chrome Canary (:9223) / omarchy-browser to complete this web task safely.",
    },
    "/keychron": {
        "label": "Keychron Q12 HE VIA macros & M7 8K mouse tuning",
        "cue": '🗣 "check my Keychron settings"',
        "prompt": "Check my Keychron Q12 HE keyboard layers/macros and M7 8K mouse DPI, polling rate, and battery.",
    },
    "/hex-annotate": {
        "label": "Inspect Hex Annotate red-ink & voice captures",
        "cue": '🗣 "look at my latest capture"',
        "prompt": "Inspect my latest Hex Annotate capture frames, red-ink marks, and narration.",
    },
    "/lean-audit": {
        "label": "PhysProof Lean 4 epistemic & axiom audit",
        "cue": '🗣 "run a Lean audit"',
        "prompt": "Run a PhysProof-grade Lean 4 epistemic audit checking axioms, vacuity, definition drift, and sorrys.",
    },
    "/theorem-solve": {
        "label": "Autonomous Lean 4 theorem-solving loop",
        "cue": '🗣 "prove this Lean theorem"',
        "prompt": "Run the autonomous epistemic theorem-solving protocol on the target Lean 4 theorem.",
    },
    "/homelab": {
        "label": "Homelab, Sensor, UniFi & Smart Home NOC",
        "cue": '🗣 "check homelab status"',
        "prompt": "Check live operational health across Proxmox, OpenWrt, AdGuard, UniFi, Deep Sensor, and Peer Mesh.",
    },
    "/peer-mesh": {
        "label": "Cross-machine Peer Mesh commands & parity",
        "cue": '🗣 "check peer mesh"',
        "prompt": "List online Tailscale mesh peers and check live workstation health across linux-x86-host and linux-arm-host.",
    },
    "/pixel-control": {
        "label": "Pixel 10 Pro XL bridge, ADB & scrcpy",
        "cue": '🗣 "check my Pixel"',
        "prompt": "Check my Pixel 10 Pro XL SovereignDeck status, notifications, and connection health.",
    },
    "/life-os": {
        "label": "Real-life executive briefing, Money & Privacy",
        "cue": '🗣 "give me a life briefing"',
        "prompt": "Give me a concise Life OS executive briefing covering P0 deadlines, calendar, Money Manager, and Privacy alerts.",
    },
    "/op-bot": {
        "label": "Zero-prompt 1Password Bot vault CLI",
        "cue": '🗣 "look up in 1Password"',
        "prompt": "Search the 1Password Bot vault headlessly using op-bot without triggering desktop pop-ups.",
    },
    "/bitflux": {
        "label": "Tri-Ultra Colab GPU/CU pools & GCP runway",
        "cue": '🗣 "check my colab credits"',
        "prompt": "Open Bitflux and show active Colab GPU sessions, Tri-Ultra CU runway, and GCP credit balance.",
    },
}


def build_playbook_recipes(atlas: Dict[str, Any], os_key: str = "linux", compact: bool = False) -> List[Dict[str, Any]]:
    """Build dynamically validated playbook groups from live installed skills + valid client modes."""
    installed_skills = {s["name"].lower(): s for s in (atlas.get("skills") or [])}
    valid_modes = {
        m["slash"].lower(): m
        for m in (atlas.get("coreModes") or [])
        if m.get("slash", "").lower() not in BANNED_COMMANDS and not m.get("disabledReason")
    }
    routes_by_skill: Dict[str, Dict[str, Any]] = {}
    for r in ((atlas.get("autoRoutes") or {}).get("rules") or []):
        if r.get("enabled", True):
            sk = str(r.get("skill") or "").strip().lstrip("/").lower()
            if sk and sk not in routes_by_skill:
                routes_by_skill[sk] = r

    groups: Dict[str, List[Dict[str, Any]]] = {d: [] for d in DOMAIN_ORDER}

    # 1. Valid client slash modes (excluding M#11569 banned /browser)
    for slash, m in valid_modes.items():
        if slash in BANNED_COMMANDS or slash in DEAD_LEGACY_COMMANDS:
            continue
        cur = CURATED_RECIPES.get(slash, {})
        groups["Antigravity Core & Workflows"].append({
            "targetKind": "mode",
            "targetId": m["slash"],
            "cmd": m["slash"],
            "label": cur.get("label") or m.get("title") or m["slash"],
            "iconKey": m.get("iconKey") or "mode:/plan",
            "cue": cur.get("cue") or "Client slash mode",
            "prompt": cur.get("prompt") or m.get("example") or m["slash"],
            "uses": int((m.get("usage") or {}).get("total", 0)),
        })

    # 2. All live installed skills (in compact mode, cap auto-synthesized tail per domain; JS fills rest from ATLAS.skills)
    for s in sorted(
        installed_skills.values(),
        key=lambda x: (-(x.get("usage") or {}).get("uses7d", 0), -(x.get("usage") or {}).get("total", 0), x["name"]),
    ):
        slash = s.get("slash") or f"/{s['name']}"
        if slash.lower() in BANNED_COMMANDS or slash.lower() in DEAD_LEGACY_COMMANDS:
            continue
        cat = s.get("category") or "Antigravity Core & Workflows"
        if cat not in groups:
            cat = "Antigravity Core & Workflows"
        if compact and slash.lower() not in CURATED_RECIPES and len(groups[cat]) >= 6:
            continue
        cur = CURATED_RECIPES.get(slash.lower(), {})
        route = routes_by_skill.get(s["name"].lower())
        examples = (route or {}).get("examples") or []
        if cur.get("cue"):
            cue = cur["cue"]
        elif examples:
            cue = f'🗣 "{examples[0]}"'
        elif s.get("jitDisabled"):
            cue = "⚡ JIT On-Demand"
        else:
            cue = f"Plugin: {s.get('plugin', 'builtin')}"

        desc = (s.get("description") or "").strip()
        short_label = cur.get("label") or (desc.split(".")[0][:74] if desc else s["name"])
        prompt = cur.get("prompt") or (examples[0] if examples else f"Use /{s['name']} for this task.")

        groups[cat].append({
            "targetKind": "skill",
            "targetId": s["name"],
            "cmd": slash,
            "label": short_label,
            "iconKey": s.get("iconKey") or "kind:skill",
            "cue": cue,
            "prompt": prompt,
            "uses": int((s.get("usage") or {}).get("total", 0)),
        })

    out: List[Dict[str, Any]] = []
    for idx, dname in enumerate(DOMAIN_ORDER, start=1):
        items = groups.get(dname) or []
        if not items:
            continue
        meta = DOMAIN_META.get(dname, {})
        out.append({
            "group": f"{idx}. {dname}",
            "domain": dname,
            "iconKey": meta.get("iconKey", "kind:skill"),
            "subtitle": meta.get("subtitle", ""),
            "items": items,
        })
    return out
