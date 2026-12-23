"""Synthetic Research ledger. Every source is an invented page on a reserved example domain."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

from harness import Server


def d(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def track(key: str, label: str, role: str, lane: str, q: str, found: str, primary: int, used: int = 6, gaps: Any = ()) -> Dict[str, Any]:
    return {"track_key": key, "track_label": label, "role_kind": role, "tool_lane": lane, "status": "done", "sub_question": q, "budget_used": used, "budget_max": 10, "findings_summary": found, "primary_sources_found": primary, "gaps": list(gaps)}


def source(key: str, title: str, url: str, tier: str, fetch: str, age: int, quote: str, rel: str = "high") -> Dict[str, Any]:
    return {"track_key": key, "title": title, "url": url, "source_tier": tier, "fetch_method": fetch, "published_date": d(-age), "retrieved_date": d(0), "reliability": rel, "quote_excerpt": quote}


def claim(key: str, text: str, cat: str, ver: str, conf: int, quote: str, urls: List[str], tier: str, note: str, flips: str, laundering: bool = False, ctype: str = "empirical", ent: str = "entailed") -> Dict[str, Any]:
    return {"track_key": key, "claim_text": text, "category": cat, "verification": ver, "confidence": conf, "evidence_quote": quote, "source_urls": urls, "source_tier": tier, "as_of_date": d(0), "laundering_flag": laundering, "entailment": ent, "falsifying_condition": flips, "claim_type": ctype, "raw_probability": conf / 100, "auditor_note": note, "hypothesis_ids": ["H1"]}


LAB = "https://sync-lab.example.org/offline-households"
CLOCK = "https://devices.example.net/clock-drift-report"
SPEC = "https://docs.example.com/eventlog/ordering"
BLOG = "https://blog.example.com/crdt-10x-faster"
BENCH = "https://bench.example.org/replay-2026"
PAPER = "https://papers.example.edu/merge-loss"


def _sync(sid: str, parent: str = "") -> Dict[str, Any]:
    old = not parent
    claims = [
        claim("spec", "An append-only log with logical clocks gives every device the same order without a central server.", "architecture", "verified", 94, "All replicas that hold the same events derive the same order.", [SPEC], "primary", "Read on the specification page itself.", "Two devices with the same events show a different order."),
        claim("field", "Households made overlapping offline edits in 0.4% of sessions." if not old else "Households made overlapping offline edits in about 1% of sessions.", "metric", "corroborated" if not old else "single_source", 84 if not old else 61, "Overlapping offline edits: 0.4% of 18,200 sessions." if not old else "Roughly one in a hundred sessions.", [LAB, PAPER] if not old else [LAB], "academic", "Two independent studies agree within 0.2 points." if not old else "One pilot study with 30 homes.", "A larger study finds more than 2%."),
        claim("bench", "Replaying one year of events takes under a second on a five-year-old phone.", "benchmark", "verified", 91, "Median 0.61 s, slowest 0.88 s, 40 runs.", [BENCH], "primary", "Repeated locally with the same result.", "Any test phone takes longer than 1 second."),
    ]
    if not old:
        claims += [
            claim("skeptic", "3 of 40 test phones had clocks more than two minutes wrong, so device time cannot order events.", "counter_evidence", "contested", 72, "7.5% of devices drifted beyond 120 seconds.", [CLOCK], "secondary", "Real effect, but the sample is small.", "A sample of 500 phones shows under 1%."),
            claim("audit", "The claim that full CRDTs are ten times faster comes from one vendor chart repeated by three blogs.", "counter_evidence", "refuted", 88, "Chart leaves out load time.", [BLOG], "secondary", "Laundering caught: three posts, one origin.", "An independent test repeats the result.", laundering=True, ent="overstated"),
        ]
    sources = [
        source("spec", "Event ordering, specification section 4", SPEC, "primary", "primary_read", 120, "All replicas that hold the same events derive the same order."),
        source("field", "Offline habits in 240 households", LAB, "academic", "academic_api", 200, "Overlapping offline edits: 0.4% of 18,200 sessions."),
        source("bench", "Replay benchmark, raw results", BENCH, "primary", "primary_read", 40, "Median 0.61 s, slowest 0.88 s, 40 runs."),
    ]
    if not old:
        sources += [
            source("field", "Measuring lost fields in three-way merges", PAPER, "academic", "academic_api", 330, "Overlap stayed between 0.3% and 0.5% in all cohorts."),
            source("skeptic", "Phone clock drift report", CLOCK, "secondary", "browser_read", 90, "7.5% of devices drifted beyond 120 seconds.", "medium"),
            source("audit", "Why CRDTs are 10x faster", BLOG, "community", "search_snippet", 400, "Ten times faster in our chart.", "low"),
        ]
    tracks = [
        track("spec", "Ordering specification", "primary_reader", "browser", "What does the log guarantee?", "The guarantee holds as long as every device shares logical clocks.", 1),
        track("field", "Household behaviour", "academic", "academic_api", "How often do people edit the same thing offline?", "Rare: 0.4% of sessions, steady across studies." if not old else "One pilot suggests about 1%.", 2 if not old else 1, 8),
        track("bench", "Replay speed", "empirical", "empirical_exec", "Is replay fast enough on old phones?", "Yes. The slowest of 40 runs took 0.88 seconds.", 1, 5),
    ]
    if not old:
        tracks += [
            track("skeptic", "Reasons this could fail", "skeptic", "search_web", "What breaks last-writer-wins?", "Wrong device clocks are the main risk.", 1, 9, ["Clock drift on more than 40 phones"]),
            track("audit", "Claim audit", "auditor", "hybrid", "Do the quotes support the claims?", "One popular speed claim traces back to a single vendor chart.", 0, 4),
        ]
    return dict(
        session_id=sid, title="Offline sync for small household apps" + (" (first pass)" if old else ""),
        executive_summary=("An append-only event log with logical clocks fits small household apps: overlapping edits are rare and replay is fast on old phones. The one real risk is trusting device clocks." if not old else "An event log looks workable, but the only number on real-world conflicts comes from a small pilot."),
        evidence_grade="A" if not old else "C", confidence=88 if not old else 63, as_of_date=d(0) if not old else d(-41), output_profile="decision", ttl_days=30,
        **({"parent_session_id": parent} if parent else {}),
        tags="sync,offline,mobile", enforce_grade_ceiling=False, tracks=tracks, sources=sources, claims=claims,
        conflicts=[{"topic": "Is last-writer-wins safe enough?", "position_a": "Yes: overlap is only 0.4% of sessions.", "sources_a": "Household study", "position_b": "No: a wrong clock can win every conflict.", "sources_b": "Clock drift report", "resolution": "Safe with logical clocks, not with device time.", "severity": "high", "resolved": True}] if not old else [],
        gaps=[{"question": "How far do phone clocks drift across 500 or more devices?", "reason": "The only report covers 40 phones.", "impact": "medium", "suggested_next_step": "Add a clock check to the next test build.", "status": "open"}, {"question": "Does replay stay fast after three years of use?", "reason": "The benchmark covers one year.", "impact": "low", "suggested_next_step": "Run the benchmark with 3x the events.", "status": "open"}],
    )


HEAT = "https://energy.example.org/heat-pump-field-trial"
MANUAL = "https://manuals.example.com/hp200/installation"
RATES = "https://rates.example.net/2026-tariffs"


def _heat() -> Dict[str, Any]:
    return dict(
        session_id="DR-DEMO-0002", title="Do heat-pump water heaters pay off in a cold garage?",
        executive_summary="In a garage that stays above 7 °C the unit uses about 60% less power than a standard tank. Below that it falls back to its heating rod and most of the saving disappears.",
        evidence_grade="B", confidence=79, as_of_date=d(-12), output_profile="fact_check", ttl_days=90, tags="energy,home", enforce_grade_ceiling=False,
        tracks=[track("trial", "Field trial data", "scout", "search_web", "What do homes measure?", "62 homes saw a 58 to 63% drop.", 1), track("manual", "Installation manual", "primary_reader", "browser", "What temperature does it need?", "Rated from 7 °C to 43 °C.", 1), track("skeptic", "Cold-weather cases", "skeptic", "search_web", "When does it fail?", "The rod takes over in cold rooms.", 1, 7)],
        sources=[source("trial", "Heat-pump water heater field trial", HEAT, "academic", "academic_api", 300, "Average use fell from 3,450 to 1,380 kWh a year."), source("manual", "HP200 installation manual", MANUAL, "primary", "primary_read", 500, "Operating range 7 °C to 43 °C."), source("skeptic", "Electricity tariffs 2026", RATES, "secondary", "browser_read", 60, "Average rate $0.19 per kWh.", "medium")],
        claims=[claim("trial", "Average use fell from 3,450 to 1,380 kWh a year across 62 homes.", "metric", "corroborated", 86, "Average use fell from 3,450 to 1,380 kWh a year.", [HEAT], "academic", "Checked against the data table.", "A larger trial shows under 40%."), claim("manual", "The heat pump only runs between 7 °C and 43 °C.", "fact", "verified", 97, "Operating range 7 °C to 43 °C.", [MANUAL], "primary", "Read in the manual.", "The maker publishes a wider range."), claim("skeptic", "At $0.19 per kWh the unit pays for itself in about four years.", "recommendation", "single_source", 62, "Average rate $0.19 per kWh.", [RATES], "secondary", "Depends heavily on the local rate.", "The local rate is under $0.12.", ctype="prescriptive", ent="overstated")],
        conflicts=[{"topic": "Is an unheated garage warm enough?", "position_a": "Yes, in most of the trial homes.", "sources_a": "Field trial", "position_b": "Not in places with long frosts.", "sources_b": "Installation manual", "resolution": "", "severity": "medium", "resolved": False}],
        gaps=[{"question": "How many winter hours is this garage below 7 °C?", "reason": "No local measurement.", "impact": "high", "suggested_next_step": "Log the temperature for two weeks.", "status": "open"}],
    )


def _forecast(con: sqlite3.Connection, sid: str, row: Dict[str, Any], age: int) -> None:
    n = con.execute("SELECT COUNT(*) FROM claim_forecasts").fetchone()[0] + 1
    resolved = age == 41
    con.execute(
        "INSERT INTO claim_forecasts(uid, session_id, claim_text, falsifying_condition, raw_probability, display_confidence, mode, source_tier, output_profile, horizon_date, resolution_state, outcome, resolution_source, brier_component, resolved_at, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now', ?),datetime('now'))",
        (f"FC-DEMO-{n}", sid, row["claim_text"], row["falsifying_condition"], row["raw_probability"], row["confidence"], "hybrid", row["source_tier"], "decision", d(45 - age),
         "resolved_true" if resolved else "pending", 1 if resolved else None, "exogenous_user" if resolved else "", round((1 - row["raw_probability"]) ** 2, 4) if resolved else None, d(-2) if resolved else "", f"-{age} days"),
    )


def build(home: Path) -> Dict[str, Any]:
    recs = [("deep", "hybrid", _sync("DR-DEMO-0001"), 41), ("quick", "web", _heat(), 12), ("deep", "hybrid", _sync("DR-DEMO-0003", "DR-DEMO-0001"), 0)]
    ids = [r[2]["session_id"] for r in recs]
    with Server("research", home) as srv:
        for tier, mode, rec, _age in recs:
            srv.call("research_session_upsert", session_id=rec["session_id"], title=rec["title"], question=rec["title"], workspace="sunroom-app", tier=tier, mode=mode, engine="run_workflow", phase="scoped", hypotheses=[{"id": "H1", "statement": "A simple design is good enough here.", "prior": 0.5}])
            srv.call("research_record_dossier", **rec)
        con = sqlite3.connect(next(home.rglob("*.db")))
        for *_x, rec, age in recs:
            for claim_row in rec["claims"][:1] if age != 12 else rec["claims"]:
                _forecast(con, rec["session_id"], claim_row, age)
            con.execute("UPDATE sessions SET created_at=datetime('now', ?), updated_at=datetime('now', ?) WHERE id=?", (f"-{age} days", f"-{age} days", rec["session_id"]))
        con.commit()
        con.close()
        boot = srv.call("research_ui_bootstrap", session_id="DR-DEMO-0003")
        out: Dict[str, Any] = {"bundles": {}, "packs": {}, "kg": {}, "diffs": {}, "artifacts": {}}
        for *_x, rec, _age in recs:
            sid = rec["session_id"]
            out["bundles"][sid] = srv.call("research_ui_session", session_id=sid)["bundle"]
            out["packs"][sid] = srv.call("research_ui_mutate", action="export_council_pack", session_id=sid)
            out["kg"][sid] = srv.call("research_ui_mutate", action="kg_preview", session_id=sid)
            for other in ids:
                if other != sid:
                    out["diffs"][f"{sid}|{other}"] = srv.call("research_ui_mutate", action="session_diff", session_id=sid, compare_session_id=other)
            lines = [f"# {rec['title']}", "", rec["executive_summary"], "", "## Claims", ""]
            lines += [f"- **{c['verification'].replace('_', ' ')}** ({c['confidence']}%): {c['claim_text']}" for c in rec["claims"]]
            lines += ["", "## Open questions", ""] + [f"- {g['question']}" for g in rec["gaps"]] + ["", "_Synthetic dossier written for the public demo. The sources do not exist._"]
            out["artifacts"][sid] = {"exists": True, "resolved_path": f"~/Reports/{sid}.md", "file_uri": "", "rung": "exact", "content": "\n".join(lines)}
        out["watchtower"] = srv.call("research_ui_mutate", action="run_watchtower", offline_only=True)
        out["repair"] = srv.call("research_ui_mutate", action="repair_paths")["repair"]
    boot["active_bundle"] = None
    boot["watchtower_alerts"] = []
    return {"bootstrap": boot, **out}
