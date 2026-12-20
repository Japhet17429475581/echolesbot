"""Pure presentation helpers: Telegram keyboards, messages and safe formatting."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

from core.repo_list import GitHubRepo, RepoListError
from core.repo_scanner import ScanMode


class CallbackAction(str, Enum):
    ENTER_LINKS = "enter_links"
    ENTER_LINKS_UNVERIFIED = "enter_links_unverified"
    DISCOVERY_START = "discovery_start"
    DISCOVERY_MODE_VERIFIED = "discovery_mode_verified"
    DISCOVERY_MODE_UNVERIFIED = "discovery_mode_unverified"
    DISCOVERY_PRESET_SMALL = "discovery_preset_small"
    DISCOVERY_PRESET_FRESH = "discovery_preset_fresh"
    DISCOVERY_PRESET_ACTIVE = "discovery_preset_active"
    DISCOVERY_PRESET_POPULAR = "discovery_preset_popular"
    DISCOVERY_PRESET_CUSTOM = "discovery_preset_custom"
    DISCOVERY_BACK_PRESETS = "discovery_back_presets"
    DISCOVERY_LIMIT_5 = "discovery_limit_5"
    DISCOVERY_LIMIT_10 = "discovery_limit_10"
    DISCOVERY_LIMIT_25 = "discovery_limit_25"
    DISCOVERY_LIMIT_50 = "discovery_limit_50"
    DISCOVERY_LIMIT_CUSTOM = "discovery_limit_custom"
    DISCOVERY_RUN = "discovery_run"
    DISCOVERY_REFRESH = "discovery_refresh"
    DISCOVERY_EDIT = "discovery_edit"
    DISCOVERY_CANCEL = "discovery_cancel"
    DISCOVERY_REPLAY_SEARCH = "discovery_replay_search"
    CLOSE_ACTIONS = "close_actions"
    CANCEL_SCAN = "cancel_scan"
    STATUS = "status"
    RERUN = "rerun"
    HELP = "help"
    MENU = "menu"


def _button(text: str, action: CallbackAction) -> dict[str, str]:
    return {"text": text, "callback_data": action.value}


def _keyboard(rows: list[list[dict[str, str]]]) -> dict[str, Any]:
    return {"inline_keyboard": rows}


def safe_field(value: object, limit: int) -> str:
    text = "" if value is None else str(value)
    text = "".join(char if char.isprintable() else " " for char in text)
    text = " ".join(text.split())
    return text[:limit] or "<unknown>"


def menu_text() -> str:
    return (
        "🦅 GitHawk\n"
        "Проверка GitHub-репозиториев через TruffleHog.\n\n"
        "Выбери режим и нажми кнопку ввода или просто пришли ссылки одним сообщением — "
        "по одной ссылке на строку."
    )


def help_text() -> str:
    return (
        "❓ Как пользоваться GitHawk\n\n"
        "Доступны два режима:\n"
        "• ✅ Ввести ссылки (verified) — TruffleHog проверяет ключи через API сервисов.\n"
        "• 📋 Ввести ссылки (без проверки) — TruffleHog только ищет совпадения без live-проверки.\n\n"
        "1. Нажми одну из кнопок ввода.\n"
        "2. Пришли ссылки одним сообщением: одна ссылка на строку.\n"
        "3. Во время скана доступна кнопка «⏹ Отменить скан».\n\n"
        "🔎 Автопоиск репозиториев ищет публичные репозитории через GitHub Search API "
        "по пресету или собственным фильтрам (язык, темы, звёзды, свежесть, лимит).\n"
        "🔄 Повторить поиск запускает тот же поисковый запрос заново, "
        "🔁 Повторить скан — сканирует последнюю выбранную выдачу или ручной список.\n\n"
        "Пример:\n"
        "https://github.com/owner/repository\n\n"
        "Также работают команды /scan, /status и /cancel.\n"
        "В Telegram ключ показывается полностью; в JSON сохраняется только маска."
    )


def input_prompt_text(mode: ScanMode = ScanMode.VERIFIED) -> str:
    if mode is ScanMode.UNVERIFIED:
        return (
            "📋 Режим без проверки ключей.\n\n"
            "Пришли ссылки одним сообщением, по одной ссылке на строку.\n"
            "TruffleHog найдёт совпадения, но не будет проверять ключи через внешние API.\n\n"
            "Например:\n"
            "https://github.com/owner/repository"
        )
    return (
        "✅ Режим verified. Пришли ссылки одним сообщением, по одной ссылке на строку.\n\n"
        "Например:\n"
        "https://github.com/owner/repository"
    )


def main_menu_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [_button("🔎 Автопоиск репозиториев", CallbackAction.DISCOVERY_START)],
            [_button("✅ Ввести ссылки (verified)", CallbackAction.ENTER_LINKS)],
            [_button("📋 Ввести ссылки (без проверки)", CallbackAction.ENTER_LINKS_UNVERIFIED)],
            [
                _button("📊 Статус", CallbackAction.STATUS),
                _button("❓ Помощь", CallbackAction.HELP),
            ],
            [
                _button("🔁 Повторить скан", CallbackAction.RERUN),
                _button("🔄 Повторить поиск", CallbackAction.DISCOVERY_REPLAY_SEARCH),
            ],
        ]
    )


def input_keyboard() -> dict[str, Any]:
    return _keyboard([[_button("✖️ Отмена", CallbackAction.MENU)]])


def back_to_menu_keyboard() -> dict[str, Any]:
    return _keyboard([[_button("🏠 Меню", CallbackAction.MENU)]])


def scan_started_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [_button("📊 Статус", CallbackAction.STATUS), _button("❓ Помощь", CallbackAction.HELP)],
            [_button("⏹ Отменить скан", CallbackAction.CANCEL_SCAN)],
        ]
    )


def scan_finished_keyboard(mode: ScanMode = ScanMode.VERIFIED) -> dict[str, Any]:
    new_list_action = (
        CallbackAction.ENTER_LINKS_UNVERIFIED
        if mode is ScanMode.UNVERIFIED
        else CallbackAction.ENTER_LINKS
    )
    return _keyboard(
        [
            [_button("🔁 Повторить", CallbackAction.RERUN), _button("📝 Новый список", new_list_action)],
            [_button("📊 Статус", CallbackAction.STATUS), _button("🏠 Меню", CallbackAction.MENU)],
            [_button("✖️ Отмена", CallbackAction.CLOSE_ACTIONS)],
        ]
    )


def status_keyboard(running: bool) -> dict[str, Any]:
    if running:
        return _keyboard(
            [
                [_button("🔄 Обновить", CallbackAction.STATUS), _button("🏠 Меню", CallbackAction.MENU)],
                [_button("⏹ Отменить скан", CallbackAction.CANCEL_SCAN)],
            ]
        )
    return _keyboard(
        [
            [_button("📝 Ввести ссылки", CallbackAction.ENTER_LINKS)],
            [_button("🔄 Обновить", CallbackAction.STATUS), _button("🔁 Повторить", CallbackAction.RERUN)],
            [_button("🏠 Меню", CallbackAction.MENU)],
        ]
    )


def _display_secret(value: object) -> str:
    if not isinstance(value, str) or not value:
        return "[unavailable]"
    cleaned = "".join(char for char in value if char in "\n\r\t" or char.isprintable())
    return cleaned or "[unavailable]"


def format_repo_alert(
    repo: GitHubRepo,
    findings: Sequence[Mapping[str, Any]],
    mode: ScanMode = ScanMode.VERIFIED,
) -> str:
    title = "Verified-находки" if mode is ScanMode.VERIFIED else "Находки без проверки"
    lines = [f"{title}: {repo.url} ({len(findings)})"]
    for index, finding in enumerate(findings, start=1):
        file_name = safe_field(finding.get("file"), 500)
        line_number = finding.get("line")
        location = f"{file_name}:{line_number}" if isinstance(line_number, int) else file_name
        lines.extend(
            [
                "",
                f"{index}. Детектор: {safe_field(finding.get('detector'), 100)}",
                f"   Файл: {location}",
                f"   Коммит: {safe_field(finding.get('commit'), 100)}",
                f"   Ключ: {_display_secret(finding.get('secret'))}",
            ]
        )
        if mode is ScanMode.UNVERIFIED:
            lines.append(f"   Проверка: {safe_field(finding.get('verification', 'unverified'), 32)}")
    return "\n".join(lines)


def format_parse_errors(errors: Sequence[RepoListError], limit: int = 10) -> str:
    if not errors:
        return ""
    lines = [f"Пропущено некорректных строк: {len(errors)}"]
    for error in errors[:limit]:
        lines.append(f"- строка {error.line}: {safe_field(error.message, 160)}")
    if len(errors) > limit:
        lines.append(f"- и ещё {len(errors) - limit}")
    return "\n".join(lines)


def format_scan_summary(
    total: int,
    completed: int,
    findings: int,
    errors: Sequence[str],
    elapsed: float,
    mode: ScanMode = ScanMode.VERIFIED,
    cancelled: bool = False,
) -> str:
    lines = [
        "⏹ Сканирование отменено." if cancelled else "Сканирование завершено.",
        "Режим: без проверки ключей" if mode is ScanMode.UNVERIFIED else "Режим: verified",
        f"Репозиториев обработано: {completed}/{total}",
        f"Находок: {findings}" if mode is ScanMode.UNVERIFIED else f"Verified-находок: {findings}",
        f"Ошибок сканирования: {len(errors)}",
        f"Время: {elapsed:.1f} с",
    ]
    if errors:
        lines.append("")
        lines.append("Ошибки:")
        for item in errors[:15]:
            lines.append(f"- {safe_field(item, 300)}")
        if len(errors) > 15:
            lines.append(f"- и ещё {len(errors) - 15}")
    return "\n".join(lines)


def format_progress_text(
    *,
    running: bool,
    completed: int,
    total: int,
    findings: int,
    errors: int,
    current_repo: str,
    elapsed_seconds: float,
    last_repo_count: int | None,
    mode: ScanMode = ScanMode.VERIFIED,
) -> str:
    if not running:
        text = "📊 Сканирование сейчас не выполняется."
        if last_repo_count:
            text += f"\nПоследний список: {last_repo_count} реп."
        return text
    finding_label = "Находок" if mode is ScanMode.UNVERIFIED else "Verified-находок"
    return (
        "⏳ Сканирование выполняется.\n"
        f"Режим: {'без проверки ключей' if mode is ScanMode.UNVERIFIED else 'verified'}\n"
        f"Прогресс: {completed}/{total}\n"
        f"Текущий репозиторий: {safe_field(current_repo, 200)}\n"
        f"{finding_label}: {findings}\n"
        f"Ошибок: {errors}\n"
        f"Прошло: {elapsed_seconds:.1f} с"
    )
