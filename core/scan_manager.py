"""Background scan orchestration and thread-safe progress reporting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import json
import logging
import re
import threading
import time
from typing import Any

from core.config import Config
from core.reply_keyboard import finished_reply_keyboard
from core.repo_list import GitHubRepo
from core.repo_scanner import RepoScanResult, ScanMode, scan_repository
from core.telegram_api import TelegramTransport
from core.ui import format_scan_summary


LOGGER = logging.getLogger(__name__)
ScanRepository = Callable[..., RepoScanResult]


def build_telegram_report(
    repository: GitHubRepo,
    result: RepoScanResult,
    mode: ScanMode,
    report_number: int,
) -> dict[str, Any]:
    findings = [
        {
            "detector": finding.get("detector"),
            "file": finding.get("file"),
            "line": finding.get("line"),
            "commit": finding.get("commit"),
            "secret": finding.get("secret", ""),
            "verification": finding.get("verification", "unknown"),
        }
        for finding in result.findings
    ]
    return {
        "repository": repository.url,
        "report_number": report_number,
        "mode": mode.value,
        "status": result.status,
        "finding_count": len(findings),
        "error": result.error,
        "findings": findings,
    }


def report_filename(repository: GitHubRepo, report_number: int) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{repository.owner}__{repository.name}")
    return f"{safe_name}_{report_number}.json"


@dataclass(frozen=True)
class ScanProgress:
    running: bool = False
    mode: ScanMode = ScanMode.VERIFIED
    cancelled: bool = False
    total: int = 0
    completed: int = 0
    skipped: int = 0
    findings: int = 0
    errors: int = 0
    current_repo: str = ""
    started_at: float | None = None


class ScanManager:
    def __init__(
        self,
        config: Config,
        telegram: TelegramTransport,
        scanner: ScanRepository | None = None,
    ) -> None:
        self._config = config
        self._telegram = telegram
        self._scanner = scanner if scanner is not None else scan_repository
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._skip_event = threading.Event()
        self._stop_current_event = threading.Event()
        self._current_repo_active = False
        self._progress = ScanProgress()

    def start(
        self,
        repos: Sequence[GitHubRepo],
        chat_id: str,
        mode: ScanMode = ScanMode.VERIFIED,
    ) -> bool:
        unique_repos: list[GitHubRepo] = []
        seen_repos: set[str] = set()
        for repo in repos:
            key = repo.full_name.casefold()
            if key in seen_repos:
                continue
            seen_repos.add(key)
            unique_repos.append(repo)
        if not unique_repos:
            return False

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            cancel_event = threading.Event()
            skip_event = threading.Event()
            stop_current_event = threading.Event()
            self._cancel_event = cancel_event
            self._skip_event = skip_event
            self._stop_current_event = stop_current_event
            self._current_repo_active = False
            self._progress = ScanProgress(
                running=True,
                mode=mode,
                total=len(unique_repos),
                started_at=time.monotonic(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(tuple(unique_repos), chat_id, mode, cancel_event, skip_event, stop_current_event),
                name="githawk-scanner",
                daemon=True,
            )
            self._thread.start()
            return True

    def cancel(self) -> bool:
        with self._lock:
            if (
                not self._progress.running
                or self._thread is None
                or not self._thread.is_alive()
            ):
                return False
            self._cancel_event.set()
            self._stop_current_event.set()
            return True

    def skip_current(self) -> bool:
        with self._lock:
            if (
                not self._progress.running
                or not self._current_repo_active
                or self._thread is None
                or not self._thread.is_alive()
                or self._cancel_event.is_set()
                or self._skip_event.is_set()
            ):
                return False
            self._skip_event.set()
            self._stop_current_event.set()
            return True

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def wait(self, timeout: float | None = None) -> None:
        with self._lock:
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def progress(self) -> ScanProgress:
        with self._lock:
            return self._progress

    def _update_progress(self, **changes: Any) -> None:
        with self._lock:
            self._progress = replace(self._progress, **changes)

    def _begin_repo(self, repo: GitHubRepo) -> None:
        with self._lock:
            self._current_repo_active = True
            self._progress = replace(self._progress, current_repo=repo.full_name)

    def _finish_repo_activity(self) -> None:
        with self._lock:
            self._current_repo_active = False
            self._progress = replace(self._progress, current_repo="")

    def _run(
        self,
        repos: tuple[GitHubRepo, ...],
        chat_id: str,
        mode: ScanMode,
        cancel_event: threading.Event,
        skip_event: threading.Event,
        stop_current_event: threading.Event,
    ) -> None:
        started = time.monotonic()
        errors: list[str] = []
        completed = 0
        skipped_count = 0
        findings_count = 0
        cancelled = False

        try:
            for index, repo in enumerate(repos, start=1):
                if cancel_event.is_set():
                    cancelled = True
                    break

                self._begin_repo(repo)
                LOGGER.info("Scanning %s (%d/%d)", repo.full_name, index, len(repos))
                try:
                    result: RepoScanResult = self._scanner(
                        repo=repo,
                        output_dir=self._config.results_dir,
                        github_token=self._config.github_token,
                        timeout=self._config.scan_timeout,
                        trufflehog_bin=self._config.trufflehog_bin,
                        mode=mode,
                        finding_filter=self._config.finding_filter,
                        cancel_event=stop_current_event,
                    )
                except Exception as exc:
                    self._finish_repo_activity()
                    if cancel_event.is_set():
                        cancelled = True
                        break
                    if skip_event.is_set():
                        skip_event.clear()
                        stop_current_event.clear()
                        skipped_count += 1
                        self._update_progress(skipped=skipped_count)
                        continue
                    LOGGER.error("Repository scan failed for %s (%s)", repo.full_name, type(exc).__name__)
                    errors.append(f"{repo.full_name}: внутренняя ошибка сканирования")
                    completed += 1
                    self._update_progress(completed=completed, errors=len(errors))
                    continue
                finally:
                    if self._current_repo_active:
                        self._finish_repo_activity()

                if cancel_event.is_set():
                    cancelled = True
                    break
                if skip_event.is_set():
                    skip_event.clear()
                    stop_current_event.clear()
                    skipped_count += 1
                    self._update_progress(skipped=skipped_count)
                    continue
                if result.status == "cancelled":
                    cancelled = True
                    break

                findings_count += len(result.findings)
                completed += 1
                if result.status != "ok":
                    errors.append(f"{repo.full_name}: {result.error or result.status}")

                self._update_progress(
                    completed=completed,
                    findings=findings_count,
                    errors=len(errors),
                )

                if result.findings:
                    filename = report_filename(repo, index)
                    report = build_telegram_report(repo, result, mode, index)
                    content = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
                    caption = (
                        f"{filename} · {repo.full_name} · "
                        f"находок: {len(result.findings)} · статус: {result.status}"
                    )
                    if not self._telegram.send_document(
                        chat_id,
                        filename,
                        content,
                        caption=caption,
                    ):
                        LOGGER.warning("Could not send JSON report for %s", repo.full_name)
        except Exception as exc:
            LOGGER.error("Scan worker failed unexpectedly (%s)", type(exc).__name__)
            errors.append("сканер: непредвиденная ошибка")
        finally:
            elapsed = time.monotonic() - started
            self._update_progress(
                running=False,
                cancelled=cancelled,
                completed=completed,
                skipped=skipped_count,
                findings=findings_count,
                errors=len(errors),
                current_repo="",
            )
            summary = format_scan_summary(
                total=len(repos),
                completed=completed,
                skipped=skipped_count,
                findings=findings_count,
                errors=errors,
                elapsed=elapsed,
                mode=mode,
                cancelled=cancelled,
            )
            self._telegram.send_message(chat_id, summary, reply_markup=finished_reply_keyboard())
