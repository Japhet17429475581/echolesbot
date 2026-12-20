"""Persistent deduplication history for discovered repositories."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
import logging
from pathlib import Path

from core.github_discovery import RepoSearchCandidate
from core.repo_list import GitHubRepo
from core.storage import read_json, write_json_atomic


LOGGER = logging.getLogger(__name__)
DEFAULT_MAX_HISTORY_ITEMS = 100_000
HistoryItem = RepoSearchCandidate | GitHubRepo | str


class DiscoveryHistory:
    def __init__(
        self,
        path: Path | None = None,
        max_items: int = DEFAULT_MAX_HISTORY_ITEMS,
    ) -> None:
        self._path = Path(path) if path is not None else None
        self._max_items = max_items
        self._items: OrderedDict[str, None] = OrderedDict()
        if self._path is not None:
            self._load()

    @staticmethod
    def _key(item: HistoryItem) -> str:
        if isinstance(item, str):
            return item.strip().casefold()
        if isinstance(item, RepoSearchCandidate):
            return item.repo.full_name.casefold()
        if isinstance(item, GitHubRepo):
            return item.full_name.casefold()
        raise TypeError(f"Unsupported history item: {type(item).__name__}")

    def _trim(self) -> None:
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)

    def _load(self) -> None:
        if self._path is None:
            return
        payload = read_json(self._path)
        if not isinstance(payload, dict) or not isinstance(payload.get("repos"), list):
            return
        for value in payload["repos"]:
            if isinstance(value, str) and value.strip():
                self._items[value.strip().casefold()] = None
        self._trim()

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            write_json_atomic(self._path, {"repos": list(self._items.keys())})
        except OSError as exc:
            LOGGER.warning("Could not persist discovery history (%s)", type(exc).__name__)

    def seen_keys(self) -> set[str]:
        return set(self._items)

    def remember(self, items: Iterable[HistoryItem]) -> None:
        changed = False
        for item in items:
            key = self._key(item)
            if not key:
                continue
            if key not in self._items:
                self._items[key] = None
                changed = True
        if len(self._items) > self._max_items:
            self._trim()
            changed = True
        if changed:
            self._save()
