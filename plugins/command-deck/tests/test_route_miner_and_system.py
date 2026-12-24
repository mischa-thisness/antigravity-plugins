#!/usr/bin/env python3
"""Wave 5 verification tests: 4-Tier System Atlas (alias collapse, failed units), Route Miner & Telemetry Insights."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import route_miner  # noqa: E402
import system_inventory  # noqa: E402
import telemetry_insights  # noqa: E402


class TestWave5SystemRouteMinerTelemetry(unittest.TestCase):
    def test_system_alias_collapse_omni_catalog_and_failed_unit_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            lbin = home / ".local" / "bin"
            lbin.mkdir(parents=True)

            # Create canonical binaries + aliases + legacy skydive
            for name in ("chrome-testing", "omni", "omni-notes", "fleetkm", "sovereign-skydive", "physproof-colab"):
                p = lbin / name
                p.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
                os.chmod(p, 0o755)
            # Symlink & .py twin aliases
            os.symlink(lbin / "chrome-testing", lbin / "agent-chrome")
            os.symlink(lbin / "chrome-testing", lbin / "agent_chrome")
            (lbin / "physproof-colab.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            os.chmod(lbin / "physproof-colab.py", 0o755)

            raw = system_inventory.collect_custom_binaries(home=home, extra_dirs=[lbin])
            collapsed, n_alias = system_inventory.collapse_binary_aliases(raw)
            self.assertEqual(n_alias, 3)
            by_name = {b["name"]: b for b in collapsed}
            self.assertIn("omni", by_name)
            self.assertEqual(by_name["omni"]["category"], "Omni Live")
            self.assertEqual(by_name["sovereign-skydive"].get("deprecatedBy"), "omni")
            self.assertEqual(set(by_name["chrome-testing"].get("aliases") or []), {"agent-chrome", "agent_chrome"})
            self.assertEqual(by_name["physproof-colab"].get("aliases"), ["physproof-colab.py"])

        # Mock systemctl output to test failed daemon surfacing & transient app-*.scope filtering
        def fake_run(cmd, **_kw):
            joined = " ".join(cmd)
            res = mock.MagicMock(returncode=0, stderr="")
            if "--type=service" in joined:
                res.stdout = (
                    "omni-morning-review.service loaded failed failed Omni Morning Audit\n"
                    "messagesd.service loaded active running Messages Mesh Daemon\n"
                    "app-transient-123.service loaded failed failed Transient App\n"
                )
            elif "--type=timer" in joined:
                res.stdout = "omni-morning-review.timer loaded active waiting Daily Omni Audit\n"
            elif "--type=scope" in joined:
                res.stdout = "app-chromium-999.scope loaded failed failed Chromium Scope\n"
            elif "show" in joined:
                res.stdout = (
                    "Id=omni-morning-review.service\nActiveState=failed\nSubState=failed\nResult=exit-code\nExecMainStatus=1\nMemoryPeak=52428800\n\n"
                    "Id=messagesd.service\nActiveState=active\nSubState=running\nResult=success\nExecMainStatus=0\nMemoryCurrent=20971520\n\n"
                )
            else:
                res.stdout = ""
            return res

        with mock.patch("system_inventory.platform.system", return_value="Linux"), \
             mock.patch("system_inventory.shutil.which", return_value="/usr/bin/systemctl"), \
             mock.patch("system_inventory.subprocess.run", side_effect=fake_run):
            svcs, transient = system_inventory.collect_background_services_detailed()
            svc_names = [s["name"] for s in svcs]
            self.assertIn("omni-morning-review.service", svc_names)
            self.assertEqual(svcs[0]["name"], "omni-morning-review.service")  # failed sorted first
            self.assertEqual(svcs[0]["state"], "failed")
            self.assertEqual(svcs[0]["execMainStatus"], 1)
            self.assertNotIn("app-transient-123.service", svc_names)
            t_names = {t["name"] for t in transient}
            self.assertIn("app-transient-123.service", t_names)
            self.assertIn("app-chromium-999.scope", t_names)

    def test_route_miner_3_signals_and_hard_collision_backtester(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_p = root / "analytics.db"
            broot = root / "brain"

            # Create 3 missed early SKILL.md reads for unrouted skill "sonos" + 5 unrelated prompts
            for i, utt in enumerate([
                "adjust sonos beam volume lower",
                "turn up sonos beam volume now",
                "change sonos beam night sound",
            ]):
                tdir = broot / f"conv-{i}" / ".system_generated" / "logs"
                tdir.mkdir(parents=True)
                lines = [
                    json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": f"<USER_REQUEST>{utt}</USER_REQUEST>"}),
                    json.dumps({"type": "TOOL_CALL", "name": "read_file", "arguments": {"Path": "/home/<user>/.gemini/config/plugins/sonos-bridge/skills/sonos/SKILL.md"}}),
                ]
                (tdir / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

            # Add 5 unrelated prompts (none mentioning "sonos beam")
            tdir_u = broot / "conv-unrelated" / ".system_generated" / "logs"
            tdir_u.mkdir(parents=True)
            (tdir_u / "transcript.jsonl").write_text(
                "\n".join(
                    json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": f"<USER_REQUEST>{txt}</USER_REQUEST>"})
                    for txt in [
                        "fix the python unit test failure",
                        "deploy docker container to proxmox",
                        "check my calendar schedule tomorrow",
                        "audit the firewall rules on openwrt",
                        "refactor the css grid layout",
                    ]
                ) + "\n",
                encoding="utf-8",
            )

            res = route_miner.run_deterministic_mining(
                db_path=db_p,
                brain_root=broot,
                routes_cfg={"enabled": True, "rules": []},
                max_collisions=1,
            )
            self.assertEqual(res["summary"]["missedEarlyReads"], 3)
            self.assertGreaterEqual(len(res["proposals"]), 1)
            prop = res["proposals"][0]
            self.assertEqual(prop["skill_name"], "sonos")
            self.assertLessEqual(prop["historical_collisions"], 1)
            self.assertGreaterEqual(prop["matched_positives"], 2)

            # Verify backtester strictly rejects overly broad patterns (>1 collision)
            _pos, colls = route_miner.backtest_pattern(
                r"\bthe\b",
                ["fix the sonos beam"],
                [("fix the unit test", "other"), ("audit the firewall", "other"), ("refactor the css", "other")],
                "sonos",
            )
            self.assertGreater(colls, 1)

            # Verify accept & dismiss persistence
            routes_out = root / "auto_routes.json"
            acc = route_miner.accept_proposal(prop["proposal_id"], db_path=db_p, routes_path=routes_out)
            self.assertTrue(acc["ok"])
            self.assertTrue(routes_out.is_file())
            after = route_miner.load_cached_miner_state(db_path=db_p)
            self.assertEqual(len(after["proposals"]), 0)

    def test_telemetry_insights_4_detectors_and_m11569_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tdb = root / "token_burn.db"
            adb = root / "analytics.db"

            tc = sqlite3.connect(str(tdb))
            tc.execute(
                "CREATE TABLE token_events (conversation_id TEXT, step_index INT, model TEXT, input_tokens INT, output_tokens INT, cache_read_tokens INT)"
            )
            tc.executemany(
                "INSERT INTO token_events VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("sess-alpha-1234", 1, "gemini-4-neon-high", 36000, 500, 0),
                    ("sess-alpha-1234", 2, "gemini-4-neon-high", 42000, 800, 0),  # cache bust!
                    ("sess-beta-5678", 1, "gemini-helium-high", 32000, 400, 0),
                    ("sess-beta-5678", 2, "gemini-helium-high", 2000, 600, 32000),
                ],
            )
            tc.commit()
            tc.close()

            ac = sqlite3.connect(str(adb))
            ac.execute("CREATE TABLE usage_events (kind TEXT, name TEXT, ts TEXT)")
            ac.executemany(
                "INSERT INTO usage_events VALUES (?, ?, ?)",
                [
                    ("subagent", "research", "2026-12-21T10:00:00"),
                    ("subagent", "red-team-verifier", "2026-12-22T11:00:00"),
                    ("subagent", "browser", "2026-12-10T10:00:00"),  # pre-mandate only
                ],
            )
            ac.commit()
            ac.close()

            digest = telemetry_insights.compute_deterministic_digest(token_db=tdb, analytics_db=adb)
            self.assertEqual(len(digest["cacheBustCulprits"]), 1)
            self.assertEqual(digest["cacheBustCulprits"][0]["zeroCacheBusts"], 1)
            self.assertEqual(digest["coldStartBloat"]["sessionsMeasured"], 2)
            self.assertEqual(digest["subagentRoi"]["totalSubagentCalls"], 3)
            self.assertEqual(digest["subagentRoi"]["post20261220BrowserSubagentCalls"], 0)
            self.assertTrue(digest["subagentRoi"]["m11569Compliant"])
            self.assertEqual(len(digest["modelTierRightSizing"]), 2)


if __name__ == "__main__":
    unittest.main()
