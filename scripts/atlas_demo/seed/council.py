"""Synthetic Council ledger: invented decisions for an invented household-energy app called Sunroom."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

from harness import Server

WS = "sunroom-app"


def d(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def seat(key: str, s1: str, c1: int, s2: str, c2: int, thesis: str, premortem: str, attack: str, concession: str, flip: str, borda: float, ranks: List[str], assumptions: List[str], fam: str = "gemini", label: str = "", kind: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "seat_key": key, "status": "r2_done", "borda_score": borda, "model_family": fam,
        "r1_stance": s1, "r1_confidence": c1, "r1_conf_low": c1 - 11, "r1_conf_high": min(97, c1 + 8),
        "r1_thesis": thesis, "r1_premortem": premortem, "r1_assumptions": assumptions,
        "r2_stance": s2, "r2_confidence": c2, "r2_conf_low": c2 - 8, "r2_conf_high": min(98, c2 + 6),
        "r2_rankings": ranks, "r2_strongest_attack": attack, "r2_concession": concession, "r2_flip_condition": flip,
    }
    if label:
        out["seat_label"] = label
    if kind:
        out["seat_kind"] = kind
    return out


def _sync_decision() -> Dict[str, Any]:
    return dict(
        session_id="CNL-DEMO-0004",
        title="Offline sync for Sunroom: event log or full CRDT?",
        verdict_headline="Ship an append-only event log with last-writer-wins per field, and keep a CRDT for shared notes only.",
        verdict_stance="APPROVE_WITH_GATES", confidence=86, consensus_ratio="5/6",
        door_type="hybrid", topology="two_house", engine="bicameral",
        runner_up_steelman="A full CRDT removes every merge rule we would otherwise write by hand, and two mature libraries already exist. If shared editing grows beyond notes, it becomes the cheaper choice.",
        minority_dissent_md="**Protected dissent (`contrarian`):** Per-field last-writer-wins silently drops one of two edits made on a plane. If more than 1 in 200 merges loses a field, stop and move schedules to the CRDT as well.",
        moderator_cruxes=["How often do two people really edit the same schedule while both are offline?", "Is a 40 KB library worth it for one screen?"],
        research_session_ids=["DR-DEMO-0003"],
        execution_plan_md="1. **Week 1:** write every change to an `events` table, still read from the old one.\n2. **Week 2:** replay events on a second device and compare the results.\n3. **Week 3:** turn on sync for 5% of test households.\n4. **Gate:** no field loss in 10,000 simulated merges before going further.",
        review_date=d(28), tags="sync,offline,architecture",
        seats=[
            seat("architect", "APPROVE", 78, "APPROVE_WITH_GATES", 86, "An append-only log keeps one source of truth, and any view can be rebuilt from it.", "The log grows without a compaction rule and slows first launch.", "A CRDT everywhere makes simple settings as hard to debug as shared text.", "Accepted a CRDT for notes, where order matters.", "Replay takes more than 2 seconds for a one-year household.", 0.82, ["Brief 3", "Brief 1", "Brief 5"], ["Most edits come from one person", "Events stay under 300 bytes"]),
            seat("operator", "APPROVE", 81, "APPROVE", 88, "Two people can build and support this in three weeks with tools we already run.", "We skip the replay comparison to hit a date.", "The CRDT plan needs a migration we cannot roll back.", "Agreed to hold the 5% stage for a full week.", "The replay check finds more than one mismatch per 1,000.", 0.74, ["Brief 1", "Brief 3", "Brief 2"], ["No new server is needed"]),
            seat("contrarian", "PIVOT", 72, "PIVOT", 76, "Last-writer-wins loses data by design. We are choosing which edits to throw away.", "A family loses a medication reminder and never finds out why.", "Nobody has measured how often households edit offline together.", "Accepted the log if losses are counted and shown.", "Measured field loss stays under 1 in 200 merges.", 0.88, ["Brief 5", "Brief 3", "Brief 1"], ["Conflicts are more common in shared homes"]),
            seat("auditor", "DEFER_FOR_TEST", 64, "APPROVE_WITH_GATES", 83, "The conflict rate is the whole question and we only have a guess.", "We quote a benchmark from a different kind of app.", "Two briefs cite the same blog post as separate evidence.", "Moved to approve once the 10,000-merge simulation became a gate.", "The simulation cannot reproduce real edit timing.", 0.79, ["Brief 3", "Brief 5", "Brief 4"], ["Test households behave like real ones"]),
            seat("advocate", "APPROVE", 74, "APPROVE_WITH_GATES", 82, "People forgive a slow sync. They do not forgive a missing entry.", "The conflict message uses words nobody outside the team knows.", "Silent resolution is worse than a clear question.", "Agreed that asking on every conflict would be tiring.", "Testers cannot say what happened after a merge.", 0.71, ["Brief 3", "Brief 2", "Brief 1"], ["A short notice is enough"]),
            seat("claude-falsifier", "APPROVE_WITH_GATES", 77, "APPROVE_WITH_GATES", 85, "The design holds if clocks are not trusted for ordering.", "One phone with a wrong clock wins every conflict for a day.", "Every brief assumed device clocks are correct.", "None needed; the logical-clock gate was adopted.", "Logical clocks fail the skewed-clock test.", 0.91, ["Brief 5", "Brief 1", "Brief 3"], ["Phones report wrong times more often than expected"], fam="claude", label="Claude Falsifier (Prosecutor)", kind="claude"),
        ],
        evidence=[
            {"uid": "EV-001", "source_kind": "local_code", "title": "Current write path", "claim": "All 14 writes to schedules already pass through one function.", "verification": "verified", "citation": "app/store/schedule.py"},
            {"uid": "EV-002", "source_kind": "deep_research", "title": "Offline edit study", "claim": "Test households made overlapping offline edits in 0.4% of sessions.", "verification": "partial", "citation": "DR-DEMO-0003, claim 2"},
            {"uid": "EV-003", "source_kind": "tie_breaker", "title": "Replay timing", "claim": "Replaying one year of events took 0.6 seconds on a five-year-old phone.", "verification": "verified", "citation": "bench/replay_year.py"},
            {"uid": "EV-004", "source_kind": "deep_research", "title": "Counter-evidence: clock skew", "claim": "3 of 40 test phones were more than two minutes off.", "verification": "contested", "citation": "DR-DEMO-0003, claim 4"},
        ],
        fault_lines=[
            {"topic": "May a merge drop an edit without telling anyone?", "side_a_seats": "Operator, Architect", "side_a_position": "Yes, if it is rare and logged.", "side_b_seats": "Red-Team, Advocate", "side_b_position": "No. A lost reminder can matter.", "arbiter_ruling": "Show a one-line notice with an undo for 7 days.", "severity": "high", "resolved": True},
            {"topic": "Trust device clocks for ordering?", "side_a_seats": "Operator", "side_a_position": "Good enough in practice.", "side_b_seats": "Claude Falsifier, Evidence", "side_b_position": "Not with 3 of 40 phones wrong.", "arbiter_ruling": "Use logical clocks from the first release.", "severity": "critical", "resolved": True},
        ],
        kill_criteria=[
            {"kind": "go_gate", "owner_seat": "auditor", "condition_text": "10,000 simulated merges lose no field.", "mitigation_text": "Move the failing field type to the CRDT.", "verify_cmd": "python3 -m unittest tests.test_merge -v", "status": "passed"},
            {"kind": "go_gate", "owner_seat": "claude-falsifier", "condition_text": "A phone with a clock 10 minutes fast does not win every conflict.", "mitigation_text": "Order by logical clock, then device id.", "verify_cmd": "python3 -m unittest tests.test_clock_skew -v", "status": "armed"},
            {"kind": "dissent_trigger", "owner_seat": "contrarian", "condition_text": "More than 1 in 200 real merges loses a field.", "mitigation_text": "Stop the rollout and reopen this decision.", "verify_cmd": "python3 tools/merge_report.py --max-loss 0.005", "status": "armed"},
            {"kind": "premortem", "owner_seat": "architect", "condition_text": "The event log passes 50 MB on any test device.", "mitigation_text": "Compact events older than 90 days into a snapshot.", "verify_cmd": "", "status": "mitigated"},
        ],
        forecasts=[
            {"event_text": "Sync reaches every test household by the review date.", "probability": 0.72, "conf_low": 0.55, "conf_high": 0.84, "horizon_date": d(28)},
            {"event_text": "Fewer than 5 support messages mention a missing entry in the first month.", "probability": 0.8, "conf_low": 0.66, "conf_high": 0.9, "horizon_date": d(40)},
            {"event_text": "The replay check stays under 1 second on every test phone.", "probability": 0.9, "conf_low": 0.8, "conf_high": 0.96, "horizon_date": d(7)},
        ],
    )


def _small(sid: str, title: str, headline: str, stance: str, conf: int, ratio: str, door: str, tags: str, topo: str, fcs: List[Any], gates: List[Any], flip: bool, review: int, runner: str, plan: str, evidence: List[Any]) -> Dict[str, Any]:
    lines = {
        "architect": ("The boundary is clean and can be tested on its own.", "Two owners each think the other maintains it."),
        "operator": ("It can ship this week and be undone in an hour.", "The undo step is never rehearsed."),
        "contrarian": ("The cost is hidden in upkeep, not in the build.", "In six months nobody remembers why this exists."),
        "auditor": ("The numbers are ours and can be repeated.", "The sample is too small to show the slow cases."),
    }
    seats = []
    for i, (key, (thesis, pre)) in enumerate(lines.items()):
        first = "REJECT" if key == "contrarian" and stance != "REJECT" else stance
        second = stance if flip or key != "contrarian" else first
        seats.append(seat(key, first, conf - 9 + i * 3, second, conf - 2 + i, thesis, pre, "The other option has the same weakness and costs more.", "Accepted the review date as a safeguard.", "The first gate fails.", 0.6 + i * 0.08, ["Brief 2", "Brief 1", "Brief 3"], ["Usage stays near today's level"]))
    return dict(
        session_id=sid, title=title, verdict_headline=headline, verdict_stance=stance, confidence=conf, consensus_ratio=ratio,
        door_type=door, topology=topo, engine="run_workflow", runner_up_steelman=runner, execution_plan_md=plan,
        minority_dissent_md="" if flip else "**Protected dissent (`contrarian`):** the upkeep cost was never put in numbers.",
        review_date=d(review), tags=tags, seats=seats, evidence=evidence,
        kill_criteria=[{"kind": k, "owner_seat": o, "condition_text": c, "mitigation_text": m, "verify_cmd": v, "status": s} for k, o, c, m, v, s in gates],
        forecasts=[{"event_text": t, "probability": p, "horizon_date": d(h), **({"outcome": o} if o is not None else {})} for t, p, h, o in fcs],
    )


def _others() -> List[Any]:
    ev = lambda t, c, v, cite: {"source_kind": "local_code", "title": t, "claim": c, "verification": v, "citation": cite}  # noqa: E731
    return [
        ("swarm", 9, _small("CNL-DEMO-0003", "Charge for Sunroom: subscription or one-time price?", "Sell a one-time licence with optional paid sync. Do not put reminders behind a subscription.", "OPTION_B", 74, "3/4", "type2_reversible", "pricing,product", "tribunal",
            [("At least 6% of testers choose paid sync.", 0.55, 35, None), ("Refund requests stay under 3%.", 0.85, 35, None)],
            [("go_gate", "advocate", "Every reminder still works after paid sync ends.", "Keep reminders local.", "python3 -m unittest tests.test_expired_sync", "passed"), ("kill_criterion", "operator", "Paid sync costs more to run than it earns for two months.", "Raise the price or cap attachments.", "", "armed")], False, 35,
            "A subscription gives steady income and simpler support, and most rivals already trained people to expect it.", "1. Add the licence check.\n2. Test expiry on three phones.\n3. Announce the price to testers first.", [ev("Running cost", "Sync costs about $0.11 per household each month.", "verified", "ops/cost_model.csv")])),
        ("standard", 24, _small("CNL-DEMO-0002", "Replace the hosted search service with SQLite FTS5", "Move search onto the device with SQLite FTS5 and drop the hosted service.", "APPROVE", 91, "4/4", "type2_reversible", "search,sqlite,cost", "roundtable",
            [("Median search stays under 30 ms.", 0.92, -3, 1), ("Nobody asks for typo tolerance in the first month.", 0.6, -1, 0)],
            [("go_gate", "auditor", "Median search under 30 ms with 50,000 entries.", "Add a prefix index.", "python3 bench/search.py --rows 50000", "passed")], True, 12,
            "The hosted service handles typos well and needs no index work on the phone.", "1. Build the index on first launch.\n2. Compare results with the hosted service for a week.\n3. Turn the service off.", [ev("Search timing", "FTS5 answered in 11 ms (median) with 50,000 entries.", "verified", "bench/search.py")])),
        ("quick", 47, _small("CNL-DEMO-0001", "Drop support for phones older than six years?", "Not yet. 7% of test households still use one, and the work saved is about two days a month.", "REJECT", 83, "4/4", "type1_irreversible", "platform,support", "triad_vote",
            [("Older phones fall under 5% of households by now.", 0.7, -10, 1), ("Supporting them costs under 3 days a month.", 0.75, -10, 1)],
            [("kill_criterion", "operator", "Older phones fall under 3% of households.", "Announce the end date 90 days ahead.", "python3 tools/device_share.py --older-than 6y", "armed")], True, -4,
            "Dropping them removes the slowest test run and two workarounds in the drawing code.", "1. Keep the current minimum version.\n2. Check the share again next quarter.", [ev("Device share", "7% of test households use a phone older than six years.", "verified", "tools/device_share.py")])),
    ]


ARTIFACT = """# {title}

**Ruling:** {verdict_headline}

**Confidence:** {confidence}% · **Consensus:** {consensus_ratio} · **Review:** {review_date}

## Why this option

The panel compared the options blind, then argued against each other's strongest points.
The ruling keeps the choice reversible for as long as possible.

## Best case for the runner-up

{runner_up_steelman}

## Plan

{execution_plan_md}

## Dissent

{minority_dissent_md}

_Synthetic decision written for the public demo._
"""


def build(home: Path) -> Dict[str, Any]:
    with Server("council", home) as srv:
        items = [("deep", 0, _sync_decision())] + _others()
        artifacts: Dict[str, Any] = {}
        for tier, _age, rec in items:
            srv.call("council_session_upsert", session_id=rec["session_id"], title=rec["title"], question=rec["title"], workspace=WS, tier=tier, engine=rec["engine"], topology=rec["topology"], phase="convened")
            srv.call("council_record_verdict", **rec)
            artifacts[rec["session_id"]] = {
                "exists": True, "resolved_path": f"~/Reports/{rec['session_id']}.md", "file_uri": "",
                "content": ARTIFACT.format(**{**rec, "minority_dissent_md": rec["minority_dissent_md"] or "None recorded."}),
            }
        srv.call("council_decision_update", session_id="CNL-DEMO-0002", cortex_logged=True, cortex_memory_id=3, outcome_notes="Search is faster and the hosted bill is gone. Two people asked for typo tolerance.", outcome_verdict="right")
        db = next(home.rglob("*.db"))
        con = sqlite3.connect(db)
        for _tier, age, rec in items:
            con.execute("UPDATE sessions SET created_at=datetime('now', ?), updated_at=datetime('now', ?) WHERE id=?", (f"-{age} days", f"-{age} days", rec["session_id"]))
        con.commit()
        con.close()
        boot = srv.call("council_ui_bootstrap", session_id="CNL-DEMO-0004")
        bundles = {}
        for _tier, _age, rec in items:
            b = srv.call("council_ui_session", session_id=rec["session_id"])
            b = b.get("bundle", b)
            b["session"]["artifact_path"] = artifacts[rec["session_id"]]["resolved_path"]
            bundles[rec["session_id"]] = b
    boot["active_bundle"] = None
    return {"bootstrap": boot, "bundles": bundles, "artifacts": artifacts}
