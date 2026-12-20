"""Telegram update router and interactive bot behavior."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
import time
from typing import Any

from core.repo_list import GitHubRepo, parse_repo_lines
from core.scan_manager import ScanManager
from core.telegram_api import TelegramTransport
from core.ui import (
    CallbackAction,
    back_to_menu_keyboard,
    format_parse_errors,
    format_progress_text,
    help_text,
    input_keyboard,
    input_prompt_text,
    main_menu_keyboard,
    menu_text,
    scan_started_keyboard,
    status_keyboard,
)


MAX_REMEMBERED_CHATS = 128
CallbackHandler = Callable[[str, str, int | None], None]


class BotApp:
    def __init__(self, telegram: TelegramTransport, manager: ScanManager) -> None:
        self._telegram = telegram
        self._manager = manager
        self._last_repos: OrderedDict[str, tuple[GitHubRepo, ...]] = OrderedDict()
        self._callback_handlers: dict[str, CallbackHandler] = {
            CallbackAction.ENTER_LINKS.value: self._on_enter_links,
            CallbackAction.STATUS.value: self._on_status,
            CallbackAction.HELP.value: self._on_help,
            CallbackAction.MENU.value: self._on_menu,
            CallbackAction.RERUN.value: self._on_rerun,
        }

    def _remember_repos(self, chat_id: str, repos: tuple[GitHubRepo, ...]) -> None:
        self._last_repos[chat_id] = repos
        self._last_repos.move_to_end(chat_id)
        while len(self._last_repos) > MAX_REMEMBERED_CHATS:
            self._last_repos.popitem(last=False)

    def _last_repos_for(self, chat_id: str) -> tuple[GitHubRepo, ...] | None:
        repos = self._last_repos.get(chat_id)
        if repos is not None:
            self._last_repos.move_to_end(chat_id)
        return repos

    def _progress_text(self, chat_id: str) -> str:
        progress = self._manager.progress()
        elapsed = 0.0
        if progress.running and progress.started_at is not None:
            elapsed = time.monotonic() - progress.started_at
        last_repos = self._last_repos.get(chat_id)
        return format_progress_text(
            running=progress.running,
            completed=progress.completed,
            total=progress.total,
            findings=progress.findings,
            errors=progress.errors,
            current_repo=progress.current_repo,
            elapsed_seconds=elapsed,
            last_repo_count=len(last_repos) if last_repos is not None else None,
        )

    def _edit_or_send(
        self,
        chat_id: str,
        message_id: int | None,
        text: str,
        reply_markup: dict[str, Any],
    ) -> None:
        if message_id is not None and self._telegram.edit_message_text(
            chat_id, message_id, text, reply_markup=reply_markup
        ):
            return
        self._telegram.send_message(chat_id, text, reply_markup=reply_markup)

    def _send_progress(self, chat_id: str) -> None:
        progress = self._manager.progress()
        self._telegram.send_message(
            chat_id,
            self._progress_text(chat_id),
            reply_markup=status_keyboard(progress.running),
        )

    def _prompt_for_links(self, chat_id: str, message_id: int | None = None) -> None:
        self._edit_or_send(chat_id, message_id, input_prompt_text(), input_keyboard())

    def _start_manual_scan(self, chat_id: str, text: str) -> None:
        parsed = parse_repo_lines(text)
        errors_text = format_parse_errors(parsed.errors)
        if not parsed.repos:
            parts = ["Не нашёл валидных ссылок GitHub. Пришли по одной HTTPS-ссылке на строку."]
            if errors_text:
                parts.extend(["", errors_text])
            self._telegram.send_message(chat_id, "\n".join(parts), reply_markup=input_keyboard())
            return

        if errors_text:
            self._telegram.send_message(chat_id, errors_text)

        if self._manager.start(parsed.repos, chat_id):
            self._remember_repos(chat_id, parsed.repos)
            self._telegram.send_message(
                chat_id,
                f"✅ Принял ссылок: {len(parsed.repos)}. Скан запущен.",
                reply_markup=scan_started_keyboard(),
            )
        else:
            self._telegram.send_message(
                chat_id,
                "⏳ Скан уже выполняется. Новый список не запущен.",
                reply_markup=status_keyboard(True),
            )

    def _on_enter_links(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id, "Жду список ссылок")
        self._prompt_for_links(chat_id, message_id)

    def _on_status(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        progress = self._manager.progress()
        self._telegram.answer_callback_query(callback_id, "Статус обновлён")
        self._edit_or_send(
            chat_id,
            message_id,
            self._progress_text(chat_id),
            status_keyboard(progress.running),
        )

    def _on_help(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id)
        self._edit_or_send(chat_id, message_id, help_text(), back_to_menu_keyboard())

    def _on_menu(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id)
        self._edit_or_send(chat_id, message_id, menu_text(), main_menu_keyboard())

    def _on_rerun(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        last_repos = self._last_repos_for(chat_id)
        if not last_repos:
            self._telegram.answer_callback_query(callback_id, "Сначала пришли список ссылок")
            return
        if self._manager.start(last_repos, chat_id):
            self._telegram.answer_callback_query(callback_id, "Повторяю скан")
            self._edit_or_send(
                chat_id,
                message_id,
                f"🔁 Повторно запускаю скан: {len(last_repos)} реп.",
                scan_started_keyboard(),
            )
            return
        self._telegram.answer_callback_query(callback_id, "Скан уже выполняется")
        self._edit_or_send(
            chat_id,
            message_id,
            self._progress_text(chat_id),
            status_keyboard(True),
        )

    def _handle_callback_query(self, callback: dict[str, Any]) -> None:
        callback_id = callback.get("id")
        message = callback.get("message")
        if not isinstance(callback_id, str) or not isinstance(message, dict):
            return

        chat = message.get("chat")
        if not isinstance(chat, dict):
            return
        chat_id_value = chat.get("id")
        if not isinstance(chat_id_value, int) or isinstance(chat_id_value, bool):
            return
        chat_id = str(chat_id_value)

        message_id_value = message.get("message_id")
        message_id = (
            message_id_value
            if isinstance(message_id_value, int) and not isinstance(message_id_value, bool)
            else None
        )
        data = callback.get("data")
        handler = self._callback_handlers.get(data) if isinstance(data, str) else None
        if handler is None:
            self._telegram.answer_callback_query(callback_id, "Неизвестное действие")
            return
        handler(callback_id, chat_id, message_id)

    def handle_update(self, update: dict[str, Any]) -> None:
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            self._handle_callback_query(callback)
            return

        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat = message.get("chat")
        if not isinstance(chat, dict):
            return
        chat_id_value = chat.get("id")
        if not isinstance(chat_id_value, int) or isinstance(chat_id_value, bool):
            return
        chat_id = str(chat_id_value)

        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return

        raw_text = text.strip()
        lines = raw_text.splitlines()
        first_parts = lines[0].strip().split(maxsplit=1)
        command = first_parts[0].split("@", 1)[0].lower()

        if command == "/start":
            self._telegram.send_message(chat_id, menu_text(), reply_markup=main_menu_keyboard())
            return
        if command == "/help":
            self._telegram.send_message(chat_id, help_text(), reply_markup=back_to_menu_keyboard())
            return
        if command == "/cancel":
            self._telegram.send_message(chat_id, menu_text(), reply_markup=main_menu_keyboard())
            return
        if command == "/status":
            self._send_progress(chat_id)
            return
        if command == "/scan":
            inline_links = first_parts[1].split() if len(first_parts) > 1 else []
            payload = "\n".join([*inline_links, *lines[1:]]).strip()
            if payload:
                self._start_manual_scan(chat_id, payload)
            else:
                self._prompt_for_links(chat_id)
            return
        if command.startswith("/"):
            self._telegram.send_message(chat_id, "Неизвестная команда. Используйте /help.")
            return

        self._start_manual_scan(chat_id, raw_text)
