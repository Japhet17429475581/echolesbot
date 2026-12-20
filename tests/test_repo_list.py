import unittest

from core.repo_list import GitHubRepo, parse_github_repo, parse_repo_lines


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


if __name__ == "__main__":
    unittest.main()
