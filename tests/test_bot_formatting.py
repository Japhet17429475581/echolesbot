import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import bot
from core.repo_list import GitHubRepo


REPO = GitHubRepo("acme", "widgets", "https://github.com/acme/widgets")


class BotFormattingTests(unittest.TestCase):
    def test_alert_contains_only_required_safe_fields(self) -> None:
        message = bot.format_repo_alert(
            REPO,
            (
                {
                    "detector": "AWS",
                    "file": "config/prod.env",
                    "line": 7,
                    "commit": "a" * 40,
                    "masked_secret": "UNIT-TES...",
                    "Raw": "MUST-NOT-APPEAR",
                },
            ),
        )

        self.assertIn("AWS", message)
        self.assertIn("config/prod.env:7", message)
        self.assertIn("a" * 40, message)
        self.assertIn("UNIT-TES...", message)
        self.assertNotIn("MUST-NOT-APPEAR", message)

    def test_split_message_respects_limit_and_preserves_lines(self) -> None:
        text = "\n".join(f"line-{index:03d}" for index in range(80))
        chunks = bot.split_message(text, limit=40)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 40 for chunk in chunks))
        self.assertEqual("\n".join(chunks), text)

    def test_split_message_splits_one_huge_line(self) -> None:
        text = "x" * 95
        chunks = bot.split_message(text, limit=40)

        self.assertTrue(all(len(chunk) <= 40 for chunk in chunks))
        self.assertEqual("".join(chunks), text)


class PollingOffsetTests(unittest.TestCase):
    def test_update_offset_is_persisted(self) -> None:
        class FakeClient:
            def __init__(self) -> None:
                self.calls = 0

            def get_updates(self, offset):
                self.calls += 1
                if self.calls == 1:
                    return [{"update_id": 41, "message": {}}]
                raise KeyboardInterrupt

        class FakeApp:
            def __init__(self) -> None:
                self.processed = []

            def handle_update(self, update) -> None:
                self.processed.append(update["update_id"])

        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            fake_app = FakeApp()

            with self.assertRaises(KeyboardInterrupt):
                bot.run_polling(FakeClient(), fake_app, state_dir)

            self.assertEqual(fake_app.processed, [41])
            self.assertEqual(bot.load_last_update_id(state_dir), 41)


class TelegramClientTests(unittest.TestCase):
    def test_get_updates_requests_callback_queries(self) -> None:
        client = bot.TelegramClient("unit-token")
        captured = {}

        def fake_post(method, data, timeout):
            captured.update({"method": method, "data": data, "timeout": timeout})
            return []

        client._post = fake_post
        result = client.get_updates(offset=None)

        self.assertEqual(result, [])
        self.assertEqual(captured["method"], "getUpdates")
        self.assertEqual(
            json.loads(captured["data"]["allowed_updates"]),
            ["message", "callback_query"],
        )

    def test_send_message_serializes_inline_keyboard(self) -> None:
        client = bot.TelegramClient("unit-token")
        captured = []

        def fake_post(method, data, timeout):
            captured.append({"method": method, "data": data, "timeout": timeout})
            return {"message_id": 1}

        client._post = fake_post
        markup = {"inline_keyboard": [[{"text": "📊 Статус", "callback_data": "status"}]]}

        self.assertTrue(client.send_message(42, "Готово", reply_markup=markup))

        payload = captured[0]["data"]
        self.assertEqual(captured[0]["method"], "sendMessage")
        self.assertEqual(json.loads(payload["reply_markup"]), markup)

    def test_answer_callback_query_sends_id_and_text(self) -> None:
        client = bot.TelegramClient("unit-token")
        captured = []

        def fake_post(method, data, timeout):
            captured.append({"method": method, "data": data})
            return True

        client._post = fake_post

        self.assertTrue(client.answer_callback_query("callback-1", "Готово"))
        self.assertEqual(captured[0]["method"], "answerCallbackQuery")
        self.assertEqual(captured[0]["data"], {"callback_query_id": "callback-1", "text": "Готово"})

    def test_message_not_modified_is_not_logged_as_failure(self) -> None:
        class FakeResponse:
            status_code = 400

            @staticmethod
            def json():
                return {
                    "ok": False,
                    "error_code": 400,
                    "description": "Bad Request: message is not modified: same content",
                }

        client = bot.TelegramClient("unit-token")
        with mock.patch("bot.requests.post", return_value=FakeResponse()):
            result = client._post("editMessageText", {"chat_id": 1, "message_id": 2, "text": "x"}, 20)

        self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
