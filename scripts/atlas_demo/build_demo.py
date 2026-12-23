#!/usr/bin/env python3
"""Build the playable Atlas demo: the eight real dashboards, each served made-up data by a stand-in host page."""
from __future__ import annotations

import ast
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent

# What each dashboard is asked to show first, in the order of the Atlas showcase.
HINTS: Dict[str, str] = {
    "cortex": "Drag the knowledge graph, open a memory and pin it, or search everything with Ctrl+K.",
    "council": "Pick a seat to see how its view changed, then mark a gate as passed or score a forecast.",
    "research": "Follow a claim back to its source, compare two dossiers, or resolve an open gap.",
    "command": "Search every tool, inspect one, or type a sentence to test which skill it would start.",
    "life": "Complete a task, run the inbox cleaner and undo it, or open Money. No real mail or accounts are involved.",
    "homelab": "Explore the 3D room, switch a light, or open Packet Lab and start a capture.",
    "bitflux": "Follow tokens through the flow map, stop a GPU session, or change the credit settings.",
    "bridge": "Send a test webhook, cancel the running job, or ask an agent a question.",
}

CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'"
)

# The Life page builds inline handlers from message text, and its jsArg() leaves double quotes unescaped, so a crafted
# subject can break out of the attribute. The demo never ships that helper: every character that could end a string or
# an attribute becomes a \\uXXXX escape, which is inert in both.
SAFE_JS_ARG = (
    "function jsArg(s) {\n"
    '  return String(s == null ? "" : s).replace(/[^A-Za-z0-9 _.,:\\/@-]/g, '
    '(c) => "\\\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));\n'
    "}"
)
JS_ARG_RE = re.compile(r"function jsArg\(s\) \{\n.*?\n\}", re.S)


def _command_html(path: Path) -> str:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ATLAS_HTML":
            return str(ast.literal_eval(node.value))
    raise ValueError(f"ATLAS_HTML not found in {path}")


def _cortex_html(scripts: Path) -> str:
    sys.path.insert(0, str(scripts))
    try:
        import cortex_x_research_ext

        return cortex_x_research_ext.inject_into_hub_html((scripts / "cortex_hub_ui.html").read_text(encoding="utf-8"))
    finally:
        sys.path.remove(str(scripts))


def dashboard_html(repo_root: Path, app_id: str) -> str:
    """Return a dashboard exactly as its MCP server would serve it."""
    plugins = repo_root / "plugins"
    if app_id == "command":
        return _command_html(plugins / "command-deck/scripts/command_deck_mcp.py")
    if app_id == "cortex":
        return _cortex_html(plugins / "cortex/scripts")
    pages = {
        "bitflux": "bitflux/scripts/cloud_hub_ui.html",
        "bridge": "grokbot-bridge/scripts/bridge_monitor_ui.html",
        "council": "council/scripts/council_ui.html",
        "homelab": "homelab/scripts/dashboard_ui.html",
        "life": "life-os/scripts/life_hub_ui.html",
        "research": "deep-research/scripts/research_ui.html",
    }
    return (plugins / pages[app_id]).read_text(encoding="utf-8")


def demo_html(repo_root: Path, app_id: str) -> str:
    """The real page plus a no-network policy and the clock/storage shim."""
    page = dashboard_html(repo_root, app_id)
    if "jsArg(" in page:
        page, swapped = JS_ARG_RE.subn(lambda _m: SAFE_JS_ARG, page, count=1)
        if swapped != 1:
            raise ValueError(f"{app_id}: jsArg() changed shape; check that message text is still escaped before publishing")
    shim = (HERE / "shim.js").read_text(encoding="utf-8")
    head = f'<head>\n<meta http-equiv="Content-Security-Policy" content="{CSP}" />\n<script>\n{shim}</script>'
    if page.count("<head>") < 1:
        raise ValueError(f"{app_id}: no <head> to protect")
    return page.replace("<head>", head, 1)


def build_demo(repo_root: Path, out_dir: Path, apps: List[Dict[str, Any]]) -> Path:
    """Write <out>/demo. `apps` is the Atlas showcase list (word, accent, icon)."""
    demo = out_dir / "demo"
    if demo.exists():
        shutil.rmtree(demo)
    (demo / "apps").mkdir(parents=True)
    for name in ("index.html", "host.css", "host.js"):
        shutil.copyfile(HERE / name, demo / name)
    for folder in ("handlers", "fixtures"):
        shutil.copytree(HERE / folder, demo / folder)
    (demo / "media").mkdir()
    for guide in sorted((repo_root / "plugins/cortex/assets").glob("guide_*.webp")):
        shutil.copyfile(guide, demo / "media" / guide.name)
    listing = []
    for app in apps:
        app_id = app["word"].lower()
        (demo / "apps" / f"{app_id}.html").write_text(demo_html(repo_root, app_id), encoding="utf-8", newline="\n")
        listing.append(
            {
                "id": app_id,
                "word": app["word"],
                "accent": app["accent"],
                "icon": f"../{app['icon']}" if app.get("icon") else "",
                "hint": HINTS[app_id],
            }
        )
    (demo / "apps.js").write_text(f"window.DEMO_APPS = {json.dumps(listing, ensure_ascii=False, indent=1)};\n", encoding="utf-8", newline="\n")
    return demo
