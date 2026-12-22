from datetime import date
import json
import unittest

import requests

from core.github_discovery import (
    DiscoveryConfigError,
    DiscoveryError,
    GitHubDiscoveryClient,
    RepoSearchFilters,
    build_search_query,
    format_filter_form,
    parse_filter_form,
    preset_filters,
)


class FakeResponse:
    def __init__(self, status_code: int, payload: object, headers: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class SearchQueryTests(unittest.TestCase):
    def test_query_builder_combines_structured_filters(self) -> None:
        filters = RepoSearchFilters(
            keywords="telegram bot",
            topics=("telegram", "bot"),
            language="Python",
            stars_min=0,
            stars_max=49,
            forks_min=1,
            forks_max=10,
            size_max_kb=204800,
            pushed_days=365,
            created_days=30,
            license="mit",
            user="octocat",
            org="github",
            limit=10,
        )

        query = build_search_query(filters, today=date(2026, 12, 20))

        self.assertEqual(
            query,
            (
                "telegram bot topic:telegram topic:bot language:Python "
                "stars:0..49 forks:1..10 size:<204800 "
                "pushed:>=2025-12-20 created:>=2026-11-20 "
                "license:mit user:octocat org:github archived:false is:public"
            ),
        )

    def test_small_preset_means_fewer_than_fifty_stars(self) -> None:
        query = build_search_query(preset_filters("small"), today=date(2026, 12, 20))

        self.assertIn("stars:0..49", query)
        self.assertIn("pushed:>=2025-12-20", query)
        self.assertNotIn("fork:true", query)
        self.assertIn("archived:false", query)
        self.assertIn("is:public", query)

    def test_invalid_filters_are_rejected(self) -> None:
        with self.assertRaises(DiscoveryConfigError):
            RepoSearchFilters(stars_min=50, stars_max=10)
        with self.assertRaises(DiscoveryConfigError):
            RepoSearchFilters(keywords="stars:100")
        with self.assertRaises(DiscoveryConfigError):
            RepoSearchFilters(limit=0)
        with self.assertRaises(DiscoveryConfigError):
            build_search_query(
                RepoSearchFilters(include_forks=False, include_archived=True, public_only=False)
            )

    def test_form_roundtrip_and_partial_update(self) -> None:
        filters = RepoSearchFilters(
            keywords="telegram",
            topics=("bot",),
            language="Python",
            stars_min=0,
            stars_max=49,
            pushed_days=365,
            sort="updated",
            limit=12,
        )

        self.assertEqual(parse_filter_form(format_filter_form(filters)), filters)

        updated = parse_filter_form(
            "stars: >=100\ntopics: api, security\ninclude_archived: true\nlimit: 7",
            base=filters,
        )
        self.assertEqual(updated.stars_min, 100)
        self.assertIsNone(updated.stars_max)
        self.assertEqual(updated.topics, ("api", "security"))
        self.assertTrue(updated.include_archived)
        self.assertEqual(updated.limit, 7)
        self.assertEqual(updated.language, "Python")

    def test_form_reports_line_errors(self) -> None:
        with self.assertRaises(DiscoveryConfigError) as raised:
            parse_filter_form("unknown: value")
        self.assertIn("строка 1", str(raised.exception))

        with self.assertRaises(DiscoveryConfigError):
            parse_filter_form("include_forks: maybe")


class GitHubDiscoveryClientTests(unittest.TestCase):
    def _payload(self) -> dict:
        return {
            "total_count": 137,
            "items": [
                {
                    "html_url": "https://github.com/acme/telegram-bot",
                    "stargazers_count": 42,
                    "language": "Python",
                    "updated_at": "2026-12-18T10:00:00Z",
                    "pushed_at": "2026-12-18T09:00:00Z",
                    "description": "Example bot",
                    "size": 2048,
                    "forks_count": 5,
                    "fork": False,
                    "archived": False,
                },
                {"html_url": "https://gitlab.com/ignored/repo"},
            ],
        }

    def test_search_builds_request_and_parses_candidates(self) -> None:
        captured: dict = {}

        def requester(url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse(200, self._payload())

        filters = RepoSearchFilters(
            keywords="telegram",
            topics=("bot",),
            stars_min=0,
            stars_max=49,
            sort="stars",
            order="asc",
            limit=5,
        )
        client = GitHubDiscoveryClient(github_token="unit-token", requester=requester)
        result = client.search(filters)

        self.assertEqual(captured["url"], "https://api.github.com/search/repositories")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer unit-token")
        self.assertEqual(captured["params"]["per_page"], 100)
        self.assertEqual(captured["params"]["sort"], "stars")
        self.assertEqual(captured["params"]["order"], "asc")
        self.assertIn("stars:0..49", captured["params"]["q"])
        self.assertEqual(result.total_count, 137)
        self.assertEqual(len(result.candidates), 1)
        candidate = result.candidates[0]
        self.assertEqual(candidate.repo.full_name, "acme/telegram-bot")
        self.assertEqual(candidate.stars, 42)
        self.assertEqual(candidate.language, "Python")
        self.assertEqual(candidate.forks, 5)

    def test_search_omits_auth_and_sort_for_public_best_match(self) -> None:
        captured: dict = {}

        def requester(url, **kwargs):
            captured.update(kwargs)
            return FakeResponse(200, {"total_count": 0, "items": []})

        client = GitHubDiscoveryClient(requester=requester)
        client.search(RepoSearchFilters(sort="best_match", limit=3))

        self.assertNotIn("Authorization", captured["headers"])
        self.assertNotIn("sort", captured["params"])
        self.assertEqual(captured["params"]["per_page"], 100)

    def test_search_paginates_and_skips_seen_and_duplicate_repositories(self) -> None:
        seen_item = {
            "html_url": "https://github.com/acme/seen",
            "stargazers_count": 1,
        }
        item_one = {
            "html_url": "https://github.com/acme/new-one",
            "stargazers_count": 10,
            "language": "Python",
        }
        item_two = {
            "html_url": "https://github.com/acme/new-two",
            "stargazers_count": 20,
            "language": "Python",
        }
        pages: list[int] = []

        def requester(url, **kwargs):
            params = kwargs["params"]
            pages.append(params["page"])
            self.assertEqual(params["per_page"], 100)
            if params["page"] == 1:
                return FakeResponse(200, {"total_count": 500, "items": [seen_item] * 100})
            return FakeResponse(
                200,
                {"total_count": 500, "items": [item_one, item_two, item_one]},
            )

        client = GitHubDiscoveryClient(requester=requester)
        result = client.search(
            RepoSearchFilters(limit=2),
            exclude={"ACME/SEEN"},
        )

        self.assertEqual(pages, [1, 2])
        self.assertEqual(result.total_count, 500)
        self.assertEqual(
            [candidate.repo.full_name for candidate in result.candidates],
            ["acme/new-one", "acme/new-two"],
        )

    def test_limit_above_1000_scans_all_available_github_results(self) -> None:
        pages: list[int] = []

        def requester(url, **kwargs):
            page = kwargs["params"]["page"]
            pages.append(page)
            items = [
                {
                    "html_url": f"https://github.com/acme/repo-{page}-{index}",
                    "stargazers_count": 1,
                }
                for index in range(100)
            ]
            return FakeResponse(200, {"total_count": 5000, "items": items})

        client = GitHubDiscoveryClient(requester=requester)
        result = client.search(RepoSearchFilters(limit=5000))

        self.assertEqual(pages, list(range(1, 11)))
        self.assertEqual(len(result.candidates), 1000)
        self.assertEqual(result.total_count, 5000)

    def test_rate_limit_error_is_user_safe(self) -> None:
        def requester(url, **kwargs):
            return FakeResponse(
                403,
                {"message": "API rate limit exceeded for secret-token"},
                {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9999999999"},
            )

        client = GitHubDiscoveryClient(requester=requester)
        with self.assertRaises(DiscoveryError) as raised:
            client.search(RepoSearchFilters())

        self.assertIn("Лимит GitHub Search API исчерпан", str(raised.exception))
        self.assertNotIn("secret-token", str(raised.exception))

    def test_http_and_network_errors(self) -> None:
        client = GitHubDiscoveryClient(requester=lambda *a, **k: FakeResponse(422, {}))
        with self.assertRaises(DiscoveryError):
            client.search(RepoSearchFilters())

        def failing_requester(url, **kwargs):
            raise requests.ConnectionError("network down")

        client = GitHubDiscoveryClient(requester=failing_requester)
        with self.assertRaises(DiscoveryError) as raised:
            client.search(RepoSearchFilters())
        self.assertIn("Не удалось подключиться", str(raised.exception))

    def test_invalid_json_response(self) -> None:
        client = GitHubDiscoveryClient(
            requester=lambda *a, **k: FakeResponse(200, json.JSONDecodeError("bad", "x", 0))
        )
        with self.assertRaises(DiscoveryError):
            client.search(RepoSearchFilters())


if __name__ == "__main__":
    unittest.main()
