from pathlib import Path
import json
import tempfile
import threading
import unittest

from core.config import Config
from core.reply_keyboard import finished_reply_keyboard
from core.repo_list import GitHubRepo
from core.repo_scanner import RepoScanResult, ScanMode
from core.scan_manager import ScanManager

class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.documents: list[dict] = []

    def send_message(self, chat_id, text: str, reply_markup=None) -> bool:
        self.messages.append(
            {"chat_id": str(chat_id), "text": text, "reply_markup": reply_markup}
        )
        return True

    def edit_message_text(self, chat_id, message_id: int, text: str, reply_markup=None) -> bool:
        return True

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        return True

    def send_document(
        self,
        chat_id,
        filename: str,
        content: bytes,
        caption: str | None = None,
    ) -> bool:
        self.documents.append(
            {
                "chat_id": str(chat_id),
                "filename": filename,
                "content": content,
                "caption": caption,
            }
        )
        return True


class ScanManagerTests(unittest.TestCase):
    def _config(
        self,
        temp_dir: str,
        scan_workers: int = 1,
        trufflehog_concurrency: int = 4,
    ) -> Config:
        root = Path(temp_dir)
        return Config(
            telegram_bot_token="unused",
            github_token="github-token",
            results_dir=root / "results",
            state_dir=root / "state",
            scan_timeout=77,
            trufflehog_bin="custom-trufflehog",
            scan_workers=scan_workers,
            trufflehog_concurrency=trufflehog_concurrency,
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
                    "secret": "FULL-SECRET-VALUE-0123456789",
                    "masked_secret": "UNIT-TES...",
                    "verification": "verified",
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
                self.assertEqual(call["mode"], ScanMode.VERIFIED)
                self.assertEqual(call["trufflehog_concurrency"], 4)
                self.assertIsNotNone(call["cancel_event"])

            self.assertEqual(len(telegram.messages), 1)
            self.assertEqual(
                [doc["filename"] for doc in telegram.documents],
                ["acme__ok_1.json"],
            )
            ok_report = json.loads(telegram.documents[0]["content"].decode("utf-8"))
            self.assertEqual(ok_report["repository"], "https://github.com/acme/ok")
            self.assertEqual(ok_report["report_number"], 1)
            self.assertEqual(ok_report["mode"], "verified")
            self.assertEqual(ok_report["status"], "ok")
            self.assertEqual(ok_report["finding_count"], 1)
            self.assertEqual(ok_report["findings"][0]["secret"], "FULL-SECRET-VALUE-0123456789")
            self.assertEqual(ok_report["findings"][0]["verification"], "verified")
            summary = telegram.messages[-1]
            self.assertIn("2/2", summary["text"])
            self.assertIn("acme/bad: trufflehog exited with code 1", summary["text"])
            self.assertEqual(summary["reply_markup"], finished_reply_keyboard())

    def test_duplicate_repositories_are_scanned_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            calls: list[str] = []
            first = GitHubRepo("Acme", "Repo", "https://github.com/Acme/Repo")
            second = GitHubRepo("acme", "repo", "https://github.com/acme/repo")

            def fake_scanner(**kwargs):
                repo = kwargs["repo"]
                calls.append(repo.full_name)
                return RepoScanResult(repo, "ok", (), config.results_dir / "repo.json", None)

            manager = ScanManager(config, telegram, scanner=fake_scanner)
            self.assertTrue(manager.start([first, second, first], "42"))
            manager.wait(timeout=2)

            self.assertEqual(calls, ["Acme/Repo"])
            self.assertEqual(manager.progress().total, 1)
            self.assertEqual(manager.progress().completed, 1)
            self.assertEqual(telegram.documents, [])

    def test_parallel_workers_scan_multiple_repositories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir, scan_workers=2)
            telegram = FakeTelegram()
            repos = [
                GitHubRepo("acme", f"repo-{index}", f"https://github.com/acme/repo-{index}")
                for index in range(1, 4)
            ]
            started: list[str] = []
            lock = threading.Lock()
            two_started = threading.Event()
            release = threading.Event()

            def parallel_scanner(**kwargs):
                repo = kwargs["repo"]
                with lock:
                    started.append(repo.name)
                    if len(started) >= 2:
                        two_started.set()
                if repo.name in {"repo-1", "repo-2"}:
                    self.assertTrue(release.wait(timeout=2))
                return RepoScanResult(repo, "ok", (), config.results_dir / f"{repo.name}.json", None)

            manager = ScanManager(config, telegram, scanner=parallel_scanner)
            self.assertTrue(manager.start(repos, "42"))
            self.assertTrue(two_started.wait(timeout=1))
            self.assertEqual({name for _job_id, name in manager.active_jobs()}, {
                "acme/repo-1",
                "acme/repo-2",
            })

            release.set()
            manager.wait(timeout=4)

            self.assertEqual(set(started), {"repo-1", "repo-2", "repo-3"})
            self.assertEqual(len(started), 3)
            progress = manager.progress()
            self.assertEqual(progress.completed, 3)
            self.assertEqual(progress.skipped, 0)
            self.assertEqual(progress.errors, 0)
            self.assertEqual(manager.active_jobs(), ())

    def test_skip_job_stops_only_selected_worker(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir, scan_workers=2)
            telegram = FakeTelegram()
            first = GitHubRepo("acme", "first", "https://github.com/acme/first")
            second = GitHubRepo("acme", "second", "https://github.com/acme/second")
            both_started = threading.Event()
            release_second = threading.Event()
            started: list[str] = []
            lock = threading.Lock()

            def selective_scanner(**kwargs):
                repo = kwargs["repo"]
                with lock:
                    started.append(repo.name)
                    if len(started) == 2:
                        both_started.set()
                if repo.name == "first":
                    stopped = kwargs["cancel_event"].wait(timeout=2)
                    self.assertTrue(stopped)
                    return RepoScanResult(
                        repo,
                        "cancelled",
                        (),
                        config.results_dir / "first.json",
                        "scan cancelled",
                    )
                self.assertTrue(release_second.wait(timeout=2))
                return RepoScanResult(repo, "ok", (), config.results_dir / "second.json", None)

            manager = ScanManager(config, telegram, scanner=selective_scanner)
            manager.start([first, second], "42")
            self.assertTrue(both_started.wait(timeout=1))
            active = dict((name, job_id) for job_id, name in manager.active_jobs())
            self.assertTrue(manager.skip_job(active["acme/first"]))
            self.assertFalse(manager.skip_job(99999))
            release_second.set()
            manager.wait(timeout=3)

            self.assertEqual(set(started), {"first", "second"})
            progress = manager.progress()
            self.assertFalse(progress.cancelled)
            self.assertEqual(progress.skipped, 1)
            self.assertEqual(progress.completed, 1)
            self.assertEqual(telegram.documents, [])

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

    def test_unverified_mode_is_reflected_in_report_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            repo = GitHubRepo("acme", "raw", "https://github.com/acme/raw")
            finding = {
                "detector": "Generic",
                "file": "leak.txt",
                "line": 2,
                "commit": "c" * 40,
                "secret": "FULL-UNVERIFIED-SECRET-0123456789",
                "masked_secret": "FULL-UNV...",
                "verification": "unverified",
            }

            def raw_scanner(**kwargs):
                return RepoScanResult(
                    repo,
                    "ok",
                    (finding,),
                    config.results_dir / "raw.json",
                    None,
                )

            manager = ScanManager(config, telegram, scanner=raw_scanner)
            self.assertTrue(manager.start([repo], "42", mode=ScanMode.UNVERIFIED))
            manager.wait(timeout=2)

            self.assertEqual(len(telegram.messages), 1)
            report = json.loads(telegram.documents[0]["content"].decode("utf-8"))
            self.assertEqual(report["mode"], "unverified")
            self.assertEqual(report["findings"][0]["secret"], "FULL-UNVERIFIED-SECRET-0123456789")
            self.assertEqual(report["findings"][0]["verification"], "unverified")
            summary = telegram.messages[-1]["text"]
            self.assertIn("Режим: без проверки ключей", summary)
            self.assertIn("Находок: 1", summary)
            self.assertEqual(telegram.messages[-1]["reply_markup"], finished_reply_keyboard())

    def test_cancel_stops_current_repo_and_skips_remaining(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            repos = [
                GitHubRepo("acme", "first", "https://github.com/acme/first"),
                GitHubRepo("acme", "second", "https://github.com/acme/second"),
            ]
            started = threading.Event()
            scanned: list[str] = []

            def cancellable_scanner(**kwargs):
                repo = kwargs["repo"]
                scanned.append(repo.name)
                started.set()
                kwargs["cancel_event"].wait(timeout=2)
                return RepoScanResult(
                    repo,
                    "cancelled",
                    (),
                    config.results_dir / f"{repo.name}.json",
                    "scan cancelled",
                )

            manager = ScanManager(config, telegram, scanner=cancellable_scanner)
            self.assertTrue(manager.start(repos, "42", mode=ScanMode.UNVERIFIED))
            self.assertTrue(started.wait(timeout=1))
            self.assertTrue(manager.cancel())
            manager.wait(timeout=2)

            self.assertFalse(manager.is_running())
            self.assertFalse(manager.cancel())
            self.assertEqual(scanned, ["first"])
            progress = manager.progress()
            self.assertTrue(progress.cancelled)
            self.assertEqual(progress.completed, 0)
            self.assertEqual(progress.mode, ScanMode.UNVERIFIED)
            summary = telegram.messages[-1]["text"]
            self.assertIn("Сканирование отменено", summary)
            self.assertIn("Режим: без проверки ключей", summary)
            self.assertEqual(telegram.documents, [])

    def test_skip_current_repo_continues_with_next_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = self._config(temp_dir)
            telegram = FakeTelegram()
            repos = [
                GitHubRepo("acme", "first", "https://github.com/acme/first"),
                GitHubRepo("acme", "second", "https://github.com/acme/second"),
            ]
            started = threading.Event()
            scanned: list[str] = []

            def skip_first_scanner(**kwargs):
                repo = kwargs["repo"]
                scanned.append(repo.name)
                if repo.name == "first":
                    started.set()
                    stopped = kwargs["cancel_event"].wait(timeout=2)
                    self.assertTrue(stopped)
                    return RepoScanResult(
                        repo,
                        "cancelled",
                        (),
                        config.results_dir / "first.json",
                        "scan cancelled",
                    )
                return RepoScanResult(repo, "ok", (), config.results_dir / "second.json", None)

            manager = ScanManager(config, telegram, scanner=skip_first_scanner)
            self.assertTrue(manager.start(repos, "42"))
            self.assertTrue(started.wait(timeout=1))
            self.assertTrue(manager.skip_current())
            manager.wait(timeout=3)

            self.assertEqual(scanned, ["first", "second"])
            progress = manager.progress()
            self.assertFalse(progress.cancelled)
            self.assertEqual(progress.skipped, 1)
            self.assertEqual(progress.completed, 1)
            self.assertEqual(progress.total, 2)
            self.assertEqual(telegram.documents, [])
            summary = telegram.messages[-1]["text"]
            self.assertIn("Пропущено репозиториев: 1", summary)
            self.assertEqual(telegram.messages[-1]["reply_markup"], finished_reply_keyboard())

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
