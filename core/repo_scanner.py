"""Run TruffleHog for explicit GitHub repositories and store sanitized results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Callable, Sequence

from core.repo_list import GitHubRepo
from utils.secrets import mask_secret


TRUFFLEHOG_REQUIRED_FLAGS = (
    "--results=verified",
    "--exclude-detectors=Lob",
    "--json",
)

_CHILD_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "PATHEXT",
)


@dataclass(frozen=True)
class RepoScanResult:
    repository: GitHubRepo
    status: str
    findings: tuple[dict[str, Any], ...]
    result_path: Path
    error: str | None = None


def build_trufflehog_command(repo_url: str, trufflehog_bin: str = "trufflehog") -> list[str]:
    return [
        trufflehog_bin,
        "github",
        "--repo",
        repo_url,
        *TRUFFLEHOG_REQUIRED_FLAGS,
    ]


def _child_environment(github_token: str) -> dict[str, str]:
    env = {key: os.environ[key] for key in _CHILD_ENV_ALLOWLIST if key in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    if github_token:
        env["GITHUB_TOKEN"] = github_token
    return env


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _clean_text(value: object, limit: int, fallback: str = "<unknown>") -> str:
    if value is None:
        return fallback
    text = str(value)
    text = "".join(char if char.isprintable() else " " for char in text)
    text = " ".join(text.split())
    if not text:
        return fallback
    return text[:limit]


def _first_text(*values: object) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _line_number(*values: object) -> int | None:
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value > 0:
            return value
        if isinstance(value, str) and value.isdigit() and int(value) > 0:
            return int(value)
    return None


def _extract_location(item: dict[str, Any]) -> tuple[str, str, int | None]:
    source_metadata = _as_dict(item.get("SourceMetadata"))
    data = _as_dict(source_metadata.get("Data"))
    git = _as_dict(data.get("Git"))
    github = _as_dict(data.get("Github"))
    filesystem = _as_dict(data.get("Filesystem"))

    file_path = _first_text(
        git.get("file"),
        github.get("file"),
        filesystem.get("file"),
        item.get("File"),
        item.get("file"),
    )
    commit = _first_text(
        git.get("commit"),
        github.get("commit"),
        item.get("Commit"),
    )
    line = _line_number(
        git.get("line"),
        github.get("line"),
        filesystem.get("line"),
        item.get("StartLine"),
        item.get("line"),
    )

    return (
        _clean_text(file_path, 500),
        _clean_text(commit, 100),
        line,
    )


def parse_verified_findings(stdout: str) -> list[dict[str, Any]]:
    """Parse NDJSON stdout and keep only verified, sanitized metadata."""
    findings: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict) or item.get("Verified") is not True:
            continue

        detector_name = _first_text(
            item.get("DetectorName"),
            str(item["DetectorType"]) if "DetectorType" in item else None,
        )
        detector = _clean_text(detector_name, 100, fallback="Unknown")
        if detector.casefold() == "lob":
            continue

        file_path, commit, line_number = _extract_location(item)
        raw_value = item.get("Raw")
        if raw_value is None:
            raw_value = item.get("RawV2")
        if raw_value is None:
            raw_value = item.get("Secret")
        masked_secret = mask_secret(raw_value)

        finding: dict[str, Any] = {
            "detector": detector,
            "file": file_path,
            "line": line_number,
            "commit": commit,
            "masked_secret": masked_secret,
        }
        dedupe_key = (
            finding["detector"],
            finding["file"],
            finding["line"],
            finding["commit"],
            finding["masked_secret"],
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        findings.append(finding)

    return findings


def result_path_for(output_dir: str | os.PathLike[str], repo: GitHubRepo) -> Path:
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{repo.owner}__{repo.name}")
    return Path(output_dir) / f"{safe_name}.json"


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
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


def scan_repository(
    repo: GitHubRepo,
    output_dir: str | os.PathLike[str],
    github_token: str,
    timeout: int = 1800,
    trufflehog_bin: str = "trufflehog",
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> RepoScanResult:
    """Run TruffleHog for one repository, persist a sanitized report, and return it."""
    result_path = result_path_for(output_dir, repo)
    command: Sequence[str] = build_trufflehog_command(repo.url, trufflehog_bin)
    status = "ok"
    error: str | None = None
    findings: list[dict[str, Any]] = []

    try:
        completed = runner(
            list(command),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=_child_environment(github_token),
        )
    except FileNotFoundError:
        status = "error"
        error = "trufflehog not found in PATH"
    except subprocess.TimeoutExpired:
        status = "timeout"
        error = f"scan exceeded {timeout} seconds"
    except OSError:
        status = "error"
        error = "failed to start trufflehog"
    except Exception:
        status = "error"
        error = "unexpected error while running trufflehog"
    else:
        if completed.returncode != 0:
            status = "error"
            error = f"trufflehog exited with code {int(completed.returncode)}"
        else:
            findings = parse_verified_findings(completed.stdout or "")

    payload = {
        "repository": repo.url,
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "status": status,
        "verified_count": len(findings),
        "error": error,
        "findings": findings,
    }
    _write_json_atomic(result_path, payload)

    return RepoScanResult(
        repository=repo,
        status=status,
        findings=tuple(findings),
        result_path=result_path,
        error=error,
    )
