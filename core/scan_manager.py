"""Background scan orchestration and thread-safe progress reporting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
import json
import logging
import queue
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


@dataclass
class ScanJob:
    index: int
    repo: GitHubRepo
    stop_event: threading.Event = field(default_factory=threading.Event)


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
        self._active_jobs: dict[int, ScanJob] = {}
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

        jobs = tuple(
            ScanJob(index=index, repo=repo)
            for index, repo in enumerate(unique_repos, start=1)
        )

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            cancel_event = threading.Event()
            self._cancel_event = cancel_event
            self._active_jobs = {}
            self._progress = ScanProgress(
                running=True,
                mode=mode,
                total=len(jobs),
                started_at=time.monotonic(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(jobs, chat_id, mode, cancel_event),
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
            for job in self._active_jobs.values():
                job.stop_event.set()
            return True

    def skip_job(self, job_id: int) -> bool:
        with self._lock:
            if (
                not self._progress.running
                or self._thread is None
                or not self._thread.is_alive()
                or self._cancel_event.is_set()
            ):
                return False
            job = self._active_jobs.get(job_id)
            if job is None or job.stop_event.is_set():
                return False
            job.stop_event.set()
            return True

    def skip_current(self) -> str | None:
        """Request skipping of the oldest currently active repository."""
        with self._lock:
            if (
                not self._progress.running
                or self._thread is None
                or not self._thread.is_alive()
                or self._cancel_event.is_set()
            ):
                return None
            active = [
                job
                for job in self._active_jobs.values()
                if not job.stop_event.is_set()
            ]
            if not active:
                return None
            job = min(active, key=lambda item: item.index)
            job.stop_event.set()
            return job.repo.full_name

    def active_jobs(self) -> tuple[tuple[int, str], ...]:
        with self._lock:
            return tuple(
                (job_id, job.repo.full_name)
                for job_id, job in sorted(self._active_jobs.items())
            )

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

    def _sync_current_repo_locked(self) -> None:
        current = ""
        if self._active_jobs:
            first = min(self._active_jobs.values(), key=lambda job: job.index)
            current = first.repo.full_name
        self._progress = replace(self._progress, current_repo=current)

    def _mark_job_active(self, job: ScanJob) -> None:
        with self._lock:
            self._active_jobs[job.index] = job
            self._sync_current_repo_locked()

    def _mark_job_finished(self, job: ScanJob) -> None:
        with self._lock:
            self._active_jobs.pop(job.index, None)
            self._sync_current_repo_locked()

    def _execute_job(
        self,
        job: ScanJob,
        mode: ScanMode,
        results_queue: queue.Queue[tuple[ScanJob, RepoScanResult | None, str | None]],
    ) -> None:
        LOGGER.info("Scanning %s", job.repo.full_name)
        try:
            result = self._scanner(
                repo=job.repo,
                output_dir=self._config.results_dir,
                github_token=self._config.github_token,
                timeout=self._config.scan_timeout,
                trufflehog_bin=self._config.trufflehog_bin,
                mode=mode,
                finding_filter=self._config.finding_filter,
                trufflehog_concurrency=self._config.trufflehog_concurrency,
                cancel_event=job.stop_event,
            )
        except Exception as exc:
            results_queue.put((job, None, type(exc).__name__))
        else:
            results_queue.put((job, result, None))

    def _send_report(
        self,
        chat_id: str,
        job: ScanJob,
        result: RepoScanResult,
        mode: ScanMode,
    ) -> None:
        filename = report_filename(job.repo, job.index)
        report = build_telegram_report(job.repo, result, mode, job.index)
        content = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
        caption = (
            f"{filename} · {job.repo.full_name} · "
            f"находок: {len(result.findings)} · статус: {result.status}"
        )
        if not self._telegram.send_document(chat_id, filename, content, caption=caption):
            LOGGER.warning("Could not send JSON report for %s", job.repo.full_name)

    def _run(
        self,
        jobs: tuple[ScanJob, ...],
        chat_id: str,
        mode: ScanMode,
        cancel_event: threading.Event,
    ) -> None:
        started = time.monotonic()
        errors: list[str] = []
        completed = 0
        skipped_count = 0
        findings_count = 0
        cancelled = False
        results_queue: queue.Queue[
            tuple[ScanJob, RepoScanResult | None, str | None]
        ] = queue.Queue()
        worker_count = min(self._config.scan_workers, len(jobs))
        executor = ThreadPoolExecutor(
            max_workers=worker_count,
            thread_name_prefix="githawk-worker",
        )
        futures: dict[int, Future[None]] = {}
        job_iterator = iter(jobs)

        def submit_next() -> bool:
            if cancel_event.is_set():
                return False
            try:
                job = next(job_iterator)
            except StopIteration:
                return False
            with self._lock:
                if cancel_event.is_set():
                    return False
                self._active_jobs[job.index] = job
                self._sync_current_repo_locked()
            futures[job.index] = executor.submit(self._execute_job, job, mode, results_queue)
            return True

        try:
            for _ in range(worker_count):
                if not submit_next():
                    break

            while futures:
                if cancel_event.is_set():
                    cancelled = True
                    with self._lock:
                        for active_job in self._active_jobs.values():
                            active_job.stop_event.set()

                try:
                    job, result, error_type = results_queue.get(timeout=0.1)
                except queue.Empty:
                    continue

                futures.pop(job.index, None)
                self._mark_job_finished(job)

                if cancel_event.is_set():
                    cancelled = True
                    continue
                if job.stop_event.is_set():
                    skipped_count += 1
                    self._update_progress(skipped=skipped_count)
                    submit_next()
                    continue
                if error_type is not None:
                    LOGGER.error(
                        "Repository scan failed for %s (%s)",
                        job.repo.full_name,
                        error_type,
                    )
                    errors.append(f"{job.repo.full_name}: внутренняя ошибка сканирования")
                    completed += 1
                    self._update_progress(completed=completed, errors=len(errors))
                    submit_next()
                    continue
                if result is None or result.status == "cancelled":
                    skipped_count += 1
                    self._update_progress(skipped=skipped_count)
                    submit_next()
                    continue

                findings_count += len(result.findings)
                completed += 1
                if result.status != "ok":
                    errors.append(f"{job.repo.full_name}: {result.error or result.status}")

                self._update_progress(
                    completed=completed,
                    findings=findings_count,
                    errors=len(errors),
                )

                if result.findings:
                    self._send_report(chat_id, job, result, mode)
                submit_next()
        except Exception as exc:
            LOGGER.error("Scan controller failed unexpectedly (%s)", type(exc).__name__)
            errors.append("планировщик: непредвиденная ошибка")
            cancel_event.set()
            with self._lock:
                for active_job in self._active_jobs.values():
                    active_job.stop_event.set()
        finally:
            executor.shutdown(wait=True, cancel_futures=True)
            cancelled = cancelled or cancel_event.is_set()
            with self._lock:
                self._active_jobs = {}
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
                total=len(jobs),
                completed=completed,
                skipped=skipped_count,
                findings=findings_count,
                errors=errors,
                elapsed=elapsed,
                mode=mode,
                cancelled=cancelled,
            )
            self._telegram.send_message(chat_id, summary, reply_markup=finished_reply_keyboard())
