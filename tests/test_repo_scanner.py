import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from core.repo_list import GitHubRepo
from core.repo_scanner import (
    ScanMode,
    _run_subprocess,
    build_trufflehog_command,
    parse_findings,
    parse_verified_findings,
    scan_repository,
)
from utils.secrets import mask_secret


REPO = GitHubRepo(
    owner="acme",
    name="widgets",
    url="https://github.com/acme/widgets",
)
RAW_SECRET = "UNIT-LIVE-LOOKING-0123456789"
UNVERIFIED_SECRET = "UNVERIFIED-VALUE-SHOULD-NOT-LEAK"
LOB_SECRET = "LOB-VALUE-SHOULD-NOT-LEAK-EITHER"


def _json_line(item: dict) -> str:
    return json.dumps(item)


class SecretMaskingTests(unittest.TestCase):
    def test_long_secret_reveals_only_first_eight_characters(self) -> None:
        self.assertEqual(mask_secret(RAW_SECRET), "UNIT-LIV...")

    def test_short_secret_is_not_disclosed(self) -> None:
        self.assertEqual(mask_secret("12345678"), "[redacted]")
        self.assertEqual(mask_secret(None), "[redacted]")


class TruffleHogOutputTests(unittest.TestCase):
    def test_verified_mode_keeps_only_verified_non_lob_findings(self) -> None:
        output = "\n".join(
            [
                _json_line(
                    {
                        "SourceMetadata": {
                            "Data": {
                                "Git": {
                                    "commit": "a" * 40,
                                    "file": "config/prod.env",
                                    "line": 12,
                                }
                            }
                        },
                        "DetectorName": "AWS",
                        "Verified": True,
                        "Raw": RAW_SECRET,
                        "ExtraData": {"account": "sensitive extra data"},
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {"Data": {"Git": {"commit": "b" * 40, "file": "x"}}},
                        "DetectorName": "GitHub",
                        "Verified": False,
                        "Raw": UNVERIFIED_SECRET,
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {"Data": {"Git": {"commit": "c" * 40, "file": "lob.txt"}}},
                        "DetectorName": "Lob",
                        "Verified": True,
                        "Raw": LOB_SECRET,
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {
                            "Data": {
                                "Git": {"commit": "a" * 40, "file": "config/prod.env", "line": 12}
                            }
                        },
                        "DetectorName": "AWS",
                        "Verified": True,
                        "Raw": RAW_SECRET,
                    }
                ),
            ]
        )

        findings = parse_verified_findings(output)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["detector"], "AWS")
        self.assertEqual(findings[0]["file"], "config/prod.env")
        self.assertEqual(findings[0]["line"], 12)
        self.assertEqual(findings[0]["commit"], "a" * 40)
        self.assertEqual(findings[0]["secret"], RAW_SECRET)
        self.assertEqual(findings[0]["masked_secret"], "UNIT-LIV...")
        self.assertEqual(findings[0]["verification"], "verified")
        self.assertNotIn(UNVERIFIED_SECRET, json.dumps(findings))
        self.assertNotIn(LOB_SECRET, json.dumps(findings))
        self.assertNotIn("sensitive extra data", json.dumps(findings))

    def test_unverified_mode_keeps_all_non_lob_results(self) -> None:
        output = "\n".join(
            [
                _json_line(
                    {
                        "SourceMetadata": {"Data": {"Git": {"commit": "a" * 40, "file": "a"}}},
                        "DetectorName": "AWS",
                        "Verified": False,
                        "Raw": UNVERIFIED_SECRET,
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {"Data": {"Git": {"commit": "b" * 40, "file": "b"}}},
                        "DetectorName": "GitHub",
                        "Raw": "UNKNOWN-SECRET-123456789",
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {"Data": {"Git": {"commit": "c" * 40, "file": "lob"}}},
                        "DetectorName": "Lob",
                        "Verified": False,
                        "Raw": LOB_SECRET,
                    }
                ),
            ]
        )

        findings = parse_findings(output, ScanMode.UNVERIFIED)

        self.assertEqual([finding["detector"] for finding in findings], ["AWS", "GitHub"])
        self.assertEqual([finding["verification"] for finding in findings], ["unverified", "unknown"])
        self.assertEqual(findings[0]["secret"], UNVERIFIED_SECRET)

    def test_short_secret_in_output_stays_redacted(self) -> None:
        output = _json_line(
            {
                "SourceMetadata": {"Data": {"Github": {"commit": "d" * 40, "file": "issue.txt"}}},
                "DetectorName": "Generic",
                "Verified": True,
                "Raw": "short",
            }
        )

        findings = parse_verified_findings(output)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["masked_secret"], "[redacted]")
        self.assertEqual(findings[0]["secret"], "short")


class TruffleHogCommandTests(unittest.TestCase):
    def test_command_contains_required_flags(self) -> None:
        command = build_trufflehog_command(REPO.url)

        self.assertEqual(
            command,
            [
                "trufflehog",
                "github",
                "--repo",
                REPO.url,
                "--results=verified",
                "--exclude-detectors=Lob",
                "--json",
            ],
        )

    def test_unverified_command_disables_live_verification(self) -> None:
        command = build_trufflehog_command(REPO.url, mode=ScanMode.UNVERIFIED)

        self.assertEqual(
            command,
            [
                "trufflehog",
                "github",
                "--repo",
                REPO.url,
                "--no-verification",
                "--results=verified,unverified,unknown",
                "--exclude-detectors=Lob",
                "--json",
            ],
        )

    def test_command_can_use_managed_clone_directory(self) -> None:
        command = build_trufflehog_command(REPO.url, clone_path="/tmp/githawk-clone")

        index = command.index("--clone-path")
        self.assertEqual(command[index + 1], "/tmp/githawk-clone")

    def test_command_can_limit_internal_trufflehog_concurrency(self) -> None:
        command = build_trufflehog_command(REPO.url, concurrency=3)

        index = command.index("--concurrency")
        self.assertEqual(command[index + 1], "3")

    def test_scan_uses_env_token_and_never_writes_raw_output(self) -> None:
        captured: dict = {}
        stdout = _json_line(
            {
                "SourceMetadata": {
                    "Data": {
                        "Git": {"commit": "a" * 40, "file": "secret.txt", "line": 3}
                    }
                },
                "DetectorName": "AWS",
                "Verified": True,
                "Raw": RAW_SECRET,
            }
        )

        def fake_runner(command, **kwargs):
            captured["command"] = command
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        with tempfile.TemporaryDirectory() as temp_dir, mock.patch.dict(
            os.environ,
            {
                "TELEGRAM_BOT_TOKEN": "telegram-secret",
                "GITHUB_TOKEN": "old-token",
                "UNRELATED_SECRET": "must-not-be-inherited",
            },
            clear=False,
        ):
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="github-unit-token",
                timeout=123,
                runner=fake_runner,
            )

            result_text = result.result_path.read_text(encoding="utf-8")
            payload = json.loads(result_text)

            self.assertEqual(result.status, "ok")
            self.assertEqual(payload["verified_count"], 1)
            self.assertEqual(payload["finding_count"], 1)
            self.assertEqual(payload["mode"], "verified")
            self.assertEqual(payload["findings"][0]["masked_secret"], "UNIT-LIV...")
            self.assertEqual(result.findings[0]["secret"], RAW_SECRET)
            self.assertNotIn(RAW_SECRET, result_text)
            self.assertNotIn("Raw", payload["findings"][0])
            self.assertNotIn("secret", payload["findings"][0])

        self.assertEqual(captured["command"][1], "github")
        self.assertIn("--results=verified", captured["command"])
        self.assertIn("--exclude-detectors=Lob", captured["command"])
        self.assertIn("--json", captured["command"])
        self.assertEqual(captured["kwargs"]["env"]["GITHUB_TOKEN"], "github-unit-token")
        self.assertNotIn("TELEGRAM_BOT_TOKEN", captured["kwargs"]["env"])
        self.assertNotIn("UNRELATED_SECRET", captured["kwargs"]["env"])
        self.assertEqual(captured["kwargs"]["env"]["GIT_TERMINAL_PROMPT"], "0")

    def test_unverified_scan_reports_masked_secret_but_no_raw_json(self) -> None:
        stdout = _json_line(
            {
                "SourceMetadata": {"Data": {"Git": {"commit": "f" * 40, "file": "leak.txt"}}},
                "DetectorName": "Generic",
                "Verified": False,
                "Raw": RAW_SECRET,
            }
        )

        def fake_runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="",
                mode=ScanMode.UNVERIFIED,
                runner=fake_runner,
            )
            payload = json.loads(result.result_path.read_text(encoding="utf-8"))

        self.assertEqual(payload["mode"], "unverified")
        self.assertEqual(payload["finding_count"], 1)
        self.assertEqual(payload["verified_count"], 0)
        self.assertEqual(payload["findings"][0]["masked_secret"], "UNIT-LIV...")
        self.assertEqual(payload["findings"][0]["verification"], "unverified")
        self.assertEqual(result.findings[0]["secret"], RAW_SECRET)

    def test_scan_without_github_token_runs_unauthenticated(self) -> None:
        captured: dict = {}

        def fake_runner(command, **kwargs):
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="",
                runner=fake_runner,
            )

        self.assertEqual(result.status, "ok")
        self.assertEqual(result.findings, ())
        self.assertNotIn("GITHUB_TOKEN", captured["kwargs"]["env"])

    def test_scan_filters_test_mock_and_placeholder_findings(self) -> None:
        stdout = "\n".join(
            [
                _json_line(
                    {
                        "SourceMetadata": {
                            "Data": {"Git": {"commit": "a" * 40, "file": "src/prod.env"}}
                        },
                        "DetectorName": "AWS",
                        "Verified": True,
                        "Raw": RAW_SECRET,
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {
                            "Data": {"Git": {"commit": "b" * 40, "file": "tests/test_auth.py"}}
                        },
                        "DetectorName": "Generic",
                        "Verified": True,
                        "Raw": "LIVE-LOOKING-VALUE-IN-TEST-PATH-0123456789",
                    }
                ),
                _json_line(
                    {
                        "SourceMetadata": {
                            "Data": {"Git": {"commit": "c" * 40, "file": "src/app.py"}}
                        },
                        "DetectorName": "GitHub",
                        "Verified": True,
                        "Raw": "ghp_TestOnlyNotARealToken1234567890ABCDE",
                    }
                ),
            ]
        )

        def fake_runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="",
                runner=fake_runner,
            )
            payload = json.loads(result.result_path.read_text(encoding="utf-8"))

        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0]["file"], "src/prod.env")
        self.assertEqual(payload["finding_count"], 1)
        self.assertEqual([finding["file"] for finding in payload["findings"]], ["src/prod.env"])

    def test_scan_with_only_filtered_findings_writes_empty_report(self) -> None:
        stdout = _json_line(
            {
                "SourceMetadata": {
                    "Data": {"Git": {"commit": "d" * 40, "file": "src/mock_server.py"}}
                },
                "DetectorName": "Generic",
                "Verified": True,
                "Raw": "mock-value-0123456789",
            }
        )

        def fake_runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="",
                runner=fake_runner,
            )
            payload = json.loads(result.result_path.read_text(encoding="utf-8"))

        self.assertEqual(result.findings, ())
        self.assertEqual(payload["finding_count"], 0)
        self.assertEqual(payload["findings"], [])

    def test_nonzero_exit_is_saved_without_stdout_or_stderr(self) -> None:
        def failing_runner(command, **kwargs):
            return subprocess.CompletedProcess(
                command,
                1,
                stdout=_json_line({"Verified": True, "Raw": RAW_SECRET}),
                stderr=f"failure containing {RAW_SECRET}",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="token",
                runner=failing_runner,
            )
            result_text = result.result_path.read_text(encoding="utf-8")

        self.assertEqual(result.status, "error")
        self.assertEqual(result.findings, ())
        self.assertEqual(result.error, "trufflehog exited with code 1")
        self.assertNotIn(RAW_SECRET, result_text)

    def test_timeout_never_serializes_partial_secret_output(self) -> None:
        def timeout_runner(command, **kwargs):
            raise subprocess.TimeoutExpired(command, 1, output=RAW_SECRET)

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="token",
                timeout=5,
                runner=timeout_runner,
            )
            result_text = result.result_path.read_text(encoding="utf-8")

        self.assertEqual(result.status, "timeout")
        self.assertEqual(result.error, "scan exceeded 5 seconds")
        self.assertNotIn(RAW_SECRET, result_text)

    def test_preset_cancel_event_skips_runner(self) -> None:
        cancel_event = threading.Event()
        cancel_event.set()
        called = False

        def fake_runner(command, **kwargs):
            nonlocal called
            called = True
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as temp_dir:
            result = scan_repository(
                REPO,
                output_dir=temp_dir,
                github_token="",
                cancel_event=cancel_event,
                runner=fake_runner,
            )
            payload = json.loads(result.result_path.read_text(encoding="utf-8"))

        self.assertFalse(called)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.error, "scan cancelled")
        self.assertEqual(payload["status"], "cancelled")

    def test_running_subprocess_is_terminated_by_cancel_event(self) -> None:
        cancel_event = threading.Event()
        outcome: dict = {}
        command = [sys.executable, "-c", "import time; time.sleep(30)"]

        thread = threading.Thread(
            target=lambda: outcome.setdefault(
                "value",
                _run_subprocess(command, os.environ.copy(), timeout=30, cancel_event=cancel_event),
            )
        )
        thread.start()
        time.sleep(0.3)
        cancel_event.set()
        thread.join(timeout=3)

        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome["value"][:2], ("cancelled", "scan cancelled"))

    def test_managed_clone_directory_is_cleaned_after_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            clone_dir = Path(temp_dir) / "clone"
            clone_dir.mkdir()

            with mock.patch("core.repo_scanner.tempfile.mkdtemp", return_value=str(clone_dir)), mock.patch(
                "core.repo_scanner._run_subprocess",
                return_value=("cancelled", "scan cancelled", ""),
            ):
                result = scan_repository(
                    REPO,
                    output_dir=Path(temp_dir) / "results",
                    github_token="",
                )

            self.assertEqual(result.status, "cancelled")
            self.assertFalse(clone_dir.exists())


if __name__ == "__main__":
    unittest.main()
