import unittest

from core.bot_app import BotApp
from core.github_discovery import (
    DiscoveryError,
    DiscoveryResult,
    RepoSearchCandidate,
    RepoSearchFilters,
    build_search_query,
)
from core.repo_list import GitHubRepo
from core.repo_scanner import ScanMode


def _buttons(markup: dict | None) -> list[dict]:
    if not markup:
        return []
    return [button for row in markup.get("inline_keyboard", []) for button in row]


def _callback(data: str, message_id: int = 100) -> dict:
    return {
        "callback_query": {
            "id": f"cb-{data}",
            "data": data,
            "message": {"message_id": message_id, "chat": {"id": 42}},
        }
    }


def _message(text: str) -> dict:
    return {"update_id": 1, "message": {"chat": {"id": 42}, "text": text}}


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.edits: list[dict] = []
        self.callback_answers: list[tuple[str, str | None]] = []

    def send_message(self, chat_id, text: str, reply_markup=None) -> bool:
        self.messages.append({"chat_id": str(chat_id), "text": text, "reply_markup": reply_markup})
        return True

    def edit_message_text(self, chat_id, message_id: int, text: str, reply_markup=None) -> bool:
        self.edits.append(
            {"chat_id": str(chat_id), "message_id": message_id, "text": text, "reply_markup": reply_markup}
        )
        return True

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        self.callback_answers.append((callback_query_id, text))
        return True


class FakeManager:
    def __init__(self) -> None:
        self.started: list[dict] = []

    def start(self, repos, chat_id: str, mode=ScanMode.VERIFIED, completion_keyboard=None) -> bool:
        self.started.append(
            {
                "repos": tuple(repos),
                "chat_id": chat_id,
                "mode": mode,
                "completion_keyboard": completion_keyboard,
            }
        )
        return True


class FakeDiscovery:
    def __init__(self) -> None:
        self.calls: list[RepoSearchFilters] = []
        self.excludes: list[set[str]] = []
        self.error: Exception | None = None

    def search(
        self,
        filters: RepoSearchFilters,
        exclude: set[str] | None = None,
    ) -> DiscoveryResult:
        self.calls.append(filters)
        self.excludes.append(set(exclude or ()))
        if self.error is not None:
            raise self.error
        call_number = len(self.calls)
        repo_name = "telegram-bot" if call_number == 1 else f"telegram-bot-{call_number}"
        candidate = RepoSearchCandidate(
            repo=GitHubRepo("acme", repo_name, f"https://github.com/acme/{repo_name}"),
            stars=42,
            language="Python",
            updated_at="2026-12-18T10:00:00Z",
            pushed_at="2026-12-18T09:00:00Z",
            description="Example bot",
            size_kb=2048,
            forks=5,
            is_fork=False,
            is_archived=False,
        )
        return DiscoveryResult(
            query=build_search_query(filters),
            total_count=137,
            candidates=(candidate,),
        )


class DiscoveryFlowTests(unittest.TestCase):
    def _app(self):
        telegram = FakeTelegram()
        manager = FakeManager()
        discovery = FakeDiscovery()
        return BotApp(telegram, manager, discovery), telegram, manager, discovery

    def test_preset_flow_starts_discovery_scan_and_replay_buttons_work(self) -> None:
        app, telegram, manager, discovery = self._app()

        app.handle_update(_callback("discovery_start"))
        self.assertIn("шаг 1/3", telegram.edits[-1]["text"])

        app.handle_update(_callback("discovery_mode_unverified"))
        self.assertIn("без проверки ключей", telegram.edits[-1]["text"])

        app.handle_update(_callback("discovery_preset_small"))
        self.assertIn("stars:0..49", telegram.edits[-1]["text"])

        app.handle_update(_callback("discovery_limit_10"))
        self.assertEqual(len(discovery.calls), 1)
        filters = discovery.calls[0]
        self.assertEqual((filters.stars_min, filters.stars_max, filters.limit), (0, 49, 10))
        preview = telegram.edits[-1]
        self.assertIn("Результаты GitHub Search", preview["text"])
        self.assertIn("acme/telegram-bot", preview["text"])
        self.assertIn("Режим сканирования: без проверки ключей", preview["text"])
        self.assertEqual(
            {button["callback_data"] for button in _buttons(preview["reply_markup"])},
            {"discovery_run", "discovery_refresh", "discovery_edit", "discovery_cancel"},
        )

        app.handle_update(_callback("discovery_run", message_id=101))
        self.assertEqual(len(manager.started), 1)
        started = manager.started[0]
        self.assertEqual(started["mode"], ScanMode.UNVERIFIED)
        self.assertEqual([repo.full_name for repo in started["repos"]], ["acme/telegram-bot"])
        finished_callbacks = {
            button["callback_data"] for button in _buttons(started["completion_keyboard"])
        }
        self.assertEqual(
            finished_callbacks,
            {"discovery_replay_search", "rerun", "discovery_start", "menu", "close_actions"},
        )

        app.handle_update(_callback("rerun", message_id=102))
        self.assertEqual(len(manager.started), 2)
        self.assertEqual(manager.started[1]["mode"], ScanMode.UNVERIFIED)
        self.assertEqual(manager.started[1]["repos"], started["repos"])

        app.handle_update(_callback("discovery_replay_search", message_id=103))
        self.assertEqual(len(discovery.calls), 2)
        self.assertEqual(discovery.calls[1], filters)
        self.assertIn("acme/telegram-bot", discovery.excludes[1])
        self.assertIn("Результаты GitHub Search", telegram.edits[-1]["text"])
        self.assertIn("acme/telegram-bot-2", telegram.edits[-1]["text"])

    def test_custom_filters_are_entered_as_text_and_validated(self) -> None:
        app, telegram, _, discovery = self._app()
        app.handle_update(_callback("discovery_start"))
        app.handle_update(_callback("discovery_mode_verified"))
        app.handle_update(_callback("discovery_preset_custom"))
        self.assertIn("keywords:", telegram.edits[-1]["text"])

        app.handle_update(_message("limit: 101"))
        self.assertEqual(discovery.calls, [])
        self.assertIn("❌", telegram.edits[-1]["text"])

        form = (
            "keywords: telegram bot\n"
            "topics: telegram, bot\n"
            "language: Python\n"
            "stars: 0..49\n"
            "limit: 7"
        )
        app.handle_update(_message(form))
        self.assertEqual(len(discovery.calls), 1)
        filters = discovery.calls[0]
        self.assertEqual(filters.keywords, "telegram bot")
        self.assertEqual(filters.topics, ("telegram", "bot"))
        self.assertEqual(filters.language, "Python")
        self.assertEqual((filters.stars_min, filters.stars_max, filters.limit), (0, 49, 7))

    def test_custom_limit_accepts_number_and_rejects_invalid_input(self) -> None:
        app, telegram, _, discovery = self._app()
        app.handle_update(_callback("discovery_start"))
        app.handle_update(_callback("discovery_mode_verified"))
        app.handle_update(_callback("discovery_preset_fresh"))
        app.handle_update(_callback("discovery_limit_custom"))

        app.handle_update(_message("abc"))
        self.assertEqual(discovery.calls, [])
        self.assertIn("от 1 до 100", telegram.edits[-1]["text"])

        app.handle_update(_message("12"))
        self.assertEqual(len(discovery.calls), 1)
        self.assertEqual(discovery.calls[0].limit, 12)

    def test_search_error_can_be_retried(self) -> None:
        app, telegram, _, discovery = self._app()
        discovery.error = DiscoveryError("Лимит GitHub Search API исчерпан.")
        app.handle_update(_callback("discovery_start"))
        app.handle_update(_callback("discovery_mode_verified"))
        app.handle_update(_callback("discovery_preset_small"))
        app.handle_update(_callback("discovery_limit_5"))

        error_message = telegram.edits[-1]
        self.assertIn("Лимит GitHub Search API исчерпан", error_message["text"])
        self.assertEqual(
            {button["callback_data"] for button in _buttons(error_message["reply_markup"])},
            {"discovery_refresh", "discovery_edit", "discovery_cancel"},
        )

        discovery.error = None
        app.handle_update(_callback("discovery_refresh"))
        self.assertEqual(len(discovery.calls), 2)
        self.assertIn("Результаты GitHub Search", telegram.edits[-1]["text"])

    def test_replay_search_without_previous_discovery(self) -> None:
        app, telegram, _, discovery = self._app()

        app.handle_update(_callback("discovery_replay_search"))

        self.assertEqual(discovery.calls, [])
        self.assertEqual(telegram.callback_answers[-1], ("cb-discovery_replay_search", "Сначала выполни автопоиск"))

    def test_cancel_command_clears_discovery_wizard_state(self) -> None:
        app, telegram, manager, discovery = self._app()
        app.handle_update(_callback("discovery_start"))
        app.handle_update(_callback("discovery_mode_verified"))
        app.handle_update(_callback("discovery_preset_custom"))

        app.handle_update(_message("/cancel"))
        self.assertIn("🦅 GitHawk", telegram.messages[-1]["text"])

        app.handle_update(_message("https://github.com/Owner/One"))
        self.assertEqual(discovery.calls, [])
        self.assertEqual(len(manager.started), 1)
        self.assertEqual(manager.started[0]["repos"][0].url, "https://github.com/Owner/One")

    def test_duplicate_candidates_are_filtered_even_if_client_returns_them_again(self) -> None:
        class DuplicateDiscovery:
            def search(self, filters, exclude=None):
                candidate = RepoSearchCandidate(
                    repo=GitHubRepo("acme", "same", "https://github.com/acme/same"),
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
                return DiscoveryResult(query=build_search_query(filters), total_count=1, candidates=(candidate,))

        telegram = FakeTelegram()
        app = BotApp(telegram, FakeManager(), DuplicateDiscovery())
        app.handle_update(_callback("discovery_start"))
        app.handle_update(_callback("discovery_mode_verified"))
        app.handle_update(_callback("discovery_preset_small"))
        app.handle_update(_callback("discovery_limit_5"))
        self.assertIn("acme/same", telegram.edits[-1]["text"])

        app.handle_update(_callback("discovery_refresh"))

        self.assertIn("Подходящих новых репозиториев не найдено", telegram.edits[-1]["text"])
        self.assertNotIn(
            "discovery_run",
            {button["callback_data"] for button in _buttons(telegram.edits[-1]["reply_markup"])},
        )


if __name__ == "__main__":
    unittest.main()
