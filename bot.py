#!/usr/bin/env python3
"""Lightweight Telegram long-polling bot for verified TruffleHog findings."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import Any

import requests

from core.repo_list import (
    GitHubRepo,
    RepoListError,
    parse_repo_lines,
)
from core.repo_scanner import RepoScanResult, scan_repository


BASE_DIR = Path(__file__).resolve().parent
POLL_TIMEOUT_SECONDS = 25
TELEGRAM_MESSAGE_LIMIT = 3900
_CHAT_ID_RE = re.compile(r"^-?\d+$")


class ConfigError(ValueError):
    """Raised when required host environment variables are missing or invalid."""


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    allowed_chat_ids: frozenset[str]
    github_token: str
    results_dir: Path
    state_dir: Path
    scan_timeout: int
    trufflehog_bin: str


@dataclass(frozen=True)
class ScanProgress:
    running: bool = False
    total: int = 0
    completed: int = 0
    findings: int = 0
    errors: int = 0
    current_repo: str = ""
    started_at: float | None = None


def _resolve_path(env_name: str, default: Path) -> Path:
    raw_value = (os.getenv(env_name) or "").strip()
    path = Path(raw_value).expanduser() if raw_value else default
    if not path.is_absolute():
        path = BASE_DIR / path
    return path.resolve()


def load_config() -> Config:
    telegram_token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
    if not telegram_token:
        raise ConfigError("TELEGRAM_BOT_TOKEN не задан в окружении")

    raw_chat_ids = (
        os.getenv("TELEGRAM_CHAT_ID")
        or os.getenv("TELEGRAM_ALLOWED_CHAT_IDS")
        or ""
    ).strip()
    chat_ids = [item.strip() for item in raw_chat_ids.split(",") if item.strip()]
    if not chat_ids:
        raise ConfigError("TELEGRAM_CHAT_ID не задан в окружении")
    if any(not _CHAT_ID_RE.fullmatch(chat_id) for chat_id in chat_ids):
        raise ConfigError("TELEGRAM_CHAT_ID должен быть числовым ID чата")

    github_token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if not github_token:
        raise ConfigError("GITHUB_TOKEN не задан в окружении")

    raw_timeout = (os.getenv("SCAN_TIMEOUT_SECONDS") or "1800").strip()
    try:
        scan_timeout = int(raw_timeout)
    except ValueError:
        raise ConfigError("SCAN_TIMEOUT_SECONDS должен быть целым числом") from None
    if scan_timeout < 30:
        raise ConfigError("SCAN_TIMEOUT_SECONDS должен быть не меньше 30")

    trufflehog_bin = (os.getenv("TRUFFLEHOG_BIN") or "trufflehog").strip()
    if not shutil.which(trufflehog_bin):
        raise ConfigError("TruffleHog не найден в PATH (или проверьте TRUFFLEHOG_BIN)")

    return Config(
        telegram_bot_token=telegram_token,
        allowed_chat_ids=frozenset(chat_ids),
        github_token=github_token,
        results_dir=_resolve_path("RESULTS_DIR", BASE_DIR / "results"),
        state_dir=_resolve_path("STATE_DIR", BASE_DIR / "state"),
        scan_timeout=scan_timeout,
        trufflehog_bin=trufflehog_bin,
    )


def split_message(text: str, limit: int = TELEGRAM_MESSAGE_LIMIT) -> list[str]:
    """Split a plain-text Telegram message into safe chunks."""
    if limit < 1:
        raise ValueError("limit must be positive")
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = line if not current else f"{current}\n{line}"
        if len(candidate) <= limit:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        while len(line) > limit:
            chunks.append(line[:limit])
            line = line[limit:]
        current = line

    if current or not chunks:
        chunks.append(current)
    return chunks


def _safe_field(value: object, limit: int) -> str:
    text = "" if value is None else str(value)
    text = "".join(char if char.isprintable() else " " for char in text)
    text = " ".join(text.split())
    return text[:limit] or "<unknown>"


def format_repo_alert(repo: GitHubRepo, findings: tuple[dict[str, Any], ...]) -> str:
    lines = [f"Verified-находки: {repo.url} ({len(findings)})"]
    for index, finding in enumerate(findings, start=1):
        file_name = _safe_field(finding.get("file"), 500)
        line_number = finding.get("line")
        location = f"{file_name}:{line_number}" if isinstance(line_number, int) else file_name
        detector = _safe_field(finding.get("detector"), 100)
        commit = _safe_field(finding.get("commit"), 100)
        masked_secret = _safe_field(finding.get("masked_secret"), 32)
        lines.extend(
            [
                "",
                f"{index}. Детектор: {detector}",
                f"   Файл: {location}",
                f"   Коммит: {commit}",
                f"   Ключ: {masked_secret}",
            ]
        )
    return "\n".join(lines)


def format_parse_errors(errors: tuple[RepoListError, ...], limit: int = 10) -> str:
    if not errors:
        return ""
    lines = [f"Пропущено некорректных строк: {len(errors)}"]
    for error in errors[:limit]:
        lines.append(f"- строка {error.line}: {_safe_field(error.message, 160)}")
    if len(errors) > limit:
        lines.append(f"- и ещё {len(errors) - limit}")
    return "\n".join(lines)


def format_scan_summary(
    total: int,
    completed: int,
    findings: int,
    errors: list[str],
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
            lines.append(f"- {_safe_field(item, 300)}")
        if len(errors) > 15:
            lines.append(f"- и ещё {len(errors) - 15}")
    return "\n".join(lines)


def main_menu_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": "📝 Ввести ссылки", "callback_data": "enter_links"}],
            [
                {"text": "📊 Статус", "callback_data": "status"},
                {"text": "🔁 Повторить", "callback_data": "rerun"},
            ],
            [{"text": "❓ Помощь", "callback_data": "help"}],
        ]
    }


def input_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": "✖️ Отмена", "callback_data": "menu"}],
        ]
    }


def back_to_menu_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": "🏠 Меню", "callback_data": "menu"}],
        ]
    }


def scan_started_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "📊 Статус", "callback_data": "status"},
                {"text": "❓ Помощь", "callback_data": "help"},
            ],
        ]
    }


def scan_finished_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "🔁 Повторить", "callback_data": "rerun"},
                {"text": "📝 Новый список", "callback_data": "enter_links"},
            ],
            [
                {"text": "📊 Статус", "callback_data": "status"},
                {"text": "🏠 Меню", "callback_data": "menu"},
            ],
        ]
    }


def status_keyboard(running: bool) -> dict[str, Any]:
    if running:
        return {
            "inline_keyboard": [
                [
                    {"text": "🔄 Обновить", "callback_data": "status"},
                    {"text": "🏠 Меню", "callback_data": "menu"},
                ],
            ]
        }
    return {
        "inline_keyboard": [
            [{"text": "📝 Ввести ссылки", "callback_data": "enter_links"}],
            [
                {"text": "🔄 Обновить", "callback_data": "status"},
                {"text": "🔁 Повторить", "callback_data": "rerun"},
            ],
            [{"text": "🏠 Меню", "callback_data": "menu"}],
        ]
    }


class TelegramClient:
    """Minimal Bot API client. Exceptions are logged without request URLs or tokens."""

    def __init__(self, token: str) -> None:
        self._base_url = f"https://api.telegram.org/bot{token}"

    def _post(self, method: str, data: dict[str, Any], timeout: int) -> Any | None:
        try:
            response = requests.post(f"{self._base_url}/{method}", data=data, timeout=timeout)
        except requests.RequestException as exc:
            logging.warning("Telegram API %s request failed (%s)", method, type(exc).__name__)
            return None

        try:
            payload = response.json()
        except ValueError:
            logging.warning("Telegram API %s returned non-JSON response (HTTP %s)", method, response.status_code)
            return None

        if response.status_code != 200 or not isinstance(payload, dict) or payload.get("ok") is not True:
            error_code = payload.get("error_code") if isinstance(payload, dict) else None
            description = payload.get("description") if isinstance(payload, dict) else None
            if error_code == 400 and isinstance(description, str) and description.startswith(
                "Bad Request: message is not modified"
            ):
                return True
            logging.warning(
                "Telegram API %s failed (HTTP %s, error_code=%s)",
                method,
                response.status_code,
                error_code,
            )
            return None
        return payload.get("result")

    def get_updates(self, offset: int | None) -> list[dict[str, Any]] | None:
        data: dict[str, Any] = {
            "timeout": POLL_TIMEOUT_SECONDS,
            "allowed_updates": json.dumps(["message", "callback_query"]),
        }
        if offset is not None:
            data["offset"] = offset
        result = self._post("getUpdates", data, timeout=POLL_TIMEOUT_SECONDS + 15)
        return result if isinstance(result, list) else None

    def _post_with_retries(
        self,
        method: str,
        payload: dict[str, Any],
        timeout: int,
        attempts: int = 3,
    ) -> bool:
        for attempt in range(attempts):
            if self._post(method, payload, timeout=timeout) is not None:
                return True
            if attempt < attempts - 1:
                time.sleep(attempt + 1)
        return False

    def send_message(
        self,
        chat_id: str | int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        chunks = split_message(text)
        for index, chunk in enumerate(chunks):
            payload = {
                "chat_id": chat_id,
                "text": chunk,
                "disable_web_page_preview": "true",
            }
            if reply_markup is not None and index == len(chunks) - 1:
                payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
            if not self._post_with_retries("sendMessage", payload, timeout=20):
                return False
        return True

    def edit_message_text(
        self,
        chat_id: str | int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        if len(text) > TELEGRAM_MESSAGE_LIMIT:
            return self.send_message(chat_id, text, reply_markup=reply_markup)

        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "disable_web_page_preview": "true",
        }
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        return self._post_with_retries("editMessageText", payload, timeout=20)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:200]
        return self._post_with_retries("answerCallbackQuery", payload, timeout=10, attempts=2)


class ScanManager:
    def __init__(self, config: Config, telegram: TelegramClient) -> None:
        self._config = config
        self._telegram = telegram
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._progress = ScanProgress()

    def start(self, repos: list[GitHubRepo], chat_id: str) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._progress = ScanProgress(
                running=True,
                total=len(repos),
                started_at=time.monotonic(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(tuple(repos), chat_id),
                name="githawk-scanner",
                daemon=True,
            )
            self._thread.start()
            return True

    def progress(self) -> ScanProgress:
        with self._lock:
            return self._progress

    def _update_progress(self, **changes: Any) -> None:
        with self._lock:
            self._progress = replace(self._progress, **changes)

    def _run(self, repos: tuple[GitHubRepo, ...], chat_id: str) -> None:
        started = time.monotonic()
        errors: list[str] = []
        completed = 0
        findings_count = 0

        try:
            for index, repo in enumerate(repos, start=1):
                self._update_progress(current_repo=repo.full_name)
                logging.info("Scanning %s (%d/%d)", repo.full_name, index, len(repos))
                try:
                    result: RepoScanResult = scan_repository(
                        repo=repo,
                        output_dir=self._config.results_dir,
                        github_token=self._config.github_token,
                        timeout=self._config.scan_timeout,
                        trufflehog_bin=self._config.trufflehog_bin,
                    )
                except Exception as exc:
                    logging.error("Repository scan failed for %s (%s)", repo.full_name, type(exc).__name__)
                    errors.append(f"{repo.full_name}: внутренняя ошибка сканирования")
                    completed += 1
                    self._update_progress(completed=completed, errors=len(errors))
                    continue

                if result.findings:
                    self._telegram.send_message(chat_id, format_repo_alert(repo, result.findings))

                findings_count += len(result.findings)
                completed += 1
                if result.status != "ok":
                    errors.append(f"{repo.full_name}: {result.error or result.status}")

                self._update_progress(
                    completed=completed,
                    findings=findings_count,
                    errors=len(errors),
                )
        except Exception as exc:
            logging.error("Scan worker failed unexpectedly (%s)", type(exc).__name__)
            errors.append("сканер: непредвиденная ошибка")
        finally:
            elapsed = time.monotonic() - started
            self._update_progress(running=False, current_repo="")
            summary = format_scan_summary(
                total=len(repos),
                completed=completed,
                findings=findings_count,
                errors=errors,
                elapsed=elapsed,
            )
            self._telegram.send_message(chat_id, summary, reply_markup=scan_finished_keyboard())


def _offset_file(state_dir: Path) -> Path:
    return state_dir / "telegram_offset.json"


def load_last_update_id(state_dir: Path) -> int | None:
    try:
        payload = json.loads(_offset_file(state_dir).read_text(encoding="utf-8"))
        value = payload.get("last_update_id")
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    except (OSError, ValueError, AttributeError):
        return None


def save_last_update_id(state_dir: Path, update_id: int) -> None:
    target = _offset_file(state_dir)
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temp_name = tempfile.mkstemp(prefix=".offset.", suffix=".tmp", dir=str(target.parent))
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"last_update_id": update_id}, handle)
                handle.write("\n")
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                pass
            os.replace(temp_path, target)
        except Exception:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    except OSError as exc:
        logging.warning("Could not persist Telegram offset (%s)", type(exc).__name__)


class BotApp:
    def __init__(self, config: Config, telegram: TelegramClient, manager: ScanManager) -> None:
        self._config = config
        self._telegram = telegram
        self._manager = manager
        self._last_repos: dict[str, tuple[GitHubRepo, ...]] = {}

    def _menu_text(self) -> str:
        return (
            "🦅 GitHawk\n"
            "Проверка GitHub-репозиториев через TruffleHog.\n\n"
            "Выбери действие ниже или просто пришли ссылки одним сообщением — "
            "по одной ссылке на строку."
        )

    def _help_text(self) -> str:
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

    def _progress_text(self, chat_id: str) -> str:
        progress = self._manager.progress()
        if not progress.running:
            text = "📊 Сканирование сейчас не выполняется."
            last_repos = self._last_repos.get(chat_id)
            if last_repos:
                text += f"\nПоследний список: {len(last_repos)} реп."
            return text
        elapsed = 0.0
        if progress.started_at is not None:
            elapsed = time.monotonic() - progress.started_at
        return (
            "⏳ Сканирование выполняется.\n"
            f"Прогресс: {progress.completed}/{progress.total}\n"
            f"Текущий репозиторий: {_safe_field(progress.current_repo, 200)}\n"
            f"Verified-находок: {progress.findings}\n"
            f"Ошибок: {progress.errors}\n"
            f"Прошло: {elapsed:.1f} с"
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
        self._edit_or_send(
            chat_id,
            message_id,
            (
                "📝 Пришли ссылки одним сообщением, по одной ссылке на строку.\n\n"
                "Например:\n"
                "https://github.com/owner/repository"
            ),
            input_keyboard(),
        )

    def _start_manual_scan(self, chat_id: str, text: str) -> None:
        parsed = parse_repo_lines(text)
        errors_text = format_parse_errors(parsed.errors)
        if not parsed.repos:
            parts = ["Не нашёл валидных ссылок GitHub. Пришли по одной HTTPS-ссылке на строку."]
            if errors_text:
                parts.extend(["", errors_text])
            self._telegram.send_message(
                chat_id,
                "\n".join(parts),
                reply_markup=input_keyboard(),
            )
            return

        if errors_text:
            self._telegram.send_message(chat_id, errors_text)

        if self._manager.start(list(parsed.repos), chat_id):
            self._last_repos[chat_id] = tuple(parsed.repos)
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
        if chat_id not in self._config.allowed_chat_ids:
            return

        message_id_value = message.get("message_id")
        message_id = (
            message_id_value
            if isinstance(message_id_value, int) and not isinstance(message_id_value, bool)
            else None
        )
        data = callback.get("data")
        if not isinstance(data, str):
            self._telegram.answer_callback_query(callback_id, "Неизвестное действие")
            return

        if data == "enter_links":
            self._telegram.answer_callback_query(callback_id, "Жду список ссылок")
            self._prompt_for_links(chat_id, message_id)
            return

        if data == "status":
            progress = self._manager.progress()
            self._telegram.answer_callback_query(callback_id, "Статус обновлён")
            self._edit_or_send(
                chat_id,
                message_id,
                self._progress_text(chat_id),
                status_keyboard(progress.running),
            )
            return

        if data == "help":
            self._telegram.answer_callback_query(callback_id)
            self._edit_or_send(chat_id, message_id, self._help_text(), back_to_menu_keyboard())
            return

        if data == "menu":
            self._telegram.answer_callback_query(callback_id)
            self._edit_or_send(chat_id, message_id, self._menu_text(), main_menu_keyboard())
            return

        if data == "rerun":
            last_repos = self._last_repos.get(chat_id)
            if not last_repos:
                self._telegram.answer_callback_query(callback_id, "Сначала пришли список ссылок")
                return
            if self._manager.start(list(last_repos), chat_id):
                self._telegram.answer_callback_query(callback_id, "Повторяю скан")
                self._edit_or_send(
                    chat_id,
                    message_id,
                    f"🔁 Повторно запускаю скан: {len(last_repos)} реп.",
                    scan_started_keyboard(),
                )
            else:
                self._telegram.answer_callback_query(callback_id, "Скан уже выполняется")
                self._edit_or_send(
                    chat_id,
                    message_id,
                    self._progress_text(chat_id),
                    status_keyboard(True),
                )
            return

        self._telegram.answer_callback_query(callback_id, "Неизвестное действие")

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
        if chat_id not in self._config.allowed_chat_ids:
            return

        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return

        raw_text = text.strip()
        lines = raw_text.splitlines()
        first_parts = lines[0].strip().split(maxsplit=1)
        command_token = first_parts[0]
        command = command_token.split("@", 1)[0].lower()

        if command == "/start":
            self._telegram.send_message(chat_id, self._menu_text(), reply_markup=main_menu_keyboard())
            return
        if command == "/help":
            self._telegram.send_message(chat_id, self._help_text(), reply_markup=back_to_menu_keyboard())
            return
        if command == "/cancel":
            self._telegram.send_message(chat_id, self._menu_text(), reply_markup=main_menu_keyboard())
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


def run_polling(client: TelegramClient, app: BotApp, state_dir: Path) -> None:
    last_update_id = load_last_update_id(state_dir)
    next_offset = last_update_id + 1 if last_update_id is not None else None

    while True:
        updates = client.get_updates(next_offset)
        if updates is None:
            time.sleep(3)
            continue

        for update in updates:
            if not isinstance(update, dict):
                continue
            update_id = update.get("update_id")
            if not isinstance(update_id, int) or isinstance(update_id, bool):
                continue
            next_offset = update_id + 1
            try:
                app.handle_update(update)
            except Exception as exc:
                logging.error("Telegram update handling failed (%s)", type(exc).__name__)
            save_last_update_id(state_dir, update_id)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        config = load_config()
    except ConfigError as exc:
        logging.error("Configuration error: %s", exc)
        return 2

    telegram = TelegramClient(config.telegram_bot_token)
    manager = ScanManager(config, telegram)
    app = BotApp(config, telegram, manager)

    logging.info("GitHawk long-polling bot started")
    try:
        run_polling(telegram, app, config.state_dir)
    except KeyboardInterrupt:
        logging.info("GitHawk bot stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
