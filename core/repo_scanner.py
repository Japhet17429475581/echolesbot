"""Run TruffleHog for explicit GitHub repositories and persist safe reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Literal

from core.finding_filter import FindingFilter
from core.repo_list import GitHubRepo
from core.storage import write_json_atomic
from utils.secrets import mask_secret


class ScanMode(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


_COMMON_FLAGS = (
    "--exclude-detectors=Lob",
    "--json",
)
_MODE_FLAGS = {
    ScanMode.VERIFIED: ("--results=verified",),
    ScanMode.UNVERIFIED: (
        "--no-verification",
        "--results=verified,unverified,unknown",
    ),
}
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
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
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

ScanStatus = Literal["ok", "timeout", "error", "cancelled"]
ScanRunner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class RepoScanResult:
    repository: GitHubRepo
    status: ScanStatus
    findings: tuple[dict[str, Any], ...] = field(repr=False, compare=False)
    result_path: Path
    error: str | None = None


def _coerce_mode(mode: ScanMode | str) -> ScanMode:
    return mode if isinstance(mode, ScanMode) else ScanMode(mode)


def build_trufflehog_command(
    repo_url: str,
    trufflehog_bin: str = "trufflehog",
    mode: ScanMode | str = ScanMode.VERIFIED,
    clone_path: str | None = None,
    concurrency: int | None = None,
) -> list[str]:
    normalized_mode = _coerce_mode(mode)
    command = [
        trufflehog_bin,
        "github",
        "--repo",
        repo_url,
        *_MODE_FLAGS[normalized_mode],
        *_COMMON_FLAGS,
    ]
    if clone_path:
        command.extend(["--clone-path", clone_path])
    if concurrency is not None:
        command.extend(["--concurrency", str(concurrency)])
    return command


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

    return _clean_text(file_path, 500), _clean_text(commit, 100), line


def _raw_secret(item: dict[str, Any]) -> str:
    for key in ("Raw", "RawV2", "Secret"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def parse_findings(
    stdout: str,
    mode: ScanMode | str = ScanMode.VERIFIED,
    finding_filter: FindingFilter | None = None,
) -> list[dict[str, Any]]:
    """Parse TruffleHog NDJSON for the selected mode.

    Internal findings retain the full secret for Telegram alerts. The report
    writer removes it and stores only the masked value.
    """
    normalized_mode = _coerce_mode(mode)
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
        if not isinstance(item, dict):
            continue

        verified = item.get("Verified")
        if normalized_mode is ScanMode.VERIFIED and verified is not True:
            continue

        detector_source = item.get("DetectorName")
        if not isinstance(detector_source, str) or not detector_source.strip():
            detector_source = item.get("DetectorType")
        detector = _clean_text(detector_source, 100, fallback="Unknown")
        if detector.casefold() == "lob":
            continue

        file_path, commit, line_number = _extract_location(item)
        secret = _raw_secret(item)
        verification = "verified" if verified is True else "unverified" if verified is False else "unknown"

        finding: dict[str, Any] = {
            "detector": detector,
            "file": file_path,
            "line": line_number,
            "commit": commit,
            "secret": secret,
            "masked_secret": mask_secret(secret),
            "verification": verification,
        }
        if finding_filter is not None and finding_filter.should_skip(finding):
            continue
        dedupe_key = (
            finding["detector"],
            finding["file"],
            finding["line"],
            finding["commit"],
            finding["secret"],
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        findings.append(finding)

    return findings


def parse_verified_findings(stdout: str) -> list[dict[str, Any]]:
    return parse_findings(stdout, ScanMode.VERIFIED)


def _report_finding(finding: dict[str, Any]) -> dict[str, Any]:
    return {
        "detector": finding["detector"],
        "file": finding["file"],
        "line": finding["line"],
        "commit": finding["commit"],
        "masked_secret": finding["masked_secret"],
        "verification": finding["verification"],
    }


def result_path_for(output_dir: str | os.PathLike[str], repo: GitHubRepo) -> Path:
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{repo.owner}__{repo.name}")
    return Path(output_dir) / f"{safe_name}.json"


def _terminate_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    if process.stdout is not None:
        try:
            process.stdout.close()
        except OSError:
            pass


def _run_subprocess(
    command: list[str],
    env: dict[str, str],
    timeout: int,
    cancel_event: threading.Event | None,
) -> tuple[ScanStatus, str | None, str]:
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True

    try:
        process = subprocess.Popen(command, **popen_kwargs)
    except FileNotFoundError:
        return "error", "trufflehog not found in PATH", ""
    except OSError:
        return "error", "failed to start trufflehog", ""

    deadline = time.monotonic() + timeout
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_process(process)
                return "cancelled", "scan cancelled", ""

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_process(process)
                return "timeout", f"scan exceeded {timeout} seconds", ""

            try:
                stdout, _ = process.communicate(timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    except Exception:
        _terminate_process(process)
        return "error", "unexpected error while running trufflehog", ""

    if process.returncode != 0:
        return "error", f"trufflehog exited with code {int(process.returncode)}", ""
    return "ok", None, stdout or ""


def scan_repository(
    repo: GitHubRepo,
    output_dir: str | os.PathLike[str],
    github_token: str,
    timeout: int = 1800,
    trufflehog_bin: str = "trufflehog",
    mode: ScanMode | str = ScanMode.VERIFIED,
    finding_filter: FindingFilter | None = None,
    trufflehog_concurrency: int | None = None,
    cancel_event: threading.Event | None = None,
    runner: ScanRunner | None = None,
) -> RepoScanResult:
    """Run TruffleHog for one repository, persist a sanitized report, and return it."""
    normalized_mode = _coerce_mode(mode)
    result_path = result_path_for(output_dir, repo)
    result_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    clone_root = tempfile.mkdtemp(prefix="githawk_clone_") if runner is None else None
    command = build_trufflehog_command(
        repo.url,
        trufflehog_bin,
        normalized_mode,
        clone_root,
        trufflehog_concurrency,
    )
    env = _child_environment(github_token)
    status: ScanStatus = "ok"
    error: str | None = None
    stdout = ""

    try:
        if cancel_event is not None and cancel_event.is_set():
            status, error = "cancelled", "scan cancelled"
        elif runner is None:
            status, error, stdout = _run_subprocess(command, env, timeout, cancel_event)
        else:
            try:
                completed = runner(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    check=False,
                    env=env,
                )
            except FileNotFoundError:
                status, error = "error", "trufflehog not found in PATH"
            except subprocess.TimeoutExpired:
                status, error = "timeout", f"scan exceeded {timeout} seconds"
            except OSError:
                status, error = "error", "failed to start trufflehog"
            except Exception:
                status, error = "error", "unexpected error while running trufflehog"
            else:
                if cancel_event is not None and cancel_event.is_set():
                    status, error = "cancelled", "scan cancelled"
                elif completed.returncode != 0:
                    status = "error"
                    error = f"trufflehog exited with code {int(completed.returncode)}"
                else:
                    stdout = completed.stdout or ""
    finally:
        if clone_root is not None:
            shutil.rmtree(clone_root, ignore_errors=True)

    active_filter = finding_filter if finding_filter is not None else FindingFilter.defaults()
    findings = (
        parse_findings(stdout, normalized_mode, active_filter)
        if status == "ok"
        else []
    )
    payload = {
        "repository": repo.url,
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "mode": normalized_mode.value,
        "status": status,
        "finding_count": len(findings),
        "verified_count": sum(1 for finding in findings if finding["verification"] == "verified"),
        "error": error,
        "findings": [_report_finding(finding) for finding in findings],
    }
    write_json_atomic(result_path, payload)

    return RepoScanResult(
        repository=repo,
        status=status,
        findings=tuple(findings),
        result_path=result_path,
        error=error,
    )
