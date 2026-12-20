from pathlib import Path
import tempfile
import threading
import unittest

from core.config import Config
from core.repo_list import GitHubRepo
from core.repo_scanner import RepoScanResult
from core.scan_manager import ScanManager


def _buttons(markup: dict | None) -> list[dict]:
    if not markup:
        return []
    return [button for row in markup.get("inline_keyboard", []) for button in row]


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    def send_message(self, chat_id, text: str, reply_markup=None) -> bool:
        self.messages.append(
            {"chat_id": str(chat_id), "text": text, "reply_markup": reply_markup}
        )
        return True

    def edit_message_text(self, chat_id, message_id: int, text: str, reply_markup=None) -> bool:
        return True

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        return True


class ScanManagerTests(unittest.TestCase):
    def _config(self, temp_dir: str) -> Config:
        root = Path(temp_dir)
        return Config(
            telegram_bot_token="unused",
            github_token="github-token",
            results_dir=root / "results",
            state_dir=root / "state",
            scan_timeout=77,
            trufflehog_bin="custom-trufflehog",
        )

    def test_scan_reports_findings_errors_and_final_progress(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            calls: list[dict] = []
            ok_repo = GitHubRepo("acme", "ok", "https://github.com/acme/ok")
            bad_repo = GitHubRepo("acme", "bad", "https://github.com/acme/bad")

            def fake_scanner(**kwargs):
                calls.append(kwargs)
                repo = kwargs["repo"]
                result_path = config.results_dir / f"{repo.name}.json"
                if repo.name == "bad":
                    return RepoScanResult(repo, "error", (), result_path, "trufflehog exited with code 1")
                finding = {
                    "detector": "AWS",
                    "file": "config.env",
                    "line": 4,
                    "commit": "a" * 40,
                    "masked_secret": "UNIT-TES...",
                }
                return RepoScanResult(repo, "ok", (finding,), result_path, None)

            manager = ScanManager(config, telegram, scanner=fake_scanner)
            self.assertTrue(manager.start([ok_repo, bad_repo], "42"))
            manager.wait(timeout=2)

            self.assertFalse(manager.is_running())
            progress = manager.progress()
            self.assertEqual(progress.total, 2)
            self.assertEqual(progress.completed, 2)
            self.assertEqual(progress.findings, 1)
            self.assertEqual(progress.errors, 1)
            self.assertEqual(progress.current_repo, "")

            self.assertEqual(len(calls), 2)
            for call in calls:
                self.assertEqual(call["output_dir"], config.results_dir)
                self.assertEqual(call["github_token"], "github-token")
                self.assertEqual(call["timeout"], 77)
                self.assertEqual(call["trufflehog_bin"], "custom-trufflehog")

            alert = telegram.messages[0]
            self.assertIn("Verified-находки", alert["text"])
            self.assertIn("UNIT-TES...", alert["text"])

            summary = telegram.messages[-1]
            self.assertIn("2/2", summary["text"])
            self.assertIn("acme/bad: trufflehog exited with code 1", summary["text"])
            self.assertEqual(
                {button["callback_data"] for button in _buttons(summary["reply_markup"])},
                {"rerun", "enter_links", "status", "menu"},
            )

    def test_second_scan_is_rejected_while_first_is_running(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            repo = GitHubRepo("acme", "slow", "https://github.com/acme/slow")
            started = threading.Event()
            release = threading.Event()

            def blocking_scanner(**kwargs):
                started.set()
                release.wait(timeout=2)
                return RepoScanResult(repo, "ok", (), config.results_dir / "slow.json", None)

            manager = ScanManager(config, telegram, scanner=blocking_scanner)
            self.assertTrue(manager.start([repo], "42"))
            self.assertTrue(started.wait(timeout=1))
            self.assertFalse(manager.start([repo], "42"))
            release.set()
            manager.wait(timeout=2)
            self.assertFalse(manager.is_running())

    def test_unexpected_scanner_exception_is_reported_safely(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            repo = GitHubRepo("acme", "boom", "https://github.com/acme/boom")

            def failing_scanner(**kwargs):
                raise RuntimeError("secret-detail-that-must-not-be-shown")

            manager = ScanManager(config, telegram, scanner=failing_scanner)
            with self.assertLogs("core.scan_manager", level="ERROR") as captured_logs:
                manager.start([repo], "42")
                manager.wait(timeout=2)

            self.assertEqual(manager.progress().errors, 1)
            summary = telegram.messages[-1]["text"]
            self.assertIn("внутренняя ошибка сканирования", summary)
            self.assertNotIn("secret-detail-that-must-not-be-shown", summary)
            self.assertNotIn("secret-detail-that-must-not-be-shown", "\n".join(captured_logs.output))


if __name__ == "__main__":
    unittest.main()
