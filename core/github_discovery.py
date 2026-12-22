"""GitHub repository discovery via the REST Search API."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
import math
import re
import time
from typing import Any, Callable, Protocol

import requests

from core.repo_list import GitHubRepo, parse_github_repo


DEFAULT_DISCOVERY_LIMIT = 10
MAX_GITHUB_SEARCH_RESULTS = 1000
MAX_QUERY_LENGTH = 256
MAX_TOPICS = 5
SEARCH_URL = "https://api.github.com/search/repositories"
SEARCH_PAGE_SIZE = 100
MAX_SEARCH_PAGES = 10

_SORT_VALUES = {"best_match", "stars", "forks", "updated"}
_ORDER_VALUES = {"asc", "desc"}
_TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_LICENSE_RE = re.compile(r"^[A-Za-z0-9.+-]+$")
_LANGUAGE_RE = re.compile(r"^[A-Za-z0-9_+#. -]+$")
_FORM_KEYS = (
    "keywords",
    "topics",
    "language",
    "stars",
    "forks",
    "size_max_kb",
    "pushed_days",
    "created_days",
    "license",
    "user",
    "org",
    "include_forks",
    "include_archived",
    "public_only",
    "sort",
    "order",
    "limit",
)


class DiscoveryError(RuntimeError):
    """User-safe error from repository discovery."""


class DiscoveryConfigError(ValueError):
    """Invalid search filter configuration."""


@dataclass(frozen=True)
class RepoSearchFilters:
    keywords: str = ""
    topics: tuple[str, ...] = ()
    language: str | None = None
    stars_min: int | None = None
    stars_max: int | None = None
    forks_min: int | None = None
    forks_max: int | None = None
    size_max_kb: int | None = None
    pushed_days: int | None = None
    created_days: int | None = None
    license: str | None = None
    user: str | None = None
    org: str | None = None
    include_forks: bool = False
    include_archived: bool = False
    public_only: bool = True
    sort: str = "updated"
    order: str = "desc"
    limit: int = DEFAULT_DISCOVERY_LIMIT

    def __post_init__(self) -> None:
        validate_filters(self)


@dataclass(frozen=True)
class RepoSearchCandidate:
    repo: GitHubRepo
    stars: int
    language: str | None
    updated_at: str
    pushed_at: str
    description: str
    size_kb: int
    forks: int
    is_fork: bool
    is_archived: bool


@dataclass(frozen=True)
class DiscoveryResult:
    query: str
    total_count: int
    candidates: tuple[RepoSearchCandidate, ...]


class DiscoveryClient(Protocol):
    def search(
        self,
        filters: RepoSearchFilters,
        exclude: set[str] | None = None,
    ) -> DiscoveryResult: ...


def _validate_optional_nonnegative(name: str, value: int | None) -> None:
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
        raise DiscoveryConfigError(f"{name} должно быть неотрицательным целым числом")


def _validate_range(name: str, minimum: int | None, maximum: int | None) -> None:
    _validate_optional_nonnegative(f"{name}_min", minimum)
    _validate_optional_nonnegative(f"{name}_max", maximum)
    if minimum is not None and maximum is not None and minimum > maximum:
        raise DiscoveryConfigError(f"{name}: минимум больше максимума")


def validate_filters(filters: RepoSearchFilters) -> None:
    if not isinstance(filters.limit, int) or isinstance(filters.limit, bool):
        raise DiscoveryConfigError("limit должен быть целым числом")
    if filters.limit < 1:
        raise DiscoveryConfigError("limit должен быть больше 0")

    keywords = " ".join(filters.keywords.split())
    if len(keywords) > 120:
        raise DiscoveryConfigError("keywords слишком длинные (максимум 120 символов)")
    if any(char in keywords for char in ':"\\'):
        raise DiscoveryConfigError("keywords не должны содержать двоеточия, кавычки или обратный слэш")

    if len(filters.topics) > MAX_TOPICS:
        raise DiscoveryConfigError(f"topics: максимум {MAX_TOPICS} тем")
    for topic in filters.topics:
        if not _TOPIC_RE.fullmatch(topic):
            raise DiscoveryConfigError(f"некорректная тема: {topic}")

    if filters.language is not None and not _LANGUAGE_RE.fullmatch(filters.language):
        raise DiscoveryConfigError("некорректное название языка")
    if filters.license is not None and not _LICENSE_RE.fullmatch(filters.license):
        raise DiscoveryConfigError("некорректная лицензия")
    for name, owner in (("user", filters.user), ("org", filters.org)):
        if owner is not None and not _OWNER_RE.fullmatch(owner):
            raise DiscoveryConfigError(f"некорректное значение {name}")

    _validate_range("stars", filters.stars_min, filters.stars_max)
    _validate_range("forks", filters.forks_min, filters.forks_max)
    if filters.size_max_kb is not None and (
        not isinstance(filters.size_max_kb, int)
        or isinstance(filters.size_max_kb, bool)
        or not 1 <= filters.size_max_kb <= 10_000_000
    ):
        raise DiscoveryConfigError("size_max_kb должен быть от 1 до 10000000")
    for name, days in (("pushed_days", filters.pushed_days), ("created_days", filters.created_days)):
        if days is not None and (
            not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650
        ):
            raise DiscoveryConfigError(f"{name} должно быть от 1 до 3650")
    if filters.sort not in _SORT_VALUES:
        raise DiscoveryConfigError("sort: допустимо best_match, stars, forks или updated")
    if filters.order not in _ORDER_VALUES:
        raise DiscoveryConfigError("order: допустимо asc или desc")


def _range_qualifier(name: str, minimum: int | None, maximum: int | None) -> str | None:
    if minimum is None and maximum is None:
        return None
    if minimum is not None and maximum is not None:
        if minimum == maximum:
            return f"{name}:{minimum}"
        return f"{name}:{minimum}..{maximum}"
    if minimum is not None:
        return f"{name}:>={minimum}"
    return f"{name}:0..{maximum}"


def _quote_qualifier_value(value: str) -> str:
    return f'"{value}"' if any(char.isspace() for char in value) else value


def build_search_query(filters: RepoSearchFilters, today: date | None = None) -> str:
    validate_filters(filters)
    today = today or datetime.now(timezone.utc).date()
    parts = filters.keywords.split()

    for topic in filters.topics:
        parts.append(f"topic:{topic}")
    if filters.language:
        parts.append(f"language:{_quote_qualifier_value(filters.language)}")

    for name, minimum, maximum in (
        ("stars", filters.stars_min, filters.stars_max),
        ("forks", filters.forks_min, filters.forks_max),
    ):
        qualifier = _range_qualifier(name, minimum, maximum)
        if qualifier:
            parts.append(qualifier)

    if filters.size_max_kb is not None:
        parts.append(f"size:<{filters.size_max_kb}")
    if filters.pushed_days is not None:
        cutoff = today - timedelta(days=filters.pushed_days)
        parts.append(f"pushed:>={cutoff.isoformat()}")
    if filters.created_days is not None:
        cutoff = today - timedelta(days=filters.created_days)
        parts.append(f"created:>={cutoff.isoformat()}")
    if filters.license:
        parts.append(f"license:{filters.license}")
    if filters.user:
        parts.append(f"user:{filters.user}")
    if filters.org:
        parts.append(f"org:{filters.org}")

    if filters.include_forks:
        parts.append("fork:true")
    if not filters.include_archived:
        parts.append("archived:false")
    if filters.public_only:
        parts.append("is:public")

    query = " ".join(parts)
    if not query:
        raise DiscoveryConfigError("Пустой запрос: добавь keywords, topics или хотя бы один фильтр")
    if len(query) > MAX_QUERY_LENGTH:
        raise DiscoveryConfigError(f"Итоговый запрос длиннее {MAX_QUERY_LENGTH} символов")
    return query


def _format_range(minimum: int | None, maximum: int | None) -> str:
    if minimum is None and maximum is None:
        return ""
    if minimum is not None and maximum is not None:
        return str(minimum) if minimum == maximum else f"{minimum}..{maximum}"
    if minimum is not None:
        return f"{minimum}.."
    return f"..{maximum}"


def format_filter_form(filters: RepoSearchFilters) -> str:
    lines = [
        f"keywords: {filters.keywords}",
        f"topics: {', '.join(filters.topics)}",
        f"language: {filters.language or ''}",
        f"stars: {_format_range(filters.stars_min, filters.stars_max)}",
        f"forks: {_format_range(filters.forks_min, filters.forks_max)}",
        f"size_max_kb: {filters.size_max_kb if filters.size_max_kb is not None else ''}",
        f"pushed_days: {filters.pushed_days if filters.pushed_days is not None else ''}",
        f"created_days: {filters.created_days if filters.created_days is not None else ''}",
        f"license: {filters.license or ''}",
        f"user: {filters.user or ''}",
        f"org: {filters.org or ''}",
        f"include_forks: {str(filters.include_forks).lower()}",
        f"include_archived: {str(filters.include_archived).lower()}",
        f"public_only: {str(filters.public_only).lower()}",
        f"sort: {filters.sort}",
        f"order: {filters.order}",
        f"limit: {filters.limit}",
    ]
    return "\n".join(lines)


def _parse_bool(value: str, line_number: int) -> bool:
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "y", "да"}:
        return True
    if normalized in {"false", "0", "no", "n", "нет"}:
        return False
    raise DiscoveryConfigError(f"строка {line_number}: ожидается true или false")


def _parse_optional_positive_int(value: str, max_value: int, line_number: int) -> int | None:
    if not value:
        return None
    try:
        parsed = int(value)
    except ValueError:
        raise DiscoveryConfigError(f"строка {line_number}: ожидается целое число") from None
    if not 1 <= parsed <= max_value:
        raise DiscoveryConfigError(f"строка {line_number}: допустимо 1..{max_value}")
    return parsed


def _parse_range(value: str, line_number: int) -> tuple[int | None, int | None]:
    value = value.strip()
    if not value:
        return None, None
    try:
        if ".." in value:
            left, right = value.split("..", 1)
            minimum = int(left) if left.strip() else None
            maximum = int(right) if right.strip() else None
            return minimum, maximum
        if value.startswith(">="):
            return int(value[2:].strip()), None
        if value.startswith("<="):
            return None, int(value[2:].strip())
        number = int(value)
        return number, number
    except ValueError:
        raise DiscoveryConfigError(
            f"строка {line_number}: ожидается диапазон вида 0..49, >=10 или число"
        ) from None


def _normalize_topics(value: str, line_number: int) -> tuple[str, ...]:
    topics = tuple(item.strip().lower() for item in re.split(r"[,\s]+", value) if item.strip())
    if len(topics) > MAX_TOPICS:
        raise DiscoveryConfigError(f"строка {line_number}: максимум {MAX_TOPICS} тем")
    return topics


def parse_filter_form(text: str, base: RepoSearchFilters | None = None) -> RepoSearchFilters:
    updates: dict[str, Any] = {}
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise DiscoveryConfigError(f"строка {line_number}: ожидается формат ключ: значение")
        key, value = (part.strip() for part in line.split(":", 1))
        if key not in _FORM_KEYS:
            raise DiscoveryConfigError(f"строка {line_number}: неизвестное поле {key}")

        if key == "keywords":
            updates[key] = " ".join(value.split())
        elif key == "topics":
            updates[key] = _normalize_topics(value, line_number)
        elif key == "language":
            updates[key] = value or None
        elif key == "license":
            updates[key] = value.lower() or None
        elif key in {"user", "org"}:
            updates[key] = value or None
        elif key in {"stars", "forks"}:
            minimum, maximum = _parse_range(value, line_number)
            updates[f"{key}_min"] = minimum
            updates[f"{key}_max"] = maximum
        elif key == "size_max_kb":
            updates[key] = _parse_optional_positive_int(value, 10_000_000, line_number)
        elif key in {"pushed_days", "created_days"}:
            updates[key] = _parse_optional_positive_int(value, 3650, line_number)
        elif key in {"include_forks", "include_archived", "public_only"}:
            updates[key] = _parse_bool(value, line_number)
        elif key == "sort":
            normalized = value.strip().lower().replace("-", "_")
            if normalized == "bestmatch":
                normalized = "best_match"
            updates[key] = normalized
        elif key == "order":
            updates[key] = value.strip().lower()
        elif key == "limit":
            try:
                updates[key] = int(value)
            except ValueError:
                raise DiscoveryConfigError(f"строка {line_number}: limit должен быть числом") from None

    try:
        return replace(base or RepoSearchFilters(), **updates)
    except DiscoveryConfigError as exc:
        raise DiscoveryConfigError(str(exc)) from None


def preset_filters(name: str) -> RepoSearchFilters:
    presets = {
        "small": RepoSearchFilters(stars_min=0, stars_max=49, pushed_days=365, sort="updated"),
        "fresh": RepoSearchFilters(created_days=30, sort="updated"),
        "active": RepoSearchFilters(pushed_days=7, sort="updated"),
        "popular": RepoSearchFilters(stars_min=500, sort="stars"),
    }
    try:
        return presets[name]
    except KeyError:
        raise DiscoveryConfigError(f"Неизвестный пресет: {name}") from None


def _candidate_from_item(item: object) -> RepoSearchCandidate | None:
    if not isinstance(item, dict):
        return None
    html_url = item.get("html_url")
    if not isinstance(html_url, str):
        return None
    try:
        repo = parse_github_repo(html_url)
    except ValueError:
        return None

    def integer(key: str) -> int:
        value = item.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    language = item.get("language")
    description = item.get("description")
    return RepoSearchCandidate(
        repo=repo,
        stars=integer("stargazers_count"),
        language=language if isinstance(language, str) else None,
        updated_at=item.get("updated_at") if isinstance(item.get("updated_at"), str) else "",
        pushed_at=item.get("pushed_at") if isinstance(item.get("pushed_at"), str) else "",
        description=description[:300] if isinstance(description, str) else "",
        size_kb=integer("size"),
        forks=integer("forks_count"),
        is_fork=item.get("fork") is True,
        is_archived=item.get("archived") is True,
    )


def _retry_after_seconds(status_code: int, headers: Any) -> int | None:
    retry_after = str(headers.get("Retry-After", "")).strip()
    if retry_after.isdigit():
        return int(retry_after)
    remaining = str(headers.get("X-RateLimit-Remaining", "")).strip()
    reset = str(headers.get("X-RateLimit-Reset", "")).strip()
    if (status_code == 429 or remaining == "0") and reset.isdigit():
        return max(0, int(reset) - int(time.time()))
    if status_code == 429:
        return 60
    return None


def _format_wait(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} сек."
    return f"{math.ceil(seconds / 60)} мин."


class GitHubDiscoveryClient:
    def __init__(
        self,
        github_token: str = "",
        timeout: int = 15,
        requester: Callable[..., Any] | None = None,
    ) -> None:
        self._github_token = github_token
        self._timeout = timeout
        self._requester = requester

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "echolesbot",
        }
        if self._github_token:
            headers["Authorization"] = f"Bearer {self._github_token}"
        return headers

    def _request_page(
        self,
        query: str,
        filters: RepoSearchFilters,
        page: int,
        headers: dict[str, str],
    ) -> tuple[list[Any], int]:
        params: dict[str, Any] = {
            "q": query,
            "per_page": SEARCH_PAGE_SIZE,
            "page": page,
        }
        if filters.sort != "best_match":
            params["sort"] = filters.sort
            params["order"] = filters.order

        requester = self._requester or requests.get
        try:
            response = requester(SEARCH_URL, headers=headers, params=params, timeout=self._timeout)
        except requests.RequestException:
            raise DiscoveryError("Не удалось подключиться к GitHub API.") from None

        status_code = int(response.status_code)
        if status_code in {403, 429}:
            wait_seconds = _retry_after_seconds(status_code, response.headers)
            if wait_seconds is not None:
                raise DiscoveryError(
                    f"Лимит GitHub Search API исчерпан. Попробуй снова через {_format_wait(wait_seconds)}."
                )
            raise DiscoveryError("GitHub запретил поисковый запрос (HTTP 403). Проверь GITHUB_TOKEN.")
        if status_code == 401:
            raise DiscoveryError("GitHub отклонил токен (HTTP 401). Проверь GITHUB_TOKEN.")
        if status_code == 422:
            raise DiscoveryError("GitHub отклонил параметры поиска (HTTP 422). Упрости или измени фильтры.")
        if status_code != 200:
            raise DiscoveryError(f"GitHub API вернул ошибку HTTP {status_code}.")

        try:
            payload = response.json()
        except ValueError:
            raise DiscoveryError("GitHub API вернул некорректный ответ.") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise DiscoveryError("GitHub API вернул неожиданный формат ответа.")

        raw_items = payload["items"]
        total_count = payload.get("total_count")
        if not isinstance(total_count, int) or isinstance(total_count, bool):
            total_count = len(raw_items)
        return raw_items, total_count

    def search(
        self,
        filters: RepoSearchFilters,
        exclude: set[str] | None = None,
    ) -> DiscoveryResult:
        query = build_search_query(filters)
        headers = self._headers()
        seen = {item.strip().casefold() for item in (exclude or set()) if item.strip()}
        candidates: list[RepoSearchCandidate] = []
        total_count = 0
        target_limit = min(filters.limit, MAX_GITHUB_SEARCH_RESULTS)

        for page in range(1, MAX_SEARCH_PAGES + 1):
            try:
                raw_items, page_total = self._request_page(query, filters, page, headers)
            except DiscoveryError:
                if candidates:
                    break
                raise

            if page == 1:
                total_count = page_total
            if not raw_items:
                break

            for item in raw_items:
                candidate = _candidate_from_item(item)
                if candidate is None:
                    continue
                key = candidate.repo.full_name.casefold()
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(candidate)
                if len(candidates) >= target_limit:
                    break

            if len(candidates) >= target_limit or len(raw_items) < SEARCH_PAGE_SIZE:
                break

        return DiscoveryResult(
            query=query,
            total_count=total_count if total_count else len(candidates),
            candidates=tuple(candidates),
        )
