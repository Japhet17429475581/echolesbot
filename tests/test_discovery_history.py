from pathlib import Path
import tempfile
import unittest

from core.discovery_history import DiscoveryHistory
from core.github_discovery import RepoSearchCandidate
from core.repo_list import GitHubRepo


class DiscoveryHistoryTests(unittest.TestCase):
    def test_remembered_repositories_are_unique_case_insensitive_and_persistent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state" / "discovery_seen.json"
            first = RepoSearchCandidate(
                repo=GitHubRepo("Acme", "One", "https://github.com/Acme/One"),
                stars=1,
                language=None,
                updated_at="",
                pushed_at="",
                description="",
                size_kb=1,
                forks=0,
                is_fork=False,
                is_archived=False,
            )
            history = DiscoveryHistory(path)
            history.remember([first, "acme/one", GitHubRepo("ACME", "TWO", "https://github.com/ACME/TWO")])

            self.assertEqual(history.seen_keys(), {"acme/one", "acme/two"})
            reloaded = DiscoveryHistory(path)
            self.assertEqual(reloaded.seen_keys(), {"acme/one", "acme/two"})

    def test_corrupt_history_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "discovery_seen.json"
            path.write_text("not-json", encoding="utf-8")

            history = DiscoveryHistory(path)

            self.assertEqual(history.seen_keys(), set())

    def test_history_is_bounded_to_newest_items(self) -> None:
        history = DiscoveryHistory(max_items=2)
        history.remember(["acme/one", "acme/two", "acme/three"])

        self.assertEqual(history.seen_keys(), {"acme/two", "acme/three"})


if __name__ == "__main__":
    unittest.main()
