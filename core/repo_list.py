"""Validation and parsing for manually submitted GitHub repository URLs."""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit


_REPO_PART_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_ALLOWED_HOSTS = {"github.com", "www.github.com"}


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
