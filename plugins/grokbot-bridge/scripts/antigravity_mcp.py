#!/usr/bin/env python3
"""
Antigravity Sovereign MCP Server for Grok Bot (`antigravity-mcp` v1.0.0).

Pure Python 3.9+ stdlib, dual-transport:
  1. --stdio : Local MCP server for Grok Bot Desktop, Claude/Codex/Cursor, `grok mcp add`
  2. --http  : Authenticated Remote Streamable HTTP (`POST/GET/DELETE /mcp`) + legacy SSE (`GET /sse`, `POST /messages`)
               bound strictly to 127.0.0.1:18791 (exposed remotely via Tailscale Funnel or an authenticated proxy).

Security:
  - Constant-time Bearer token auth (`Authorization: Bearer <token>` or `X-API-Key: <token>`) required on ALL MCP endpoints.
  - Zero arbitrary raw shell execution tools — strictly typed Antigravity agent, skill, Deep Research, Cortex, Life OS, and job tools.
  - All outputs pass through secret redaction.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
import queue
import secrets
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_bridge  # noqa: E402
import x_research  # noqa: E402

SERVER_NAME = "antigravity-mcp"
SERVER_VERSION = "2.4.0"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

CLAUDE_TOOLSET_ALLOWLIST = frozenset({
    "agy_ask",
    "agy_run_skill",
    "agy_deep_research",
    "agy_job_status",
    "agy_jobs_list",
    "agy_job_cancel",
    "agy_list_capabilities",
})
AGENT_DELEGATION_TOOLS = frozenset({"agy_ask", "agy_run_skill", "agy_deep_research"})
ACTIVE_TOOLSET = "all"

ALLOWED_CORE_LIFE_TOOLS = {
    "life_briefing",
    "life_search",
    "life_action_upsert",
    "life_action_complete",
    "life_obligation_upsert",
    "life_log_run",
}
ALLOWED_EXTRA_LIFE_TOOLS = {
    "life_action_list",
    "life_correspondence_triage",
    "life_sync_local",
    "life_sync_peers",
    "life_agent_status",
    "life_agent_run",
    "life_agent_cancel",
    "life_agent_dismiss",
    "life_cleaner_scan",
    "life_finance_summary",
    "life_finance_transactions",
    "life_finance_portfolio",
    "life_finance_sync",
    "life_finance_manage",
    "privacy_dashboard_summary",
    "ccpa_list_cases",
    "ccpa_upsert_case",
    "ccpa_action_queue",
    "privacy_case_history",
    "broker_registry_query",
    "broker_registry_update",
    "account_list",
    "account_upsert",
    "account_select_for_deletion",
    "account_update_security",
    "spam_list_senders",
    "spam_upsert_sender",
    "data_sharing_audit",
    "data_sharing_upsert",
    "osint_record_finding",
    "osint_weekly_diff",
    "debt_case_list",
    "debt_case_upsert",
}
ALLOWED_LIFE_TOOLS = ALLOWED_CORE_LIFE_TOOLS | ALLOWED_EXTRA_LIFE_TOOLS

ALLOWED_HOMELAB_TOOLS = {
    "homelab_status",
    "netops_flows_detail",
    "netops_security_audit",
    "netops_threat_hunt",
    "netops_packet_capture",
    "netops_adguard_control",
    "netops_zima_tune",
    "netops_slate_tune",
    "netops_nano_control",
    "smarthome_status",
    "smarthome_light_control",
    "smarthome_plug_control",
    "smarthome_entity_config",
    "peer_list",
    "peer_status",
    "peer_activity",
    "peer_cancel_job",
    "peer_handoff",
    "peer_displays",
    "peer_mobile_probe",
    "peer_mobile_action",
    "ts_devices_list",
    "ts_device_get",
    "ts_device_update",
    "ts_dns_get",
    "ts_dns_update",
    "ts_acl_get",
    "ts_tailnet_settings",
    "ts_local_status",
    "ts_local_control",
}

ALLOWED_EXTRA_CORTEX_TOOLS = {
    "cortex_recall",
    "kg_query_entity",
    "kg_upsert_relation",
    "intent_manage",
    "artifact_read",
    "artifact_upsert",
    "transcript_search",
    "routine_list",
    "routine_get",
    "routine_save",
    "cortex_sync",
}

FORBIDDEN_REMOTE_TOOLS = {
    # Life OS secret provisioning, irreversible bulk inbox delete, UI-only, or loop triggers
    "open_life_hub",
    "open_privacy_hub",
    "life_app_dashboard_data",
    "life_finance_configure",
    "life_finance_link_start",
    "sync_1password_audit",
    "life_cleaner_execute",
    "life_cleaner_config",
    "life_cleaner_undo",
    "life_cleaner_record_external",
    "life_agent_batch",
    "life_grok_dispatch",
    # Homelab raw shell/file exfil, destructive tailnet mutations, UI-only
    "open_homelab_hub",
    "open_mesh_monitor",
    "netops_snapshot",
    "mesh_snapshot",
    "smarthome_snapshot",
    "homelab_config",
    "peer_exec",
    "peer_read_file",
    "peer_write_file",
    "peer_sync_plugin",
    "peer_ask",
    "ts_acl_validate_or_set",
    "ts_device_delete",
    "ts_keys_manage",
    "ts_api_raw",
    # Cortex SOUL/USER file mutations & UI-only
    "open_cortex_hub",
    "profile_doc",
    "routine_promote_to_skill",
    "cortex_dream",
}
FORBIDDEN_LIFE_TOOL_PREFIXES = (
    "life_plaid",
    "life_app_",
)

SSE_SESSIONS_LOCK = threading.Lock()
SSE_SESSIONS: Dict[str, queue.Queue] = {}
STREAM_SESSIONS_LOCK = threading.Lock()
STREAM_SESSIONS: Dict[str, float] = {}


def ensure_token() -> str:
    env_tok = os.environ.get("ANTIGRAVITY_BRIDGE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    agy_bridge.BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    if agy_bridge.TOKEN_FILE.exists():
        tok = agy_bridge.TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(tok) >= 24:
            return tok
    tok = "agy_mcp_" + secrets.token_urlsafe(32)
    Path(agy_bridge.private_file(agy_bridge.TOKEN_FILE)).write_text(tok + "\n", encoding="utf-8")
    return tok


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "agy_ask",
        "description": (
            "Run a query or task on the user's local Antigravity agent (`agy`) with full access to installed custom plugins, "
            "custom skills, Cortex, Life OS, Peer Mesh, and local tools. Supports multi-turn conversation_id, "
            "peer node selection, model/effort overrides, and async background mode for long tasks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Prompt or task for Antigravity."},
                "node": {"type": "string", "description": "Target machine peer name or 'local' (default)."},
                "model": {"type": "string", "description": "Optional model override (e.g. 'gemini-4-neon-xhigh', 'gemini-4-carbon-high', 'claude-opus-5-5-high')."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"], "description": "Optional reasoning effort."},
                "conversation_id": {"type": "string", "description": "Optional Antigravity conversation ID to continue a prior thread."},
                "cwd": {"type": "string", "description": "Optional working directory path on target machine."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 240, max 580 sync; use is_async=true for longer tasks)."},
                "is_async": {"type": "boolean", "description": "If true, launch detached in background and return job_id immediately (recommended for >2 min tasks)."},
                "notify_routine": {"type": "string", "description": "Optional Grok Bot webhook routine name to push results to when done (e.g. 'inbox')."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "agy_run_skill",
        "description": (
            "Invoke a specific installed Antigravity custom skill by name (e.g. 'council', 'life-os', "
            "'privacy-sweep', 'routine'). Call agy_list_capabilities to discover all installed skills."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill_name": {"type": "string", "description": "Exact skill name (without leading slash)."},
                "prompt": {"type": "string", "description": "Task or question for the skill."},
                "node": {"type": "string", "description": "Optional target node name (default 'local')."},
                "model": {"type": "string", "description": "Optional model override."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "conversation_id": {"type": "string", "description": "Optional conversation ID to resume."},
                "is_async": {"type": "boolean", "description": "Run detached in background and return job_id immediately (default false)."},
                "notify_routine": {"type": "string", "description": "Optional Grok Bot webhook routine to ping when done."},
            },
            "required": ["skill_name", "prompt"],
        },
    },
    {
        "name": "agy_deep_research",
        "description": (
            "Launch an exhaustive, 100% subscription-only Deep Research investigation using Antigravity's "
            "multi-agent adversarial /deep-research pipeline ('antigravity'). Paid external research APIs "
            "(gemini-api / tavily) are strictly disabled. Runs asynchronously by default, pre-registers in "
            "~/.config/deep-research/ledger.db, saves a Markdown report, indexes it in Cortex, and pushes a "
            "completion webhook back to Grok Bot if configured."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Research question, due diligence scope, or technical topic."},
                "engine": {"type": "string", "enum": ["antigravity"], "description": "Deep research engine (subscription-only 'antigravity')."},
                "node": {"type": "string", "description": "Optional target node name (default 'local')."},
                "model": {"type": "string", "description": "Antigravity model (default 'gemini-4-neon-xhigh')."},
                "is_async": {"type": "boolean", "description": "Run detached in background (default true; strongly recommended)."},
                "notify_routine": {"type": "string", "description": "Grok Bot webhook routine to push summary to on completion (default 'inbox')."},
            },
            "required": ["topic"],
        },
    },
    {
        "name": "agy_open_conversation",
        "description": (
            "Open an interactive Antigravity conversation for the user to view or take over. "
            "mode='remote' seeds/resumes a conversation on the always-on Remote Control daemon (accessible at https://antigravity.google.com); "
            "mode='terminal' opens a live Windows Terminal / macOS Terminal tab running `agy --remote-control`; "
            "mode='app' opens an `antigravity://` desktop app link."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Optional initial prompt to start the conversation with."},
                "conversation_id": {"type": "string", "description": "Optional existing conversation ID to resume."},
                "mode": {"type": "string", "enum": ["remote", "terminal", "app"], "description": "How to open the conversation (default 'remote')."},
                "node": {"type": "string", "description": "Optional target node name (default 'local')."},
                "cwd": {"type": "string", "description": "Optional working directory."},
                "model": {"type": "string", "description": "Optional model override."},
                "plugin_name": {"type": "string", "description": "Optional plugin name when mode='app'."},
            },
        },
    },
    {
        "name": "agy_job_status",
        "description": "Check the status, response, Markdown report path, and Antigravity Remote Control details of an async agy-bridge / Deep Research job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID returned by agy_ask / agy_run_skill / agy_deep_research."},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "agy_jobs_list",
        "description": "List recent and active Antigravity bridge / Deep Research jobs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max jobs to return (default 15)."},
                "status": {"type": "string", "description": "Optional status filter: queued | running | completed | failed | cancelled."},
            },
        },
    },
    {
        "name": "agy_job_cancel",
        "description": "Cancel a running or queued async Antigravity bridge job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID to cancel."},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "agy_list_capabilities",
        "description": "Search and list all installed Antigravity custom plugins, custom skills, and MCP servers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional filter keyword (omit to list all)."},
            },
        },
    },
    {
        "name": "agy_multimodal",
        "description": (
            "Run your subscription Antigravity multimodal model (default gemini-4-neon-xhigh) on ephemeral "
            "base64-encoded image or audio attachments with optional strict JSON Schema output inside an isolated sandbox."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Analysis or transcription prompt."},
                "media": {
                    "type": "array",
                    "description": "Up to 4 ephemeral image/audio objects: [{b64, mime}].",
                    "items": {
                        "type": "object",
                        "properties": {
                            "b64": {"type": "string"},
                            "mime": {"type": "string"},
                        },
                        "required": ["b64", "mime"],
                    },
                },
                "model": {"type": "string", "description": "Antigravity model ID (default 'gemini-4-neon-xhigh')."},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "json_schema": {"type": "object", "description": "Optional JSON Schema enforcing structured output."},
                "allow_web_search": {
                    "type": "boolean",
                    "description": "Allow live search_web lookups inside the sandbox (default false; never grants shell or local file access).",
                },
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 180, max 300)."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "cortex_search",
        "description": "Fast direct Hybrid RRF (FTS5 BM25 + Semantic Sketch + 2-Hop KG PPR) search across shared persistent Cortex 2.0 Memory (cortex.db).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords or natural-language query (omit for top pinned/important memories)."},
                "category": {"type": "string", "description": "Optional category filter (fact, decision, preference, project, lesson)."},
                "tier": {"type": "string", "enum": ["core", "project", "working", "episodic"], "description": "Optional memory_tier filter."},
                "include_superseded": {"type": "boolean", "description": "Include superseded historical memories (default false)."},
                "limit": {"type": "integer", "description": "Max results (default 12)."},
            },
        },
    },
    {
        "name": "cortex_store",
        "description": "Persist a durable fact, decision, or preference into shared Cortex 2.0 Memory (with automatic peer sync) so Antigravity and Grok Bot stay in sync.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Concise descriptive title."},
                "content": {"type": "string", "description": "Durable memory content."},
                "category": {"type": "string", "description": "Category: fact | decision | preference | project | lesson (default 'fact')."},
                "memory_tier": {"type": "string", "enum": ["core", "project", "working", "episodic"], "description": "Optional Cortex 2.0 memory tier."},
                "supersedes_id": {"type": "integer", "description": "Optional older memory ID that this entry replaces."},
                "valid_until": {"type": "string", "description": "Optional ISO expiry timestamp for working memories."},
                "workspace_hint": {"type": "string", "description": "Optional project/workspace affinity tag."},
                "tags": {"type": "string", "description": "Comma-separated tags (default 'grokbot')."},
                "importance": {"type": "integer", "description": "1-5 importance (default 3)."},
                "pinned": {"type": "boolean", "description": "Pin to top of session snapshots (default false)."},
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "cortex_artifacts_search",
        "description": "Search indexed Markdown reports, audits, blueprints, and Deep Research artifacts across synced peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords (omit to list most recent reports)."},
                "host": {"type": "string", "description": "Optional host filter."},
                "doc_type": {"type": "string", "description": "Optional document type filter."},
                "limit": {"type": "integer", "description": "Max artifacts (default 15)."},
            },
        },
    },
    {
        "name": "life_briefing",
        "description": (
            "Fetch a full live Life OS executive briefing from shared life_os.db: KPIs, P0/overdue & 14-day deadlines, "
            "open actions, Life Vault key dates, top 15 untriaged Gmail/Fastmail/Beeper signals, upcoming calendar, "
            "sync_state freshness, Privacy Command Center & debt rollups, standing intents, and Money Manager upcoming bills."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max open action items (default 20)."},
            },
        },
    },
    {
        "name": "life_search",
        "description": (
            "Full-text search across the entire shared Life OS ledger: open/closed action items, Life Vault cards, "
            "indexed Gmail/Fastmail/Beeper SMS correspondence, and Money Manager transactions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search text."},
                "limit": {"type": "integer", "description": "Max matches per category (default 15)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "life_action_upsert",
        "description": (
            "Create or update a Life OS action item / to-do in shared life_os.db (allowlisted Grok Bot write path). "
            "Requires a client-supplied idempotency_key so retries do not duplicate events. Triggers non-blocking background peer sync."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": {"type": "string", "description": "Required unique client key for idempotent retries (derives stable event_id)."},
                "slug": {"type": "string", "description": "Stable kebab-case key (auto-generated from title if omitted)."},
                "title": {"type": "string", "description": "Action item title (required for new items)."},
                "domain": {
                    "type": "string",
                    "enum": [
                        "unemployment", "benefits_id", "legal_debt", "finance_billing", "foia_records",
                        "privacy_security", "health_biometrics", "housing_auto", "work_projects",
                        "comms_people", "system_infra",
                    ],
                },
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                "status": {"type": "string", "enum": ["open", "in_progress", "waiting", "blocked", "snoozed", "done", "dismissed"]},
                "due_date": {"type": "string", "description": "ISO date YYYY-MM-DD or empty."},
                "amount_usd": {"type": "number"},
                "summary": {"type": "string"},
                "next_step": {"type": "string"},
                "owner": {"type": "string", "enum": ["mischa", "agent", "external"]},
                "tags": {"type": "string"},
                "source_refs": {"type": "array", "items": {"type": "object"}},
                "snooze_until": {"type": "string"},
                "event_note": {"type": "string", "description": "Audit note logged to action_events (prefixed with 'Grok Bot: ')."},
            },
            "required": ["idempotency_key"],
        },
    },
    {
        "name": "life_action_complete",
        "description": (
            "Update an existing Life OS action item's status (done, in_progress, waiting, blocked, snoozed, open, dismissed) "
            "and log an audited action_events note. Requires idempotency_key. Triggers non-blocking background peer sync."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Existing action item slug."},
                "idempotency_key": {"type": "string", "description": "Required unique client key for idempotent retries."},
                "status": {"type": "string", "enum": ["done", "open", "in_progress", "waiting", "blocked", "snoozed", "dismissed"], "description": "Target status (default 'done')."},
                "note": {"type": "string", "description": "Completion/audit note (prefixed with 'Grok Bot: ')."},
                "snooze_until": {"type": "string"},
            },
            "required": ["slug", "idempotency_key"],
        },
    },
    {
        "name": "life_obligation_upsert",
        "description": (
            "Create or update a Life Vault card (IDs, benefits, policies, FOIA/legal cases, key docs) in shared life_os.db "
            "and log an audit event to action_events. Requires idempotency_key. Triggers non-blocking background peer sync."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": {"type": "string", "description": "Required unique client key for idempotent retries."},
                "slug": {"type": "string"},
                "category": {"type": "string"},
                "name": {"type": "string"},
                "identifier": {"type": "string"},
                "status": {"type": "string"},
                "key_date": {"type": "string"},
                "portal_url": {"type": "string"},
                "drive_file_id": {"type": "string"},
                "contact_info": {"type": "string"},
                "details": {"type": "string"},
                "event_note": {"type": "string"},
            },
            "required": ["idempotency_key"],
        },
    },
    {
        "name": "life_log_run",
        "description": (
            "Insert a completed Grok Bot activity trace row into agent_runs (host='grok-bot', playbook='grok', execution_mode='chat') "
            "plus an idempotent action_events row. Requires idempotency_key (derives stable run_id/event_id). Triggers non-blocking background peer sync."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action_slug": {"type": "string", "description": "Target Life OS action item or Vault slug."},
                "note": {"type": "string", "description": "Activity summary / Markdown trace stored in result_md."},
                "idempotency_key": {"type": "string", "description": "Required unique client key for idempotent retries (derives stable run_id)."},
                "action_title": {"type": "string", "description": "Optional display title (auto-resolved from action_items/vault if omitted)."},
                "handoff_md": {"type": "string", "description": "Optional remaining steps for the user."},
                "status": {"type": "string", "enum": ["completed", "needs_input", "failed"], "description": "Run outcome (default 'completed')."},
                "conversation_id": {"type": "string"},
                "duration_ms": {"type": "integer"},
            },
            "required": ["action_slug", "note", "idempotency_key"],
        },
    },
    {
        "name": "x_research_sync_state",
        "description": (
            "Fetch current X Research Vault sync watermarks (`since_id`, `oldest_id`, `next_pagination_token`, `backfill_complete`), "
            "owner handle/user_id, `recent_like_ids` / `recent_bookmark_ids` (for incremental diff stops), `fallback_needed_ids`, and totals. "
            "Call this FIRST before every backfill or recurring live sync pass."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "x_research_ingest",
        "description": (
            "Ingest X (Twitter) posts, quote-posts, replies, likes, or bookmarks into the local SQLite FTS5 X Research Vault (`x_research.db`) "
            "and Obsidian/Cortex-Vault Markdown mirror. Accepts lightweight `tweet_ids` (recommended for large backfills — auto-hydrated free via FxTwitter "
            "with quoted posts & parent thread chains), compact normalized `items`, or raw X API v2 `raw_x_response` (`{data, includes, meta}`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "stream": {"type": "string", "enum": ["posts", "replies", "likes", "bookmarks"], "description": "Target stream (default 'posts'; replies inside 'posts' auto-classify into replies)."},
                "tweet_ids": {"type": "array", "items": {"type": "string"}, "description": "Lightweight list of tweet IDs or status URLs to ingest & hydrate."},
                "items": {"type": "array", "items": {"type": "object"}, "description": "Optional normalized item objects (id, text, author_handle, created_at, quoted_*, reply_to_*, bookmark_folder, urls)."},
                "raw_x_response": {"type": "object", "description": "Optional raw X API v2 response object `{data, includes, meta}`."},
                "owner_handle": {"type": "string", "description": "Optional owner X handle (without @) to persist in config."},
                "owner_user_id": {"type": "string", "description": "Optional owner numeric X user ID to persist in config."},
                "bookmark_folder": {"type": "string", "description": "Optional X Bookmark folder name for items in this batch."},
                "since_id": {"type": "string", "description": "Optional newest tweet ID watermark."},
                "oldest_id": {"type": "string", "description": "Optional oldest tweet ID watermark."},
                "next_pagination_token": {"type": "string", "description": "Optional X API next_token for resumable backfill (pass '' when finished)."},
                "backfill_complete": {"type": "boolean", "description": "Set true once full historical pagination for this stream finishes."},
                "hydrate": {"type": "string", "enum": ["auto", "sync", "background", "none"], "description": "Hydration mode (default 'auto': sync for <=20 stubs, detached background worker for large batches)."},
            },
            "required": ["stream"],
        },
    },
    {
        "name": "x_research_search",
        "description": (
            "Search the local X Research Vault across all posts, quote-posts, replies, bookmarks, and likes using SQLite FTS5 BM25 + "
            "exact emoji filtering (e.g. '👍', '👍👍', '😆'), stream, author (own/quoted/replied-to), domain, auto-tag, bookmark folder, "
            "action_status, signal_score, and date range."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Full-text keywords (emojis included here are auto-extracted as emoji filters)."},
                "emoji": {"type": "string", "description": "Exact emoji or repeat filter (e.g. '👍', '👍👍', '🔥', '😆')."},
                "stream": {"type": "string", "enum": ["all", "posts", "quotes", "replies", "likes", "bookmarks"], "description": "Stream filter (default 'all')."},
                "author": {"type": "string", "description": "Filter by author handle (matches own, quoted, or replied-to author)."},
                "domain": {"type": "string", "description": "Filter by linked domain (e.g. 'github.com', 'arxiv.org')."},
                "tag": {"type": "string", "description": "Filter by auto-tag or hashtag (e.g. 'ai-agents', 'webgpu', 'lean-formal')."},
                "bookmark_folder": {"type": "string", "description": "Filter by X Bookmark folder name."},
                "action_status": {"type": "string", "enum": ["all", "inbox", "triaged", "actioned", "archived", "dismissed"], "description": "Action status filter (default 'all')."},
                "min_signal": {"type": "integer", "description": "Minimum computed signal_score (0-100)."},
                "has_note": {"type": "boolean", "description": "Only return items where the owner wrote text beyond emojis."},
                "since_date": {"type": "string", "description": "ISO date lower bound (YYYY-MM-DD)."},
                "until_date": {"type": "string", "description": "ISO date upper bound (YYYY-MM-DD)."},
                "sort": {"type": "string", "enum": ["relevance", "newest", "oldest", "signal"], "description": "Sort order (default 'relevance')."},
                "limit": {"type": "integer", "description": "Max results (default 25, max 100)."},
                "offset": {"type": "integer", "description": "Pagination offset (default 0)."},
            },
        },
    },
    {
        "name": "x_research_get",
        "description": "Retrieve full hydrated record, quoted context, parent thread chain, and links for a single tweet ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tweet_id": {"type": "string", "description": "Tweet ID or status URL."},
            },
            "required": ["tweet_id"],
        },
    },
    {
        "name": "x_research_triage",
        "description": "Update action_status, action_priority, action_notes, linked_project, or tags on one or more X Research Vault items.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tweet_ids": {"type": "array", "items": {"type": "string"}, "description": "Tweet IDs to update."},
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
    },
    {
        "name": "x_research_stats",
        "description": "Return X Research Vault KPIs: totals by stream, hydration progress, top emojis, top technical tags, top domains, top quoted authors, bookmark folders, and sync freshness.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "x_research_hydrate",
        "description": "Hydrate pending unhydrated tweet stubs via free FxTwitter API (including quoted posts and parent reply chains) and refresh Obsidian/Cortex-Vault Markdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tweet_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional specific tweet IDs to hydrate."},
                "limit": {"type": "integer", "description": "Max pending items to hydrate in this call (default 100)."},
                "background": {"type": "boolean", "description": "If true, spawn detached background hydrator for all remaining stubs."},
            },
        },
    },
]


_TOOLS_CACHE: Optional[List[Dict[str, Any]]] = None
_TOOLS_LOCK = threading.Lock()


def get_all_tools() -> List[Dict[str, Any]]:
    """Return core bridge tools plus dynamically discovered allowlisted Life OS, Homelab Stack, and Cortex Hub tools."""
    global _TOOLS_CACHE
    if ACTIVE_TOOLSET == "claude":
        return [t for t in TOOLS if t.get("name") in CLAUDE_TOOLSET_ALLOWLIST]
    with _TOOLS_LOCK:
        if _TOOLS_CACHE is not None:
            return _TOOLS_CACHE
        merged: List[Dict[str, Any]] = list(TOOLS)
        seen = {t["name"] for t in merged}
        discovered = agy_bridge.discover_sibling_tool_schemas(
            life_names=ALLOWED_EXTRA_LIFE_TOOLS,
            homelab_names=ALLOWED_HOMELAB_TOOLS,
            cortex_names=ALLOWED_EXTRA_CORTEX_TOOLS,
        )
        for group in ("life", "homelab", "cortex"):
            for schema in discovered.get(group, []):
                tname = schema.get("name")
                if tname and tname not in seen and tname not in FORBIDDEN_REMOTE_TOOLS:
                    merged.append(schema)
                    seen.add(tname)
        _TOOLS_CACHE = merged
        return _TOOLS_CACHE


def _check_bridge_depth() -> Optional[str]:
    """Fail-closed 1-hop recursion guard symmetrical with claude-peer."""
    raw = os.environ.get("AGENT_BRIDGE_DEPTH", "")
    if not raw.strip():
        return None
    try:
        depth = int(raw.strip())
    except ValueError:
        return f"Forbidden: invalid AGENT_BRIDGE_DEPTH={raw!r}; refusing nested agent hop."
    if depth != 0:
        return (
            f"Forbidden: one-hop agent bridge limit reached (AGENT_BRIDGE_DEPTH={depth}). "
            "Return findings directly to the calling agent instead of nesting another hop."
        )
    return None


def _check_life_tool_allowlist(name: str, args: Dict[str, Any]) -> Optional[str]:
    low = (name or "").strip().lower()
    if ACTIVE_TOOLSET == "claude" and name not in CLAUDE_TOOLSET_ALLOWLIST:
        return (
            f"Forbidden: tool '{name}' is disabled in --toolset claude mode "
            "(only allowlisted Antigravity agent/research/job tools are exposed)."
        )
    if name in AGENT_DELEGATION_TOOLS:
        depth_err = _check_bridge_depth()
        if depth_err:
            return depth_err
    if low in FORBIDDEN_REMOTE_TOOLS or any(low.startswith(p) for p in FORBIDDEN_LIFE_TOOL_PREFIXES):
        return (
            f"Forbidden: tool '{name}' is blocked on remote MCP bridge "
            "(credential provisioning, raw shell/file exfil, irreversible bulk delete, and UI-only tools stay local)."
        )
    if low.startswith("life_") and low not in ALLOWED_LIFE_TOOLS:
        return (
            f"Forbidden: tool '{name}' is outside allowlisted Grok Bot Life OS scope."
        )
    scope_err = agy_bridge._assert_safe_life_scope(args)
    if scope_err:
        return scope_err
    return None


def call_tool(name: str, args: Dict[str, Any], *, request_id: str = "") -> Dict[str, Any]:
    req_id = (request_id or "").strip() or f"req-{uuid.uuid4().hex[:12]}"
    t0 = time.time()
    allow_err = _check_life_tool_allowlist(name, args if isinstance(args, dict) else {})
    if allow_err:
        res: Dict[str, Any] = {"ok": False, "rejected": True, "request_id": req_id, "error": allow_err}
        dur_ms = int((time.time() - t0) * 1000)
        agy_bridge.log_bridge_event(
            "grokbot->antigravity",
            "antigravity-mcp",
            name,
            "rejected",
            duration_ms=dur_ms,
            actor="grok-bot",
            summary=allow_err[:200],
            detail={"request_id": req_id, "error": allow_err},
        )
        return res

    res = _dispatch_tool(name, args if isinstance(args, dict) else {})
    if isinstance(res, dict) and "request_id" not in res:
        res["request_id"] = req_id
    dur_ms = int((time.time() - t0) * 1000)
    ok = not (isinstance(res, dict) and res.get("ok") is False)
    rejected = bool(isinstance(res, dict) and res.get("rejected"))
    summary = ""
    if isinstance(args, dict):
        summary = str(
            args.get("prompt")
            or args.get("topic")
            or args.get("query")
            or args.get("slug")
            or args.get("action_slug")
            or args.get("title")
            or args.get("name")
            or args.get("job_id")
            or args.get("skill_name")
            or ""
        )[:200]
    agy_bridge.log_bridge_event(
        "grokbot->antigravity",
        "antigravity-mcp",
        name,
        "rejected" if rejected else ("ok" if ok else "error"),
        duration_ms=dur_ms,
        actor="grok-bot",
        summary=summary,
        detail={
            "request_id": req_id,
            "args": args,
            "idempotency_key": args.get("idempotency_key", "") if isinstance(args, dict) else "",
            "event_id": res.get("event_id", "") if isinstance(res, dict) else "",
            "run_id": res.get("run_id", "") if isinstance(res, dict) else "",
            "job_id": res.get("job_id", "") if isinstance(res, dict) else "",
            "conversation_id": res.get("conversation_id", "") if isinstance(res, dict) else "",
            "error": res.get("error", "") if isinstance(res, dict) else "",
        },
    )
    return res


def _default_notify_routine(args: Dict[str, Any]) -> str:
    req_routine = str(args.get("notify_routine") if "notify_routine" in args else "inbox").strip()
    if not req_routine:
        return ""
    wh_cfg = agy_bridge.load_webhooks_config()
    return req_routine if req_routine in (wh_cfg.get("routines") or {}) else ""


def _dispatch_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "agy_ask":
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {"ok": False, "error": "prompt is required"}
        if args.get("is_async"):
            eff_routine = _default_notify_routine(args)
            jid = agy_bridge.job_create(
                "ask",
                prompt,
                node=str(args.get("node") or agy_bridge.self_host()),
                model=str(args.get("model") or ""),
                effort=agy_bridge.effective_effort(str(args.get("model") or ""), str(args.get("effort") or "")),
                conversation_id=str(args.get("conversation_id") or ""),
                webhook_routine=eff_routine,
                meta={"cwd": str(args.get("cwd") or ""), "timeout": int(args.get("timeout") or 1800)},
            )
            out = agy_bridge.spawn_async_job(jid)
            out["webhook_callback_configured"] = bool(eff_routine)
            return out
        res = agy_bridge.run_ask(
            prompt,
            node=str(args.get("node") or ""),
            model=str(args.get("model") or ""),
            effort=agy_bridge.effective_effort(str(args.get("model") or ""), str(args.get("effort") or "")),
            conversation_id=str(args.get("conversation_id") or ""),
            cwd=str(args.get("cwd") or ""),
            timeout=int(args.get("timeout") or 240),
        )
        nr = str(args.get("notify_routine") or "").strip()
        if nr:
            res["webhook_callback"] = agy_bridge.send_grokbot_webhook(
                routine=nr,
                event_type="antigravity.ask.completed",
                title=f"Antigravity: {prompt[:80]}",
                summary=str(res.get("response") or res.get("error") or "")[:3000],
                payload={"conversation_id": res.get("conversation_id", ""), "node": res.get("node", "")},
            )
        return res

    if name == "agy_run_skill":
        skill = str(args.get("skill_name") or "").strip()
        prompt = str(args.get("prompt") or "").strip()
        if not skill or not prompt:
            return {"ok": False, "error": "skill_name and prompt are required"}
        if skill.lower() in ("x-research", "x_research") and prompt.startswith("{"):
            try:
                cmd_obj = json.loads(prompt)
            except Exception:
                cmd_obj = None
            if isinstance(cmd_obj, dict) and str(cmd_obj.get("op") or "").strip():
                op = str(cmd_obj.pop("op")).strip().lower()
                op_map = {
                    "sync_state": "x_research_sync_state",
                    "state": "x_research_sync_state",
                    "ingest": "x_research_ingest",
                    "search": "x_research_search",
                    "get": "x_research_get",
                    "triage": "x_research_triage",
                    "stats": "x_research_stats",
                    "hydrate": "x_research_hydrate",
                }
                mapped = op_map.get(op)
                if not mapped:
                    return {"ok": False, "error": f"Unknown x-research op: {op}"}
                return _dispatch_tool(mapped, cmd_obj)
        if args.get("is_async"):
            eff_routine = _default_notify_routine(args)
            jid = agy_bridge.job_create(
                "skill",
                prompt,
                node=str(args.get("node") or agy_bridge.self_host()),
                skill=skill,
                model=str(args.get("model") or ""),
                effort=agy_bridge.effective_effort(str(args.get("model") or ""), str(args.get("effort") or "")),
                conversation_id=str(args.get("conversation_id") or ""),
                webhook_routine=eff_routine,
                meta={"timeout": 1800},
            )
            out = agy_bridge.spawn_async_job(jid)
            out["webhook_callback_configured"] = bool(eff_routine)
            return out
        full_prompt, sk_path = agy_bridge.build_skill_prompt(skill, prompt)
        res = agy_bridge.run_ask(
            full_prompt,
            node=str(args.get("node") or ""),
            model=str(args.get("model") or ""),
            effort=agy_bridge.effective_effort(str(args.get("model") or ""), str(args.get("effort") or "")),
            conversation_id=str(args.get("conversation_id") or ""),
            timeout=420,
        )
        res["skill"] = skill
        res["skill_path"] = sk_path
        return res

    if name == "agy_deep_research":
        topic = str(args.get("topic") or "").strip()
        if not topic:
            return {"ok": False, "error": "topic is required"}
        engine = str(args.get("engine") or "antigravity").strip().lower()
        if engine != "antigravity":
            return {
                "ok": False,
                "rejected": True,
                "error": f"Forbidden engine='{engine}': /deep-research is strictly 100% Antigravity subscription-only (paid gemini-api/tavily disabled). Use engine='antigravity'.",
            }
        is_async = bool(args.get("is_async", True))
        eff_routine = _default_notify_routine(args)
        dr_model = str(args.get("model") or "gemini-4-neon-xhigh")
        jid = agy_bridge.job_create(
            "deep-research",
            topic,
            engine="antigravity",
            node=str(args.get("node") or agy_bridge.self_host()),
            skill="deep-research",
            model=dr_model,
            effort=agy_bridge.effective_effort(dr_model, ""),
            webhook_routine=eff_routine,
            meta={"timeout": 1800},
        )
        if not is_async:
            return agy_bridge._execute_job_inline(jid)
        out = agy_bridge.spawn_async_job(jid)
        out["engine"] = engine
        out["webhook_callback_configured"] = bool(eff_routine)
        return out

    if name == "agy_open_conversation":
        req_mode = str(args.get("mode") or "remote").strip().lower()
        if req_mode == "terminal" and os.environ.get("ANTIGRAVITY_MCP_HTTP_MODE") == "1":
            return {
                "ok": False,
                "rejected": True,
                "error": "Forbidden: mode='terminal' (unsandboxed interactive shell launch) is disabled over remote HTTP MCP. Use mode='remote' or mode='app'.",
            }
        return agy_bridge.open_antigravity_conversation(
            prompt=str(args.get("prompt") or ""),
            conversation_id=str(args.get("conversation_id") or ""),
            mode=req_mode,
            node=str(args.get("node") or ""),
            cwd=str(args.get("cwd") or ""),
            model=str(args.get("model") or ""),
            plugin_name=str(args.get("plugin_name") or ""),
        )

    if name == "agy_job_status":
        row = agy_bridge.job_get(str(args.get("job_id") or ""))
        row = agy_bridge._reap_if_dead(row) if row else None
        return {"ok": bool(row), "job": row} if row else {"ok": False, "error": "Job not found"}

    if name == "agy_jobs_list":
        return {"ok": True, "jobs": agy_bridge.jobs_list(limit=int(args.get("limit") or 15), status=str(args.get("status") or ""))}

    if name == "agy_job_cancel":
        return agy_bridge.job_cancel(str(args.get("job_id") or ""))

    if name == "agy_list_capabilities":
        return agy_bridge.build_catalog(str(args.get("query") or ""))

    if name == "agy_multimodal":
        return agy_bridge.run_multimodal(
            prompt=str(args.get("prompt") or ""),
            media=args.get("media") if isinstance(args.get("media"), list) else None,
            model=str(args.get("model") or "gemini-4-neon-xhigh"),
            effort=str(args.get("effort") or ""),
            json_schema=args.get("json_schema") if isinstance(args.get("json_schema"), dict) else None,
            allow_web_search=bool(args.get("allow_web_search", False)),
            timeout=int(args.get("timeout") or 180),
        )

    if name == "cortex_search":
        return agy_bridge.cortex_search(
            query=str(args.get("query") or ""),
            category=str(args.get("category") or ""),
            limit=int(args.get("limit") or 12),
            tier=str(args.get("tier") or ""),
            include_superseded=bool(args.get("include_superseded", False)),
        )

    if name == "cortex_store":
        sup_raw = args.get("supersedes_id")
        return agy_bridge.cortex_store(
            title=str(args.get("title") or ""),
            content=str(args.get("content") or ""),
            category=str(args.get("category") or "fact"),
            tags=str(args.get("tags") or "grokbot"),
            importance=int(args.get("importance") or 3),
            pinned=bool(args.get("pinned", False)),
            memory_tier=str(args.get("memory_tier") or ""),
            supersedes_id=int(sup_raw) if sup_raw not in (None, "") else None,
            valid_until=str(args.get("valid_until") or "") or None,
            workspace_hint=str(args.get("workspace_hint") or ""),
        )

    if name == "cortex_artifacts_search":
        return agy_bridge.cortex_artifacts_search(
            query=str(args.get("query") or ""),
            limit=int(args.get("limit") or 15),
            host=str(args.get("host") or ""),
            doc_type=str(args.get("doc_type") or ""),
        )

    if name in ALLOWED_EXTRA_CORTEX_TOOLS:
        return agy_bridge.cortex_dispatch(name, args)

    if name == "life_briefing":
        return agy_bridge.life_briefing(limit=int(args.get("limit") or 20))

    if name == "life_search":
        return agy_bridge.life_search(query=str(args.get("query") or ""), limit=int(args.get("limit") or 15))

    if name == "life_action_upsert":
        return agy_bridge.life_action_upsert(
            args,
            actor="grok-bot",
            idempotency_key=str(args.get("idempotency_key") or ""),
            require_idempotency_key=True,
            sync_mode="thread",
            sync_timeout=5.0,
        )

    if name == "life_action_complete":
        return agy_bridge.life_action_complete(
            str(args.get("slug") or ""),
            status=str(args.get("status") or "done"),
            note=str(args.get("note") or ""),
            snooze_until=str(args.get("snooze_until") or ""),
            actor="grok-bot",
            idempotency_key=str(args.get("idempotency_key") or ""),
            require_idempotency_key=True,
            sync_mode="thread",
            sync_timeout=5.0,
        )

    if name == "life_obligation_upsert":
        return agy_bridge.life_obligation_upsert(
            args,
            actor="grok-bot",
            idempotency_key=str(args.get("idempotency_key") or ""),
            require_idempotency_key=True,
            sync_mode="thread",
            sync_timeout=5.0,
        )

    if name == "life_log_run":
        dur_val = args.get("duration_ms")
        dur_int = int(dur_val) if dur_val not in (None, "") else None
        return agy_bridge.life_log_run(
            str(args.get("action_slug") or ""),
            str(args.get("note") or ""),
            action_title=str(args.get("action_title") or ""),
            handoff_md=str(args.get("handoff_md") or ""),
            status=str(args.get("status") or "completed"),
            conversation_id=str(args.get("conversation_id") or ""),
            duration_ms=dur_int,
            idempotency_key=str(args.get("idempotency_key") or ""),
            require_idempotency_key=True,
            sync_mode="thread",
            sync_timeout=5.0,
        )

    if name in ALLOWED_EXTRA_LIFE_TOOLS:
        return agy_bridge.life_dispatch(name, args, auto_sync_writes=True)

    if name in ALLOWED_HOMELAB_TOOLS:
        return agy_bridge.homelab_dispatch(name, args)

    if name == "x_research_sync_state":
        return x_research.get_sync_state()

    if name == "x_research_ingest":
        return x_research.ingest_batch(
            stream=str(args.get("stream") or "posts"),
            tweet_ids=args.get("tweet_ids") if isinstance(args.get("tweet_ids"), list) else None,
            items=args.get("items") if isinstance(args.get("items"), list) else None,
            raw_x_response=args.get("raw_x_response") if isinstance(args.get("raw_x_response"), dict) else None,
            owner_handle=str(args.get("owner_handle") or ""),
            owner_user_id=str(args.get("owner_user_id") or ""),
            bookmark_folder=str(args.get("bookmark_folder") or ""),
            since_id=str(args.get("since_id") or ""),
            oldest_id=str(args.get("oldest_id") or ""),
            next_pagination_token=args.get("next_pagination_token") if "next_pagination_token" in args else None,
            backfill_complete=bool(args["backfill_complete"]) if "backfill_complete" in args and args["backfill_complete"] is not None else None,
            hydrate=str(args.get("hydrate") or "auto"),
            source="grokbot",
        )

    if name == "x_research_search":
        return x_research.search_items(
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

    if name == "x_research_get":
        return x_research.get_item(str(args.get("tweet_id") or ""))

    if name == "x_research_triage":
        cm_raw = args.get("cortex_memory_id")
        return x_research.triage_items(
            tweet_ids=args.get("tweet_ids") if isinstance(args.get("tweet_ids"), list) else [],
            action_status=args.get("action_status"),
            action_priority=args.get("action_priority"),
            action_notes=args.get("action_notes"),
            linked_project=args.get("linked_project"),
            add_tags=args.get("add_tags") if isinstance(args.get("add_tags"), list) else None,
            life_os_slug=args.get("life_os_slug"),
            cortex_memory_id=int(cm_raw) if cm_raw not in (None, "") else None,
        )

    if name == "x_research_stats":
        return x_research.get_stats()

    if name == "x_research_hydrate":
        if args.get("background"):
            spawned = x_research._spawn_background_hydrator()
            return {"ok": spawned, "background_hydrator_spawned": spawned}
        return x_research.hydrate_pending(
            tweet_ids=args.get("tweet_ids") if isinstance(args.get("tweet_ids"), list) else None,
            limit=int(args.get("limit") or 100),
        )

    return {"ok": False, "error": f"Unknown tool: {name}"}


def handle_jsonrpc(req: Dict[str, Any], *, request_id: str = "") -> Optional[Dict[str, Any]]:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}
    if not isinstance(params, dict) or not isinstance(params.get("arguments") or {}, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: expected a JSON object"}}

    if method == "notifications/initialized" or (method and str(method).startswith("notifications/")):
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or "2025-03-26")
        proto = client_ver if client_ver in SUPPORTED_PROTOCOLS else "2025-03-26"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": (
                    "Antigravity Sovereign MCP Bridge v2.2.0 — full bidirectional interoperability for Antigravity workstations: "
                    "(1) Life OS: direct read/write access to life_briefing, life_search, life_action_list, life_action_upsert, "
                    "life_action_complete, life_obligation_upsert, life_log_run (always supply a unique idempotency_key on those 4 audited writes), "
                    "life_correspondence_triage, life_sync_local/peers, Money Manager (life_finance_summary/transactions/portfolio/sync/manage), "
                    "and Privacy Command Center & Debt Defense (privacy_dashboard_summary, ccpa_*, broker_*, account_*, debt_case_*, spam_*). "
                    "(2) Homelab Stack: direct telemetry & control across homelab_status, netops_flows_detail, netops_security_audit, "
                    "netops_threat_hunt, netops_adguard_control, netops_zima_tune, netops_slate_tune, netops_nano_control, "
                    "Smart Home (smarthome_*), Peer Mesh (peer_list/status/activity/handoff/displays/mobile_*), and Tailscale (ts_*). "
                    "(3) Cortex 2.0 Hub: cortex_recall (hybrid + KG + artifacts + transcripts + routines), cortex_search, cortex_store, "
                    "kg_query_entity, kg_upsert_relation, intent_manage, artifact_read (ranged #Lstart-Lend redacted report reader), "
                    "artifact_upsert, transcript_search, routine_list/get/save, cortex_sync. "
                    "(4) Antigravity Agent: agy_ask, agy_run_skill, agy_deep_research (async by default), agy_open_conversation, agy_jobs_*."
                ),
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": get_all_tools()}}

    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        try:
            res = call_tool(tname, targs, request_id=request_id)
            is_err = isinstance(res, dict) and res.get("ok") is False
            content_blocks: List[Dict[str, Any]] = []
            if isinstance(res, dict) and isinstance(res.get("_mcp_images"), list):
                images = res.pop("_mcp_images")
                for img in images:
                    if isinstance(img, dict) and img.get("type") == "image":
                        content_blocks.append(img)
            content_blocks.append({"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)})
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": content_blocks,
                    "isError": is_err,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "request_id": request_id or "", "error": agy_bridge.redact(str(e))})}],
                    "isError": True,
                },
            }

    if method in ("resources/list", "prompts/list"):
        key = "resources" if method == "resources/list" else "prompts"
        return {"jsonrpc": "2.0", "id": req_id, "result": {key: []}}

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


# ---------------------------------------------------------------------------
# Stdio Transport
# ---------------------------------------------------------------------------

def run_stdio() -> int:
    get_all_tools()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp: Optional[Dict[str, Any]] = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: the line is not valid JSON"}}
        else:
            if isinstance(msg, dict):
                resp = handle_jsonrpc(msg)
            else:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected a JSON object"}}
        if resp is not None:
            raw = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
            sys.stdout.buffer.write(raw)
            sys.stdout.buffer.flush()
    return 0


# ---------------------------------------------------------------------------
# Streamable HTTP (/mcp) + Legacy SSE (/sse, /messages) Transport
# ---------------------------------------------------------------------------

def make_handler(expected_token: str):
    AUTH_FAIL_LOCK = threading.Lock()
    AUTH_FAILS: Dict[str, List[float]] = {}
    ACTIVE_STREAMS_LOCK = threading.Lock()
    ACTIVE_STREAMS = {"count": 0}
    MAX_CONCURRENT_STREAMS = 24
    MAX_STREAM_SESSIONS = 256
    STREAM_SESSION_TTL = 3600.0

    def _prune_stream_sessions(now: float) -> None:
        with STREAM_SESSIONS_LOCK:
            expired = [k for k, ts in STREAM_SESSIONS.items() if now - ts > STREAM_SESSION_TTL]
            for k in expired:
                STREAM_SESSIONS.pop(k, None)
            if len(STREAM_SESSIONS) > MAX_STREAM_SESSIONS:
                oldest = sorted(STREAM_SESSIONS.items(), key=lambda kv: kv[1])[: len(STREAM_SESSIONS) - MAX_STREAM_SESSIONS]
                for k, _ in oldest:
                    STREAM_SESSIONS.pop(k, None)

    class MCPHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "antigravity-mcp"
        sys_version = ""
        # Drops clients that stop sending or reading. Longer than the 90 s for which the Funnel and
        # tunnel proxies keep an idle connection, so they never reuse one that was just closed here.
        timeout = 120

        def log_message(self, fmt: str, *args: Any) -> None:
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            sys.stderr.write(f"[{ts}] {self.address_string()} {fmt % args}\n")
            sys.stderr.flush()

        def _client_ip(self) -> str:
            peer_ip = self.client_address[0] if self.client_address else "unknown"
            if peer_ip in ("127.0.0.1", "::1"):
                xff = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For") or ""
                if xff:
                    return xff.split(",")[-1].strip()
            return peer_ip

        def _cors_headers(self) -> None:
            # Server-to-server MCP endpoint: omit wildcard Access-Control-Allow-Origin
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")

        def _check_origin(self) -> bool:
            # Reject browser Origin headers to block cross-origin CSRF & DNS rebinding
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                self._send_json(403, {"error": "Forbidden: browser Origin headers are not permitted on server-to-server MCP endpoint"})
                return False
            return True

        def _send_json(self, code: int, obj: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self._cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if code >= 400:
                self.send_header("Connection", "close")
                self.close_connection = True
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_stream_headers(self) -> None:
            self.send_response(200)
            self._cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True

        def _read_body(self) -> bytes:
            te = self.headers.get("Transfer-Encoding", "").lower()
            if "chunked" in te:
                chunks: List[bytes] = []
                total = 0
                while True:
                    line = self.rfile.readline(64)
                    if not line:
                        break
                    size_str = line.split(b";", 1)[0].strip()
                    size = int(size_str, 16)
                    if size < 0:
                        raise ValueError("Invalid chunk size")
                    if size == 0:
                        while True:
                            trailer = self.rfile.readline(1024)
                            if not trailer or trailer in (b"\r\n", b"\n"):
                                break
                        break
                    total += size
                    if total > 10 * 1024 * 1024:
                        raise ValueError("Chunked body too large")
                    chunks.append(self.rfile.read(size))
                    self.rfile.readline(2)
                return b"".join(chunks)
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 10 * 1024 * 1024:
                raise ValueError("Invalid Content-Length")
            return self.rfile.read(length)

        def _check_auth(self) -> bool:
            if not self._check_origin():
                return False
            auth = self.headers.get("Authorization", "")
            api_key = self.headers.get("X-API-Key", "")
            got = ""
            if auth.startswith("Bearer "):
                got = auth[7:].strip()
            elif api_key:
                got = api_key.strip()
            # Compared as bytes: compare_digest raises on non-ASCII text.
            valid = bool(got) and hmac.compare_digest(got.encode("utf-8", "surrogateescape"), expected_token.encode("utf-8"))
            # The client address comes from a header, so anyone can fail under yours. A full-length token
            # cannot be guessed, so the right one always gets in; only a short custom one waits its turn.
            if valid and len(expected_token) >= 24:
                return True
            ip = self._client_ip()
            now = time.time()
            with AUTH_FAIL_LOCK:
                if len(AUTH_FAILS) > 256:
                    stale_ips = [k for k, v in AUTH_FAILS.items() if not v or now - v[-1] >= 60.0]
                    for k in stale_ips:
                        AUTH_FAILS.pop(k, None)
                hist = [t for t in AUTH_FAILS.get(ip, []) if now - t < 60.0]
                if hist:
                    AUTH_FAILS[ip] = hist
                else:
                    AUTH_FAILS.pop(ip, None)
                if len(hist) >= 15:
                    self._send_json(429, {"error": "Too Many Requests: auth rate limit exceeded"})
                    return False
            if not got:
                with AUTH_FAIL_LOCK:
                    AUTH_FAILS.setdefault(ip, []).append(now)
                self._send_json(401, {"error": "Unauthorized: missing Authorization Bearer token or X-API-Key"})
                return False
            if not valid:
                with AUTH_FAIL_LOCK:
                    AUTH_FAILS.setdefault(ip, []).append(now)
                self._send_json(403, {"error": "Forbidden: invalid MCP bearer token"})
                return False
            return True

        def do_OPTIONS(self) -> None:
            self.send_response(403)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/mcp":
                self._send_json(404, {"error": "Not found"})
                return
            if not self._check_auth():
                return
            sid = self.headers.get("Mcp-Session-Id", "")
            with STREAM_SESSIONS_LOCK:
                STREAM_SESSIONS.pop(sid, None)
            self.send_response(204)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/health", "/healthz"):
                # Minimal unauthenticated health check (zero hostname/version fingerprinting)
                self._send_json(200, {"ok": True})
                return
            if not self._check_auth():
                return
            if parsed.path == "/v1/snapshot":
                qs = parse_qs(parsed.query)
                try:
                    ev_lim = int((qs.get("event_limit") or ["80"])[0])
                    job_lim = int((qs.get("job_limit") or ["40"])[0])
                except ValueError:
                    self._send_json(400, {"error": "event_limit and job_limit must be whole numbers"})
                    return
                self._send_json(200, agy_bridge.collect_local_monitor_data(event_limit=ev_lim, job_limit=job_lim))
                return
            if parsed.path in ("/sse", "/mcp"):
                with ACTIVE_STREAMS_LOCK:
                    full = ACTIVE_STREAMS["count"] >= MAX_CONCURRENT_STREAMS
                    if not full:
                        ACTIVE_STREAMS["count"] += 1
                if full:
                    self._send_json(429, {"error": "Too Many Requests: active stream limit exceeded"})
                    return
                self.close_connection = True  # a stream has no length, so its end must close the connection

            if parsed.path == "/sse":
                # Legacy MCP SSE endpoint
                sid = uuid.uuid4().hex
                q: queue.Queue = queue.Queue(maxsize=100)
                with SSE_SESSIONS_LOCK:
                    SSE_SESSIONS[sid] = q
                try:
                    self._send_stream_headers()
                    self.wfile.write(f"event: endpoint\ndata: /messages?sessionId={sid}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    for _ in range(30):
                        try:
                            msg = q.get(timeout=20.0)
                            self.wfile.write(f"event: message\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with SSE_SESSIONS_LOCK:
                        SSE_SESSIONS.pop(sid, None)
                    with ACTIVE_STREAMS_LOCK:
                        ACTIVE_STREAMS["count"] = max(0, ACTIVE_STREAMS["count"] - 1)
                return

            if parsed.path == "/mcp":
                # Streamable HTTP optional server-initiated SSE channel (capped at 10m)
                try:
                    self._send_stream_headers()
                    for _ in range(30):
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        time.sleep(20.0)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with ACTIVE_STREAMS_LOCK:
                        ACTIVE_STREAMS["count"] = max(0, ACTIVE_STREAMS["count"] - 1)
                return

            self._send_json(404, {"error": "Not found. Use POST /mcp (Streamable HTTP) or GET /sse (Legacy SSE)."})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not self._check_auth():
                return

            try:
                raw = self._read_body()
                payload = json.loads(raw.decode("utf-8"))
            except Exception as e:
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}})
                return

            req_id_hdr = (self.headers.get("X-Request-Id") or "").strip()[:64] or f"req-{uuid.uuid4().hex[:12]}"

            if parsed.path == "/v1/multimodal":
                if not isinstance(payload, dict):
                    self._send_json(400, {"ok": False, "error": "Expected JSON object"})
                    return
                try:
                    mm_timeout = int(payload.get("timeout") or 180)
                except (TypeError, ValueError):
                    self._send_json(400, {"ok": False, "error": "timeout must be a whole number of seconds"})
                    return
                res = agy_bridge.run_multimodal(
                    prompt=str(payload.get("prompt") or ""),
                    media=payload.get("media") if isinstance(payload.get("media"), list) else None,
                    model=str(payload.get("model") or "gemini-4-neon-xhigh"),
                    effort=str(payload.get("effort") or ""),
                    json_schema=payload.get("json_schema") if isinstance(payload.get("json_schema"), dict) else None,
                    allow_web_search=bool(payload.get("allow_web_search", False)),
                    timeout=mm_timeout,
                )
                self._send_json(200 if res.get("ok") else 502, res, extra_headers={"X-Request-Id": req_id_hdr})
                return

            if parsed.path == "/messages":
                qs = parse_qs(parsed.query)
                sid = (qs.get("sessionId") or [""])[0]
                resp = handle_jsonrpc(payload, request_id=req_id_hdr) if isinstance(payload, dict) else None
                if resp is not None:
                    with SSE_SESSIONS_LOCK:
                        q = SSE_SESSIONS.get(sid)
                    if q is not None:
                        try:
                            q.put(resp, timeout=5)
                        except queue.Full:
                            with SSE_SESSIONS_LOCK:
                                SSE_SESSIONS.pop(sid, None)
                            self._send_json(503, {"error": "The event stream is not being read; reconnect to /sse"})
                            return
                        self._send_json(202, {"accepted": True}, extra_headers={"X-Request-Id": req_id_hdr})
                        return
                    self._send_json(200, resp, extra_headers={"X-Request-Id": req_id_hdr})
                    return
                self.send_response(202)
                self._cors_headers()
                self.send_header("X-Request-Id", req_id_hdr)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if parsed.path in ("/mcp", "/"):
                extra_headers: Dict[str, str] = {"X-Request-Id": req_id_hdr}
                if isinstance(payload, list):
                    responses = []
                    for item in payload:
                        if isinstance(item, dict):
                            r = handle_jsonrpc(item, request_id=req_id_hdr)
                            if r is not None:
                                responses.append(r)
                    if not responses:
                        self.send_response(202)
                        self._cors_headers()
                        self.send_header("X-Request-Id", req_id_hdr)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self._send_json(200, responses, extra_headers=extra_headers)
                    return

                if isinstance(payload, dict):
                    if payload.get("method") == "initialize":
                        now_ts = time.time()
                        _prune_stream_sessions(now_ts)
                        sid = uuid.uuid4().hex
                        with STREAM_SESSIONS_LOCK:
                            STREAM_SESSIONS[sid] = now_ts
                        extra_headers["Mcp-Session-Id"] = sid
                    else:
                        req_sid = self.headers.get("Mcp-Session-Id", "")
                        if req_sid:
                            extra_headers["Mcp-Session-Id"] = req_sid
                    resp = handle_jsonrpc(payload, request_id=req_id_hdr)
                    if resp is None:
                        self.send_response(202)
                        self._cors_headers()
                        for k, v in extra_headers.items():
                            self.send_header(k, v)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self._send_json(200, resp, extra_headers=extra_headers)
                    return

                self._send_json(400, {"error": "Invalid JSON-RPC body"})
                return

            self._send_json(404, {"error": "Not found"})

    return MCPHTTPHandler


class BridgeHTTPServer(ThreadingHTTPServer):
    """One thread per connection, but never more than MAX_CONNECTIONS of them."""

    MAX_CONNECTIONS = 64
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"  # on Windows it would let a second server share the port

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(self.MAX_CONNECTIONS)

    def process_request(self, request: Any, client_address: Any) -> None:
        slots = self._slots
        if not slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 5\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                # Closing with unread data resets the connection, and the client may never see the 503.
                request.settimeout(0.1)
                request.recv(65536)
            except OSError:
                pass
            self.shutdown_request(request)
            return

        def work() -> None:
            try:
                self.process_request_thread(request, client_address)
            finally:
                slots.release()

        try:
            threading.Thread(target=work, daemon=True).start()
        except RuntimeError:
            slots.release()
            self.shutdown_request(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], OSError):  # a client that hung up is not worth a traceback
            super().handle_error(request, client_address)


def run_http(host: str, port: int) -> int:
    os.environ["ANTIGRAVITY_MCP_HTTP_MODE"] = "1"
    tools_loaded = get_all_tools()
    token = ensure_token()
    if len(token) < 24:
        sys.stderr.write("WARNING: ANTIGRAVITY_BRIDGE_TOKEN is shorter than 24 characters and could be guessed; use a long random value.\n")
    server = BridgeHTTPServer((host, port), make_handler(token))
    sys.stderr.write(f"[{SERVER_NAME} v{SERVER_VERSION}] Listening on http://{host}:{port}/mcp (and /sse, /health) with {len(tools_loaded)} tools\n")
    sys.stderr.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    global ACTIVE_TOOLSET
    parser = argparse.ArgumentParser(description="Antigravity MCP Server for Grok Bot & Claude (stdio + Streamable HTTP)")
    parser.add_argument("--stdio", action="store_true", help="Run over stdio JSON-RPC (default if --http not set)")
    parser.add_argument("--http", action="store_true", help="Run Streamable HTTP + SSE MCP server")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=18791, help="HTTP bind port (default 18791)")
    parser.add_argument(
        "--toolset",
        choices=("all", "claude"),
        default="all",
        help="Restrict exposed/callable MCP tools (default: all; 'claude' exposes the 7-tool Antigravity interop allowlist).",
    )
    args = parser.parse_args(argv)
    ACTIVE_TOOLSET = args.toolset
    if ACTIVE_TOOLSET == "claude":
        os.environ.setdefault("AGENT_BRIDGE_CHILD_DEPTH", "1")
        os.environ.setdefault("AGENT_BRIDGE_CHILD_ORIGIN", "claude")

    if args.http:
        return run_http(args.host, args.port)
    return run_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
