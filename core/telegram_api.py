"""Minimal Telegram Bot API client for long polling and inline interactions."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Protocol

import requests


LOGGER = logging.getLogger(__name__)
POLL_TIMEOUT_SECONDS = 25
TELEGRAM_MESSAGE_LIMIT = 3900


class TelegramTransport(Protocol):
    def send_message(
        self,
        chat_id: str | int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool: ...

    def edit_message_text(
        self,
        chat_id: str | int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool: ...

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool: ...

    def send_document(
        self,
        chat_id: str | int,
        filename: str,
        content: bytes,
        caption: str | None = None,
    ) -> bool: ...


class TelegramPollingTransport(TelegramTransport, Protocol):
    def get_updates(self, offset: int | None) -> list[dict[str, Any]] | None: ...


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


class TelegramClient:
    """Bot API client that never logs request URLs containing the bot token."""

    def __init__(self, token: str) -> None:
        self._base_url = f"https://api.telegram.org/bot{token}"

    def __repr__(self) -> str:
        return "TelegramClient(token=<redacted>)"

    def _post(self, method: str, data: dict[str, Any], timeout: int) -> Any | None:
        try:
            response = requests.post(f"{self._base_url}/{method}", data=data, timeout=timeout)
        except requests.RequestException as exc:
            LOGGER.warning("Telegram API %s request failed (%s)", method, type(exc).__name__)
            return None

        try:
            payload = response.json()
        except ValueError:
            LOGGER.warning("Telegram API %s returned non-JSON response (HTTP %s)", method, response.status_code)
            return None

        if response.status_code != 200 or not isinstance(payload, dict) or payload.get("ok") is not True:
            error_code = payload.get("error_code") if isinstance(payload, dict) else None
            description = payload.get("description") if isinstance(payload, dict) else None
            if error_code == 400 and isinstance(description, str) and description.startswith(
                "Bad Request: message is not modified"
            ):
                return True
            LOGGER.warning(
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
            payload: dict[str, Any] = {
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

    def send_document(
        self,
        chat_id: str | int,
        filename: str,
        content: bytes,
        caption: str | None = None,
    ) -> bool:
        data: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:1024]

        for attempt in range(3):
            files = {"document": (filename, content, "application/json")}
            try:
                response = requests.post(
                    f"{self._base_url}/sendDocument",
                    data=data,
                    files=files,
                    timeout=60,
                )
            except requests.RequestException as exc:
                LOGGER.warning("Telegram API sendDocument request failed (%s)", type(exc).__name__)
                response = None

            if response is not None:
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                if (
                    response.status_code == 200
                    and isinstance(payload, dict)
                    and payload.get("ok") is True
                ):
                    return True
                error_code = payload.get("error_code") if isinstance(payload, dict) else None
                LOGGER.warning(
                    "Telegram API sendDocument failed (HTTP %s, error_code=%s)",
                    response.status_code,
                    error_code,
                )

            if attempt < 2:
                time.sleep(attempt + 1)
        return False
