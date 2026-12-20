import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import bot
from core.repo_scanner import ScanMode
from core.storage import load_last_update_id
from core.telegram_api import TelegramClient, split_message
from core.ui import format_progress_text, format_scan_summary


class UiFormattingTests(unittest.TestCase):
    def test_progress_text_handles_idle_and_running_states(self) -> None:
        idle = format_progress_text(
            running=False,
            completed=0,
            total=0,
            findings=0,
            errors=0,
            current_repo="",
            elapsed_seconds=0,
            last_repo_count=3,
        )
        running = format_progress_text(
            running=True,
            completed=2,
            total=5,
            findings=4,
            errors=1,
            current_repo="acme/widgets",
            elapsed_seconds=12.5,
            last_repo_count=3,
        )

        self.assertIn("не выполняется", idle)
        self.assertIn("Последний список: 3 реп.", idle)
        self.assertIn("2/5", running)
        self.assertIn("acme/widgets", running)
        self.assertIn("12.5 с", running)
        self.assertIn("Режим: verified", running)

    def test_scan_summary_formats_errors(self) -> None:
        summary = format_scan_summary(
            total=2,
            completed=2,
            findings=1,
            errors=["acme/widgets: timeout"],
            elapsed=3.25,
        )

        self.assertIn("2/2", summary)
        self.assertIn("Verified-находок: 1", summary)
        self.assertIn("acme/widgets: timeout", summary)

    def test_unverified_cancelled_summary(self) -> None:
        summary = format_scan_summary(
            total=3,
            completed=1,
            findings=2,
            errors=[],
            elapsed=1.5,
            mode=ScanMode.UNVERIFIED,
            cancelled=True,
        )

        self.assertIn("Сканирование отменено", summary)
        self.assertIn("Режим: без проверки ключей", summary)
        self.assertIn("Находок: 2", summary)

    def test_split_message_respects_limit_and_preserves_lines(self) -> None:
        text = "\n".join(f"line-{index:03d}" for index in range(80))
        chunks = split_message(text, limit=40)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 40 for chunk in chunks))
        self.assertEqual("\n".join(chunks), text)

    def test_split_message_splits_one_huge_line(self) -> None:
        text = "x" * 95
        chunks = split_message(text, limit=40)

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
            self.assertEqual(load_last_update_id(state_dir), 41)

    def test_polling_uses_bounded_backoff_then_resets(self) -> None:
        class FakeClient:
            def __init__(self) -> None:
                self.calls = 0

            def get_updates(self, offset):
                self.calls += 1
                if self.calls <= 2:
                    return None
                if self.calls == 3:
                    return []
                raise KeyboardInterrupt

        class FakeApp:
            def handle_update(self, update) -> None:
                raise AssertionError("no updates expected")

        with tempfile.TemporaryDirectory() as temp_dir, mock.patch("bot.time.sleep") as sleep:
            with self.assertLogs("bot", level="WARNING"):
                with self.assertRaises(KeyboardInterrupt):
                    bot.run_polling(FakeClient(), FakeApp(), Path(temp_dir))

        self.assertEqual([item.args[0] for item in sleep.call_args_list], [3, 6])


class TelegramClientTests(unittest.TestCase):
    def test_repr_does_not_disclose_token(self) -> None:
        client = TelegramClient("super-secret-token")

        self.assertNotIn("super-secret-token", repr(client))

    def test_get_updates_requests_callback_queries(self) -> None:
        client = TelegramClient("unit-token")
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
        client = TelegramClient("unit-token")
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
        client = TelegramClient("unit-token")
        captured = []

        def fake_post(method, data, timeout):
            captured.append({"method": method, "data": data})
            return True

        client._post = fake_post

        self.assertTrue(client.answer_callback_query("callback-1", "Готово"))
        self.assertEqual(captured[0]["method"], "answerCallbackQuery")
        self.assertEqual(captured[0]["data"], {"callback_query_id": "callback-1", "text": "Готово"})

    def test_send_document_uploads_json_as_multipart(self) -> None:
        class OkResponse:
            status_code = 200

            @staticmethod
            def json():
                return {"ok": True, "result": {"message_id": 1}}

        captured: dict = {}

        def fake_post(url, data, files, timeout):
            captured.update({"url": url, "data": data, "files": files, "timeout": timeout})
            return OkResponse()

        client = TelegramClient("unit-token")
        content = b'{"repository":"https://github.com/acme/repo"}'
        with mock.patch("core.telegram_api.requests.post", side_effect=fake_post):
            result = client.send_document(
                42,
                "acme__repo_1.json",
                content,
                caption="acme__repo_1.json · находок: 0",
            )

        self.assertTrue(result)
        self.assertTrue(captured["url"].endswith("/sendDocument"))
        self.assertEqual(captured["files"]["document"], ("acme__repo_1.json", content, "application/json"))
        self.assertEqual(captured["data"]["caption"], "acme__repo_1.json · находок: 0")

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

        client = TelegramClient("unit-token")
        with mock.patch("core.telegram_api.requests.post", return_value=FakeResponse()):
            result = client._post("editMessageText", {"chat_id": 1, "message_id": 2, "text": "x"}, 20)

        self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
