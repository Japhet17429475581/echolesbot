#!/usr/bin/env python3
"""Prepare persistent data directories and drop privileges before starting the bot."""

from __future__ import annotations

import os
from pathlib import Path
import sys


APP_DIR = Path(__file__).resolve().parent
APP_UID = 10001
APP_GID = 10001


def _env_path(name: str, default: Path) -> Path:
    raw_value = (os.getenv(name) or "").strip()
    path = Path(raw_value).expanduser() if raw_value else default
    if not path.is_absolute():
        path = APP_DIR / path
    return path.resolve()


def resolve_runtime_paths() -> tuple[Path, Path, Path]:
    data_dir = _env_path("DATA_DIR", Path("/app/data"))
    results_dir = _env_path("RESULTS_DIR", data_dir / "results")
    state_dir = _env_path("STATE_DIR", data_dir / "state")
    return data_dir, results_dir, state_dir


def prepare_directories(results_dir: Path, state_dir: Path) -> None:
    results_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)


def _chown_tree(root: Path, uid: int, gid: int) -> None:
    os.chown(root, uid, gid, follow_symlinks=False)
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in [*dirs, *files]:
            path = os.path.join(current, name)
            try:
                os.chown(path, uid, gid, follow_symlinks=False)
            except FileNotFoundError:
                continue


def prepare_as_root(data_dir: Path, results_dir: Path, state_dir: Path) -> None:
    # Bothost may replace /app/data with a root-owned persistent volume at runtime.
    try:
        os.chmod(data_dir, 0o777)
    except OSError:
        pass
    for directory in (results_dir, state_dir):
        _chown_tree(directory, APP_UID, APP_GID)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass


def drop_privileges(uid: int = APP_UID, gid: int = APP_GID) -> None:
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def main(argv: list[str] | None = None) -> None:
    data_dir, results_dir, state_dir = resolve_runtime_paths()
    prepare_directories(results_dir, state_dir)
    if is_root():
        prepare_as_root(data_dir, results_dir, state_dir)
        drop_privileges()

    command = list(sys.argv[1:] if argv is None else argv)
    if not command:
        command = [sys.executable, str(APP_DIR / "bot.py")]
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
