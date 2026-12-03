#!/usr/bin/env python3
"""life_cleaner.classify_inbox_item: what the Inbox Cleaner may archive and what it must keep.

Pure function tests (temp home, no mailbox, no Beeper, no network). The keep cases matter most:
a wrong 'archive' hides a real person's message or an action the user has to take.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Point every home-relative path at a throwaway directory BEFORE importing the plugin modules.
_TMP_HOME = tempfile.mkdtemp(prefix="life-os-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["LIFE_OS_DATA_DIR"] = os.path.join(_TMP_HOME, "data")

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_cleaner as lc  # noqa: E402

OLD = "2020-01-01T00:00:00Z"
MODES = ("conservative", "action_only", "aggressive")


def item(channel: str = "gmail", **fields: Any) -> Dict[str, Any]:
    base = {"channel": channel, "id": "m1", "sender": "", "subject": "", "preview": "", "timestamp": OLD}
    base.update(fields)
    return base


def classify(it: Dict[str, Any], mode: str = "action_only", rules: Optional[List[Dict[str, Any]]] = None, min_age: int = 10) -> Dict[str, Any]:
    return lc.classify_inbox_item(it, mode=mode, min_age_minutes=min_age, rules=rules or [])


class ProtectionTests(unittest.TestCase):
    def test_drafts_starred_pinned_and_self_chats_are_always_kept(self) -> None:
        promo = {"subject": "Black Friday sale ends tonight", "sender": "promo@shop.example"}
        for flag in ("is_draft", "is_starred", "is_pinned", "is_self_chat"):
            for mode in MODES:
                with self.subTest(flag=flag, mode=mode):
                    res = classify(item(**promo, **{flag: True}), mode=mode)
                    self.assertEqual((res["verdict"], res["bucket"]), ("keep", "protected_rule"))

    def test_whitelist_rule_beats_promo_and_always_archive_rule_archives(self) -> None:
        promo = item(sender="newsletter@club.example", subject="Weekly digest")
        keep = classify(promo, rules=[{"channel": "all", "pattern": "club.example", "rule_type": "never_archive"}])
        self.assertEqual(keep["verdict"], "keep")
        human = item(sender="Alex <alex@work.example>", subject="Lunch?")
        arch = classify(human, rules=[{"channel": "gmail", "pattern": "alex@work.example", "rule_type": "always_archive"}])
        self.assertEqual(arch["verdict"], "archive")

    def test_rule_for_another_channel_is_ignored(self) -> None:
        human = item(sender="Alex <alex@work.example>", subject="Lunch?")
        res = classify(human, rules=[{"channel": "beeper", "pattern": "alex", "rule_type": "always_archive"}])
        self.assertEqual(res["verdict"], "keep")

    def test_fresh_messages_get_a_grace_window(self) -> None:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        res = classify(item(subject="Your verification code is 123456", timestamp=now), mode="aggressive")
        self.assertEqual((res["verdict"], res["bucket"]), ("keep", "protected_rule"))
        older = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(classify(item(subject="Your verification code is 123456", timestamp=older))["verdict"], "archive")

    def test_action_required_mail_is_kept_even_if_it_looks_automated(self) -> None:
        for subject in ("Action required: confirm your email", "Final notice: payment failed", "Suspicious sign-in attempt"):
            for mode in MODES:
                with self.subTest(subject=subject, mode=mode):
                    res = classify(item(sender="no-reply@bank.example", subject=subject), mode=mode)
                    self.assertEqual((res["verdict"], res["bucket"]), ("keep", "action_needed"))


class EmailTests(unittest.TestCase):
    def test_otp_and_promo_are_archived(self) -> None:
        self.assertEqual(classify(item(subject="Your login code", preview="Do not share this code"))["bucket"], "otp_2fa")
        self.assertEqual(classify(item(sender="news@shop.example", subject="Limited time: 20% off"))["bucket"], "promo_newsletter")

    def test_human_reply_mentioning_feedback_is_not_treated_as_promo(self) -> None:
        res = classify(item(sender="Sam <sam@friend.example>", subject="Re: draft", preview="happy to provide feedback tomorrow"))
        self.assertEqual(res["verdict"], "keep")

    def test_receipts_depend_on_mode(self) -> None:
        receipt = item(sender="orders@store.example", subject="Order confirmation #1234")
        self.assertEqual(classify(receipt, mode="conservative")["verdict"], "keep")
        self.assertEqual(classify(receipt, mode="action_only")["bucket"], "receipt_shipping")

    def test_noreply_without_other_signal_is_archived_only_in_aggressive_mode(self) -> None:
        note = item(sender="notifications@service.example", subject="Your weekly activity")
        self.assertEqual(classify(note, mode="action_only")["verdict"], "keep")
        self.assertEqual(classify(note, mode="aggressive")["bucket"], "statement_digest")

    def test_plain_human_mail_is_kept_in_every_mode(self) -> None:
        for mode in MODES:
            with self.subTest(mode=mode):
                res = classify(item(sender="Jordan <jordan@example.org>", subject="Dinner on Friday?"), mode=mode)
                self.assertEqual(res["verdict"], "keep")


class BeeperTests(unittest.TestCase):
    def test_named_people_and_groups_are_always_kept(self) -> None:
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertEqual(classify(item("beeper", sender="Jordan", preview="limited time offer"), mode=mode)["bucket"], "human_chat")
                self.assertEqual(classify(item("beeper", sender="12345", is_group=True), mode=mode)["verdict"], "keep")

    def test_shortcode_otp_is_archived(self) -> None:
        res = classify(item("beeper", sender="72975", preview="Your Example code is 123456"), mode="conservative")
        self.assertEqual((res["verdict"], res["bucket"]), ("archive", "otp_2fa"))

    def test_shortcode_without_signal_is_kept_only_in_conservative_mode(self) -> None:
        sms = item("beeper", sender="72975", preview="Your appointment is tomorrow at 9")
        self.assertEqual(classify(sms, mode="conservative")["verdict"], "keep")
        self.assertEqual(classify(sms, mode="action_only")["verdict"], "archive")

    def test_unsaved_phone_number_is_treated_as_a_person(self) -> None:
        for mode in MODES:
            with self.subTest(mode=mode):
                res = classify(item("beeper", sender="+1 555 010 0199", preview="hey it's me, new number"), mode=mode)
                self.assertEqual((res["verdict"], res["bucket"]), ("keep", "human_chat"))
        otp = classify(item("beeper", sender="+1 555 010 0199", preview="Your verification code is 4411"))
        self.assertEqual(otp["verdict"], "archive")

    def test_result_keeps_the_original_fields(self) -> None:
        res = classify(item("beeper", sender="Jordan", preview="hi", chat_id="c-1"))
        self.assertEqual(res["chat_id"], "c-1")
        self.assertIn("reason", res)
        self.assertIsInstance(res["confidence"], int)



class GmailIdTests(unittest.TestCase):
    """Only well-formed Gmail message IDs reach `gmail mutate batch-modify`."""

    def _archive(self, ids: List[str]) -> Any:
        calls: List[List[str]] = []

        def _run(cmd, **kwargs):  # noqa: ANN001, ANN003
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(lc, "_gmail_cli_path", return_value="gmail"), mock.patch.object(lc.subprocess, "run", _run):
            return lc.archive_gmail_direct(ids), calls

    def test_invalid_ids_are_dropped_and_reported(self) -> None:
        res, calls = self._archive(["18c2f0a9b1d2e3f4", "--remove-labels=STARRED", "a,b", ""])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][3], "18c2f0a9b1d2e3f4")
        self.assertEqual(res["archived"], ["18c2f0a9b1d2e3f4"])
        self.assertEqual(set(res["failed"]), {"--remove-labels=STARRED", "a,b", ""})
        self.assertFalse(res["ok"])

    def test_only_invalid_ids_never_runs_the_cli(self) -> None:
        res, calls = self._archive(["-x"])
        self.assertEqual(calls, [])
        self.assertFalse(res["ok"])
        with mock.patch.object(lc, "_gmail_cli_path", return_value="gmail"), mock.patch.object(lc.subprocess, "run") as run:
            self.assertFalse(lc.restore_gmail_direct(["-x"])["ok"])
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
