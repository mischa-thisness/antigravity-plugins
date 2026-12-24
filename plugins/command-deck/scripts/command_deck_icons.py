#!/usr/bin/env python3
"""
Command Deck Iconography & MCP Server Metadata Library.
- Loads official on-disk SVG logos from installed plugins (<=14 KB) as isolated
  base64 data URIs (preventing cross-SVG <defs> ID collisions).
- Preserves official https://www.gstatic.com/... product logos (allowed via MCP App CSP)
  with handcrafted vector fallbacks.
- Generates crisp bespoke 24x24 vector SVG icons for every remaining plugin,
  built-in slash mode, specialist subagent, built-in/user skill, rule, hook,
  MCP server, and Start Here playbook section.
- Provides human-readable titles and concise descriptions for collapsed MCP server rows.
Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Dict, Optional, Tuple

ALLOWED_REMOTE_ICON_PREFIXES = ("https://www.gstatic.com/",)
MAX_LOCAL_SVG_BYTES = 14 * 1024
MAX_LOCAL_RASTER_BYTES = 4 * 1024
MAX_APP_SVG_BYTES = 4 * 1024
_APP_ICON_CACHE: Dict[str, str] = {}


def svg_to_data_uri(svg: str) -> str:
    compact = re.sub(r">\s+<", "><", svg.strip())
    b64 = base64.b64encode(compact.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def _badge(bg1: str, bg2: str, inner: str, stroke: str = "#ffffff") -> str:
    """Wrap clean vector glyph inside a crisp 24x24 rounded-square gradient badge."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{bg1}"/><stop offset="100%" stop-color="{bg2}"/>'
        '</linearGradient></defs>'
        '<rect x="1" y="1" width="22" height="22" rx="6" fill="url(#g)" '
        'stroke="rgba(255,255,255,0.18)" stroke-width="0.75"/>'
        f'<g fill="none" stroke="{stroke}" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        f"{inner}"
        "</g></svg>"
    )
    return svg_to_data_uri(svg)


def _raw_svg(body: str) -> str:
    return svg_to_data_uri(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">{body}</svg>'
    )


# ---------------------------------------------------------------------------
# Handcrafted Bespoke & Official-Style Vector Icons (fallback & custom set)
# ---------------------------------------------------------------------------
CUSTOM_ICONS: Dict[str, str] = {
    # --- Official-style brand fallbacks & plugins without small local SVGs ---
    "android-cli-plugin": _badge(
        "#1b5e20", "#3ddc84",
        '<path d="M7.5 14.5v-2a4.5 4.5 0 0 1 9 0v2H7.5z" fill="#fff" stroke="none"/>'
        '<line x1="9.2" y1="7.5" x2="7.8" y2="5.4"/><line x1="14.8" y1="7.5" x2="16.2" y2="5.4"/>'
        '<circle cx="10.2" cy="11.4" r="0.7" fill="#1b5e20" stroke="none"/>'
        '<circle cx="13.8" cy="11.4" r="0.7" fill="#1b5e20" stroke="none"/>'
        '<line x1="6.5" y1="17.5" x2="17.5" y2="17.5" stroke-width="1.5"/>',
    ),
    "google-cloud-developer": _badge(
        "#1a73e8", "#0d47a1",
        '<path d="M8 16.5h8.5a3 3 0 0 0 .5-5.95A4.8 4.8 0 0 0 7.7 9.4 3.5 3.5 0 0 0 8 16.5z"/>'
        '<path d="M10.5 12.2l-1.5 1.3 1.5 1.3M13.5 12.2l1.5 1.3-1.5 1.3" stroke-width="1.4"/>',
    ),
    "data-agent-kit-plugin": _badge(
        "#0284c7", "#1e3a8a",
        '<ellipse cx="12" cy="7.2" rx="5.5" ry="2.2"/>'
        '<path d="M6.5 7.2v4.6c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2V7.2"/>'
        '<path d="M6.5 11.8v4.6c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2v-4.6"/>',
    ),
    "modern-web-guidance-plugin": _badge(
        "#2563eb", "#7c3aed",
        '<circle cx="12" cy="12" r="6"/>'
        '<ellipse cx="12" cy="12" rx="2.8" ry="6"/>'
        '<line x1="6" y1="12" x2="18" y2="12"/>',
    ),
    "chrome-devtools-plugin": _badge(
        "#1d4ed8", "#16a34a",
        '<circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="2.1" fill="#fff" stroke="none"/>'
        '<line x1="12" y1="6.5" x2="17" y2="9.5"/><line x1="7.2" y1="9.5" x2="10.2" y2="14.5"/>',
    ),
    "chrome_devtools": _badge(
        "#1d4ed8", "#16a34a",
        '<circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="2.1" fill="#fff" stroke="none"/>'
        '<line x1="12" y1="6.5" x2="17" y2="9.5"/><line x1="7.2" y1="9.5" x2="10.2" y2="14.5"/>',
    ),
    "agy-bridge": _badge(
        "#4f46e5", "#06b6d4",
        '<path d="M5.5 14.5a6.5 6.5 0 0 1 13 0"/>'
        '<line x1="5" y1="14.5" x2="19" y2="14.5"/>'
        '<line x1="8.5" y1="10.5" x2="8.5" y2="14.5"/><line x1="12" y1="8.5" x2="12" y2="14.5"/>'
        '<line x1="15.5" y1="10.5" x2="15.5" y2="14.5"/>',
    ),
    "macos-control": _badge(
        "#334155", "#0f172a",
        '<rect x="5" y="6.5" width="14" height="9.5" rx="1.8"/>'
        '<line x1="9" y1="18.5" x2="15" y2="18.5"/><line x1="12" y1="16" x2="12" y2="18.5"/>',
    ),
    "macos-bridge": _badge(
        "#475569", "#1e293b",
        '<path d="M8 9a2 2 0 1 1 2 2H8V9zm0 6a2 2 0 1 0 2-2H8v2zm8-6a2 2 0 1 0-2 2h2V9zm0 6a2 2 0 1 1-2-2h2v2z"/>'
        '<rect x="10" y="10" width="4" height="4"/>',
    ),
    "media-arr": _badge(
        "#7c3aed", "#ec4899",
        '<polygon points="9.5,7.5 17,12 9.5,16.5" fill="#fff" stroke="none"/>'
        '<circle cx="12" cy="12" r="6.5"/>',
    ),
    "garmin-strava": _badge(
        "#ea580c", "#dc2626",
        '<polyline points="5,13 8.5,13 10.5,8 13.5,16.5 15.5,12 19,12"/>',
    ),
    "gmail": _badge(
        "#dc2626", "#ef4444",
        '<rect x="5" y="7" width="14" height="10" rx="1.6"/>'
        '<polyline points="5.5,7.8 12,13 18.5,7.8"/>',
    ),
    "gcalendar": _badge(
        "#2563eb", "#1d4ed8",
        '<rect x="5.5" y="6.5" width="13" height="12" rx="1.8"/>'
        '<line x1="5.5" y1="10.2" x2="18.5" y2="10.2"/>'
        '<line x1="9" y1="5" x2="9" y2="8"/><line x1="15" y1="5" x2="15" y2="8"/>'
        '<rect x="9.5" y="12.5" width="5" height="3.2" rx="0.6" fill="#fff" stroke="none"/>',
    ),
    "gdocs": _badge(
        "#2563eb", "#3b82f6",
        '<path d="M7.5 5.5h6.5l3 3v10h-9.5z"/><polyline points="14,5.5 14,8.5 17,8.5"/>'
        '<line x1="9.5" y1="12" x2="14.5" y2="12"/><line x1="9.5" y1="15" x2="13.5" y2="15"/>',
    ),
    "gdrive": _badge(
        "#16a34a", "#eab308",
        '<polygon points="12,6.2 17.8,16 14.8,17.8 9.2,8"/>'
        '<line x1="6.2" y1="16" x2="17.8" y2="16"/><line x1="12" y1="6.2" x2="6.2" y2="16"/>',
    ),
    "gsheets": _badge(
        "#15803d", "#22c55e",
        '<rect x="5.5" y="6" width="13" height="12" rx="1.6"/>'
        '<line x1="5.5" y1="10.2" x2="18.5" y2="10.2"/><line x1="5.5" y1="14.2" x2="18.5" y2="14.2"/>'
        '<line x1="10.5" y1="6" x2="10.5" y2="18"/>',
    ),
    "gslides": _badge(
        "#d97706", "#f59e0b",
        '<rect x="5.5" y="6.5" width="13" height="11" rx="1.6"/>'
        '<rect x="8.2" y="9.2" width="7.6" height="5.6" rx="0.8" fill="rgba(255,255,255,0.28)"/>',
    ),
    "firebase": _badge(
        "#d97706", "#ef4444",
        '<path d="M7.5 16.5L10 7.5l2.5 4.2 3-5.2 2 10-5 2.5z"/>',
    ),
    "gemini-api": _badge(
        "#4f46e5", "#06b6d4",
        '<path d="M12 5.2c.6 3.8 2.8 6.2 6.8 6.8-4 .6-6.2 3-6.8 6.8-.6-3.8-2.8-6.2-6.8-6.8 4-.6 6.2-3 6.8-6.8z" fill="#fff" stroke="none"/>',
    ),
    "google-antigravity-sdk": _badge(
        "#6366f1", "#ec4899",
        '<path d="M7 17.5L12 6.2l5 11.3"/><line x1="8.8" y1="14" x2="15.2" y2="14"/>',
    ),
    "google-developer-knowledge": _badge(
        "#0ea5e9", "#2563eb",
        '<polyline points="9,8.5 5.5,12 9,15.5"/><polyline points="15,8.5 18.5,12 15,15.5"/>'
        '<line x1="13" y1="7.5" x2="11" y2="16.5"/>',
    ),
    "google_maps_platform": _badge(
        "#16a34a", "#2563eb",
        '<path d="M12 18.5s5-4.7 5-8.5a5 5 0 0 0-10 0c0 3.8 5 8.5 5 8.5z"/>'
        '<circle cx="12" cy="10" r="1.8" fill="#fff" stroke="none"/>',
    ),
    "science-overview": _badge(
        "#0d9488", "#0284c7",
        '<path d="M9.5 6.5h5M10.5 6.5v4.2L7 17.2a1 1 0 0 0 .9 1.5h8.2a1 1 0 0 0 .9-1.5l-3.5-6.5V6.5"/>'
        '<line x1="8.8" y1="14.2" x2="15.2" y2="14.2"/>',
    ),
    "figma": _raw_svg(
        '<rect x="1" y="1" width="22" height="22" rx="6" fill="#1e1e2e" stroke="rgba(255,255,255,0.16)" stroke-width="0.75"/>'
        '<path d="M9.5 18.5a2.2 2.2 0 0 0 2.2-2.2v-2.2H9.5a2.2 2.2 0 0 0 0 4.4z" fill="#0acf83"/>'
        '<path d="M7.3 12a2.2 2.2 0 0 1 2.2-2.2h2.2v4.4H9.5A2.2 2.2 0 0 1 7.3 12z" fill="#a259ff"/>'
        '<path d="M7.3 7.6a2.2 2.2 0 0 1 2.2-2.2h2.2v4.4H9.5a2.2 2.2 0 0 1-2.2-2.2z" fill="#f24e1e"/>'
        '<path d="M11.7 5.4h2.2a2.2 2.2 0 0 1 0 4.4h-2.2V5.4z" fill="#ff7262"/>'
        '<circle cx="13.9" cy="12" r="2.2" fill="#1abcfe"/>'
    ),
    "notion": _badge(
        "#1f2937", "#111827",
        '<rect x="6" y="6" width="12" height="12" rx="1.6"/>'
        '<path d="M9.2 15V9l5.6 6V9" stroke-width="1.8"/>',
    ),
    "vercel-plugin": _badge(
        "#111827", "#000000",
        '<polygon points="12,6.2 18.2,17 5.8,17" fill="#fff" stroke="none"/>',
    ),
    "cloudflare": _badge(
        "#ea580c", "#f97316",
        '<path d="M7.5 16h9.5a2.6 2.6 0 0 0 .4-5.15A4.4 4.4 0 0 0 9 9.7a3 3 0 0 0-1.5 6.3z" fill="#fff" stroke="none"/>',
    ),
    "stripe": _badge(
        "#4f46e5", "#635bff",
        '<path d="M14.8 9.2c-.8-.6-1.9-.9-3-.9-1.5 0-2.5.7-2.5 1.7 0 2.5 5.4 1.6 5.4 4.8 0 1.7-1.4 2.8-3.4 2.8-1.4 0-2.6-.4-3.4-1.1" stroke-width="2"/>',
    ),
    "tavily": _badge(
        "#0284c7", "#2563eb",
        '<circle cx="11" cy="11" r="4.5"/><line x1="14.5" y1="14.5" x2="18.2" y2="18.2"/>',
    ),
    "unity": _badge(
        "#1f2937", "#374151",
        '<polygon points="12,5.5 17.8,8.8 17.8,15.2 12,18.5 6.2,15.2 6.2,8.8"/>'
        '<polyline points="6.2,8.8 12,12 17.8,8.8"/><line x1="12" y1="12" x2="12" y2="18.5"/>',
    ),

    # --- Built-in Slash Modes (/plan, /grill-me, /goal, ...) ---
    "mode:/plan": _badge(
        "#4f46e5", "#6366f1",
        '<line x1="9.5" y1="8.5" x2="17" y2="8.5"/><line x1="9.5" y1="12" x2="17" y2="12"/><line x1="9.5" y1="15.5" x2="15" y2="15.5"/>'
        '<polyline points="6.2,8.5 7.2,9.5 8.5,7.5"/><circle cx="7.2" cy="12" r="0.8" fill="#fff" stroke="none"/><circle cx="7.2" cy="15.5" r="0.8" fill="#fff" stroke="none"/>',
    ),
    "mode:/grill-me": _badge(
        "#d97706", "#ea580c",
        '<path d="M6.5 7.5h11a1.5 1.5 0 0 1 1.5 1.5v6a1.5 1.5 0 0 1-1.5 1.5H11l-3.5 2.5v-2.5H6.5A1.5 1.5 0 0 1 5 15V9a1.5 1.5 0 0 1 1.5-1.5z"/>'
        '<path d="M10.6 10.6a1.5 1.5 0 0 1 2.8.7c0 1-1.4 1.2-1.4 2.1"/><circle cx="12" cy="15.1" r="0.6" fill="#fff" stroke="none"/>',
    ),
    "mode:/goal": _badge(
        "#059669", "#10b981",
        '<circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="3.2"/><circle cx="12" cy="12" r="1" fill="#fff" stroke="none"/>',
    ),
    "mode:/boost": _badge(
        "#eab308", "#f97316",
        '<polygon points="13,5.2 6.8,13 11.8,13 10.8,18.8 17.2,11 12.2,11" fill="#fff" stroke="none"/>',
    ),
    "mode:/swarm": _badge(
        "#7c3aed", "#ec4899",
        '<circle cx="12" cy="7" r="2"/><circle cx="7.2" cy="15.5" r="2"/><circle cx="16.8" cy="15.5" r="2"/>'
        '<line x1="10.8" y1="8.8" x2="8.2" y2="13.8"/><line x1="13.2" y1="8.8" x2="15.8" y2="13.8"/><line x1="9.2" y1="15.5" x2="14.8" y2="15.5"/>',
    ),
    "mode:/teamwork": _badge(
        "#2563eb", "#7c3aed",
        '<circle cx="12" cy="8.2" r="2"/><circle cx="7.5" cy="11" r="1.6"/><circle cx="16.5" cy="11" r="1.6"/>'
        '<path d="M8.8 17.2a3.3 3.3 0 0 1 6.4 0"/><path d="M5.2 17.2a2.5 2.5 0 0 1 3-2.2"/><path d="M18.8 17.2a2.5 2.5 0 0 0-3-2.2"/>',
    ),
    "mode:/btw": _badge(
        "#0891b2", "#06b6d4",
        '<path d="M6.5 8h9a1.5 1.5 0 0 1 1.5 1.5v4.5a1.5 1.5 0 0 1-1.5 1.5H10l-2.8 2v-2H6.5A1.5 1.5 0 0 1 5 14V9.5A1.5 1.5 0 0 1 6.5 8z"/>'
        '<line x1="8.5" y1="11.5" x2="13.5" y2="11.5"/>',
    ),
    "mode:/browser": _badge(
        "#0284c7", "#38bdf8",
        '<rect x="5" y="6.5" width="14" height="11" rx="2"/><line x1="5" y1="10" x2="19" y2="10"/>'
        '<circle cx="7.5" cy="8.2" r="0.6" fill="#fff" stroke="none"/><circle cx="9.6" cy="8.2" r="0.6" fill="#fff" stroke="none"/>',
    ),
    "mode:/automation": _badge(
        "#0d9488", "#14b8a6",
        '<path d="M17 10a5.5 5.5 0 1 0 .3 4.2"/><polyline points="17.5,6.5 17.2,10.2 13.6,9.8"/>'
        '<polyline points="12,9.5 12,12.2 14,13.5"/>',
    ),
    "mode:/learn": _badge(
        "#9333ea", "#c084fc",
        '<polygon points="12,6.5 18.5,10 12,13.5 5.5,10"/>'
        '<path d="M8 11.5v3.5c0 1.2 1.8 2.2 4 2.2s4-1 4-2.2v-3.5"/>',
    ),
    "mode:/compact": _badge(
        "#475569", "#64748b",
        '<polyline points="8.5,8.5 12,11.5 15.5,8.5"/><polyline points="8.5,15.5 12,12.5 15.5,15.5"/>'
        '<line x1="6" y1="12" x2="18" y2="12" stroke-dasharray="1.8 1.8"/>',
    ),
    "mode:/schedule": _badge(
        "#4f46e5", "#0ea5e9",
        '<circle cx="12" cy="12.5" r="5.5"/><polyline points="12,9.5 12,12.5 14.3,13.8"/>'
        '<line x1="9.5" y1="5.2" x2="14.5" y2="5.2"/>',
    ),

    # --- Specialist Subagents & Primary Agents ---
    "agent:browser": _badge(
        "#0284c7", "#2563eb",
        '<circle cx="12" cy="12" r="6"/><ellipse cx="12" cy="12" rx="2.6" ry="6"/><line x1="6" y1="12" x2="18" y2="12"/>',
    ),
    "agent:research": _badge(
        "#0f766e", "#06b6d4",
        '<circle cx="10.8" cy="10.8" r="4.3"/><line x1="14.2" y1="14.2" x2="18" y2="18"/>',
    ),
    "agent:image-generator": _badge(
        "#db2777", "#8b5cf6",
        '<rect x="5.5" y="6.5" width="13" height="11" rx="2"/>'
        '<circle cx="9.2" cy="10" r="1.2" fill="#fff" stroke="none"/>'
        '<polyline points="6.5,16 10.5,12 13.5,14.8 15.8,12.5 18,15.5"/>',
    ),
    "agent:self": _badge(
        "#6366f1", "#4f46e5",
        '<rect x="6" y="8" width="8.5" height="8.5" rx="2"/>'
        '<path d="M9.5 8V6.5a1.5 1.5 0 0 1 1.5-1.5h5.5A1.5 1.5 0 0 1 18 6.5V12a1.5 1.5 0 0 1-1.5 1.5H14.5"/>',
    ),
    "agent:chief-of-staff": _badge(
        "#b45309", "#f59e0b",
        '<path d="M6 15.5l1.5-7 4.5 3.5 4.5-3.5 1.5 7z"/><line x1="6.5" y1="18" x2="17.5" y2="18"/>',
    ),
    "agent:red-team-verifier": _badge(
        "#be123c", "#f43f5e",
        '<path d="M12 5.5l6 2.5v4.5c0 3.6-2.5 5.8-6 7-3.5-1.2-6-3.4-6-7V8z"/>'
        '<polyline points="9.3,12 11.2,13.8 15,9.8"/>',
    ),
    "agent:lean-epistemic-auditor": _badge(
        "#4338ca", "#7c3aed",
        '<path d="M7.5 17L12 6.8 16.5 17"/><line x1="9.2" y1="13.5" x2="14.8" y2="13.5"/>'
        '<circle cx="17.5" cy="7.5" r="1.3" fill="#fff" stroke="none"/>',
    ),
    "agent:statutory-counsel": _badge(
        "#1e3a8a", "#0f766e",
        '<line x1="12" y1="6" x2="12" y2="17.5"/><line x1="7" y1="9" x2="17" y2="9"/>'
        '<path d="M5.5 13.5l1.8-4.5 1.8 4.5a2 2 0 0 1-3.6 0z"/>'
        '<path d="M14.9 13.5l1.8-4.5 1.8 4.5a2 2 0 0 1-3.6 0z"/>'
        '<line x1="9" y1="17.5" x2="15" y2="17.5"/>',
    ),
    "agent:firestore-rules-author": _badge(
        "#c2410c", "#f59e0b",
        '<path d="M12 5.5l5.5 2.5v4.2c0 3.4-2.3 5.5-5.5 6.8-3.2-1.3-5.5-3.4-5.5-6.8V8z"/>'
        '<rect x="10" y="10.8" width="4" height="3.2" rx="0.6"/>',
    ),
    "agent:ai-architect": _badge(
        "#1e293b", "#6366f1",
        '<rect x="8.5" y="8.5" width="7" height="7" rx="1.4"/>'
        '<line x1="10.5" y1="5.5" x2="10.5" y2="8.5"/><line x1="13.5" y1="5.5" x2="13.5" y2="8.5"/>'
        '<line x1="10.5" y1="15.5" x2="10.5" y2="18.5"/><line x1="13.5" y1="15.5" x2="13.5" y2="18.5"/>'
        '<line x1="5.5" y1="10.5" x2="8.5" y2="10.5"/><line x1="15.5" y1="10.5" x2="18.5" y2="10.5"/>',
    ),
    "agent:deployment-expert": _badge(
        "#0f172a", "#0ea5e9",
        '<path d="M12 5.5c2.8 1.8 4.5 5 4.5 8.5l-4.5-2-4.5 2c0-3.5 1.7-6.7 4.5-8.5z"/>'
        '<line x1="12" y1="14.5" x2="12" y2="18.5"/>',
    ),
    "agent:performance-optimizer": _badge(
        "#059669", "#06b6d4",
        '<path d="M6.2 15.8a6.8 6.8 0 1 1 11.6 0"/><line x1="12" y1="13.2" x2="15.5" y2="9.6"/>'
        '<circle cx="12" cy="13.2" r="1.2" fill="#fff" stroke="none"/>',
    ),

    # --- Built-in & Standalone Skill Icons ---
    "skill:agy-customizations": _badge(
        "#4f46e5", "#7c3aed",
        '<line x1="6.5" y1="8.5" x2="17.5" y2="8.5"/><circle cx="10" cy="8.5" r="1.6" fill="#fff"/>'
        '<line x1="6.5" y1="12" x2="17.5" y2="12"/><circle cx="14.5" cy="12" r="1.6" fill="#fff"/>'
        '<line x1="6.5" y1="15.5" x2="17.5" y2="15.5"/><circle cx="9" cy="15.5" r="1.6" fill="#fff"/>',
    ),
    "skill:antigravity-guide": _badge(
        "#2563eb", "#6366f1",
        '<path d="M6.5 7a2 2 0 0 1 2-1.5H12v12.5H8.5a2 2 0 0 0-2 1.2z"/>'
        '<path d="M17.5 7a2 2 0 0 0-2-1.5H12v12.5h3.5a2 2 0 0 1 2 1.2z"/>',
    ),
    "skill:automation": _badge(
        "#0d9488", "#10b981",
        '<path d="M17 10a5.5 5.5 0 1 0 .3 4.2"/><polyline points="17.5,6.5 17.2,10.2 13.6,9.8"/>'
        '<polyline points="12,9.5 12,12.2 14,13.5"/>',
    ),
    "skill:conversations": _badge(
        "#0284c7", "#38bdf8",
        '<path d="M6 8h9a1.5 1.5 0 0 1 1.5 1.5v4a1.5 1.5 0 0 1-1.5 1.5H9.5L6.5 17v-2H6A1.5 1.5 0 0 1 4.5 13.5v-4A1.5 1.5 0 0 1 6 8z"/>'
        '<path d="M16.5 11H18a1.2 1.2 0 0 1 1.2 1.2v3.3A1.2 1.2 0 0 1 18 16.7h-.8v1.5l-2-1.5H12"/>',
    ),
    "skill:generative_ui": _badge(
        "#9333ea", "#ec4899",
        '<rect x="5.5" y="6.5" width="13" height="11" rx="2"/>'
        '<path d="M12 9.2l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#fff" stroke="none"/>',
    ),
    "skill:mcp-app-development": _badge(
        "#4338ca", "#06b6d4",
        '<rect x="5" y="6.5" width="14" height="11" rx="2"/><line x1="5" y1="10" x2="19" y2="10"/>'
        '<polyline points="9.5,12.5 8,14 9.5,15.5"/><polyline points="14.5,12.5 16,14 14.5,15.5"/>',
    ),
    "skill:migrate-agent-settings": _badge(
        "#0891b2", "#2563eb",
        '<polyline points="13.5,8 17.5,12 13.5,16"/><line x1="6.5" y1="12" x2="17" y2="12"/>',
    ),
    "skill:migrate-workflows": _badge(
        "#059669", "#0891b2",
        '<circle cx="7.5" cy="8.5" r="1.8"/><circle cx="16.5" cy="15.5" r="1.8"/>'
        '<path d="M9.3 8.5h3.2a2 2 0 0 1 2 2v3.2"/>',
    ),
    "skill:plugin": _badge(
        "#6366f1", "#8b5cf6",
        '<path d="M9.5 6.5h5v2.3a1.6 1.6 0 1 1 0 3.2v2.5h-2.3a1.6 1.6 0 1 0-3.2 0H6.5v-8z"/>',
    ),
    "skill:run-workflow": _badge(
        "#0284c7", "#6366f1",
        '<rect x="5.5" y="6.5" width="4.5" height="4" rx="1"/><rect x="14" y="6.5" width="4.5" height="4" rx="1"/>'
        '<rect x="9.8" y="14" width="4.5" height="4" rx="1"/>'
        '<path d="M7.8 10.5v1.8h8.4v-1.8M12 12.3V14"/>',
    ),
    "skill:deep-research": _badge(
        "#0f766e", "#0ea5e9",
        '<circle cx="11" cy="11" r="4.5"/><line x1="14.5" y1="14.5" x2="18.2" y2="18.2"/>'
        '<circle cx="11" cy="11" r="1.5" fill="#fff" stroke="none"/>',
    ),
    "skill:hex-annotate": _badge(
        "#be123c", "#f97316",
        '<polygon points="12,5.5 17.5,8.7 17.5,15.3 12,18.5 6.5,15.3 6.5,8.7"/>'
        '<path d="M9.2 13.5l5.2-4.8"/>',
    ),
    "skill:sync-repos": _badge(
        "#1d4ed8", "#10b981",
        '<path d="M7.5 10a5 5 0 0 1 8.8-1.5"/><polyline points="16.5,5.8 16.5,8.8 13.5,8.8"/>'
        '<path d="M16.5 14a5 5 0 0 1-8.8 1.5"/><polyline points="7.5,18.2 7.5,15.2 10.5,15.2"/>',
    ),
    "skill:weekly-home-network-audit": _badge(
        "#0f766e", "#1d4ed8",
        '<path d="M12 5.5l6 2.5v4.5c0 3.5-2.5 5.8-6 7-3.5-1.2-6-3.5-6-7V8z"/>'
        '<path d="M9 12.2a3.8 3.8 0 0 1 6 0"/><circle cx="12" cy="14.5" r="0.8" fill="#fff" stroke="none"/>',
    ),
    "skill:wrap": _badge(
        "#7c3aed", "#10b981",
        '<path d="M6.5 9.5L12 6.5l5.5 3v5L12 17.5l-5.5-3z"/>'
        '<polyline points="6.5,9.5 12,12.5 17.5,9.5"/><line x1="12" y1="12.5" x2="12" y2="17.5"/>',
    ),
    "skill:council": _badge(
        "#b45309", "#dc2626",
        '<circle cx="12" cy="7.2" r="2"/><circle cx="7.2" cy="15.2" r="2"/><circle cx="16.8" cy="15.2" r="2"/>'
        '<circle cx="12" cy="12.2" r="1" fill="#fff" stroke="none"/>',
    ),
    "skill:evolve": _badge(
        "#7c3aed", "#06b6d4",
        '<path d="M7 16c2-5 8-3 10-8"/><path d="M7 8c2 5 8 3 10 8"/>',
    ),
    "skill:routine": _badge(
        "#059669", "#14b8a6",
        '<polyline points="7.5,9 16.5,9 14.5,6.8"/><polyline points="16.5,15 7.5,15 9.5,17.2"/>',
    ),
    "skill:heartbeat": _badge(
        "#e11d48", "#f43f5e",
        '<polyline points="5,12.5 8.5,12.5 10.3,8 13.5,16.5 15.5,11.5 19,11.5"/>',
    ),
    "skill:messages": _badge(
        "#0891b2", "#00b8d4",
        '<path d="M6 7.5h12a1.5 1.5 0 0 1 1.5 1.5v6a1.5 1.5 0 0 1-1.5 1.5H10l-3.5 2.5v-2.5H6A1.5 1.5 0 0 1 4.5 15V9A1.5 1.5 0 0 1 6 7.5z"/>'
        '<line x1="8" y1="11" x2="16" y2="11"/><line x1="8" y1="13.8" x2="13.2" y2="13.8"/>',
    ),
    "skill:fastmail": _badge(
        "#1d4ed8", "#0ea5e9",
        '<rect x="5" y="7" width="14" height="10" rx="1.6"/>'
        '<polyline points="5.5,7.8 12,13 18.5,7.8"/>',
    ),

    # --- Rules, Hooks & Generic Fallbacks ---
    "kind:rule": _badge(
        "#334155", "#6366f1",
        '<path d="M7.5 5.8h6.2l2.8 2.8v9.6h-9z"/><polyline points="13.7,5.8 13.7,8.6 16.5,8.6"/>'
        '<line x1="9.5" y1="12" x2="14.5" y2="12"/><line x1="9.5" y1="14.8" x2="13.2" y2="14.8"/>',
    ),
    "kind:hook": _badge(
        "#b45309", "#f59e0b",
        '<polygon points="13,5.5 7.5,12.8 11.8,12.8 11,18.5 16.5,11.2 12.2,11.2" fill="#fff" stroke="none"/>',
    ),
    "kind:mcp": _badge(
        "#0e7490", "#0284c7",
        '<rect x="6" y="7" width="12" height="4.2" rx="1.2"/><rect x="6" y="13" width="12" height="4.2" rx="1.2"/>'
        '<circle cx="8.5" cy="9.1" r="0.7" fill="#fff" stroke="none"/><circle cx="8.5" cy="15.1" r="0.7" fill="#fff" stroke="none"/>',
    ),
    "kind:skill": _badge(
        "#4f46e5", "#0ea5e9",
        '<path d="M12 6l1.7 4.2L18 12l-4.3 1.8L12 18l-1.7-4.2L6 12l4.3-1.8z" fill="#fff" stroke="none"/>',
    ),
    "kind:plugin": _badge(
        "#475569", "#6366f1",
        '<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/>'
        '<circle cx="12" cy="12" r="2.2"/>',
    ),
    "kind:agent": _badge(
        "#4338ca", "#7c3aed",
        '<circle cx="12" cy="9.2" r="2.8"/><path d="M6.8 17.8a5.2 5.2 0 0 1 10.4 0"/>',
    ),

    # --- Active Omarchy / Sovereign Plugins & Skills ---
    "homelab": _badge(
        "#0f766e", "#1d4ed8",
        '<rect x="5.5" y="6.2" width="13" height="4.4" rx="1.2"/><rect x="5.5" y="13.4" width="13" height="4.4" rx="1.2"/>'
        '<circle cx="8.2" cy="8.4" r="0.8" fill="#34d399" stroke="none"/><circle cx="8.2" cy="15.6" r="0.8" fill="#38bdf8" stroke="none"/>'
        '<line x1="12" y1="10.6" x2="12" y2="13.4"/>',
    ),
    "omarchy-bridge": _badge(
        "#4f46e5", "#06b6d4",
        '<polygon points="12,5.2 18.2,17.2 14.8,17.2 12,11.6 9.2,17.2 5.8,17.2" fill="#fff" stroke="none"/>',
    ),
    "council": _badge(
        "#b45309", "#dc2626",
        '<circle cx="12" cy="7.2" r="2"/><circle cx="7.2" cy="15.2" r="2"/><circle cx="16.8" cy="15.2" r="2"/>'
        '<circle cx="12" cy="12.2" r="1" fill="#fff" stroke="none"/>',
    ),
    "deep-research": _badge(
        "#0f766e", "#0ea5e9",
        '<circle cx="11" cy="11" r="4.5"/><line x1="14.5" y1="14.5" x2="18.2" y2="18.2"/>'
        '<circle cx="11" cy="11" r="1.5" fill="#fff" stroke="none"/>',
    ),
    "desk-presence": _badge(
        "#0284c7", "#6366f1",
        '<circle cx="12" cy="12" r="2.2" fill="#fff" stroke="none"/>'
        '<path d="M8.5 8.5a5 5 0 0 1 7 0M6.2 6.2a8.2 8.2 0 0 1 11.6 0M8.5 15.5a5 5 0 0 0 7 0"/>',
    ),
    "op-bot": _badge(
        "#1d4ed8", "#0284c7",
        '<circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2.5"/>'
        '<line x1="12" y1="9.5" x2="12" y2="14.5" stroke-width="2"/>',
    ),
    "physproof-lean": _badge(
        "#4338ca", "#7c3aed",
        '<path d="M7.5 17L12 6.8 16.5 17"/><line x1="9.2" y1="13.5" x2="14.8" y2="13.5"/>'
        '<circle cx="17.5" cy="7.5" r="1.3" fill="#fff" stroke="none"/>',
    ),
    "command-deck": _badge(
        "#4f46e5", "#0ea5e9",
        '<path d="M8.5 8.5a2 2 0 1 1 2 2h-2v-2zm0 7a2 2 0 1 0 2-2h-2v2zm7-7a2 2 0 1 0-2 2h2v-2zm0 7a2 2 0 1 1-2-2h2v2z"/>'
        '<rect x="10.5" y="10.5" width="3" height="3"/>',
    ),
    "skill:omarchy": _badge(
        "#4f46e5", "#06b6d4",
        '<polygon points="12,5.2 18.2,17.2 14.8,17.2 12,11.6 9.2,17.2 5.8,17.2" fill="#fff" stroke="none"/>',
    ),
    "skill:keychron": _badge(
        "#334155", "#6366f1",
        '<rect x="5" y="7.5" width="14" height="9" rx="1.8"/>'
        '<line x1="7.5" y1="10.5" x2="9" y2="10.5"/><line x1="11" y1="10.5" x2="13" y2="10.5"/><line x1="15" y1="10.5" x2="16.5" y2="10.5"/>'
        '<line x1="8.5" y1="13.8" x2="15.5" y2="13.8"/>',
    ),
    "skill:desk-presence": _badge(
        "#0284c7", "#6366f1",
        '<circle cx="12" cy="12" r="2.2" fill="#fff" stroke="none"/>'
        '<path d="M8.5 8.5a5 5 0 0 1 7 0M8.5 15.5a5 5 0 0 0 7 0"/>',
    ),
    "skill:bitflux": _badge(
        "#0284c7", "#10b981",
        '<polyline points="5.5,15.5 9.2,11.2 12.6,13.5 18.5,7.5"/>'
        '<circle cx="18.5" cy="7.5" r="1.4" fill="#fff" stroke="none"/>',
    ),
    "skill:atlas": _badge(
        "#4f46e5", "#0ea5e9",
        '<circle cx="12" cy="12" r="6"/><polygon points="10.2,10.2 15.6,8.4 13.8,13.8 8.4,15.6" fill="#fff" stroke="none"/>',
    ),

    # --- 4-Tier System Runtime Atlas Domain Stack & Status SVGs ---
    "sys:omni": _badge(
        "#0891b2", "#a855f7",
        '<circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="2.2" fill="#fff" stroke="none"/>',
    ),
    "sys:browser": _badge(
        "#1d4ed8", "#10b981",
        '<circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="2.1" fill="#fff" stroke="none"/>'
        '<line x1="12" y1="6.5" x2="17" y2="9.5"/>',
    ),
    "sys:pixel": _badge(
        "#0f766e", "#10b981",
        '<rect x="8" y="5.2" width="8" height="13.6" rx="1.8"/><line x1="10.8" y1="16.5" x2="13.2" y2="16.5"/>',
    ),
    "sys:cloud": _badge(
        "#0284c7", "#4f46e5",
        '<path d="M7.5 16h9.5a2.6 2.6 0 0 0 .4-5.15A4.4 4.4 0 0 0 9 9.7a3 3 0 0 0-1.5 6.3z"/>',
    ),
    "sys:fleet": _badge(
        "#4338ca", "#06b6d4",
        '<circle cx="7" cy="12" r="2"/><circle cx="17" cy="7.5" r="2"/><circle cx="17" cy="16.5" r="2"/>'
        '<line x1="9" y1="11.2" x2="15" y2="8.4"/><line x1="9" y1="12.8" x2="15" y2="15.6"/>',
    ),
    "sys:audio": _badge(
        "#7c3aed", "#ec4899",
        '<polygon points="6.5,10 9.8,10 13.5,6.8 13.5,17.2 9.8,14 6.5,14" fill="#fff" stroke="none"/>'
        '<path d="M16 9.5a3.5 3.5 0 0 1 0 5"/>',
    ),
    "sys:security": _badge(
        "#1d4ed8", "#0f766e",
        '<path d="M12 5.5l6 2.5v4.5c0 3.5-2.5 5.8-6 7-3.5-1.2-6-3.5-6-7V8z"/>'
        '<polyline points="9.5,12 11.2,13.8 14.8,9.8"/>',
    ),
    "sys:messaging": _badge(
        "#0891b2", "#0284c7",
        '<path d="M6 7.5h12a1.5 1.5 0 0 1 1.5 1.5v6a1.5 1.5 0 0 1-1.5 1.5H10l-3.5 2.5v-2.5H6A1.5 1.5 0 0 1 4.5 15V9A1.5 1.5 0 0 1 6 7.5z"/>',
    ),
    "sys:system": _badge(
        "#334155", "#475569",
        '<rect x="6" y="6.5" width="12" height="11" rx="2"/><polyline points="9,10.5 11.5,12.5 9,14.5"/><line x1="12.5" y1="14.5" x2="15.5" y2="14.5"/>',
    ),
    "sys:ai": _badge(
        "#6366f1", "#ec4899",
        '<path d="M12 5.2c.6 3.8 2.8 6.2 6.8 6.8-4 .6-6.2 3-6.8 6.8-.6-3.8-2.8-6.2-6.8-6.8 4-.6 6.2-3 6.8-6.8z" fill="#fff" stroke="none"/>',
    ),
    "status:running": _raw_svg('<circle cx="12" cy="12" r="7" fill="rgba(16,185,129,0.22)" stroke="#10b981" stroke-width="1.6"/><circle cx="12" cy="12" r="3.4" fill="#34d399"/>'),
    "status:failed": _raw_svg('<circle cx="12" cy="12" r="8" fill="rgba(244,63,94,0.22)" stroke="#f43f5e" stroke-width="1.6"/><line x1="12" y1="8" x2="12" y2="13" stroke="#fb7185" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="16" r="1.1" fill="#fb7185"/>'),
    "status:timer": _raw_svg('<circle cx="12" cy="12" r="7.5" fill="rgba(6,182,212,0.16)" stroke="#06b6d4" stroke-width="1.6"/><polyline points="12,8 12,12 15,13.8" fill="none" stroke="#38bdf8" stroke-width="1.8" stroke-linecap="round"/>'),
    "status:jit": _raw_svg('<polygon points="13,4.5 6.5,13 11.6,13 10.6,19.5 17.5,11 12.4,11" fill="#fbbf24"/>'),
}


# ---------------------------------------------------------------------------
# Curated Human Titles & Concise Subtitles for MCP Servers
# ---------------------------------------------------------------------------
MCP_SERVER_META: Dict[str, Dict[str, str]] = {
    "agency-engine_routines": {
        "title": "Agency Engine · Routines",
        "description": "Save, list, replay, and promote reusable parameterized workflows (/routine) and digest past trajectories.",
        "category": "Sovereign & Research",
        "iconKey": "agency-engine",
    },
    "agy-bridge": {
        "title": "Agy Bridge (Remote Queue)",
        "description": "Cloud task-queue bridge at agy-bridge.example.com linking Grok Bot, mobile triggers, and Antigravity worker sessions.",
        "category": "Web, AI & Cloud",
        "iconKey": "agy-bridge",
    },
    "messages-mesh_messages": {
        "title": "Messages Mesh (Legacy → cortex_vault)",
        "description": "Merged into cortex_vault (Cortex v2.7+): 4-device SMS/MMS/RCS sync + OLED 3-pane Messages Hub.",
        "category": "Comms & Messaging",
        "iconKey": "skill:messages",
    },
    "beeper-bridge_beeper": {
        "title": "Beeper Unified Messaging (Retired)",
        "description": "Retired in favor of Cortex unified 4-device Messages Mesh (cortex_vault).",
        "category": "Comms & Messaging",
        "iconKey": "skill:messages",
    },
    "chrome_devtools": {
        "title": "Chrome DevTools Automation",
        "description": "Inspect DOM/console/network, run JS, profile performance, and automate live Chrome tabs via DevTools Protocol.",
        "category": "Windows & Desktop",
        "iconKey": "chrome-devtools-plugin",
    },
    "cloudflare_cloudflare": {
        "title": "Cloudflare Workers & Edge API",
        "description": "Manage Cloudflare Workers, DNS, R2, D1, KV, Pages, Zero Trust, and edge deployments directly from Antigravity.",
        "category": "Web, AI & Cloud",
        "iconKey": "cloudflare",
    },
    "bitflux_cloud": {
        "title": "Bitflux (Tokens, Colab & GCP)",
        "description": "Tri-Ultra (U1/U2/U3) AI token analytics, simultaneous Google Colab GPU/CPU sessions & CU pools, and multi-slot GCloud BigQuery treasury.",
        "category": "Data & GCP",
        "iconKey": "bitflux",
    },
    "command-deck_atlas": {
        "title": "Command Deck & Capability Atlas",
        "description": "Interactive capability directory, live cross-peer command/skill usage analytics, and natural-language auto-routing controls.",
        "category": "Sovereign & Research",
        "iconKey": "command-deck",
    },
    "cortex_vault": {
        "title": "Cortex — Memory, KG & Unified Comms",
        "description": "Persistent SQLite FTS5 memories, 60fps Knowledge Graph Studio, reports, transcripts, Watchlist & Playbooks, plus unified 4-device SMS/MMS/RCS Messages, Fastmail JMAP & Gmail recall.",
        "category": "Sovereign & Research",
        "iconKey": "cortex",
    },
    "cortex-memory_vault": {
        "title": "Cortex — Memory & Knowledge Graph",
        "description": "Persistent SQLite FTS5 memories, 60fps Knowledge Graph Studio, report registry, Watchlist & Playbooks, and peer sync.",
        "category": "Sovereign & Research",
        "iconKey": "cortex",
    },
    "data-agent-kit-plugin_dak-alloydb": {
        "title": "AlloyDB (Data Agent Kit)",
        "description": "Inspect schemas, query tables, and manage Google Cloud AlloyDB for PostgreSQL databases.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-bigquery": {
        "title": "BigQuery (Data Agent Kit)",
        "description": "Explore BigQuery datasets/tables, run SQL queries, and analyze large cloud warehouses.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-bigtable": {
        "title": "Bigtable Admin (Data Agent Kit)",
        "description": "Inspect and manage Cloud Bigtable instances, clusters, and table schemas.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-bigtable-data": {
        "title": "Bigtable Data (Data Agent Kit)",
        "description": "Read and query rows directly from Cloud Bigtable tables.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-cloudsql": {
        "title": "Cloud SQL (Data Agent Kit)",
        "description": "Connect to, inspect schemas, and run queries on Google Cloud SQL databases.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-data-agent-kit": {
        "title": "Data Agent Kit Core",
        "description": "Shared GCP data engineering utilities, profiling, and project discovery across Google Cloud data services.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-firestore": {
        "title": "Firestore (Data Agent Kit)",
        "description": "Query collections, inspect documents, and work with Google Cloud Firestore databases.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-gcs": {
        "title": "Cloud Storage GCS (Data Agent Kit)",
        "description": "Browse buckets, inspect object metadata, and read files from Google Cloud Storage.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-kc": {
        "title": "Knowledge Catalog (Data Agent Kit)",
        "description": "Search data lineage, governance metadata, and cataloged assets in Dataplex / Knowledge Catalog.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-notebook": {
        "title": "Notebooks (Data Agent Kit)",
        "description": "Inspect, create, and run Jupyter / Colab Enterprise analytics notebooks.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-spanner": {
        "title": "Cloud Spanner (Data Agent Kit)",
        "description": "Inspect Spanner DDL schemas and run globally distributed SQL queries.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "data-agent-kit-plugin_dak-spark": {
        "title": "Dataproc Spark (Data Agent Kit)",
        "description": "Inspect and submit Apache Spark jobs and serverless batches on Google Cloud Dataproc.",
        "category": "Data & GCP",
        "iconKey": "data-agent-kit-plugin",
    },
    "fastmail-bridge_jmap": {
        "title": "Fastmail JMAP (Legacy → cortex_vault)",
        "description": "Merged into cortex_vault (Cortex v2.7+): pure-Python JMAP search, threads, triage & drafts for you@example.com.",
        "category": "Comms & Messaging",
        "iconKey": "skill:fastmail",
    },
    "figma_figma": {
        "title": "Figma Design & Code Connect",
        "description": "Inspect Figma frames, tokens, design systems, and generate code-connected UI components.",
        "category": "Design & Media",
        "iconKey": "figma",
    },
    "garmin-strava_biometrics": {
        "title": "Garmin & Strava Biometrics",
        "description": "Analyze workouts, HRV, sleep, recovery, and training telemetry from Garmin Connect and Strava.",
        "category": "Health & Fitness",
        "iconKey": "garmin-strava",
    },
    "gemini-api_gemini-api-docs": {
        "title": "Gemini API Documentation",
        "description": "Search authoritative Gemini API, Live API, and SDK documentation and code examples.",
        "category": "Web, AI & Cloud",
        "iconKey": "gemini-api",
    },
    "google-photos-bridge_vault": {
        "title": "Google Photos EXIF & Original Vault",
        "description": "41-column EXIF/GPS/SHA-1 SQLite search, bit-for-bit original downloads, Pixel camera pulls, and Immich mirror.",
        "category": "Media & Home",
        "iconKey": "google-photos-bridge",
    },
    "google-photos-bridge_web": {
        "title": "Google Photos Semantic Web Bridge",
        "description": "Google AI semantic photo search, contact sheets, album management, and inline vision inspection.",
        "category": "Media & Home",
        "iconKey": "google-photos-bridge",
    },
    "grokbot-bridge_grokbot": {
        "title": "Grok Bot Sovereign Bridge",
        "description": "Bidirectional Grok Bot <-> Antigravity monitor, webhook routine pushes, chat handoffs, and async research jobs.",
        "category": "Web, AI & Cloud",
        "iconKey": "grokbot-bridge",
    },
    "keep-bridge_keep": {
        "title": "Google Keep Notes & Checklists",
        "description": "Headless search, read, create, pin, label, and archive Google Keep notes & checklists.",
        "category": "Google & Notion",
        "iconKey": "keep-bridge",
    },
    "life-os_hub": {
        "title": "Life OS — Real-Life, Money & Privacy Command Center",
        "description": "Master to-do ledger, P0 deadlines, Money Manager (Plaid), 7-pillar Privacy Command Center (155+ brokers, CCPA/DROP, 1Password & Passkeys, OSINT, debt defense), inbox auto-cleaner, action agents, and unified FTS archive.",
        "category": "Google & Notion",
        "iconKey": "life-os",
    },
    "media-arr_stack": {
        "title": "Home Media *arr & Jellyfin Stack",
        "description": "Control Sonarr, Radarr, Prowlarr, Jellyseerr, Jellyfin, and torrent queues on mac-host.",
        "category": "Media & Home",
        "iconKey": "media-arr",
    },
    "peer-mesh_mesh": {
        "title": "Antigravity Peer Mesh",
        "description": "Execute desktop-session commands, transfer files, sync plugins, and monitor live activity across win-host, mac-host & android-phone.",
        "category": "Mesh & Networking",
        "iconKey": "peer-mesh",
    },
    "pixel-bridge_mobile_mcp": {
        "title": "Mobile-MCP UI Automation",
        "description": "Cross-platform mobile screen inspection, element tapping, swiping, app control, and screenshots.",
        "category": "Devices & Mobile",
        "iconKey": "pixel-bridge",
    },
    "pixel-bridge_pixel": {
        "title": "Pixel 10 Pro XL Sovereign Bridge",
        "description": "Full ADB, Tasker HTTP, Termux SSH, scrcpy, SMS, notifications, clipboard, UI tree, and AirPods handoff for android-phone.",
        "category": "Devices & Mobile",
        "iconKey": "pixel-bridge",
    },
    "sonos-bridge_sonos": {
        "title": "Sonos Beam Gen 2 Local UPnP",
        "description": "Zero-cloud local UPnP/SOAP control for volume, EQ, Night Sound, Speech Enhancement, TTS announcements, and groups.",
        "category": "Media & Home",
        "iconKey": "sonos-bridge",
    },
    "tailscale-admin_control": {
        "title": "Tailscale Tailnet Admin & Node",
        "description": "Manage tailnet devices, MagicDNS/Split DNS, ACL policies, auth keys, Mullvad exit nodes, and local Tailscale status.",
        "category": "Mesh & Networking",
        "iconKey": "tailscale-admin",
    },
    "windows-bridge_win": {
        "title": "Windows 11 Native Bridge",
        "description": "Desktop state, multi-monitor window snapping, Toast & HUD banners, UTF-8 clipboard, Everything/rg search, screenshots & AudioGuard.",
        "category": "Windows & Desktop",
        "iconKey": "windows-bridge",
    },
    "homelab_netops": {
        "title": "Homelab, Sensor, Mesh & Tailscale NOC",
        "description": "Proxmox VE, OpenWrt + AdGuard Home, UniFi Flex Mini 2.5G, Deep Sensor SPAN Zeek/PCAP, Smart Home, Tailscale ACLs/DNS, and Peer Mesh.",
        "category": "Homelab, Mesh & Devices",
        "iconKey": "homelab",
    },
    "omarchy-bridge_omarchy": {
        "title": "Omarchy Linux & Hyprland Bridge",
        "description": "Native Wayland/Hyprland desktop state, window management, grim screenshots, wl-clipboard, PipeWire AudioGuard, and HUD notifications.",
        "category": "Omarchy & Linux Desktop",
        "iconKey": "omarchy-bridge",
    },
    "council_ledger": {
        "title": "Executive Council Decision Ledger",
        "description": "Live adversarial multi-seat Council sessions, verdicts, decision history, and opt-in Cortex Memory logging.",
        "category": "Sovereign Memory, Research & Council",
        "iconKey": "council",
    },
    "deep-research_ledger": {
        "title": "Deep Research Observatory Ledger",
        "description": "Subscription-only multi-agent Deep Research sessions, primary-source dossiers, skepticism audits, and research history.",
        "category": "Sovereign Memory, Research & Council",
        "iconKey": "deep-research",
    },
    "pixel-bridge_desk_presence": {
        "title": "DeskPresence BLE Proximity & Sleep Mode",
        "description": "3-node signed-HMAC BLE proximity automation, Bedtime Sleep Mode across workstations/Pixel, RSSI thresholds, and lock/wake actions.",
        "category": "Omarchy & Linux Desktop",
        "iconKey": "desk-presence",
    },
}


# ---------------------------------------------------------------------------
# Freedesktop Real App Icon Resolver (<= 8 KB raster / <= 14 KB SVG gate)
# ---------------------------------------------------------------------------
_APP_ICON_CANDIDATES: Dict[str, Tuple[Tuple[str, ...], str]] = {
    "antigravity": (
        (
            "~/.local/share/icons/hicolor/48x48/apps/omarchy-agent-agy.png",
            "~/.local/share/icons/hicolor/32x32/apps/omarchy-agent-agy.png",
            "~/.local/share/icons/hicolor/64x64/apps/omarchy-agent-agy.png",
            "/usr/share/icons/hicolor/48x48/apps/antigravity.png",
        ),
        _badge("#6366f1", "#ec4899", '<path d="M7 17.5L12 6.2l5 11.3"/><line x1="8.8" y1="14" x2="15.2" y2="14"/>'),
    ),
    "claude": (
        (
            "/usr/share/icons/hicolor/48x48/apps/claude-desktop.png",
            "~/.local/share/icons/hicolor/48x48/apps/omarchy-agent-claude.png",
            "/usr/share/icons/hicolor/32x32/apps/claude-desktop.png",
        ),
        _badge("#d97706", "#ea580c", '<circle cx="12" cy="12" r="5.5"/><path d="M9.5 14.5L12 8.5l2.5 6" stroke-width="1.9"/>'),
    ),
    "chrome_web": (
        (
            "~/.local/share/icons/hicolor/48x48/apps/chrome-testing.png",
            "~/.local/share/icons/hicolor/32x32/apps/chrome-testing.png",
            "/usr/share/icons/hicolor/48x48/apps/google-chrome.png",
            "/usr/share/icons/hicolor/48x48/apps/chromium.png",
        ),
        _badge("#1d4ed8", "#16a34a", '<circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="2.1" fill="#fff" stroke="none"/><line x1="12" y1="6.5" x2="17" y2="9.5"/><line x1="7.2" y1="9.5" x2="10.2" y2="14.5"/>'),
    ),
    "terminal": (
        (
            "/usr/share/icons/hicolor/scalable/apps/foot.svg",
            "~/.local/share/icons/hicolor/48x48/apps/omarchy-terminal.png",
            "/usr/share/icons/hicolor/48x48/apps/com.mitchellh.ghostty.png",
            "/usr/share/icons/hicolor/48x48/apps/Alacritty.png",
        ),
        _badge("#0f172a", "#334155", '<rect x="5" y="6.5" width="14" height="11" rx="2"/><polyline points="8.5,10.5 11.2,12.5 8.5,14.5"/><line x1="12.5" y1="14.5" x2="15.8" y2="14.5"/>'),
    ),
    "code_editor": (
        (
            "/usr/share/icons/hicolor/48x48/apps/code.png",
            "/usr/share/icons/hicolor/48x48/apps/dev.zed.Zed.png",
            "/usr/share/icons/breeze-dark/apps/48/accessories-text-editor.svg",
        ),
        _badge("#0ea5e9", "#2563eb", '<polyline points="9,8.5 5.5,12 9,15.5"/><polyline points="15,8.5 18.5,12 15,15.5"/><line x1="13" y1="7.5" x2="11" y2="16.5"/>'),
    ),
    "media_youtube": (
        (
            "/usr/share/icons/hicolor/scalable/apps/mpv.svg",
            "/usr/share/icons/hicolor/48x48/apps/mpv.png",
        ),
        _badge("#dc2626", "#9333ea", '<polygon points="9.5,7.8 17,12 9.5,16.2" fill="#fff" stroke="none"/><circle cx="12" cy="12" r="6.2"/>'),
    ),
    "voice_capture": (
        (
            "~/.local/share/icons/hicolor/48x48/apps/anomaly.hex.png",
            "~/.local/share/icons/hicolor/32x32/apps/anomaly.hex.png",
        ),
        _badge("#be123c", "#f97316", '<polygon points="12,5.5 17.5,8.7 17.5,15.3 12,18.5 6.5,15.3 6.5,8.7"/><circle cx="12" cy="12" r="2.1" fill="#fff" stroke="none"/>'),
    ),
    "global_default": (
        (),
        _badge("#6366f1", "#4338ca", '<circle cx="12" cy="12" r="6"/><line x1="6" y1="12" x2="18" y2="12"/><ellipse cx="12" cy="12" rx="2.6" ry="6"/>'),
    ),
    "system_wm": (
        (),
        _badge("#4f46e5", "#06b6d4", '<rect x="5" y="6" width="6" height="5" rx="1"/><rect x="13" y="6" width="6" height="12" rx="1"/><rect x="5" y="13" width="6" height="5" rx="1"/>'),
    ),
}


def resolve_app_group_icon(app_key: str) -> str:
    """Resolve a real Freedesktop app icon (<= 8 KB PNG or <= 14 KB SVG) with crisp bespoke fallback."""
    key = (app_key or "global_default").strip().lower()
    if key in _APP_ICON_CACHE:
        return _APP_ICON_CACHE[key]
    paths, fallback_uri = _APP_ICON_CANDIDATES.get(key, _APP_ICON_CANDIDATES["global_default"])
    for raw_p in paths:
        p = Path(raw_p).expanduser()
        try:
            if not p.is_file():
                continue
            size = p.stat().st_size
            suf = p.suffix.lower()
            if suf == ".svg" and 20 < size <= MAX_APP_SVG_BYTES:
                txt = p.read_text(encoding="utf-8", errors="replace")
                if "<svg" in txt.lower():
                    uri = svg_to_data_uri(txt)
                    _APP_ICON_CACHE[key] = uri
                    return uri
            elif suf == ".png" and 20 < size <= MAX_LOCAL_RASTER_BYTES:
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                uri = f"data:image/png;base64,{b64}"
                _APP_ICON_CACHE[key] = uri
                return uri
        except OSError:
            continue
    _APP_ICON_CACHE[key] = fallback_uri
    return fallback_uri


def _compact_icon_entry(src: str, fallback: Optional[str] = None, source: str = "generated") -> dict:
    """Omit redundant `fallback` for inline data: URIs or when identical to `src`."""
    entry: Dict[str, str] = {"src": src, "source": source}
    if fallback and fallback != src and not src.startswith("data:"):
        entry["fallback"] = fallback
    return entry


def resolve_plugin_icon(plugin_dir: Path, plugin_name: str, manifest: dict) -> dict:
    """
    Resolve the best crisp icon descriptor for an installed plugin:
      {"src": "<data:image/svg+xml... or https://www.gstatic.com/...>", "fallback": "<data:...>", "source": "official"|"plugin-svg"|"generated"}
    """
    fallback = CUSTOM_ICONS.get(plugin_name) or CUSTOM_ICONS.get(plugin_dir.name) or CUSTOM_ICONS["kind:plugin"]
    logo_ref = str(manifest.get("logo") or manifest.get("icon") or "").strip()

    # 1. Official remote brand URL (e.g., Google gstatic.com SVGs/PNGs)
    if logo_ref.startswith(ALLOWED_REMOTE_ICON_PREFIXES):
        return _compact_icon_entry(logo_ref, fallback=fallback, source="official")

    # 2. Local SVG file referenced in manifest or conventional assets/logo.svg (<= 14 KB)
    candidates = []
    if logo_ref and not logo_ref.startswith(("http://", "https://")):
        candidates.append(plugin_dir / logo_ref)
    candidates.extend([
        plugin_dir / "assets" / "logo.svg",
        plugin_dir / "logo.svg",
        plugin_dir / "assets" / "icon.svg",
    ])
    for cand in candidates:
        try:
            if cand.is_file() and cand.suffix.lower() == ".svg":
                size = cand.stat().st_size
                if 20 < size <= MAX_LOCAL_SVG_BYTES:
                    raw = cand.read_text(encoding="utf-8", errors="replace")
                    if "<svg" in raw.lower():
                        return _compact_icon_entry(svg_to_data_uri(raw), fallback=fallback, source="plugin-svg")
        except Exception:
            continue

    # 3. Handcrafted bespoke / official-style vector SVG (no duplicate fallback)
    return _compact_icon_entry(fallback, fallback=None, source="generated")


def build_icon_registry(plugins_meta: list, needed_keys: Optional[set] = None) -> Dict[str, dict]:
    """Build a single deduplicated icon registry referenced by key across all tabs.

    When `needed_keys` is provided, emits only referenced keys + essential generic/app/system keys
    so uninstalled legacy icons never bloat cold-open JSON.
    """
    reg: Dict[str, dict] = {}
    always_keys = {
        "command-deck", "kind:plugin", "kind:skill", "kind:mcp", "kind:rule", "kind:hook", "kind:agent",
        "status:running", "status:failed", "status:timer", "status:jit",
    }
    for k, uri in CUSTOM_ICONS.items():
        if needed_keys is None or k in needed_keys or k in always_keys or k.startswith(("mode:", "agent:")):
            reg[k] = _compact_icon_entry(uri, fallback=None, source="generated")
    for app_key in _APP_ICON_CANDIDATES:
        ak = f"app:{app_key}"
        if needed_keys is None or ak in needed_keys:
            uri = resolve_app_group_icon(app_key)
            reg[ak] = _compact_icon_entry(uri, fallback=None, source="app-icon")
    for pm in plugins_meta:
        pname = pm["name"]
        pdir = pm["dir"]
        ico = pm["icon"]
        # Ensure compacted form (no src==fallback duplication)
        compact = _compact_icon_entry(ico.get("src", ""), fallback=ico.get("fallback"), source=ico.get("source", "generated"))
        reg[pname] = compact
        if pdir != pname:
            reg[pdir] = compact
    return reg


def describe_mcp_server(server_name: str, tools: list, plugins_by_name: dict, os_key: str) -> Tuple[str, str, str, str]:
    """Return (display_title, subtitle_description, icon_key, category) for any MCP server."""
    meta = MCP_SERVER_META.get(server_name)
    if meta:
        cat = meta["category"]
        if server_name == "chrome_devtools" and os_key == "darwin":
            cat = "macOS & Desktop"
        return meta["title"], meta["description"], meta["iconKey"], cat

    prefix = server_name.split("_", 1)[0]
    p = plugins_by_name.get(prefix)
    title = server_name.replace("_", " · ").replace("-", " ").title()
    icon_key = prefix if p else "kind:mcp"
    desc = ""
    if p:
        title = f"{p.get('displayName', prefix)}"
        if "_" in server_name:
            suffix = server_name.split("_", 1)[1].replace("-", " ").replace("_", " ").strip()
            if suffix and suffix.lower() not in title.lower():
                title = f"{title} · {suffix.title()}"
        desc = p.get("description", "")
    if not desc and tools:
        sample = ", ".join(t["name"] for t in tools[:4])
        first_sum = next((t.get("summary", "") for t in tools if t.get("summary")), "")
        desc = first_sum or f"Provides {len(tools)} MCP tools ({sample})."
    if not desc:
        desc = "Configured MCP server (connects on demand)."
    cat = p.get("category", "Other") if p else "Other"
    return title, desc[:180], icon_key, cat
