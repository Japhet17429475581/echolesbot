import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import bot


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send_message(self, chat_id, text: str) -> bool:
        self.messages.append((str(chat_id), text))
        return True


class FakeManager:
    def __init__(self) -> None:
        self.started: list[tuple[list, str]] = []

    def start(self, repos, chat_id: str) -> bool:
        self.started.append((list(repos), chat_id))
        return True


class BotAppTests(unittest.TestCase):
    def _config(self, temp_dir: str) -> bot.Config:
        root = Path(temp_dir)
        return bot.Config(
            telegram_bot_token="unused",
            allowed_chat_ids=frozenset({"42"}),
            github_token="unused",
            results_dir=root / "results",
            state_dir=root / "state",
            scan_timeout=60,
            trufflehog_bin="trufflehog",
        )

    def test_manual_multiline_links_are_parsed_and_scanned(self) -> None:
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
            self.assertTrue(any("Принял ссылок: 2" in text for _, text in telegram.messages))
            self.assertTrue(any("Пропущено некорректных строк: 1" in text for _, text in telegram.messages))

    def test_scan_command_prompts_for_list_and_next_message_starts_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/scan@my_bot"}}
            )

            self.assertEqual(manager.started, [])
            self.assertTrue(any("Пришли ссылки одним сообщением" in text for _, text in telegram.messages))

            app.handle_update(
                {
                    "update_id": 2,
                    "message": {
                        "chat": {"id": 42},
                        "text": "https://github.com/Owner/One\nhttps://github.com/Owner/Two",
                    },
                }
            )

            self.assertEqual(len(manager.started), 1)
            self.assertEqual(len(manager.started[0][0]), 2)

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

    def test_unauthorized_chat_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(self._config(temp_dir), telegram, manager)

            app.handle_update(
                {
                    "update_id": 2,
                    "message": {
                        "chat": {"id": 99},
                        "text": "https://github.com/Owner/One",
                    },
                }
            )

            self.assertEqual(telegram.messages, [])
            self.assertEqual(manager.started, [])


class ConfigTests(unittest.TestCase):
    def test_config_is_read_from_host_environment(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
            "TELEGRAM_CHAT_ID": "42,43",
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
        self.assertEqual(config.allowed_chat_ids, frozenset({"42", "43"}))
        self.assertEqual(config.github_token, "github-token")
        self.assertEqual(config.scan_timeout, 600)
        self.assertEqual(config.results_dir, (bot.BASE_DIR / "host-results").resolve())
        self.assertEqual(config.state_dir, (bot.BASE_DIR / "host-state").resolve())
        self.assertFalse(hasattr(config, "repos_file"))

    def test_missing_required_environment_variable_fails_clearly(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
            "TELEGRAM_CHAT_ID": "42",
        }

        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(bot.ConfigError) as raised:
                bot.load_config()

        self.assertIn("GITHUB_TOKEN", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
