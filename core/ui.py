"""Pure presentation helpers: Telegram keyboards, messages and safe formatting."""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum
from typing import Any

from core.repo_list import RepoListError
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
        "3. Во время скана внизу доступны reply-кнопки «⏹ Отменить скан» и «⏭ Пропустить репозиторий».\n\n"
        "🔎 Автопоиск репозиториев ищет публичные репозитории через GitHub Search API "
        "по пресету или собственным фильтрам (язык, темы, звёзды, свежесть, лимит).\n"
        "🔄 Повторить поиск запускает тот же поисковый запрос заново, "
        "🔁 Повторить скан — сканирует последнюю выбранную выдачу или ручной список.\n\n"
        "Пример:\n"
        "https://github.com/owner/repository\n\n"
        "Также работают команды /scan, /status и /cancel.\n"
        "После каждого репозитория приходит JSON-отчёт с полными находками; "
        "локальный файл в results/ хранит только маску ключа."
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


def input_keyboard() -> dict[str, Any]:
    return _keyboard([[_button("✖️ Отмена", CallbackAction.MENU)]])


def back_to_menu_keyboard() -> dict[str, Any]:
    return _keyboard([[_button("🏠 Меню", CallbackAction.MENU)]])


def status_keyboard(
    running: bool,
    active_jobs: Sequence[tuple[int, str]] = (),
) -> dict[str, Any]:
    if running:
        rows = [
            [_button("🔄 Обновить", CallbackAction.STATUS), _button("🏠 Меню", CallbackAction.MENU)],
        ]
        for job_id, _repo_name in active_jobs:
            rows.append(
                [
                    {
                        "text": f"⏭ Пропустить #{job_id}",
                        "callback_data": f"skip_job:{job_id}",
                    }
                ]
            )
        rows.append([_button("⏹ Отменить скан", CallbackAction.CANCEL_SCAN)])
        return _keyboard(rows)
    return _keyboard(
        [
            [_button("📝 Ввести ссылки", CallbackAction.ENTER_LINKS)],
            [_button("🔄 Обновить", CallbackAction.STATUS), _button("🔁 Повторить", CallbackAction.RERUN)],
            [_button("🏠 Меню", CallbackAction.MENU)],
        ]
    )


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
    skipped: int = 0,
    mode: ScanMode = ScanMode.VERIFIED,
    cancelled: bool = False,
) -> str:
    lines = [
        "⏹ Сканирование отменено." if cancelled else "Сканирование завершено.",
        "Режим: без проверки ключей" if mode is ScanMode.UNVERIFIED else "Режим: verified",
        f"Репозиториев обработано: {completed}/{total}",
        f"Пропущено репозиториев: {skipped}",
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
    skipped: int = 0,
    current_repo: str,
    elapsed_seconds: float,
    last_repo_count: int | None,
    active_jobs: Sequence[tuple[int, str]] = (),
    mode: ScanMode = ScanMode.VERIFIED,
) -> str:
    if not running:
        text = "📊 Сканирование сейчас не выполняется."
        if last_repo_count:
            text += f"\nПоследний список: {last_repo_count} реп."
        return text
    finding_label = "Находок" if mode is ScanMode.UNVERIFIED else "Verified-находок"
    if active_jobs:
        active_block = "\n".join(
            f"• #{job_id} {safe_field(repo_name, 160)}"
            for job_id, repo_name in active_jobs
        )
        current_block = f"Активные репозитории:\n{active_block}"
    else:
        current_block = f"Текущий репозиторий: {safe_field(current_repo, 200)}"
    return (
        "⏳ Сканирование выполняется.\n"
        f"Режим: {'без проверки ключей' if mode is ScanMode.UNVERIFIED else 'verified'}\n"
        f"Прогресс: {completed}/{total}\n"
        f"{current_block}\n"
        f"{finding_label}: {findings}\n"
        f"Пропущено: {skipped}\n"
        f"Ошибок: {errors}\n"
        f"Прошло: {elapsed_seconds:.1f} с"
    )
