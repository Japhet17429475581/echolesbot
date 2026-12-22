import os
import unittest
from unittest import mock

from core.finding_filter import FindingFilter, FindingFilterConfigError


def _finding(
    file_path: str,
    secret: str = "AKIAZ7XQ4M2N8R5TPQ",
    detector: str = "AWS",
) -> dict:
    return {
        "detector": detector,
        "file": file_path,
        "line": 1,
        "commit": "a" * 40,
        "secret": secret,
    }


class FindingFilterTests(unittest.TestCase):
    def test_default_filter_skips_test_mock_fixture_and_example_paths(self) -> None:
        finding_filter = FindingFilter.defaults()

        for path in (
            "tests/test_auth.py",
            "pkg/__tests__/client.js",
            "src/mocks/api.ts",
            "src/__mocks__/user.ts",
            "fixtures/credentials.json",
            "examples/demo.py",
            "internal/testdata/keys.txt",
            "src/client.test.ts",
            "src/mock_server.py",
            ".env.example",
        ):
            with self.subTest(path=path):
                self.assertTrue(finding_filter.should_skip(_finding(path)))

    def test_default_filter_does_not_skip_normal_source_paths(self) -> None:
        finding_filter = FindingFilter.defaults()

        for path in (
            "src/config/prod.env",
            "service/auth.py",
            "src/contest.py",
            "deploy/application.yaml",
        ):
            with self.subTest(path=path):
                self.assertFalse(finding_filter.should_skip(_finding(path)))

    def test_default_filter_skips_placeholder_and_demo_secrets(self) -> None:
        finding_filter = FindingFilter.defaults()
        secrets = (
            "AKIAIOSFODNN7EXAMPLE",
            "ghp_TestOnlyNotARealToken1234567890ABCDE",
            "test_secret_value_123",
            "your_token_here",
            "https://admin:admin@the-internet.herokuapp.com",
            "http://localhost:8080/login",
        )

        for secret in secrets:
            with self.subTest(secret=secret):
                self.assertTrue(
                    finding_filter.should_skip(
                        _finding("src/config.env", secret=secret)
                    )
                )

    def test_environment_adds_custom_patterns_and_detectors(self) -> None:
        env = {
            "FINDING_FILTER_ENABLED": "true",
            "FINDING_EXTRA_PATH_PATTERNS": r"generated/;vendor/",
            "FINDING_EXTRA_SECRET_PATTERNS": r"internal-only",
            "FINDING_EXTRA_EXCLUDE_DETECTORS": "URI;CustomDetector",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            finding_filter = FindingFilter.from_env()

        self.assertTrue(finding_filter.should_skip(_finding("generated/keys.txt")))
        self.assertTrue(finding_filter.should_skip(_finding("vendor/a/b.go")))
        self.assertTrue(
            finding_filter.should_skip(_finding("src/app.py", secret="internal-only-value"))
        )
        self.assertTrue(
            finding_filter.should_skip(_finding("src/app.py", detector="URI"))
        )

    def test_filter_can_be_disabled_from_environment(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"FINDING_FILTER_ENABLED": "false"},
            clear=True,
        ):
            finding_filter = FindingFilter.from_env()

        self.assertFalse(
            finding_filter.should_skip(_finding("tests/test_auth.py", secret="mock"))
        )

    def test_invalid_environment_configuration_fails(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"FINDING_EXTRA_PATH_PATTERNS": "["},
            clear=True,
        ):
            with self.assertRaises(FindingFilterConfigError):
                FindingFilter.from_env()

        with mock.patch.dict(
            os.environ,
            {"FINDING_FILTER_ENABLED": "maybe"},
            clear=True,
        ):
            with self.assertRaises(FindingFilterConfigError):
                FindingFilter.from_env()


if __name__ == "__main__":
    unittest.main()
