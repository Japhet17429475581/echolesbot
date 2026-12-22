"""Stateful Telegram wizard for GitHub repository discovery."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
import logging
from typing import Any

from core.discovery_ui import (
    discovery_error_keyboard,
    discovery_error_text,
    discovery_form_keyboard,
    discovery_form_prompt_text,
    discovery_limit_keyboard,
    discovery_limit_text,
    discovery_mode_keyboard,
    discovery_mode_text,
    discovery_preset_keyboard,
    discovery_preset_text,
    discovery_preview_keyboard,
    discovery_preview_text,
    discovery_scanning_started_text,
    discovery_searching_text,
)
from core.github_discovery import (
    DiscoveryClient,
    DiscoveryConfigError,
    DiscoveryError,
    DiscoveryResult,
    RepoSearchCandidate,
    RepoSearchFilters,
    parse_filter_form,
    preset_filters,
)
from core.discovery_history import DiscoveryHistory
from core.reply_keyboard import main_reply_keyboard, scan_reply_keyboard
from core.repo_list import GitHubRepo
from core.repo_scanner import ScanMode
from core.scan_manager import ScanManager
from core.telegram_api import TelegramTransport
from core.ui import (
    CallbackAction,
    menu_text,
)


LOGGER = logging.getLogger(__name__)
MAX_REMEMBERED_DISCOVERY_CHATS = 128
CallbackHandler = Callable[[str, str, int | None], None]


@dataclass
class DiscoverySession:
    mode: ScanMode | None = None
    filters: RepoSearchFilters = field(default_factory=RepoSearchFilters)
    stage: str = "mode"
    candidates: tuple[RepoSearchCandidate, ...] = ()
    total_count: int = 0
    query: str = ""
    message_id: int | None = None


@dataclass(frozen=True)
class RememberedDiscovery:
    mode: ScanMode
    filters: RepoSearchFilters


class DiscoveryFlow:
    def __init__(
        self,
        telegram: TelegramTransport,
        manager: ScanManager,
        discovery_client: DiscoveryClient,
        remember_scan: Callable[[str, tuple[GitHubRepo, ...], ScanMode], None],
        history: DiscoveryHistory | None = None,
    ) -> None:
        self._telegram = telegram
        self._manager = manager
        self._discovery = discovery_client
        self._remember_scan = remember_scan
        self._history = history if history is not None else DiscoveryHistory()
        self._sessions: OrderedDict[str, DiscoverySession] = OrderedDict()
        self._last_discoveries: OrderedDict[str, RememberedDiscovery] = OrderedDict()
        self._callbacks: dict[str, CallbackHandler] = {
            CallbackAction.DISCOVERY_START.value: self._on_start,
            CallbackAction.DISCOVERY_MODE_VERIFIED.value: lambda cb, chat, mid: self._on_mode(
                cb, chat, mid, ScanMode.VERIFIED
            ),
            CallbackAction.DISCOVERY_MODE_UNVERIFIED.value: lambda cb, chat, mid: self._on_mode(
                cb, chat, mid, ScanMode.UNVERIFIED
            ),
            CallbackAction.DISCOVERY_PRESET_SMALL.value: lambda cb, chat, mid: self._on_preset(
                cb, chat, mid, "small"
            ),
            CallbackAction.DISCOVERY_PRESET_FRESH.value: lambda cb, chat, mid: self._on_preset(
                cb, chat, mid, "fresh"
            ),
            CallbackAction.DISCOVERY_PRESET_ACTIVE.value: lambda cb, chat, mid: self._on_preset(
                cb, chat, mid, "active"
            ),
            CallbackAction.DISCOVERY_PRESET_POPULAR.value: lambda cb, chat, mid: self._on_preset(
                cb, chat, mid, "popular"
            ),
            CallbackAction.DISCOVERY_PRESET_CUSTOM.value: self._on_custom,
            CallbackAction.DISCOVERY_BACK_PRESETS.value: self._on_back_presets,
            CallbackAction.DISCOVERY_LIMIT_5.value: lambda cb, chat, mid: self._on_quick_limit(
                cb, chat, mid, 5
            ),
            CallbackAction.DISCOVERY_LIMIT_10.value: lambda cb, chat, mid: self._on_quick_limit(
                cb, chat, mid, 10
            ),
            CallbackAction.DISCOVERY_LIMIT_25.value: lambda cb, chat, mid: self._on_quick_limit(
                cb, chat, mid, 25
            ),
            CallbackAction.DISCOVERY_LIMIT_50.value: lambda cb, chat, mid: self._on_quick_limit(
                cb, chat, mid, 50
            ),
            CallbackAction.DISCOVERY_LIMIT_CUSTOM.value: self._on_custom_limit,
            CallbackAction.DISCOVERY_RUN.value: self._on_run,
            CallbackAction.DISCOVERY_REFRESH.value: self._on_refresh,
            CallbackAction.DISCOVERY_EDIT.value: self._on_edit,
            CallbackAction.DISCOVERY_CANCEL.value: self._on_cancel,
        }

    def handle_callback(
        self,
        data: str,
        callback_id: str,
        chat_id: str,
        message_id: int | None,
    ) -> bool:
        handler = self._callbacks.get(data)
        if handler is None:
            return False
        handler(callback_id, chat_id, message_id)
        return True

    def handle_text(self, chat_id: str, text: str) -> bool:
        session = self._sessions.get(chat_id)
        if session is None:
            return False
        if session.stage == "limit":
            self._handle_limit_text(chat_id, session, text)
            return True
        if session.stage == "filters":
            self._handle_form_text(chat_id, session, text)
            return True
        return False

    def clear(self, chat_id: str) -> None:
        self._sessions.pop(chat_id, None)

    def remember_repos(self, repos: Iterable[GitHubRepo]) -> None:
        self._history.remember(repos)

    def begin_from_message(self, chat_id: str) -> None:
        session = DiscoverySession(stage="mode")
        self._set_session(chat_id, session)
        self._telegram.send_message(
            chat_id,
            discovery_mode_text(),
            reply_markup=discovery_mode_keyboard(),
        )

    def replay_last_from_message(self, chat_id: str) -> None:
        remembered = self._last_discoveries.get(chat_id)
        if remembered is None:
            self._telegram.send_message(
                chat_id,
                "Сначала выполни автопоиск репозиториев.",
                reply_markup=main_reply_keyboard(),
            )
            return
        self._last_discoveries.move_to_end(chat_id)
        session = DiscoverySession(
            mode=remembered.mode,
            filters=remembered.filters,
            stage="searching",
        )
        self._set_session(chat_id, session)
        self._search_and_show(chat_id, None, session)

    def _is_scan_running(self) -> bool:
        checker = getattr(self._manager, "is_running", None)
        return bool(checker()) if callable(checker) else False

    def _edit_or_send(
        self,
        chat_id: str,
        message_id: int | None,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        if message_id is not None and self._telegram.edit_message_text(
            chat_id, message_id, text, reply_markup=reply_markup
        ):
            return
        self._telegram.send_message(chat_id, text, reply_markup=reply_markup)

    def _trim_sessions(self) -> None:
        while len(self._sessions) > MAX_REMEMBERED_DISCOVERY_CHATS:
            self._sessions.popitem(last=False)

    def _set_session(self, chat_id: str, session: DiscoverySession) -> None:
        self._sessions[chat_id] = session
        self._sessions.move_to_end(chat_id)
        self._trim_sessions()

    def _remember_discovery(self, chat_id: str, mode: ScanMode, filters: RepoSearchFilters) -> None:
        self._last_discoveries[chat_id] = RememberedDiscovery(mode=mode, filters=filters)
        self._last_discoveries.move_to_end(chat_id)
        while len(self._last_discoveries) > MAX_REMEMBERED_DISCOVERY_CHATS:
            self._last_discoveries.popitem(last=False)

    def _on_start(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._telegram.answer_callback_query(callback_id, "Автопоиск")
        session = DiscoverySession(message_id=message_id)
        self._set_session(chat_id, session)
        self._edit_or_send(chat_id, message_id, discovery_mode_text(), discovery_mode_keyboard())

    def _on_mode(
        self,
        callback_id: str,
        chat_id: str,
        message_id: int | None,
        mode: ScanMode,
    ) -> None:
        session = self._sessions.get(chat_id)
        if session is None:
            session = DiscoverySession(message_id=message_id)
            self._set_session(chat_id, session)
        session.mode = mode
        session.filters = RepoSearchFilters()
        session.candidates = ()
        session.total_count = 0
        session.query = ""
        session.stage = "preset"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Режим выбран")
        self._edit_or_send(chat_id, message_id, discovery_preset_text(mode), discovery_preset_keyboard())

    def _on_preset(
        self,
        callback_id: str,
        chat_id: str,
        message_id: int | None,
        preset_name: str,
    ) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._telegram.answer_callback_query(callback_id, "Сначала выбери режим")
            self._edit_or_send(chat_id, message_id, discovery_mode_text(), discovery_mode_keyboard())
            return
        session.filters = preset_filters(preset_name)
        session.candidates = ()
        session.total_count = 0
        session.stage = "limit"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Пресет выбран")
        self._edit_or_send(
            chat_id,
            message_id,
            discovery_limit_text(session.filters),
            discovery_limit_keyboard(),
        )

    def _on_back_presets(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._on_start(callback_id, chat_id, message_id)
            return
        session.stage = "preset"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id)
        self._edit_or_send(
            chat_id,
            message_id,
            discovery_preset_text(session.mode),
            discovery_preset_keyboard(),
        )

    def _on_custom(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._telegram.answer_callback_query(callback_id, "Сначала выбери режим")
            self._edit_or_send(chat_id, message_id, discovery_mode_text(), discovery_mode_keyboard())
            return
        session.filters = RepoSearchFilters()
        session.candidates = ()
        session.total_count = 0
        session.stage = "filters"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Настрой фильтры")
        self._edit_or_send(
            chat_id,
            message_id,
            discovery_form_prompt_text(session.filters),
            discovery_form_keyboard(),
        )

    def _on_quick_limit(
        self,
        callback_id: str,
        chat_id: str,
        message_id: int | None,
        limit: int,
    ) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._telegram.answer_callback_query(callback_id, "Сессия поиска истекла")
            return
        session.filters = replace(session.filters, limit=limit)
        session.stage = "searching"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Ищу репозитории")
        self._search_and_show(chat_id, message_id, session)

    def _on_custom_limit(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._telegram.answer_callback_query(callback_id, "Сессия поиска истекла")
            return
        session.stage = "limit"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Введи число")
        self._edit_or_send(
            chat_id,
            message_id,
            discovery_limit_text(session.filters, awaiting_input=True),
            discovery_limit_keyboard(),
        )

    def _handle_limit_text(self, chat_id: str, session: DiscoverySession, text: str) -> None:
        try:
            limit = int(text.strip())
        except ValueError:
            limit = 0
        if limit < 1:
            self._edit_or_send(
                chat_id,
                session.message_id,
                "❌ Нужно целое число больше 0.\n\n"
                + discovery_limit_text(session.filters, awaiting_input=True),
                discovery_limit_keyboard(),
            )
            return
        session.filters = replace(session.filters, limit=limit)
        session.stage = "searching"
        self._search_and_show(chat_id, session.message_id, session)

    def _handle_form_text(self, chat_id: str, session: DiscoverySession, text: str) -> None:
        try:
            filters = parse_filter_form(text, session.filters)
        except DiscoveryConfigError as exc:
            self._edit_or_send(
                chat_id,
                session.message_id,
                discovery_form_prompt_text(session.filters, error=str(exc)),
                discovery_form_keyboard(),
            )
            return
        session.filters = filters
        session.stage = "searching"
        self._search_and_show(chat_id, session.message_id, session)

    def _search_and_show(
        self,
        chat_id: str,
        message_id: int | None,
        session: DiscoverySession,
    ) -> None:
        if session.mode is None:
            session.mode = ScanMode.VERIFIED
        if message_id is not None:
            self._edit_or_send(chat_id, message_id, discovery_searching_text(session.filters))
        excluded = self._history.seen_keys()
        try:
            result = self._discovery.search(session.filters, exclude=excluded)
        except DiscoveryError as exc:
            session.stage = "error"
            session.message_id = message_id
            self._edit_or_send(
                chat_id,
                message_id,
                discovery_error_text(session.filters, str(exc)),
                discovery_error_keyboard(),
            )
            return
        except Exception as exc:
            LOGGER.error("Discovery search failed (%s)", type(exc).__name__)
            session.stage = "error"
            session.message_id = message_id
            self._edit_or_send(
                chat_id,
                message_id,
                discovery_error_text(session.filters, "Внутренняя ошибка поиска."),
                discovery_error_keyboard(),
            )
            return

        seen = set(excluded)
        unique_candidates: list[RepoSearchCandidate] = []
        for candidate in result.candidates:
            key = candidate.repo.full_name.casefold()
            if key in seen:
                continue
            seen.add(key)
            unique_candidates.append(candidate)
        result = DiscoveryResult(
            query=result.query,
            total_count=result.total_count,
            candidates=tuple(unique_candidates),
        )
        self._history.remember(result.candidates)

        session.stage = "preview"
        session.message_id = message_id
        session.candidates = result.candidates
        session.total_count = result.total_count
        session.query = result.query
        self._remember_discovery(chat_id, session.mode, session.filters)
        self._edit_or_send(
            chat_id,
            message_id,
            discovery_preview_text(
                result,
                session.mode,
                requested_limit=session.filters.limit,
            ),
            discovery_preview_keyboard(len(result.candidates)),
        )

    def _on_refresh(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._telegram.answer_callback_query(callback_id, "Сессия поиска истекла")
            return
        session.stage = "searching"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Обновляю выдачу")
        self._search_and_show(chat_id, message_id, session)

    def _on_edit(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None:
            self._telegram.answer_callback_query(callback_id, "Сессия поиска истекла")
            return
        session.stage = "filters"
        session.message_id = message_id
        self._telegram.answer_callback_query(callback_id, "Редактирование фильтров")
        self._edit_or_send(
            chat_id,
            message_id,
            discovery_form_prompt_text(session.filters),
            discovery_form_keyboard(),
        )

    def _on_run(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        session = self._sessions.get(chat_id)
        if session is None or session.mode is None or not session.candidates:
            self._telegram.answer_callback_query(callback_id, "Нет результатов для сканирования")
            return
        repos = tuple(candidate.repo for candidate in session.candidates)
        if not self._manager.start(
            repos,
            chat_id,
            mode=session.mode,
        ):
            self._telegram.answer_callback_query(callback_id, "Скан уже выполняется")
            return
        self._remember_scan(chat_id, repos, session.mode)
        self._remember_discovery(chat_id, session.mode, session.filters)
        self._sessions.pop(chat_id, None)
        self._telegram.answer_callback_query(callback_id, "Запускаю скан")
        if message_id is not None:
            self._telegram.edit_message_text(
                chat_id,
                message_id,
                "▶️ Скан запущен. Отчёты придут JSON-файлами.",
                reply_markup={"inline_keyboard": []},
            )
        self._telegram.send_message(
            chat_id,
            discovery_scanning_started_text(len(repos), session.mode),
            reply_markup=scan_reply_keyboard(),
        )

    def _on_cancel(self, callback_id: str, chat_id: str, message_id: int | None) -> None:
        self._sessions.pop(chat_id, None)
        self._telegram.answer_callback_query(callback_id, "Отменено")
        reply_keyboard = scan_reply_keyboard() if self._is_scan_running() else main_reply_keyboard()
        self._telegram.send_message(chat_id, menu_text(), reply_markup=reply_keyboard)
