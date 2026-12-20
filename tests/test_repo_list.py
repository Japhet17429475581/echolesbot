from pathlib import Path
import tempfile
import unittest

from core.repo_list import (
    GitHubRepo,
    RepoListReadError,
    load_repo_list,
    parse_github_repo,
    parse_repo_lines,
    save_repo_list,
)


class GitHubRepoParsingTests(unittest.TestCase):
    def test_valid_url_is_normalized(self) -> None:
        repo = parse_github_repo("https://www.github.com/Owner/Repo.git/")

        self.assertEqual(repo, GitHubRepo("Owner", "Repo", "https://github.com/Owner/Repo"))
        self.assertEqual(repo.full_name, "Owner/Repo")

    def test_invalid_urls_are_rejected(self) -> None:
        invalid_urls = [
            "http://github.com/owner/repo",
            "https://gitlab.com/owner/repo",
            "https://user:pass@github.com/owner/repo",
            "https://github.com:443/owner/repo",
            "https://github.com/owner/repo/tree/main",
            "https://github.com/owner/repo?tab=readme",
            "https://github.com/owner/repo#readme",
            "https://github.com/owner",
            "https://github.com/../repo",
            "git@github.com:owner/repo.git",
        ]

        for value in invalid_urls:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_github_repo(value)

    def test_lines_deduplicate_and_report_invalid_line_numbers(self) -> None:
        result = parse_repo_lines(
            "\n".join(
                [
                    "# comment",
                    "https://github.com/Owner/Repo",
                    "",
                    "https://github.com/owner/repo.git",
                    "http://github.com/owner/other",
                    "https://github.com/owner/valid",
                ]
            )
        )

        self.assertEqual([repo.full_name for repo in result.repos], ["Owner/Repo", "owner/valid"])
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0].line, 5)


class RepoListStorageTests(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "nested" / "repos.txt"
            repos = [
                GitHubRepo("owner-one", "repo-one", "https://github.com/owner-one/repo-one"),
                GitHubRepo("owner-two", "repo-two", "https://github.com/owner-two/repo-two"),
            ]

            save_repo_list(path, repos)
            loaded = load_repo_list(path)

            self.assertEqual(loaded.repos, tuple(repos))
            self.assertEqual(loaded.errors, ())
            self.assertEqual(
                path.read_text(encoding="utf-8"),
                "https://github.com/owner-one/repo-one\nhttps://github.com/owner-two/repo-two\n",
            )

    def test_load_rejects_binary_data(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "repos.txt"
            path.write_bytes(b"\xff\xfe\x00")

            with self.assertRaises(RepoListReadError):
                load_repo_list(path)
