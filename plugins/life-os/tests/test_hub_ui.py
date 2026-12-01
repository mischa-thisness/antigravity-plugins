#!/usr/bin/env python3
"""XSS regression tests for the Life OS MCP App (life_hub_ui.html)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Point every home-relative path at a throwaway directory BEFORE importing the plugin modules.
_TMP_HOME = tempfile.mkdtemp(prefix="life-os-ui-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["LIFE_OS_DATA_DIR"] = os.path.join(_TMP_HOME, "data")
os.environ["LIFE_OS_HOST"] = "testhost"

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_agent_runner as lar  # noqa: E402
import life_cleaner as lc  # noqa: E402
import life_mcp as lm  # noqa: E402

UI_FILE = SCRIPTS_DIR / "life_hub_ui.html"
HARNESS = TESTS_DIR / "hub_ui_harness.js"
NODE = shutil.which("node")

# Sender-controlled strings of the kinds that used to break out of inline handlers:
# a double quote closing the attribute, and an HTML entity that decodes to a single quote.
ATTR_BREAK = 'Mallory" onmouseover="window.__pwned=1" x="'
ENTITY_BREAK = "Eve&#39;);window.__pwned=1;//"
TAG_BREAK = "<img src=x onerror=window.__pwned=1>"
HOSTILE_SENDER = f"{ATTR_BREAK} {ENTITY_BREAK} {TAG_BREAK} <mallory@example.com>"
HOSTILE_URL = "https://example.com/?q=\"'><svg onload=window.__pwned=1>&#39;);//"
INLINE_HANDLER_RE = re.compile(r"""[\s"'/]on[a-z]+\s*=""", re.IGNORECASE)


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: List[Tuple[str, Dict[str, Any]]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Any]]) -> None:
        self.tags.append((tag, dict(attrs)))

    handle_startendtag = handle_starttag


def _parse(markup: str) -> List[Tuple[str, Dict[str, Any]]]:
    c = _Collector()
    c.feed(markup)
    c.close()
    return c.tags


class StaticMarkupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = UI_FILE.read_text(encoding="utf-8")

    def test_no_inline_event_handlers_anywhere(self) -> None:
        self.assertEqual(INLINE_HANDLER_RE.findall(self.html), [])
        self.assertNotIn("javascript:", self.html.lower())

    def test_js_string_escaper_is_gone(self) -> None:
        self.assertNotIn("jsArg", self.html)

    def test_csp_blocks_inline_handlers(self) -> None:
        m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', self.html)
        self.assertIsNotNone(m)
        csp = m.group(1)
        self.assertIn("script-src-attr 'none'", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-eval", csp)

    def test_every_referenced_action_is_registered(self) -> None:
        used = set(re.findall(r'data-act="(\w+)"', self.html))
        used |= set(re.findall(r'\bact\("(\w+)"', self.html))
        used |= set(re.findall(r'\bactOn\("\w+", "(\w+)"', self.html))
        block = self.html[self.html.index("const ACTIONS"): self.html.index("function dispatchAct")]
        defined = set(re.findall(r"^\s{2}(\w+):", block, re.MULTILINE))
        self.assertTrue(used)
        self.assertEqual(used - defined, set())

    def test_static_markup_parses_without_handler_attributes(self) -> None:
        body = self.html[: self.html.index("<script>")]
        for tag, attrs in _parse(body):
            for name in attrs:
                self.assertFalse(name.lower().startswith("on"), f"<{tag} {name}>")
            if "data-args" in attrs:
                self.assertIsInstance(json.loads(attrs["data-args"]), list)


@unittest.skipUnless(NODE, "node is not installed")
class RenderedMarkupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        data_dir = Path(tempfile.mkdtemp(prefix="db-", dir=_TMP_HOME))
        conn = lm.init_db(data_dir)
        lar.ensure_agent_schema(conn)
        lc.ensure_cleaner_schema(conn)
        try:
            lm.upsert_action_item(
                conn,
                {
                    "title": f"Reply to {HOSTILE_SENDER}",
                    "summary": HOSTILE_SENDER,
                    "next_step": TAG_BREAK,
                    "priority": "P0",
                    "source_refs": [{"source": "gmail", "id": "18c0ffee0001", "url": HOSTILE_URL, "label": ATTR_BREAK}],
                    "auto_detected": 1,
                },
            )
            for i, (src, triage) in enumerate((("gmail", "new"), ("beeper", "new"), ("gdrive", "triaged"))):
                conn.execute(
                    """
                    INSERT INTO correspondence_index(source, external_id, thread_id, timestamp, sender_or_owner,
                        title_or_subject, snippet_or_body, labels_or_path, url, importance_score, category, triage_status)
                    VALUES(?, ?, 't', '2026-01-02T03:04:05Z', ?, ?, ?, 'INBOX', ?, 90, 'deadlines', ?)
                    """,
                    (src, f"id{i}", HOSTILE_SENDER, ATTR_BREAK, ENTITY_BREAK, HOSTILE_URL, triage),
                )
            conn.execute(
                "INSERT INTO obligations_and_accounts(slug, category, name, portal_url, drive_file_id, details) "
                "VALUES('v1', 'account', ?, ?, ?, ?)",
                (ATTR_BREAK, HOSTILE_URL, ENTITY_BREAK, TAG_BREAK),
            )
            lc.add_cleaner_rule(conn, "never_archive", HOSTILE_SENDER, channel="gmail", note=ATTR_BREAK)
            lc.record_external_clean(
                conn,
                items=[{"channel": "gmail", "external_id": "18c0ffee0002", "sender": HOSTILE_SENDER,
                        "subject": ATTR_BREAK, "url": HOSTILE_URL, "reason": ENTITY_BREAK}],
            )
            conn.execute(
                """
                INSERT INTO agent_runs(run_id, action_slug, action_title, playbook, host, status, conversation_id,
                    result_md, handoff_md, started_at, updated_at, finished_at)
                VALUES('lrun-1', ?, ?, 'autopilot', 'testhost', 'needs_input', ?, ?, ?, '2026-01-02T03:04:05Z',
                    '2026-01-02T03:05:05Z', '2026-01-02T03:05:05Z')
                """,
                (ENTITY_BREAK, HOSTILE_SENDER, ATTR_BREAK, f"done [x]({HOSTILE_URL}) {TAG_BREAK}", HOSTILE_SENDER),
            )
            conn.commit()
            state = lm.handle_tool("life_app_dashboard_data", {}, conn, data_dir)["structuredContent"]
        finally:
            conn.close()

        item = {
            "channel": "gmail", "external_id": 'x" onclick="window.__pwned=1', "sender": HOSTILE_SENDER,
            "subject": ATTR_BREAK, "preview": TAG_BREAK, "url": HOSTILE_URL, "confidence": 95,
            "bucket": "promo", "reason": ENTITY_BREAK, "timestamp": "2026-01-02T03:04:05Z", "verdict": "archive",
        }
        scan = {
            "channel_status": {"gmail": {"ok": True, "live": True, "archive_candidates": 1, "keep": 1, "note": ATTR_BREAK}},
            "archive_candidates": [item],
            "keep_items": [dict(item, external_id="k2", verdict="keep")],
            "summary": {"total_scanned": 2, "total_archive_candidates": 1, "total_keep": 1},
        }
        wl_args = json.dumps(["gmail", f"{ATTR_BREAK} {ENTITY_BREAK} <mallory@example.com>", "gmail::k"])
        payload = {
            "state": state,
            "scan": scan,
            "hostile": HOSTILE_SENDER,
            "dispatch": [
                {"dataset": {"act": "whitelistPreviewItem", "args": wl_args}},
                {"dataset": {"act": "constructor", "args": "[]"}},
                {"dataset": {"act": "__proto__", "args": "[]"}},
                {"dataset": {"act": "launchAgentRun", "args": "not json"}},
                {"dataset": {"act": "launchAgentRun", "args": '{"slug": "x"}'}},
                {"dataset": {"act": "toggleCleanKey", "ev": "change", "args": '["gmail::k"]'}, "ev": "click"},
            ],
        }
        proc = subprocess.run(
            [NODE, str(HARNESS), str(UI_FILE)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        if proc.returncode != 0:
            raise AssertionError(f"harness failed: {proc.stderr[-2000:]}")
        cls.out = json.loads(proc.stdout)
        cls.state = state

    def test_app_rendered_the_hostile_data(self) -> None:
        rendered = self.out["rendered"]
        self.assertIn("clnScanArea", rendered)
        self.assertGreaterEqual(len(rendered), 5)
        self.assertIn("mallory@example.com", "".join(rendered.values()))

    def test_rendered_markup_has_no_handlers_or_injected_elements(self) -> None:
        saw_hostile_arg = False
        for elem_id, markup in self.out["rendered"].items():
            for tag, attrs in _parse(markup):
                self.assertNotIn(tag, ("script", "img", "svg", "iframe", "object", "embed"), elem_id)
                for name, value in attrs.items():
                    self.assertFalse(name.lower().startswith("on"), f"{elem_id}: <{tag} {name}>")
                    self.assertNotIn(name.lower(), ("x", "srcdoc", "formaction"), elem_id)
                    if name in ("href", "src"):
                        self.assertFalse(str(value).strip().lower().startswith("javascript:"), elem_id)
                if "data-act" in attrs:
                    self.assertIn(attrs["data-act"], self.out["actionNames"], elem_id)
                    args = json.loads(attrs.get("data-args") or "[]")
                    self.assertIsInstance(args, list)
                    saw_hostile_arg = saw_hostile_arg or HOSTILE_SENDER in args
        # The hostile sender survives intact as inert JSON data (the VIP button argument).
        self.assertTrue(saw_hostile_arg)

    def test_generated_attribute_is_fully_escaped(self) -> None:
        sample = self.out["attrSample"]
        self.assertRegex(sample, r'^data-act="[^"<>]*" data-args="[^"<>]*"$')
        tags = _parse(f"<button {sample}></button>")
        self.assertEqual(list(tags[0][1].keys()), ["data-act", "data-args"])
        self.assertEqual(json.loads(tags[0][1]["data-args"]), ["gmail", HOSTILE_SENDER, "k"])

    def test_dispatch_runs_only_registered_actions_with_parsed_args(self) -> None:
        d = self.out["dispatched"]
        calls = [m for m in d[0]["posted"] if m.get("method") == "tools/call"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["params"]["name"], "life_cleaner_config")
        self.assertEqual(calls[0]["params"]["arguments"]["pattern"], "mallory@example.com")
        # Unknown / prototype names, malformed args and wrong event types do nothing.
        for res in d[1:]:
            self.assertEqual(res["posted"], [])
            self.assertEqual(res["error"], "")

    def test_listeners_are_delegated_on_document(self) -> None:
        for ev in ("click", "change", "input", "keydown"):
            self.assertIn(ev, self.out["listenerTypes"])


if __name__ == "__main__":
    unittest.main()
