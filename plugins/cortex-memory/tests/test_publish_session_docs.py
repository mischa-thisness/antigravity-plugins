#!/usr/bin/env python3
"""Unit tests for cortex-memory scripts/publish_session_docs.py."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import publish_session_docs as psd


class TestPublishSessionDocs(unittest.TestCase):
    def test_discover_classifies_and_skips_ephemeral(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            brain = Path(td) / "brain"
            cid = "11111111-2222-3333-4444-555555555555"
            cdir = brain / cid
            cdir.mkdir(parents=True)
            (cdir / "task.md").write_text("# Task\n", encoding="utf-8")
            (cdir / "walkthrough.md").write_text("# Walk\n", encoding="utf-8")
            (cdir / "implementation_plan.md").write_text("# Plan\n", encoding="utf-8")
            (cdir / "council_demo_verdict.md").write_text(
                "# Executive Council Decision Record: Demo (CNL-20261208-ABCD)\n",
                encoding="utf-8",
            )
            (cdir / "deep_research_topic.md").write_text(
                "# Topic Deep Research (DR-20261208-EF12)\n",
                encoding="utf-8",
            )
            (cdir / "live_site_audit_2026-12-07.md").write_text(
                "# Live Site Audit\n",
                encoding="utf-8",
            )
            items = psd.discover_session_docs(brain, cid)
            by_fn = {i["filename"]: i for i in items}
            self.assertEqual(set(by_fn.keys()), {
                "council_demo_verdict.md",
                "deep_research_topic.md",
                "live_site_audit_2026-12-07.md",
            })
            self.assertEqual(by_fn["council_demo_verdict.md"]["category"], "council")
            self.assertEqual(by_fn["council_demo_verdict.md"]["suggested_dest"], "docs/council/CNL-20261208-ABCD_demo_verdict.md")
            self.assertEqual(by_fn["deep_research_topic.md"]["category"], "research")
            self.assertEqual(by_fn["deep_research_topic.md"]["suggested_dest"], "docs/research/DR-20261208-EF12_topic.md")
            self.assertEqual(by_fn["live_site_audit_2026-12-07.md"]["category"], "audits")
            self.assertEqual(by_fn["live_site_audit_2026-12-07.md"]["suggested_dest"], "docs/audits/2026-12-07_live_site_audit.md")

    def test_scrub_rewrites_links_preserves_doi_and_passes_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "demo-repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")

            win_u = "C:\\" + "Users" + "\\alice"
            uri_u = "file:///C:/" + "Users" + "/alice"
            raw = (
                "# Research Dossier\n\n"
                f"See [main.py]({uri_u}/Projects/demo-repo/src/main.py#L1-L5) "
                f"and [sibling.py]({uri_u}/Projects/other-repo/lib.py) "
                f"and [scratch.md]({uri_u}/.gemini/antigravity/brain/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/scratch/s.md) "
                "and [chat](conversation://aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee).\n"
                f"Path `{win_u}\\Projects\\demo-repo` and `~/Projects/other-repo` (Cortex Memory `M#9999`).\n"
                "Published DOI: `10.4121/uuid:6e19e9b2-4a2d-40b5-8dd3-a660bf3c0a31` and price `\\$0/mo`.\n"
                "Host `my-secret-host`.\n"
            )
            cfg = {
                "github_owner": "example-org",
                "literal_replacements": [{"find": "`my-secret-host`", "replace": "reference host"}],
                "forbidden_patterns": [{"label": "custom_host", "pattern": r"\bmy-secret-host\b"}],
            }
            dest = "docs/research/2026-12-07_demo.md"
            cleaned = psd.scrub_markdown(raw, repo, dest, github_owner="example-org", redact_cfg=cfg)
            self.assertIn("[main.py](../../src/main.py#L1-L5)", cleaned)
            self.assertIn("[sibling.py](https://github.com/example-org/other-repo/blob/main/lib.py)", cleaned)
            self.assertIn("`scratch.md`", cleaned)
            self.assertIn("10.4121/uuid:6e19e9b2-4a2d-40b5-8dd3-a660bf3c0a31", cleaned)
            self.assertIn("`$0/mo`", cleaned)
            self.assertNotIn("file:///", cleaned)
            self.assertNotIn("conversation://", cleaned)
            self.assertNotIn("M#9999", cleaned)
            self.assertNotIn("my-secret-host", cleaned)

            out_p = repo / dest
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(cleaned, encoding="utf-8", newline="\n")
            findings, broken = psd.audit_markdown_files(repo, [dest], cfg)
            self.assertEqual(findings, [])
            self.assertEqual(broken, [])

    def test_audit_catches_pii_leaks_and_broken_links(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "demo-repo"
            (repo / "docs" / "audits").mkdir(parents=True)
            bad = repo / "docs" / "audits" / "bad.md"
            win_u = "C:\\" + "Users" + "\\alice"
            bad.write_text(
                f"Contact alice@gmail.com at 100.64.12.34 or {win_u}\\x.\n"
                "Broken [link](../../does_not_exist.md) and UUID aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.\n",
                encoding="utf-8",
            )
            findings, broken = psd.audit_markdown_files(repo, ["docs/audits/bad.md"])
            joined = "\n".join(findings)
            self.assertIn("[email]", joined)
            self.assertIn("[private_ip]", joined)
            self.assertIn("[local_home_path]", joined)
            self.assertIn("[raw_uuid]", joined)
            self.assertEqual(len(broken), 1)
            self.assertIn("does_not_exist.md", broken[0])


if __name__ == "__main__":
    unittest.main()
