"""Synthetic Cortex memory: an invented maker, an invented app (Sunroom) and an invented home."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from harness import REPO, Server

NOW = datetime.now(timezone.utc)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


# title, content, category, tier, tags, importance, pinned, workspace, age in days, recalls
MEMORIES = [
    ("Write in plain words", "Prefers short sentences and plain words. No marketing tone, no filler, lead with the answer.", "preference", "core", "writing,style", 5, True, "", 88, 41),
    ("Ask before anything that cannot be undone", "Standing rule: stop and ask before deleting data, sending a message to another person or spending money.", "preference", "core", "safety", 5, True, "", 90, 37),
    ("Sunroom sync uses an event log", "Decided in CNL-DEMO-0004: append-only event log with logical clocks. A CRDT is used for shared notes only.", "decision", "project", "sync,architecture", 5, True, "sunroom-app", 0.2, 12),
    ("Never order events by device time", "3 of 40 test phones were more than two minutes off. Order by logical clock, then by device id.", "lesson", "project", "sync,clocks", 5, False, "sunroom-app", 0.3, 9),
    ("Search moved onto the device", "SQLite FTS5 replaced the hosted service. Median search is 11 ms with 50,000 entries.", "decision", "project", "search,sqlite", 4, False, "sunroom-app", 23, 15),
    ("Release checklist lives in the repo", "docs/release.md is the only list that counts. The old wiki page is out of date.", "fact", "project", "release", 3, False, "sunroom-app", 31, 6),
    ("Tests must run on the oldest phone", "The five-year-old test phone finds slow screens that newer phones hide. Run it before every release.", "lesson", "project", "testing,performance", 4, False, "sunroom-app", 44, 11),
    ("Colour is never the only signal", "Two testers are colour-blind. Every status also gets a word or a shape.", "preference", "core", "design,accessibility", 4, True, "", 61, 18),
    ("Greenhouse sensor needs new firmware", "The greenhouse sensor drops off Wi-Fi about once a week on firmware 2.1. Version 2.3 lists a fix.", "fact", "working", "greenhouse,sensors", 3, False, "home", 4, 3),
    ("Water heater facts", "The garage tank is 11 years old. A heat pump needs the room above 7 °C to save much.", "fact", "working", "home,energy", 3, False, "home", 11, 2),
    ("Tuesday is for deep work", "No calls on Tuesdays. Batch reviews on Thursday afternoon.", "preference", "core", "schedule", 3, False, "", 70, 22),
    ("Launch rehearsal went well", "Restored a backup from scratch in 14 minutes. The only surprise was a missing icon.", "episode", "episodic", "release,backup", 2, False, "sunroom-app", 9, 1),
    ("Pricing: one-time licence, paid sync", "Decided in CNL-DEMO-0003. Reminders never go behind a payment.", "decision", "project", "pricing", 4, False, "sunroom-app", 9, 5),
    ("App layers", "Screens read from views. Views are rebuilt from the event log. Only the store may write.", "architecture", "project", "architecture", 4, False, "sunroom-app", 52, 14),
]
OLD = ("Sunroom sync will use a full CRDT", "First idea for offline sync, before the household study.", "decision", "project", "sync", 3, False, "sunroom-app", 41, 4)

# subject, type, predicate, object, type, notes
LINKS = [
    ("Sunroom", "project", "uses", "Event log", "concept", "Every change is an event"),
    ("Sunroom", "project", "uses", "SQLite", "tool", "One file on each device"),
    ("Sunroom", "project", "has_module", "Reminders", "component", ""),
    ("Sunroom", "project", "has_module", "Shared notes", "component", ""),
    ("Sunroom", "project", "has_module", "Search", "component", ""),
    ("Sunroom", "project", "has_module", "Sync engine", "component", ""),
    ("Sync engine", "component", "depends_on", "Logical clocks", "concept", "Device time is not trusted"),
    ("Sync engine", "component", "replays", "Event log", "concept", "One year in 0.6 seconds"),
    ("Shared notes", "component", "uses", "CRDT", "concept", "Only here"),
    ("Search", "component", "uses", "SQLite", "tool", "FTS5 index"),
    ("Search", "component", "replaced", "Hosted search", "service", "Turned off after a week of comparison"),
    ("CNL-DEMO-0004", "decision", "decides", "Sync engine", "component", "Approved with gates"),
    ("CNL-DEMO-0003", "decision", "decides", "Pricing", "concept", "One-time licence"),
    ("CNL-DEMO-0002", "decision", "decides", "Search", "component", "Approved"),
    ("DR-DEMO-0003", "research", "supports", "CNL-DEMO-0004", "decision", "Conflict rate and clock drift"),
    ("DR-DEMO-0003", "research", "warns_about", "Device time", "concept", "3 of 40 phones were wrong"),
    ("Logical clocks", "concept", "replaces", "Device time", "concept", ""),
    ("Release checklist", "document", "requires", "Old test phone", "device", "Before every release"),
    ("Release checklist", "document", "covers", "Sunroom", "project", ""),
    ("Old test phone", "device", "measures", "Search", "component", ""),
    ("Old test phone", "device", "measures", "Sync engine", "component", ""),
    ("Home", "place", "contains", "Greenhouse", "place", ""),
    ("Home", "place", "contains", "Garage", "place", ""),
    ("Greenhouse", "place", "has_device", "Greenhouse sensor", "device", ""),
    ("Greenhouse sensor", "device", "reports_to", "Home hub", "device", "Drops off weekly"),
    ("Garage", "place", "has_device", "Water heater", "device", "11 years old"),
    ("DR-DEMO-0002", "research", "studies", "Water heater", "device", "Heat pump payback"),
    ("Home hub", "device", "controls", "Water heater", "device", ""),
    ("Reminders", "component", "must_work_without", "Sync engine", "component", "Even when paid sync ends"),
    ("Pricing", "concept", "protects", "Reminders", "component", ""),
]
SUMMARIES = {
    "Sunroom": "A small household app: reminders, shared notes and meter readings. Works offline.",
    "Event log": "The single source of truth. Views are rebuilt from it.",
    "Sync engine": "Exchanges events between devices and merges them in one agreed order.",
    "Greenhouse sensor": "Temperature and soil sensor. Loses Wi-Fi about once a week.",
}

REPORTS = [
    ("sync-design", "sync_design_blueprint.md", 0.4, "# Sync design blueprint\n\nHow two phones that were both offline end up showing the same thing.\n\n## The rule\n\nEvery change is an event. Events are ordered by logical clock, then by device id. Device time is shown to people but never used for ordering.\n\n## Merge steps\n\n1. Swap the events the other side is missing.\n2. Sort them with the rule above.\n3. Rebuild the views.\n\n## What people see\n\nIf a merge replaces an edit, a one-line notice offers an undo for 7 days.\n\n| Case | Result |\n| --- | --- |\n| Different fields | Both edits stay |\n| Same field | The later event wins, with a notice |\n| Shared note | Both edits stay, merged by the CRDT |\n"),
    ("search-audit", "search_performance_audit.md", 23, "# Search performance audit\n\nSearch now runs on the phone.\n\n## Numbers\n\n- Median: 11 ms with 50,000 entries\n- Slowest 1%: 27 ms\n- First index build: 1.9 seconds on the oldest phone\n\n## Known gap\n\nNo typo tolerance. Two testers asked for it.\n"),
    ("release-walkthrough", "release_rehearsal_walkthrough.md", 9, "# Release rehearsal walkthrough\n\nRestored a backup onto an empty phone and timed each step.\n\n1. Install: 1 minute\n2. Restore: 9 minutes\n3. Check reminders: 4 minutes\n\nThe only problem was a missing icon on the settings screen.\n"),
    ("heater-research", "water_heater_research.md", 12, "# Water heater research\n\nA heat pump cuts power use by about 60% in a room above 7 °C.\n\n## Before deciding\n\n- Log the garage temperature for two weeks\n- Check the local rate\n"),
]
TALKS = [
    ("sync-design", 0.4, "How should two phones that were both offline agree on one list?", "Use an append-only event log and order events by logical clock. I wrote the merge steps into the blueprint and added a test with a phone whose clock is ten minutes fast."),
    ("search-audit", 23, "Search feels slow on my old phone. Can you find out why?", "The hosted service adds about 400 ms. I built an on-device index with FTS5 and the median is now 11 ms."),
    ("release-walkthrough", 9, "Walk through a full restore and time it.", "The restore took 14 minutes in total. One icon was missing, and I filed that as a task."),
    ("heater-research", 12, "Is a heat-pump water heater worth it in my garage?", "It depends on the winter temperature. Above 7 °C it saves about 60%. Please log the garage temperature for two weeks first."),
]
X_POSTS = [
    ("1001", "ada_builds", "Ada Example", 1, "Logical clocks in 40 lines, with a test that sets one phone ten minutes fast.", "Use this test for the sync gate", 5, "sync,clocks", "inbox", "bookmarks", "code.example.org"),
    ("1002", "tinydb_notes", "Tiny DB Notes", 3, "Small tip: a prefix index makes search-as-you-type feel instant on old phones.", "", 4, "sqlite,search", "triaged", "bookmarks", "notes.example.com"),
    ("1003", "maker_demo", "Sample Maker", 6, "Restored our whole app from a backup in 14 minutes today. Rehearse it before you need it.", "", 3, "release,backup", "actioned", "posts", ""),
    ("1004", "greenhouse_lab", "Greenhouse Lab", 8, "Sensor firmware 2.3 fixes the weekly Wi-Fi drop. Updating takes about a minute.", "Check our sensor version", 4, "sensors,firmware", "inbox", "likes", "sensors.example.net"),
    ("1005", "plainwords", "Plain Words", 15, "If a status is only a colour, some of your readers cannot see it.", "", 3, "design,accessibility", "triaged", "likes", ""),
]

SOUL = "# How to help\n\n- Lead with the answer, then the reason.\n- Use plain words and short sentences.\n- Say what was checked and what was not.\n- Stop and ask before anything that cannot be undone.\n- Offer one recommendation, not a list of options.\n"
USER = "# About the owner (sample person)\n\n- Builds a small household app called Sunroom.\n- Works on a Mac, tests on a five-year-old phone.\n- Keeps Tuesdays free of calls.\n- Reads reports on a phone, so keep tables narrow.\n- Has a greenhouse with one unreliable sensor.\n"


def _brain(home: Path) -> None:
    brain = home / ".gemini/antigravity/brain"
    for cid, name, age, text in REPORTS:
        path = brain / cid / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        stamp = (NOW - timedelta(days=age)).timestamp()
        os.utime(path, (stamp, stamp))
    for cid, age, ask, reply in TALKS:
        log = brain / cid / ".system_generated/logs/transcript.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        when = (NOW - timedelta(days=age)).isoformat()
        rows = [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "status": "DONE", "created_at": when, "content": ask},
            {"type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "created_at": when, "content": reply},
        ]
        log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        stamp = (NOW - timedelta(days=age)).timestamp()
        os.utime(log, (stamp, stamp))


def _x_vault(path: Path) -> None:
    spec = importlib.util.spec_from_file_location("x_research_schema", REPO / "plugins/grokbot-bridge/scripts/x_research.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    con = mod.open_db(path)
    for tid, handle, name, age, text, note, signal, tags, status, stream, domain in X_POSTS:
        when = NOW - timedelta(days=age)
        con.execute(
            f"INSERT INTO items(tweet_id, url, author_handle, author_name, created_at, created_ts, text, in_{stream}, my_note, signal_score, auto_tags, action_status, domains_text, expanded_urls_json, hydrated, my_emojis, my_emojis_compact, my_emoji_count) VALUES(?,?,?,?,?,?,?,1,?,?,?,?,?,?,1,?,?,?)",
            (tid, f"https://social.example.com/{handle}/{tid}", handle, name, when.strftime("%Y-%m-%dT%H:%M:%SZ"), int(when.timestamp()), text, note, signal, tags, status, domain, json.dumps([f"https://{domain}/post"] if domain else []), "🔥" if signal > 4 else "", "🔥" if signal > 4 else "", int(signal > 4)),
        )
    con.commit()
    con.close()


def build(home: Path) -> Dict[str, Any]:
    _brain(home)
    with Server("cortex", home) as srv:
        ids: List[int] = []
        for title, content, cat, tier, tags, imp, pin, ws, _age, _hits in [OLD, *MEMORIES]:
            srv.call("memory_store", title=title, content=content, category=cat, memory_tier=tier, tags=tags, importance=imp, pinned=pin, workspace_hint=ws)
        for sub, st, pred, obj, ot, notes in LINKS:
            srv.call("kg_upsert_relation", subject=sub, subject_type=st, predicate=pred, object=obj, object_type=ot, notes=notes)
        for name, summary in SUMMARIES.items():
            kind = next(st for s, st, *_ in LINKS if s == name) if any(s == name for s, *_ in LINKS) else "concept"
            srv.call("cortex_ui_entity_dossier", entity=name, action="update_entity", entity_type=kind, summary=summary)
        srv.call("artifact_scan", mirror=False, sync_peers=False)
        for title, directive, cadence, prio, notes in [
            ("Keep the greenhouse sensor online", "Check once a week. If it dropped off, note the time and the firmware version.", "weekly", 4, ["Dropped off for 3 hours on Sunday night", "Firmware 2.3 is out and lists a fix"]),
            ("Watch for typo-tolerant search on SQLite", "Tell me when a small, maintained extension appears.", "monthly", 3, ["Nothing small enough yet"]),
            ("Fewer than two calls on Tuesdays", "Warn me when a Tuesday call is booked.", "weekly", 2, ["Clear this week"]),
        ]:
            srv.call("intent_manage", action="create", title=title, directive=directive, cadence_hint=cadence, priority=prio)
        for iid, note in [(1, "Dropped off for 3 hours on Sunday night"), (1, "Firmware 2.3 is out and lists a fix"), (2, "Nothing small enough yet"), (3, "Clear this week")]:
            srv.call("intent_manage", action="log_event", intent_id=iid, summary=note, event_type="checkin")
        srv.call("routine_save", slug="release-check", title="Release check", description="Everything to run before a new version goes out.", parameters=[{"name": "version", "description": "Version number"}], steps_markdown="1. Run the tests on the oldest phone\n2. Restore a backup\n3. Read the change list aloud", verification="All three steps have a date next to them", schedule_hint="before each release")
        srv.call("routine_save", slug="weekly-review", title="Weekly review", description="Look back at decisions and open questions.", parameters=[], steps_markdown="1. List decisions due for review\n2. Close or keep each open question", verification="No question is older than a month", schedule_hint="Thursday 3 pm")
        for doc, text in (("SOUL.md", SOUL), ("USER.md", USER)):
            srv.call("profile_doc", action="write", doc_name=doc, content=text)
        cortex = home / ".gemini/cortex"
        _x_vault(cortex / "x_research.db")
        srv.call("cortex_dream", export_vault=False, demote_stale_pins=False, sync_peers=False)
        con = sqlite3.connect(next(p for p in cortex.glob("*.db") if "x_research" not in p.name))
        for title, *_mid, age, hits in [OLD, *MEMORIES]:
            con.execute("UPDATE memories SET created_at=?, updated_at=?, recall_count=? WHERE title=?", (ago(age), ago(age), hits, title))
        new_id = con.execute("SELECT id FROM memories WHERE title=?", (MEMORIES[2][0],)).fetchone()[0]
        con.execute("UPDATE memories SET superseded_by=? WHERE title=?", (new_id, OLD[0]))
        for _cid, name, age, _text in REPORTS:
            con.execute("UPDATE artifacts SET created_at=?, updated_at=? WHERE file_path LIKE ?", (ago(age), ago(age), f"%{name}"))
        con.commit()
        ids = [r[0] for r in con.execute("SELECT id FROM memories ORDER BY id")]
        con.close()
        return {
            "hub": srv.call("open_cortex_hub"),
            "memories": srv.call("cortex_ui_memories", memory_ids=ids[:6])["memories"] + srv.call("cortex_ui_memories", memory_ids=ids[6:12])["memories"] + srv.call("cortex_ui_memories", memory_ids=ids[12:])["memories"],
            "graph": srv.call("cortex_ui_graph", include_historical=True),
            "reports": srv.call("cortex_ui_reports"),
            "report_bodies": {str(r["id"]): srv.call("cortex_ui_read_artifact", artifact_id=r["id"]) for r in srv.call("cortex_ui_reports")["items"]},
            "transcripts": srv.call("cortex_ui_transcripts", query=""),
            "x_list": srv.call("cortex_ui_x_research", limit=40),
            "x_items": {p[0]: srv.call("cortex_ui_x_research", tweet_id=p[0])["item"] for p in X_POSTS},
        }
