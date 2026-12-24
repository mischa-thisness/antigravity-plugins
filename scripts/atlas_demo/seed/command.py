"""Synthetic Command Deck: this repository's real catalog with invented usage, token and dictation history."""
from __future__ import annotations

import json
import os
import random
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from harness import REPO, SERVERS, Server

WINDOWS = {"all": {}, "5h": {"hours": 5}, "24h": {"hours": 24}, "7d": {"days": 7}, "30d": {"days": 30}}
HOSTS = ["studio-mac", "studio-win"]
PLUGIN_OF = {app: path.split("/")[0] for app, path in SERVERS.items()}
SESSIONS = [
    # title, workspace, category, surface, helpers
    ("Fix the sync engine's clock drift bug", "sunroom", "Interactive Chat", "app", ["Log reader", "Test writer"]),
    ("Research offline sync for household apps", "sunroom", "Interactive Chat", "app", ["Primary sources", "Skeptic", "Fact checker"]),
    ("Council: pick a search provider", "sunroom", "Interactive Chat", "app", ["Architect", "Skeptic", "Operator"]),
    ("Weekly inbox sweep", "life", "Inbox Cleaner", "cli", []),
    ("Shared notes screen, first pass", "sunroom", "Interactive Chat", "ide", ["Design reviewer"]),
    ("Nightly memory tidy-up", "cortex", "Scheduled Automation", "cli", []),
    ("Why does the greenhouse sensor drop off?", "homelab", "Interactive Chat", "app", ["Packet reader"]),
    ("Benchmark replay on the old phone", "sunroom", "Headless CLI", "cli", []),
    ("Plan the reminders rewrite", "sunroom", "Interactive Chat", "app", []),
    ("Find a cheaper internet plan", "life", "Life OS Autopilot", "cli", ["Browser"]),
    ("Handoff: run the Windows build", "sunroom", "Grok Bot Bridge", "app", []),
    ("Tidy the README", "sunroom", "Interactive Chat", "ide", []),
]
MODELS = ["gemini-4-neon-high", "gemini-4-neon-medium", "gemini-3.8-flash-low"]


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _install_catalog(home: Path) -> None:
    plugins = home / ".gemini/config/plugins"
    shutil.copytree(REPO / "plugins", plugins, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    cache = home / ".gemini/antigravity/mcp"
    for app, folder in PLUGIN_OF.items():
        with Server(app, home / "tools" / app) as srv:
            tools = srv._rpc("tools/list", {})["result"]["tools"]
        (cache / folder).mkdir(parents=True)
        for tool in tools:
            (cache / folder / f"{tool['name']}.json").write_text(json.dumps(tool), encoding="utf-8")


def _usage(db: sqlite3.Connection, atlas: Dict[str, Any], rng: random.Random, now: datetime) -> None:
    skills = [s["name"] for s in atlas["skills"]]
    favourites = [n for n in ("council", "research", "wrap", "life", "cortex", "homelab", "atlas") if n in skills]
    tools = [(s["server"], t["name"]) for s in atlas["mcpServers"] for t in s["tools"]]
    busy = [t for t in tools if any(w in t[1] for w in ("search", "snapshot", "recall", "store", "council", "life_action", "open_"))]
    rows: List[tuple] = []
    for n in range(150):
        cid = f"demo-use-{n:04d}"
        host = "studio-mac" if rng.random() < 0.68 else "studio-win"
        start = now - timedelta(days=rng.random() ** 1.6 * 58, minutes=rng.randint(5, 600))
        for step in range(rng.randint(2, 11)):
            roll = rng.random()
            mode = rng.choices(["auto", "explicit", "auto_routed"], [5, 3, 2])[0]
            if roll < 0.27:
                kind, name = "skill", rng.choice(favourites if rng.random() < 0.8 else skills[: len(skills) * 2 // 3])
            elif roll < 0.36:
                kind, name = "core_mode", rng.choice([m["slash"].lstrip("/") for m in atlas["coreModes"]])
                mode = "explicit"
            elif roll < 0.93:
                kind, name = "mcp_tool", "/".join(rng.choice(busy if rng.random() < 0.85 else tools))
                mode = "auto"
            else:
                kind, name, mode = "subagent", rng.choice([a["name"] for a in atlas["agents"]]), "auto"
            rows.append((cid, step, 0, kind, name, mode, host, "app", iso(min(now, start + timedelta(minutes=step * 4)))))
    db.executemany("INSERT OR IGNORE INTO usage_events VALUES (?,?,?,?,?,?,?,?,?)", rows)


def _tokens(db: sqlite3.Connection, rng: random.Random, now: datetime) -> List[str]:
    ids: List[str] = []

    def add(title: str, ws: str, cat: str, surface: str, host: str, start: datetime, steps: int, parent: str = "", agent: str = "") -> str:
        cid = f"demo{len(ids):04d}-session"
        ids.append(cid)
        ctx, first, peak, ts = rng.randint(14000, 30000), 0, 0, start
        model = MODELS[2] if surface == "cli" else rng.choice(MODELS[:2])
        for step in range(steps):
            fresh = rng.randint(900, 5200) if step else ctx
            kind = "PLANNER_RESPONSE"
            if ctx > 175000:
                kind, ctx = "CHECKPOINT", 42000
            cached = max(0, ctx - fresh)
            db.execute("INSERT INTO token_events VALUES (?,?,?,?,?,?,?,?,?,?,?)", (cid, step, kind, host, surface, model, fresh, cached, rng.randint(160, 1900), rng.randint(0, 4), iso(min(ts, now))))
            first, peak = first or ctx, max(peak, ctx)
            ctx += rng.randint(1800, 9000)
            ts += timedelta(seconds=rng.randint(25, 150))
        db.execute("INSERT INTO token_sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (cid, host, surface, title, ws, cat, parent, 1 if parent else 0, agent, first, peak, iso(start), iso(min(ts, now)), iso(now)))
        return cid

    for n in range(46):
        title, ws, cat, surface, helpers = SESSIONS[n % len(SESSIONS)]
        host = "studio-win" if n % 3 == 2 else "studio-mac"
        start = now - timedelta(hours=1.5 + n * 0.9 + (n**1.72))
        root = add(title, ws, cat, surface, host, start, rng.randint(10, 34))
        for name in helpers:
            add(f"{name}: {title}", ws, cat, surface, host, start + timedelta(minutes=6), rng.randint(5, 14), root, name)
    return ids


def _dictation(audit: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    def vocab(term: str, sounds: str, hits: int, sample: str) -> Dict[str, Any]:
        return {"term": term, "soundsLike": sounds, "hits": hits, "source": "recent-dictations", "reason": f"Repeated {hits}× in recent dictations; not yet in shared vocabulary.", "sample": sample}

    audit["days"] = 14
    audit["summary"].update(healthScore=90, parityPct=92, parityAligned=False, dictationsScanned=412, promptsScanned=186, p50Ms=310, p90Ms=640, aiAgentSharePct=71.4, medianWords=17, shortPct=22.6, longPct=18.9, vocabCount=38, replacementsCount=14, modesCount=3, transformsCount=5, runOnCount=2, stutterCount=6, fillerCount=31, missingQCount=12, selfCorrectionCount=9, newVocabCount=3, newReplCount=2, skillsWiredCount=6)
    audit["topApps"] = [{"app": a, "count": c, "pct": round(c / 4.12, 1)} for a, c in (("antigravity", 241), ("notes", 66), ("claude", 53), ("mail", 34), ("browser", 18))]
    good = {"vocab_populated": "38 terms", "filler_words_on": "ON", "transforms_loaded": "5 transforms"}
    for check in audit["hygieneChecks"]:
        if check["id"] in good:
            check.update(ok=True, value=good[check["id"]])
        if check["id"] == "modes_configured":
            check.update(ok=False, value="Not on studio-win")
    host = {**audit["parity"]["hosts"][0], "host": "studio-mac", "os": "darwin", "version": "1.8.2", "channel": "stable", "model": "parakeet-v3", "sound": "Soft (40%)", "vocabBoost": "medium", "vocabCount": 38, "replacementsCount": 14, "modesCount": 3, "transformsCount": 5, "historyCount": 268, "fillerWords": True}
    audit["parity"].update(peersChecked=1, parityPct=92, aligned=False, hosts=[host, {**host, "host": "studio-win", "os": "windows", "vocabCount": 36, "modesCount": 2, "historyCount": 144}])
    audit["parity"]["diffs"] = [
        {"peer": "studio-win", "field": "vocabulary", "label": "Shared Vocabulary", "severity": "medium", "local": "38 terms", "remote": "36 terms", "detail": "studio-win is missing Sunroom and SQLite."},
        {"peer": "studio-win", "field": "dictation_processing", "label": "Replacements & Modes", "severity": "high", "local": "14 repl · 3 modes", "remote": "14 repl · 2 modes", "detail": "The AI Agents mode is not on studio-win."},
    ]
    audit["vocabSuggestions"] = [
        vocab("Sunroom", "sun room", 14, "Open the sun room project and run the replay test"),
        vocab("SQLite", "sequel light", 7, "Does sequel light full text search handle prefixes"),
        vocab("Lamport", "lamb port", 3, "Switch the ordering to lamb port clocks"),
    ]
    audit["replacementSuggestions"] = [
        {"matchedPhrase": "sub-agent", "output": "subagent", "hits": 5, "reason": "Normalize hyphenated 'sub-agent'", "sample": "Have a sub-agent read the logs first"},
        {"matchedPhrase": "work-flow", "output": "workflow", "hits": 3, "reason": "Normalize hyphenated 'work-flow'", "sample": "Turn this into a work-flow we can reuse"},
    ]
    hits = {"council": 9, "research": 12, "wrap": 15, "browser": 4, "boost": 3, "atlas": 2}
    for item in audit["skillOpportunities"]:
        item["spokenHits"] = hits.get(item["skill"], 0)
        item["hexWired"] = item["skill"] in hits
    audit["skillOpportunities"].sort(key=lambda s: (-s["spokenHits"], s["skill"]))
    audit["runOnExamples"] = [{"words": 47, "snippet": "So I want the notes screen to load from the log and also keep the reminders in order and then check the old phone…"}, {"words": 38, "snippet": "Look at the greenhouse sensor and tell me if it is the battery or the signal or something else entirely…"}]
    audit["coachingTips"] = [
        {"severity": "high", "title": "Two settings differ between your computers", "detail": "Click 'Sync Hex Parity Across Mesh' to copy the vocabulary and modes to studio-win."},
        {"severity": "medium", "title": "3 new candidate terms discovered from recent prompts", "detail": "Review them below and click '+ Add Vocab'."},
        {"severity": "low", "title": "12 questions lacked a trailing '?'", "detail": "The question-mark transform now fixes these on its own."},
    ]
    audit["weeklyHistory"] = [{"ts": iso(now - timedelta(days=7 * (7 - i))), "healthScore": h, "parityPct": 84 + i, "vocabCount": 20 + i * 2, "dictationsScanned": 300 + i * 14, "p50Ms": 390 - i * 10, "newVocabCount": 7 - i // 2, "newReplCount": 4 - i // 3} for i, h in enumerate((61, 64, 70, 72, 78, 85, 88, 90))]
    return audit


def _omni_files(home: Path, now: datetime) -> None:
    """Three voice sessions, in the format the voice assistant writes."""
    root = home / ".local/state/omni/transcripts"
    root.mkdir(parents=True)
    turns = [
        ("YOU", "Open the sunroom notes and read me the last decision", False, {}),
        ("TOOL_RESULT", "open_window notes: ok", False, {"ok": True, "ms": 420}),
        ("OMNI", "The last decision was to keep reminders on the phone and sync them when it is charging.", False, {}),
        ("YOU", "No, wait, wrong window, I meant the shared one", True, {}),
        ("TOOL_RESULT", "click_target timed out after 4000 ms: the window moved", True, {"ok": False, "ms": 4000}),
        ("HELIUM-DONE", "Compared both notes. The shared one adds a rule for old phones.", False, {"ms": 5200}),
        ("OMNI", "Found it. The shared note adds one rule: skip photos on old phones.", False, {}),
    ]
    for n in range(3):
        start = now - timedelta(days=2 - n, hours=3)
        rows = []
        for i in range(21 - n * 4):
            tag, text, friction, meta = turns[(i + n) % len(turns)]
            at = start + timedelta(seconds=i * 9)
            rows.append(json.dumps({"ts": at.timestamp(), "time": at.strftime("%H:%M:%S"), "tag": tag, "text": text, "friction": friction, "meta": meta}))
        path = root / f"session-{start:%Y%m%d-%H%M%S}.jsonl"
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        os.utime(path, (start.timestamp(), start.timestamp()))
    queue = home / ".config/omni/review-queue.json"
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.write_text(json.dumps({"items": [
        {"id": "Q001", "kind": "rule", "title": "Name the window before clicking", "good_behavior": "Say which window you are about to click when two have the same title.", "bad_behavior": "Clicked the private note instead of the shared one.", "area": "mouse", "priority": "P1"},
        {"id": "Q002", "kind": "todo", "title": "Shorter answers while driving", "good_behavior": "Keep replies under two sentences when the phone reports driving.", "bad_behavior": "", "area": "voice", "priority": "P2"},
    ]}), encoding="utf-8")


def _omni(srv: Server) -> Dict[str, Any]:
    for kind, title, good, bad, area, priority in (
        ("rule", "Read numbers digit by digit", "Read codes and phone numbers one digit at a time.", "Read 4417 as four thousand.", "voice", "P1"),
        ("rule", "Wait for the page before typing", "Check that the field has focus, then type.", "Typed into the search bar of the old page.", "browser", "P1"),
        ("bug", "Greenhouse chart opens off screen", "Open new windows on the monitor in use.", "The chart opened on the closed laptop.", "screen", "P2"),
        ("todo", "Learn the word Lamport", "Add it to the glossary with its sound-alikes.", "", "voice", "P3"),
    ):
        srv.call("atlas_omni_studio", action="add_note", kind=kind, title=title, good_behavior=good, bad_behavior=bad, area=area, priority=priority)
    for term, aliases in (("Sunroom", "sun room"), ("SQLite", "sequel light"), ("Lamport", "lamb port")):
        srv.call("atlas_omni_studio", action="add_glossary", term=term, aliases=aliases)
    return srv.call("atlas_omni_studio", action="status")["omniStudio"]


def _system(inventory: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """Keep the plugin list; the rest would describe the computer that ran this script, so it is invented."""
    def tool(name: str, category: str, description: str, hotkey: str = "", **more: Any) -> Dict[str, Any]:
        return {"id": f"bin:user:{name}", "name": name, "scope": "user", "category": category, "description": description, "path": f"~/.local/bin/{name}", "symlinkTarget": "", "runCmd": f"{name} --help", "hotkey": hotkey, **more}

    def unit(name: str, kind: str, state: str, description: str, **more: Any) -> Dict[str, Any]:
        return {"id": f"{'tmr' if kind == 'timer' else 'svc'}:{name}", "name": name, "kind": kind, "state": state, "description": description, "runCmd": f"systemctl --user status {name}", **more}

    inventory["binaries"] = [
        tool("sunroom-sync", "Fleet & Sync", "Push and pull the shared notes between both computers.", "SUPER + S", aliases=["ssync"]),
        tool("replay-bench", "System", "Replay a day of edits and time the merge."),
        tool("say", "Audio & Sonos", "Speak a sentence on the kitchen speaker."),
        tool("old-backup", "System", "Copy notes to the external disk.", deprecatedBy="sunroom-sync"),
        tool("phone-shot", "Pixel & Mobile", "Take a screenshot of the phone.", "SUPER + P"),
    ]
    inventory["apps"] = [{"id": f"app:{n.lower()}", "name": n, "scope": "user", "category": "App", "description": d, "runCmd": n.lower(), "desktopId": n.lower(), "path": ""} for n, d in (("Notes", "Shared notes and reminders"), ("Browser", "Web browser"), ("Terminal", "Terminal"))]
    inventory["services"] = [
        unit("sunroom-sync.service", "service", "running", "Shared notes sync", memoryCurrentMb=48.2, result="success"),
        unit("greenhouse-logger.service", "service", "failed", "Greenhouse sensor logger", memoryPeakMb=31.5, result="exit-code", execMainStatus=1),
        unit("cortex-dream.timer", "timer", "waiting", "Nightly memory tidy-up", nextElapse=(now + timedelta(hours=11)).strftime("%Y-%m-%d %H:%M")),
    ]
    inventory["failedTriage"] = [{"unit": "greenhouse-logger.service", "cause": "The sensor's USB port was not there at start", "remediation": "Reset the unit once the sensor is plugged in.", "safeAction": "reset_failed"}]
    binaries, services = inventory["binaries"], inventory["services"]
    inventory["summary"].update(
        os="linux", binaryCount=len(binaries), userBinaryCount=len(binaries), systemBinaryCount=0, collapsedAliasCount=1, appCount=3, serviceCount=2, timerCount=1,
        failedServiceCount=1, failedServiceNames=["greenhouse-logger.service"], totalCount=len(binaries) + 3 + len(services), binaryCategories=sorted({b["category"] for b in binaries}),
    )
    return inventory


def build(home: Path) -> Dict[str, Any]:
    now, rng = datetime.now(timezone.utc).replace(microsecond=0), random.Random(8)
    _install_catalog(home)
    mesh = home / ".config/antigravity-mesh"
    mesh.mkdir(parents=True)
    (mesh / "peers.json").write_text(json.dumps({"self": "studio-mac", "peers": {}}), encoding="utf-8")
    with Server("command", home) as srv:
        srv.call("atlas_token_burn")  # creates the token tables
        atlas = srv.call("open_command_deck")
    _omni_files(home, now)
    db = sqlite3.connect(next((home / ".config/command-deck").glob("analytics*.db")))
    _usage(db, atlas, rng, now)
    ids = _tokens(db, rng, now)
    db.commit()
    db.close()
    with Server("command", home) as srv:
        dictation = srv.call("atlas_dictation_audit", action="status")
        omni = _omni(srv)
        shortcuts = srv.call("atlas_shortcuts", action="summary")
        system = srv.call("atlas_system_inventory", action="summary")
        details = {
            "ruleDiet": srv.call("atlas_jit_manage", action="rule_diet_audit")["ruleDiet"],
            "cacheForensics": srv.call("atlas_token_burn", action="cache_forensics")["cacheForensics"],
            "harnessAdvisor": srv.call("atlas_token_burn", action="harness_advisor")["harnessAdvisor"],
        }
        atlas = srv.call("open_command_deck")
        analytics = {}
        for host in ["all", *HOSTS]:
            for days in (0, 30, 7):
                analytics[f"{host}|{days}"] = srv.call("atlas_analytics", days=days, host=host)["analytics"]
        burn = {}
        for host in ["all", *HOSTS]:
            for surface in ["all", "app", "cli", "ide"]:
                for key, window in WINDOWS.items():
                    if host == "all" or surface == "all":
                        burn[f"{host}|{surface}|{key}"] = srv.call("atlas_token_burn", host=host, surface=surface, top_n=8, **window)["tokenBurn"]
        shown = {row["cid"] for tb in burn.values() for name in ("topSessions", "topTrees") for row in tb[name]}
        sessions = {cid: srv.call("atlas_token_burn", action="session", conversation_id=cid)["sessionDetail"] for cid in ids if cid in shown}
        schemas = {f"{s['server']}/{t['name']}": json.loads((home / ".gemini/antigravity/mcp" / s["server"] / f"{t['name']}.json").read_text(encoding="utf-8")) for s in atlas["mcpServers"] for t in s["tools"]}
        texts = {}
        for kind, rows in (("skill", atlas["skills"]), ("rule", atlas["rules"]), ("hook", atlas["hooks"])):
            for row in rows:
                target = row["name"] if kind == "skill" else row["path"]
                texts[f"{kind}:{target}"] = srv.call("atlas_inspect", kind=kind, target=target)
    icons = atlas["icons"]
    for reply in (shortcuts, system):
        for key, icon in reply["icons"].items():
            icons.setdefault(key, icon)
    atlas["omniStudio"], atlas["shortcutsAtlas"] = omni, shortcuts["shortcutsAtlas"]
    atlas["systemInventory"] = _system(system["systemInventory"], now)
    atlas["dictationAudit"] = _dictation(dictation["audit"], now)
    atlas["hexAnnotate"], atlas["sayItOnce"] = dictation["hexAnnotate"], dictation["sayItOnce"]
    atlas["hexAnnotate"].update(captureCount=1, captures=[{
        "id": "cap-0001", "bundleName": "cap-0001.hexannotation", "bundlePath": "~/.local/share/hex/annotations/cap-0001.hexannotation", "createdAtMs": int((now - timedelta(hours=20)).timestamp() * 1000),
        "durationMs": 14200, "app": "Notes", "markCount": 2, "strokeCount": 2, "wordCount": 24, "routingDecision": {}, "thumbnailDataUri": "",
        "marks": [{"id": "m1", "kind": "circle", "time_s": 3.1, "end_s": 3.9, "description": "The reminder button", "frame": ""}, {"id": "m2", "kind": "arrow", "time_s": 8.4, "end_s": 9.0, "description": "Move it next to the title", "frame": ""}],
        "summaryExcerpt": "Move the reminder button next to the title so a thumb can reach it on the old phone.",
    }])
    atlas["sayItOnce"].update(bundleCount=1, bundles=[{
        "id": "slip-sunroom", "kind": "voice_slip", "title": '"sun room" → "Sunroom"', "signalCount": 14, "source": "post-edit", "lanes": ["hex", "quickjs_tdd"],
        "hexAction": {"mode": "vocab", "term": "Sunroom", "soundsLike": "sun room", "matchedPhrase": "sun room", "output": "Sunroom"}, "omniAction": None, "autoRouteAction": None,
        "quickjsSpec": {"pattern": r"\bsun\s+room\b", "replacement": "Sunroom", "positiveInput": "Check sun room right now.", "positiveExpected": "Check Sunroom right now.", "negativeInput": "Check the regular system output right now."},
        "tddVerified": False, "rationale": "Seen 14 times in recent dictations.",
    }])
    atlas.update(details, platform="linux")
    atlas.pop("tokenBurn")
    atlas.pop("analytics")
    return {"atlas": atlas, "analytics": analytics, "burn": burn, "sessions": sessions, "schemas": schemas, "texts": texts}
