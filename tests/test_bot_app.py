from pathlib import Path
import tempfile
import unittest

import bot
from core.repo_list import load_repo_list


class FakeTelegram:
    def __init__(self, download: bytes = b"") -> None:
        self.download = download
        self.messages: list[tuple[str, str]] = []

    def send_message(self, chat_id, text: str) -> bool:
        self.messages.append((str(chat_id), text))
        return True

    def download_file(self, file_id: str, max_bytes: int) -> bytes | None:
        self.asserted_file_id = file_id
        self.asserted_max_bytes = max_bytes
        return self.download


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
            repos_file=root / "repos.txt",
            results_dir=root / "results",
            state_dir=root / "state",
            scan_timeout=60,
            trufflehog_bin="trufflehog",
        )

    def test_uploaded_repos_file_is_validated_saved_and_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram(
                b"# comment\nhttps://github.com/Owner/Repo.git\nhttps://gitlab.com/no/repo\n"
            )
            manager = FakeManager()
            app = bot.BotApp(config, telegram, manager)

            app.handle_update(
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 42},
                        "document": {
                            "file_name": "repos.txt",
                            "file_id": "file-1",
                            "file_size": 80,
                        },
                    },
                }
            )

            saved = load_repo_list(config.repos_file)
            self.assertEqual([repo.url for repo in saved.repos], ["https://github.com/Owner/Repo"])
            self.assertEqual(manager.started[0][0], list(saved.repos))
            self.assertEqual(manager.started[0][1], "42")
            self.assertEqual(telegram.asserted_file_id, "file-1")
            self.assertTrue(any("repos.txt сохранён" in text for _, text in telegram.messages))
            self.assertTrue(any("Пропущено некорректных строк: 1" in text for _, text in telegram.messages))

    def test_unauthorized_chat_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            manager = FakeManager()
            app = bot.BotApp(config, telegram, manager)

            app.handle_update(
                {
                    "update_id": 2,
                    "message": {"chat": {"id": 99}, "text": "/scan"},
                }
            )

            self.assertEqual(telegram.messages, [])
            self.assertEqual(manager.started, [])


if __name__ == "__main__":
    unittest.main()
