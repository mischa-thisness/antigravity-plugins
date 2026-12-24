#!/usr/bin/env python3
"""
Grok Bot Sovereign Bridge MCP Server + SEP-1865 Live Monitor App (`grokbot-bridge_grokbot` v2.0.0).

Pure Python 3.9+ stdlib stdio MCP server (newline-delimited + Content-Length framed) enabling Antigravity to:
  - Open the interactive Grok Bot Bridge Monitor in the side pane or sidebar (`open_grokbot_bridge`)
  - Observe every Grok Bot <-> Antigravity MCP call, async Deep Research job, Peer Mesh event, and webhook push in real time
  - Push autonomous Bearer/HMAC webhooks to Grok Bot Routines (`grokbot_send_webhook`)
  - Open pre-filled `grokbot://app/v1/prompt` chats locally or on a Peer Mesh node (`grokbot_open_chat`)
  - Drive `grokbotagent-cli` (`agents`, `team`, `inbox`, `ask`, `send`, `wait`, `reply`) locally or via Peer Mesh (`grokbot_cli`)
  - Invoke fast headless `grok -p` locally or via Peer Mesh (`grok_cli_ask`)
  - Inspect or cancel async Antigravity / Deep Research jobs (`bridge_jobs`)
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import shlex
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stdin, "reconfigure"):
    try:
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_bridge  # noqa: E402
import x_research  # noqa: E402

SERVER_NAME = "grokbot-bridge_grokbot"
SERVER_VERSION = "2.3.0"
APP_URI = "ui://grokbot-bridge/monitor.html"
UI_HTML_PATH = SCRIPT_DIR / "bridge_monitor_ui.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

ALLOWED_GROKBOT_SUBCMDS = {
    "agents",
    "team",
    "inbox",
    "ask",
    "send",
    "wait",
    "reply",
    "status",
    "tail",
    "search",
    "routines-list",
    "skills-list",
    "approvals",
    "mcp-list",
    "computers",
    "version",
    "--version",
}

_PROBE_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_PROBE_TTL_SEC = 15.0

PANE_META = {
    "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Grok Bot Bridge"},
            {"type": "global", "title": "Grok Bot Bridge"},
        ]
    },
}
MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_grokbot_bridge",
        "description": (
            "Open the interactive Grok Bot Bridge Monitor in the side pane or sidebar to inspect live "
            "Grok Bot <-> Antigravity MCP calls, running/recent Deep Research & async jobs, live endpoint "
            "health (Tailscale Funnel, optional custom domain, Inbox webhook), and send messages or webhooks to Grok Bot."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_limit": {"type": "integer", "description": "Max bidirectional events to load (default 80)."},
                "job_limit": {"type": "integer", "description": "Max async jobs to load (default 40)."},
            },
        },
        "_meta": PANE_META,
    },
    {
        "name": "bridge_monitor_snapshot",
        "description": "App-only live refresh snapshot for the Grok Bot Bridge Monitor UI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_limit": {"type": "integer"},
                "job_limit": {"type": "integer"},
                "force_probes": {"type": "boolean"},
            },
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "grokbot_status",
        "description": "Check end-to-end health of the Grok Bot <-> Antigravity bridge: local agy-bridge, configured Grok Bot webhook routines, antigravity-mcp HTTP daemon (:18791), remote ingress endpoints, Remote Control daemons, and grokbot/grok CLIs.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "grokbot_send_webhook",
        "description": "Autonomously push a message, finished Deep Research brief, alert, or task delegation from Antigravity into a Grok Bot Webhook-triggered Routine (Bearer auth for crsr_... or HMAC-SHA256 for whsec_...).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short headline for Grok Bot."},
                "summary": {"type": "string", "description": "Main message body or executive summary."},
                "routine": {"type": "string", "description": "Configured routine name (default 'inbox')."},
                "event_type": {"type": "string", "description": "Event type tag (default 'antigravity.handoff')."},
                "payload": {"type": "object", "description": "Optional structured JSON metadata (conversation_id, report_path, artifacts, etc.)."},
            },
            "required": ["title", "summary"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "grokbot_configure_webhook",
        "description": "Register or update a Grok Bot Webhook Routine URL and key/secret (crsr_..., whsec_..., or 1Password op:// reference). Never prints secrets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Routine alias (e.g. 'inbox', 'deep-research', 'alerts')."},
                "url": {"type": "string", "description": "Grok Bot webhook endpoint HTTPS URL."},
                "secret": {"type": "string", "description": "Optional raw whsec_... signing secret (saved locally with 0600 permissions)."},
                "op_ref": {"type": "string", "description": "Optional 1Password op:// reference for the key/secret."},
                "bearer_token": {"type": "string", "description": "Optional Authorization Bearer token if routine uses bearer auth."},
                "set_default": {"type": "boolean", "description": "Make this the default webhook routine (default false)."},
            },
            "required": ["name", "url"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "grokbot_open_chat",
        "description": "Open Grok Bot Desktop with a pre-filled prompt via `grokbot://app/v1/prompt` (up to 990 chars, does not auto-send) locally or on a configured peer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Prompt text to pre-fill in Grok Bot's compose box (<= 990 chars)."},
                "bot_id": {"type": "string", "description": "Optional specific Grok Bot ID."},
                "node": {"type": "string", "description": "Target machine to open Grok Bot on: 'local' (default) or peer hostname."},
            },
            "required": ["text"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "grokbot_cli",
        "description": (
            "Run `grokbotagent-cli` (`grokbot`) commands (`agents`, `team`, `inbox`, `ask`, `send`, `wait`, `reply`, "
            "`tail`, `search`, `routines-list`, `skills-list`, `approvals`, `mcp-list`, `computers`) "
            "locally on macOS or remotely via a configured Peer Mesh macOS node."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "subcommand": {
                    "type": "string",
                    "enum": [
                        "agents", "team", "inbox", "ask", "send", "wait", "reply", "status",
                        "tail", "search", "routines-list", "skills-list", "approvals", "mcp-list", "computers",
                    ],
                },
                "prompt_or_arg": {"type": "string", "description": "Prompt text (for ask/send/reply/search) or job ID (for wait)."},
                "agent": {"type": "string", "description": "Optional target bot name (--agent or positional agent for routines-list/skills-list)."},
                "job_id": {"type": "string", "description": "Job ID for reply/wait."},
                "now": {"type": "boolean", "description": "For 'ask': pass --now to send immediately even while the bot is busy."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 180)."},
            },
            "required": ["subcommand"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "grok_cli_ask",
        "description": "Run a fast headless query via xAI's `grok` CLI locally or on a configured Peer Mesh node.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Prompt for `grok -p`."},
                "node": {"type": "string", "description": "Optional target node (defaults to local if installed, else configured grok_cli_node)."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 120)."},
            },
            "required": ["prompt"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "bridge_jobs",
        "description": "List, inspect, or cancel async Antigravity / Deep Research jobs triggered by Grok Bot or Antigravity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "status", "cancel"], "description": "Action (default 'list')."},
                "job_id": {"type": "string", "description": "Job ID (required for status/cancel)."},
                "limit": {"type": "integer", "description": "Max jobs for list (default 20)."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "x_research_search",
        "description": (
            "Instant SQLite FTS5 + emoji + stream search across the synced local X Research Vault (posts, quote-posts, replies with parent chains, "
            "bookmarks + folders, and likes). Filter by keyword, exact emoji ('👍', '👍👍', '🔥', '😆'), stream, author, domain, auto-tag, action_status, or date."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Full-text keywords (emojis included here are auto-parsed)."},
                "emoji": {"type": "string", "description": "Exact emoji or repeat filter (e.g. '👍', '👍👍', '😆')."},
                "stream": {"type": "string", "enum": ["all", "posts", "quotes", "replies", "likes", "bookmarks"]},
                "author": {"type": "string"},
                "domain": {"type": "string"},
                "tag": {"type": "string"},
                "bookmark_folder": {"type": "string"},
                "action_status": {"type": "string", "enum": ["all", "inbox", "triaged", "actioned", "archived", "dismissed"]},
                "min_signal": {"type": "integer"},
                "has_note": {"type": "boolean"},
                "since_date": {"type": "string"},
                "until_date": {"type": "string"},
                "sort": {"type": "string", "enum": ["relevance", "newest", "oldest", "signal"]},
                "limit": {"type": "integer"},
                "offset": {"type": "integer"},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "x_research_get",
        "description": "Retrieve full hydrated record, quoted post, parent reply chain, links, and triage notes for a single tweet ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tweet_id": {"type": "string", "description": "Tweet ID or status URL."},
            },
            "required": ["tweet_id"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "x_research_stats",
        "description": "Return X Research Vault KPIs: counts by stream, hydration progress, top emojis, top technical tags, top domains, top quoted authors, and sync freshness.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "x_research_triage",
        "description": "Update action_status, action_priority, action_notes, linked_project, or tags on one or more X Research Vault items and refresh Obsidian Markdown views.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tweet_ids": {"type": "array", "items": {"type": "string"}},
                "action_status": {"type": "string", "enum": ["inbox", "triaged", "actioned", "archived", "dismissed"]},
                "action_priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3", ""]},
                "action_notes": {"type": "string"},
                "linked_project": {"type": "string"},
                "add_tags": {"type": "array", "items": {"type": "string"}},
                "life_os_slug": {"type": "string"},
                "cortex_memory_id": {"type": "integer"},
            },
            "required": ["tweet_ids"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "x_research_sync",
        "description": (
            "Check sync watermarks ('state'), run free FxTwitter hydration on pending stubs ('hydrate'), regenerate Obsidian Markdown ('export'), "
            "or ask Grok Bot to run an incremental X sync right now ('trigger_grokbot')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["state", "hydrate", "export", "trigger_grokbot"], "description": "Action (default 'state')."},
                "agent": {"type": "string", "description": "Grok Bot agent name for trigger_grokbot (default 'Grok')."},
                "limit": {"type": "integer", "description": "Hydration batch limit (default 200)."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
]


def _load_ui_html() -> str:
    if UI_HTML_PATH.exists():
        return UI_HTML_PATH.read_text(encoding="utf-8")
    return "<!doctype html><html><body><h3>Grok Bot Bridge Monitor HTML missing</h3></body></html>"


def _probe_url(url: str, timeout: float = 2.5) -> Dict[str, Any]:
    if not url:
        return {"ok": False, "configured": False}
    t0 = time.time()
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": f"grokbot-bridge/{SERVER_VERSION}"})
    ctx = ssl.create_default_context() if url.startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            obj = json.loads(raw) if raw.strip().startswith("{") else {}
            return {"ok": 200 <= resp.status < 300, "configured": True, "http_status": resp.status, "rtt_ms": int((time.time() - t0) * 1000), "host": obj.get("host", "")}
    except Exception as e:
        return {"ok": False, "configured": True, "rtt_ms": int((time.time() - t0) * 1000), "error": str(e)[:160]}


def _load_bridge_token() -> str:
    env_tok = os.environ.get("ANTIGRAVITY_BRIDGE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if agy_bridge.TOKEN_FILE.exists():
        t = agy_bridge.TOKEN_FILE.read_text(encoding="utf-8").strip()
        if t:
            return t
    op_ref = str(agy_bridge.load_bridge_config().get("mcp_token_op_ref") or "").strip()
    if op_ref:
        val = agy_bridge._op_read_cached(op_ref, timeout=8)
        if val:
            return val
    return ""


def _public_config_summary() -> Dict[str, Any]:
    cfg = agy_bridge.load_bridge_config()
    mesh_peers = list((agy_bridge._mesh_peers().get("peers") or {}).keys())
    peers = cfg.get("peers") or mesh_peers or [agy_bridge.self_host()]
    return {
        "primary_funnel_url": str(cfg.get("primary_funnel_url") or "").rstrip("/"),
        "fallback_funnel_url": str(cfg.get("fallback_funnel_url") or "").rstrip("/"),
        "secondary_custom_url": str(cfg.get("secondary_custom_url") or "").rstrip("/"),
        "primary_node": str(cfg.get("primary_node") or agy_bridge.self_host()),
        "grok_cli_node": str(cfg.get("grok_cli_node") or ""),
        "peers": peers,
        "grok_bots": cfg.get("grok_bots") or [],
        "mcp_token_op_ref": str(cfg.get("mcp_token_op_ref") or ""),
        "webhook_op_ref": str(cfg.get("webhook_op_ref") or ""),
    }


def _cached_health_probes(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    if not force and _PROBE_CACHE["data"] is not None and (now - _PROBE_CACHE["ts"]) < _PROBE_TTL_SEC:
        return _PROBE_CACHE["data"]
    pub = _public_config_summary()
    funnel_url = f"{pub['primary_funnel_url']}/health" if pub["primary_funnel_url"] else ""
    fallback_url = f"{pub['fallback_funnel_url']}/health" if pub["fallback_funnel_url"] else ""
    cf_url = f"{pub['secondary_custom_url']}/health" if pub["secondary_custom_url"] else ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_local = pool.submit(_probe_url, "http://127.0.0.1:18791/health", 1.5)
        f_funnel = pool.submit(_probe_url, funnel_url, 3.0)
        f_fallback = pool.submit(_probe_url, fallback_url, 3.0)
        f_cf = pool.submit(_probe_url, cf_url, 3.0)
        data = {
            "local_mcp": f_local.result(),
            "funnel": f_funnel.result(),
            "fallback_funnel": f_fallback.result(),
            "cloudflare": f_cf.result(),
            "grok_bots": pub["grok_bots"],
        }
    _PROBE_CACHE["ts"] = now
    _PROBE_CACHE["data"] = data
    return data


def _fetch_remote_primary_snapshot(primary_base: str, event_limit: int, job_limit: int) -> Optional[Dict[str, Any]]:
    """When Monitor is opened on a secondary peer, fetch live snapshot from the primary antigravity-mcp node."""
    if not primary_base:
        return None
    tok = _load_bridge_token()
    if not tok:
        return None
    url = f"{primary_base.rstrip('/')}/v1/snapshot?event_limit={int(event_limit)}&job_limit={int(job_limit)}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {tok}",
            "Accept": "application/json",
            "User-Agent": f"grokbot-bridge/{SERVER_VERSION}",
        },
    )
    try:
        with agy_bridge.open_no_redirect(req, 5) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def build_monitor_snapshot(event_limit: int = 80, job_limit: int = 40, force_probes: bool = False) -> Dict[str, Any]:
    pub = _public_config_summary()
    health = _cached_health_probes(force=force_probes)
    local_data = agy_bridge.collect_local_monitor_data(event_limit=event_limit, job_limit=job_limit)
    source_host = agy_bridge.self_host()
    primary_node = pub["primary_node"]

    # If local antigravity-mcp :18791 is not hosted on this machine, pull live snapshot from primary node
    if not (health.get("local_mcp") or {}).get("ok") and source_host != primary_node and pub["primary_funnel_url"]:
        remote = _fetch_remote_primary_snapshot(pub["primary_funnel_url"], event_limit, job_limit)
        if remote and remote.get("ok"):
            merged_events = list(remote.get("events") or []) + list(local_data.get("events") or [])
            merged_events.sort(key=lambda x: str(x.get("ts") or ""), reverse=True)
            remote["events"] = merged_events[:event_limit]
            remote["source_host"] = f"{primary_node} + {source_host}"
            remote["health"] = health
            remote["config"] = pub
            return remote

    local_data["source_host"] = source_host
    local_data["health"] = health
    local_data["config"] = pub
    return local_data


def _find_darwin_peer() -> str:
    """Return a configured macOS Peer Mesh node (for macOS-Keychain-only tools like grokbotagent-cli)."""
    peers_doc = agy_bridge._mesh_peers()
    self_name = agy_bridge.self_host()
    peers = peers_doc.get("peers") or {}
    cfg_node = str(agy_bridge.load_bridge_config().get("grok_cli_node") or "").strip()
    if cfg_node and cfg_node != self_name:
        pcfg = peers.get(cfg_node) or {}
        if str(pcfg.get("os") or "").lower() in ("darwin", "macos"):
            return cfg_node
    for pname, pcfg in peers.items():
        if pname == self_name or not isinstance(pcfg, dict):
            continue
        if str(pcfg.get("os") or "").lower() in ("darwin", "macos"):
            return pname
    return ""


def _is_grokbot_macos_auth_err(stdout: str, stderr: str) -> bool:
    combined = f"{stdout}\n{stderr}".lower()
    return ("needs macos" in combined) or ("macos keychain" in combined)


def _is_grok_unauth_err(stdout: str, stderr: str) -> bool:
    combined = f"{stdout}\n{stderr}".lower()
    return any(
        tok in combined
        for tok in ("not signed in", "approve in your browser", "login required", "grok login", "unauthenticated")
    )


def _run_remote_cli(remote_peer: str, cmd_list: List[str], timeout: int) -> Dict[str, Any]:
    shell_cmd = "PATH=\"$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:$PATH\" " + " ".join(shlex.quote(c) for c in cmd_list)
    res = agy_bridge.mesh_post(remote_peer, "/v1/exec", {"command": shell_cmd, "timeout": min(max(timeout, 15), 290)}, timeout=min(timeout + 20, 300), client="grokbot-mcp")
    return {
        "ok": bool(res.get("ok")) and int(res.get("returncode", 1)) == 0,
        "node": remote_peer,
        "returncode": res.get("returncode"),
        "stdout": agy_bridge.redact(str(res.get("stdout") or "").strip())[:16000],
        "stderr": agy_bridge.redact(str(res.get("stderr") or "").strip())[:4000],
        "error": res.get("error", ""),
    }


def _run_grok_cli(cmd_list: List[str], timeout: int = 180, node: str = "") -> Dict[str, Any]:
    """Run grok/grokbot CLI locally first, with smart Peer Mesh fallback for Linux/unauthenticated hosts."""
    import platform as _plat

    env = agy_bridge.enriched_env()
    target = (node or "").strip()
    self_name = agy_bridge.self_host()
    bin_name = cmd_list[0]
    local_bin = agy_bridge.find_bin(bin_name, env)
    want_local = (not target) or target in ("local", "self", self_name)

    if want_local and local_bin:
        try:
            full_cmd = [local_bin] + cmd_list[1:]
            p = subprocess.run(
                full_cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **agy_bridge.no_window_kwargs(),
            )
            local_res: Dict[str, Any] = {
                "ok": p.returncode == 0,
                "node": self_name,
                "returncode": p.returncode,
                "stdout": agy_bridge.redact(p.stdout.strip())[:16000],
                "stderr": agy_bridge.redact(p.stderr.strip())[:4000],
            }
            if local_res["ok"] or target in ("local", "self", self_name):
                return local_res

            # Automatic failover when upstream grokbotagent-cli requires macOS Keychain on Linux/Windows
            if bin_name == "grokbot" and _plat.system() != "Darwin" and _is_grokbot_macos_auth_err(local_res["stdout"], local_res["stderr"]):
                darwin_peer = _find_darwin_peer()
                if darwin_peer:
                    remote_res = _run_remote_cli(darwin_peer, cmd_list, timeout)
                    if remote_res.get("ok"):
                        return remote_res
                    local_res["fallback_attempted"] = darwin_peer
                    local_res["fallback_error"] = remote_res.get("error") or remote_res.get("stderr") or "unreachable"
                local_res["hint"] = (
                    "Upstream grokbotagent-cli currently requires macOS Keychain for auth. "
                    "Use grokbot_send_webhook or grokbot_open_chat natively on Linux, or run while a macOS peer is online."
                )
                return local_res

            # Automatic failover for `grok` if local CLI isn't signed in yet but a remote grok_cli_node is configured
            if bin_name == "grok" and _is_grok_unauth_err(local_res["stdout"], local_res["stderr"]):
                cfg_peer = str(agy_bridge.load_bridge_config().get("grok_cli_node") or "").strip()
                if cfg_peer and cfg_peer != self_name:
                    remote_res = _run_remote_cli(cfg_peer, cmd_list, timeout)
                    if remote_res.get("ok"):
                        return remote_res
                    local_res["fallback_attempted"] = cfg_peer
                    local_res["fallback_error"] = remote_res.get("error") or remote_res.get("stderr") or "unreachable"
            return local_res
        except Exception as e:
            return {"ok": False, "node": self_name, "error": str(e)}

    remote_peer = target or (
        _find_darwin_peer() if (bin_name == "grokbot" and _plat.system() != "Darwin") else ""
    ) or str(agy_bridge.load_bridge_config().get("grok_cli_node") or "").strip()
    if not remote_peer:
        return {
            "ok": False,
            "error": f"'{bin_name}' not found locally and no 'grok_cli_node' configured in ~/.config/antigravity-bridge/config.json.",
        }
    return _run_remote_cli(remote_peer, cmd_list, timeout)


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name in ("open_grokbot_bridge", "bridge_monitor_snapshot"):
        ev_lim = int(args.get("event_limit") or 80)
        job_lim = int(args.get("job_limit") or 40)
        force = bool(args.get("force_probes", name == "open_grokbot_bridge"))
        snap = build_monitor_snapshot(event_limit=ev_lim, job_limit=job_lim, force_probes=force)
        active_n = len(snap.get("active_jobs") or [])
        recent_n = len(snap.get("recent_jobs") or [])
        ev_n = len(snap.get("events") or [])
        h = snap.get("health") or {}
        funnel_ok = h.get("funnel", {}).get("ok", False)
        local_ok = h.get("local_mcp", {}).get("ok", False)
        summary_text = (
            f"Grok Bot Bridge Monitor opened ({snap.get('source_host')}). "
            f"Active jobs: {active_n}, Recent jobs: {recent_n}, Logged events: {ev_n}. "
            f"Local MCP: {'OK' if local_ok else 'REMOTE'}, Primary Funnel: {'OK' if funnel_ok else 'UNCONFIGURED/DOWN'}."
        )
        return {
            "content": [{"type": "text", "text": summary_text}],
            "structuredContent": snap,
        }

    if name == "grokbot_status":
        env = agy_bridge.enriched_env()
        wh_cfg = agy_bridge.load_webhooks_config()
        health = _cached_health_probes(force=True)
        mesh_local = agy_bridge.mesh_get("local", "/healthz", timeout=4)
        pub = _public_config_summary()
        cli_node = pub["grok_cli_node"]
        remote_bins: List[str] = []
        if cli_node:
            probe = _run_grok_cli(["sh", "-c", "command -v grokbot || true; command -v grok || true; command -v gemini-api || true"], timeout=15, node=cli_node)
            remote_bins = [line for line in probe.get("stdout", "").splitlines() if line.strip()]
        res = {
            "ok": True,
            "host": agy_bridge.self_host(),
            "bridge_version": SERVER_VERSION,
            "local_bins": {
                "agy": agy_bridge.find_bin("agy", env),
                "gemini_api": agy_bridge.find_bin("gemini-api", env),
                "grokbot": agy_bridge.find_bin("grokbot", env),
                "grok": agy_bridge.find_bin("grok", env),
            },
            "ingress_primary_funnel": health["funnel"],
            "ingress_fallback_funnel": health.get("fallback_funnel", {"ok": False, "configured": False}),
            "ingress_secondary_custom": health["cloudflare"],
            "antigravity_mcp_http_18791": health["local_mcp"],
            "peer_mesh_local": mesh_local,
            "remote_control_instance": agy_bridge.remote_control_instance_name("local"),
            "webhook_default": wh_cfg.get("default"),
            "webhook_routines": {k: {"url": v.get("url"), "has_secret": bool(v.get("has_local_secret") or v.get("secret_op_ref"))} for k, v in (wh_cfg.get("routines") or {}).items()},
            "grok_cli_node": cli_node,
            "remote_cli_bins": remote_bins,
            "recent_jobs_count": len(agy_bridge.jobs_list(limit=50)),
        }
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "grokbot_send_webhook":
        res = agy_bridge.send_grokbot_webhook(
            routine=str(args.get("routine") or ""),
            event_type=str(args.get("event_type") or "antigravity.handoff"),
            title=str(args.get("title") or ""),
            summary=str(args.get("summary") or ""),
            payload=args.get("payload") if isinstance(args.get("payload"), dict) else {},
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "grokbot_configure_webhook":
        res = agy_bridge.save_webhook_routine(
            name=str(args.get("name") or "inbox"),
            url=str(args.get("url") or ""),
            secret=str(args.get("secret") or ""),
            op_ref=str(args.get("op_ref") or ""),
            bearer_token=str(args.get("bearer_token") or ""),
            set_default=bool(args.get("set_default", False)),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "grokbot_open_chat":
        res = agy_bridge.open_grokbot_chat(
            text=str(args.get("text") or ""),
            bot_id=str(args.get("bot_id") or ""),
            node=str(args.get("node") or ""),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "grokbot_cli":
        sub = str(args.get("subcommand") or "").strip()
        if sub not in ALLOWED_GROKBOT_SUBCMDS:
            res = {"ok": False, "error": f"Disallowed subcommand: {sub}"}
            return {"content": [{"type": "text", "text": json.dumps(res)}], "isError": True}
        cmd = ["grokbot", sub]
        agent = str(args.get("agent") or "").strip()
        jid = str(args.get("job_id") or "").strip()
        parg = str(args.get("prompt_or_arg") or "").strip()
        timeout = int(args.get("timeout") or 180)
        if sub in ("ask", "send"):
            if agent:
                cmd.extend(["--agent", agent])
            if sub == "ask" and args.get("now"):
                cmd.append("--now")
            if parg:
                cmd.append(parg)
            if sub == "ask":
                cmd.extend(["--timeout", str(min(max(timeout - 10, 30), 270))])
        elif sub == "wait":
            target_id = jid or parg
            if not target_id:
                res = {"ok": False, "error": "job_id is required for wait"}
                return {"content": [{"type": "text", "text": json.dumps(res)}], "isError": True}
            cmd.extend([target_id, "--timeout", str(min(max(timeout - 10, 30), 270))])
        elif sub == "reply":
            if not jid or not parg:
                res = {"ok": False, "error": "job_id and prompt_or_arg are required for reply"}
                return {"content": [{"type": "text", "text": json.dumps(res)}], "isError": True}
            cmd.extend([jid, parg])
        elif sub == "tail":
            if agent:
                cmd.extend(["--agent", agent])
            cmd.extend(["-n", parg if parg.isdigit() else "15"])
        elif sub == "search":
            if not parg:
                res = {"ok": False, "error": "prompt_or_arg (search query) is required for search"}
                return {"content": [{"type": "text", "text": json.dumps(res)}], "isError": True}
            if agent:
                cmd.extend(["--agent", agent])
            cmd.append(parg)
        elif sub in ("routines-list", "skills-list"):
            cmd.append(agent or parg or "Grok")
        t0 = time.time()
        res = _run_grok_cli(cmd, timeout=timeout)
        agy_bridge.log_bridge_event(
            "antigravity->grokbot",
            "grokbot-cli",
            f"grokbot {sub}" + (f" ({agent})" if agent else ""),
            "ok" if res.get("ok") else "error",
            duration_ms=int((time.time() - t0) * 1000),
            actor=agy_bridge.self_host(),
            summary=parg or jid or sub,
            detail={"stdout": str(res.get("stdout") or "")[:1000], "stderr": str(res.get("stderr") or "")[:500]},
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "grok_cli_ask":
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "prompt is required"})}], "isError": True}
        timeout = int(args.get("timeout") or 120)
        node = str(args.get("node") or "")
        t0 = time.time()
        res = _run_grok_cli(["grok", "-p", prompt], timeout=timeout, node=node)
        agy_bridge.log_bridge_event(
            "antigravity->grokbot",
            "grok-cli",
            "grok -p",
            "ok" if res.get("ok") else "error",
            duration_ms=int((time.time() - t0) * 1000),
            actor=agy_bridge.self_host(),
            summary=prompt[:180],
            detail={"node": res.get("node")},
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "bridge_jobs":
        act = str(args.get("action") or "list")
        if act == "list":
            res: Dict[str, Any] = {"ok": True, "jobs": agy_bridge.jobs_list(limit=int(args.get("limit") or 20))}
        elif act == "status":
            jid = str(args.get("job_id") or "")
            row = agy_bridge.job_get(jid)
            row = agy_bridge._reap_if_dead(row) if row else None
            res = {"ok": bool(row), "job": row} if row else {"ok": False, "error": f"Job not found: {jid}"}
        elif act == "cancel":
            jid = str(args.get("job_id") or "")
            res = agy_bridge.job_cancel(jid)
            agy_bridge.log_bridge_event("antigravity->grokbot", "bridge-monitor", "job_cancel", "ok" if res.get("ok") else "error", actor=agy_bridge.self_host(), summary=f"Cancelled {jid}", detail=res)
        else:
            res = {"ok": False, "error": f"Unknown action: {act}"}
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "x_research_search":
        res = x_research.search_items(
            query=str(args.get("query") or ""),
            emoji=str(args.get("emoji") or ""),
            stream=str(args.get("stream") or "all"),
            author=str(args.get("author") or ""),
            domain=str(args.get("domain") or ""),
            tag=str(args.get("tag") or ""),
            bookmark_folder=str(args.get("bookmark_folder") or ""),
            action_status=str(args.get("action_status") or "all"),
            min_signal=int(args.get("min_signal") or 0),
            has_note=bool(args.get("has_note", False)),
            since_date=str(args.get("since_date") or ""),
            until_date=str(args.get("until_date") or ""),
            sort=str(args.get("sort") or "relevance"),
            limit=int(args.get("limit") or 25),
            offset=int(args.get("offset") or 0),
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "x_research_get":
        res = x_research.get_item(str(args.get("tweet_id") or ""))
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "x_research_stats":
        res = x_research.get_stats()
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "x_research_triage":
        cm_raw = args.get("cortex_memory_id")
        res = x_research.triage_items(
            tweet_ids=args.get("tweet_ids") if isinstance(args.get("tweet_ids"), list) else [],
            action_status=args.get("action_status"),
            action_priority=args.get("action_priority"),
            action_notes=args.get("action_notes"),
            linked_project=args.get("linked_project"),
            add_tags=args.get("add_tags") if isinstance(args.get("add_tags"), list) else None,
            life_os_slug=args.get("life_os_slug"),
            cortex_memory_id=int(cm_raw) if cm_raw not in (None, "") else None,
        )
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    if name == "x_research_sync":
        act = str(args.get("action") or "state").strip().lower()
        if act == "state":
            res = x_research.get_sync_state()
        elif act == "hydrate":
            res = x_research.hydrate_pending(limit=int(args.get("limit") or 200))
        elif act == "export":
            res = x_research.export_vault()
        elif act == "trigger_grokbot":
            agent = str(args.get("agent") or "Grok").strip()
            sync_prompt = (
                "Run an incremental X Research Vault sync now: "
                "1) Call x_research_sync_state on Antigravity MCP to get owner_user_id, posts since_id, recent_like_ids, recent_bookmark_ids, and fallback_needed_ids. "
                "2) Fetch new posts/quotes/replies since since_id via x.get_users_posts(exclude='retweets'), new bookmarks via user-X.get_users_bookmarks (stopping at recent_bookmark_ids), "
                "and new likes via user-X.get_users_liked_posts (stopping at recent_like_ids). "
                "3) Push new IDs (plus inline metadata for any protected/fallback_needed_ids) into x_research_ingest with hydrate='auto'. "
                "4) Return a brief count summary."
            )
            res = _run_grok_cli(["grokbot", "ask", "--agent", agent, "--now", sync_prompt, "--timeout", "180"], timeout=195)
        else:
            res = {"ok": False, "error": f"Unknown x_research_sync action: {act}"}
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "isError": res.get("ok") is False}

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def main() -> int:
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        if raw.lower().startswith(b"content-length:"):
            use_cl = True
            length = int(raw.split(b":", 1)[1].strip())
            while True:
                sep = sys.stdin.buffer.readline()
                if sep in (b"\r\n", b"\n", b""):
                    break
            raw = sys.stdin.buffer.read(length)
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: the message is not valid JSON"}}, use_cl)
            continue
        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected a JSON object"}}, use_cl)
            continue

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if req_id is None:
            continue

        try:
            if method == "initialize":
                proto = str(params.get("protocolVersion") or "2025-03-26")
                if proto not in SUPPORTED_PROTOCOLS:
                    proto = "2025-03-26"
                result: Any = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": "Bidirectional Grok Bot <-> Antigravity Sovereign Bridge & Live Monitor MCP App.",
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                try:
                    result = handle_tool(str(params.get("name") or ""), params.get("arguments") or {})
                except Exception as exc:
                    result = {
                        "isError": True,
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": agy_bridge.redact(str(exc))})}],
                    }
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Grok Bot Bridge Monitor",
                            "description": "Real-time bidirectional monitor of Grok Bot <-> Antigravity MCP calls, async Deep Research jobs, webhook pushes, and Grok Bot messaging.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": _load_ui_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": agy_bridge.redact(str(exc))}}, use_cl)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
