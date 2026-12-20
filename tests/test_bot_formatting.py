from pathlib import Path
import tempfile
import unittest

import bot
from core.repo_list import GitHubRepo


REPO = GitHubRepo("acme", "widgets", "https://github.com/acme/widgets")


class BotFormattingTests(unittest.TestCase):
    def test_alert_contains_only_required_safe_fields(self) -> None:
        message = bot.format_repo_alert(
            REPO,
            (
                {
                    "detector": "AWS",
                    "file": "config/prod.env",
                    "line": 7,
                    "commit": "a" * 40,
                    "masked_secret": "UNIT-TES...",
                    "Raw": "MUST-NOT-APPEAR",
                },
            ),
        )

        self.assertIn("AWS", message)
        self.assertIn("config/prod.env:7", message)
        self.assertIn("a" * 40, message)
        self.assertIn("UNIT-TES...", message)
        self.assertNotIn("MUST-NOT-APPEAR", message)

    def test_split_message_respects_limit_and_preserves_lines(self) -> None:
        text = "\n".join(f"line-{index:03d}" for index in range(80))
        chunks = bot.split_message(text, limit=40)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 40 for chunk in chunks))
        self.assertEqual("\n".join(chunks), text)

    def test_split_message_splits_one_huge_line(self) -> None:
        text = "x" * 95
        chunks = bot.split_message(text, limit=40)

        self.assertTrue(all(len(chunk) <= 40 for chunk in chunks))
        self.assertEqual("".join(chunks), text)


class PollingOffsetTests(unittest.TestCase):
    def test_update_offset_is_persisted(self) -> None:
        class FakeClient:
            def __init__(self) -> None:
                self.calls = 0

            def get_updates(self, offset):
                self.calls += 1
                if self.calls == 1:
                    return [{"update_id": 41, "message": {}}]
                raise KeyboardInterrupt

        class FakeApp:
            def __init__(self) -> None:
                self.processed = []

            def handle_update(self, update) -> None:
                self.processed.append(update["update_id"])

        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            fake_app = FakeApp()

            with self.assertRaises(KeyboardInterrupt):
                bot.run_polling(FakeClient(), fake_app, state_dir)

            self.assertEqual(fake_app.processed, [41])
            self.assertEqual(bot.load_last_update_id(state_dir), 41)


if __name__ == "__main__":
    unittest.main()
