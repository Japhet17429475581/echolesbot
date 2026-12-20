#!/usr/bin/env python3
"""GitHawk Telegram bot entrypoint."""

from __future__ import annotations

import logging
from pathlib import Path
import time

from core.bot_app import BotApp
from core.config import ConfigError, load_config
from core.discovery_history import DiscoveryHistory
from core.github_discovery import GitHubDiscoveryClient
from core.scan_manager import ScanManager
from core.storage import load_last_update_id, save_last_update_id
from core.telegram_api import TelegramClient, TelegramPollingTransport


LOGGER = logging.getLogger(__name__)


def run_polling(client: TelegramPollingTransport, app: BotApp, state_dir: Path) -> None:
    last_update_id = load_last_update_id(state_dir)
    next_offset = last_update_id + 1 if last_update_id is not None else None
    retry_delay = 3

    while True:
        updates = client.get_updates(next_offset)
        if updates is None:
            LOGGER.warning("Telegram polling failed; retrying in %ds", retry_delay)
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 30)
            continue
        retry_delay = 3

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
                LOGGER.error("Telegram update handling failed (%s)", type(exc).__name__)
            save_last_update_id(state_dir, update_id)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        config = load_config()
    except ConfigError as exc:
        LOGGER.error("Configuration error: %s", exc)
        return 2

    telegram = TelegramClient(config.telegram_bot_token)
    manager = ScanManager(config, telegram)
    app = BotApp(
        telegram,
        manager,
        GitHubDiscoveryClient(config.github_token),
        DiscoveryHistory(config.state_dir / "discovery_seen.json"),
    )

    LOGGER.info("GitHawk long-polling bot started")
    try:
        run_polling(telegram, app, config.state_dir)
    except KeyboardInterrupt:
        LOGGER.info("GitHawk bot stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
