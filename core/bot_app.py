"""Telegram update router and interactive bot behavior."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
import time
from typing import Any

from core.discovery_flow import DiscoveryFlow
from core.discovery_history import DiscoveryHistory
from core.github_discovery import DiscoveryClient, GitHubDiscoveryClient
from core.reply_keyboard import (
    BTN_CANCEL_ACTIONS,
    BTN_CANCEL_SCAN,
    BTN_DISCOVERY,
    BTN_HELP,
    BTN_LINKS_UNVERIFIED,
    BTN_LINKS_VERIFIED,
    BTN_MENU,
    BTN_REPEAT_SCAN,
    BTN_REPEAT_SEARCH,
    BTN_SKIP_REPO,
    BTN_STATUS,
    main_reply_keyboard,
    scan_reply_keyboard,
)
from core.repo_list import GitHubRepo, parse_repo_lines
from core.repo_scanner import ScanMode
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
    menu_text,
    status_keyboard,
)


MAX_REMEMBERED_CHATS = 128
CallbackHandler = Callable[[str, str, int | None], None]


@dataclass(frozen=True)
class RememberedScan:
    repos: tuple[GitHubRepo, ...]
    mode: ScanMode


class BotApp:
    def __init__(
        self,
        telegram: TelegramTransport,
        manager: ScanManager,
        discovery_client: DiscoveryClient | None = None,
        discovery_history: DiscoveryHistory | None = None,
    ) -> None:
        self._telegram = telegram
        self._manager = manager
        self._last_scans: OrderedDict[str, RememberedScan] = OrderedDict()
        self._pending_modes: OrderedDict[str, ScanMode] = OrderedDict()
        self._discovery = DiscoveryFlow(
            telegram,
            manager,
            discovery_client if discovery_client is not None else GitHubDiscoveryClient(),
            self._remember_scan,
            discovery_history,
        )
        self._callback_handlers: dict[str, CallbackHandler] = {
            CallbackAction.ENTER_LINKS.value: self._on_enter_links,
            CallbackAction.ENTER_LINKS_UNVERIFIED.value: self._on_enter_unverified,
            CallbackAction.CANCEL_SCAN.value: self._on_cancel_scan,
            CallbackAction.STATUS.value: self._on_status,
            CallbackAction.HELP.value: self._on_help,
            CallbackAction.MENU.value: self._on_menu,
            CallbackAction.RERUN.value: self._on_rerun,
        }

    def _remember_scan(self, chat_id: str, repos: tuple[GitHubRepo, ...], mode: ScanMode) -> None:
        self._last_scans[chat_id] = RememberedScan(repos=repos, mode=mode)
        self._last_scans.move_to_end(chat_id)
        while len(self._last_scans) > MAX_REMEMBERED_CHATS:
            self._last_scans.popitem(last=False)
        self._discovery.remember_repos(repos)

    def _last_scan_for(self, chat_id: str) -> RememberedScan | None:
        scan = self._last_scans.get(chat_id)
        if scan is not None:
            self._last_scans.move_to_end(chat_id)
        return scan

    def _remember_pending_mode(self, chat_id: str, mode: ScanMode) -> None:
        self._pending_modes[chat_id] = mode
        self._pending_modes.move_to_end(chat_id)
        while len(self._pending_modes) > MAX_REMEMBERED_CHATS:
            self._pending_modes.popitem(last=False)

    def _progress_text(self, chat_id: str) -> str:
        progress = self._manager.progress()
        elapsed = 0.0
        if progress.running and progress.started_at is not None:
            elapsed = time.monotonic() - progress.started_at
        last_scan = self._last_scans.get(chat_id)
        return format_progress_text(
            running=progress.running,
            completed=progress.completed,
            total=progress.total,
            findings=progress.findings,
            errors=progress.errors,
            skipped=progress.skipped,
            current_repo=progress.current_repo,
            elapsed_seconds=elapsed,
            last_repo_count=len(last_scan.repos) if last_scan is not None else None,
            active_jobs=self._active_jobs(),
            mode=progress.mode,
        )

    def _active_jobs(self) -> tuple[tuple[int, str], ...]:
        getter = getattr(self._manager, "active_jobs", None)
        return tuple(getter()) if callable(getter) else ()

    def _status_markup(self) -> dict[str, Any]:
        progress = self._manager.progress()
        return status_keyboard(progress.running, active_jobs=self._active_jobs())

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
        self._telegram.send_message(
            chat_id,
            self._progress_text(chat_id),
            reply_markup=self._status_markup(),
        )

    def _current_reply_keyboard(self) -> dict[str, Any]:
        if self._manager.is_running():
            return scan_reply_keyboard()
        return main_reply_keyboard()

    def _show_menu(self, chat_id: str) -> None:
        self._pending_modes.pop(chat_id, None)
        self._discovery.clear(chat_id)
        self._telegram.send_message(
            chat_id,
            menu_text(),
            reply_markup=self._current_reply_keyboard(),
        )

    def _send_help(self, chat_id: str) -> None:
        self._telegram.send_message(
            chat_id,
            help_text(),
            reply_markup=self._current_reply_keyboard(),
        )

    def _rerun_last_scan(self, chat_id: str, callback_id: str | None = None) -> None:
        last_scan = self._last_scan_for(chat_id)
        if last_scan is None:
            if callback_id is not None:
                self._telegram.answer_callback_query(callback_id, "Сначала пришли список ссылок")
            else:
                self._telegram.send_message(
                    chat_id,
                    "Сначала пришли список ссылок или выполни автопоиск.",
                    reply_markup=self._current_reply_keyboard(),
                )
            return
        if self._manager.start(last_scan.repos, chat_id, mode=last_scan.mode):
            if callback_id is not None:
                self._telegram.answer_callback_query(callback_id, "Повторяю скан")
            mode_label = "без проверки" if last_scan.mode is ScanMode.UNVERIFIED else "verified"
            self._telegram.send_message(
                chat_id,
                f"🔁 Повторно запускаю скан: {len(last_scan.repos)} реп. Режим: {mode_label}.",
                reply_markup=scan_reply_keyboard(),
            )
            return
        if callback_id is not None:
            self._telegram.answer_callback_query(callback_id, "Скан уже выполняется")
        else:
            self._telegram.send_message(
                chat_id,
                "⏳ Скан уже выполняется.",
                reply_markup=scan_reply_keyboard(),
            )

    def _cancel_scan_from_reply(self, chat_id: str) -> None:
        if self._manager.cancel():
            self._telegram.send_message(
                chat_id,
                "⏹ Останавливаю скан…",
                reply_markup=scan_reply_keyboard(),
            )
            return
        self._telegram.send_message(
            chat_id,
            "Скан уже не выполняется.",
            reply_markup=main_reply_keyboard(),
        )

    def _skip_repo_from_reply(self, chat_id: str) -> None:
        skipped_repo = self._manager.skip_current()
        if skipped_repo:
            message = (
                f"⏭ Пропускаю {skipped_repo}…"
                if isinstance(skipped_repo, str)
                else "⏭ Пропускаю текущий репозиторий…"
            )
            self._telegram.send_message(
                chat_id,
                message,
                reply_markup=scan_reply_keyboard(),
            )
            return
        self._telegram.send_message(
            chat_id,
            "Сейчас нет активного репозитория для пропуска.",
            reply_markup=self._current_reply_keyboard(),
        )

    def _close_actions_from_reply(self, chat_id: str) -> None:
        self._pending_modes.pop(chat_id, None)
        self._discovery.clear(chat_id)
        self._telegram.send_message(
            chat_id,
            "✖️ Действия закрыты.",
            reply_markup=main_reply_keyboard(),
        )

    def _prompt_for_links(
        self,
        chat_id: str,
        mode: ScanMode = ScanMode.VERIFIED,
        message_id: int | None = None,
    ) -> None:
        self._remember_pending_mode(chat_id, mode)
        self._edit_or_send(chat_id, message_id, input_prompt_text(mode), input_keyboard())

    def _start_manual_scan(
        self,
        chat_id: str,
        text: str,
        forced_mode: ScanMode | None = None,
    ) -> None:
        mode = forced_mode if forced_mode is not None else self._pending_modes.get(chat_id, ScanMode.VERIFIED)
        parsed = parse_repo_lines(text)
        errors_text = format_parse_errors(parsed.errors)
        if not parsed.repos:
            parts = ["Не нашёл валидных ссылок GitHub. Пришли по одной HTTPS-ссылке на строку."]
            if errors_text:
                parts.extend(["", errors_text])
            self._telegram.send_message(chat_id, "\n".join(parts), reply_markup=input_keyboard())
            return

        self._pending_modes.pop(chat_id, None)
        if errors_text:
            self._telegram.send_message(chat_id, errors_text)

        if self._manager.start(parsed.repos, chat_id, mode=mode):
            self._remember_scan(chat_id, parsed.repos, mode)
            mode_label = "без проверки" if mode is ScanMode.UNVERIFIED else "verified"
            self._telegram.send_message(
                chat_id,
                f"✅ Принял ссылок: {len(parsed.repos)}. Режим: {mode_label}. Скан запущен.",
                reply_markup=scan_reply_keyboard(),
            )
        else:
            self._telegram.send_message(
                chat_id,
                "⏳ Скан уже выполняется. Новый список не запущен.",
                reply_markup=scan_reply_keyboard(),
            )

    def _on_enter_links(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id, "Жду список ссылок")
        self._prompt_for_links(chat_id, ScanMode.VERIFIED, message_id)

    def _on_enter_unverified(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id, "Режим без проверки")
        self._prompt_for_links(chat_id, ScanMode.UNVERIFIED, message_id)

    def _on_cancel_scan(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        if self._manager.cancel():
            self._telegram.answer_callback_query(callback_id, "Останавливаю скан")
            self._edit_or_send(
                chat_id,
                message_id,
                "⏹ Останавливаю скан…",
                back_to_menu_keyboard(),
            )
            return
        self._telegram.answer_callback_query(callback_id, "Скан уже не выполняется")
        self._edit_or_send(
            chat_id,
            message_id,
            self._progress_text(chat_id),
            self._status_markup(),
        )

    def _on_status(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id, "Статус обновлён")
        self._edit_or_send(
            chat_id,
            message_id,
            self._progress_text(chat_id),
            self._status_markup(),
        )

    def _on_help(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id)
        self._edit_or_send(chat_id, message_id, help_text(), back_to_menu_keyboard())

    def _on_menu(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id)
        self._show_menu(chat_id)

    def _on_rerun(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._rerun_last_scan(chat_id, callback_id=callback_id)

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
        if isinstance(data, str) and data.startswith("skip_job:"):
            try:
                job_id = int(data.split(":", 1)[1])
            except ValueError:
                self._telegram.answer_callback_query(callback_id, "Некорректное задание")
                return
            skipper = getattr(self._manager, "skip_job", None)
            if callable(skipper) and skipper(job_id):
                self._telegram.answer_callback_query(callback_id, f"Пропускаю #{job_id}")
            else:
                self._telegram.answer_callback_query(callback_id, "Репозиторий уже завершён")
            return
        if isinstance(data, str) and self._discovery.handle_callback(
            data, callback_id, chat_id, message_id
        ):
            return
        handler = self._callback_handlers.get(data) if isinstance(data, str) else None
        if handler is None:
            self._telegram.answer_callback_query(callback_id, "Неизвестное действие")
            return
        handler(callback_id, chat_id, message_id)

    def _handle_reply_button(self, chat_id: str, text: str) -> bool:
        if text == BTN_DISCOVERY:
            self._pending_modes.pop(chat_id, None)
            self._discovery.clear(chat_id)
            self._discovery.begin_from_message(chat_id)
            return True
        if text == BTN_LINKS_VERIFIED:
            self._discovery.clear(chat_id)
            self._prompt_for_links(chat_id, ScanMode.VERIFIED)
            return True
        if text == BTN_LINKS_UNVERIFIED:
            self._discovery.clear(chat_id)
            self._prompt_for_links(chat_id, ScanMode.UNVERIFIED)
            return True
        if text == BTN_STATUS:
            self._send_progress(chat_id)
            return True
        if text == BTN_REPEAT_SCAN:
            self._rerun_last_scan(chat_id)
            return True
        if text == BTN_REPEAT_SEARCH:
            self._discovery.replay_last_from_message(chat_id)
            return True
        if text == BTN_MENU:
            self._show_menu(chat_id)
            return True
        if text == BTN_HELP:
            self._send_help(chat_id)
            return True
        if text == BTN_CANCEL_SCAN:
            self._cancel_scan_from_reply(chat_id)
            return True
        if text == BTN_SKIP_REPO:
            self._skip_repo_from_reply(chat_id)
            return True
        if text == BTN_CANCEL_ACTIONS:
            self._close_actions_from_reply(chat_id)
            return True
        return False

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
        if self._handle_reply_button(chat_id, raw_text):
            return
        lines = raw_text.splitlines()
        first_parts = lines[0].strip().split(maxsplit=1)
        command = first_parts[0].split("@", 1)[0].lower()

        if command == "/start":
            self._pending_modes.pop(chat_id, None)
            self._discovery.clear(chat_id)
            self._telegram.send_message(
                chat_id,
                menu_text(),
                reply_markup=self._current_reply_keyboard(),
            )
            return
        if command == "/help":
            self._send_help(chat_id)
            return
        if command == "/cancel":
            self._pending_modes.pop(chat_id, None)
            self._discovery.clear(chat_id)
            self._telegram.send_message(
                chat_id,
                menu_text(),
                reply_markup=self._current_reply_keyboard(),
            )
            return
        if command == "/status":
            self._send_progress(chat_id)
            return
        if command == "/scan":
            self._discovery.clear(chat_id)
            inline_links = first_parts[1].split() if len(first_parts) > 1 else []
            payload = "\n".join([*inline_links, *lines[1:]]).strip()
            if payload:
                self._start_manual_scan(chat_id, payload, forced_mode=ScanMode.VERIFIED)
            else:
                self._prompt_for_links(chat_id, ScanMode.VERIFIED)
            return
        if command.startswith("/"):
            self._telegram.send_message(chat_id, "Неизвестная команда. Используйте /help.")
            return

        if self._discovery.handle_text(chat_id, raw_text):
            return
        self._discovery.clear(chat_id)
        self._start_manual_scan(chat_id, raw_text)
