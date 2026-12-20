import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import bot


def _buttons(markup: dict | None) -> list[dict]:
    if not markup:
        return []
    return [button for row in markup.get("inline_keyboard", []) for button in row]


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.edits: list[dict] = []
        self.callback_answers: list[tuple[str, str | None]] = []

    def send_message(self, chat_id, text: str, reply_markup=None) -> bool:
        self.messages.append(
            {
                "chat_id": str(chat_id),
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return True

    def edit_message_text(self, chat_id, message_id: int, text: str, reply_markup=None) -> bool:
        self.edits.append(
            {
                "chat_id": str(chat_id),
                "message_id": message_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return True

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        self.callback_answers.append((callback_query_id, text))
        return True


class FakeManager:
    def __init__(self) -> None:
        self.started: list[tuple[list, str]] = []
        self.current_progress = bot.ScanProgress()
        self.start_result = True

    def start(self, repos, chat_id: str) -> bool:
        if not self.start_result:
            return False
        self.started.append((list(repos), chat_id))
        return True

    def progress(self) -> bot.ScanProgress:
        return self.current_progress


class BotAppTests(unittest.TestCase):
    def _config(self, temp_dir: str) -> bot.Config:
        root = Path(temp_dir)
        return bot.Config(
            telegram_bot_token="unused",
            github_token="unused",
            results_dir=root / "results",
            state_dir=root / "state",
            scan_timeout=60,
            trufflehog_bin="trufflehog",
        )

    def test_start_shows_inline_main_menu(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            app = bot.BotApp(self._config(temp_dir), telegram, FakeManager())

            app.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": "/start"}})

            message = telegram.messages[-1]
            self.assertIn("🦅 GitHawk", message["text"])
            buttons = _buttons(message["reply_markup"])
            self.assertEqual(
                {button["callback_data"] for button in buttons},
                {"enter_links", "status", "rerun", "help"},
            )
            self.assertTrue(any("📝 Ввести ссылки" == button["text"] for button in buttons))

    def test_manual_multiline_links_are_parsed_and_scanned_with_buttons(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 42},
                        "text": (
                            "https://github.com/Owner/One.git\n"
                            "https://gitlab.com/no/repo\n"
                            "https://github.com/Owner/Two\n"
                        ),
                    },
                }
            )

            self.assertEqual(len(manager.started), 1)
            repos, chat_id = manager.started[0]
            self.assertEqual([repo.url for repo in repos], [
                "https://github.com/Owner/One",
                "https://github.com/Owner/Two",
            ])
            self.assertEqual(chat_id, "42")
            self.assertTrue(any("Принял ссылок: 2" in item["text"] for item in telegram.messages))
            self.assertTrue(any("Пропущено некорректных строк: 1" in item["text"] for item in telegram.messages))
            confirmation = telegram.messages[-1]
            self.assertEqual(
                {button["callback_data"] for button in _buttons(confirmation["reply_markup"])},
                {"status", "help"},
            )

    def test_scan_command_prompts_with_cancel_button(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/scan@my_bot"}}
            )

            self.assertEqual(manager.started, [])
            prompt = telegram.messages[-1]
            self.assertIn("Пришли ссылки одним сообщением", prompt["text"])
            buttons = _buttons(prompt["reply_markup"])
            self.assertEqual([(b["text"], b["callback_data"]) for b in buttons], [("✖️ Отмена", "menu")])

    def test_enter_links_button_edits_message_to_input_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            app = bot.BotApp(self._config(temp_dir), telegram, FakeManager())

            app.handle_update(
                {
                    "callback_query": {
                        "id": "callback-1",
                        "data": "enter_links",
                        "message": {"message_id": 10, "chat": {"id": 42}},
                    }
                }
            )

            self.assertEqual(telegram.callback_answers[-1], ("callback-1", "Жду список ссылок"))
            edited = telegram.edits[-1]
            self.assertEqual(edited["message_id"], 10)
            self.assertIn("Пришли ссылки одним сообщением", edited["text"])
            self.assertEqual(_buttons(edited["reply_markup"])[0]["callback_data"], "menu")

    def test_status_button_edits_message_with_progress(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            manager.current_progress = bot.ScanProgress(
                running=True,
                total=3,
                completed=1,
                findings=2,
                errors=0,
                current_repo="Owner/Two",
                started_at=time.monotonic() - 5,
            )
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {
                    "callback_query": {
                        "id": "callback-2",
                        "data": "status",
                        "message": {"message_id": 11, "chat": {"id": 42}},
                    }
                }
            )

            edited = telegram.edits[-1]
            self.assertIn("1/3", edited["text"])
            self.assertIn("Owner/Two", edited["text"])
            self.assertIn("Verified-находок: 2", edited["text"])
            self.assertEqual(_buttons(edited["reply_markup"])[0]["callback_data"], "status")

    def test_rerun_button_repeats_last_submitted_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {
                    "update_id": 1,
                    "message": {"chat": {"id": 42}, "text": "https://github.com/Owner/One"},
                }
            )
            app.handle_update(
                {
                    "callback_query": {
                        "id": "callback-3",
                        "data": "rerun",
                        "message": {"message_id": 12, "chat": {"id": 42}},
                    }
                }
            )

            self.assertEqual(len(manager.started), 2)
            self.assertEqual(manager.started[1][0][0].url, "https://github.com/Owner/One")
            self.assertEqual(telegram.callback_answers[-1], ("callback-3", "Повторяю скан"))
            self.assertIn("Повторно запускаю скан", telegram.edits[-1]["text"])

    def test_menu_button_restores_main_menu(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            app = bot.BotApp(self._config(temp_dir), telegram, FakeManager())

            app.handle_update(
                {
                    "callback_query": {
                        "id": "callback-4",
                        "data": "menu",
                        "message": {"message_id": 13, "chat": {"id": 42}},
                    }
                }
            )

            edited = telegram.edits[-1]
            self.assertIn("🦅 GitHawk", edited["text"])
            self.assertEqual(len(_buttons(edited["reply_markup"])), 4)

    def test_scan_command_accepts_links_on_the_same_message(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 42},
                        "text": (
                            "/scan https://github.com/Owner/One\n"
                            "https://github.com/Owner/Two"
                        ),
                    },
                }
            )

            self.assertEqual(len(manager.started), 1)
            self.assertEqual(len(manager.started[0][0]), 2)

    def test_any_chat_can_start_scan_and_use_callbacks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {
                    "update_id": 2,
                    "message": {"chat": {"id": 99}, "text": "https://github.com/Owner/One"},
                }
            )
            app.handle_update(
                {
                    "callback_query": {
                        "id": "callback-5",
                        "data": "status",
                        "message": {"message_id": 14, "chat": {"id": 99}},
                    }
                }
            )

            self.assertEqual(len(manager.started), 1)
            self.assertEqual(manager.started[0][1], "99")
            self.assertTrue(telegram.messages)
            self.assertTrue(telegram.edits)
            self.assertEqual(telegram.callback_answers[-1], ("callback-5", "Статус обновлён"))


class ConfigTests(unittest.TestCase):
    def test_only_telegram_bot_token_is_required(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
        }

        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "bot.shutil.which", return_value="/usr/bin/trufflehog"
        ):
            config = bot.load_config()

        self.assertEqual(config.telegram_bot_token, "123:token")
        self.assertEqual(config.github_token, "")
        self.assertFalse(hasattr(config, "allowed_chat_ids"))
        self.assertFalse(hasattr(config, "repos_file"))

    def test_bothost_bot_token_and_data_dir_are_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data"
            env = {
                "BOT_TOKEN": "123:bothost-token",
                "DATA_DIR": str(data_dir),
            }

            with mock.patch.dict(os.environ, env, clear=True), mock.patch(
                "bot.shutil.which", return_value="/usr/local/bin/trufflehog"
            ):
                config = bot.load_config()

            self.assertEqual(config.telegram_bot_token, "123:bothost-token")
            self.assertEqual(config.results_dir, data_dir / "results")
            self.assertEqual(config.state_dir, data_dir / "state")

    def test_optional_environment_overrides_are_read(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
            "GITHUB_TOKEN": "github-token",
            "SCAN_TIMEOUT_SECONDS": "600",
            "TRUFFLEHOG_BIN": "custom-trufflehog",
            "RESULTS_DIR": "host-results",
            "STATE_DIR": "host-state",
        }

        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "bot.shutil.which", return_value="/usr/bin/custom-trufflehog"
        ) as which:
            config = bot.load_config()

        which.assert_called_once_with("custom-trufflehog")
        self.assertEqual(config.telegram_bot_token, "123:token")
        self.assertEqual(config.github_token, "github-token")
        self.assertEqual(config.scan_timeout, 600)
        self.assertEqual(config.results_dir, (bot.BASE_DIR / "host-results").resolve())
        self.assertEqual(config.state_dir, (bot.BASE_DIR / "host-state").resolve())
        self.assertFalse(hasattr(config, "repos_file"))

    def test_missing_telegram_bot_token_fails_clearly(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(bot.ConfigError) as raised:
                bot.load_config()

        self.assertIn("TELEGRAM_BOT_TOKEN", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
