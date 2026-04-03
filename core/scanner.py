# core/scanner.py
from scanners import SCANNERS
import os
import subprocess
import json
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 90
MAX_FINDINGS_PER_TOOL = 50


def _run_cmd(cmd, timeout=TOOL_TIMEOUT):
    """
    Run command safely and return stdout.
    Never return usage banners or stderr noise.
    """
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False
        )
        return proc.stdout.strip()
    except subprocess.TimeoutExpired:
        return None
    except Exception:
        return None


def _is_empty_output(output: str) -> bool:
    """
    Detect tool outputs that mean 'no findings'.
    """
    if not output:
        return True

    noise_markers = [
        "usage:",
        "no findings",
        "0 findings",
        "nothing to report",
        "completed successfully",
    ]

    lower = output.lower()
    return any(m in lower for m in noise_markers)


def scan_repo(repo_path: str, files=None):
    """
    Run all scanners against a repository.
    Returns structured findings ONLY.
    """
    if not os.path.isdir(repo_path):
        return {}

    all_findings = {}

    for tool_name, scanner_func in SCANNERS.items():
        tool_key = tool_name.upper()

        # 1️⃣ Ensure tool exists
        try:
            get_tool_path(tool_name.lower())
        except RuntimeError:
            continue  # silently skip (DO NOT REPORT)

        try:
            # 2️⃣ Run scanner
            raw_output = scanner_func(repo_path, files)

            if not raw_output or _is_empty_output(raw_output):
                continue

            # 3️⃣ Try JSON parsing (preferred)
            parsed_findings = []

            try:
                data = json.loads(raw_output)
                if isinstance(data, list):
                    parsed_findings = data[:MAX_FINDINGS_PER_TOOL]
                elif isinstance(data, dict):
                    parsed_findings = [data]
            except json.JSONDecodeError:
                # 4️⃣ Fallback: clean text output
                lines = [
                    line for line in raw_output.splitlines()
                    if line.strip() and not line.lower().startswith("usage")
                ]
                parsed_findings = lines[:MAX_FINDINGS_PER_TOOL]

            if parsed_findings:
                all_findings[tool_key] = parsed_findings

        except Exception:
            # Never break entire scan because one tool failed
            continue

    return all_findings
