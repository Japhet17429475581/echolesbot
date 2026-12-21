"""Persistent Telegram reply keyboards (ReplyKeyboardMarkup)."""

from __future__ import annotations

from typing import Any


BTN_DISCOVERY = "🔎 Автопоиск"
BTN_LINKS_VERIFIED = "✅ Ссылки verified"
BTN_LINKS_UNVERIFIED = "📋 Ссылки без проверки"
BTN_STATUS = "📊 Статус"
BTN_REPEAT_SCAN = "🔁 Повторить скан"
BTN_REPEAT_SEARCH = "🔄 Повторить поиск"
BTN_MENU = "🏠 Меню"
BTN_HELP = "❓ Помощь"
BTN_CANCEL_SCAN = "⏹ Отменить скан"
BTN_SKIP_REPO = "⏭ Пропустить репозиторий"
BTN_CANCEL_ACTIONS = "✖️ Отмена"


def _reply_keyboard(rows: list[list[str]], placeholder: str) -> dict[str, Any]:
    return {
        "keyboard": [[{"text": text} for text in row] for row in rows],
        "resize_keyboard": True,
        "is_persistent": True,
        "one_time_keyboard": False,
        "input_field_placeholder": placeholder,
    }


def main_reply_keyboard() -> dict[str, Any]:
    return _reply_keyboard(
        [
            [BTN_DISCOVERY, BTN_LINKS_VERIFIED],
            [BTN_LINKS_UNVERIFIED, BTN_STATUS],
            [BTN_REPEAT_SCAN, BTN_REPEAT_SEARCH],
            [BTN_MENU, BTN_HELP],
        ],
        "Автопоиск или ссылки GitHub…",
    )


def scan_reply_keyboard() -> dict[str, Any]:
    return _reply_keyboard(
        [
            [BTN_CANCEL_SCAN, BTN_SKIP_REPO],
            [BTN_STATUS, BTN_MENU],
        ],
        "Скан выполняется…",
    )


def finished_reply_keyboard() -> dict[str, Any]:
    return _reply_keyboard(
        [
            [BTN_REPEAT_SCAN, BTN_REPEAT_SEARCH],
            [BTN_MENU, BTN_CANCEL_ACTIONS],
        ],
        "Повторить скан, поиск или открыть меню…",
    )
