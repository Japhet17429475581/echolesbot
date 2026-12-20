"""Small, atomic JSON persistence helpers for runtime state and reports."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any


LOGGER = logging.getLogger(__name__)


def write_json_atomic(path: Path, payload: Any) -> None:
    """Write JSON atomically with owner-only permissions where supported."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        os.replace(temp_path, path)
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def read_json(path: Path) -> Any | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _offset_path(state_dir: Path) -> Path:
    return Path(state_dir) / "telegram_offset.json"


def load_last_update_id(state_dir: Path) -> int | None:
    payload = read_json(_offset_path(state_dir))
    if not isinstance(payload, dict):
        return None
    value = payload.get("last_update_id")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def save_last_update_id(state_dir: Path, update_id: int) -> None:
    try:
        write_json_atomic(_offset_path(state_dir), {"last_update_id": update_id})
    except OSError as exc:
        LOGGER.warning("Could not persist Telegram offset (%s)", type(exc).__name__)
