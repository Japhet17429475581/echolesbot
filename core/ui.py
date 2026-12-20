"""Pure presentation helpers: Telegram keyboards, messages and safe formatting."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

from core.repo_list import GitHubRepo, RepoListError


class CallbackAction(str, Enum):
    ENTER_LINKS = "enter_links"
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
        "Выбери действие ниже или просто пришли ссылки одним сообщением — "
        "по одной ссылке на строку."
    )


def help_text() -> str:
    return (
        "❓ Как пользоваться GitHawk\n\n"
        "1. Нажми «📝 Ввести ссылки».\n"
        "2. Пришли ссылки одним сообщением: одна ссылка на строку.\n"
        "3. Бот проверит репозитории и пришлёт только verified-находки.\n\n"
        "Пример:\n"
        "https://github.com/owner/repository\n\n"
        "Также работают команды /scan, /status и /cancel.\n"
        "В алертах показываются только первые 8 символов ключа."
    )


def input_prompt_text() -> str:
    return (
        "📝 Пришли ссылки одним сообщением, по одной ссылке на строку.\n\n"
        "Например:\n"
        "https://github.com/owner/repository"
    )


def main_menu_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [_button("📝 Ввести ссылки", CallbackAction.ENTER_LINKS)],
            [
                _button("📊 Статус", CallbackAction.STATUS),
                _button("🔁 Повторить", CallbackAction.RERUN),
            ],
            [_button("❓ Помощь", CallbackAction.HELP)],
        ]
    )


def input_keyboard() -> dict[str, Any]:
    return _keyboard([[_button("✖️ Отмена", CallbackAction.MENU)]])


def back_to_menu_keyboard() -> dict[str, Any]:
    return _keyboard([[_button("🏠 Меню", CallbackAction.MENU)]])


def scan_started_keyboard() -> dict[str, Any]:
    return _keyboard(
        [[_button("📊 Статус", CallbackAction.STATUS), _button("❓ Помощь", CallbackAction.HELP)]]
    )


def scan_finished_keyboard() -> dict[str, Any]:
    return _keyboard(
        [
            [_button("🔁 Повторить", CallbackAction.RERUN), _button("📝 Новый список", CallbackAction.ENTER_LINKS)],
            [_button("📊 Статус", CallbackAction.STATUS), _button("🏠 Меню", CallbackAction.MENU)],
        ]
    )


def status_keyboard(running: bool) -> dict[str, Any]:
    if running:
        return _keyboard(
            [[_button("🔄 Обновить", CallbackAction.STATUS), _button("🏠 Меню", CallbackAction.MENU)]]
        )
    return _keyboard(
        [
            [_button("📝 Ввести ссылки", CallbackAction.ENTER_LINKS)],
            [_button("🔄 Обновить", CallbackAction.STATUS), _button("🔁 Повторить", CallbackAction.RERUN)],
            [_button("🏠 Меню", CallbackAction.MENU)],
        ]
    )


def format_repo_alert(repo: GitHubRepo, findings: Sequence[Mapping[str, Any]]) -> str:
    lines = [f"Verified-находки: {repo.url} ({len(findings)})"]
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
                f"   Ключ: {safe_field(finding.get('masked_secret'), 32)}",
            ]
        )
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
) -> str:
    lines = [
        "Сканирование завершено.",
        f"Репозиториев обработано: {completed}/{total}",
        f"Verified-находок: {findings}",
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
) -> str:
    if not running:
        text = "📊 Сканирование сейчас не выполняется."
        if last_repo_count:
            text += f"\nПоследний список: {last_repo_count} реп."
        return text
    return (
        "⏳ Сканирование выполняется.\n"
        f"Прогресс: {completed}/{total}\n"
        f"Текущий репозиторий: {safe_field(current_repo, 200)}\n"
        f"Verified-находок: {findings}\n"
        f"Ошибок: {errors}\n"
        f"Прошло: {elapsed_seconds:.1f} с"
    )
