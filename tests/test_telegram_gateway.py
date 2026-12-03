#!/usr/bin/env python3
"""telegram_gateway.py (macos-bridge and windows-bridge): which Telegram updates reach Antigravity.

Pure-function tests: no bot, no network, no agentapi. Only text the allow-listed user typed in a
private chat with the bot may be routed; forwarded or group text never is.
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

COPIES = (
    hermetic.PLUGINS_ROOT / "macos-bridge" / "scripts" / "telegram_gateway.py",
    hermetic.PLUGINS_ROOT / "windows-bridge" / "scripts" / "telegram_gateway.py",
)
USER = 100200300


def load(path: Path, alias: str):
    spec = importlib.util.spec_from_file_location(alias, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gw = load(COPIES[0], "telegram_gateway_under_test")


def update(text: str = "status please", uid: int = USER, chat: Dict[str, Any] = None, **extra: Any) -> Dict[str, Any]:
    msg = {
        "message_id": 1,
        "from": {"id": uid, "is_bot": False, "first_name": "Example"},
        "chat": chat if chat is not None else {"id": uid, "type": "private"},
        "date": 0,
        "text": text,
    }
    msg.update(extra)
    return {"update_id": 7, "message": msg}


class TelegramGatewayTests(unittest.TestCase):
    def test_copies_are_identical(self) -> None:
        self.assertEqual(COPIES[0].read_bytes(), COPIES[1].read_bytes())

    def test_private_message_from_allowed_user_is_accepted(self) -> None:
        self.assertEqual(gw.accept_message(update(" hi "), {USER}), (str(USER), USER, "hi"))

    def test_strangers_groups_and_forwards_are_dropped(self) -> None:
        cases = {
            "stranger": update(uid=999),
            "group": update(chat={"id": -100123, "type": "supergroup"}),
            "private-chat-of-other-user": update(chat={"id": 999, "type": "private"}),
            "forward-origin": update(forward_origin={"type": "user", "sender_user": {"id": 999}}),
            "legacy-forward": update(forward_from={"id": 999}, forward_date=1),
            "hidden-forward": update(forward_sender_name="Someone"),
            "channel-forward": update(forward_from_chat={"id": -100, "type": "channel"}),
            "auto-forward": update(is_automatic_forward=True),
            "via-bot": update(via_bot={"id": 5, "is_bot": True}),
            "empty-text": update(text="   "),
            "edited": {"update_id": 8, "edited_message": update()["message"]},
        }
        for name, upd in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(gw.accept_message(upd, {USER}))
        bot = update()
        bot["message"]["from"]["is_bot"] = True
        self.assertIsNone(gw.accept_message(bot, {USER}))

    def test_prompt_does_not_claim_principal_authority(self) -> None:
        prompt = gw.wrap_prompt(USER, "hi")
        self.assertNotIn("authorized principal", prompt)
        self.assertIn("private chat", prompt)
        self.assertTrue(prompt.endswith("] hi"))

    def test_allowlist_must_parse(self) -> None:
        self.assertEqual(gw.parse_allowed_ids("1, 22 ,333"), {1, 22, 333})
        for bad in ("", " , ", "@example", "12,abc"):
            with self.subTest(raw=bad):
                with self.assertRaises(ValueError):
                    gw.parse_allowed_ids(bad)

    def test_token_from_env_or_user_written_file(self) -> None:
        self.assertEqual(gw.load_bot_token({"TELEGRAM_BOT_TOKEN": " from-env "}), "from-env")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bot_value"
            path.write_text("from-file\n", encoding="utf-8")
            self.assertEqual(gw.load_bot_token({"TELEGRAM_BOT_TOKEN_FILE": str(path)}), "from-file")
            self.assertEqual(gw.load_bot_token({"TELEGRAM_BOT_TOKEN_FILE": str(Path(tmp) / "missing")}), "")

    def test_skills_do_not_collect_the_token_in_chat(self) -> None:
        for plugin in ("macos-bridge", "windows-bridge"):
            skill = (hermetic.PLUGINS_ROOT / plugin / "skills" / "messaging-gateway" / "SKILL.md").read_text(encoding="utf-8")
            with self.subTest(plugin=plugin):
                self.assertNotIn("Ask the user for their `@BotFather` token", skill)
                self.assertIn("bot_token", skill)


if __name__ == "__main__":
    unittest.main()
