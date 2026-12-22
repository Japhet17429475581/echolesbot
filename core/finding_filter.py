"""Filtering of test, mock and placeholder findings before reporting."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import re
from typing import Any


class FindingFilterConfigError(ValueError):
    """Invalid finding filter environment configuration."""


def _default_path_patterns() -> tuple[re.Pattern[str], ...]:
    raw_patterns = (
        # Test, mock, fixture, example and demo directories.
        r"(?:^|/)(?:tests?|testing|__tests__|specs?|__specs__|"
        r"mocks?|__mocks__|fixtures?|__fixtures__|testdata|"
        r"test[_-]?data|examples?|samples?|demos?)(?:/|$)",
        # Test/mock/sample files with token boundaries.
        r"(?:^|/)(?:[^/]*[._-])?(?:test|tests|testing|spec|specs|"
        r"mock|mocks|fixture|fixtures|sample|samples|example|examples|"
        r"dummy)(?:[._-][^/]*)?$",
    )
    return tuple(re.compile(pattern, re.IGNORECASE) for pattern in raw_patterns)


def _default_secret_patterns() -> tuple[re.Pattern[str], ...]:
    raw_patterns = (
        r"not[_-]?a[_-]?real",
        r"example|sample|dummy|fake|mock|placeholder|redacted",
        r"change[_-]?me|replace[_-]?(?:me|with)|insert[_-]?(?:here|key|token)|enter[_-]?(?:key|token)",
        r"your[_-]?(?:token|key|secret|password)",
        r"test[_-]?(?:key|token|secret|password|credential)",
        r"(?:password|pass|test)123",
        r"://(?:admin|root|user|test):(?:admin|root|password|pass|test)@",
        r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0)",
        r"^x{6,}$|^0{8,}$|^<[^>]+>$",
    )
    return tuple(re.compile(pattern, re.IGNORECASE) for pattern in raw_patterns)


@dataclass(frozen=True)
class FindingFilter:
    enabled: bool = True
    path_patterns: tuple[re.Pattern[str], ...] = field(default_factory=_default_path_patterns)
    secret_patterns: tuple[re.Pattern[str], ...] = field(default_factory=_default_secret_patterns)
    excluded_detectors: frozenset[str] = frozenset({"lob"})

    @classmethod
    def defaults(cls) -> FindingFilter:
        return cls()

    @classmethod
    def from_env(cls) -> FindingFilter:
        raw_enabled = (os.getenv("FINDING_FILTER_ENABLED") or "true").strip().lower()
        if raw_enabled in {"0", "false", "no", "off", "нет"}:
            return cls(
                enabled=False,
                path_patterns=(),
                secret_patterns=(),
                excluded_detectors=frozenset(),
            )
        if raw_enabled not in {"1", "true", "yes", "on", "да"}:
            raise FindingFilterConfigError(
                "FINDING_FILTER_ENABLED должен быть true или false"
            )

        extra_paths = _compile_extra_patterns("FINDING_EXTRA_PATH_PATTERNS")
        extra_secrets = _compile_extra_patterns("FINDING_EXTRA_SECRET_PATTERNS")
        extra_detectors = {
            item.strip().casefold()
            for item in re.split(r"[,;\n]+", os.getenv("FINDING_EXTRA_EXCLUDE_DETECTORS") or "")
            if item.strip()
        }
        return cls(
            enabled=True,
            path_patterns=(*_default_path_patterns(), *extra_paths),
            secret_patterns=(*_default_secret_patterns(), *extra_secrets),
            excluded_detectors=frozenset({"lob"}) | extra_detectors,
        )

    def should_skip(self, finding: dict[str, Any]) -> bool:
        if not self.enabled:
            return False

        detector = str(finding.get("detector") or "").strip().casefold()
        if detector in self.excluded_detectors:
            return True

        file_path = str(finding.get("file") or "").replace("\\", "/")
        if file_path and any(pattern.search(file_path) for pattern in self.path_patterns):
            return True

        secret = finding.get("secret")
        if isinstance(secret, str) and secret:
            if any(pattern.search(secret) for pattern in self.secret_patterns):
                return True
        return False


def _compile_extra_patterns(env_name: str) -> tuple[re.Pattern[str], ...]:
    raw_value = os.getenv(env_name) or ""
    patterns: list[re.Pattern[str]] = []
    for item in re.split(r"[;\n]+", raw_value):
        pattern = item.strip()
        if not pattern:
            continue
        try:
            patterns.append(re.compile(pattern, re.IGNORECASE))
        except re.error:
            raise FindingFilterConfigError(
                f"{env_name} содержит некорректное регулярное выражение"
            ) from None
    return tuple(patterns)
