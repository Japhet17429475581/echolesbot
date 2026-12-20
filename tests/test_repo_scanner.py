import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from core.repo_list import GitHubRepo
from core.repo_scanner import build_trufflehog_command, parse_verified_findings, scan_repository
from utils.secrets import mask_secret


REPO = GitHubRepo(
    owner="acme",
    name="widgets",
    url="https://github.com/acme/widgets",
)
RAW_SECRET = "UNIT-TEST-SECRET-0123456789"
UNVERIFIED_SECRET = "UNVERIFIED-VALUE-SHOULD-NOT-LEAK"
LOB_SECRET = "LOB-VALUE-SHOULD-NOT-LEAK-EITHER"


def _json_line(item: dict) -> str:
    return json.dumps(item)


class SecretMaskingTests(unittest.TestCase):
    def test_long_secret_reveals_only_first_eight_characters(self) -> None:
        self.assertEqual(mask_secret(RAW_SECRET), "UNIT-TES...")

    def test_short_secret_is_not_disclosed(self) -> None:
        self.assertEqual(mask_secret("12345678"), "[redacted]")
        self.assertEqual(mask_secret(None), "[redacted]")


class TruffleHogOutputTests(unittest.TestCase):
    def test_only_verified_non_lob_findings_are_kept_and_sanitized(self) -> None:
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
        self.assertEqual(
            findings[0],
            {
                "detector": "AWS",
                "file": "config/prod.env",
                "line": 12,
                "commit": "a" * 40,
                "masked_secret": "UNIT-TES...",
            },
        )
        serialized = json.dumps(findings)
        self.assertNotIn(RAW_SECRET, serialized)
        self.assertNotIn(UNVERIFIED_SECRET, serialized)
        self.assertNotIn(LOB_SECRET, serialized)
        self.assertNotIn("sensitive extra data", serialized)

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
        self.assertNotIn("short", json.dumps(findings))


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
            self.assertEqual(payload["findings"][0]["masked_secret"], "UNIT-TES...")
            self.assertNotIn(RAW_SECRET, result_text)
            self.assertNotIn("Raw", payload["findings"][0])

        self.assertEqual(captured["command"][1], "github")
        self.assertIn("--results=verified", captured["command"])
        self.assertIn("--exclude-detectors=Lob", captured["command"])
        self.assertIn("--json", captured["command"])
        self.assertEqual(captured["kwargs"]["env"]["GITHUB_TOKEN"], "github-unit-token")
        self.assertNotIn("TELEGRAM_BOT_TOKEN", captured["kwargs"]["env"])
        self.assertNotIn("UNRELATED_SECRET", captured["kwargs"]["env"])
        self.assertEqual(captured["kwargs"]["env"]["GIT_TERMINAL_PROMPT"], "0")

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


if __name__ == "__main__":
    unittest.main()
