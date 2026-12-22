"""Telegram presentation helpers for repository discovery."""

from __future__ import annotations

from typing import Any

from core.github_discovery import (
    DiscoveryResult,
    MAX_GITHUB_SEARCH_RESULTS,
    RepoSearchCandidate,
    RepoSearchFilters,
    build_search_query,
    format_filter_form,
)
from core.repo_scanner import ScanMode
from core.ui import CallbackAction, safe_field


def _button(text: str, action: CallbackAction) -> dict[str, str]:
    return {"text": text, "callback_data": action.value}


def _keyboard(rows: list[list[dict[str, str]]]) -> dict[str, Any]:
    return {"inline_keyboard": rows}


def discovery_mode_text() -> str:
    return (
        "🔎 Автопоиск репозиториев · шаг 1/3\n\n"
        "Сначала выбери режим сканирования найденных репозиториев:"
    )


def discovery_mode_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [_button("✅ Verified-проверка", CallbackAction.DISCOVERY_MODE_VERIFIED)],
            [_button("📋 Без проверки ключей", CallbackAction.DISCOVERY_MODE_UNVERIFIED)],
            [_button("🏠 Меню", CallbackAction.MENU)],
        ]
    )


def discovery_preset_text(mode: ScanMode) -> str:
    mode_label = "без проверки ключей" if mode is ScanMode.UNVERIFIED else "verified"
    return (
        "🔎 Автопоиск репозиториев · шаг 2/3\n"
        f"Режим сканирования: {mode_label}\n\n"
        "Выбери готовый пресет или настрой фильтры вручную:"
    )


def discovery_preset_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [_button("📦 Малые (<50⭐)", CallbackAction.DISCOVERY_PRESET_SMALL)],
            [_button("🆕 Новые (30 дней)", CallbackAction.DISCOVERY_PRESET_FRESH)],
            [_button("🔥 Активные (7 дней)", CallbackAction.DISCOVERY_PRESET_ACTIVE)],
            [_button("⭐ Популярные (500+)", CallbackAction.DISCOVERY_PRESET_POPULAR)],
            [_button("⚙️ Свои фильтры", CallbackAction.DISCOVERY_PRESET_CUSTOM)],
            [_button("🏠 Меню", CallbackAction.MENU)],
        ]
    )


def discovery_limit_text(filters: RepoSearchFilters, awaiting_input: bool = False) -> str:
    query = build_search_query(filters)
    prompt = (
        "Введи любое положительное число репозиториев сообщением."
        if awaiting_input
        else "Сколько репозиториев взять? Можно ввести любое положительное число."
    )
    return (
        "🔎 Автопоиск репозиториев · шаг 3/3\n\n"
        f"Запрос: {safe_field(query, 300)}\n\n"
        + prompt
        + f"\nGitHub Search API отдаёт до {MAX_GITHUB_SEARCH_RESULTS} результатов на один запрос."
    )


def discovery_limit_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [
                _button("5", CallbackAction.DISCOVERY_LIMIT_5),
                _button("10", CallbackAction.DISCOVERY_LIMIT_10),
                _button("25", CallbackAction.DISCOVERY_LIMIT_25),
                _button("50", CallbackAction.DISCOVERY_LIMIT_50),
            ],
            [_button("✏️ Ввести число", CallbackAction.DISCOVERY_LIMIT_CUSTOM)],
            [_button("✖️ Отмена", CallbackAction.DISCOVERY_CANCEL)],
        ]
    )


def discovery_form_prompt_text(filters: RepoSearchFilters, error: str | None = None) -> str:
    prefix = f"❌ {error}\n\n" if error else ""
    return (
        f"{prefix}⚙️ Фильтры GitHub Search\n\n"
        "Отправь сообщение с изменёнными строками. Пустое значение очищает поле.\n"
        "Форматы: stars/forks — 0..49, >=10 или число; sort — best_match, stars, forks, updated.\n\n"
        f"{format_filter_form(filters)}"
    )


def discovery_form_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [
                _button("🔙 Пресеты", CallbackAction.DISCOVERY_BACK_PRESETS),
                _button("✖️ Отмена", CallbackAction.DISCOVERY_CANCEL),
            ]
        ]
    )


def discovery_searching_text(filters: RepoSearchFilters) -> str:
    return (
        "🔎 Ищу репозитории через GitHub Search API…\n\n"
        f"Запрос: {safe_field(build_search_query(filters), 300)}"
    )


def discovery_error_text(filters: RepoSearchFilters, error: str) -> str:
    return (
        f"❌ {error}\n\n"
        f"Запрос: {safe_field(build_search_query(filters), 300)}"
    )


def _candidate_line(index: int, candidate: RepoSearchCandidate) -> str:
    language = candidate.language or "язык не указан"
    updated = candidate.updated_at[:10] or "?"
    marks = []
    if candidate.is_fork:
        marks.append("fork")
    if candidate.is_archived:
        marks.append("archived")
    suffix = f" [{'/'.join(marks)}]" if marks else ""
    return (
        f"{index}. {candidate.repo.full_name} — {candidate.stars}⭐ · "
        f"{language} · обновлён {updated}{suffix}"
    )


def discovery_preview_text(
    result: DiscoveryResult,
    mode: ScanMode,
    requested_limit: int | None = None,
) -> str:
    mode_label = "без проверки ключей" if mode is ScanMode.UNVERIFIED else "verified"
    lines = [
        "🔎 Результаты GitHub Search",
        f"Запрос: {safe_field(result.query, 300)}",
        f"Режим сканирования: {mode_label}",
        f"Найдено GitHub: {result.total_count}",
        f"Выбрано для скана: {len(result.candidates)}",
    ]
    if requested_limit is not None and requested_limit != len(result.candidates):
        lines.append(f"Запрошено пользователем: {requested_limit}")
    if requested_limit is not None and requested_limit > MAX_GITHUB_SEARCH_RESULTS:
        lines.append(
            f"GitHub Search API отдаёт максимум {MAX_GITHUB_SEARCH_RESULTS} результатов на запрос."
        )
    lines.append("")
    if not result.candidates:
        lines.append("Подходящих новых репозиториев не найдено. Измени фильтры или повтори поиск позже.")
        return "\n".join(lines)

    preview_limit = 10
    for index, candidate in enumerate(result.candidates[:preview_limit], start=1):
        lines.append(_candidate_line(index, candidate))
    if len(result.candidates) > preview_limit:
        lines.append(f"… и ещё {len(result.candidates) - preview_limit}")
    return "\n".join(lines)


def discovery_preview_keyboard(count: int) -> dict[str, Any]:
    rows: list[list[dict[str, str]]] = []
    if count > 0:
        rows.append([_button(f"▶️ Сканировать {count} реп.", CallbackAction.DISCOVERY_RUN)])
    rows.append(
        [
            _button("🔄 Повторить поиск", CallbackAction.DISCOVERY_REFRESH),
            _button("✏️ Изменить фильтры", CallbackAction.DISCOVERY_EDIT),
        ]
    )
    rows.append([_button("✖️ Отмена", CallbackAction.DISCOVERY_CANCEL)])
    return _keyboard(rows)


def discovery_error_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [
                _button("🔄 Повторить поиск", CallbackAction.DISCOVERY_REFRESH),
                _button("✏️ Изменить фильтры", CallbackAction.DISCOVERY_EDIT),
            ],
            [_button("✖️ Отмена", CallbackAction.DISCOVERY_CANCEL)],
        ]
    )


def discovery_scanning_started_text(count: int, mode: ScanMode) -> str:
    mode_label = "без проверки" if mode is ScanMode.UNVERIFIED else "verified"
    return f"✅ Принял {count} реп. из GitHub Search. Режим: {mode_label}. Скан запущен."
