"""Synthetic Bridge monitor: invented jobs and events between Antigravity and a remote bot."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

from harness import Server

NOW = datetime.now(timezone.utc).replace(hour=17, minute=0, second=0, microsecond=0)
IN, OUT = "grokbot->antigravity", "antigravity->grokbot"


def t(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def job(n: int, status: str, ago: float, ms: int, prompt: str, response: str = "", **extra: Any) -> Dict[str, Any]:
    return {"id": f"job-demo-{n:03d}", "status": status, "kind": "ask", "skill": "", "model": "gemini-4-neon-medium", "node": "studio-mac", "prompt": prompt, "response": response, "error": "", "created_at": t(ago), "duration_ms": ms, "webhook_routine": "inbox", "webhook_sent": status == "completed", "conversation_id": f"demo{n:04d}-conversation", "report_path": "", "pid": None, "pid_alive": None, **extra}


def event(seq: int, ago: float, direction: str, channel: str, action: str, status: str, ms: int, actor: str, summary: str, detail: Dict[str, Any]) -> Dict[str, Any]:
    return {"seq": seq, "ts": t(ago), "direction": direction, "channel": channel, "action": action, "status": status, "duration_ms": ms, "actor": actor, "summary": summary, "detail_json": json.dumps(detail)}


def build(home: Path) -> Dict[str, Any]:
    with Server("bridge", home) as srv:
        snap = srv.call("bridge_monitor_snapshot")
    bots = [{"name": "Scout", "id": "bot-scout"}, {"name": "Caller", "id": "bot-caller"}]
    url = "https://bridge.example.com"
    snap["active_jobs"] = [job(12, "running", 1.4, 0, "Run the Sunroom test suite on the Windows computer and list anything that fails.", node="studio-win", pid=4821, pid_alive=True, webhook_sent=False)]
    snap["active_jobs"][0]["duration_ms"] = None
    snap["recent_jobs"] = [
        job(11, "completed", 38, 48200, "What changed in the sync engine this week?", "Three changes:\n1. Events now carry a logical clock.\n2. Replay skips events it has already seen.\n3. The old wall-clock sort is gone."),
        job(10, "completed", 125, 192400, "Research event log libraries that work offline.", "Report DR-DEMO-0003 is ready. The short answer: a small append-only log is enough for homes with fewer than ten devices.", kind="skill", skill="research", report_path="~/reports/DR-DEMO-0003.md"),
        job(9, "failed", 260, 30100, "Restart the greenhouse sensor.", error="studio-win did not answer within 30 seconds.", webhook_sent=False),
        job(8, "completed", 1500, 21700, "Is the water heater visit still on for tomorrow?", "Yes. Harbor Heating confirmed 9:00 to 12:00."),
    ]
    snap["events"] = [
        event(31, 1.4, IN, "mcp-http", "antigravity_ask_async", "ok", 84, "Scout", "Queued job-demo-012 on studio-win", {"job_id": "job-demo-012", "node": "studio-win"}),
        event(30, 37, OUT, "webhook", "job.completed", "ok", 212, "studio-mac", "Sent the sync engine answer to Scout", {"http_status": 200, "routine": "inbox"}),
        event(29, 38.8, IN, "mcp-http", "antigravity_ask", "ok", 48200, "Scout", "What changed in the sync engine this week?", {"job_id": "job-demo-011"}),
        event(28, 64, OUT, "cli", "grokbot ask", "ok", 9400, "studio-mac", "Asked Caller to confirm the dentist's opening hours", {"agent": "Caller"}),
        event(27, 122, OUT, "webhook", "job.completed", "ok", 189, "studio-mac", "Sent report DR-DEMO-0003", {"http_status": 200, "routine": "inbox"}),
        event(26, 125, IN, "mcp-http", "antigravity_skill", "ok", 192400, "Scout", "/research event log libraries", {"job_id": "job-demo-010"}),
        event(25, 260, IN, "mcp-http", "antigravity_ask", "timeout", 30100, "Scout", "Restart the greenhouse sensor.", {"error": "peer timeout"}),
        event(24, 410, OUT, "cli", "grokbot tell", "ok", 2100, "studio-win", "Told Scout that the build is green", {"agent": "Scout"}),
        event(23, 1500, IN, "mcp-http", "life_briefing", "ok", 640, "Caller", "Read today's calendar", {"events": 2}),
    ]
    snap["mesh_grokbot_events"] = [{"seq": 7, "id": "mesh-demo-7", "started_at": t(63), "client": "grokbot-mcp", "kind": "run", "status": "ok", "duration_ms": 1310, "source_peer": "studio-mac", "summary": "Opened a draft on studio-win", "stdout_preview": "opened", "stderr_preview": ""}]
    snap["job_counts"] = {"completed": 41, "failed": 2, "running": 1}
    snap["event_counts"] = {IN: 63, OUT: 48}
    snap["webhook_routines"] = {"inbox": {"has_secret": True, "url_set": True}}
    snap["health"] = {"local_mcp": {"ok": True, "configured": True, "rtt_ms": 3}, "funnel": {"ok": True, "configured": True, "rtt_ms": 46}, "fallback_funnel": {"ok": False, "configured": False}, "cloudflare": {"ok": True, "configured": True, "rtt_ms": 71}, "grok_bots": bots}
    snap["config"].update(primary_funnel_url=url, secondary_custom_url="https://agents.example.org", grok_bots=bots, peers=["studio-mac", "studio-win"], grok_cli_node="studio-mac")
    return {"snapshot": snap}
