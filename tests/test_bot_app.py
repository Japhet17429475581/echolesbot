import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from core.bot_app import BotApp, MAX_REMEMBERED_CHATS
from core.config import BASE_DIR, ConfigError, load_config
from core.reply_keyboard import (
    BTN_CANCEL_ACTIONS,
    BTN_CANCEL_SCAN,
    BTN_REPEAT_SCAN,
    BTN_SKIP_REPO,
    main_reply_keyboard,
    scan_reply_keyboard,
)
from core.repo_list import GitHubRepo
from core.repo_scanner import ScanMode
from core.scan_manager import ScanProgress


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
        self.current_progress = ScanProgress()
        self.start_result = True
        self.cancel_result = True
        self.skip_result = True
        self.cancel_calls = 0
        self.skip_calls = 0
        self.job_skips: list[int] = []
        self.active_job_list: tuple[tuple[int, str], ...] = ()

    def start(
        self,
        repos,
        chat_id: str,
        mode: ScanMode = ScanMode.VERIFIED,
    ) -> bool:
        if not self.start_result:
            return False
        self.started.append((list(repos), chat_id, mode))
        return True

    def cancel(self) -> bool:
        self.cancel_calls += 1
        return self.cancel_result

    def skip_current(self) -> bool:
        self.skip_calls += 1
        return self.skip_result

    def skip_job(self, job_id: int) -> bool:
        self.job_skips.append(job_id)
        return any(active_id == job_id for active_id, _ in self.active_job_list)

    def active_jobs(self) -> tuple[tuple[int, str], ...]:
        return self.active_job_list

    def is_running(self) -> bool:
        return self.current_progress.running

    def progress(self) -> ScanProgress:
        return self.current_progress


class BotAppTests(unittest.TestCase):
    def test_start_shows_persistent_main_reply_keyboard(self) -> None:
        telegram = FakeTelegram()
        app = BotApp(telegram, FakeManager())

        app.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": "/start"}})

        message = telegram.messages[-1]
        self.assertIn("🦅 GitHawk", message["text"])
        self.assertEqual(message["reply_markup"], main_reply_keyboard())
        self.assertTrue(message["reply_markup"]["is_persistent"])
        self.assertTrue(message["reply_markup"]["resize_keyboard"])
        labels = [
            button["text"]
            for row in message["reply_markup"]["keyboard"]
            for button in row
        ]
        self.assertIn("🔎 Автопоиск", labels)
        self.assertIn("✅ Ссылки verified", labels)
        self.assertIn("📋 Ссылки без проверки", labels)
        self.assertIn("🔁 Повторить скан", labels)

    def test_manual_multiline_links_are_parsed_and_scanned_with_buttons(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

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
        repos, chat_id, mode = manager.started[0]
        self.assertEqual(
            [repo.url for repo in repos],
            ["https://github.com/Owner/One", "https://github.com/Owner/Two"],
        )
        self.assertEqual(chat_id, "42")
        self.assertEqual(mode, ScanMode.VERIFIED)
        self.assertTrue(any("Принял ссылок: 2" in item["text"] for item in telegram.messages))
        self.assertTrue(any("Пропущено некорректных строк: 1" in item["text"] for item in telegram.messages))
        confirmation = telegram.messages[-1]
        self.assertEqual(confirmation["reply_markup"], scan_reply_keyboard())

    def test_scan_command_prompts_with_cancel_button(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

        app.handle_update(
            {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/scan@my_bot"}}
        )

        self.assertEqual(manager.started, [])
        prompt = telegram.messages[-1]
        self.assertIn("Пришли ссылки одним сообщением", prompt["text"])
        buttons = _buttons(prompt["reply_markup"])
        self.assertEqual([(b["text"], b["callback_data"]) for b in buttons], [("✖️ Отмена", "menu")])

    def test_enter_links_button_edits_message_to_input_prompt(self) -> None:
        telegram = FakeTelegram()
        app = BotApp(telegram, FakeManager())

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

    def test_unverified_button_prompts_and_starts_unverified_scan(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-unverified",
                    "data": "enter_links_unverified",
                    "message": {"message_id": 20, "chat": {"id": 42}},
                }
            }
        )
        self.assertIn("Режим без проверки ключей", telegram.edits[-1]["text"])

        app.handle_update(
            {
                "update_id": 2,
                "message": {"chat": {"id": 42}, "text": "https://github.com/Owner/One"},
            }
        )

        self.assertEqual(manager.started[0][2], ScanMode.UNVERIFIED)
        self.assertIn("Режим: без проверки", telegram.messages[-1]["text"])

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-rerun-raw",
                    "data": "rerun",
                    "message": {"message_id": 23, "chat": {"id": 42}},
                }
            }
        )
        self.assertEqual(manager.started[1][2], ScanMode.UNVERIFIED)

    def test_cancel_scan_button_stops_active_scan(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-cancel",
                    "data": "cancel_scan",
                    "message": {"message_id": 21, "chat": {"id": 42}},
                }
            }
        )

        self.assertEqual(manager.cancel_calls, 1)
        self.assertEqual(telegram.callback_answers[-1], ("callback-cancel", "Останавливаю скан"))
        self.assertIn("Останавливаю скан", telegram.edits[-1]["text"])

    def test_reply_cancel_button_returns_to_main_reply_keyboard(self) -> None:
        telegram = FakeTelegram()
        app = BotApp(telegram, FakeManager())

        app.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": BTN_CANCEL_ACTIONS}})

        self.assertEqual(telegram.messages[-1]["text"], "✖️ Действия закрыты.")
        self.assertEqual(telegram.messages[-1]["reply_markup"], main_reply_keyboard())

    def test_reply_skip_button_skips_current_repository(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        manager.current_progress = ScanProgress(running=True, current_repo="acme/big")
        app = BotApp(telegram, manager)

        app.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": BTN_SKIP_REPO}})

        self.assertEqual(manager.skip_calls, 1)
        self.assertIn("Пропускаю текущий репозиторий", telegram.messages[-1]["text"])
        self.assertEqual(telegram.messages[-1]["reply_markup"], scan_reply_keyboard())

    def test_reply_cancel_scan_button_stops_active_scan(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        manager.current_progress = ScanProgress(running=True, current_repo="acme/big")
        app = BotApp(telegram, manager)

        app.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": BTN_CANCEL_SCAN}})

        self.assertEqual(manager.cancel_calls, 1)
        self.assertIn("Останавливаю скан", telegram.messages[-1]["text"])
        self.assertEqual(telegram.messages[-1]["reply_markup"], scan_reply_keyboard())

    def test_reply_repeat_scan_button_restarts_last_scan(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)
        app.handle_update(
            {
                "update_id": 1,
                "message": {"chat": {"id": 42}, "text": "https://github.com/Owner/One"},
            }
        )

        app.handle_update({"update_id": 2, "message": {"chat": {"id": 42}, "text": BTN_REPEAT_SCAN}})

        self.assertEqual(len(manager.started), 2)
        self.assertEqual(manager.started[1][0][0].url, "https://github.com/Owner/One")
        self.assertIn("Повторно запускаю скан", telegram.messages[-1]["text"])
        self.assertEqual(telegram.messages[-1]["reply_markup"], scan_reply_keyboard())

    def test_cancel_button_reports_when_scan_is_not_running(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        manager.cancel_result = False
        app = BotApp(telegram, manager)

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-cancel-idle",
                    "data": "cancel_scan",
                    "message": {"message_id": 22, "chat": {"id": 42}},
                }
            }
        )

        self.assertEqual(telegram.callback_answers[-1], ("callback-cancel-idle", "Скан уже не выполняется"))
        self.assertIn("не выполняется", telegram.edits[-1]["text"])

    def test_status_button_edits_message_with_progress(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        manager.current_progress = ScanProgress(
            running=True,
            total=3,
            completed=1,
            findings=2,
            errors=0,
            current_repo="Owner/Two",
            started_at=time.monotonic() - 5,
        )
        app = BotApp(telegram, manager)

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

    def test_status_shows_parallel_jobs_and_skip_callbacks(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        manager.current_progress = ScanProgress(running=True, total=3, completed=1)
        manager.active_job_list = ((2, "acme/backend"), (3, "acme/frontend"))
        app = BotApp(telegram, manager)

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-status-workers",
                    "data": "status",
                    "message": {"message_id": 15, "chat": {"id": 42}},
                }
            }
        )

        edited = telegram.edits[-1]
        self.assertIn("#2 acme/backend", edited["text"])
        self.assertIn("#3 acme/frontend", edited["text"])
        callbacks = {button["callback_data"] for button in _buttons(edited["reply_markup"])}
        self.assertIn("skip_job:2", callbacks)
        self.assertIn("skip_job:3", callbacks)

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-skip-job",
                    "data": "skip_job:2",
                    "message": {"message_id": 15, "chat": {"id": 42}},
                }
            }
        )
        self.assertEqual(manager.job_skips, [2])
        self.assertEqual(telegram.callback_answers[-1], ("callback-skip-job", "Пропускаю #2"))

    def test_rerun_button_repeats_last_submitted_list(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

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
        self.assertEqual(manager.started[1][2], ScanMode.VERIFIED)
        self.assertEqual(telegram.callback_answers[-1], ("callback-3", "Повторяю скан"))
        self.assertIn("Повторно запускаю скан", telegram.messages[-1]["text"])

    def test_menu_button_restores_main_menu(self) -> None:
        telegram = FakeTelegram()
        app = BotApp(telegram, FakeManager())

        app.handle_update(
            {
                "callback_query": {
                    "id": "callback-4",
                    "data": "menu",
                    "message": {"message_id": 13, "chat": {"id": 42}},
                }
            }
        )

        message = telegram.messages[-1]
        self.assertIn("🦅 GitHawk", message["text"])
        self.assertEqual(message["reply_markup"], main_reply_keyboard())

    def test_scan_command_accepts_links_on_the_same_message(self) -> None:
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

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
        telegram = FakeTelegram()
        manager = FakeManager()
        app = BotApp(telegram, manager)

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

    def test_remembered_chat_lists_are_bounded(self) -> None:
        app = BotApp(FakeTelegram(), FakeManager())
        repo = GitHubRepo("owner", "repo", "https://github.com/owner/repo")
        for index in range(MAX_REMEMBERED_CHATS + 5):
            app._remember_scan(str(index), (repo,), ScanMode.VERIFIED)

        self.assertEqual(len(app._last_scans), MAX_REMEMBERED_CHATS)
        self.assertIsNone(app._last_scan_for("0"))
        self.assertIsNotNone(app._last_scan_for(str(MAX_REMEMBERED_CHATS + 4)))


class ConfigTests(unittest.TestCase):
    def test_only_telegram_bot_token_is_required(self) -> None:
        env = {"TELEGRAM_BOT_TOKEN": "123:token"}

        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "core.config.shutil.which", return_value="/usr/bin/trufflehog"
        ):
            config = load_config()

        self.assertEqual(config.telegram_bot_token, "123:token")
        self.assertEqual(config.github_token, "")
        self.assertEqual(config.scan_workers, 1)
        self.assertEqual(config.trufflehog_concurrency, 4)
        self.assertEqual(config.results_dir, BASE_DIR / "results")
        self.assertEqual(config.state_dir, BASE_DIR / "state")
        self.assertFalse(hasattr(config, "allowed_chat_ids"))

    def test_bothost_bot_token_and_data_dir_are_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data"
            env = {
                "BOT_TOKEN": "123:bothost-token",
                "DATA_DIR": str(data_dir),
            }

            with mock.patch.dict(os.environ, env, clear=True), mock.patch(
                "core.config.shutil.which", return_value="/usr/local/bin/trufflehog"
            ):
                config = load_config()

            self.assertEqual(config.telegram_bot_token, "123:bothost-token")
            self.assertEqual(config.results_dir, data_dir / "results")
            self.assertEqual(config.state_dir, data_dir / "state")

    def test_optional_environment_overrides_are_read(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
            "GITHUB_TOKEN": "github-token",
            "SCAN_TIMEOUT_SECONDS": "600",
            "SCAN_WORKERS": "3",
            "TRUFFLEHOG_CONCURRENCY": "2",
            "TRUFFLEHOG_BIN": "custom-trufflehog",
            "RESULTS_DIR": "host-results",
            "STATE_DIR": "host-state",
        }

        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "core.config.shutil.which", return_value="/usr/bin/custom-trufflehog"
        ) as which:
            config = load_config()

        which.assert_called_once_with("custom-trufflehog")
        self.assertEqual(config.telegram_bot_token, "123:token")
        self.assertEqual(config.github_token, "github-token")
        self.assertEqual(config.scan_timeout, 600)
        self.assertEqual(config.scan_workers, 3)
        self.assertEqual(config.trufflehog_concurrency, 2)
        self.assertEqual(config.results_dir, (BASE_DIR / "host-results").resolve())
        self.assertEqual(config.state_dir, (BASE_DIR / "host-state").resolve())

    def test_finding_filter_is_loaded_from_environment(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
            "FINDING_EXTRA_EXCLUDE_DETECTORS": "URI",
            "FINDING_EXTRA_PATH_PATTERNS": r"generated/",
        }

        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "core.config.shutil.which", return_value="/usr/bin/trufflehog"
        ):
            config = load_config()

        self.assertTrue(
            config.finding_filter.should_skip(
                {"detector": "URI", "file": "src/a.py", "secret": "value"}
            )
        )
        self.assertTrue(
            config.finding_filter.should_skip(
                {"detector": "AWS", "file": "generated/key.txt", "secret": "value"}
            )
        )

    def test_invalid_finding_filter_regex_is_rejected(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:token",
            "FINDING_EXTRA_PATH_PATTERNS": "[",
        }

        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "core.config.shutil.which", return_value="/usr/bin/trufflehog"
        ):
            with self.assertRaises(ConfigError) as raised:
                load_config()

        self.assertIn("FINDING_EXTRA_PATH_PATTERNS", str(raised.exception))

    def test_invalid_worker_configuration_is_rejected(self) -> None:
        for name, value in (
            ("SCAN_WORKERS", "5"),
            ("SCAN_WORKERS", "abc"),
            ("TRUFFLEHOG_CONCURRENCY", "33"),
        ):
            with self.subTest(name=name, value=value), mock.patch.dict(
                os.environ,
                {"TELEGRAM_BOT_TOKEN": "123:token", name: value},
                clear=True,
            ), mock.patch("core.config.shutil.which", return_value="/usr/bin/trufflehog"):
                with self.assertRaises(ConfigError) as raised:
                    load_config()
                self.assertIn(name, str(raised.exception))

    def test_missing_telegram_bot_token_fails_clearly(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError) as raised:
                load_config()

        self.assertIn("TELEGRAM_BOT_TOKEN", str(raised.exception))

    def test_invalid_timeout_and_missing_trufflehog_fail_clearly(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"TELEGRAM_BOT_TOKEN": "123:token", "SCAN_TIMEOUT_SECONDS": "abc"},
            clear=True,
        ):
            with self.assertRaises(ConfigError):
                load_config()

        with mock.patch.dict(
            os.environ,
            {"TELEGRAM_BOT_TOKEN": "123:token"},
            clear=True,
        ), mock.patch("core.config.shutil.which", return_value=None):
            with self.assertRaises(ConfigError) as raised:
                load_config()

        self.assertIn("TruffleHog", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
