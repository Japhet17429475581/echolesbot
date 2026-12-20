"""Parsing and persistence for repos.txt."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit


MAX_REPOS_FILE_BYTES = 256 * 1024
_REPO_PART_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_ALLOWED_HOSTS = {"github.com", "www.github.com"}


class RepoListReadError(ValueError):
    """Raised when repos.txt cannot be read or decoded safely."""


@dataclass(frozen=True)
class GitHubRepo:
    owner: str
    name: str
    url: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class RepoListError:
    line: int
    message: str


@dataclass(frozen=True)
class RepoListResult:
    repos: tuple[GitHubRepo, ...]
    errors: tuple[RepoListError, ...]


def parse_github_repo(value: str) -> GitHubRepo:
    """Validate and normalize an HTTPS GitHub repository URL."""
    raw = value.strip()
    if not raw:
        raise ValueError("пустая ссылка")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("ссылка содержит управляющие символы")

    try:
        parts = urlsplit(raw)
        hostname = parts.hostname
        port = parts.port
        username = parts.username
        password = parts.password
    except ValueError:
        raise ValueError("некорректный URL GitHub") from None

    if parts.scheme.lower() != "https":
        raise ValueError("нужен HTTPS-адрес GitHub")
    if hostname is None or hostname.lower() not in _ALLOWED_HOSTS:
        raise ValueError("ожидается адрес на github.com")
    if port is not None or username is not None or password is not None:
        raise ValueError("логин, пароль и порт в URL запрещены")
    if parts.query or parts.fragment:
        raise ValueError("query и fragment в URL запрещены")

    path = parts.path.strip("/")
    segments = path.split("/") if path else []
    if len(segments) != 2:
        raise ValueError("ожидается https://github.com/владелец/репозиторий")

    owner, name = segments
    if name.lower().endswith(".git"):
        name = name[:-4]
    if not owner or not name:
        raise ValueError("не указан владелец или репозиторий")
    if owner in {".", ".."} or name in {".", ".."}:
        raise ValueError("некорректное имя владельца или репозитория")
    if not _REPO_PART_RE.fullmatch(owner) or not _REPO_PART_RE.fullmatch(name):
        raise ValueError("некорректное имя владельца или репозитория")
    if len(owner) > 39 or len(name) > 100:
        raise ValueError("слишком длинное имя владельца или репозитория")

    return GitHubRepo(
        owner=owner,
        name=name,
        url=f"https://github.com/{owner}/{name}",
    )


def parse_repo_lines(text: str) -> RepoListResult:
    """Parse one repository URL per line, ignoring blanks and # comments."""
    repos: list[GitHubRepo] = []
    errors: list[RepoListError] = []
    seen: set[str] = set()

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            repo = parse_github_repo(line)
        except ValueError as exc:
            errors.append(RepoListError(line=line_number, message=str(exc)))
            continue

        key = repo.full_name.lower()
        if key in seen:
            continue
        seen.add(key)
        repos.append(repo)

    return RepoListResult(repos=tuple(repos), errors=tuple(errors))


def load_repo_list(path: str | os.PathLike[str]) -> RepoListResult:
    repo_file = Path(path)
    try:
        data = repo_file.read_bytes()
    except OSError:
        raise RepoListReadError("не удалось прочитать файл списка") from None

    if len(data) > MAX_REPOS_FILE_BYTES:
        raise RepoListReadError("файл списка слишком большой (максимум 256 КБ)")

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RepoListReadError("файл списка должен быть в кодировке UTF-8") from None

    return parse_repo_lines(text)


def save_repo_list(path: str | os.PathLike[str], repos: list[GitHubRepo] | tuple[GitHubRepo, ...]) -> None:
    """Atomically save normalized URLs with owner-only permissions where supported."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = "\n".join(repo.url for repo in repos)
    if payload:
        payload += "\n"

    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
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
