"""Application configuration loaded exclusively from host environment variables."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil

from core.finding_filter import FindingFilter, FindingFilterConfigError


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SCAN_TIMEOUT = 1800
MIN_SCAN_TIMEOUT = 30
TELEGRAM_TOKEN_ENV_NAMES = (
    "TELEGRAM_BOT_TOKEN",
    "BOT_TOKEN",
    "TELEGRAM_TOKEN",
    "API_TOKEN",
)


class ConfigError(ValueError):
    """Raised when required host environment variables are missing or invalid."""


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    github_token: str
    results_dir: Path
    state_dir: Path
    scan_timeout: int
    trufflehog_bin: str
    finding_filter: FindingFilter = field(default_factory=FindingFilter.defaults)


def _first_env(names: tuple[str, ...]) -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def _resolve_path(env_name: str, default: Path, base_dir: Path) -> Path:
    raw_value = (os.getenv(env_name) or "").strip()
    path = Path(raw_value).expanduser() if raw_value else default
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _default_data_paths(base_dir: Path) -> tuple[Path, Path]:
    data_dir_value = (os.getenv("DATA_DIR") or "").strip()
    if not data_dir_value:
        return base_dir / "results", base_dir / "state"

    data_dir = Path(data_dir_value).expanduser()
    if not data_dir.is_absolute():
        data_dir = base_dir / data_dir
    data_dir = data_dir.resolve()
    return data_dir / "results", data_dir / "state"


def load_config(base_dir: Path = BASE_DIR) -> Config:
    telegram_token = _first_env(TELEGRAM_TOKEN_ENV_NAMES)
    if not telegram_token:
        raise ConfigError("TELEGRAM_BOT_TOKEN (BOT_TOKEN) не задан в окружении")

    # Optional: public repositories work without a token; private ones need it.
    github_token = (os.getenv("GITHUB_TOKEN") or "").strip()

    raw_timeout = (os.getenv("SCAN_TIMEOUT_SECONDS") or str(DEFAULT_SCAN_TIMEOUT)).strip()
    try:
        scan_timeout = int(raw_timeout)
    except ValueError:
        raise ConfigError("SCAN_TIMEOUT_SECONDS должен быть целым числом") from None
    if scan_timeout < MIN_SCAN_TIMEOUT:
        raise ConfigError(f"SCAN_TIMEOUT_SECONDS должен быть не меньше {MIN_SCAN_TIMEOUT}")

    trufflehog_bin = (os.getenv("TRUFFLEHOG_BIN") or "trufflehog").strip()
    if not shutil.which(trufflehog_bin):
        raise ConfigError("TruffleHog не найден в PATH (или проверьте TRUFFLEHOG_BIN)")

    try:
        finding_filter = FindingFilter.from_env()
    except FindingFilterConfigError as exc:
        raise ConfigError(str(exc)) from None

    results_default, state_default = _default_data_paths(base_dir)
    return Config(
        telegram_bot_token=telegram_token,
        github_token=github_token,
        results_dir=_resolve_path("RESULTS_DIR", results_default, base_dir),
        state_dir=_resolve_path("STATE_DIR", state_default, base_dir),
        scan_timeout=scan_timeout,
        trufflehog_bin=trufflehog_bin,
        finding_filter=finding_filter,
    )
